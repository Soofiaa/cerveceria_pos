"""Propina por medio de pago (0.2.9). La propina nunca es venta ni ganancia: se informa aparte.

sales.propina es la de la venta entera. En una venta con mas de un medio se reparte segun lo que
paga cada parte, y siempre suma exacto. Lo devuelto queda en devoluciones.propina y, si se anula
una venta de otro turno, en movimientos_caja.propina.
"""

from typing import Any, Dict, List

_MEDIO = {"credito": "tarjeta", "debito": "tarjeta"}


def repartir(propina: int, montos: List[int]) -> List[int]:
    """Propina de cada parte en proporcion a su monto, acumulada (mitad hacia arriba): suma exacta."""
    total = sum(int(m) for m in montos)
    if total <= 0:
        return [0] * (len(montos) - 1) + [int(propina)] if montos else []
    partes, acumulado, ya = [], 0, 0
    for m in montos:
        acumulado += int(m)
        hasta = (2 * int(propina) * acumulado + total) // (2 * total)
        partes.append(hasta - ya)
        ya = hasta
    return partes


def por_medio(cur, sale_id, pay_method, propina, monto_efectivo=None, monto_tarjeta=None) -> Dict[str, int]:
    """{efectivo|tarjeta|transferencia: propina} de una venta."""
    propina = int(propina or 0)
    if not propina:
        return {}
    if pay_method == "mixto":
        ef, tj = repartir(propina, [monto_efectivo or 0, monto_tarjeta or 0])
        partes = [("efectivo", ef), ("tarjeta", tj)]
    elif pay_method == "dividido":
        partes = cur.execute("SELECT medio, propina FROM venta_pagos WHERE sale_id=?", (int(sale_id),)).fetchall()
    else:
        partes = [(pay_method, propina)]
    out: Dict[str, int] = {}
    _sumar(out, partes)
    return out


def _sumar(out, partes, signo=1):
    for medio, monto in partes:
        medio = _MEDIO.get(medio, medio)
        out[medio] = out.get(medio, 0) + signo * int(monto or 0)


def _cerrar(out) -> Dict[str, Any]:
    medios = {m: x for m, x in sorted(out.items()) if x}
    return {"propinas": sum(medios.values()), "propinas_medios": medios}


def _de_ventas(cur, donde, params):
    out: Dict[str, int] = {}
    for fila in cur.execute("SELECT id, pay_method, propina, monto_efectivo, monto_tarjeta FROM sales "
                            f"WHERE propina <> 0 AND status <> 'anulada' AND {donde}", params).fetchall():
        _sumar(out, por_medio(cur, *fila).items())
    return out


def del_turno(cur, turno_id) -> Dict[str, Any]:
    """Propinas del turno: las cobradas menos las devueltas en el (devoluciones y anulaciones de otro turno)."""
    out = _de_ventas(cur, "turno_id = ?", (turno_id,))
    _sumar(out, cur.execute("SELECT medio, propina FROM devoluciones WHERE turno_id=?", (turno_id,)).fetchall(), -1)
    _sumar(out, cur.execute("SELECT medio, propina FROM movimientos_caja WHERE turno_id=? AND estado='vigente'",
                            (turno_id,)).fetchall(), -1)
    return _cerrar(out)


def del_periodo(cur, d1, d2) -> Dict[str, Any]:
    """Propinas del periodo: las de sus ventas vigentes menos las devueltas en esas fechas. Una venta
    anulada desaparece entera de los reportes, asi que su reembolso no resta otra vez."""
    out = _de_ventas(cur, "date(created_at) BETWEEN ? AND ?", (d1, d2))
    _sumar(out, cur.execute("SELECT medio, propina FROM devoluciones WHERE date(creado_en) BETWEEN ? AND ?",
                            (d1, d2)).fetchall(), -1)
    return _cerrar(out)
