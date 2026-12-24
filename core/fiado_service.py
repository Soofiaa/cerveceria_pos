# core/fiado_service.py
"""Clientes (Fase Z + notas): deuda/fiados, ventas asociadas y abonos.

Saldo = ventas fiadas no anuladas - abonos - deuda rebajada por devoluciones
+ abonos reembolsados al anular (movimientos_caja con cliente). No se guarda:
se calcula. Anular una venta fiada con abonos devuelve el exceso en el turno
actual segun el medio de cada abono, asi el saldo nunca queda negativo ni
la plata huerfana (QA 0.2.2).
La venta fiada la registra sales_service.cobrar_ticket(pay_method='fiado').
"""
import sqlite3
from typing import Any, Dict, List, Optional

from core import session
from core.db_manager import get_conn
from core.licencia import exigir_escritura
from core.time_utils import now_local_str
from core.utils_format import fmt_money

MEDIOS_ABONO = ("efectivo", "tarjeta")

_SALDO_SQL = """
    SELECT c.id, c.nombre, c.telefono, c.activo, c.notas,
           COALESCE((SELECT SUM(s.total) FROM sales s
                     WHERE s.cliente_fiado_id = c.id AND s.pay_method = 'fiado'
                       AND s.status <> 'anulada'), 0)
         - COALESCE((SELECT SUM(a.monto) FROM abonos a WHERE a.cliente_fiado_id = c.id), 0)
         - COALESCE((SELECT SUM(d.monto_deuda) FROM devoluciones d JOIN sales s ON s.id = d.sale_id
                     WHERE s.cliente_fiado_id = c.id AND s.pay_method = 'fiado'), 0)
         + COALESCE((SELECT SUM(m.monto) FROM movimientos_caja m
                     WHERE m.cliente_fiado_id = c.id AND m.estado = 'vigente'
                       AND m.tipo = 'salida'), 0) AS saldo
    FROM clientes_fiado c
"""


def _cliente(row) -> Dict[str, Any]:
    return {"id": row[0], "nombre": row[1], "telefono": row[2], "activo": bool(row[3]),
            "notas": row[4], "saldo": int(row[5] or 0)}


def _datos_cliente(nombre, telefono, notas):
    nombre = str(nombre or "").strip()
    if not nombre:
        raise ValueError("El nombre del cliente no puede estar vacío.")
    return nombre, (str(telefono or "").strip() or None), (str(notas or "").strip() or None)


def create_cliente(nombre: str, telefono: Optional[str] = None, notas: Optional[str] = None,
                   user_id: Optional[int] = None) -> int:
    """Crear cliente ya no depende de fiados: sirve también para notas e historial.

    user_id: quien opera en una caja cliente (la API no usa la sesion de la Caja 1).
    """
    exigir_escritura()
    session.exigir_sesion_de(user_id)
    nombre, telefono, notas = _datos_cliente(nombre, telefono, notas)
    with get_conn() as con:
        try:
            cur = con.execute("INSERT INTO clientes_fiado (nombre, telefono, notas) VALUES (?, ?, ?)",
                              (nombre, telefono, notas))
            con.commit()
            return cur.lastrowid
        except sqlite3.IntegrityError:
            raise ValueError("Ya existe un cliente con ese nombre.") from None


def update_cliente(cliente_id: int, nombre: str, telefono: Optional[str] = None,
                   notas: Optional[str] = None, user_id: Optional[int] = None) -> Dict[str, Any]:
    """Editar nombre/teléfono/notas (cajero incluido: es operativo). No desactiva.

    user_id: quien opera en una caja cliente (la API no usa la sesion de la Caja 1).
    """
    exigir_escritura()
    session.exigir_sesion_de(user_id)
    nombre, telefono, notas = _datos_cliente(nombre, telefono, notas)
    with get_conn() as con:
        if not con.execute("SELECT 1 FROM clientes_fiado WHERE id=?", (int(cliente_id),)).fetchone():
            raise ValueError("El cliente no existe.")
        try:
            con.execute("UPDATE clientes_fiado SET nombre=?, telefono=?, notas=? WHERE id=?",
                        (nombre, telefono, notas, int(cliente_id)))
            con.commit()
        except sqlite3.IntegrityError:
            raise ValueError("Ya existe un cliente con ese nombre.") from None
    return get_cliente(cliente_id)


def get_cliente(cliente_id: int) -> Optional[Dict[str, Any]]:
    session.exigir_no_developer()
    with get_conn() as con:
        row = con.execute(_SALDO_SQL + " WHERE c.id = ?", (int(cliente_id),)).fetchone()
        return _cliente(row) if row else None


def list_clientes(q: str = "", solo_con_deuda: bool = False) -> List[Dict[str, Any]]:
    """Clientes activos, ordenados por saldo descendente y luego por nombre."""
    session.exigir_no_developer()
    q = str(q or "").strip()
    with get_conn() as con:
        rows = con.execute(
            "SELECT * FROM (" + _SALDO_SQL +
            " WHERE c.activo = 1 AND (c.nombre LIKE ? OR c.telefono LIKE ? OR c.notas LIKE ?)) "
            + ("WHERE saldo > 0 " if solo_con_deuda else "")
            + "ORDER BY saldo DESC, nombre COLLATE NOCASE",
            (f"%{q}%", f"%{q}%", f"%{q}%"),
        ).fetchall()
    return [_cliente(r) for r in rows]


def registrar_abono(cliente_id: int, monto: int, medio: str, user_id: Optional[int] = None,
                    caja: str = "Caja 1", caja_id: Optional[str] = None) -> int:
    """Abono parcial o total. Queda en el turno abierto de la caja; en efectivo es obligatorio."""
    exigir_escritura()
    user_id = session.exigir_sesion_de(user_id)["id"]
    if medio not in MEDIOS_ABONO:
        raise ValueError("Medio de abono inválido: efectivo o tarjeta.")
    if isinstance(monto, bool) or not isinstance(monto, int) or monto <= 0:
        raise ValueError("El monto del abono debe ser un entero mayor que 0.")

    from core import turno_service
    turno = turno_service.get_open_turn(user_id, caja, caja_id)
    if not turno and medio == "efectivo":
        raise ValueError("No se puede recibir un abono en efectivo sin un turno abierto.")
    # Con tarjeta no hace falta turno, pero si hay uno queda en él para que el cierre lo informe.
    turno_id = turno["id"] if turno else None

    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")  # saldo leido y abono escrito sin otra caja entremedio
        row = cur.execute(_SALDO_SQL + " WHERE c.id = ?", (int(cliente_id),)).fetchone()
        if not row:
            raise ValueError("El cliente no existe.")
        saldo = int(row[5] or 0)
        if monto > saldo:
            raise ValueError(f"El abono supera la deuda del cliente (saldo {fmt_money(saldo)}).")
        cur.execute(
            "INSERT INTO abonos (cliente_fiado_id, monto, medio, user_id, turno_id, creado_en) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (int(cliente_id), monto, medio, user_id, turno_id, now_local_str()),
        )
        con.commit()
        return cur.lastrowid


def historial(cliente_id: int) -> Dict[str, Any]:
    session.exigir_no_developer()
    """Cliente con saldo, sus compras fiadas (incluidas anuladas) y sus abonos, mas nuevos primero."""
    cliente = get_cliente(cliente_id)
    if cliente is None:
        raise ValueError("El cliente no existe.")
    with get_conn() as con:
        compras = con.execute("""
            SELECT id, created_at, total, status FROM sales
            WHERE cliente_fiado_id = ? AND pay_method = 'fiado'
            ORDER BY created_at DESC, id DESC
        """, (int(cliente_id),)).fetchall()
        abonos = con.execute("""
            SELECT a.id, a.creado_en, a.monto, a.medio, u.nombre FROM abonos a
            LEFT JOIN users u ON u.id = a.user_id
            WHERE a.cliente_fiado_id = ?
            ORDER BY a.creado_en DESC, a.id DESC
        """, (int(cliente_id),)).fetchall()
        devoluciones = con.execute("""
            SELECT d.id, d.sale_id, d.creado_en, d.monto_total, d.monto_deuda, d.medio, u.nombre
            FROM devoluciones d JOIN sales s ON s.id = d.sale_id
            LEFT JOIN users u ON u.id = d.user_id
            WHERE s.cliente_fiado_id = ? AND s.pay_method = 'fiado'
            ORDER BY d.creado_en DESC, d.id DESC
        """, (int(cliente_id),)).fetchall()
        reembolsos = con.execute("""
            SELECT m.id, m.creado_en, m.monto, m.medio, m.sale_id, u.nombre FROM movimientos_caja m
            LEFT JOIN users u ON u.id = m.user_id
            WHERE m.cliente_fiado_id = ? AND m.estado = 'vigente' AND m.tipo = 'salida'
            ORDER BY m.creado_en DESC, m.id DESC
        """, (int(cliente_id),)).fetchall()
        ventas = con.execute("""
            SELECT id, created_at, total, status, pay_method FROM sales
            WHERE cliente_fiado_id = ?
            ORDER BY created_at DESC, id DESC
            LIMIT 20
        """, (int(cliente_id),)).fetchall()
    return {
        "cliente": cliente,
        "ventas": [{"sale_id": r[0], "fecha": r[1], "total": int(r[2]), "status": r[3],
                    "pay_method": r[4]} for r in ventas],
        "compras": [{"sale_id": r[0], "fecha": r[1], "total": int(r[2]), "status": r[3]} for r in compras],
        "abonos": [{"id": r[0], "fecha": r[1], "monto": int(r[2]), "medio": r[3], "usuario": r[4]}
                   for r in abonos],
        "devoluciones": [{"id": r[0], "sale_id": r[1], "fecha": r[2], "monto": int(r[3]), "monto_deuda": int(r[4]),
                          "medio": r[5], "usuario": r[6]} for r in devoluciones],
        "reembolsos": [{"id": r[0], "fecha": r[1], "monto": int(r[2]), "medio": r[3],
                        "sale_id": r[4], "usuario": r[5]} for r in reembolsos],
    }


def hay_saldos_pendientes() -> bool:
    session.exigir_no_developer()
    """True si algún cliente activo debe plata (para no esconder la pestaña)."""
    return bool(list_clientes(solo_con_deuda=True))
