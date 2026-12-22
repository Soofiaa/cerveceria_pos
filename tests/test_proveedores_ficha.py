"""Ficha de proveedores: datos de contacto y precios desde compras vigentes."""

import flet as ft
import pytest

from core import compras_service as cs
from core import config as core_config
from core import db_manager, licencia, session
from core import product_service as ps
from core import user_service as us
from flet_app.api_client import ApiClient, ApiError
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend
from flet_app.compras_view import ComprasView
from flet_app.theme import get_theme
from tests.test_flet_reportes_config import FakePage
from tests.test_usuarios_w import _FlaskSession

TOKEN = "tok-prov"


def test_migracion_ficha_idempotente_y_schema(temp_db):
    with db_manager.get_conn() as con:
        cols = {r[1] for r in con.execute("PRAGMA table_info(proveedores)")}
        version = con.execute("PRAGMA user_version").fetchone()[0]
    assert {"contacto", "correo", "sitio_web", "direccion", "notas"} <= cols
    assert db_manager.SCHEMA_VERSION >= 7 and version == db_manager.SCHEMA_VERSION
    db_manager.migrate_proveedores_ficha()
    db_manager.migrate_proveedores_ficha()


def test_crear_buscar_editar_y_desactivar(temp_db):
    pid = cs.create_proveedor(
        "Distribuidora Sur", rut="76.000.000-1", telefono="+56 9 1234 5678",
        contacto="María", correo="ventas@sur.cl", sitio_web="sur.cl",
        direccion="Camino 123", notas="Reparte martes")
    ficha = cs.get_proveedor(pid)
    assert ficha["contacto"] == "María" and ficha["sitio_web"] == "sur.cl"
    assert cs.url_sitio(ficha["sitio_web"]) == "https://sur.cl"
    assert cs.url_sitio("http://sur.cl") == "http://sur.cl"
    assert [p["id"] for p in cs.list_proveedores("maría")] == [pid]
    assert [p["id"] for p in cs.list_proveedores("camino")] == [pid]

    cs.update_proveedor(pid, "Distribuidora Sur", correo="nuevo@sur.cl", activo=False)
    assert cs.list_proveedores() == []
    assert cs.list_proveedores(incluir_inactivos=True)[0]["activo"] is False
    assert cs.get_proveedor(pid)["correo"] == "nuevo@sur.cl"

    with pytest.raises(ValueError, match="Ya existe"):
        cs.create_proveedor("distribuidora sur")
    with pytest.raises(ValueError, match="correo"):
        cs.create_proveedor("Otra", correo="sin-arroba")
    with pytest.raises(ValueError, match="sitio web"):
        cs.create_proveedor("Otra", sitio_web="javascript://x")
    with pytest.raises(ValueError, match="no existe"):
        cs.get_proveedor(999)


def test_productos_y_precios_desde_compras_vigentes(temp_db):
    prov = cs.create_proveedor("Sur")
    rubia = ps.create_product("Rubia", 1500, stock=0)
    queso = ps.create_product("Queso", 9990, stock=0, sale_mode="peso")
    cs.registrar_compra([{"product_id": rubia, "qty": 10, "costo_unitario": 800},
                         {"product_id": queso, "qty": 1000, "costo_unitario": 6000}], prov)
    segunda = cs.registrar_compra([{"product_id": rubia, "qty": 5, "costo_unitario": 900}], prov)["id"]
    anulada = cs.registrar_compra([{"product_id": rubia, "qty": 1, "costo_unitario": 2000}], prov)["id"]
    cs.anular_compra(anulada)

    productos = {p["product_name"]: p for p in cs.get_proveedor(prov)["productos"]}
    assert productos["Rubia"]["ultimo_costo"] == 900
    assert productos["Rubia"]["costo_anterior"] == 800
    assert productos["Rubia"]["veces"] == 2 and productos["Rubia"]["cantidad_total"] == 15
    assert productos["Queso"]["sale_mode"] == "peso"
    assert productos["Queso"]["cantidad_total"] == 1000
    assert segunda


def test_permisos_admin_y_solo_lectura(temp_db):
    prov = cs.create_proveedor("Sur")
    cajero = us.create_user("CajeProv", "cajero", "1357")
    for llamada in (lambda: cs.list_proveedores(user_id=cajero),
                    lambda: cs.get_proveedor(prov, user_id=cajero),
                    lambda: cs.create_proveedor("X", user_id=cajero),
                    lambda: cs.update_proveedor(prov, "Sur", user_id=cajero)):
        with pytest.raises(session.SinPermisoError):
            llamada()
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(licencia.SoloLecturaError):
        cs.update_proveedor(prov, "Sur")
    assert cs.get_proveedor(prov)["nombre"] == "Sur"  # leer sigue permitido


@pytest.fixture
def api(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    app = create_app()
    return ApiClient("http://caja1:8780", _FlaskSession(app.test_client()), token=TOKEN)


def test_api_paridad_proveedores(api):
    pid = api.create_proveedor("Sur", contacto="María", correo="ventas@sur.cl", sitio_web="sur.cl")
    local = LocalBackend()
    assert api.list_proveedores("maría", incluir_inactivos=True) == \
        local.list_proveedores("maría", incluir_inactivos=True)
    assert api.get_proveedor(pid) == local.get_proveedor(pid)
    editado = api.update_proveedor(pid, "Sur", contacto="Pedro", activo=False)
    assert editado["contacto"] == "Pedro" and editado["activo"] is False
    with pytest.raises(ApiError) as exc:
        api.get_proveedor(999)
    assert exc.value.status == 404


def _textos(controles):
    salida = []
    for c in controles:
        if isinstance(getattr(c, "value", None), str):
            salida.append(c.value)
        salida += _textos(getattr(c, "controls", []) or [])
        contenido = getattr(c, "content", None)
        if contenido is not None and not isinstance(contenido, str):
            salida += _textos([contenido])
        if isinstance(c, ft.ListTile):
            salida += _textos([c.title, c.subtitle])
    return salida


def test_ui_proveedores_ficha_y_nueva_compra_preseleccionada(temp_db):
    prov = cs.create_proveedor("Sur", telefono="+56 9 1111 2222", correo="ventas@sur.cl",
                               sitio_web="sur.cl", contacto="María")
    pid = ps.create_product("Rubia", 1500, stock=0)
    cs.registrar_compra([{"product_id": pid, "qty": 3, "costo_unitario": 800}], prov)
    view = ComprasView(FakePage(), get_theme("lila"), LocalBackend())
    assert view.btn_proveedores.content == "Proveedores"
    view.show_proveedores()
    assert any("Sur" in t for t in _textos(view.detalle.controls))
    view.show_proveedor(prov)
    textos = _textos(view.detalle.controls)
    assert any("Qué le compramos" in t for t in textos)
    assert any("Rubia: último $800" in t for t in textos)
    botones = [c.content for c in view.detalle.controls
               for c in ([c] if not isinstance(c, ft.Row) else c.controls)
               if isinstance(c, (ft.FilledButton, ft.OutlinedButton))]
    assert {"Llamar", "Correo", "Sitio web", "Nueva compra"} <= set(botones)
    view.show_nueva(prov)
    assert view.in_prov.value == str(prov)
    # Crear desde la ficha, sin pasar por una compra.
    view.show_proveedor()
    view.prov_campos["nombre"].value = "Norte"
    view.prov_campos["correo"].value = "hola@norte.cl"
    view._guardar_proveedor(None)
    assert [p["nombre"] for p in cs.list_proveedores()] == ["Norte", "Sur"]
