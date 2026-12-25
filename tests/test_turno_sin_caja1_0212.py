"""0.2.12 fase 3: turno, sesion y reapertura de la caja adicional sin la Caja 1."""
import contextlib
import json
import os
import time

import flet as ft
import pytest

from conftest import CAJA_ID_TESTS
from core import cola_ventas as cola
from core import copia_caja1 as copia
from core import db_manager, licencia, session, turno_service
from core import user_service as us
from flet_app import api_server, copia_auto, envio_ventas
from flet_app import main as pos_main
from flet_app.api_client import ApiError, SinConexion
from flet_app.sin_caja1 import IngresoSinConexion
from tests.test_venta_rapida_0213 import _ultimo
from tests.test_modo_cliente import TOKEN, FakePage, _conn_bar, _dialogs
from tests.test_vender_sin_caja1_0212 import (_backend, _boton, _cerrar_dialogos, _cobrar, _controles,  # noqa: F401
                                              _cortar, _escanear, _q, _textos, _vender, b, prods, red)


@pytest.fixture
def cajera(red):  # noqa: F811
    return us.create_user("Vale", "cajero")


@pytest.fixture
def al_dia(b, cajera):  # noqa: F811
    """Caja adicional con la copia al dia, incluida la lista de personas."""
    assert copia_auto.actualizar(b)
    return b


def _reabrir(red, nombre="Vale", pin=""):  # noqa: F811
    """El programa se cierra (la memoria se pierde) y se abre de nuevo."""
    session.cerrar()
    b2 = _backend(red)
    b2._headers.pop("X-Session-Token", None)
    b2.start()
    if nombre:
        session.iniciar(b2.login(nombre, pin))
    return b2


def _volver(red, b):  # noqa: F811
    red.alive = True
    envio_ventas.vuelta(b)


def _turnos():
    return _q("SELECT id, fondo_inicial, abierto_en, cerrado_en, efectivo_contado, efectivo_esperado, diferencia FROM turnos "
              "WHERE caja_id=? ORDER BY id", CAJA_ID_TESTS)


# ---------- reabrir ----------
def test_reabrir_sin_caja1_entra_y_sigue_vendiendo_en_el_mismo_turno(al_dia, red, prods):  # noqa: F811
    _cortar(al_dia, red)
    _vender(al_dia, prods["bebida"], 2)
    b2 = _reabrir(red)
    assert b2.sin_caja1 and session.actual()["nombre"] == "Vale"
    t = turno_service.get_open_turn(1, caja_id=CAJA_ID_TESTS)
    assert b2.turno_actual()["id"] == t["id"]
    assert b2.get_product(prods["bebida"])["stock"] == 8
    _vender(b2, prods["bebida"], 1)
    assert [(p["venta"]["user_nombre"], p["venta"]["total"], p["venta"]["turno_id"]) for p in cola.pendientes()] == [
        ("AdminTest", 2000, t["id"]), ("Vale", 1000, t["id"])]
    _volver(red, b2)
    assert not b2.sin_caja1 and cola.pendientes() == []
    assert _q("SELECT total, turno_id FROM sales ORDER BY id") == [(2000, t["id"]), (1000, t["id"])]


def test_reabrir_varias_veces_no_pierde_ni_duplica(al_dia, red, prods):  # noqa: F811
    _cortar(al_dia, red)
    b2 = al_dia
    for _ in range(4):
        _vender(b2, prods["bebida"])
        b2 = _reabrir(red)
    red.alive, red.perder = True, "/api/ventas/sin-conexion"  # la primera respuesta se pierde
    envio_ventas.vuelta(b2)
    b2 = _reabrir(red)
    _volver(red, b2)
    _volver(red, b2)
    assert _q("SELECT COUNT(*), COUNT(DISTINCT op_id), SUM(total) FROM sales") == [(4, 4, 4000)]


def test_reabrir_sin_copia_explica_que_debe_conectarse_una_vez(red, prods):  # noqa: F811
    red.alive = False
    b2 = _reabrir(red, nombre=None)
    assert not b2.sin_caja1
    with pytest.raises(SinConexion):
        b2.list_users()
    assert "primera vez" in b2.motivo_no_vende()


def test_sin_haber_ingresado_no_se_vende(al_dia, red, prods):  # noqa: F811
    red.alive = False
    b2 = _reabrir(red, nombre=None)
    tid = b2.create_ticket("Ticket 1")
    b2.add_item(tid, prods["bebida"], 1, 0)
    with pytest.raises(PermissionError):
        b2.cobrar(tid, "efectivo", expected_total=1000)
    assert cola.pendientes() == []


def test_avisa_el_ticket_a_medio_armar(al_dia, red, prods):  # noqa: F811
    _cortar(al_dia, red)
    tid = al_dia.create_ticket("Ticket 7")
    al_dia.add_item(tid, prods["bebida"], 3, 0)
    b2 = _reabrir(red)
    (t,) = b2.tickets_a_medias()
    assert (t["nombre"], t["n"], t["total"], t["local"]) == ("Ticket 7", 1, 3000, True)
    b2.olvidar_tickets_a_medias()
    assert b2.tickets_a_medias() == [] and _reabrir(red).tickets_a_medias() == []


def test_el_ticket_cobrado_no_se_avisa_aunque_se_corte_la_luz_justo_despues(al_dia, red, prods, monkeypatch):  # noqa: F811
    """La venta ya esta en la cola: decir «no se cobró» haria cobrar dos veces."""
    _cortar(al_dia, red)
    tid = al_dia.create_ticket("Ticket 7")
    al_dia.add_item(tid, prods["bebida"], 3, 0)
    monkeypatch.setattr(al_dia, "_anotar", lambda *a, **k: None)  # la luz se va antes de anotar nada mas
    al_dia.cobrar(tid, "efectivo", expected_total=3000)
    assert _reabrir(red).tickets_a_medias() == []


@pytest.mark.parametrize("con_red", [True, False])
def test_ticket_de_la_caja1_a_medias_solo_se_avisa_si_no_se_ve(al_dia, red, prods, con_red):  # noqa: F811
    tid = al_dia.create_ticket("Ticket 9")
    al_dia.add_item(tid, prods["bebida"], 1, 0)
    red.alive = con_red
    avisos = _reabrir(red).tickets_a_medias()
    assert [(t["nombre"], t["local"]) for t in avisos] == ([] if con_red else [("Ticket 9", False)])


def test_corte_de_luz_justo_al_cobrar_con_conexion_dice_que_se_revise(al_dia, red, prods, monkeypatch):  # noqa: F811
    tid = al_dia.create_ticket("Ticket 9")
    al_dia.add_item(tid, prods["bebida"], 1, 0)

    def se_va_la_luz(*a, **k):
        al_dia._anotar = lambda *a, **k: None  # de aqui en adelante el programa ya no existe
        raise KeyboardInterrupt
    red.request = se_va_la_luz
    with pytest.raises(KeyboardInterrupt):
        al_dia.cobrar(tid, "efectivo", expected_total=1000)
    del red.request
    red.alive = False
    (t,) = _reabrir(red).tickets_a_medias()
    assert t["cobrando"]


# ---------- ingreso sin conexion ----------
def test_cajera_entra_sin_pin_y_admin_no_entra_sin_conexion(al_dia, red):  # noqa: F811
    _cortar(al_dia, red)
    b2 = _reabrir(red, nombre=None)
    assert {u["nombre"]: u["requiere_pin"] for u in b2.list_users()} == {"AdminTest": True, "Vale": False}
    for pin in ("", "1234", "0000"):
        with pytest.raises(IngresoSinConexion, match="administrador no puede ingresar"):
            b2.login("AdminTest", pin)
    assert session.actual() is None
    assert b2.login("Nadie", "") is None
    u = b2.login("Vale", "")
    assert u["rol"] == "cajero" and u["id"]


def test_quien_ya_estaba_dentro_puede_volver_a_elegirse(al_dia, red):  # noqa: F811
    _cortar(al_dia, red)
    assert al_dia.login("AdminTest", "")["rol"] == "admin"


def test_en_esta_caja_no_queda_el_pin_ni_su_hash_ni_la_clave(al_dia, red):  # noqa: F811
    us.create_user("Jefa", "admin", "4321")
    copia_auto.actualizar(al_dia)
    _cortar(al_dia, red)
    with pytest.raises(IngresoSinConexion):
        al_dia.login("Jefa", "4321")
    hashes = [h.split("$")[1].encode() for (h,) in _q("SELECT pin_hash FROM users WHERE id<>1")]
    for raiz, _d, archivos in os.walk(copia.carpeta()):
        for a in archivos:
            crudo = open(os.path.join(raiz, a), "rb").read()
            assert not any(h in crudo for h in hashes) and TOKEN.encode() not in crudo and b"4321" not in crudo


def test_admin_entra_con_su_pin_si_la_caja1_ya_volvio(al_dia, red):  # noqa: F811
    us.create_user("Jefa", "admin", "4321")
    copia_auto.actualizar(al_dia)
    red.alive = False
    b2 = _reabrir(red, nombre=None)
    red.alive = True
    assert b2.login("Jefa", "1111") is None
    assert b2.login("Jefa", "4321")["rol"] == "admin"


# ---------- la sesion no vence en medio del corte ----------
def _token(uid, caja=CAJA_ID_TESTS, hace_h=0.0):
    return api_server._emitir_token_sesion(uid, caja, ahora=time.time() - hace_h * 3600)


@pytest.fixture
def token_propio(red, monkeypatch):  # noqa: F811
    """conftest agrega un token valido si no viene ninguno: aqui la caja manda siempre el suyo."""
    real = red._c.open

    def abrir(*a, **k):
        h = dict(k.get("headers") or {})
        h.setdefault("X-Session-Token", "sin-sesion")
        return real(*a, **dict(k, headers=h))
    monkeypatch.setattr(red._c, "open", abrir)


def test_token_vencido_en_el_corte_se_renueva_solo(al_dia, red, prods, token_propio):  # noqa: F811
    al_dia._session_token = _token(1, hace_h=11.9)
    al_dia.turno_actual()
    _cortar(al_dia, red)
    al_dia._session_token = _token(1, hace_h=30)  # paso la noche sin la Caja 1
    _vender(al_dia, prods["bebida"])
    assert session.actual()["nombre"] == "AdminTest"
    _volver(red, al_dia)
    assert cola.pendientes() == [] and not al_dia.sin_caja1
    al_dia.list_products("beb")
    assert api_server._usuario_de_token_sesion(al_dia._session_token, CAJA_ID_TESTS)["id"] == 1


def test_sin_corte_la_sesion_vence_como_siempre(al_dia, red, token_propio):  # noqa: F811
    al_dia._session_token = _token(1)
    al_dia.list_products("beb")
    al_dia._session_token = _token(1, hace_h=13)
    with pytest.raises(ApiError) as e:
        al_dia.list_products("beb")
    assert e.value.status == 401 and "Cambiar usuario" in str(e.value)


def test_cajera_que_entro_sin_conexion_queda_conectada_al_volver(al_dia, red, prods, token_propio, cajera):  # noqa: F811
    al_dia._session_token = _token(1)
    _cortar(al_dia, red)
    b2 = _reabrir(red)
    _vender(b2, prods["bebida"])
    assert b2.con_sesion and not b2._session_token
    _volver(red, b2)
    assert _q("SELECT user_id FROM sales") == [(cajera,)] and b2._session_token
    assert b2.list_products("beb")


def test_cambiar_a_cajera_sin_conexion_no_deja_la_llave_del_admin(al_dia, red, token_propio, cajera):  # noqa: F811
    al_dia._session_token = _token(1)
    _cortar(al_dia, red)
    session.iniciar(al_dia.login("Vale", ""))
    assert not al_dia._session_token
    _volver(red, al_dia)
    al_dia.list_products("beb")
    assert api_server._usuario_de_token_sesion(al_dia._session_token, CAJA_ID_TESTS)["id"] == cajera


@pytest.mark.parametrize("token,sirve", [
    (lambda: _token(1, hace_h=13), True), (lambda: _token(1, hace_h=24 * 9), False),
    (lambda: _token(1, caja="otra-caja", hace_h=13), False), (lambda: "v1.x.y", False),
    (lambda: _token(1, hace_h=13)[:-3] + "abc", False), (lambda: "", False)])
def test_renovar_solo_con_una_llave_autentica_de_esta_caja_y_reciente(red, token, sirve):  # noqa: F811
    r = red._c.post("/api/sesion/renovar", headers={"X-Caja-Token": TOKEN, "X-Caja-Id": CAJA_ID_TESTS,
                                                    "X-Session-Token": token() or "no"})
    assert r.status_code == (200 if sirve else 401), r.get_json()
    if sirve:
        assert r.get_json()["id"] == 1 and "pin" not in json.dumps(r.get_json())


def test_renovar_no_revive_a_una_persona_desactivada(red, cajera):  # noqa: F811
    t = _token(cajera, hace_h=13)
    us.update_user_status(cajera, 0)
    r = red._c.post("/api/sesion/renovar", headers={"X-Caja-Token": TOKEN, "X-Caja-Id": CAJA_ID_TESTS, "X-Session-Token": t})
    assert r.status_code == 401


def test_persona_desactivada_en_el_corte_sus_ventas_esperan_a_otra_sesion(al_dia, red, prods, token_propio, cajera):  # noqa: F811
    us.create_user("Seba", "cajero")
    copia_auto.actualizar(al_dia)
    _cortar(al_dia, red)
    b2 = _reabrir(red)
    _vender(b2, prods["bebida"])
    with db_manager.get_conn() as con:  # el admin la desactiva en la Caja 1
        con.execute("UPDATE users SET activo=0 WHERE id=?", (cajera,))
    _volver(red, b2)
    assert len(cola.pendientes()) == 1 and "Cambiar usuario" in b2.envio["error"]
    session.iniciar(b2.login("Seba", ""))
    _volver(red, b2)
    assert _q("SELECT user_id FROM sales") == [(cajera,)] and cola.pendientes() == []


# ---------- cerrar turno con ventas por enviar ----------
def test_cierre_sin_conexion_llega_despues_de_sus_ventas_y_cuadra(al_dia, red, prods):  # noqa: F811
    t = al_dia.turno_actual()
    tid = al_dia.create_ticket("Ticket 1")
    al_dia.add_item(tid, prods["bebida"], 1, 0)
    al_dia.cobrar(tid, "efectivo", expected_total=1000)
    _cortar(al_dia, red)
    _vender(al_dia, prods["bebida"], 2)
    _vender(al_dia, prods["bebida"], 1, "debito")
    _vender(al_dia, prods["bebida"], 3, "mixto", monto_efectivo=500)
    assert al_dia.ventas_por_enviar_turno() == {"n": 3, "total": 6000}
    res = al_dia.cerrar_turno(t["fondo_inicial"] + 3500)
    assert res["sin_conexion"] and res["por_enviar"] == {"n": 3, "total": 6000}
    assert "efectivo_esperado" not in res and al_dia.turno_actual() is None
    with pytest.raises(ValueError, match="turno abierto"):
        _vender(al_dia, prods["bebida"])
    assert _turnos()[-1][3] is None
    _volver(red, al_dia)
    tid_, fondo, _a, cerrado, contado, esperado, dif = _turnos()[-1]
    assert (tid_, contado, esperado, dif) == (t["id"], fondo + 3500, fondo + 3500, 0) and cerrado
    d = turno_service.detalle_turno(t["id"])
    assert d["por_enviar"] == {"n": 3, "total": 6000, "llegaron": 3} and d["tarjeta"] == 3500
    assert any("diferencia $0" in a for a in cola.avisos()) and al_dia.turno_actual() is None


def test_cierre_con_conexion_y_una_venta_que_todavia_no_llega(al_dia, red, prods, monkeypatch):  # noqa: F811
    """El conteo ya incluye esa plata: el esperado tambien, y no cambia cuando la venta llega."""
    t = al_dia.turno_actual()
    _cortar(al_dia, red)
    _vender(al_dia, prods["bebida"], 2)
    _vender(al_dia, prods["bebida"], 1, "transferencia")
    real = api_server.ventas_sin_caja1.registrar
    monkeypatch.setattr(api_server.ventas_sin_caja1, "registrar", lambda v: 1 / 0)
    _volver(red, al_dia)
    assert not al_dia.sin_caja1 and cola.resumen()["n"] == 2
    res = al_dia.cerrar_turno(t["fondo_inicial"] + 2000)
    assert res["diferencia"] == 0 and res["por_enviar"] == {"n": 2, "total": 3000, "llegaron": 0} and res["transferencia"] == 1000
    antes = _turnos()[-1]
    assert turno_service.detalle_turno(t["id"])["por_enviar"]["llegaron"] == 0
    nuevo = al_dia.abrir_turno(7000)
    monkeypatch.setattr(api_server.ventas_sin_caja1, "registrar", real)
    _volver(red, al_dia)
    assert _q("SELECT DISTINCT turno_id FROM sales") == [(t["id"],)] and nuevo != t["id"]
    assert _turnos()[-2] == antes and turno_service.detalle_turno(t["id"])["por_enviar"]["llegaron"] == 2
    assert turno_service.get_expected_cash(nuevo) == 7000


def test_venta_ya_registrada_con_respuesta_perdida_no_se_cuenta_dos_veces_al_cerrar(al_dia, red, prods):  # noqa: F811
    t = al_dia.turno_actual()
    _cortar(al_dia, red)
    _vender(al_dia, prods["bebida"], 2)
    api_server.ventas_sin_caja1.registrar(cola.pendientes()[0]["venta"])  # llego, pero la caja no lo supo
    red.alive, al_dia.sin_caja1 = True, False
    res = al_dia.cerrar_turno(t["fondo_inicial"] + 2000)
    assert res["efectivo_esperado"] == t["fondo_inicial"] + 2000 and res["diferencia"] == 0


def test_se_corta_justo_al_cerrar_y_no_se_cierra_dos_veces(al_dia, red, prods):  # noqa: F811
    from flet_app.intencion import Intencion
    t = al_dia.turno_actual()
    red.perder = "/api/turno/cerrar"
    res = Intencion().ejecutar(al_dia.cerrar_turno, t["fondo_inicial"])
    assert res["sin_conexion"] and _turnos()[-1][3]
    antes = _turnos()
    _volver(red, al_dia)
    assert _turnos() == antes and cola.turnos_por_enviar() == 0


def test_cierre_pendiente_sobrevive_a_cerrar_el_programa(al_dia, red, prods):  # noqa: F811
    t = al_dia.turno_actual()
    _cortar(al_dia, red)
    _vender(al_dia, prods["bebida"])
    al_dia.cerrar_turno(t["fondo_inicial"] + 1000)
    b2 = _reabrir(red)
    assert b2.turno_actual() is None  # no revive el turno que la Caja 1 todavia ve abierto
    red.alive = True
    b3 = _reabrir(red, "Vale")
    envio_ventas.vuelta(b3)
    assert b3.turno_actual() is None and _turnos()[-1][6] == 0


# ---------- abrir turno sin conexion ----------
def test_turno_nuevo_sin_conexion_viaja_antes_que_sus_ventas(al_dia, red, prods):  # noqa: F811
    t = al_dia.turno_actual()
    _cortar(al_dia, red)
    _vender(al_dia, prods["bebida"])
    al_dia.cerrar_turno(t["fondo_inicial"] + 1000)
    al_dia.abrir_turno(5000)
    assert al_dia.turno_actual()["fondo_inicial"] == 5000
    with pytest.raises(ValueError, match="ya tiene un turno abierto"):
        al_dia.abrir_turno(1)
    b2 = _reabrir(red)
    assert b2.turno_actual()["fondo_inicial"] == 5000
    _vender(b2, prods["bebida"], 2)
    red.alive, red.perder = True, "/api/turno/sin-conexion"
    envio_ventas.vuelta(b2)
    assert b2.sin_caja1
    _volver(red, b2)
    filas = _turnos()
    assert len(filas) == 2 and filas[0][0] == t["id"] and filas[0][6] == 0
    nuevo = filas[1]
    assert nuevo[1] == 5000 and nuevo[3] is None and b2.turno_actual()["id"] == nuevo[0]
    assert _q("SELECT total, turno_id FROM sales ORDER BY id") == [(1000, t["id"]), (2000, nuevo[0])]
    assert turno_service.get_expected_cash(nuevo[0]) == 7000


def test_turno_abierto_y_cerrado_sin_conexion(al_dia, red, prods):  # noqa: F811
    al_dia.cerrar_turno(0)
    _cortar(al_dia, red)
    al_dia.abrir_turno(3000)
    _vender(al_dia, prods["bebida"])
    al_dia.cerrar_turno(3900)
    _volver(red, al_dia)
    assert _turnos()[-1][1:2] + _turnos()[-1][4:] == (3000, 3900, 4000, -100)
    assert al_dia.turno_actual() is None


def test_se_corta_justo_al_abrir_y_queda_un_solo_turno(al_dia, red, prods):  # noqa: F811
    from flet_app.intencion import Intencion
    al_dia.cerrar_turno(0)
    red.perder = "/api/turno/abrir"
    Intencion().ejecutar(al_dia.abrir_turno, 4000)
    assert al_dia.sin_caja1 and al_dia.turno_actual()["fondo_inicial"] == 4000
    _vender(al_dia, prods["bebida"])
    _volver(red, al_dia)
    abiertos = _q("SELECT id, fondo_inicial FROM turnos WHERE cerrado_en IS NULL AND caja_id=?", CAJA_ID_TESTS)
    assert len(abiertos) == 1 and abiertos[0][1] == 4000 and _q("SELECT turno_id FROM sales") == [(abiertos[0][0],)]


def test_si_la_caja1_tenia_otro_turno_abierto_no_se_pierde_nada_y_avisa(al_dia, red, prods):  # noqa: F811
    al_dia.cerrar_turno(0)
    _cortar(al_dia, red)
    turno_service.open_turn(1, "Caja 2", 100, caja_id=CAJA_ID_TESTS)  # esta caja nunca lo supo
    al_dia.abrir_turno(5000)
    _vender(al_dia, prods["bebida"])
    _volver(red, al_dia)
    assert _q("SELECT t.fondo_inicial, s.total FROM sales s JOIN turnos t ON t.id=s.turno_id") == [(5000, 1000)]
    assert any("dos turnos abiertos" in a for a in cola.avisos())


def test_mientras_el_turno_no_llega_no_se_vende_en_el_turno_equivocado(al_dia, red, prods, monkeypatch):  # noqa: F811
    t = al_dia.turno_actual()
    _cortar(al_dia, red)
    al_dia.cerrar_turno(t["fondo_inicial"])
    al_dia.abrir_turno(5000)
    real = api_server.ventas_sin_caja1.registrar_turno
    monkeypatch.setattr(api_server.ventas_sin_caja1, "registrar_turno", lambda e: 1 / 0)
    _volver(red, al_dia)
    assert al_dia.sin_caja1  # la Caja 1 aun ve abierto el turno anterior: se sigue en esta caja
    assert al_dia.ping() and al_dia.sin_caja1
    _vender(al_dia, prods["bebida"])
    monkeypatch.setattr(api_server.ventas_sin_caja1, "registrar_turno", real)
    _volver(red, al_dia)
    assert not al_dia.sin_caja1
    assert _q("SELECT t.fondo_inicial FROM sales s JOIN turnos t ON t.id=s.turno_id") == [(5000,)]


def test_un_cierre_nunca_se_pisa(al_dia, red, prods):  # noqa: F811
    t = al_dia.turno_actual()
    _cortar(al_dia, red)
    turno_service.close_turn(t["id"], 777, 1)
    al_dia.cerrar_turno(888)
    _volver(red, al_dia)
    assert _turnos()[-1][4] == 777 and any("ya estaba cerrado" in a and "888" in a for a in cola.avisos())


def test_el_pedido_de_cierre_atrasado_no_cierra_el_turno_siguiente(al_dia, red):  # noqa: F811
    t = al_dia.turno_actual()
    r1 = turno_service.cerrar_turno_propio(1, 0, caja_id=CAJA_ID_TESTS, op_id="c" * 32, turno_id=t["id"])
    nuevo = turno_service.open_turn(1, "Caja 2", 0, caja_id=CAJA_ID_TESTS, op_id="a" * 32)
    r2 = turno_service.cerrar_turno_propio(1, 5, caja_id=CAJA_ID_TESTS, op_id="c" * 32, turno_id=t["id"])
    assert r2["efectivo_contado"] == r1["efectivo_contado"] == 0
    assert turno_service.open_turn(1, "Caja 2", 0, caja_id=CAJA_ID_TESTS, op_id="a" * 32) == nuevo
    assert turno_service.get_open_turn(1, caja_id=CAJA_ID_TESTS)["id"] == nuevo


def test_venta_atrasada_que_el_cierre_no_conocia_avisa(al_dia, red, prods):  # noqa: F811
    t = al_dia.turno_actual()
    _cortar(al_dia, red)
    _vender(al_dia, prods["bebida"])
    turno_service.close_turn(t["id"], 0, 1)
    _volver(red, al_dia)
    assert any("ya estaba cerrado" in a for a in cola.avisos()) and _q("SELECT turno_id FROM sales") == [(t["id"],)]


@pytest.mark.parametrize("cambios", [{"tipo": "otro"}, {"fondo": -1}, {"fondo": "5"}, {"op_id": "x"}, {"fecha": "hoy"},
                                     {"user_id": None}, {"extra": 1}, {"caja_id": ""}])
def test_evento_de_turno_invalido_no_entra(red, cambios):  # noqa: F811
    e = {"tipo": "abrir", "op_id": "f" * 32, "fecha": "2026-12-24 10:00:00", "caja_id": CAJA_ID_TESTS,
         "caja_nombre": "Caja 2", "user_id": 1, "user_nombre": "AdminTest", "fondo": 0, **cambios}
    with pytest.raises(ValueError):
        cola.encolar_turno(e, "x", None, "x")
    r = red._c.post("/api/turno/sin-conexion", json={"evento": e}, headers={"X-Caja-Token": TOKEN})
    assert r.status_code == 400 and cola.turnos_por_enviar() == 0


# ---------- licencia ----------
def _licencia(monkeypatch, modo, aviso=None):
    monkeypatch.setitem(licencia._estado, "modo", modo)
    monkeypatch.setitem(licencia._estado, "aviso", aviso)


def test_licencia_que_vence_en_el_corte_sigue_vendiendo(al_dia, red, prods, monkeypatch):  # noqa: F811
    _cortar(al_dia, red)
    _licencia(monkeypatch, licencia.SOLO_LECTURA, "Licencia vencida")
    t = al_dia.turno_actual()
    b2 = _reabrir(red)
    _vender(b2, prods["bebida"])
    b2.cerrar_turno(t["fondo_inicial"] + 1000)
    _volver(red, b2)
    assert _q("SELECT total FROM sales") == [(1000,)] and _turnos()[-1][6] == 0
    assert b2.config()["licencia_modo"] == licencia.SOLO_LECTURA


def test_licencia_ya_vencida_en_la_copia_es_solo_lectura(al_dia, red, prods, monkeypatch):  # noqa: F811
    _licencia(monkeypatch, licencia.SOLO_LECTURA, "Licencia vencida el 01-12")
    assert copia_auto.actualizar(al_dia)
    red.alive = False
    b2 = _reabrir(red)
    assert b2.list_products("beb") and b2.config()["licencia_modo"] == licencia.SOLO_LECTURA
    for hacer in (lambda: b2.create_ticket("T"), lambda: b2.abrir_turno(0), lambda: b2.cerrar_turno(0)):
        with pytest.raises(licencia.SoloLecturaError, match="vencida el 01-12"):
            hacer()
    assert cola.pendientes() == [] and cola.turnos_por_enviar() == 0


# ---------- pantalla ----------
@pytest.fixture
def abrir(red, prods, cajera, monkeypatch):  # noqa: F811
    """Abre el programa de la caja adicional, sin nadie dentro. Se puede llamar de nuevo: es cerrarlo y abrirlo."""
    monkeypatch.setattr(pos_main, "make_backend", lambda settings=None, session=None: _backend(red))
    monkeypatch.setattr(pos_main, "get_caja_settings", lambda cfg=None: {
        "mode": "client", "server_url": "http://caja1:8780", "caja_number": 2, "caja_name": "Caja 2",
        "api_port": 8780, "api_token": TOKEN})
    monkeypatch.setattr(pos_main, "start_copia_if_needed", lambda: None)

    def _abrir(nombre="Vale"):
        session.cerrar()
        page = FakePage()
        pos_main.main(page)
        if nombre:
            _elegir(page, nombre)
        return page
    return _abrir


def _elegir(page, nombre):
    dlg = _dialogs(page)[-1]
    lista = next(c for c in _controles(dlg) if isinstance(c, ft.Dropdown))
    lista.value = nombre
    lista.on_select(None)


@pytest.fixture
def con_copia(abrir, red):  # noqa: F811
    page = abrir()
    assert copia_auto.actualizar(pos_main.backend)
    return page


def test_pantalla_reabrir_sin_caja1_y_seguir_vendiendo(con_copia, abrir, red):  # noqa: F811
    red.alive = False
    page = abrir()
    assert not _dialogs(page) and "vendiendo igual" in _textos(_conn_bar(page))
    _escanear(page, "7801")
    _cobrar(page)
    assert _dialogs(page) == [] and "guardada en esta caja" in _ultimo(page) \
        and cola.resumen() == {"n": 1, "total": 1000}  # 0.2.13: sin cuadro tras cobrar
    page = abrir()
    assert "1 venta por enviar" in _textos(_conn_bar(page))


def test_pantalla_sin_copia_ni_conexion_lo_explica_al_ingresar(abrir, red):  # noqa: F811
    red.alive = False
    t = _textos(_dialogs(abrir(None))[0])
    assert "Sin conexión con la Caja 1" in t and "primera vez" in t


def test_pantalla_admin_sin_conexion_recibe_la_explicacion(con_copia, abrir, red):  # noqa: F811
    red.alive = False
    page = abrir("AdminTest")
    dlg = _dialogs(page)[0]
    assert "administrador no puede ingresar" in _textos(dlg) and "cajero" in _textos(dlg)
    _boton(dlg, "Entrar").on_click(None)
    assert "administrador no puede ingresar" in _textos(dlg) and session.actual() is None
    _elegir(page, "Vale")
    assert "administrador" not in _textos(dlg) and session.actual()["nombre"] == "Vale"


def test_pantalla_avisa_el_ticket_a_medio_armar_una_vez(con_copia, abrir, red):  # noqa: F811
    red.alive = False
    page = abrir()
    _escanear(page, "7801")
    page = abrir()
    (dlg,) = _dialogs(page)
    assert "sin cobrar" in _textos(dlg) and "1 producto" in _textos(dlg) and "$1.000" in _textos(dlg)
    _boton(dlg, "Entendido").on_click(None)
    assert not _dialogs(abrir())


def test_pantalla_cerrar_turno_avisa_cuanto_falta_por_enviar(con_copia, abrir, red):  # noqa: F811
    page = con_copia
    red.alive = False
    _escanear(page, "7801")
    _cobrar(page)
    _cerrar_dialogos(page)
    raiz = page.controls[0]
    _boton(raiz, "Cerrar turno").on_click(None)
    dlg = _dialogs(page)[-1]
    assert "1 venta" in _textos(dlg) and "$1.000" in _textos(dlg)
    _boton(dlg, "Volver").on_click(None)
    assert not _dialogs(page) and cola.turnos_por_enviar() == 0
    _boton(raiz, "Cerrar turno").on_click(None)
    _boton(_dialogs(page)[-1], "Cerrar igual").on_click(None)
    (dlg,) = _dialogs(page)
    next(c for c in _controles(dlg) if isinstance(c, ft.TextField)).value = "1.000"
    _boton(dlg, "Cerrar Turno").on_click(None)
    (dlg,) = _dialogs(page)
    t = _textos(dlg)
    assert "$1.000" in t and "cuando vuelva" in t and "Diferencia:" not in t and cola.turnos_por_enviar() == 1
    _boton(dlg, "Aceptar").on_click(None)
    assert "cierre de turno" in _textos(_conn_bar(page))
    red.alive = True
    envio_ventas.vuelta(pos_main.backend)
    assert "diferencia $0" in _textos(_conn_bar(page)) and _turnos()[-1][6] == 0


def test_pantalla_al_reabrir_con_red_primero_llega_el_cierre(con_copia, abrir, red):  # noqa: F811
    """Si se preguntara antes, la Caja 1 diria que el turno viejo sigue abierto y se venderia ahi."""
    red.alive = False
    con_copia  # noqa: B018
    pos_main.backend.list_products("x")
    pos_main.backend.cerrar_turno(0)
    red.alive = True
    page = abrir()
    assert _turnos()[-1][3] and "Abrir Turno" in _textos(_dialogs(page)[-1])


def test_pantalla_licencia_vencida_se_avisa_al_terminar_la_venta(con_copia, abrir, red, monkeypatch):  # noqa: F811
    page = con_copia
    red.alive = False
    _escanear(page, "7801")
    _licencia(monkeypatch, licencia.SOLO_LECTURA, "Licencia vencida ayer")
    red.alive = True
    envio_ventas.vuelta(pos_main.backend)
    assert "vencida ayer" not in _textos(page.controls[0])
    _cobrar(page)
    assert _dialogs(page) == [] and "cobrada" in _ultimo(page) \
        and "vencida ayer" in _textos(page.controls[0])  # sin cuadro ni aviso tras cobrar
    envio_ventas.vuelta(pos_main.backend)
    assert _q("SELECT total FROM sales") == [(1000,)]


def test_pantalla_movimientos_de_caja_apagados_y_dicen_por_que(con_copia, red):  # noqa: F811
    red.alive = False
    _escanear(con_copia, "7801")
    b2 = _boton(con_copia.controls[0], "Movimiento de caja")
    assert b2.disabled and "Sin conexión con la Caja 1" in b2.tooltip and "efectivo" in b2.tooltip


def test_reporte_del_turno_muestra_con_cuanto_por_enviar_se_cerro(al_dia, red, prods):  # noqa: F811
    from flet_app.turnos_view import linea_por_enviar
    assert linea_por_enviar(None) == []
    assert linea_por_enviar({"n": 2, "total": 3000, "llegaron": 1}) == [
        "Se cerró con 2 ventas por enviar ($3.000), ya contadas en el esperado: falta que llegue 1."]
    assert "ya llegaron todas" in linea_por_enviar({"n": 2, "total": 3000, "llegaron": 2})[0]


def test_pantalla_copia_con_licencia_vencida_queda_en_solo_lectura(con_copia, abrir, red, monkeypatch):  # noqa: F811
    _licencia(monkeypatch, licencia.SOLO_LECTURA, "Licencia vencida ayer")
    assert copia_auto.actualizar(pos_main.backend)
    red.alive = False
    page = abrir()
    assert "vencida ayer" in _textos(page.controls[0])
    assert "no se puede vender" in _textos(_conn_bar(page)) and "vendiendo igual" not in _textos(_conn_bar(page))
    _escanear(page, "7801")
    assert "vencida ayer" in _textos(_dialogs(page)[-1]) and cola.resumen()["n"] == 0


def test_una_respuesta_perdida_al_enviar_no_cambia_el_orden(al_dia, red, prods, monkeypatch):  # noqa: F811
    """Visto en ventana: la venta sin respuesta se saltaba y llegaba despues que las demas."""
    _cortar(al_dia, red)
    for medio in ("efectivo", "debito", "transferencia"):
        _vender(al_dia, prods["bebida"], medio=medio)
    red.alive = True
    original, perdidas = al_dia.registrar_venta_sin_caja1, [1]

    def con_un_corte(venta):
        if perdidas:
            perdidas.pop()
            raise SinConexion("se corto antes de llegar")
        return original(venta)
    monkeypatch.setattr(al_dia, "registrar_venta_sin_caja1", con_un_corte)
    envio_ventas.vuelta(al_dia)
    assert [m for (m,) in _q("SELECT pay_method FROM sales ORDER BY id")] == ["efectivo", "debito", "transferencia"]


def test_la_caja1_fuerza_al_disco_antes_de_confirmar(al_dia, red, prods, monkeypatch):  # noqa: F811
    """La caja adicional da por enviado lo confirmado: un corte de luz justo despues no puede borrarlo."""
    modos, original = [], db_manager.transaccion_compartida

    @contextlib.contextmanager
    def espia(*a, **k):
        with original(*a, **k) as con:
            modos.append(con.execute("PRAGMA synchronous").fetchone()[0])
            yield con
    _cortar(al_dia, red)
    _vender(al_dia, prods["bebida"])
    al_dia.cerrar_turno(1000)
    red.alive = True
    monkeypatch.setattr(db_manager, "transaccion_compartida", espia)
    envio_ventas.vuelta(al_dia)
    assert modos[:2] == [2, 2] and cola.por_enviar() == []  # 2 = FULL
