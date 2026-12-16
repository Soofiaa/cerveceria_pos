# core/fiado_service.py
"""Fase Z: fiados. Clientes con deuda, ventas fiadas y abonos.

Saldo = ventas fiadas no anuladas - abonos. No se guarda: se calcula, asi
anular una venta fiada rebaja la deuda sin tocar nada mas.
La venta fiada la registra sales_service.cobrar_ticket(pay_method='fiado').
"""
import sqlite3
from typing import Any, Dict, List, Optional

from core import config as core_config
from core import session
from core.db_manager import get_conn
from core.licencia import exigir_escritura
from core.time_utils import now_local_str
from core.utils_format import fmt_money

MEDIOS_ABONO = ("efectivo", "tarjeta")

_SALDO_SQL = """
    SELECT c.id, c.nombre, c.telefono, c.activo,
           COALESCE((SELECT SUM(s.total) FROM sales s
                     WHERE s.cliente_fiado_id = c.id AND s.pay_method = 'fiado'
                       AND s.status <> 'anulada'), 0)
         - COALESCE((SELECT SUM(a.monto) FROM abonos a WHERE a.cliente_fiado_id = c.id), 0)
         - COALESCE((SELECT SUM(d.monto_deuda) FROM devoluciones d JOIN sales s ON s.id = d.sale_id
                     WHERE s.cliente_fiado_id = c.id AND s.pay_method = 'fiado'), 0) AS saldo
    FROM clientes_fiado c
"""


def _cliente(row) -> Dict[str, Any]:
    return {"id": row[0], "nombre": row[1], "telefono": row[2], "activo": bool(row[3]), "saldo": int(row[4] or 0)}


def create_cliente(nombre: str, telefono: Optional[str] = None) -> int:
    exigir_escritura()
    if not core_config.fiados_enabled():
        raise ValueError("Los fiados están desactivados en este local.")
    session.exigir_sesion()
    nombre = str(nombre or "").strip()
    if not nombre:
        raise ValueError("El nombre del cliente no puede estar vacío.")
    telefono = str(telefono or "").strip() or None
    with get_conn() as con:
        try:
            cur = con.execute("INSERT INTO clientes_fiado (nombre, telefono) VALUES (?, ?)", (nombre, telefono))
            con.commit()
            return cur.lastrowid
        except sqlite3.IntegrityError:
            raise ValueError("Ya existe un cliente con ese nombre.") from None


def get_cliente(cliente_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as con:
        row = con.execute(_SALDO_SQL + " WHERE c.id = ?", (int(cliente_id),)).fetchone()
        return _cliente(row) if row else None


def list_clientes(q: str = "", solo_con_deuda: bool = False) -> List[Dict[str, Any]]:
    """Clientes activos, ordenados por saldo descendente y luego por nombre."""
    q = str(q or "").strip()
    with get_conn() as con:
        rows = con.execute(
            "SELECT * FROM (" + _SALDO_SQL + " WHERE c.activo = 1 AND c.nombre LIKE ?) "
            + ("WHERE saldo > 0 " if solo_con_deuda else "")
            + "ORDER BY saldo DESC, nombre COLLATE NOCASE",
            (f"%{q}%",),
        ).fetchall()
    return [_cliente(r) for r in rows]


def registrar_abono(cliente_id: int, monto: int, medio: str, user_id: Optional[int] = None,
                    caja: str = "Caja 1", caja_id: Optional[str] = None) -> int:
    """Abono parcial o total. En efectivo entra al turno abierto de quien lo recibe."""
    exigir_escritura()
    user_id = session.exigir_sesion_de(user_id)["id"]
    if medio not in MEDIOS_ABONO:
        raise ValueError("Medio de abono inválido: efectivo o tarjeta.")
    if isinstance(monto, bool) or not isinstance(monto, int) or monto <= 0:
        raise ValueError("El monto del abono debe ser un entero mayor que 0.")

    turno_id = None
    if medio == "efectivo":
        from core import turno_service
        turno = turno_service.get_open_turn(user_id, caja, caja_id)
        if not turno:
            raise ValueError("No se puede recibir un abono en efectivo sin un turno abierto.")
        turno_id = turno["id"]

    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")  # saldo leido y abono escrito sin otra caja entremedio
        row = cur.execute(_SALDO_SQL + " WHERE c.id = ?", (int(cliente_id),)).fetchone()
        if not row:
            raise ValueError("El cliente no existe.")
        saldo = int(row[4] or 0)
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
    return {
        "cliente": cliente,
        "compras": [{"sale_id": r[0], "fecha": r[1], "total": int(r[2]), "status": r[3]} for r in compras],
        "abonos": [{"id": r[0], "fecha": r[1], "monto": int(r[2]), "medio": r[3], "usuario": r[4]}
                   for r in abonos],
        "devoluciones": [{"id": r[0], "sale_id": r[1], "fecha": r[2], "monto": int(r[3]), "monto_deuda": int(r[4]),
                          "medio": r[5], "usuario": r[6]} for r in devoluciones],
    }


def hay_saldos_pendientes() -> bool:
    """True si algún cliente activo debe plata (para no esconder la pestaña)."""
    return bool(list_clientes(solo_con_deuda=True))
