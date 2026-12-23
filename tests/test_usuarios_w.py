"""Fase W: usuarios con rol y PIN (servicio, sesion y API)."""

import pytest

from core import config as core_config
from core import db_manager, licencia, report_service, sales_service, session
from core import product_service as ps
from core import ticket_service as ts
from core import user_service as us
from core.session import SinPermisoError, SinSesionError
from flet_app.api_client import ApiClient
from flet_app.api_server import create_app

TOKEN = "tok-w"


@pytest.fixture
def sin_usuarios(temp_db):
    """Base sin usuarios ni sesion (como el primer arranque)."""
    session.cerrar()
    with db_manager.get_conn() as con:
        con.execute("DELETE FROM sales")
        con.execute("DELETE FROM turnos")
        con.execute("DELETE FROM users")
        con.commit()


@pytest.fixture
def api(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    return create_app().test_client()


def _h(uid=None):
    # Vacia = la caja no manda usuario (conftest solo completa la cabecera si falta).
    return {"X-Caja-Token": TOKEN, "X-User-Id": "" if uid is None else str(uid)}


def _ticket(price=2000):
    p = ps.create_product(f"Prod{price}", price, stock=10)
    tid = ts.create_ticket()
    ts.add_item(tid, p, 1, price)
    return tid


def _pin_hash(uid):
    with db_manager.get_conn() as con:
        return con.execute("SELECT pin_hash FROM users WHERE id=?", (uid,)).fetchone()[0]


def test_crear_admin_inicial(sin_usuarios):
    assert not us.has_admin()
    with pytest.raises(ValueError):
        us.create_user("Ana", "cajero", "1234")  # el primero debe ser admin
    uid = us.create_user("Ana", "admin", "1234")  # sin sesion: permitido solo el primero
    assert us.has_admin() and us.get_user(uid)["rol"] == "admin"
    with pytest.raises(SinSesionError):
        us.create_user("Beto", "cajero", "1234")  # ya hay admin: hace falta sesion de admin


def test_primer_admin_aun_en_solo_lectura(sin_usuarios):
    licencia.set_modo(licencia.SOLO_LECTURA)
    assert us.create_user("Ana", "admin", "1234")


@pytest.mark.parametrize("pin", ["123", "1234567", "abcd", "", "12 4"])
def test_pin_invalido(temp_db, pin):
    # Solo el admin usa PIN: su formato se valida al crearlo.
    with pytest.raises(ValueError):
        us.create_user("X", "admin", pin)


def test_pin_correcto_e_incorrecto(temp_db):
    us.create_user("Ana", "admin", "4321")
    assert us.authenticate("Ana", "4321")["nombre"] == "Ana"
    assert us.authenticate("Ana", "1234") is None
    assert us.authenticate("Ana") is None  # admin sin PIN no entra
    assert us.authenticate("Nadie", "4321") is None


def test_hash_no_contiene_el_pin_y_usa_sal(temp_db):
    a = us.create_user("Ana", "admin", "987654")
    b = us.create_user("Beto", "admin", "987654")
    assert "987654" not in _pin_hash(a)
    assert _pin_hash(a) != _pin_hash(b)  # sal distinta por usuario


def test_cajero_no_anula_en_servicio(temp_db):
    from core import turno_service
    turno_id = turno_service.get_open_turn(1, "Caja 1")["id"]
    sale_id, _ = sales_service.cobrar_ticket(_ticket(), turno_id=turno_id)
    cajero = us.get_user(us.create_user("Caja", "cajero", "1111"))
    session.iniciar(cajero)
    with pytest.raises(SinPermisoError):
        sales_service.annul_sale(sale_id)
    with db_manager.get_conn() as con:
        assert con.execute("SELECT status FROM sales WHERE id=?", (sale_id,)).fetchone()[0] == "pagada"


def test_cajero_no_anula_por_api(api):
    from core import turno_service
    turno_id = turno_service.get_open_turn(1, "Caja 1")["id"]
    sale_id, _ = sales_service.cobrar_ticket(_ticket(), turno_id=turno_id)
    cajero = us.create_user("Caja", "cajero", "1111")
    assert api.post(f"/api/sales/{sale_id}/annul", headers=_h(cajero)).status_code == 403
    assert api.post(f"/api/sales/{sale_id}/annul", headers=_h()).status_code == 401  # sin sesion (QA 0.2.2)
    assert api.post(f"/api/sales/{sale_id}/annul", headers=_h(1)).status_code == 200  # admin


def test_cajero_no_ve_ganancia(api):
    cajero = us.get_user(us.create_user("Caja", "cajero", "1111"))
    session.iniciar(cajero)
    with pytest.raises(SinPermisoError):
        report_service.summary("2020-01-01", "2030-12-31")
    r = api.get("/api/reports/summary?from=2020-01-01&to=2030-12-31", headers=_h(cajero["id"]))
    assert r.status_code == 403 and "profit" not in (r.get_json() or {})


def test_venta_guarda_user_id_y_reporte_muestra_quien(temp_db):
    from core import turno_service
    tid = _ticket()  # crear productos es de admin
    cajero = us.get_user(us.create_user("Caja", "cajero", "1111"))
    session.iniciar(cajero)
    turno_id = turno_service.get_open_turn(cajero["id"], "Caja 1")["id"]  # hereda el de la caja
    sale_id, _ = sales_service.cobrar_ticket(tid, turno_id=turno_id)
    with db_manager.get_conn() as con:
        assert con.execute("SELECT user_id FROM sales WHERE id=?", (sale_id,)).fetchone()[0] == cajero["id"]
    venta = next(v for v in report_service.list_sales("2020-01-01", "2030-12-31") if v["id"] == sale_id)
    assert venta["user_nombre"] == "Caja"


def test_venta_antigua_queda_sin_usuario(temp_db):
    with db_manager.get_conn() as con:
        con.execute("INSERT INTO sales (subtotal,total,pay_method,created_at) VALUES (1,1,'efectivo','2026-01-01 10:00:00')")
        con.commit()
    venta = report_service.list_sales("2026-01-01", "2026-01-01")[0]
    assert venta["user_nombre"] is None


def test_sin_sesion_no_se_vende(temp_db):
    tid = _ticket()
    session.cerrar()
    with pytest.raises(SinSesionError):
        sales_service.cobrar_ticket(tid)
    assert ts.get_ticket(tid) is not None


def test_ultimo_admin_protegido(sin_usuarios):
    admin = us.create_user("Ana", "admin", "1234")
    session.iniciar(us.get_user(admin))
    with pytest.raises(ValueError):
        us.update_user_status(admin, 0)
    with pytest.raises(ValueError):
        us.update_user_role(admin, "cajero")
    otro = us.create_user("Beto", "admin", "5678")
    us.update_user_role(admin, "cajero")  # ya no es el ultimo
    with pytest.raises(ValueError):
        us.update_user_status(otro, 0)


def test_cajero_no_gestiona_usuarios(temp_db):
    cajero = us.get_user(us.create_user("Caja", "cajero", "1111"))
    session.iniciar(cajero)
    with pytest.raises(SinPermisoError):
        us.create_user("Otro", "cajero", "2222")
    with pytest.raises(SinPermisoError):
        us.update_user_pin(cajero["id"], "3333")


def test_usuario_desactivado_no_entra(temp_db, api):
    uid = us.create_user("Caja", "cajero", "1111")
    us.update_user_status(uid, 0)
    assert us.authenticate("Caja", "1111") is None
    assert api.post("/api/login", json={"nombre": "Caja", "pin": "1111"}, headers=_h()).status_code == 403
    # ni puede cobrar por API aunque la caja mande su id: sin token de
    # sesion valido no hay identidad (QA 0.2.2)
    r = api.post(f"/api/tickets/{_ticket()}/charge", json={"pay_method": "efectivo"}, headers=_h(uid))
    assert r.status_code == 401


def test_solo_lectura_bloquea_tambien_al_admin(temp_db):
    tid = _ticket()
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(licencia.SoloLecturaError):
        sales_service.cobrar_ticket(tid)
    with pytest.raises(licencia.SoloLecturaError):
        us.create_user("Otro", "cajero", "2222")


class _FlaskSession:
    """requests.Session minimo sobre el cliente de pruebas de Flask."""

    def __init__(self, c):
        self._c = c

    def request(self, method, url, timeout=None, headers=None, json=None, params=None):
        r = self._c.open(url.split("8780", 1)[1], method=method, headers=headers, json=json, query_string=params)

        class R:
            status_code = r.status_code

            @staticmethod
            def json():
                return r.get_json()
        return R



def test_cobro_remoto_guarda_usuario(api):
    from core import turno_service
    uid = us.create_user('Remota', 'cajero', '2468')
    tid = _ticket()
    # Abrir turno para la caja cliente en el servidor
    # El usuario debe estar autenticado o pasar el id. Para el test, usar turno_service directamente.
    from conftest import CAJA_ID_TESTS  # Fase AR: el turno es de la caja cliente, no de la Caja 1
    turno_id = turno_service.get_open_turn(uid, caja_id=CAJA_ID_TESTS)['id']  # hereda el de su caja
    
    cliente = ApiClient('http://caja1:8780', _FlaskSession(api), token=TOKEN)
    session.cerrar()  # la sesion de la caja cliente parte vacia
    user = cliente.login('Remota', '')  # cajera: entra sin PIN
    assert user['rol'] == 'cajero'
    session.iniciar(user)
    # Ahora cobrar, mandando el turno_id si el API lo recibe, o el servidor lo busca?
    # El backend (ApiClient) manda X-User-Id, no turno_id.
    # Entonces el servidor debe buscar el turno abierto del usuario.
    # Corregir la implementacion en el servidor (api_server.py).
    sale_id, _ = cliente.cobrar(tid, 'efectivo')
    with db_manager.get_conn() as con:
        assert con.execute('SELECT user_id FROM sales WHERE id=?', (sale_id,)).fetchone()[0] == user['id']

# ---------- UI (main) ----------
def _main(page_cls_mod="tests.test_flet_reportes_config"):
    import importlib
    from flet_app import main as pos_main
    page = importlib.import_module(page_cls_mod).FakePage()
    try:
        pos_main.main(page)
    finally:
        pos_main.apply_palette("lila")
    return page


def _dialog_titles(page):
    import flet as ft
    return [c.title.value for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open]


def test_ui_sin_usuarios_pide_crear_admin(sin_usuarios, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    assert "Crear administrador" in _dialog_titles(_main())


def test_ui_sin_sesion_pide_login(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    session.cerrar()
    assert "Iniciar sesión" in _dialog_titles(_main())


def test_ui_cajero_no_ve_reportes_ni_configuracion(temp_db, tmp_path, monkeypatch):
    from tests.test_flet_reportes_config import _pestanas
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    session.iniciar(us.get_user(us.create_user("Caja", "cajero", "1111")))
    tabs = _pestanas(_main())
    assert tabs["POS"].visible is not False and tabs["Productos"].visible is not False
    assert tabs["Reportes"].visible is False and tabs["Configuración"].visible is False


# ---------- Caja cliente: corregir la conexion desde el login ----------
def _cliente_mal_configurado(api, tmp_path, monkeypatch):
    """Caja cliente cuya config apunta a una Caja 1 vieja con una clave vieja."""
    from flet_app import backend as backend_mod
    from flet_app import main as pos_main

    class Sesion:
        """La Caja 1 solo responde en caja1-nueva con la clave correcta."""

        def request(self, method, url, timeout=None, headers=None, json=None, params=None):
            import requests
            if not url.startswith("http://caja1-nueva:8780"):
                raise requests.ConnectionError("no hay nada en esa direccion")
            return _FlaskSession(api).request(method, url, headers=headers, json=json, params=params)

    cfg = dict(core_config.load_config(), mode="client", server_url="http://caja1-vieja:8780",
               api_token="clave-vieja")
    core_config.save_config(cfg, interno=True)
    monkeypatch.setattr(pos_main, "make_backend", lambda settings=None, session=None: backend_mod.RemoteBackend(
        settings["server_url"], Sesion(), settings["api_token"]))
    session.cerrar()


def _abiertos(page):
    import flet as ft
    return [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open]


def _boton(dlg, texto):
    return next(b for b in dlg.actions if getattr(b, "content", None) == texto or getattr(b, "text", None) == texto)


def test_login_de_caja_cliente_permite_corregir_la_conexion(api, tmp_path, monkeypatch):
    us.create_user("Remota", "cajero", "2468")
    _cliente_mal_configurado(api, tmp_path, monkeypatch)
    page = _main()
    (login,) = _abiertos(page)
    assert login.title.value == "Iniciar sesión" and login.content.controls[0].options == []

    _boton(login, "Conexión con la Caja 1").on_click(None)
    (conexion,) = _abiertos(page)
    assert conexion.title.value == "Conexión con la Caja 1"
    # Solo direccion y clave: nada mas de Configuracion
    campos = [c for c in conexion.content.controls if hasattr(c, "label")]
    assert [c.label for c in campos] == ["Dirección de la Caja 1", "Clave de la Caja 1"]

    campos[0].value, campos[1].value = "caja1-nueva", TOKEN
    _boton(conexion, "Guardar y reintentar").on_click(None)

    cfg = core_config.load_config()
    assert cfg["server_url"] == "http://caja1-nueva:8780" and cfg["api_token"] == TOKEN
    assert cfg["mode"] == "client" and cfg["business_name"] == core_config.DEFAULT_CONFIG["business_name"]
    (login2,) = _abiertos(page)
    elegido, pin = login2.content.controls[0], login2.content.controls[2]
    assert sorted([o.key for o in elegido.options]) == ["AdminTest", "Remota"]  # ya conecta con la Caja 1 nueva
    elegido.value, pin.value = "Remota", "2468"
    _boton(login2, "Entrar").on_click(None)
    # Un solo turno por caja: esta caja cliente ya tiene el suyo abierto
    # (conftest), la cajera lo hereda y no se le pide fondo.
    assert session.actual()["nombre"] == "Remota"
    assert _abiertos(page) == []


def test_conexion_invalida_no_se_guarda(api, tmp_path, monkeypatch):
    _cliente_mal_configurado(api, tmp_path, monkeypatch)
    page = _main()
    _boton(_abiertos(page)[0], "Conexión con la Caja 1").on_click(None)
    (conexion,) = _abiertos(page)
    url, clave = conexion.content.controls[1], conexion.content.controls[2]
    url.value, clave.value = "no es una direccion", TOKEN
    _boton(conexion, "Guardar y reintentar").on_click(None)
    assert conexion.content.controls[3].value and core_config.load_config()["server_url"] == "http://caja1-vieja:8780"
    _boton(conexion, "Cancelar").on_click(None)
    assert [d.title.value for d in _abiertos(page)] == ["Iniciar sesión"]


def test_sin_sesion_el_resto_de_configuracion_sigue_bloqueado(api, tmp_path, monkeypatch):
    from flet_app import multicaja
    _cliente_mal_configurado(api, tmp_path, monkeypatch)
    page = _main()
    tabs = __import__("tests.test_flet_reportes_config", fromlist=["_pestanas"])._pestanas(page)
    assert tabs["Configuración"].visible is False and tabs["Reportes"].visible is False
    with pytest.raises(SinSesionError):
        core_config.save_config(dict(core_config.load_config(), business_name="Hackeado"))
    with pytest.raises(SinSesionError):
        multicaja.save_caja_settings(mode="server")


def test_caja_1_no_ofrece_ni_acepta_cambiar_conexion_sin_sesion(temp_db, tmp_path, monkeypatch):
    from flet_app import multicaja
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    session.cerrar()
    (login,) = _abiertos(_main())
    assert not any(getattr(b, "content", None) == "Conexión con la Caja 1" for b in login.actions)
    with pytest.raises(ValueError):
        multicaja.save_client_connection("192.168.1.20", "x")  # una Caja 1 no se vuelve cliente asi


def test_dialogo_se_limpia_del_overlay(temp_db):
    import asyncio
    import flet as ft
    from flet_app.usuarios_view import _open, _close
    from tests.test_flet_reportes_config import FakePage
    page = FakePage()
    dlg = ft.AlertDialog(title=ft.Text("Test"))
    _open(page, dlg)
    assert dlg in page.overlay
    _close(page, dlg)
    asyncio.run(dlg.on_dismiss(None))
    assert dlg not in page.overlay


def _cerrar_como_flet(page):
    """Flet dispara on_dismiss en los dialogos que se cerraron; aqui a mano."""
    import asyncio
    import flet as ft
    for d in [c for c in page.overlay if isinstance(c, ft.AlertDialog) and not c.open and c.on_dismiss]:
        asyncio.run(d.on_dismiss(None))


def test_ui_crear_administrador_cierra_el_dialogo(sin_usuarios, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    page = _main()
    (dlg,) = _abiertos(page)
    assert dlg.title.value == "Crear administrador"
    _, nombre, pin, pin2, _ = dlg.content.controls
    nombre.value, pin.value, pin2.value = "Ana", "1234", "1234"
    dlg.actions[0].on_click(None)
    # Instalación: el Developer se creó solo y se pide su PIN de soporte;
    # saltarlo no bloquea y recién ahí entra el admin.
    (soporte,) = _abiertos(page)
    assert soporte.title.value == "PIN de soporte Developer"
    next(b for b in soporte.actions if getattr(b, "content", None) == "Ahora no").on_click(None)
    assert session.actual()["nombre"] == "Ana"
    # Primer inicio: antes del turno se pregunta el modo de trabajo; al
    # dejarlo para después queda el diálogo de apertura de turno (Fase Y).
    assert dlg.open is False
    (modo,) = _abiertos(page)
    assert modo.title.value == "Modo de trabajo"
    next(b for b in modo.actions
         if getattr(b, "content", None) == "Dejar para después").on_click(None)
    assert [d.title.value for d in _abiertos(page)] == ["Abrir Turno"]
    _cerrar_como_flet(page)
    assert dlg not in page.overlay


def test_ui_login_cierra_el_dialogo(temp_db, tmp_path, monkeypatch):
    from core import turno_service
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    cajero = us.create_user("Caja", "cajero", "1111")
    # Este test mide solo el cierre del login: con turno ya abierto no se pide el fondo.
    # la caja ya tiene turno abierto (conftest): lo hereda, no se pide fondo
    session.cerrar()
    page = _main()
    (dlg,) = _abiertos(page)
    elegido, pin = dlg.content.controls[0], dlg.content.controls[2]
    elegido.value, pin.value = "Caja", "1111"
    _boton(dlg, "Entrar").on_click(None)
    assert session.actual()["nombre"] == "Caja"
    assert dlg.open is False and _abiertos(page) == []
    _cerrar_como_flet(page)
    assert dlg not in page.overlay


def test_list_users_ordena_admins_primero_y_alfabetico(temp_db):
    # El conftest siembra AdminTest (id=1); se borran para controlar el orden.
    from core import db_manager
    with db_manager.get_conn() as con:
        con.execute("DELETE FROM turnos")
        con.execute("DELETE FROM users")
        con.commit()
    us.create_user("Zoe", "admin", "1234")
    carlos = us.create_user("carlos", "cajero", "1234")
    us.create_user("Ana", "admin", "1234")
    us.create_user("Bruno", "cajero", "1234")
    us.update_user_status(carlos, 0)  # un cajero desactivado

    assert [u["nombre"] for u in us.list_users()] == ["Ana", "Zoe", "Bruno", "carlos"]
    assert [u["nombre"] for u in us.list_users(solo_activos=True)] == ["Ana", "Zoe", "Bruno"]

@pytest.fixture
def turno_abierto():
    from core import db_manager, turno_service
    with db_manager.get_conn() as con:
        con.execute("DELETE FROM turnos WHERE user_id=1 AND caja='Caja 1'")
        con.commit()
    return turno_service.open_turn(1, "Caja 1", 10000)

def test_cajero_no_anula_en_servicio_con_turno(temp_db, turno_abierto):
    from core import turno_service
    tid = _ticket()
    sales_service.cobrar_ticket(tid, turno_id=turno_abierto)
    
    cajero = us.get_user(us.create_user('Caja', 'cajero', '1111'))
    session.iniciar(cajero)
    turno_cajero = turno_service.get_open_turn(cajero['id'], 'Caja 1')['id']  # hereda el de la caja
    
    with pytest.raises(SinPermisoError):
        sales_service.annul_sale(1)
    with db_manager.get_conn() as con:
        assert con.execute('SELECT status FROM sales WHERE id=?', (1,)).fetchone()[0] == 'pagada'

def test_venta_guarda_user_id_y_turno_id(temp_db):
    from core import turno_service
    tid = _ticket()
    cajero = us.get_user(us.create_user('Caja', 'cajero', '1111'))
    session.iniciar(cajero)
    turno_cajero = turno_service.get_open_turn(cajero['id'], 'Caja 1')['id']  # hereda el de la caja
    
    sale_id, _ = sales_service.cobrar_ticket(tid, turno_id=turno_cajero)
    with db_manager.get_conn() as con:
        row = con.execute('SELECT user_id, turno_id FROM sales WHERE id=?', (sale_id,)).fetchone()
        assert row[0] == cajero['id']
        assert row[1] == turno_cajero
