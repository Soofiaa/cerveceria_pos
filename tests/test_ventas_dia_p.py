"""Tests de la Fase P: fechas en formato chileno, rangos rapidos e indicador de ventas del dia."""

import asyncio
import types
from datetime import date, timedelta

import flet as ft
import pytest

from core import db_manager
from core import product_service as ps
from core.utils_format import fmt_fecha, fmt_fecha_hora
from flet_app import main as pos_main
from flet_app.api_client import SinConexion
from flet_app.reportes_view import ReportesView
from flet_app.theme import get_theme


class FakePage:
    def __init__(self):
        self.controls, self.overlay = [], []
        self.bgcolor = self.title = ""
        self.window = types.SimpleNamespace(width=1280, height=720, min_width=1000, min_height=650,
                                            maximized=False)
        self.updates = 0

    def add(self, *c):
        self.controls.extend(c)

    def update(self):
        self.updates += 1


# ---------- fmt_fecha / fmt_fecha_hora ----------
def test_fmt_fecha_con_fecha_sola():
    assert fmt_fecha("2026-11-29") == "29-11-2026"
    assert fmt_fecha_hora("2026-11-29") == "29-11-2026 00:00"


def test_fmt_fecha_con_datetime_con_segundos():
    assert fmt_fecha("2026-11-29 19:47:53") == "29-11-2026"
    assert fmt_fecha_hora("2026-11-29 19:47:53") == "29-11-2026 19:47"
    assert fmt_fecha_hora("2026-11-29T19:47:53") == "29-11-2026 19:47"


@pytest.mark.parametrize("vacio", [None, ""])
def test_fmt_fecha_vacio_da_cadena_vacia(vacio):
    assert fmt_fecha(vacio) == "" and fmt_fecha_hora(vacio) == ""


def test_fmt_fecha_ilegible_vuelve_tal_cual():
    assert fmt_fecha("ayer") == "ayer"
    assert fmt_fecha_hora("2026-13-45") == "2026-13-45"


# ---------- Reportes: entrada DD-MM-AAAA ----------
class BackendReportes:
    def __init__(self):
        self.rangos = []

    def report_summary(self, d1, d2):
        self.rangos.append((d1, d2))
        return {"total": 0, "tickets": 0, "avg_ticket": 0, "profit": 0}

    def report_sales(self, d1, d2):
        return []

    def report_top_products(self, d1, d2, limit=10):
        return []

    def report_envases(self, d1, d2):
        return []

    def report_borrados(self, d1, d2): return {"n": 0, "total": 0, "filas": []}

    def list_turns(self, d1, d2):
        return []

    def shopping_list(self, limit=None):
        return []


def _vista():
    backend = BackendReportes()
    return ReportesView(FakePage(), get_theme("lila"), backend=backend), backend


def test_reportes_convierte_la_entrada_chilena_a_iso_para_el_backend():
    view, backend = _vista()
    view.in_desde.value = "29-11-2026"
    view.in_hasta.value = "30-11-2026"
    view.load_data()
    assert backend.rangos == [("2026-11-29", "2026-11-30")]


def test_reportes_entrada_invalida_muestra_el_mensaje_en_formato_chileno():
    view, backend = _vista()
    view.in_desde.value = "2026-11-29"  # ISO ya no es el formato visible
    view.load_data()
    hoy = date.today().strftime("%d-%m-%Y")
    assert "Escr\u00edbela como DD-MM-AAAA, por ejemplo " + hoy in view.msg.value
    assert "AAAA-MM-DD" not in view.msg.value
    assert backend.rangos == []


def test_reportes_rotulos_en_formato_chileno():
    view, _ = _vista()
    assert view.in_desde.label == "Desde (DD-MM-AAAA)" and view.in_hasta.label == "Hasta (DD-MM-AAAA)"


# ---------- Reportes: rangos rapidos ----------
def _botones_rango(view):
    return view.btn_hoy, view.btn_7dias, view.btn_mes


def test_botones_de_rango_estan_junto_a_los_campos_de_fecha():
    view, _ = _vista()
    fila = view.controls[1]  # bajo las pestañas, en la misma linea que las fechas
    assert [b.content for b in fila.controls[:3]] == ["Hoy", "Últimos 7 días", "Este mes"]
    assert view.in_desde in fila.controls and view.in_hasta in fila.controls


@pytest.mark.parametrize("boton, esperado", [
    ("btn_hoy", lambda h: (h, h)),
    ("btn_7dias", lambda h: (h - timedelta(days=6), h)),
    ("btn_mes", lambda h: (h.replace(day=1), h)),
])
def test_boton_de_rango_fija_desde_hasta_y_recarga(boton, esperado):
    view, backend = _vista()
    view.in_desde.value = view.in_hasta.value = "01-01-2020"
    getattr(view, boton).on_click(None)
    d1, d2 = esperado(date.today())
    assert (view.in_desde.value, view.in_hasta.value) == (d1.strftime("%d-%m-%Y"), d2.strftime("%d-%m-%Y"))
    assert backend.rangos[-1] == (d1.strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d"))


# ---------- Indicador "Hoy" en la pantalla de venta ----------
class ResumenFalso:
    """Reemplaza report_summary del backend activo: summary fijo, o SinConexion."""

    def __init__(self, summary=None, falla=False):
        self.calls = 0
        self.summary = summary or {"total": 12500, "tickets": 3, "avg_ticket": 4166, "profit": 0}
        self.falla = falla

    def __call__(self, d1, d2):
        self.calls += 1
        if self.falla:
            raise SinConexion("sin red")
        return self.summary


def _abrir_pos(monkeypatch, tmp_path, resumen):
    from core import config as core_config
    from flet_app import backend as backend_mod

    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    local = backend_mod.LocalBackend()
    monkeypatch.setattr(local, "report_summary", resumen, raising=False)
    monkeypatch.setattr(pos_main, "make_backend", lambda settings=None, session=None: local)
    page = FakePage()
    pos_main.main(page)
    return page


def _area(page):
    return page.controls[0].controls[2].controls[1].content


def _hoy_lbl(page):
    cabecera = _area(page).controls[0].controls[1].content.controls[0].controls[0]
    return next(c for c in cabecera.controls if isinstance(c, ft.Text) and c.value.startswith("Hoy:"))


def test_indicador_del_dia_muestra_total_y_ventas(monkeypatch, temp_db, tmp_path):
    page = _abrir_pos(monkeypatch, tmp_path, ResumenFalso())
    assert _hoy_lbl(page).value == "Hoy: $12.500 \u00b7 3 ventas"


def test_indicador_sin_conexion_no_bloquea_la_venta(monkeypatch, temp_db, tmp_path):
    page = _abrir_pos(monkeypatch, tmp_path, ResumenFalso(falla=True))
    assert _hoy_lbl(page).value == "Hoy: sin conexi\u00f3n"


def test_indicador_se_vuelve_a_pedir_tras_un_cobro(monkeypatch, temp_db, tmp_path):
    ps.create_product("Rubia", 1500, barcode="7801", stock=10)
    resumen = ResumenFalso()
    page = _abrir_pos(monkeypatch, tmp_path, resumen)
    antes = resumen.calls

    buscador = _area(page).controls[0].controls[0].content.controls[0].controls[0]
    buscador.value = "7801"
    asyncio.run(buscador.on_submit(None))
    cobrar = _area(page).controls[1].controls[1]
    cobrar.on_click(None)
    dlg = [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open][-1]
    recibido = next(c for c in dlg.content.controls if isinstance(c, ft.TextField))
    recibido.value = "5000"
    recibido.on_change(None)
    asyncio.run(recibido.on_submit(None))

    assert ss_ventas() == 1                      # el cobro se hizo de verdad
    assert resumen.calls > antes                 # y el indicador se volvio a pedir


def ss_ventas():
    with db_manager.get_conn() as con:
        return con.execute("SELECT COUNT(*) FROM sales").fetchone()[0]
