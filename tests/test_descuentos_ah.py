"""Fase AH: descuento al total de la venta, al cobrar."""

import asyncio
import csv
import sqlite3
from datetime import date

import pytest

from core import config as core_config
from core import db_manager, licencia, session, turno_service
from core import dte_service as dte
from core import fiado_service as fs
from core import product_service as ps
from core import report_service as rs
from core import sales_service as ss
from core import ticket_service as ts
from core import user_service as us
from flet_app import boletas as bol
from flet_app import main as pos_main
from flet_app.api_client import ApiClient, ApiError
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend
from flet_app.reportes_view import ReportesView
from flet_app.theme import get_theme
from tests.test_boleta_openfactura_aa import _posts, http  # noqa: F401  (OpenFactura falso)
from tests.test_flet_reportes_config import FakePage as ReportesPage
from tests.test_modo_cliente import FakePage, _cobrar_btn, _dialogs, _search_input, caja1, cliente  # noqa: F401
from tests.test_usuarios_w import _FlaskSession

HOY = date.today().isoformat()
TOKEN = "tok-ah"


def _ticket(lineas):
    """lineas: [(precio, costo, qty, modo)] o ('comun', precio, qty)."""
    tid = ts.create_ticket()
    for i, ln in enumerate(lineas):
        if ln[0] == "comun":
            ts.add_common_item(tid, "Varios", ln[2], ln[1])
        else:
            precio, costo, qty, modo = ln
            pid = ps.create_product(f"P{i}-{precio}-{modo}", precio, purchase_price=costo, stock=10000, sale_mode=modo)
            ts.add_item(tid, pid, qty, precio)
    return tid


def _venta(sale_id):
    with db_manager.get_conn() as con:
        s = con.execute("SELECT subtotal, total, descuento, descuento_motivo, descuento_autorizado_por "
                        "FROM sales WHERE id=?", (sale_id,)).fetchone()
        lineas = con.execute("SELECT id, line_total, descuento_linea FROM sale_items WHERE sale_id=? ORDER BY id",
                             (sale_id,)).fetchall()
    return s, lineas


def _cuenta_ventas():
    with db_manager.get_conn() as con:
        return con.execute("SELECT COUNT(*) FROM sales").fetchone()[0]


def _cajero():
    # Un solo turno por caja: hereda el turno abierto, no abre otro.
    return us.create_user("Caje", "cajero", "1357")


# ---------- calculo ----------
@pytest.mark.parametrize("subtotal,tipo,valor,esperado", [
    (1000, "porcentaje", 10, 100),
    (1001, "porcentaje", 50, 501),   # 500,5 -> 501 (redondeo comercial)
    (1001, "porcentaje", 15, 150),   # 150,15 -> 150
    (999, "porcentaje", 1, 10),      # 9,99 -> 10
    (5000, "monto", 4999, 4999),
])
def test_calcula_porcentaje_y_monto(subtotal, tipo, valor, esperado):
    assert ss.calcular_descuento(subtotal, tipo, valor) == esperado


@pytest.mark.parametrize("subtotal,tipo,valor,msg", [
    (1000, "porcentaje", 0, "entre 1 y 99"),
    (1000, "porcentaje", 100, "entre 1 y 99"),
    (1000, "monto", 1000, "mayor que el subtotal"),
    (1000, "monto", 1500, "mayor que el subtotal"),
    (1000, "monto", 0, "mayor que \\$0"),
    (1000, "monto", "10", "entero"),
    (1000, "monto", True, "entero"),
    (1000, "otro", 10, "inválido"),
    (1, "porcentaje", 1, "mayor que \\$0"),  # 1% de $1 redondea a 0
])
def test_descuento_invalido(subtotal, tipo, valor, msg):
    with pytest.raises(ValueError, match=msg):
        ss.calcular_descuento(subtotal, tipo, valor)


def test_prorrateo_exacto_con_lineas_desiguales_peso_y_comun(temp_db):
    tid = _ticket([(1000, 600, 1, "unidad"), (1000, 700, 333, "peso"), ("comun", 777, 1),
                   (1, 0, 1, "unidad")])
    sale_id, _ = ss.cobrar_ticket(tid, pay_method="efectivo", descuento_tipo="porcentaje", descuento_valor=10,
                                  descuento_motivo=" cumpleaños ")
    (subtotal, total, descuento, motivo, autoriza), lineas = _venta(sale_id)
    assert subtotal == 1000 + 333 + 777 + 1
    assert descuento == (subtotal * 10 * 2 + 100) // 200 == 211
    assert total == subtotal - descuento
    assert sum(d for _, _, d in lineas) == descuento                 # ni $1 perdido ni inventado
    assert all(0 <= d <= lt for _, lt, d in lineas)                  # ninguna linea negativa
    assert sum(lt - d for _, lt, d in lineas) == total
    assert (motivo, autoriza) == ("cumpleaños", 1)


def test_prorrateo_mayor_resto():
    for totales, desc in (([1, 1, 1], 2), ([3333, 3333, 3334], 9999), ([5, 7, 11, 13], 35), ([10], 9)):
        partes = ss.prorratear_descuento(totales, desc)
        assert sum(partes) == desc and all(0 <= p <= t for p, t in zip(partes, totales))


# ---------- autorizacion ----------
def test_cajero_sin_pin_rechazado_sin_venta(temp_db):
    uid = _cajero()
    tid = _ticket([(1000, 0, 2, "unidad")])
    with pytest.raises(session.SinPermisoError, match="PIN"):
        ss.cobrar_ticket(tid, pay_method="efectivo", user_id=uid, descuento_tipo="monto", descuento_valor=100)
    assert _cuenta_ventas() == 0 and ts.get_ticket(tid) is not None


@pytest.mark.parametrize("pin", ["0000", "1357"])  # PIN invalido, y el PIN del propio cajero
def test_cajero_con_pin_malo_rechazado_sin_venta(temp_db, pin):
    us.create_user("Jefa", "admin", "2468")
    uid = _cajero()
    tid = _ticket([(1000, 0, 2, "unidad")])
    with pytest.raises(session.SinPermisoError, match="incorrecto"):
        ss.cobrar_ticket(tid, pay_method="efectivo", user_id=uid, descuento_tipo="monto", descuento_valor=100,
                         pin_admin=pin)
    assert _cuenta_ventas() == 0 and ts.get_ticket(tid) is not None


def test_admin_desactivado_no_autoriza(temp_db):
    jefa = us.create_user("Jefa", "admin", "2468")
    us.update_user_status(jefa, 0)
    uid = _cajero()
    with pytest.raises(session.SinPermisoError):
        ss.cobrar_ticket(_ticket([(1000, 0, 1, "unidad")]), pay_method="efectivo", user_id=uid,
                         descuento_tipo="monto", descuento_valor=100, pin_admin="2468")


def test_cajero_con_pin_de_admin_guarda_quien_autoriza(temp_db):
    jefa = us.create_user("Jefa", "admin", "2468")
    uid = _cajero()
    sale_id, _ = ss.cobrar_ticket(_ticket([(1000, 0, 2, "unidad")]), pay_method="efectivo", user_id=uid,
                                  descuento_tipo="monto", descuento_valor=150, pin_admin="2468")
    (subtotal, total, descuento, _, autoriza), _ = _venta(sale_id)
    assert (subtotal, total, descuento, autoriza) == (2000, 1850, 150, jefa)
    with db_manager.get_conn() as con:
        fila = con.execute("SELECT * FROM sales WHERE id=?", (sale_id,)).fetchone()
    assert "2468" not in [str(v) for v in fila]  # el PIN no se guarda


def test_admin_directo_sin_pin(temp_db):
    sale_id, _ = ss.cobrar_ticket(_ticket([(1000, 0, 2, "unidad")]), pay_method="efectivo",
                                  descuento_tipo="porcentaje", descuento_valor=25)
    assert _venta(sale_id)[0] == (2000, 1500, 500, None, 1)


def test_descuento_mayor_o_igual_al_subtotal_no_vende(temp_db):
    tid = _ticket([(1000, 0, 1, "unidad")])
    for valor in (1000, 2000):
        with pytest.raises(ValueError, match="subtotal"):
            ss.cobrar_ticket(tid, pay_method="efectivo", descuento_tipo="monto", descuento_valor=valor)
    assert _cuenta_ventas() == 0


def test_sin_descuento_queda_en_cero(temp_db):
    sale_id, _ = ss.cobrar_ticket(_ticket([(1000, 0, 2, "unidad")]), pay_method="efectivo")
    assert _venta(sale_id)[0] == (2000, 2000, 0, None, None)


def test_solo_lectura_bloquea(temp_db):
    tid = _ticket([(1000, 0, 1, "unidad")])
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(licencia.SoloLecturaError):
        ss.cobrar_ticket(tid, pay_method="efectivo", descuento_tipo="monto", descuento_valor=100)


# ---------- fiado, mixto, cierre ----------
def test_fiado_queda_por_el_neto(temp_db):
    cid = fs.create_cliente("Juana")
    ss.cobrar_ticket(_ticket([(1000, 0, 3, "unidad")]), pay_method="fiado", cliente_fiado_id=cid,
                     descuento_tipo="monto", descuento_valor=300)
    assert fs.get_cliente(cid)["saldo"] == 2700


def test_mixto_suma_el_neto(temp_db):
    tid = _ticket([(1000, 0, 3, "unidad")])
    with pytest.raises(ValueError, match="igual al total"):
        ss.validar_mixto(2700, 1000, 2000)
    sale_id, _ = ss.cobrar_ticket(tid, pay_method="mixto", monto_efectivo=1000, descuento_tipo="monto",
                                  descuento_valor=300)
    with db_manager.get_conn() as con:
        assert con.execute("SELECT monto_efectivo, monto_tarjeta FROM sales WHERE id=?",
                           (sale_id,)).fetchone() == (1000, 1700)


def test_cierre_de_turno_cuenta_el_neto(temp_db):
    turno = turno_service.get_open_turn(1, "Caja 1")["id"]
    ss.cobrar_ticket(_ticket([(1000, 0, 3, "unidad")]), pay_method="efectivo", descuento_tipo="monto",
                     descuento_valor=300)
    ss.cobrar_ticket(_ticket([(500, 0, 2, "unidad")]), pay_method="debito", descuento_tipo="porcentaje",
                     descuento_valor=10)
    assert turno_service.get_expected_cash(turno) == 2700
    assert turno_service.get_card_total(turno) == 900


# ---------- ganancia, reportes, CSV ----------
def test_ganancia_reportes_y_top_netos(temp_db):
    ss.cobrar_ticket(_ticket([(1000, 600, 3, "unidad")]), pay_method="efectivo", descuento_tipo="monto",
                     descuento_valor=300)
    s = rs.summary(HOY, HOY)
    assert (s["total"], s["profit"], s["descuentos"], s["efectivo"], s["avg_ticket"]) == (2700, 900, 300, 2700, 2700)
    assert rs.top_products(HOY, HOY)[0]["revenue"] == 2700
    assert rs.daily_totals(HOY, HOY)[0]["total"] == 2700
    assert rs.list_sales(HOY, HOY)[0]["descuento"] == 300


def test_csv_total_neto_y_descuento_aparte(temp_db, tmp_path):
    sale_id, _ = ss.cobrar_ticket(_ticket([(1000, 0, 3, "unidad")]), pay_method="efectivo",
                                  descuento_tipo="monto", descuento_valor=300)
    destino = tmp_path / "v.csv"
    ReportesView(ReportesPage(), get_theme("lila"))._save_csv_to(str(destino), HOY, HOY)
    filas = list(csv.reader(destino.read_text(encoding="utf-8-sig").splitlines()))
    assert filas[0] == ["Fecha/hora", "Tipo", "N° venta", "Total", "Descuento", "Propina"]
    assert [f[1:] for f in filas[1:]] == [["Venta", str(sale_id), "2700", "300", "0"]]


def test_reporte_muestra_descuentos_del_periodo(temp_db):
    ss.cobrar_ticket(_ticket([(1000, 0, 3, "unidad")]), pay_method="efectivo", descuento_tipo="monto",
                     descuento_valor=300)
    view = ReportesView(ReportesPage(), get_theme("lila"))
    view.load_data()
    assert view.txt_total.value == "$2.700" and "Descuentos: $300" in view.txt_medios.value


# ---------- devoluciones y anulacion ----------
def test_devolucion_parcial_neta_y_total_por_partes(temp_db):
    sale_id, _ = ss.cobrar_ticket(_ticket([(1000, 600, 3, "unidad")]), pay_method="efectivo",
                                  descuento_tipo="monto", descuento_valor=100)
    (_, total, *_), ((it, _, _),) = _venta(sale_id)
    montos = [ss.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo")["monto_total"]
              for _ in range(3)]
    assert montos == [967, 966, 967] and sum(montos) == total == 2900
    with db_manager.get_conn() as con:
        assert con.execute("SELECT SUM(ganancia) FROM devolucion_items").fetchone()[0] == 1200 - 100
    s = rs.summary(HOY, HOY)
    assert (s["total"], s["profit"]) == (0, 0)


def test_devolucion_neta_con_varias_lineas_y_peso(temp_db):
    sale_id, _ = ss.cobrar_ticket(_ticket([(1000, 0, 2, "unidad"), (1000, 0, 333, "peso")]),
                                  pay_method="efectivo", descuento_tipo="porcentaje", descuento_valor=33)
    (_, total, *_), lineas = _venta(sale_id)
    ss.devolver_venta(sale_id, [{"sale_item_id": lineas[0][0], "qty": 1},
                                {"sale_item_id": lineas[1][0], "qty": 100}], "efectivo")
    ss.devolver_venta(sale_id, [{"sale_item_id": lineas[0][0], "qty": 1},
                                {"sale_item_id": lineas[1][0], "qty": 233}], "tarjeta")
    with db_manager.get_conn() as con:
        assert con.execute("SELECT SUM(monto_total) FROM devoluciones").fetchone()[0] == total


def test_anulacion_revierte_el_neto(temp_db):
    cid = fs.create_cliente("Juana")
    turno = turno_service.get_open_turn(1, "Caja 1")["id"]
    a, _ = ss.cobrar_ticket(_ticket([(1000, 0, 3, "unidad")]), pay_method="efectivo", descuento_tipo="monto",
                            descuento_valor=300)
    b, _ = ss.cobrar_ticket(_ticket([(1000, 0, 1, "unidad")]), pay_method="fiado", cliente_fiado_id=cid,
                            descuento_tipo="monto", descuento_valor=100)
    ss.annul_sale(a)
    ss.annul_sale(b)
    assert turno_service.get_expected_cash(turno) == 0 and fs.get_cliente(cid)["saldo"] == 0
    s = rs.summary(HOY, HOY)
    assert (s["total"], s["profit"], s["descuentos"]) == (0, 0, 0)


# ---------- comprobante ----------
def test_comprobante_muestra_subtotal_descuento_total(temp_db):
    sale_id, _ = ss.cobrar_ticket(_ticket([(1000, 0, 3, "unidad")]), pay_method="efectivo",
                                  descuento_tipo="monto", descuento_valor=300, descuento_motivo="Cliente frecuente")
    data = bol.build_receipt(sale_id, received=3000)
    assert (data["subtotal"], data["descuento"], data["total"], data["change"]) == (3000, 300, 2700, 300)
    texto = bol.receipt_text(data)
    assert "Subtotal" in texto and "-$300" in texto and "Cliente frecuente" in texto and "$2.700" in texto
    sin, _ = ss.cobrar_ticket(_ticket([(500, 0, 1, "unidad")]), pay_method="efectivo")
    assert "Descuento" not in bol.receipt_text(bol.build_receipt(sin))


# ---------- DTE (proveedor falso) ----------
def test_boleta_y_nota_61_con_montos_netos(http):  # noqa: F811
    sale_id, _ = ss.cobrar_ticket(_ticket([(1190, 0, 3, "unidad"), (1000, 0, 333, "peso")]),
                                  pay_method="efectivo", descuento_tipo="porcentaje", descuento_valor=10)
    dte.tras_cobro(sale_id)
    (subtotal, _, descuento, *_), lineas = _venta(sale_id)
    boleta = _posts(http)[-1][2]["dte"]
    det = boleta["Detalle"]
    # Fase AJ: la boleta va por las lineas (neto del descuento), sin el redondeo del efectivo.
    assert sum(d["MontoItem"] for d in det) == subtotal - descuento == boleta["Encabezado"]["Totales"]["MntTotal"]
    assert sum(d["DescuentoMonto"] for d in det) == descuento
    assert det[0]["MontoItem"] == det[0]["QtyItem"] * det[0]["PrcItem"] - det[0]["DescuentoMonto"]
    LocalBackend().devolver_venta(sale_id, [{"sale_item_id": lineas[0][0], "qty": 1}], "efectivo")
    nota = _posts(http)[-1][2]["dte"]
    assert nota["Encabezado"]["IdDoc"]["TipoDTE"] == 61
    (linea,) = nota["Detalle"]
    assert linea["MontoItem"] == nota["Encabezado"]["Totales"]["MntTotal"] == dte.documento_de_venta(sale_id, 61)["total"]
    assert linea["MontoItem"] == linea["QtyItem"] * linea["PrcItem"] - linea["DescuentoMonto"]


# ---------- API y paridad ----------
@pytest.fixture
def api(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    app = create_app()
    return ApiClient("http://caja1:8780", _FlaskSession(app.test_client()), token=TOKEN), app


def test_api_paridad_con_local(api):
    cliente, _ = api
    kw = dict(descuento_tipo="porcentaje", descuento_valor=15, descuento_motivo="promo")
    remoto, _ = cliente.cobrar(_ticket([(1000, 0, 3, "unidad")]), "efectivo", expected_total=3000, **kw)
    local, _ = LocalBackend().cobrar(_ticket([(1000, 0, 3, "unidad")]), "efectivo", expected_total=3000, **kw)
    assert _venta(remoto)[0] == _venta(local)[0] == (3000, 2550, 450, "promo", 1)
    assert cliente.receipt(remoto)["total"] == 2550


def test_api_cajero_pin_y_errores(api):
    cliente, app = api
    jefa = us.create_user("Jefa", "admin", "2468")
    uid = _cajero()
    from conftest import CAJA_ID_TESTS  # Fase AR: cobra en el turno de su caja cliente
    # hereda el turno abierto de su caja cliente (conftest)
    c = app.test_client()

    def charge(body):
        tid = _ticket([(1000, 0, 2, "unidad")])
        return c.post(f"/api/tickets/{tid}/charge", json={"pay_method": "efectivo", **body},
                      headers={"X-Caja-Token": TOKEN, "X-User-Id": str(uid)})

    for body, status in (({"descuento_tipo": "monto", "descuento_valor": 100}, 403),
                         ({"descuento_tipo": "monto", "descuento_valor": 100, "pin_admin": "9999"}, 403),
                         ({"descuento_tipo": "monto", "descuento_valor": "100", "pin_admin": "2468"}, 400),
                         ({"descuento_tipo": "nada", "descuento_valor": 100}, 400),
                         ({"descuento_tipo": "monto", "descuento_valor": 100, "pin_admin": 2468}, 400),
                         ({"descuento_tipo": "monto", "descuento_valor": 5000, "pin_admin": "2468"}, 409)):
        r = charge(body)
        assert r.status_code == status, body
        assert "2468" not in r.get_data(as_text=True) and "9999" not in r.get_data(as_text=True)
    assert _cuenta_ventas() == 0
    r = charge({"descuento_tipo": "monto", "descuento_valor": 100, "pin_admin": "2468"})
    assert r.status_code == 201 and "2468" not in r.get_data(as_text=True)
    assert _venta(r.get_json()["sale_id"])[0] == (2000, 1900, 100, None, jefa)
    tid = _ticket([(1000, 0, 1, "unidad")])
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(ApiError) as exc:
        cliente.cobrar(tid, "efectivo", descuento_tipo="monto", descuento_valor=10)
    assert exc.value.status == 403


# ---------- migracion ----------
def test_migracion_con_ventas_existentes_es_idempotente(tmp_path, monkeypatch):
    db = str(tmp_path / "vieja.db")
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE sales (id INTEGER PRIMARY KEY, datetime DATETIME, subtotal INTEGER NOT NULL, "
                "total INTEGER NOT NULL, pay_method TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pagada')")
    con.execute("INSERT INTO sales (subtotal, total, pay_method) VALUES (500, 500, 'efectivo')")
    con.commit()
    con.close()
    monkeypatch.setattr(db_manager, "DB_PATH", db)
    db_manager.bootstrap()
    db_manager.bootstrap()
    with db_manager.get_conn() as con:
        assert con.execute("SELECT subtotal, total, descuento, descuento_motivo, descuento_autorizado_por "
                           "FROM sales").fetchone() == (500, 500, 0, None, None)
        assert db_manager._column_exists(con, "sale_items", "descuento_linea")


# ---------- pantalla de cobro ----------
def test_vista_previa_del_dialogo():
    assert pos_main.descuento_preview(3000, "", "x") == (0, "")
    assert pos_main.descuento_preview(3000, "porcentaje", "10%") == (300, "")
    assert pos_main.descuento_preview(3000, "monto", "$500") == (500, "")
    assert pos_main.descuento_preview(3000, "monto", "") == (None, "")
    assert pos_main.descuento_preview(3000, "porcentaje", "1,5")[0] is None
    assert "subtotal" in pos_main.descuento_preview(3000, "monto", "3.000")[1]


def test_pantalla_cobra_con_descuento_en_caja_cliente(cliente):  # noqa: F811
    ps.create_product("Rubia", 3000, barcode="7801", stock=10)
    page = FakePage()
    pos_main.main(page)
    search = _search_input(page)
    search.value = "7801"
    asyncio.run(search.on_submit(None))
    # El descuento se pone en la tarjeta, antes de cobrar; en el cuadro
    # solo queda la linea resumen, sin controles editables.
    def recorrer(controles):
        for c in controles or []:
            yield c
            yield from recorrer(getattr(c, "controls", None))
            contenido = getattr(c, "content", None)
            if contenido is not None and not isinstance(contenido, str):
                yield from recorrer([contenido])

    chip = next(c for c in recorrer(page.controls)
                if getattr(getattr(c, "content", None), "value", None) == "Monto $")
    chip.on_click(None)
    valor = next(c for c in recorrer(page.controls)
                 if c.__class__.__name__ == "TextField" and c.label == "Monto ($)")
    valor.value = "500"
    valor.on_change(None)
    _cobrar_btn(page).on_click(None)
    dlg = _dialogs(page)[-1]
    metodo = next(c for c in dlg.content.controls if c.__class__.__name__ == "SelectorPagos")
    assert not [c for c in recorrer([dlg.content])
                if getattr(c, "label", None) in ("Descuento", "Valor", "Motivo (opcional)",
                                                 "PIN de administrador")]
    assert any("Descuento -$500" in c.value for c in recorrer([dlg.content])
               if isinstance(getattr(c, "value", None), str))
    recibido = dlg.content.controls[dlg.content.controls.index(metodo) + 1]
    recibido.value = "2.500"
    recibido.on_change(None)
    assert dlg.actions[1].disabled is False
    asyncio.run(dlg.actions[1].on_click(None))
    with db_manager.get_conn() as con:
        assert con.execute("SELECT subtotal, total, descuento FROM sales").fetchone() == (3000, 2500, 500)
