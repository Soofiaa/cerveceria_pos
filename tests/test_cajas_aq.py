"""Fase AQ: cupos de cajas cliente segun la licencia (Caja 1)."""

import base64
import json
import sqlite3
import threading

import flet as ft
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from core import cajas_service as cs
from core import config as core_config
from core import db_manager, licencia, session
from core import user_service as us
from flet_app import multicaja, usuarios_view
from flet_app.api_client import ApiError
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend, RemoteBackend, make_backend
from flet_app.config_view import ConfigView
from flet_app.theme import get_theme
from tests.test_flet_reportes_config import FakePage
from tests.test_usuarios_w import _FlaskSession

TOKEN = "tok-aq"
A, B, C = "a" * 32, "b" * 32, "c" * 32
_PRIV = Ed25519PrivateKey.generate()
_PEM = _PRIV.public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode("ascii")


@pytest.fixture
def caja1(temp_db, tmp_path, monkeypatch, cupos_reales):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN, mode="server"))
    monkeypatch.setattr(licencia, "LICENCIA_PATH", str(tmp_path / "licencia.json"))
    monkeypatch.setattr(licencia, "CLAVE_PUBLICA_PEM", _PEM)
    return create_app().test_client()


def _licencia(cajas, vence="2099-01-01"):
    payload = {"version": 1, "licencia_id": "L-AQ", "local_nombre": "Bar", "plan": "mensual",
               "cajas": cajas, "vence_en": vence, "aviso_dias": 7, "gracia_dias": 10}
    canon = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    firma = base64.urlsafe_b64encode(_PRIV.sign(canon)).decode("ascii").rstrip("=")
    with open(licencia.LICENCIA_PATH, "w", encoding="utf-8") as f:
        json.dump({"payload": payload, "firma": firma}, f)


def _get(c, caja_id, nombre="", ruta="/api/products", **kw):
    return c.get(ruta, headers={"X-Caja-Token": TOKEN, "X-Caja-Id": caja_id, "X-Caja-Equipo": nombre}, **kw)


def _filas():
    with db_manager.get_conn() as con:
        return con.execute("SELECT caja_id, nombre, primera_vez, ultima_vez FROM cajas_cliente ORDER BY id").fetchall()


# ---------- id de la caja ----------
def test_id_se_genera_una_vez_y_se_guarda(tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, mode="client", server_url="http://x:8780",
                                 api_token="t"))
    a = multicaja.ensure_caja_id()
    assert cs.ID_RE.fullmatch(a) and multicaja.ensure_caja_id() == a
    assert core_config.load_config()["caja_id"] == a and core_config.load_config()["api_token"] == "t"
    b = make_backend()
    assert b._headers["X-Caja-Id"] == a and b._headers["X-Caja-Token"] == "t"


def test_corregir_conexion_conserva_el_id(tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, mode="client", server_url="http://x:8780",
                                 api_token="t"))
    b = make_backend()
    multicaja.save_client_connection("http://y:8780", "nueva")
    b._headers["X-Caja-Token"] = "nueva"  # lo mismo que hace open_connection
    assert b._headers["X-Caja-Id"] == core_config.load_config()["caja_id"]


# ---------- cupos por licencia ----------
@pytest.mark.parametrize("cajas, entran", [(1, 0), (2, 1), (3, 2)])
def test_licencia_de_n_cajas_admite_n_menos_1(caja1, cajas, entran):
    _licencia(cajas)
    codigos = [_get(caja1, x).status_code for x in (A, B, C)]
    assert codigos == [200] * entran + [401] * (3 - entran)
    assert len(_filas()) == entran


def test_mensaje_sin_cupo_claro(caja1):
    _licencia(2)
    assert _get(caja1, A).status_code == 200
    r = _get(caja1, B)
    msg = r.get_json()["error"]
    assert r.status_code == 401
    assert "2 cajas" in msg and "libera un cupo" in msg and "amplía la licencia" in msg


def test_sin_licencia_es_1_caja(caja1):
    r = _get(caja1, A)
    assert r.status_code == 401 and "1 caja" in r.get_json()["error"]
    assert _filas() == []


def test_licencia_alterada_es_1_caja(caja1):
    _licencia(3)
    with open(licencia.LICENCIA_PATH, encoding="utf-8") as f:
        datos = json.load(f)
    datos["payload"]["cajas"] = 9
    with open(licencia.LICENCIA_PATH, "w", encoding="utf-8") as f:
        json.dump(datos, f)
    assert cs.cajas_licencia() == 1


def test_vencida_o_solo_lectura_usa_sus_cajas_y_no_escribe(caja1):
    _licencia(2, vence="2020-01-01")
    licencia.set_modo(licencia.SOLO_LECTURA)
    assert _get(caja1, A).status_code == 200  # entra (lee)
    r = caja1.post("/api/tickets", json={"name": "X"}, headers={"X-Caja-Token": TOKEN, "X-Caja-Id": A})
    assert r.status_code == 403  # la escalera sigue bloqueando la escritura
    assert _get(caja1, B).status_code == 401


def test_ultimo_cupo_con_concurrencia(caja1):
    _licencia(2)
    ids = [f"{i:032x}" for i in range(1, 9)]
    resultados, barrera = {}, threading.Barrier(len(ids))

    def pedir(x):
        barrera.wait()
        try:
            cs.admitir(x, "c")
            resultados[x] = "ok"
        except cs.CajaRechazada:
            resultados[x] = "no"

    hilos = [threading.Thread(target=pedir, args=(x,)) for x in ids]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert list(resultados.values()).count("ok") == 1
    assert len(_filas()) == 1


def test_caja_conocida_entra_con_otro_nombre_o_ip(caja1):
    _licencia(2)
    assert _get(caja1, A, "Caja 2").status_code == 200
    assert _get(caja1, A, "Barra", environ_base={"REMOTE_ADDR": "10.9.9.9"}).status_code == 200
    assert _filas()[0][:2] == (A, "Barra") and len(_filas()) == 1


def test_ultima_vez_no_se_escribe_en_cada_llamada(caja1):
    _licencia(2)
    _get(caja1, A)
    with db_manager.get_conn() as con:
        con.execute("UPDATE cajas_cliente SET ultima_vez = '2026-01-01 00:00:00'")
        con.commit()
    cs.ULTIMA_VEZ_CADA, antes = 10 ** 9, cs.ULTIMA_VEZ_CADA  # "reciente": no se toca
    try:
        _get(caja1, A)
        assert _filas()[0][3] == "2026-01-01 00:00:00"
    finally:
        cs.ULTIMA_VEZ_CADA = antes
    _get(caja1, A)  # vieja: se actualiza
    assert _filas()[0][3] > "2026-01-01 00:00:00"


def test_telefono_health_e_inventario_publico_no_usan_cupo(caja1):
    core_config.save_config({**core_config.load_config(), "inventory_key": "inv"})
    assert caja1.get("/api/health").status_code == 200
    assert caja1.get("/api/inventory", headers={"X-Inventory-Key": "inv", "X-Caja-Id": A}).status_code == 200
    assert caja1.get("/inventario").status_code == 200
    assert _filas() == []


def test_clave_mala_no_registra(caja1):
    _licencia(3)
    r = caja1.get("/api/products", headers={"X-Caja-Token": "mala", "X-Caja-Id": A})
    assert r.status_code == 401 and _filas() == []


@pytest.mark.parametrize("malo", ["", "corto", "A" * 32, "g" * 32, "a" * 33])
def test_id_invalido_se_rechaza_y_no_registra(caja1, malo):
    _licencia(3)
    r = _get(caja1, malo)
    assert r.status_code == 401 and r.get_json()["error"] == cs.MSG_ID
    assert _filas() == []


@pytest.mark.parametrize("malo", ["a" * 32 + "\n", None, 123])
def test_id_invalido_en_el_servicio(caja1, malo):
    _licencia(3)
    with pytest.raises(cs.CajaRechazada):
        cs.admitir(malo)
    assert _filas() == []


# ---------- cambios de licencia ----------
def test_bajar_licencia_no_borra_y_bloquea_las_ultimas(caja1):
    _licencia(3)
    assert [_get(caja1, x).status_code for x in (A, B)] == [200, 200]
    _licencia(2)
    assert _get(caja1, A).status_code == 200  # la primera conserva el cupo
    assert _get(caja1, B).status_code == 401
    assert len(_filas()) == 2
    d = cs.listar()
    assert d["usados"] == 1 and [c["bloqueada"] for c in d["clientes"]] == [False, True]
    _licencia(3)  # subir: B vuelve sin hacer nada
    assert _get(caja1, B).status_code == 200 and _get(caja1, C).status_code == 401
    _licencia(4)
    assert _get(caja1, C).status_code == 200


def test_liberar_cupo_y_registrar_otra(caja1):
    _licencia(2)
    _get(caja1, A)
    assert _get(caja1, B).status_code == 401
    assert cs.liberar(A) is True and cs.liberar(A) is False
    assert _get(caja1, B).status_code == 200
    assert _get(caja1, A).status_code == 401  # A volveria como nueva, sin cupo


def test_liberar_solo_admin_y_solo_caja1(caja1):
    _licencia(2)
    _get(caja1, A)
    uid = us.create_user("Caje", "cajero", "1357")
    session.iniciar(us.get_user(uid))
    with pytest.raises(session.SinPermisoError):
        cs.liberar(A)
    session.cerrar()
    with pytest.raises(session.SinSesionError):
        cs.liberar(A)
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})
    core_config.save_config({**core_config.load_config(), "mode": "client"})
    with pytest.raises(cs.CajaRechazada):
        cs.liberar(A)
    assert len(_filas()) == 1


def test_api_no_permite_liberar(caja1):
    reglas = [r.rule for r in create_app().url_map.iter_rules()]
    assert not any("cupo" in r or "cajas_cliente" in r or "liberar" in r for r in reglas)
    assert not hasattr(RemoteBackend("http://x:8780"), "liberar") and not hasattr(LocalBackend(), "liberar")


# ---------- migracion ----------
def test_migracion_idempotente_y_version(caja1):
    assert db_manager.SCHEMA_VERSION >= 2  # 3 desde la Fase AR
    _licencia(2)
    _get(caja1, A)
    db_manager.migrar()
    db_manager.migrar()
    with db_manager.get_conn() as con:
        assert con.execute("PRAGMA user_version").fetchone()[0] == db_manager.SCHEMA_VERSION
    assert len(_filas()) == 1


def test_migracion_desde_base_v1(tmp_path):
    p = str(tmp_path / "v1.db")
    with db_manager.usar_base(p):
        db_manager.migrar()
        with db_manager.get_conn() as con:
            con.execute("DROP TABLE cajas_cliente")
            con.execute("PRAGMA user_version = 1")
            con.commit()
        db_manager.migrar()
        with db_manager.get_conn() as con:
            assert con.execute("PRAGMA user_version").fetchone()[0] == db_manager.SCHEMA_VERSION
            con.execute("SELECT caja_id, nombre, primera_vez, ultima_vez FROM cajas_cliente").fetchall()


# ---------- caja cliente rechazada ----------
def test_caja_rechazada_ve_el_motivo_en_el_login_y_no_pierde_config(caja1, tmp_path, monkeypatch):
    _licencia(1)
    remoto = RemoteBackend("http://caja1:8780", _FlaskSession(caja1), TOKEN, caja_id=A, caja_nombre="Caja ñ")
    session.cerrar()
    with pytest.raises(ApiError) as e:
        remoto.list_users()
    assert e.value.status == 401 and "no tiene cupo" in str(e.value)
    page = FakePage()
    usuarios_view.open_login(page, remoto, lambda u: None)
    dlg = next(c for c in page.overlay if isinstance(c, ft.AlertDialog))
    error = dlg.content.controls[5].value
    assert "no tiene cupo" in error and "libera un cupo" in error
    assert core_config.load_config()["api_token"] == TOKEN  # nada se borro
    assert _filas() == []


def test_motivo_login_sin_red_sigue_igual():
    from flet_app.api_client import SinConexion
    assert "Sin conexión" in usuarios_view._motivo_login(SinConexion("x"))
    assert "Sin conexión" in usuarios_view._motivo_login(ApiError("boom", 400))


def test_paridad_local_y_remota(caja1):
    _licencia(2)
    remoto = RemoteBackend("http://caja1:8780", _FlaskSession(caja1), TOKEN, caja_id=A, caja_nombre="Caja 2")
    local = LocalBackend()
    assert [p["name"] for p in remoto.list_products()] == [p["name"] for p in local.list_products()]
    assert _filas()[0][:2] == (A, "Caja 2")  # la remota ocupa cupo; la local no


# ---------- Configuracion ----------
def test_config_caja1_muestra_cupos_y_libera_con_confirmacion(caja1):
    _licencia(2)
    _get(caja1, A, "Barra")
    page = FakePage()
    view = ConfigView(page, get_theme("lila"), lambda n: None, lambda c: None, backend=LocalBackend())
    assert view.cajas_box.visible is True
    assert "2 cajas" in view.cajas_info.value and "1 caja adicional" in view.cajas_info.value and "1 de 1" in view.cajas_info.value
    fila = view.cajas_list.controls[0]
    assert "Barra" in fila.controls[0].value and A[:8] in fila.controls[0].value
    fila.controls[1].on_click(None)
    dlg = next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)
    dlg.actions[1].on_click(None)  # Cancelar
    assert len(_filas()) == 1
    view.pedir_liberar(cs.listar()["clientes"][0])
    dlg = next(c for c in reversed(page.overlay) if isinstance(c, ft.AlertDialog) and c.open)
    dlg.actions[0].on_click(None)  # Liberar
    assert _filas() == [] and view.cajas_msg.value == "Cupo liberado."


def test_config_cajero_no_libera(caja1):
    _licencia(2)
    _get(caja1, A)
    view = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None, backend=LocalBackend())
    uid = us.create_user("Caje", "cajero", "1357")
    session.iniciar(us.get_user(uid))
    view.liberar(A)
    assert len(_filas()) == 1 and view.cajas_msg.visible


def test_config_caja_cliente_no_ve_cupos(caja1):
    remoto = RemoteBackend("http://caja1:8780", _FlaskSession(caja1), TOKEN, caja_id=A)
    view = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None, backend=remoto)
    assert view.cajas_box.visible is False


def test_config_sin_tabla_no_se_cae(tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setattr(cs, "listar", lambda: (_ for _ in ()).throw(sqlite3.OperationalError("x")))
    view = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None, backend=LocalBackend())
    assert "No se pudieron leer" in view.cajas_info.value
