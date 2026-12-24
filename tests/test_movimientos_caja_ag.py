"""Fase AG: movimientos de caja (entradas y salidas de efectivo del turno)."""

import csv
import datetime

import flet as ft
import pytest

from core import caja_service as cj
from core import config as core_config
from core import db_manager, licencia, report_service, sales_service, session, turno_service
from core import product_service as ps
from core import ticket_service as ts
from core import user_service as us
from flet_app import turnos_view
from flet_app.api_client import ApiClient, ApiError
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend
from flet_app.reportes_view import ReportesView
from flet_app.theme import get_theme
from tests.test_flet_reportes_config import FakePage
from tests.test_usuarios_w import _FlaskSession
from conftest import CAJA_ID_TESTS

TOKEN = "tok-ag"
HOY = datetime.date.today().isoformat()


def _turno(uid=1, caja="Caja 1"):
    return turno_service.get_open_turn(uid, caja)["id"]


def _cajero(nombre="Caje", caja="Caja 1"):
    # Un solo turno por caja: el cajero hereda el turno abierto de la caja.
    return us.create_user(nombre, "cajero", "1357")


def _venta_efectivo(precio=1000):
    pid = ps.create_product(f"P{precio}", precio, stock=10)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 1, precio)
    return sales_service.cobrar_ticket(tid, pay_method="efectivo")[0]


# ---------- registro ----------
def test_entrada_y_salida_con_motivo_en_el_turno_propio(temp_db):
    e = cj.registrar_movimiento("entrada", 5000, "  sencillo del banco ")
    s = cj.registrar_movimiento("salida", 2000, "pago repartidor")
    assert (e["tipo"], e["monto"], e["motivo"], e["estado"], e["usuario"]) == \
        ("entrada", 5000, "sencillo del banco", "vigente", "AdminTest")
    assert e["turno_id"] == s["turno_id"] == _turno()
    assert [m["id"] for m in cj.list_movimientos()] == [e["id"], s["id"]]


def test_cajero_registra_en_el_turno_de_la_caja_a_su_nombre(temp_db):
    uid = _cajero()
    m = cj.registrar_movimiento("salida", 1000, "bolsas", user_id=uid)
    assert m["turno_id"] == _turno(uid) == _turno()  # hereda el turno de la caja
    assert m["usuario"] == "Caje"  # pero el movimiento queda a su nombre
    assert [x["id"] for x in cj.list_movimientos()] == [m["id"]]


def test_sin_turno_se_rechaza(temp_db):
    turno_service.close_turn(_turno(), 0, 1)
    with pytest.raises(ValueError, match="sin un turno abierto"):
        cj.registrar_movimiento("entrada", 1000, "sencillo")
    assert cj.list_movimientos() == []


@pytest.mark.parametrize("tipo,monto,motivo", [
    ("entrada", 1000, ""), ("entrada", 1000, "   "), ("salida", 1000, None),
    ("entrada", 0, "x"), ("salida", -5, "x"), ("entrada", 10.5, "x"), ("entrada", "1000", "x"),
    ("entrada", True, "x"), ("retiro", 1000, "x"),
])
def test_motivo_vacio_monto_o_tipo_invalido(temp_db, tipo, monto, motivo):
    with pytest.raises(ValueError):
        cj.registrar_movimiento(tipo, monto, motivo)
    with db_manager.get_conn() as con:
        assert con.execute("SELECT COUNT(*) FROM movimientos_caja").fetchone()[0] == 0


# ---------- cierre ----------
def test_cierre_con_movimientos_cuadra_en_cero(temp_db):
    turno_service.close_turn(_turno(), 0, 1)
    turno_service.open_turn(1, "Caja 1", 10000)
    _venta_efectivo(3000)
    cj.registrar_movimiento("entrada", 5000, "sencillo")
    cj.registrar_movimiento("salida", 2500, "pago repartidor")
    tid = _turno()
    assert turno_service.get_expected_cash(tid) == 10000 + 3000 + 5000 - 2500
    res = turno_service.close_turn(tid, 15500, 1)
    assert (res["efectivo_esperado"], res["diferencia"], res["tarjeta"]) == (15500, 0, 0)
    assert [m["tipo"] for m in res["movimientos"]] == ["entrada", "salida"]


def test_tarjeta_no_cambia(temp_db):
    tid = _turno()
    antes = turno_service.get_card_total(tid)
    cj.registrar_movimiento("salida", 700, "x")
    assert turno_service.get_card_total(tid) == antes


def test_anulado_no_afecta_el_esperado_y_queda_quien_y_cuando(temp_db):
    tid = _turno()
    base = turno_service.get_expected_cash(tid)
    m = cj.registrar_movimiento("salida", 4000, "retiro")
    assert turno_service.get_expected_cash(tid) == base - 4000
    a = cj.anular_movimiento(m["id"])
    assert (a["estado"], a["anulado_por"]) == ("anulado", "AdminTest") and a["anulado_en"]
    assert turno_service.get_expected_cash(tid) == base
    with pytest.raises(ValueError, match="ya está anulado"):
        cj.anular_movimiento(m["id"])
    assert len(cj.list_movimientos()) == 1  # no se borra


def test_cajero_no_anula(temp_db):
    uid = _cajero()
    m = cj.registrar_movimiento("salida", 1000, "bolsas", user_id=uid)
    with pytest.raises(session.SinPermisoError):
        cj.anular_movimiento(m["id"], user_id=uid)
    assert cj.list_movimientos(user_id=uid)[0]["estado"] == "vigente"


def test_turno_cerrado_no_se_anula_y_se_corrige_en_el_siguiente(temp_db):
    m = cj.registrar_movimiento("salida", 1000, "error de monto")
    cerrado = _turno()
    turno_service.close_turn(cerrado, 0, 1)
    with pytest.raises(ValueError, match="cerrado"):
        cj.anular_movimiento(m["id"])
    assert cj.list_turno(cerrado)[0]["estado"] == "vigente"
    turno_service.open_turn(1, "Caja 1", 0)
    c = cj.registrar_movimiento("entrada", 1000, "corrige salida del turno anterior")
    assert c["turno_id"] != cerrado


def test_anular_inexistente(temp_db):
    with pytest.raises(ValueError, match="no existe"):
        cj.anular_movimiento(999)


# ---------- no son ventas ----------
def test_no_aparecen_en_reportes_ni_csv(temp_db, tmp_path):
    sale_id = _venta_efectivo(3000)
    antes = report_service.summary(HOY, HOY)
    ventas_antes = report_service.list_sales(HOY, HOY)
    cj.registrar_movimiento("entrada", 50000, "sencillo")
    cj.registrar_movimiento("salida", 20000, "pago proveedor")
    assert report_service.summary(HOY, HOY) == antes
    assert report_service.list_sales(HOY, HOY) == ventas_antes
    assert report_service.daily_totals(HOY, HOY)[0]["total"] == 3000
    destino = tmp_path / "r.csv"
    ReportesView(FakePage(), get_theme("lila"))._save_csv_to(str(destino), HOY, HOY)
    with open(destino, encoding="utf-8-sig") as f:
        filas = list(csv.reader(f))
    assert [f[1:] for f in filas[1:]] == [["Venta", str(sale_id), "3000", "0", "0"]]


# ---------- licencia ----------
def test_solo_lectura_bloquea_registrar_y_anular(temp_db):
    m = cj.registrar_movimiento("salida", 1000, "x")
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(licencia.SoloLecturaError):
        cj.registrar_movimiento("entrada", 1000, "x")
    with pytest.raises(licencia.SoloLecturaError):
        cj.anular_movimiento(m["id"])
    assert [x["estado"] for x in cj.list_movimientos()] == ["vigente"]


# ---------- migracion ----------
def test_migracion_con_datos_existentes(temp_db):
    _venta_efectivo(2000)
    with db_manager.get_conn() as con:
        con.execute("DROP TABLE movimientos_caja")  # base anterior a la Fase AG
        con.commit()
    db_manager.migrate_movimientos_caja_ag()
    m = cj.registrar_movimiento("entrada", 100, "x")
    db_manager.migrate_movimientos_caja_ag()
    db_manager.bootstrap()
    assert [x["id"] for x in cj.list_movimientos()] == [m["id"]]
    assert turno_service.get_expected_cash(_turno()) == 2000 + 100
    with db_manager.get_conn() as con:
        with pytest.raises(Exception):  # la base tambien rechaza montos y motivos invalidos
            con.execute("INSERT INTO movimientos_caja (turno_id, user_id, creado_en, tipo, monto, motivo) "
                        "VALUES (?, 1, 'x', 'entrada', 0, 'x')", (_turno(),))


# ---------- API ----------
@pytest.fixture
def api(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    app = create_app()
    return ApiClient("http://caja1:8780", _FlaskSession(app.test_client()), token=TOKEN), app


def test_api_paridad_con_local(api):
    cliente, _ = api
    m = cliente.registrar_movimiento_caja("entrada", 3000, "sencillo")
    cliente.registrar_movimiento_caja("salida", 1000, "bolsas")
    # Fase AR: el turno es el de la caja cliente que llama, no el de la Caja 1
    assert m["turno_id"] == turno_service.get_open_turn(1, caja_id=CAJA_ID_TESTS)["id"] != _turno()
    assert cliente.list_movimientos_caja() == cj.list_movimientos(caja_id=CAJA_ID_TESTS)
    a = cliente.anular_movimiento_caja(m["id"])
    assert a["estado"] == "anulado"
    assert cliente.list_movimientos_caja() == cj.list_movimientos(caja_id=CAJA_ID_TESTS)
    assert LocalBackend().list_movimientos_caja() == []


def test_api_usa_el_turno_de_la_caja_que_llama(api):
    _, app = api
    uid = us.create_user("Remoto", "cajero", "1357")
    turno = turno_service.open_turn(uid, "Caja 2", 0, caja_id="2" * 32)
    c = app.test_client()
    h = {"X-Caja-Token": TOKEN, "X-User-Id": str(uid), "X-Caja-Id": "2" * 32}
    r = c.post("/api/caja/movimientos", json={"tipo": "salida", "monto": 500, "motivo": "x", "turno_id": 1},
               headers=h)
    assert r.status_code == 201 and r.get_json()["turno_id"] == turno  # turno_id del body se ignora
    # Fase AR: X-Caja-Nombre ya no decide el turno; otra caja (otro id) sin turno es rechazada
    r = c.post("/api/caja/movimientos", json={"tipo": "salida", "monto": 500, "motivo": "x"},
               headers=dict(h, **{"X-Caja-Id": "3" * 32, "X-Caja-Nombre": "Caja 2"}))
    assert r.status_code == 409


def test_api_errores_y_permisos(api):
    cliente, app = api
    m = cliente.registrar_movimiento_caja("salida", 1000, "x")
    for llamada, status in ((lambda: cliente.registrar_movimiento_caja("salida", 0, "x"), 400),
                            (lambda: cliente.registrar_movimiento_caja("salida", "mil", "x"), 400),
                            (lambda: cliente.registrar_movimiento_caja("salida", 100, None), 400),
                            (lambda: cliente.registrar_movimiento_caja("salida", 100, " "), 409),
                            (lambda: cliente.anular_movimiento_caja(999), 404)):
        with pytest.raises(ApiError) as exc:
            llamada()
        assert exc.value.status == status
    assert app.test_client().get("/api/caja/movimientos").status_code == 401
    sin_usuario = app.test_client().get("/api/caja/movimientos", headers={"X-Caja-Token": TOKEN, "X-User-Id": ""})
    assert sin_usuario.status_code == 401  # sin token de sesion (QA 0.2.2)
    uid = _cajero()
    session.iniciar(us.get_user(uid))
    with pytest.raises(ApiError) as exc:
        cliente.anular_movimiento_caja(m["id"])
    assert exc.value.status == 403
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(ApiError) as exc:
        cliente.registrar_movimiento_caja("entrada", 100, "x")
    assert exc.value.status == 403
    assert [x["estado"] for x in cj.list_movimientos(caja_id=CAJA_ID_TESTS)] == ["vigente"]


# ---------- interfaz ----------
def _dialogo(page):
    return next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)


def test_ui_registra_lista_y_anula_sin_mostrar_esperado(temp_db):
    page = FakePage()
    turnos_view.movimientos_caja_dialog(page, LocalBackend())
    dlg = _dialogo(page)
    _, tipo, monto, motivo, error, _, _, lista = dlg.content.controls
    tipo.value, monto.value, motivo.value = "entrada", "$5.000", "sencillo"
    next(a for a in dlg.actions if isinstance(a, ft.FilledButton)).on_click(None)
    assert error.value == "" and cj.list_movimientos()[0]["monto"] == 5000
    fila = lista.controls[0]
    texto = fila.controls[0].value
    assert "+$5.000" in texto and "sencillo" in texto
    assert texto.startswith(datetime.date.today().strftime("%d-%m-%Y"))
    assert "esperado" not in " ".join(c.value for c in dlg.content.controls if isinstance(c, ft.Text)).lower()
    fila.controls[1].on_click(None)  # anular (admin)
    assert cj.list_movimientos()[0]["estado"] == "anulado"
    assert "anulado por AdminTest" in lista.controls[0].controls[0].value
    motivo.value, monto.value = "", "100"
    next(a for a in dlg.actions if isinstance(a, ft.FilledButton)).on_click(None)
    assert "motivo" in error.value.lower()


def test_ui_cajero_no_ve_anular_y_solo_lectura_deshabilita(temp_db):
    uid = _cajero()
    cj.registrar_movimiento("salida", 1000, "bolsas", user_id=uid)
    session.iniciar(us.get_user(uid))
    page = FakePage()
    turnos_view.movimientos_caja_dialog(page, LocalBackend())
    lista = _dialogo(page).content.controls[-1]
    assert len(lista.controls[0].controls) == 1  # solo el texto, sin boton anular
    page = FakePage()
    turnos_view.movimientos_caja_dialog(page, LocalBackend(), read_only=True)
    assert next(a for a in _dialogo(page).actions if isinstance(a, ft.FilledButton)).disabled


def test_ui_cierre_muestra_movimientos(temp_db):
    cj.registrar_movimiento("salida", 1500, "pago repartidor")
    page = FakePage()
    turnos_view.close_turn_dialog(page, lambda: None)
    dlg = page.overlay[0]
    dlg.content.controls[1].value = "0"
    dlg.actions[1].on_click(None)
    textos = [c.value for c in page.overlay[1].content.controls]
    assert "Movimientos de caja" in textos and any("-$1.500" in t and "pago repartidor" in t for t in textos)


def test_pos_tiene_boton_movimiento_de_caja(temp_db, tmp_path, monkeypatch):
    from tests.test_turno_ui import _buscar
    from tests.test_usuarios_w import _abiertos, _main
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    page = _main()
    btn = next(b for b in (_buscar(c, lambda x: getattr(x, "content", None) == "Movimiento de caja")
                           for c in page.controls) if b)
    btn.on_click(None)
    assert [d.title.value for d in _abiertos(page)] == ["Movimientos de caja"]
