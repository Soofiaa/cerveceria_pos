"""Stock bajo sin popup: insignia en Productos, aviso suave y filtro."""

import asyncio

import flet as ft

from core import compras_service as cs
from core import config as core_config
from core import product_service as ps
from core import session, ticket_service as ts, turno_service
from core import user_service as us
from flet_app import main as pos_main
from flet_app.productos_view import ProductosView
from tests.test_modo_cliente import FakePage, _dialogs, caja1, cliente  # noqa: F401


def _recorrer(controles):
    for c in controles or []:
        yield c
        yield from _recorrer(getattr(c, "controls", None))
        contenido = getattr(c, "content", None)
        if contenido is not None and not isinstance(contenido, str):
            yield from _recorrer([contenido])


def _insignia(page):
    for c in _recorrer(page.controls):
        if isinstance(c, ft.Container) and "stock bajo" in str(getattr(c, "tooltip", "") or ""):
            return c
    return None


def _abrir(tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    page = FakePage()
    pos_main.main(page)
    return page


def _nav_productos(page):
    for c in _recorrer(page.controls):
        if getattr(c, "on_click", None) and "Productos" in [
                x.value for x in _recorrer([c]) if isinstance(getattr(x, "value", None), str)]:
            return c
    raise AssertionError("nav Productos no encontrado")


def test_sin_popup_e_insignia_ambar_al_entrar(temp_db, tmp_path, monkeypatch):
    ps.create_product("Pan", 500, stock=1, min_stock=5)
    ps.create_product("Leche", 1000, stock=2, min_stock=5)
    ps.create_product("Normal", 1000, stock=20, min_stock=5)
    page = _abrir(tmp_path, monkeypatch)
    assert _dialogs(page) == []  # nunca popup de stock bajo al entrar
    insignia = _insignia(page)
    assert insignia is not None
    assert insignia.content.value == "2"
    assert insignia.bgcolor == "#d97706"  # ambar: bajos, ninguno en cero


def test_insignia_roja_con_cero_y_desaparece_sin_bajos(temp_db, tmp_path, monkeypatch):
    pid = ps.create_product("Pan", 500, stock=0, min_stock=5)
    page = _abrir(tmp_path, monkeypatch)
    insignia = _insignia(page)
    assert insignia.content.value == "1" and insignia.bgcolor == "#c0392b"
    # Compra que repone: al volver a una pantalla la insignia desaparece.
    cs.registrar_compra([{"product_id": pid, "qty": 20, "costo_unitario": 300}])
    asyncio.run(_nav_productos(page).on_click(None))
    assert _insignia(page) is None


def test_insignia_se_actualiza_tras_venta(temp_db, tmp_path, monkeypatch):
    pid = ps.create_product("Pan", 500, barcode="7801", stock=2, min_stock=2)
    tid = ts.create_ticket("Ticket 1")
    ts.add_item(tid, pid, 2, 500)
    page = _abrir(tmp_path, monkeypatch)
    assert _insignia(page).bgcolor == "#d97706"
    cobrar = next(c for c in _recorrer(page.controls)
                  if isinstance(c, ft.FilledButton)
                  and str(getattr(c.content, "value", "")).startswith("Cobrar"))
    cobrar.on_click(None)
    dlg = _dialogs(page)[-1]
    recibido = next(c for c in dlg.content.controls if isinstance(c, ft.TextField)
                    and c.label == "Monto recibido")
    recibido.value = "1.000"
    recibido.on_change(None)
    asyncio.run(dlg.actions[0].on_click(None))
    insignia = _insignia(page)
    assert insignia.content.value == "1" and insignia.bgcolor == "#c0392b"  # quedo en 0


def test_aviso_suave_y_filtro_solo_bajos(temp_db):
    ps.create_product("Normal", 1000, stock=10, min_stock=2)
    ps.create_product("Bajo", 500, stock=1, min_stock=5)
    ps.create_product("Agotado", 500, stock=0, min_stock=5)
    page = FakePage()
    view = ProductosView(page)
    view.load_data()
    assert view.stock_bajo_bar.visible is True
    assert "2 productos con stock bajo: Agotado, Bajo" in view.stock_bajo_text.value
    view.btn_solo_bajos.on_click(None)
    names = [r.cells[0].content.value for r in view.table.rows]
    assert names == ["Agotado", "Bajo"]
    assert view.btn_solo_bajos.content == "Quitar filtro"
    estados = {r.cells[0].content.value: r.cells[6].content.value for r in view.table.rows}
    assert "Agotado" in estados["Agotado"] and "Stock bajo" in estados["Bajo"]
    view.btn_solo_bajos.on_click(None)
    names = [r.cells[0].content.value for r in view.table.rows]
    assert "Normal" in names and len(names) == 4  # + Producto comun


def test_cajero_ve_insignia_sin_popup(temp_db, tmp_path, monkeypatch):
    ps.create_product("Pan", 500, stock=1, min_stock=5)
    cajero = us.create_user("Cajero", "cajero", "1357")
    turno_service.open_turn(cajero, "Caja 1", 0)
    session.iniciar(us.get_user(cajero))
    page = _abrir(tmp_path, monkeypatch)
    assert _dialogs(page) == []
    assert _insignia(page).content.value == "1"


def test_caja_adicional_insignia_desde_caja1(cliente, tmp_path, monkeypatch):  # noqa: F811
    ps.create_product("Pan", 500, stock=1, min_stock=5)
    page = _abrir(tmp_path, monkeypatch)
    assert _dialogs(page) == []
    insignia = _insignia(page)
    assert insignia is not None and insignia.content.value == "1"
    # Productos se abre solo lectura con datos de la Caja 1.
    asyncio.run(_nav_productos(page).on_click(None))
    textos = [c.value for c in _recorrer(page.controls)
              if isinstance(getattr(c, "value", None), str)]
    assert "Mostrando 2 producto(s)." in textos  # Pan + Producto comun, desde la Caja 1
    assert any("1 producto con stock bajo: Pan" in t for t in textos)
