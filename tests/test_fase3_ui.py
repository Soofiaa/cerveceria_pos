"""QA 0.2.8 fase 3, pantallas: subcuenta con respuesta perdida, confirmar la fecha, buscador de packs,
busqueda sin tildes en Etiquetas, licencia vencida y manual."""

import asyncio
import inspect
import json

import flet as ft
import pytest

from core import config as core_config
from core import licencia
from core import product_service as ps
from core import session
from core import ticket_service as ts
from core import user_service as us
from flet_app import ayuda
from flet_app import main as pos_main
from flet_app.config_view import ConfigView
from flet_app.productos_view import ProductosView
from flet_app.theme import get_theme
from tests.test_dividir_am import _abrir_dividir
from tests.test_fase3_servicios import FUTURO, HOY, _fechar, _licencia, _registros, _vence, lic, local  # noqa: F401
from tests.test_modo_cliente import FakePage, _cobrar_btn, _search_input
from tests.test_respuesta_perdida_ui import (TOKEN, _abiertos, _boton, _campo, _n, _producto, _q, _texto, _todos,
                                             red, remota)  # noqa: F401


def _correr(r):
    return asyncio.run(r) if inspect.isawaitable(r) else r


# ---------- 1. subcuenta ----------
@pytest.fixture
def pos(red, remota, monkeypatch):  # noqa: F811
    """La caja adicional real, con 3 bebidas de $10.000 en el ticket."""
    pid = _producto()
    monkeypatch.setattr(pos_main, "backend", pos_main.backend)  # main() lo reemplaza: se repone al terminar
    monkeypatch.setattr(pos_main, "make_backend", lambda settings=None, session=None: remota)
    monkeypatch.setattr(pos_main, "get_caja_settings", lambda cfg=None: {
        "mode": "client", "server_url": "http://caja1:8780", "caja_number": 2, "caja_name": "Barra",
        "api_port": 8780, "api_token": TOKEN})
    page = FakePage()
    pos_main.main(page)
    buscador = _search_input(page)
    for _ in range(3):
        buscador.value = "Bebida"
        _correr(buscador.on_submit(None))
    (t,) = ts.list_open_tickets()
    return page, pid, t["id"]


def _abrir_subcuenta(page):
    dlg = _abrir_dividir(page)
    campo = _campo(dlg, "Cantidad")
    campo.value = "1"
    campo.on_change(None)
    _boton(dlg.content, "Cobrar subcuenta").on_click(None)
    cobro = _abiertos(page)[-1]
    metodo = next(c for c in cobro.content.controls if c.__class__.__name__ == "SelectorPagos")
    metodo.value = "debito"
    _correr(metodo.on_change(None))
    return cobro


def _pulsar(dlg, texto):
    _correr(_boton(dlg, texto).on_click(None))


def test_subcuenta_con_respuesta_perdida_se_reintenta_en_la_misma_ventana(red, pos):  # noqa: F811
    page, pid, tid = pos
    cobro = _abrir_subcuenta(page)
    red.perder = 1
    _pulsar(cobro, "Cobrar sin imprimir (F2)")
    assert cobro.open and "no se supo si" in _texto(cobro).lower() and "no se repite" in _texto(cobro)
    assert cobro.content.disabled is True   # reintentar manda exactamente lo mismo
    _pulsar(cobro, "Reintentar")
    assert not cobro.open and _q("SELECT total FROM sales") == [(10000,)]
    assert ts.list_items(tid)[0]["qty"] == 2 and ps.get_product(pid)["stock"] == 49
    from tests.test_venta_rapida_0213 import _ultimo
    assert _abiertos(page) == [] and "Venta 1 cobrada" in _ultimo(page)  # sin cuadro ni aviso
    # la siguiente persona paga lo mismo: subcuenta nueva
    _pulsar(_abrir_subcuenta(page), "Cobrar sin imprimir (F2)")
    assert _n("SELECT COUNT(*) FROM sales") == 2 and ts.list_items(tid)[0]["qty"] == 1


def test_subcuenta_sin_red_no_se_cobro_y_se_cobra_al_volver(red, pos):  # noqa: F811
    page, _pid, _tid = pos
    cobro = _abrir_subcuenta(page)
    red.caida = True
    _pulsar(cobro, "Cobrar sin imprimir (F2)")
    assert cobro.open and "la subcuenta no se cobró" in _texto(cobro)
    red.caida = False
    _pulsar(cobro, "Cobrar sin imprimir (F2)")
    assert not cobro.open and _n("SELECT COUNT(*) FROM sales") == 1


def test_subcuenta_perdida_y_despues_caida_sigue_siendo_dudosa(red, pos):  # noqa: F811
    page, _pid, _tid = pos
    cobro = _abrir_subcuenta(page)
    red.perder = 1
    _pulsar(cobro, "Cobrar sin imprimir (F2)")
    red.caida = True
    _pulsar(cobro, "Reintentar")
    assert cobro.open and "no se supo si" in _texto(cobro) and "no se cobró" not in _texto(cobro)
    red.caida = False
    _pulsar(cobro, "Reintentar")
    assert not cobro.open and _n("SELECT COUNT(*) FROM sales") == 1


def test_dividir_por_monto_con_respuesta_perdida_se_reintenta(red, pos):  # noqa: F811
    page, _pid, _tid = pos
    dlg = _abrir_dividir(page)
    _boton(dlg.content, "Partes iguales").on_click(None)
    red.perder = 1
    _pulsar(dlg, "Cobrar")
    assert dlg.open and "no se supo si" in _texto(dlg).lower()
    _pulsar(dlg, "Reintentar")
    assert not dlg.open and _q("SELECT total FROM sales") == [(30000,)]


def test_cobro_completo_con_respuesta_perdida_conserva_su_aviso(red, pos):  # noqa: F811
    page, _pid, _tid = pos
    _correr(_cobrar_btn(page).on_click(None))
    cobro = _abiertos(page)[-1]
    metodo = next(c for c in cobro.content.controls if c.__class__.__name__ == "SelectorPagos")
    metodo.value = "debito"
    _correr(metodo.on_change(None))
    red.perder = 1
    _pulsar(cobro, "Cobrar sin imprimir (F2)")
    assert not cobro.open and "antes de cobrar de nuevo" in _texto(_abiertos(page))
    assert _n("SELECT COUNT(*) FROM sales") == 1


# ---------- 2. confirmar la fecha ----------
def _banner(page):
    return page.controls[0].controls[-1]


def test_admin_confirma_la_fecha_desde_la_pantalla(local):  # noqa: F811
    page = FakePage()
    pos_main.main(page)
    b = _banner(page)
    assert b.visible and HOY.strftime("%d-%m-%Y") in _texto(b) and FUTURO.strftime("%d-%m-%Y") in _texto(b)
    _pulsar(b, "Confirmar la fecha")
    dlg = _abiertos(page)[-1]
    assert HOY.strftime("%d-%m-%Y") in _texto(dlg)
    _campo(dlg, "PIN").value = "0000"
    _pulsar(dlg, "La fecha es correcta")
    assert dlg.open and "PIN incorrecto" in _texto(dlg) and licencia.solo_lectura()
    _campo(dlg, "PIN").value = "1234"
    _pulsar(dlg, "La fecha es correcta")
    assert not dlg.open and not b.visible and not licencia.solo_lectura() and len(_registros(local)) == 1


def test_cajero_ve_que_hacer_pero_no_puede_confirmar(local):  # noqa: F811
    session.iniciar(us.authenticate("Caro"))
    page = FakePage()
    pos_main.main(page)
    _pulsar(_banner(page), "Confirmar la fecha")
    assert "administrador" in _texto(_abiertos(page)) and "Cambiar usuario" in _texto(_abiertos(page))
    assert not [c for c in _todos(_abiertos(page)) if isinstance(c, ft.TextField)] and licencia.solo_lectura()


def test_sin_problema_de_reloj_no_hay_boton(temp_db):
    page = FakePage()
    pos_main.main(page)
    assert _boton(_banner(page), "Confirmar la fecha").visible is False


def test_configuracion_muestra_la_ultima_confirmacion(local):  # noqa: F811
    licencia.decidir_modo_al_abrir()
    licencia.recuperar_reloj("1234")
    v = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None)
    assert "Sofia" in _texto(v.lic_info) and FUTURO.strftime("%d-%m-%Y") in _texto(v.lic_info)


def test_caja_adicional_vuelve_a_operar_cuando_la_caja_1_se_recupera(red, pos):  # noqa: F811
    page0, _pid, _tid = pos
    licencia.set_modo("solo_lectura", "La fecha de la Caja 1…")
    page = FakePage()
    pos_main.main(page)
    assert _banner(page).visible and not _boton(_banner(page), "Confirmar la fecha").visible  # es de la Caja 1
    licencia.set_modo("normal")
    _abrir_dividir(page)
    assert not _banner(page).visible


# ---------- 4. packs con catalogo grande ----------
@pytest.fixture
def catalogo(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    from core import db_manager
    with db_manager.get_conn() as con:
        con.executemany("INSERT INTO products (name, sale_price, barcode, stock) VALUES (?, 1000, ?, 10)",
                        [(f"Producto {n:04d}", f"78{n:06d}") for n in range(3519)])
        con.commit()
    return ps.create_product("Zumo de piña", 1500, barcode="7899999", stock=20)


def _editor(pid=None):
    page = FakePage()
    v = ProductosView(page, lambda: None)
    asyncio.run(v._open_dialog(pid))
    return page, _abiertos(page)[-1]


def _fila(dlg):
    dd = [c for c in _todos(dlg) if isinstance(c, ft.Dropdown) and c.label == "Producto"]
    bus = [c for c in _todos(dlg) if isinstance(c, ft.TextField) and str(c.label).startswith("Buscar por nombre o c")]
    return bus, dd


@pytest.mark.parametrize("busca", ["zumo de pina", "7899999"])
def test_armar_y_guardar_un_pack_con_un_componente_del_final_del_catalogo(catalogo, busca):
    page, dlg = _editor()
    f = dlg.content.controls
    f[0].value, f[2].value = "Pack zumo", "5000"
    pack = [c for c in _todos(dlg) if isinstance(c, ft.Row) and "Es pack" in _texto(c)][0].controls[0]
    pack.value = True
    pack.on_change(None)
    _boton(dlg, "Agregar componente").on_click(None)
    (bus,), (dd,) = _fila(dlg)
    assert len(dd.options) <= 31                      # nunca el catalogo entero
    bus.value = busca
    bus.on_change(None)
    assert [o.text for o in dd.options if o.key] == ["Zumo de piña"]
    bus.on_submit(None)                                # un solo resultado: Enter lo elige
    assert dd.value == str(catalogo)
    _campo(dlg, "Unidades o gramos").value = "4"
    _boton(dlg, "Guardar").on_click(None)
    pack_id = next(p["id"] for p in ps.list_products("Pack zumo"))
    assert [(c["componente_id"], c["qty"]) for c in ps.receta_de_pack(pack_id)] == [(catalogo, 4)]


def test_editar_un_pack_muestra_marcado_su_componente_y_buscar_no_lo_pierde(catalogo):
    pid = ps.create_product("Pack", 5000)
    ps.marcar_pack(pid, True)
    ps.crear_receta_pack(pid, [{"componente_id": catalogo, "qty": 6}])
    page, dlg = _editor(pid)
    (bus,), (dd,) = _fila(dlg)
    assert dd.value == str(catalogo) and "Zumo de piña" in [o.text for o in dd.options]
    bus.value = "Producto 0"
    bus.on_change(None)
    assert dd.value == str(catalogo) and "Zumo de piña" in [o.text for o in dd.options]
    assert len(dd.options) <= 32 and "más" in _texto(dlg)
    _boton(dlg, "Guardar").on_click(None)
    assert [(c["componente_id"], c["qty"]) for c in ps.receta_de_pack(pid)] == [(catalogo, 6)]


def test_el_buscador_de_componentes_no_ofrece_packs_ni_el_mismo_producto(catalogo):
    pid = ps.create_product("Zumo pack", 5000)
    ps.marcar_pack(pid, True)
    assert [p["name"] for p in ps.buscar_componentes("zumo")[0]] == ["Zumo de piña"]
    assert ps.buscar_componentes("zumo", excluir_id=catalogo) == ([], 0)
    filas, total = ps.buscar_componentes("producto")
    assert len(filas) == 30 and total == 3519


# ---------- 6. etiquetas ----------
def test_etiquetas_busca_sin_tildes(temp_db):
    ps.create_product("PIÑA EN TARRO", 1000)
    ps.create_product("Café", 1000)
    page = FakePage()
    v = ProductosView(page, lambda: None)
    v._open_etiquetas_dialog()
    dlg = _abiertos(page)[-1]
    bus = next(c for c in _todos(dlg) if isinstance(c, ft.TextField) and "uscar" in str(c.label))
    for q, si, no in (("pina", "PIÑA", "Café"), ("CAFE", "Café", "PIÑA")):
        bus.value = q
        bus.on_change(None)
        assert si in _texto(dlg) and no not in _texto(dlg)


# ---------- 7. licencia vencida ----------
def test_configuracion_avisa_que_la_vencida_no_se_guardo(temp_db, lic):  # noqa: F811
    avisos = []
    page = FakePage()
    v = ConfigView(page, get_theme("lila"), lambda n: None, lambda c: None, on_licencia_change=avisos.append)
    (lic / "vieja.json").write_text(json.dumps(_vence(-30)), encoding="utf-8")
    v.cargar_licencia(str(lic / "vieja.json"))
    assert "vencida" in v.lic_msg.value and "No se guardó" in v.lic_msg.value
    assert "anterior" in v.lic_msg.value and "válida y guardada" not in v.lic_msg.value and avisos == []
    v._pegar_licencia()
    dlg = _abiertos(page)[-1]
    _campo(dlg, "Contenido").value = json.dumps(_vence(-30))
    _pulsar(dlg, "Verificar y guardar")
    assert dlg.open and "vencida" in _texto(dlg) and "No se guardó" in _texto(dlg)


def test_la_que_entra_en_gracia_no_dice_valida_y_guardada(temp_db, lic):  # noqa: F811
    (lic / "licencia.json").unlink()
    v = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None)
    (lic / "g.json").write_text(json.dumps(_vence(-3)), encoding="utf-8")
    v.cargar_licencia(str(lic / "g.json"))
    assert "vencida" in v.lic_msg.value and "gracia" in v.lic_msg.value
    assert "válida y guardada" not in v.lic_msg.value


# ---------- 8. manual ----------
def _pagina(n):
    return " ".join(ayuda.TEXTO_PAGINAS[n - 1].split())


def test_manual_explica_que_numero_va_en_el_ajuste(temp_db):
    from core import compras_service as cs
    pid = _producto(stock=50)
    cs.ajustar_stock(pid, -38, "Conteo")          # el ejemplo del manual, contra la app real
    assert ps.get_product(pid)["stock"] == 12
    t = _pagina(16)
    assert "cantidad correcta" not in t
    assert "diferencia" in t and "50" in t and "12" in t and "-38" in t.replace("−", "-")
    assert any(p == 16 for _t, p in ayuda.buscar_paginas("diferencia"))


def test_manual_dice_cobrar_subcuenta_como_la_app():
    todo = " ".join(_pagina(n) for n in range(1, 26))
    assert "Cobrar esta parte" not in todo and "Cobrar subcuenta" in _pagina(10)
