"""0.2.9, pantallas: propina al dividir y con descuento, devolucion, modo local, cierre, reportes,
«Hoy» tras reconectar y resultado del ajuste de stock."""

import asyncio
import inspect

import flet as ft
import pytest

from core import config as core_config
from core import fiado_service as fs
from core import product_service as ps
from core import sales_service as ss
from flet_app import boletas as bol
from flet_app import main as pos_main
from flet_app import turnos_view
from flet_app.backend import LocalBackend
from flet_app.compras_view import ComprasView
from flet_app.config_view import ConfigView
from flet_app.reportes_view import ReportesView
from flet_app.theme import get_theme
from tests.test_chips_reconectar import _pos, _reintentar
from tests.test_descuento_visible import _chip
from tests.test_dividir_am import _abrir_dividir
from tests.test_medios_029_servicios import HOY, _n, _q, _vender, local  # noqa: F401
from tests.test_modo_cliente import FakePage, _cobrar_btn, _search_input, caja1, cliente  # noqa: F401
from tests.test_respuesta_perdida_ui import _abiertos, _boton, _campo, _texto, _todos
from tests.test_ventas_dia_p import _hoy_lbl


def _correr(r):
    return asyncio.run(r) if inspect.isawaitable(r) else r


def _escribir(campo, valor):
    campo.value = valor
    campo.on_change(None)


def _abrir(monkeypatch, precio):
    core_config.save_config(dict(core_config.load_config(), pagina_inicial="productos"))  # parte en la venta
    monkeypatch.setattr(pos_main, "backend", pos_main.backend)
    ps.create_product("Almuerzo", precio, barcode="7801", stock=50)
    page = FakePage()
    pos_main.main(page)
    buscador = _search_input(page)
    buscador.value = "7801"
    _correr(buscador.on_submit(None))
    return page


@pytest.fixture
def pos(local, monkeypatch):  # noqa: F811
    """Restoran con un almuerzo de $20.000 en el ticket."""
    return _abrir(monkeypatch, 20000)


# ---------- 1. dividir por monto ----------
def test_dividir_por_monto_tiene_propina_sugerida_y_la_cobra_con_su_medio(pos):
    _chip(pos, "10%").on_click(None)
    dlg = _abrir_dividir(pos)
    propina = _campo(dlg.content, "Propina")
    assert propina.visible and propina.value == "1800"
    assert "$19.800" in _texto(dlg.content) and "Propina $1.800" in _texto(dlg.content)
    assert propina.helper_max_lines >= 2  # en una linea se cortaba con «...»
    montos = [t for t in _todos(dlg.content) if getattr(t, "label", None) == "Monto"]
    _escribir(montos[0], "11.000")
    _escribir(montos[1], "8.800")
    medio = [t for t in _todos(dlg.content) if getattr(t, "label", None) == "Medio"][1]
    medio.value = "debito"
    medio.on_select(None)
    _correr(_boton(dlg.content, "Cobrar").on_click(None))
    assert _q("SELECT total, propina FROM sales") == [(19800, 1800)]
    assert _q("SELECT medio, monto, propina FROM venta_pagos ORDER BY orden") == \
        [("efectivo", 11000, 1000), ("debito", 8800, 800)]


def test_dividir_por_monto_la_propina_se_edita_y_el_total_la_sigue(pos):
    dlg = _abrir_dividir(pos)
    propina = _campo(dlg.content, "Propina")
    _escribir(propina, "0")
    _boton(dlg.content, "Partes iguales").on_click(None)
    montos = [t.value for t in _todos(dlg.content) if getattr(t, "label", None) == "Monto"]
    assert montos == ["$10.000", "$10.000"]
    _escribir(propina, "1000")
    assert "Faltan $1.000." in _texto(dlg.content) and _boton(dlg.content, "Cobrar").disabled


def test_dividir_por_monto_sin_propina_activada_no_muestra_el_campo(local, monkeypatch):  # noqa: F811
    core_config.save_config(dict(core_config.load_config(), propina_enabled=False))
    dlg = _abrir_dividir(_abrir(monkeypatch, 20000))
    assert not _campo(dlg.content, "Propina").visible and "$20.000" in _texto(dlg.content)


# ---------- 2. sugerida sobre el total con descuento ----------
def test_la_propina_sugerida_es_sobre_el_total_con_descuento(pos):
    _chip(pos, "10%").on_click(None)  # $20.000 - 10% = $18.000
    _correr(_cobrar_btn(pos).on_click(None))
    dlg = _abiertos(pos)[-1]
    assert _campo(dlg.content, "Propina").value == "1800"
    assert "$19.800" in _texto(dlg.content)


def test_la_propina_sugerida_sin_descuento_sigue_igual(pos):
    _correr(_cobrar_btn(pos).on_click(None))
    assert _campo(_abiertos(pos)[-1].content, "Propina").value == "2000"


# ---------- 3. devolucion ----------
def _reportes():
    page = FakePage()
    view = ReportesView(page, get_theme("lila"), LocalBackend())
    view.load_data()
    return page, view


def test_la_devolucion_avisa_la_propina_y_sugiere_el_medio_del_pago(local):  # noqa: F811
    sale_id = _vender(10000, "debito", propina=1000)
    page, view = _reportes()
    view._open_devolucion(sale_id)
    dlg = _abiertos(page)[-1]
    assert next(c for c in _todos(dlg.content) if isinstance(c, ft.RadioGroup)).value == "tarjeta"
    assert "propina de $1.000" in _texto(dlg.content)
    _campo(dlg.content, "Cantidad").value = "1"
    _boton(dlg, "Devolver").on_click(None)
    aviso = _texto(_abiertos(page)[-1])
    assert "Entregar $11.000 en tarjeta" in aviso and "$1.000 de propina" in aviso


# ---------- 4. modo local ----------
def test_en_modo_local_no_se_sugiere_propina_y_guardar_no_borra_el_interruptor(local, monkeypatch):  # noqa: F811
    monkeypatch.setattr(bol, "list_windows_printers", lambda: [])
    core_config.save_config(core_config.aplicar_modo(core_config.load_config(), "local"))
    page = _abrir(monkeypatch, 20000)
    _correr(_cobrar_btn(page).on_click(None))
    dlg = _abiertos(page)[-1]
    assert not _campo(dlg.content, "Propina").visible and "$20.000" in _texto(dlg.content)
    dlg.open = False
    assert not _campo(_abrir_dividir(page).content, "Propina").visible

    view = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None, backend=LocalBackend())
    assert view._save() is True
    assert core_config.load_config()["propina_enabled"] is True
    view.modo_btns["restoran"].on_click(None)
    assert view.propina_box.visible and view.sw_propina.value is True and core_config.propina_enabled()


# ---------- 6. cierre ----------
def test_el_resumen_del_cierre_muestra_cada_medio(local):  # noqa: F811
    cid = fs.create_cliente("Juana")
    _vender(5000, propina=500)
    _vender(7000, "debito")
    _vender(10000, "transferencia")
    _vender(6000, "fiado", cliente_fiado_id=cid)
    fs.registrar_abono(cid, 2000, "tarjeta")
    page = FakePage()
    turnos_view.close_turn_dialog(page, lambda: None)
    dlg = _abiertos(page)[-1]
    _campo(dlg.content, "Efectivo contado").value = "5500"
    _boton(dlg, "Cerrar Turno").on_click(None)
    lineas = [t.value for t in _todos(_abiertos(page)[-1].content) if isinstance(t, ft.Text)]
    assert "Efectivo esperado: $5.500" in lineas and "Diferencia: $0" in lineas
    assert "Tarjeta (aparte, no va en caja): $7.000" in lineas
    assert "Transferencia (aparte, no va en caja): $10.000" in lineas
    assert "Fiado (por cobrar): $6.000" in lineas
    assert "Abonos de fiado con tarjeta: $2.000" in lineas
    assert not [x for x in lineas if x.startswith("Abonos de fiado por transferencia")]
    assert "Propinas (ya incluidas arriba, no son venta): $500 · efectivo $500" in lineas

    page, view = _reportes()
    view._open_turno(_n("SELECT id FROM turnos"))
    texto = _texto(_abiertos(page)[-1].content)
    assert "Transferencia (aparte, no va en caja): $10.000" in texto and "(calculada)" not in texto


# ---------- 7. reportes ----------
def test_reportes_muestra_todos_los_medios_y_explica_la_diferencia(local):  # noqa: F811
    cid = fs.create_cliente("Juana")
    a = _vender(10000, propina=1000)
    _vender(3000, "transferencia")
    _vender(6000, "fiado", cliente_fiado_id=cid)
    _page, view = _reportes()
    assert view.txt_total.value == "$19.000"
    assert view.txt_medios.value == ("Efectivo: $11.000 · Tarjeta: $0 · Transferencia: $3.000 · Fiado: $6.000"
                                     " · Propinas: $1.000")
    assert view.txt_cuadre.value == "Cuadre: listado de ventas $20.000 = total vendido $19.000 + propinas $1.000"
    ss.devolver_venta(a, [{"sale_item_id": _n("SELECT id FROM sale_items WHERE sale_id=?", a), "qty": 1}], "efectivo")
    view.load_data()
    assert view.txt_cuadre.value == ("Cuadre: listado de ventas $20.000 - devoluciones $11.000 = "
                                     "total vendido $9.000")


def test_reportes_con_fecha_mala_no_deja_el_cuadre_anterior(local):  # noqa: F811
    _vender(10000, propina=1000)
    _page, view = _reportes()
    view.in_desde.value = "x"
    view.load_data()
    assert view.txt_medios.value == view.txt_cuadre.value == ""


# ---------- 8. «Hoy» al reconectar ----------
def test_hoy_vuelve_al_total_del_dia_tras_reintentar(cliente, monkeypatch):  # noqa: F811
    _vender(5000)
    page = FakePage()
    pos_main.main(page)
    assert _hoy_lbl(page).value == "Hoy: $5.000 · 1 venta"
    cliente.alive = False
    _pos(page)
    assert _hoy_lbl(page).value == "Hoy: sin conexión"
    cliente.alive = True
    _reintentar(page)
    assert _hoy_lbl(page).value == "Hoy: $5.000 · 1 venta"


# ---------- 9. ajuste ----------
def _ajuste(pid, boton):
    page = FakePage()
    view = ComprasView(page, get_theme("lila"), LocalBackend())
    view.show_kardex(pid)
    _boton(view.detalle, boton).on_click(None)
    return _abiertos(page)[-1]


def test_el_ajuste_muestra_en_vivo_como_quedara_el_stock(local):  # noqa: F811
    dlg = _ajuste(ps.create_product("Cerveza", 1000, stock=50), "Ajuste")
    qty = _campo(dlg.content, "Cantidad")
    assert qty.helper == "Ahora hay: 50" and qty.helper_max_lines >= 2  # el aviso no se corta
    _escribir(qty, "-38")
    assert qty.helper == "Quedará en: 12"
    _escribir(qty, "5")
    assert qty.helper == "Quedará en: 55"
    _escribir(qty, "-60")
    assert qty.helper == "Quedará en: -10. Ojo: el stock queda negativo."
    _escribir(qty, "-")
    assert qty.helper == "Ahora hay: 50"


def test_el_ajuste_por_peso_y_la_merma_tambien(local):  # noqa: F811
    pid = ps.create_product("Queso", 9990, stock=1500, sale_mode="peso")
    qty = _campo(_ajuste(pid, "Ajuste").content, "Peso")
    _escribir(qty, "-0,250")
    assert qty.helper == "Quedará en: 1,250 kg"
    merma = _campo(_ajuste(pid, "Merma").content, "Peso")
    _escribir(merma, "250")
    assert merma.helper == "Quedará en: 1,250 kg"
    _escribir(merma, "2000")
    assert merma.helper == "No alcanza: hay 1,500 kg."


# ---------- 5. el manual dice lo mismo que la app ----------
def test_el_manual_explica_la_propina_el_cierre_y_el_ajuste():
    from flet_app.ayuda import TEXTO_PAGINAS
    p7, p16, p17, p18 = (TEXTO_PAGINAS[n - 1] for n in (7, 16, 17, 18))
    assert "ya con descuento" in p7 and "sugiere $1.800" in p7 and "antes del TOTAL" in p7
    assert "Quedará en" in p16
    assert "propina completa" in p17 and "entregas $11.000" in p17
    assert "transferencia" in p18 and "Cuadre" in p18


# ---------- desde la caja adicional ----------
def _modo(modo):
    core_config.save_config(dict(core_config.aplicar_modo(core_config.load_config(), modo), propina_enabled=True,
                                 pagina_inicial="productos"))


def test_caja_adicional_divide_devuelve_e_informa_la_propina(cliente, monkeypatch):  # noqa: F811
    from flet_app.backend import RemoteBackend
    _modo("restoran")
    page = _abrir(monkeypatch, 20000)
    dlg = _abrir_dividir(page)
    assert _campo(dlg.content, "Propina").value == "2000"
    montos = [t for t in _todos(dlg.content) if getattr(t, "label", None) == "Monto"]
    _escribir(montos[0], "11.000")
    _escribir(montos[1], "11.000")
    medio = [t for t in _todos(dlg.content) if getattr(t, "label", None) == "Medio"][1]
    medio.value = "transferencia"
    medio.on_select(None)
    _correr(_boton(dlg.content, "Cobrar").on_click(None))
    assert _q("SELECT medio, monto, propina FROM venta_pagos ORDER BY orden") == \
        [("efectivo", 11000, 1000), ("transferencia", 11000, 1000)]
    remoto = pos_main.backend
    assert isinstance(remoto, RemoteBackend)
    resumen = remoto.report_summary(HOY, HOY)
    assert (resumen["total"], resumen["propinas"], resumen["transferencia"], resumen["listado"]) == \
        (20000, 2000, 11000, 22000)
    sale_id = _n("SELECT id FROM sales")
    linea = remoto.detalle_devolucion(sale_id)["lineas"][0]["id"]
    dev = remoto.devolver_venta(sale_id, [{"sale_item_id": linea, "qty": 1}], "efectivo")
    assert dev["reembolso"] == 22000 and dev["propina"] == 2000
    res = remoto.cerrar_turno(0)
    assert res["transferencia"] == 11000 and res["propinas"] == 0


def test_caja_adicional_con_la_caja_1_en_modo_local_no_sugiere_propina(cliente, monkeypatch):  # noqa: F811
    _modo("local")
    page = _abrir(monkeypatch, 20000)
    _correr(_cobrar_btn(page).on_click(None))
    assert not _campo(_abiertos(page)[-1].content, "Propina").visible
