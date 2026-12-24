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
# Sin la propina, que no es venta.
_MOVIMIENTOS_SQL = """
    SELECT created_at AS f, total - propina AS t FROM sales WHERE status <> 'anulada'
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
    """Devuelve totales por día en el rango (orden cronológico asc)."""
    def _to_date_str(d) -> str:
        if hasattr(d, "toString"):
            return d.toString("yyyy-MM-dd")
        return str(d)

    d1, d2 = _to_date_str(date_from), _to_date_str(date_to)
    with get_conn() as con:
        cur = con.cursor()
        cur.execute(f"""
            SELECT date(f) AS d, IFNULL(SUM(t),0) AS t
            FROM ({_MOVIMIENTOS_SQL})
            WHERE date(f) BETWEEN ? AND ?
            GROUP BY date(f)
            ORDER BY d ASC
        """, (d1, d2))
        return [{"date": r[0], "total": int(r[1] or 0)} for r in cur.fetchall()]

def hourly_totals(day) -> List[Dict[str, Any]]:
    """Totales por hora para un día (YYYY-MM-DD). Devuelve 0..23 con huecos en 0 si no hay ventas."""
    d = day.toString("yyyy-MM-dd") if hasattr(day, "toString") else str(day)
    # base vacía 0..23
    base = {f"{h:02d}": 0 for h in range(24)}
    with get_conn() as con:
        cur = con.cursor()
        cur.execute(f"""
            SELECT strftime('%H', f) AS hh, IFNULL(SUM(t),0)
            FROM ({_MOVIMIENTOS_SQL})
            WHERE date(f)=?
            GROUP BY hh
            ORDER BY hh
        """, (d,))
        for hh, tot in cur.fetchall():
            base[hh] = int(tot or 0)
    return [{"label": k, "total": v} for k, v in base.items()]

def monthly_totals(date_from, date_to) -> List[Dict[str, Any]]:
    """Totales por mes (AAAA-MM) para el rango."""
    def _to(d): return d.toString("yyyy-MM-dd") if hasattr(d, "toString") else str(d)
    d1, d2 = _to(date_from), _to(date_to)
    with get_conn() as con:
        cur = con.cursor()
        cur.execute(f"""
            SELECT strftime('%Y-%m', f) AS ym, IFNULL(SUM(t),0)
            FROM ({_MOVIMIENTOS_SQL})
            WHERE date(f) BETWEEN ? AND ?
            GROUP BY ym
            ORDER BY ym ASC
        """, (d1, d2))
        return [{"label": r[0], "total": int(r[1] or 0)} for r in cur.fetchall()]
