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
              "ModoVenta", "LlevarInventario", "CodigoCorto"]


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
                   COALESCE(p.sale_mode, 'unidad'),
                   COALESCE(p.lleva_inventario, 1),
                   COALESCE(p.codigo_corto, '')
            FROM products p
            LEFT JOIN categories c ON p.category_id = c.id
            ORDER BY p.name COLLATE NOCASE
        """)
        rows = cur.fetchall()

    salida = io.StringIO(newline="")
    writer = csv.writer(salida, delimiter=";")
    writer.writerow(CSV_HEADER)
    for (name, sale_price, purchase_price, barcode, stock, min_stock, category,
         is_active, sale_mode, lleva, codigo_corto) in rows:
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
            1 if lleva else 0,
            codigo_corto or "",
        ])
    return salida.getvalue()


def export_products_csv(path: str):
    """Exporta la tabla de productos a un archivo CSV (Caja 1 local)."""
    # utf-8 con BOM: Excel lo reconoce y no pierde tildes, ñ ni emojis
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        f.write(products_csv_text())




# ---------- Importación con vista previa (CSV y Excel .xlsx) ----------
import re
import unicodedata

_ALIAS = {
    "nombre": "name", "producto": "name",
    "precioventa": "sale", "precio": "sale", "venta": "sale",
    "preciocompra": "purchase", "costo": "purchase", "compra": "purchase",
    "codigobarras": "barcode", "codigobarra": "barcode", "codigo": "barcode",
    "codigodebarras": "barcode", "preciodeventa": "sale", "preciodecompra": "purchase",
    "pventa": "sale", "pcosto": "purchase", "departamento": "category",
    "invminimo": "min_stock", "tipodeventa": "mode",
    "barcode": "barcode",
    "stock": "stock", "existencia": "stock", "cantidad": "stock",
    "stockminimo": "min_stock", "minimo": "min_stock",
    "categoria": "category", "activo": "active",
    "modoventa": "mode", "modo": "mode", "sevende": "mode",
    "llevarinventario": "lleva_inventario", "inventario": "lleva_inventario",
    "coninventario": "lleva_inventario",
    "codigocorto": "codigo_corto", "atajo": "codigo_corto",
}
_POSICION = ["name", "sale", "purchase", "barcode", "stock", "min_stock",
             "category", "active", "mode", "lleva_inventario", "codigo_corto"]


def _norm_header(valor):
    txt = unicodedata.normalize("NFKD", str(valor or ""))
    txt = "".join(c for c in txt if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", txt.lower())


def _es_vacio(valor):
    return valor is None or (isinstance(valor, str) and valor.strip() in ("", "-", "—"))


def _texto(valor):
    if _es_vacio(valor):
        return None
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    return str(valor).strip()


def _entero_import(valor, campo):
    """Entero desde Excel (número real) o texto chileno: $1.990, 1.990,00, 1990."""
    if _es_vacio(valor):
        return None
    if isinstance(valor, bool):
        raise ValueError(f"{campo} no es un número válido.")
    if isinstance(valor, (int, float)):
        if float(valor) != int(valor):
            raise ValueError(f"{campo} debe ser un número entero.")
        return int(valor)
    txt = str(valor).strip().replace("$", "").replace(" ", "")
    if re.fullmatch(r"-?\d+", txt):
        return int(txt)
    if re.fullmatch(r"-?\d{1,3}(\.\d{3})+(,\d+)?", txt):  # 1.990 / 1.990,00
        entero, _, decimales = txt.partition(",")
        if decimales and int(decimales) != 0:
            raise ValueError(f"{campo} debe ser un número entero.")
        return int(entero.replace(".", ""))
    if re.fullmatch(r"-?\d+,\d+", txt):  # 1990,0 decimal / 1,990 miles
        entero, decimales = txt.split(",")
        if len(decimales) == 3 and int(entero) != 0:
            return int(entero + decimales)
        if int(decimales) != 0:
            raise ValueError(f"{campo} debe ser un número entero.")
        return int(entero)
    raise ValueError(f"{campo} no es un número válido: «{valor}».")


def leer_filas_importacion(path: str):
    """Filas crudas (listas) desde .csv o .xlsx. Lanza ValueError legible."""
    ext = os.path.splitext(str(path))[1].lower()
    if ext == ".xlsx":
        try:
            from openpyxl import load_workbook
        except ImportError:
            raise ValueError("Falta el lector de Excel en esta instalación.") from None
        try:
            wb = load_workbook(path, read_only=True, data_only=True)
            ws = wb.active
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            wb.close()
        except Exception as exc:
            raise ValueError(f"No se pudo leer el Excel: {exc}") from None
        return rows
    if ext not in (".csv", ".txt", ""):
        raise ValueError("El archivo debe ser CSV o Excel (.xlsx).")
    texto = None
    for enc in ("utf-8-sig", "latin-1"):
        try:
            with open(path, "r", newline="", encoding=enc) as f:
                texto = f.read()
            break
        except UnicodeDecodeError:
            continue
    if texto is None:
        raise ValueError("No se pudo leer el archivo.")
    primera = next((l for l in texto.splitlines() if l.strip()), "")
    delimitador = max((";", ",", "\t"), key=primera.count)
    return list(csv.reader(io.StringIO(texto), delimiter=delimitador))


def _mapear_columnas(rows):
    """(índice de inicio, {campo: columna}) con o sin cabecera."""
    if not rows:
        return 0, {}
    campos = {}
    for i, celda in enumerate(rows[0]):
        campo = _ALIAS.get(_norm_header(celda))
        if campo and campo not in campos:
            campos[campo] = i
    if "name" in campos:
        return 1, campos
    return 0, {campo: i for i, campo in enumerate(_POSICION)}


def analizar_importacion(rows, user_id=None):
    """Vista previa sin tocar la base: nuevos, actualizados, errores por fila.

    Cada fila válida queda en "items" lista para aplicar; las con error en
    "errores" con su número de fila (1 = primera del archivo) y motivo.
    """
    session.exigir_admin_de(user_id)
    from core import config as core_config
    inventario = core_config.inventario_enabled()
    inicio, cols = _mapear_columnas(rows)
    items, errores, avisos = [], [], []
    vistos_codigo, vistos_nombre = {}, {}

    def celda(row, campo):
        i = cols.get(campo)
        return row[i] if i is not None and len(row) > i else None

    with get_conn() as con:
        cur = con.cursor()
        for n, row in enumerate(rows[inicio:], start=inicio + 1):
            if not row or all(_es_vacio(c) for c in row):
                continue
            nombre = _texto(celda(row, "name"))
            try:
                if not nombre:
                    raise ValueError("Falta el nombre del producto.")
                datos = {"fila": n, "name": nombre}
                for campo, etiqueta in (("sale", "Precio de venta"),
                                        ("purchase", "Precio de compra"),
                                        ("stock", "Stock"), ("min_stock", "Stock mínimo")):
                    valor = _entero_import(celda(row, campo), etiqueta)
                    if valor is not None and valor < 0:
                        raise ValueError(f"{etiqueta} no puede ser negativo.")
                    datos[campo] = valor
                datos["barcode"] = _texto(celda(row, "barcode"))
                from core.product_service import normalizar_codigo_corto
                datos["codigo_corto"] = normalizar_codigo_corto(
                    _texto(celda(row, "codigo_corto")))
                if datos["barcode"] and datos["codigo_corto"] and \
                        datos["barcode"].casefold() == datos["codigo_corto"].casefold():
                    raise ValueError(
                        "El código corto no puede ser igual al código de barras del mismo producto.")
                datos["category"] = _texto(celda(row, "category"))
                activo = _texto(celda(row, "active"))
                if activo is None:
                    datos["active"] = None
                elif activo.lower() in ("1", "true", "si", "sí", "activo", "v"):
                    datos["active"] = 1
                elif activo.lower() in ("0", "false", "no", "inactivo", "f"):
                    datos["active"] = 0
                else:
                    raise ValueError(f"Activo no se entiende: «{activo}» (usa 1 o 0).")
                modo = _texto(celda(row, "mode"))
                datos["mode"] = norm_sale_mode({"granel": "peso"}.get(modo.lower(), modo)) if modo else None
                lleva = _texto(celda(row, "lleva_inventario"))
                if lleva is None:
                    datos["lleva_inventario"] = None  # sin columna: encendido / sin cambio
                elif lleva.lower() in ("1", "true", "si", "sí", "activo", "v"):
                    datos["lleva_inventario"] = 1
                elif lleva.lower() in ("0", "false", "no", "inactivo", "f"):
                    datos["lleva_inventario"] = 0
                else:
                    raise ValueError(f"LlevarInventario no se entiende: «{lleva}» (usa 1 o 0).")

                clave_nombre = nombre.lower()
                # «HUE» y «hue» son el mismo código también al importar, y el
                # código corto comparte espacio con el código de barras.
                claves_codigo = [c.lower() for c in
                                 (datos["barcode"], datos["codigo_corto"]) if c]
                for clave_codigo in claves_codigo:
                    if clave_codigo in vistos_codigo:
                        raise ValueError(
                            f"Código repetido en el archivo (fila {vistos_codigo[clave_codigo]}).")
                # Nombre repetido con códigos distintos = productos distintos
                # (planilla real del supermercado: 116 nombres así). Solo es
                # duplicado si falta el código en alguna de las dos filas.
                if clave_nombre in vistos_nombre:
                    fila_previa, codigo_previo = vistos_nombre[clave_nombre]
                    if not claves_codigo or not codigo_previo:
                        raise ValueError(f"Nombre repetido en el archivo (fila {fila_previa}).")

                por_codigo = por_nombre = None
                if datos["barcode"]:
                    r = cur.execute("SELECT id FROM products WHERE barcode=? COLLATE NOCASE "
                                    "ORDER BY is_active DESC, id LIMIT 1",
                                    (datos["barcode"],)).fetchone()
                    por_codigo = r[0] if r else None
                if datos["codigo_corto"]:
                    r = cur.execute("SELECT id FROM products WHERE codigo_corto=? COLLATE NOCASE "
                                    "ORDER BY is_active DESC, id LIMIT 1",
                                    (datos["codigo_corto"],)).fetchone()
                    por_corto = r[0] if r else None
                    if por_codigo and por_corto and por_codigo != por_corto:
                        raise ValueError("El código de barras es de un producto y el código corto de otro; "
                                         "corrige la fila para no pisar ninguno.")
                    por_codigo = por_codigo or por_corto
                r = cur.execute("SELECT id, barcode, codigo_corto FROM products WHERE name=? COLLATE NOCASE",
                                (nombre,)).fetchall()
                if claves_codigo:
                    # Con código manda el código: un producto de igual nombre
                    # con otro código es otro producto, no se pisa. Solo se
                    # adopta el de igual nombre si todavía no tiene códigos
                    # que choquen con los de la fila.
                    adoptables = [x for x in r
                                  if (not datos["barcode"] or not (x[1] or "").strip())
                                  and (not datos["codigo_corto"] or not (x[2] or "").strip())]
                    por_nombre = adoptables[0][0] if len(adoptables) == 1 else None
                else:
                    if len(r) > 1:
                        raise ValueError("Hay más de un producto con ese nombre; usa su código de barras.")
                    por_nombre = r[0][0] if r else None
                if por_codigo and r and por_codigo not in [x[0] for x in r]:
                    raise ValueError("El nombre es de un producto y el código de otro; "
                                     "corrige la fila para no pisar ninguno.")
                if por_codigo and por_nombre and por_codigo != por_nombre:
                    raise ValueError("El nombre es de un producto y el código de otro; "
                                     "corrige la fila para no pisar ninguno.")
                # Colisión cruzada con otro producto activo: el código de
                # barras de la fila no puede ser el corto de otro, ni al revés.
                destino = por_codigo or por_nombre
                for codigo in claves_codigo:
                    choque = cur.execute(
                        "SELECT id FROM products WHERE is_active=1 AND "
                        "(barcode=? COLLATE NOCASE OR codigo_corto=? COLLATE NOCASE) LIMIT 1",
                        (codigo, codigo)).fetchone()
                    if choque and choque[0] != destino:
                        raise ValueError(
                            f"El código {codigo.upper()} ya lo usa otro producto activo.")
                datos["product_id"] = por_codigo or por_nombre
                if not datos["product_id"] and datos["sale"] is None:
                    raise ValueError("Producto nuevo sin precio de venta; "
                                     "revisa que las columnas estén separadas por ; o sea Excel.")
                for clave_codigo in claves_codigo:
                    vistos_codigo[clave_codigo] = n
                vistos_nombre.setdefault(
                    clave_nombre, (n, datos["barcode"] or datos["codigo_corto"]))
                if not inventario and (datos["stock"] is not None or datos["min_stock"] is not None):
                    datos["stock"] = datos["min_stock"] = None
                    datos["nota"] = "Stock ignorado: inventario apagado."
                items.append(datos)
            except ValueError as exc:
                errores.append({"fila": n, "nombre": nombre or "", "motivo": str(exc)})

    if not inventario and any(i.get("nota") for i in items):
        avisos.append("El inventario está apagado: las columnas de stock se ignoran.")
    return {
        "nuevos": sum(1 for i in items if not i["product_id"]),
        "actualizados": sum(1 for i in items if i["product_id"]),
        "errores": errores,
        "avisos": avisos,
        "items": items,
    }


def aplicar_importacion(rows, respaldo=True, user_id=None, progreso=None):
    """Aplica las filas válidas en una transacción, con respaldo previo.

    `progreso(hechos, total)` se llama por lotes dentro de la misma
    transacción: la UI puede mostrar el avance sin perder atomicidad.
    Si algo falla a mitad, la transacción se deshace completa y no
    queda aplicado ningún cambio.
    """
    exigir_escritura()
    quien = session.exigir_admin_de(user_id)
    plan = analizar_importacion(rows, user_id=quien["id"])
    if respaldo and plan["items"]:
        from core import respaldo_service
        respaldo_service.respaldo_previo("pre-importacion")
    creados = actualizados = 0
    total = len(plan["items"])
    if progreso is not None:
        progreso(0, total)
    from core.category_service import _normalizar as _norm_categoria
    with get_conn() as con:
        cur = con.cursor()
        # Departamentos = categorías: se reutiliza la existente aunque venga
        # con otra capitalización o sin acentos («Panaderia» = «Panadería»).
        categorias = {_norm_categoria(n): cid for cid, n in
                      cur.execute("SELECT id, name FROM categories")}
        for hechos, d in enumerate(plan["items"], start=1):
            category_id = None
            if d["category"]:
                clave = _norm_categoria(d["category"])
                category_id = categorias.get(clave)
                if category_id is None:
                    cur.execute("INSERT INTO categories (name) VALUES (?)", (d["category"],))
                    category_id = cur.lastrowid
                    categorias[clave] = category_id
            if d["product_id"]:
                sets, values = ["name = ?"], [d["name"]]
                for columna, campo in (("sale_price", "sale"), ("purchase_price", "purchase"),
                                       ("barcode", "barcode"), ("codigo_corto", "codigo_corto"),
                                       ("min_stock", "min_stock"),
                                       ("is_active", "active"), ("sale_mode", "mode"),
                                       ("lleva_inventario", "lleva_inventario")):
                    if d[campo] is not None:  # celda vacía no pisa el valor actual
                        sets.append(f"{columna} = ?")
                        values.append(d[campo])
                if category_id is not None:
                    sets.append("category_id = ?")
                    values.append(category_id)
                values.append(d["product_id"])
                cur.execute(f"UPDATE products SET {', '.join(sets)} WHERE id = ?", values)
                actual, es_pack, lleva_actual = cur.execute(
                    "SELECT stock, es_pack, COALESCE(lleva_inventario, 1) FROM products WHERE id=?",
                    (d["product_id"],)).fetchone()
                lleva_final = d["lleva_inventario"] if d["lleva_inventario"] is not None else lleva_actual
                if d["stock"] is not None and d["stock"] != actual and not es_pack:
                    if lleva_final:
                        mover_stock(cur, d["product_id"], d["stock"] - actual, "ajuste",
                                    quien["id"], motivo=MOTIVO_CSV)
                    else:
                        # Sin inventario: stock guardado, sin kardex.
                        cur.execute("UPDATE products SET stock=? WHERE id=?",
                                    (d["stock"], d["product_id"]))
                actualizados += 1
            else:
                lleva_nuevo = 1 if d["lleva_inventario"] is None else d["lleva_inventario"]
                cur.execute("""
                    INSERT INTO products (name, sale_price, purchase_price, barcode, stock,
                                          min_stock, category_id, is_active, sale_mode, lleva_inventario,
                                          codigo_corto)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (d["name"], d["sale"], d["purchase"] or 0, d["barcode"],
                      (d["stock"] or 0) if not lleva_nuevo else 0,
                      d["min_stock"] or 0, category_id,
                      1 if d["active"] is None else d["active"], d["mode"] or "unidad",
                      lleva_nuevo, d.get("codigo_corto")))
                if d["stock"] and lleva_nuevo:
                    mover_stock(cur, cur.lastrowid, d["stock"], "ajuste",
                                quien["id"], motivo=MOTIVO_CSV)
                creados += 1
            if progreso is not None and (hechos % 50 == 0 or hechos == total):
                progreso(hechos, total)
        con.commit()
    return {"created": creados, "updated": actualizados,
            "skipped": len(plan["errores"]), "errores": plan["errores"],
            "avisos": plan["avisos"]}


def import_products_csv(path: str):
    """Compatibilidad: importa un CSV (o .xlsx) y devuelve los contadores."""
    res = aplicar_importacion(leer_filas_importacion(path))
    return {"created": res["created"], "updated": res["updated"], "skipped": res["skipped"]}
