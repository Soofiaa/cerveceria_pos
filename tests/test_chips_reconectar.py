"""Caja adicional: al recuperar la conexión con «Reintentar», los chips vuelven sin re-entrar al POS."""

import asyncio

import flet as ft
import pytest

from core import category_service as cats
from core import product_service as ps
from flet_app import main as pos_main

from tests.test_chips_al_abrir import TODOS, _abrir, _chips, _fila, _tarjetas, _tocar, catalogo  # noqa: F401
from tests.test_modo_cliente import _badge, _conn_bar, caja1, cliente  # noqa: F401
from tests.test_rendimiento import _controles, _pestana, _vender

AVISO = "Sin conexión con la Caja 1. Toca Reintentar arriba."


def _pos(page):
    asyncio.run(_pestana(page, "POS").on_click(None))


def _reintentar(page):
    r = next(c for c in _controles(page.controls) if getattr(c, "content", None) == "Reintentar").on_click(None)
    if asyncio.iscoroutine(r):
        asyncio.run(r)


def _marcados(page):
    """Chips pintados como elegidos (el fondo del elegido es el color primario)."""
    return [c.content.value for c in _fila(page).controls
            if _fila(page).visible and c.bgcolor == pos_main.PRIMARY]


def _textos(page):
    """Textos que se ven (sin los de controles ocultos)."""
    vistos, pend = [], list(page.controls)
    while pend:
        c = pend.pop()
        if isinstance(c, (list, tuple)):
            pend.extend(c)
        elif isinstance(c, ft.BaseControl) and getattr(c, "visible", True) is not False:
            if isinstance(c, ft.Text) and c.value:
                vistos.append(c.value)
            pend.extend(getattr(c, a, None) for a in ("controls", "content", "rows", "cells"))
    return vistos


def _cortar_y_entrar(page, cliente):  # noqa: F811
    cliente.alive = False
    _pos(page)
    assert _chips(page) == [] and AVISO in _textos(page)


def test_reintentar_devuelve_los_chips_sin_reentrar(cliente, catalogo):  # noqa: F811
    _vender(ps.find_product_by_exact_code_or_name("Coca")["id"], 1000)
    page = _abrir()
    _cortar_y_entrar(page, cliente)
    cliente.alive = True
    _reintentar(page)
    assert _chips(page) == TODOS and _marcados(page) == ["Todas"]
    assert _tarjetas(page) == ["Coca"] and "Frecuentes" in _textos(page)
    assert AVISO not in _textos(page)
    assert _conn_bar(page).visible is False and _badge(page).visible is False


def test_reintento_fallido_mantiene_el_aviso_y_repetir_no_duplica(cliente, catalogo):  # noqa: F811
    page = _abrir()
    _cortar_y_entrar(page, cliente)
    antes, overlay = sorted(_textos(page)), len(page.overlay)
    for _ in range(3):
        _reintentar(page)
        assert _chips(page) == [] and sorted(_textos(page)) == antes
        assert _conn_bar(page).visible is True and len(page.overlay) == overlay
    cliente.alive = True
    for _ in range(3):
        _reintentar(page)
        assert _chips(page) == TODOS


def test_corte_sin_reentrar_conserva_los_chips(cliente, catalogo):  # noqa: F811
    """Los chips ya pintados no se tocan si el reintento falla."""
    page = _abrir()
    cliente.alive = False
    _reintentar(page)
    assert _chips(page) == TODOS and _conn_bar(page).visible is True


def test_categoria_elegida_se_conserva_marcada_y_filtrando(cliente, catalogo):  # noqa: F811
    page = _abrir()
    _tocar(page, "Bebidas")
    _cortar_y_entrar(page, cliente)
    cliente.alive = True
    _reintentar(page)
    assert _marcados(page) == ["Bebidas"] and _tarjetas(page) == ["Coca"]
    assert "Bebidas" in _textos(page) and "Frecuentes" not in _textos(page)


@pytest.mark.parametrize("cambio", ["borrada", "sin productos"])
def test_si_la_categoria_elegida_ya_no_tiene_chip_vuelve_a_todas(cliente, catalogo, cambio):  # noqa: F811
    """Durante el corte la Caja 1 la borró o la vació: nunca un filtro sin chip marcado."""
    coca = ps.find_product_by_exact_code_or_name("Coca")["id"]
    _vender(ps.find_product_by_exact_code_or_name("Papas")["id"], 1000)
    page = _abrir()
    _tocar(page, "Bebidas")
    _cortar_y_entrar(page, cliente)
    if cambio == "borrada":
        cats.delete_category(next(c["id"] for c in cats.list_categories() if c["name"] == "Bebidas"))
    else:
        ps.update_product(coca, category_id=None)
    cliente.alive = True
    _reintentar(page)
    assert _chips(page) == ["Todas", "Snacks"] and _marcados(page) == ["Todas"]
    assert _tarjetas(page) == ["Papas"] and "Frecuentes" in _textos(page)


def test_sin_categorias_reconectar_no_muestra_nada_nuevo(cliente):  # noqa: F811
    ps.create_product("Pan", 1000)
    page = _abrir()

    def textos():
        return sorted(t for t in _textos(page) if not t.startswith("Hoy: "))  # el resumen del día no es de este arreglo
    antes = textos()
    _cortar_y_entrar(page, cliente)
    cliente.alive = True
    _reintentar(page)
    assert _chips(page) == [] and textos() == antes
