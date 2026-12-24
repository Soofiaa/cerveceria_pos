# core/turno_service.py
import json
from datetime import datetime
from typing import List, Dict, Optional, Any
from core.db_manager import get_conn
from core.licencia import exigir_escritura
from core import session
from core import caja_service, propinas

# Parte en efectivo y en tarjeta de cada venta (Fase AC: la mixta aporta a las dos).
# Fase AM: la dividida por monto suma solo desde venta_pagos (sus campos de medio unico quedan NULL).
# Se usan en consultas "FROM sales" sin alias.
SQL_EFECTIVO = ("CASE pay_method WHEN 'efectivo' THEN total "
                "WHEN 'mixto' THEN COALESCE(monto_efectivo, 0) "
                "WHEN 'dividido' THEN (SELECT COALESCE(SUM(vp.monto), 0) FROM venta_pagos vp "
                "WHERE vp.sale_id = sales.id AND vp.medio = 'efectivo') ELSE 0 END")
SQL_TARJETA = ("CASE WHEN pay_method IN ('credito', 'debito') THEN total "
               "WHEN pay_method = 'mixto' THEN COALESCE(monto_tarjeta, 0) "
               "WHEN pay_method = 'dividido' THEN (SELECT COALESCE(SUM(vp.monto), 0) FROM venta_pagos vp "
               "WHERE vp.sale_id = sales.id AND vp.medio IN ('credito', 'debito')) ELSE 0 END")

SQL_TRANSFERENCIA = ("CASE pay_method WHEN 'transferencia' THEN total "
                     "WHEN 'dividido' THEN (SELECT COALESCE(SUM(vp.monto), 0) FROM venta_pagos vp "
                     "WHERE vp.sale_id = sales.id AND vp.medio = 'transferencia') ELSE 0 END")
SQL_FIADO = "CASE pay_method WHEN 'fiado' THEN total ELSE 0 END"


def medios_del_turno(turno_id: int) -> Dict[str, Any]:
    """0.2.9: lo que se informa al cerrar y no pasa por el cajon (el efectivo esperado no lo mira).
    transferencia: ventas menos reembolsos de anulacion. fiado: lo que quedo por cobrar, menos la
    deuda rebajada por devoluciones. abonos_*: abonos de fiado que no fueron en efectivo.
    propinas: ya van dentro de cada medio; se informan aparte porque no son venta."""
    with get_conn() as con:
        cur = con.cursor()
        transferencia, fiado = cur.execute(
            f"SELECT COALESCE(SUM({SQL_TRANSFERENCIA}), 0), COALESCE(SUM({SQL_FIADO}), 0) FROM sales "
            "WHERE turno_id = ? AND status <> 'anulada'", (turno_id,)).fetchone()
        transferencia -= cur.execute("SELECT COALESCE(SUM(monto), 0) FROM movimientos_caja WHERE turno_id=? AND "
                                     "estado='vigente' AND tipo='salida' AND medio='transferencia'",
                                     (turno_id,)).fetchone()[0]
        fiado -= cur.execute("SELECT COALESCE(SUM(monto_deuda), 0) FROM devoluciones WHERE turno_id=?",
                             (turno_id,)).fetchone()[0]
        abonos = dict(cur.execute("SELECT medio, SUM(monto) FROM abonos WHERE turno_id=? GROUP BY medio",
                                  (turno_id,)).fetchall())
        return {"transferencia": int(transferencia), "fiado": int(fiado),
                "abonos_tarjeta": int(abonos.get("tarjeta", 0)),
                "abonos_transferencia": int(abonos.get("transferencia", 0)),
                **propinas.del_turno(cur, turno_id)}


def get_card_total(turno_id: int) -> int:
    """Lo cobrado con tarjeta en el turno (no entra al efectivo esperado; se informa aparte)."""
    with get_conn() as con:
        row = con.execute(f"SELECT SUM({SQL_TARJETA}) FROM sales WHERE turno_id = ? AND status <> 'anulada'",
                          (turno_id,)).fetchone()
    # Menos devoluciones en tarjeta y reembolsos de anulacion en tarjeta
    # registrados en este turno (venta de un turno ya cerrado u otra caja).
    with get_conn() as con:
        reemb = con.execute("SELECT SUM(monto) FROM movimientos_caja WHERE turno_id=? AND estado='vigente' "
                            "AND tipo='salida' AND medio='tarjeta'", (turno_id,)).fetchone()[0]
    return int(row[0] or 0) - _reembolsos(turno_id, "tarjeta") - int(reemb or 0)


def _reembolsos(turno_id: int, medio: str) -> int:
    """Fase AF: lo devuelto al cliente en el turno por ese medio (lo que rebajo deuda no sale de caja)."""
    with get_conn() as con:
        row = con.execute("SELECT SUM(monto_total - monto_deuda) FROM devoluciones WHERE turno_id = ? AND medio = ?",
                          (turno_id, medio)).fetchone()
    return int(row[0] or 0)


def get_open_turn(user_id: int, caja: str = "Caja 1", caja_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Turno abierto de la caja (uno solo): quien cambia de usuario en la misma
    caja lo hereda, aunque lo haya abierto otra persona. Fase AR: una caja
    cliente se identifica por su caja_id (Fase AQ), nunca por el nombre; la
    Caja 1 local tiene caja_id NULL."""
    with get_conn() as con:
        tid = caja_service._turno_abierto(con.cursor(), user_id, caja, caja_id)
        if tid is None:
            return None
        row = con.execute("SELECT id, user_id, caja, fondo_inicial, abierto_en, caja_id FROM turnos WHERE id = ?",
                          (tid,)).fetchone()
    return {"id": row[0], "user_id": row[1], "caja": row[2], "fondo_inicial": row[3], "abierto_en": row[4],
            "caja_id": row[5]}


def open_turn(user_id: int, caja: str, fondo_inicial: int, caja_id: Optional[str] = None) -> int:
    session.exigir_sesion_de(user_id)  # Developer no abre turnos
    exigir_escritura()
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")  # dos aperturas a la vez no dejan dos turnos abiertos
        if caja_service._turno_abierto(cur, user_id, caja, caja_id) is not None:
            raise ValueError("Esta caja ya tiene un turno abierto: se sigue en ese turno.")
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cur.execute("""
            INSERT INTO turnos (user_id, caja, fondo_inicial, abierto_en, caja_id)
            VALUES (?, ?, ?, ?, ?)
        """, (user_id, caja, fondo_inicial, now, caja_id))
        con.commit()
        return cur.lastrowid

def cerrar_turno_propio(user_id: int, efectivo_contado: int, caja: str = "Caja 1",
                        caja_id: Optional[str] = None) -> Dict[str, Any]:
    """Fase AR: cierra el turno abierto de la caja (conteo ciego), lo haya
    abierto quien lo haya abierto; queda registrado quien lo cerro."""
    turno = get_open_turn(user_id, caja, caja_id)
    if not turno:
        raise ValueError("No hay ningún turno abierto en esta caja.")
    return close_turn(turno["id"], efectivo_contado, user_id)


def get_expected_cash(turno_id: int) -> int:
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("SELECT fondo_inicial FROM turnos WHERE id = ?", (turno_id,))
        row = cur.fetchone()
        if not row:
            return 0
        fondo = row[0]

        # Ventas en efectivo (no anuladas); de una mixta solo su parte en efectivo (Fase AC).
        cur.execute(f"SELECT SUM({SQL_EFECTIVO}) FROM sales WHERE turno_id = ? AND status <> 'anulada'",
                    (turno_id,))
        ventas = cur.fetchone()[0] or 0

        # Fase Z: abonos de fiado recibidos en efectivo en este turno (la venta fiada no suma).
        cur.execute("SELECT SUM(monto) FROM abonos WHERE turno_id = ? AND medio = 'efectivo'", (turno_id,))
        ventas += cur.fetchone()[0] or 0
        ventas -= _reembolsos(turno_id, "efectivo")
        # Fase AG: entradas y salidas de caja vigentes (no son ventas, pero mueven el efectivo).
        ventas += caja_service.neto_turno(cur, turno_id)
        # Fase AS: devoluciones solas de envase en efectivo (el deposito de las ventas ya va en su total).
        from core.envase_service import neto_devoluciones_solas_turno
        ventas -= neto_devoluciones_solas_turno(cur, turno_id)

        # Anulaciones en efectivo? El diseño dice "anulaciones en efectivo del turno".
        # En este sistema, status cambia a 'anulada' y queda annulled_at.
        # Si la venta era del turno y se anulo, ya no suma en la query de arriba.
        # Sin embargo, si el diseño dice expresamente "ventas - anulaciones", 
        # tal vez se refiere a ventas que se hicieron Y se anularon en el mismo turno?
        # O ventas de cualquier turno anuladas en ESTE turno?
        # "Esperado = fondo inicial + ventas en efectivo del turno - anulaciones en efectivo del turno."
        # Esto suele significar ventas del turno que siguen vigentes.
        
        return fondo + ventas

def close_turn(turno_id: int, efectivo_contado: int, cerrado_por: int) -> Dict[str, Any]:
    session.exigir_sesion_de(cerrado_por)  # Developer no cierra turnos
    exigir_escritura()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with get_conn() as con:
        cur = con.cursor()
        # Fase AG: el esperado se calcula con la escritura tomada; ninguna venta ni
        # movimiento de caja entra al turno entre el calculo y el cierre.
        cur.execute("BEGIN IMMEDIATE")
        esperado = get_expected_cash(turno_id)
        tarjeta = get_card_total(turno_id)  # Fase AI: queda guardada, el historial no la recalcula
        medios = medios_del_turno(turno_id)
        diferencia = efectivo_contado - esperado
        cur.execute("""
            UPDATE turnos
            SET cerrado_en = ?,
                efectivo_contado = ?,
                efectivo_esperado = ?,
                diferencia = ?,
                cerrado_por = ?,
                tarjeta_total = ?,
                medios_cierre = ?
            WHERE id = ? AND cerrado_en IS NULL
        """, (now, efectivo_contado, esperado, diferencia, cerrado_por, tarjeta, json.dumps(medios), turno_id))
        if cur.rowcount == 0:
            raise ValueError("El turno no existe o ya está cerrado.")
        con.commit()
    
    return {
        "efectivo_esperado": esperado,
        "efectivo_contado": efectivo_contado,
        "diferencia": diferencia,
        "tarjeta": tarjeta,
        **medios,
        "movimientos": caja_service.list_turno(turno_id),
    }

_SELECT_TURNO = """
    SELECT t.id, u.nombre, t.caja, t.fondo_inicial, t.abierto_en, t.cerrado_en,
           t.efectivo_contado, t.efectivo_esperado, t.diferencia, cp.nombre, t.tarjeta_total, t.medios_cierre
    FROM turnos t
    JOIN users u ON u.id = t.user_id
    LEFT JOIN users cp ON cp.id = t.cerrado_por
"""


def _turno_dict(r) -> Dict[str, Any]:
    """Conteo ciego (Fase AI): de un turno abierto solo se informa quien, caja, fondo y apertura;
    nada de esperado, ventas ni dinero hasta que se cierre."""
    d = {"id": r[0], "usuario": r[1], "caja": r[2], "fondo": r[3], "abierto": r[4], "cerrado": r[5],
         "estado": "cerrado" if r[5] else "abierto"}
    if r[5]:
        d.update(contado=r[6], esperado=r[7], diferencia=r[8], cerrado_por=r[9])
    return d


def list_turns(date_from, date_to, user_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """Fase AI: turnos abiertos en el rango (por fecha de apertura), mas nuevos primero. Solo admin."""
    session.exigir_admin_de(user_id)
    with get_conn() as con:
        rows = con.execute(_SELECT_TURNO + " WHERE date(t.abierto_en) BETWEEN ? AND ? "
                           "ORDER BY t.abierto_en DESC, t.id DESC", (str(date_from), str(date_to))).fetchall()
    return [_turno_dict(r) for r in rows]


def detalle_turno(turno_id: int, user_id: Optional[int] = None) -> Dict[str, Any]:
    """Fase AI: lo guardado al cerrar, mas movimientos y devoluciones del turno. Solo admin y solo
    turnos cerrados. El esperado nunca se recalcula: una anulacion posterior no reescribe el cierre."""
    session.exigir_admin_de(user_id)
    with get_conn() as con:
        r = con.execute(_SELECT_TURNO + " WHERE t.id = ?", (int(turno_id),)).fetchone()
        if not r:
            raise ValueError("El turno no existe.")
        if not r[5]:
            raise ValueError("El turno sigue abierto: su detalle se ve recién al cerrarlo.")
        devs = con.execute("SELECT id, sale_id, creado_en, monto_total, monto_deuda, medio, propina FROM devoluciones "
                           "WHERE turno_id = ? ORDER BY id", (int(turno_id),)).fetchall()
    d = _turno_dict(r)
    # Turnos cerrados antes de la Fase AI no guardaron la tarjeta: se calcula hoy y se marca.
    d["tarjeta_calculada"] = r[10] is None
    d["tarjeta"] = get_card_total(int(turno_id)) if r[10] is None else r[10]
    # Igual con los demas medios en los turnos cerrados antes de la 0.2.9.
    d["medios_calculados"] = r[11] is None
    d.update(medios_del_turno(int(turno_id)) if r[11] is None else json.loads(r[11]))
    d["movimientos"] = caja_service.list_turno(int(turno_id))
    d["devoluciones"] = [{"id": x[0], "sale_id": x[1], "fecha": x[2], "monto_total": x[3], "monto_deuda": x[4],
                          "medio": x[5], "propina": x[6]} for x in devs]
    return d

def get_turn_by_id(turno_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("SELECT user_id, caja, cerrado_en FROM turnos WHERE id = ?", (turno_id,))
        row = cur.fetchone()
        if not row: return None
        return {"user_id": row[0], "caja": row[1], "cerrado": bool(row[2])}
