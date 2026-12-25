"""0.2.19: Reportes › Horas y días. Sofia pidio ver de un vistazo las horas punta y los dias fuertes."""
from datetime import date, timedelta

import flet as ft
import pytest

from core import config as core_config
from core import db_manager, session
from core import product_service as ps
from core import report_service as rs
from core import sales_service as ss
from core import ticket_service as ts
from core import user_service as us
from flet_app import horas_dias
from flet_app.api_client import ApiError, SinConexion
from flet_app.backend import LocalBackend
from flet_app.reportes_view import ReportesView
from flet_app.theme import THEMES, get_theme
from tests.test_modo_cliente import FakePage
from tests.test_rendimiento import _controles
from tests.test_vender_sin_caja1_0212 import b, prods, red  # noqa: F401

LUN = "2026-11-02"  # lunes


def _venta(cuando, monto=1000, **kw):
    pid = ps.create_product(f"P{cuando}{monto}", monto, stock=100)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 1, monto)
    sid = ss.cobrar_ticket(tid, kw.pop("medio", "debito"), **kw)[0]
    with db_manager.get_conn() as con:
        con.execute("UPDATE sales SET created_at=? WHERE id=?", (cuando, sid))
        con.commit()
    return sid


def _dia(n):
    return (date.fromisoformat(LUN) + timedelta(days=n)).isoformat()


def _horas(r):
    return {h["label"]: h["total"] for h in r["horas"] if h["total"]}


# ---------- calculo ----------
def test_suma_las_horas_de_todos_los_dias_del_rango(temp_db):
    _venta(f"{_dia(0)} 18:05:00", 1000)
    _venta(f"{_dia(1)} 18:59:59", 2000)
    _venta(f"{_dia(1)} 09:00:00", 500)
    _venta(f"{_dia(9)} 18:00:00", 9000)  # fuera
    r = rs.horas_y_dias(_dia(0), _dia(6))
    assert _horas(r) == {"18": 3000, "09": 500} and len(r["horas"]) == 24
    assert r["dias"] == [{"date": _dia(0), "total": 1000}, {"date": _dia(1), "total": 2500}]
    assert r["meses"] == [{"label": "2026-11", "total": 3500}]
    assert rs.hourly_totals(_dia(0))[18]["total"] == 1000  # un solo dia, como siempre


def test_cuadra_con_el_total_vendido(temp_db, tmp_path, monkeypatch):
    """Anuladas, propina, redondeo, devoluciones y depositos de envases: la misma plata que «Total vendido»."""
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, propina_enabled=True))
    _venta(f"{_dia(0)} 12:00:00", 5000, propina=500)
    ss.annul_sale(_venta(f"{_dia(0)} 13:00:00", 7000))
    _venta(f"{_dia(1)} 14:00:00", 1996, medio="efectivo")
    dev = _venta(f"{_dia(1)} 15:00:00", 3000)
    with db_manager.get_conn() as con:
        linea = con.execute("SELECT id FROM sale_items WHERE sale_id=?", (dev,)).fetchone()[0]
        con.execute("UPDATE sales SET total=total+800, deposito_envases=1000, devolucion_envases=200 WHERE id=1")
        con.commit()
    d = ss.devolver_venta(dev, [{"sale_item_id": linea, "qty": 1}], "tarjeta")
    with db_manager.get_conn() as con:
        con.execute("UPDATE devoluciones SET creado_en=? WHERE id=?", (f"{_dia(2)} 10:00:00", d["id"]))
        con.commit()
    r, total = rs.horas_y_dias(_dia(0), _dia(6)), rs.summary(_dia(0), _dia(6))["total"]
    assert total == 5000 + 2000
    for clave in ("horas", "dias", "meses"):
        assert sum(x["total"] for x in r[clave]) == total, clave


def test_solo_el_administrador(temp_db):
    cajero = us.create_user("Vale", "cajero")
    with pytest.raises(session.SinPermisoError):
        rs.horas_y_dias(LUN, LUN, user_id=cajero)
    session.iniciar(us.get_user(cajero))
    with pytest.raises(session.SinPermisoError):
        LocalBackend().report_horas_dias(LUN, LUN)


def test_caja_adicional_ve_lo_mismo_y_el_cajero_no(b, red, prods):  # noqa: F811
    _venta(f"{_dia(0)} 18:05:00", 1000)
    assert b.report_horas_dias(_dia(0), _dia(6)) == rs.horas_y_dias(_dia(0), _dia(6))
    with pytest.raises(ApiError) as exc:
        b.report_horas_dias("ayer", _dia(6))
    assert exc.value.status == 400
    session.iniciar(us.get_user(us.create_user("Vale", "cajero")))
    b.login("Vale", "")
    with pytest.raises(ApiError) as exc:
        b.report_horas_dias(_dia(0), _dia(6))
    assert exc.value.status == 403


# ---------- lectura ----------
def _r(horas=None, dias=None):
    horas, dias = horas or {}, dias or {}
    return {"horas": [{"label": f"{h:02d}", "total": horas.get(h, 0)} for h in range(24)],
            "dias": [{"date": d, "total": t} for d, t in sorted(dias.items())],
            "meses": [{"label": "2026-11", "total": sum(dias.values())}]}


def test_un_dia_solo_dice_la_hora_punta():
    a = horas_dias.analizar(_r({9: 500, 18: 1500}, {LUN: 2000}), LUN, LUN, hoy=LUN)
    assert a["frase"] == "Hora punta: de 18:00 a 19:00, con $1.500 (75% de lo vendido)."
    assert [f["texto"] for f in a["horas"]] == [f"{h:02d}:00" for h in range(9, 19)]  # sin horas muertas a los lados
    assert [f["texto"] for f in a["horas"] if f["punta"]] == ["18:00"]
    assert a["semana"] == [] and a["periodos"] == []


def test_una_semana_dice_el_dia_mas_fuerte_y_muestra_los_dias_sin_ventas():
    a = horas_dias.analizar(_r({18: 3000}, {_dia(0): 1000, _dia(5): 2000}), _dia(0), _dia(6), hoy=_dia(30))
    assert a["frase"].endswith("Día más fuerte: sábado 07-11-2026, con $2.000.")
    assert [(f["texto"], f["total"], f["punta"]) for f in a["periodos"]][:2] == [("Lun 02-11", 1000, False), ("Mar 03-11", 0, False)]
    assert len(a["periodos"]) == 7 and a["semana"] == []  # cada dia aparece una vez: no hay que promediar


def test_varias_semanas_compara_los_dias_por_su_promedio():
    """Tres lunes flojos suman mas que un sabado bueno: el dia fuerte es el sabado."""
    dias = {_dia(0): 1000, _dia(7): 1000, _dia(14): 1000, _dia(5): 2500}
    a = horas_dias.analizar(_r({18: 5500}, dias), _dia(0), _dia(14), hoy=_dia(30))
    assert a["frase"].endswith("Día más fuerte: sábado, con $2.500 en promedio.")
    assert [(f["texto"], f["total"]) for f in a["semana"]] == [
        ("Lunes", 1000), ("Martes", 0), ("Miércoles", 0), ("Jueves", 0), ("Viernes", 0), ("Sábado", 2500), ("Domingo", 0)]


def test_rango_largo_va_por_mes_y_no_inventa_dias_futuros():
    a = horas_dias.analizar(_r({18: 1000}, {LUN: 1000}), "2026-09-01", "2026-12-31", hoy=_dia(30))
    assert a["titulo_periodos"] == "Por mes" and [f["texto"] for f in a["periodos"]] == ["Nov 2026"]
    a = horas_dias.analizar(_r({18: 1000}, {LUN: 1000}), LUN, _dia(20), hoy=_dia(2))
    assert len(a["periodos"]) == 3


def test_sin_ventas_o_solo_devoluciones_no_inventa_una_hora_punta():
    assert horas_dias.analizar(_r(), LUN, _dia(6), hoy=LUN)["frase"] == ""
    a = horas_dias.analizar(_r({10: -1000}, {LUN: -1000}), LUN, LUN, hoy=LUN)
    assert a["frase"] == "" and a["horas"] == [{"texto": "10:00", "total": -1000, "punta": False}]


# ---------- pantalla ----------
def _luz(color):
    canales = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b_ = (c / 12.92 if c <= .03928 else ((c + .055) / 1.055) ** 2.4 for c in canales)
    return .2126 * r + .7152 * g + .0722 * b_


def _contrast(a, z):
    a, z = sorted((_luz(a), _luz(z)))
    return (z + .05) / (a + .05)


def _textos(c):
    return " · ".join(str(x.value) for x in _controles(c) if isinstance(x, ft.Text) and x.value)


def _vista(backend=None, desde="01-11-2026", hasta="30-11-2026"):
    v = ReportesView(FakePage(), get_theme("lila"), backend)
    v.in_desde.value, v.in_hasta.value = desde, hasta
    v.load_data()
    return v


def test_pantalla_sigue_el_filtro_de_fechas(temp_db):
    _venta(f"{_dia(5)} 18:05:00", 1500)
    v = _vista()
    assert v.btn_secciones["horas"].content == "Horas y días" and not v.horas_box.visible
    v._mostrar_seccion("horas")
    assert v.horas_box.visible and not v.resumen_box.visible
    assert "de 18:00 a 19:00, con $1.500" in _textos(v.horas_box) and "Sábado" in _textos(v.horas_box)
    v.in_desde.value = v.in_hasta.value = "01-12-2026"
    v.load_data()
    assert "$1.500" not in _textos(v.horas_box) and "No hay ventas" in _textos(v)
    v.in_desde.value = "x"
    v.load_data()
    assert _textos(v.horas_box) == ""


def test_solo_se_calcula_al_abrirla(temp_db, monkeypatch):
    veces = []
    monkeypatch.setattr(LocalBackend, "report_horas_dias", lambda self, a, z: veces.append((a, z)) or _r())
    v = _vista()
    assert veces == []
    v._mostrar_seccion("horas")
    v._mostrar_seccion("ventas")
    v._mostrar_seccion("horas")
    assert veces == [("2026-11-01", "2026-11-30")]  # ya estaba leido


@pytest.mark.parametrize("error,texto", [(SinConexion("x"), "Sin conexión"), (ApiError("x", 404), "Actualiza Mi POS en la Caja 1"),
                                         (ApiError("x", 500), "No se pudo leer")])
def test_si_la_caja1_no_responde_se_dice(temp_db, monkeypatch, error, texto):
    def falla(self, a, z):
        raise error
    monkeypatch.setattr(LocalBackend, "report_horas_dias", falla)
    v = _vista()
    v._mostrar_seccion("horas")
    assert texto in _textos(v.horas_box)
    monkeypatch.setattr(LocalBackend, "report_horas_dias", lambda self, a, z: _r({18: 10}, {LUN: 10}))
    v._mostrar_seccion("horas")  # al volver a tocarla se intenta otra vez
    assert "18:00 a 19:00" in _textos(v.horas_box)


@pytest.mark.parametrize("tema", THEMES)
def test_la_mas_fuerte_se_distingue_en_todos_los_temas(temp_db, tema):
    _venta(f"{_dia(5)} 18:05:00", 1500)
    _venta(f"{_dia(5)} 17:05:00", 500)
    v = _vista()
    v._mostrar_seccion("horas")
    c = get_theme(tema)
    v.apply_colors(c)  # cambiar de tema con la seccion abierta la repinta
    def color(hora):
        fila = next(f for f in _controles(v.horas_box) if isinstance(f, ft.Row) and getattr(f.controls[0], "value", "") == hora)
        return next(x.bgcolor for x in _controles(fila) if isinstance(x, ft.Container) and x.data == "barra")
    fuerte, otra = color("18:00"), color("17:00")
    assert {fuerte, otra} == {c["primary"], c["accent"]}
    assert _contrast(fuerte, c["surface"]) > _contrast(otra, c["surface"])  # tambien en los temas oscuros
    texto = next(x for x in _controles(v.horas_box) if isinstance(x, ft.Text) and x.value == "18:00")
    assert texto.weight == ft.FontWeight.BOLD  # no solo por color
