"""0.2.9, plata: propina (dividir, devolver, modo local), comprobante, cierre y reportes que cuadran.

Los montos son los de la auditoria QA de la 0.2.7. Regla general: la propina nunca es venta ni
ganancia, y pantalla, comprobante, cierre y reportes cuentan los mismos pesos."""

import csv
import json
import sqlite3
from datetime import date

import pytest

from core import caja_service as cj
from core import config as core_config
from core import db_manager, dte_service, turno_service
from core import fiado_service as fs
from core import product_service as ps
from core import report_service as rs
from core import sales_service as ss
from core import ticket_service as ts
from flet_app import boletas as bol

HOY = date.today().isoformat()


@pytest.fixture
def local(temp_db, tmp_path, monkeypatch):
    """Restoran con propina encendida, fiados e inventario."""
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    cfg = core_config.aplicar_modo(dict(core_config.DEFAULT_CONFIG), "restoran")
    core_config.save_config(dict(cfg, propina_enabled=True))
    return tmp_path


def _ticket(precio, qty=1, costo=0, **kw):
    pid = ps.create_product(f"P{_n('SELECT COUNT(*) FROM products')}", precio,
                            purchase_price=costo, stock=100, **kw)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, qty, precio)
    return tid


def _vender(precio, medio="efectivo", qty=1, costo=0, **kw):
    return ss.cobrar_ticket(_ticket(precio, qty, costo), pay_method=medio, **kw)[0]


def _q(sql, *a):
    with db_manager.get_conn() as con:
        return con.execute(sql, a).fetchall()


def _n(sql, *a):
    return _q(sql, *a)[0][0]


def _turno():
    return turno_service.get_open_turn(1)["id"]


def _linea(sale_id):
    return ss.detalle_devolucion(sale_id)["lineas"][0]["id"]


def _devolver(sale_id, qty=1, medio="efectivo"):
    return ss.devolver_venta(sale_id, [{"sale_item_id": _linea(sale_id), "qty": qty}], medio)


def _cuadra(d1=HOY, d2=HOY):
    """Listado - devoluciones = vendido + propinas + envases, y los medios suman lo mismo."""
    s = rs.summary(d1, d2)
    listado = sum(v["total"] for v in rs.list_sales(d1, d2) if v["status"] != "anulada")
    devuelto = sum(d["monto_total"] for d in rs.list_devoluciones(d1, d2))
    assert s["listado"] == listado and s["devoluciones"] == devuelto
    assert listado - devuelto == s["total"] + s["propinas"] + s["envases"]
    assert s["efectivo"] + s["tarjeta"] + s["transferencia"] + s["fiado"] == listado - devuelto
    assert sum(s["propinas_medios"].values()) == s["propinas"]
    return s


# ---------- 1. propina al dividir por monto ----------
def test_dividir_por_monto_guarda_la_propina_de_cada_parte_con_su_medio(local):
    # $18.000 + $1.800 de propina: uno paga $11.000 en efectivo y otro $8.800 con debito.
    tid = _ticket(18000)
    sale_id, _ = ss.cobrar_por_monto(tid, [{"medio": "efectivo", "monto": 11000}, {"medio": "debito", "monto": 8800}],
                                     propina=1800)
    assert _q("SELECT medio, monto, propina FROM venta_pagos WHERE sale_id=? ORDER BY orden", sale_id) == \
        [("efectivo", 11000, 1000), ("debito", 8800, 800)]
    s = _cuadra()
    assert (s["total"], s["propinas"], s["propinas_medios"]) == (18000, 1800, {"efectivo": 1000, "tarjeta": 800})
    cierre = turno_service.close_turn(_turno(), 11000, 1)
    assert (cierre["diferencia"], cierre["tarjeta"]) == (0, 8800)
    assert (cierre["propinas"], cierre["propinas_medios"]) == (1800, {"efectivo": 1000, "tarjeta": 800})


@pytest.mark.parametrize("propina,montos", [(1000, (3334, 3333, 4333)), (1, (3667, 3667, 2667)), (7, (1, 1, 10005))])
def test_la_propina_repartida_siempre_suma_la_de_la_venta(local, propina, montos):
    tid = _ticket(sum(montos) - propina)
    sale_id, _ = ss.cobrar_por_monto(tid, [{"medio": "debito", "monto": m} for m in montos], propina=propina)
    partes = [r[0] for r in _q("SELECT propina FROM venta_pagos WHERE sale_id=?", sale_id)]
    assert sum(partes) == propina and min(partes) >= 0
    _cuadra()


def test_propina_de_un_pago_mixto_se_informa_en_los_dos_medios(local):
    _vender(10000, "mixto", monto_efectivo=5500, propina=1000)
    assert _cuadra()["propinas_medios"] == {"efectivo": 500, "tarjeta": 500}


# ---------- 3. propina en devoluciones ----------
def test_devolver_la_venta_completa_devuelve_su_propina(local):
    sale_id = _vender(10000, propina=1000)
    dev = _devolver(sale_id)
    assert (dev["monto_total"], dev["reembolso"], dev["propina"]) == (11000, 11000, 1000)
    s = _cuadra()
    assert (s["total"], s["profit"], s["propinas"], s["efectivo"]) == (0, 0, 0, 0)
    cierre = turno_service.close_turn(_turno(), 0, 1)
    assert (cierre["efectivo_esperado"], cierre["propinas"]) == (0, 0)


def test_devolucion_parcial_devuelve_la_propina_en_proporcion_y_cierra_exacta(local):
    # 3 x $3.333 con $1.000 de propina: 333 + 334 + 333, nunca mas que $1.000.
    sale_id = _vender(3333, "debito", qty=3, propina=1000)
    propinas = [_devolver(sale_id, medio="tarjeta")["propina"] for _ in range(3)]
    assert propinas == [333, 334, 333]
    assert _n("SELECT SUM(monto_total) FROM devoluciones") == 10999 == _n("SELECT total FROM sales")
    assert _cuadra()["propinas"] == 0


def test_devolucion_parcial_descuenta_solo_su_parte_del_cierre_y_de_reportes(local):
    sale_id = _vender(5000, "debito", qty=2, propina=1000)
    _devolver(sale_id, medio="tarjeta")
    s = _cuadra()
    assert (s["total"], s["propinas"], s["tarjeta"]) == (5000, 500, 5500)
    cierre = turno_service.close_turn(_turno(), 0, 1)
    assert (cierre["tarjeta"], cierre["propinas"]) == (5500, 500)


def test_devolucion_de_efectivo_redondeado_con_propina_entrega_lo_pagado(local):
    # $10.003 + $1.000 = $11.003, redondeado a $11.000.
    sale_id = _vender(10003, propina=1000)
    assert _n("SELECT total FROM sales") == 11000
    dev = _devolver(sale_id)
    assert (dev["monto_total"], dev["propina"]) == (11000, 1000)
    assert _cuadra()["total"] == 0


@pytest.mark.parametrize("medio,sugerido", [("efectivo", "efectivo"), ("debito", "tarjeta"), ("credito", "tarjeta"),
                                            ("transferencia", "efectivo")])
def test_la_devolucion_sugiere_el_medio_con_que_se_pago(local, medio, sugerido):
    det = ss.detalle_devolucion(_vender(10000, medio, propina=1000))
    assert (det["medio_sugerido"], det["venta"]["propina"]) == (sugerido, 1000)


def test_devolucion_vieja_sin_propina_la_completa_la_ultima(local):
    """Una parcial hecha antes de la 0.2.9 no devolvio propina: al devolver el resto sale toda."""
    sale_id = _vender(5000, "debito", qty=2, propina=1000)
    _devolver(sale_id, medio="tarjeta")
    with db_manager.get_conn() as con:
        con.execute("UPDATE devoluciones SET propina=0, monto_total=5000")
        con.commit()
    assert _devolver(sale_id, medio="tarjeta")["propina"] == 1000


def test_anular_desde_otro_turno_descuenta_la_propina_en_ese_turno(local):
    sale_id, _ = ss.cobrar_por_monto(_ticket(18000), [{"medio": "efectivo", "monto": 11000},
                                                       {"medio": "debito", "monto": 8800}], propina=1800)
    assert turno_service.close_turn(_turno(), 11000, 1)["propinas"] == 1800
    nuevo = turno_service.open_turn(1, "Caja 1", 20000)
    ss.annul_sale(sale_id)
    cierre = turno_service.close_turn(nuevo, 9000, 1)
    assert (cierre["diferencia"], cierre["tarjeta"], cierre["propinas"]) == (0, -8800, -1800)
    assert cierre["propinas_medios"] == {"efectivo": -1000, "tarjeta": -800}
    assert _cuadra()["propinas"] == 0


def test_anular_en_el_mismo_turno_saca_la_propina(local):
    ss.annul_sale(_vender(10000, propina=1000))
    assert _cuadra()["propinas"] == 0
    assert turno_service.close_turn(_turno(), 0, 1)["propinas"] == 0


# ---------- la boleta electronica no lleva la propina ----------
def test_boleta_y_nota_de_credito_no_incluyen_la_propina(local):
    sale_id = _vender(5000, "debito", qty=2, propina=1000)
    assert dte_service.registrar_documento(sale_id)["total"] == 10000
    with db_manager.get_conn() as con:
        con.execute("UPDATE dte_documentos SET estado='emitida', folio=1")
        con.commit()
    _devolver(sale_id, medio="tarjeta")
    (nota,) = dte_service.encolar_notas_devolucion(sale_id)
    assert nota["total"] == 5000


# ---------- 4. modo local ----------
def test_en_modo_local_la_propina_no_rige_y_el_interruptor_no_se_borra(local):
    core_config.save_config(core_config.aplicar_modo(core_config.load_config(), "local"))
    assert core_config.propina_enabled() is False
    assert core_config.load_config()["propina_enabled"] is True
    with pytest.raises(ValueError, match="desactivada"):
        _vender(10000, propina=1000)
    core_config.save_config(core_config.aplicar_modo(core_config.load_config(), "restoran"))
    assert core_config.propina_enabled() is True


# ---------- 5. comprobante ----------
def _montos(texto):
    """{etiqueta: pesos} de las lineas del comprobante."""
    out = {}
    for ln in texto.splitlines():
        izq, _, der = ln.strip().rpartition(" ")
        if der.lstrip("+-").startswith("$"):
            out[izq.strip()] = int(der.replace("$", "").replace(".", ""))
    return out


def test_comprobante_muestra_la_propina_entre_el_detalle_y_el_total(local):
    texto = bol.receipt_text(bol.build_receipt(_vender(10000, propina=1000)))
    m = _montos(texto)
    assert (m["Subtotal"], m["Propina"], m["TOTAL"]) == (10000, 1000, 11000)
    assert texto.index("Subtotal") < texto.index("Propina") < texto.index("TOTAL")


@pytest.mark.parametrize("medio", ["efectivo", "debito"])
def test_comprobante_con_descuento_propina_y_redondeo_suma_el_total(local, medio):
    sale_id = _vender(20003, medio, propina=1803, descuento_tipo="porcentaje", descuento_valor=10)
    m = _montos(bol.receipt_text(bol.build_receipt(sale_id)))
    assert m["Subtotal"] + m["Descuento"] + m["Propina"] + m.get("Redondeo", 0) == m["TOTAL"]


def test_comprobante_sin_propina_no_saca_la_linea(local):
    assert "Propina" not in bol.receipt_text(bol.build_receipt(_vender(10000)))


# ---------- 6. cierre completo ----------
def test_cierre_informa_transferencia_y_abonos_por_medio(local):
    cid = fs.create_cliente("Juana")
    _vender(5000)
    _vender(7000, "debito")
    _vender(10000, "transferencia")
    _vender(6000, "fiado", cliente_fiado_id=cid)
    fs.registrar_abono(cid, 2000, "tarjeta")
    fs.registrar_abono(cid, 1000, "efectivo")
    turno = _turno()
    c = turno_service.close_turn(turno, 6000, 1)
    # El efectivo esperado sigue igual: venta $5.000 + abono en efectivo $1.000.
    assert (c["efectivo_esperado"], c["diferencia"], c["tarjeta"]) == (6000, 0, 7000)
    assert (c["transferencia"], c["fiado"], c["abonos_tarjeta"], c["abonos_transferencia"]) == (10000, 6000, 2000, 0)
    d = turno_service.detalle_turno(turno)
    assert (d["transferencia"], d["fiado"], d["abonos_tarjeta"], d["medios_calculados"]) == (10000, 6000, 2000, False)


def test_cierre_dividido_por_monto_con_transferencia(local):
    ss.cobrar_por_monto(_ticket(10000), [{"medio": "transferencia", "monto": 4000}, {"medio": "credito", "monto": 6000}])
    c = turno_service.close_turn(_turno(), 0, 1)
    assert (c["efectivo_esperado"], c["tarjeta"], c["transferencia"]) == (0, 6000, 4000)


def test_reembolso_por_transferencia_de_otro_turno_resta_en_el_cierre(local):
    sale_id = _vender(10000, "transferencia")
    turno_service.close_turn(_turno(), 0, 1)
    nuevo = turno_service.open_turn(1, "Caja 1", 0)
    ss.annul_sale(sale_id)
    c = turno_service.close_turn(nuevo, 0, 1)
    assert (c["efectivo_esperado"], c["transferencia"]) == (0, -10000)


def test_el_historial_no_cambia_si_despues_se_anula_y_los_turnos_viejos_se_calculan(local):
    sale_id = _vender(10000, "transferencia")
    turno = _turno()
    turno_service.close_turn(turno, 0, 1)
    turno_service.open_turn(1, "Caja 1", 0)
    ss.annul_sale(sale_id)
    assert turno_service.detalle_turno(turno)["transferencia"] == 10000
    with db_manager.get_conn() as con:  # turno cerrado antes de la 0.2.9
        con.execute("UPDATE turnos SET medios_cierre=NULL WHERE id=?", (turno,))
        con.commit()
    d = turno_service.detalle_turno(turno)
    assert (d["transferencia"], d["medios_calculados"]) == (0, True)


# ---------- 7. reportes que cuadran ----------
def _doce_ventas():
    """12 ventas con $398 de propina y dos lineas de granel por monto que suman $2 mas que gramos x precio."""
    cid = fs.create_cliente("Pedro")
    _vender(2990, propina=299, medio="debito")
    _vender(990, propina=99, medio="transferencia")
    for monto, gramos in ((1000, 100), (1000, 100)):  # 100 g a $9.990/kg = $999
        pid = ps.create_product(f"Queso{_n('SELECT COUNT(*) FROM products')}", 9990, stock=5000, sale_mode="peso")
        tid = ts.create_ticket()
        ts.add_item(tid, pid, gramos, 9990, monto_fijo=monto)
        ss.cobrar_ticket(tid, "debito")
    for medio in ("efectivo", "debito", "credito", "transferencia", "efectivo", "debito"):
        _vender(3000, medio)
    _vender(5000, "fiado", cliente_fiado_id=cid)
    _vender(5629, "debito")
    return cid


def test_listado_y_resumen_cuadran_al_peso(local):
    _doce_ventas()
    s = _cuadra()
    assert s["tickets"] == 12 and s["listado"] == 35007
    assert (s["total"], s["propinas"]) == (34609, 398)  # antes el resumen decia $34.607
    assert (s["transferencia"], s["fiado"]) == (990 + 99 + 3000, 5000)


def test_la_ganancia_del_granel_por_monto_sigue_a_lo_cobrado(local):
    pid = ps.create_product("Queso", 9990, purchase_price=5000, stock=5000, sale_mode="peso")
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 100, 9990, monto_fijo=1000)
    sale_id, _ = ss.cobrar_ticket(tid, "debito")
    s = _cuadra()
    assert (s["total"], s["profit"]) == (1000, 500)
    _devolver(sale_id, qty=100, medio="tarjeta")
    s = _cuadra()
    assert (s["total"], s["profit"]) == (0, 0)


def test_cuadra_con_devoluciones_y_anulaciones(local):
    _doce_ventas()
    con_propina = _q("SELECT id FROM sales WHERE propina > 0 ORDER BY id")
    ss.annul_sale(con_propina[1][0])
    _devolver(con_propina[0][0], medio="tarjeta")
    fiada = _n("SELECT id FROM sales WHERE pay_method='fiado'")
    _devolver(fiada)
    s = _cuadra()
    assert (s["propinas"], s["fiado"], s["tickets"]) == (0, 0, 11)


def test_cuadra_con_envases(local):
    from core import envase_service as es
    cfg = core_config.load_config()
    core_config.save_config(dict(cfg, envases_enabled=True))
    tipo = es.crear_tipo("Botella", 200)["id"]
    tid = _ticket(1000, qty=2)
    with db_manager.get_conn() as con:
        con.execute("UPDATE products SET envase_tipo_id=?, envase_cantidad=1 WHERE id="
                    "(SELECT product_id FROM open_ticket_items WHERE ticket_id=?)", (tipo, tid))
        con.commit()
    ss.cobrar_ticket(tid, "debito", propina=100)
    s = _cuadra()
    assert (s["total"], s["propinas"], s["envases"], s["listado"]) == (2000, 100, 400, 2500)


def test_los_totales_por_dia_hora_y_mes_no_cuentan_la_propina(local):
    sale_id = _vender(5000, "debito", qty=2, propina=1000)
    assert rs.daily_totals(HOY, HOY)[0]["total"] == 10000
    _devolver(sale_id, medio="tarjeta")
    assert rs.daily_totals(HOY, HOY)[0]["total"] == 5000
    assert sum(h["total"] for h in rs.hourly_totals(HOY)) == 5000
    assert rs.monthly_totals(HOY, HOY)[0]["total"] == 5000


def test_el_csv_trae_la_propina_en_su_columna_y_suma_lo_mismo(local):
    from flet_app.backend import LocalBackend
    from flet_app.reportes_view import ReportesView
    from flet_app.theme import get_theme
    from tests.test_modo_cliente import FakePage
    _doce_ventas()
    _devolver(_n("SELECT id FROM sales WHERE propina=299"), medio="tarjeta")
    ruta = local / "v.csv"
    ReportesView(FakePage(), get_theme("lila"), LocalBackend())._save_csv_to(str(ruta), HOY, HOY)
    cab, *filas = list(csv.reader(ruta.open(encoding="utf-8-sig")))
    assert cab == ["Fecha/hora", "Tipo", "N° venta", "Total", "Descuento", "Propina"]
    s = _cuadra()
    assert sum(int(f[5]) for f in filas) == s["propinas"] == 99
    assert sum(int(f[3]) for f in filas) - s["propinas"] == s["total"]


# ---------- esquema ----------
def test_esquema_15_migra_una_base_14_sin_perder_datos_y_dos_veces(local):
    sale_id = _vender(5000, "debito", qty=2, propina=1000)
    _devolver(sale_id, medio="tarjeta")
    ventas = _q("SELECT id, total, propina FROM sales")
    con = sqlite3.connect(db_manager.DB_PATH)
    for tabla in ("devoluciones", "venta_pagos", "movimientos_caja"):
        con.execute(f"ALTER TABLE {tabla} DROP COLUMN propina")
    con.execute("ALTER TABLE turnos DROP COLUMN medios_cierre")
    con.execute("PRAGMA user_version = 14")
    con.commit()
    con.close()
    for _ in range(2):
        db_manager.bootstrap()
        assert _n("PRAGMA user_version") == db_manager.SCHEMA_VERSION == 17
        assert _q("SELECT id, total, propina FROM sales") == ventas
        assert _q("SELECT propina FROM devoluciones") == [(0,)]
        assert _n("SELECT COUNT(medios_cierre) FROM turnos") == 0
    assert _n("PRAGMA integrity_check") == "ok"


def test_movimientos_y_json_del_cierre_salen_limpios(local):
    """El cierre viaja por la API: todo debe poder ir en JSON, y el movimiento no muestra campos internos."""
    _vender(10000, propina=1000)
    json.dumps(turno_service.close_turn(_turno(), 11000, 1))
    assert cj.list_turno(1) == []
