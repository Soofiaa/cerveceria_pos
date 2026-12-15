"""Fase AM: dividir la cuenta (por consumo y por monto)."""

import asyncio
import threading
from datetime import date

import pytest

from core import config as core_config
from core import db_manager, licencia, session, turno_service
from core import fiado_service as fs
from core import product_service as ps
from core import report_service as rs
from core import sales_service as ss
from core import ticket_service as ts
from core import user_service as us
from flet_app import boletas as bol
from flet_app import main as pos_main
from flet_app.api_client import ApiError
from flet_app.backend import LocalBackend

from tests.test_api_client import api  # noqa: F401
from tests.test_modo_cliente import FakePage, _dialogs, _search_input, caja1, cliente  # noqa: F401

HOY = date.today().isoformat()


def _ticket(lineas, mesa=None):
    """lineas: [(precio, qty, modo)]. Devuelve (ticket_id, [item_id])."""
    tid = ts.create_ticket(table_name=mesa) if mesa else ts.create_ticket()
    for i, (precio, qty, modo) in enumerate(lineas):
        pid = ps.create_product(f"P{i}-{precio}-{modo}-{tid}", precio, stock=10000, sale_mode=modo)
        ts.add_item(tid, pid, qty, precio)
    return tid, [i["id"] for i in ts.list_items(tid)]


def _venta(sale_id):
    with db_manager.get_conn() as con:
        return con.execute("SELECT pay_method, subtotal, descuento, redondeo, total FROM sales WHERE id=?",
                           (sale_id,)).fetchone()


def _ventas():
    with db_manager.get_conn() as con:
        return con.execute("SELECT COUNT(*) FROM sales").fetchone()[0]


def _turno():
    return turno_service.get_open_turn(1, "Caja 1")["id"]


def _sin_redondeo(tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, redondeo_efectivo="ninguno"))


# ---------- Por consumo ----------
def test_consumo_con_resto_deja_la_mesa_con_su_total_nuevo(temp_db):
    tid, (a, b) = _ticket([(1000, 3, "unidad"), (2500, 1, "unidad")])
    sale_id, _ = ss.cobrar_ticket(tid, pay_method="debito", expected_total=2000,
                                  seleccion=[{"item_id": a, "qty": 2}])
    assert _venta(sale_id) == ("debito", 2000, 0, 0, 2000)
    assert [(i["id"], i["qty"]) for i in ts.list_items(tid)] == [(a, 1), (b, 1)]
    assert ts.get_ticket(tid)["pending_total"] == 3500


def test_consumo_sin_resto_cierra_el_ticket_y_libera_la_mesa(temp_db):
    tid, (a, b) = _ticket([(1000, 2, "unidad"), (500, 1, "unidad")], mesa="Mesa 3")
    ss.cobrar_ticket(tid, pay_method="debito", seleccion=[{"item_id": a, "qty": 1}])
    ss.cobrar_ticket(tid, pay_method="debito", seleccion=[{"item_id": a, "qty": 1}, {"item_id": b, "qty": 1}])
    assert ts.get_ticket(tid) is None
    assert [t for t in ts.list_open_tickets() if t["table_name"] == "Mesa 3"] == []  # mesa libre


def test_consumo_gramos_parciales(temp_db):
    tid, (q,) = _ticket([(9990, 1000, "peso")])
    sale_id, _ = ss.cobrar_ticket(tid, pay_method="debito", seleccion=[{"item_id": q, "qty": 350}])
    assert _venta(sale_id)[4] == 3497                   # 350 g a $9.990/kg
    assert ts.list_items(tid)[0]["qty"] == 650
    with db_manager.get_conn() as con:
        assert con.execute("SELECT qty, sale_mode FROM sale_items").fetchone() == (350, "peso")


@pytest.mark.parametrize("sel,msg", [
    ([{"item_id": "A", "qty": 4}], "quedan"),            # mas de lo que hay (A se reemplaza abajo)
    ([{"item_id": 999999, "qty": 1}], "ya no está"),
    ([], "al menos"),
    ([{"item_id": "A", "qty": 0}], "mayor que 0"),
    ([{"item_id": "A", "qty": 1}, {"item_id": "A", "qty": 1}], "dos veces"),
    ([{"item_id": "A", "qty": "1"}], "enteros"),
])
def test_consumo_nunca_divide_mas_de_lo_que_hay(temp_db, sel, msg):
    tid, (a,) = _ticket([(1000, 3, "unidad")])
    sel = [dict(ln, item_id=a if ln["item_id"] == "A" else ln["item_id"]) for ln in sel]
    with pytest.raises(ValueError, match=msg):
        ss.cobrar_ticket(tid, pay_method="efectivo", seleccion=sel)
    assert _ventas() == 0 and ts.list_items(tid)[0]["qty"] == 3


def test_dos_cajas_no_cobran_lo_mismo(temp_db):
    tid, (a,) = _ticket([(1000, 2, "unidad")])
    resultados, barrera = [], threading.Barrier(2)

    def cobrar():
        barrera.wait()
        try:
            resultados.append(ss.cobrar_ticket(tid, pay_method="debito", user_id=1,
                                               seleccion=[{"item_id": a, "qty": 2}])[0])
        except ValueError as exc:
            resultados.append(str(exc))

    hilos = [threading.Thread(target=cobrar) for _ in range(2)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert _ventas() == 1 and sum(isinstance(r, int) for r in resultados) == 1
    assert ts.get_ticket(tid) is None


def test_subcuenta_fiada_mixta_con_descuento_y_redondeo(temp_db):
    tid, (a, b, c, d) = _ticket([(1000, 1, "unidad"), (3000, 1, "unidad"), (2000, 1, "unidad"),
                                  (1937, 1, "unidad")])
    cid = fs.create_cliente("Ana")
    s1, _ = ss.cobrar_ticket(tid, pay_method="fiado", cliente_fiado_id=cid, seleccion=[{"item_id": a, "qty": 1}])
    assert _venta(s1)[0] == "fiado" and fs.list_clientes()[0]["saldo"] == 1000
    s2, _ = ss.cobrar_ticket(tid, pay_method="mixto", monto_efectivo=1000, seleccion=[{"item_id": b, "qty": 1}])
    with db_manager.get_conn() as con:
        assert con.execute("SELECT monto_efectivo, monto_tarjeta FROM sales WHERE id=?", (s2,)).fetchone() == \
            (1000, 2000)
    s3, _ = ss.cobrar_ticket(tid, pay_method="debito", descuento_tipo="porcentaje", descuento_valor=10,
                             seleccion=[{"item_id": c, "qty": 1}])
    assert _venta(s3) == ("debito", 2000, 200, 0, 1800)
    s4, _ = ss.cobrar_ticket(tid, pay_method="efectivo", seleccion=[{"item_id": d, "qty": 1}])
    assert _venta(s4) == ("efectivo", 1937, 0, 3, 1940)
    assert ts.get_ticket(tid) is None


def test_cajero_subcuenta_con_descuento_pide_pin(temp_db):
    us.create_user("Jefa", "admin", "2468")
    uid = us.create_user("Caje", "cajero", "1357")
    turno_service.open_turn(uid, "Caja 1", 0)
    tid, (a,) = _ticket([(1000, 2, "unidad")])
    with pytest.raises(session.SinPermisoError):
        ss.cobrar_ticket(tid, pay_method="debito", user_id=uid, descuento_tipo="monto", descuento_valor=100,
                         seleccion=[{"item_id": a, "qty": 1}])
    assert _ventas() == 0 and ts.list_items(tid)[0]["qty"] == 2
    ss.cobrar_ticket(tid, pay_method="debito", user_id=uid, descuento_tipo="monto", descuento_valor=100,
                     pin_admin="2468", seleccion=[{"item_id": a, "qty": 1}])
    assert ts.list_items(tid)[0]["qty"] == 1


def test_expected_total_de_la_subcuenta(temp_db):
    tid, (a,) = _ticket([(1000, 2, "unidad")])
    with pytest.raises(ValueError, match="cambió"):
        ss.cobrar_ticket(tid, pay_method="debito", expected_total=2000, seleccion=[{"item_id": a, "qty": 1}])


# ---------- Por monto ----------
def test_partes_iguales_reparte_el_resto_en_las_primeras():
    assert ss.partes_iguales(1000, 3) == [334, 333, 333]
    assert ss.partes_iguales(1001, 2) == [501, 500]
    assert sum(ss.partes_iguales(9999, 7)) == 9999
    with pytest.raises(ValueError):
        ss.partes_iguales(1000, 1)


@pytest.mark.parametrize("pagos,msg", [
    ([{"medio": "debito", "monto": 1000}, {"medio": "debito", "monto": 1500}], "Faltan \\$500"),
    ([{"medio": "debito", "monto": 2000}, {"medio": "debito", "monto": 1500}], "Sobran \\$500"),
    ([{"medio": "debito", "monto": 3000}], "al menos 2"),
    ([{"medio": "fiado", "monto": 1500}, {"medio": "debito", "monto": 1500}], "efectivo, crédito"),
    ([{"medio": "mixto", "monto": 1500}, {"medio": "debito", "monto": 1500}], "efectivo, crédito"),
    ([{"medio": "debito", "monto": 0}, {"medio": "debito", "monto": 3000}], "mayor que"),
    ([{"medio": "debito", "monto": "1500"}, {"medio": "debito", "monto": 1500}], "mayor que"),
])
def test_por_monto_bloqueado_si_no_cuadra(temp_db, pagos, msg):
    tid, _ = _ticket([(1000, 3, "unidad")])
    with pytest.raises(ValueError, match=msg):
        ss.cobrar_por_monto(tid, pagos)
    assert _ventas() == 0 and ts.get_ticket(tid) is not None


def test_por_monto_suma_exacta_una_venta_con_sus_pagos(temp_db, tmp_path, monkeypatch):
    _sin_redondeo(tmp_path, monkeypatch)
    tid, _ = _ticket([(1000, 3, "unidad")], mesa="Mesa 2")
    sale_id, _ = ss.cobrar_por_monto(tid, [{"medio": "efectivo", "monto": 1001}, {"medio": "credito", "monto": 999},
                                           {"medio": "transferencia", "monto": 1000}], expected_total=3000)
    assert _venta(sale_id) == ("dividido", 3000, 0, 0, 3000)
    assert ss.pagos_de_venta(sale_id) == [{"orden": 1, "medio": "efectivo", "monto": 1001},
                                          {"orden": 2, "medio": "credito", "monto": 999},
                                          {"orden": 3, "medio": "transferencia", "monto": 1000}]
    assert ts.get_ticket(tid) is None
    rec = bol.build_receipt(sale_id)
    assert rec["pay_label"] == "Cuenta dividida" and rec["total"] == 3000 and len(rec["pagos"]) == 3


def test_por_monto_con_descuento_suma_al_neto(temp_db):
    tid, _ = _ticket([(1000, 3, "unidad")])
    with pytest.raises(ValueError, match="Sobran"):
        ss.cobrar_por_monto(tid, [{"medio": "debito", "monto": 1500}] * 2, descuento_tipo="monto",
                            descuento_valor=300)
    sale_id, _ = ss.cobrar_por_monto(tid, [{"medio": "debito", "monto": 1350}] * 2, descuento_tipo="monto",
                                     descuento_valor=300)
    assert _venta(sale_id) == ("dividido", 3000, 300, 0, 2700)


def test_redondeo_solo_si_todos_pagan_en_efectivo(temp_db):
    tid, _ = _ticket([(1937, 1, "unidad")])
    sale_id, _ = ss.cobrar_por_monto(tid, [{"medio": "efectivo", "monto": 969}, {"medio": "efectivo", "monto": 968}])
    assert _venta(sale_id) == ("dividido", 1937, 0, 3, 1940)
    assert [p["monto"] for p in ss.pagos_de_venta(sale_id)] == [969, 971]   # al ultimo en efectivo
    tid, _ = _ticket([(1937, 1, "unidad")])
    sale_id, _ = ss.cobrar_por_monto(tid, [{"medio": "efectivo", "monto": 969}, {"medio": "debito", "monto": 968}])
    assert _venta(sale_id) == ("dividido", 1937, 0, 0, 1937)


def test_por_monto_ticket_cambiado_o_solo_lectura(temp_db):
    tid, _ = _ticket([(1000, 2, "unidad")])
    pagos = [{"medio": "debito", "monto": 1000}] * 2
    with pytest.raises(ValueError, match="cambió"):
        ss.cobrar_por_monto(tid, pagos, expected_total=1500)
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(licencia.SoloLecturaError):
        ss.cobrar_por_monto(tid, pagos)
    with pytest.raises(licencia.SoloLecturaError):
        ss.cobrar_ticket(tid, pay_method="debito", seleccion=[{"item_id": ts.list_items(tid)[0]["id"], "qty": 1}])
    licencia.set_modo("normal")
    assert _ventas() == 0


def test_por_monto_sin_turno_no_cobra(temp_db):
    uid = us.create_user("Caje", "cajero", "1357")
    tid, _ = _ticket([(1000, 2, "unidad")])
    with pytest.raises(ValueError, match="turno"):
        ss.cobrar_por_monto(tid, [{"medio": "debito", "monto": 1000}] * 2, user_id=uid)


# ---------- Contabilidad ----------
def test_cierre_e_historial_sin_doble_conteo(temp_db, tmp_path, monkeypatch):
    _sin_redondeo(tmp_path, monkeypatch)
    turno = _turno()
    tid, _ = _ticket([(1000, 3, "unidad")])
    ss.cobrar_por_monto(tid, [{"medio": "efectivo", "monto": 1200}, {"medio": "debito", "monto": 1000},
                              {"medio": "transferencia", "monto": 800}])
    tid, _ = _ticket([(500, 1, "unidad")])
    ss.cobrar_ticket(tid, pay_method="efectivo")                           # venta antigua: sin venta_pagos
    tid, _ = _ticket([(700, 1, "unidad")])
    ss.cobrar_ticket(tid, pay_method="mixto", monto_efectivo=300)
    assert turno_service.get_expected_cash(turno) == 1200 + 500 + 300
    assert turno_service.get_card_total(turno) == 1000 + 400
    s = rs.summary(HOY, HOY)
    assert (s["total"], s["efectivo"], s["tarjeta"]) == (3000 + 500 + 700, 2000, 1400)
    res = turno_service.close_turn(turno, 2000, 1)
    assert (res["diferencia"], res["tarjeta"]) == (0, 1400)
    assert turno_service.detalle_turno(turno)["tarjeta"] == 1400


def test_anular_venta_dividida_revierte_todos_los_pagos(temp_db):
    turno = _turno()
    tid, _ = _ticket([(1000, 2, "unidad")])
    sale_id, _ = ss.cobrar_por_monto(tid, [{"medio": "efectivo", "monto": 1000}, {"medio": "credito", "monto": 1000}])
    ss.annul_sale(sale_id)
    assert turno_service.get_expected_cash(turno) == 0 and turno_service.get_card_total(turno) == 0
    s = rs.summary(HOY, HOY)
    assert (s["total"], s["efectivo"], s["tarjeta"]) == (0, 0, 0)


def test_devolucion_de_venta_dividida_como_hoy(temp_db):
    turno = _turno()
    tid, _ = _ticket([(1000, 2, "unidad")])
    sale_id, _ = ss.cobrar_por_monto(tid, [{"medio": "efectivo", "monto": 1000}, {"medio": "credito", "monto": 1000}])
    with db_manager.get_conn() as con:
        it = con.execute("SELECT id FROM sale_items WHERE sale_id=?", (sale_id,)).fetchone()[0]
    dev = ss.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo")
    assert (dev["monto_total"], dev["monto_deuda"], dev["reembolso"]) == (1000, 0, 1000)
    assert turno_service.get_expected_cash(turno) == 0 and turno_service.get_card_total(turno) == 1000


def test_migracion_idempotente(temp_db):
    db_manager.migrate_dividir_am()
    db_manager.migrate_dividir_am()
    with db_manager.get_conn() as con:
        assert con.execute("SELECT COUNT(*) FROM venta_pagos").fetchone()[0] == 0


# ---------- API y paridad ----------
def test_api_paridad_con_local(api):  # noqa: F811
    pagos = [{"medio": "efectivo", "monto": 1500}, {"medio": "debito", "monto": 1500}]
    tid, _ = _ticket([(1000, 3, "unidad")])
    remoto, _ = api.cobrar_por_monto(tid, pagos, expected_total=3000)
    tid, _ = _ticket([(1000, 3, "unidad")])
    local, _ = LocalBackend().cobrar_por_monto(tid, pagos, expected_total=3000)
    assert _venta(remoto) == _venta(local) and ss.pagos_de_venta(remoto) == ss.pagos_de_venta(local)
    assert [p["medio"] for p in api.receipt(remoto)["pagos"]] == ["efectivo", "debito"]

    tid, (a,) = _ticket([(1000, 3, "unidad")])
    remoto, _ = api.cobrar(tid, "debito", expected_total=1000, seleccion=[{"item_id": a, "qty": 1}])
    assert _venta(remoto)[4] == 1000 and ts.list_items(tid)[0]["qty"] == 2
    local, _ = LocalBackend().cobrar(tid, "debito", expected_total=1000, seleccion=[{"item_id": a, "qty": 1}])
    assert _venta(local) == _venta(remoto)


def test_api_valida_igual_que_el_servidor(api):  # noqa: F811
    tid, (a,) = _ticket([(1000, 2, "unidad")])
    for kw, status in (({"pagos": [{"medio": "debito", "monto": 500}] * 2}, 409),
                       ({"pagos": "x"}, 400),
                       ({"pagos": [{"medio": "fiado", "monto": 1000}] * 2}, 409)):
        with pytest.raises(ApiError) as exc:
            api._request("POST", f"/api/tickets/{tid}/charge_por_monto", json=kw)
        assert exc.value.status == status, kw
    with pytest.raises(ApiError) as exc:
        api.cobrar(tid, "debito", seleccion=[{"item_id": a, "qty": 3}])
    assert exc.value.status == 409 and "quedan" in str(exc.value)
    with pytest.raises(ApiError) as exc:
        api.cobrar(tid, "debito", seleccion="todo")
    assert exc.value.status == 400
    with pytest.raises(ApiError) as exc:
        api.cobrar_por_monto(999999, [{"medio": "debito", "monto": 1000}] * 2)
    assert exc.value.status == 404
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(ApiError) as exc:
        api.cobrar_por_monto(tid, [{"medio": "debito", "monto": 1000}] * 2)
    assert exc.value.status == 403
    licencia.set_modo("normal")
    assert _ventas() == 0


# ---------- Pantalla ----------
def test_consumo_preview_y_monto_preview():
    items = [{"id": 1, "product_name": "Rubia", "qty": 3, "unit_price": 1000, "sale_mode": "unidad"},
             {"id": 2, "product_name": "Queso", "qty": 1000, "unit_price": 9990, "sale_mode": "peso"}]
    assert pos_main.consumo_preview(items, ["2", "0,350"])[:2] == (
        [{"item_id": 1, "qty": 2}, {"item_id": 2, "qty": 350}], 2000 + 3497)
    assert pos_main.consumo_preview(items, ["4", ""])[0] is None
    assert "quedan" in pos_main.consumo_preview(items, ["4", ""])[2]
    assert pos_main.consumo_preview(items, ["", ""])[0] is None
    assert pos_main.monto_preview(3000, [("debito", "1.000"), ("debito", "1.500")], False)[1] == "Faltan $500."
    assert pos_main.monto_preview(3000, [("debito", "2.000"), ("debito", "1.500")], False)[1] == "Sobran $500."
    pagos, msg, red = pos_main.monto_preview(1937, [("efectivo", "969"), ("efectivo", "968")], True)
    assert pagos and red == 3 and "$971" in msg
    assert pos_main.monto_preview(1937, [("efectivo", "969"), ("credito", "968")], True)[2] == 0


def _walk(c):
    yield c
    for attr in ("controls", "content", "actions", "tabs"):
        v = getattr(c, attr, None)
        if isinstance(v, list):
            for x in v:
                if x is not None:
                    yield from _walk(x)
        elif v is not None and hasattr(v, "__dict__") and not isinstance(v, str):
            yield from _walk(v)


def _find(root, pred):
    return [c for c in _walk(root) if pred(c)]


def _boton(root, texto):
    return _find(root, lambda c: getattr(c, "content", None) == texto or getattr(c, "text", None) == texto)[0]


def _abrir_dividir(page):
    for root in page.controls:
        hits = _find(root, lambda c: getattr(c, "content", None) == "Dividir cuenta")
        if hits:
            hits[0].on_click(None)
            return _dialogs(page)[-1]
    raise AssertionError("sin boton Dividir cuenta")


def _con_ticket(page, codigo="7801"):
    pos_main.main(page)
    search = _search_input(page)
    search.value = codigo
    asyncio.run(search.on_submit(None))


def test_ui_por_monto_bloquea_hasta_cuadrar_y_cobra_en_caja_cliente(cliente):  # noqa: F811
    ps.create_product("Rubia", 3000, barcode="7801", stock=10)
    page = FakePage()
    _con_ticket(page)
    dlg = _abrir_dividir(page)
    assert dlg.actions[0].content == "Cancelar" and dlg.actions[0].height >= 48
    campos = _find(dlg.content, lambda c: getattr(c, "label", None) == "Monto")
    cobrar = _boton(dlg.content, "Cobrar")
    assert len(campos) == 2 and cobrar.disabled is True
    campos[0].value = "1.000"
    campos[0].on_change(None)
    estado = _find(dlg.content, lambda c: str(getattr(c, "value", "")).startswith("Faltan"))
    assert estado and estado[0].value == "Faltan $2.000." and cobrar.disabled is True
    _boton(dlg.content, "Partes iguales").on_click(None)
    assert [c.value for c in campos] == ["$1.500", "$1.500"] and cobrar.disabled is False
    medios = _find(dlg.content, lambda c: getattr(c, "label", None) == "Medio")
    medios[1].value = "debito"
    medios[1].on_select(None)
    asyncio.run(cobrar.on_click(None))
    with db_manager.get_conn() as con:
        assert con.execute("SELECT pay_method, total FROM sales").fetchone() == ("dividido", 3000)
        assert con.execute("SELECT medio, monto FROM venta_pagos ORDER BY orden").fetchall() == \
            [("efectivo", 1500), ("debito", 1500)]


def test_ui_cancelar_no_cambia_nada(temp_db):
    ps.create_product("Rubia", 1000, barcode="7801", stock=10)
    page = FakePage()
    _con_ticket(page)
    dlg = _abrir_dividir(page)
    campo = _find(dlg.content, lambda c: getattr(c, "label", None) == "Cantidad")[0]
    campo.value = "1"
    campo.on_change(None)
    dlg.actions[0].on_click(None)
    assert _ventas() == 0 and ts.list_open_tickets()[0]["pending_total"] in (1000, None)


def test_ui_por_consumo_abre_el_cobro_de_la_subcuenta(temp_db):
    ps.create_product("Rubia", 1000, barcode="7801", stock=10)
    page = FakePage()
    _con_ticket(page)
    _con_ticket_mas = _search_input(page)
    _con_ticket_mas.value = "7801"
    asyncio.run(_con_ticket_mas.on_submit(None))          # 2 Rubias
    dlg = _abrir_dividir(page)
    campo = _find(dlg.content, lambda c: getattr(c, "label", None) == "Cantidad")[0]
    btn = _boton(dlg.content, "Cobrar subcuenta")
    campo.value = "3"
    campo.on_change(None)
    assert btn.disabled is True                            # no mas de lo que hay
    campo.value = "1"
    campo.on_change(None)
    assert btn.disabled is False
    btn.on_click(None)
    cobro = _dialogs(page)[-1]
    assert cobro.title.value == "Cobrar subcuenta"
    metodo = next(c for c in cobro.content.controls if c.__class__.__name__ == "RadioGroup")
    metodo.value = "debito"
    asyncio.run(metodo.on_change(None))
    asyncio.run(cobro.actions[0].on_click(None))
    with db_manager.get_conn() as con:
        assert con.execute("SELECT pay_method, total FROM sales").fetchone() == ("debito", 1000)
    (t,) = ts.list_open_tickets()
    assert ts.list_items(t["id"])[0]["qty"] == 1
