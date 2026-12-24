"""0.2.10: el RUT del negocio se ve siempre con puntos y guion."""

import pytest

from core import config as core_config
from core.utils_format import fmt_rut
from flet_app import boletas as bol
from flet_app.backend import LocalBackend
from flet_app.config_view import ConfigView
from flet_app.theme import get_theme
from tests.test_flet_reportes_config import FakePage


@pytest.mark.parametrize("escrito, visto", [
    ("76123456-0", "76.123.456-0"), ("76.123.456-0", "76.123.456-0"), (" 76 123 456 - 0 ", "76.123.456-0"),
    ("760864285", "76.086.428-5"), ("7654321-k", "7.654.321-K"), ("11111111-1", "11.111.111-1"),
    # Lo que no es un RUT claro queda como lo escribieron: nunca se inventa.
    ("76123456", "76123456"), ("76.1-7", "76.1-7"), ("abc", "abc"), ("", ""), (None, ""),
])
def test_fmt_rut(escrito, visto):
    assert fmt_rut(escrito) == visto


def _vista(tmp_path, monkeypatch, rut):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setattr(bol, "list_windows_printers", lambda: [])
    core_config.save_config({**core_config.DEFAULT_CONFIG, "rut": rut})
    return ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None, backend=LocalBackend())


def test_config_muestra_y_guarda_el_rut_con_formato(temp_db, tmp_path, monkeypatch):
    view = _vista(tmp_path, monkeypatch, "76123456-0")
    assert view.in_rut.value == "76.123.456-0"
    assert not view.hay_cambios_pendientes()  # verlo con formato no es un cambio sin guardar
    view.in_rut.value = "11111111-1"
    view.in_rut.on_blur(None)
    assert view.in_rut.value == "11.111.111-1"
    view.in_rut.value = "760864285"  # tocar Guardar sin salir del campo
    view._save()
    assert core_config.load_config()["rut"] == view.in_rut.value == "76.086.428-5"


def test_el_comprobante_usa_el_mismo_formato(temp_db):
    from tests.test_comprobante_0210 import _venta
    assert "RUT 76.123.456-0" in bol.receipt_text(bol.build_receipt(_venta(), cfg={"rut": "76123456-0"}))
