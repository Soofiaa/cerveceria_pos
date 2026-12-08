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
    with pytest.raises(ValueError):
        us.create_user("X", "cajero", pin)


def test_pin_correcto_e_incorrecto(temp_db):
    us.create_user("Ana", "cajero", "4321")
    assert us.authenticate("Ana", "4321")["nombre"] == "Ana"
    assert us.authenticate("Ana", "1234") is None
    assert us.authenticate("Nadie", "4321") is None


def test_hash_no_contiene_el_pin_y_usa_sal(temp_db):
    a = us.create_user("Ana", "cajero", "987654")
    b = us.create_user("Beto", "cajero", "987654")
    assert "987654" not in _pin_hash(a)
    assert _pin_hash(a) != _pin_hash(b)  # sal distinta por usuario


def test_cajero_no_anula_en_servicio(temp_db):
    sale_id, _ = sales_service.cobrar_ticket(_ticket())
    cajero = us.get_user(us.create_user("Caja", "cajero", "1111"))
    session.iniciar(cajero)
    with pytest.raises(SinPermisoError):
        sales_service.annul_sale(sale_id)
    with db_manager.get_conn() as con:
        assert con.execute("SELECT status FROM sales WHERE id=?", (sale_id,)).fetchone()[0] == "pagada"


def test_cajero_no_anula_por_api(api):
    sale_id, _ = sales_service.cobrar_ticket(_ticket())
    cajero = us.create_user("Caja", "cajero", "1111")
    assert api.post(f"/api/sales/{sale_id}/annul", headers=_h(cajero)).status_code == 403
    assert api.post(f"/api/sales/{sale_id}/annul", headers=_h()).status_code == 403  # sin usuario
    assert api.post(f"/api/sales/{sale_id}/annul", headers=_h(1)).status_code == 200  # admin


def test_cajero_no_ve_ganancia(api):
    cajero = us.get_user(us.create_user("Caja", "cajero", "1111"))
    session.iniciar(cajero)
    with pytest.raises(SinPermisoError):
        report_service.summary("2020-01-01", "2030-12-31")
    r = api.get("/api/reports/summary?from=2020-01-01&to=2030-12-31", headers=_h(cajero["id"]))
    assert r.status_code == 403 and "profit" not in (r.get_json() or {})


def test_venta_guarda_user_id_y_reporte_muestra_quien(temp_db):
    tid = _ticket()  # crear productos es de admin
    cajero = us.get_user(us.create_user("Caja", "cajero", "1111"))
    session.iniciar(cajero)
    sale_id, _ = sales_service.cobrar_ticket(tid)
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
    # ni puede cobrar por API aunque la caja mande su id
    r = api.post(f"/api/tickets/{_ticket()}/charge", json={"pay_method": "efectivo"}, headers=_h(uid))
    assert r.status_code == 403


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
    us.create_user("Remota", "cajero", "2468")
    tid = _ticket()
    cliente = ApiClient("http://caja1:8780", _FlaskSession(api), token=TOKEN)
    session.cerrar()  # la sesion de la caja cliente parte vacia
    assert cliente.login("Remota", "0000") is None
    user = cliente.login("Remota", "2468")
    assert user["rol"] == "cajero"
    session.iniciar(user)
    sale_id, _ = cliente.cobrar(tid, "efectivo")
    with db_manager.get_conn() as con:
        assert con.execute("SELECT user_id FROM sales WHERE id=?", (sale_id,)).fetchone()[0] == user["id"]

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
