# core/product_backup_service.py
import io
import os
import csv
from core.db_manager import get_conn
from core.licencia import exigir_escritura
from core import session
from core.venta_peso import norm_sale_mode
from core.compras_service import mover_stock

MOTIVO_CSV = "Importación de productos (CSV)"
CSV_HEADER = ["Nombre", "PrecioVenta", "PrecioCompra", "CodigoBarras", "Stock", "StockMinimo", "Categoria", "Activo",
              "ModoVenta"]


def products_csv_text() -> str:
    """
    La tabla de productos como texto CSV (sin BOM; quien escribe el archivo
    lo pone con utf-8-sig). Lo usa la Caja 1 local y la API: una caja
    adicional pide este texto y solo escribe el archivo elegido, sin tocar
    ninguna base local (QA 0.2.2 punto 10).
    Formato columnas:
        Nombre;PrecioVenta;PrecioCompra;CodigoBarras;Stock;StockMinimo;Categoria;Activo;ModoVenta

    Fase AE: ModoVenta es 'unidad' o 'peso'. En un producto por peso los precios
    son por kilo y Stock/StockMinimo van en GRAMOS enteros (sin decimales, para
    que el respaldo vuelva a importarse exacto). La columna va al final: los
    lectores por posicion de archivos antiguos no se desplazan.
    """
    # Leemos los productos desde la BD
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            SELECT p.name,
                   COALESCE(p.sale_price, 0),
                   COALESCE(p.purchase_price, 0),
                   COALESCE(p.barcode, ''),
                   COALESCE(p.stock, 0),
                   COALESCE(p.min_stock, 0),
                   COALESCE(c.name, ''),
                   COALESCE(p.is_active, 1),
                   COALESCE(p.sale_mode, 'unidad')
            FROM products p
            LEFT JOIN categories c ON p.category_id = c.id
            ORDER BY p.name COLLATE NOCASE
        """)
        rows = cur.fetchall()

    salida = io.StringIO(newline="")
    writer = csv.writer(salida, delimiter=";")
    writer.writerow(CSV_HEADER)
    for name, sale_price, purchase_price, barcode, stock, min_stock, category, is_active, sale_mode in rows:
        writer.writerow([
            name or "",
            int(sale_price or 0),
            int(purchase_price or 0),
            barcode or "",
            int(stock or 0),
            int(min_stock or 0),
            category or "",
            1 if is_active else 0,
            sale_mode or "unidad",
        ])
    return salida.getvalue()


def export_products_csv(path: str):
    """Exporta la tabla de productos a un archivo CSV (Caja 1 local)."""
    # utf-8 con BOM: Excel lo reconoce y no pierde tildes, ñ ni emojis
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        f.write(products_csv_text())


def import_products_csv(path: str):
    """
    Importa productos desde un CSV con columnas:
        Nombre;PrecioVenta;PrecioCompra;CodigoBarras;Stock;StockMinimo;Categoria;Activo

    Con cabecera, las columnas se ubican por nombre (acepta también la antigua
    "CodigoBarra"); sin cabecera, por posición como siempre. Las columnas
    CodigoBarras, Stock y StockMinimo son opcionales (archivos antiguos): si no
    vienen, el valor existente no se modifica al actualizar.

    Fase AE: la columna ModoVenta ('unidad' o 'peso') es opcional. Sin ella (archivos
    antiguos) los productos nuevos se crean por unidad y los existentes conservan su
    modo, igual que las demás columnas opcionales. Un valor distinto salta la fila.

    Regla:
      - Si tiene CódigoBarra, se busca por código. Si existe, se ACTUALIZA.
      - Si no tiene código, se intenta buscar por Nombre. Si existe, se ACTUALIZA.
      - Si no se encuentra, se CREA un nuevo producto.
    No elimina productos existentes.

    Devuelve un dict con contadores:
        {"created": n, "updated": m, "skipped": k}
    """
    exigir_escritura()
    session.exigir_admin()  # Fase W: cajero solo ve productos
    created = 0
    updated = 0
    skipped = 0

    # Leemos CSV
    # Respaldos nuevos en utf-8; los antiguos (latin-1) no decodifican como utf-8.
    try:
        with open(path, "r", newline="", encoding="utf-8-sig") as f:
            rows = list(csv.reader(f, delimiter=";"))
    except UnicodeDecodeError:
        with open(path, "r", newline="", encoding="latin-1") as f:
            rows = list(csv.reader(f, delimiter=";"))

    if not rows:
        return {"created": 0, "updated": 0, "skipped": 0}

    # Detectar y saltar cabecera si la tiene
    start_index = 0
    header = [c.strip().lower() for c in rows[0]]
    if header and "nombre" in header[0]:
        start_index = 1

        def col(*names):
            return next((i for i, h in enumerate(header) if h in names), None)

        idx = {
            "sale": col("precioventa"), "purchase": col("preciocompra"),
            "barcode": col("codigobarras", "codigobarra"),
            "stock": col("stock"), "min_stock": col("stockminimo"),
        }
        idx_categoria = col("categoria")
        idx_activo = col("activo")
        idx_modo = col("modoventa", "modo", "sevende")
    else:
        idx = {"sale": 1, "purchase": 2, "barcode": 3, "stock": 4, "min_stock": 5}
        idx_categoria = None
        idx_activo = None
        idx_modo = None

    from core import config as core_config
    if not core_config.inventario_enabled():
        # Fase AN: sin inventario se ignoran Stock y StockMinimo; lo guardado no cambia y lo nuevo parte en 0.
        idx["stock"] = idx["min_stock"] = None

    def cell(row, key):
        i = idx[key]
        return (row[i] or "").strip() if i is not None and len(row) > i else None

    with get_conn() as con:
        cur = con.cursor()

        for row in rows[start_index:]:
            if not row or all(not c.strip() for c in row):
                continue

            # Normalizamos columnas según lo esperado
            try:
                name = (row[0] or "").strip()
            except IndexError:
                skipped += 1
                continue

            if not name:
                skipped += 1
                continue

            sale_price = 0
            purchase_price = 0
            barcode = None
            stock = None
            min_stock = None

            has_barcode = cell(row, "barcode") is not None
            try:
                if cell(row, "sale") is not None:
                    sale_price = int(cell(row, "sale") or 0)
                if cell(row, "purchase") is not None:
                    purchase_price = int(cell(row, "purchase") or 0)
                if has_barcode:
                    barcode = cell(row, "barcode") or None
                if cell(row, "stock") is not None:
                    stock = int(cell(row, "stock") or 0)
                if cell(row, "min_stock") is not None:
                    min_stock = int(cell(row, "min_stock") or 0)
            except Exception:
                # si hay valores no numéricos, se salta la fila
                skipped += 1
                continue

            # Filas con precio o stock negativos se saltan
            if sale_price < 0 or purchase_price < 0:
                skipped += 1
                continue
            if stock is not None and stock < 0:
                skipped += 1
                continue
            if min_stock is not None and min_stock < 0:
                skipped += 1
                continue

            # Modo de venta (Fase AE): ausente o vacío -> None (nuevo = unidad, existente = sin cambio)
            sale_mode = None
            if idx_modo is not None and len(row) > idx_modo and (row[idx_modo] or "").strip():
                try:
                    sale_mode = norm_sale_mode(row[idx_modo])
                except ValueError:
                    skipped += 1
                    continue

            # Categoría: crear por nombre si falta
            category_name = ""
            if idx_categoria is not None and len(row) > idx_categoria:
                category_name = (row[idx_categoria] or "").strip()
            category_id = None
            if category_name:
                from core import category_service as _cs
                cat_id = _cs.get_category_id_or_create(category_name)
                if cat_id:
                    category_id = cat_id

            # Activo/inactivo (default activo)
            active = 1
            if idx_activo is not None and len(row) > idx_activo:
                activo_val = (row[idx_activo] or "").strip().lower()
                if activo_val in ("0", "false", "no", "inactivo", "f"):
                    active = 0

            # Buscar producto existente
            product_id = None

            if barcode:
                cur.execute("SELECT id FROM products WHERE barcode=? ORDER BY is_active DESC, id LIMIT 1", (barcode,))
                r = cur.fetchone()
                if r:
                    product_id = r[0]

            if not product_id:
                cur.execute("SELECT id FROM products WHERE name=?", (name,))
                r = cur.fetchone()
                if r:
                    product_id = r[0]

            if product_id:
                # Actualizar (sin columna de código en el archivo, se conserva el código actual)
                sets = ["name = ?", "sale_price = ?", "purchase_price = ?", "is_active = ?"]
                values = [name, sale_price, purchase_price, active]
                if has_barcode:
                    sets.append("barcode = ?")
                    values.append(barcode)
                if min_stock is not None:
                    sets.append("min_stock = ?")
                    values.append(min_stock)
                if category_id is not None:
                    sets.append("category_id = ?")
                    values.append(category_id)
                if sale_mode is not None:
                    sets.append("sale_mode = ?")
                    values.append(sale_mode)
                values.append(product_id)
                cur.execute(f"UPDATE products SET {', '.join(sets)} WHERE id = ?", values)
                # Fase AD: el stock del archivo entra al kardex como ajuste por la diferencia.
                actual, es_pack = cur.execute("SELECT stock, es_pack FROM products WHERE id=?", (product_id,)).fetchone()
                # Fase AT: el pack no tiene stock propio; su receta y su marca no vienen en el archivo.
                if stock is not None and stock != actual and not es_pack:
                    mover_stock(cur, product_id, stock - actual, "ajuste", session.user_id(), motivo=MOTIVO_CSV)
                updated += 1
            else:
                # Crear nuevo
                cur.execute("""
                    INSERT INTO products (name, sale_price, purchase_price, barcode, stock, min_stock, category_id, is_active,
                                          sale_mode)
                    VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?)
                """, (name, sale_price, purchase_price, barcode, min_stock or 0, category_id, active,
                      sale_mode or "unidad"))
                if stock:
                    mover_stock(cur, cur.lastrowid, stock, "ajuste", session.user_id(), motivo=MOTIVO_CSV)
                created += 1

        con.commit()

    return {"created": created, "updated": updated, "skipped": skipped}
