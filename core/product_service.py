# core/product_service.py
import re
import sqlite3
from typing import List, Dict, Optional, Any, Tuple
from core import db_manager
from core.db_manager import get_conn
from core.licencia import exigir_escritura
from core import session
from core import config as core_config
from core.venta_peso import norm_sale_mode
from core.compras_service import mover_stock

MSG_BARCODE_DUPLICADO = "Ya existe un producto con ese código de barras."
MSG_CODIGO_CORTO_DUPLICADO = "Ya existe un producto con ese código corto."
MSG_CODIGO_CORTO_INVALIDO = (
    "El código corto debe tener entre 2 y 8 letras o números, "
    "sin espacios ni tildes. Por ejemplo: HUE.")
MOTIVO_ALTA = "Stock inicial al crear el producto"
MOTIVO_EDICION = "Stock editado a mano en el producto"


def _norm_barcode(barcode):
    """Código sin espacios alrededor; vacío -> None (sin código)."""
    barcode = str(barcode).strip() if barcode is not None else ""
    return barcode or None


def normalizar_codigo_corto(codigo_corto):
    """Código corto guardado sin «#», en mayúsculas; vacío -> None."""
    codigo = str(codigo_corto).strip() if codigo_corto is not None else ""
    if not codigo:
        return None
    if not re.fullmatch(r"[A-Za-z0-9]{2,8}", codigo):
        raise ValueError(MSG_CODIGO_CORTO_INVALIDO)
    return codigo.upper()


def _exigir_codigos_libres(cur, barcode, codigo_corto, excluir_id=None):
    """Ningún código activo puede repetirse, ni cruzado entre campos.

    «HUE» y «hue» son el mismo código. Si el código corto de un producto
    chocara con el código de barras de otro, al escribirlo no se sabría cuál
    agregar; por eso ambos campos comparten el mismo espacio de códigos.
    """
    barcode = _norm_barcode(barcode)
    codigo_corto = normalizar_codigo_corto(codigo_corto)
    if barcode and codigo_corto and barcode.casefold() == codigo_corto.casefold():
        raise ValueError(
            "El código corto no puede ser igual al código de barras del mismo producto.")
    excluir = int(excluir_id or 0)
    if barcode:
        row = cur.execute(
            "SELECT barcode, codigo_corto FROM products WHERE is_active=1 AND id != ? AND "
            "(barcode=? COLLATE NOCASE OR codigo_corto=? COLLATE NOCASE) LIMIT 1",
            (excluir, barcode, barcode)).fetchone()
        if row:
            if row[1] and row[1].casefold() == barcode.casefold() and not (
                    row[0] and row[0].casefold() == barcode.casefold()):
                raise ValueError(
                    "Ese código de barras ya es el código corto de otro producto.")
            raise ValueError(MSG_BARCODE_DUPLICADO)
    if codigo_corto:
        row = cur.execute(
            "SELECT barcode, codigo_corto FROM products WHERE is_active=1 AND id != ? AND "
            "(codigo_corto=? COLLATE NOCASE OR barcode=? COLLATE NOCASE) LIMIT 1",
            (excluir, codigo_corto, codigo_corto)).fetchone()
        if row:
            if row[0] and row[0].casefold() == codigo_corto.casefold() and not (
                    row[1] and row[1].casefold() == codigo_corto.casefold()):
                raise ValueError(
                    "Ese código corto ya es el código de barras de otro producto.")
            raise ValueError(MSG_CODIGO_CORTO_DUPLICADO)


def _exigir_barcode_libre(cur, barcode, excluir_id=None):
    _exigir_codigos_libres(cur, barcode, None, excluir_id=excluir_id)


def create_product(
    name: str,
    sale_price: int,
    purchase_price: int = 0,
    barcode: Optional[str] = None,
    stock: int = 0,
    min_stock: int = 0,
    category_id: Optional[int] = None,
    sale_mode: str = "unidad",
    es_pack: bool = False,
    lleva_inventario: bool = True,
    codigo_corto: Optional[str] = None,
) -> int:
    """Crea un producto. Fase AE: con sale_mode='peso', sale_price y
    purchase_price son por kilo y stock/min_stock van en gramos enteros.
    Fase AT: es_pack lo marca como pack (sin stock propio; sus componentes dan el stock)."""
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

    barcode = _norm_barcode(barcode)
    codigo_corto = normalizar_codigo_corto(codigo_corto)
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        _exigir_codigos_libres(cur, barcode, codigo_corto)
        try:
            cur.execute("""
                INSERT INTO products (name, sale_price, purchase_price, barcode, stock, min_stock, category_id,
                                      sale_mode, es_pack, lleva_inventario, codigo_corto)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (name.strip(), int(sale_price), int(purchase_price), barcode,
                  # Sin inventario el stock inicial queda guardado sin kardex:
                  # al encenderlo parte de ahí.
                  int(stock) if not lleva_inventario else 0,
                  int(min_stock), category_id, sale_mode, 1 if es_pack else 0,
                  1 if lleva_inventario else 0, codigo_corto))
        except sqlite3.IntegrityError:
            raise ValueError(MSG_CODIGO_CORTO_DUPLICADO if codigo_corto else MSG_BARCODE_DUPLICADO)
        pid = cur.lastrowid
        if int(stock) and lleva_inventario:
            mover_stock(cur, pid, int(stock), "ajuste", session.user_id(), motivo=MOTIVO_ALTA)
        con.commit()
        return pid


def update_product(product_id: int, **fields) -> int:
    exigir_escritura()
    session.exigir_admin()  # Fase W: cajero solo ve productos
    if not fields:
        return 0

    allowed = {"name", "sale_price", "purchase_price", "barcode", "stock", "min_stock", "category_id", "sale_mode",
               "envase_tipo_id", "envase_cantidad", "es_pack", "lleva_inventario", "codigo_corto"}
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
        if k == "codigo_corto":
            v = normalizar_codigo_corto(v)
        if k == "sale_mode":
            v = norm_sale_mode(v)
        if k == "lleva_inventario":
            v = 1 if v else 0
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
        row = cur.execute("SELECT stock, es_pack, COALESCE(lleva_inventario, 1), barcode, codigo_corto, is_active "
                          "FROM products WHERE id=?", (product_id,)).fetchone()
        if row is None:
            return 0
        if row[1] or fields.get("es_pack"):
            nuevo_stock = None  # Fase AT: el pack no tiene stock propio
        lleva = fields.get("lleva_inventario", row[2])
        if nuevo_stock is not None and not lleva:
            # Sin inventario el stock editado queda guardado sin kardex.
            sets.append("stock=?")
            values.insert(len(values) - 1, nuevo_stock)
            nuevo_stock = None
        if row[5] and ("barcode=?" in sets or "codigo_corto=?" in sets):
            nuevo_barcode = values[sets.index("barcode=?")] if "barcode=?" in sets else row[3]
            nuevo_corto = values[sets.index("codigo_corto=?")] if "codigo_corto=?" in sets else row[4]
            _exigir_codigos_libres(cur, nuevo_barcode, nuevo_corto, excluir_id=product_id)
        try:
            if sets:
                cur.execute(f"UPDATE products SET {', '.join(sets)} WHERE id=?", values)
        except sqlite3.IntegrityError:
            raise ValueError(MSG_CODIGO_CORTO_DUPLICADO if "codigo_corto=?" in sets else MSG_BARCODE_DUPLICADO)
        if nuevo_stock is not None and nuevo_stock != row[0]:
            mover_stock(cur, product_id, nuevo_stock - row[0], "ajuste", session.user_id(), motivo=MOTIVO_EDICION)
        con.commit()
        return 1


_SQL_PRODUCTO = """
    SELECT p.id, p.name, p.sale_price, p.purchase_price, p.barcode, p.stock, p.min_stock, p.is_active, p.category_id, c.name,
           p.sale_mode, p.foto, p.envase_tipo_id, COALESCE(p.envase_cantidad, 1),
           COALESCE(t.deposito, 0), t.nombre, p.es_pack, COALESCE(p.lleva_inventario, 1), p.codigo_corto
    FROM products p
    LEFT JOIN categories c ON p.category_id = c.id
    LEFT JOIN envase_tipos t ON t.id = p.envase_tipo_id
"""


def _producto(r) -> Dict[str, Any]:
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
        "es_pack": bool(r[16]),
        "lleva_inventario": bool(r[17]),
        "codigo_corto": r[18] if len(r) > 18 else None,
    }


def _productos_por_id(con, ids) -> List[Dict[str, Any]]:
    marcas = ",".join("?" * len(ids))
    por_id = {r[0]: _producto(r)
              for r in con.execute(f"{_SQL_PRODUCTO} WHERE p.id IN ({marcas})", ids)}
    return [por_id[i] for i in ids if i in por_id]


def get_product(product_id: int) -> Optional[Dict[str, Any]]:
    session.exigir_no_developer()
    with get_conn() as con:
        r = con.execute(f"{_SQL_PRODUCTO} WHERE p.id=?", (product_id,)).fetchone()
        return _producto(r) if r else None


def get_products(ids) -> List[Dict[str, Any]]:
    """Varios productos en una sola consulta, en el orden pedido; omite los que no existen."""
    session.exigir_no_developer()
    ids = list(ids)
    if not ids:
        return []
    with get_conn() as con:
        return _productos_por_id(con, ids)


def _where_productos(q, incluir_inactivos, category_id, solo_stock_bajo, excluir_comun):
    where, params = [], []
    if not incluir_inactivos:
        where.append("p.is_active=1")
    if excluir_comun:
        # Sin tildes ni mayúsculas: «Producto comun» también es el común
        # (hallazgo Codex PR #89: se colaba en «Consultar precio»).
        where.append("sin_tildes(p.name) != sin_tildes('Producto común')")
    if category_id == "":
        where.append("p.category_id IS NULL")
    elif category_id is not None:
        where.append("p.category_id=?")
        params.append(int(category_id))
    if solo_stock_bajo:
        where.append("p.min_stock > 0 AND p.stock <= p.min_stock AND p.es_pack=0 "
                     "AND COALESCE(p.lleva_inventario, 1)=1 AND p.name != 'Producto común'")
    q = (q or "").strip()
    if q:
        clausula, q_params = _clausula_busqueda(q)
        where.append(clausula)
        params.extend(q_params)
    return ("WHERE " + " AND ".join(where)) if where else "", params


def _escapar_like(texto):
    return str(texto).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _variantes_token(token):
    """Formas equivalentes de una palabra buscada.

    Además de tildes/mayúsculas, «1500» calza con «1,5» y «1,5» calza con
    «1500»: en el local la misma bebida puede estar escrita de ambas formas.
    """
    base = db_manager.sin_tildes(token).strip()
    variantes = {base, base.replace(",", "."), base.replace(".", ",")}
    m = re.fullmatch(r"(\d+)[,.](\d+)", base)
    if m:
        entero, decimal = m.groups()
        variantes.add(str(int(entero) * 1000 + int(decimal.ljust(3, "0")[:3])))
    if re.fullmatch(r"\d+", base):
        numero = int(base)
        if numero >= 100 and numero % 100 == 0:
            litros = numero / 1000
            texto = f"{litros:.3f}".rstrip("0").rstrip(".")
            variantes.add(texto.replace(".", ","))
            variantes.add(texto)
    return [v for v in variantes if v]


def _clausula_busqueda(q):
    """Todas las palabras deben calzar, en cualquier orden.

    Cada palabra puede calzar en nombre o categoría (sin tildes), como inicio
    del código corto o como inicio del código de barras. Los códigos no se
    buscan por un pedazo del medio: eso traía productos que nada que ver.
    «#hue» es otra cosa: código exacto, primero corto y luego barras.
    """
    q = (q or "").strip()
    if q.startswith("#"):
        codigo = q[1:].strip()
        return ("(p.codigo_corto=? COLLATE NOCASE OR p.barcode=? COLLATE NOCASE)",
                [codigo, codigo])
    clausulas, params = [], []
    for token in q.split():
        partes = []
        for variante in _variantes_token(token):
            patron = "%" + _escapar_like(variante) + "%"
            partes.append("sin_tildes(p.name) LIKE ? ESCAPE '\\'")
            params.append(patron)
            partes.append("sin_tildes(IFNULL(c.name,'')) LIKE ? ESCAPE '\\'")
            params.append(patron)
        limpio = token.strip("#")
        codigo = _escapar_like(limpio) + "%"
        partes.append("IFNULL(p.codigo_corto,'') LIKE ? ESCAPE '\\' COLLATE NOCASE")
        params.append(codigo)
        if len(limpio) >= 3:
            # Con 1-2 caracteres, el inicio del código de barras calza con
            # medio catálogo («Art 01» traía códigos que parten con 01).
            partes.append("IFNULL(p.barcode,'') LIKE ? ESCAPE '\\' COLLATE NOCASE")
            params.append(codigo)
        else:
            partes.append("p.barcode=? COLLATE NOCASE")
            params.append(limpio)
        clausulas.append("(" + " OR ".join(partes) + ")")
    return "(" + " AND ".join(clausulas) + ")", params


def buscar_componentes(q: str = "", excluir_id=None, limit: int = 30) -> Tuple[List[Dict[str, Any]], int]:
    """Productos que pueden ir dentro de un pack, por nombre o codigo: (los primeros `limit`, cuantos hay)."""
    session.exigir_no_developer()
    where_sql, params = _where_productos(q, False, None, False, True)
    where_sql += " AND p.es_pack=0 AND p.id != ?"
    params.append(int(excluir_id or 0))
    with get_conn() as con:
        total = con.execute(
            f"SELECT COUNT(*) FROM products p LEFT JOIN categories c ON p.category_id=c.id {where_sql}",
            params).fetchone()[0]
        filas = con.execute(f"{_SQL_PRODUCTO} {where_sql} ORDER BY p.name LIMIT ?", params + [int(limit)]).fetchall()
    return [_producto(r) for r in filas], total


def count_products(q: str = "", incluir_inactivos: bool = False, category_id=None,
                   solo_stock_bajo: bool = False, excluir_comun: bool = False) -> int:
    """Cuántos productos calzan, sin traerlos (paginación e insignia)."""
    session.exigir_no_developer()
    where_sql, params = _where_productos(q, incluir_inactivos, category_id,
                                         solo_stock_bajo, excluir_comun)
    with get_conn() as con:
        return con.execute(
            f"SELECT COUNT(*) FROM products p LEFT JOIN categories c ON p.category_id=c.id {where_sql}",
            params).fetchone()[0]


def list_products(q: str = "", incluir_inactivos: bool = False, limit=None, offset: int = 0,
                  category_id=None, solo_stock_bajo: bool = False,
                  excluir_comun: bool = False) -> List[Dict[str, Any]]:
    session.exigir_no_developer()
    """
    Lista productos, ordenados por nombre.
    Por defecto solo devuelve productos activos (is_active=1); usa
    incluir_inactivos=True para verlos todos (por ejemplo en reportes
    históricos, donde un producto dado de baja igual debe poder consultarse).
    """
    where_sql, params = _where_productos(q, incluir_inactivos, category_id,
                                         solo_stock_bajo, excluir_comun)
    limite_sql = ""
    if limit is not None:
        limite_sql = " LIMIT ? OFFSET ?"
        params = params + [int(limit), int(offset)]
    with get_conn() as con:
        cur = con.cursor()

        cur.execute(f"""
            SELECT p.id, p.name, p.sale_price, p.purchase_price, p.barcode, p.stock, p.min_stock, p.is_active, p.category_id, c.name,
                   p.sale_mode, p.foto, p.envase_tipo_id, COALESCE(p.envase_cantidad, 1), t.nombre, p.es_pack,
                   COALESCE(p.lleva_inventario, 1), p.codigo_corto
            FROM products p
            LEFT JOIN categories c ON p.category_id = c.id
            LEFT JOIN envase_tipos t ON t.id = p.envase_tipo_id
            {where_sql}
            ORDER BY p.name, p.id
            {limite_sql}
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
                "es_pack": bool(r[15]) if len(r) > 15 else False,
                "lleva_inventario": bool(r[16]) if len(r) > 16 else True,
                "codigo_corto": r[17] if len(r) > 17 else None,
            }
            for r in rows
        ]


def productos_frecuentes(limit=12):
    """Recientes/frecuentes para la venta rápida: los más vendidos en ventas
    reales (no anuladas), desempate por la venta más reciente. Sin historial
    devuelve [] y la grilla no estorba."""
    session.exigir_no_developer()
    with get_conn() as con:
        ids = [r[0] for r in con.execute("""
            SELECT si.product_id
            FROM sale_items si
            JOIN sales s ON s.id = si.sale_id AND s.status != 'anulada'
            JOIN products p ON p.id = si.product_id AND p.is_active = 1
            WHERE LOWER(TRIM(p.name)) != 'producto común'
            GROUP BY si.product_id
            ORDER BY COUNT(*) DESC, MAX(s.id) DESC
            LIMIT ?""", (int(limit),))]
        return _productos_por_id(con, ids)


def find_product_by_exact_code(q: str, excluir_comun: bool = False) -> Optional[Dict[str, Any]]:
    """Código exacto: primero código corto y luego código de barras."""
    session.exigir_no_developer()
    q = (q or "").strip().lstrip("#").strip()
    if not q:
        return None
    comun = " AND sin_tildes(name) != sin_tildes('Producto común')" if excluir_comun else ""
    with get_conn() as con:
        for campo in ("codigo_corto", "barcode"):
            r = con.execute(
                f"SELECT id FROM products WHERE {campo}=? COLLATE NOCASE AND is_active=1{comun}",
                (q,)).fetchone()
            if r:
                return get_product(r[0])
    return None


def find_product_by_exact_code_or_name(q: str) -> Optional[Dict[str, Any]]:
    session.exigir_no_developer()
    """Exacto por código corto, código de barras o nombre, en ese orden."""
    q = (q or "").strip()
    if not q:
        return None
    if q.startswith("#"):
        return find_product_by_exact_code(q)
    producto = find_product_by_exact_code(q)
    if producto:
        return producto
    with get_conn() as con:
        r = con.execute(
            "SELECT id FROM products WHERE sin_tildes(name)=sin_tildes(?) AND is_active=1",
            (q,)).fetchone()
        if r:
            return get_product(r[0])
    return None


def _frecuencias_venta(con, ids, ids_frecuentes=None):
    """Veces vendido por producto; en la copia sin conexión usa la lista guardada."""
    frecuencias = {}
    if ids_frecuentes:
        total = len(ids_frecuentes)
        for i, pid in enumerate(ids_frecuentes):
            frecuencias[int(pid)] = total - i
        return frecuencias
    tablas = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('sales','sale_items')")}
    if tablas != {"sales", "sale_items"} or not ids:
        return frecuencias
    marcas = ",".join("?" * len(ids))
    for pid, veces in con.execute(f"""
            SELECT si.product_id, COUNT(*)
            FROM sale_items si JOIN sales s ON s.id=si.sale_id AND s.status != 'anulada'
            WHERE si.product_id IN ({marcas}) GROUP BY si.product_id""", ids):
        frecuencias[int(pid)] = int(veces)
    return frecuencias


def buscar_productos(q: str = "", limit: int = 12, excluir_comun: bool = True,
                     ids_frecuentes=None) -> Tuple[List[Dict[str, Any]], int]:
    """Búsqueda del POS y de Consultar precio: (primeros `limit`, total).

    Orden: código exacto, código que parte con lo escrito, nombre que parte
    con lo escrito, palabra del nombre que parte con lo escrito, coincidencia
    parcial; desempate por más vendidos y luego nombre. Un pedazo corto de
    código de barras (menos de 4 caracteres) no le gana a un nombre: «780»
    primero muestra «Galletas 780», no todo código que parte con 780.
    """
    session.exigir_no_developer()
    q = (q or "").strip()
    if not q:
        return [], 0
    if q.startswith("#"):
        producto = find_product_by_exact_code(q, excluir_comun=excluir_comun)
        return ([producto], 1) if producto else ([], 0)
    where_sql, params = _where_productos(q, False, None, False, excluir_comun)
    with get_conn() as con:
        filas = con.execute(f"""
            SELECT p.id, p.name, p.barcode, p.codigo_corto, c.name
            FROM products p LEFT JOIN categories c ON p.category_id=c.id
            {where_sql}""", params).fetchall()
        if not filas:
            return [], 0
        frecuencias = _frecuencias_venta(con, [r[0] for r in filas], ids_frecuentes)
        q_norm = db_manager.sin_tildes(q)
        tokens = [db_manager.sin_tildes(t) for t in q.split()]
        variantes = [_variantes_token(t) for t in tokens]

        def relevancia(r):
            _pid, nombre, barcode, corto, _cat = r
            nombre_norm = db_manager.sin_tildes(nombre)
            palabras = re.split(r"[^a-z0-9,]+", nombre_norm)
            if (corto and corto.casefold() == q.casefold()) or \
                    (barcode and barcode.casefold() == q.casefold()):
                return 0
            if corto and corto.casefold().startswith(q.casefold()):
                return 1
            if barcode and len(q) >= 4 and barcode.casefold().startswith(q.casefold()):
                return 1
            if nombre_norm.startswith(q_norm):
                return 2
            def token_es_inicio(variantes_token):
                return any(p.startswith(v) for v in variantes_token for p in palabras if p)
            if variantes and all(token_es_inicio(v) for v in variantes):
                return 3
            if variantes and any(token_es_inicio(v) for v in variantes):
                return 4
            return 5

        filas.sort(key=lambda r: (relevancia(r), -frecuencias.get(r[0], 0),
                                  db_manager.sin_tildes(r[1]), r[0]))
        ids = [r[0] for r in filas[:max(0, int(limit))]]
        return _productos_por_id(con, ids), len(filas)

def list_low_stock_products(limit=None) -> List[Dict[str, Any]]:
    session.exigir_no_developer()
    """
    Productos activos cuyo stock actual está en o por debajo de su alerta
    mínima. Excluye productos inactivos (dados de baja: no tiene sentido
    alertar por stock de algo que ya no se vende) y 'Producto común'.
    """
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            SELECT id, name, sale_price, purchase_price, barcode, stock, min_stock, is_active, sale_mode, codigo_corto
            FROM products
            WHERE min_stock > 0 AND stock <= min_stock AND name != 'Producto común' AND is_active=1 AND es_pack=0
              AND COALESCE(lleva_inventario, 1)=1
            ORDER BY name
            {limite}
        """.format(limite="LIMIT ?" if limit is not None else ""),
            (int(limit),) if limit is not None else ())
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
                "codigo_corto": r[9] if len(r) > 9 else None,
            }
            for r in rows
        ]


def resumen_stock_bajo() -> Dict[str, Any]:
    """Insignia y aviso sin traer todos los bajos: conteo, si hay agotados
    y hasta 5 nombres, en una pasada SQL acotada."""
    session.exigir_no_developer()
    with get_conn() as con:
        n, critico = con.execute("""
            SELECT COUNT(*), COALESCE(SUM(stock <= 0), 0) FROM products
            WHERE min_stock > 0 AND stock <= min_stock AND name != 'Producto común' AND is_active=1
              AND es_pack=0 AND COALESCE(lleva_inventario, 1)=1
        """).fetchone()
        nombres = [r[0] for r in con.execute("""
            SELECT name FROM products
            WHERE min_stock > 0 AND stock <= min_stock AND name != 'Producto común' AND is_active=1
              AND es_pack=0 AND COALESCE(lleva_inventario, 1)=1
            ORDER BY name LIMIT 5
        """).fetchall()]
    return {"n": int(n), "critico": bool(critico), "nombres": nombres}


def shopping_list(limit=None) -> List[Dict[str, Any]]:
    session.exigir_no_developer()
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
            WHERE min_stock > 0 AND stock <= min_stock AND name != 'Producto común' AND is_active=1 AND es_pack=0
              AND COALESCE(lleva_inventario, 1)=1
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
    return items[:int(limit)] if limit is not None else items


def inventory_snapshot() -> Dict[str, Any]:
    session.exigir_no_developer()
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
              AND COALESCE(p.lleva_inventario, 1)=1 AND p.es_pack=0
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
        cur.execute("BEGIN IMMEDIATE")
        row = cur.execute("SELECT barcode, codigo_corto FROM products WHERE id=?",
                          (int(product_id),)).fetchone()
        if row is None:
            raise ValueError("El producto no existe.")
        try:
            _exigir_codigos_libres(cur, row[0], row[1], excluir_id=product_id)
        except ValueError as e:
            raise ValueError(str(e) + " Cambia el código de uno de los dos antes de reactivarlo.")
        try:
            cur.execute("UPDATE products SET is_active=1 WHERE id=?", (int(product_id),))
        except sqlite3.IntegrityError:
            raise ValueError(MSG_BARCODE_DUPLICADO + " Cambia el código de uno de los dos antes de reactivarlo.")
        con.commit()




# ========== Fase AT: packs y productos compuestos ==========
# El pack es un producto con precio propio y sin stock propio: su receta (pack_componentes)
# dice cuantas unidades (o gramos, si el componente es por peso) lleva de cada producto.

def _entero(valor, campo, minimo=1):
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ValueError(f"{campo} debe ser un número entero.")
    if valor < minimo:
        raise ValueError(f"{campo} debe ser al menos {minimo}.")
    return valor


def _con_o_nueva(con, fn):
    """Usa la conexion/cursor de la transaccion en curso, o abre una propia."""
    if con is not None:
        return fn(con)
    with get_conn() as c:
        return fn(c)


def es_pack(product_id: int, con=None) -> bool:
    """True si el producto está marcado como pack."""
    r = _con_o_nueva(con, lambda c: c.execute(
        "SELECT es_pack FROM products WHERE id=?", (int(product_id),)).fetchone())
    return bool(r and r[0])


def marcar_pack(product_id: int, es_pack: bool = True, user_id=None) -> None:
    """Marca (o desmarca) un producto como pack. Solo admin. Al desmarcar se borra la receta."""
    exigir_escritura()
    session.exigir_admin_de(user_id)
    with get_conn() as con:
        r = con.execute("SELECT name FROM products WHERE id=?", (int(product_id),)).fetchone()
        if not r:
            raise ValueError("El producto no existe.")
        if es_pack:
            if r[0] == "Producto común":
                raise ValueError("El producto común no puede ser un pack.")
            if con.execute("SELECT 1 FROM pack_componentes WHERE componente_id=? LIMIT 1",
                           (int(product_id),)).fetchone():
                raise ValueError("Este producto es componente de otro pack; no puede ser pack.")
        else:
            con.execute("DELETE FROM pack_componentes WHERE pack_id=?", (int(product_id),))
        con.execute("UPDATE products SET es_pack=? WHERE id=?", (1 if es_pack else 0, int(product_id)))
        con.commit()


def validar_receta_pack(componentes, pack_id=None, cur=None):
    """Valida la receta COMPLETA sin escribir nada y devuelve la lista normalizada
    [{componente_id, qty}]. La UI la llama antes de crear el producto: un
    componente repetido (o invalido) no deja un pack creado sin receta.
    pack_id: el pack mismo si ya existe (no puede contenerse); al crear, None."""
    if not isinstance(componentes, list) or not componentes:
        raise ValueError("El pack necesita al menos un componente.")

    def _validar(c):
        ids, out = set(), []
        for ln in componentes:
            if not isinstance(ln, dict):
                raise ValueError("Componente inválido.")
            cid = _entero(ln.get("componente_id"), "El componente")
            qty = _entero(ln.get("qty"), "La cantidad")
            if pack_id is not None and cid == int(pack_id):
                raise ValueError("Un pack no puede contenerse a sí mismo.")
            if cid in ids:
                raise ValueError("No se puede repetir el mismo componente.")
            ids.add(cid)
            comp = c.execute("SELECT name, es_pack FROM products WHERE id=?", (cid,)).fetchone()
            if not comp:
                raise ValueError("Un componente no existe.")
            if comp[0] == "Producto común":
                raise ValueError("El producto común no puede ser componente de un pack.")
            if comp[1]:
                raise ValueError("No se permiten packs dentro de packs.")
            out.append({"componente_id": cid, "qty": qty})
        return out

    return _validar(cur) if cur is not None else _con_o_nueva(None, _validar)


def crear_receta_pack(pack_id: int, componentes: List[Dict[str, Any]], user_id=None) -> None:
    """Crea o reemplaza la receta de un pack. componentes: [{componente_id, qty}], qty en
    unidades o gramos (componente por peso). Nunca otro pack, el producto común ni él mismo."""
    exigir_escritura()
    session.exigir_admin_de(user_id)
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        pack = cur.execute("SELECT es_pack FROM products WHERE id=?", (int(pack_id),)).fetchone()
        if not pack:
            raise ValueError("El pack no existe.")
        if not pack[0]:
            raise ValueError("Solo productos marcados como pack pueden tener componentes.")
        componentes = validar_receta_pack(componentes, pack_id=int(pack_id), cur=cur)
        cur.execute("DELETE FROM pack_componentes WHERE pack_id=?", (int(pack_id),))
        cur.executemany("INSERT INTO pack_componentes (pack_id, componente_id, cantidad) VALUES (?, ?, ?)",
                        [(int(pack_id), ln["componente_id"], ln["qty"]) for ln in componentes])
        con.commit()


def quitar_receta_pack(pack_id: int, user_id=None) -> None:
    """Elimina la receta de un pack (no el producto). Solo admin."""
    exigir_escritura()
    session.exigir_admin_de(user_id)
    with get_conn() as con:
        con.execute("DELETE FROM pack_componentes WHERE pack_id=?", (int(pack_id),))
        con.commit()


def receta_de_pack(pack_id: int, con=None) -> List[Dict[str, Any]]:
    """Receta del pack: [{componente_id, nombre, precio, costo, qty, sale_mode, stock}]."""
    rows = _con_o_nueva(con, lambda c: c.execute("""
        SELECT pc.componente_id, p.name, p.sale_price, p.purchase_price, pc.cantidad, p.sale_mode, p.stock,
               COALESCE(p.lleva_inventario, 1)
        FROM pack_componentes pc JOIN products p ON p.id = pc.componente_id
        WHERE pc.pack_id=? ORDER BY pc.id""", (int(pack_id),)).fetchall())
    return [{"componente_id": r[0], "nombre": r[1], "precio": r[2], "costo": r[3], "qty": r[4],
             "sale_mode": r[5], "stock": r[6], "lleva_inventario": bool(r[7])} for r in rows]


def costo_componente(c: Dict[str, Any], qty: int) -> int:
    """Costo de qty (unidades o gramos) de un componente; en peso el costo es por kilo."""
    from core.venta_peso import line_total
    return line_total(int(qty), int(c["costo"] or 0), c["sale_mode"])


def costo_pack(pack_id: int, con=None) -> int:
    """Costo de UN pack: suma del costo actual de sus componentes. Sin receta, 0."""
    return sum(costo_componente(c, c["qty"]) for c in receta_de_pack(pack_id, con))


def disponibilidad_pack(pack_id: int, con=None) -> Tuple[int, List[Dict[str, Any]]]:
    """(packs que se pueden armar con el stock de hoy, componentes que limitan)."""
    receta = receta_de_pack(pack_id, con)
    if not receta:
        return 0, []
    con_inv = [c for c in receta if c.get("lleva_inventario", True)]
    if not con_inv:
        return 999999, []  # ningún componente limita: se arma siempre
    alcanza = {c["componente_id"]: max(int(c["stock"]), 0) // int(c["qty"]) for c in con_inv}
    minimo = min(alcanza.values())
    limitan = [{"nombre": c["nombre"], "stock": c["stock"], "qty": c["qty"], "sale_mode": c["sale_mode"]}
               for c in con_inv if alcanza[c["componente_id"]] == minimo]
    return minimo, limitan


def validar_disponibilidad_venta(pack_id: int, qty_packs: int, con=None) -> Tuple[bool, List[Dict[str, Any]]]:
    """¿Alcanzan los componentes para qty_packs? Devuelve (ok, faltantes con su nombre)."""
    faltantes = []
    for c in receta_de_pack(pack_id, con):
        if not c.get("lleva_inventario", True):
            continue  # sin inventario no bloquea la venta del pack
        necesario = int(c["qty"]) * int(qty_packs)
        if int(c["stock"]) < necesario:
            faltantes.append({"nombre": c["nombre"], "stock": c["stock"], "necesario": necesario,
                              "sale_mode": c["sale_mode"]})
    return not faltantes, faltantes
