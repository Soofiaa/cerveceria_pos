"""0.2.20: «Consultar precio» — ver cuánto cuesta sin agregar al ticket ni modificar nada.

Sofia (2026-12-25): una forma de ver los precios actuales como consulta rápida,
aparte de la corrección del comprobante. El buscador del POS ya muestra precios,
pero tocar/Enter agrega al ticket; esta consulta es solo lectura.
"""
import asyncio
import types

import flet as ft
import pytest

from core import category_service as cats
from core import db_manager
from core import product_service as ps
from flet_app import main as app
from flet_app.main import atajo_accion, consultar_precio_buscar, consultar_precio_detalle
from tests.test_flet_reportes_config import FakePage
from tests.test_modo_cliente import _search_input
from tests.test_respuesta_perdida_ui import _abiertos, _boton, _campo, _texto, _todos


@pytest.fixture
def pos(temp_db):
    cat = cats.create_category("Bebidas")
    ps.create_product("Coca Cola 3 L", 3300, barcode="7801001", stock=12, category_id=cat)
    ps.create_product("Coca Cola Zero 3 L", 3400, barcode="7801002", stock=3, category_id=cat)
    ps.create_product("Pan amasado", 2400, barcode="PAN1", stock=5000, sale_mode="peso")
    page = FakePage()
    app.main(page)
    yield page
    app.apply_palette("lila")


def _abrir(page):
    _boton(page.controls, "Consultar precio").on_click(None)
    (dlg,) = _abiertos(page)
    return dlg


def _campo_consulta(dlg):
    return _campo(dlg, "Buscar por nombre o código")


def _estado_db():
    with db_manager.get_conn() as con:
        productos = con.execute(
            "SELECT id, name, sale_price, stock FROM products ORDER BY id").fetchall()
        items = con.execute("SELECT COUNT(*) FROM open_ticket_items").fetchone()[0]
        ventas = con.execute("SELECT COUNT(*) FROM sales").fetchone()[0]
    return productos, items, ventas


def test_atajo_f6_abre_la_consulta_solo_en_pos():
    assert atajo_accion("F6") == "consultar_precio"
    assert atajo_accion("F6", vista="productos") is None
    assert atajo_accion("F6", dialogo_abierto=True) is None


def test_buscar_por_nombre_muestra_resultados_sin_agregar(pos):
    antes = _estado_db()
    dlg = _abrir(pos)
    campo = _campo_consulta(dlg)
    campo.value = "coca"
    campo.on_change(None)
    texto = _texto(dlg)
    assert "Coca Cola 3 L" in texto and "$3.300" in texto
    assert "Coca Cola Zero 3 L" in texto and "$3.400" in texto
    assert _estado_db() == antes


def test_elegir_resultado_muestra_precio_grande_y_datos(pos):
    dlg = _abrir(pos)
    campo = _campo_consulta(dlg)
    campo.value = "coca cola 3"
    campo.on_change(None)
    fila = next(c for c in _todos(dlg) if isinstance(c, ft.Container) and c.on_click
                and "Coca Cola 3 L" in _texto(c) and "Zero" not in _texto(c))
    fila.on_click(None)
    texto = _texto(dlg)
    assert "$3.300" in texto and "Cód. 7801001" in texto
    assert "Bebidas" in texto and "Stock 12" in texto
    grande = [t for t in _todos(dlg) if isinstance(t, ft.Text) and t.value == "$3.300"]
    assert grande and max(t.size or 0 for t in grande) >= 40


def test_escanear_codigo_muestra_el_precio_al_tiro(pos):
    antes = _estado_db()
    dlg = _abrir(pos)
    campo = _campo_consulta(dlg)
    campo.value = "7801002"
    asyncio.run(campo.on_submit(None))
    texto = _texto(dlg)
    assert "Coca Cola Zero 3 L" in texto and "$3.400" in texto
    assert _estado_db() == antes


def test_producto_por_peso_muestra_precio_por_kilo(pos):
    dlg = _abrir(pos)
    campo = _campo_consulta(dlg)
    campo.value = "PAN1"
    asyncio.run(campo.on_submit(None))
    texto = _texto(dlg)
    assert "Pan amasado" in texto and "$2.400/kg" in texto and "Stock 5,000 kg" in texto


def test_sin_resultados_avisa_y_no_modifica(pos):
    antes = _estado_db()
    dlg = _abrir(pos)
    campo = _campo_consulta(dlg)
    campo.value = "no existe esto"
    campo.on_change(None)
    assert "Sin resultados" in _texto(dlg)
    campo.value = "999999"
    asyncio.run(campo.on_submit(None))
    assert "No encontrado" in _texto(dlg)
    assert _estado_db() == antes


def test_cerrar_vuelve_al_pos_sin_tocar_el_ticket(pos):
    # Hay una venta a medio armar: consultar no la toca.
    _search_input(pos).value = "7801001"
    asyncio.run(_search_input(pos).on_submit(None))
    antes = _estado_db()
    assert antes[1] == 1
    dlg = _abrir(pos)
    campo = _campo_consulta(dlg)
    campo.value = "7801002"
    asyncio.run(campo.on_submit(None))
    _boton(dlg, "Cerrar (Esc)").on_click(None)
    assert _abiertos(pos) == [] or not _abiertos(pos)[0].open
    assert _estado_db() == antes


def test_logica_de_busqueda_y_detalle(temp_db):
    cat = cats.create_category("Abarrotes")
    ps.create_product("Arroz 1 kg", 1290, barcode="ARR1", stock=8, category_id=cat)
    ps.create_product("Producto común", 100, barcode="COM1", stock=1)
    mostrados, total = consultar_precio_buscar("arroz")
    assert total == 1 and mostrados[0]["name"] == "Arroz 1 kg"
    assert consultar_precio_buscar("#arr1")[1] == 1  # código exacto sin mayúsculas
    assert consultar_precio_buscar("común") == ([], 0)  # el común no se consulta
    assert consultar_precio_buscar("") == ([], 0)
    d = consultar_precio_detalle(mostrados[0])
    assert d["precio"] == "$1.290" and d["codigo"] == "ARR1"
    assert d["categoria"] == "Abarrotes" and d["stock"] == "Stock 8"
