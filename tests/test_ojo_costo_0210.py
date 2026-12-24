"""0.2.10: el ojo de Productos esconde el precio de compra de quien mira la pantalla."""
import asyncio
import json

import flet as ft
import pytest

from core import config as core_config
from core import product_service as ps
from flet_app.productos_view import ProductosView
from tests.test_flet_productos import FakePage

COMPRA = 4  # posicion de la columna, tambien sin inventario


@pytest.fixture
def ruta(temp_db, tmp_path, monkeypatch):
    destino = tmp_path / "config.json"
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(destino))
    ps.create_product("Full", 1300, purchase_price=790, barcode="1", stock=5)
    ps.create_product("Pan amasado", 1990, purchase_price=1100, barcode="2", stock=5000, sale_mode="peso")
    return destino


def _vista():
    page = FakePage()
    vista = ProductosView(page)
    page.add(vista)
    vista.load_data()
    return page, vista


def _costos(vista):
    return [f.cells[COMPRA].content.value for f in vista.table.rows]


def _ventas(vista):
    return [f.cells[3].content.value for f in vista.table.rows]


def _campo_compra(page, vista, pid=None):
    asyncio.run(vista._open_dialog(pid))
    dlg = [d for d in page.overlay if isinstance(d, ft.AlertDialog) and d.open][-1]
    return next(c for c in dlg.content.controls if isinstance(c, ft.TextField) and c.label == "Precio compra")


def test_el_ojo_esconde_solo_la_compra_y_la_devuelve(ruta):
    _page, vista = _vista()
    antes, ventas = _costos(vista), _ventas(vista)
    assert "$790" in antes and vista.btn_ojo in vista.table.columns[COMPRA].label.controls
    vista.btn_ojo.on_click(None)
    assert set(_costos(vista)) == {"••••"} and _ventas(vista) == ventas
    assert vista.btn_ojo.icon == ft.Icons.VISIBILITY_OFF and vista.btn_ojo.tooltip == "Mostrar precio de compra"
    vista.btn_ojo.on_click(None)
    assert _costos(vista) == antes
    assert vista.btn_ojo.icon == ft.Icons.VISIBILITY and vista.btn_ojo.tooltip == "Ocultar precio de compra"


def test_queda_escondido_al_volver_a_abrir_y_no_toca_otros_ajustes(ruta):
    ruta.write_text(json.dumps({"business_name": "Don Pedro"}), encoding="utf-8")
    _page, vista = _vista()
    vista.btn_ojo.on_click(None)
    _page, otra = _vista()
    assert set(_costos(otra)) == {"••••"}
    assert json.loads(ruta.read_text(encoding="utf-8"))["business_name"] == "Don Pedro"


def test_sin_inventario_el_ojo_sigue_en_compra(ruta, monkeypatch):
    monkeypatch.setattr("flet_app.productos_view.backend_inventario_enabled", lambda b: False)
    _page, vista = _vista()
    vista.btn_ojo.on_click(None)
    assert vista.btn_ojo in vista.table.columns[COMPRA].label.controls and set(_costos(vista)) == {"••••"}


def test_si_no_se_puede_guardar_la_preferencia_igual_esconde(ruta, monkeypatch):
    _page, vista = _vista()
    monkeypatch.setattr(core_config, "save_config", lambda *a, **k: (_ for _ in ()).throw(OSError("disco")))
    vista.btn_ojo.on_click(None)
    assert set(_costos(vista)) == {"••••"}


def test_la_ficha_tapa_el_costo_y_guardar_no_lo_cambia(ruta):
    page, vista = _vista()
    pid = next(p["id"] for p in ps.list_products("Full"))
    assert not _campo_compra(page, vista, pid).password
    vista.btn_ojo.on_click(None)
    campo = _campo_compra(page, vista, pid)
    assert campo.password and campo.can_reveal_password and campo.value == "$790"
    dlg = [d for d in page.overlay if isinstance(d, ft.AlertDialog) and d.open][-1]
    next(a for a in dlg.actions if a.content == "Guardar").on_click(None)
    assert ps.get_product(pid)["purchase_price"] == 790


def test_en_un_producto_nuevo_se_ve_lo_que_se_escribe(ruta):
    page, vista = _vista()
    vista.btn_ojo.on_click(None)
    assert not _campo_compra(page, vista).password
