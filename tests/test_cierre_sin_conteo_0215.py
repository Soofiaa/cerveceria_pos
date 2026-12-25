"""0.2.15: cerrar turno sin contar efectivo (interruptor en Configuracion).

Sin cambio de esquema: en un turno cerrado, efectivo_contado NULL y
diferencia NULL significan «sin conteo». Los turnos antiguos no cambian.
"""
import datetime

import flet as ft
import pytest

from conftest import CAJA_ID_TESTS
from core import cola_ventas as cola
from core import config as core_config
from core import db_manager, session, turno_service
from core import product_service as ps
from core import sales_service as ss
from core import ticket_service as ts
from core import user_service as us
from flet_app import copia_auto, turnos_view
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend, RemoteBackend, contar_efectivo_cierre
from flet_app.config_view import ConfigView
from flet_app.reportes_view import ReportesView
from flet_app.theme import get_theme
from tests.test_flet_reportes_config import FakePage
from tests.test_turno_sin_caja1_0212 import _turnos, _volver  # noqa: F401
from tests.test_usuarios_w import _FlaskSession
from tests.test_vender_sin_caja1_0212 import _cortar, _vender, b, prods, red  # noqa: F401

TOKEN = "token-de-prueba"
HOY = datetime.date.today().isoformat()


@pytest.fixture
def cfg(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    return tmp_path


def _apagar():
    core_config.save_config({**core_config.load_config(),
                             "contar_efectivo_cierre_enabled": False})


def _venta(precio=2000):
    pid = ps.create_product(f"P{precio}", precio, stock=100)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 1, precio)
    ss.cobrar_ticket(tid, pay_method="efectivo")


def _textos_control(control):
    out = []
    if isinstance(control, ft.Text):
        out.append(control.value or "")
    for hijo in getattr(control, "controls", None) or []:
        out += _textos_control(hijo)
    contenido = getattr(control, "content", None)
    if contenido is not None and not isinstance(contenido, str):
        out += _textos_control(contenido)
    return out


# ---------- interruptor y core ----------
def test_encendido_por_defecto_y_conteo_ciego_intacto(cfg):
    assert core_config.contar_efectivo_cierre() is True
    assert core_config.contar_efectivo_cierre({}) is True
    assert core_config.contar_efectivo_cierre(
        {"contar_efectivo_cierre_enabled": False}) is False
    _venta(2000)
    with pytest.raises(ValueError, match="efectivo contado"):
        turno_service.cerrar_turno_propio(1, None, "Caja 1")
    res = turno_service.cerrar_turno_propio(1, 1900, "Caja 1")
    assert (res["efectivo_esperado"], res["efectivo_contado"], res["diferencia"],
            res["sin_conteo"]) == (2000, 1900, -100, False)


def test_apagado_cierra_sin_conteo_y_sin_diferencia(cfg):
    _apagar()
    _venta(2000)
    res = turno_service.cerrar_turno_propio(1, None, "Caja 1")
    assert (res["efectivo_esperado"], res["efectivo_contado"], res["diferencia"],
            res["sin_conteo"]) == (2000, None, None, True)
    (t,) = [t for t in turno_service.list_turns(HOY, HOY) if t["caja"] == "Caja 1"]
    assert (t["contado"], t["esperado"], t["diferencia"], t["sin_conteo"]) == \
        (None, 2000, None, True)
    d = turno_service.detalle_turno(t["id"])
    assert d["sin_conteo"] is True and d["diferencia"] is None


def test_apagado_ignora_un_monto_que_mande_la_caja(cfg):
    """La Caja 1 manda: con el interruptor apagado no queda conteo aunque llegue un monto."""
    _apagar()
    res = turno_service.cerrar_turno_propio(1, 999999, "Caja 1")
    assert res["sin_conteo"] is True and res["diferencia"] is None


def test_turno_antiguo_con_conteo_no_cambia(cfg):
    _venta(2000)
    turno_service.cerrar_turno_propio(1, 2000, "Caja 1")
    _apagar()
    (t,) = [t for t in turno_service.list_turns(HOY, HOY) if t["caja"] == "Caja 1"]
    assert (t["contado"], t["diferencia"], t["sin_conteo"]) == (2000, 0, False)


def test_solo_admin_cambia_el_interruptor(cfg):
    cajero = us.create_user("Caje", "cajero")
    session.iniciar({"id": cajero, "nombre": "Caje", "rol": "cajero", "activo": 1})
    with pytest.raises(PermissionError):
        core_config.save_config({**core_config.load_config(),
                                 "contar_efectivo_cierre_enabled": False})
    assert core_config.contar_efectivo_cierre() is True


# ---------- caja adicional por API ----------
def test_api_config_y_cierre_sin_conteo_en_caja_adicional(cfg):
    remoto = RemoteBackend("http://caja1:8780",
                           _FlaskSession(create_app().test_client()), TOKEN,
                           caja_id=CAJA_ID_TESTS, caja_nombre="Caja 2")
    assert remoto.config()["contar_efectivo_cierre_enabled"] is True
    assert contar_efectivo_cierre(remoto) is contar_efectivo_cierre(LocalBackend()) is True
    with pytest.raises(Exception):  # encendido: sin monto no cierra
        remoto.cerrar_turno(None)
    _apagar()
    assert remoto.config()["contar_efectivo_cierre_enabled"] is False
    assert contar_efectivo_cierre(remoto) is False
    res = remoto.cerrar_turno(None)
    assert res["sin_conteo"] is True and res["diferencia"] is None
    assert res["efectivo_contado"] is None


# ---------- sin conexion ----------
def test_cierre_sin_conteo_sin_conexion_llega_marcado(b, red, prods):  # noqa: F811
    _apagar()
    assert copia_auto.actualizar(b)  # la copia lleva el interruptor apagado
    assert contar_efectivo_cierre(b) is False
    _cortar(b, red)
    assert contar_efectivo_cierre(b) is False  # desde la copia, sin Caja 1
    _vender(b, prods["bebida"], 2)
    res = b.cerrar_turno(None)
    assert res["sin_conexion"] and res["sin_conteo"] is True
    assert res["por_enviar"] == {"n": 1, "total": 2000}
    _volver(red, b)
    tid, fondo, _a, cerrado, contado, esperado, dif = _turnos()[-1]
    assert cerrado and contado is None and dif is None and esperado == fondo + 2000
    d = turno_service.detalle_turno(tid)
    assert d["sin_conteo"] is True and d["por_enviar"]["llegaron"] == 1
    assert any("cerrado sin conteo" in a for a in cola.avisos())
    assert not any("diferencia" in a for a in cola.avisos())


def test_cola_rechaza_contado_invalido_pero_acepta_sin_conteo():
    evento = {"tipo": "cerrar", "op_id": "a" * 32, "fecha": "2026-12-24 23:00:00",
              "caja_id": CAJA_ID_TESTS, "caja_nombre": "Caja 2", "user_id": 1,
              "user_nombre": "AdminTest", "turno_id": 1, "turno_op": None,
              "turno_abierto_en": "2026-12-24 09:00:00", "contado": None,
              "por_enviar": []}
    cola.validar_turno(evento)
    with pytest.raises(ValueError):
        cola.validar_turno({**evento, "contado": -1})


# ---------- pantallas ----------
def test_dialogo_sin_conteo_no_pide_monto_y_resumen_sin_diferencia(cfg):
    _apagar()
    _venta(2000)
    page = FakePage()
    turnos_view.close_turn_dialog(page, lambda: None, LocalBackend())
    dlg = next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)
    textos = _textos_control(dlg.content)
    assert any("sin contar el efectivo" in t for t in textos)
    assert not [c for c in dlg.content.controls if isinstance(c, ft.TextField)]
    dlg.actions[1].on_click(None)  # Cerrar Turno
    resumen = next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)
    textos = _textos_control(resumen.content)
    assert "Efectivo contado: sin conteo" in textos
    assert not any(t.startswith("Diferencia") for t in textos)


def test_dialogo_con_conteo_pide_monto_como_siempre(cfg):
    page = FakePage()
    turnos_view.close_turn_dialog(page, lambda: None, LocalBackend())
    dlg = next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)
    assert [c.label for c in dlg.content.controls if isinstance(c, ft.TextField)] == \
        ["Efectivo contado (conteo ciego)"]


def test_reportes_fila_y_detalle_sin_conteo(cfg):
    _apagar()
    _venta(2000)
    turno_service.cerrar_turno_propio(1, None, "Caja 1")
    page = FakePage()
    view = ReportesView(page, get_theme("lila"))
    view.load_data()
    (fila,) = [r for r in view.turnos_table.rows
               if r.cells[1].content.value == "Caja 1"]
    assert fila.cells[6].content.value == "Sin conteo"
    assert fila.cells[7].content.value == "—"
    fila.cells[8].content.on_click(None)
    dlg = next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)
    textos = _textos_control(dlg.content)
    assert any("Contado: sin conteo" in t for t in textos)
    assert not any(t.startswith("Diferencia") for t in textos)


def test_switch_en_configuracion_y_caja_adicional_no_lo_toca(cfg):
    page = FakePage()
    view = ConfigView(page, get_theme("lila"), lambda n: None, lambda c: None)
    assert view.sw_conteo_cierre.label == "Contar el efectivo al cerrar turno"
    assert view.sw_conteo_cierre.value is True
    view.sw_conteo_cierre.value = False
    assert view.hay_cambios_pendientes()
    view._save()
    assert core_config.contar_efectivo_cierre() is False

    remoto = RemoteBackend("http://caja1:8780",
                           _FlaskSession(create_app().test_client()), TOKEN,
                           caja_id=CAJA_ID_TESTS, caja_nombre="Caja 2")
    view2 = ConfigView(FakePage(), get_theme("lila"), lambda n: None,
                       lambda c: None, backend=remoto)
    assert view2.sw_conteo_cierre.disabled is True
    assert view2.sw_conteo_cierre not in view2.conteo_cierre_box.controls
