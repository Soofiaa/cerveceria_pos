"""0.2.11: el nombre del negocio se ve completo en la barra, en dos líneas si es largo."""
import types

import flet as ft
import pytest

from core import config as core_config
from flet_app import main as pos_main
from tests.test_modo_cliente import FakePage
from tests.test_rendimiento import _controles


def _marca(tmp_path, monkeypatch, nombre, ancho):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, business_name=nombre))
    page = FakePage()
    page.width = ancho
    page.window = types.SimpleNamespace(width=ancho, height=720, min_width=1000, min_height=650, maximized=False)
    pos_main.main(page)
    marca = next(t for t in _controles(page.controls) if isinstance(t, ft.Text) and t.value == nombre)
    return marca, page.controls[0].controls[0]


@pytest.mark.parametrize("ancho", [1366, 1000])
def test_nombre_largo_usa_dos_lineas_sin_agrandar_la_barra(temp_db, tmp_path, monkeypatch, ancho):
    corto, barra_corta = _marca(tmp_path, monkeypatch, "Bench", ancho)
    alto_corto = (corto.size + 11.5) * 1.35 + 2 * barra_corta.padding.top
    marca, barra = _marca(tmp_path, monkeypatch, "Supermercado El Prado", ancho)
    assert marca.max_lines == 2 and marca.no_wrap is not True and marca.width
    assert marca.tooltip == "Supermercado El Prado"
    alto = 2 * marca.size * marca.style.height + 11.5 * 1.35 + 2 * barra.padding.top
    assert alto <= alto_corto + 2  # el POS necesita ese alto para no desplazar la columna derecha
    assert corto.size == 16


def test_en_pantalla_grande_va_en_una_linea(temp_db, tmp_path, monkeypatch):
    marca, _b = _marca(tmp_path, monkeypatch, "Supermercado El Prado", 1920)
    assert marca.width is None and marca.size == 16
