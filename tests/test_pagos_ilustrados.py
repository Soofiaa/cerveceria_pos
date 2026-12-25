"""Metodos de pago ilustrados: tarjetas grandes en el dialogo Cobrar."""

import asyncio
import base64

import flet as ft

from core import config as core_config
from core import product_service as ps
from flet_app import main as pos_main
from flet_app import pagos_view
from flet_app.pagos_view import METODOS_COBRO, SelectorPagos, ilustracion_src
from flet_app.theme import get_theme

from tests.test_modo_cliente import FakePage, _cobrar_btn, _dialogs, _search_input, caja1, cliente  # noqa: F401

COLORES = get_theme("lila")


def _textos(control):
    vistos, pend = [], [control]
    while pend:
        c = pend.pop()
        if isinstance(c, ft.Text):
            vistos.append(c.value)
        for attr in ("controls", "content"):
            v = getattr(c, attr, None)
            if isinstance(v, list):
                pend.extend(v)
            elif v is not None:
                pend.append(v)
    return vistos


def test_las_seis_ilustraciones_existen_y_son_png():
    for valor, _etiqueta, _ayuda, asset, _icono in METODOS_COBRO:
        src = ilustracion_src(asset)
        assert src and src.startswith("data:image/png;base64,"), valor
        datos = base64.b64decode(src.split(",", 1)[1])
        assert datos[:8] == b"\x89PNG\r\n\x1a\n"


def test_tarjetas_con_etiqueta_sin_subtexto():
    selector = SelectorPagos(COLORES)
    assert list(selector.tarjetas) == [op[0] for op in METODOS_COBRO]
    textos = _textos(selector)
    for _valor, etiqueta, _ayuda, _asset, _icono in METODOS_COBRO:
        assert etiqueta in textos
    for subtexto in ("con vuelto", "tarjeta", "maquinita", "al celular",
                     "anotado", "efectivo + tarjeta"):
        assert subtexto not in textos


def test_seleccionar_cambia_valor_check_y_avisa():
    selector = SelectorPagos(COLORES)
    avisos = []
    selector.on_change = lambda e: avisos.append(selector.value)
    assert selector.seleccionar("debito") is True
    assert selector.value == "debito" and avisos == ["debito"]
    assert selector._checks["debito"].visible is True
    assert selector._checks["efectivo"].visible is False
    assert selector.tarjetas["debito"].border.top.width > \
        selector.tarjetas["efectivo"].border.top.width
    # Tocar la misma no vuelve a avisar.
    assert selector.seleccionar("debito") is False and avisos == ["debito"]
    # Cada tarjeta responde a su on_click, como en la app real: el
    # handler debe ser async def, no un lambda que devuelve corrutina.
    for valor in ("credito", "transferencia", "fiado", "mixto", "efectivo"):
        handler = selector.tarjetas[valor].on_click
        assert asyncio.iscoroutinefunction(handler)
        asyncio.run(handler(None))
        assert selector.value == valor


def test_deshabilitada_no_selecciona_y_se_ve_atenuada():
    selector = SelectorPagos(COLORES, deshabilitados={"credito", "fiado"})
    assert selector.seleccionar("credito") is False
    assert selector.value == "efectivo"
    assert selector.tarjetas["credito"].opacity < 1
    assert selector.tarjetas["credito"].on_click is None
    assert selector.tarjetas["efectivo"].opacity == 1


def test_sin_asset_cae_a_icono_y_sigue_funcionando(monkeypatch, tmp_path):
    monkeypatch.setattr(pagos_view, "_dir_pagos", lambda: str(tmp_path))
    monkeypatch.setattr(pagos_view, "_cache", {})
    assert ilustracion_src("efectivo") is None
    selector = SelectorPagos(COLORES)
    assert selector.seleccionar("mixto") is True
    assert selector.value == "mixto"
    assert "Mixto" in _textos(selector)


def test_asset_corrupto_no_rompe(monkeypatch, tmp_path):
    (tmp_path / "efectivo.png.b64").write_text("esto no es un png",
                                               encoding="ascii")
    monkeypatch.setattr(pagos_view, "_dir_pagos", lambda: str(tmp_path))
    monkeypatch.setattr(pagos_view, "_cache", {})
    assert ilustracion_src("efectivo") is None


def _abrir_cobro():
    ps.create_product("Rubia", 3000, barcode="7801", stock=10)
    page = FakePage()
    pos_main.main(page)
    search = _search_input(page)
    search.value = "7801"
    asyncio.run(search.on_submit(None))
    _cobrar_btn(page).on_click(None)
    dlg = _dialogs(page)[-1]
    metodo = next(c for c in dlg.content.controls
                  if isinstance(c, SelectorPagos))
    return dlg, metodo


def test_dialogo_cobrar_tocar_tarjeta_recalcula(cliente):  # noqa: F811
    dlg, metodo = _abrir_cobro()
    recibido = dlg.content.controls[dlg.content.controls.index(metodo) + 1]
    assert metodo.value == "efectivo" and recibido.visible is True
    assert dlg.actions[0].disabled is False  # 0.2.13: monto recibido opcional, vacio = pago justo
    # El handler debe ser async def: Flet no ejecuta una corrutina
    # devuelta por un lambda y el toque se perdia (efectivo fijo).
    assert asyncio.iscoroutinefunction(metodo.tarjetas["debito"].on_click)
    asyncio.run(metodo.tarjetas["debito"].on_click(None))
    assert metodo.value == "debito"
    assert recibido.visible is False
    assert dlg.actions[0].disabled is False


def test_dialogo_cobrar_sin_fiados_no_muestra_fiado(cliente):  # noqa: F811
    cfg = core_config.load_config()
    cfg["fiados_enabled"] = False
    core_config.save_config(cfg)
    _dlg, metodo = _abrir_cobro()
    assert "fiado" not in metodo.tarjetas
    assert list(metodo.tarjetas) == ["efectivo", "credito", "debito",
                                      "transferencia", "mixto"]
