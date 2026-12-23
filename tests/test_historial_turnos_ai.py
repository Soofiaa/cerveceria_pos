"""Fase AI: historial de turnos (solo admin, conteo ciego, lo guardado al cerrar no se recalcula)."""

import datetime

import flet as ft
import pytest

from core import caja_service as cj
from core import config as core_config
from core import db_manager, licencia, sales_service, session, turno_service
from core import product_service as ps
from core import ticket_service as ts
from core import user_service as us
from flet_app.api_client import ApiClient, ApiError
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend
from flet_app.reportes_view import ReportesView
from flet_app.theme import get_theme
from tests.test_flet_reportes_config import FakePage
from tests.test_usuarios_w import _FlaskSession

TOKEN = "tok-ai"
HOY = datetime.date.today().isoformat()
DINERO = {"contado", "esperado", "diferencia", "cerrado_por", "tarjeta", "movimientos", "devoluciones"}


@pytest.fixture(autouse=True)
def _solo_turnos_de_la_caja_1(request):
    """Fase AR: temp_db abre tambien el turno de la caja cliente de los tests; aqui se cuentan
    turnos de la Caja 1, asi que se quita (los turnos remotos se prueban en test_turnos_ar.py)."""
    if "temp_db" in request.fixturenames:
        request.getfixturevalue("temp_db")
        with db_manager.get_conn() as con:
            con.execute("DELETE FROM turnos WHERE caja_id IS NOT NULL")
            con.commit()


def _turno(uid=1, caja="Caja 1"):
    return turno_service.get_open_turn(uid, caja)["id"]


def _venta(precio, metodo="efectivo"):
    pid = ps.create_product(f"P{precio}-{metodo}", precio, stock=100)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 1, precio)
    sale_id = sales_service.cobrar_ticket(tid, pay_method=metodo)[0]
    with db_manager.get_conn() as con:
        item = con.execute("SELECT id FROM sale_items WHERE sale_id=?", (sale_id,)).fetchone()[0]
    return sale_id, item


def _fechar_apertura(turno_id, valor):
    with db_manager.get_conn() as con:
        con.execute("UPDATE turnos SET abierto_en=? WHERE id=?", (valor, turno_id))
        con.commit()


def _cajero():
    # Un solo turno por caja: hereda el abierto, no abre otro.
    return us.create_user("Caje", "cajero", "1357")


# ---------- migracion y cierre ----------
def test_migracion_dos_veces_y_turno_antiguo_queda_null(temp_db):
    tid = _turno()
    _venta(2000, "debito")
    with db_manager.get_conn() as con:
        con.execute("ALTER TABLE turnos DROP COLUMN tarjeta_total")  # base anterior a la Fase AI
        con.execute("UPDATE turnos SET cerrado_en='2026-01-01 20:00:00', efectivo_contado=0, "
                    "efectivo_esperado=0, diferencia=0, cerrado_por=1 WHERE id=?", (tid,))
        con.commit()
    db_manager.migrate_historial_ai()
    db_manager.migrate_historial_ai()
    db_manager.bootstrap()
    with db_manager.get_conn() as con:
        assert con.execute("SELECT tarjeta_total FROM turnos WHERE id=?", (tid,)).fetchone()[0] is None
    d = turno_service.detalle_turno(tid)
    assert (d["tarjeta"], d["tarjeta_calculada"]) == (2000, True)


def test_cierre_guarda_la_tarjeta(temp_db):
    tid = _turno()
    _venta(3000, "debito")
    _venta(1000)
    assert turno_service.close_turn(tid, 1000, 1)["tarjeta"] == 3000
    with db_manager.get_conn() as con:
        assert con.execute("SELECT tarjeta_total FROM turnos WHERE id=?", (tid,)).fetchone()[0] == 3000
    d = turno_service.detalle_turno(tid)
    assert (d["tarjeta"], d["tarjeta_calculada"]) == (3000, False)


# ---------- listado ----------
def test_lista_por_rango_de_apertura_y_orden(temp_db):
    t1 = _turno()
    turno_service.close_turn(t1, 0, 1)
    t2 = turno_service.open_turn(1, "Caja 1", 500)
    turno_service.close_turn(t2, 500, 1)
    t3 = turno_service.open_turn(1, "Caja 1", 0)
    _fechar_apertura(t1, "2026-03-01 09:00:00")
    _fechar_apertura(t2, "2026-03-02 09:00:00")
    _fechar_apertura(t3, "2026-03-05 09:00:00")
    assert [t["id"] for t in turno_service.list_turns("2026-03-01", "2026-03-02")] == [t2, t1]
    assert [t["id"] for t in turno_service.list_turns("2026-03-02", "2026-03-05")] == [t3, t2]
    assert turno_service.list_turns("2026-03-03", "2026-03-04") == []
    cerrado = turno_service.list_turns("2026-03-02", "2026-03-02")[0]
    assert (cerrado["usuario"], cerrado["caja"], cerrado["fondo"], cerrado["esperado"], cerrado["contado"],
            cerrado["diferencia"], cerrado["cerrado_por"], cerrado["estado"]) == \
        ("AdminTest", "Caja 1", 500, 500, 500, 0, "AdminTest", "cerrado")


# ---------- conteo ciego ----------
def test_turno_abierto_sin_esperado_ni_detalle(temp_db):
    _venta(4000)
    cj.registrar_movimiento("entrada", 1000, "sencillo")
    (t,) = turno_service.list_turns(HOY, HOY)
    assert t["estado"] == "abierto" and t["cerrado"] is None
    assert not DINERO & set(t)
    with pytest.raises(ValueError, match="sigue abierto"):
        turno_service.detalle_turno(t["id"])


# ---------- detalle ----------
def test_detalle_con_movimientos_vigente_y_anulado_y_devoluciones(temp_db):
    tid = _turno()
    sale_id, item = _venta(5000)
    cj.registrar_movimiento("entrada", 2000, "sencillo")
    m = cj.registrar_movimiento("salida", 700, "error")
    cj.anular_movimiento(m["id"])
    sales_service.devolver_venta(sale_id, [{"sale_item_id": item, "qty": 1}], "efectivo")
    turno_service.close_turn(tid, 6000, 1)
    d = turno_service.detalle_turno(tid)
    assert (d["fondo"], d["esperado"], d["contado"], d["diferencia"], d["cerrado_por"]) == \
        (0, 2000, 6000, 4000, "AdminTest")
    assert [(x["tipo"], x["monto"], x["motivo"], x["usuario"], x["estado"]) for x in d["movimientos"]] == \
        [("entrada", 2000, "sencillo", "AdminTest", "vigente"), ("salida", 700, "error", "AdminTest", "anulado")]
    assert [(x["sale_id"], x["monto_total"], x["medio"]) for x in d["devoluciones"]] == [(sale_id, 5000, "efectivo")]


def test_anulacion_posterior_no_reescribe_el_cierre(temp_db):
    tid = _turno()
    efectivo, _ = _venta(4000)
    tarjeta, _ = _venta(3000, "credito")
    turno_service.close_turn(tid, 4000, 1)
    antes = turno_service.detalle_turno(tid)
    turno_service.open_turn(1, "Caja 1", 0)
    sales_service.annul_sale(efectivo)
    sales_service.annul_sale(tarjeta)
    assert turno_service.get_expected_cash(tid) == 0  # recalcular si cambiaria...
    despues = turno_service.detalle_turno(tid)
    assert (despues["esperado"], despues["diferencia"], despues["tarjeta"]) == (4000, 0, 3000)  # ...pero no se hace
    assert despues == antes


def test_detalle_inexistente(temp_db):
    with pytest.raises(ValueError, match="no existe"):
        turno_service.detalle_turno(999)


# ---------- permisos y licencia ----------
def test_cajero_rechazado(temp_db):
    uid = _cajero()
    tid = _turno()
    turno_service.close_turn(tid, 0, 1)
    with pytest.raises(session.SinPermisoError):
        turno_service.list_turns(HOY, HOY, user_id=uid)
    with pytest.raises(session.SinPermisoError):
        turno_service.detalle_turno(tid, user_id=uid)


def test_solo_lectura_puede_ver(temp_db):
    tid = _turno()
    turno_service.close_turn(tid, 0, 1)
    licencia.set_modo(licencia.SOLO_LECTURA)
    assert [t["id"] for t in turno_service.list_turns(HOY, HOY)] == [tid]
    assert turno_service.detalle_turno(tid)["id"] == tid


# ---------- API ----------
@pytest.fixture
def api(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    app = create_app()
    return ApiClient("http://caja1:8780", _FlaskSession(app.test_client()), token=TOKEN), app


def test_api_paridad_con_local(api):
    cliente, _ = api
    cerrado = _turno()
    cj.registrar_movimiento("entrada", 1000, "sencillo")
    _venta(2000, "debito")
    turno_service.close_turn(cerrado, 900, 1)
    turno_service.open_turn(1, "Caja 1", 100)
    assert cliente.list_turns(HOY, HOY) == LocalBackend().list_turns(HOY, HOY)
    assert len(cliente.list_turns(HOY, HOY)) == 2
    assert cliente.detalle_turno(cerrado) == LocalBackend().detalle_turno(cerrado)


def test_api_turno_abierto_sin_dinero(api):
    cliente, _ = api
    _venta(4000)
    (t,) = cliente.list_turns(HOY, HOY)
    assert t["estado"] == "abierto" and not DINERO & set(t)
    with pytest.raises(ApiError) as exc:
        cliente.detalle_turno(t["id"])
    assert exc.value.status == 409
    with pytest.raises(ApiError) as exc:
        cliente.detalle_turno(999)
    assert exc.value.status == 404


def test_api_permisos_rango_y_solo_lectura(api):
    cliente, app = api
    tid = _turno()
    turno_service.close_turn(tid, 0, 1)
    c = app.test_client()
    assert c.get(f"/api/turnos?from={HOY}&to={HOY}").status_code == 401
    sin_usuario = c.get(f"/api/turnos?from={HOY}&to={HOY}", headers={"X-Caja-Token": TOKEN, "X-User-Id": ""})
    assert sin_usuario.status_code == 401  # sin token de sesion (QA 0.2.2)
    uid = _cajero()
    h = {"X-Caja-Token": TOKEN, "X-User-Id": str(uid)}
    assert c.get(f"/api/turnos?from={HOY}&to={HOY}", headers=h).status_code == 403
    assert c.get(f"/api/turnos/{tid}", headers=h).status_code == 403
    assert c.get("/api/turnos?from=hoy&to=x", headers={"X-Caja-Token": TOKEN, "X-User-Id": "1"}).status_code == 400
    licencia.set_modo(licencia.SOLO_LECTURA)
    assert cliente.detalle_turno(tid)["id"] == tid
    # Un solo turno por caja: el cajero no abrio un segundo turno en la Caja 1.
    assert len(cliente.list_turns(HOY, HOY)) == 1


# ---------- interfaz ----------
def _textos(row):
    return [c.content.value if isinstance(c.content, ft.Text) else None for c in row.cells]


def test_ui_tabla_ciega_diferencia_roja_y_detalle(temp_db):
    tid = _turno()
    cj.registrar_movimiento("salida", 500, "bolsas")
    turno_service.close_turn(tid, 1000, 1)  # esperado -500, diferencia +1500
    t2 = turno_service.open_turn(1, "Caja 1", 0)
    turno_service.close_turn(t2, 0, 1)
    with db_manager.get_conn() as con:
        con.execute("UPDATE turnos SET efectivo_contado=0, diferencia=-300, tarjeta_total=NULL WHERE id=?", (t2,))
        con.commit()
    turno_service.open_turn(1, "Caja 1", 2000)
    page = FakePage()
    theme = get_theme("lila")
    view = ReportesView(page, theme)
    view.load_data()
    abierto, negativo, positivo = view.turnos_table.rows
    assert _textos(abierto)[3:8] == ["Abierto", "$2.000", "—", "—", "—"]
    assert negativo.cells[7].content.color == theme["danger"]
    assert positivo.cells[7].content.color is None and _textos(positivo)[7] == "$1.500"
    assert _textos(positivo)[2] == datetime.datetime.strptime(
        turno_service.list_turns(HOY, HOY)[2]["abierto"], "%Y-%m-%d %H:%M:%S").strftime("%d-%m-%Y %H:%M")
    negativo.cells[8].content.on_click(None)
    dlg = next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)
    textos = [c.value for c in dlg.content.controls]
    assert "Tarjeta: $0 (calculada)" in textos and "Sin movimientos." in textos
