"""POS sin categorías ni frecuentes (0.2.12) y caja adicional: «Reintentar» no necesita re-entrar."""

import asyncio

import flet as ft
import pytest

from core import category_service as cats
from core import config as core_config
from core import product_service as ps
from flet_app import main as pos_main
from flet_app.backend import LocalBackend

from tests.test_modo_cliente import FakePage, _badge, _conn_bar, _search_input, caja1, cliente  # noqa: F401
from tests.test_rendimiento import _controles, _pestana, _vender

AVISO = "Sin conexión con la Caja 1. Toca Reintentar arriba."


@pytest.fixture
def catalogo():
    for nombre, prod in (("Snacks", "Papas"), ("Bebidas", "Coca")):
        ps.create_product(prod, 1000, stock=5, category_id=cats.create_category(nombre))
    _vender(ps.find_product_by_exact_code_or_name("Coca")["id"], 1000)


def _abrir():
    page = FakePage()
    pos_main.main(page)
    return page


def _pos(page):
    asyncio.run(_pestana(page, "POS").on_click(None))


def _reintentar(page):
    r = next(c for c in _controles(page.controls) if getattr(c, "content", None) == "Reintentar").on_click(None)
    if asyncio.iscoroutine(r):
        asyncio.run(r)


def _tarjetas(page):
    caja = next(c for c in _controles(page.controls)
                if isinstance(c, ft.Container) and c.height == 196)
    lista = caja.content.controls[3]
    return [t.content.controls[-2].controls[0].value for t in lista.controls]


def _buscar(page, texto):
    campo = _search_input(page)
    campo.value = texto
    campo.on_change(None)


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


def test_el_pos_no_muestra_categorias_ni_frecuentes(temp_db, tmp_path, monkeypatch, catalogo):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    lecturas = []
    monkeypatch.setattr(LocalBackend, "list_categories", staticmethod(lambda: lecturas.append(1) or []))
    page = _abrir()
    assert not {"Todas", "Bebidas", "Snacks"} & set(_textos(page)) and lecturas == []
    assert "Frecuentes" not in _textos(page) and _tarjetas(page) == []
    assert page.updates == 2  # 0.2.10: el arranque no suma repintados


def test_reintentar_deja_buscar_sin_reentrar(cliente, catalogo):  # noqa: F811
    page = _abrir()
    cliente.alive = False
    _pos(page)
    _buscar(page, "Coca")
    assert AVISO in _textos(page) and _conn_bar(page).visible is True
    antes, overlay = sorted(_textos(page)), len(page.overlay)
    for _ in range(3):  # reintentar sin exito no cambia ni acumula nada
        _reintentar(page)
        assert sorted(_textos(page)) == antes and len(page.overlay) == overlay
    cliente.alive = True
    _reintentar(page)
    assert _tarjetas(page) == ["Coca"] and AVISO not in _textos(page)
    assert _conn_bar(page).visible is False and _badge(page).visible is False
