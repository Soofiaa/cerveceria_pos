"""0.2.12 fase 2: la caja adicional vende sin la Caja 1 y sincroniza al volver."""
import asyncio
import json
import os
from datetime import datetime, timedelta

import flet as ft
import pytest
import requests

from conftest import CAJA_ID_TESTS
from core import cola_ventas as cola
from core import config as core_config
from core import copia_caja1 as copia
from core import db_manager, session, turno_service
from core import product_service as ps
from core import sales_service as ss
from core import ticket_service as ts
from flet_app import backend as backend_mod
from flet_app import copia_auto, envio_ventas
from flet_app import main as pos_main
from flet_app.api_client import RespuestaPerdida, SinConexion
from flet_app.api_server import create_app
from tests.test_modo_cliente import (TOKEN, Caja1Session, FakePage, _badge, _cobrar_btn, _conn_bar, _dialogs,
                                     _search_input)


def _q(sql, *a):
    with db_manager.get_conn() as con:
        return con.execute(sql, a).fetchall()


class Red(Caja1Session):
    """`perder`: la Caja 1 hace lo pedido, pero la respuesta no llega y la red queda cortada."""

    def __init__(self, c):
        super().__init__(c)
        self.perder = None

    def request(self, method, url, **kw):
        r = super().request(method, url, **kw)
        if self.perder and method != "GET" and self.perder in url:
            self.perder, self.alive = None, False
            raise requests.ReadTimeout("sin respuesta")
        return r


@pytest.fixture
def red(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, business_name="Mi Local", rut="76.111.111-6",
                                 api_token=TOKEN))
    return Red(create_app().test_client())


@pytest.fixture
def prods(red):
    return {"bebida": ps.create_product("Bebida", 1000, barcode="7801", stock=10),
            "pan": ps.create_product("Pan", 1990, barcode="7802", stock=5000, sale_mode="peso")}


def _backend(red):
    return backend_mod.RemoteBackend("http://caja1:8780", red, TOKEN, caja_id=CAJA_ID_TESTS, caja_nombre="Caja 2")


@pytest.fixture
def b(red, prods):
    """Caja adicional al dia: con turno conocido y copia guardada."""
    b = _backend(red)
    assert b.turno_actual() and copia_auto.actualizar(b)
    return b


def _cortar(b, red):
    red.alive = False
    b.list_products("beb")
    assert b.sin_caja1


def _vender(b, pid, qty=1, medio="efectivo", **kw):
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, pid, qty, 0, monto_fijo=kw.pop("monto", None))
    return b.cobrar(tid, medio, expected_total=sum(i["line_total"] for i in b.list_items(tid)), **kw)[0]


# ---------- vender ----------
def test_vende_unidad_peso_monto_y_mixto_sin_caja1(b, red, prods):
    _cortar(b, red)
    _vender(b, prods["bebida"], 2)
    _vender(b, prods["pan"], 350, "debito")
    _vender(b, prods["pan"], 503, "transferencia", monto=1000)
    _vender(b, prods["bebida"], 3, "mixto", monto_efectivo=1000)
    _vender(b, prods["bebida"], 1, "credito")
    vs = [p["venta"] for p in cola.pendientes()]
    assert [(v["pay_method"], v["total"], v["monto_efectivo"], v["monto_tarjeta"]) for v in vs] == [
        ("efectivo", 2000, None, None), ("debito", 697, None, None), ("transferencia", 1000, None, None),
        ("mixto", 3000, 1000, 2000), ("credito", 1000, None, None)]
    t = turno_service.get_open_turn(1, caja_id=CAJA_ID_TESTS)
    assert {(v["turno_id"], v["turno_abierto_en"], v["user_nombre"], v["caja_nombre"]) for v in vs} == {
        (t["id"], t["abierto_en"], "AdminTest", "Caja 2")}
    assert _q("SELECT COUNT(*) FROM sales") == [(0,)]


def test_el_corte_a_mitad_de_un_ticket_no_pierde_lo_marcado(b, red, prods):
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 1, 0)
    red.alive = False
    b.add_item(tid, prods["bebida"], 1, 0)  # la persona no hace nada distinto
    b.add_item(tid, prods["pan"], 500, 0)
    assert [(i["product_name"], i["qty"]) for i in b.list_items(tid)] == [("Bebida", 2), ("Pan", 500)]
    assert b.get_ticket(tid)["pending_total"] == 2995
    i = b.list_items(tid)[0]["id"]
    assert b.adjust_item_qty(i, 1) == 3 and b.get_item(i)["line_total"] == 3000
    b.remove_item(b.list_items(tid)[1]["id"])
    assert [(x["product_name"], x["qty"]) for x in b.list_items(tid)] == [("Bebida", 3)]


def test_precio_de_la_copia_y_no_el_que_mande_la_pantalla(b, red, prods):
    ps.update_product(prods["bebida"], sale_price=1500)  # cambia en la Caja 1 durante el corte
    _cortar(b, red)
    _vender(b, prods["bebida"])
    assert cola.pendientes()[0]["venta"]["lineas"][0]["unit_price"] == 1000


def test_el_stock_se_estima_con_lo_vendido_aqui(b, red, prods):
    _cortar(b, red)
    _vender(b, prods["bebida"], 4)
    p = b.get_product(prods["bebida"])
    assert p["stock"] == 6 and p["stock_estimado"]
    assert b.list_products("beb")[0]["stock"] == 6 and b.find_product_by_exact_code_or_name("7801")["stock"] == 6
    tid = b.create_ticket("x")
    b.add_item(tid, prods["bebida"], 9, 0)
    (w,) = b.stock_warnings_for_ticket(tid)
    assert w["stock_resultante"] == -3
    b.cobrar(tid, "efectivo", expected_total=9000)  # sin stock se vende igual
    assert b.get_product(prods["bebida"])["stock"] == -3


def test_stock_de_pack_se_estima_en_sus_componentes(red, prods):
    pack = ps.create_product("Six pack", 5000, es_pack=True)
    ps.crear_receta_pack(pack, [{"componente_id": prods["bebida"], "qty": 6}])
    b = _backend(red)
    b.turno_actual(), copia_auto.actualizar(b)
    _cortar(b, red)
    _vender(b, pack)
    assert b.get_product(prods["bebida"])["stock"] == 4
    tid = b.create_ticket("x")
    b.add_item(tid, pack, 1, 0)
    (w,) = b.stock_warnings_for_ticket(tid)
    assert w["faltantes"][0]["nombre"] == "Bebida" and w["faltantes"][0]["necesario"] == 6


@pytest.mark.parametrize("kw", [{"descuento_tipo": "monto", "descuento_valor": 100}, {"propina": 100},
                                {"seleccion": [{"item_id": 1, "qty": 1}]}])
def test_fuera_de_alcance_no_se_cobra_y_lo_dice(b, red, prods, kw):
    _cortar(b, red)
    with pytest.raises(ValueError, match="[Ss]in conexión"):
        _vender(b, prods["bebida"], **kw)
    with pytest.raises(ValueError, match="[Ss]in conexión"):
        _vender(b, prods["bebida"], medio="fiado")
    tid = b.create_ticket("x")
    for f in (lambda: b.add_common_item(tid, "Hielo", 1, 500), lambda: b.set_ticket_cliente(tid, 1),
              lambda: b.registrar_abono(1, 100, "efectivo"), b.list_movimientos_caja, b.tables_state):
        with pytest.raises((ValueError, SinConexion)):
            f()
    assert cola.resumen()["n"] == 0


def test_producto_con_envase_no_se_vende_sin_su_deposito(red, prods):
    from core import envase_service as es
    core_config.save_config(dict(core_config.load_config(), envases_enabled=True))
    es.asignar_envase_a_producto(prods["bebida"], es.crear_tipo("Botella", 500)["id"], 1)
    b = _backend(red)
    b.turno_actual(), copia_auto.actualizar(b)
    _cortar(b, red)
    with pytest.raises(ValueError, match="envase"):
        _vender(b, prods["bebida"])
    assert cola.resumen()["n"] == 0


def test_sin_copia_no_se_vende(red, prods):
    b = _backend(red)
    b.turno_actual()
    red.alive = False
    with pytest.raises(SinConexion):
        b.list_products("beb")
    assert not b.sin_caja1 and "copia" in b.motivo_no_vende()


def test_sin_turno_no_se_cobra(red, prods):
    b = _backend(red)
    copia_auto.actualizar(b)
    _cortar(b, red)
    with pytest.raises(ValueError, match="turno abierto"):
        _vender(b, prods["bebida"])
    assert cola.pendientes() == []


def test_reloj_de_esta_caja_atrasado_no_vende_con_fecha_mala(b, red, prods, monkeypatch):
    """Tras un corte de luz con la pila mala, el equipo puede volver con otra fecha: la venta se perderia de vista."""
    monkeypatch.setattr(copia, "_ahora", lambda: datetime.now() - timedelta(days=400))
    red.alive = False
    with pytest.raises(SinConexion):
        b.list_products("beb")
    assert "fecha" in b.motivo_no_vende()


def test_la_hora_de_la_venta_es_la_de_la_caja1(red, prods, monkeypatch):
    b = _backend(red)
    b.turno_actual()
    datos = b.pedir_copia("")
    datos["hora_caja1"] = (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    copia.guardar(datos, b.origen)
    _cortar(b, red)
    _vender(b, prods["bebida"])
    f = datetime.strptime(cola.pendientes()[0]["venta"]["fecha"], "%Y-%m-%d %H:%M:%S")
    assert abs((f - datetime.now()).total_seconds() - 3600) < 5


def test_si_la_cola_no_guarda_no_se_cobra(b, red, prods, monkeypatch):
    _cortar(b, red)
    tid = b.create_ticket("x")
    b.add_item(tid, prods["bebida"], 1, 0)
    with monkeypatch.context() as m:
        m.setattr(cola, "_conectar", lambda: (_ for _ in ()).throw(OSError("disco lleno")))
        with pytest.raises(cola.ColaError, match="no la des por cobrada"):
            b.cobrar(tid, "efectivo", expected_total=1000)
    assert b.list_items(tid) and cola.resumen()["n"] == 0
    b.cobrar(tid, "efectivo", expected_total=1000)
    assert cola.resumen()["n"] == 1 and b.get_ticket(tid) is None


def test_comprobante_de_una_venta_sin_conexion(b, red, prods):
    from flet_app import boletas as bol
    _cortar(b, red)
    op = _vender(b, prods["pan"], 350)
    data = b.receipt(op, 1000)
    txt = bol.receipt_text(data)
    for trozo in ("Mi Local", "76.111.111-6", "Pan", "0,350 kg", "$700", "Recibido $1.000", "Vuelto $300", "Redondeo"):
        assert trozo in txt, txt
    assert os.path.isfile(bol.build_pdf(data, path=os.path.join(copia.carpeta(), "x.pdf")))


def test_cortada_la_red_no_se_insiste_en_cada_busqueda(b, red, prods):
    _cortar(b, red)
    red.alive, n = True, len(red.calls)  # contaria los intentos
    for _ in range(5):
        b.list_products("beb")
    _vender(b, prods["bebida"])
    assert len(red.calls) == n


# ---------- sincronizar ----------
def _volver(b, red):
    red.alive = True
    assert b.ping() and not b.sin_caja1


def test_al_volver_se_envia_solo_en_orden_y_cuadra(b, red, prods):
    _cortar(b, red)
    ops = [_vender(b, prods["bebida"], 2), _vender(b, prods["pan"], 350, "debito"),
           _vender(b, prods["bebida"], 3, "mixto", monto_efectivo=1000)]
    red.alive = True
    envio_ventas.vuelta(b)
    assert cola.resumen()["n"] == 0 and not b.sin_caja1
    assert [r[0] for r in _q("SELECT op_id FROM sales ORDER BY id")] == ops
    assert ps.get_product(prods["bebida"])["stock"] == 5 and ps.get_product(prods["pan"])["stock"] == 4650
    t = turno_service.get_open_turn(1, caja_id=CAJA_ID_TESTS)["id"]
    assert (turno_service.get_expected_cash(t), turno_service.get_card_total(t)) == (3000, 2697)
    copia_auto.actualizar(b)
    assert copia.get_product(prods["bebida"])["stock"] == 5


def test_respuesta_perdida_al_sincronizar_no_duplica(b, red, prods):
    _cortar(b, red)
    [_vender(b, prods["bebida"]) for _ in range(3)]
    red.alive, red.perder = True, "sin-conexion"
    envio_ventas.vuelta(b)
    assert cola.resumen()["n"] == 3 and _q("SELECT COUNT(*) FROM sales") == [(1,)] and b.sin_caja1
    red.alive = True
    envio_ventas.vuelta(b)
    assert cola.resumen()["n"] == 0 and _q("SELECT COUNT(*) FROM sales") == [(3,)]
    assert ps.get_product(prods["bebida"])["stock"] == 7


def test_corte_a_mitad_deja_el_resto_en_la_cola(b, red, prods, monkeypatch):
    _cortar(b, red)
    [_vender(b, prods["bebida"]) for _ in range(4)]
    red.alive, real, n = True, b.registrar_venta_sin_caja1, []

    def dos(v):
        n.append(1)
        red.alive = len(n) <= 2
        return real(v)
    monkeypatch.setattr(b, "registrar_venta_sin_caja1", dos)
    envio_ventas.vuelta(b)
    assert cola.resumen()["n"] == 2 and _q("SELECT COUNT(*) FROM sales") == [(2,)]


def test_reinicio_con_ventas_en_cola(b, red, prods):
    _cortar(b, red)
    [_vender(b, prods["bebida"]) for _ in range(2)]
    nuevo = _backend(red)  # se cerro y se abrio el programa
    assert cola.resumen()["n"] == 2
    red.alive = True
    envio_ventas.vuelta(nuevo)
    assert cola.resumen()["n"] == 0 and _q("SELECT COUNT(*) FROM sales") == [(2,)]


def test_una_venta_con_problema_no_frena_a_las_demas(b, red, prods):
    _cortar(b, red)
    _vender(b, prods["bebida"])
    mala = dict(cola.pendientes()[0]["venta"], op_id="f" * 32, turno_id=999)
    cola.encolar(mala, b.origen)
    _vender(b, prods["bebida"])
    red.alive = True
    envio_ventas.vuelta(b)
    (p,) = cola.pendientes()
    assert p["op_id"] == "f" * 32 and "turno" in p["ultimo_error"] and p["intentos"] == 1
    assert _q("SELECT COUNT(*) FROM sales") == [(2,)] and "turno" in b.envio["error"]


def test_un_error_interno_en_una_venta_no_frena_a_las_demas(b, red, prods, monkeypatch):
    from core import ventas_sin_caja1 as vsc
    _cortar(b, red)
    ops = [_vender(b, prods["bebida"]) for _ in range(3)]
    real = vsc.registrar
    monkeypatch.setattr(vsc, "registrar", lambda v: 1 / 0 if v["op_id"] == ops[0] else real(v))
    red.alive = True
    envio_ventas.vuelta(b)
    assert [p["op_id"] for p in cola.pendientes()] == [ops[0]] and not b.sin_caja1


def test_caja1_con_version_anterior_deja_todo_en_la_cola(b, red, prods, monkeypatch):
    from flet_app.api_client import ApiError
    _cortar(b, red)
    _vender(b, prods["bebida"])
    red.alive = True
    monkeypatch.setattr(b, "registrar_venta_sin_caja1",
                        lambda v: (_ for _ in ()).throw(ApiError("Ruta no encontrada.", 404)))
    envio_ventas.vuelta(b)
    assert cola.resumen()["n"] == 1 and "versión anterior" in b.envio["error"]


def test_producto_borrado_y_precio_cambiado_durante_el_corte(b, red, prods):
    _cortar(b, red)
    a, c = _vender(b, prods["bebida"], 2), _vender(b, prods["pan"], 1000)
    ps.update_product(prods["pan"], sale_price=2500)
    with db_manager.get_conn() as con:
        con.execute("DELETE FROM movimientos_stock WHERE product_id=?", (prods["bebida"],))
        con.execute("DELETE FROM products WHERE id=?", (prods["bebida"],))
        con.commit()
    red.alive = True
    envio_ventas.vuelta(b)
    assert cola.resumen()["n"] == 0
    assert _q("SELECT total FROM sales WHERE op_id IN (?, ?) ORDER BY id", a, c) == [(2000,), (1990,)]
    assert "Bebida" in cola.avisos()[0]


# ---------- los tres riesgos, de punta a punta ----------
def test_riesgo1_corte_justo_al_cobrar(b, red, prods):
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 2, 0)
    b.list_items(tid)
    red.perder = "/charge"
    op, _w = b.cobrar(tid, "efectivo", expected_total=2000)  # la cajera no nota nada raro
    assert _q("SELECT COUNT(*), MAX(op_id) FROM sales") == [(1, op)] and cola.resumen()["n"] == 1
    assert b.get_ticket(tid) is None  # no se puede volver a cobrar
    red.alive = True
    envio_ventas.vuelta(b)
    assert cola.resumen()["n"] == 0 and cola.avisos() == []
    assert _q("SELECT COUNT(*) FROM sales") == [(1,)] and ps.get_product(prods["bebida"])["stock"] == 8


def test_riesgo1_si_el_cobro_no_alcanzo_a_llegar_se_registra_desde_la_cola(b, red, prods):
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 2, 0)
    red.alive = False
    b.cobrar(tid, "debito", expected_total=2000)
    red.alive = True
    envio_ventas.vuelta(b)
    assert _q("SELECT total, pay_method FROM sales") == [(2000, "debito")] and ts.get_ticket(tid) is None


@pytest.mark.parametrize("kw", [{"descuento_tipo": "porcentaje", "descuento_valor": 10}, {"medio": "fiado"}])
def test_cobro_dudoso_que_no_es_basico_queda_apartado(b, red, prods, kw):
    from core import fiado_service as fs
    medio = kw.pop("medio", "efectivo")
    if medio == "fiado":
        kw = {"cliente_fiado_id": fs.create_cliente("Ana")}
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 2, 0)
    red.perder = "/charge"
    with pytest.raises(RespuestaPerdida):
        b.cobrar(tid, medio, expected_total=2000, **kw)
    assert b.en_duda(tid) and b.get_ticket(tid) is None  # sin conexion nadie lo cobra de nuevo
    assert tid not in [t["id"] for t in b.list_open_tickets()] and cola.resumen()["n"] == 0
    _volver(b, red)
    assert not any(t["id"] == tid for t in b.list_open_tickets()) and _q("SELECT COUNT(*) FROM sales") == [(1,)]


def test_cobro_dudoso_que_no_llego_reaparece_para_cobrarlo(b, red, prods, monkeypatch):
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 2, 0)
    real = red.request

    def pierde_antes(method, url, **k):
        if "/charge" in url:
            red.alive = False
            raise requests.ReadTimeout("no alcanzo")
        return real(method, url, **k)
    with monkeypatch.context() as m:
        m.setattr(red, "request", pierde_antes)
        with pytest.raises(RespuestaPerdida):
            b.cobrar(tid, "efectivo", expected_total=2000, propina=100)
    assert b.get_ticket(tid) is None
    _volver(b, red)
    assert b.get_ticket(tid) and not b.en_duda(tid)
    b.cobrar(tid, "efectivo", expected_total=2000)
    assert _q("SELECT COUNT(*) FROM sales") == [(1,)]


def test_riesgo2_ticket_abierto_cobrado_sin_conexion(b, red, prods):
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 1, 0)
    red.alive = False
    b.add_item(tid, prods["bebida"], 1, 0)
    b.cobrar(tid, "efectivo", expected_total=2000)
    assert ts.get_ticket(tid)  # en la Caja 1 sigue abierto
    red.alive = True
    b.ping()
    # Volvio, pero la venta aun no se envia: en esta caja no se puede tocar para cobrarla otra vez.
    assert b.get_ticket(tid) is None and tid not in [t["id"] for t in b.list_open_tickets()]
    envio_ventas.vuelta(b)
    assert ts.get_ticket(tid) is None and _q("SELECT total FROM sales") == [(2000,)]


def test_riesgo2_linea_enviada_justo_en_el_corte(b, red, prods):
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 1, 0)
    red.perder = "/items"
    b.add_item(tid, prods["pan"], 500, 0)  # la Caja 1 la agrego; aqui no se supo
    assert [i["qty"] for i in b.list_items(tid)] == [1, 500] and len(ts.list_items(tid)) == 2
    b.cobrar(tid, "efectivo", expected_total=1995)
    red.alive = True
    envio_ventas.vuelta(b)
    assert ts.get_ticket(tid) is None and _q("SELECT total FROM sales") == [(1990,)] and cola.avisos() == []


def _otra_caja_reutiliza(tid, pid, qty=1):
    """Otra caja cerro el ticket `tid` y abrio uno nuevo: la base le da el mismo numero."""
    if ts.get_ticket(tid):
        ts.delete_ticket(tid)
    assert ts.create_ticket("De otra persona") == tid
    ts.add_item(tid, pid, qty, 1000)
    with db_manager.get_conn() as con:
        con.execute("UPDATE open_tickets SET created_at='2030-01-01 10:00:00' WHERE id=?", (tid,))
        con.commit()


def test_numero_de_ticket_reutilizado_no_borra_lo_de_otra_persona(b, red, prods):
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 1, 0)
    _cortar(b, red)
    b.cobrar(tid, "efectivo", expected_total=1000)
    _otra_caja_reutiliza(tid, prods["bebida"])
    red.alive = True
    envio_ventas.vuelta(b)
    assert [i["qty"] for i in ts.list_items(tid)] == [1] and _q("SELECT COUNT(*) FROM sales") == [(1,)]
    assert len(cola.avisos()) == 1 and [t["name"] for t in b.list_open_tickets()] == ["De otra persona"]


def test_numero_reutilizado_no_se_elimina_al_volver(b, red, prods):
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 1, 0)
    _cortar(b, red)
    b.delete_ticket(tid)
    _otra_caja_reutiliza(tid, prods["bebida"])
    _volver(b, red)
    assert ts.get_ticket(tid)["name"] == "De otra persona"


def test_cobro_dudoso_no_se_traga_el_cobro_de_otro_ticket_con_el_mismo_numero(b, red, prods):
    """Fiado que SI quedo pero sin respuesta; despues, otro ticket igual con el mismo numero: son dos ventas."""
    from core import fiado_service as fs
    cli = fs.create_cliente("Pedro")
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 1, 0)
    red.perder = "/charge"
    with pytest.raises(RespuestaPerdida):
        b.cobrar(tid, "fiado", expected_total=1000, cliente_fiado_id=cli)
    _volver(b, red)
    _otra_caja_reutiliza(tid, prods["bebida"])
    b.list_open_tickets()
    b.cobrar(tid, "fiado", expected_total=1000, cliente_fiado_id=cli)
    assert _q("SELECT COUNT(*) FROM sales") == [(2,)] and ts.get_ticket(tid) is None


def test_ticket_nuevo_con_el_numero_de_uno_por_enviar_se_puede_usar(b, red, prods):
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 1, 0)
    _cortar(b, red)
    b.cobrar(tid, "efectivo", expected_total=1000)
    ts.delete_ticket(tid)
    _volver(b, red)  # la venta sigue por enviar
    assert b.create_ticket("Ticket 2") == tid
    b.add_item(tid, prods["bebida"], 2, 0)
    assert [i["qty"] for i in b.list_items(tid)] == [2] and len(b.list_open_tickets()) == 1


def test_vuelve_sin_cambios_y_el_ticket_sigue_en_la_caja1(b, red, prods):
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 1, 0)
    _cortar(b, red)
    assert b.list_items(tid) and b.es_ticket_local(tid)
    _volver(b, red)
    assert not b.es_ticket_local(tid)
    b.add_item(tid, prods["bebida"], 1, 0)
    assert ts.list_items(tid)[0]["qty"] == 2


def test_vuelve_con_cambios_y_el_ticket_se_termina_en_esta_caja(b, red, prods):
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 1, 0)
    red.alive = False
    b.add_item(tid, prods["bebida"], 1, 0)
    nuevo = b.create_ticket("Ticket 2")
    vacio = b.create_ticket("Ticket 3")
    b.add_item(nuevo, prods["pan"], 500, 0)
    _volver(b, red)
    assert b.es_ticket_local(tid) and b.es_ticket_local(nuevo) and b.get_ticket(vacio) is None
    ids = [t["id"] for t in b.list_open_tickets()]
    assert sorted(ids) == sorted([tid, nuevo])  # una sola vez, con lo de esta caja
    assert {t["id"]: t["pending_total"] for t in b.list_open_tickets()}[tid] == 2000
    b.cobrar(tid, "efectivo", expected_total=2000)
    b.cobrar(nuevo, "efectivo", expected_total=995)
    envio_ventas.vuelta(b)
    assert _q("SELECT total FROM sales ORDER BY id") == [(2000,), (990,)] and ts.get_ticket(tid) is None


def test_eliminar_un_ticket_tocado_sin_conexion_lo_elimina_en_la_caja1_al_volver(b, red, prods):
    tid = b.create_ticket("Ticket 1")
    b.add_item(tid, prods["bebida"], 1, 0)
    red.alive = False
    b.add_item(tid, prods["bebida"], 1, 0)
    _volver(b, red)
    b.delete_ticket(tid)
    assert ts.get_ticket(tid) is None and b.get_ticket(tid) is None


def test_sesion_vencida_no_se_confunde_con_un_corte(b, red, prods, monkeypatch):
    """La Caja 1 contesta que no: clave cambiada o licencia sin cupo. Ahi no se vende por el costado."""
    from flet_app.api_client import ApiError
    real = red._c.open
    monkeypatch.setattr(red._c, "open", lambda *a, **k: real(*a, **dict(k, headers={**(k.get("headers") or {}), "X-Session-Token": "x"})))
    with pytest.raises(ApiError):
        b.list_products("beb")
    assert not b.sin_caja1


# ---------- pantalla ----------
@pytest.fixture
def pantalla(red, prods, monkeypatch):
    monkeypatch.setattr(pos_main, "make_backend", lambda settings=None, session=None: _backend(red))
    monkeypatch.setattr(pos_main, "get_caja_settings", lambda cfg=None: {
        "mode": "client", "server_url": "http://caja1:8780", "caja_number": 2, "caja_name": "Caja 2",
        "api_port": 8780, "api_token": TOKEN})
    page = FakePage()
    pos_main.main(page)
    pos_main.backend.turno_actual()
    copia_auto.actualizar(pos_main.backend)
    return page


def _controles(c, visto=None):
    visto = set() if visto is None else visto
    if c is None or id(c) in visto or not isinstance(c, ft.BaseControl):
        return
    visto.add(id(c))
    yield c
    for attr in ("content", "title"):
        yield from _controles(getattr(c, attr, None), visto)
    for attr in ("controls", "actions", "rows", "cells"):
        for h in getattr(c, attr, None) or []:
            yield from _controles(h, visto)


def _boton(raiz, texto):
    for c in _controles(raiz):
        t = getattr(c, "content", None)
        if getattr(c, "on_click", None) and texto in (t, getattr(t, "value", None)):
            return c
    raise AssertionError(texto)


def _escanear(page, codigo):
    _search_input(page).value = codigo
    asyncio.run(_search_input(page).on_submit(None))


def _textos(c):
    return " ".join(str(x.value) for x in _controles(c) if isinstance(x, ft.Text) and x.visible is not False)


def _cobrar(page, recibido="5.000"):
    _cobrar_btn(page).on_click(None)
    (dlg,) = _dialogs(page)
    campo = next(c for c in _controles(dlg) if isinstance(c, ft.TextField) and str(c.label).startswith("Monto recibido"))
    campo.value = recibido
    campo.on_change(None)
    asyncio.run(_boton(dlg, "Cobrar sin imprimir (F2)").on_click(None))


def _cerrar_dialogos(page):
    for d in _dialogs(page):
        d.open = False


def test_pantalla_corte_vender_volver_y_sincronizar(pantalla, red, prods):
    page = pantalla
    _escanear(page, "7801")
    red.alive = False
    _escanear(page, "7801")
    aviso = _textos(_conn_bar(page))
    assert _conn_bar(page).visible and "Sin conexión con la Caja 1: vendiendo igual · 0 ventas por enviar" in aviso
    assert copia._ahora().strftime("%H:") in aviso and "estimado" in aviso and "antigua" not in aviso
    assert not _cobrar_btn(page).disabled and "2.000" in _cobrar_btn(page).content.value
    _cobrar(page)
    # Sin cuadro ni aviso tras cobrar; la barra de conexion cuenta la venta por enviar.
    assert _dialogs(page) == []
    from tests.test_venta_rapida_0213 import _ultimo
    ultimo = _ultimo(page)
    assert "guardada en esta caja" in ultimo and "Vuelto: $3.000" in ultimo
    assert "1 venta por enviar" in _textos(_conn_bar(page))
    _cerrar_dialogos(page)
    red.alive = True
    envio_ventas.vuelta(pos_main.backend)
    assert not _conn_bar(page).visible and not _badge(page).visible
    assert _q("SELECT total FROM sales") == [(2000,)]
    _escanear(page, "7801")
    assert "1.000" in _cobrar_btn(page).content.value and ts.list_open_tickets()


def test_pantalla_botones_apagados_con_explicacion(pantalla, red, prods):
    page = pantalla
    _escanear(page, "7801")
    red.alive = False
    _escanear(page, "7801")
    raiz = page.controls[0]
    for texto in ("Producto común", "Movimiento de caja", "Elegir cliente", "+ Nuevo"):
        c = _boton(raiz, texto)
        assert c.disabled and "Sin conexión con la Caja 1" in c.tooltip, texto
        assert c.opacity < 1, f"{texto}: apagado, pero se ve encendido"
    for texto in ("Cerrar turno", "Cambiar usuario"):  # fase 3: se puede sin la Caja 1
        assert not _boton(raiz, texto).disabled and _boton(raiz, texto).opacity == 1, texto
    assert "sin fiado" in _textos(_conn_bar(page)).lower()
    for texto in ("Productos", "Clientes", "Reportes", "Compras"):
        nav = next(c for c in _controles(raiz) if isinstance(c, ft.Container) and c.on_click and isinstance(c.content, ft.Row)
                   and texto in [getattr(x, "value", None) for x in c.content.controls])
        asyncio.run(nav.on_click(None))
        assert "Sin conexión con la Caja 1" in _textos(_dialogs(page)[0]), texto
        _cerrar_dialogos(page)
    red.alive = True
    envio_ventas.vuelta(pos_main.backend)
    # El ticket armado sin conexion sigue siendo de venta basica
    assert not _boton(raiz, "Cerrar turno").disabled and not _boton(raiz, "Movimiento de caja").disabled
    assert _boton(raiz, "Producto común").disabled and "sin conexión" in _boton(raiz, "Producto común").tooltip
    _cobrar(page)
    _cerrar_dialogos(page)
    assert not _boton(raiz, "Producto común").disabled


def test_pantalla_copia_antigua_lo_dice(pantalla, red, monkeypatch):
    real = copia._ahora
    monkeypatch.setattr(copia, "_ahora", lambda: real() + timedelta(hours=30))
    red.alive = False
    _escanear(pantalla, "7801")
    assert "antigua" in _textos(_conn_bar(pantalla))


def test_pantalla_sin_copia_explica_como_se_consigue(pantalla, red):
    os.remove(copia.ruta())
    red.alive = False
    _escanear(pantalla, "7801")
    aviso = _textos(_conn_bar(pantalla))
    assert "No se puede vender" in aviso and "Se guarda sola la primera vez" in aviso and _cobrar_btn(pantalla).disabled


def test_pantalla_descuento_elegido_no_se_aplica_y_se_dice(pantalla, red):
    page = pantalla
    _escanear(page, "7801")
    chip = next(c for c in _controles(page.controls[0]) if isinstance(c, ft.Container) and c.on_click
                and getattr(c.content, "value", None) == "10%")
    chip.on_click(None)
    assert "$900" in _cobrar_btn(page).content.value
    red.alive = False
    _escanear(page, "7801")
    assert "$2.000" in _cobrar_btn(page).content.value
    assert "Sin conexión con la Caja 1" in _textos(page.controls[0].controls[1].controls[1].content.controls[1])


def test_pantalla_disco_lleno_no_cobra(pantalla, red, monkeypatch):
    page = pantalla
    _escanear(page, "7801")
    red.alive = False
    _escanear(page, "7801")
    monkeypatch.setattr(cola, "encolar", lambda *a: (_ for _ in ()).throw(cola.ColaError("La venta no quedó guardada")))
    _cobrar(page)
    assert "no quedó guardada" in _textos(_dialogs(page)[-1]) and "cobrada." not in _textos(_dialogs(page)[-1])
    assert "$2.000" in _cobrar_btn(page).content.value


def test_pantalla_aviso_de_revision_queda_hasta_verlo(pantalla, red, prods):
    page = pantalla
    _escanear(page, "7801")
    red.alive = False
    _escanear(page, "7801")
    _cobrar(page)
    _cerrar_dialogos(page)
    tid = ts.list_open_tickets()[0]["id"]
    ss.cobrar_ticket(tid)  # otra caja cobro el mismo ticket durante el corte
    red.alive = True
    envio_ventas.vuelta(pos_main.backend)
    assert "ya no estaba abierto" in _textos(_conn_bar(page))
    _boton(_conn_bar(page), "Entendido").on_click(None)
    assert not _conn_bar(page).visible and cola.avisos() == []


def test_pantalla_quedan_ventas_por_enviar_y_se_ve(pantalla, red, prods):
    page = pantalla
    _escanear(page, "7801")
    red.alive = False
    _escanear(page, "7801")
    _cobrar(page)
    _cerrar_dialogos(page)
    v = cola.pendientes()[0]["venta"]
    cola.encolar(dict(v, op_id="e" * 32, turno_id=999), "x")
    red.alive = True
    envio_ventas.vuelta(pos_main.backend)
    t = _textos(_conn_bar(page))
    assert _conn_bar(page).visible and "1 venta por enviar" in t and "turno" in t and "se reintenta" in t.lower()


def test_pantalla_modo_restoran_sigue_con_tickets_normales(pantalla, red, prods):
    page = pantalla
    core_config.save_config(dict(core_config.load_config(), tables_enabled=True, tables=["Mesa 1"]))
    b = pos_main.backend
    copia_auto.actualizar(b)
    _escanear(page, "7801")
    red.alive = False
    _escanear(page, "7801")
    assert not _cobrar_btn(page).disabled
    red.alive = True
    envio_ventas.vuelta(b)
    # Lo armado sin conexion no desaparece detras de la grilla de mesas.
    assert any(b.es_ticket_local(t["id"]) for t in b.list_open_tickets())
    _cobrar(page)
    envio_ventas.vuelta(b)
    assert _q("SELECT total FROM sales") == [(2000,)]


def test_la_cola_no_guarda_la_clave_ni_pines(b, red, prods):
    _cortar(b, red)
    _vender(b, prods["bebida"])
    crudo = open(cola.ruta(), "rb").read()
    assert TOKEN.encode() not in crudo and "pin" not in json.dumps(cola.pendientes()[0]["venta"]).lower()
    assert session.actual()["nombre"] == "AdminTest"
