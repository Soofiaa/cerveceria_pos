"""0.2.17: todo lo que se borra de un ticket queda anotado, sin frenar a quien borra."""
import sqlite3
import threading

import flet as ft
import pytest

from core import borrados_service as bs
from core import cola_ventas as cola
from core import db_manager, session
from core import product_service as ps
from core import sales_service as ss
from core import ticket_service as ts
from core import user_service as us
from core.session import SinPermisoError
from flet_app import envio_ventas
from flet_app.backend import LocalBackend
from flet_app.reportes_view import ReportesView
from flet_app.theme import get_theme
from tests.test_modo_cliente import FakePage
from tests.test_vender_sin_caja1_0212 import _backend, _controles, _cortar, _vender, b, prods, red  # noqa: F401

SIEMPRE = ("2000-01-01", "2999-12-31")


def _filas():
    """(tipo, quien, caja, ticket, producto, cantidad, valor), en el orden en que paso."""
    return [(f["tipo"], f["usuario"], f["caja"], f["ticket"], f["producto"], f["qty"], f["monto"])
            for f in reversed(bs.listar(*SIEMPRE)["filas"])]


@pytest.fixture
def ticket(temp_db):
    a, p = ps.create_product("Bebida", 1000, stock=10), ps.create_product("Pan", 2000, stock=5000, sale_mode="peso")
    tid = ts.create_ticket("Ticket 1")
    return tid, ts.add_item(tid, a, 3, 1000), ts.add_item(tid, p, 500, 2000)


# ---------- Caja 1 ----------
def test_quitar_una_linea_anota_quien_que_cuanto_y_donde(ticket):
    tid, bebida, _pan = ticket
    ts.remove_item(bebida)
    assert _filas() == [("linea", "AdminTest", "Caja 1", "Ticket 1", "Bebida", 3, 3000)]
    f = bs.listar(*SIEMPRE)["filas"][0]
    assert len(f["fecha"]) == 19 and f["sin_conexion"] is False


@pytest.mark.parametrize("quitar", [lambda i: ts.adjust_item_qty(i, -3), lambda i: ts.update_item_qty(i, 0)])
def test_bajar_la_cantidad_a_cero_tambien_es_borrar(ticket, quitar):
    quitar(ticket[1])
    assert _filas() == [("linea", "AdminTest", "Caja 1", "Ticket 1", "Bebida", 3, 3000)]


def test_subir_agregar_dejar_igual_o_cobrar_no_se_anota(ticket):
    tid, bebida, pan = ticket
    ts.adjust_item_qty(bebida, 1)
    ts.update_item_qty(bebida, 6)
    ts.update_item_qty(bebida, 6)
    ts.add_item(tid, ts.get_item(bebida)["product_id"], 1, 1000)
    ts.update_item_qty(pan, 750, monto_fijo=1500)
    ss.cobrar_ticket(tid, turno_id=1)
    assert _filas() == []


# ---------- rebajas ----------
@pytest.mark.parametrize("bajar", [lambda i: ts.adjust_item_qty(i, -9), lambda i: ts.update_item_qty(i, 1)])
def test_rebajar_anota_lo_rebajado_y_su_valor(ticket, bajar):
    ts.update_item_qty(ticket[1], 10)
    bajar(ticket[1])
    assert ts.get_item(ticket[1])["qty"] == 1
    assert _filas() == [("rebaja", "AdminTest", "Caja 1", "Ticket 1", "Bebida", 9, 9000)]


def test_rebajar_granel_por_peso_y_por_monto(ticket):
    pan = ticket[2]  # 500 g a $2.000/kg = $1.000
    ts.adjust_item_qty(pan, -50)
    ts.update_item_qty(pan, 333)                   # $666
    ts.update_item_qty(pan, 1000, monto_fijo=2000)  # sube
    ts.update_item_qty(pan, 250, monto_fijo=500)
    ts.adjust_item_qty(pan, -50)                   # una linea por monto pasa a peso: $400
    assert [(f[0], f[5], f[6]) for f in _filas()] == [
        ("rebaja", 50, 100), ("rebaja", 117, 234), ("rebaja", 750, 1500), ("rebaja", 50, 100)]


def test_bajar_solo_el_monto_con_los_mismos_gramos_tambien_es_rebaja(ticket):
    ts.update_item_qty(ticket[2], 500, monto_fijo=999)
    assert [(f[0], f[5], f[6]) for f in _filas()] == [("rebaja", 0, 1)]


def test_rebajar_de_a_poco_y_borrar_suma_justo_lo_que_valia(temp_db):
    p = ps.create_product("Jamon", 9990, stock=5000, sale_mode="peso")
    tid = ts.create_ticket("Ticket 1")
    i = ts.add_item(tid, p, 353, 9990, monto_fijo=3530)
    for _ in range(6):
        ts.adjust_item_qty(i, -51)
    ts.remove_item(i)
    r = bs.listar(*SIEMPRE)
    assert (r["n"], r["total"], sum(f["qty"] for f in r["filas"])) == (7, 3530, 353)


def test_si_no_se_pudo_rebajar_no_queda_anotado(ticket, monkeypatch):
    monkeypatch.setattr(ts, "_recalc_ticket_totals", lambda *a: (_ for _ in ()).throw(sqlite3.OperationalError("x")))
    with pytest.raises(sqlite3.OperationalError):
        ts.adjust_item_qty(ticket[1], -1)
    assert _filas() == [] and ts.get_item(ticket[1])["qty"] == 3


def test_limpiar_y_eliminar_anotan_cada_producto(ticket):
    tid = ticket[0]
    ts.clear_ticket(tid)
    assert ts.list_items(tid) == [] and ts.get_ticket(tid)["pending_total"] == 0
    ts.add_item(tid, 2 if ps.get_product(2) else 1, 1, 1000)
    ts.delete_ticket(tid)
    filas = _filas()
    assert [(f[0], f[4], f[6]) for f in filas[:2]] == [("limpiar", "Bebida", 3000), ("limpiar", "Pan", 1000)]
    assert [f[0] for f in filas[2:]] == ["ticket"]


def test_eliminar_un_ticket_vacio_tambien_queda(temp_db):
    ts.delete_ticket(ts.create_ticket("Ticket 9"))
    assert _filas() == [("ticket", "AdminTest", "Caja 1", "Ticket 9", None, 0, 0)]


def test_si_no_se_pudo_borrar_no_queda_anotado(ticket, monkeypatch):
    monkeypatch.setattr(ts, "_recalc_ticket_totals", lambda *a: (_ for _ in ()).throw(sqlite3.OperationalError("x")))
    with pytest.raises(sqlite3.OperationalError):
        ts.remove_item(ticket[1])
    assert _filas() == [] and ts.get_item(ticket[1])


def test_dos_cajas_borran_la_misma_linea_a_la_vez_y_queda_una(ticket):
    hilos = [threading.Thread(target=ts.remove_item, args=(ticket[1],)) for _ in range(6)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert len(_filas()) == 1


def test_solo_el_admin_lo_ve_y_filtra_por_fecha(ticket):
    ts.remove_item(ticket[1])
    with db_manager.get_conn() as con:
        con.execute("UPDATE borrados SET fecha='2026-01-05 23:59:59'")
        con.commit()
    assert bs.listar("2026-01-05", "2026-01-05")["n"] == 1
    assert bs.listar("2026-01-06", "2026-01-31") == {"n": 0, "total": 0, "filas": []}
    session.iniciar(us.get_user(us.create_user("Vale", "cajero")))
    with pytest.raises(SinPermisoError):
        bs.listar(*SIEMPRE)


def test_la_lista_es_acotada_pero_el_total_no(ticket, monkeypatch):
    monkeypatch.setattr(bs, "MAX_FILAS", 1)
    ts.clear_ticket(ticket[0])
    r = bs.listar(*SIEMPRE)
    assert (r["n"], r["total"], len(r["filas"])) == (2, 4000, 1)


# ---------- caja adicional ----------
def test_caja_adicional_queda_con_su_nombre_y_usuario(b, red, prods):  # noqa: F811
    session.iniciar(us.get_user(us.create_user("Vale", "cajero")))
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 2, 0)
    b.remove_item(b.list_items(tid)[0]["id"])
    b.add_item(tid, prods["pan"], 1000, 0)
    b.clear_ticket(tid)
    assert b.list_items(tid) == []
    b.delete_ticket(tid)
    with pytest.raises(Exception, match="rol"):
        b.report_borrados(*SIEMPRE)
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})
    assert _filas() == [("linea", "Vale", "Caja 2", "Ticket 1", "Bebida", 2, 2000),
                        ("limpiar", "Vale", "Caja 2", "Ticket 1", "Pan", 1000, 1990),
                        ("ticket", "Vale", "Caja 2", "Ticket 1", None, 0, 0)]
    assert b.report_borrados(*SIEMPRE) == bs.listar(*SIEMPRE)


def test_sin_conexion_viaja_al_sincronizar_una_sola_vez(b, red, prods):  # noqa: F811
    _cortar(b, red)
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 2, 0)
    b.adjust_item_qty(b.list_items(tid)[0]["id"], -2)
    b.add_item(tid, prods["bebida"], 1, 0)
    b.clear_ticket(tid)
    b.add_item(tid, prods["pan"], 500, 0)
    b.delete_ticket(tid)
    assert _filas() == [] and len(cola.borrados_por_enviar()) == 3
    red.alive = True
    envio_ventas.vuelta(b)
    envio_ventas.vuelta(b)
    assert [(f[0], f[2], f[4], f[6]) for f in _filas()] == [
        ("linea", "Caja 2", "Bebida", 2000), ("limpiar", "Caja 2", "Bebida", 1000), ("ticket", "Caja 2", "Pan", 995)]
    assert all(f["sin_conexion"] for f in bs.listar(*SIEMPRE)["filas"])
    assert cola.borrados_por_enviar() == [] and not b.sin_caja1


@pytest.mark.parametrize("perder,accion,tipo", [
    ("/api/items/", lambda b, tid: b.remove_item(b.list_items(tid)[0]["id"]), "linea"),
    ("/adjust", lambda b, tid: b.adjust_item_qty(b.list_items(tid)[0]["id"], -2), "rebaja"),
    ("/api/items/", lambda b, tid: b.update_item_qty(b.list_items(tid)[0]["id"], 1), "rebaja"),
    ("/items", lambda b, tid: b.clear_ticket(tid), "limpiar"),
    ("/api/tickets/", lambda b, tid: b.delete_ticket(tid), "ticket")])
def test_si_se_pierde_la_respuesta_no_queda_dos_veces(b, red, prods, perder, accion, tipo):  # noqa: F811
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 3 if tipo == "rebaja" else 2, 0)
    b.list_open_tickets()
    red.perder = perder
    accion(b, tid)
    assert b.sin_caja1 and len(_filas()) == 1 and len(cola.borrados_por_enviar()) == 1
    red.alive = True
    envio_ventas.vuelta(b)
    assert [(f[0], f[6]) for f in _filas()] == [(tipo, 2000)] and cola.borrados_por_enviar() == []


def test_caja_adicional_rebaja_con_conexion(b, red, prods):  # noqa: F811
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 10, 0)
    b.add_item(tid, prods["pan"], 503, 0, monto_fijo=1000)
    bebida, pan = [i["id"] for i in b.list_items(tid)]
    b.adjust_item_qty(bebida, -9)
    b.update_item_qty(pan, 251, monto_fijo=500)
    b.adjust_item_qty(bebida, 1)
    assert [(f[0], f[2], f[4], f[5], f[6]) for f in _filas()] == [
        ("rebaja", "Caja 2", "Bebida", 9, 9000), ("rebaja", "Caja 2", "Pan", 252, 500)]
    assert cola.borrados_por_enviar() == []


def test_rebaja_sin_conexion_llega_una_vez_y_lo_vendido_no_se_cuenta(b, red, prods):  # noqa: F811
    """10 bebidas en la Caja 1, se cortan, se bajan a 1 y se cobra: se anotan 9, ni 10 ni 18."""
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 10, 0)
    b.add_item(tid, prods["pan"], 503, 0, monto_fijo=1000)
    b.list_open_tickets()
    _cortar(b, red)
    bebida, pan = [i["id"] for i in b.list_items(tid)]
    b.adjust_item_qty(bebida, -9)
    b.adjust_item_qty(pan, 50)   # sube
    b.update_item_qty(pan, 251, monto_fijo=500)
    b.cobrar(tid, "efectivo", expected_total=1500)
    assert _filas() == [] and len(cola.borrados_por_enviar()) == 2
    red.alive = True
    envio_ventas.vuelta(b)
    envio_ventas.vuelta(b)
    assert [(f[0], f[2], f[4], f[5], f[6]) for f in _filas()] == [
        ("rebaja", "Caja 2", "Bebida", 9, 9000), ("rebaja", "Caja 2", "Pan", 302, 600)]
    assert all(f["sin_conexion"] for f in bs.listar(*SIEMPRE)["filas"])
    assert ts.get_ticket(tid) is None and cola.resumen()["n"] == 0 and not b.sin_caja1


def test_rebajar_y_eliminar_sin_conexion_suma_el_ticket_una_vez(b, red, prods):  # noqa: F811
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 10, 0)
    b.list_open_tickets()
    _cortar(b, red)
    b.adjust_item_qty(b.list_items(tid)[0]["id"], -9)
    b.delete_ticket(tid)
    red.alive = True
    envio_ventas.vuelta(b)
    assert [(f[0], f[5], f[6]) for f in _filas()] == [("rebaja", 9, 9000), ("ticket", 1, 1000)]
    assert ts.get_ticket(tid) is None


def test_si_no_se_puede_anotar_la_rebaja_igual_se_baja_y_se_vende(b, red, prods, monkeypatch):  # noqa: F811
    _cortar(b, red)
    monkeypatch.setattr(cola, "encolar_borrado", lambda *a: (_ for _ in ()).throw(cola.ColaError("disco lleno")))
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 3, 0)
    b.adjust_item_qty(b.list_items(tid)[0]["id"], -2)
    b.cobrar(tid, "efectivo", expected_total=1000)
    assert cola.resumen()["n"] == 1


def test_ticket_de_la_caja1_eliminado_sin_conexion_no_se_anota_de_nuevo_al_volver(b, red, prods):  # noqa: F811
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 2, 0)
    b.list_open_tickets()
    _cortar(b, red)
    b.delete_ticket(tid)
    red.alive = True
    envio_ventas.vuelta(b)
    assert ts.get_ticket(tid) is None and [(f[0], f[6]) for f in _filas()] == [("ticket", 2000)]


def test_si_no_se_puede_anotar_igual_se_borra_y_se_vende(b, red, prods, monkeypatch):  # noqa: F811
    _cortar(b, red)
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 2, 0)
    monkeypatch.setattr(cola, "encolar_borrado", lambda *a: (_ for _ in ()).throw(cola.ColaError("disco lleno")))
    b.clear_ticket(tid)
    assert b.list_items(tid) == []
    _vender(b, prods["bebida"])


def test_caja1_antigua_no_frena_el_envio_de_ventas(b, red, prods, monkeypatch):  # noqa: F811
    """Una Caja 1 sin actualizar responde 404 (borrados) y 405 (limpiar): se vende igual y nada se pierde."""
    original = red.request

    def antigua(method, url, **kw):
        r = original(method, url.replace("/api/borrados", "/api/no-existe"), **kw) if "/api/borrados" in url else (
            original("PATCH", url, **kw) if method == "DELETE" and url.endswith("/items") else original(method, url, **kw))
        return r
    monkeypatch.setattr(red, "request", antigua)
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 1, 0)
    b.clear_ticket(tid)
    assert b.list_items(tid) == []
    _cortar(b, red)
    b.delete_ticket(b.create_ticket("Ticket 2"))
    _vender(b, prods["bebida"])
    red.alive = True
    envio_ventas.vuelta(b)
    assert not b.sin_caja1 and cola.pendientes() == [] and len(cola.borrados_por_enviar()) == 1


def test_la_api_no_acepta_registros_inventados_ni_rotos(b, red):  # noqa: F811
    for malo in ({}, {"borrados": "x"}, {"borrados": [{"id": "corto"}]}, {"borrados": [{}] * 500}):
        with pytest.raises(Exception) as exc:
            b._request("POST", "/api/borrados/sin-conexion", json=malo)
        assert exc.value.status == 400
    assert _filas() == []


def test_migracion_es_idempotente(temp_db):
    with db_manager.get_conn() as con:
        con.execute("DROP TABLE borrados")
        con.commit()
    db_manager.migrate_borrados()
    db_manager.migrate_borrados()
    assert bs.listar(*SIEMPRE)["n"] == 0


# ---------- Reportes ----------
def test_reportes_muestra_los_borrados(ticket):
    ts.adjust_item_qty(ticket[1], -2)
    ts.clear_ticket(ticket[0])
    v = ReportesView(FakePage(), get_theme("lila"), LocalBackend())
    v.load_data()
    v._mostrar_seccion("borrados")
    assert v.borrados_box.visible and not v.ventas_box.visible
    textos = [c.value for c in _controles(v.borrados_box) if isinstance(c, ft.Text)]
    assert "Bebida" in textos and "Ticket limpiado" in textos and "Cantidad rebajada" in textos and "$2.000" in textos
    assert any("3 borrados y rebajas por $4.000, sin cobrar" in (t or "") for t in textos)


def test_reintentar_a_mano_anota_lo_que_tenia_el_ticket_al_borrarlo(b, red, prods):  # noqa: F811
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 1, 0)
    b.list_open_tickets()
    _cortar(b, red)
    b.add_item(tid, prods["pan"], 1000, 0)  # agregado sin conexion y borrado con el resto
    b.delete_ticket(tid)
    red.alive = True
    assert b.ping() and not b.sin_caja1
    envio_ventas.vuelta(b)
    assert [(f[0], f[4], f[6]) for f in _filas()] == [("ticket", "Bebida", 1000), ("ticket", "Pan", 1990)] or \
        [(f[0], f[4], f[6]) for f in _filas()] == [("ticket", "Pan", 1990), ("ticket", "Bebida", 1000)]
    assert ts.get_ticket(tid) is None
