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
    # Siempre hay salida: cargar la licencia o dejarlo para después.
    assert [b.content for b in dlg.actions] == ["Dejar para después", "Cargar licencia"]


def _boton_modo(dlg, etiqueta):
    return next(c for c in dlg.content.controls
                if hasattr(c, "content") and hasattr(c.content, "controls")
                and c.content.controls[0].value == etiqueta)


def _accion(dlg, texto):
    return next(b for b in dlg.actions if getattr(b, "content", None) == texto)


def test_modo_pendiente_solo_sin_elegir():
    assert config.modo_pendiente({"tipo_negocio": ""}) is True
    assert config.modo_pendiente({}) is True
    assert config.modo_pendiente({"tipo_negocio": "almacen"}) is False
    assert config.modo_pendiente({"tipo_negocio": "restoran"}) is False
    assert config.modo_pendiente({"tipo_negocio": "otro"}) is False  # elección vieja explícita


def test_dialogo_sin_licencia_no_atrapa_ni_revienta(temp_db, tmp_path, monkeypatch):
    """QA 1: en solo lectura elegir modo no guarda ni revienta, y hay salida."""
    from core import licencia
    from flet_app import primer_inicio
    from flet_app.theme import get_theme
    from tests.test_mesas_r import FakePage
    monkeypatch.setattr(config, "CONFIG_PATH", str(tmp_path / "config.json"))
    config.save_config(dict(config.DEFAULT_CONFIG))
    licencia.set_modo(licencia.SOLO_LECTURA, licencia.MENSAJE_SIN_LICENCIA)
    saltado, cargado = [], []
    page = FakePage()
    dlg = primer_inicio.abrir_dialogo_tipo_negocio(
        page, get_theme("lila"), on_saltar=lambda: saltado.append(True),
        on_cargar_licencia=lambda: cargado.append(True))
    _boton_modo(dlg, "Modo restorán").on_click(None)  # no revienta
    assert dlg.open is True  # sigue, pero con las salidas a la vista
    assert config.load_config()["tipo_negocio"] == ""  # no se guardó nada
    msg = dlg.content.controls[-1]
    assert msg.visible is True and "solo lectura" in msg.value
    _accion(dlg, "Dejar para después").on_click(None)
    assert dlg.open is False and saltado == [True] and cargado == []
    assert config.modo_pendiente(config.load_config())  # se vuelve a preguntar

    dlg2 = primer_inicio.abrir_dialogo_tipo_negocio(
        page, get_theme("lila"), on_cargar_licencia=lambda: cargado.append(True))
    _accion(dlg2, "Cargar licencia").on_click(None)
    assert dlg2.open is False and cargado == [True]


def test_sin_modo_no_se_ven_mesas_ni_propina(temp_db, tmp_path, monkeypatch):
    """QA 1: sin modo elegido, mesas+propina no aparecen juntas por accidente."""
    from flet_app import boletas as bol
    from flet_app.backend import LocalBackend
    from flet_app.config_view import ConfigView
    from flet_app.theme import get_theme
    from tests.test_mesas_r import FakePage
    monkeypatch.setattr(config, "CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setattr(bol, "list_windows_printers", lambda: [])
    config.save_config(dict(config.DEFAULT_CONFIG, tipo_negocio="",
                            tables_enabled=True, propina_enabled=True))
    view = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None,
                      backend=LocalBackend())
    assert view._modo_actual() is None
    assert view.tables_box.visible is False and view.propina_box.visible is False
    assert view.divider_mesas.visible is False and view.divider_propina.visible is False


def _login_admin(page, nombre="Ana", pin="1234"):
    import flet as ft
    dlg = next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)
    elegido, _manual, campo_pin = dlg.content.controls[:3]
    elegido.value, campo_pin.value = nombre, pin
    _accion(dlg, "Entrar").on_click(None)


def _dialogo_modo(page):
    import flet as ft
    return next((c for c in page.overlay
                 if isinstance(c, ft.AlertDialog) and c.open
                 and getattr(c.title, "value", None) == "Modo de trabajo"), None)


def _preparar_admin_y_config(tmp_path, monkeypatch, **cfg_extra):
    from core import session
    from core import user_service as us
    monkeypatch.setattr(config, "CONFIG_PATH", str(tmp_path / "config.json"))
    us.create_user("Ana", "admin", "1234")
    config.save_config(dict(config.DEFAULT_CONFIG, tipo_negocio="", **cfg_extra))
    session.cerrar()


def test_reabrir_tras_saltar_vuelve_a_preguntar_modo(temp_db, tmp_path, monkeypatch):
    """QA 1: saltar no marca el modo; al reabrir (config ya existía) pregunta de nuevo."""
    from core import session
    from flet_app import main as pos_main
    from tests.test_config_sin_guardar import FakePage, _pestanas
    _preparar_admin_y_config(tmp_path, monkeypatch)
    try:
        page = FakePage()
        pos_main.main(page)
        _login_admin(page)
        dlg = _dialogo_modo(page)
        assert dlg is not None
        _accion(dlg, "Dejar para después").on_click(None)
        assert _dialogo_modo(page) is None
        assert config.load_config()["tipo_negocio"] == ""

        session.cerrar()
        page2 = FakePage()
        pos_main.main(page2)
        _login_admin(page2)
        dlg2 = _dialogo_modo(page2)
        assert dlg2 is not None  # pregunta otra vez hasta que quede elegido
        _boton_modo(dlg2, "Modo local").on_click(None)
        assert config.load_config()["tipo_negocio"] == "almacen"
        assert _pestanas(page2)["Mesas"].visible is False
    finally:
        pos_main.apply_palette("lila")


def test_sin_licencia_cargar_licencia_y_restoran_refresca(temp_db, tmp_path, monkeypatch):
    """QA 1+2 de punta a punta: sin licencia no queda atrapado, carga la
    licencia, vuelve la pregunta, elige restorán y Mesas aparece al tiro
    con Configuración sincronizada (Guardar no pisa tables/página/modo)."""
    import asyncio
    import base64
    import json

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from core import licencia
    from flet_app import main as pos_main
    from tests.test_config_sin_guardar import FakePage, _area, _pestanas

    _preparar_admin_y_config(tmp_path, monkeypatch, tables=["Mesa 1", "Terraza"])
    priv = Ed25519PrivateKey.generate()
    pem = priv.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode("ascii")
    monkeypatch.setattr(licencia, "CLAVE_PUBLICA_PEM", pem)
    monkeypatch.setattr(licencia, "LICENCIA_PATH", str(tmp_path / "licencia.json"))
    payload = {"version": 1, "licencia_id": "L-QA", "local_nombre": "Bar",
               "plan": "mensual", "cajas": 1, "vence_en": "2099-01-01",
               "aviso_dias": 7, "gracia_dias": 10}
    canon = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                       ensure_ascii=False).encode("utf-8")
    firma = base64.urlsafe_b64encode(priv.sign(canon)).decode("ascii").rstrip("=")
    descarga = tmp_path / "descarga.json"
    descarga.write_text(json.dumps({"payload": payload, "firma": firma}), encoding="utf-8")

    licencia.set_modo(licencia.SOLO_LECTURA, licencia.MENSAJE_SIN_LICENCIA)
    try:
        page = FakePage()
        pos_main.main(page)
        _login_admin(page)
        dlg = _dialogo_modo(page)
        assert dlg is not None
        _boton_modo(dlg, "Modo restorán").on_click(None)  # en solo lectura: no revienta
        assert config.load_config()["tipo_negocio"] == ""
        _accion(dlg, "Cargar licencia").on_click(None)
        view = _area(page).controls[0].content
        assert view._seccion_actual == "Licencia"
        view.cargar_licencia(str(descarga))
        assert not licencia.solo_lectura()
        dlg2 = _dialogo_modo(page)
        assert dlg2 is not None  # con licencia cargada vuelve a preguntar
        _boton_modo(dlg2, "Modo restorán").on_click(None)

        cfg = config.load_config()
        assert cfg["tipo_negocio"] == "restoran" and cfg["tables_enabled"] is True
        assert _pestanas(page)["Mesas"].visible is True  # sin reiniciar

        asyncio.run(_pestanas(page)["Configuración"].on_click(None))
        view = _area(page).controls[0].content
        assert view.sw_tables.value is True and view.dd_pagina.value == "mesas"
        assert view.tables_box.visible is True and view.propina_box.visible is True
        assert view.theme_active == "cafe" and view.hay_cambios_pendientes() is False
        assert view._save() is True
        cfg = config.load_config()
        assert cfg["tipo_negocio"] == "restoran" and cfg["tables_enabled"] is True
        assert cfg["pagina_inicial"] == "mesas" and cfg["tables"] == ["Mesa 1", "Terraza"]
        assert cfg["ticket_prefix"] == "Mesa" and cfg["theme"] == "cafe"
    finally:
        licencia.set_modo("normal")
        pos_main.apply_palette("lila")
