"""0.2.11: Productos de a 50 por página; pasar de página reemplaza las filas, nunca las acumula."""
import asyncio
import gc
import tracemalloc

import flet as ft
import pytest

from core import db_manager
from core import product_service as ps
from core.category_service import create_category
from flet_app import backend as backend_mod
from flet_app import main as pos_main
from flet_app.productos_view import ProductosView
from tests.test_modo_cliente import TOKEN, FakePage, caja1, cliente  # noqa: F401
from tests.test_rendimiento import _pestana

TOTAL = 3519  # el catálogo real: 71 páginas, la última con 19


def _catalogo(n, category_id=None):
    """n productos en total, contando el «Producto común» que crea la base (queda último)."""
    with db_manager.get_conn() as con:
        con.executemany(
            "INSERT INTO products(name, sale_price, purchase_price, category_id, stock, min_stock) "
            "VALUES (?, 1000, 700, ?, ?, ?)",
            [(f"Art {i:04}", category_id, 5, 0) for i in range(n - 1)])
        con.commit()


class PaginaConTareas(FakePage):
    """Corre al tiro lo que la app manda con run_task, como el bucle real."""

    def run_task(self, funcion, *args):
        try:
            funcion(*args).send(None)  # tambien sirve con un bucle ya corriendo
        except StopIteration:
            pass


def _vista(backend=None):
    v = ProductosView(PaginaConTareas(), backend=backend)
    v.subidas = []

    async def scroll_to(offset=None, **_k):
        v.subidas.append((offset, len(v.table.rows)))
    v.zona_tabla.scroll_to = scroll_to
    v.load_data()
    v.subidas.clear()
    return v


def _nombres(v):
    return [r.cells[0].content.value for r in v.table.rows]


def _estado(v):
    assert len(v.table.rows) <= 50
    return v.pagina_lbl.value, v.count_lbl.value, v.btn_anterior.disabled, v.btn_siguiente.disabled


def _tocar(boton):
    assert not boton.disabled and boton.visible is not False
    r = boton.on_click(None)
    if asyncio.iscoroutine(r):
        asyncio.run(r)


def _boton(control, texto):
    """El botón con ese texto dentro de una fila o de un diálogo."""
    acciones = control.actions if isinstance(control, ft.AlertDialog) else control.cells[8].content.controls
    return next(b for b in acciones if b.content == texto)


def _dialogo(v):
    return next(d for d in reversed(v._page.overlay) if isinstance(d, ft.AlertDialog) and d.open)


def _ultima(v):
    while not v.btn_siguiente.disabled:
        _tocar(v.btn_siguiente)


@pytest.fixture(params=["caja 1", "caja adicional"])
def grande(request, caja1):  # noqa: F811
    """El catálogo real de 3.519 productos, visto desde la Caja 1 y desde una caja adicional."""
    _catalogo(TOTAL)
    v = _vista(backend_mod.RemoteBackend("http://caja1:8780", caja1, TOKEN)
               if request.param == "caja adicional" else None)
    v.caja1 = caja1
    return v


# ---------- Pasar de página, en la Caja 1 y en una caja adicional ----------
def test_pagina_1_2_1_reemplaza_las_filas(grande):
    v = grande
    assert _estado(v) == ("Página 1 de 71", "Mostrando 1–50 de 3.519 productos", True, False)
    primera = _nombres(v)
    assert primera == [f"Art {i:04}" for i in range(50)]
    _tocar(v.btn_siguiente)
    assert _estado(v) == ("Página 2 de 71", "Mostrando 51–100 de 3.519 productos", False, False)
    assert _nombres(v) == [f"Art {i:04}" for i in range(50, 100)]
    _tocar(v.btn_anterior)
    assert _estado(v)[0] == "Página 1 de 71" and _nombres(v) == primera


def test_recorrer_las_71_paginas_muestra_cada_producto_una_vez(grande):
    v, vistos, paginas = grande, [], 1
    vistos += _nombres(v)
    while not v.btn_siguiente.disabled:
        _tocar(v.btn_siguiente)
        assert 1 <= len(v.table.rows) <= 50 and len(v._filas) <= 50
        vistos += _nombres(v)
        paginas += 1
    assert paginas == 71 and len(v.table.rows) == 19
    assert _estado(v) == ("Página 71 de 71", "Mostrando 3.501–3.519 de 3.519 productos", False, True)
    assert len(vistos) == len(set(vistos)) == TOTAL


def test_ya_no_existe_mostrar_mas(grande):
    from tests.test_rendimiento import _controles
    textos = [str(getattr(c, "content", "")) + str(getattr(c, "value", "")) for c in _controles(grande.controls)]
    assert not any("Mostrar más" in t for t in textos)
    assert any("Siguiente" in t for t in textos)


def test_la_consulta_va_acotada_y_el_total_se_cuenta_aparte(temp_db, monkeypatch):
    _catalogo(200)
    pedidos = []
    local = backend_mod.LocalBackend()
    real = local.list_products
    monkeypatch.setattr(local, "list_products", lambda *a, **k: pedidos.append(k) or real(*a, **k), raising=False)
    v = _vista(local)
    _tocar(v.btn_siguiente)
    assert [(k["limit"], k["offset"]) for k in pedidos] == [(50, 0), (50, 50)]


def test_nombres_repetidos_no_se_repiten_ni_se_saltan_entre_paginas(temp_db):
    with db_manager.get_conn() as con:
        con.executemany("INSERT INTO products(name, sale_price) VALUES ('Vino', ?)", [(i,) for i in range(500)])
        con.commit()
    ids = [p["id"] for d in range(0, 501, 50) for p in ps.list_products(limit=50, offset=d)]
    assert len(ids) == len(set(ids)) == 501
    assert ids == [p["id"] for p in ps.list_products()]


# ---------- Volver a la página 1 ----------
@pytest.fixture
def filtrable(temp_db):
    """240 productos: 120 en Lácteos con stock bajo, 119 en Panadería y el común."""
    lacteos, pan = create_category("Lácteos"), create_category("Panadería")
    with db_manager.get_conn() as con:
        con.executemany("INSERT INTO products(name, sale_price, category_id, stock, min_stock) VALUES (?,1000,?,?,?)",
                        [(f"Leche {i:03}", lacteos, 1, 5) for i in range(120)]
                        + [(f"Pan {i:03}", pan, 9, 0) for i in range(119)])
        con.commit()
    v = _vista()
    _tocar(v.btn_siguiente)
    _tocar(v.btn_siguiente)
    assert v.pagina_lbl.value == "Página 3 de 5"
    v.subidas.clear()
    return v


def _escribir(v, texto):
    v.search.value = texto
    asyncio.run(v._buscar_con_espera())


def _categoria(v, nombre):
    v.filter_category.value = next(o.key for o in v.filter_category.options if o.text == nombre)
    v.filter_category.on_select(None)


def _selector(v):
    v.filter_category.value = ""
    v.filter_category.on_select(None)


def _inactivos(v):
    v.chk_inactivos.value = True
    v.chk_inactivos.on_change(None)


def _buscar_boton(v, texto):
    v.search.value = texto
    _tocar(next(b for b in v.controls[0].controls if getattr(b, "content", None) == "Buscar"))


@pytest.mark.parametrize("cambiar, espera", [
    (lambda v: _escribir(v, "Leche"), "Página 1 de 3"),
    (lambda v: _buscar_boton(v, "Pan "), "Página 1 de 3"),
    (lambda v: _buscar_boton(v, ""), "Página 1 de 5"),
    (lambda v: (setattr(v.search, "value", "Pan "), v.search.on_submit(None)), "Página 1 de 3"),
    (lambda v: _categoria(v, "Lácteos"), "Página 1 de 3"),
    (_selector, "Página 1 de 1"),
    (lambda v: _tocar(v.btn_solo_bajos), "Página 1 de 3"),
    (_inactivos, "Página 1 de 5"),
], ids=["escribir", "boton-buscar", "buscar-lo-mismo", "enter", "categoria", "sin-categoria", "stock-bajo", "inactivos"])
def test_cambiar_un_filtro_vuelve_a_la_pagina_1(filtrable, cambiar, espera):
    cambiar(filtrable)
    assert filtrable.pagina_lbl.value == espera and filtrable.btn_anterior.disabled
    assert filtrable.subidas and filtrable.subidas[-1][0] == 0


def test_sin_resultados_y_un_solo_producto(filtrable):
    _escribir(filtrable, "no existe")
    assert _estado(filtrable) == ("Página 1 de 1", "Mostrando 0 de 0 productos", True, True)
    assert filtrable.empty_lbl.visible
    _escribir(filtrable, "Leche 007")
    assert _estado(filtrable) == ("Página 1 de 1", "Mostrando 1–1 de 1 producto", True, True)


# ---------- Conservar la página ----------
def test_editar_y_crear_conservan_la_pagina(filtrable):
    v = filtrable
    fila = v.table.rows[3]
    nombre = fila.cells[0].content.value
    _tocar(_boton(fila, "Editar"))
    dlg = _dialogo(v)
    from tests.test_rendimiento import _controles
    precio = next(c for c in _controles([dlg.content]) if isinstance(c, ft.TextField) and "Precio venta" in str(c.label))
    precio.value = "4321"
    _tocar(_boton(dlg, "Guardar"))
    assert v.pagina_lbl.value == "Página 3 de 5"
    fila = next(r for r in v.table.rows if r.cells[0].content.value == nombre)
    assert "4.321" in fila.cells[3].content.value
    assert v.subidas == []  # tampoco mueve la tabla: la persona sigue donde estaba

    _tocar(v.btn_add)
    dlg = _dialogo(v)
    campos = [c for c in _controles([dlg.content]) if isinstance(c, ft.TextField)]
    next(c for c in campos if "Nombre" in str(c.label)).value = "Zapallo"
    next(c for c in campos if "Precio venta" in str(c.label)).value = "500"
    _tocar(_boton(dlg, "Guardar"))
    assert v.pagina_lbl.value == "Página 3 de 5" and "de 241 productos" in v.count_lbl.value


def _quitar_fila(v):
    _tocar(_boton(v.table.rows[0], "Quitar"))
    _tocar(_boton(_dialogo(v), "Sí"))


def test_quitar_conserva_la_pagina_y_si_queda_vacia_retrocede(temp_db):
    _catalogo(103)
    v = _vista()
    _ultima(v)
    assert _estado(v)[:2] == ("Página 3 de 3", "Mostrando 101–103 de 103 productos")
    _quitar_fila(v)
    assert _estado(v)[:2] == ("Página 3 de 3", "Mostrando 101–102 de 102 productos")
    _quitar_fila(v)
    ps.desactivar_producto(ps.list_products("Producto común")[0]["id"])  # la última de esa página
    v.load_data()
    assert _estado(v) == ("Página 2 de 2", "Mostrando 51–100 de 100 productos", False, True)


def test_desactivar_uno_con_ventas_conserva_la_pagina(filtrable, monkeypatch):
    v = filtrable
    nombre = _nombres(v)[0]
    monkeypatch.setattr(ps, "delete_product", lambda _id: (_ for _ in ()).throw(ValueError("Tiene ventas.")))
    _quitar_fila(v)
    _tocar(_boton(_dialogo(v), "Sí, desactivar"))
    assert v.pagina_lbl.value == "Página 3 de 5" and nombre not in _nombres(v)


def test_salir_a_otra_seccion_y_volver_conserva_la_pagina(cliente):  # noqa: F811
    """La app completa como caja adicional, con sus pestañas reales."""
    _catalogo(200)
    page = FakePage()
    pos_main.main(page)
    asyncio.run(_pestana(page, "Productos").on_click(None))
    from tests.test_rendimiento import _controles
    v = next(c for c in _controles(page.controls) if isinstance(c, ProductosView))
    _tocar(v.btn_siguiente)
    asyncio.run(_pestana(page, "POS").on_click(None))
    asyncio.run(_pestana(page, "Productos").on_click(None))
    assert _estado(v) == ("Página 2 de 4", "Mostrando 51–100 de 200 productos", False, False)
    assert all("Editar" != b.content or b.disabled for r in v.table.rows for b in r.cells[8].content.controls)


# ---------- Lo demás sigue igual en cualquier página ----------
def test_ojo_del_costo_y_stock_bajo_en_otra_pagina(filtrable):
    v = filtrable  # página 3: Leche 100–119 (stock bajo) y Pan 000–029
    assert v.table.rows[0].cells[1].content.value == "Lácteos"
    assert "Stock bajo" in v.table.rows[0].cells[7].content.value
    _tocar(v.btn_ojo)
    assert v.pagina_lbl.value == "Página 3 de 5" and v.table.rows[0].cells[4].content.value == "••••"
    _tocar(v.btn_siguiente)
    assert v.table.rows[0].cells[4].content.value == "••••"
    _tocar(v.btn_ojo)
    assert "stock bajo" in v.stock_bajo_text.value


def test_la_tabla_parte_arriba_al_cambiar_de_pagina(filtrable):
    _tocar(filtrable.btn_siguiente)
    assert filtrable.subidas == [(0, 50)]  # con las filas nuevas ya puestas
    filtrable.load_data()
    assert filtrable.subidas == [(0, 50)]  # recargar la misma página no la mueve


# ---------- Caja 1 sin conexión ----------
def test_si_se_corta_la_caja_1_no_pierde_ni_pagina_ni_filtro(caja1):  # noqa: F811
    cat = create_category("Lácteos")
    _catalogo(200, category_id=cat)
    v = _vista(backend_mod.RemoteBackend("http://caja1:8780", caja1, TOKEN))
    _categoria(v, "Lácteos")
    _tocar(v.btn_siguiente)
    antes = _nombres(v)
    caja1.alive = False
    _tocar(v.btn_siguiente)
    assert v.pagina_lbl.value == "Página 2 de 4" and _nombres(v) == antes
    assert "No se pudo cargar" in v.count_lbl.value and not v.empty_lbl.visible
    caja1.alive = True
    _tocar(v.btn_siguiente)
    assert _estado(v)[:2] == ("Página 3 de 4", "Mostrando 101–150 de 199 productos")
    assert v.filter_category.value == str(cat)


def test_filtrar_sin_conexion_no_deja_filas_del_filtro_anterior(caja1):  # noqa: F811
    _catalogo(200)
    v = _vista(backend_mod.RemoteBackend("http://caja1:8780", caja1, TOKEN))
    _tocar(v.btn_siguiente)
    caja1.alive = False
    _escribir(v, "Art 01")
    assert v.table.rows == [] and v.btn_anterior.disabled and v.btn_siguiente.disabled
    caja1.alive = True
    v.load_data()
    assert _estado(v)[:2] == ("Página 1 de 3", "Mostrando 1–50 de 110 productos")  # por palabras: 01 también calza en 0001, 0010…


# ---------- Memoria ----------
def test_ir_y_volver_por_todo_el_catalogo_no_acumula_memoria(temp_db):
    _catalogo(1000)
    v = _vista()

    def vuelta():
        _ultima(v)
        while not v.btn_anterior.disabled:
            _tocar(v.btn_anterior)
        v.subidas.clear()
        gc.collect()
        return sum(isinstance(o, ft.DataRow) for o in gc.get_objects()), tracemalloc.get_traced_memory()[0]

    tracemalloc.start()
    try:
        filas, base = vuelta()
        filas2, despues = vuelta()  # 38 páginas más
    finally:
        tracemalloc.stop()
    assert filas <= 100 and filas2 <= filas
    assert despues - base < 500_000  # bytes; 50 filas pesan más que eso
