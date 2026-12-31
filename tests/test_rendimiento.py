"""Rendimiento: lo que se midió y no debe volver (repintados de más, N+1, imágenes repetidas).

No miden milisegundos (varían por equipo): cuentan repintados, conexiones y controles
reutilizados, que es lo que causaba la demora con 3.519 productos.
"""

import asyncio
import subprocess
import sys

import flet as ft
import pytest

from core import config as core_config
from core import db_manager
from core import product_service as ps
from core import sales_service as ss
from core import ticket_service as ts
from flet_app import main as pos_main
from flet_app import pagos_view
from flet_app.productos_view import ProductosView
from flet_app.theme import get_theme

from tests.test_modo_cliente import FakePage, _search_input


@pytest.fixture
def cfg_file(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(path))
    return path


@pytest.fixture
def conexiones(monkeypatch):
    """Cuenta las conexiones que abre product_service."""
    n = []
    real = db_manager.get_conn
    monkeypatch.setattr(ps, "get_conn", lambda: (n.append(1), real())[1])
    return n


def _controles(raiz):
    vistos, pend = [], [raiz]
    while pend:
        c = pend.pop()
        if isinstance(c, (list, tuple)):
            pend.extend(c)
        elif isinstance(c, ft.BaseControl):
            vistos.append(c)
            pend.extend(getattr(c, a, None) for a in ("controls", "content", "rows", "cells"))
    return vistos


def _pestana(page, nombre):
    for c in _controles(page.controls):
        if isinstance(c, ft.Container) and c.on_click and isinstance(c.content, ft.Row):
            if any(isinstance(t, ft.Text) and t.value == nombre for t in c.content.controls):
                return c
    raise AssertionError(nombre)


def _tarjeta(page, nombre):
    """Fila de resultados del POS con ese producto."""
    caja = next(c for c in _controles(page.controls)
                if isinstance(c, ft.Container) and c.height == 196)
    lista = caja.content.controls[3]
    return next(t for t in lista.controls
                if any(isinstance(x, ft.Text) and x.value == nombre for x in _controles(t)))


def _vender(pid, precio, veces=1):
    for _ in range(veces):
        t = ts.create_ticket("T")
        ts.add_item(t, pid, 1, precio)
        ss.cobrar_ticket(t, "debito")


# ---------- Productos ----------
def test_cargar_productos_repinta_una_sola_vez(temp_db):
    ps.create_product("Pan", 1000)
    page = FakePage()
    ProductosView(page).load_data()
    assert page.updates == 1


def test_productos_reutiliza_filas_sin_cambios_y_rehace_las_que_cambian(temp_db):
    a = ps.create_product("Arroz", 1000, stock=5)
    ps.create_product("Fideos", 900, stock=5)
    view = ProductosView(FakePage())
    view.load_data()
    antes = {r.cells[0].content.value: r for r in view.table.rows}
    ps.update_product(a, sale_price=1500)
    view.load_data()
    despues = {r.cells[0].content.value: r for r in view.table.rows}
    assert despues["Fideos"] is antes["Fideos"]
    assert despues["Arroz"] is not antes["Arroz"]
    assert despues["Arroz"].cells[3].content.value == "$1.500"


def test_productos_solo_lectura_e_inventario_rehacen_las_filas(temp_db, cfg_file):
    ps.create_product("Arroz", 1000, stock=5)
    view = ProductosView(FakePage())
    view.load_data()
    editar = lambda: view.table.rows[0].cells[-3].content.controls[0]  # noqa: E731
    assert editar().disabled is False
    view.set_read_only(True)
    view.load_data()
    assert editar().disabled is True
    cfg = core_config.load_config()
    cfg["inventario_enabled"] = False
    core_config.save_config(cfg)
    view.load_data()
    assert all(len(r.cells) == len(view.table.columns) for r in view.table.rows)


def test_productos_pack_muestra_disponibilidad_al_dia(temp_db):
    comp = ps.create_product("Lata", 500, stock=12)
    pack = ps.create_product("Six", 2500, es_pack=True)
    ps.crear_receta_pack(pack, [{"componente_id": comp, "qty": 6}])
    view = ProductosView(FakePage())

    def alcanza():
        view.load_data()
        fila = next(r for r in view.table.rows if r.cells[0].content.value == "Six")
        return [t.value for t in _controles(fila) if isinstance(t, ft.Text) and "Alcanza" in str(t.value)]

    assert alcanza() == ["Alcanza para 2"]
    ps.update_product(comp, stock=6)  # cambia el componente, no el pack
    assert alcanza() == ["Alcanza para 1"]


def test_arranque_no_carga_la_pantalla_productos(temp_db, cfg_file, monkeypatch):
    cargas = []
    real = ProductosView.load_data
    monkeypatch.setattr(ProductosView, "load_data", lambda self, e=None: (cargas.append(1), real(self))[1])
    page = FakePage()
    pos_main.main(page)
    assert cargas == []
    with pytest.MonkeyPatch.context() as mp:
        async def sin_foco(self):
            pass
        mp.setattr(ProductosView, "focus_search", sin_foco)
        asyncio.run(_pestana(page, "Productos").on_click(None))
    assert cargas == [1]


def test_entrar_a_productos_son_dos_repintados(temp_db, cfg_file):
    """Uno marca la pestaña al instante y otro trae la vista: ninguno más."""
    page = FakePage()
    pos_main.main(page)
    page.updates = 0
    asyncio.run(_pestana(page, "Productos").on_click(None))
    assert page.updates == 2


# ---------- POS ----------
def test_frecuentes_una_consulta_y_mismo_resultado(temp_db, conexiones):
    ids = [ps.create_product(f"P{i}", 1000 + i, stock=50) for i in range(6)]
    for i, pid in enumerate(ids):
        _vender(pid, 1000 + i, veces=i + 1)
    conexiones.clear()
    res = ps.productos_frecuentes(limit=5)
    assert len(conexiones) == 1
    assert [p["id"] for p in res] == ids[::-1][:5]
    assert res == [ps.get_product(i) for i in ids[::-1][:5]]


def test_get_products_respeta_orden_y_omite_inexistentes(temp_db):
    a, b = ps.create_product("A", 1), ps.create_product("B", 2)
    assert [p["id"] for p in ps.get_products([b, 999, a])] == [b, a]
    assert ps.get_products([]) == []


def test_agregar_reutiliza_tarjetas_y_lineas_que_no_cambian(temp_db, cfg_file):
    pan = ps.create_product("Pan", 1000, barcode="111", stock=50)
    ps.create_product("Leche", 900, barcode="222", stock=50)
    _vender(pan, 1000)
    page = FakePage()
    pos_main.main(page)
    buscador = _search_input(page)

    def agregar(codigo):
        buscador.value = codigo
        asyncio.run(buscador.on_submit(None))
        return next(c for c in _controles(page.controls) if isinstance(c, ft.DataTable)).rows

    def buscar(texto):
        buscador.value = texto
        buscador.on_change(None)
        return _tarjeta(page, "Pan")

    tarjeta = buscar("Pa")
    assert buscar("Pan") is tarjeta  # mismos resultados: no se rehacen
    f1 = list(agregar("111"))
    f2 = list(agregar("222"))
    assert f2[0] is f1[0] and len(f2) == 2
    f3 = list(agregar("111"))  # suma 1 a la línea de Pan: esa sí se rehace
    assert f3[0] is not f2[0] and f3[1] is f2[1]


def test_grilla_muestra_precio_nuevo_tras_editar(temp_db, cfg_file):
    pan = ps.create_product("Pan", 1000, stock=50)
    _vender(pan, 1000)
    page = FakePage()
    pos_main.main(page)
    ps.update_product(pan, sale_price=1700)
    asyncio.run(_pestana(page, "POS").on_click(None))
    buscador = _search_input(page)
    buscador.value = "Pan"
    buscador.on_change(None)
    assert "$1.700" in [t.value for t in _controles(_tarjeta(page, "Pan")) if isinstance(t, ft.Text)]


# ---------- Imágenes del cobro ----------
def test_ilustraciones_de_pago_van_como_archivo_con_respaldo():
    """Como data URI, cada «Cobrar» decodificaba copias nuevas y la ventana crecía sin parar."""
    selector = pagos_view.SelectorPagos(get_theme("lila"))
    imagenes = [c for c in _controles(selector) if isinstance(c, ft.Image)]
    assert len(imagenes) == 6
    for img in imagenes:
        assert img.src.startswith("pagos/") and img.src.endswith(".png")
        assert img.cache_width
        assert img.error_content.src.startswith("data:image/png;base64,")


def test_png_y_b64_de_pagos_son_la_misma_imagen():
    import base64
    import os
    for _v, _e, _a, asset, _i in pagos_view.METODOS_COBRO:
        base = os.path.join(pagos_view._dir_pagos(), asset)
        with open(base + ".png", "rb") as png, open(base + ".png.b64", encoding="ascii") as b64:
            assert png.read() == base64.b64decode(b64.read()), asset


# ---------- Arranque ----------
def test_arranque_no_importa_el_generador_de_pdf():
    r = subprocess.run([sys.executable, "-c",
                        "import sys, flet_app.main; print('fpdf' in sys.modules, 'fontTools' in sys.modules)"],
                       capture_output=True, text=True)
    assert r.stdout.split() == ["False", "False"], r.stderr
