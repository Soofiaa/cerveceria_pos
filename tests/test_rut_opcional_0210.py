"""0.2.10: el RUT en el comprobante es opcional: se puede guardar sin mostrarlo."""
import pytest

from core import config as core_config
from flet_app import boletas as bol
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend
from flet_app.config_view import ConfigView
from flet_app.theme import get_theme
from tests.test_comprobante_0210 import _venta
from tests.test_developer_boleta import cfg_file  # noqa: F401
from tests.test_flet_reportes_config import FakePage

NEGOCIO = {"business_name": "Almacén Sur", "rut": "761234560", "address": "Los Aromos 123"}


def _vista():
    return ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None, backend=LocalBackend())


def _texto(cfg, cols=42):
    return bol.receipt_text(bol.build_receipt(_venta(), cfg=cfg), cols)


@pytest.mark.parametrize("cols", [32, 42])
def test_apagado_no_sale_el_rut_y_el_resto_si(temp_db, cols):
    assert "RUT 76.123.456-0" in _texto(NEGOCIO, cols)  # como hasta ahora si nadie lo apaga
    texto = _texto({**NEGOCIO, "comprobante_rut": False}, cols)
    assert "RUT" not in texto and "76.123" not in texto
    assert "Almacén Sur" in texto and "Los Aromos 123" in texto


def test_se_apaga_en_configuracion_sin_borrar_el_rut(temp_db, cfg_file):  # noqa: F811
    core_config.save_config({**core_config.DEFAULT_CONFIG, **NEGOCIO})
    vista = _vista()
    assert vista.sw_rut.value is True and not vista.hay_cambios_pendientes()
    vista.sw_rut.value = False
    assert vista.hay_cambios_pendientes()
    foto = vista.snapshot()
    assert vista._save() is True
    cfg = core_config.load_config()
    assert cfg["comprobante_rut"] is False and cfg["rut"] == "76.123.456-0"
    assert _vista().sw_rut.value is False
    otra = _vista()
    otra.sw_rut.value = True
    otra.restore(foto)  # cambiar de tema no pierde lo elegido
    assert otra.sw_rut.value is False


def test_se_puede_guardar_sin_rut(temp_db, cfg_file):  # noqa: F811
    vista = _vista()
    vista.in_rut.value = ""
    assert vista._save() is True and "RUT" not in _texto(core_config.load_config())


def test_las_cajas_adicionales_siguen_a_la_caja_1(temp_db, cfg_file):  # noqa: F811
    core_config.save_config({**core_config.DEFAULT_CONFIG, **NEGOCIO, "comprobante_rut": False, "api_token": "tk"})
    remoto = create_app().test_client().get(
        "/api/config", headers={"X-Caja-Token": "tk", "X-Caja-Id": "a" * 32}).get_json()
    assert remoto["comprobante_rut"] is False
    assert "RUT" not in _texto(remoto)
