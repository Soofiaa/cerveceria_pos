"""0.2.18: doble clic en un ticket para ponerle nombre (opcional)."""
import asyncio

import flet as ft
import pytest

from core import product_service as ps
from core import ticket_service as ts
from flet_app import envio_ventas
from flet_app import main as pos_main
from flet_app.api_client import ApiError
from tests.test_modo_cliente import _dialogs
from tests.test_vender_sin_caja1_0212 import _backend, _controles, _cortar, _vender, b, prods, red  # noqa: F401
from tests.test_venta_rapida_0213 import _abrir_pos


# ---------- core y API ----------
def test_nombre_limpio_y_sin_mover_el_ticket_de_lugar(temp_db):
    primero, segundo = ts.create_ticket("Ticket 1"), ts.create_ticket("Ticket 2")
    antes = [t["id"] for t in ts.list_open_tickets()]
    ts.rename_ticket(primero, "  Señora   Rosa\n")
    assert ts.get_ticket(primero)["name"] == "Señora Rosa"
    ts.rename_ticket(segundo, "x" * 200)
    assert len(ts.get_ticket(segundo)["name"]) == 40
    assert [t["id"] for t in ts.list_open_tickets()] == antes


def test_ni_vacio_ni_mesa_ni_ticket_inexistente(temp_db):
    mesa, t = ts.ticket_for_table("Mesa 1"), ts.create_ticket("Ticket 1")
    for tid, nombre in ((t, "  "), (t, None), (mesa, "Rosa"), (999, "Rosa")):
        with pytest.raises(ValueError):
            ts.rename_ticket(tid, nombre)
    assert ts.get_ticket(t)["name"] == "Ticket 1" and ts.get_ticket(mesa)["name"] == "Mesa 1"


def test_caja_adicional_lo_cambia_en_la_caja1(b, red):  # noqa: F811
    tid = b.create_ticket("Ticket 1")
    b.rename_ticket(tid, "Señora Rosa")
    assert ts.get_ticket(tid)["name"] == b.get_ticket(tid)["name"] == "Señora Rosa"
    with pytest.raises(ValueError):
        b.rename_ticket(tid, "")


def test_caja1_antigua_lo_dice_claro(b, red, monkeypatch):  # noqa: F811
    tid, original = b.create_ticket("Ticket 1"), red.request
    monkeypatch.setattr(red, "request", lambda m, url, **k: original(m, url.replace("/nombre", "/no-existe"), **k))
    with pytest.raises(ValueError, match="Actualiza Mi POS en la Caja 1"):
        b.rename_ticket(tid, "Rosa")


# ---------- sin conexion ----------
def test_sin_conexion_queda_y_llega_al_volver(b, red, prods):  # noqa: F811
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 1, 0)
    b.list_open_tickets()
    _cortar(b, red)
    aqui = b.create_ticket("Ticket 2")
    b.rename_ticket(tid, "Rosa")
    b.rename_ticket(aqui, "Pedro")
    assert {t["name"] for t in b.list_open_tickets()} == {"Rosa", "Pedro"}
    red.alive = True
    envio_ventas.vuelta(b)
    assert ts.get_ticket(tid)["name"] == "Rosa" and b.get_ticket(tid)["name"] == "Rosa"


def test_se_corta_justo_al_ponerlo(b, red):  # noqa: F811
    tid = b.create_ticket("Ticket 1")
    b.list_items(tid)
    b.list_open_tickets()
    red.alive = False
    b.rename_ticket(tid, "Rosa")
    assert b.sin_caja1 and b.get_ticket(tid)["name"] == "Rosa"


def test_no_le_cambia_el_nombre_a_otro_que_reutilizo_el_numero(b, red):  # noqa: F811
    tid = b.create_ticket("Ticket 1")
    b.list_items(tid)
    b.list_open_tickets()
    _cortar(b, red)
    b.rename_ticket(tid, "Rosa")
    from core import db_manager
    with db_manager.get_conn() as con:
        con.execute("UPDATE open_tickets SET created_at='2020-01-01 00:00:00', name='Otro' WHERE id=?", (tid,))
        con.commit()
    red.alive = True
    envio_ventas.vuelta(b)
    assert ts.get_ticket(tid)["name"] == "Otro"


# ---------- pantalla ----------
def _tarjeta(page, nombre):
    return next(c for c in _controles(page.controls[0]) if isinstance(c, ft.Container) and c.on_click
                and any(isinstance(t, ft.Text) and t.value == nombre for t in getattr(c.content, "controls", [])))


@pytest.fixture
def pos(temp_db, tmp_path, monkeypatch):
    reloj = {"t": 100.0}
    monkeypatch.setattr(pos_main, "_ahora_clic", lambda: reloj["t"])
    ps.create_product("Pan", 1000, stock=5)
    ts.create_ticket("Ticket 1")
    ts.create_ticket("Ticket 2")
    page = _abrir_pos(tmp_path, monkeypatch)

    def clic(nombre, despues=0.0):
        reloj["t"] += despues
        asyncio.run(_tarjeta(page, nombre).on_click(None))
    return page, clic


def _campo(dlg):
    return next(c for c in _controles(dlg) if isinstance(c, ft.TextField))


def _guardar(dlg):
    r = next(a for a in dlg.actions if a.content == "Guardar").on_click(None)
    return asyncio.run(r) if asyncio.iscoroutine(r) else r


def test_un_clic_abre_el_ticket_y_dos_piden_el_nombre(pos):
    page, clic = pos
    clic("Ticket 1")
    assert _dialogs(page) == []
    clic("Ticket 1", 0.3)
    dlg = _dialogs(page)[-1]
    assert _campo(dlg).value == ""
    _campo(dlg).value = "Señora Rosa"
    _guardar(dlg)
    assert _tarjeta(page, "Señora Rosa") and not dlg.open


def test_clics_lentos_o_en_tickets_distintos_no_abren_nada(pos):
    page, clic = pos
    clic("Ticket 1")
    clic("Ticket 1", 2)
    clic("Ticket 2", 0.2)
    clic("Ticket 1", 0.2)
    assert _dialogs(page) == []


def test_vacio_vuelve_al_nombre_automatico(pos):
    page, clic = pos
    tid = next(t["id"] for t in ts.list_open_tickets() if t["name"] == "Ticket 1")
    ts.rename_ticket(tid, "Rosa")
    clic("Ticket 2")  # repinta la lista
    clic("Rosa", 5)
    clic("Rosa", 0.2)
    dlg = _dialogs(page)[-1]
    assert _campo(dlg).value == "Rosa"
    _campo(dlg).value = " "
    _guardar(dlg)
    assert ts.get_ticket(tid)["name"] == "Ticket 1"


def test_dejar_vacio_uno_que_ya_era_automatico_no_lo_renumera(pos):
    page, clic = pos
    ts.delete_ticket(next(t["id"] for t in ts.list_open_tickets() if t["name"] == "Ticket 1"))
    clic("Ticket 2")
    clic("Ticket 2", 0.2)
    _guardar(_dialogs(page)[-1])
    assert [t["name"] for t in ts.list_open_tickets()] == ["Ticket 2"]
