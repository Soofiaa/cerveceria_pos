# core/turno_service.py
from datetime import datetime
from typing import List, Dict, Optional, Any
from core.db_manager import get_conn
from core.licencia import exigir_escritura
from core import session

def get_open_turn(user_id: int, caja: int) -> Optional[Dict[str, Any]]:
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            SELECT id, user_id, caja, fondo_inicial, abierto_en
            FROM turnos
            WHERE user_id = ? AND caja = ? AND cerrado_en IS NULL
        """, (user_id, caja))
        row = cur.fetchone()
        if not row:
            return None
        return {
            "id": row[0],
            "user_id": row[1],
            "caja": row[2],
            "fondo_inicial": row[3],
            "abierto_en": row[4]
        }

def open_turn(user_id: int, caja: int, fondo_inicial: int) -> int:
    exigir_escritura()
    if get_open_turn(user_id, caja):
        raise ValueError("El usuario ya tiene un turno abierto en esta caja.")
    
    with get_conn() as con:
        cur = con.cursor()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cur.execute("""
            INSERT INTO turnos (user_id, caja, fondo_inicial, abierto_en)
            VALUES (?, ?, ?, ?)
        """, (user_id, caja, fondo_inicial, now))
        con.commit()
        return cur.lastrowid

def get_expected_cash(turno_id: int) -> int:
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("SELECT fondo_inicial FROM turnos WHERE id = ?", (turno_id,))
        row = cur.fetchone()
        if not row:
            return 0
        fondo = row[0]

        # Ventas en efectivo (no anuladas)
        cur.execute("""
            SELECT SUM(total) FROM sales
            WHERE turno_id = ? AND pay_method = 'efectivo' AND status <> 'anulada'
        """, (turno_id,))
        ventas = cur.fetchone()[0] or 0

        # Fase Z: abonos de fiado recibidos en efectivo en este turno (la venta fiada no suma).
        cur.execute("SELECT SUM(monto) FROM abonos WHERE turno_id = ? AND medio = 'efectivo'", (turno_id,))
        ventas += cur.fetchone()[0] or 0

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
    exigir_escritura()
    esperado = get_expected_cash(turno_id)
    diferencia = efectivo_contado - esperado
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            UPDATE turnos
            SET cerrado_en = ?,
                efectivo_contado = ?,
                efectivo_esperado = ?,
                diferencia = ?,
                cerrado_por = ?
            WHERE id = ? AND cerrado_en IS NULL
        """, (now, efectivo_contado, esperado, diferencia, cerrado_por, turno_id))
        if cur.rowcount == 0:
            raise ValueError("El turno no existe o ya está cerrado.")
        con.commit()
    
    return {
        "efectivo_esperado": esperado,
        "efectivo_contado": efectivo_contado,
        "diferencia": diferencia
    }

def list_turns() -> List[Dict[str, Any]]:
    session.exigir_admin()
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            SELECT t.id, u.nombre, t.caja, t.fondo_inicial, t.abierto_en, t.cerrado_en,
                   t.efectivo_contado, t.efectivo_esperado, t.diferencia, cp.nombre
            FROM turnos t
            JOIN users u ON u.id = t.user_id
            LEFT JOIN users cp ON cp.id = t.cerrado_por
            ORDER BY t.abierto_en DESC
        """)
        return [
            {
                "id": r[0], "usuario": r[1], "caja": r[2], "fondo": r[3],
                "abierto": r[4], "cerrado": r[5], "contado": r[6],
                "esperado": r[7], "diferencia": r[8], "cerrado_por": r[9]
            }
            for r in cur.fetchall()
        ]

def get_turn_by_id(turno_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("SELECT user_id, caja, cerrado_en FROM turnos WHERE id = ?", (turno_id,))
        row = cur.fetchone()
        if not row: return None
        return {"user_id": row[0], "caja": row[1], "cerrado": bool(row[2])}
