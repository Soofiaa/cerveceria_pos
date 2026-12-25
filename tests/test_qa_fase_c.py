"""QA 0.2.2 Fase C: sesion API real (punto 6), CSV de caja adicional (10)
y QR de inventario solo admin en la Caja 1 (11).

La Caja 1 es la API real servida por el cliente de pruebas de Flask, sin
abrir puertos y con datos temporales (temp_db + config en tmp_path).
"""

import json
import time
import types

import flet as ft
import pytest

from core import config as core_config
from core import db_manager
from core import product_service as ps
from core import session
from core import user_service as us
from flet_app import api_server
from flet_app import main as pos_main
from flet_app.api_client import ApiError
from flet_app.api_server import create_app
from flet_app.backend import RemoteBackend
from flet_app.config_view import ConfigView
from flet_app.productos_view import ProductosView
from flet_app.theme import get_theme
from tests.test_api_client import FlaskSession

TOKEN = "clave-caja-1"
CAJA = "a" * 32
OTRA_CAJA = "b" * 32


class FakePage:
    def __init__(self):
        self.controls, self.overlay = [], []
        self.bgcolor = self.title = ""
        self.window = types.SimpleNamespace(width=1280, height=720, min_width=1000,
                                            min_height=650, maximized=False)
        self.updates = 0

    def add(self, *c):
        self.controls.extend(c)

    def update(self):
        self.updates += 1


@pytest.fixture
def red(temp_db, tmp_path, monkeypatch):
    """Caja 1 con admin y cajero reales (con PIN) y su API en memoria."""
    cfg = tmp_path / "config.json"
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(cfg))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    admin = us.create_user("Ana Admin", "admin", "1234")
    cajero = us.create_user("Caje", "cajero", "1111")
    app = create_app()
    return {"app": app, "web": app.test_client(), "cfg": cfg,
            "admin": admin, "cajero": cajero, "tmp": tmp_path}


def _h(token="", caja=CAJA, **extra):
    """Cabeceras de una caja adicional. Token de sesion vacio = sin sesion:
    el arnes de conftest no emite nada y la API debe rechazar el negocio."""
    return {"X-Caja-Token": TOKEN, "X-Caja-Id": caja,
            "X-Session-Token": token, **extra}


def _login(web, nombre, pin, caja=CAJA):
    r = web.post("/api/login", json={"nombre": nombre, "pin": pin}, headers=_h(caja=caja))
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def _remoto(red, caja=CAJA):
    sesion = FlaskSession(red["app"].test_client())
    return RemoteBackend("http://caja1:8780", sesion, TOKEN, caja_id=caja,
                         caja_nombre="Barra"), sesion


# ---------- Punto 6: identidad solo por token de sesion ----------

def test_users_sin_sesion_admin_solo_entrega_nombres_y_si_pide_pin(red):
    web = red["web"]
    sin_sesion = web.get("/api/users", headers=_h()).get_json()
    assert sin_sesion and all(set(u) == {"nombre", "requiere_pin"} for u in sin_sesion)
    pide_pin = {u["nombre"]: u["requiere_pin"] for u in sin_sesion}
    assert pide_pin["Ana Admin"] is True and pide_pin["Caje"] is False
    assert "Developer" not in [u["nombre"] for u in sin_sesion]

    token_cajero = _login(web, "Caje", "1111")["session_token"]
    como_cajero = web.get("/api/users", headers=_h(token_cajero)).get_json()
    assert all(set(u) == {"nombre", "requiere_pin"} for u in como_cajero)

    token_admin = _login(web, "Ana Admin", "1234")["session_token"]
    como_admin = web.get("/api/users", headers=_h(token_admin)).get_json()
    ana = next(u for u in como_admin if u["nombre"] == "Ana Admin")
    assert ana["id"] == red["admin"] and ana["rol"] == "admin"


def test_x_user_id_solo_ya_no_suplantar_admin(red):
    web = red["web"]
    # Con la clave de caja y el id del admin, sin entrar con PIN: nada de negocio.
    for llamada in (
            lambda: web.get("/api/products", headers=_h(**{"X-User-Id": str(red["admin"])})),
            lambda: web.post("/api/tickets", json={}, headers=_h(**{"X-User-Id": str(red["admin"])})),
            lambda: web.get("/api/reports/summary?from=2026-01-01&to=2026-01-02",
                            headers=_h(**{"X-User-Id": str(red["admin"])})),
            lambda: web.get("/api/products/export", headers=_h(**{"X-User-Id": str(red["admin"])})),
    ):
        assert llamada().status_code == 401

    # Sesion de cajero + X-User-Id de admin: manda la sesion, sigue cajero.
    token_cajero = _login(web, "Caje", "1111")["session_token"]
    h = _h(token_cajero, **{"X-User-Id": str(red["admin"])})
    assert web.get("/api/products", headers=h).status_code == 200
    assert web.get("/api/reports/summary?from=2026-01-01&to=2026-01-02",
                   headers=h).status_code == 403  # ganancia: solo admin
    assert web.get("/api/proveedores", headers=h).status_code == 403


def test_token_alterado_otra_caja_vencido_y_usuario_desactivado(red):
    web = red["web"]
    token = _login(web, "Ana Admin", "1234")["session_token"]
    assert web.get("/api/products", headers=_h(token)).status_code == 200
    # No la ultima letra: sus bits finales no cuentan en base64 y a veces daba la misma firma.
    alterado = token[:-10] + ("A" if token[-10] != "A" else "B") + token[-9:]
    assert web.get("/api/products", headers=_h(alterado)).status_code == 401
    # El token es de ESTA caja: en otra caja adicional no sirve.
    assert web.get("/api/products", headers=_h(token, caja=OTRA_CAJA)).status_code == 401
    # Vencido (emitido hace mas de la duracion de sesion).
    vencido = api_server._emitir_token_sesion(
        red["admin"], CAJA, ahora=time.time() - api_server.SESION_DURACION_S - 60)
    assert web.get("/api/products", headers=_h(vencido)).status_code == 401
    # Degradar rige al tiro (el rol se lee de la base, no del token).
    us.update_user_role(red["admin"], "cajero")
    assert web.get("/api/reports/summary?from=2026-01-01&to=2026-01-02",
                   headers=_h(token)).status_code == 403
    # Desactivar invalida la sesion.
    us.update_user_status(red["admin"], 0)
    assert web.get("/api/products", headers=_h(token)).status_code == 401


def test_login_limita_intentos_fallidos(red):
    web = red["web"]
    us.create_user("Limite", "admin", "1111")  # el limite protege el PIN del admin
    # Un acierto limpia la cuenta: 4 fallos, acierto, 4 fallos, acierto.
    for _ in range(2):
        for _ in range(4):
            r = web.post("/api/login", json={"nombre": "Limite", "pin": "9999"}, headers=_h())
            assert r.status_code == 403
        assert web.post("/api/login", json={"nombre": "Limite", "pin": "1111"},
                        headers=_h()).status_code == 200
    # 5 fallos seguidos bloquean: ni con el PIN bueno entra (429).
    for _ in range(5):
        assert web.post("/api/login", json={"nombre": "Limite", "pin": "9999"},
                        headers=_h()).status_code == 403
    r = web.post("/api/login", json={"nombre": "Limite", "pin": "1111"}, headers=_h())
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    assert "Demasiados intentos" in r.get_json()["error"]
    # El bloqueo es de ese usuario/caja: otra persona si entra.
    assert web.post("/api/login", json={"nombre": "Caje", "pin": "1111"},
                    headers=_h()).status_code == 200
    # Pasada la ventana, vuelve a entrar.
    with api_server._login_lock:
        for clave in list(api_server._login_fallos):
            api_server._login_fallos[clave] = [
                t - api_server.LOGIN_VENTANA_S - 1 for t in api_server._login_fallos[clave]]
    assert web.post("/api/login", json={"nombre": "Limite", "pin": "1111"},
                    headers=_h()).status_code == 200

    # El cliente propaga el 429 con su mensaje (no como "sin conexion").
    remoto, _ = _remoto(red)
    for _ in range(5):
        assert remoto.login("Limite", "9999") is None
    with pytest.raises(ApiError) as exc:
        remoto.login("Limite", "1111")
    assert exc.value.status == 429
    from flet_app.usuarios_view import _motivo_login
    assert "Demasiados intentos" in _motivo_login(exc.value)


def test_developer_sigue_fuera_de_la_api(red):
    web = red["web"]
    dev = us.crear_developer("2468")
    r = web.post("/api/login", json={"nombre": "Developer", "pin": "2468"}, headers=_h())
    assert r.status_code == 403 and "session_token" not in (r.get_json() or {})
    for ruta in ("/api/products", "/api/config", "/api/tickets", "/api/proveedores"):
        assert web.get(ruta, headers=_h(**{"X-User-Id": str(dev)})).status_code == 403, ruta
    assert "Developer" not in [u["nombre"] for u in web.get("/api/users", headers=_h()).get_json()]


# ---------- Caja adicional actualizada: punta a punta ----------

def test_caja_adicional_login_vender_turnos_productos_e_insignia(red):
    pid = ps.create_product("Rubia", 1500, stock=2, barcode="7801", min_stock=5)
    remoto, _ = _remoto(red)
    session.cerrar()  # caja adicional recien abierta, aun sin login
    # Antes del login solo arranque: config y nombres.
    assert remoto.config()["business_name"]
    assert all(set(u) == {"nombre", "requiere_pin"} for u in remoto.list_users())
    with pytest.raises(ApiError) as exc:
        remoto.list_products()
    assert exc.value.status == 401

    user = remoto.login("Caje", "1111")
    assert "session_token" not in user  # el token queda en el cliente, no en la sesion UI
    session.iniciar(user)

    # Turno propio de esta caja: abrir, vender, cerrar cuadrado.
    assert remoto.turno_actual() is None
    remoto.abrir_turno(10000)
    assert remoto.turno_actual()["fondo_inicial"] == 10000
    tid = remoto.create_ticket()
    remoto.add_item(tid, pid, 1, 1)
    sale_id, warnings = remoto.cobrar(tid, "efectivo")
    assert warnings == [] and ps.get_product(pid)["stock"] == 1
    assert remoto.receipt(sale_id)["total"] == 1500
    # Productos solo lectura + datos de la insignia de stock bajo.
    assert [p["name"] for p in remoto.list_products("rub")] == ["Rubia"]
    assert [p["name"] for p in remoto._request("GET", "/api/products/low-stock")] == ["Rubia"]
    view = ProductosView(FakePage(), backend=remoto)
    view.set_read_only(True)  # como lo deja main() en caja adicional
    view.load_data()
    assert view.btn_add.disabled is True
    assert any(r.cells[0].content.value == "Rubia" for r in view.table.rows)
    cierre = remoto.cerrar_turno(11500)
    assert cierre["diferencia"] == 0
    assert remoto.turno_actual() is None


def test_main_caja_adicional_no_toca_negocio_antes_del_login(red, monkeypatch):
    ps.create_product("Rubia", 1500, stock=10, barcode="7801")
    remoto, sesion = _remoto(red)
    llamadas = []
    original = sesion.request

    def request(method, url, **kw):
        llamadas.append((method, "/" + url.split("/", 3)[3].split("?")[0]))
        return original(method, url, **kw)

    sesion.request = request
    monkeypatch.setattr(pos_main, "make_backend",
                        lambda settings=None, session=None: remoto)
    monkeypatch.setattr(pos_main, "get_caja_settings",
                        lambda cfg=None: {"mode": "client", "server_url": "http://caja1:8780",
                                          "caja_number": 2, "caja_name": "Barra",
                                          "api_port": 8780, "api_token": TOKEN})
    session.cerrar()
    page = FakePage()
    pos_main.main(page)
    # Solo arranque (config/nombres): ningun endpoint de negocio sin sesion.
    assert llamadas and all(p in ("/api/health", "/api/config", "/api/users") for _m, p in llamadas), llamadas
    dlg = next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)
    elegido, _manual, pin = dlg.content.controls[0], dlg.content.controls[1], dlg.content.controls[2]
    assert [o.text for o in elegido.options] == ["AdminTest", "Ana Admin", "Caje"] or \
        set(o.text for o in elegido.options) == {"AdminTest", "Ana Admin", "Caje"}
    elegido.value, pin.value = "Caje", "1111"
    dlg.actions[-1].on_click(None)  # Entrar
    assert session.actual()["nombre"] == "Caje"
    # Tras el login recien se carga el negocio (ticket de la caja).
    assert any(p == "/api/tickets" for _m, p in llamadas)


# ---------- Punto 10: CSV desde la Caja 1, sin base local ----------

def test_csv_caja_adicional_sale_de_la_caja_1_sin_base_local(red, monkeypatch):
    ps.create_product("Cerveza Ñandú", 1500, purchase_price=900, stock=7,
                      barcode="7801", min_stock=2)
    remoto, sesion = _remoto(red)
    session.cerrar()
    session.iniciar(remoto.login("Caje", "1111"))

    # Guardia: abrir una base FUERA de una llamada a la API = base local.
    dentro = {"n": 0}
    abiertas = []
    real_get_conn = db_manager.get_conn
    original = sesion.request

    def request(*a, **k):
        dentro["n"] += 1
        try:
            return original(*a, **k)
        finally:
            dentro["n"] -= 1

    def get_conn_vigilada():
        if dentro["n"] == 0:
            abiertas.append(1)
            raise AssertionError("la caja adicional intento abrir una base local")
        return real_get_conn()

    sesion.request = request
    monkeypatch.setattr(db_manager, "get_conn", get_conn_vigilada)
    for mod in ("core.product_backup_service", "core.product_service"):
        monkeypatch.setattr(mod + ".get_conn", get_conn_vigilada)

    destino = red["tmp"] / "productos.csv"
    view = ProductosView(FakePage(), backend=remoto)
    view._save_csv_to(str(destino))
    assert abiertas == []
    assert not (red["tmp"] / "MiPOS" / "cerveceria.db").exists()
    texto = destino.read_text(encoding="utf-8-sig")
    assert texto.startswith("Nombre;PrecioVenta;")
    assert "Cerveza Ñandú;1500;900;7801;7;2;" in texto
    assert destino.read_bytes().startswith(b"\xef\xbb\xbf")  # BOM como el local


# ---------- Punto 11: QR de inventario solo admin en la Caja 1 ----------

def _cfg_guardada(red):
    return json.loads(red["cfg"].read_text(encoding="utf-8"))


def test_qr_productos_solo_admin_local_y_nota_en_caja_adicional(red):
    # Cajero en la Caja 1: ni boton ni nota, y no se genera clave.
    session.iniciar(us.get_user(red["cajero"]))
    view = ProductosView(FakePage())
    view.load_data()
    assert view.btn_telefono.visible is False and view.nota_telefono.visible is False
    view._open_telefono_dialog()
    assert "inventory_key" not in _cfg_guardada(red)

    # Admin en la Caja 1: boton y QR como siempre.
    session.iniciar(us.get_user(red["admin"]))
    view.load_data()
    assert view.btn_telefono.visible is True and view.nota_telefono.visible is False

    # Admin en caja adicional: nota, sin boton y sin clave/IP locales.
    remoto, _ = _remoto(red)
    session.cerrar()
    session.iniciar(remoto.login("Ana Admin", "1234"))
    view_remota = ProductosView(FakePage(), backend=remoto)
    view_remota.load_data()
    assert view_remota.btn_telefono.visible is False
    assert view_remota.nota_telefono.visible is True
    assert "Caja 1" in view_remota.nota_telefono.value
    view_remota._open_telefono_dialog()
    assert "inventory_key" not in _cfg_guardada(red)


def test_qr_configuracion_no_genera_clave_en_caja_adicional_ni_como_cajero(red):
    # Caja adicional (admin): nota visible, bloque oculto, nada generado.
    remoto, _ = _remoto(red)
    session.cerrar()
    session.iniciar(remoto.login("Ana Admin", "1234"))
    view = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None,
                      backend=remoto)
    assert view.inv_box.visible is False and view.inv_nota_remota.visible is True
    assert view._inventory_key_completo == "" and view.inv_url.value == ""
    view._armar_inv_url()
    assert view.inv_url.value == "" and view.qr_img.visible is False
    assert "inventory_key" not in _cfg_guardada(red)

    # Caja 1 como cajero: bloque oculto y sin clave; al entrar el admin, aparece.
    session.iniciar(us.get_user(red["cajero"]))
    local = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None)
    assert local.inv_box.visible is False and local._inventory_key_completo == ""
    assert "inventory_key" not in _cfg_guardada(red)
    session.iniciar(us.get_user(red["admin"]))
    local.refresh_inventario_session()
    assert local.inv_box.visible is True and local._inventory_key_completo
