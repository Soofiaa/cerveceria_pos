"""0.2.7: aviso de la grilla del POS solo cuando corresponde. (Productos: test_productos_paginacion_0211.)"""

import asyncio

import flet as ft
import pytest

from core import config as core_config
from core import product_service as ps
from flet_app import main as pos_main

from tests.test_modo_cliente import FakePage, _search_input, caja1, cliente  # noqa: F401
from tests.test_rendimiento import _controles, _vender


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
    aviso = next((t for t in _controles(page.controls) if isinstance(t, ft.Text)
                  and str(t.value).startswith(("Sin resultados", "Sin conexión con la Caja 1. Toca"))), None)
    if aviso is None:
        return None
    assert isinstance(aviso.visible, bool)
    return aviso.value if aviso.visible else None


def test_sin_buscar_no_hay_productos_ni_aviso(abrir):
    """0.2.12: la pantalla de venta parte limpia, tambien con ventas anteriores."""
    _vender(ps.create_product("Pan", 1000, stock=50), 1000)
    page = abrir()
    assert not {"Pan", "Frecuentes"} & {t.value for t in _controles(page.controls) if isinstance(t, ft.Text)}
    assert _aviso(page) is None


def test_busqueda_sin_resultados_sigue_avisando(abrir):
    ps.create_product("Pan", 1000)
    page = abrir()
    campo = _search_input(page)
    campo.value = "zzz"
    r = campo.on_change(None)
    if asyncio.iscoroutine(r):
        asyncio.run(r)
    assert _aviso(page).startswith('Sin resultados para "zzz"')


def test_sin_conexion_sigue_avisando_al_buscar(cliente):  # noqa: F811
    ps.create_product("Pan", 1000)
    page = FakePage()
    pos_main.main(page)
    assert _aviso(page) is None
    cliente.alive = False
    campo = _search_input(page)
    campo.value = "Pan"
    campo.on_change(None)
    assert _aviso(page) == "Sin conexión con la Caja 1. Toca Reintentar arriba."
