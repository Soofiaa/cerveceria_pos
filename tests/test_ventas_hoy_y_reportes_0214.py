"""Reportes > Ventas siempre muestra el listado, POS abre las ventas de hoy y cobrar no deja avisos."""
import asyncio

import flet as ft
import pytest

from core import config as core_config
from core import product_service as ps
from core import sales_service as ss
from core import session
from core import ticket_service as ts
from core import user_service as us
from flet_app import main as pos_main
from flet_app.reportes_view import ReportesView
from flet_app.theme import get_theme
from tests.test_modo_cliente import FakePage, _dialogs, _search_input
from tests.test_rendimiento import _controles
from tests.test_venta_rapida_0213 import _cobrar_efectivo


def _vender(precio=1000, qty=2, nombre="Pan"):
    pid = ps.create_product(nombre, precio, stock=100)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, qty, precio)
    return pid, ss.cobrar_ticket(tid, "efectivo")[0]


def _textos(control):
    return " · ".join(str(c.value) for c in _controles(control) if isinstance(c, ft.Text) and c.value)


def _boton(control, texto):
    botones = (ft.FilledButton, ft.OutlinedButton, ft.TextButton)
    return next(c for c in _controles(control) if isinstance(c, botones) and c.content == texto)


# ---------- Reportes > Ventas ----------
@pytest.fixture
def vista(temp_db):
    _vender()
    v = ReportesView(FakePage(), get_theme("lila"))
    v.load_data()
    return v


def test_resumen_es_la_primera_subseccion_y_lleva_los_cuadros(vista):
    assert [b.content for b in vista.btn_secciones.values()][:2] == ["Resumen", "Ventas"]
    assert vista.resumen_box.visible and not vista.ventas_box.visible
    textos = _textos(vista.resumen_box)
    for titulo in ("TOTAL VENDIDO", "N° DE VENTAS", "TICKET PROMEDIO", "GANANCIA", "MARGEN"):
        assert titulo in textos
    assert vista.top_table in list(_controles(vista.resumen_box))


def test_ventas_es_solo_el_listado_y_ocupa_todo(vista):
    """Con cuadros y mas vendidos encima, a 1366x768 el listado quedaba con alto cero."""
    vista.btn_secciones["ventas"].on_click(None)
    assert vista.ventas_box.visible and not vista.resumen_box.visible
    (lista,) = vista.ventas_box.controls
    assert vista.ventas_box.expand and lista.expand and lista.scroll == ft.ScrollMode.AUTO
    # Envuelta en fila con scroll horizontal (auditoría 0.2.22).
    assert lista.controls[0].controls == [vista.sales_table]
    assert lista.controls[0].scroll == ft.ScrollMode.AUTO
    fila = vista.sales_table.rows[0].cells[3].content
    assert [b.content for b in fila.controls] == ["Anular", "Devolver"]


def test_los_avisos_vacios_no_ocupan_una_linea(vista):
    assert vista.msg.value == "" and vista.msg.visible is False
    vista.in_desde.value = "99-99-2026"
    vista.load_data()
    assert vista.msg.visible is True and "no es válida" in vista.msg.value


def test_la_columna_boleta_solo_sale_si_hay_boletas(vista, monkeypatch):
    titulos = lambda: [c.label.value for c in vista.sales_table.columns]  # noqa: E731
    assert "Boleta" not in titulos()
    ventas = vista.backend.report_sales
    monkeypatch.setattr(vista.backend, "report_sales",
                        lambda a, b: [dict(v, dte_estado="emitida") for v in ventas(a, b)])
    vista.load_data()
    assert "Boleta" in titulos()
    assert all(len(r.cells) == len(titulos()) for r in vista.sales_table.rows)


# ---------- POS: ventas de hoy ----------
@pytest.fixture
def pos(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    page = FakePage()
    return page


def _abrir_ventas_hoy(page):
    _boton(page.controls, "Ventas de hoy").on_click(None)
    return _dialogs(page)[-1]


def test_pos_ventas_de_hoy_lista_y_anula_entera(pos):
    pid, sale_id = _vender()
    pos_main.main(pos)
    dlg = _abrir_ventas_hoy(pos)
    assert "$2.000" in _textos(dlg)
    _boton(dlg, "Anular").on_click(None)
    confirmar = _dialogs(pos)[-1]
    assert f"#{sale_id}" in confirmar.title.value
    next(a for a in confirmar.actions if a.content == "Anular").on_click(None)
    assert ps.get_product(pid)["stock"] == 100
    assert "Anulada" in _textos(dlg)  # el listado queda al dia sin cerrarlo
    assert "Hoy: $0" in _textos(pos.controls)


def test_pos_ventas_de_hoy_devuelve_una_parte(pos):
    pid, _sale = _vender()
    pos_main.main(pos)
    dlg = _abrir_ventas_hoy(pos)
    _boton(dlg, "Devolver").on_click(None)
    dev = _dialogs(pos)[-1]
    next(c for c in _controles(dev) if isinstance(c, ft.TextField) and c.label == "Cantidad").value = "1"
    next(a for a in dev.actions if a.content == "Devolver").on_click(None)
    assert ps.get_product(pid)["stock"] == 99
    assert "Hoy: $1.000" in _textos(pos.controls)


def test_pos_ventas_de_hoy_no_mezcla_otros_dias(pos):
    from core import db_manager
    _vender()
    with db_manager.get_conn() as con:
        con.execute("UPDATE sales SET created_at = '2020-01-01 10:00:00'")
        con.commit()
    pos_main.main(pos)
    assert "Todavía no hay ventas hoy" in _textos(_abrir_ventas_hoy(pos))


def test_cajero_no_ve_ventas_de_hoy(pos):
    cajero = us.create_user("Caje", "cajero", "1357")
    session.iniciar({"id": cajero, "nombre": "Caje", "rol": "cajero", "activo": 1})
    try:
        pos_main.main(pos)
        assert _boton(pos.controls, "Ventas de hoy").visible is False
    finally:
        session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})


# ---------- POS: sin aviso de venta cobrada ----------
def test_cobrar_no_deja_aviso_y_el_vuelto_sigue_en_ultimo_comprobante(pos):
    ps.create_product("Rubia", 1500, barcode="7801", stock=10)
    pos_main.main(pos)
    buscador = _search_input(pos)
    buscador.value = "7801"
    asyncio.run(buscador.on_submit(None))
    _cobrar_efectivo(pos)
    assert _dialogs(pos) == [] and "cobrada" not in _textos(pos.controls)
    _boton(pos.controls, "Último comprobante").on_click(None)
    assert "Venta 1 cobrada. Vuelto: $3.500" in _textos(_dialogs(pos)[-1])
