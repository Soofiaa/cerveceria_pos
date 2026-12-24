"""0.2.12 fase 2: la Caja 1 registra las ventas que una caja adicional hizo sin conexion. Una sola vez cada una."""
import sqlite3
import threading
import uuid

import pytest

from conftest import CAJA_ID_TESTS
from core import compras_service as cs
from core import config as core_config
from core import db_manager
from core import product_service as ps
from core import report_service as rs
from core import sales_service as ss
from core import ticket_service as ts
from core import turno_service
from core import user_service as us
from core import ventas_sin_caja1 as vsc
from core.operaciones_service import DIAS_CONSERVACION, MINIMO_CONSERVADO
from core.sales_service import redondeo_efectivo
from core.venta_peso import line_total
from flet_app.api_server import create_app

AYER = "2026-12-23 21:15:00"


def _q(sql, *a):
    with db_manager.get_conn() as con:
        return con.execute(sql, a).fetchall()


@pytest.fixture
def api(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token="t"))
    return create_app().test_client()


def _post(api, ruta, cuerpo, **cab):
    return api.post(ruta, json=cuerpo, headers={"X-Caja-Token": "t", **cab})


def _turno():
    return turno_service.get_open_turn(1, caja_id=CAJA_ID_TESTS)


def linea(pid, qty=1, **cambios):
    p = ps.get_product(pid)
    ln = {"product_id": pid, "name": p["name"], "barcode": p["barcode"], "qty": qty, "sale_mode": p["sale_mode"],
          "unit_price": p["sale_price"], "monto_fijo": None, "item_id": None}
    ln.update(cambios)
    ln["line_total"] = ln["monto_fijo"] or line_total(ln["qty"], ln["unit_price"], ln["sale_mode"])
    return ln


def venta(lineas, medio="efectivo", ticket=None, **cambios):
    sub = sum(ln["line_total"] for ln in lineas)
    red = redondeo_efectivo(sub) if medio == "efectivo" else 0
    t = _turno()
    v = {"op_id": uuid.uuid4().hex, "fecha": AYER, "caja_id": CAJA_ID_TESTS, "caja_nombre": "Caja 2",
         "user_id": 1, "user_nombre": "AdminTest", "turno_id": t["id"], "turno_op": None, "turno_abierto_en": t["abierto_en"],
         "lineas": lineas, "subtotal": sub, "redondeo": red, "total": sub + red, "pay_method": medio,
         "monto_efectivo": None, "monto_tarjeta": None, "desfase_s": 0, "ticket": ticket}
    v.update(cambios)
    return v


def _ticket(tid, dudosas=()):
    return {"id": tid, "creado": ts.get_ticket(tid)["created_at"], "items": [{"item_id": i["id"], "product_id": i["product_id"], "qty": i["qty"]}
                                 for i in ts.list_items(tid)], "dudosas": list(dudosas)}


# ---------- la venta queda como se hizo ----------
def test_conserva_fecha_usuario_turno_medio_y_precio(api):
    cajera = us.create_user("Vale", "cajero", "5678")
    p = ps.create_product("Bebida", 1000, purchase_price=600, stock=10)
    ln = linea(p, 2)
    ps.update_product(p, sale_price=1500, purchase_price=700)  # subio durante el corte
    r = _post(api, "/api/ventas/sin-conexion", {"venta": venta([ln], user_id=cajera, user_nombre="Vale")})
    assert r.status_code == 201 and r.get_json()["ya_estaba"] is False
    sid = r.get_json()["sale_id"]
    assert _q("SELECT created_at, user_id, turno_id, pay_method, subtotal, total, status FROM sales WHERE id=?", sid) == [
        (AYER, cajera, _turno()["id"], "efectivo", 2000, 2000, "pagada")]
    # Cobrado a 1.000 aunque ahora valga 1.500; la ganancia usa el costo que conoce la Caja 1.
    assert _q("SELECT unit_price, line_total, gain_per_unit FROM sale_items WHERE sale_id=?", sid) == [(1000, 2000, 300)]
    assert ps.get_product(p)["stock"] == 8


def test_los_reportes_y_el_turno_cuadran_en_el_dia_que_se_vendio(api):
    p = ps.create_product("Bebida", 1000, stock=10)
    _post(api, "/api/ventas/sin-conexion", {"venta": venta([linea(p)])})
    _post(api, "/api/ventas/sin-conexion", {"venta": venta([linea(p)], "debito")})
    _post(api, "/api/ventas/sin-conexion", {"venta": venta([linea(p, 3)], "mixto", monto_efectivo=1000, monto_tarjeta=2000)})
    ayer = rs.summary("2026-12-23", "2026-12-23")
    assert (ayer["total"], ayer["tickets"]) == (5000, 3)
    assert turno_service.get_expected_cash(_turno()["id"]) == 2000
    assert turno_service.get_card_total(_turno()["id"]) == 3000


def test_el_kardex_lleva_la_fecha_de_la_venta(api):
    p = ps.create_product("Bebida", 1000, stock=10)
    _post(api, "/api/ventas/sin-conexion", {"venta": venta([linea(p, 4)])})
    m = cs.kardex(p)["movimientos"][-1]
    assert (m["fecha"], m["tipo"], m["qty"], m["saldo"]) == (AYER, "venta", -4, 6)


def test_granel_por_peso_y_por_monto(api):
    p = ps.create_product("Pan", 1990, stock=5000, sale_mode="peso")
    r = _post(api, "/api/ventas/sin-conexion", {"venta": venta([linea(p, 350), linea(p, 503, monto_fijo=1000)])})
    sid = r.get_json()["sale_id"]
    assert _q("SELECT qty, line_total, monto_fijo, sale_mode FROM sale_items WHERE sale_id=? ORDER BY id", sid) == [
        (350, 697, None, "peso"), (503, 1000, 1000, "peso")]
    assert _q("SELECT subtotal, redondeo, total FROM sales WHERE id=?", sid) == [(1697, 3, 1700)]
    assert ps.get_product(p)["stock"] == 5000 - 853


def test_un_pack_descuenta_sus_componentes(api):
    c = ps.create_product("Lata", 500, stock=24)
    pack = ps.create_product("Six pack", 2500, es_pack=True)
    ps.crear_receta_pack(pack, [{"componente_id": c, "qty": 6}])
    _post(api, "/api/ventas/sin-conexion", {"venta": venta([linea(pack, 2)])})
    assert ps.get_product(c)["stock"] == 12


# ---------- una sola vez ----------
def test_repetir_el_envio_devuelve_la_misma_venta(api):
    p = ps.create_product("Bebida", 1000, stock=10)
    v = venta([linea(p, 2)])
    a = _post(api, "/api/ventas/sin-conexion", {"venta": v}).get_json()
    b = _post(api, "/api/ventas/sin-conexion", {"venta": v})
    assert b.status_code == 200 and b.get_json() == {"sale_id": a["sale_id"], "ya_estaba": True, "avisos": []}
    assert _q("SELECT COUNT(*) FROM sales") == [(1,)] and ps.get_product(p)["stock"] == 8


def test_dos_envios_simultaneos_registran_uno(api):
    p = ps.create_product("Bebida", 1000, stock=10)
    v, out = venta([linea(p, 2)]), []
    hilos = [threading.Thread(target=lambda: out.append(vsc.registrar(v))) for _ in range(6)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert len({r["sale_id"] for r in out}) == 1 and sum(not r["ya_estaba"] for r in out) == 1
    assert _q("SELECT COUNT(*) FROM sales") == [(1,)] and ps.get_product(p)["stock"] == 8


def test_si_falla_a_mitad_no_queda_nada_y_el_reintento_entra(api, monkeypatch):
    p = ps.create_product("Bebida", 1000, stock=10)
    tid = ts.create_ticket("Ticket 1")
    ts.add_item(tid, p, 2, 1000)
    v = venta([linea(p, 2)], ticket=_ticket(tid))
    with monkeypatch.context() as m:
        m.setattr(vsc, "_cerrar_ticket", lambda *a: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            vsc.registrar(v)
    assert _q("SELECT COUNT(*) FROM sales") == [(0,)] and ps.get_product(p)["stock"] == 10
    assert vsc.registrar(v)["ya_estaba"] is False and ps.get_product(p)["stock"] == 8


def test_riesgo1_cobro_con_respuesta_perdida_y_repetido_sin_conexion_es_una_venta(api):
    p = ps.create_product("Bebida", 1000, stock=10)
    tid = ts.create_ticket("Ticket 1")
    ts.add_item(tid, p, 2, 1000)
    v = venta([linea(p, 2)], ticket=_ticket(tid))
    # La Caja 1 lo cobro; la respuesta nunca llego y la caja la guardo en su cola con el mismo identificador.
    cobro = _post(api, f"/api/tickets/{tid}/charge", {"pay_method": "efectivo"}, **{"X-Operacion-Id": v["op_id"]})
    assert cobro.status_code == 201
    r = _post(api, "/api/ventas/sin-conexion", {"venta": v}).get_json()
    assert r == {"sale_id": cobro.get_json()["sale_id"], "ya_estaba": True, "avisos": []}
    assert _q("SELECT COUNT(*) FROM sales") == [(1,)] and ps.get_product(p)["stock"] == 8


def test_riesgo1_el_cobro_original_llega_despues_que_la_cola(api):
    p = ps.create_product("Bebida", 1000, stock=10)
    tid = ts.create_ticket("Ticket 1")
    ts.add_item(tid, p, 2, 1000)
    v = venta([linea(p, 2)], ticket=_ticket(tid))
    _post(api, "/api/ventas/sin-conexion", {"venta": v})
    # Pedido atascado en la red que llega tarde. Aunque el ticket siguiera abierto, el identificador ya se uso.
    otro = ts.create_ticket("Ticket 1")
    ts.add_item(otro, p, 2, 1000)
    for t in (tid, otro):
        r = _post(api, f"/api/tickets/{t}/charge", {"pay_method": "efectivo"}, **{"X-Operacion-Id": v["op_id"]})
        assert r.status_code >= 400, r.get_json()
    assert _q("SELECT COUNT(*) FROM sales") == [(1,)] and ps.get_product(p)["stock"] == 8


def test_si_quedo_con_otro_medio_se_avisa(api):
    p = ps.create_product("Bebida", 1000, stock=10)
    tid = ts.create_ticket("Ticket 1")
    ts.add_item(tid, p, 1, 1000)
    v = venta([linea(p)], "debito")
    _post(api, f"/api/tickets/{tid}/charge", {"pay_method": "efectivo"}, **{"X-Operacion-Id": v["op_id"]})
    r = _post(api, "/api/ventas/sin-conexion", {"venta": v}).get_json()
    assert r["ya_estaba"] and "Efectivo" in r["avisos"][0] and "Tarjeta de débito" in r["avisos"][0]


@pytest.mark.parametrize("via", ["cobro", "cola"])
def test_riesgo3_el_identificador_no_se_borra_nunca(api, via):
    p = ps.create_product("Bebida", 1000, stock=10)
    tid = ts.create_ticket("Ticket 1")
    ts.add_item(tid, p, 2, 1000)
    v = venta([linea(p, 2)], ticket=_ticket(tid))
    if via == "cobro":
        _post(api, f"/api/tickets/{tid}/charge", {"pay_method": "efectivo"}, **{"X-Operacion-Id": v["op_id"]})
    else:
        _post(api, "/api/ventas/sin-conexion", {"venta": v})
    # Pasan 200 dias y miles de operaciones: la lista de operaciones se poda de verdad.
    with db_manager.get_conn() as con:
        con.execute("UPDATE operaciones_api SET creado_en = creado_en - ?", (200 * 86400,))
        con.executemany("INSERT INTO operaciones_api (op_id, huella, user_id, caja_id, status, resultado, creado_en) "
                        "VALUES (?, 'x', 1, 'c', 200, '{}', 1)", [(f"viejo-{i:020}",) for i in range(MINIMO_CONSERVADO + 5)])
        con.commit()
    t2 = ts.create_ticket("Otro")
    ts.add_item(t2, p, 1, 1000)
    _post(api, f"/api/tickets/{t2}/charge", {"pay_method": "efectivo"}, **{"X-Operacion-Id": uuid.uuid4().hex})
    assert DIAS_CONSERVACION < 200 and _q("SELECT COUNT(*) FROM operaciones_api WHERE op_id=?", v["op_id"]) == [(0,)]
    assert _post(api, "/api/ventas/sin-conexion", {"venta": v}).get_json()["ya_estaba"] is True
    assert _q("SELECT COUNT(*) FROM sales") == [(2,)] and ps.get_product(p)["stock"] == 7


def test_una_venta_anulada_no_revive_al_reintentar(api):
    p = ps.create_product("Bebida", 1000, stock=10)
    v = venta([linea(p, 2)])
    sid = _post(api, "/api/ventas/sin-conexion", {"venta": v}).get_json()["sale_id"]
    ss.annul_sale(sid, 1, caja_id=CAJA_ID_TESTS)
    assert _post(api, "/api/ventas/sin-conexion", {"venta": v}).get_json()["sale_id"] == sid
    assert _q("SELECT status FROM sales") == [("anulada",)] and ps.get_product(p)["stock"] == 10


# ---------- nunca se rechaza una venta ya cobrada ----------
def test_producto_borrado_durante_el_corte(api):
    p = ps.create_product("Galletas", 890, barcode="777", stock=0)
    ln = linea(p, 2)
    with db_manager.get_conn() as con:
        con.execute("DELETE FROM movimientos_stock WHERE product_id=?", (p,))
        con.execute("DELETE FROM products WHERE id=?", (p,))
        con.commit()
    r = _post(api, "/api/ventas/sin-conexion", {"venta": venta([ln])})
    assert r.status_code == 201 and "Galletas" in r.get_json()["avisos"][0]
    (it,) = ss.items_de_venta(r.get_json()["sale_id"])
    assert (it["product_name"], it["qty"], it["unit_price"], it["line_total"]) == ("Galletas", 2, 890, 1780)


def test_numero_de_producto_reutilizado_no_descuenta_del_otro(api):
    """SQLite entrega de nuevo el numero del ultimo producto borrado: puede ser otro producto."""
    p = ps.create_product("Galletas", 890, barcode="777")
    ln = linea(p, 2)
    with db_manager.get_conn() as con:
        con.execute("DELETE FROM movimientos_stock WHERE product_id=?", (p,))
        con.execute("DELETE FROM products WHERE id=?", (p,))
        con.commit()
    assert ps.create_product("Vino caro", 9990, barcode="888", stock=5) == p
    r = _post(api, "/api/ventas/sin-conexion", {"venta": venta([ln])}).get_json()
    assert ss.items_de_venta(r["sale_id"])[0]["product_name"] == "Galletas"
    assert ps.get_product(p)["stock"] == 5


def test_producto_renombrado_queda_con_el_nombre_cobrado_y_descuenta(api):
    p = ps.create_product("Bebida", 1000, barcode="777", stock=10)
    ln = linea(p)
    ps.update_product(p, name="Bebida 1,5 L")
    r = _post(api, "/api/ventas/sin-conexion", {"venta": venta([ln])}).get_json()
    assert ss.items_de_venta(r["sale_id"])[0]["product_name"] == "Bebida"
    assert ps.get_product(p)["stock"] == 9 and r["avisos"] == []


def test_producto_que_paso_a_venderse_por_peso_no_mezcla_unidades_con_gramos(api):
    p = ps.create_product("Queso", 5000, barcode="777", stock=10)
    ln = linea(p, 2)
    with db_manager.get_conn() as con:
        con.execute("UPDATE products SET sale_mode='peso', stock=8000 WHERE id=?", (p,))
        con.commit()
    r = _post(api, "/api/ventas/sin-conexion", {"venta": venta([ln])}).get_json()
    assert ps.get_product(p)["stock"] == 8000 and "Queso" in r["avisos"][0]


def test_desactivado_sin_stock_usuario_inactivo_turno_cerrado_y_solo_lectura(api, monkeypatch):
    from core import licencia
    cajera = us.create_user("Vale", "cajero", "5678")
    p = ps.create_product("Bebida", 1000, stock=0)
    v = venta([linea(p, 3)], user_id=cajera, user_nombre="Vale")
    ps.desactivar_producto(p)
    us.update_user_status(cajera, 0)
    turno_service.close_turn(v["turno_id"], 0, 1)
    monkeypatch.setitem(licencia._estado, "modo", licencia.SOLO_LECTURA)
    r = _post(api, "/api/ventas/sin-conexion", {"venta": v})
    assert r.status_code == 201, r.get_json()
    assert ps.get_product(p)["stock"] == -3
    assert _q("SELECT turno_id, user_id FROM sales") == [(v["turno_id"], cajera)]


def test_pack_que_quedo_sin_componentes_se_registra(api):
    c = ps.create_product("Lata", 500, stock=24)
    pack = ps.create_product("Six pack", 2500, es_pack=True)
    ps.crear_receta_pack(pack, [{"componente_id": c, "qty": 6}])
    ln = linea(pack)
    ps.quitar_receta_pack(pack)
    assert _post(api, "/api/ventas/sin-conexion", {"venta": venta([ln])}).status_code == 201


# ---------- lo que si se rechaza (y queda en la cola): no es de este local o viene alterado ----------
@pytest.mark.parametrize("cambios", [{"turno_id": 999}, {"turno_abierto_en": "2020-01-01 00:00:00"},
                                     {"caja_id": "9" * 32}, {"user_id": 999}])
def test_venta_de_otro_local_no_entra(api, cambios):
    p = ps.create_product("Bebida", 1000, stock=10)
    r = _post(api, "/api/ventas/sin-conexion", {"venta": venta([linea(p)], **cambios)})
    assert r.status_code == 409 and r.get_json()["error"]
    assert _q("SELECT COUNT(*) FROM sales") == [(0,)]


def test_venta_que_no_cuadra_no_entra(api):
    p = ps.create_product("Bebida", 1000, stock=10)
    for malo in ({"venta": venta([linea(p)], total=10)}, {"venta": None}, {}):
        assert _post(api, "/api/ventas/sin-conexion", malo).status_code == 400
    assert _q("SELECT COUNT(*) FROM sales") == [(0,)]


def test_exige_sesion(api):
    p = ps.create_product("Bebida", 1000, stock=10)
    r = _post(api, "/api/ventas/sin-conexion", {"venta": venta([linea(p)])}, **{"X-Session-Token": "malo"})
    assert r.status_code == 401 and _q("SELECT COUNT(*) FROM sales") == [(0,)]


# ---------- riesgo 2: el ticket que quedo abierto ----------
def test_riesgo2_el_ticket_se_cierra_al_sincronizar(api):
    p = ps.create_product("Bebida", 1000, stock=10)
    tid = ts.create_ticket("Ticket 1")
    ts.add_item(tid, p, 1, 1000)
    # Sin conexion subio a 3 unidades y cobro.
    r = _post(api, "/api/ventas/sin-conexion", {"venta": venta([linea(p, 3)], ticket=_ticket(tid))})
    assert r.get_json()["avisos"] == [] and ts.get_ticket(tid) is None
    assert _post(api, f"/api/tickets/{tid}/charge", {"pay_method": "efectivo"}).status_code == 404


def test_lo_que_otra_caja_agrego_despues_queda_por_cobrar(api):
    p, q = ps.create_product("Bebida", 1000, stock=10), ps.create_product("Papas", 700, stock=10)
    tid = ts.ticket_for_table("Mostrador")
    ts.add_item(tid, p, 1, 1000)
    t = _ticket(tid)
    ts.add_item(tid, q, 1, 700)
    ts.add_item(tid, p, 2, 1000)  # se suma a la linea que ya estaba
    r = _post(api, "/api/ventas/sin-conexion", {"venta": venta([linea(p)], ticket=t)}).get_json()
    assert [(i["product_name"], i["qty"]) for i in ts.list_items(tid)] == [("Bebida", 2), ("Papas", 1)]
    assert ts.get_ticket(tid)["pending_total"] == 2700 and "Mostrador" in r["avisos"][0]


def test_linea_que_alcanzo_a_llegar_justo_en_el_corte_no_queda_por_cobrar(api):
    p, q = ps.create_product("Bebida", 1000, stock=10), ps.create_product("Papas", 700, stock=10)
    tid = ts.create_ticket("Ticket 1")
    ts.add_item(tid, p, 1, 1000)
    t = _ticket(tid, dudosas=[{"product_id": q, "qty": 1}, {"product_id": p, "qty": 1}])
    ts.add_item(tid, q, 1, 700)  # llegaron, pero la caja no supo
    ts.add_item(tid, p, 1, 1000)
    r = _post(api, "/api/ventas/sin-conexion", {"venta": venta([linea(p, 2), linea(q)], ticket=t)}).get_json()
    assert ts.get_ticket(tid) is None and r["avisos"] == []


def test_otro_ticket_con_el_mismo_numero_no_se_toca(api):
    """La base reutiliza los numeros: el ticket 1 de ahora puede ser de otra persona."""
    p = ps.create_product("Bebida", 1000, stock=10)
    tid = ts.create_ticket("Ticket 1")
    ts.add_item(tid, p, 1, 1000)
    t = dict(_ticket(tid), creado="2026-12-24 08:00:00")  # el que vio la caja se abrio antes que este
    r = _post(api, "/api/ventas/sin-conexion", {"venta": venta([linea(p)], ticket=t)}).get_json()
    assert [i["qty"] for i in ts.list_items(tid)] == [1] and "ya no estaba abierto" in r["avisos"][0]


def test_linea_con_el_mismo_numero_pero_otro_producto_no_se_borra(api):
    p, q = ps.create_product("Bebida", 1000, stock=10), ps.create_product("Vino", 5000, stock=10)
    tid = ts.create_ticket("Ticket 1")
    iid = ts.add_item(tid, p, 1, 1000)
    t = _ticket(tid)
    ts.remove_item(iid)
    assert ts.add_item(tid, q, 1, 5000) == iid  # otra caja la reemplazo
    _post(api, "/api/ventas/sin-conexion", {"venta": venta([linea(p)], ticket=t)})
    assert [i["product_name"] for i in ts.list_items(tid)] == ["Vino"]


def test_ticket_que_ya_no_estaba_se_registra_y_se_avisa(api):
    """Pudo cobrarlo otra caja durante el corte: no se rechaza ni se calla."""
    p = ps.create_product("Bebida", 1000, stock=10)
    tid = ts.create_ticket("Ticket 1")
    ts.add_item(tid, p, 1, 1000)
    v = venta([linea(p)], ticket=_ticket(tid))
    _post(api, f"/api/tickets/{tid}/charge", {"pay_method": "efectivo"})
    r = _post(api, "/api/ventas/sin-conexion", {"venta": v}).get_json()
    assert not r["ya_estaba"] and "ya no estaba abierto" in r["avisos"][0]


def test_cliente_mesa_y_ganancia_de_producto_comun_salen_del_ticket(api):
    from core import fiado_service as fs
    cli = fs.create_cliente("Ana")
    tid = ts.ticket_for_table("Mostrador")
    ts.set_ticket_cliente(tid, cli)
    iid = ts.add_common_item(tid, "Hielo", 1, 1500, 400)
    it = ts.get_item(iid)
    ln = linea(it["product_id"], name=it["product_name"], unit_price=1500, item_id=iid)
    r = _post(api, "/api/ventas/sin-conexion", {"venta": venta([ln], ticket=_ticket(tid))}).get_json()
    assert _q("SELECT table_name, cliente_fiado_id FROM sales WHERE id=?", r["sale_id"]) == [("Mostrador", cli)]
    assert _q("SELECT display_name, gain_per_unit FROM sale_items WHERE sale_id=?", r["sale_id"]) == [
        ("Hielo (Producto común)", 400)]
    assert r["avisos"] == []


# ---------- migracion ----------
def test_migracion_desde_la_0_2_11_es_idempotente(api):
    p = ps.create_product("Bebida", 1000, stock=10)
    tid = ts.create_ticket("T")
    ts.add_item(tid, p, 1, 1000)
    ss.cobrar_ticket(tid)
    with db_manager.get_conn() as con:
        con.execute("DROP INDEX idx_sales_op_id")
        con.execute("ALTER TABLE sales DROP COLUMN op_id")
        con.execute("PRAGMA user_version = 15")
        con.commit()
    antes = _q("SELECT id, total, created_at FROM sales")
    db_manager.bootstrap()
    db_manager.bootstrap()
    assert _q("PRAGMA user_version") == [(17,)] and db_manager.SCHEMA_VERSION == 17
    assert _q("SELECT id, total, created_at FROM sales") == antes and _q("SELECT op_id FROM sales") == [(None,)]
    with db_manager.get_conn() as con:
        con.execute("UPDATE sales SET op_id='a'")
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("INSERT INTO sales (subtotal, total, pay_method, op_id) VALUES (1, 1, 'efectivo', 'a')")
