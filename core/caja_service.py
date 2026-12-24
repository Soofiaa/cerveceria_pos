"""Mi POS - Movimientos de caja (Fase AG).

Entradas y salidas de efectivo que no son ventas (sencillo, pago a un
repartidor, retiro). Van al turno abierto de quien las registra: el turno se
deriva del usuario dentro de la transaccion, nunca llega como parametro. El
efectivo esperado del cierre suma las entradas vigentes y resta las salidas
vigentes; no entran a reportes de ventas, ganancia, CSV ni boleta.

Nadie edita ni borra: solo admin anula, y solo mientras el turno siga abierto.
"""

from typing import Any, Dict, List, Optional

from core import session
from core.db_manager import get_conn
from core.licencia import exigir_escritura
from core.time_utils import now_local_str

TIPOS = ("entrada", "salida")

_SELECT = """
    SELECT m.id, m.turno_id, m.creado_en, m.tipo, m.monto, m.motivo, m.estado, u.nombre, a.nombre, m.anulado_en,
           m.medio, m.sale_id, m.cliente_fiado_id
    FROM movimientos_caja m
    LEFT JOIN users u ON u.id = m.user_id
    LEFT JOIN users a ON a.id = m.anulado_por
"""


def _dict(r) -> Dict[str, Any]:
    return {"id": r[0], "turno_id": r[1], "fecha": r[2], "tipo": r[3], "monto": r[4], "motivo": r[5],
            "estado": r[6], "usuario": r[7], "anulado_por": r[8], "anulado_en": r[9],
            "medio": r[10] if len(r) > 10 else "efectivo",
            "sale_id": r[11] if len(r) > 11 else None,
            "cliente_fiado_id": r[12] if len(r) > 12 else None}


def _turno_abierto(cur, user_id: int, caja: str = "Caja 1", caja_id: Optional[str] = None):
    """El turno abierto DE LA CAJA (QA 0.2.2): uno solo por caja, lo hereda quien
    entre despues en la misma caja sin pedir fondo ni abrir otro; cada venta,
    abono o movimiento queda a nombre de quien lo hace (user_id se conserva en
    la firma por compatibilidad, no filtra). Fase AR: una caja cliente se
    identifica por su caja_id (Fase AQ), no por un nombre; la Caja 1 local
    (caja_id NULL) por su nombre. Si una base vieja tuviera dos abiertos en la
    misma caja, manda el mas antiguo y no se abre ninguno mas."""
    if caja_id is not None:
        row = cur.execute("SELECT id FROM turnos WHERE caja_id=? AND cerrado_en IS NULL ORDER BY id LIMIT 1",
                          (caja_id,)).fetchone()
    else:
        row = cur.execute("SELECT id FROM turnos WHERE caja_id IS NULL AND caja=? "
                          "AND cerrado_en IS NULL ORDER BY id LIMIT 1", (caja,)).fetchone()
    return row[0] if row else None


def neto_turno(cur, turno_id: int) -> int:
    """Entradas menos salidas EN EFECTIVO vigentes (lo que suma al efectivo
    esperado). Un reembolso de anulacion en tarjeta/transferencia queda
    registrado en el turno pero no toca el efectivo de la caja."""
    row = cur.execute("SELECT SUM(CASE tipo WHEN 'entrada' THEN monto ELSE -monto END) FROM movimientos_caja "
                      "WHERE turno_id=? AND estado='vigente' AND medio='efectivo'", (turno_id,)).fetchone()
    return int(row[0] or 0)


MEDIOS_REEMBOLSO = ("efectivo", "tarjeta", "transferencia")


def registrar_reembolso_anulacion(cur, turno_id, user_id, sale_id, monto, medio, motivo,
                                  cliente_fiado_id=None, propina=0):
    """Salida del turno actual por anular una venta cuya plata ya no sale de
    ese turno (turno cerrado, otra caja, o abonos de un fiado). Es la causa
    visible en el cierre: motivo con la venta, medio y monto. No se anula
    a mano (anular_movimiento lo rechaza) para no dejar la plata huerfana."""
    if medio not in MEDIOS_REEMBOLSO or int(monto) <= 0:
        raise ValueError("Reembolso de anulación inválido.")
    cur.execute("INSERT INTO movimientos_caja (turno_id, user_id, creado_en, tipo, monto, motivo, "
                "medio, sale_id, cliente_fiado_id, propina) VALUES (?, ?, ?, 'salida', ?, ?, ?, ?, ?, ?)",
                (turno_id, user_id, now_local_str(), int(monto), motivo, medio, sale_id, cliente_fiado_id,
                 int(propina)))
    return cur.lastrowid


def registrar_movimiento(tipo, monto, motivo, user_id: Optional[int] = None, caja: str = "Caja 1",
                         caja_id: Optional[str] = None) -> Dict[str, Any]:
    """Entrada o salida de efectivo en el turno abierto de quien la registra."""
    exigir_escritura()
    uid = session.exigir_sesion_de(user_id)["id"]
    if tipo not in TIPOS:
        raise ValueError("El tipo debe ser entrada o salida.")
    if isinstance(monto, bool) or not isinstance(monto, int) or monto <= 0:
        raise ValueError("El monto debe ser un número entero mayor que 0.")
    motivo = str(motivo or "").strip()
    if not motivo:
        raise ValueError("El motivo es obligatorio.")
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")  # un cierre concurrente no deja el movimiento en un turno cerrado
        turno_id = _turno_abierto(cur, uid, caja, caja_id)
        if turno_id is None:
            raise ValueError("No se puede registrar un movimiento de caja sin un turno abierto.")
        cur.execute("INSERT INTO movimientos_caja (turno_id, user_id, creado_en, tipo, monto, motivo) "
                    "VALUES (?, ?, ?, ?, ?, ?)", (turno_id, uid, now_local_str(), tipo, monto, motivo))
        mov_id = cur.lastrowid
        con.commit()
        return _dict(cur.execute(_SELECT + " WHERE m.id=?", (mov_id,)).fetchone())


def anular_movimiento(mov_id: int, user_id: Optional[int] = None) -> Dict[str, Any]:
    """Solo admin y solo con el turno del movimiento abierto. Queda quien y cuando."""
    exigir_escritura()
    uid = session.exigir_admin_de(user_id)["id"]
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        r = cur.execute("SELECT m.estado, t.cerrado_en, m.sale_id FROM movimientos_caja m "
                        "JOIN turnos t ON t.id = m.turno_id WHERE m.id=?", (int(mov_id),)).fetchone()
        if not r:
            raise ValueError("El movimiento no existe.")
        if r[2] is not None:
            raise ValueError("Ese movimiento es el reembolso de una anulación: no se anula, "
                             "porque la plata ya se devolvió.")
        if r[0] == "anulado":
            raise ValueError("El movimiento ya está anulado.")
        if r[1] is not None:
            raise ValueError("El turno de ese movimiento ya está cerrado: registra un movimiento nuevo "
                             "en el turno actual para corregirlo.")
        cur.execute("UPDATE movimientos_caja SET estado='anulado', anulado_por=?, anulado_en=? WHERE id=?",
                    (uid, now_local_str(), int(mov_id)))
        con.commit()
        return _dict(cur.execute(_SELECT + " WHERE m.id=?", (int(mov_id),)).fetchone())


def list_turno(turno_id: int) -> List[Dict[str, Any]]:
    """Movimientos de un turno en orden (para el cierre y su historial)."""
    with get_conn() as con:
        rows = con.execute(_SELECT + " WHERE m.turno_id=? ORDER BY m.id", (int(turno_id),)).fetchall()
    return [_dict(r) for r in rows]


def list_movimientos(user_id: Optional[int] = None, caja: str = "Caja 1",
                     caja_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Movimientos del turno abierto de quien consulta ([] sin turno)."""
    uid = session.exigir_sesion_de(user_id)["id"]
    with get_conn() as con:
        turno_id = _turno_abierto(con.cursor(), uid, caja, caja_id)
    return list_turno(turno_id) if turno_id is not None else []
