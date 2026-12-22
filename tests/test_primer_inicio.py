import copy

import pytest

from core import config


def test_perfil_almacen():
    cfg = config.aplicar_perfil_negocio(copy.deepcopy(config.DEFAULT_CONFIG), "almacen")
    assert cfg["tipo_negocio"] == "almacen"
    assert cfg["tables_enabled"] is False
    assert config.pagina_inicial(cfg) == "productos"
    assert cfg["fiados_enabled"] is True and cfg["inventario_enabled"] is True


def test_perfil_restoran():
    cfg = config.aplicar_perfil_negocio(copy.deepcopy(config.DEFAULT_CONFIG), "restoran")
    assert cfg["tipo_negocio"] == "restoran"
    assert cfg["tables_enabled"] is True
    assert config.pagina_inicial(cfg) == "mesas"


def test_perfil_otro_no_toca_ajustes():
    base = copy.deepcopy(config.DEFAULT_CONFIG)
    base["tables_enabled"] = True
    cfg = config.aplicar_perfil_negocio(base, "otro")
    assert cfg["tipo_negocio"] == "otro" and cfg["tables_enabled"] is True


def test_perfil_desconocido_rechaza():
    with pytest.raises(ValueError):
        config.aplicar_perfil_negocio({}, "casino")


def test_perfil_no_muta_original():
    base = copy.deepcopy(config.DEFAULT_CONFIG)
    config.aplicar_perfil_negocio(base, "restoran")
    assert base["tables_enabled"] is False and base["tipo_negocio"] == ""


def test_tema_segun_tipo():
    base = copy.deepcopy(config.DEFAULT_CONFIG)
    assert config.aplicar_perfil_negocio(base, "almacen")["theme"] == "supermercado"
    assert config.aplicar_perfil_negocio(base, "cerveceria")["theme"] == "cerveceria"
    assert config.aplicar_perfil_negocio(base, "restoran")["theme"] == "cafe"
    assert config.aplicar_perfil_negocio(base, "otro")["theme"] == base["theme"]


def test_modo_local_y_restoran():
    base = copy.deepcopy(config.DEFAULT_CONFIG)
    local = config.aplicar_modo(base, "local")
    assert config.modo_de_config(local) == "local"
    assert local["tables_enabled"] is False and config.pagina_inicial(local) == "productos"
    assert local["ticket_prefix"] == "Ticket"
    restoran = config.aplicar_modo(local, "restoran")
    assert config.modo_de_config(restoran) == "restoran"
    assert restoran["tables_enabled"] is True and config.pagina_inicial(restoran) == "mesas"
    assert restoran["ticket_prefix"] == "Mesa"
    # Cambiar de vuelta no borra otros ajustes ni el tema elegido.
    restoran["theme"] = "rosa"
    vuelta = config.aplicar_modo(restoran, "local")
    assert vuelta["tables_enabled"] is False and vuelta["theme"] == "rosa"


def test_modo_configs_viejas():
    assert config.modo_de_config({"tipo_negocio": "almacen"}) == "local"
    assert config.modo_de_config({"tipo_negocio": "cerveceria"}) == "local"
    assert config.modo_de_config({"tipo_negocio": "restoran"}) == "restoran"
    assert config.modo_de_config({"tipo_negocio": "otro"}) is None
    assert config.modo_de_config({"tipo_negocio": ""}) is None
    # Cervecería que elige Modo local conserva su tipo y tema.
    cfg = {"tipo_negocio": "cerveceria", "theme": "cerveceria"}
    nueva = config.aplicar_modo(cfg, "local")
    assert nueva["tipo_negocio"] == "cerveceria" and nueva["theme"] == "cerveceria"


def test_modo_desconocido_rechaza():
    with pytest.raises(ValueError):
        config.aplicar_modo({}, "casino")


def test_config_selector_modo_local_restoran(temp_db, tmp_path, monkeypatch):
    from flet_app import boletas as bol
    from flet_app.backend import LocalBackend
    from flet_app.config_view import ConfigView
    from flet_app.theme import get_theme
    from tests.test_mesas_r import FakePage
    monkeypatch.setattr(config, "CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setattr(bol, "list_windows_printers", lambda: [])
    config.save_config(dict(config.DEFAULT_CONFIG, tipo_negocio="cerveceria"))
    view = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None,
                      backend=LocalBackend())
    assert set(view.modo_btns) == {"local", "restoran"}
    assert view._modo_actual() == "local"  # cervecería cuenta como local
    # Modo local: no se ve config de restorán (mesas ni propina) ni sus
    # separadores; lo común (fiados, inventario) se ve igual. La sección
    # Cuentas ya no existe en Venta: el nombre sigue al modo.
    assert view.tables_box.visible is False and view.propina_box.visible is False
    assert view.divider_mesas.visible is False and view.divider_propina.visible is False
    assert view.divider_envases.visible is False  # envases escondidos
    assert view.fiados_box.visible is True and view.inventario_box.visible is True
    assert not hasattr(view, "dd_prefix")
    view.modo_btns["restoran"].on_click(None)
    # Al cambiar, la visibilidad se actualiza al instante.
    assert view.tables_box.visible is True and view.propina_box.visible is True
    assert view.divider_mesas.visible is True and view.divider_propina.visible is True
    assert view.divider_envases.visible is False  # envases escondidos
    assert view.fiados_box.visible is True and view.inventario_box.visible is True
    cfg = config.load_config()
    assert cfg["ticket_prefix"] == "Mesa"
    assert cfg["tables_enabled"] is True and cfg["pagina_inicial"] == "mesas"
    assert view.sw_tables.value is True and view.dd_pagina.value == "mesas"
    view.modo_btns["local"].on_click(None)
    cfg = config.load_config()
    assert cfg["tables_enabled"] is False and cfg["pagina_inicial"] == "productos"
    assert view.sw_tables.value is False and view.dd_pagina.value == "productos"
    assert view.tables_box.visible is False and view.propina_box.visible is False
    assert view.divider_mesas.visible is False and view.divider_propina.visible is False
    assert cfg["ticket_prefix"] == "Ticket"
    # Datos intactos tras esconder: mesas y propina guardadas no se borran.
    assert cfg["tables"] and "propina_enabled" in cfg


def test_dialogo_primer_inicio_dos_modos(temp_db, tmp_path, monkeypatch):
    from flet_app import primer_inicio
    from flet_app.theme import get_theme
    from tests.test_mesas_r import FakePage
    monkeypatch.setattr(config, "CONFIG_PATH", str(tmp_path / "config.json"))
    config.save_config(dict(config.DEFAULT_CONFIG))
    page = FakePage()
    dlg = primer_inicio.abrir_dialogo_tipo_negocio(page, get_theme("lila"))
    textos = [c.content.controls[0].value for c in dlg.content.controls
              if hasattr(c, "content") and hasattr(c.content, "controls")]
    assert textos == ["Modo local", "Modo restorán"]
