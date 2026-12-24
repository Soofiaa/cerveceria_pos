"""0.2.7: aviso de categoría vacía solo cuando corresponde. (Productos: test_productos_paginacion_0211.)"""

import asyncio

import flet as ft
import pytest

from core import config as core_config
from core import product_service as ps
from core.category_service import create_category
from flet_app import main as pos_main

from tests.test_modo_cliente import FakePage, _search_input, caja1, cliente  # noqa: F401
from tests.test_rendimiento import _controles, _pestana, _vender

VACIA = "Esta categoría no tiene productos."


# ---------- Aviso de la grilla del POS ----------
@pytest.fixture
def abrir(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))

    def _abrir():
        page = FakePage()
        pos_main.main(page)
        return page
    return _abrir


def _aviso(page):
    """Texto del aviso si se ve. Con visible=None el cliente lo dibuja: solo False lo oculta."""
    aviso = next(t for t in _controles(page.controls) if isinstance(t, ft.Text)
                 and str(t.value).startswith((VACIA, "Sin resultados", "Sin conexión con la Caja 1. Toca")))
    assert isinstance(aviso.visible, bool)
    return aviso.value if aviso.visible else None


def _elegir(page, nombre):
    chip = next(c for c in _controles(page.controls)
                if isinstance(c, ft.Container) and c.on_click and isinstance(c.content, ft.Text)
                and c.content.value == nombre)
    r = chip.on_click(None)
    if asyncio.iscoroutine(r):
        asyncio.run(r)


def test_con_frecuentes_no_sale_el_aviso(abrir):
    pan = ps.create_product("Pan", 1000, stock=50)
    _vender(pan, 1000)
    page = abrir()
    assert "Pan" in [t.value for t in _controles(page.controls) if isinstance(t, ft.Text)]
    assert _aviso(page) is None


def test_sin_frecuentes_no_culpa_a_una_categoria_que_nadie_eligio(abrir):
    ps.create_product("Pan", 1000, stock=50)  # hay productos, pero sin ventas aún
    assert _aviso(abrir()) is None


def test_categoria_con_productos_no_avisa_y_vacia_si(abrir):
    bebidas = create_category("Bebidas")
    coca = ps.create_product("Coca", 1000, stock=50, category_id=bebidas)
    page = abrir()
    asyncio.run(_pestana(page, "POS").on_click(None))  # pinta los chips de categorías
    _elegir(page, "Bebidas")
    assert _aviso(page) is None
    ps.desactivar_producto(coca)  # queda vacía con el chip ya elegido
    asyncio.run(_pestana(page, "POS").on_click(None))
    assert _aviso(page) == VACIA


def test_busqueda_sin_resultados_sigue_avisando(abrir):
    ps.create_product("Pan", 1000)
    page = abrir()
    campo = _search_input(page)
    campo.value = "zzz"
    r = campo.on_change(None)
    if asyncio.iscoroutine(r):
        asyncio.run(r)
    assert _aviso(page).startswith('Sin resultados para "zzz"')


def test_sin_conexion_sigue_avisando_en_frecuentes(cliente):  # noqa: F811
    ps.create_product("Pan", 1000)
    page = FakePage()
    pos_main.main(page)
    assert _aviso(page) is None
    cliente.alive = False
    asyncio.run(_pestana(page, "POS").on_click(None))
    assert _aviso(page) == "Sin conexión con la Caja 1. Toca Reintentar arriba."
