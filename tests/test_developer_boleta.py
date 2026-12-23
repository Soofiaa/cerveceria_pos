"""Usuario Developer oculto: solo Boleta electrónica, sin permiso a nada más."""

import pytest

from core import compras_service, config as core_config, db_manager, fiado_service, licencia
from core import product_service as ps
from core import report_service, sales_service, session, ticket_service as ts, turno_service
from core import user_service as us
from core.session import SinPermisoError
from flet_app import boletas as bol
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend
from flet_app.config_view import ConfigView
from flet_app.theme import get_theme
from tests.test_flet_reportes_config import FakePage, _area, _pestanas

TOKEN = "token-developer-tests"


@pytest.fixture
def cfg_file(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(path))
    monkeypatch.setattr(bol, "list_windows_printers", lambda: [])
    return path


@pytest.fixture
def developer(temp_db):
    uid = us.crear_developer("2468")
    return us.get_user(uid)


def _como_developer(developer):
    session.iniciar(developer)
    return developer


def test_creacion_solo_despues_del_admin_y_oculto(temp_db):
    with db_manager.get_conn() as con:
        con.execute("DELETE FROM turnos")
        con.execute("DELETE FROM users")
        con.commit()
    session.cerrar()
    with pytest.raises(ValueError):
        us.crear_developer("2468")  # todavía no hay admin del local
    admin = us.create_user("Ana", "admin", "1234")
    # El código ya creó el Developer oculto, sin PIN utilizable todavía.
    assert us.existe_developer() and us.developer_pin_pendiente()
    assert us.authenticate("Developer", "2468") is None
    session.iniciar(us.get_user(admin))
    dev = us.crear_developer("2468")
    assert not us.developer_pin_pendiente()
    assert us.existe_developer()
    with pytest.raises(ValueError):
        us.crear_developer("1357")  # uno solo
    assert us.authenticate("developer", "2468")["id"] == dev
    assert us.authenticate("Developer", "0000") is None
    assert "Developer" not in [u["nombre"] for u in us.list_users()]
    assert "Developer" not in [u["nombre"] for u in us.list_users(solo_activos=True)]
    with pytest.raises(ValueError):
        us.create_user("Developer", "cajero", "1111")  # nombre reservado
    with pytest.raises(ValueError):
        us.create_user("Otro", "developer", "1111")  # rol no creable por UI normal
    # El admin no puede tocarlo.
    for fn in (lambda: us.update_user_pin(dev, "9999"),
               lambda: us.update_user_status(dev, 0),
               lambda: us.update_user_role(dev, "cajero")):
        with pytest.raises(SinPermisoError):
            fn()
    # No cuenta como admin: Ana sigue siendo la última administradora.
    with pytest.raises(ValueError):
        us.update_user_status(admin, 0)


def test_developer_sin_permiso_a_nada_mas(temp_db, developer):
    p = ps.create_product("Bebida", 2000, stock=10)
    tid = ts.create_ticket()
    ts.add_item(tid, p, 1, 2000)
    turno_admin = turno_service.get_open_turn(1, "Caja 1")["id"]
    _como_developer(developer)
    assert session.es_developer() and not session.es_admin()
    for fn in (session.exigir_admin, session.exigir_sesion,
               lambda: sales_service.cobrar_ticket(tid, turno_id=turno_admin),
               lambda: turno_service.open_turn(developer["id"], "Caja 1", 0),
               lambda: turno_service.close_turn(turno_admin, 0, developer["id"]),
               lambda: ps.list_products(), lambda: ps.create_product("X", 100),
               lambda: ts.list_open_tickets(), lambda: ts.create_ticket(),
               lambda: compras_service.list_proveedores(),
               lambda: fiado_service.list_clientes(),
               lambda: report_service.summary("2020-01-01", "2030-12-31"),
               lambda: us.create_user("Otro", "cajero", "1111"),
               lambda: core_config.save_config(dict(core_config.load_config(), theme="rosa"))):
        with pytest.raises(SinPermisoError):
            fn()


def test_pin_developer_no_autoriza_descuentos(temp_db, developer):
    p = ps.create_product("Bebida", 2000, stock=10)
    tid = ts.create_ticket()
    ts.add_item(tid, p, 1, 2000)
    cajero = us.get_user(us.create_user("Caja", "cajero", "1111"))
    session.iniciar(cajero)
    turno = turno_service.get_open_turn(cajero["id"], "Caja 1")["id"]  # hereda el de la caja
    with pytest.raises(SinPermisoError):
        sales_service.cobrar_ticket(tid, turno_id=turno, descuento_tipo="porcentaje",
                                    descuento_valor=10, pin_admin="2468")


def test_guardar_boleta_solo_developer_y_solo_dte(temp_db, cfg_file, developer):
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, business_name="Almacén Sur",
                                 theme="rosa", dte_giro="viejo"))
    with pytest.raises(SinPermisoError):
        core_config.guardar_boleta_electronica({"dte_giro": "nuevo"})  # admin no
    _como_developer(developer)
    with pytest.raises(ValueError):
        core_config.guardar_boleta_electronica({"business_name": "Hackeado"})
    cfg = core_config.guardar_boleta_electronica({
        "dte_enabled": True, "dte_proveedor": "openfactura", "dte_ambiente": "sandbox",
        "openfactura_apikey": "clave-secreta", "dte_giro": "Minimarket"})
    assert cfg["dte_enabled"] is True and cfg["dte_giro"] == "Minimarket"
    assert cfg["business_name"] == "Almacén Sur" and cfg["theme"] == "rosa"  # resto intacto
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(licencia.SoloLecturaError):
        core_config.guardar_boleta_electronica({"dte_giro": "otro"})


def test_admin_ve_candado_sin_clave_y_guardar_preserva_dte(temp_db, cfg_file):
    core_config.save_config(dict(
        core_config.DEFAULT_CONFIG, business_name="Almacén Sur", dte_enabled=True,
        dte_proveedor="openfactura", dte_ambiente="produccion",
        openfactura_apikey="clave-secreta", dte_giro="Minimarket"))
    view = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None,
                      backend=LocalBackend())
    assert "Boleta electrónica" in view._secciones and "Boleta" not in view._secciones
    assert view.dte_locked_box.visible is True and view.dte_box.visible is False
    assert view._tab_btns["Boleta electrónica"].icon is not None  # candado
    # Nada poblado para el admin: ni valores ni clave.
    assert view.sw_dte.value is False and view.dd_dte_proveedor.value == "simulacion"
    assert view.in_dte_giro.value == "" and view.in_of_apikey.value == ""
    assert view.in_of_apikey.hint_text == "" and view._of_apikey == ""
    view.in_name.value = "Almacén Norte"
    view._save()
    cfg = core_config.load_config()
    assert cfg["business_name"] == "Almacén Norte"
    assert cfg["dte_enabled"] is True and cfg["dte_proveedor"] == "openfactura"
    assert cfg["dte_ambiente"] == "produccion" and cfg["openfactura_apikey"] == "clave-secreta"
    assert cfg["dte_giro"] == "Minimarket"


def test_developer_ve_solo_boleta_y_guarda(temp_db, cfg_file, developer):
    core_config.save_config(dict(
        core_config.DEFAULT_CONFIG, business_name="Almacén Sur", theme="rosa",
        dte_proveedor="openfactura", openfactura_apikey="clave-secreta", dte_giro="Minimarket"))
    _como_developer(developer)
    view = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None,
                      backend=LocalBackend())
    assert view.dte_box.visible is True and view.dte_locked_box.visible is False
    assert view.dd_dte_proveedor.value == "openfactura" and view.in_dte_giro.value == "Minimarket"
    assert view.in_of_apikey.value == "" and view.in_of_apikey.hint_text == "Guardada"
    visibles = [n for n, b in view._tab_btns.items() if b.visible]
    assert visibles == ["Boleta electrónica"]
    view._mostrar_seccion("Negocio")  # ni a la fuerza
    assert view._seccion_actual == "Boleta electrónica"
    view.sw_dte.value = True
    view.in_dte_comuna.value = "Melipilla"
    view._save()
    cfg = core_config.load_config()
    assert cfg["dte_enabled"] is True and cfg["dte_comuna"] == "Melipilla"
    assert cfg["openfactura_apikey"] == "clave-secreta"  # campo vacío conserva
    assert cfg["business_name"] == "Almacén Sur" and cfg["theme"] == "rosa"


def test_cambio_pin_propio_developer(temp_db, developer):
    with pytest.raises(SinPermisoError):
        us.cambiar_pin_developer("2468", "1357")  # sesión admin no
    _como_developer(developer)
    with pytest.raises(ValueError):
        us.cambiar_pin_developer("0000", "1357")
    us.cambiar_pin_developer("2468", "1357")
    assert us.authenticate("Developer", "2468") is None
    assert us.authenticate("Developer", "1357")["id"] == developer["id"]


def test_api_developer_no_entra_ni_opera(temp_db, cfg_file, developer):
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN), interno=True)
    api = create_app().test_client()
    h = {"X-Caja-Token": TOKEN, "X-User-Id": str(developer["id"])}
    r = api.post("/api/login", json={"nombre": "Developer", "pin": "2468"},
                 headers={"X-Caja-Token": TOKEN, "X-User-Id": ""})
    assert r.status_code == 403
    users = api.get("/api/users", headers={"X-Caja-Token": TOKEN, "X-User-Id": ""}).get_json()
    assert "Developer" not in [u["nombre"] for u in users]
    for ruta in ("/api/products", "/api/config", "/api/tickets",
                 "/api/reports/summary?from=2020-01-01&to=2030-12-31", "/api/proveedores"):
        assert api.get(ruta, headers=h).status_code == 403, ruta
    assert api.post("/api/tickets/1/charge", json={"pay_method": "efectivo"},
                    headers=h).status_code == 403


def _abiertos(page):
    import flet as ft
    return [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open]


def test_login_sin_sesion_no_define_pin_developer(temp_db, cfg_file):
    """QA 7: con el PIN pendiente, en el login sin sesión ya no se puede fijar."""
    from flet_app import usuarios_view
    db_manager.bootstrap()  # con admin presente crea el Developer pendiente
    assert us.developer_pin_pendiente()
    session.cerrar()
    page, entrados = FakePage(), []
    usuarios_view.open_login(page, LocalBackend(), entrados.append)
    (dlg,) = _abiertos(page)
    elegido, manual, pin, btn_otro = dlg.content.controls[:4]
    assert "Developer" not in [o.key for o in elegido.options]
    btn_otro.on_click(None)
    manual.value = "Developer"
    next(b for b in dlg.actions if getattr(b, "content", None) == "Entrar").on_click(None)
    (sigue_login,) = _abiertos(page)  # no se abrió el diálogo para definirlo
    assert sigue_login is dlg and entrados == []
    error = dlg.content.controls[4]
    assert "administrador" in error.value and "Usuarios" in error.value
    assert us.developer_pin_pendiente()  # sigue pendiente, nadie lo fijó
    assert us.authenticate("Developer", "2468") is None


def test_crear_developer_exige_admin_con_sesion(temp_db, cfg_file):
    """QA 7 en core: sin sesión o como cajero no se define; como admin sí."""
    db_manager.bootstrap()
    assert us.developer_pin_pendiente()
    session.cerrar()
    with pytest.raises(PermissionError):
        us.crear_developer("2468")
    # Crear el cajero exige admin: se crea con la sesión admin de temp_db.
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})
    cajero = us.get_user(us.create_user("Caja", "cajero", "1111"))
    session.iniciar(cajero)
    with pytest.raises(PermissionError):
        us.crear_developer("2468")
    assert us.developer_pin_pendiente()
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})
    dev = us.crear_developer("2468")
    assert us.authenticate("Developer", "2468")["id"] == dev


def test_login_developer_existente_y_remoto_sin_opcion(temp_db, cfg_file, developer):
    from flet_app import usuarios_view
    session.cerrar()
    page, entrados = FakePage(), []
    usuarios_view.open_login(page, LocalBackend(), entrados.append)
    (dlg,) = _abiertos(page)
    _, manual, pin, btn_otro = dlg.content.controls[:4]
    btn_otro.on_click(None)
    manual.value, pin.value = "Developer", "2468"
    next(b for b in dlg.actions if getattr(b, "content", None) == "Entrar").on_click(None)
    assert entrados[0]["rol"] == "developer"

    class Remoto:
        is_remote = True
        def list_users(self):
            return []
    page2 = FakePage()
    usuarios_view.open_login(page2, Remoto(), lambda u: None)
    (dlg2,) = _abiertos(page2)
    assert dlg2.content.controls[3].visible is False  # sin ingreso manual en caja adicional


def test_ui_developer_directo_a_boleta_sin_nav_ni_ayuda(temp_db, cfg_file, developer):
    from flet_app import main as pos_main
    _como_developer(developer)
    page = FakePage()
    try:
        pos_main.main(page)
    finally:
        pos_main.apply_palette("lila")
    tabs = _pestanas(page)
    assert all(t.visible is False for t in tabs.values())
    area = _area(page)
    config_view = area.controls[0].content
    assert isinstance(config_view, ConfigView)
    assert config_view._seccion_actual == "Boleta electrónica"
    assert config_view.dte_box.visible is True
    assert _abiertos(page) == []  # sin pedir turno


def test_migracion_base_antigua_acepta_rol_developer(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "vieja.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, nombre TEXT NOT NULL UNIQUE, "
                "rol TEXT NOT NULL CHECK (rol IN ('admin', 'cajero')), "
                "pin_hash TEXT NOT NULL, activo INTEGER NOT NULL DEFAULT 1)")
    con.execute("INSERT INTO users VALUES (1, 'Ana', 'admin', 'hash', 1)")
    con.commit(); con.close()
    monkeypatch.setattr(db_manager, "DB_PATH", str(path))
    db_manager.migrate_users_rol_developer()
    db_manager.migrate_users_rol_developer()  # idempotente
    db_manager.migrate_developer_oculto()  # base existente con admin: se crea solo
    db_manager.migrate_developer_oculto()  # idempotente, no duplica
    with db_manager.get_conn() as con:
        assert con.execute("SELECT nombre, rol, activo, pin_pendiente FROM users ORDER BY id").fetchall() == [
            ("Ana", "admin", 1, 0), ("Developer", "developer", 0, 1)]


def test_bootstrap_crea_developer_oculto_sin_pin_una_sola_vez(temp_db):
    db_manager.bootstrap()  # base existente con admin: aparece solo
    with db_manager.get_conn() as con:
        filas = con.execute(
            "SELECT id, pin_hash, activo, pin_pendiente FROM users WHERE rol = 'developer'").fetchall()
    assert len(filas) == 1
    dev_id, pin_hash, activo, pendiente = filas[0]
    assert activo == 0 and pendiente == 1
    assert us.developer_pin_pendiente()
    for pin in ("0000", "1234", "2468", "999999"):
        assert us.authenticate("Developer", pin) is None  # sin PIN utilizable
    assert "Developer" not in [u["nombre"] for u in us.list_users()]
    assert us.has_admin()  # no cuenta como admin ni lo reemplaza
    db_manager.bootstrap()  # idempotente: misma fila, mismo hash
    with db_manager.get_conn() as con:
        assert con.execute(
            "SELECT id, pin_hash FROM users WHERE rol = 'developer'").fetchall() == [(dev_id, pin_hash)]
    # Definir el PIN activa esa misma fila, no crea otra.
    assert us.crear_developer("2468") == dev_id
    assert us.authenticate("Developer", "2468")["id"] == dev_id
    db_manager.bootstrap()  # ya activado: no se pisa
    assert us.authenticate("Developer", "2468")["id"] == dev_id
    with pytest.raises(ValueError):
        us.crear_developer("1357")


def _sin_usuarios():
    with db_manager.get_conn() as con:
        con.execute("DELETE FROM turnos")
        con.execute("DELETE FROM users")
        con.commit()
    session.cerrar()


def test_primer_admin_pide_pin_soporte_y_saltar_deja_pendiente(temp_db, cfg_file):
    from flet_app import usuarios_view
    _sin_usuarios()
    page, entrados = FakePage(), []
    usuarios_view.open_first_admin(page, entrados.append)
    (dlg,) = _abiertos(page)
    _, nombre, pin, pin2, _ = dlg.content.controls
    nombre.value, pin.value, pin2.value = "Ana", "1234", "1234"
    next(b for b in dlg.actions if getattr(b, "content", None) == "Crear y entrar").on_click(None)
    (soporte,) = _abiertos(page)
    assert soporte.title.value == "PIN de soporte Developer"
    assert entrados == []  # todavía en la instalación
    next(b for b in soporte.actions if getattr(b, "content", None) == "Ahora no").on_click(None)
    assert entrados and entrados[0]["rol"] == "admin"  # saltar no bloquea
    assert us.developer_pin_pendiente()
    # Después lo define el admin con sesión, desde Usuarios (no en el login).
    session.iniciar(entrados[0])
    page2 = FakePage()
    usuarios_view.open_users_admin(page2)
    (usuarios,) = _abiertos(page2)
    btn = next(c for c in usuarios.content.controls
               if getattr(c, "content", None) == "Definir PIN de soporte Developer")
    assert btn.visible is True
    btn.on_click(None)
    definir = next(d for d in _abiertos(page2) if d.title.value == "PIN de soporte Developer")
    _, pin1, pin2, _ = definir.content.controls
    pin1.value = pin2.value = "2468"
    next(b for b in definir.actions if getattr(b, "content", None) == "Guardar PIN").on_click(None)
    assert not us.developer_pin_pendiente()
    assert us.authenticate("Developer", "2468")["rol"] == "developer"
    assert btn.visible is False  # ya no está pendiente


def test_primer_admin_define_pin_soporte_al_instalar(temp_db, cfg_file):
    from flet_app import usuarios_view
    _sin_usuarios()
    page, entrados = FakePage(), []
    usuarios_view.open_first_admin(page, entrados.append)
    (dlg,) = _abiertos(page)
    _, nombre, pin, pin2, _ = dlg.content.controls
    nombre.value, pin.value, pin2.value = "Ana", "1234", "1234"
    next(b for b in dlg.actions if getattr(b, "content", None) == "Crear y entrar").on_click(None)
    (soporte,) = _abiertos(page)
    _, pin1, pin2, _ = soporte.content.controls
    pin1.value = pin2.value = "2468"
    next(b for b in soporte.actions if getattr(b, "content", None) == "Guardar PIN").on_click(None)
    # Sigue entrando el admin recién creado, no el Developer.
    assert entrados and entrados[0]["nombre"] == "Ana" and entrados[0]["rol"] == "admin"
    assert us.authenticate("Developer", "2468")["rol"] == "developer"
