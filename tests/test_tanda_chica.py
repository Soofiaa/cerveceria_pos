"""Tanda chica: logo con selector, atajos, aviso de stock bajo y propina."""

import asyncio
import types

import pytest

from core import config as core_config
from flet_app.config_view import ConfigView
from flet_app.theme import get_theme


class FakePage:
    def __init__(self):
        self.controls = []
        self.overlay = []
        self.updates = 0

    def add(self, *controls):
        self.controls.extend(controls)

    def update(self):
        self.updates += 1


@pytest.fixture
def cfg_file(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(path))
    return path


def test_logo_elegir_imagen_llena_la_ruta(cfg_file, temp_db, tmp_path):
    from PIL import Image
    origen = tmp_path / "logo.png"
    Image.new("RGB", (10, 10), (1, 2, 3)).save(origen, "PNG")
    view = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None)
    assert view.btn_logo.content == "Elegir imagen"

    async def pick_files(**kwargs):
        assert "png" in kwargs["allowed_extensions"]
        return [types.SimpleNamespace(path=str(origen))]

    view.logo_picker.pick_files = pick_files
    asyncio.run(view._pick_logo())
    assert view.in_logo.value == "logo.png"  # 0.2.13: copiado dentro de MiPOS


def test_atajos_de_caja():
    from flet_app.main import atajo_accion
    assert atajo_accion("F2") == "buscar"
    assert atajo_accion("F4") == atajo_accion("F12") == "cobrar"
    assert atajo_accion("Escape", dialogo_abierto=True) == "cerrar_dialogo"
    assert atajo_accion("Escape") is None
    assert atajo_accion("F4", dialogo_abierto=True) is None
    assert atajo_accion("a") is None
    assert atajo_accion("F2", vista="config") is None


def test_aviso_stock_bajo_texto():
    from flet_app.main import aviso_stock_bajo
    assert aviso_stock_bajo([]) is None
    texto = aviso_stock_bajo([{"name": "Pan"}, {"name": "Leche"}])
    assert "2 productos están con stock bajo: Pan, Leche" in texto
    muchos = aviso_stock_bajo([{"name": f"P{i}"} for i in range(8)])
    assert "y 3 más" in muchos


def _activar_propina():
    cfg = core_config.load_config()
    cfg["propina_enabled"] = True
    core_config.save_config(cfg)


def _ticket_1000():
    from core import product_service as ps, ticket_service as ts
    pid = ps.create_product("Almuerzo", 1000, purchase_price=600, stock=10)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 1, 1000)
    return tid


def test_propina_no_es_venta_ni_ganancia_y_suma_al_turno(cfg_file, temp_db):
    from datetime import date
    from core import db_manager, report_service as rs, sales_service as ss, turno_service
    _activar_propina()
    sale_id, _ = ss.cobrar_ticket(_ticket_1000(), pay_method="efectivo", propina=100)
    with db_manager.get_conn() as con:
        total, propina = con.execute("SELECT total, propina FROM sales WHERE id=?", (sale_id,)).fetchone()
    assert (total, propina) == (1100, 100)
    hoy = date.today().isoformat()
    s = rs.summary(hoy, hoy)
    assert s["total"] == 1000 and s["profit"] == 400 and s["propinas"] == 100
    assert s["efectivo"] == 1100  # lo que pago el cliente entra a la caja
    turno = turno_service.get_open_turn(1)
    assert turno_service.get_expected_cash(turno["id"]) == 1100


def test_propina_apagada_rechaza(cfg_file, temp_db):
    from core import sales_service as ss
    with pytest.raises(ValueError, match="desactivada"):
        ss.cobrar_ticket(_ticket_1000(), pay_method="efectivo", propina=100)


def test_propina_sugerida_10_porciento():
    from flet_app.main import propina_sugerida
    assert propina_sugerida(1000) == 100
    assert propina_sugerida(9990) == 1000
    assert propina_sugerida(0) == 0
