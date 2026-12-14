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
from tests.test_flet_reportes_config import FakePage
from tests.test_usuarios_w import _FlaskSession

TOKEN = "tok-af"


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
    with pytest.raises(ValueError, match="quedan 0"):
        sales_service.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo")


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
    assert filas[0] == ["Fecha/hora", "Tipo", "N° venta", "Total"]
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
