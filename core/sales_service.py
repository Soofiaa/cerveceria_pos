# core/sales_service.py
from typing import List, Dict, Any, Optional, Tuple
from core.db_manager import get_conn
from core.licencia import exigir_escritura
from core.time_utils import now_local_str
from core import config as core_config
from core import session
from core.venta_peso import line_total as _line_total, sql_line_total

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


def _stock_warnings_for_ticket(cur, ticket_id: int) -> List[Dict[str, Any]]:
    """
    Revisa, usando un cursor ya abierto, qué ítems del ticket dejarían el
    stock del producto en negativo. No modifica nada ni bloquea la venta;
    'Producto común' queda excluido porque no tiene control de stock.
    """
    cur.execute("""
        SELECT p.name, p.stock, i.qty, (p.stock - i.qty) AS resultante, i.sale_mode
        FROM open_ticket_items i
        JOIN products p ON p.id = i.product_id
        WHERE i.ticket_id=? AND p.name != 'Producto común' AND (p.stock - i.qty) < 0
    """, (ticket_id,))
    return [
        {
            "product_name": r[0],
            "stock_actual": r[1],
            "qty": r[2],
            "stock_resultante": r[3],
            "sale_mode": r[4],  # Fase AE: en peso las cantidades van en gramos
        }
        for r in cur.fetchall()
    ]


def stock_warnings_for_ticket(ticket_id: int) -> List[Dict[str, Any]]:
    """
    Versión pública de _stock_warnings_for_ticket, con su propia conexión.
    Pensada para que la UI de cobro (ChargeDialog) la consulte ANTES de que
    el usuario confirme el pago, y así mostrar el aviso de antemano en vez
    de después de haber cobrado. No bloquea la venta en ningún caso.
    """
    with get_conn() as con:
        cur = con.cursor()
        return _stock_warnings_for_ticket(cur, ticket_id)


def cobrar_ticket(
    ticket_id: int, 
    pay_method: Optional[str] = None, 
    expected_total: Optional[int] = None,
    user_id: Optional[int] = None,
    turno_id: Optional[int] = None,
    cliente_fiado_id: Optional[int] = None,
    monto_efectivo: Optional[int] = None,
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
    """
    exigir_escritura()
    user_id = session.exigir_sesion_de(user_id)["id"]
    
    from core import turno_service
    if turno_id is not None:
        turn = turno_service.get_turn_by_id(turno_id)
        if not turn or turn["cerrado"]:
            raise ValueError("El turno no existe o ya está cerrado.")
        if turn["user_id"] != user_id:
            raise ValueError("El turno no pertenece al usuario actual.")
    else:
        turno = turno_service.get_open_turn(user_id, "Caja 1")
        if not turno:
            raise ValueError("No se puede cobrar sin un turno abierto.")
        turno_id = turno["id"]

    if pay_method and pay_method not in PAY_METHODS:
        raise ValueError("Método de pago inválido.")

    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")

        # Obtener ticket
        cur.execute("""
            SELECT id, COALESCE(pay_method,''), COALESCE(pending_total,0), table_name
            FROM open_tickets WHERE id=?
        """, (ticket_id,))
        t = cur.fetchone()
        if not t:
            raise ValueError("Ticket no existe.")
        _, ticket_pay_method, ticket_pending_total, table_name = t

        # Ítems del ticket
        cur.execute("""
            SELECT i.product_id, i.qty, i.unit_price, i.gain_per_unit, i.display_name, i.sale_mode
            FROM open_ticket_items i
            WHERE i.ticket_id=?
        """, (ticket_id,))
        items = cur.fetchall()
        if not items:
            raise ValueError("El ticket no tiene ítems.")

        # Recalcular subtotal
        cur.execute(f"""
            SELECT IFNULL(SUM({sql_line_total()}), 0)
            FROM open_ticket_items
            WHERE ticket_id=?
        """, (ticket_id,))
        subtotal = cur.fetchone()[0] or 0
        total = subtotal

        if expected_total is not None and subtotal != expected_total:
            raise ValueError("El ticket cambió, revisa el total.")

        # Usar método de pago provisto o el del ticket
        final_pay_method = pay_method if pay_method is not None else ticket_pay_method
        if not final_pay_method:
             final_pay_method = "efectivo"

        # Fase Z: el fiado exige un cliente activo; los demas medios no guardan cliente.
        if final_pay_method == "fiado":
            if not core_config.fiados_enabled():
                raise ValueError("Los fiados están desactivados en este local.")
            if cliente_fiado_id is None:
                raise ValueError("Elige o crea un cliente para fiar.")
            cur.execute("SELECT activo FROM clientes_fiado WHERE id=?", (int(cliente_fiado_id),))
            c = cur.fetchone()
            if not c or not c[0]:
                raise ValueError("El cliente de fiado no existe o está desactivado.")
        else:
            cliente_fiado_id = None

        # Fase AC: el mixto guarda las dos partes; los demas medios las dejan NULL.
        monto_tarjeta = None
        if final_pay_method == "mixto":
            monto_efectivo, monto_tarjeta = validar_mixto(total, monto_efectivo)
        else:
            monto_efectivo = None

        # Insertar venta
        created_at = now_local_str()
        cur.execute("""
            INSERT INTO sales (subtotal, total, pay_method, status, created_at, table_name, user_id, turno_id,
                               cliente_fiado_id, monto_efectivo, monto_tarjeta)
            VALUES (?, ?, ?, 'pagada', ?, ?, ?, ?, ?, ?, ?)
        """, (subtotal, total, final_pay_method, created_at, table_name, user_id, turno_id, cliente_fiado_id,
              monto_efectivo, monto_tarjeta))
        sale_id = cur.lastrowid

        # Producto común
        cur.execute("SELECT id FROM products WHERE name='Producto común' LIMIT 1")
        common_row = cur.fetchone()
        common_product_id = common_row[0] if common_row else None

        # Insertar detalle y descontar stock
        stock_warnings = _stock_warnings_for_ticket(cur, ticket_id)

        for (product_id, qty, unit_price, gain_per_unit, display_name, sale_mode) in items:
            qty = int(qty)
            unit_price = int(unit_price)
            gain_per_unit = int(gain_per_unit or 0)
            # Fase AE: en peso qty son gramos y unit_price es por kilo (redondeo comercial).
            line_total = _line_total(qty, unit_price, sale_mode)

            if product_id != common_product_id:
                # Ganancia congelada al cobrar: el costo de hoy, leido en esta misma
                # transaccion. El gain_per_unit del ticket es 0 en productos regulares.
                # En peso es el margen por kilo (precio_kilo - costo_kilo).
                cur.execute("SELECT COALESCE(purchase_price, 0) FROM products WHERE id=?", (product_id,))
                row = cur.fetchone()
                gain_per_unit = unit_price - int(row[0] if row else 0)

            cur.execute("""
                INSERT INTO sale_items (sale_id, product_id, qty, unit_price, line_total, gain_per_unit, display_name,
                                        gain_frozen, sale_mode)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
            """, (sale_id, product_id, qty, unit_price, line_total, gain_per_unit, display_name, sale_mode))

            if product_id != common_product_id:
                cur.execute(
                    "UPDATE products SET stock = stock - ? WHERE id=?",
                    (qty, product_id),
                )

        cur.execute("DELETE FROM open_tickets WHERE id=?", (ticket_id,))
        con.commit()
        return sale_id, stock_warnings


def annul_sale(sale_id: int, user_id: Optional[int] = None) -> Dict[str, Any]:
    """
    Anula una venta:
    - Pasa status a 'anulada' y asigna annulled_at local.
    - Devuelve el stock de cada producto (excepto 'Producto común'). En una
      línea por peso qty son gramos: vuelven los gramos exactos (Fase AE).
    - Lanza ValueError si no existe o ya está anulada.
    - Solo un admin puede anular (SinPermisoError para cajero).

    user_id: quien anula. Si no se pasa, se toma de la sesión local (Caja 1);
    la caja cliente lo manda explícito porque la sesión vive en su máquina.
    """
    exigir_escritura()
    session.exigir_admin_de(user_id)
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")

        cur.execute("SELECT id, status FROM sales WHERE id=?", (sale_id,))
        row = cur.fetchone()
        if not row:
            raise ValueError("La venta no existe.")
        _, status = row
        if status == 'anulada':
            raise ValueError("La venta ya está anulada.")

        annulled_at = now_local_str()
        cur.execute("""
            UPDATE sales
               SET status='anulada',
                   annulled_at=?
             WHERE id=?
        """, (annulled_at, sale_id))

        # ID de producto común
        cur.execute("SELECT id FROM products WHERE name='Producto común' LIMIT 1")
        common_row = cur.fetchone()
        common_product_id = common_row[0] if common_row else None

        # Ítems para devolver stock
        cur.execute("""
            SELECT product_id, qty
            FROM sale_items
            WHERE sale_id=?
        """, (sale_id,))
        items = cur.fetchall()

        for product_id, qty in items:
            if product_id != common_product_id:
                cur.execute("""
                    UPDATE products
                       SET stock = stock + ?
                     WHERE id=?
                """, (int(qty), product_id))

        con.commit()

        # Devolver dict actualizado de la venta
        cur.execute("""
            SELECT id, created_at, subtotal, total, pay_method, status, annulled_at
            FROM sales WHERE id=?
        """, (sale_id,))
        r = cur.fetchone()
        return {
            "id": r[0],
            "created_at": r[1],
            "subtotal": r[2],
            "total": r[3],
            "pay_method": r[4],
            "status": r[5],
            "annulled_at": r[6],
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
