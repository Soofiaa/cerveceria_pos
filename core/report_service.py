from typing import List, Dict, Any, Optional
from core.db_manager import get_conn
from core import session
from core.turno_service import SQL_EFECTIVO, SQL_TARJETA
from core.venta_peso import line_profit, line_total, sql_line_total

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
                   d.estado AS dte_estado, u.nombre AS user_nombre
            FROM sales s
            LEFT JOIN dte_documentos d ON d.sale_id = s.id AND d.tipo_dte = 39
            LEFT JOIN users u ON u.id = s.user_id
            WHERE date(s.created_at) BETWEEN ? AND ?
            ORDER BY datetime(s.created_at) DESC, s.id DESC   -- más nuevas primero
        """, (d1, d2))
        return [
            {"id": r[0], "created_at": r[1], "total": int(r[2] or 0),
             "status": r[3], "annulled_at": r[4], "dte_estado": r[5],
             "user_nombre": r[6]}
            for r in cur.fetchall()
        ]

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

    Solo admin: trae ganancia y margen (SinPermisoError para cajero).
    """
    session.exigir_admin_de(user_id)
    d1, d2 = _to_date_str(date_from), _to_date_str(date_to)

    with get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            SELECT
                si.qty,
                si.unit_price,
                COALESCE(si.gain_per_unit, 0) AS gain_per_unit,
                si.sale_mode
            FROM sales s
            JOIN sale_items si ON si.sale_id = s.id
            JOIN products p ON p.id = si.product_id
            WHERE date(s.created_at) BETWEEN ? AND ?
              AND s.status <> 'anulada'
        """, (d1, d2))

        total_revenue = 0
        total_profit = 0
        margins_sum = 0.0
        margin_count = 0

        for qty, unit_price, gain_per_unit, sale_mode in cur.fetchall():
            qty = int(qty or 0)
            unit_price = int(unit_price or 0)
            gain_per_unit = int(gain_per_unit or 0)

            line_revenue = line_total(qty, unit_price, sale_mode)
            total_revenue += line_revenue

            profit = line_profit(qty, unit_price, gain_per_unit, sale_mode)

            total_profit += profit

            if line_revenue > 0:
                margin = profit / line_revenue
                margins_sum += margin
                margin_count += 1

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

        avg_ticket = round(total_revenue / tickets) if tickets > 0 else 0

        avg_margin = (margins_sum / margin_count) if margin_count > 0 else 0.0

        # Fase AC: efectivo y tarjeta; cada parte de una venta mixta cuenta en su medio.
        cur.execute(f"""
            SELECT IFNULL(SUM({SQL_EFECTIVO}), 0), IFNULL(SUM({SQL_TARJETA}), 0)
            FROM sales
            WHERE date(created_at) BETWEEN ? AND ? AND status <> 'anulada'
        """, (d1, d2))
        efectivo, tarjeta = cur.fetchone()

        # Fase AF: las devoluciones restan en la fecha en que se hacen (no en la de la venta).
        cur.execute("""
            SELECT IFNULL(SUM(d.monto_total), 0),
                   IFNULL((SELECT SUM(di.ganancia) FROM devolucion_items di JOIN devoluciones d2
                           ON d2.id = di.devolucion_id WHERE date(d2.creado_en) BETWEEN ? AND ?), 0),
                   IFNULL(SUM(CASE WHEN d.medio = 'efectivo' THEN d.monto_total - d.monto_deuda END), 0),
                   IFNULL(SUM(CASE WHEN d.medio = 'tarjeta' THEN d.monto_total - d.monto_deuda END), 0)
            FROM devoluciones d WHERE date(d.creado_en) BETWEEN ? AND ?
        """, (d1, d2, d1, d2))
        dev_total, dev_profit, dev_efectivo, dev_tarjeta = cur.fetchone()
        total_revenue -= int(dev_total)
        total_profit -= int(dev_profit)

        return {
            "total": total_revenue,
            "tickets": tickets,
            "avg_ticket": avg_ticket,
            "profit": total_profit,
            "avg_margin": avg_margin,
            "efectivo": int(efectivo) - int(dev_efectivo),
            "tarjeta": int(tarjeta) - int(dev_tarjeta),
            "devoluciones": int(dev_total),
        }


def list_devoluciones(date_from, date_to) -> List[Dict[str, Any]]:
    """Fase AF: devoluciones hechas en el rango, mas nuevas primero (para el CSV)."""
    d1, d2 = _to_date_str(date_from), _to_date_str(date_to)
    with get_conn() as con:
        rows = con.execute("""
            SELECT d.id, d.sale_id, d.creado_en, d.monto_total, d.monto_deuda, d.medio, u.nombre
            FROM devoluciones d LEFT JOIN users u ON u.id = d.user_id
            WHERE date(d.creado_en) BETWEEN ? AND ?
            ORDER BY datetime(d.creado_en) DESC, d.id DESC
        """, (d1, d2)).fetchall()
    return [{"id": r[0], "sale_id": r[1], "created_at": r[2], "monto_total": int(r[3]), "monto_deuda": int(r[4]),
             "medio": r[5], "user_nombre": r[6]} for r in rows]


def top_products(date_from, date_to, limit:int=10) -> List[Dict[str, Any]]:
    """Productos más vendidos por ingreso.

    Fase AE: se agrupa por nombre Y modo de venta (snapshot de la línea), así nunca
    se suman unidades con gramos. En filas 'peso' qty son gramos (la UI muestra kg).
    """
    d1, d2 = _to_date_str(date_from), _to_date_str(date_to)
    with get_conn() as con:
        cur = con.cursor()
        cur.execute(f"""
            SELECT COALESCE(si.display_name, p.name) AS shown_name,
                   si.sale_mode              AS mode,
                   SUM(si.qty)               AS total_qty,
                   SUM({sql_line_total('si')}) AS revenue
            FROM sale_items si
            JOIN sales    s ON s.id = si.sale_id
            JOIN products p ON p.id = si.product_id
            WHERE date(s.created_at) BETWEEN ? AND ?
              AND s.status <> 'anulada'
            GROUP BY shown_name, mode
            ORDER BY revenue DESC
            LIMIT ?
        """, (d1, d2, limit))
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
        cur.execute("""
            SELECT date(created_at) AS d, IFNULL(SUM(total),0) AS t
            FROM sales
            WHERE date(created_at) BETWEEN ? AND ?
              AND status <> 'anulada'
            GROUP BY date(created_at)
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
        cur.execute("""
            SELECT strftime('%H', created_at) AS hh, IFNULL(SUM(total),0)
            FROM sales
            WHERE date(created_at)=?
              AND status <> 'anulada'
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
        cur.execute("""
            SELECT strftime('%Y-%m', created_at) AS ym, IFNULL(SUM(total),0)
            FROM sales
            WHERE date(created_at) BETWEEN ? AND ?
              AND status <> 'anulada'
            GROUP BY ym
            ORDER BY ym ASC
        """, (d1, d2))
        return [{"label": r[0], "total": int(r[1] or 0)} for r in cur.fetchall()]
