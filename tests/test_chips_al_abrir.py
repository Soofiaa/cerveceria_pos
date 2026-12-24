"""Chips de categorías del POS desde el primer pintado, sin volver a entrar a la pestaña."""

import asyncio

import flet as ft
import pytest

from core import category_service as cats
from core import config as core_config
from core import product_service as ps
from core import session
from core import user_service as us
from flet_app import main as pos_main
from flet_app import usuarios_view
from flet_app.backend import LocalBackend
from flet_app.config_view import ConfigView
from flet_app.productos_view import ProductosView

from tests.test_modo_cliente import FakePage, caja1, cliente  # noqa: F401
from tests.test_rendimiento import _controles, _pestana


@pytest.fixture
def local(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))


@pytest.fixture
def catalogo():
    """Snacks y Bebidas con un producto; Vacía sin ninguno (hoy no lleva chip)."""
    for nombre, prod in (("Snacks", "Papas"), ("Bebidas", "Coca")):
        ps.create_product(prod, 1000, stock=5, category_id=cats.create_category(nombre))
    cats.create_category("Vacía")


TODOS = ["Todas", "Bebidas", "Snacks"]


def _fila(page):
    """Fila de chips del POS: la que va justo encima de la grilla."""
    for col in _controles(page.controls):
        if isinstance(col, ft.Column):
            for i, c in enumerate(col.controls):
                if (isinstance(c, ft.Row) and i and c.scroll == ft.ScrollMode.AUTO and c.spacing == 8
                        and any(isinstance(g, ft.GridView) for g in _controles(col.controls[i:]))):
                    return c
    raise AssertionError("el POS no está en pantalla")


def _chips(page):
    fila = _fila(page)
    assert isinstance(fila.visible, bool)
    return [c.content.value for c in fila.controls] if fila.visible else []


def _abrir():
    page = FakePage()
    pos_main.main(page)
    return page


def _tocar(page, nombre):
    asyncio.run(next(c for c in _fila(page).controls if c.content.value == nombre).on_click(None))


def _tarjetas(page):
    grilla = next(c for c in _controles(page.controls) if isinstance(c, ft.GridView))
    return [t.content.controls[0].value for t in grilla.controls]


def test_chips_en_el_primer_pintado(local, catalogo):
    assert _chips(_abrir()) == TODOS


def test_mismos_chips_y_mismo_filtro_que_al_volver_a_entrar(local, catalogo):
    page = _abrir()
    _tocar(page, "Bebidas")
    assert _tarjetas(page) == ["Coca"]
    _tocar(page, "Todas")
    asyncio.run(_pestana(page, "POS").on_click(None))
    assert _chips(page) == TODOS


def test_sin_categorias_no_hay_chips(local):
    ps.create_product("Pan", 1000)
    assert _chips(_abrir()) == []


def test_chips_tras_ingresar_en_la_caja_1(local, catalogo, monkeypatch):
    """Sin sesión al abrir, como en la app real: los chips están al terminar el ingreso."""
    admin = session.actual()
    entrar = []
    monkeypatch.setattr(usuarios_view, "require_session", lambda page, backend, on_done, **k: entrar.append(on_done))
    session.cerrar()
    page = _abrir()
    session.iniciar(admin)
    entrar[0]()
    assert _chips(page) == TODOS


def test_chips_tras_ingresar_en_caja_adicional(cliente, catalogo, monkeypatch):  # noqa: F811
    admin = session.actual()
    entrar = []
    monkeypatch.setattr(usuarios_view, "require_session", lambda page, backend, on_done, **k: entrar.append(on_done))
    session.cerrar()
    page = _abrir()
    assert not any(ruta.startswith("/api/categories") for _m, ruta in cliente.calls)  # sin sesión no se consulta
    session.iniciar(admin)
    entrar[0]()
    assert _chips(page) == TODOS


def test_abriendo_en_mesas_el_primer_ingreso_al_pos_ya_trae_chips(local, catalogo):
    cfg = core_config.load_config()
    cfg.update(tables_enabled=True, pagina_inicial="mesas")
    core_config.save_config(cfg)
    page = _abrir()
    with pytest.raises(AssertionError):
        _fila(page)  # abrió en Mesas: el POS no está en pantalla
    asyncio.run(_pestana(page, "POS").on_click(None))
    assert _chips(page) == TODOS


def test_cambiar_tema_y_usuario_conservan_los_chips(local, catalogo, monkeypatch):
    page = _abrir()
    asyncio.run(_pestana(page, "Configuración").on_click(None))
    next(c for c in _controles(page.controls) if isinstance(c, ConfigView))._on_theme_change("noche")
    asyncio.run(_pestana(page, "POS").on_click(None))
    assert _chips(page) == TODOS
    entrar = []
    monkeypatch.setattr(usuarios_view, "require_session", lambda page, backend, on_done, **k: entrar.append(on_done))
    boton = next(c for c in _controles(page.controls) if getattr(c, "content", None) == "Cambiar usuario")
    r = boton.on_click(None)
    if asyncio.iscoroutine(r):
        asyncio.run(r)
    session.iniciar(us.get_user(us.create_user("Cajera", "cajero")))
    entrar[-1]()
    assert _chips(page) == TODOS


def test_crear_renombrar_y_borrar_siguen_refrescando(local, catalogo, monkeypatch):
    async def sin_foco(self):
        pass
    monkeypatch.setattr(ProductosView, "focus_search", sin_foco)
    page = _abrir()

    def ir_y_volver(cambio):
        asyncio.run(_pestana(page, "Productos").on_click(None))
        cambio()
        asyncio.run(_pestana(page, "POS").on_click(None))
        return _chips(page)

    ids = {c["name"]: c["id"] for c in cats.list_categories()}
    assert ir_y_volver(lambda: cats.rename_category(ids["Snacks"], "Picoteo")) == ["Todas", "Bebidas", "Picoteo"]
    assert ir_y_volver(lambda: ps.create_product("Vela", 500, category_id=ids["Vacía"])) == \
        ["Todas", "Bebidas", "Picoteo", "Vacía"]
    assert ir_y_volver(lambda: cats.delete_category(ids["Bebidas"])) == ["Todas", "Picoteo", "Vacía"]


def test_el_arranque_no_agrega_repintados_ni_carga_productos(local, catalogo, monkeypatch):
    cargas, lecturas = [], []
    monkeypatch.setattr(ProductosView, "load_data", lambda self, e=None: cargas.append(1))
    monkeypatch.setattr(LocalBackend, "list_categories",
                        staticmethod(lambda: (lecturas.append(1), cats.list_categories())[1]))
    page = _abrir()
    assert _chips(page) == TODOS and cargas == []
    assert len(lecturas) == 1  # una sola consulta de categorías
    assert page.updates == 2   # 0.2.10: uno menos, Configuración ya no se arma al abrir
