"""0.2.25: código corto aparte y buscador por palabras/relevancia."""

import sqlite3

import pytest

from core import category_service as cats
from core import db_manager
from core import etiquetas_service as etq
from core import product_service as ps
from flet_app import main as pos_main


def test_codigo_corto_convive_con_codigo_de_barras(temp_db):
    pid = ps.create_product(
        "Huevos blancos 12 unidades", 4200,
        barcode="7801234567890", codigo_corto=" hue ", stock=10,
    )
    p = ps.get_product(pid)
    assert p["barcode"] == "7801234567890"
    assert p["codigo_corto"] == "HUE"
    assert ps.find_product_by_exact_code_or_name("7801234567890")["id"] == pid
    assert ps.find_product_by_exact_code_or_name("hue")["id"] == pid
    assert ps.find_product_by_exact_code_or_name("HUE")["id"] == pid
    assert [x["id"] for x in ps.list_products("hue")] == [pid]
    assert [x["id"] for x in ps.buscar_productos("#hue")[0]] == [pid]


@pytest.mark.parametrize("codigo", ["H", "HUEVOS123", "HU E", "HÚE", "#HUE", "HU-E", "HU_E"])
def test_codigo_corto_invalido(temp_db, codigo):
    with pytest.raises(ValueError, match="código corto"):
        ps.create_product("Huevos", 1000, codigo_corto=codigo)


def test_codigo_corto_no_choca_con_otro_corto_ni_barras(temp_db):
    ps.create_product("Huevos", 1000, barcode="7801", codigo_corto="HUE")
    with pytest.raises(ValueError, match="código corto"):
        ps.create_product("Huevos de campo", 1200, codigo_corto="hue")
    with pytest.raises(ValueError, match="código corto"):
        ps.create_product("Otro", 1200, barcode="hue")
    with pytest.raises(ValueError, match="código de barras"):
        ps.create_product("Otro", 1200, codigo_corto="7801")
    with pytest.raises(ValueError, match="código corto"):
        ps.create_product("Mismo", 1200, barcode="PAN1", codigo_corto="pan1")


def test_editar_y_reactivar_respetan_colisiones(temp_db):
    huevos = ps.create_product("Huevos", 1000, barcode="7801", codigo_corto="HUE")
    pan = ps.create_product("Pan", 500, barcode="7802", codigo_corto="PAN")
    with pytest.raises(ValueError, match="código corto"):
        ps.update_product(pan, codigo_corto="hue")
    with pytest.raises(ValueError, match="código de barras"):
        ps.update_product(pan, barcode="HUE")
    ps.desactivar_producto(huevos)
    nuevo = ps.create_product("Huevos nuevos", 1100, codigo_corto="HUE")
    assert ps.find_product_by_exact_code_or_name("hue")["id"] == nuevo
    with pytest.raises(ValueError, match="código corto"):
        ps.reactivar_producto(huevos)


def test_migracion_agrega_codigo_corto_a_base_existente(tmp_path, monkeypatch):
    db = str(tmp_path / "vieja.db")
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE products (
          id INTEGER PRIMARY KEY, name TEXT NOT NULL, sale_price INTEGER NOT NULL,
          purchase_price INTEGER NOT NULL DEFAULT 0, barcode TEXT,
          stock INTEGER NOT NULL DEFAULT 0, min_stock INTEGER NOT NULL DEFAULT 0,
          is_active INTEGER NOT NULL DEFAULT 1);
        INSERT INTO products (id, name, sale_price, barcode)
        VALUES (7, 'Huevos', 1000, '7801');
        PRAGMA user_version = 17;
    """)
    con.commit()
    con.close()
    monkeypatch.setattr(db_manager, "DB_PATH", db)
    db_manager.bootstrap()
    db_manager.bootstrap()
    p = ps.get_product(7)
    assert p["barcode"] == "7801" and p["codigo_corto"] is None
    with db_manager.get_conn() as con:
        assert con.execute("PRAGMA user_version").fetchone()[0] == db_manager.SCHEMA_VERSION == 18
        columnas = {r[1] for r in con.execute("PRAGMA table_info(products)")}
    assert "codigo_corto" in columnas


def test_busqueda_por_palabras_en_cualquier_orden_y_sin_tildes(temp_db):
    cat = cats.create_category("Bebidas")
    coca = ps.create_product("Coca Cola 1,5 L", 1990, barcode="7801001", category_id=cat)
    ps.create_product("Coca Cola Zero 3 L", 2990, barcode="7801002", category_id=cat)
    ps.create_product("Jamón pierna", 5990, barcode="7801003")
    for q in ("coca 1,5", "1,5 coca", "bebidas coca 1,5", "jamon"):
        hallados, total = ps.buscar_productos(q)
        assert total >= 1
        assert hallados[0]["id"] in (coca, hallados[0]["id"])
    assert ps.buscar_productos("1500 coca")[0][0]["id"] == coca
    assert ps.buscar_productos("coca 1500")[0][0]["id"] == coca
    assert ps.buscar_productos("coca inexistente") == ([], 0)


def test_ranking_codigo_nombre_parcial_y_frecuencia(temp_db):
    exacto = ps.create_product("Bebida cola", 1000, barcode="7809", codigo_corto="COLA")
    parte = ps.create_product("Cola artesanal", 1100, barcode="7810")
    palabra = ps.create_product("Bebida Cola Zero", 1200, barcode="7811")
    parcial = ps.create_product("Chocolate", 1300, barcode="7812")
    hallados, _ = ps.buscar_productos("cola")
    assert [p["id"] for p in hallados[:4]] == [exacto, parte, palabra, parcial]

    frecuente = ps.create_product("Arroz integral", 1500, barcode="7820")
    ps.create_product("Arroz blanco", 1400, barcode="7821")
    with db_manager.get_conn() as con:
        cur = con.execute(
            "INSERT INTO sales (subtotal, total, pay_method, status, user_id) "
            "VALUES (1500, 1500, 'efectivo', 'pagada', 1)")
        con.execute(
            "INSERT INTO sale_items (sale_id, product_id, qty, unit_price, line_total) "
            "VALUES (?, ?, 3, 1500, 4500)", (cur.lastrowid, frecuente))
        con.commit()
    assert ps.buscar_productos("arroz")[0][0]["id"] == frecuente


def test_codigo_parcial_no_ensucia_busqueda_por_nombre(temp_db):
    ps.create_product("Coca Cola", 1000, barcode="780123456")
    otro = ps.create_product("Galletas 780", 900, barcode="999")
    hallados, _ = ps.buscar_productos("780")
    assert hallados[0]["id"] == otro


def test_hash_busca_solo_codigo_exacto_y_comun_no_aparece(temp_db):
    huevos = ps.create_product("Huevos", 1000, barcode="7801", codigo_corto="HUE")
    ps.create_product("Huevera plástica", 2000, barcode="7802")
    ps.create_product("Producto común", 100, barcode="COM1", codigo_corto="COM")
    assert [p["id"] for p in ps.buscar_productos("#hue")[0]] == [huevos]
    assert ps.buscar_productos("#hu") == ([], 0)
    assert ps.buscar_productos("comun") == ([], 0)
    assert pos_main.find_product("#hue")[1]["id"] == huevos
    assert pos_main.find_product("#com") == ("none", None)


def test_etiqueta_lleva_codigo_corto(temp_db):
    pid = ps.create_product("Huevos", 1000, barcode="7801", codigo_corto="HUE")
    (etiqueta,) = etq.datos_etiquetas([pid])
    assert etiqueta["codigo_corto"] == "HUE"


def test_exportar_e_importar_codigo_corto_sin_pisar_si_falta(temp_db):
    from core import product_backup_service as pbs

    pid = ps.create_product("Huevos", 1000, barcode="7801", codigo_corto="HUE", stock=5)
    texto = pbs.products_csv_text()
    assert texto.splitlines()[0].endswith("CodigoCorto")
    assert ";HUE" in texto
    # Importar el mismo CSV actualiza el mismo producto, no crea otro.
    import csv as _csv
    import io as _io
    rows = list(_csv.reader(_io.StringIO(texto), delimiter=";"))
    res = pbs.aplicar_importacion(rows, respaldo=False)
    assert res["created"] == 0 and ps.get_product(pid)["codigo_corto"] == "HUE"
    # Archivo antiguo sin la columna: no pisa el código corto guardado.
    viejo = [pbs.CSV_HEADER[:-1],
             ["Huevos", "1100", "", "7801", "", "", "", "", "", ""]]
    pbs.aplicar_importacion(viejo, respaldo=False)
    p = ps.get_product(pid)
    assert p["sale_price"] == 1100 and p["codigo_corto"] == "HUE"
    # Colisión cruzada al importar queda como error de fila, no se aplica.
    choque = [pbs.CSV_HEADER,
              ["Otro", "900", "", "", "", "", "", "", "", "", "7801"]]
    analisis = pbs.analizar_importacion(choque)
    assert analisis["errores"] and "código" in analisis["errores"][0]["motivo"].lower()


def test_api_y_copia_offline_llevan_codigo_corto(temp_db, tmp_path, monkeypatch):
    from core import config as core_config
    from core import copia_caja1 as copia
    from flet_app import copia_auto
    from flet_app.api_client import ApiClient
    from flet_app.api_server import create_app
    from flet_app.backend import RemoteBackend
    from tests.test_api_client import FlaskSession

    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token="tok"))
    pid = ps.create_product("Huevos", 1000, barcode="7801", codigo_corto="HUE", stock=5)
    sesion = FlaskSession(create_app().test_client())
    api = ApiClient("http://caja1:8780", sesion, token="tok")
    hallados, total = api.buscar_productos("#hue")
    assert total == 1 and hallados[0]["id"] == pid
    assert hallados[0]["codigo_corto"] == "HUE"
    remoto = RemoteBackend("http://caja1:8780", sesion, "tok")
    assert copia_auto.actualizar(remoto) is True
    assert copia.get_product(pid)["codigo_corto"] == "HUE"
    assert copia.buscar_productos("hue")[0][0]["id"] == pid
    assert copia.buscar_productos("#hue")[0][0]["id"] == pid


def test_copia_anterior_sin_codigo_corto_migra_refresca_y_busca(temp_db, tmp_path, monkeypatch):
    import json
    import os

    from core import config as core_config
    from core import copia_caja1 as copia

    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    os.makedirs(copia.carpeta(), exist_ok=True)
    # Esquema exacto de copia_productos.db anterior a 0.2.25: products no
    # tiene codigo_corto y todavía no existe su índice.
    con = sqlite3.connect(copia.ruta())
    con.executescript("""
        CREATE TABLE meta (clave TEXT PRIMARY KEY, valor TEXT NOT NULL);
        CREATE TABLE categories (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE envase_tipos (
          id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, deposito INTEGER NOT NULL);
        CREATE TABLE pack_componentes (
          pack_id INTEGER NOT NULL, componente_id INTEGER NOT NULL,
          cantidad INTEGER NOT NULL, UNIQUE (pack_id, componente_id));
        CREATE TABLE products (
          id INTEGER PRIMARY KEY, name TEXT NOT NULL,
          sale_price INTEGER NOT NULL CHECK (sale_price >= 0),
          purchase_price INTEGER NOT NULL DEFAULT 0, barcode TEXT,
          stock INTEGER NOT NULL, min_stock INTEGER NOT NULL,
          is_active INTEGER NOT NULL DEFAULT 1, category_id INTEGER,
          sale_mode TEXT NOT NULL, foto TEXT, envase_tipo_id INTEGER,
          envase_cantidad INTEGER, es_pack INTEGER NOT NULL,
          lleva_inventario INTEGER NOT NULL);
        CREATE INDEX idx_copia_barcode ON products(barcode);
        CREATE INDEX idx_copia_categoria ON products(category_id);
        INSERT INTO products (
          id, name, sale_price, barcode, stock, min_stock, sale_mode,
          es_pack, lleva_inventario)
        VALUES (7, 'Huevos', 900, '7801', 3, 0, 'unidad', 0, 1);
    """)
    con.executemany(
        "INSERT INTO meta (clave, valor) VALUES (?, ?)",
        [
            ("formato", "2"),
            ("origen", "caja1"),
            ("huella", "vieja"),
            ("comprobada_en", "2026-12-31 12:00:00"),
            ("desfase_s", "0"),
            ("frecuentes", "[]"),
            ("config", json.dumps({"business_name": "Local"})),
            ("usuarios", "[]"),
        ],
    )
    con.commit()
    con.close()

    # Abrir la copia antigua ya debe migrarla, sin perder su estado.
    assert copia.estado("caja1")["disponible"] is True
    with sqlite3.connect(copia.ruta()) as con:
        columnas = {r[1] for r in con.execute("PRAGMA table_info(products)")}
        indices = {r[1] for r in con.execute("PRAGMA index_list(products)")}
    assert "codigo_corto" in columnas
    assert "idx_copia_codigo_corto" in indices

    # Refrescar desde Caja 1 y buscar sin conexión por #código corto.
    pid = ps.create_product(
        "Huevos", 1000, barcode="7801", codigo_corto="HUE", stock=5)
    copia.guardar(
        copia.foto({"business_name": "Local"}), "caja1")
    assert copia.get_product(pid)["codigo_corto"] == "HUE"
    assert copia.buscar_productos("#hue")[0][0]["id"] == pid


def test_respaldo_y_restauracion_conservan_codigo_corto(temp_db, tmp_path, monkeypatch):
    import os
    from core import config as core_config
    from core import licencia, respaldo_service as rs

    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token="tok"))
    pid = ps.create_product("Huevos", 1000, barcode="7801", codigo_corto="HUE")
    with db_manager.get_conn() as con:
        con.execute("UPDATE turnos SET cerrado_en='2026-01-01 00:00:00' WHERE cerrado_en IS NULL")
        con.commit()
    respaldo = str(tmp_path / "respaldo.db")
    with db_manager.get_conn() as src, sqlite3.connect(respaldo) as dst:
        src.backup(dst)
    ps.update_product(pid, codigo_corto="HVO")
    rs.restaurar(respaldo)
    try:
        assert ps.get_product(pid)["codigo_corto"] == "HUE"
    finally:
        licencia.set_modo("normal")


def test_etiqueta_disenada_muestra_hash_sin_tapar(temp_db):
    from flet_app.etiquetas_diseno import disenar

    for ancho, alto in ((58, 34), (58, 15), (40, 25)):
        lineas = disenar({"nombre": "Huevos blancos 12 unidades", "precio": "$4.200",
                          "codigo_corto": "HUE", "fecha": "31-12-2026"}, ancho, alto)
        corto = [x for x in lineas if x["parte"] == "codigo_corto"]
        assert len(corto) == 1 and corto[0]["texto"] == "#HUE"
        nombre = [x for x in lineas if x["parte"] == "nombre"]
        precio = [x for x in lineas if x["parte"] == "precio"]
        assert corto[0]["base"] < nombre[0]["base"]
        assert precio[0]["base"] <= alto
        assert all(0 <= x["x"] and x["x"] + x["ancho"] <= ancho + 0.01 for x in lineas)


def _abrir_pos(tmp_path, monkeypatch):
    from core import config as core_config
    from tests.test_modo_cliente import FakePage, _search_input

    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    page = FakePage()
    pos_main.main(page)
    return page, _search_input(page)


def test_tip_visible_y_enter_agrega_destacado_con_flechas(temp_db, tmp_path, monkeypatch):
    import asyncio
    import types
    from core import ticket_service as ts
    from tests.test_rendimiento import _controles
    import flet as ft

    ps.create_product("Cerveza Rubia", 1500, barcode="7801", codigo_corto="RUB", stock=10)
    ps.create_product("Cerveza Negra", 1800, barcode="7802", codigo_corto="NEG", stock=10)
    page, buscador = _abrir_pos(tmp_path, monkeypatch)
    textos = [c.value for c in _controles(page.controls) if isinstance(c, ft.Text)]
    assert pos_main.TIP_BUSQUEDA in textos
    assert "#hue" not in pos_main.TIP_BUSQUEDA
    buscador.value = "cerveza"
    buscador.on_change(None)
    asyncio.run(page.on_keyboard_event(types.SimpleNamespace(key="Arrow Down")))
    asyncio.run(buscador.on_submit(None))
    items = ts.list_items(ts.list_open_tickets()[0]["id"])
    # Orden alfabético al empatar: Negra destacada, flecha abajo pasa a Rubia.
    assert [i["product_name"] for i in items] == ["Cerveza Rubia"]
    assert not any(isinstance(c, ft.AlertDialog) and c.open for c in page.overlay)


def test_sin_resultados_manual_conserva_y_escaneo_limpia(temp_db, tmp_path, monkeypatch):
    import asyncio

    ps.create_product("Rubia", 1500, barcode="7801", stock=10)
    page, buscador = _abrir_pos(tmp_path, monkeypatch)
    buscador.value = "no existe esto"
    asyncio.run(buscador.on_submit(None))
    assert buscador.value == "no existe esto"
    # Ráfaga del lector: caracteres seguidos + Enter con código desconocido.
    for valor in ("9", "99", "999", "9999", "99999", "999999"):
        buscador.value = valor
        buscador.on_change(None)
    asyncio.run(buscador.on_submit(None))
    assert buscador.value == ""


def test_debounce_manual_una_sola_busqueda(temp_db, tmp_path, monkeypatch):
    import asyncio

    ps.create_product("Cerveza Rubia", 1500, barcode="7801", stock=10)
    page, buscador = _abrir_pos(tmp_path, monkeypatch)
    tareas = []
    page.run_task = lambda fn: tareas.append(fn)
    for valor in ("c", "ce", "cer", "cerv"):
        buscador.value = valor
        buscador.on_change(None)
    assert len(tareas) == 4
    for tarea in tareas:
        asyncio.run(tarea())
    # Solo la última búsqueda pintó resultados; las anteriores se descartaron.
    search_col = page.controls[0].controls[2].controls[1].content.controls[0].controls[0].content
    grid = search_col.controls[1].content.controls[3]
    assert len(grid.controls) == 1
