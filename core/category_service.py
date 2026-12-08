import sqlite3
from typing import List, Dict, Any
from core.db_manager import get_conn
from core.licencia import exigir_escritura
from core import session

def create_category(name: str) -> int:
    exigir_escritura()
    session.exigir_admin()  # Fase W: cajero solo ve productos
    name = (name or "").strip()
    if not name:
        raise ValueError("El nombre de la categoría no puede estar vacío.")
    
    with get_conn() as con:
        cur = con.cursor()
        try:
            cur.execute("INSERT INTO categories (name) VALUES (?)", (name,))
            con.commit()
            return cur.lastrowid
        except sqlite3.IntegrityError:
            raise ValueError("Ya existe una categoría con ese nombre.")


def get_category_id_or_create(name: str) -> int | None:
    """Devuelve el id de la categoría con ese nombre (case-insensitive),
    creándola si no existe."""
    exigir_escritura()
    session.exigir_admin()  # Fase W: cajero solo ve productos
    name = (name or "").strip()
    if not name:
        return None
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("SELECT id FROM categories WHERE name = ? COLLATE NOCASE", (name,))
        r = cur.fetchone()
        if r:
            return r[0]
        try:
            cur.execute("INSERT INTO categories (name) VALUES (?)", (name,))
            con.commit()
            return cur.lastrowid
        except sqlite3.IntegrityError:
            # carrera: alguien la creó entre el SELECT y el INSERT
            cur.execute("SELECT id FROM categories WHERE name = ? COLLATE NOCASE", (name,))
            r = cur.fetchone()
            return r[0] if r else None

def list_categories() -> List[Dict[str, Any]]:
    with get_conn() as con:
        cur = con.cursor()
        # count products with category_id, including NULL handling is not needed as it counts specific
        cur.execute("""
            SELECT c.id, c.name, COUNT(p.id)
            FROM categories c
            LEFT JOIN products p ON c.id = p.category_id
            GROUP BY c.id
            ORDER BY c.name
        """)
        return [{"id": r[0], "name": r[1], "product_count": r[2]} for r in cur.fetchall()]

def rename_category(category_id: int, name: str) -> None:
    exigir_escritura()
    session.exigir_admin()  # Fase W: cajero solo ve productos
    name = (name or "").strip()
    if not name:
        raise ValueError("El nombre de la categoría no puede estar vacío.")
    
    with get_conn() as con:
        try:
            con.execute("UPDATE categories SET name=? WHERE id=?", (name, category_id))
            con.commit()
        except sqlite3.IntegrityError:
            raise ValueError("Ya existe una categoría con ese nombre.")

def delete_category(category_id: int) -> None:
    exigir_escritura()
    session.exigir_admin()  # Fase W: cajero solo ve productos
    # Explícito: no depender de que la FK tenga ON DELETE SET NULL en bases antiguas.
    with get_conn() as con:
        con.execute("UPDATE products SET category_id=NULL WHERE category_id=?", (category_id,))
        con.execute("DELETE FROM categories WHERE id=?", (category_id,))
        con.commit()
