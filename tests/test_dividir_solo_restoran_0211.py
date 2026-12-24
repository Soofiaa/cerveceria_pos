"""0.2.11: «Dividir cuenta» solo aparece en Modo restorán."""
import asyncio

import pytest

from core import config as core_config
from flet_app import main as pos_main
from tests.test_modo_cliente import FakePage, caja1, cliente  # noqa: F401
from tests.test_rendimiento import _controles, _pestana


def _dividir(page):
    return next(c for c in _controles(page.controls) if getattr(c, "content", None) == "Dividir cuenta")


def _modo(modo):
    core_config.save_config(core_config.aplicar_modo(dict(core_config.load_config()), modo))


@pytest.fixture
def abrir(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))

    def _abrir(modo):
        _modo(modo)
        page = FakePage()
        pos_main.main(page)
        asyncio.run(_pestana(page, "POS").on_click(None))  # el Modo restorán abre en Mesas
        return page
    return _abrir


@pytest.mark.parametrize("modo, visible", [("local", False), ("restoran", True)])
def test_segun_el_modo_de_trabajo(abrir, modo, visible):
    assert _dividir(abrir(modo)).visible is visible


def test_cambiar_el_modo_lo_muestra_y_lo_esconde_sin_reiniciar(abrir):
    page = abrir("local")
    for modo, visible in (("restoran", True), ("local", False)):
        _modo(modo)
        asyncio.run(_pestana(page, "POS").on_click(None))
        assert _dividir(page).visible is visible


def test_caja_adicional_sigue_a_la_caja_1_y_un_corte_no_lo_cambia(cliente):  # noqa: F811
    _modo("restoran")
    page = FakePage()
    pos_main.main(page)
    asyncio.run(_pestana(page, "POS").on_click(None))
    assert _dividir(page).visible is True
    cliente.alive = False
    asyncio.run(_pestana(page, "POS").on_click(None))
    assert _dividir(page).visible is True
    cliente.alive = True
    _modo("local")
    asyncio.run(_pestana(page, "POS").on_click(None))
    assert _dividir(page).visible is False
