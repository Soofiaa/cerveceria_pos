"""Fase AB: código de barras (único entre activos, escaneo en el POS, CSV, multi-caja, solo lectura)."""

import asyncio
import csv
import time
import sqlite3

import flet as ft
import pytest

from core import config as core_config
from core import db_manager
from core import licencia
from core import product_backup_service as pbs
from core import product_service as ps
from core import ticket_service as ts
from flet_app import main as pos_main
from flet_app.productos_view import ProductosView

from tests.test_modo_cliente import FakePage, _dialogs, _search_input, caja1, cliente  # noqa: F401

MSG = "Ya existe un producto con ese código de barras."


# ---------- Único y duplicado ----------
def test_codigo_unico_se_guarda_y_se_normaliza(temp_db):
    pid = ps.create_product("Rubia", 1500, barcode="  7801  ")
    assert ps.get_product(pid)["barcode"] == "7801"
    otro = ps.create_product("Sin código", 100, barcode="   ")
    assert ps.get_product(otro)["barcode"] is None


def test_duplicado_rechazado_al_crear_y_al_editar(temp_db):
    ps.create_product("Rubia", 1500, barcode="7801")
    with pytest.raises(ValueError, match=MSG):
        ps.create_product("Negra", 1800, barcode="7801")
    negra = ps.create_product("Negra", 1800, barcode="7802")
    with pytest.raises(ValueError, match=MSG):
        ps.update_product(negra, barcode=" 7801 ")
    assert ps.get_product(negra)["barcode"] == "7802"


def test_codigo_de_un_producto_inactivo_se_puede_reusar(temp_db):
    viejo = ps.create_product("Vieja", 1000, barcode="7801")
    ps.desactivar_producto(viejo)
    nuevo = ps.create_product("Nueva", 1200, barcode="7801")
    assert ps.find_product_by_exact_code_or_name("7801")["id"] == nuevo
    with pytest.raises(ValueError, match="código de barras"):
        ps.reactivar_producto(viejo)  # chocaría con el activo


def test_migracion_desde_unique_antiguo_es_idempotente(tmp_path, monkeypatch):
    db = str(tmp_path / "vieja.db")
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT NOT NULL, sale_price INTEGER NOT NULL,
          purchase_price INTEGER NOT NULL DEFAULT 0, barcode TEXT UNIQUE, stock INTEGER NOT NULL DEFAULT 0,
          min_stock INTEGER NOT NULL DEFAULT 0, is_active INTEGER NOT NULL DEFAULT 1);
        INSERT INTO products (id, name, sale_price, barcode, is_active) VALUES (7, 'Vieja', 900, '7801', 0);
        INSERT INTO products (id, name, sale_price, barcode) VALUES (8, 'Vacía', 900, '');
    """)
    con.commit()
    con.close()
    monkeypatch.setattr(db_manager, "DB_PATH", db)
    db_manager.bootstrap()
    db_manager.bootstrap()  # segunda vez: no cambia nada ni falla
    assert ps.get_product(7)["name"] == "Vieja" and ps.get_product(8)["barcode"] is None
    ps.create_product("Nueva", 1000, barcode="7801")  # el inactivo ya no bloquea
    with pytest.raises(ValueError, match=MSG):
        ps.create_product("Otra", 1000, barcode="7801")


def test_buscador_de_productos_encuentra_por_codigo(temp_db):
    ps.create_product("Rubia", 1500, barcode="7801")
    page = FakePage()
    view = ProductosView(page)
    view.search.value = "7801"
    view.load_data()
    assert [r.cells[0].content.value for r in view.table.rows] == ["Rubia"]


# ---------- Escaneo en el POS ----------
def _pos_local(tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, mode="standalone"))
    page = FakePage()
    pos_main.main(page)
    return page


def _escanear(page, codigo):
    search = _search_input(page)
    if codigo:
        real, t = time.monotonic, [1000.0]
        time.monotonic = lambda: (t.__setitem__(0, t[0] + 0.01), t[0])[1]
        try:
            for i in range(1, len(codigo) + 1):  # ráfaga del lector, como en caja
                search.value = codigo[:i] if i <= 5 else codigo[i - 1]
                search.on_change(None)
        finally:
            time.monotonic = real
    else:
        search.value = codigo
    asyncio.run(search.on_submit(None))
    return search


def _lineas():
    return [(i["product_name"], i["qty"]) for t in ts.list_open_tickets() for i in ts.list_items(t["id"])]


def test_escanear_agrega_y_vuelve_a_escanear_suma_cantidad(temp_db, tmp_path, monkeypatch):
    ps.create_product("Rubia", 1500, barcode="7801", stock=10)
    page = _pos_local(tmp_path, monkeypatch)
    search = _escanear(page, "7801")
    assert _lineas() == [("Rubia", 1)]
    assert search.value == ""  # listo para el siguiente escaneo
    _escanear(page, "7801")
    assert _lineas() == [("Rubia", 2)]
    assert _dialogs(page) == []


def test_enter_con_el_buscador_vacio_no_abre_dialogo(temp_db, tmp_path, monkeypatch):
    ps.create_product("Rubia", 1500, barcode="7801", stock=10)
    page = _pos_local(tmp_path, monkeypatch)
    enfocados = []
    monkeypatch.setattr(_search_input(page), "focus", lambda: enfocados.append(1))
    for texto in ("", "   ", None):
        search = _escanear(page, texto)
        assert _dialogs(page) == []      # nada que avisar: se ignora en silencio
        assert _lineas() == []
        assert search.value == texto
    assert len(enfocados) == 3           # el foco vuelve al buscador


def test_codigo_desconocido_avisa_y_ofrece_crear_con_el_codigo(temp_db, tmp_path, monkeypatch):
    page = _pos_local(tmp_path, monkeypatch)
    search = _escanear(page, "9990001")
    assert _lineas() == []
    dlg = _dialogs(page)[-1]
    assert "No encontrado: 9990001" in dlg.content.value
    assert search.value == ""  # campo limpio para el siguiente código
    crear = next(b for b in dlg.actions if "Crear producto" in b.content)
    asyncio.run(crear.on_click(None))
    form = _dialogs(page)[-1]
    assert form.title.value == "Nuevo producto"
    fields = form.content.controls
    assert fields[4].controls[0].value == "9990001"  # Fase AE: el selector "Se vende" es el campo 1
    fields[0].value, fields[2].value = "Nueva", "2000"
    form.actions[0].on_click(None)
    assert ps.find_product_by_exact_code_or_name("9990001")["name"] == "Nueva"


def test_codigo_desconocido_sin_admin_solo_avisa(temp_db, tmp_path, monkeypatch):
    from core import session
    page = _pos_local(tmp_path, monkeypatch)
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "cajero", "activo": 1})
    _escanear(page, "9990001")
    dlg = _dialogs(page)[-1]
    assert dlg.content.value.startswith("No encontrado: 9990001")
    assert not any("Crear" in b.content for b in dlg.actions)


# ---------- Multi-caja ----------
def test_caja_cliente_resuelve_el_codigo_por_api(cliente):  # noqa: F811
    ps.create_product("Rubia", 1500, barcode="7801", stock=10)
    page = FakePage()
    pos_main.main(page)
    _escanear(page, "7801")
    _escanear(page, "7801")
    assert ("GET", "/api/products/exact") in cliente.calls
    assert _lineas() == [("Rubia", 2)]  # el ticket vive en la Caja 1
    _escanear(page, "0000")
    assert _dialogs(page)[-1].content.value.startswith("No encontrado: 0000")


# ---------- CSV ----------
def test_csv_exporta_codigobarras_y_reimporta(temp_db, tmp_path):
    ps.create_product("Rubia", 1500, barcode="7801", stock=3)
    path = tmp_path / "p.csv"
    pbs.export_products_csv(str(path))
    with open(path, encoding="utf-8-sig") as f:
        header, *rows = list(csv.reader(f, delimiter=";"))
    assert "CodigoBarras" in header
    assert any(r[header.index("CodigoBarras")] == "7801" for r in rows)
    with db_manager.get_conn() as con:
        con.execute("DELETE FROM movimientos_stock")  # Fase AD: kardex con FK a products
        con.execute("DELETE FROM products")
        con.commit()
    pbs.import_products_csv(str(path))
    assert ps.find_product_by_exact_code_or_name("7801")["name"] == "Rubia"


def test_csv_sin_columna_de_codigo_importa_y_conserva_codigo(temp_db, tmp_path):
    pid = ps.create_product("Rubia", 1500, barcode="7801")
    path = tmp_path / "viejo.csv"
    path.write_text("Nombre;PrecioVenta;PrecioCompra\nRubia;1700;900\nNegra;1800;1000\n", encoding="utf-8")
    res = pbs.import_products_csv(str(path))
    assert res == {"created": 1, "updated": 1, "skipped": 0}
    assert ps.get_product(pid)["barcode"] == "7801" and ps.get_product(pid)["sale_price"] == 1700


def test_csv_con_cabecera_antigua_codigobarra(temp_db, tmp_path):
    path = tmp_path / "antiguo.csv"
    path.write_text("Nombre;PrecioVenta;PrecioCompra;CodigoBarra;Stock;StockMinimo\nNegra;1800;0;7802;4;1\n",
                    encoding="utf-8")
    assert pbs.import_products_csv(str(path))["created"] == 1
    p = ps.find_product_by_exact_code_or_name("7802")
    assert (p["name"], p["stock"], p["min_stock"]) == ("Negra", 4, 1)


# ---------- Solo lectura ----------
def test_solo_lectura_bloquea_editar_el_codigo(temp_db):
    pid = ps.create_product("Rubia", 1500, barcode="7801")
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(licencia.SoloLecturaError):
        ps.update_product(pid, barcode="9999")
    page = FakePage()
    view = ProductosView(page)
    view.set_read_only(True)
    view.load_data()
    editar = [c for c in view.table.rows[-1].cells[8].content.controls if c.content == "Editar"][0]
    assert editar.disabled is True
    asyncio.run(view._open_dialog(pid))
    assert not any(d.title.value == "Editar producto" for d in page.overlay if isinstance(d, ft.AlertDialog))
    assert ps.get_product(pid)["barcode"] == "7801"
