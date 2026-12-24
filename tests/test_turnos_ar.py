"""Fase AR: turnos remotos con su caja correcta (identidad = caja_id admitido por la Fase AQ)."""

import flet as ft
import pytest
import requests
from urllib3.exceptions import MaxRetryError, NewConnectionError

from core import caja_service as cj
from core import db_manager, licencia, session, turno_service
from core import product_service as ps
from core import user_service as us
from flet_app import turnos_view
from flet_app.api_client import ApiError, SinConexion
from flet_app.backend import LocalBackend, RemoteBackend
from tests.test_cajas_aq import A, B, C, TOKEN, _licencia, caja1  # noqa: F401  (fixture)
from tests.test_flet_reportes_config import FakePage
from tests.test_usuarios_w import _FlaskSession

ADMIN = {"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1}


@pytest.fixture
def red(caja1):  # noqa: F811
    """Caja 1 con licencia de 3 cajas, una cajera y una admin con PIN, y dos productos."""
    _licencia(3)
    ana = us.create_user("Ana", "cajero", "1357")
    jefa = us.create_user("Jefa", "admin", "2468")
    p = {"u1000": ps.create_product("Lager", 1000, stock=100),
         "u2000": ps.create_product("Stout", 2000, stock=100),
         "kilo": ps.create_product("Queso", 10000, stock=5000, sale_mode="peso")}
    return caja1, ana, jefa, p


def _remota(c, caja_id, nombre="Caja 2"):
    return RemoteBackend("http://caja1:8780", _FlaskSession(c), TOKEN, caja_id=caja_id, caja_nombre=nombre)


def _como(uid):
    session.iniciar(ADMIN if uid == 1 else us.get_user(uid))


def _vender(b, pid, qty=1, precio=1000, metodo="efectivo", **kw):
    tid = b.create_ticket()
    b.add_item(tid, pid, qty, precio)
    return b.cobrar(tid, metodo, **kw)[0]


def _turno_de(sale_id):
    with db_manager.get_conn() as con:
        return con.execute("SELECT turno_id FROM sales WHERE id=?", (sale_id,)).fetchone()[0]


def _turno_row(tid):
    with db_manager.get_conn() as con:
        return con.execute("SELECT caja, caja_id, cerrado_en FROM turnos WHERE id=?", (tid,)).fetchone()


def _caja1_local():
    return turno_service.get_open_turn(1, "Caja 1")["id"]


# ---------- Caja 1 + dos clientes ----------
def test_caja1_y_dos_clientes_con_turnos_simultaneos_y_cierres_exactos(red):
    c, ana, jefa, p = red
    a, b = _remota(c, A, "Caja Ñuñoa"), _remota(c, B, "Barra José")
    _como(ana)
    ta = a.abrir_turno(1000)
    _como(jefa)
    tb = b.abrir_turno(2000)
    assert _turno_row(ta)[:2] == ("Caja Ñuñoa", A) and _turno_row(tb)[:2] == ("Barra José", B)

    _como(ana)
    sa = _vender(a, p["u1000"], 3)
    _como(jefa)
    sb = _vender(b, p["u2000"], 2)
    _como(1)
    s1 = _vender(LocalBackend(), p["u1000"], 1)  # la Caja 1 local sigue en su turno "Caja 1"
    assert (_turno_de(sa), _turno_de(sb), _turno_de(s1)) == (ta, tb, _caja1_local())

    _como(ana)
    res = a.cerrar_turno(4000)
    assert (res["efectivo_esperado"], res["diferencia"]) == (1000 + 3000, 0)
    assert _turno_row(tb)[2] is None and _turno_row(_caja1_local())[2] is None  # las demas siguen abiertas
    _como(jefa)
    sb2 = _vender(b, p["u2000"])  # cerrar A no bloquea B
    assert _turno_de(sb2) == tb
    assert b.cerrar_turno(8000)["efectivo_esperado"] == 2000 + 4000 + 2000
    assert turno_service.get_expected_cash(_caja1_local()) == 1000


def test_mismo_usuario_en_dos_cajas_no_mezcla_turnos(red):
    c, ana, _, p = red
    a, b = _remota(c, A), _remota(c, B)
    _como(ana)
    ta, tb = a.abrir_turno(0), b.abrir_turno(500)
    assert ta != tb
    with pytest.raises(ApiError) as e:
        a.abrir_turno(0)
    assert e.value.status == 409  # ya tiene uno en esta caja
    assert _turno_de(_vender(a, p["u1000"])) == ta
    assert _turno_de(_vender(b, p["u2000"], precio=2000)) == tb
    assert a.cerrar_turno(1000)["diferencia"] == 0
    assert b.turno_actual()["id"] == tb and a.turno_actual() is None
    assert _turno_de(_vender(b, p["u1000"])) == tb
    assert b.cerrar_turno(3500)["efectivo_esperado"] == 3500


# ---------- todas las operaciones en su turno ----------
def test_operaciones_quedan_en_el_turno_de_su_caja(red):
    c, ana, jefa, p = red
    a = _remota(c, A)
    _como(jefa)
    t = a.abrir_turno(0)
    caja1_antes = turno_service.get_expected_cash(_caja1_local())

    efectivo = _vender(a, p["u1000"])                                                  # +1000
    mixta = _vender(a, p["u2000"], precio=2000, metodo="mixto", monto_efectivo=1500)   # +1500 / tarjeta 500
    peso = _vender(a, p["kilo"], qty=500, precio=10000, metodo="debito")               # tarjeta 5000
    tid = a.create_ticket()
    a.add_item(tid, p["u1000"], 3, 1000)
    dividida, _ = a.cobrar_por_monto(tid, [{"medio": "efectivo", "monto": 1000},
                                           {"medio": "credito", "monto": 2000}])      # +1000 / tarjeta 2000
    cid = a.create_cliente_fiado("Juana")
    fiada = _vender(a, p["u2000"], precio=2000, metodo="fiado", cliente_fiado_id=cid)  # no suma
    a.registrar_abono(cid, 1500, "efectivo")                                           # +1500
    desc = _vender(a, p["u2000"], precio=2000, descuento_tipo="monto", descuento_valor=200)  # +1800
    a.registrar_movimiento_caja("entrada", 500, "sencillo")                            # +500
    a.registrar_movimiento_caja("salida", 300, "bolsas")                               # -300
    item = a.detalle_devolucion(efectivo)["lineas"][0]["id"]
    a.devolver_venta(efectivo, [{"sale_item_id": item, "qty": 1}], "efectivo")         # -1000
    a.annul_sale(desc)                                                                 # -1800

    assert {_turno_de(s) for s in (efectivo, mixta, peso, dividida, fiada, desc)} == {t}
    with db_manager.get_conn() as con:
        assert con.execute("SELECT DISTINCT turno_id FROM abonos").fetchall() == [(t,)]
        assert con.execute("SELECT DISTINCT turno_id FROM devoluciones").fetchall() == [(t,)]
        assert con.execute("SELECT DISTINCT turno_id FROM movimientos_caja").fetchall() == [(t,)]
    assert [m["turno_id"] for m in a.list_movimientos_caja()] == [t, t]
    assert turno_service.get_expected_cash(_caja1_local()) == caja1_antes  # la Caja 1 no recibe nada
    res = a.cerrar_turno(4200)
    assert (res["efectivo_esperado"], res["diferencia"], res["tarjeta"]) == (4200, 0, 500 + 5000 + 2000)
    d = a.detalle_turno(t)
    assert d["caja"] == "Caja 2" and [x["monto"] for x in d["movimientos"]] == [500, 300]


# ---------- rechazos ----------
def test_cliente_sin_turno_no_usa_el_de_otra_caja(red):
    c, ana, _, p = red
    a, b = _remota(c, A), _remota(c, B)
    _como(ana)
    b.abrir_turno(0)
    # La Caja 1 local ya tiene su turno abierto (conftest) y Ana lo heredaria ahi;
    # eso no le da turno en la caja A.
    tid = a.create_ticket()
    a.add_item(tid, p["u1000"], 1, 1000)
    with pytest.raises(ApiError) as e:
        a.cobrar(tid, "efectivo")
    assert e.value.status == 403 and "turno" in str(e.value)
    for llamada in (lambda: a.registrar_movimiento_caja("entrada", 100, "x"),
                    lambda: a.cerrar_turno(0)):
        with pytest.raises(ApiError) as e:
            llamada()
        assert e.value.status == 409
    cid = a.create_cliente_fiado("Pedro")
    with pytest.raises(ApiError):
        a.registrar_abono(cid, 100, "efectivo")
    with db_manager.get_conn() as con:
        assert con.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM movimientos_caja").fetchone()[0] == 0


def test_x_caja_nombre_no_decide_el_turno(red):
    c, *_ = red
    h = {"X-Caja-Token": TOKEN, "X-User-Id": "1", "X-Caja-Id": A, "X-Caja-Nombre": "Caja 1"}
    r = c.post("/api/caja/movimientos", json={"tipo": "entrada", "monto": 100, "motivo": "x"}, headers=h)
    assert r.status_code == 409  # el admin tiene turno en la Caja 1, pero esta caja (A) no
    assert c.get("/api/turno", headers=h).get_json() == {"turno": None}


def test_caja_sin_cupo_o_id_invalido_no_abre_turno(red):
    c, ana, *_ = red
    _licencia(2)
    _como(ana)
    _remota(c, A).abrir_turno(0)
    with pytest.raises(ApiError) as e:
        _remota(c, B).abrir_turno(0)
    assert e.value.status == 401 and "no tiene cupo" in str(e.value)
    with pytest.raises(ApiError) as e:
        _remota(c, "malo").abrir_turno(0)
    assert e.value.status == 401
    with db_manager.get_conn() as con:
        assert con.execute("SELECT caja_id FROM turnos WHERE user_id=?", (ana,)).fetchall() == [(A,)]


class _SinRed:
    def request(self, *a, **k):
        # Como la da requests con la Caja 1 apagada: conexion rechazada, nunca salio nada.
        raise requests.ConnectionError(MaxRetryError(None, "/", NewConnectionError(None, "rechazada")))


def test_sin_conexion_no_abre_turno_ni_toca_la_base_local(red):
    _, ana, *_ = red
    _como(ana)
    offline = RemoteBackend("http://caja1:8780", _SinRed(), TOKEN, caja_id=C)
    with pytest.raises(SinConexion):
        offline.abrir_turno(0)
    page = FakePage()
    turnos_view.open_turn_dialog(page, lambda: None, offline)
    dlg = page.overlay[0]
    dlg.actions[-1].on_click(None)
    assert dlg.open and "sin conexión" in dlg.content.controls[2].value.lower()
    page = FakePage()
    turnos_view.close_turn_dialog(page, lambda: None, offline)
    assert "sin conexión" in page.overlay[0].content.value.lower()
    with db_manager.get_conn() as con:
        assert con.execute("SELECT COUNT(*) FROM turnos WHERE user_id=?", (ana,)).fetchone()[0] == 0


def test_solo_lectura_bloquea_abrir_cobrar_y_cerrar(red):
    c, ana, _, p = red
    a = _remota(c, A)
    _como(ana)
    a.abrir_turno(0)
    tid = a.create_ticket()
    a.add_item(tid, p["u1000"], 1, 1000)
    licencia.set_modo(licencia.SOLO_LECTURA)
    for llamada in (lambda: _remota(c, B).abrir_turno(0), lambda: a.cobrar(tid, "efectivo"),
                    lambda: a.cerrar_turno(0)):
        with pytest.raises(ApiError) as e:
            llamada()
        assert e.value.status == 403
    assert a.turno_actual() is not None  # leer sigue permitido


# ---------- cierre ciego remoto ----------
def test_cierre_remoto_ciego_por_api(red):
    c, ana, _, p = red
    a = _remota(c, A)
    _como(ana)
    page = FakePage()
    turnos_view.open_turn_dialog(page, lambda: None, a)
    dlg = page.overlay[0]
    dlg.content.controls[1].value = "1.000"
    dlg.actions[-1].on_click(None)
    t = a.turno_actual()
    assert set(t) == {"id", "caja", "fondo_inicial", "abierto_en"}  # nada de esperado ni ventas
    assert _turno_row(t["id"])[:2] == ("Caja 2", A)
    _vender(a, p["u1000"], 2)

    page = FakePage()
    turnos_view.close_turn_dialog(page, lambda: None, a)
    dlg = page.overlay[0]
    assert dlg.title.value == "Cerrar Turno (Ciego)"
    assert "esperado" not in dlg.content.controls[0].value.lower().replace("sin ver el esperado", "")
    dlg.content.controls[1].value = "2.500"
    dlg.actions[1].on_click(None)
    textos = [x.value for x in page.overlay[1].content.controls if isinstance(x, ft.Text)]
    assert "Efectivo esperado: $3.000" in textos and "Diferencia: -$500" in textos
    assert _turno_row(t["id"])[2] is not None and _turno_row(_caja1_local())[2] is None
    assert not hasattr(turnos_view, "turno_service")  # el dialogo ya no lee la base local


def test_renombrar_caja_con_turno_abierto_no_lo_pierde(red):
    c, ana, _, p = red
    _como(ana)
    t = _remota(c, A, "Caja 2").abrir_turno(0)
    renombrada = _remota(c, A, "Barra Ñandú")  # misma caja, otro nombre (y podria ser otra IP)
    assert renombrada.turno_actual()["id"] == t
    assert _turno_de(_vender(renombrada, p["u1000"])) == t
    assert renombrada.cerrar_turno(1000)["diferencia"] == 0
    with db_manager.get_conn() as con:
        assert con.execute("SELECT nombre FROM cajas_cliente WHERE caja_id=?", (A,)).fetchone() == ("Barra Ñandú",)
        assert con.execute("SELECT COUNT(*) FROM cajas_cliente").fetchone()[0] == 1  # mismo cupo AQ
    assert _turno_row(t)[:2] == ("Caja 2", A)  # el historico guarda el nombre con que se abrio


# ---------- paridad y migracion ----------
def test_paridad_local_y_remota(red):
    c, ana, _, p = red
    local, remota = LocalBackend(), _remota(c, A)
    _como(1)
    turno_service.close_turn(_caja1_local(), 0, 1)
    _como(ana)
    tl, tr = local.abrir_turno(700), remota.abrir_turno(700)
    assert set(local.turno_actual()) == set(remota.turno_actual())
    assert local.turno_actual()["id"] == tl and remota.turno_actual()["id"] == tr
    assert _turno_row(tl)[:2] == ("Caja 1", None)
    _vender(local, p["u1000"])
    _vender(remota, p["u1000"])
    rl, rr = local.cerrar_turno(1700), remota.cerrar_turno(1700)
    assert set(rl) == set(rr) and rl["efectivo_esperado"] == rr["efectivo_esperado"] == 1700


def test_migracion_idempotente_desde_v2_sin_reescribir_historicos(tmp_path):
    assert db_manager.SCHEMA_VERSION >= 3  # 3: turnos.caja_id (sube en cada fase que cambia el esquema)
    with db_manager.usar_base(str(tmp_path / "v2.db")):
        db_manager.migrar()
        with db_manager.get_conn() as con:
            con.execute("INSERT INTO users (id, nombre, rol, pin_hash, activo) VALUES (1, 'A', 'admin', 'x$x', 1)")
            con.execute("DROP INDEX idx_turnos_abiertos")
            con.execute("ALTER TABLE turnos DROP COLUMN caja_id")
            con.execute("INSERT INTO turnos (user_id, caja, fondo_inicial, abierto_en) "
                        "VALUES (1, 'Caja 2', 0, '2026-01-01 09:00:00')")
            con.execute("PRAGMA user_version = 2")
            con.commit()
        db_manager.migrar()
        db_manager.migrar()
        with db_manager.get_conn() as con:
            assert con.execute("PRAGMA user_version").fetchone()[0] == db_manager.SCHEMA_VERSION
            assert con.execute("SELECT caja, caja_id FROM turnos").fetchall() == [("Caja 2", None)]
        # un turno historico "Caja 2" sin id no se adivina como de ninguna caja cliente
        assert turno_service.get_open_turn(1, caja_id=A) is None
        assert turno_service.get_open_turn(1, "Caja 2") is not None  # solo como caja local, igual que antes
