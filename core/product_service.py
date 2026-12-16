# core/product_service.py
import sqlite3
from typing import List, Dict, Optional, Any
from core.db_manager import get_conn
from core.licencia import exigir_escritura
from core import session
from core import config as core_config
from core.venta_peso import norm_sale_mode
from core.compras_service import mover_stock

MSG_BARCODE_DUPLICADO = "Ya existe un producto con ese código de barras."
MOTIVO_ALTA = "Stock inicial al crear el producto"
MOTIVO_EDICION = "Stock editado a mano en el producto"


def _norm_barcode(barcode):
    """Código sin espacios alrededor; vacío -> None (sin código)."""
    barcode = str(barcode).strip() if barcode is not None else ""
    return barcode or None


def create_product(
    name: str,
    sale_price: int,
    purchase_price: int = 0,
    barcode: Optional[str] = None,
    stock: int = 0,
    min_stock: int = 0,
    category_id: Optional[int] = None,
    sale_mode: str = "unidad",
) -> int:
    """Crea un producto. Fase AE: con sale_mode='peso', sale_price y
    purchase_price son por kilo y stock/min_stock van en gramos enteros."""
    exigir_escritura()
    session.exigir_admin()  # Fase W: cajero solo ve productos
    sale_mode = norm_sale_mode(sale_mode)
    if not name or sale_price is None:
        raise ValueError("Nombre y precio de venta son obligatorios.")
    if sale_price < 0 or purchase_price < 0:
        raise ValueError("Los precios no pueden ser negativos.")
    if stock < 0 or min_stock < 0:
        raise ValueError("El stock y la alerta de stock no pueden ser negativos.")
    if not core_config.inventario_enabled():
        stock = min_stock = 0  # Fase AN: sin inventario el producto nuevo parte en 0

    with get_conn() as con:
        cur = con.cursor()
        try:
            cur.execute("""
                INSERT INTO products (name, sale_price, purchase_price, barcode, stock, min_stock, category_id,
                                      sale_mode)
                VALUES (?, ?, ?, ?, 0, ?, ?, ?)
            """, (name.strip(), int(sale_price), int(purchase_price), _norm_barcode(barcode), int(min_stock),
                  category_id, sale_mode))
        except sqlite3.IntegrityError:
            raise ValueError(MSG_BARCODE_DUPLICADO)
        pid = cur.lastrowid
        if int(stock):
            mover_stock(cur, pid, int(stock), "ajuste", session.user_id(), motivo=MOTIVO_ALTA)
        con.commit()
        return pid


def update_product(product_id: int, **fields) -> int:
    exigir_escritura()
    session.exigir_admin()  # Fase W: cajero solo ve productos
    if not fields:
        return 0

    allowed = {"name", "sale_price", "purchase_price", "barcode", "stock", "min_stock", "category_id", "sale_mode",
               "envase_tipo_id", "envase_cantidad"}
    if not core_config.inventario_enabled():
        allowed -= {"stock", "min_stock"}  # Fase AN: se ignoran y quedan los valores guardados
    sets, values = [], []

    for k, v in fields.items():
        if k not in allowed:
            continue
        if k in ("sale_price", "purchase_price", "stock", "min_stock") and v is not None:
            v = int(v)
            if v < 0:
                raise ValueError("Los precios y el stock no pueden ser negativos.")
        if k == "barcode":
            v = _norm_barcode(v)
        if k == "sale_mode":
            v = norm_sale_mode(v)
        sets.append(f"{k}=?")
        values.append(v)

    if not sets:
        return 0

    # Fase AD: el stock no se pisa; la diferencia entra al kardex como ajuste.
    i = sets.index("stock=?") if "stock=?" in sets else None
    nuevo_stock = values[i] if i is not None else None
    if i is not None:
        del sets[i], values[i]

    values.append(product_id)
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        row = cur.execute("SELECT stock FROM products WHERE id=?", (product_id,)).fetchone()
        if row is None:
            return 0
        try:
            if sets:
                cur.execute(f"UPDATE products SET {', '.join(sets)} WHERE id=?", values)
        except sqlite3.IntegrityError:
            raise ValueError(MSG_BARCODE_DUPLICADO)
        if nuevo_stock is not None and nuevo_stock != row[0]:
            mover_stock(cur, product_id, nuevo_stock - row[0], "ajuste", session.user_id(), motivo=MOTIVO_EDICION)
        con.commit()
        return 1


def get_product(product_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            SELECT p.id, p.name, p.sale_price, p.purchase_price, p.barcode, p.stock, p.min_stock, p.is_active, p.category_id, c.name,
                   p.sale_mode, p.foto, p.envase_tipo_id, COALESCE(p.envase_cantidad, 1),
                   COALESCE(t.deposito, 0), t.nombre
            FROM products p
            LEFT JOIN categories c ON p.category_id = c.id
            LEFT JOIN envase_tipos t ON t.id = p.envase_tipo_id
            WHERE p.id=?
        """, (product_id,))
        r = cur.fetchone()
        if not r:
            return None
        return {
            "id": r[0],
            "name": r[1],
            "sale_price": r[2],
            "purchase_price": r[3],
            "barcode": r[4],
            "stock": r[5],
            "min_stock": r[6],
            "is_active": r[7],
            "category_id": r[8],
            "category_name": r[9],
            "sale_mode": r[10],
            "foto": r[11],
            "envase_tipo_id": r[12],
            "envase_cantidad": r[13],
            "envase_deposito": r[14],
            "envase_nombre": r[15],
        }


def list_products(q: str = "", incluir_inactivos: bool = False) -> List[Dict[str, Any]]:
    """
    Lista productos, ordenados por nombre.
    Por defecto solo devuelve productos activos (is_active=1); usa
    incluir_inactivos=True para verlos todos (por ejemplo en reportes
    históricos, donde un producto dado de baja igual debe poder consultarse).
    """
    q = (q or "").strip()
    with get_conn() as con:
        cur = con.cursor()

        where_clauses = []
        params: list = []

        if not incluir_inactivos:
            where_clauses.append("p.is_active=1")

        if q:
            where_clauses.append("(p.name LIKE '%'||?||'%' OR IFNULL(p.barcode,'') LIKE '%'||?||'%')")
            params.extend([q, q])

        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

        cur.execute(f"""
            SELECT p.id, p.name, p.sale_price, p.purchase_price, p.barcode, p.stock, p.min_stock, p.is_active, p.category_id, c.name,
                   p.sale_mode, p.foto, p.envase_tipo_id, COALESCE(p.envase_cantidad, 1), t.nombre
            FROM products p
            LEFT JOIN categories c ON p.category_id = c.id
            LEFT JOIN envase_tipos t ON t.id = p.envase_tipo_id
            {where_sql}
            ORDER BY p.name
        """, params)
        rows = cur.fetchall()
        return [
            {
                "id": r[0],
                "name": r[1],
                "sale_price": r[2],
                "purchase_price": r[3],
                "barcode": r[4],
                "stock": r[5],
                "min_stock": r[6],
                "is_active": r[7],
                "category_id": r[8],
                "category_name": r[9],
                "sale_mode": r[10],
                "foto": r[11],
                "envase_tipo_id": r[12],
                "envase_cantidad": r[13],
                "envase_nombre": r[14],
            }
            for r in rows
        ]


def find_product_by_exact_code_or_name(q: str) -> Optional[Dict[str, Any]]:
    """Busca coincidencia exacta por barcode o por nombre."""
    q = (q or "").strip()
    if not q:
        return None
    with get_conn() as con:
        cur = con.cursor()
        # Primero por barcode
        cur.execute("SELECT id FROM products WHERE barcode=? AND is_active=1", (q,))
        r = cur.fetchone()
        if r:
            return get_product(r[0])
        # Luego por nombre
        cur.execute("SELECT id FROM products WHERE name=? AND is_active=1", (q,))
        r = cur.fetchone()
        if r:
            return get_product(r[0])
    return None


def adjust_stock(product_id: int, delta: int) -> None:
    """Suma 'delta' (puede ser negativo) al stock del producto."""
    exigir_escritura()
    session.exigir_admin()  # Fase W: cajero solo ve productos
    core_config.exigir_inventario()
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        if cur.execute("SELECT 1 FROM products WHERE id=?", (product_id,)).fetchone():
            mover_stock(cur, product_id, int(delta), "ajuste", session.user_id(), motivo="Ajuste de stock")
        con.commit()


def list_low_stock_products() -> List[Dict[str, Any]]:
    """
    Productos activos cuyo stock actual está en o por debajo de su alerta
    mínima. Excluye productos inactivos (dados de baja: no tiene sentido
    alertar por stock de algo que ya no se vende) y 'Producto común'.
    """
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            SELECT id, name, sale_price, purchase_price, barcode, stock, min_stock, is_active, sale_mode
            FROM products
            WHERE stock <= min_stock AND name != 'Producto común' AND is_active=1
            ORDER BY name
        """)
        rows = cur.fetchall()
        return [
            {
                "id": r[0],
                "name": r[1],
                "sale_price": r[2],
                "purchase_price": r[3],
                "barcode": r[4],
                "stock": r[5],
                "min_stock": r[6],
                "is_active": r[7],
                "sale_mode": r[8],
            }
            for r in rows
        ]


def shopping_list() -> List[Dict[str, Any]]:
    """
    Lista de compras para reabastecer productos con stock crítico (bajo o igual a alerta mínima).
    Retorna productos ordenados primero por agotados (menor stock primero), luego por mayor déficit.
    Fase AE: cada fila trae id y sale_mode; en productos por peso stock, min_stock
    y sugerido estan en gramos (la UI los muestra en kg).
    """
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            SELECT name, stock, min_stock, id, sale_mode
            FROM products
            WHERE stock <= min_stock AND name != 'Producto común' AND is_active=1
        """)
        rows = cur.fetchall()

    items = []
    for r in rows:
        name, stock, min_stock = r[0], r[1], r[2]
        agotado = stock <= 0
        sugerido = (2 * min_stock - stock) if min_stock > 0 else None
        items.append({
            "id": r[3],
            "sale_mode": r[4],
            "name": name,
            "stock": stock,
            "min_stock": min_stock,
            "agotado": agotado,
            "sugerido": sugerido,
        })

    def sort_key(x):
        group_index = 0 if x['agotado'] else 1
        if x['agotado']:
            primary_order_value = x['stock']
        else:
            primary_order_value = -(x['min_stock'] - x['stock'])
        return (group_index, primary_order_value, x['name'])

    items.sort(key=sort_key)
    return items


def inventory_snapshot() -> Dict[str, Any]:
    """Foto de solo lectura para el teléfono: faltantes + inventario completo.

    El inventario son los productos activos sin 'Producto común', por nombre de
    categoría (los sin categoría al final) y luego por nombre de producto.
    """
    with get_conn() as con:
        rows = con.execute("""
            SELECT p.id, p.name, p.stock, p.min_stock, p.category_id, c.name, p.sale_mode
            FROM products p
            LEFT JOIN categories c ON p.category_id = c.id
            WHERE p.is_active=1 AND p.name != 'Producto común'
        """).fetchall()
    inventario = [
        {"id": r[0], "name": r[1], "stock": r[2], "min_stock": r[3],
         "category_id": r[4], "category_name": r[5], "sale_mode": r[6]}
        for r in rows
    ]
    inventario.sort(key=lambda p: (
        p["category_name"] is None,
        (p["category_name"] or "").casefold(),
        p["name"].casefold(),
    ))
    return {"faltantes": shopping_list(), "inventario": inventario}



def delete_product(product_id: int):
    """
    Elimina un producto si no está siendo usado.
    - No permite eliminar si tiene ventas registradas.
    - No permite eliminar si está en tickets abiertos.
    """
    exigir_escritura()
    session.exigir_admin()  # Fase W: cajero solo ve productos
    with get_conn() as con:
        cur = con.cursor()

        # ¿Está en tickets abiertos?
        cur.execute("SELECT COUNT(*) FROM open_ticket_items WHERE product_id=?", (product_id,))
        open_count = cur.fetchone()[0] or 0

        # ¿Está en ventas históricas?
        cur.execute("SELECT COUNT(*) FROM sale_items WHERE product_id=?", (product_id,))
        sales_count = cur.fetchone()[0] or 0

        if open_count > 0:
            raise ValueError(
                "El producto está usado en tickets abiertos. "
                "Primero quítalo de esos tickets antes de eliminarlo."
            )

        if sales_count > 0:
            raise ValueError(
                "El producto tiene ventas registradas y no se puede eliminar.\n"
                "Puedes dejar de usarlo o renombrarlo, pero no borrarlo."
            )
        if cur.execute("SELECT 1 FROM compra_items WHERE product_id=? LIMIT 1", (product_id,)).fetchone():
            raise ValueError(
                "El producto tiene compras registradas y no se puede eliminar.\n"
                "Puedes desactivarlo, pero no borrarlo."
            )

        # Sin ventas ni compras, su kardex solo tiene ajustes: se va con el producto.
        cur.execute("DELETE FROM movimientos_stock WHERE product_id=?", (product_id,))
        cur.execute("DELETE FROM products WHERE id=?", (product_id,))
        if cur.rowcount == 0:
            raise ValueError("El producto no existe o ya fue eliminado.")

        con.commit()


def desactivar_producto(product_id: int) -> None:
    """Baja lógica de un producto: marca is_active=0 en vez de borrarlo."""
    exigir_escritura()
    session.exigir_admin()  # Fase W: cajero solo ve productos
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("UPDATE products SET is_active=0 WHERE id=?", (int(product_id),))
        if cur.rowcount == 0:
            raise ValueError("El producto no existe o ya fue eliminado.")
        con.commit()

def reactivar_producto(product_id: int) -> None:
    """Reactivación de un producto: marca is_active=1."""
    exigir_escritura()
    session.exigir_admin()  # Fase W: cajero solo ve productos
    with get_conn() as con:
        cur = con.cursor()
        try:
            cur.execute("UPDATE products SET is_active=1 WHERE id=?", (int(product_id),))
        except sqlite3.IntegrityError:
            # Mientras estuvo inactivo, otro producto activo tomó su código.
            raise ValueError(MSG_BARCODE_DUPLICADO + " Cambia el código de uno de los dos antes de reactivarlo.")
        if cur.rowcount == 0:
            raise ValueError("El producto no existe.")
        con.commit()

