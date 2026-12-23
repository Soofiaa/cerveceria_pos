"""Cajero sin PIN, admin con PIN (decisión de Sofia, 2026-12-23, v0.2.3).

El cajero entra tocando su nombre, en la Caja 1 y en caja adicional; el
admin y el Developer siguen con PIN. El descuento del cajero sigue
pidiendo PIN de administrador.
"""

import types

import pytest

from core import config as core_config
from core import db_manager, sales_service, session
from core import product_service as ps
from core import ticket_service as ts
from core import turno_service
from core import user_service as us
from core.session import SinPermisoError
from flet_app import usuarios_view
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend

TOKEN = "clave-caja-test"


@pytest.fixture
def api(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    return create_app().test_client()


def _h():
    return {"X-Caja-Token": TOKEN, "X-Session-Token": ""}


# ---------- Core ----------

def test_cajero_entra_sin_pin_y_admin_no(temp_db):
    us.create_user("Ana", "admin", "1234")
    us.create_user("Caje", "cajero")  # sin PIN al crearlo
    assert us.authenticate("Caje")["rol"] == "cajero"
    assert us.authenticate("Caje", "")["rol"] == "cajero"
    assert us.authenticate("Ana") is None
    assert us.authenticate("Ana", "") is None
    assert us.authenticate("Ana", "0000") is None
    assert us.authenticate("Ana", "1234")["rol"] == "admin"


def test_cajero_viejo_con_pin_guardado_entra_sin_pedirlo(temp_db):
    uid = us.create_user("Viejo", "cajero", "1111")
    # Base de antes del cambio: la fila guarda el hash de un PIN real.
    with db_manager.get_conn() as con:
        con.execute("UPDATE users SET pin_hash=? WHERE id=?",
                    (us._hash_pin("1111"), uid))
        con.commit()
    assert us.authenticate("Viejo")["id"] == uid
    assert us.authenticate("Viejo", "9999")["id"] == uid  # ni se mira


def test_pin_que_venga_para_cajero_no_queda_como_clave(temp_db):
    uid = us.create_user("Caje", "cajero", "1357")
    with db_manager.get_conn() as con:
        pin_hash = con.execute(
            "SELECT pin_hash FROM users WHERE id=?", (uid,)).fetchone()[0]
    assert not us.verify_pin("1357", pin_hash)


def test_cajero_a_admin_exige_crear_pin_y_admin_a_cajero_lo_borra(temp_db):
    cajero = us.create_user("Caje", "cajero")
    with pytest.raises(ValueError):
        us.update_user_role(cajero, "admin")  # sin PIN nuevo no pasa
    with pytest.raises(ValueError):
        us.update_user_role(cajero, "admin", "12")  # PIN inválido tampoco
    us.update_user_role(cajero, "admin", "2468")
    assert us.authenticate("Caje") is None  # ahora admin: con PIN
    assert us.authenticate("Caje", "2468")["rol"] == "admin"

    us.update_user_role(cajero, "cajero")
    assert us.authenticate("Caje")["rol"] == "cajero"  # entra sin PIN
    with db_manager.get_conn() as con:
        pin_hash = con.execute(
            "SELECT pin_hash FROM users WHERE id=?", (cajero,)).fetchone()[0]
    assert not us.verify_pin("2468", pin_hash)  # el PIN viejo se borró


def test_cambiar_pin_de_cajero_se_rechaza(temp_db):
    cajero = us.create_user("Caje", "cajero")
    with pytest.raises(ValueError, match="no usa PIN"):
        us.update_user_pin(cajero, "1234")


def test_list_users_dice_quien_pide_pin(temp_db):
    us.create_user("Ana", "admin", "1234")
    us.create_user("Caje", "cajero")
    por_nombre = {u["nombre"]: u["requiere_pin"] for u in us.list_users()}
    assert por_nombre["Ana"] is True and por_nombre["Caje"] is False


def test_developer_sigue_con_pin_y_oculto(temp_db):
    us.create_user("Ana", "admin", "1234")
    dev = us.crear_developer("2468")
    assert us.authenticate("Developer") is None
    assert us.authenticate("Developer", "0000") is None
    assert us.authenticate("Developer", "2468")["id"] == dev
    assert "Developer" not in [u["nombre"] for u in us.list_users()]


def test_descuento_de_cajero_sigue_pidiendo_pin_admin(temp_db):
    us.create_user("Ana", "admin", "1234")
    cajero = us.get_user(us.create_user("Caje", "cajero"))
    p = ps.create_product("ProdDesc", 2000, stock=10)
    tid = ts.create_ticket()
    ts.add_item(tid, p, 1, 2000)
    turno_id = turno_service.get_open_turn(1, "Caja 1")["id"]
    session.iniciar(cajero)
    with pytest.raises(SinPermisoError):
        sales_service.cobrar_ticket(tid, turno_id=turno_id,
                                    descuento_tipo="porcentaje", descuento_valor=10)
    with pytest.raises(SinPermisoError):
        sales_service.cobrar_ticket(tid, turno_id=turno_id,
                                    descuento_tipo="porcentaje", descuento_valor=10,
                                    pin_admin="0000")
    sale_id, _ = sales_service.cobrar_ticket(
        tid, turno_id=turno_id, descuento_tipo="porcentaje",
        descuento_valor=10, pin_admin="1234")
    assert sale_id


# ---------- API (caja adicional) ----------

def test_api_cajero_sin_pin_emite_sesion_y_admin_sin_pin_no(api):
    us.create_user("Ana", "admin", "1234")
    us.create_user("Caje", "cajero")

    r = api.post("/api/login", json={"nombre": "Caje"}, headers=_h())
    assert r.status_code == 200, r.get_json()
    cuerpo = r.get_json()
    assert cuerpo["rol"] == "cajero" and cuerpo["session_token"]
    # La sesión del cajero sirve para negocio, sin ser admin.
    h = {"X-Caja-Token": TOKEN, "X-Session-Token": cuerpo["session_token"]}
    assert api.get("/api/products", headers=h).status_code == 200
    assert api.get("/api/reports/summary?from=2026-01-01&to=2026-01-02",
                   headers=h).status_code == 403

    for pin in (None, "", "0000"):
        r = api.post("/api/login", json={"nombre": "Ana", "pin": pin}, headers=_h())
        assert r.status_code == 403
    r = api.post("/api/login", json={"nombre": "Ana", "pin": "1234"}, headers=_h())
    assert r.status_code == 200 and r.get_json()["session_token"]


def test_api_rate_limit_sigue_para_admin(api):
    us.create_user("Ana", "admin", "1234")
    for _ in range(5):
        r = api.post("/api/login", json={"nombre": "Ana", "pin": "0000"}, headers=_h())
        assert r.status_code == 403
    r = api.post("/api/login", json={"nombre": "Ana", "pin": "1234"}, headers=_h())
    assert r.status_code == 429


def test_api_developer_no_entra_en_caja_adicional(api):
    us.create_user("Ana", "admin", "1234")
    us.crear_developer("2468")
    r = api.post("/api/login", json={"nombre": "Developer", "pin": "2468"},
                 headers=_h())
    assert r.status_code == 403


# ---------- Pantalla de login ----------

class _FakePage:
    def __init__(self):
        self.controls, self.overlay = [], []
        self.updates = 0

    def add(self, *c):
        self.controls.extend(c)

    def update(self):
        self.updates += 1


def _controles(control):
    yield control
    for hijo in getattr(control, "controls", None) or []:
        yield from _controles(hijo)
    contenido = getattr(control, "content", None)
    if contenido is not None:
        yield from _controles(contenido)


def test_login_ui_cajero_entra_al_elegirlo_sin_campo_pin(temp_db):
    us.create_user("Ana", "admin", "1234")
    us.create_user("Caje", "cajero")
    page = _FakePage()
    entraron = []
    usuarios_view.open_login(page, LocalBackend(), entraron.append)
    dlg = page.overlay[-1]
    dropdown = next(c for c in _controles(dlg)
                    if type(c).__name__ == "Dropdown")
    pin = next(c for c in _controles(dlg)
               if getattr(c, "label", None) == "PIN")

    dropdown.value = "Ana"
    dropdown.on_select(types.SimpleNamespace())
    assert pin.visible and not entraron  # admin: se le pide el PIN

    dropdown.value = "Caje"
    dropdown.on_select(types.SimpleNamespace())
    assert not pin.visible
    assert [u["nombre"] for u in entraron] == ["Caje"]  # entró directo
