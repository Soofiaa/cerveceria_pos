from typing import List, Dict, Any, Optional
from core.db_manager import get_conn
from core import propinas, session
from core.turno_service import SQL_EFECTIVO, SQL_FIADO, SQL_TARJETA, SQL_TRANSFERENCIA
from core.venta_peso import line_profit, sql_line_total

def _to_date_str(d) -> str:
    """Acepta QDate o str y devuelve 'YYYY-MM-DD'."""
    if hasattr(d, "toString"):
        return d.toString("yyyy-MM-dd")
    return str(d)

def list_sales(date_from, date_to) -> List[Dict[str, Any]]:
    d1, d2 = _to_date_str(date_from), _to_date_str(date_to)
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            SELECT s.id, s.created_at, IFNULL(s.total,0), s.status, s.annulled_at,
                   d.estado AS dte_estado, u.nombre AS user_nombre, COALESCE(s.descuento, 0), s.propina
            FROM sales s
            LEFT JOIN dte_documentos d ON d.sale_id = s.id AND d.tipo_dte = 39
            LEFT JOIN users u ON u.id = s.user_id
            WHERE date(s.created_at) BETWEEN ? AND ?
            ORDER BY datetime(s.created_at) DESC, s.id DESC   -- más nuevas primero
        """, (d1, d2))
        return [
            {"id": r[0], "created_at": r[1], "total": int(r[2] or 0),
             "status": r[3], "annulled_at": r[4], "dte_estado": r[5],
             "user_nombre": r[6], "descuento": int(r[7]), "propina": int(r[8])}
            for r in cur.fetchall()
        ]

def detalle_venta(sale_id, user_id: Optional[int] = None) -> Dict[str, Any]:
    """Detalle completo de una venta para Reportes (0.2.13). Solo admin, como summary().

    Lo que la base NO guarda no se inventa: el recibido/vuelto solo se conoce al
    cobrar (boletas.build_receipt lo recibe como argumento), así que van en None
    con recibido_registrado=False. La caja sale del turno de la venta; las ventas
    antiguas sin turno quedan con caja=None (la UI muestra «—»).
    Sin costos ni ganancia por línea: no se pidieron para este detalle.
    """
    session.exigir_admin_de(user_id)
    if isinstance(sale_id, bool) or not isinstance(sale_id, int):
        raise ValueError("La venta no existe.")
    with get_conn() as con:
        cur = con.cursor()
        s = cur.execute("""
            SELECT s.id, s.created_at, s.subtotal, s.total, s.pay_method, s.status, s.annulled_at,
                   COALESCE(s.descuento, 0), s.descuento_motivo, COALESCE(s.propina, 0),
                   COALESCE(s.redondeo, 0), s.monto_efectivo, s.monto_tarjeta,
                   COALESCE(s.deposito_envases, 0), COALESCE(s.devolucion_envases, 0),
                   s.cliente_fiado_id, cf.nombre, u.nombre, s.turno_id, t.caja,
                   d.estado, d.folio
            FROM sales s
            LEFT JOIN clientes_fiado cf ON cf.id = s.cliente_fiado_id
            LEFT JOIN users u ON u.id = s.user_id
            LEFT JOIN turnos t ON t.id = s.turno_id
            LEFT JOIN dte_documentos d ON d.sale_id = s.id AND d.tipo_dte = 39
            WHERE s.id = ?
        """, (sale_id,)).fetchone()
        if not s:
            raise ValueError("La venta no existe.")
        items = cur.execute("""
            SELECT si.id, COALESCE(si.display_name, p.name), si.qty, si.unit_price,
                   si.line_total, si.sale_mode, COALESCE(si.descuento_linea, 0)
            FROM sale_items si JOIN products p ON p.id = si.product_id
            WHERE si.sale_id = ? ORDER BY si.id ASC
        """, (sale_id,)).fetchall()
        pagos = cur.execute("""
            SELECT orden, medio, monto, COALESCE(propina, 0)
            FROM venta_pagos WHERE sale_id = ? ORDER BY orden ASC
        """, (sale_id,)).fetchall()
        devs = cur.execute("""
            SELECT d.id, d.creado_en, d.medio, d.monto_total, d.monto_deuda,
                   d.motivo, COALESCE(d.propina, 0), u.nombre
            FROM devoluciones d LEFT JOIN users u ON u.id = d.user_id
            WHERE d.sale_id = ? ORDER BY d.creado_en DESC, d.id DESC
        """, (sale_id,)).fetchall()
        devoluciones = []
        for d in devs:
            d_items = cur.execute("""
                SELECT di.sale_item_id, COALESCE(si.display_name, p.name), di.qty, di.monto, si.sale_mode
                FROM devolucion_items di
                JOIN sale_items si ON si.id = di.sale_item_id
                JOIN products p ON p.id = si.product_id
                WHERE di.devolucion_id = ? ORDER BY di.id ASC
            """, (d[0],)).fetchall()
            devoluciones.append({
                "id": d[0], "creado_en": d[1], "medio": d[2], "monto_total": int(d[3]),
                "monto_deuda": int(d[4] or 0), "motivo": d[5], "propina": int(d[6]),
                "usuario": d[7],
                "items": [{"sale_item_id": i[0], "product_name": i[1], "qty": int(i[2]),
                           "monto": int(i[3]), "sale_mode": i[4] or "unidad"} for i in d_items],
            })
    return {
        "id": s[0], "created_at": s[1], "subtotal": int(s[2] or 0), "total": int(s[3] or 0),
        "pay_method": s[4], "status": s[5], "annulled_at": s[6],
        "descuento": int(s[7]), "descuento_motivo": s[8], "propina": int(s[9]),
        "redondeo": int(s[10]),
        "monto_efectivo": int(s[11]) if s[11] is not None else None,
        "monto_tarjeta": int(s[12]) if s[12] is not None else None,
        "deposito_envases": int(s[13]), "devolucion_envases": int(s[14]),
        "cliente_fiado_id": s[15], "cliente_fiado_nombre": s[16],
        "user_nombre": s[17], "turno_id": s[18], "caja": s[19],
        "dte_estado": s[20], "dte_folio": s[21],
        "received": None, "change": None, "recibido_registrado": False,
        "items": [{"id": i[0], "product_name": i[1], "qty": int(i[2]),
                   "unit_price": int(i[3]), "line_total": int(i[4]),
                   "sale_mode": i[5] or "unidad", "descuento_linea": int(i[6])} for i in items],
        "pagos": [{"orden": int(p[0]), "medio": p[1], "monto": int(p[2]),
                   "propina": int(p[3])} for p in pagos],
        "devoluciones": devoluciones,
    }


def _devuelto_por_linea(cur, d1, d2) -> Dict[int, Any]:
    """{sale_item_id: (monto, ganancia)} devueltos entre d1 y d2 (fecha de la devolucion)."""
    cur.execute("""
        SELECT di.sale_item_id, SUM(di.monto), SUM(di.ganancia)
        FROM devolucion_items di JOIN devoluciones d ON d.id = di.devolucion_id
        WHERE date(d.creado_en) BETWEEN ? AND ?
        GROUP BY di.sale_item_id
    """, (d1, d2))
    return {r[0]: (int(r[1] or 0), int(r[2] or 0)) for r in cur.fetchall()}


# SQL: (fecha, monto) de ventas vigentes en positivo y devoluciones en negativo, cada una en su fecha.
# Sin la propina ni los depositos de envases, que no son venta: suma lo mismo que «Total vendido».
_MOVIMIENTOS_SQL = """
    SELECT created_at AS f,
           total - propina - COALESCE(deposito_envases, 0) + COALESCE(devolucion_envases, 0) AS t
    FROM sales WHERE status <> 'anulada'
    UNION ALL
    SELECT creado_en AS f, propina - monto_total AS t FROM devoluciones
"""


def summary(date_from, date_to, user_id: Optional[int] = None) -> Dict[str, Any]:
    """
    Resumen de ventas y ganancias en el rango.
    La ganancia de cada línea es SIEMPRE qty * gain_per_unit: no se recalcula con el costo actual.
    Fase AE: en líneas por peso qty son gramos y gain_per_unit es el margen por kilo
    congelado; la ganancia es el total de la línea menos el costo por kilo congelado
    con el mismo redondeo comercial (core.venta_peso.line_profit).
    gain_per_unit queda congelado al cobrar (cobrar_ticket lo escribe y marca gain_frozen = 1);
    las ventas anteriores se congelaron una sola vez en la migración de gain_frozen.
    Así la ganancia histórica no cambia cuando el costo de un producto sube o baja después.

    Cuadre (0.2.9): listado - devoluciones = total + propinas + envases, y efectivo + tarjeta +
    transferencia + fiado suma lo mismo. Los medios incluyen la propina, que se informa aparte.

    Solo admin: trae ganancia y margen (SinPermisoError para cajero).
    """
    session.exigir_admin_de(user_id)
    d1, d2 = _to_date_str(date_from), _to_date_str(date_to)

    with get_conn() as con:
        cur = con.cursor()
        cur.execute(f"""
            SELECT
                si.id,
                si.qty,
                si.unit_price,
                COALESCE(si.gain_per_unit, 0) AS gain_per_unit,
                si.sale_mode,
                COALESCE(si.descuento_linea, 0),
                {sql_line_total('si')}
            FROM sales s
            JOIN sale_items si ON si.sale_id = s.id
            JOIN products p ON p.id = si.product_id
            WHERE date(s.created_at) BETWEEN ? AND ?
              AND s.status <> 'anulada'
        """, (d1, d2))
        vendidas = cur.fetchall()

        # Fase AF: lo devuelto en el rango (por su fecha de devolucion), por linea de venta.
        devuelto = _devuelto_por_linea(cur, d1, d2)

        total_revenue = 0
        total_profit = 0
        margins_sum = 0.0
        margin_count = 0

        for item_id, qty, unit_price, gain_per_unit, sale_mode, desc_linea, cobrado in vendidas:
            qty = int(qty or 0)
            unit_price = int(unit_price or 0)
            gain_per_unit = int(gain_per_unit or 0)
            dev_monto, dev_ganancia = devuelto.pop(item_id, (0, 0))

            # Fase AH: ingreso y ganancia netos del descuento prorrateado de la linea.
            # El granel «por monto» vale lo cobrado, no gramos x precio.
            line_revenue = int(cobrado) - int(desc_linea) - dev_monto
            total_revenue += line_revenue

            profit = (line_profit(qty, unit_price, gain_per_unit, sale_mode, cobrado=cobrado)
                      - int(desc_linea) - dev_ganancia)

            total_profit += profit

            if line_revenue > 0:
                margin = profit / line_revenue
                margins_sum += margin
                margin_count += 1

        # Devoluciones en el rango de lineas vendidas fuera de el: solo restan.
        for dev_monto, dev_ganancia in devuelto.values():
            total_revenue -= dev_monto
            total_profit -= dev_ganancia

        # Fase AJ: el redondeo del efectivo vive en la cabecera, no en las lineas: se suma una vez
        # (ventas vigentes en su fecha, devoluciones en la suya) al ingreso y a la ganancia.
        redondeo = cur.execute("""
            SELECT (SELECT IFNULL(SUM(redondeo), 0) FROM sales
                    WHERE date(created_at) BETWEEN ? AND ? AND status <> 'anulada')
                 - (SELECT IFNULL(SUM(redondeo), 0) FROM devoluciones WHERE date(creado_en) BETWEEN ? AND ?)
        """, (d1, d2, d1, d2)).fetchone()[0]
        total_revenue += int(redondeo)
        total_profit += int(redondeo)

        # Número de ventas distintas en el rango (mismo JOIN/filtro que arriba,
        # pero contando ventas -no líneas de detalle- una sola vez cada una).
        cur.execute("""
            SELECT COUNT(DISTINCT s.id)
            FROM sales s
            JOIN sale_items si ON si.sale_id = s.id
            JOIN products p ON p.id = si.product_id
            WHERE date(s.created_at) BETWEEN ? AND ?
              AND s.status <> 'anulada'
        """, (d1, d2))
        tickets = cur.fetchone()[0] or 0

        avg_ticket = round(total_revenue / tickets) if tickets > 0 else 0  # Fase AF: ya neto de devoluciones

        avg_margin = (margins_sum / margin_count) if margin_count > 0 else 0.0

        # Fase AC: cada parte de una venta mixta o dividida cuenta en su medio.
        cur.execute(f"""
            SELECT IFNULL(SUM({SQL_EFECTIVO}), 0), IFNULL(SUM({SQL_TARJETA}), 0),
                   IFNULL(SUM({SQL_TRANSFERENCIA}), 0), IFNULL(SUM({SQL_FIADO}), 0),
                   IFNULL(SUM(total), 0),
                   IFNULL(SUM(COALESCE(deposito_envases, 0) - COALESCE(devolucion_envases, 0)), 0)
            FROM sales
            WHERE date(created_at) BETWEEN ? AND ? AND status <> 'anulada'
        """, (d1, d2))
        efectivo, tarjeta, transferencia, fiado, listado, envases = cur.fetchone()

        # Fase AH: informativo; "total" ya viene neto, no se resta otra vez.
        descuentos = cur.execute("""
            SELECT IFNULL(SUM(descuento), 0) FROM sales
            WHERE date(created_at) BETWEEN ? AND ? AND status <> 'anulada'
        """, (d1, d2)).fetchone()[0]

        # Fase AF: las devoluciones restan en la fecha en que se hacen (no en la de la venta).
        cur.execute("""
            SELECT IFNULL(SUM(d.monto_total), 0),
                   IFNULL(SUM(CASE WHEN d.medio = 'efectivo' THEN d.monto_total - d.monto_deuda END), 0),
                   IFNULL(SUM(CASE WHEN d.medio = 'tarjeta' THEN d.monto_total - d.monto_deuda END), 0),
                   IFNULL(SUM(d.monto_deuda), 0)
            FROM devoluciones d WHERE date(d.creado_en) BETWEEN ? AND ?
        """, (d1, d2))
        dev_total, dev_efectivo, dev_tarjeta, dev_fiado = cur.fetchone()

        return {
            "total": total_revenue,
            "tickets": tickets,
            "avg_ticket": avg_ticket,
            "profit": total_profit,
            "avg_margin": avg_margin,
            "efectivo": int(efectivo) - int(dev_efectivo),
            "tarjeta": int(tarjeta) - int(dev_tarjeta),
            "devoluciones": int(dev_total),
            "descuentos": int(descuentos),
            "transferencia": int(transferencia),
            "fiado": int(fiado) - int(dev_fiado),
            "listado": int(listado),
            "envases": int(envases),
            # Propina: no es venta ni ganancia. Los medios de arriba ya la incluyen.
            **propinas.del_periodo(cur, d1, d2),
        }


def list_devoluciones(date_from, date_to) -> List[Dict[str, Any]]:
    """Fase AF: devoluciones hechas en el rango, mas nuevas primero (para el CSV)."""
    d1, d2 = _to_date_str(date_from), _to_date_str(date_to)
    with get_conn() as con:
        rows = con.execute("""
            SELECT d.id, d.sale_id, d.creado_en, d.monto_total, d.monto_deuda, d.medio, u.nombre, d.propina
            FROM devoluciones d LEFT JOIN users u ON u.id = d.user_id
            WHERE date(d.creado_en) BETWEEN ? AND ?
            ORDER BY datetime(d.creado_en) DESC, d.id DESC
        """, (d1, d2)).fetchall()
    return [{"id": r[0], "sale_id": r[1], "created_at": r[2], "monto_total": int(r[3]), "monto_deuda": int(r[4]),
             "medio": r[5], "user_nombre": r[6], "propina": int(r[7])} for r in rows]


def top_products(date_from, date_to, limit:int=10) -> List[Dict[str, Any]]:
    """Productos más vendidos por ingreso.

    Fase AE: se agrupa por nombre Y modo de venta (snapshot de la línea), así nunca
    se suman unidades con gramos. En filas 'peso' qty son gramos (la UI muestra kg).
    Fase AJ: es por línea, sin el redondeo del efectivo (es de la venta, no de un producto);
    por eso su suma puede diferir del total del resumen en esos pesos.
    """
    d1, d2 = _to_date_str(date_from), _to_date_str(date_to)
    with get_conn() as con:
        cur = con.cursor()
        # Fase AF: lo devuelto en el rango resta (cantidad y monto) en la fecha de la devolucion,
        # aunque el producto no se haya vendido en el rango.
        cur.execute(f"""
            SELECT shown_name, mode, SUM(q) AS total_qty, SUM(m) AS revenue FROM (
                SELECT COALESCE(si.display_name, p.name) AS shown_name, si.sale_mode AS mode,
                       si.qty AS q, {sql_line_total('si')} - COALESCE(si.descuento_linea, 0) AS m
                FROM sale_items si
                JOIN sales    s ON s.id = si.sale_id
                JOIN products p ON p.id = si.product_id
                WHERE date(s.created_at) BETWEEN ? AND ?
                  AND s.status <> 'anulada'
                UNION ALL
                SELECT COALESCE(si.display_name, p.name), si.sale_mode, -di.qty, -di.monto
                FROM devolucion_items di
                JOIN devoluciones d ON d.id = di.devolucion_id
                JOIN sale_items si ON si.id = di.sale_item_id
                JOIN products p ON p.id = si.product_id
                WHERE date(d.creado_en) BETWEEN ? AND ?
            )
            GROUP BY shown_name, mode
            ORDER BY revenue DESC
            LIMIT ?
        """, (d1, d2, d1, d2, limit))
        return [
            {"name": r[0] or "", "sale_mode": r[1], "qty": int(r[2] or 0), "revenue": int(r[3] or 0)}
            for r in cur.fetchall()
        ]


def daily_totals(date_from, date_to) -> List[Dict[str, Any]]:
    """Totales por día con movimiento en el rango, del más antiguo al más nuevo."""
    d1, d2 = _to_date_str(date_from), _to_date_str(date_to)
    with get_conn() as con:
        filas = con.execute(f"""
            SELECT date(f) AS d, IFNULL(SUM(t),0)
            FROM ({_MOVIMIENTOS_SQL})
            WHERE date(f) BETWEEN ? AND ?
            GROUP BY d
            ORDER BY d
        """, (d1, d2)).fetchall()
    return [{"date": r[0], "total": int(r[1] or 0)} for r in filas]


def hourly_totals(day, hasta=None) -> List[Dict[str, Any]]:
    """Totales por hora de un día, o de todos los días hasta `hasta`. Siempre 0..23, en 0 si no hay ventas."""
    d1 = _to_date_str(day)
    base = {f"{h:02d}": 0 for h in range(24)}
    with get_conn() as con:
        for hh, tot in con.execute(f"""
            SELECT strftime('%H', f) AS hh, IFNULL(SUM(t),0)
            FROM ({_MOVIMIENTOS_SQL})
            WHERE date(f) BETWEEN ? AND ?
            GROUP BY hh
        """, (d1, d1 if hasta is None else _to_date_str(hasta))):
            base[hh] = int(tot or 0)
    return [{"label": k, "total": v} for k, v in base.items()]


def monthly_totals(date_from, date_to) -> List[Dict[str, Any]]:
    """Totales por mes (AAAA-MM) para el rango."""
    d1, d2 = _to_date_str(date_from), _to_date_str(date_to)
    with get_conn() as con:
        filas = con.execute(f"""
            SELECT strftime('%Y-%m', f) AS ym, IFNULL(SUM(t),0)
            FROM ({_MOVIMIENTOS_SQL})
            WHERE date(f) BETWEEN ? AND ?
            GROUP BY ym
            ORDER BY ym
        """, (d1, d2)).fetchall()
    return [{"label": r[0], "total": int(r[1] or 0)} for r in filas]


def horas_y_dias(date_from, date_to, user_id: Optional[int] = None) -> Dict[str, Any]:
    """0.2.19: lo vendido en el rango por hora, por día y por mes. Cada lista suma el «Total vendido» de summary().
    Solo admin, como summary()."""
    session.exigir_admin_de(user_id)
    return {"horas": hourly_totals(date_from, date_to), "dias": daily_totals(date_from, date_to),
            "meses": monthly_totals(date_from, date_to)}
