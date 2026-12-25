"""0.2.13 punto 3: Reportes con subsecciones y detalle de cada venta.

Core (report_service.detalle_venta, solo admin), API (GET /api/sales/<id>/detalle)
y UI (ReportesView con FakePage). Base temporal (fixture temp_db, sesión admin).
"""

import asyncio

import flet as ft
import pytest

from core import config as core_config
from core import db_manager, session
from core import fiado_service as fs
from core import product_service as ps
from core import report_service as rs
from core import sales_service as ss
from core import ticket_service as ts
from core import user_service as us
from flet_app.api_server import create_app
from flet_app.reportes_view import ReportesView
from flet_app.theme import get_theme

_n = {"n": 0}


def _venta(precio=2500, qty=2, modo="unidad", **cobro):
    _n["n"] += 1
    pid = ps.create_product(f"Prod{_n['n']}", precio, purchase_price=1000,
                            stock=100000, sale_mode=modo)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, qty, precio)
    if "pagos" in cobro:
        sale_id, _ = ss.cobrar_por_monto(tid, cobro.pop("pagos"), **cobro)
    else:
        cobro.setdefault("pay_method", "efectivo")
        sale_id, _ = ss.cobrar_ticket(tid, **cobro)
    return sale_id


@pytest.fixture
def propina_on(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    cfg = core_config.aplicar_modo(dict(core_config.DEFAULT_CONFIG), "restoran")
    core_config.save_config(dict(cfg, propina_enabled=True))


class FakePage:
    def __init__(self):
        self.controls = []
        self.overlay = []
        self.updates = 0

    def update(self):
        self.updates += 1


def _textos(control):
    out = []
    if isinstance(control, ft.Text) and isinstance(control.value, str):
        out.append(control.value)
    for hijo in getattr(control, "controls", None) or []:
        out += _textos(hijo)
    contenido = getattr(control, "content", None)
    if contenido is not None and not isinstance(contenido, str):
        out += _textos(contenido)
    return out


def _etiqueta(btn):
    return btn.content if isinstance(btn.content, str) else getattr(btn, "text", None)


# ---------- core: detalle_venta ----------
def test_detalle_descuento_propina_y_vuelto_no_guardado(propina_on):
    sale_id = _venta(2500, 2, descuento_tipo="monto", descuento_valor=500,
                     descuento_motivo="Cliente frecuente", propina=300)
    d = rs.detalle_venta(sale_id)
    assert d["subtotal"] == 5000
    assert d["descuento"] == 500 and d["descuento_motivo"] == "Cliente frecuente"
    assert d["propina"] == 300 and d["total"] == 4800
    assert d["pay_method"] == "efectivo" and d["status"] == "pagada"
    # El recibido/vuelto no se guarda en la base: no se inventa.
    assert d["received"] is None and d["change"] is None
    assert d["recibido_registrado"] is False
    assert d["caja"] == "Caja 1" and d["user_nombre"] == "AdminTest"
    assert len(d["items"]) == 1
    item = d["items"][0]
    assert (item["qty"], item["unit_price"], item["line_total"]) == (2, 2500, 5000)
    assert "gain_per_unit" not in item and "purchase_price" not in item
    assert d["devoluciones"] == []


def test_detalle_peso(temp_db):
    sale_id = _venta(9990, 350, modo="peso")
    d = rs.detalle_venta(sale_id)
    item = d["items"][0]
    assert item["sale_mode"] == "peso" and item["qty"] == 350
    assert item["unit_price"] == 9990 and item["line_total"] == 3497


def test_detalle_mixto_y_dividido(temp_db):
    mixta = _venta(1500, 2, pay_method="mixto", monto_efectivo=1000)
    d = rs.detalle_venta(mixta)
    assert d["pay_method"] == "mixto"
    assert d["monto_efectivo"] == 1000 and d["monto_tarjeta"] == 2000

    dividida = _venta(1500, 2, pagos=[{"medio": "efectivo", "monto": 1000},
                                      {"medio": "credito", "monto": 2000}])
    d = rs.detalle_venta(dividida)
    assert d["pay_method"] == "dividido"
    assert [(p["orden"], p["medio"], p["monto"]) for p in d["pagos"]] == [
        (1, "efectivo", 1000), (2, "credito", 2000)]


def test_detalle_anulada_y_devolucion_asociada(temp_db):
    anulada = _venta(1000, 1)
    ss.annul_sale(anulada)
    d = rs.detalle_venta(anulada)
    assert d["status"] == "anulada" and d["annulled_at"]

    sale_id = _venta(1000, 3)
    linea = ss.detalle_devolucion(sale_id)["lineas"][0]
    ss.devolver_venta(sale_id, [{"sale_item_id": linea["id"], "qty": 1}],
                      "efectivo", "Producto dañado")
    d = rs.detalle_venta(sale_id)
    assert len(d["devoluciones"]) == 1
    dev = d["devoluciones"][0]
    assert dev["monto_total"] == 1000 and dev["medio"] == "efectivo"
    assert dev["motivo"] == "Producto dañado"
    assert dev["items"][0]["qty"] == 1 and dev["items"][0]["monto"] == 1000


def test_detalle_cliente_fiado(temp_db):
    cid = fs.create_cliente("Juana")
    sale_id = _venta(1000, 1, pay_method="fiado", cliente_fiado_id=cid)
    d = rs.detalle_venta(sale_id)
    assert d["pay_method"] == "fiado"
    assert d["cliente_fiado_id"] == cid and d["cliente_fiado_nombre"] == "Juana"


def test_detalle_boleta_dte_y_venta_inexistente(temp_db):
    sale_id = _venta(1000, 1)
    with db_manager.get_conn() as con:
        con.execute("INSERT INTO dte_documentos (sale_id, tipo_dte, folio, estado) "
                    "VALUES (?, 39, 123, 'emitida')", (sale_id,))
        con.commit()
    d = rs.detalle_venta(sale_id)
    assert d["dte_estado"] == "emitida" and d["dte_folio"] == 123
    with pytest.raises(ValueError, match="no existe"):
        rs.detalle_venta(999999)


def test_detalle_cajero_rechazado_en_core(temp_db):
    sale_id = _venta(1000, 1)
    cajero = us.create_user("Caje", "cajero", "1357")
    with pytest.raises(session.SinPermisoError):
        rs.detalle_venta(sale_id, user_id=cajero)
    session.iniciar({"id": cajero, "nombre": "Caje", "rol": "cajero", "activo": 1})
    try:
        with pytest.raises(session.SinPermisoError):
            rs.detalle_venta(sale_id)
    finally:
        session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})


# ---------- API ----------
def test_detalle_api_admin_ok_cajero_403_inexistente_404(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token="token-test"))
    sale_id = _venta(1000, 1)
    cajero = us.create_user("Caje", "cajero", "1357")
    client = create_app().test_client()
    headers = {"X-Caja-Token": "token-test"}

    r = client.get(f"/api/sales/{sale_id}/detalle", headers=headers)
    assert r.status_code == 200 and r.get_json()["id"] == sale_id

    r = client.get(f"/api/sales/{sale_id}/detalle",
                   headers={**headers, "X-User-Id": str(cajero)})
    assert r.status_code == 403

    r = client.get("/api/sales/999999/detalle", headers=headers)
    assert r.status_code == 404


# ---------- UI ----------
def test_ui_subsecciones_ventas_grande_y_envases_escondidos(temp_db):
    _venta(1000, 1)
    page = FakePage()
    view = ReportesView(page, get_theme("lila"))
    view.load_data()
    assert [_etiqueta(b) for b in view.btn_secciones.values()] == [
        "Resumen", "Ventas", "Horas y días", "Turnos", "Borrados", "Lista de compras", "Envases retornables"]
    # Resumen es la primera y la que se abre; el resto, en su subseccion.
    assert view.resumen_box.visible and view.ventas_box.expand and not view.ventas_box.visible
    assert not view.turnos_box.visible and not view.lista_compras_box.visible
    assert not view.envases_box.visible and not view.btn_secciones["envases"].visible

    view.btn_secciones["turnos"].on_click(None)
    assert view.turnos_box.visible and not view.resumen_box.visible
    view.btn_secciones["lista"].on_click(None)
    assert view.lista_compras_box.visible and not view.turnos_box.visible
    view.btn_secciones["ventas"].on_click(None)
    assert view.ventas_box.visible
    # Mas vendidos vive en Resumen: en Ventas le quitaba el alto al listado.
    # Envuelta en fila con scroll horizontal (auditoría 0.2.22).
    assert view.top_table in [c.controls[0].controls[0] for c in view.resumen_box.controls
                              if isinstance(c, ft.Column) and c.controls
                              and isinstance(c.controls[0], ft.Row)]


def test_ui_detalle_abre_dialogo_con_productos_y_comprobante(propina_on):
    sale_id = _venta(2500, 2, descuento_tipo="monto", descuento_valor=500,
                     descuento_motivo="Cliente frecuente", propina=300)
    page = FakePage()
    view = ReportesView(page, get_theme("lila"))
    view.load_data()
    detalle = view.sales_table.rows[0].cells[-1].content
    assert _etiqueta(detalle) == "Detalle"
    detalle.on_click(None)
    dlg = next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)
    textos = "\n".join(_textos(dlg.content))
    assert f"Venta #{sale_id}" == dlg.title.value
    assert "Prod" in textos and "$5.000" in textos
    assert "Descuento: -$500 (Cliente frecuente)" in textos
    assert "Propina: $300" in textos and "Total: $4.800" in textos
    assert "Recibido/vuelto: no registrado." in textos
    assert "Caja: Caja 1" in textos
    etiquetas = [_etiqueta(a) for a in dlg.actions]
    assert etiquetas == ["Imprimir comprobante", "Guardar comprobante",
                         "Anular", "Devolver", "Cerrar"]
    # Solo lectura: Anular/Devolver se apagan tambien en el detalle; imprimir no.
    view.set_read_only(True)
    por_etiqueta = {_etiqueta(a): a for a in dlg.actions}
    assert por_etiqueta["Anular"].disabled and por_etiqueta["Devolver"].disabled
    assert not por_etiqueta["Imprimir comprobante"].disabled
    assert not por_etiqueta["Guardar comprobante"].disabled


def test_ui_imprimir_falla_avisa_en_el_detalle(temp_db, monkeypatch):
    sale_id = _venta(1000, 1)
    page = FakePage()
    view = ReportesView(page, get_theme("lila"))
    view.load_data()
    view.sales_table.rows[0].cells[-1].content.on_click(None)

    def sin_impresora(_sale_id):
        raise RuntimeError("sin impresora")
    monkeypatch.setattr(view.backend, "receipt", sin_impresora)
    asyncio.run(view._print_detalle(sale_id))
    assert "No se pudo imprimir: sin impresora" in view._detalle_msg.value


def test_ui_guardar_comprobante_pdf(temp_db, tmp_path, monkeypatch):
    sale_id = _venta(1000, 1)
    page = FakePage()
    view = ReportesView(page, get_theme("lila"))
    view.load_data()
    view.sales_table.rows[0].cells[-1].content.on_click(None)
    destino = tmp_path / "comprobante.pdf"

    async def fake_save_file(**kwargs):
        assert kwargs["allowed_extensions"] == ["pdf"]
        return str(destino)
    monkeypatch.setattr(view.picker, "save_file", fake_save_file)
    asyncio.run(view._save_detalle_pdf(sale_id))
    assert destino.is_file() and destino.stat().st_size > 0
    assert "Comprobante guardado en" in view._detalle_msg.value
