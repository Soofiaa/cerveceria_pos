"""Fase AE: venta por peso.

Todo se prueba contra el codigo real (core/, la API de la Caja 1 y la UI Flet
con una pagina falsa) sobre bases temporales; nunca la base real.

Reglas: un producto por peso tiene precio y costo POR KILO; stock, min_stock y
la cantidad de la linea van en GRAMOS enteros; total = redondeo comercial de
precio_kilo * gramos / 1000. Los productos por unidad no cambian.
"""

import asyncio
import csv
import inspect
import json
import sqlite3
import types
from datetime import datetime

import flet as ft
import pytest

import core.db_manager as db_manager
from core import config as core_config
from core import dte_service as dte
from core import product_backup_service as pbs
from core import product_service as ps
from core import report_service as rs
from core import sales_service as ss
from core import ticket_service as ts
from core import turno_service
from core import venta_peso as vp
from flet_app import boletas as bol
from flet_app import main as pos_main
from flet_app.api_client import ApiClient
from flet_app.api_server import create_app
from flet_app.productos_view import ProductosView, etiquetas_formulario, leer_stock_campo

def _peso(name="Queso mantecoso", price=9990, cost=0, stock=0, barcode=None):
    return ps.create_product(name, price, purchase_price=cost, stock=stock, barcode=barcode, sale_mode="peso")


def _vender(pid, qty, method="efectivo", **kw):
    p = ps.get_product(pid)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, qty, p["sale_price"])
    return ss.cobrar_ticket(tid, method, **kw)[0]


def _hoy():
    return datetime.now().strftime("%Y-%m-%d")


# ---------- Reglas puras (sin base) ----------
@pytest.mark.parametrize("gramos, precio, total", [
    (350, 9990, 3497),      # 3496,5 -> sube (la mitad sube)
    (500, 9990, 4995),
    (1000, 9990, 9990),
    (1, 499, 0),            # 0,499 -> baja
    (1, 500, 1),            # 0,5 -> sube
    (2500, 1290, 3225),
    (0, 9990, 0),
])
def test_total_por_peso_redondeo_comercial(gramos, precio, total):
    assert vp.line_total(gramos, precio, "peso") == total
    assert vp.total_peso(gramos, precio) == total


def test_total_por_unidad_no_cambia():
    assert vp.line_total(3, 1190, "unidad") == 3570
    assert vp.line_total(3, 1190) == 3570


def test_sql_y_python_calculan_igual():
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE l (qty INTEGER, unit_price INTEGER, sale_mode TEXT, monto_fijo INTEGER)")
    filas = [(350, 9990, "peso"), (1, 500, "peso"), (1, 499, "peso"), (7, 1190, "unidad"), (12345, 7777, "peso")]
    con.executemany("INSERT INTO l VALUES (?, ?, ?, NULL)", filas)
    sql = [r[0] for r in con.execute(f"SELECT {vp.sql_line_total()} FROM l")]
    assert sql == [vp.line_total(q, p, m) for q, p, m in filas]
    assert all(isinstance(v, int) for v in sql)


@pytest.mark.parametrize("texto, gramos", [
    ("350", 350), ("0,350", 350), ("0.350", 350), ("0,35", 350), ("1,5", 1500), ("1.500", 1500),
    ("2kg", 2000), ("0,35 kg", 350), ("350 g", 350), ("  125  ", 125), ("", None), (None, None),
])
def test_parse_peso_acepta_gramos_o_kilos(texto, gramos):
    assert vp.parse_peso(texto) == gramos


@pytest.mark.parametrize("texto", ["abc", "1,2,3", "0,3505", "-350", "1.5.0", "12x"])
def test_parse_peso_invalido(texto):
    with pytest.raises(ValueError):
        vp.parse_peso(texto)


@pytest.mark.parametrize("texto, gramos", [("2,5", 2500), ("2.5", 2500), ("2", 2000), ("0,001", 1), ("", None)])
def test_parse_kilos_del_formulario(texto, gramos):
    assert vp.parse_kilos(texto) == gramos


def test_formatos_kg():
    assert vp.fmt_kg(2500) == "2,500 kg"
    assert vp.fmt_kg(350) == "0,350 kg"
    assert vp.fmt_kg(1250000) == "1.250,000 kg"
    assert vp.fmt_kg_input(2500) == "2,5"
    assert vp.fmt_kg_input(2000) == "2"
    assert vp.fmt_linea(350, 9990, "peso") == "0,350 kg × $9.990/kg"
    assert vp.fmt_linea(3, 1190, "unidad") == "3 × $1.190"
    assert vp.fmt_qty(7, "unidad") == "7"


def test_resumen_de_cantidades_no_mezcla_unidades_con_kilos():
    items = [{"qty": 3, "sale_mode": "unidad"}, {"qty": 500, "sale_mode": "peso"}, {"qty": 250, "sale_mode": "peso"}]
    assert vp.resumen_cantidades(items) == "3 + 0,750 kg"
    assert vp.resumen_cantidades(items[:1]) == "3"
    assert vp.resumen_cantidades(items[1:]) == "0,750 kg"


def test_modo_invalido():
    with pytest.raises(ValueError):
        vp.norm_sale_mode("litro")
    assert vp.norm_sale_mode(None) == "unidad"
    assert vp.norm_sale_mode(" PESO ") == "peso"


# ---------- Migracion ----------
def _base_antigua(path):
    """Base como la de un cliente antes de la Fase AE: sin sale_mode y con el
    barcode UNIQUE de las bases mas viejas (fuerza la reconstruccion de la Fase AB)."""
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE products (
          id INTEGER PRIMARY KEY, name TEXT NOT NULL, sale_price INTEGER NOT NULL,
          purchase_price INTEGER NOT NULL DEFAULT 0, barcode TEXT UNIQUE,
          stock INTEGER NOT NULL DEFAULT 0, min_stock INTEGER NOT NULL DEFAULT 0
        );
    """)
    con.executescript(db_manager.DDL)
    con.execute("INSERT INTO products (id, name, sale_price, purchase_price, barcode, stock, min_stock) "
                "VALUES (1, 'Rubia', 1500, 900, '7801', 20, 3)")
    con.execute("INSERT INTO products (id, name, sale_price, stock) VALUES (2, 'Negra', 1800, 5)")
    con.execute("INSERT INTO open_tickets (id, name) VALUES (1, 'Ticket 1')")
    con.execute("INSERT INTO open_ticket_items (ticket_id, product_id, qty, unit_price) VALUES (1, 1, 2, 1500)")
    con.execute("INSERT INTO sales (id, subtotal, total, pay_method) VALUES (1, 1800, 1800, 'efectivo')")
    con.execute("INSERT INTO sale_items (sale_id, product_id, qty, unit_price, line_total) VALUES (1, 2, 1, 1800, 1800)")
    con.commit()
    con.close()


def _cols(con, table):
    return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}


def test_migracion_base_antigua_queda_por_unidad_y_es_idempotente(tmp_path, monkeypatch):
    path = str(tmp_path / "antigua.db")
    _base_antigua(path)
    monkeypatch.setattr(db_manager, "DB_PATH", path)

    db_manager.bootstrap()
    db_manager.bootstrap()  # segundo arranque: no falla ni duplica nada

    with sqlite3.connect(path) as con:
        for table in ("products", "open_ticket_items", "sale_items"):
            assert "sale_mode" in _cols(con, table)
            assert {r[0] for r in con.execute(f"SELECT DISTINCT sale_mode FROM {table}")} == {"unidad"}
        # Datos y codigos intactos tras la reconstruccion de la Fase AB.
        assert con.execute("SELECT id, name, sale_price, purchase_price, barcode, stock, min_stock "
                           "FROM products WHERE id IN (1, 2) ORDER BY id").fetchall() == [
            (1, "Rubia", 1500, 900, "7801", 20, 3), (2, "Negra", 1800, 0, None, 5, 0)]
        # El CHECK rechaza modos desconocidos.
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("UPDATE products SET sale_mode='litro' WHERE id=1")

    # La linea abierta y la venta antiguas siguen calculando igual.
    assert ts.list_items(1)[0]["line_total"] == 3000
    assert ss.items_de_venta(1)[0]["sale_mode"] == "unidad"


def test_reconstruccion_ab_conserva_sale_mode_si_ya_existe(tmp_path, monkeypatch):
    """Si una base tuviera sale_mode y aun el barcode UNIQUE, la reconstruccion no lo pierde."""
    path = str(tmp_path / "rara.db")
    _base_antigua(path)
    with sqlite3.connect(path) as con:
        con.execute(f"ALTER TABLE products ADD COLUMN {db_manager.SQL_SALE_MODE_COL}")
        con.execute("UPDATE products SET sale_mode='peso' WHERE id=2")
        con.commit()
    monkeypatch.setattr(db_manager, "DB_PATH", path)
    db_manager.migrate_products_add_is_active_if_missing()
    db_manager.migrate_products_add_category_id_if_missing()
    db_manager.migrate_products_barcode_unico_entre_activos()
    with sqlite3.connect(path) as con:
        assert dict(con.execute("SELECT id, sale_mode FROM products")) == {1: "unidad", 2: "peso"}


# ---------- Productos ----------
def test_crear_producto_por_peso_guarda_kilos_y_gramos(temp_db):
    pid = _peso(price=9990, cost=6500, stock=2500)
    p = ps.get_product(pid)
    assert (p["sale_mode"], p["sale_price"], p["purchase_price"], p["stock"]) == ("peso", 9990, 6500, 2500)
    assert ps.get_product(ps.create_product("Rubia", 1500))["sale_mode"] == "unidad"
    with pytest.raises(ValueError):
        ps.create_product("Malo", 100, sale_mode="litro")
    ps.update_product(pid, sale_mode="unidad")
    assert ps.get_product(pid)["sale_mode"] == "unidad"


# ---------- Venta ----------
def test_vender_350_g_a_9990_el_kilo_cobra_3497(temp_db):
    pid = _peso(stock=5000)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 350, 9990)
    item = ts.list_items(tid)[0]
    assert (item["qty"], item["sale_mode"], item["line_total"]) == (350, "peso", 3497)
    assert ts.get_ticket(tid)["pending_total"] == 3497

    sale_id, _ = ss.cobrar_ticket(tid, "efectivo", expected_total=3497)
    with db_manager.get_conn() as con:
        # Fase AJ: en efectivo se cobra redondeado a la decena; la linea sigue en 3.497.
        assert con.execute("SELECT subtotal, total FROM sales WHERE id=?", (sale_id,)).fetchone() == (3497, 3500)
    linea = ss.items_de_venta(sale_id)[0]
    assert (linea["qty"], linea["unit_price"], linea["line_total"], linea["sale_mode"]) == (350, 9990, 3497, "peso")
    assert ps.get_product(pid)["stock"] == 4650


def test_350_g_mas_150_g_quedan_en_una_linea_de_0_500_kg(temp_db):
    pid = _peso()
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 350, 9990)
    ts.add_item(tid, pid, 150, 9990)
    items = ts.list_items(tid)
    assert len(items) == 1
    assert items[0]["qty"] == 500
    assert vp.fmt_qty(items[0]["qty"], items[0]["sale_mode"]) == "0,500 kg"
    assert items[0]["line_total"] == 4995


def test_stock_baja_en_gramos_y_vuelve_exacto_al_anular(temp_db):
    pid = _peso(stock=2500)
    sale_id = _vender(pid, 357)
    assert ps.get_product(pid)["stock"] == 2143
    ss.annul_sale(sale_id)
    assert ps.get_product(pid)["stock"] == 2500


def test_producto_por_unidad_sigue_vendiendo_como_antes(temp_db):
    pid = ps.create_product("Leche entera 1 L", 1190, purchase_price=900, stock=10)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 1, 1190)
    ts.add_item(tid, pid, 2, 1190)  # suma en la misma linea, como siempre
    assert ts.adjust_item_qty(ts.list_items(tid)[0]["id"], -1) == 2
    item = ts.list_items(tid)[0]
    assert (item["qty"], item["sale_mode"], item["line_total"]) == (2, "unidad", 2380)
    sale_id, _ = ss.cobrar_ticket(tid, "efectivo")
    linea = ss.items_de_venta(sale_id)[0]
    assert (linea["qty"], linea["line_total"], linea["sale_mode"]) == (2, 2380, "unidad")
    assert ps.get_product(pid)["stock"] == 8
    assert rs.summary(_hoy(), _hoy())["profit"] == 2 * (1190 - 900)
    ss.annul_sale(sale_id)
    assert ps.get_product(pid)["stock"] == 10


def test_ticket_mixto_unidad_y_peso(temp_db):
    leche = ps.create_product("Leche", 1190, stock=10)
    queso = _peso(stock=1000)
    tid = ts.create_ticket()
    ts.add_item(tid, leche, 2, 1190)
    ts.add_item(tid, queso, 350, 9990)
    assert ts.get_ticket(tid)["pending_total"] == 2380 + 3497
    assert ss.cobrar_ticket(tid, "efectivo", expected_total=5877)[0]


def test_ajuste_de_peso_nunca_queda_negativo(temp_db):
    pid = _peso()
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 120, 9990)
    item_id = ts.list_items(tid)[0]["id"]
    assert ts.adjust_item_qty(item_id, vp.PASO_GRAMOS) == 170
    assert ts.adjust_item_qty(item_id, -vp.PASO_GRAMOS) == 120
    assert ts.adjust_item_qty(item_id, -vp.PASO_GRAMOS) == 70
    assert ts.adjust_item_qty(item_id, -vp.PASO_GRAMOS) == 20
    # Bajar 50 g desde 20 g no deja -30 g: la linea se quita.
    assert ts.adjust_item_qty(item_id, -vp.PASO_GRAMOS) == 0
    assert ts.list_items(tid) == []


def test_snapshot_cambiar_el_producto_no_reescribe_ventas_ni_lineas(temp_db):
    pid = _peso(stock=1000)
    sale_id = _vender(pid, 350)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 200, 9990)
    ps.update_product(pid, sale_mode="unidad")
    # La venta y la linea abierta conservan su modo y su total.
    assert ss.items_de_venta(sale_id)[0]["sale_mode"] == "peso"
    assert ss.items_de_venta(sale_id)[0]["line_total"] == 3497
    assert ts.list_items(tid)[0]["sale_mode"] == "peso"
    assert ts.list_items(tid)[0]["line_total"] == 1998
    # El mismo producto, ahora por unidad, no se suma a la linea por peso.
    ts.add_item(tid, pid, 1, 9990)
    assert sorted(i["sale_mode"] for i in ts.list_items(tid)) == ["peso", "unidad"]


def test_ganancia_por_peso_usa_costo_por_kilo_y_queda_congelada(temp_db):
    pid = _peso(price=9990, cost=6000, stock=1000)
    _vender(pid, 350)
    # Ingreso 3.497; costo round(6.000 * 0,350) = 2.100; ganancia 1.397.
    # Fase AJ: en efectivo se cobran 3.500; los +3 del redondeo suman al ingreso y a la ganancia.
    s = rs.summary(_hoy(), _hoy())
    assert (s["total"], s["profit"]) == (3500, 1400)
    ps.update_product(pid, purchase_price=9000)  # el costo sube despues
    assert rs.summary(_hoy(), _hoy())["profit"] == 1400


def test_top_productos_separa_unidades_de_kilos(temp_db):
    pid = ps.create_product("Pan", 250, stock=100)
    _vender(pid, 4)
    ps.update_product(pid, sale_mode="peso", sale_price=2500)
    _vender(pid, 750)
    top = rs.top_products(_hoy(), _hoy())
    filas = {(r["name"], r["sale_mode"]): r for r in top}
    assert filas[("Pan", "unidad")]["qty"] == 4 and filas[("Pan", "unidad")]["revenue"] == 1000
    assert filas[("Pan", "peso")]["qty"] == 750 and filas[("Pan", "peso")]["revenue"] == 1875
    assert len(top) == 2


@pytest.mark.parametrize("metodo", ["fiado", "mixto"])
def test_fiado_y_mixto_con_peso_cobran_el_mismo_total(temp_db, metodo):
    from core import fiado_service as fs
    pid = _peso(stock=1000)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 350, 9990)
    kw = {"cliente_fiado_id": fs.create_cliente("Rosa")} if metodo == "fiado" else {"monto_efectivo": 2000}
    sale_id, _ = ss.cobrar_ticket(tid, metodo, expected_total=3497, **kw)
    with db_manager.get_conn() as con:
        row = con.execute("SELECT total, monto_efectivo, monto_tarjeta FROM sales WHERE id=?", (sale_id,)).fetchone()
    assert row[0] == 3497
    if metodo == "mixto":
        assert row[1:] == (2000, 1497)
    else:
        assert fs.get_cliente(kw["cliente_fiado_id"])["saldo"] == 3497


def test_cierre_de_turno_cuenta_la_venta_por_peso_en_efectivo(temp_db):
    pid = _peso(stock=1000)
    _vender(pid, 350)
    turno = turno_service.get_open_turn(1, "Caja 1")
    assert turno_service.get_expected_cash(turno["id"]) == 3500  # Fase AJ: efectivo redondeado


def test_aviso_de_stock_negativo_por_peso(temp_db):
    pid = _peso(stock=100)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 350, 9990)
    (w,) = ss.stock_warnings_for_ticket(tid)
    assert (w["stock_resultante"], w["sale_mode"]) == (-250, "peso")


# ---------- Lista de compras e inventario del telefono ----------
def test_lista_de_compras_e_inventario_traen_modo(temp_db, tmp_path):
    pid = _peso("Jamón", price=12990, stock=200, barcode=None)
    ps.update_product(pid, min_stock=500)
    (item,) = ps.shopping_list()
    assert (item["id"], item["sale_mode"], item["stock"], item["min_stock"]) == (pid, "peso", 200, 500)
    snap = ps.inventory_snapshot()
    assert snap["inventario"][0]["sale_mode"] == "peso"
    from flet_app.lista_compras_pdf import build_lista_compras_pdf
    out = build_lista_compras_pdf([item], "Minimarket", "11-12-2026", str(tmp_path / "lista.pdf"))
    assert (tmp_path / "lista.pdf").stat().st_size > 0 and out


# ---------- CSV ----------
def test_csv_nuevo_exporta_modo_y_vuelve_a_importarse(temp_db, tmp_path):
    _peso("Queso", price=9990, cost=6000, stock=2500, barcode="Q1")
    ps.create_product("Rubia", 1500, stock=7, barcode="R1")
    path = tmp_path / "productos.csv"
    pbs.export_products_csv(str(path))
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f, delimiter=";"))
    assert rows[0][-2] == "ModoVenta" and rows[0][-1] == "LlevarInventario"
    por_nombre = {r[0]: r for r in rows[1:]}
    assert por_nombre["Queso"][4] == "2500" and por_nombre["Queso"][-2] == "peso"
    assert por_nombre["Rubia"][-2] == "unidad"

    # Una base vacia que importa el respaldo queda igual (gramos exactos y modo).
    with db_manager.get_conn() as con:
        con.execute("DELETE FROM movimientos_stock")  # Fase AD: kardex con FK a products
        con.execute("DELETE FROM products WHERE name IN ('Queso', 'Rubia')")
        con.commit()
    res = pbs.import_products_csv(str(path))
    assert res["created"] >= 2 and res["skipped"] == 0
    q = ps.find_product_by_exact_code_or_name("Q1")
    assert (q["sale_mode"], q["stock"], q["sale_price"], q["purchase_price"]) == ("peso", 2500, 9990, 6000)
    assert ps.find_product_by_exact_code_or_name("R1")["sale_mode"] == "unidad"


def test_csv_antiguo_sin_modo_importa_por_unidad(temp_db, tmp_path):
    pid = _peso("Queso", stock=900, barcode="Q1")
    path = tmp_path / "antiguo.csv"
    path.write_text("Nombre;PrecioVenta;PrecioCompra;CodigoBarras;Stock;StockMinimo;Categoria;Activo\n"
                    "Pan;250;150;P1;30;5;;1\n"
                    "Queso;10990;6000;Q1;800;100;;1\n", encoding="utf-8")
    res = pbs.import_products_csv(str(path))
    assert res == {"created": 1, "updated": 1, "skipped": 0}
    assert ps.find_product_by_exact_code_or_name("P1")["sale_mode"] == "unidad"
    # Un archivo antiguo no dice el modo: el producto existente lo conserva.
    q = ps.get_product(pid)
    assert (q["sale_mode"], q["sale_price"], q["stock"]) == ("peso", 10990, 800)


def test_csv_sin_cabecera_y_modo_invalido(temp_db, tmp_path):
    sin_cabecera = tmp_path / "sin.csv"
    sin_cabecera.write_text("Té;2190;1600;T1;22;5\n", encoding="utf-8")
    assert pbs.import_products_csv(str(sin_cabecera))["created"] == 1
    assert ps.find_product_by_exact_code_or_name("T1")["sale_mode"] == "unidad"

    malo = tmp_path / "malo.csv"
    malo.write_text("Nombre;PrecioVenta;ModoVenta\nAceite;2690;litro\nHarina;1290;PESO\n", encoding="utf-8")
    assert pbs.import_products_csv(str(malo)) == {"created": 1, "updated": 0, "skipped": 1}
    assert ps.find_product_by_exact_code_or_name("Harina")["sale_mode"] == "peso"


# ---------- API multi-caja ----------
TOKEN = "clave-de-prueba"


class _FlaskSession:
    def __init__(self, flask_client):
        self._c = flask_client

    def request(self, method, url, params=None, json=None, timeout=None, headers=None):
        r = self._c.open("/" + url.split("/", 3)[3], method=method, query_string=params, json=json, headers=headers)
        return types.SimpleNamespace(status_code=r.status_code, json=lambda: r.get_json(silent=True))


@pytest.fixture
def api_app(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    return create_app().test_client()


def test_api_multicaja_con_producto_por_peso(api_app):
    pid = _peso(stock=1000, barcode="Q1")
    h = {"X-Caja-Token": TOKEN}
    tid = api_app.post("/api/tickets", json={"name": "T1"}, headers=h).get_json()["id"]

    # Sin qty no se agrega 1 g por defecto.
    r = api_app.post(f"/api/tickets/{tid}/items", json={"product_id": pid}, headers=h)
    assert r.status_code == 400 and "gramos" in r.get_json()["error"]

    r = api_app.post(f"/api/tickets/{tid}/items", json={"product_id": pid, "qty": 350}, headers=h)
    assert r.status_code == 201
    item = r.get_json()["items"][0]
    assert (item["qty"], item["sale_mode"], item["line_total"]) == (350, "peso", 3497)
    assert r.get_json()["product"]["sale_mode"] == "peso"
    api_app.post(f"/api/tickets/{tid}/items", json={"product_id": pid, "qty": 150}, headers=h)
    r = api_app.post(f"/api/items/{item['id']}/adjust", json={"delta": -50}, headers=h)
    assert r.get_json()["new_qty"] == 450
    assert api_app.get(f"/api/tickets/{tid}", headers=h).get_json()["pending_total"] == 4496

    r = api_app.post(f"/api/tickets/{tid}/charge", json={"pay_method": "efectivo", "expected_total": 4496},
                     headers=h)
    assert r.status_code == 201
    sale_id = r.get_json()["sale_id"]
    assert ps.get_product(pid)["stock"] == 550
    rec = api_app.get(f"/api/sales/{sale_id}/receipt", headers=h).get_json()
    assert rec["items"][0]["sale_mode"] == "peso" and rec["items"][0]["qty"] == 450
    top = api_app.get(f"/api/reports/top-products?from={_hoy()}&to={_hoy()}", headers=h).get_json()
    assert top[0]["sale_mode"] == "peso"
    r = api_app.post(f"/api/sales/{sale_id}/annul", headers=h)
    assert r.status_code == 200 and ps.get_product(pid)["stock"] == 1000
    inv = api_app.get("/api/inventory", headers={"X-Inventory-Key": "k"})
    assert inv.status_code == 401  # el inventario sigue pidiendo su propia clave


def test_caja_cliente_vende_por_peso_con_el_cliente_de_la_api(api_app):
    pid = _peso(stock=1000)
    api = ApiClient("http://caja1:8780", _FlaskSession(api_app), token=TOKEN)
    tid = api.create_ticket("Caja 2")
    api.add_item(tid, pid, 350, 1)                 # el precio lo fija el servidor
    item = api.list_items(tid)[0]
    assert (item["qty"], item["unit_price"], item["line_total"]) == (350, 9990, 3497)
    api.update_item_qty(item["id"], 500)
    assert api.get_item(item["id"])["line_total"] == 4995
    sale_id, _ = api.cobrar(tid, "efectivo", expected_total=4995)
    assert ps.get_product(pid)["stock"] == 500 and sale_id


# ---------- Boleta electronica y comprobante ----------
def test_dte_envia_kilos_con_tres_decimales(temp_db, tmp_path, monkeypatch):
    queso = _peso(stock=1000)
    leche = ps.create_product("Leche", 1190, stock=10)
    tid = ts.create_ticket()
    ts.add_item(tid, queso, 350, 9990)
    ts.add_item(tid, leche, 2, 1190)
    sale_id, _ = ss.cobrar_ticket(tid, "efectivo")
    cfg = dict(core_config.DEFAULT_CONFIG, rut="76.123.456-7", dte_giro="Almacén", dte_comuna="Curicó",
               address="Calle 1", business_name="Minimarket")
    doc = {"sale_id": sale_id, "tipo_dte": 39, "neto": 4945, "iva": 932, "total": 5877, "ref_doc_id": None}
    detalle = dte.armar_dte(doc, cfg)["Detalle"]
    assert detalle[0] == {"NroLinDet": 1, "NmbItem": "Queso mantecoso", "QtyItem": 0.35, "UnmdItem": "KG",
                          "PrcItem": 9990, "MontoItem": 3497}
    assert detalle[1] == {"NroLinDet": 2, "NmbItem": "Leche", "QtyItem": 2, "PrcItem": 1190, "MontoItem": 2380}
    assert '"QtyItem": 0.35,' in json.dumps(detalle[0])
    assert dte.cantidad_kilos(1500) == 1.5 and dte.cantidad_kilos(2000) == 2 and dte.cantidad_kilos(1) == 0.001


def test_comprobante_muestra_kilos(temp_db):
    sale_id = _vender(_peso(stock=1000), 350)
    data = bol.build_receipt(sale_id, cfg={"business_name": "Minimarket"})
    assert data["items"][0]["sale_mode"] == "peso"
    texto = "\n".join(t for t, _ in bol.receipt_blocks(data))
    assert "0,350 kg " in texto and "$3.497" in texto


# ---------- UI Flet ----------
class FakePage:
    def __init__(self):
        self.title, self.bgcolor, self.controls, self.overlay = "", "", [], []
        self.window = types.SimpleNamespace(width=1280, height=720, min_width=1000, min_height=650)

    def add(self, *controls):
        self.controls.extend(controls)

    def update(self):
        pass


def _run(handler):
    res = handler(None)
    if inspect.iscoroutine(res):
        asyncio.run(res)


def _dialogs(page):
    return [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open]


def _walk(ctrl):
    yield ctrl
    for attr in ("controls", "content", "cells", "rows"):
        child = getattr(ctrl, attr, None)
        if isinstance(child, list):
            for c in child:
                yield from _walk(c)
        elif isinstance(child, ft.Control):
            yield from _walk(child)


def _pos(page):
    root = page.controls[0]
    content_area = root.controls[1].controls[1].content
    search = content_area.controls[0].controls[0].content.controls[0].controls[0]
    table = next(c for c in _walk(content_area) if isinstance(c, ft.DataTable))
    summary = content_area.controls[1].controls[0].controls[0].content
    return search, table, summary


def test_peso_preview_del_dialogo():
    assert pos_main.peso_preview("350", 9990) == (350, "0,350 kg × $9.990/kg = $3.497")
    assert pos_main.peso_preview("0,350", 9990)[0] == 350
    assert pos_main.peso_preview("0", 9990) == (None, "El peso debe ser mayor que cero.")
    assert pos_main.peso_preview("", 9990) == (None, "")
    assert pos_main.peso_preview("abc", 9990)[0] is None


def test_pos_buscar_producto_por_peso_abre_dialogo_y_suma_en_la_linea(temp_db):
    _peso(stock=1000, barcode="2000001")
    page = FakePage()
    pos_main.main(page)
    search, table, summary = _pos(page)

    # Escanear el codigo NO agrega 1 unidad: abre el dialogo de peso.
    search.value = "2000001"
    _run(search.on_submit)
    dlg = _dialogs(page)[-1]
    chips, peso_in, preview, error = dlg.content.controls
    chips.controls[1].on_click(None)  # 0.2.12: parte por monto
    assert peso_in.label == "Peso (en gramos)" and ts.list_items(ts.list_open_tickets()[0]["id"]) == []
    # Ayuda siempre visible bajo el campo (helper), no solo el hint que se borra al escribir.
    assert peso_in.helper == "Escribe los gramos, por ejemplo 350. También acepta kilos con coma: 0,350."
    confirm = dlg.actions[0]
    assert confirm.disabled is True               # sin peso no se confirma

    peso_in.value = "0"
    peso_in.on_change(None)
    assert confirm.disabled is True and "mayor que cero" in error.value

    peso_in.value = "350"
    peso_in.on_change(None)
    assert preview.value == "0,350 kg × $9.990/kg = $3.497" and confirm.disabled is False
    _run(confirm.on_click)
    assert dlg.open is False

    # Otra vez, ahora en kilos: suma gramos en la misma linea.
    search.value = "2000001"
    _run(search.on_submit)
    dlg2 = _dialogs(page)[-1]
    dlg2.content.controls[0].controls[1].on_click(None)
    dlg2.content.controls[1].value = "0,150"
    dlg2.content.controls[1].on_change(None)
    _run(dlg2.actions[0].on_click)

    tid = ts.list_open_tickets()[0]["id"]
    (item,) = ts.list_items(tid)
    assert (item["qty"], item["line_total"]) == (500, 4995)
    textos = [c.value for c in _walk(table) if isinstance(c, ft.Text)]
    assert "0,500 kg × $9.990/kg" in textos and "0,500 kg" in textos and "$9.990/kg" in textos
    items_lbl = next(c for c in _walk(summary) if isinstance(c, ft.Text) and c.value == "0,500 kg")
    assert items_lbl

    # Botones +/-: de a 50 g.
    row = table.rows[0]
    minus, qty_box, plus = row.cells[1].content.controls
    _run(plus.on_click)
    assert ts.get_item(item["id"])["qty"] == 550
    _run(minus.on_click)
    assert ts.get_item(item["id"])["qty"] == 500

    # Tocar el peso abre el mismo dialogo para editarlo.
    _run(qty_box.on_click)
    edit = _dialogs(page)[-1]
    assert edit.content.controls[1].value == "0,500"
    edit.content.controls[1].value = "40"
    edit.content.controls[1].on_change(None)
    _run(edit.actions[0].on_click)
    assert ts.get_item(item["id"])["qty"] == 40

    # Con 40 g, "-" no deja peso negativo: pide confirmar quitar la linea.
    _, table, _ = _pos(page)
    minus = table.rows[0].cells[1].content.controls[0]
    _run(minus.on_click)
    assert ts.get_item(item["id"])["qty"] == 40
    assert _dialogs(page)[-1].title.value == "Quitar línea"


def test_pos_producto_por_unidad_se_agrega_directo(temp_db):
    ps.create_product("Leche", 1190, stock=10, barcode="7801")
    page = FakePage()
    pos_main.main(page)
    search, _, _ = _pos(page)
    search.value = "7801"
    _run(search.on_submit)
    assert not any(d.content.controls[0].label == "Peso (en gramos)" for d in _dialogs(page)
                   if isinstance(d.content, ft.Column) and d.content.controls)
    (item,) = ts.list_items(ts.list_open_tickets()[0]["id"])
    assert (item["qty"], item["line_total"]) == (1, 1190)


def test_formulario_producto_por_peso_guarda_gramos(temp_db):
    page = FakePage()
    view = ProductosView(page)
    asyncio.run(view._open_dialog())
    dlg = _dialogs(page)[-1]
    f = dlg.content.controls
    assert isinstance(f[1], ft.RadioGroup) and f[1].value == "unidad"
    f[0].value = "Queso"
    f[1].value = "peso"
    f[1].on_change(None)
    assert (f[2].label, f[3].label, f[5].label, f[6].label) == (
        "Precio por kilo*", "Costo por kilo", "Stock (kg)", "Alerta de stock (kg)")
    f[2].value, f[3].value, f[5].value, f[6].value = "$9.990", "6.500", "2,5", "0.750"
    dlg.actions[0].on_click(None)
    p = ps.find_product_by_exact_code_or_name("Queso")
    assert (p["sale_mode"], p["sale_price"], p["purchase_price"], p["stock"], p["min_stock"]) == (
        "peso", 9990, 6500, 2500, 750)
    # La tabla muestra kg y precio por kilo.
    view.load_data()
    row = next(r for r in view.table.rows if r.cells[0].content.value == "Queso")
    assert [row.cells[i].content.value for i in (3, 4, 5, 6)] == ["$9.990/kg", "$6.500/kg", "2,500 kg", "0,750 kg"]
    # Editar: el stock se muestra en kilos sin ceros de sobra.
    asyncio.run(view._open_dialog(p["id"]))
    edit = _dialogs(page)[-1].content.controls
    assert (edit[1].value, edit[5].value, edit[6].value) == ("peso", "2,5", "0,75")


def test_formulario_stock_en_kilos_invalido_no_guarda(temp_db):
    page = FakePage()
    view = ProductosView(page)
    asyncio.run(view._open_dialog())
    dlg = _dialogs(page)[-1]
    f = dlg.content.controls
    f[0].value, f[1].value, f[2].value, f[5].value = "Queso", "peso", "9990", "2,5555"
    dlg.actions[0].on_click(None)
    assert dlg.open is True and "3 decimales" in f[8].value
    assert ps.find_product_by_exact_code_or_name("Queso") is None


def test_helpers_del_formulario():
    assert etiquetas_formulario("unidad")["sale"] == "Precio venta*"
    assert leer_stock_campo("2,5", "peso") == 2500
    assert leer_stock_campo("", "peso") == 0
    assert leer_stock_campo("12", "unidad") == 12
    assert leer_stock_campo("abc", "unidad") == 0  # por unidad, como siempre
