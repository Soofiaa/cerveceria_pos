"""0.2.7: tandas de 50 en Productos y aviso de categoría vacía solo cuando corresponde."""

import asyncio

import flet as ft
import pytest

from core import config as core_config
from core import db_manager
from core import product_service as ps
from core.category_service import create_category
from flet_app import main as pos_main
from flet_app.productos_view import ProductosView

from tests.test_modo_cliente import FakePage, _search_input, caja1, cliente  # noqa: F401
from tests.test_rendimiento import _controles, _pestana, _vender

VACIA = "Esta categoría no tiene productos."


# ---------- Tandas de 50 ----------
@pytest.fixture
def vista(temp_db):
    """120 «Leche» en Lácteos, 50 «Pan» en Panadería y 1 «Producto común»: 171 en total."""
    lacteos, panaderia = create_category("Lácteos"), create_category("Panadería")
    with db_manager.get_conn() as con:
        con.executemany("INSERT INTO products(name, sale_price, category_id) VALUES (?, 1000, ?)",
                        [(f"Leche {i:03}", lacteos) for i in range(120)]
                        + [(f"Pan {i:03}", panaderia) for i in range(50)])
        con.commit()
    v = ProductosView(FakePage())
    v.load_data()
    return v


def _estado(v):
    return len(v.table.rows), v.count_lbl.value, v.btn_mostrar_mas.visible


def _mas(v):
    v.btn_mostrar_mas.on_click(None)
    return _estado(v)


def _chip(v, nombre):
    next(c for c in v.chips_categorias.controls if c.content.value == nombre).on_click(None)
    return _estado(v)


def test_tanda_inicial_de_50_y_mostrar_mas_suma_de_a_50(vista):
    assert _estado(vista) == (50, "Mostrando 50 de 171 producto(s).", True)
    assert _mas(vista) == (100, "Mostrando 100 de 171 producto(s).", True)
    assert _mas(vista) == (150, "Mostrando 150 de 171 producto(s).", True)
    assert _mas(vista) == (171, "Mostrando 171 de 171 producto(s).", False)
    nombres = [r.cells[0].content.value for r in vista.table.rows]
    assert len(set(nombres)) == 171  # ninguna fila repetida ni saltada entre tandas


def test_buscar_vuelve_a_la_primera_tanda(vista):
    _mas(vista)
    vista.search.value = "Leche"
    asyncio.run(vista._buscar_con_espera())
    assert _estado(vista) == (50, "Mostrando 50 de 120 producto(s).", True)
    assert _mas(vista) == (100, "Mostrando 100 de 120 producto(s).", True)
    assert _mas(vista) == (120, "Mostrando 120 de 120 producto(s).", False)
    vista.search.value = "no existe"
    asyncio.run(vista._buscar_con_espera())
    assert _estado(vista) == (0, "Mostrando 0 de 0 producto(s).", False)


def test_filtrar_por_categoria_vuelve_a_la_primera_tanda(vista):
    _mas(vista)
    assert _chip(vista, "Lácteos") == (50, "Mostrando 50 de 120 producto(s).", True)
    assert _mas(vista) == (100, "Mostrando 100 de 120 producto(s).", True)
    # Exactamente 50: caben en una tanda y no queda nada por mostrar.
    assert _chip(vista, "Panadería") == (50, "Mostrando 50 de 50 producto(s).", False)
    vista.search.value = "Pan 00"
    vista._recargar_desde_cero()
    assert _estado(vista) == (10, "Mostrando 10 de 10 producto(s).", False)


# ---------- Aviso de la grilla del POS ----------
@pytest.fixture
def abrir(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))

    def _abrir():
        page = FakePage()
        pos_main.main(page)
        return page
    return _abrir


def _aviso(page):
    """Texto del aviso si se ve. Con visible=None el cliente lo dibuja: solo False lo oculta."""
    aviso = next(t for t in _controles(page.controls) if isinstance(t, ft.Text)
                 and str(t.value).startswith((VACIA, "Sin resultados", "Sin conexión con la Caja 1. Toca")))
    assert isinstance(aviso.visible, bool)
    return aviso.value if aviso.visible else None


def _elegir(page, nombre):
    chip = next(c for c in _controles(page.controls)
                if isinstance(c, ft.Container) and c.on_click and isinstance(c.content, ft.Text)
                and c.content.value == nombre)
    r = chip.on_click(None)
    if asyncio.iscoroutine(r):
        asyncio.run(r)


def test_con_frecuentes_no_sale_el_aviso(abrir):
    pan = ps.create_product("Pan", 1000, stock=50)
    _vender(pan, 1000)
    page = abrir()
    assert "Pan" in [t.value for t in _controles(page.controls) if isinstance(t, ft.Text)]
    assert _aviso(page) is None


def test_sin_frecuentes_no_culpa_a_una_categoria_que_nadie_eligio(abrir):
    ps.create_product("Pan", 1000, stock=50)  # hay productos, pero sin ventas aún
    assert _aviso(abrir()) is None


def test_categoria_con_productos_no_avisa_y_vacia_si(abrir):
    bebidas = create_category("Bebidas")
    coca = ps.create_product("Coca", 1000, stock=50, category_id=bebidas)
    page = abrir()
    asyncio.run(_pestana(page, "POS").on_click(None))  # pinta los chips de categorías
    _elegir(page, "Bebidas")
    assert _aviso(page) is None
    ps.desactivar_producto(coca)  # queda vacía con el chip ya elegido
    asyncio.run(_pestana(page, "POS").on_click(None))
    assert _aviso(page) == VACIA


def test_busqueda_sin_resultados_sigue_avisando(abrir):
    ps.create_product("Pan", 1000)
    page = abrir()
    campo = _search_input(page)
    campo.value = "zzz"
    r = campo.on_change(None)
    if asyncio.iscoroutine(r):
        asyncio.run(r)
    assert _aviso(page).startswith('Sin resultados para "zzz"')


def test_sin_conexion_sigue_avisando_en_frecuentes(cliente):  # noqa: F811
    ps.create_product("Pan", 1000)
    page = FakePage()
    pos_main.main(page)
    assert _aviso(page) is None
    cliente.alive = False
    asyncio.run(_pestana(page, "POS").on_click(None))
    assert _aviso(page) == "Sin conexión con la Caja 1. Toca Reintentar arriba."
