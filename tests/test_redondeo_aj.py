"""Fase AJ: redondeo legal del efectivo (a la decena, solo efectivo puro, despues del descuento)."""

import asyncio
import csv
import sqlite3
from datetime import date

import pytest

from core import config as core_config
from core import db_manager, licencia, turno_service
from core import dte_service as dte
from core import fiado_service as fs
from core import product_service as ps
from core import report_service as rs
from core import sales_service as ss
from core import ticket_service as ts
from flet_app import boletas as bol
from flet_app import main as pos_main
from flet_app.api_client import ApiClient, ApiError
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend, RemoteBackend
from flet_app.reportes_view import ReportesView
from flet_app.theme import get_theme
from tests.test_boleta_openfactura_aa import _posts, http  # noqa: F401  (OpenFactura falso)
from tests.test_flet_reportes_config import FakePage as ReportesPage
from tests.test_modo_cliente import FakePage, _cobrar_btn, _dialogs, _search_input, caja1, cliente  # noqa: F401
from tests.test_usuarios_w import _FlaskSession

HOY = date.today().isoformat()
TOKEN = "tok-aj"


def _ticket(lineas):
    """lineas: [(precio, qty, modo)] o ('comun', precio, qty)."""
    tid = ts.create_ticket()
    for i, ln in enumerate(lineas):
        if ln[0] == "comun":
            ts.add_common_item(tid, "Varios", ln[2], ln[1])
        else:
            precio, qty, modo = ln
            pid = ps.create_product(f"P{i}-{precio}-{modo}-{tid}", precio, stock=10000, sale_mode=modo)
            ts.add_item(tid, pid, qty, precio)
    return tid


def _cobrar(lineas, metodo="efectivo", **kw):
    sale_id, _ = ss.cobrar_ticket(_ticket(lineas), pay_method=metodo, **kw)
    return sale_id


def _venta(sale_id):
    with db_manager.get_conn() as con:
        return con.execute("SELECT subtotal, descuento, redondeo, total FROM sales WHERE id=?",
                           (sale_id,)).fetchone()


def _items(sale_id):
    with db_manager.get_conn() as con:
        return [r[0] for r in con.execute("SELECT id FROM sale_items WHERE sale_id=? ORDER BY id", (sale_id,))]


def _config_viejo_sin_redondeo(tmp_path, monkeypatch):
    """config.json de antes de sacar la opcion, con "ninguno": debe ignorarse."""
    import json
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    (tmp_path / "config.json").write_text(
        json.dumps(dict(core_config.DEFAULT_CONFIG, redondeo_efectivo="ninguno")), encoding="utf-8")


# ---------- regla ----------
@pytest.mark.parametrize("ultimo,ajuste", [(0, 0), (1, -1), (2, -2), (3, -3), (4, -4), (5, -5),
                                           (6, 4), (7, 3), (8, 2), (9, 1)])
def test_tabla_completa_0_a_9(ultimo, ajuste):
    total = 1930 + ultimo
    assert ss.redondeo_efectivo(total) == ajuste
    assert (total + ajuste) % 10 == 0


def test_ejemplos_del_enunciado(temp_db):
    for precio, esperado in ((1911, 1910), (1915, 1910), (1937, 1940), (1930, 1930)):
        assert _venta(_cobrar([(precio, 1, "unidad")]))[3] == esperado


def test_legal_siempre_config_viejo_ninguno_se_ignora(temp_db, tmp_path, monkeypatch):
    assert "redondeo_efectivo" not in core_config.DEFAULT_CONFIG
    _config_viejo_sin_redondeo(tmp_path, monkeypatch)
    assert "redondeo_efectivo" not in core_config.load_config()  # la clave vieja se descarta
    assert _venta(_cobrar([(1937, 1, "unidad")])) == (1937, 0, 3, 1940)  # redondea igual


def test_descuento_antes_del_redondeo(temp_db):
    sale_id = _cobrar([(2000, 1, "unidad")], descuento_tipo="monto", descuento_valor=63)
    assert _venta(sale_id) == (2000, 63, 3, 1940)  # 2000 - 63 = 1937 -> 1940
    sale_id = _cobrar([(1000, 3, "unidad")], descuento_tipo="porcentaje", descuento_valor=3)
    assert _venta(sale_id) == (3000, 90, 0, 2910)


@pytest.mark.parametrize("metodo", ["credito", "debito", "transferencia", "fiado", "mixto"])
def test_medios_que_no_redondean(temp_db, metodo):
    kw = {}
    if metodo == "fiado":
        kw["cliente_fiado_id"] = fs.create_cliente("Juana")
    if metodo == "mixto":
        kw["monto_efectivo"] = 1001
    assert _venta(_cobrar([(1937, 1, "unidad")], metodo, **kw))[2:] == (0, 1937)


def test_peso_y_producto_comun(temp_db):
    assert _venta(_cobrar([(1000, 333, "peso")])) == (333, 0, -3, 330)
    assert _venta(_cobrar([("comun", 1915, 1)])) == (1915, 0, -5, 1910)
    with db_manager.get_conn() as con:  # las lineas no cambian: el ajuste es de la cabecera
        assert sorted(r[0] for r in con.execute("SELECT line_total FROM sale_items")) == [333, 1915]


# ---------- caja, reportes, CSV ----------
def test_cierre_e_historial_usan_lo_cobrado(temp_db):
    turno = turno_service.get_open_turn(1, "Caja 1")["id"]
    _cobrar([(1911, 1, "unidad")])
    _cobrar([(1937, 1, "unidad")])
    _cobrar([(1937, 1, "unidad")], "debito")
    assert turno_service.get_expected_cash(turno) == 1910 + 1940
    cierre = turno_service.close_turn(turno, 3850, 1)
    assert (cierre["efectivo_esperado"], cierre["diferencia"], cierre["tarjeta"]) == (3850, 0, 1937)
    det = turno_service.detalle_turno(turno, 1)
    assert (det["esperado"], det["tarjeta"]) == (3850, 1937)
    assert next(t for t in turno_service.list_turns(HOY, HOY, 1) if t["id"] == turno)["esperado"] == 3850


def test_reportes_y_csv_sin_doble_conteo(temp_db, tmp_path):
    a = _cobrar([(1911, 1, "unidad")])
    b = _cobrar([(1937, 1, "unidad")])
    _cobrar([(1937, 1, "unidad")], "debito")
    s = rs.summary(HOY, HOY)
    cobrado = 1910 + 1940 + 1937
    assert (s["total"], s["profit"], s["efectivo"], s["tarjeta"], s["tickets"]) == (cobrado, cobrado, 3850, 1937, 3)
    assert s["avg_ticket"] == round(cobrado / 3)
    assert rs.daily_totals(HOY, HOY)[0]["total"] == cobrado
    assert sum(h["total"] for h in rs.hourly_totals(HOY)) == cobrado
    assert rs.monthly_totals(HOY, HOY)[0]["total"] == cobrado
    # Mas vendidos es por linea (documentado): sin el redondeo de la venta.
    assert sum(p["revenue"] for p in rs.top_products(HOY, HOY)) == 1911 + 1937 + 1937
    destino = tmp_path / "v.csv"
    ReportesView(ReportesPage(), get_theme("lila"))._save_csv_to(str(destino), HOY, HOY)
    filas = list(csv.reader(destino.read_text(encoding="utf-8-sig").splitlines()))
    assert sum(int(f[3]) for f in filas[1:]) == cobrado
    assert {(f[2], f[3]) for f in filas[1:]} >= {(str(a), "1910"), (str(b), "1940")}


# ---------- devoluciones y anulacion ----------
@pytest.mark.parametrize("precio,redondeo,esperados", [(637, -1, [637, 636, 637]), (979, 3, [980, 980, 980])])
def test_devolucion_por_partes_cierra_exacto(temp_db, precio, redondeo, esperados):
    sale_id = _cobrar([(precio, 3, "unidad")])
    subtotal, _, red, total = _venta(sale_id)
    assert red == redondeo and total == subtotal + redondeo
    (it,) = _items(sale_id)
    montos = [ss.devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo")["monto_total"]
              for _ in range(3)]
    assert montos == esperados and sum(montos) == total
    with db_manager.get_conn() as con:
        assert con.execute("SELECT SUM(redondeo) FROM devoluciones").fetchone()[0] == redondeo
        assert con.execute("SELECT SUM(monto) FROM devolucion_items").fetchone()[0] == subtotal
    s = rs.summary(HOY, HOY)
    assert (s["total"], s["profit"], s["efectivo"]) == (0, 0, 0)
    assert turno_service.get_expected_cash(turno_service.get_open_turn(1, "Caja 1")["id"]) == 0


def test_devolucion_varias_lineas_peso_y_descuento(temp_db):
    sale_id = _cobrar([(1000, 2, "unidad"), (1000, 337, "peso")], descuento_tipo="porcentaje", descuento_valor=7)
    subtotal, descuento, red, total = _venta(sale_id)
    assert red != 0 and total == subtotal - descuento + red and total % 10 == 0
    a, b = _items(sale_id)
    ss.devolver_venta(sale_id, [{"sale_item_id": a, "qty": 1}, {"sale_item_id": b, "qty": 100}], "efectivo")
    ss.devolver_venta(sale_id, [{"sale_item_id": b, "qty": 237}], "tarjeta")
    ss.devolver_venta(sale_id, [{"sale_item_id": a, "qty": 1}], "efectivo")
    with db_manager.get_conn() as con:
        assert con.execute("SELECT SUM(monto_total), SUM(redondeo) FROM devoluciones").fetchone() == (total, red)


def test_anulacion_no_deja_residuo(temp_db):
    turno = turno_service.get_open_turn(1, "Caja 1")["id"]
    for precio in (1911, 1937):
        ss.annul_sale(_cobrar([(precio, 1, "unidad")]))
    s = rs.summary(HOY, HOY)
    assert (s["total"], s["profit"], s["efectivo"]) == (0, 0, 0)
    assert turno_service.get_expected_cash(turno) == 0
    assert rs.daily_totals(HOY, HOY) == [] or rs.daily_totals(HOY, HOY)[0]["total"] == 0


# ---------- comprobante ----------
def test_comprobante_muestra_redondeo_con_signo_y_vuelto(temp_db):
    sube = bol.build_receipt(_cobrar([(1937, 1, "unidad")]), received=2000)
    assert (sube["subtotal"], sube["redondeo"], sube["total"], sube["change"]) == (1937, 3, 1940, 60)
    texto = bol.receipt_text(sube)
    assert "Redondeo" in texto and "+$3" in texto and "$1.940" in texto and "Subtotal" in texto
    baja = bol.receipt_text(bol.build_receipt(_cobrar([(1915, 1, "unidad")]), received=1910))
    assert "Redondeo" in baja and "-$5" in baja
    assert "Redondeo" not in bol.receipt_text(bol.build_receipt(_cobrar([(1930, 1, "unidad")])))
    assert "Redondeo" not in bol.receipt_text(bol.build_receipt(_cobrar([(1937, 1, "unidad")], "debito")))


def test_vista_previa_del_cobro():
    assert pos_main.cobro_preview(1937, "efectivo") == (3, 1940)
    assert pos_main.cobro_preview(1915, "efectivo") == (-5, 1910)
    for metodo in ("credito", "debito", "transferencia", "fiado", "mixto"):
        assert pos_main.cobro_preview(1937, metodo) == (0, 1937)


# ---------- DTE (proveedor falso) ----------
def test_dte_va_por_las_lineas_y_las_notas_suman_la_boleta(http):  # noqa: F811
    sale_id = _cobrar([(637, 3, "unidad")])
    dte.tras_cobro(sale_id)
    boleta = _posts(http)[-1][2]["dte"]
    assert sum(d["MontoItem"] for d in boleta["Detalle"]) == boleta["Encabezado"]["Totales"]["MntTotal"] == 1911
    assert dte.documento_de_venta(sale_id)["total"] == 1911  # sin el redondeo del pago (sin campo propio)
    (it,) = _items(sale_id)
    for _ in range(3):
        LocalBackend().devolver_venta(sale_id, [{"sale_item_id": it, "qty": 1}], "efectivo")
        nota = _posts(http)[-1][2]["dte"]
        assert nota["Encabezado"]["IdDoc"]["TipoDTE"] == 61
        assert sum(d["MontoItem"] for d in nota["Detalle"]) == nota["Encabezado"]["Totales"]["MntTotal"]
    with db_manager.get_conn() as con:
        assert con.execute("SELECT SUM(total) FROM dte_documentos WHERE tipo_dte=61").fetchone()[0] == 1911


# ---------- API, multicaja y paridad ----------
@pytest.fixture
def api(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    app = create_app()
    return ApiClient("http://caja1:8780", _FlaskSession(app.test_client()), token=TOKEN), app


def test_api_config_y_paridad_con_local(api):
    cliente, _ = api
    assert "redondeo_efectivo" not in cliente.config()  # ya no es configurable ni viaja por API
    remoto, _ = cliente.cobrar(_ticket([(1937, 1, "unidad")]), "efectivo", expected_total=1937)
    local, _ = LocalBackend().cobrar(_ticket([(1937, 1, "unidad")]), "efectivo", expected_total=1937)
    assert _venta(remoto) == _venta(local) == (1937, 0, 3, 1940)
    assert cliente.receipt(remoto)["redondeo"] == 3 and cliente.receipt(remoto)["total"] == 1940
    remota = RemoteBackend("http://caja1:8780", cliente._session, token=TOKEN)
    assert remota.receipt(remoto, received=2000)["change"] == 60
    tarjeta, _ = cliente.cobrar(_ticket([(1937, 1, "unidad")]), "debito", expected_total=1937)
    assert _venta(tarjeta)[2:] == (0, 1937)


def test_api_config_viejo_ninguno_igual_redondea(api):
    cliente, _ = api
    # Una Caja 1 con config.json viejo "ninguno": la clave se descarta al guardar y redondea igual.
    core_config.save_config(dict(core_config.load_config(), redondeo_efectivo="ninguno"))
    assert "redondeo_efectivo" not in cliente.config()
    remoto, _ = cliente.cobrar(_ticket([(1937, 1, "unidad")]), "efectivo", expected_total=1937)
    assert _venta(remoto)[2:] == (3, 1940)


def test_api_solo_lectura_bloquea(api):
    cliente, _ = api
    tid = _ticket([(1937, 1, "unidad")])
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(ApiError) as exc:
        cliente.cobrar(tid, "efectivo", expected_total=1937)
    assert exc.value.status == 403
    with db_manager.get_conn() as con:
        assert con.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 0


def test_pantalla_cobra_redondeado_en_caja_cliente(cliente):  # noqa: F811
    ps.create_product("Rubia", 1937, barcode="7801", stock=10)
    page = FakePage()
    pos_main.main(page)
    search = _search_input(page)
    search.value = "7801"
    asyncio.run(search.on_submit(None))
    _cobrar_btn(page).on_click(None)
    dlg = _dialogs(page)[-1]
    metodo = next(c for c in dlg.content.controls if c.__class__.__name__ == "SelectorPagos")
    assert dlg.content.controls[1].value == "$1.940"
    recibido = dlg.content.controls[dlg.content.controls.index(metodo) + 1]
    recibido.value = "1.940"  # justo lo redondeado alcanza
    recibido.on_change(None)
    assert dlg.actions[1].disabled is False
    asyncio.run(dlg.actions[1].on_click(None))
    with db_manager.get_conn() as con:
        assert con.execute("SELECT subtotal, redondeo, total FROM sales").fetchone() == (1937, 3, 1940)


# ---------- migracion ----------
def test_migracion_dos_veces_deja_lo_viejo_en_cero(tmp_path, monkeypatch):
    db = str(tmp_path / "vieja.db")
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE sales (id INTEGER PRIMARY KEY, datetime DATETIME, subtotal INTEGER NOT NULL, "
                "total INTEGER NOT NULL, pay_method TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pagada')")
    con.execute("INSERT INTO sales (subtotal, total, pay_method) VALUES (1937, 1937, 'efectivo')")
    con.commit()
    con.close()
    monkeypatch.setattr(db_manager, "DB_PATH", db)
    db_manager.bootstrap()
    db_manager.bootstrap()
    with db_manager.get_conn() as con:
        assert con.execute("SELECT total, redondeo FROM sales").fetchone() == (1937, 0)
        assert db_manager._column_exists(con, "devoluciones", "redondeo")
