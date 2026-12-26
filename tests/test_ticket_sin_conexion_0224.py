"""0.2.24: el ticket a medio armar sin conexion se guarda en disco y se retoma al reabrir."""
import pytest

from core import cola_ventas as cola
from flet_app import envio_ventas
from tests.test_turno_sin_caja1_0212 import _reabrir, _volver, al_dia, cajera  # noqa: F401
from tests.test_vender_sin_caja1_0212 import _cortar, _q, b, prods, red  # noqa: F401


def _lineas(backend, tid):
    return [(i["product_name"], i["qty"], i["unit_price"], i["line_total"]) for i in backend.list_items(tid)]


def test_ticket_local_sin_conexion_se_retoma_al_reabrir(al_dia, red, prods):  # noqa: F811
    _cortar(al_dia, red)
    tid = al_dia.create_ticket("Ticket 7")
    al_dia.add_item(tid, prods["bebida"], 2, 0)
    al_dia.add_item(tid, prods["pan"], 500, 0)  # por peso
    b2 = _reabrir(red)
    assert b2.sin_caja1
    filas = b2.list_open_tickets()
    assert [(f["name"], f["pending_total"]) for f in filas] == [("Ticket 7", 2995)]
    tid2 = filas[0]["id"]
    assert _lineas(b2, tid2) == [("Bebida", 2, 1000, 2000), ("Pan", 500, 1990, 995)]
    # se puede seguir marcando y cobrar sin conexion, una sola vez
    b2.add_item(tid2, prods["bebida"], 1, 0)
    b2.cobrar(tid2, "efectivo", expected_total=3995)
    assert [p["venta"]["total"] for p in cola.pendientes()] == [3990]  # redondeo de efectivo
    b3 = _reabrir(red)
    assert b3.list_open_tickets() == []
    _volver(red, b3)
    assert _q("SELECT total FROM sales") == [(3990,)]


def test_aviso_dice_que_quedo_guardado_y_no_se_repite(al_dia, red, prods):  # noqa: F811
    _cortar(al_dia, red)
    tid = al_dia.create_ticket("Ticket 7")
    al_dia.add_item(tid, prods["bebida"], 3, 0)
    b2 = _reabrir(red)
    (t,) = b2.tickets_a_medias()
    assert (t["nombre"], t["total"], t["local"], t["recuperado"]) == ("Ticket 7", 3000, True, True)
    b2.olvidar_tickets_a_medias()  # «Entendido»: se olvida el aviso, no el ticket
    assert b2.tickets_a_medias() == []
    assert [(f["name"], f["pending_total"]) for f in b2.list_open_tickets()] == [("Ticket 7", 3000)]
    b3 = _reabrir(red)
    assert b3.tickets_a_medias() == []
    assert [(f["name"], f["pending_total"]) for f in b3.list_open_tickets()] == [("Ticket 7", 3000)]


@pytest.mark.parametrize("salida", ["cobrar", "limpiar", "eliminar"])
def test_al_cobrar_limpiar_o_eliminar_se_borra_el_guardado(al_dia, red, prods, salida):  # noqa: F811
    _cortar(al_dia, red)
    tid = al_dia.create_ticket("Ticket 7")
    al_dia.add_item(tid, prods["bebida"], 1, 0)
    if salida == "cobrar":
        al_dia.cobrar(tid, "efectivo", expected_total=1000)
    elif salida == "limpiar":
        al_dia.clear_ticket(tid)
    else:
        al_dia.delete_ticket(tid)
    b2 = _reabrir(red)
    assert [f for f in b2.list_open_tickets() if f["pending_total"]] == []
    assert b2.tickets_a_medias() == []


def test_ticket_de_la_caja1_tocado_sin_conexion_se_retoma_y_no_se_duplica(al_dia, red, prods):  # noqa: F811
    tid = al_dia.create_ticket("Ticket 9")
    al_dia.add_item(tid, prods["bebida"], 1, 0)
    _cortar(al_dia, red)
    al_dia.add_item(tid, prods["bebida"], 1, 0)  # se toca sin conexion: ya no es igual al de la Caja 1
    b2 = _reabrir(red)
    filas = b2.list_open_tickets()
    assert [(f["name"], f["pending_total"]) for f in filas] == [("Ticket 9", 2000)]
    _volver(red, b2)  # vuelve la conexion con el ticket a medio armar: no se pierde
    filas = b2.list_open_tickets()
    assert [(f["name"], f["pending_total"]) for f in filas] == [("Ticket 9", 2000)]
    b2.cobrar(filas[0]["id"], "efectivo", expected_total=2000)
    envio_ventas.vuelta(b2)
    assert _q("SELECT total FROM sales") == [(2000,)]
    assert _q("SELECT COUNT(*) FROM open_tickets") == [(0,)]


def test_reabrir_con_conexion_el_ticket_local_sigue_en_la_lista(al_dia, red, prods):  # noqa: F811
    _cortar(al_dia, red)
    tid = al_dia.create_ticket("Ticket 7")
    al_dia.add_item(tid, prods["bebida"], 2, 0)
    red.alive = True
    b2 = _reabrir(red)
    assert not b2.sin_caja1
    filas = b2.list_open_tickets()
    assert [(f["name"], f["pending_total"]) for f in filas] == [("Ticket 7", 2000)]
    b2.cobrar(filas[0]["id"], "efectivo", expected_total=2000)
    envio_ventas.vuelta(b2)
    assert _q("SELECT total FROM sales") == [(2000,)]
    assert _reabrir(red).list_open_tickets() == []


def test_si_guardar_falla_queda_pendiente_y_se_reintenta(al_dia, red, prods, monkeypatch):  # noqa: F811
    """Hallazgo Codex PR #93: si escribir el guardado falla, la copia no se da por guardada."""
    import os

    from core import ticket_a_medias

    _cortar(al_dia, red)
    real_replace = os.replace
    fallos = {"quedan": 99}

    def replace_que_falla(origen, destino):
        if fallos["quedan"] > 0:
            fallos["quedan"] -= 1
            raise OSError("disco lleno")
        return real_replace(origen, destino)

    monkeypatch.setattr(ticket_a_medias.os, "replace", replace_que_falla)
    tid = al_dia.create_ticket("Ticket 7")
    al_dia.add_item(tid, prods["bebida"], 2, 0)  # la venta sigue, sin frenarse
    assert al_dia.guardado_pendiente
    assert "no se pudo guardar" in al_dia.aviso_guardado.lower()
    fallos["quedan"] = 0  # vuelve el disco: la siguiente oportunidad reintenta la misma copia
    al_dia.list_open_tickets()
    assert not al_dia.guardado_pendiente
    assert al_dia.aviso_guardado == ""
    b2 = _reabrir(red)
    assert [(f["name"], f["pending_total"]) for f in b2.list_open_tickets()] == [("Ticket 7", 2000)]
