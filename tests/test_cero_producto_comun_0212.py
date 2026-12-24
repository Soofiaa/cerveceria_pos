"""0.2.12: escribir 0 y Enter en el buscador del POS abre «Producto común»."""
import pytest

from core import product_service as ps
from core import ticket_service as ts
from flet_app import main as pos_main
from tests.test_modo_cliente import FakePage, _dialogs, _search_input
from tests.test_vender_sin_caja1_0212 import _escanear, _textos, pantalla, prods, red  # noqa: F401


@pytest.fixture
def page(temp_db):
    page = FakePage()
    pos_main.main(page)
    page.overlay.clear()
    return page


@pytest.mark.parametrize("texto", ["0", " 0 "])
def test_cero_abre_producto_comun(page, texto):
    ps.create_product("Coca 500", 1000, barcode="100")  # contiene un 0: antes se agregaba este
    _escanear(page, texto)
    (dlg,) = _dialogs(page)
    assert "Producto común" in _textos(dlg) and not _search_input(page).value
    assert all(not ts.list_items(t["id"]) for t in ts.list_open_tickets())


def test_un_producto_con_codigo_0_tiene_prioridad(page):
    ps.create_product("Bolsa", 100, barcode="0")
    _escanear(page, "0")
    assert not _dialogs(page) and [i["product_name"] for t in ts.list_open_tickets() for i in ts.list_items(t["id"])] == ["Bolsa"]


def test_cero_sin_conexion_dice_por_que_no_se_puede(pantalla, red):  # noqa: F811
    _escanear(pantalla, "7801")
    red.alive = False
    _escanear(pantalla, "7801")
    _escanear(pantalla, "0")
    (dlg,) = _dialogs(pantalla)
    assert "Producto común" in _textos(dlg) and "Sin conexión con la Caja 1" in _textos(dlg)
