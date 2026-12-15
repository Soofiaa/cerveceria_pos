"""Fase AF: devoluciones parciales de una venta."""

import csv

import flet as ft
import pytest

from core import config as core_config
from core import db_manager, licencia, report_service, sales_service, session, turno_service
from core import fiado_service as fs
from core import product_service as ps
from core import ticket_service as ts
from core import user_service as us
from core.venta_peso import line_profit
from flet_app.api_client import ApiClient, ApiError
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend
from flet_app.reportes_view import ReportesView
from flet_app.theme import get_theme
from core import dte_service as dte
from tests.test_boleta_openfactura_aa import _posts, http  # noqa: F401  (fixture con OpenFactura falso)
from tests.test_flet_reportes_config import FakePage
from tests.test_usuarios_w import _FlaskSession

TOKEN = "tok-af"
HOY = __import__("datetime").date.today().isoformat()
AYER = (__import__("datetime").date.today() - __import__("datetime").timedelta(days=1)).isoformat()


def _fechar(tabla, col, row_id, valor):
    with db_manager.get_conn() as con:
        con.execute(f"UPDATE {tabla} SET {col}=? WHERE id=?", (valor, row_id))
        con.commit()


def _venta(lineas, metodo="efectivo", **kw):
    """lineas: [(precio, costo, qty, modo)]. Devuelve (sale_id, [sale_item_id], [product_id])."""
    tid = ts.create_ticket()
    pids = []
    for i, (precio, costo, qty, modo) in enumerate(lineas):
        pid = ps.create_product(f"P{i}-{precio}-{modo}", precio, purchase_price=costo, stock=10000, sale_mode=modo)
        ts.add_item(tid, pid, qty, precio)
        pids.append(pid)
    sale_id, _ = sales_service.cobrar_ticket(tid, pay_method=metodo, **kw)
    with db_manager.get_conn() as con:
        items = [r[0] for r in con.execute("SELECT id FROM sale_items WHERE sale_id=? ORDER BY id", (sale_id,))]
    return sale_id, items, pids


def _turno():
    return turno_service.get_open_turn(1, "Caja 1")["id"]


# ---------- calculo ----------
def test_devolucion_parcial_por_unidad_reparte_monto_y_ganancia(temp_db):
    sale_id, (it,), (pid,) = _venta([(1000, 600, 3, "unidad")])
    dev = sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo")
    assert (dev["monto_total"], dev["monto_deuda"], dev["reembolso"]) == (1000, 0, 1000)
    assert ps.get_product(pid)["stock"] == 10000 - 3 + 1
    with db_manager.get_conn() as con:
        assert con.execute("SELECT ganancia FROM devolucion_items").fetchone()[0] == 400
    det = sales_service.detalle_devolucion(sale_id)
    assert (det["lineas"][0]["devuelto"], det["lineas"][0]["devolvible"]) == (1, 2)
    assert det["devoluciones"][0]["items"][0]["qty"] == 1


def test_por_peso_la_ultima_devolucion_cierra_exacto(temp_db):
    # 333 g a $1.000/kg: total y ganancia con redondeo; tres devoluciones de 111 g suman exacto.
    sale_id, (it,), _ = _venta([(1000, 700, 333, "peso")])
    with db_manager.get_conn() as con:
        total, gpu = con.execute("SELECT line_total, gain_per_unit FROM sale_items WHERE id=?", (it,)).fetchone()
    for _ in range(3):
        sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 111}], "efectivo")
    with db_manager.get_conn() as con:
        montos = [r[0] for r in con.execute("SELECT monto FROM devolucion_items ORDER BY id")]
        ganancia = con.execute("SELECT SUM(ganancia) FROM devolucion_items").fetchone()[0]
    assert sum(montos) == total
    assert ganancia == line_profit(333, 1000, gpu, "peso")
    with pytest.raises(ValueError, match="quedan 0,000 kg por devolver"):
        sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo")


def test_tope_por_peso_se_informa_con_unidad(temp_db):
    sale_id, (it,), _ = _venta([(1000, 0, 350, "peso")])
    sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 128}], "efectivo")
    with pytest.raises(ValueError, match="quedan 0,222 kg por devolver"):
        sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 223}], "efectivo")


@pytest.mark.parametrize("lineas,medio,msg", [
    ([], "efectivo", "al menos"),
    ([{"sale_item_id": "x", "qty": 1}], "efectivo", "enteros"),
    ([{"sale_item_id": 1, "qty": 0}], "efectivo", "mayor que 0"),
    ([{"sale_item_id": 1, "qty": 1}], "fiado", "Medio"),
    ([{"sale_item_id": 999, "qty": 1}], "efectivo", "no es de esta venta"),
    ([{"sale_item_id": 1, "qty": 4}], "efectivo", "quedan 3"),
])
def test_devolucion_invalida_no_toca_nada(temp_db, lineas, medio, msg):
    sale_id, _, (pid,) = _venta([(1000, 0, 3, "unidad")])
    with pytest.raises(ValueError, match=msg):
        sales_service.devolver_venta(sale_id, lineas, medio)
    assert ps.get_product(pid)["stock"] == 9997
    with db_manager.get_conn() as con:
        assert con.execute("SELECT COUNT(*) FROM devoluciones").fetchone()[0] == 0


def test_sin_turno_no_se_devuelve(temp_db):
    sale_id, (it,), _ = _venta([(1000, 0, 2, "unidad")])
    turno_service.close_turn(_turno(), 2000, 1)
    with pytest.raises(ValueError, match="turno abierto"):
        sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo")


def test_no_vuelve_al_stock_si_se_pide_y_anulada_no_se_devuelve(temp_db):
    sale_id, (it,), (pid,) = _venta([(1000, 0, 2, "unidad")])
    sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1, "vuelve_stock": False}], "tarjeta")
    assert ps.get_product(pid)["stock"] == 9998
    with pytest.raises(ValueError, match="devoluciones"):
        sales_service.annul_sale(sale_id)
    otra, (it2,), _ = _venta([(500, 0, 1, "unidad")])
    sales_service.annul_sale(otra)
    with pytest.raises(ValueError, match="anulada"):
        sales_service.devolver_venta(otra, [{"sale_item_id": it2, "qty": 1}], "efectivo")


def test_cajero_no_devuelve(temp_db):
    sale_id, (it,), _ = _venta([(1000, 0, 2, "unidad")])
    uid = us.create_user("Caje", "cajero", "1357")
    turno_service.open_turn(uid, "Caja 1", 0)
    with pytest.raises(session.SinPermisoError):
        sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo", user_id=uid)


# ---------- fiado ----------
def test_devolucion_de_venta_fiada_rebaja_deuda_y_sale_en_historial(temp_db):
    cid = fs.create_cliente("Juana")
    sale_id, (it,), _ = _venta([(1000, 0, 3, "unidad")], "fiado", cliente_fiado_id=cid)
    fs.registrar_abono(cid, 2500, "tarjeta")  # debe 500
    dev = sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo")
    assert (dev["monto_deuda"], dev["reembolso"]) == (500, 500)  # 500 rebajan deuda, 500 se le entregan
    assert fs.get_cliente(cid)["saldo"] == 0
    h = fs.historial(cid)
    assert [(d["sale_id"], d["monto"], d["monto_deuda"]) for d in h["devoluciones"]] == [(sale_id, 1000, 500)]
    assert turno_service.get_expected_cash(_turno()) == -500  # sale de caja solo lo reembolsado


# ---------- cierre de turno y reportes ----------
def test_cierre_de_turno_y_resumen_restan_lo_devuelto(temp_db):
    turno = _turno()
    s1, (i1,), _ = _venta([(1000, 600, 3, "unidad")], "efectivo")
    s2, (i2,), _ = _venta([(2000, 1000, 2, "unidad")], "debito")
    sales_service.devolver_venta(s1, [{"sale_item_id": i1, "qty": 1}], "efectivo")
    sales_service.devolver_venta(s2, [{"sale_item_id": i2, "qty": 1}], "tarjeta")
    assert turno_service.get_expected_cash(turno) == 2000
    assert turno_service.get_card_total(turno) == 2000
    hoy = report_service._to_date_str(__import__("datetime").date.today().isoformat())
    s = report_service.summary(hoy, hoy)
    assert (s["total"], s["profit"], s["efectivo"], s["tarjeta"], s["devoluciones"]) == (4000, 1800, 2000, 2000, 3000)


def test_csv_lleva_tipo_y_devolucion_negativa(temp_db, tmp_path):
    s1, (i1,), _ = _venta([(1000, 0, 3, "unidad")])
    sales_service.devolver_venta(s1, [{"sale_item_id": i1, "qty": 1}], "efectivo")
    hoy = __import__("datetime").date.today().isoformat()
    destino = tmp_path / "v.csv"
    ReportesView(FakePage(), get_theme("lila"))._save_csv_to(str(destino), hoy, hoy)
    filas = list(csv.reader(destino.read_text(encoding="utf-8-sig").splitlines()))
    assert filas[0] == ["Fecha/hora", "Tipo", "N° venta", "Total", "Descuento"]
    assert sorted((f[1], f[2], f[3]) for f in filas[1:]) == [("Devolución", str(s1), "-1000"),
                                                              ("Venta", str(s1), "3000")]
    assert sum(int(f[3]) for f in filas[1:]) == 2000


# ---------- API ----------
@pytest.fixture
def api(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    app = create_app()
    return ApiClient("http://caja1:8780", _FlaskSession(app.test_client()), token=TOKEN), app


def test_api_paridad_con_local(api):
    cliente, _ = api
    sale_id, (it,), _ = _venta([(1000, 0, 3, "unidad")])
    dev = cliente.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo", "roto")
    assert dev["monto_total"] == 1000
    assert cliente.detalle_devolucion(sale_id) == LocalBackend().detalle_devolucion(sale_id)
    hoy = __import__("datetime").date.today().isoformat()
    assert cliente.report_devoluciones(hoy, hoy) == LocalBackend().report_devoluciones(hoy, hoy)


def test_api_errores(api):
    cliente, app = api
    sale_id, (it,), _ = _venta([(1000, 0, 1, "unidad")])
    for llamada, status in ((lambda: cliente.detalle_devolucion(999), 404),
                            (lambda: cliente.devolver_venta(999, [{"sale_item_id": it, "qty": 1}], "efectivo"), 404),
                            (lambda: cliente.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 2}], "efectivo"), 409),
                            (lambda: cliente._request("POST", f"/api/sales/{sale_id}/devoluciones",
                                                      json={"lineas": "x", "medio": "efectivo"}), 400)):
        with pytest.raises(ApiError) as exc:
            llamada()
        assert exc.value.status == status
    sin_clave = app.test_client().get(f"/api/sales/{sale_id}/devolucion")
    assert sin_clave.status_code == 401
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(ApiError) as exc:
        cliente.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo")
    assert exc.value.status == 403


# ---------- interfaz ----------
def test_ui_boton_devolver_abre_dialogo_y_registra(temp_db):
    sale_id, (it,), (pid,) = _venta([(1000, 0, 3, "unidad")])
    page = FakePage()
    view = ReportesView(page, get_theme("lila"))
    view.load_data()
    acciones = view.sales_table.rows[0].cells[3].content
    devolver = next(b for b in acciones.controls if b.content == "Devolver" or getattr(b, "text", None) == "Devolver")
    devolver.on_click(None)
    dlg = next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)
    campo = next(c for c in dlg.content.controls[0].controls[1].controls if isinstance(c, ft.TextField))
    campo.value = "2"
    next(a for a in dlg.actions if isinstance(a, ft.FilledButton)).on_click(None)
    assert ps.get_product(pid)["stock"] == 9999
    assert sales_service.detalle_devolucion(sale_id)["lineas"][0]["devolvible"] == 1
    view.set_read_only(True)
    assert all(b.disabled for b in view.sales_table.rows[0].cells[3].content.controls)


def _textos(control):
    out = []
    if isinstance(control, ft.Text) and isinstance(control.value, str):
        out.append(control.value)
    for hijo in getattr(control, "controls", None) or []:
        out += _textos(hijo)
    return out


def test_ui_historial_visible_aunque_no_quede_nada(temp_db):
    sale_id, (it,), _ = _venta([(1000, 0, 2, "unidad")])
    sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "tarjeta", "vencida")
    sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1, "vuelve_stock": False}], "efectivo")
    page = FakePage()
    view = ReportesView(page, get_theme("lila"))
    view._open_devolucion(sale_id)
    dlg = next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)
    textos = _textos(dlg.content)
    assert "Ya no queda nada por devolver en esta venta." in textos
    assert "Devoluciones anteriores" in textos
    assert any("tarjeta · vencida" in t for t in textos) and any("· efectivo" in t for t in textos)
    assert sum("P0-1000-unidad: 1 · $1.000" in t for t in textos) == 2
    assert any("no vuelve al stock" in t for t in textos)
    assert not any(isinstance(a, ft.FilledButton) for a in dlg.actions)  # nada que confirmar


# ---------- DTE: nota de credito 61 parcial ----------
def _devolver(sale_id, it, qty, backend=None):
    return (backend or LocalBackend()).devolver_venta(sale_id, [{"sale_item_id": it, "qty": qty}], "efectivo")


def test_devolucion_encola_y_emite_nota_61_parcial(http):
    sale_id, (it, _), _ = _venta([(1190, 0, 3, "unidad"), (500, 0, 1, "unidad")])
    dte.tras_cobro(sale_id)  # _venta cobra con sales_service; la boleta la emite el gancho
    boleta = dte.documento_de_venta(sale_id)
    assert boleta["estado"] == "emitida"
    dev = _devolver(sale_id, it, 2)
    with db_manager.get_conn() as con:
        nota_id = con.execute("SELECT dte_nota_61_id FROM devoluciones WHERE id=?", (dev["id"],)).fetchone()[0]
    nota = dte.documento_de_venta(sale_id, 61)
    assert nota["id"] == nota_id and nota["estado"] == "emitida" and nota["ref_doc_id"] == boleta["id"]
    assert nota["idempotency_key"] != boleta["idempotency_key"]
    (_, _, body, headers) = _posts(http)[-1]
    assert headers["Idempotency-Key"] == nota["idempotency_key"]
    d = body["dte"]
    assert d["Encabezado"]["IdDoc"]["TipoDTE"] == 61
    assert d["Referencia"] == [{"NroLinRef": 1, "TpoDocRef": 39, "FolioRef": boleta["folio"],
                                "FchRef": d["Referencia"][0]["FchRef"], "CodRef": 3,
                                "RazonRef": f"Devolución parcial venta {sale_id}"}]
    assert d["Detalle"] == [{"NroLinDet": 1, "NmbItem": "P0-1190-unidad", "QtyItem": 2, "PrcItem": 1190,
                             "MontoItem": 2380}]  # solo lo devuelto, no la otra linea
    assert d["Encabezado"]["Totales"] == {"MntNeto": 2000, "IVA": 380, "MntTotal": 2380, "TasaIVA": "19"}


def test_dos_devoluciones_dos_notas_y_la_anulacion_aparte(http):
    sale_id, (it,), _ = _venta([(1000, 0, 3, "unidad")])
    dte.tras_cobro(sale_id)
    _devolver(sale_id, it, 1)
    _devolver(sale_id, it, 1)
    dte.encolar_notas_devolucion(sale_id)  # idempotente: no crea una tercera
    with db_manager.get_conn() as con:
        notas = con.execute("SELECT id, total, idempotency_key, estado FROM dte_documentos "
                            "WHERE sale_id=? AND tipo_dte=61 ORDER BY id", (sale_id,)).fetchall()
        ligadas = [r[0] for r in con.execute("SELECT dte_nota_61_id FROM devoluciones ORDER BY id")]
    assert [n[0] for n in notas] == ligadas and [n[1] for n in notas] == [1000, 1000]
    assert len({n[2] for n in notas}) == 2 and {n[3] for n in notas} == {"emitida"}
    # Las notas parciales no cuentan como nota de anulacion: anular_documento crea la suya, una sola vez.
    anul = dte.anular_documento(sale_id)
    assert anul["id"] not in ligadas and dte.anular_documento(sale_id)["id"] == anul["id"]


def test_boleta_pendiente_la_nota_se_encola_al_emitirse(http):
    http.caido = True
    sale_id, (it,), _ = _venta([(1000, 0, 2, "unidad")])
    dte.tras_cobro(sale_id)
    assert dte.documento_de_venta(sale_id)["estado"] == "error"
    _devolver(sale_id, it, 1)
    assert dte.documento_de_venta(sale_id, 61) is None  # sin folio todavia no hay a que referir
    http.caido = False
    dte.procesar_pendientes()
    boleta, nota = dte.documento_de_venta(sale_id), dte.documento_de_venta(sale_id, 61)
    assert boleta["estado"] == "emitida" and nota["estado"] == "emitida" and nota["total"] == 1000
    assert _posts(http)[-1][2]["dte"]["Referencia"][0]["FolioRef"] == boleta["folio"]


@pytest.mark.parametrize("cfg", [dict(dte_enabled=False), dict(dte_proveedor="simulacion")])
def test_boleta_apagada_o_simulada_no_llama_ni_crea_nota(http, cfg):
    core_config.save_config(dict(core_config.load_config(), **cfg))
    sale_id, (it,), _ = _venta([(1000, 0, 2, "unidad")])
    dte.tras_cobro(sale_id)
    _devolver(sale_id, it, 1)
    assert http.calls == [] and dte.documento_de_venta(sale_id, 61) is None
    with db_manager.get_conn() as con:
        assert con.execute("SELECT dte_nota_61_id FROM devoluciones").fetchone()[0] is None


def test_devolucion_por_api_emite_la_nota(http):
    core_config.save_config(dict(core_config.load_config(), api_token=TOKEN))
    cliente = ApiClient("http://caja1:8780", _FlaskSession(create_app().test_client()), token=TOKEN)
    sale_id, (it,), _ = _venta([(1000, 0, 2, "unidad")])
    dte.tras_cobro(sale_id)
    _devolver(sale_id, it, 1, backend=cliente)
    assert dte.documento_de_venta(sale_id, 61)["estado"] == "emitida"


# ---------- reportes ----------
def test_top_products_resta_devoluciones_en_su_fecha(temp_db):
    viejo, (iv,), _ = _venta([(1000, 0, 3, "unidad")])  # vendido ayer, devuelto hoy
    _fechar("sales", "created_at", viejo, f"{AYER} 10:00:00")
    hoy_id, (ih,), _ = _venta([(2000, 0, 2, "unidad")])
    sales_service.devolver_venta(viejo, [{"sale_item_id": iv, "qty": 1}], "efectivo")
    sales_service.devolver_venta(hoy_id, [{"sale_item_id": ih, "qty": 1}], "efectivo")
    top = {p["name"]: (p["qty"], p["revenue"]) for p in report_service.top_products(HOY, HOY)}
    assert top == {"P0-2000-unidad": (1, 2000), "P0-1000-unidad": (-1, -1000)}
    assert {p["name"]: p["qty"] for p in report_service.top_products(AYER, AYER)} == {"P0-1000-unidad": 3}


def test_ticket_promedio_y_margen_despues_de_restar(temp_db):
    s1, (i1,), _ = _venta([(1000, 500, 3, "unidad")])
    _venta([(3000, 1500, 1, "unidad")])
    sales_service.devolver_venta(s1, [{"sale_item_id": i1, "qty": 1}], "efectivo")
    s = report_service.summary(HOY, HOY)
    assert (s["total"], s["tickets"], s["avg_ticket"], s["profit"]) == (5000, 2, 2500, 2500)
    assert s["avg_margin"] == pytest.approx((1000 / 2000 + 1500 / 3000) / 2)


def test_devolucion_en_fecha_distinta_a_la_venta(temp_db):
    sale_id, (it,), _ = _venta([(1000, 400, 3, "unidad")])
    _fechar("sales", "created_at", sale_id, f"{AYER} 10:00:00")
    dev = sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo")
    _fechar("devoluciones", "creado_en", dev["id"], f"{HOY} 15:30:00")
    assert report_service.summary(AYER, AYER)["total"] == 3000  # la venta no cambia en su fecha
    hoy = report_service.summary(HOY, HOY)
    assert (hoy["total"], hoy["profit"], hoy["tickets"], hoy["efectivo"]) == (-1000, -600, 0, -1000)
    assert report_service.summary(AYER, HOY)["total"] == 2000
    assert report_service.daily_totals(AYER, HOY) == [{"date": AYER, "total": 3000}, {"date": HOY, "total": -1000}]
    assert {h["label"]: h["total"] for h in report_service.hourly_totals(HOY)}["15"] == -1000
    assert {h["label"]: h["total"] for h in report_service.hourly_totals(AYER)}["10"] == 3000
    mes = report_service.monthly_totals(AYER, HOY)
    assert sum(m["total"] for m in mes) == 2000


def test_csv_con_anulada_no_suma_al_neto(temp_db, tmp_path):
    vigente, (iv,), _ = _venta([(1000, 0, 3, "unidad")])
    anulada, _, _ = _venta([(5000, 0, 1, "unidad")])
    sales_service.annul_sale(anulada)
    sales_service.devolver_venta(vigente, [{"sale_item_id": iv, "qty": 1}], "efectivo")
    destino = tmp_path / "v.csv"
    ReportesView(FakePage(), get_theme("lila"))._save_csv_to(str(destino), HOY, HOY)
    filas = list(csv.reader(destino.read_text(encoding="utf-8-sig").splitlines()))[1:]
    assert sorted((f[1], f[2], f[3]) for f in filas) == [
        ("Devolución", str(vigente), "-1000"), ("Venta", str(vigente), "3000"), ("Venta anulada", str(anulada), "0")]
    assert sum(int(f[3]) for f in filas) == 2000 == report_service.summary(HOY, HOY)["total"]


# ---------- casos de venta ----------
def test_producto_comun_no_vuelve_al_stock(temp_db):
    tid = ts.create_ticket()
    ts.add_common_item(tid, "Servicio", 2, 1500, gain_per_unit=500)
    sale_id, _ = sales_service.cobrar_ticket(tid, pay_method="efectivo")
    with db_manager.get_conn() as con:
        it, pid = con.execute("SELECT id, product_id FROM sale_items WHERE sale_id=?", (sale_id,)).fetchone()
    antes = ps.get_product(pid)["stock"]
    dev = sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo")
    assert dev["monto_total"] == 1500 and ps.get_product(pid)["stock"] == antes
    with db_manager.get_conn() as con:
        assert con.execute("SELECT ganancia, vuelve_stock FROM devolucion_items").fetchone() == (500, 0)


def test_venta_mixta_reembolso_sale_del_medio_elegido(temp_db):
    turno = _turno()
    sale_id, (it,), _ = _venta([(1000, 0, 3, "unidad")], "mixto", monto_efectivo=1000)
    assert (turno_service.get_expected_cash(turno), turno_service.get_card_total(turno)) == (1000, 2000)
    sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "tarjeta")
    assert (turno_service.get_expected_cash(turno), turno_service.get_card_total(turno)) == (1000, 1000)
    sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo")
    assert (turno_service.get_expected_cash(turno), turno_service.get_card_total(turno)) == (0, 1000)


def test_turno_cerrado_la_devolucion_va_al_turno_nuevo(temp_db):
    t1 = _turno()
    sale_id, (it,), _ = _venta([(1000, 0, 2, "unidad")])
    cierre = turno_service.close_turn(t1, 2000, 1)
    with pytest.raises(ValueError, match="turno abierto"):
        sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo")
    t2 = turno_service.open_turn(1, "Caja 1", 5000)
    sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo")
    with db_manager.get_conn() as con:
        assert con.execute("SELECT turno_id FROM devoluciones").fetchone()[0] == t2
        assert con.execute("SELECT efectivo_esperado FROM turnos WHERE id=?", (t1,)).fetchone()[0] \
            == cierre["efectivo_esperado"] == 2000
    assert turno_service.get_expected_cash(t1) == 2000 and turno_service.get_expected_cash(t2) == 4000


def test_el_turno_se_lee_dentro_de_la_transaccion(temp_db, monkeypatch):
    """get_open_turn fuera de la transaccion ya no decide: si dijera que hay turno, igual se rechaza."""
    sale_id, (it,), _ = _venta([(1000, 0, 2, "unidad")])
    with db_manager.get_conn() as con:
        con.execute("UPDATE turnos SET cerrado_en='2026-01-01 00:00:00'")
        con.commit()
    monkeypatch.setattr(turno_service, "get_open_turn", lambda *a: {"id": 1})
    with pytest.raises(ValueError, match="turno abierto"):
        sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo")
