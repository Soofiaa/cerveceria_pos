"""Fase AN: inventario opcional por local (apagar no borra nada)."""

import asyncio
import json

import flet as ft
import pytest

from core import config as core_config
from core import compras_service as cs
from core import db_manager, licencia, session, turno_service
from core import product_backup_service as pbs
from core import product_service as ps
from core import sales_service as ss
from core import ticket_service as ts
from core import user_service as us
from flet_app import main as pos_main
from flet_app.api_client import ApiClient, ApiError
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend, RemoteBackend, inventario_enabled
from flet_app.config_view import ConfigView
from flet_app.productos_view import ProductosView
from flet_app.reportes_view import ReportesView
from flet_app.theme import get_theme
from tests.test_flet_reportes_config import FakePage, _pestanas
from tests.test_usuarios_w import _FlaskSession

TOKEN = "tok-an"


@pytest.fixture
def cfg(temp_db, tmp_path, monkeypatch):
    """Config temporal; devuelve una funcion para prender/apagar el inventario."""
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))

    def inventario(on):
        core_config.save_config({**core_config.load_config(), "inventario_enabled": on})
    return inventario


def _vender(pid, qty, precio=1000):
    tid = ts.create_ticket()
    ts.add_item(tid, pid, qty, precio)
    return ss.cobrar_ticket(tid, pay_method="efectivo")


def _movimientos():
    with db_manager.get_conn() as con:
        return con.execute("SELECT COUNT(*) FROM movimientos_stock").fetchone()[0]


def _cliente_api():
    app = create_app()
    return ApiClient("http://caja1:8780", _FlaskSession(app.test_client()), token=TOKEN), app


# ---------- config ----------
def test_config_antigua_sin_la_clave_queda_activado(temp_db, tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(path))
    path.write_text(json.dumps({"business_name": "Viejo"}), encoding="utf-8")
    assert core_config.inventario_enabled() is True
    assert core_config.inventario_enabled({}) is True
    assert core_config.inventario_enabled({"inventario_enabled": False}) is False
    assert core_config.DEFAULT_CONFIG["inventario_enabled"] is True


# ---------- ventas, anulaciones y devoluciones ----------
def test_apagado_venta_normal_y_por_peso_no_descuentan_ni_avisan(cfg):
    uni = ps.create_product("Rubia", 1000, stock=2, min_stock=5)
    kilo = ps.create_product("Queso", 9990, stock=1000, min_stock=900, sale_mode="peso")
    cfg(False)
    movs = _movimientos()
    tid = ts.create_ticket()
    ts.add_item(tid, uni, 3, 1000)       # mas que el stock: sin inventario no importa
    ts.add_item(tid, kilo, 350, 9990)
    assert ss.stock_warnings_for_ticket(tid) == []
    _sale_id, avisos = ss.cobrar_ticket(tid, pay_method="efectivo")
    assert avisos == []
    assert ps.get_product(uni)["stock"] == 2 and ps.get_product(kilo)["stock"] == 1000
    assert _movimientos() == movs


def test_apagado_producto_comun_sigue_vendiendose(cfg):
    comun = next(p for p in ps.list_products("") if p["name"] == "Producto común")
    cfg(False)
    tid = ts.create_ticket()
    ts.add_item(tid, comun["id"], 1, 700)
    sale_id, avisos = ss.cobrar_ticket(tid, pay_method="efectivo")
    assert sale_id and avisos == []


def test_apagado_anular_y_devolver_no_mueven_stock(cfg):
    pid = ps.create_product("Rubia", 1000, stock=10)
    cfg(False)
    s1, _ = _vender(pid, 2)
    s2, _ = _vender(pid, 3)
    movs = _movimientos()
    ss.annul_sale(s1)
    with db_manager.get_conn() as con:
        it = con.execute("SELECT id FROM sale_items WHERE sale_id=?", (s2,)).fetchone()[0]
    ss.devolver_venta(s2, [{"sale_item_id": it, "qty": 1, "vuelve_stock": True}], "efectivo")
    assert ps.get_product(pid)["stock"] == 10 and _movimientos() == movs
    with db_manager.get_conn() as con:
        assert con.execute("SELECT vuelve_stock FROM devolucion_items").fetchone()[0] == 0


def test_apagado_devolucion_sin_casilla_y_anular_sin_hablar_de_stock(cfg):
    pid = ps.create_product("Rubia", 1000, stock=10)
    sale_id, _ = _vender(pid, 2)
    cfg(False)
    page = FakePage()
    view = ReportesView(page, get_theme("lila"))
    view._open_devolucion(sale_id)
    dlg = next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)
    casillas = [c for col in dlg.content.controls if isinstance(col, ft.Column)
                for row in col.controls if isinstance(row, ft.Row)
                for c in row.controls if isinstance(c, ft.Checkbox)]
    assert casillas and all(c.visible is False for c in casillas)
    dlg.open = False
    view._confirm_annul(sale_id, 2000)
    dlg = next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)
    assert "stock" not in dlg.content.value.lower()


# ---------- prender de nuevo ----------
def test_apagar_y_prender_conserva_stock_kardex_y_compras(cfg):
    pid = ps.create_product("Rubia", 1000, purchase_price=500, stock=4, min_stock=2)
    compra = cs.registrar_compra([{"product_id": pid, "qty": 6, "costo_unitario": 500}])
    kardex_antes = cs.kardex(pid)
    compras_antes = cs.list_compras()
    cfg(False)
    _vender(pid, 3)
    ps.update_product(pid, stock=99, min_stock=50)     # se ignora: no hay inventario
    cfg(True)
    p = ps.get_product(pid)
    assert (p["stock"], p["min_stock"]) == (10, 2)       # tal como quedo al apagar
    assert cs.kardex(pid) == kardex_antes and cs.list_compras() == compras_antes
    _vender(pid, 1)                                      # vuelve a descontar
    assert ps.get_product(pid)["stock"] == 9
    assert cs.anular_compra(compra["id"])["estado"] == "anulada"


# ---------- compras, ajustes y kardex bloqueados ----------
def test_apagado_bloquea_compras_ajustes_y_kardex_en_el_servicio(cfg):
    pid = ps.create_product("Rubia", 1000, stock=5)
    compra = cs.registrar_compra([{"product_id": pid, "qty": 1, "costo_unitario": 100}])
    cfg(False)
    for llamada in (lambda: cs.registrar_compra([{"product_id": pid, "qty": 1, "costo_unitario": 100}]),
                    lambda: cs.anular_compra(compra["id"]),
                    lambda: cs.ajustar_stock(pid, 1, "conteo"),
                    lambda: cs.registrar_merma(pid, 1, "rota"),
                    lambda: cs.kardex(pid),
                    lambda: ps.adjust_stock(pid, 1)):
        with pytest.raises(ValueError, match="inventario está desactivado"):
            llamada()
    assert ps.get_product(pid)["stock"] == 6
    cfg(True)
    assert len(cs.kardex(pid)["movimientos"]) >= 2      # el kardex no se borro


def test_apagado_bloquea_compras_ajustes_y_kardex_en_la_api(cfg):
    pid = ps.create_product("Rubia", 1000, stock=5)
    cfg(False)
    cliente, _ = _cliente_api()
    for llamada in (lambda: cliente.registrar_compra([{"product_id": pid, "qty": 1, "costo_unitario": 1}]),
                    lambda: cliente.ajustar_stock(pid, 1, "conteo"),
                    lambda: cliente.registrar_merma(pid, 1, "rota"),
                    lambda: cliente.kardex(pid)):
        with pytest.raises(ApiError) as exc:
            llamada()
        assert exc.value.status == 409 and "inventario está desactivado" in str(exc.value)
    assert ps.get_product(pid)["stock"] == 5


# ---------- productos ----------
def test_apagado_productos_sin_stock_pero_con_costo(cfg):
    ps.create_product("Rubia", 1000, purchase_price=600, stock=1, min_stock=5)
    cfg(False)
    page = FakePage()
    view = ProductosView(page)
    view.load_data()
    titulos = [getattr(c.label, "controls", [c.label])[0].value for c in view.table.columns]
    assert "Stock" not in titulos and "Stock mín." not in titulos and "Compra" in titulos
    assert all(len(r.cells) == len(view.table.columns) for r in view.table.rows)
    fila = next(r for r in view.table.rows if r.cells[0].content.value == "Rubia")
    assert "Stock bajo" not in fila.cells[5].content.value
    assert view.btn_telefono.visible is False
    asyncio.run(view._open_dialog())
    campos = page.overlay[-1].content.controls
    stock, minimo = campos[5], campos[6]
    assert stock.visible is False and minimo.visible is False and campos[3].visible is not False


def test_prendido_productos_muestra_stock(cfg):
    view = ProductosView(FakePage())
    view.load_data()
    assert "Stock" in [getattr(c.label, "controls", [c.label])[0].value for c in view.table.columns] and view.btn_telefono.visible


def test_apagado_producto_nuevo_parte_en_cero(cfg):
    cfg(False)
    pid = ps.create_product("Nueva", 1000, purchase_price=400, stock=7, min_stock=3)
    p = ps.get_product(pid)
    assert (p["stock"], p["min_stock"], p["purchase_price"]) == (0, 0, 400)


def test_apagado_lista_de_compras_escondida(cfg):
    ps.create_product("Falta", 1000, stock=0, min_stock=5)
    cfg(False)
    view = ReportesView(FakePage(), get_theme("lila"))
    view.load_data()
    assert view.lista_compras_box.visible is False
    assert view.btn_secciones["lista"].visible is False  # sin inventario no hay subseccion
    cfg(True)
    view.load_data()
    assert view.btn_secciones["lista"].visible is True
    view.btn_secciones["lista"].on_click(None)
    assert view.lista_compras_box.visible is True


# ---------- CSV ----------
def _csv(tmp_path, texto):
    path = tmp_path / "productos.csv"
    path.write_text(texto, encoding="utf-8")
    return str(path)


def test_apagado_csv_ignora_stock_y_lo_nuevo_parte_en_cero(cfg, tmp_path):
    pid = ps.create_product("Rubia", 1000, stock=4, min_stock=2)
    cfg(False)
    movs = _movimientos()
    res = pbs.import_products_csv(_csv(tmp_path, "Nombre;PrecioVenta;PrecioCompra;CodigoBarras;Stock;StockMinimo\n"
                                                 "Rubia;1200;600;;50;9\nNegra;1500;700;;30;3\n"))
    assert res == {"created": 1, "updated": 1, "skipped": 0}
    r = ps.get_product(pid)
    assert (r["stock"], r["min_stock"], r["sale_price"], r["purchase_price"]) == (4, 2, 1200, 600)
    n = ps.list_products("Negra")[0]
    assert (n["stock"], n["min_stock"]) == (0, 0)
    assert _movimientos() == movs


def test_apagado_csv_antiguo_sin_columnas_de_stock(cfg, tmp_path):
    pid = ps.create_product("Rubia", 1000, stock=4)
    cfg(False)
    res = pbs.import_products_csv(_csv(tmp_path, "Rubia;1100;500\n"))   # sin cabecera ni stock
    assert res["updated"] == 1 and ps.get_product(pid)["stock"] == 4


def test_apagado_exportar_csv_no_cambia(cfg, tmp_path):
    ps.create_product("Rubia", 1000, stock=4, min_stock=2)
    pbs.export_products_csv(str(tmp_path / "on.csv"))
    cfg(False)
    pbs.export_products_csv(str(tmp_path / "off.csv"))
    assert (tmp_path / "on.csv").read_bytes() == (tmp_path / "off.csv").read_bytes()


# ---------- telefono y API ----------
def test_apagado_inventario_del_telefono_responde_desactivado_y_guarda_la_clave(cfg):
    core_config.save_config({**core_config.load_config(), "inventory_key": "clave-tel"})
    cfg(False)
    web = create_app().test_client()
    for headers in ({"X-Inventory-Key": "clave-tel"}, {"X-Inventory-Key": "mala"}, {}):
        r = web.get("/api/inventory", headers=headers)
        assert r.status_code == 403 and "desactivado" in r.get_json()["error"]
    assert web.get("/inventario").status_code == 403
    assert core_config.load_config()["inventory_key"] == "clave-tel"
    cfg(True)
    assert web.get("/api/inventory", headers={"X-Inventory-Key": "clave-tel"}).status_code == 200


def test_api_config_y_paridad_local_remota(cfg):
    remoto = RemoteBackend("http://caja1:8780", _FlaskSession(create_app().test_client()), TOKEN)
    assert remoto.config()["inventario_enabled"] is True
    assert inventario_enabled(remoto) is inventario_enabled(LocalBackend()) is True
    cfg(False)
    assert remoto.config()["inventario_enabled"] is False
    assert inventario_enabled(remoto) is inventario_enabled(LocalBackend()) is False


def test_caja_cliente_no_puede_cambiar_el_switch(cfg):
    remoto = RemoteBackend("http://caja1:8780", _FlaskSession(create_app().test_client()), TOKEN)
    view = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None, backend=remoto)
    assert view.sw_inventario.disabled is True
    assert view.sw_inventario not in view.inventario_box.controls


# ---------- Configuracion: switch, confirmaciones y roles ----------
def _dialogo(page):
    return next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)


def test_switch_apagar_y_prender_piden_confirmacion(cfg):
    page = FakePage()
    view = ConfigView(page, get_theme("lila"), lambda n: None, lambda c: None)
    assert view.sw_inventario.value is True and view.inv_box.visible is not False
    view.sw_inventario.value = False
    view._ask_inventario()
    dlg = _dialogo(page)
    assert "dejan de descontar stock" in dlg.content.value and "no se borran" in dlg.content.value
    dlg.actions[1].on_click(None)                     # Cancelar
    assert view.sw_inventario.value is True and core_config.inventario_enabled() is True
    view.sw_inventario.value = False
    view._ask_inventario()
    _dialogo(page).actions[0].on_click(None)          # Apagar
    view._save()
    assert core_config.inventario_enabled() is False and view.inv_box.visible is False
    view.sw_inventario.value = True
    view._ask_inventario()
    dlg = _dialogo(page)
    assert "tal como quedó" in dlg.content.value and "no lo descontaron" in dlg.content.value
    dlg.actions[0].on_click(None)
    view._save()
    assert core_config.inventario_enabled() is True


def test_solo_lectura_no_cambia_el_switch(cfg):
    page = FakePage()
    view = ConfigView(page, get_theme("lila"), lambda n: None, lambda c: None)
    licencia.set_modo(licencia.SOLO_LECTURA)
    view.sw_inventario.value = False
    view._ask_inventario()
    assert view.sw_inventario.value is True
    assert not [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open]
    assert core_config.inventario_enabled() is True


def test_cajero_no_ve_configuracion_ni_el_switch(cfg):
    uid = us.create_user("Caje", "cajero", "1357")
    session.iniciar(us.get_user(uid))
    page = FakePage()
    pos_main.main(page)
    tabs = _pestanas(page)
    assert tabs["Configuración"].visible is False and tabs["Compras"].visible is False


def test_apagado_esconde_la_pestana_compras(cfg):
    cfg(False)
    page = FakePage()
    pos_main.main(page)
    assert _pestanas(page)["Compras"].visible is False
    cfg(True)
    page = FakePage()
    pos_main.main(page)
    assert _pestanas(page)["Compras"].visible is True
