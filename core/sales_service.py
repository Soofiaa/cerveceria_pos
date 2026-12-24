# core/sales_service.py
from typing import List, Dict, Any, Optional, Tuple
from core.db_manager import get_conn
from core.licencia import exigir_escritura
from core.time_utils import now_local_str
from core import config as core_config
from core import product_service as ps
from core import propinas
from core import session
from core.venta_peso import line_total as _line_total, sql_line_total, total_parcial
from core.compras_service import mover_stock

PAY_METHODS = ("efectivo", "credito", "debito", "transferencia", "fiado", "mixto")


def validar_mixto(total: int, monto_efectivo, monto_tarjeta=None) -> Tuple[int, int]:
    """Partes del pago mixto: (efectivo, tarjeta), ambas > 0 y que sumen el total exacto.
    Sin monto_tarjeta, la tarjeta es el resto. Lanza ValueError con mensaje para la cajera."""
    try:
        efectivo = int(monto_efectivo)
        tarjeta = int(total) - efectivo if monto_tarjeta is None else int(monto_tarjeta)
    except (TypeError, ValueError):
        raise ValueError("En pago mixto escribe el monto en efectivo.") from None
    if efectivo <= 0 or tarjeta <= 0:
        raise ValueError("En pago mixto el efectivo y la tarjeta deben ser mayores que cero.")
    if efectivo + tarjeta != int(total):
        raise ValueError("En pago mixto el efectivo más la tarjeta debe ser igual al total.")
    return efectivo, tarjeta


def redondeo_efectivo(total: int) -> int:
    """Fase AJ: ajuste (con signo) del redondeo legal del efectivo a la decena:
    termina en 1..5 baja, 6..9 sube, 0 no cambia. $1.915 -> -5, $1.937 -> +3."""
    resto = int(total) % 10
    return -resto if resto <= 5 else 10 - resto


TIPOS_DESCUENTO = ("porcentaje", "monto")


def calcular_descuento(subtotal: int, tipo: str, valor) -> int:
    """Fase AH: descuento al total en pesos. Porcentaje entero 1..99 con redondeo comercial,
    o monto fijo. Nunca llega al subtotal: el total queda > 0. Lanza ValueError para la cajera."""
    if tipo not in TIPOS_DESCUENTO:
        raise ValueError("Tipo de descuento inválido: porcentaje o monto.")
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ValueError("El descuento debe ser un número entero.")
    subtotal = int(subtotal)
    if tipo == "porcentaje":
        if not 1 <= valor <= 99:
            raise ValueError("El porcentaje de descuento debe ser entre 1 y 99.")
        descuento = (subtotal * valor * 2 + 100) // 200
    else:
        descuento = valor
    if descuento <= 0:
        raise ValueError("El descuento debe ser mayor que $0.")
    if descuento >= subtotal:
        raise ValueError("El descuento no puede ser igual o mayor que el subtotal.")
    return descuento


def prorratear_descuento(totales: List[int], descuento: int) -> List[int]:
    """Reparte el descuento entre las lineas en proporcion a su total (mayor resto).
    La suma es exacta y ninguna linea recibe mas que su total."""
    subtotal = sum(totales)
    partes = [descuento * t // subtotal for t in totales]
    faltan = descuento - sum(partes)
    orden = sorted(range(len(totales)), key=lambda i: -(descuento * totales[i] % subtotal))
    for i in orden[:faltan]:
        partes[i] += 1
    return partes


def _autoriza_descuento(user: Dict[str, Any], pin) -> int:
    """Id del admin que autoriza: el mismo usuario si es admin; si no, el admin activo
    dueño del PIN. El PIN solo se compara con el hash: no se guarda ni se registra."""
    if user.get("rol") == "admin":
        return user["id"]
    pin = str(pin or "").strip()
    if not pin:
        raise session.SinPermisoError("El descuento necesita el PIN de un administrador.")
    from core import limite_pin, user_service
    with get_conn() as con:
        admins = con.execute("SELECT id, pin_hash FROM users WHERE rol='admin' AND activo=1 ORDER BY id").fetchall()
    # Una sola cuenta para toda la Caja 1 (pantalla y API, cualquier cajero): los cajeros entran sin
    # PIN, asi que contar por persona se saltaria cambiando de usuario.
    return limite_pin.descuento.comprobar(
        lambda: next((aid for aid, pin_hash in admins if user_service.verify_pin(pin, pin_hash)), None),
        "PIN de administrador incorrecto: no se cobró.")


def _stock_warnings_for_ticket(cur, ticket_id: int) -> List[Dict[str, Any]]:
    """
    Revisa, usando un cursor ya abierto, qué ítems del ticket dejarían el
    stock del producto en negativo. No modifica nada ni bloquea la venta;
    'Producto común' queda excluido porque no tiene control de stock.
    """
    cur.execute("""
        SELECT p.id, p.name, p.stock, i.qty, i.sale_mode, COALESCE(p.lleva_inventario, 1)
        FROM open_ticket_items i
        JOIN products p ON p.id = i.product_id
        WHERE i.ticket_id=? AND p.name != 'Producto común'
    """, (ticket_id,))
    avisos = []
    for product_id, name, stock, qty, sale_mode, lleva in cur.fetchall():
        # Fase AT: el pack no tiene stock propio; el aviso sale de sus componentes.
        if ps.es_pack(product_id, cur):
            ok, faltantes = ps.validar_disponibilidad_venta(product_id, int(qty), cur)
            if not ok:
                avisos.append({"product_name": name, "stock_actual": stock, "qty": int(qty),
                               "stock_resultante": 0, "sale_mode": sale_mode,
                               "faltantes": faltantes})
            continue
        if lleva and int(stock) - int(qty) < 0:
            avisos.append({"product_name": name, "stock_actual": stock, "qty": int(qty),
                           "stock_resultante": int(stock) - int(qty), "sale_mode": sale_mode})
    return avisos


def stock_warnings_for_ticket(ticket_id: int) -> List[Dict[str, Any]]:
    """
    Versión pública de _stock_warnings_for_ticket, con su propia conexión.
    Pensada para que la UI de cobro (ChargeDialog) la consulte ANTES de que
    el usuario confirme el pago, y así mostrar el aviso de antemano en vez
    de después de haber cobrado. No bloquea la venta en ningún caso.
    """
    if not core_config.inventario_enabled():
        return []  # Fase AN: sin inventario no se avisa stock
    with get_conn() as con:
        cur = con.cursor()
        return _stock_warnings_for_ticket(cur, ticket_id)


def _inicio_cobro(user_id, turno_id, descuento_tipo, pin_admin):
    """Lo que se valida antes del lock de escritura: escritura, sesion, PIN del descuento y turno.
    Devuelve (user_id, turno_id, autorizado_por)."""
    exigir_escritura()
    user = session.exigir_sesion_de(user_id)
    user_id = user["id"]
    autorizado_por = None
    if descuento_tipo is not None:
        if descuento_tipo not in TIPOS_DESCUENTO:
            raise ValueError("Tipo de descuento inválido: porcentaje o monto.")
        # PBKDF2 es lento: se valida antes de tomar el lock de escritura.
        autorizado_por = _autoriza_descuento(user, pin_admin)

    from core import turno_service
    if turno_id is not None:
        turn = turno_service.get_turn_by_id(turno_id)
        if not turn or turn["cerrado"]:
            raise ValueError("El turno no existe o ya está cerrado.")
        # El turno es de la caja: puede haberlo abierto otra persona y quien
        # cobra hereda ese turno; la venta queda a nombre de quien cobra.
    else:
        turno = turno_service.get_open_turn(user_id, "Caja 1")
        if not turno:
            raise ValueError("No se puede cobrar sin un turno abierto.")
        turno_id = turno["id"]
    return user_id, turno_id, autorizado_por


def anotar_operacion(sale_id: int, op_id: Optional[str]) -> None:
    """Deja en la venta el identificador del cobro (dentro de la misma transaccion). Es unico: si esa
    operacion ya creo otra venta, falla y se deshace el cobro."""
    if op_id:
        with get_conn() as con:
            con.execute("UPDATE sales SET op_id=? WHERE id=?", (op_id, int(sale_id)))
            con.commit()


def _validar_seleccion(seleccion) -> Dict[int, int]:
    """Fase AM: [{"item_id", "qty"}] -> {item_id: qty}. qty en unidades o gramos (linea por peso)."""
    if not isinstance(seleccion, list) or not seleccion:
        raise ValueError("Marca al menos un producto para la subcuenta.")
    out: Dict[int, int] = {}
    for ln in seleccion:
        if not isinstance(ln, dict):
            raise ValueError("Línea de la subcuenta inválida.")
        iid, qty = ln.get("item_id"), ln.get("qty")
        for v in (iid, qty):
            if isinstance(v, bool) or not isinstance(v, int):
                raise ValueError("La línea y la cantidad de la subcuenta deben ser números enteros.")
        if qty <= 0:
            raise ValueError("La cantidad de la subcuenta debe ser mayor que 0.")
        if iid in out:
            raise ValueError("Una línea aparece dos veces en la subcuenta.")
        out[iid] = qty
    return out


def _abrir_ticket(cur, ticket_id, seleccion):
    """Lee el ticket dentro de la transaccion. Devuelve (ticket_pay_method, table_name, lineas) con
    lineas = [(item_id, product_id, qty_a_cobrar, unit_price, gain, display_name, sale_mode, qty_en_ticket)].
    Con seleccion (Fase AM) solo esas lineas, revalidando que la cantidad siga en el ticket: si otra
    caja ya cobro parte, aqui se rechaza."""
    from core.venta_peso import fmt_qty
    t = cur.execute("SELECT COALESCE(pay_method,''), table_name, cliente_fiado_id FROM open_tickets WHERE id=?",
                    (ticket_id,)).fetchone()
    if not t:
        raise ValueError("Ticket no existe.")
    rows = cur.execute("""
        SELECT i.id, i.product_id, i.qty, i.unit_price, i.gain_per_unit, i.display_name, i.sale_mode,
               COALESCE(i.display_name, p.name), i.monto_fijo
        FROM open_ticket_items i JOIN products p ON p.id = i.product_id
        WHERE i.ticket_id=? ORDER BY i.id
    """, (ticket_id,)).fetchall()
    if not rows:
        raise ValueError("El ticket no tiene ítems.")
    if seleccion is None:
        return t[0], t[1], [r[:7] + (r[2], r[8]) for r in rows], t[2]
    por_id = {r[0]: r for r in rows}
    lineas = []
    for iid, qty in seleccion.items():
        r = por_id.get(iid)
        if r is None:
            raise ValueError("Esa línea ya no está en la cuenta (puede haberla cobrado otra caja).")
        if qty > int(r[2]):
            raise ValueError(f"De «{r[7]}» quedan {fmt_qty(r[2], r[6])} en la cuenta.")
        # Dividir parcial: el monto fijo se prorratea por gramos.
        monto = None
        if r[8] is not None:
            monto = total_parcial(qty, {"qty": r[2], "unit_price": r[3], "sale_mode": r[6], "monto_fijo": r[8]})
        lineas.append((r[0], r[1], qty) + tuple(r[3:7]) + (r[2], monto))
    return t[0], t[1], lineas, t[2]


def _registrar_venta(cur, lineas, subtotal, descuento, venta, envases=None):
    """Inserta la venta y sus lineas y mueve el stock. `venta`: columnas de cabecera de sales.
    envases (Fase AS): {item_id: (tipo_id, por_unidad, cobrados, deposito_unitario)}.
    `venta` puede traer created_at (venta hecha sin conexion): entonces manda esa hora.
    Devuelve (sale_id, avisos de stock negativo)."""
    envases = envases or {}
    fecha = venta.get("created_at")
    venta = dict(venta, subtotal=subtotal, descuento=descuento, status="pagada", created_at=fecha or now_local_str())
    cols = ", ".join(venta)
    cur.execute(f"INSERT INTO sales ({cols}) VALUES ({', '.join('?' * len(venta))})", tuple(venta.values()))
    sale_id = cur.lastrowid
    common_row = cur.execute("SELECT id FROM products WHERE name='Producto común' LIMIT 1").fetchone()
    common_product_id = common_row[0] if common_row else None
    inventario = core_config.inventario_enabled()  # Fase AN: apagado, la venta no toca el stock

    totales_linea = [ln[8] if len(ln) > 8 and ln[8] is not None else _line_total(int(ln[2]), int(ln[3]), ln[6]) for ln in lineas]
    descuentos_linea = prorratear_descuento(totales_linea, descuento) if descuento else [0] * len(lineas)

    # Avisos antes de mover el stock (no bloquean la venta).
    warnings = []
    for _iid, product_id, qty, _p, _g, _n, sale_mode, _q, *_r in lineas:
        if product_id == common_product_id or not inventario:
            continue
        name, stock, lleva = cur.execute(
            "SELECT name, stock, COALESCE(lleva_inventario, 1) FROM products WHERE id=?",
            (product_id,)).fetchone()
        if ps.es_pack(product_id, cur):
            ok, faltantes = ps.validar_disponibilidad_venta(product_id, int(qty), cur)
            if not ok:
                warnings.append({"product_name": name, "stock_actual": stock, "qty": int(qty),
                                 "stock_resultante": 0, "sale_mode": sale_mode,
                                 "faltantes": faltantes})
            continue
        if lleva and stock - int(qty) < 0:
            warnings.append({"product_name": name, "stock_actual": stock, "qty": int(qty),
                             "stock_resultante": stock - int(qty), "sale_mode": sale_mode})

    for (iid, product_id, qty, unit_price, gain_per_unit, display_name, sale_mode, _q, *resto), line_total, desc_linea in zip(
            lineas, totales_linea, descuentos_linea):
        qty = int(qty)
        unit_price = int(unit_price)
        gain_per_unit = int(gain_per_unit or 0)
        # Fase AE: en peso qty son gramos y unit_price es por kilo (redondeo comercial).
        if product_id != common_product_id:
            # Fase AT: el costo del pack es la suma de los costos de sus componentes (snapshot).
            if ps.es_pack(product_id, cur):
                costo_pack_actual = ps.costo_pack(product_id, cur)
                gain_per_unit = unit_price - costo_pack_actual
            else:
                # Ganancia congelada al cobrar: el costo de hoy, leido en esta misma
                # transaccion. El gain_per_unit del ticket es 0 en productos regulares.
                # En peso es el margen por kilo (precio_kilo - costo_kilo).
                row = cur.execute("SELECT COALESCE(purchase_price, 0) FROM products WHERE id=?", (product_id,)).fetchone()
                gain_per_unit = unit_price - int(row[0] if row else 0)

        env = envases.get(iid, (None, 0, 0, 0))
        cur.execute("""
            INSERT INTO sale_items (sale_id, product_id, qty, unit_price, line_total, gain_per_unit, display_name,
                                    gain_frozen, sale_mode, descuento_linea, envase_tipo_id, envase_cantidad,
                                    envases_cobrados, envase_deposito, monto_fijo)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)
        """, (sale_id, product_id, qty, unit_price, line_total, gain_per_unit, display_name, sale_mode,
              desc_linea) + tuple(env) + (resto[0] if resto else None,))
        sale_item_id = cur.lastrowid
        if product_id != common_product_id and inventario:
            if ps.es_pack(product_id, cur):
                # Fase AT: se descuentan los componentes del pack (no el pack, que no tiene stock propio).
                _descontar_componentes_pack(cur, sale_id, sale_item_id, product_id, qty, venta["user_id"], fecha)
            else:
                mover_stock(cur, product_id, -qty, "venta", venta["user_id"], ref_tipo="venta", ref_id=sale_id, fecha=fecha)
    return sale_id, warnings


def _descontar_componentes_pack(cur, sale_id, sale_item_id, pack_id, qty_packs, user_id, fecha=None):
    """Fase AT: descuenta del stock de cada componente del pack la cantidad necesaria
    para armar qty_packs, registra el movimiento en kardex con ref_tipo='venta_pack'
    y guarda el snapshot en pack_venta_componentes para poder revertir exactamente."""
    receta = ps.receta_de_pack(pack_id, cur)
    for c in receta:
        comp_id = int(c["componente_id"])
        qty_comp = int(c["qty"]) * int(qty_packs)
        costo = int(c["costo"] or 0)  # por kilo si el componente es por peso
        mover_stock(cur, comp_id, -qty_comp, "venta", user_id, ref_tipo="venta_pack", ref_id=sale_id, fecha=fecha)
        cur.execute("""
            INSERT INTO pack_venta_componentes (sale_item_id, componente_id, qty, costo_unitario, line_total, sale_mode)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (sale_item_id, comp_id, qty_comp, costo, ps.costo_componente(c, qty_comp), c["sale_mode"]))


def _revertir_componentes_pack(cur, sale_item_id, qty_vendidos, devuelto_previo, devuelto_total, user_id, ref_tipo, ref_id):
    """Fase AT: devuelve al stock la parte de componentes que corresponde a lo que se
    revierte. Usa el snapshot de pack_venta_componentes (no la receta actual), asi que cambiar
    la receta despues de vender no reescribe la venta vieja.
    Mismo criterio de proporcional acumulada que los montos: lo que toca devolver menos
    lo ya devuelto antes de esta devolucion; la ultima devolucion cierra exacto en el snapshot."""
    if devuelto_total <= devuelto_previo:
        return
    filas = cur.execute("""
        SELECT componente_id, qty
        FROM pack_venta_componentes
        WHERE sale_item_id=?
    """, (int(sale_item_id),)).fetchall()
    for comp_id, qty_comp in filas:
        total = _proporcional(int(qty_comp), int(devuelto_total), int(qty_vendidos))
        previo = _proporcional(int(qty_comp), int(devuelto_previo), int(qty_vendidos))
        qty = total - previo
        if qty:
            mover_stock(cur, int(comp_id), qty, ref_tipo, user_id, ref_tipo="venta_pack", ref_id=ref_id)


def _envases_cobro(cur, ticket_id, lineas, parcial):
    """Fase AS: envases de las lineas que se cobran y devoluciones de envase del ticket.
    Dividir por consumo: el deposito sigue a su linea (proporcional a la cantidad cobrada, y los
    traidos se reparten primero a lo cobrado); las devoluciones del ticket quedan en el resto.
    Devuelve (envases_por_item, deposito, devolucion, devoluciones_ticket).
    Con los envases escondidos (config) no se cobra deposito aunque el
    producto conserve una asignacion vieja, ni se acredita una devolucion
    de ticket que nadie ve: los datos quedan guardados tal cual."""
    if not core_config.envases_enabled():
        return {}, 0, 0, []
    por_item, deposito = {}, 0
    for iid, product_id, qty, _p, _g, _n, sale_mode, en_ticket, *_r in lineas:
        r = cur.execute("""
            SELECT p.envase_tipo_id, COALESCE(p.envase_cantidad, 0), t.deposito, COALESCE(i.envases_traidos, 0)
            FROM open_ticket_items i JOIN products p ON p.id = i.product_id
            JOIN envase_tipos t ON t.id = p.envase_tipo_id WHERE i.id=?
        """, (iid,)).fetchone()
        if not r or sale_mode != "unidad":
            continue
        tipo, por_unidad, dep_unit, traidos = r
        corresponden = int(qty) * int(por_unidad)
        usados = min(int(traidos), corresponden)
        cobrados = corresponden - usados
        if parcial and usados:  # los traidos usados en la subcuenta no quedan para el resto
            cur.execute("UPDATE open_ticket_items SET envases_traidos = envases_traidos - ? WHERE id=?", (usados, iid))
        por_item[iid] = (tipo, int(por_unidad), cobrados, int(dep_unit))
        deposito += cobrados * int(dep_unit)
    devs = [] if parcial else cur.execute(
        "SELECT id, envase_tipo_id, cantidad, deposito_unitario FROM open_ticket_devoluciones_envase "
        "WHERE ticket_id=? ORDER BY id", (ticket_id,)).fetchall()
    devolucion = sum(int(c) * int(d) for _i, _t, c, d in devs)
    return por_item, deposito, devolucion, devs


def _queda_resto(cur, ticket_id, lineas):
    """Fase AM/AS: tras una subcuenta, ¿queda algo en el ticket?"""
    total = cur.execute("SELECT COUNT(*) FROM open_ticket_items WHERE ticket_id=?", (ticket_id,)).fetchone()[0]
    return total > sum(1 for ln in lineas if int(ln[2]) >= int(ln[7]))


def _validar_packs_con_receta(cur, lineas):
    """QA 0.2.2: un pack sin componentes no se vende (cobraría sin descontar
    stock). Se bloquea con aviso antes de registrar nada."""
    for _iid, product_id, _qty, _p, _g, _n, _m, _q, *_r in lineas:
        if ps.es_pack(product_id, cur) and not ps.receta_de_pack(product_id, cur):
            nombre = cur.execute("SELECT name FROM products WHERE id=?", (product_id,)).fetchone()[0]
            raise ValueError(f"«{nombre}» es un pack sin componentes: agrégalos en Productos "
                             "antes de venderlo.")


def _redondeo_neto(total: int) -> int:
    """Redondeo legal tambien para un neto negativo (devolucion en efectivo): simetrico."""
    return redondeo_efectivo(total) if total >= 0 else -redondeo_efectivo(-total)


def _registrar_movimientos_envase(cur, sale_id, venta, por_item, devs):
    """Fase AS: cobro por linea y devoluciones del ticket, con snapshot del deposito."""
    caja, caja_id = cur.execute("SELECT caja, caja_id FROM turnos WHERE id=?", (venta["turno_id"],)).fetchone()
    ahora = now_local_str()
    filas = [(tipo, "cobro", cobrados, dep) for tipo, _pu, cobrados, dep in por_item.values() if cobrados]
    filas += [(tipo, "devolucion_ticket", int(c), int(d)) for _i, tipo, c, d in devs]
    cur.executemany("INSERT INTO movimientos_envase (sale_id, turno_id, user_id, caja, caja_id, fecha, envase_tipo_id, "
                    "operacion, cantidad, deposito_unitario, monto_total) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [(sale_id, venta["turno_id"], venta["user_id"], caja, caja_id, ahora, t, op, c, d, c * d)
                     for t, op, c, d in filas])


def _cerrar_lineas(con, cur, ticket_id, lineas, parcial):
    """Saca del ticket lo cobrado. Sin resto el ticket se borra y la mesa queda libre."""
    if parcial:
        for iid, _pid, qty, _p, _g, _n, _m, en_ticket, monto in lineas:
            if qty >= int(en_ticket):
                cur.execute("DELETE FROM open_ticket_items WHERE id=?", (iid,))
            else:
                # El resto conserva el saldo exacto del monto fijo (NULL si la linea no tiene).
                cur.execute("UPDATE open_ticket_items SET qty=?, monto_fijo = monto_fijo - ? WHERE id=?",
                            (int(en_ticket) - qty, monto, iid))
        if cur.execute("SELECT 1 FROM open_ticket_items WHERE ticket_id=? LIMIT 1", (ticket_id,)).fetchone():
            from core.ticket_service import _recalc_ticket_totals
            _recalc_ticket_totals(con, ticket_id)
            return
    cur.execute("DELETE FROM open_tickets WHERE id=?", (ticket_id,))


def validar_propina(propina) -> int:
    """Propina opcional: entero >= 0; solo si el local la tiene activada."""
    if propina is None:
        return 0
    if isinstance(propina, bool) or not isinstance(propina, int) or propina < 0:
        raise ValueError("La propina debe ser un monto mayor o igual a $0.")
    if propina and not core_config.propina_enabled():
        raise ValueError("La propina está desactivada en este local.")
    return propina


def cobrar_ticket(
    ticket_id: int, 
    pay_method: Optional[str] = None, 
    expected_total: Optional[int] = None,
    user_id: Optional[int] = None,
    turno_id: Optional[int] = None,
    cliente_fiado_id: Optional[int] = None,
    monto_efectivo: Optional[int] = None,
    descuento_tipo: Optional[str] = None,
    descuento_valor: Optional[int] = None,
    descuento_motivo: Optional[str] = None,
    pin_admin: Optional[str] = None,
    seleccion: Optional[List[Dict[str, Any]]] = None,
    propina: Optional[int] = None,
) -> Tuple[int, List[Dict[str, Any]]]:
    """
    Convierte un ticket abierto en una venta:
    - Valida opcionalmente total y método de pago.
    - Crea cabecera en sales (subtotal=SUM, total=subtotal, pay_method, status=pagada, created_at local, user_id, turno_id)
    - Crea sale_items con qty, unit_price, line_total y gain_per_unit
    - Descuenta stock de cada producto (excepto 'Producto común')
    - Borra ticket e ítems abiertos

    user_id: quien cobra. Si no se pasa, se toma de la sesión local (Caja 1).
    turno_id: turno activo. Sin turno no se vende.
    cliente_fiado_id: obligatorio si el medio es 'fiado' (Fase Z); sin cliente no se fía.
    monto_efectivo: obligatorio si el medio es 'mixto' (Fase AC); el resto del total es tarjeta.
    descuento_tipo/valor (Fase AH): 'porcentaje' (1..99) o 'monto', sobre el subtotal real del
    ticket. subtotal queda a precio de lista y total es lo cobrado; el descuento se reparte en
    sale_items.descuento_linea. Un cajero necesita pin_admin (PIN de un admin activo).
    seleccion (Fase AM, dividir por consumo): [{"item_id", "qty"}] cobra solo eso como subcuenta,
    con el mismo flujo; en la misma transaccion rebaja esas cantidades del ticket. El resto queda
    en la mesa; si no queda nada, el ticket se cierra. expected_total es entonces el subtotal
    de la subcuenta.
    """
    if seleccion is not None:
        seleccion = _validar_seleccion(seleccion)
    user_id, turno_id, autorizado_por = _inicio_cobro(user_id, turno_id, descuento_tipo, pin_admin)

    if pay_method and pay_method not in PAY_METHODS:
        raise ValueError("Método de pago inválido.")

    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        ticket_pay_method, table_name, lineas, cliente_ticket = _abrir_ticket(cur, ticket_id, seleccion)
        _validar_packs_con_receta(cur, lineas)
        subtotal = sum(ln[8] if len(ln) > 8 and ln[8] is not None else _line_total(int(ln[2]), int(ln[3]), ln[6]) for ln in lineas)

        # expected_total es el subtotal (precio de lista) que vio la cajera.
        if expected_total is not None and subtotal != expected_total:
            raise ValueError("El ticket cambió, revisa el total.")

        descuento = 0
        motivo = None
        if descuento_tipo is not None:
            descuento = calcular_descuento(subtotal, descuento_tipo, descuento_valor)
            motivo = str(descuento_motivo or "").strip()[:200] or None
        # Fase AS: total = productos - descuento + depositos - devoluciones de envase. Una subcuenta
        # que se lleva todo el ticket se lleva tambien sus devoluciones de envase.
        parcial = seleccion is not None and _queda_resto(cur, ticket_id, lineas)
        env_items, deposito, dev_envases, devs = _envases_cobro(cur, ticket_id, lineas, parcial)
        propina = validar_propina(propina)
        total = subtotal - descuento + deposito - dev_envases + propina

        # Usar método de pago provisto o el del ticket
        final_pay_method = pay_method if pay_method is not None else ticket_pay_method
        if not final_pay_method:
             final_pay_method = "efectivo"
        if total < 0 and final_pay_method != "efectivo":
            raise ValueError("Con más envases devueltos que lo comprado, solo se puede devolver en efectivo.")
        if propina and final_pay_method == "fiado":
            raise ValueError("La propina no se puede fiar: cóbrala en efectivo o tarjeta, o déjala en $0.")

        # Cliente del ticket: la venta lo guarda pague como pague. El fiado
        # además exige fiados encendido y un cliente elegido.
        if cliente_fiado_id is None:
            cliente_fiado_id = cliente_ticket
        if final_pay_method == "fiado":
            if not core_config.fiados_enabled():
                raise ValueError("Los fiados están desactivados en este local.")
            if cliente_fiado_id is None:
                raise ValueError("Elige o crea un cliente para fiar.")
        if cliente_fiado_id is not None:
            cur.execute("SELECT activo FROM clientes_fiado WHERE id=?", (int(cliente_fiado_id),))
            c = cur.fetchone()
            if not c or not c[0]:
                raise ValueError("El cliente no existe o está desactivado.")

        # Fase AC: el mixto guarda las dos partes; los demas medios las dejan NULL.
        monto_tarjeta = None
        if final_pay_method == "mixto":
            monto_efectivo, monto_tarjeta = validar_mixto(total, monto_efectivo)
        else:
            monto_efectivo = None

        # Solo el efectivo puro se redondea (legal, siempre), despues del descuento.
        # Las lineas no cambian: el ajuste vive en la cabecera (total = subtotal - descuento + redondeo).
        redondeo = 0
        if final_pay_method == "efectivo":
            redondeo = _redondeo_neto(total)
        total += redondeo

        venta = dict(
            total=total, pay_method=final_pay_method, table_name=table_name, user_id=user_id, turno_id=turno_id,
            cliente_fiado_id=cliente_fiado_id, monto_efectivo=monto_efectivo, monto_tarjeta=monto_tarjeta,
            descuento_motivo=motivo, descuento_autorizado_por=autorizado_por, redondeo=redondeo,
            deposito_envases=deposito, devolucion_envases=dev_envases, propina=propina)
        sale_id, stock_warnings = _registrar_venta(cur, lineas, subtotal, descuento, venta, env_items)
        _registrar_movimientos_envase(cur, sale_id, venta, env_items, devs)
        _cerrar_lineas(con, cur, ticket_id, lineas, parcial)
        con.commit()
        return sale_id, stock_warnings


# --------- Fase AM: dividir por monto ---------

MEDIOS_POR_MONTO = ("efectivo", "credito", "debito", "transferencia")


def partes_iguales(total: int, n: int) -> List[int]:
    """Reparte el total en n partes enteras; los pesos que sobran van a las primeras."""
    total, n = int(total), int(n)
    if n < 2:
        raise ValueError("Dividir por monto necesita al menos 2 pagadores.")
    base, resto = divmod(total, n)
    return [base + (1 if i < resto else 0) for i in range(n)]


def validar_pagos(neto: int, pagos) -> List[Tuple[str, int]]:
    """Pagadores de una venta dividida por monto: [(medio, monto)], minimo 2, cada uno > 0, sin
    fiado ni mixto, y que sumen exacto el neto (subtotal - descuento). ValueError con lo que falta o sobra."""
    from core.utils_format import fmt_money
    if not isinstance(pagos, list) or len(pagos) < 2:
        raise ValueError("Dividir por monto necesita al menos 2 pagadores.")
    out = []
    for p in pagos:
        if not isinstance(p, dict):
            raise ValueError("Pago inválido.")
        medio, monto = p.get("medio"), p.get("monto")
        if medio not in MEDIOS_POR_MONTO:
            raise ValueError("Cada pagador paga con efectivo, crédito, débito o transferencia.")
        if isinstance(monto, bool) or not isinstance(monto, int) or monto <= 0:
            raise ValueError("Cada pagador debe pagar un monto mayor que $0.")
        out.append((medio, monto))
    suma = sum(m for _, m in out)
    if suma < neto:
        raise ValueError(f"Faltan {fmt_money(neto - suma)} para completar el total.")
    if suma > neto:
        raise ValueError(f"Sobran {fmt_money(suma - neto)}: la suma pasa el total.")
    return out


def redondeo_por_monto(pagos: List[Tuple[str, int]]) -> int:
    """Fase AM: solo si todos pagan en efectivo se redondea (legal, siempre), una vez."""
    if all(m == "efectivo" for m, _ in pagos):
        return redondeo_efectivo(sum(x for _, x in pagos))
    return 0


def cobrar_por_monto(
    ticket_id: int,
    pagos: List[Dict[str, Any]],
    expected_total: Optional[int] = None,
    user_id: Optional[int] = None,
    turno_id: Optional[int] = None,
    descuento_tipo: Optional[str] = None,
    descuento_valor: Optional[int] = None,
    descuento_motivo: Optional[str] = None,
    pin_admin: Optional[str] = None,
    propina: Optional[int] = None,
) -> Tuple[int, List[Dict[str, Any]]]:
    """Fase AM: una sola venta por todo el ticket pagada por varios (pay_method='dividido').
    Cada pagador queda en venta_pagos (orden, medio, monto). La suma debe ser exacta al neto;
    todo o nada. Si todos pagan en efectivo, el redondeo legal va una vez sobre el
    total y se suma al ultimo pagador en efectivo (venta_pagos cuadra con sales.total)."""
    user_id, turno_id, autorizado_por = _inicio_cobro(user_id, turno_id, descuento_tipo, pin_admin)
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        _tpm, table_name, lineas, cliente_ticket = _abrir_ticket(cur, ticket_id, None)
        _validar_packs_con_receta(cur, lineas)
        subtotal = sum(ln[8] if len(ln) > 8 and ln[8] is not None else _line_total(int(ln[2]), int(ln[3]), ln[6]) for ln in lineas)
        if expected_total is not None and subtotal != expected_total:
            raise ValueError("El ticket cambió, revisa el total.")
        descuento, motivo = 0, None
        if descuento_tipo is not None:
            descuento = calcular_descuento(subtotal, descuento_tipo, descuento_valor)
            motivo = str(descuento_motivo or "").strip()[:200] or None
        env_items, deposito, dev_envases, devs = _envases_cobro(cur, ticket_id, lineas, False)
        propina = validar_propina(propina)
        neto = subtotal - descuento + deposito - dev_envases + propina  # Fase AS + propina
        if neto <= 0:
            raise ValueError("Con más envases devueltos que lo comprado, solo se puede devolver en efectivo.")
        validos = validar_pagos(neto, pagos)
        redondeo = redondeo_por_monto(validos)
        if redondeo:
            medio, monto = validos[-1]
            validos[-1] = (medio, monto + redondeo)
            if validos[-1][1] <= 0:
                raise ValueError("Con el redondeo, el último pagador quedaría en $0: ajusta los montos.")
        if cliente_ticket is not None:
            c = cur.execute("SELECT activo FROM clientes_fiado WHERE id=?", (int(cliente_ticket),)).fetchone()
            if not c or not c[0]:
                raise ValueError("El cliente no existe o está desactivado.")
        venta = dict(
            total=neto + redondeo, pay_method="dividido", table_name=table_name, user_id=user_id,
            cliente_fiado_id=cliente_ticket,
            turno_id=turno_id, descuento_motivo=motivo, descuento_autorizado_por=autorizado_por,
            redondeo=redondeo, deposito_envases=deposito, devolucion_envases=dev_envases, propina=propina)
        sale_id, warnings = _registrar_venta(cur, lineas, subtotal, descuento, venta, env_items)
        _registrar_movimientos_envase(cur, sale_id, venta, env_items, devs)
        # La propina de cada parte va en proporcion a lo que paga y queda con su medio.
        partes = propinas.repartir(propina, [x for _m, x in validos])
        cur.executemany("INSERT INTO venta_pagos (sale_id, orden, medio, monto, propina) VALUES (?, ?, ?, ?, ?)",
                        [(sale_id, i, m, x, p) for i, ((m, x), p) in enumerate(zip(validos, partes), 1)])
        _cerrar_lineas(con, cur, ticket_id, lineas, False)
        con.commit()
        return sale_id, warnings


def pagos_de_venta(sale_id: int) -> List[Dict[str, Any]]:
    """Pagadores de una venta dividida por monto, en orden ([] en las demas)."""
    with get_conn() as con:
        rows = con.execute("SELECT orden, medio, monto FROM venta_pagos WHERE sale_id=? ORDER BY orden",
                           (int(sale_id),)).fetchall()
    return [{"orden": r[0], "medio": r[1], "monto": r[2]} for r in rows]


def _partes_pago_venta(cur, sale_id, pay_method, total, monto_efectivo, monto_tarjeta):
    """[(medio, monto)] de lo que el cliente pago: efectivo/tarjeta/transferencia.
    Fiado devuelve [] (su plata son los abonos, se tratan aparte)."""
    if pay_method == "efectivo":
        partes = [("efectivo", int(total))]
    elif pay_method in ("credito", "debito"):
        partes = [("tarjeta", int(total))]
    elif pay_method == "transferencia":
        partes = [("transferencia", int(total))]
    elif pay_method == "mixto":
        partes = [("efectivo", int(monto_efectivo or 0)), ("tarjeta", int(monto_tarjeta or 0))]
    elif pay_method == "dividido":
        filas = cur.execute("SELECT medio, SUM(monto) FROM venta_pagos WHERE sale_id=? GROUP BY medio",
                            (int(sale_id),)).fetchall()
        partes = [("tarjeta" if m in ("credito", "debito") else m, int(x)) for m, x in filas]
    else:
        partes = []
    agrupadas = {}
    for medio, monto in partes:
        if monto:
            agrupadas[medio] = agrupadas.get(medio, 0) + monto
    return [(m, x) for m, x in agrupadas.items() if x]


def annul_sale(sale_id: int, user_id: Optional[int] = None, caja: str = "Caja 1",
               caja_id: Optional[str] = None) -> Dict[str, Any]:
    """
    Anula una venta (solo admin):
    - status 'anulada', stock de vuelta (pack: sus componentes), envases revertidos.
    - Plata (QA 0.2.2): si la venta es del turno abierto de esta caja, al
      dejar de contar el cierre ya cuadra y no hace falta movimiento. Si es
      de otro turno (cerrado u otra caja), el reembolso se registra como
      salida en el turno ACTUAL segun el medio (efectivo/tarjeta/
      transferencia), con la venta en el motivo: el cierre cuadra y la
      causa se ve en los movimientos del turno. Sin turno abierto en esta
      caja se bloquea con mensaje: primero hay que abrir uno.
    - Fiada con abonos: solo se devuelve el exceso que dejaria el saldo del
      cliente en negativo, segun el medio de cada abono (del mas nuevo al
      mas viejo), registrado en el turno actual y ligado al cliente, asi
      el saldo nunca queda negativo ni la plata huerfana.

    user_id/caja/caja_id: quien anula y desde que caja (la cliente los manda
    explicitos porque su sesion vive en su maquina).
    Devuelve la venta con "reembolsos": [{medio, monto}] registrados.
    """
    from core.caja_service import _turno_abierto, registrar_reembolso_anulacion
    from core.utils_format import fmt_money

    exigir_escritura()
    uid = session.exigir_admin_de(user_id)["id"]
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")

        row = cur.execute("SELECT status, pay_method, total, turno_id, cliente_fiado_id, "
                          "monto_efectivo, monto_tarjeta, propina FROM sales WHERE id=?", (sale_id,)).fetchone()
        if not row:
            raise ValueError("La venta no existe.")
        status, pay_method, total, turno_venta, cliente_id, monto_ef, monto_tj, propina = row
        if status == 'anulada':
            raise ValueError("La venta ya está anulada.")
        # Fase AF: anular devolveria otra vez el stock y la plata ya devueltos.
        if cur.execute("SELECT 1 FROM devoluciones WHERE sale_id=? LIMIT 1", (sale_id,)).fetchone():
            raise ValueError("La venta tiene devoluciones: no se puede anular. Devuelve lo que queda.")

        turno_actual = _turno_abierto(cur, uid, caja, caja_id)
        reembolsos = []  # (medio, monto, cliente_fiado_id o None, motivo)
        if pay_method == "fiado" and cliente_id is not None:
            from core.fiado_service import _SALDO_SQL
            saldo = int(cur.execute(_SALDO_SQL + " WHERE c.id = ?", (int(cliente_id),)).fetchone()[5] or 0)
            exceso = max(0, int(total) - saldo)  # lo que el saldo quedaria bajo cero
            if exceso:
                if turno_actual is None:
                    raise ValueError(
                        f"Esta venta fiada tiene abonos: hay que devolverle {fmt_money(exceso)} "
                        "al cliente. Abre un turno en esta caja y vuelve a anularla, para que "
                        "el reembolso quede registrado en ese turno.")
                quedan = exceso
                abonos = cur.execute("SELECT monto, medio FROM abonos WHERE cliente_fiado_id=? "
                                     "ORDER BY id DESC", (int(cliente_id),)).fetchall()
                for monto_abono, medio_abono in abonos:
                    if not quedan:
                        break
                    parte = min(quedan, int(monto_abono))
                    reembolsos.append((medio_abono, parte, int(cliente_id),
                                       f"Reembolso de abono por anulación de la venta #{sale_id} fiada"))
                    quedan -= parte
                if quedan:  # datos inconsistentes: igual se devuelve, en efectivo
                    reembolsos.append(("efectivo", quedan, int(cliente_id),
                                       f"Reembolso de abono por anulación de la venta #{sale_id} fiada"))
        elif turno_venta != turno_actual:
            partes = _partes_pago_venta(cur, sale_id, pay_method, total, monto_ef, monto_tj)
            if partes and turno_actual is None:
                raise ValueError(
                    "Esta venta es de un turno ya cerrado: para anularla hay que devolver "
                    f"{fmt_money(sum(x for _m, x in partes))} y registrarlo en el turno actual. "
                    "Abre un turno en esta caja y vuelve a anularla.")
            for medio, monto in partes:
                if monto > 0:
                    reembolsos.append((medio, monto, None,
                                       f"Anulación de la venta #{sale_id} de otro turno: "
                                       f"devolución en {medio}"))
                else:  # total negativo (mas envases devueltos que compra): el cliente devuelve
                    reembolsos.append((medio, monto, None,
                                       f"Anulación de la venta #{sale_id} de otro turno"))

        propina_medio = propinas.por_medio(cur, sale_id, pay_method, propina, monto_ef, monto_tj)
        annulled_at = now_local_str()
        cur.execute("UPDATE sales SET status='anulada', annulled_at=? WHERE id=?",
                    (annulled_at, sale_id))
        for medio, monto, cliente_reemb, motivo in reembolsos:
            if monto > 0:
                registrar_reembolso_anulacion(cur, turno_actual, uid, int(sale_id), monto, medio,
                                              motivo, cliente_fiado_id=cliente_reemb,
                                              propina=propina_medio.get(medio, 0))
            else:
                cur.execute("INSERT INTO movimientos_caja (turno_id, user_id, creado_en, tipo, monto, "
                            "motivo, medio, sale_id, propina) VALUES (?, ?, ?, 'entrada', ?, ?, ?, ?, ?)",
                            (turno_actual, uid, annulled_at, -monto, motivo, medio, int(sale_id),
                             propina_medio.get(medio, 0)))

        common_row = cur.execute("SELECT id FROM products WHERE name='Producto común' LIMIT 1").fetchone()
        common_product_id = common_row[0] if common_row else None
        items = cur.execute("SELECT id, product_id, qty FROM sale_items WHERE sale_id=?",
                            (sale_id,)).fetchall()
        inventario = core_config.inventario_enabled()  # Fase AN: apagado, anular no devuelve stock
        for item_id, product_id, qty in items:
            if not inventario or product_id == common_product_id:
                continue
            if ps.es_pack(product_id, cur):
                # Fase AT: vuelven los componentes (snapshot), no el pack.
                _revertir_componentes_pack(cur, item_id, int(qty), 0, int(qty), uid,
                                           "anulacion_venta", sale_id)
            else:
                mover_stock(cur, product_id, int(qty), "anulacion_venta", uid,
                            ref_tipo="venta", ref_id=sale_id)

        # Fase AS: los envases de la venta se revierten con una fila de anulacion por movimiento (nada se borra).
        cur.execute("""
            INSERT INTO movimientos_envase (sale_id, turno_id, user_id, caja, caja_id, fecha, envase_tipo_id,
                                            operacion, cantidad, deposito_unitario, monto_total)
            SELECT sale_id, turno_id, ?, caja, caja_id, ?, envase_tipo_id, 'anulacion', cantidad,
                   deposito_unitario, monto_total
            FROM movimientos_envase WHERE sale_id=? AND operacion IN ('cobro', 'devolucion_ticket')
        """, (uid, annulled_at, sale_id))

        con.commit()
        r = cur.execute("SELECT id, created_at, subtotal, total, pay_method, status, annulled_at "
                        "FROM sales WHERE id=?", (sale_id,)).fetchone()
        return {
            "id": r[0], "created_at": r[1], "subtotal": r[2], "total": r[3],
            "pay_method": r[4], "status": r[5], "annulled_at": r[6],
            "reembolsos": [{"medio": m, "monto": x} for m, x, _c, _mot in reembolsos if x > 0],
        }


# --------- Consultas de ventas (útil para vistas rápidas o utilidades) ---------

def ventas_del_dia(fecha_iso: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Lista ventas del día por 'created_at' (local). Si se pasa fecha_iso ('YYYY-MM-DD'),
    filtra por ese día; si no, usa la fecha local actual.
    """
    with get_conn() as con:
        cur = con.cursor()
        if fecha_iso:
            cur.execute("""
                SELECT id, created_at, subtotal, total, pay_method, status
                FROM sales
                WHERE DATE(created_at) = DATE(?)
                ORDER BY created_at DESC
            """, (fecha_iso,))
        else:
            cur.execute("""
                SELECT id, created_at, subtotal, total, pay_method, status
                FROM sales
                WHERE DATE(created_at) = DATE('now','localtime')
                ORDER BY created_at DESC
            """)
        rows = cur.fetchall()
        return [{
            "id": r[0],
            "created_at": r[1],
            "subtotal": r[2],
            "total": r[3],
            "pay_method": r[4],
            "status": r[5],
        } for r in rows]


def items_de_venta(sale_id: int) -> List[Dict[str, Any]]:
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            SELECT si.id, COALESCE(si.display_name, p.name), si.qty, si.unit_price, si.line_total, si.sale_mode
            FROM sale_items si
            JOIN products p ON p.id = si.product_id
            WHERE si.sale_id=?
            ORDER BY si.id ASC
        """, (sale_id,))
        rows = cur.fetchall()
        return [{
            "id": r[0],
            "product_name": r[1],
            "qty": r[2],
            "unit_price": r[3],
            "line_total": r[4],
            "sale_mode": r[5],
        } for r in rows]


# --------- Fase AF: devoluciones parciales ---------

MEDIOS_DEVOLUCION = ("efectivo", "tarjeta")


def _proporcional(total: int, parte: int, de: int) -> int:
    """total * parte / de con redondeo comercial (mitad hacia arriba), solo enteros."""
    return (int(total) * int(parte) * 2 + int(de)) // (2 * int(de))


def _lineas_devolvibles(cur, sale_id: int) -> List[Dict[str, Any]]:
    cur.execute("""
        SELECT si.id, COALESCE(si.display_name, p.name), si.qty, si.unit_price,
               si.line_total - COALESCE(si.descuento_linea, 0), si.sale_mode,
               COALESCE(si.gain_per_unit, 0), si.product_id,
               COALESCE((SELECT SUM(di.qty) FROM devolucion_items di WHERE di.sale_item_id = si.id), 0),
               COALESCE((SELECT SUM(di.monto) FROM devolucion_items di WHERE di.sale_item_id = si.id), 0),
               COALESCE((SELECT SUM(di.ganancia) FROM devolucion_items di WHERE di.sale_item_id = si.id), 0),
               COALESCE(si.descuento_linea, 0)
        FROM sale_items si JOIN products p ON p.id = si.product_id
        WHERE si.sale_id=? ORDER BY si.id ASC
    """, (sale_id,))
    return [{
        "id": r[0], "product_name": r[1], "qty": int(r[2]), "unit_price": int(r[3]),
        "line_total": int(r[4]), "sale_mode": r[5], "gain_per_unit": int(r[6]), "product_id": r[7],
        "devuelto": int(r[8]), "monto_devuelto": int(r[9]), "ganancia_devuelta": int(r[10]),
        "devolvible": int(r[2]) - int(r[8]),
        "descuento_linea": int(r[11]),
    } for r in cur.fetchall()]


def detalle_devolucion(sale_id: int) -> Dict[str, Any]:
    """Venta con sus lineas, lo que queda devolvible por linea y el historial de devoluciones."""
    with get_conn() as con:
        cur = con.cursor()
        s = cur.execute("SELECT id, created_at, total, pay_method, status, cliente_fiado_id, propina, "
                        "monto_efectivo, monto_tarjeta FROM sales WHERE id=?", (int(sale_id),)).fetchone()
        if not s:
            raise ValueError("La venta no existe.")
        # Se sugiere devolver por donde entro la plata: tarjeta solo si nada se pago en efectivo.
        # Por transferencia no se registra devolucion: se sugiere efectivo.
        pagado = {m for m, _x in _partes_pago_venta(cur, int(sale_id), s[3], s[2], s[7], s[8])}
        medio_sugerido = "tarjeta" if pagado == {"tarjeta"} else "efectivo"
        lineas = _lineas_devolvibles(cur, int(sale_id))
        devs = cur.execute("""
            SELECT d.id, d.creado_en, d.medio, d.monto_total, d.monto_deuda, d.motivo, u.nombre, d.propina
            FROM devoluciones d LEFT JOIN users u ON u.id = d.user_id
            WHERE d.sale_id=? ORDER BY d.creado_en DESC, d.id DESC
        """, (int(sale_id),)).fetchall()
        historial = []
        for d in devs:
            items = cur.execute("""
                SELECT di.sale_item_id, COALESCE(si.display_name, p.name), di.qty, di.monto, si.sale_mode,
                       di.vuelve_stock
                FROM devolucion_items di JOIN sale_items si ON si.id = di.sale_item_id
                JOIN products p ON p.id = si.product_id
                WHERE di.devolucion_id=? ORDER BY di.id
            """, (d[0],)).fetchall()
            historial.append({
                "id": d[0], "fecha": d[1], "medio": d[2], "monto_total": int(d[3]), "monto_deuda": int(d[4]),
                "motivo": d[5], "usuario": d[6], "propina": int(d[7]),
                "items": [{"sale_item_id": i[0], "product_name": i[1], "qty": int(i[2]), "monto": int(i[3]),
                           "sale_mode": i[4], "vuelve_stock": bool(i[5])} for i in items],
            })
    for ln in lineas:  # datos internos de calculo: no salen del servicio
        for k in ("gain_per_unit", "product_id", "monto_devuelto", "ganancia_devuelta", "descuento_linea"):
            ln.pop(k)
    return {
        "venta": {"id": s[0], "created_at": s[1], "total": int(s[2]), "pay_method": s[3], "status": s[4],
                  "cliente_fiado_id": s[5], "propina": int(s[6])},
        "medio_sugerido": medio_sugerido,
        "lineas": lineas,
        "devoluciones": historial,
    }


def devolver_venta(sale_id: int, lineas: List[Dict[str, Any]], medio: str, motivo: Optional[str] = None,
                   user_id: Optional[int] = None, caja: str = "Caja 1",
                   caja_id: Optional[str] = None) -> Dict[str, Any]:
    """Devolucion parcial (o total) de una venta pagada. Solo admin.

    lineas: [{"sale_item_id", "qty", "vuelve_stock" (opcional, True)}]; qty en unidades o gramos.
    Monto y ganancia de cada linea se reparten en proporcion a la cantidad, acumulados sobre
    lo ya devuelto: la ultima devolucion de la linea cierra exacto en line_total y en su
    ganancia (core.venta_peso.line_profit). En una venta fiada la devolucion rebaja primero la
    deuda del cliente (monto_deuda); solo lo que el cliente ya pago se le reembolsa por `medio`.
    La propina (0.2.9) vuelve en la misma proporcion que los productos, tambien acumulada: devolver
    todo devuelve toda la propina y la suma nunca la supera. monto_total la incluye.
    El turno se deriva de quien devuelve en su caja; sin turno abierto no se devuelve.
    """
    from core.venta_peso import fmt_qty, line_profit

    exigir_escritura()
    user_id = session.exigir_admin_de(user_id)["id"]
    if medio not in MEDIOS_DEVOLUCION:
        raise ValueError("Medio de devolución inválido: efectivo o tarjeta.")
    if not isinstance(lineas, list) or not lineas:
        raise ValueError("Elige al menos una línea y la cantidad a devolver.")
    pedidas: Dict[int, Dict[str, Any]] = {}
    for ln in lineas:
        if not isinstance(ln, dict):
            raise ValueError("Línea de devolución inválida.")
        sid, qty = ln.get("sale_item_id"), ln.get("qty")
        for v in (sid, qty):
            if isinstance(v, bool) or not isinstance(v, int):
                raise ValueError("La línea y la cantidad a devolver deben ser números enteros.")
        if qty <= 0:
            raise ValueError("La cantidad a devolver debe ser mayor que 0.")
        if sid in pedidas:
            raise ValueError("Una línea aparece dos veces en la devolución.")
        pedidas[sid] = {"qty": qty, "vuelve_stock": bool(ln.get("vuelve_stock", True))}
    motivo = str(motivo or "").strip() or None

    with get_conn() as con:
        cur = con.cursor()
        # Lo devolvible y el turno se leen y se escriben sin otra caja entremedio:
        # un cierre de turno concurrente no puede dejar la devolucion en un turno ya cerrado.
        cur.execute("BEGIN IMMEDIATE")
        from core.caja_service import _turno_abierto
        turno_id = _turno_abierto(cur, user_id, caja, caja_id)
        if turno_id is None:
            raise ValueError("No se puede registrar una devolución sin un turno abierto.")
        s = cur.execute("SELECT status, cliente_fiado_id, pay_method, COALESCE(redondeo, 0), "
                        "subtotal - COALESCE(descuento, 0), propina FROM sales WHERE id=?", (int(sale_id),)).fetchone()
        if not s:
            raise ValueError("La venta no existe.")
        status, cliente_id, pay_method, redondeo_venta, neto_lineas, propina_venta = s
        if status == "anulada":
            raise ValueError("La venta está anulada: no se puede devolver.")
        por_id = {ln["id"]: ln for ln in _lineas_devolvibles(cur, int(sale_id))}
        common = cur.execute("SELECT id FROM products WHERE name='Producto común' LIMIT 1").fetchone()
        common_id = common[0] if common else None
        inventario = core_config.inventario_enabled()  # Fase AN: apagado, nada vuelve al stock

        filas, monto_total = [], 0
        for sid, p in pedidas.items():
            ln = por_id.get(sid)
            if ln is None:
                raise ValueError("Esa línea no es de esta venta.")
            if p["qty"] > ln["devolvible"]:
                raise ValueError(f"De «{ln['product_name']}» quedan "
                                 f"{fmt_qty(ln['devolvible'], ln['sale_mode'])} por devolver.")
            acumulado = ln["devuelto"] + p["qty"]
            # Fase AH: line_total ya viene neto del descuento; la ganancia tambien se rebaja.
            ganancia_linea = (line_profit(ln["qty"], ln["unit_price"], ln["gain_per_unit"], ln["sale_mode"],
                                          cobrado=ln["line_total"] + ln["descuento_linea"])
                              - ln["descuento_linea"])
            monto = _proporcional(ln["line_total"], acumulado, ln["qty"]) - ln["monto_devuelto"]
            ganancia = _proporcional(ganancia_linea, acumulado, ln["qty"]) - ln["ganancia_devuelta"]
            # Fase AT: si es un pack, sus componentes son los que vuelven al stock (no el pack).
            es_pack = ps.es_pack(ln["product_id"], cur)
            vuelve = p["vuelve_stock"] and ln["product_id"] != common_id and inventario
            filas.append((sid, p["qty"], monto, ganancia, int(vuelve), ln["product_id"], es_pack,
                          ln["qty"], ln["devuelto"], acumulado))
            monto_total += monto

        # Fase AJ: el redondeo de la venta se devuelve en proporcion a lo devuelto de las lineas,
        # acumulado: cuando ya se devolvio todo, la suma de los redondeos devueltos es exacta.
        # La propina sigue la misma regla.
        redondeo = propina = 0
        if redondeo_venta or propina_venta:
            ya_lineas = cur.execute("SELECT COALESCE(SUM(di.monto), 0) FROM devolucion_items di JOIN devoluciones d "
                                    "ON d.id = di.devolucion_id WHERE d.sale_id=?", (int(sale_id),)).fetchone()[0]
            ya_redondeo, ya_propina = cur.execute(
                "SELECT COALESCE(SUM(redondeo), 0), COALESCE(SUM(propina), 0) FROM devoluciones WHERE sale_id=?",
                (int(sale_id),)).fetchone()
            hasta = int(ya_lineas) + monto_total
            if neto_lineas <= 0:  # venta de $0 en productos: no hay proporcion posible, vuelve entera
                hasta = neto_lineas = 1
            redondeo = _proporcional(redondeo_venta, hasta, neto_lineas) - int(ya_redondeo)
            propina = _proporcional(propina_venta, hasta, neto_lineas) - int(ya_propina)
        monto_total += redondeo + propina

        monto_deuda = 0
        if pay_method == "fiado" and cliente_id is not None:
            from core.fiado_service import _SALDO_SQL
            row = cur.execute(_SALDO_SQL + " WHERE c.id = ?", (int(cliente_id),)).fetchone()
            monto_deuda = max(0, min(monto_total, int(row[5] or 0) if row else 0))

        cur.execute("""
            INSERT INTO devoluciones (sale_id, user_id, turno_id, creado_en, medio, monto_total, monto_deuda, motivo,
                                      redondeo, propina)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (int(sale_id), user_id, turno_id, now_local_str(), medio, monto_total, monto_deuda, motivo, redondeo,
              propina))
        dev_id = cur.lastrowid
        for sid, qty, monto, ganancia, vuelve, product_id, es_pack, ln_qty, devuelto_previo, acumulado in filas:
            cur.execute("INSERT INTO devolucion_items (devolucion_id, sale_item_id, qty, monto, ganancia, vuelve_stock) "
                        "VALUES (?, ?, ?, ?, ?, ?)", (dev_id, sid, qty, monto, ganancia, vuelve))
            if vuelve:
                if es_pack:
                    # Fase AT: vuelven los componentes del pack en proporcion a lo devuelto.
                    _revertir_componentes_pack(cur, sid, ln_qty, devuelto_previo, acumulado, user_id,
                                               "devolucion", dev_id)
                else:
                    mover_stock(cur, product_id, qty, "devolucion", user_id, motivo=motivo, ref_tipo="devolucion",
                                ref_id=dev_id)
        con.commit()
    return {"id": dev_id, "sale_id": int(sale_id), "monto_total": monto_total, "monto_deuda": monto_deuda,
            "reembolso": monto_total - monto_deuda, "medio": medio, "propina": propina}


def ventas_por_rango(desde_iso: str, hasta_iso: str) -> List[Dict[str, Any]]:
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            SELECT id, created_at, subtotal, total, pay_method, status
            FROM sales
            WHERE DATE(created_at) BETWEEN DATE(?) AND DATE(?)
            ORDER BY created_at DESC
        """, (desde_iso, hasta_iso))
        rows = cur.fetchall()
        return [{
            "id": r[0],
            "created_at": r[1],
            "subtotal": r[2],
            "total": r[3],
            "pay_method": r[4],
            "status": r[5],
        } for r in rows]
