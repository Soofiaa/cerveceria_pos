"""Formato de precios CLP: una sola función para mostrar y una para leer montos."""

import pytest

from core import session, turno_service
from core import product_service as ps
from core.utils_format import fmt_money, parse_money
from flet_app import turnos_view
from flet_app.main import parse_price
from flet_app.productos_view import ProductosView
from tests.test_flet_productos import FakePage


@pytest.mark.parametrize("valor, texto", [(0, "$0"), (500, "$500"), (1000, "$1.000"), (1234567, "$1.234.567")])
def test_formato_chileno(valor, texto):
    assert fmt_money(valor) == texto


@pytest.mark.parametrize("texto", ["1000", "1.000", "$1.000", " $1.000 "])
def test_parseo_de_las_tres_formas(texto):
    assert parse_money(texto) == 1000
    assert parse_price(texto) == 1000


@pytest.mark.parametrize("texto", ["", None, "abc", "10a"])
def test_parseo_invalido_es_none(texto):
    assert parse_money(texto) is None


@pytest.mark.parametrize("texto", ["1000", "1.000", "$1.000"])
def test_producto_guarda_el_mismo_valor_con_cualquier_forma(temp_db, texto):
    page = FakePage()
    view = ProductosView(page)
    import asyncio
    asyncio.run(view._open_dialog())
    fields = page.overlay[-1].content.controls
    # Fase AE: el selector "Se vende" es el campo 1; precios en 2 y 3.
    fields[0].value, fields[2].value, fields[3].value = "Rubia", texto, texto
    page.overlay[-1].actions[0].on_click(None)
    p = ps.find_product_by_exact_code_or_name("Rubia")
    assert (p["sale_price"], p["purchase_price"]) == (1000, 1000)


def test_editar_producto_muestra_precio_en_formato_y_lo_conserva(temp_db):
    import asyncio
    pid = ps.create_product("Rubia", 1234567, purchase_price=1000)
    page = FakePage()
    asyncio.run(ProductosView(page)._open_dialog(pid))
    dlg = page.overlay[-1]
    # Fase AE: el selector "Se vende" es el campo 1; precios en 2 y 3.
    assert (dlg.content.controls[2].value, dlg.content.controls[3].value) == ("$1.234.567", "$1.000")
    dlg.actions[0].on_click(None)
    assert ps.get_product(pid)["sale_price"] == 1234567


class _Page:
    def __init__(self):
        self.overlay = []

    def update(self):
        pass


def test_cierre_de_turno_acepta_formato_y_muestra_montos_chilenos(temp_db):
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})
    turno = turno_service.get_open_turn(1, "Caja 1")
    turno_service.close_turn(turno["id"], 0, 1)
    page = _Page()
    turnos_view.open_turn_dialog(page, lambda: None)
    page.overlay[-1].content.controls[1].value = "$1.500"
    page.overlay[-1].actions[-1].on_click(None)
    assert turno_service.get_open_turn(1, "Caja 1")["fondo_inicial"] == 1500

    turnos_view.close_turn_dialog(page, lambda: None)
    page.overlay[-1].content.controls[1].value = "1.000"
    page.overlay[-1].actions[1].on_click(None)
    textos = [c.value for c in page.overlay[-1].content.controls]
    assert textos[:2] == ["Efectivo esperado: $1.500", "Efectivo contado: $1.000"]
    assert textos[-1] == "Diferencia: -$500"
