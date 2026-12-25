"""Pantalla completa al partir y aviso de cambios sin guardar en Configuración."""

import asyncio
import types

import flet as ft
import pytest

from core import config as core_config
from flet_app import main as pos_main
from flet_app.config_view import ConfigView
from flet_app.theme import get_theme


class FakePage:
    def __init__(self):
        self.controls = []
        self.overlay = []
        self.bgcolor = ""
        self.title = ""
        self.window = types.SimpleNamespace(
            width=None, height=None, min_width=None, min_height=None,
            maximized=False, icon=None)
        self.updates = 0

    def add(self, *controls):
        self.controls.extend(controls)

    def update(self):
        self.updates += 1


@pytest.fixture
def cfg_file(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(path))
    return path


@pytest.fixture(autouse=True)
def _restore_palette():
    yield
    pos_main.apply_palette("lila")


def _view(page=None):
    return ConfigView(page or FakePage(), get_theme("lila"),
                      lambda n: None, lambda c: None)


def _pestanas(page):
    top_bar = page.controls[0].controls[0]
    return {c.content.controls[1].value: c for c in top_bar.content.controls
            if isinstance(c, ft.Container) and isinstance(c.content, ft.Row)}


def _area(page):
    return page.controls[0].controls[2].controls[1].content


def test_app_parte_maximizada(temp_db, cfg_file):
    page = FakePage()
    pos_main.main(page)
    assert page.window.maximized is True
    assert (page.window.width, page.window.height) == (1280, 720)
    assert (page.window.min_width, page.window.min_height) == (1000, 650)


def test_cambiar_muestra_aviso_y_destaca_guardar(temp_db, cfg_file):
    view = _view()
    assert view.banner_pendiente.visible is False
    assert view.btn_guardar.content == "Guardar"
    original = view.in_name.value
    view.in_name.value = "Otro nombre"
    view.in_name.on_change(None)
    assert view.hay_cambios_pendientes() is True
    assert view.banner_pendiente.visible is True
    texto = view.banner_pendiente.content.controls[1].value
    assert "cambios sin guardar" in texto and "se perderán" in texto
    assert view.btn_guardar.content == "Guardar cambios"
    # Revertir al valor guardado apaga el aviso.
    view.in_name.value = original
    view.in_name.on_change(None)
    assert view.hay_cambios_pendientes() is False
    assert view.banner_pendiente.visible is False
    assert view.btn_guardar.content == "Guardar"


def test_switch_y_dropdown_marcan_pendiente(temp_db, cfg_file):
    view = _view()
    view.sw_fiados.value = not view.sw_fiados.value
    view.sw_fiados.on_change(None)
    assert view.banner_pendiente.visible is True
    view.sw_fiados.value = not view.sw_fiados.value
    view.sw_fiados.on_change(None)
    assert view.banner_pendiente.visible is False
    view.dd_paper.value = "58" if view.dd_paper.value == "80" else "80"
    view.dd_paper.on_select(None)
    assert view.banner_pendiente.visible is True


def test_guardar_limpia_el_aviso(temp_db, cfg_file):
    view = _view()
    view.in_name.value = "Negocio Nuevo"
    view.in_name.on_change(None)
    assert view._save() is True
    assert view.hay_cambios_pendientes() is False
    assert view.banner_pendiente.visible is False
    assert view.btn_guardar.content == "Guardar"
    assert core_config.load_config()["business_name"] == "Negocio Nuevo"


def test_modo_y_tema_no_marcan_pendiente(temp_db, cfg_file):
    view = _view()
    view._aplicar_modo("restoran")
    assert view.hay_cambios_pendientes() is False
    assert view.banner_pendiente.visible is False
    view._select_theme("rosa")
    assert view.hay_cambios_pendientes() is False
    assert view.banner_pendiente.visible is False


def _dialogo_salida(view):
    salio = []

    async def al_salir():
        salio.append(True)

    view.confirmar_salida(al_salir)
    dlg = view._page.overlay[-1]
    assert dlg.title.value == "Cambios sin guardar"
    botones = {b.content: b for b in dlg.actions}
    assert set(botones) == {"Guardar", "Descartar", "Seguir editando"}
    return salio, botones


def test_salir_guardar_guarda_y_sale(temp_db, cfg_file):
    view = _view()
    view.in_name.value = "Guardado Al Salir"
    view.in_name.on_change(None)
    salio, botones = _dialogo_salida(view)
    asyncio.run(botones["Guardar"].on_click(None))
    assert salio == [True]
    assert view.hay_cambios_pendientes() is False
    assert core_config.load_config()["business_name"] == "Guardado Al Salir"


def test_salir_descartar_restaura_y_sale(temp_db, cfg_file):
    view = _view()
    original = view.in_name.value
    view.in_name.value = "Se Descarta"
    view.in_name.on_change(None)
    salio, botones = _dialogo_salida(view)
    asyncio.run(botones["Descartar"].on_click(None))
    assert salio == [True]
    assert view.in_name.value == original
    assert view.hay_cambios_pendientes() is False
    assert view.banner_pendiente.visible is False


def test_salir_seguir_editando_se_queda(temp_db, cfg_file):
    view = _view()
    view.in_name.value = "Sigo Editando"
    view.in_name.on_change(None)
    salio, botones = _dialogo_salida(view)
    botones["Seguir editando"].on_click(None)
    assert salio == []
    assert view.in_name.value == "Sigo Editando"
    assert view.hay_cambios_pendientes() is True


def test_navegar_fuera_de_configuracion_pregunta(temp_db, cfg_file):
    page = FakePage()
    pos_main.main(page)
    tabs = _pestanas(page)
    asyncio.run(tabs["Configuración"].on_click(None))
    view = _area(page).controls[0].content
    view.in_name.value = "Sin Guardar"
    view.in_name.on_change(None)
    asyncio.run(tabs["POS"].on_click(None))
    # Sigue en Configuración y pregunta.
    assert isinstance(_area(page).controls[0].content, ConfigView)
    dlg = page.overlay[-1]
    assert dlg.title.value == "Cambios sin guardar"
    descartar = next(b for b in dlg.actions if b.content == "Descartar")
    asyncio.run(descartar.on_click(None))
    # Ahora sí salió al POS (columna principal + columna derecha).
    assert len(_area(page).controls) == 2
