"""0.2.11: tocar una mesa no la ocupa: sin productos sigue «Libre» y solo la que se mira va rellena."""
import asyncio

import pytest

from core import config as core_config
from core import db_manager
from core import product_service as ps
from core import ticket_service as ts
from flet_app.main import SURFACE2
from tests.test_mesas_ak import _abrir as _abrir_app
from tests.test_mesas_ak import _mesas_view, _nav_mesas
from tests.test_mesas_r import _abrir_pos, _config, _tarjetas, _textos, cfg_file  # noqa: F401
from tests.test_rendimiento import _pestana


@pytest.fixture
def pan(temp_db, cfg_file):  # noqa: F811
    _config(tables_enabled=True)
    return ps.create_product("Pan", 1000, stock=50)


def _rellenas(page):
    return [_textos(t)[0] for t in _tarjetas(page) if t.bgcolor == SURFACE2]


def test_recorrer_las_mesas_no_las_deja_marcadas(pan, monkeypatch):
    page, _b = _abrir_pos(monkeypatch)
    for i in range(6):
        asyncio.run(_tarjetas(page)[i].on_click(None))
        assert _rellenas(page) == [f"Mesa {i + 1}"]
    assert [_textos(t) for t in _tarjetas(page)[:5]] == [[f"Mesa {i}", "Libre"] for i in range(1, 6)]
    assert _textos(_tarjetas(page)[5]) == ["Mesa 6", "Sin productos"]


def test_mesa_con_productos_sigue_ocupada_al_salir(pan, monkeypatch):
    page, _b = _abrir_pos(monkeypatch)
    ts.add_item(ts.ticket_for_table("Mesa 2"), pan, 2, 1000)
    asyncio.run(_tarjetas(page)[0].on_click(None))
    mesa2 = _tarjetas(page)[1]
    assert _textos(mesa2)[1] == "$2.000" and _rellenas(page) == ["Mesa 1"]
    assert mesa2.border.top.color != _tarjetas(page)[2].border.top.color  # se distingue de una libre


def test_vacia_es_sin_productos_ni_cliente(pan):
    def mesa(n):
        return next(m for m in ts.tables_state() if m["name"] == n)
    t = ts.ticket_for_table("Mesa 1")
    assert mesa("Mesa 1")["vacia"] is True and mesa("Mesa 1")["ticket_id"] == t and mesa("Mesa 2")["vacia"] is True
    item = ts.add_item(t, pan, 1, 1000)
    assert mesa("Mesa 1")["vacia"] is False
    ts.remove_item(item)
    assert mesa("Mesa 1")["vacia"] is True
    with db_manager.get_conn() as con:
        cid = con.execute("INSERT INTO clientes_fiado(nombre) VALUES ('Rosa')").lastrowid
        con.commit()
    ts.set_ticket_cliente(t, cid)
    assert mesa("Mesa 1")["vacia"] is False


def test_al_ocupar_una_mesa_vacia_el_tiempo_parte_de_nuevo(pan):
    t = ts.ticket_for_table("Mesa 1")

    def envejecer():
        with db_manager.get_conn() as con:
            con.execute("UPDATE open_tickets SET created_at='2026-01-01 10:00:00' WHERE id=?", (t,))
            con.commit()
    envejecer()
    assert ts.ticket_for_table("Mesa 1") == t
    assert ts.get_ticket(t)["created_at"] > "2026-01-02"
    ts.add_item(t, pan, 1, 1000)
    envejecer()
    ts.ticket_for_table("Mesa 1")
    assert ts.get_ticket(t)["created_at"] == "2026-01-01 10:00:00"  # con consumo se respeta la hora


def test_pagina_mesas_las_muestra_libres(pan, monkeypatch):
    ts.ticket_for_table("Mesa 1")
    ts.add_item(ts.ticket_for_table("Mesa 2"), pan, 1, 1000)
    page = _abrir_app(monkeypatch)
    asyncio.run(_nav_mesas(page).on_click(None))
    filas = {f.data: f for f in _mesas_view(page).lista.controls}
    assert filas["Mesa 1"].content.controls[1].value == "Libre"
    assert filas["Mesa 1"].bgcolor == filas["Mesa 3"].bgcolor != filas["Mesa 2"].bgcolor


def _lista_local(page):
    core_config.save_config(core_config.aplicar_modo(core_config.load_config(), "local"))
    asyncio.run(_pestana(page, "POS").on_click(None))
    filas = page.controls[0].controls[1].controls[0].content.controls[1].controls
    return {f.content.controls[1].value: f.bgcolor == SURFACE2 for f in filas}


def test_al_volver_a_modo_local_no_quedan_mesas_vacias_en_la_lista(pan, monkeypatch):
    ts.create_ticket("Ticket 1")
    page, _b = _abrir_pos(monkeypatch)
    for i in range(6):
        asyncio.run(_tarjetas(page)[i].on_click(None))
    ts.add_item(ts.ticket_for_table("Mesa 2"), pan, 1, 1000)
    # Mesa 2 tiene consumo por cobrar; el ticket activo (True) vuelve a ser uno normal.
    assert _lista_local(page) == {"Mesa 2": False, "Ticket 1": True}


def test_sin_tickets_normales_se_abre_uno_nuevo(pan, monkeypatch):
    page, _b = _abrir_pos(monkeypatch)
    asyncio.run(_tarjetas(page)[0].on_click(None))
    assert _lista_local(page) == {"Ticket 1": True}


def test_la_mesa_con_consumo_en_pantalla_sigue_activa_al_pasar_a_local(pan, monkeypatch):
    page, _b = _abrir_pos(monkeypatch)
    ts.create_ticket("Ticket 1")
    asyncio.run(_tarjetas(page)[1].on_click(None))
    ts.add_item(ts.ticket_for_table("Mesa 2"), pan, 1, 1000)
    assert _lista_local(page) == {"Mesa 2": True, "Ticket 1": False}
