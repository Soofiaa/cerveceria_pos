"""0.2.13: logo del negocio dentro de MiPOS, en comprobante y cabecera."""
import base64
import io
import json
import os

import flet as ft
import pytest
from PIL import Image

from core import config as core_config
from core import product_service as ps
from flet_app import boletas as bol
from flet_app import main as pos_main
from tests.test_modo_cliente import FakePage
from tests.test_rendimiento import _controles


@pytest.fixture
def datos(tmp_path, monkeypatch):
    cfg_path = tmp_path / "MiPOS" / "config.json"
    cfg_path.parent.mkdir()
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(cfg_path))
    return tmp_path, cfg_path


def _logo_png(path, size=(400, 200), color=(200, 30, 30)):
    Image.new("RGB", size, color).save(path, "PNG")
    return str(path)


def test_elegir_logo_copia_adentro_y_config_no_guarda_ruta_externa(datos):
    tmp_path, cfg_path = datos
    descargas = tmp_path / "Descargas"
    descargas.mkdir()
    origen = _logo_png(descargas / "mi-logo.png")
    nombre = core_config.importar_logo(origen)
    assert nombre == "logo.png"
    assert (cfg_path.parent / "logo.png").is_file()
    cfg = core_config.load_config()
    cfg["logo_path"] = nombre
    core_config.save_config(cfg, interno=True)
    guardado = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert guardado["logo_path"] == "logo.png"
    assert "Descargas" not in cfg_path.read_text(encoding="utf-8")
    os.remove(origen)  # borrar el original no afecta
    assert core_config.ruta_logo(core_config.load_config())
    assert core_config.logo_b64(core_config.load_config())


def test_migracion_ruta_externa_existente_y_muerta(datos):
    tmp_path, cfg_path = datos
    origen = _logo_png(tmp_path / "logo-viejo.png")
    cfg_path.write_text(json.dumps({"logo_path": origen}), encoding="utf-8")
    cfg = core_config.load_config()
    assert cfg["logo_path"] == "logo.png"
    assert (cfg_path.parent / "logo.png").is_file()
    # Ruta externa muerta: sin logo, sin fallar.
    cfg_path.write_text(json.dumps({"logo_path": str(tmp_path / "no-existe.png")}), encoding="utf-8")
    cfg = core_config.load_config()
    assert cfg["logo_path"] == ""
    assert core_config.ruta_logo(cfg) is None


def test_migra_el_logo_con_config_ya_cerrado(datos, monkeypatch):
    """0.2.18: Windows no deja reemplazar config.json mientras se lee; el logo antiguo se perdia sin aviso."""
    tmp_path, cfg_path = datos
    cfg_path.write_text(json.dumps({"logo_path": _logo_png(tmp_path / "viejo.png")}), encoding="utf-8")
    abiertos, reemplazar = [], os.replace

    def abrir(*a, **k):
        abiertos.append(open(*a, **k))
        return abiertos[-1]

    def como_windows(origen, destino):
        if any(not f.closed and f.name == destino for f in abiertos):
            raise PermissionError(13, "en uso", destino)
        reemplazar(origen, destino)
    monkeypatch.setattr(core_config, "open", abrir, raising=False)
    monkeypatch.setattr(os, "replace", como_windows)
    assert core_config.load_config()["logo_path"] == "logo.png"
    assert json.loads(cfg_path.read_text(encoding="utf-8"))["logo_path"] == "logo.png"


def _data_con_logo(tmp_path):
    origen = _logo_png(tmp_path / "logo.png")
    b64 = base64.b64encode(open(origen, "rb").read()).decode()
    return {
        "business_name": "Almacén", "rut": "", "address": "", "phone": "",
        "logo_b64": b64, "sale_id": 1, "created_at": "2026-12-24 10:00:00",
        "items": [{"name": "Pan", "qty": 1, "unit_price": 1000, "line_total": 1000, "sale_mode": "unidad"}],
        "subtotal": 1000, "descuento": 0, "descuento_motivo": None, "redondeo": 0,
        "deposito_envases": 0, "devolucion_envases": 0, "propina": 0, "total": 1000,
        "pay_method": "efectivo", "pay_label": "Efectivo", "received": 1000, "change": 0,
        "pagos": [], "mixto": [], "dte_estado": None, "dte_folio": None,
    }


def test_comprobante_con_logo_58_y_80_sin_logo_y_corrupto(tmp_path):
    data = _data_con_logo(tmp_path)
    for papel in (58, 80):
        pdf = bol.build_pdf(data, str(tmp_path / f"c{papel}.pdf"), paper_mm=papel)
        assert os.path.getsize(pdf) > 0
        cols = bol.COLS_BY_PAPER[papel]
        esc = bol.escpos_bytes(data, cols)
        assert b"\x1dv0" in esc  # raster del logo
        logo = bol._logo_imagen(data, 256, 144)
        assert logo.mode == "1" and logo.width <= 256 and logo.height <= 144
    sin = dict(data, logo_b64="")
    assert b"\x1dv0" not in bol.escpos_bytes(sin, 42)
    assert bol.build_pdf(sin, str(tmp_path / "sin.pdf"), paper_mm=80)
    corrupto = dict(data, logo_b64=base64.b64encode(b"no es imagen").decode())
    assert bol._logo_imagen(corrupto, 256, 144) is None
    assert b"\x1dv0" not in bol.escpos_bytes(corrupto, 42)
    assert bol.build_pdf(corrupto, str(tmp_path / "corrupto.pdf"), paper_mm=58)


def test_cabecera_con_y_sin_logo(temp_db, datos):
    tmp_path, cfg_path = datos
    ps.create_product("Pan", 1000, barcode="7801", stock=5)
    page = FakePage()
    pos_main.main(page)
    imgs = [c for c in _controles(page.controls) if isinstance(c, ft.Image) and c.width == 48]  # 0.2.23: logo mas grande en cabecera
    assert imgs and imgs[0].visible is False  # sin logo: letra inicial
    origen = _logo_png(tmp_path / "logo.png")
    cfg = core_config.load_config()
    cfg["logo_path"] = core_config.importar_logo(origen)
    core_config.save_config(cfg, interno=True)
    page2 = FakePage()
    pos_main.main(page2)
    imgs = [c for c in _controles(page2.controls) if isinstance(c, ft.Image) and c.width == 48]  # 0.2.23: logo mas grande en cabecera
    assert imgs and imgs[0].visible is True
    assert str(imgs[0].src).startswith("data:image/png;base64,")
