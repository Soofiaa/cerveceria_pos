"""0.2.17: PIN opcional para cajeros. Apagado (por defecto) todo sigue como lo decidio Sofia."""
import flet as ft
import pytest

from core import borrados_service as bs
from core import cola_ventas as cola
from core import config as core_config
from core import copia_caja1 as copia
from core import db_manager, limite_pin, session
from core import user_service as us
from flet_app import copia_auto, envio_ventas, usuarios_view
from flet_app.api_client import ApiError
from flet_app.backend import LocalBackend
from flet_app.theme import get_theme
from tests.test_modo_cliente import FakePage, _dialogs
from tests.test_vender_sin_caja1_0212 import _backend, _controles, _cortar, _q, _vender, b, prods, red  # noqa: F401


def _pin(on=True):
    """Lo enciende el admin en la Caja 1, este quien este en la caja adicional."""
    quien = session.actual()
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})
    core_config.save_config(dict(core_config.load_config(), cajero_pin_enabled=on))
    if quien:
        session.iniciar(dict(quien, activo=1))


@pytest.fixture
def local(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG))
    us.create_user("Ana", "admin", "1234")
    us.create_user("Vale", "cajero")
    return LocalBackend()


@pytest.fixture
def caja2(b, red):  # noqa: F811
    """Caja adicional al dia, con PIN de cajeros encendido y Vale con su PIN creado."""
    us.create_user("Ana", "admin", "1234")
    us.create_user("Vale", "cajero")
    us.create_user("Leo", "cajero")
    _pin()
    us.crear_pin_cajero("Vale", "2468", "1234")
    assert copia_auto.actualizar(b)
    return b


def _reabrir(red, b2=None):  # noqa: F811
    session.cerrar()
    b2 = _backend(red)
    b2.start()
    return b2


# ---------- interruptor ----------
def test_apagado_por_defecto_el_cajero_entra_solo_con_su_nombre(local):
    assert core_config.DEFAULT_CONFIG["cajero_pin_enabled"] is False
    assert local.login("Vale", "")["rol"] == "cajero"
    assert {u["nombre"]: u["requiere_pin"] for u in local.list_users()}["Vale"] is False


def test_encendido_crea_su_pin_la_primera_vez_y_despues_se_lo_piden(local):
    _pin()
    u = next(x for x in local.list_users() if x["nombre"] == "Vale")
    assert u["requiere_pin"] and u["crear_pin"]
    assert local.login("Vale", "") is None and local.login("Vale", "2468") is None
    with pytest.raises(ValueError, match="4 y 6"):
        local.login("Vale", "12", crear=True, pin_admin="1234")
    assert local.login("Vale", "2468", crear=True, pin_admin="1234")["nombre"] == "Vale"
    assert local.login("Vale", "") is None and local.login("Vale", "1111") is None
    assert local.login("Vale", "2468")["nombre"] == "Vale"
    assert not next(x for x in local.list_users() if x["nombre"] == "Vale")["crear_pin"]


def test_nadie_le_pisa_el_pin_a_otro(local):
    _pin()
    us.crear_pin_cajero("Vale", "2468", "1234")
    for nombre in ("Vale", "Ana", "Developer", "Nadie"):
        with pytest.raises(ValueError):
            us.crear_pin_cajero(nombre, "9999", "1234")
    assert local.login("Vale", "2468") and local.login("Ana", "1234")
    _pin(False)
    us.create_user("Leo", "cajero")
    with pytest.raises(ValueError):
        us.crear_pin_cajero("Leo", "9999", "1234")


def test_un_hash_viejo_no_cuenta_como_pin_creado(local):
    """Bases anteriores a la 0.2.3 guardan un PIN real del cajero que nadie recuerda."""
    with db_manager.get_conn() as con:
        con.execute("UPDATE users SET pin_hash=? WHERE nombre='Vale'", (us._hash_pin("1111"),))
        con.commit()
    _pin()
    assert local.login("Vale", "1111") is None
    assert local.login("Vale", "2468", crear=True, pin_admin="1234")


def test_apagar_y_volver_a_encender_conserva_el_pin(local):
    _pin()
    us.crear_pin_cajero("Vale", "2468", "1234")
    _pin(False)
    assert local.login("Vale", "")
    _pin()
    assert local.login("Vale", "") is None and local.login("Vale", "2468")


def test_si_lo_olvida_el_admin_lo_borra_y_crea_otro(local):
    _pin()
    us.crear_pin_cajero("Vale", "2468", "1234")
    uid = local.login("Vale", "2468")["id"]
    us.borrar_pin_cajero(uid)
    assert local.login("Vale", "2468") is None and local.login("Vale", "1357", crear=True, pin_admin="1234")
    session.iniciar(us.get_user(uid))
    with pytest.raises(PermissionError):
        us.borrar_pin_cajero(uid)


def test_cambiar_de_rol_no_deja_un_pin_a_medias(local):
    _pin()
    uid = next(u["id"] for u in us.list_users() if u["nombre"] == "Vale")
    us.crear_pin_cajero("Vale", "2468", "1234")
    us.update_user_role(uid, "admin", "7777")
    us.update_user_role(uid, "cajero")
    assert next(u for u in us.list_users() if u["id"] == uid)["crear_pin"]


# ---------- intentos ----------
@pytest.mark.parametrize("nombre,bueno", [("Vale", "2468"), ("Ana", "1234")])
def test_caja1_cinco_fallos_bloquean_a_esa_persona_y_no_a_las_demas(local, nombre, bueno):
    _pin()
    us.crear_pin_cajero("Vale", "2468", "1234")
    for _ in range(5):
        assert local.login(nombre, "0000") is None
    with pytest.raises(limite_pin.PinBloqueado) as exc:
        local.login(nombre, bueno)
    assert "administrador" not in str(exc.value)
    otro, pin = ("Ana", "1234") if nombre == "Vale" else ("Vale", "2468")
    assert local.login(otro, pin)
    _pin(False)
    assert local.login("Vale", "")  # sin PIN no hay nada que adivinar


def test_caja_adicional_mismo_limite(caja2):
    for _ in range(5):
        assert caja2.login("Vale", "0000") is None
    with pytest.raises(ApiError) as exc:
        caja2.login("Vale", "2468")
    assert exc.value.status == 429


# ---------- caja adicional ----------
def test_caja_adicional_crea_y_pide_el_pin(caja2):
    por = {u["nombre"]: u for u in caja2._request("GET", "/api/users")}
    assert por["Leo"]["crear_pin"] and "crear_pin" not in por["Vale"]
    assert caja2.login("Leo", "") is None
    assert caja2.login("Leo", "1357", crear=True, pin_admin="1234")["nombre"] == "Leo" and caja2._session_token
    assert caja2.login("Leo", "1357") and caja2.login("Vale", "") is None and caja2.login("Vale", "2468")


def test_sin_conexion_entra_sin_pin_vende_y_queda_anotado(caja2, red, prods):  # noqa: F811
    red.alive = False
    b2 = _reabrir(red)
    assert {u["nombre"]: u["requiere_pin"] for u in b2.list_users()}["Vale"] is False
    session.iniciar(b2.login("Vale", ""))
    _vender(b2, prods["bebida"])
    assert [e["tipo"] for e in cola.borrados_por_enviar()] == ["ingreso_sin_pin"]


def test_en_la_caja_adicional_no_queda_nada_del_pin(caja2, red):  # noqa: F811
    _cortar(caja2, red)
    with open(copia.ruta(), "rb") as f:
        crudo = f.read()
    hash_ = _q("SELECT pin_hash FROM users WHERE nombre='Vale'")[0][0]
    assert b"2468" not in crudo and hash_.encode() not in crudo and b"pin_hash" not in crudo


def test_al_volver_sigue_vendiendo_y_pide_el_pin_sin_gastar_intentos(caja2, red, prods):  # noqa: F811
    red.alive = False
    b2 = _reabrir(red)
    session.iniciar(b2.login("Vale", ""))
    _vender(b2, prods["bebida"])
    red.alive = True
    for _ in range(8):
        envio_ventas.vuelta(b2)
        b2.ping()
    assert b2.falta_pin and b2.sin_caja1
    _vender(b2, prods["bebida"])  # nada se frena mientras tanto
    assert _q("SELECT COUNT(*) FROM sales") == [(0,)] and cola.resumen()["n"] == 2
    assert {u["nombre"]: u["requiere_pin"] for u in b2.list_users()}["Vale"] is True
    assert b2.login("Vale", "0000") is None  # sigue afuera, pero no bloqueada por los reintentos
    session.iniciar(b2.login("Vale", "2468"))
    envio_ventas.vuelta(b2)
    assert not b2.falta_pin and not b2.sin_caja1 and cola.resumen()["n"] == 0
    assert _q("SELECT COUNT(*) FROM sales") == [(2,)]
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})
    r = bs.listar("2000-01-01", "2999-12-31")
    assert [(f["tipo"], f["usuario"], f["caja"]) for f in r["filas"]] == [("ingreso_sin_pin", "Vale", "Caja 2")]
    assert (r["n"], r["total"]) == (0, 0)


def test_quien_ya_estaba_dentro_no_escribe_nada_al_volver(caja2, red, prods):  # noqa: F811
    session.iniciar(caja2.login("Vale", "2468"))
    caja2.turno_actual()
    _cortar(caja2, red)
    _vender(caja2, prods["bebida"])
    red.alive = True
    envio_ventas.vuelta(caja2)
    assert not caja2.falta_pin and not caja2.sin_caja1 and cola.resumen()["n"] == 0
    assert cola.borrados_por_enviar() == []


def test_si_lo_encienden_durante_el_corte_tambien_lo_pide_al_volver(caja2, red):  # noqa: F811
    _pin(False)
    assert copia_auto.actualizar(caja2)
    red.alive = False
    b2 = _reabrir(red)
    session.iniciar(b2.login("Vale", ""))
    _pin()
    red.alive = True
    envio_ventas.vuelta(b2)
    assert b2.falta_pin and b2.sin_caja1


def test_si_lo_apagan_durante_el_corte_vuelve_solo(caja2, red):  # noqa: F811
    red.alive = False
    b2 = _reabrir(red)
    session.iniciar(b2.login("Vale", ""))
    _pin(False)
    red.alive = True
    envio_ventas.vuelta(b2)
    assert not b2.falta_pin and not b2.sin_caja1 and b2._session_token


# ---------- pantalla ----------
def _abrir(backend):
    page, listo = FakePage(), []
    usuarios_view.open_login(page, backend, listo.append)
    dlg = _dialogs(page)[-1]
    cs = list(_controles(dlg.content))
    dd = next(c for c in cs if isinstance(c, ft.Dropdown))
    return page, listo, dlg, dd, [c for c in cs if isinstance(c, ft.TextField)], cs


def _entrar(dlg):
    next(a for a in dlg.actions if a.content == "Entrar" or getattr(a, "text", None) == "Entrar").on_click(None)


def test_pantalla_crea_el_pin_repitiendolo(local):
    _pin()
    page, listo, dlg, dd, campos, cs = _abrir(local)
    dd.value = "Vale"
    dd.on_select(None)
    pin, pin2, admin = [c for c in campos if c.password]
    assert pin.visible and pin2.visible and admin.visible and not listo and "Crea tu PIN" in pin.label
    pin.value, pin2.value = "2468", "2469"
    _entrar(dlg)
    assert not listo and any("no coinciden" in (c.value or "") for c in cs if isinstance(c, ft.Text))
    pin2.value = "2468"
    _entrar(dlg)
    assert not listo and any("PIN de un administrador" in (c.value or "") for c in cs if isinstance(c, ft.Text))
    admin.value = "0000"
    _entrar(dlg)
    assert not listo and admin.value == "" and pin.value == "2468"  # solo se repite el del administrador
    admin.value = "1234"
    _entrar(dlg)
    assert listo[0]["nombre"] == "Vale"


def test_pantalla_con_pin_creado_pide_uno_solo_y_dice_el_bloqueo(local):
    _pin()
    us.crear_pin_cajero("Vale", "2468", "1234")
    page, listo, dlg, dd, campos, cs = _abrir(local)
    dd.value = "Vale"
    dd.on_select(None)
    pin, pin2, admin = [c for c in campos if c.password]
    assert pin.visible and not pin2.visible and not admin.visible and pin.label == "PIN"
    for _ in range(6):
        pin.value = "0000"
        _entrar(dlg)
    assert any("Demasiados" in (c.value or "") for c in cs if isinstance(c, ft.Text)) and not listo


def test_configuracion_guarda_el_interruptor(local):
    from flet_app.config_view import ConfigView
    v = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None)
    assert v.sw_cajero_pin.value is False
    v.sw_cajero_pin.value = True
    assert v.hay_cambios_pendientes()
    v._save()
    assert core_config.cajero_pin() is True


def test_sesion_que_ya_no_se_renueva_pide_el_pin_y_no_deja_ventas_trabadas(caja2, red, prods):  # noqa: F811
    """Quien estaba dentro, tras un corte de mas de una semana: su llave ya no sirve y sin PIN no hay otra."""
    session.iniciar(caja2.login("Vale", "2468"))
    caja2.turno_actual()
    _cortar(caja2, red)
    _vender(caja2, prods["bebida"])
    caja2._session_token = "vencida"
    red.alive = True
    for _ in range(7):
        envio_ventas.vuelta(caja2)
    assert caja2.falta_pin and cola.resumen()["n"] == 1
    session.iniciar(caja2.login("Vale", "2468"))
    envio_ventas.vuelta(caja2)
    assert not caja2.sin_caja1 and cola.resumen()["n"] == 0


def test_pantalla_error_del_servidor_al_crear_se_lee(caja2):
    page, listo, dlg, dd, campos, cs = _abrir(caja2)
    dd.value = "Leo"
    dd.on_select(None)
    pin, pin2, admin = [c for c in campos if c.password]
    pin.value, pin2.value, admin.value = "12", "12", "1234"
    _entrar(dlg)
    assert not listo and any("4 y 6" in (c.value or "") for c in cs if isinstance(c, ft.Text))


# ---------- 0.2.18: el primer PIN lo aprueba un administrador ----------
def _sin_pin(nombre):
    return next(u for u in us.list_users() if u["nombre"] == nombre)["crear_pin"]


@pytest.mark.parametrize("aprobacion", [None, "", "0000", "2468", 1234, ["1234"]])
def test_caja1_sin_aprobacion_no_se_crea(local, aprobacion):
    _pin()
    with pytest.raises(ValueError, match="administrador"):
        local.login("Vale", "2468", crear=True, pin_admin=aprobacion)
    assert _sin_pin("Vale") and local.login("Vale", "2468") is None


@pytest.mark.parametrize("extra", [{}, {"pin_admin": ""}, {"pin_admin": "0000"}, {"pin_admin": "1357"}, {"pin_admin": 1234},
                                   {"pin_admin": {"x": 1}}])
def test_api_rechaza_crear_pin_sin_aprobacion(caja2, red, extra):  # noqa: F811
    with pytest.raises(ApiError) as exc:
        caja2._request("POST", "/api/login", json={"nombre": "Leo", "pin": "1357", "crear_pin": True, **extra})
    assert exc.value.status == 400 and "administrador" in str(exc.value)
    assert _sin_pin("Leo") and caja2.login("Leo", "1357") is None


def test_api_con_aprobacion_crea_y_despues_entra_solo_con_su_pin(caja2):
    r = caja2._request("POST", "/api/login", json={"nombre": "Leo", "pin": "1357", "crear_pin": True, "pin_admin": "1234"})
    assert r["nombre"] == "Leo" and r["rol"] == "cajero" and r["session_token"] and "1234" not in str(r)
    assert caja2.login("Leo", "1357")["nombre"] == "Leo" and caja2.login("Leo", "1234") is None


def test_no_aprueba_un_admin_desactivado_ni_un_cajero(local):
    _pin()
    otro = us.create_user("Eva", "admin", "5555")
    us.update_user_status(otro, 0)
    us.create_user("Leo", "cajero")
    us.crear_pin_cajero("Leo", "3333", "1234")
    for pin in ("5555", "3333"):
        with pytest.raises(ValueError, match="administrador"):
            us.crear_pin_cajero("Vale", "2468", pin)
    assert _sin_pin("Vale")


def test_adivinar_el_pin_del_administrador_se_bloquea(local):
    _pin()
    for _ in range(limite_pin.MAX_FALLOS):
        with pytest.raises(ValueError):
            us.crear_pin_cajero("Vale", "2468", "0000")
    with pytest.raises(limite_pin.PinBloqueado):
        us.crear_pin_cajero("Vale", "2468", "1234")
    assert _sin_pin("Vale") and local.login("Ana", "1234")  # el admin igual entra


def test_api_adivinar_responde_429(caja2):
    for _ in range(limite_pin.MAX_FALLOS):
        with pytest.raises(ApiError):
            caja2.login("Leo", "1357", crear=True, pin_admin="0000")
    with pytest.raises(ApiError) as exc:
        caja2.login("Leo", "1357", crear=True, pin_admin="1234")
    assert exc.value.status == 429 and "Espera" in str(exc.value)


def test_equivocarse_en_el_pin_propio_no_gasta_intentos_del_administrador(local):
    _pin()
    for _ in range(8):
        with pytest.raises(ValueError, match="4 y 6"):
            us.crear_pin_cajero("Vale", "12", "0000")
    assert us.crear_pin_cajero("Vale", "2468", "1234")


def test_restablecer_tambien_pide_aprobacion(local):
    _pin()
    uid = us.crear_pin_cajero("Vale", "2468", "1234")["id"]
    us.borrar_pin_cajero(uid)
    with pytest.raises(ValueError, match="administrador"):
        local.login("Vale", "1357", crear=True)
    assert local.login("Vale", "1357", crear=True, pin_admin="1234") and local.login("Vale", "1357")


def test_tras_un_corte_quien_no_tenia_pin_lo_crea_con_aprobacion(caja2, red, prods):  # noqa: F811
    red.alive = False
    b2 = _reabrir(red)
    session.iniciar(b2.login("Leo", ""))
    _vender(b2, prods["bebida"])
    red.alive = True
    envio_ventas.vuelta(b2)
    assert b2.falta_pin
    with pytest.raises(ApiError):
        b2.login("Leo", "1357", crear=True)
    assert b2.falta_pin and cola.resumen()["n"] == 1
    _vender(b2, prods["bebida"])  # mientras tanto se sigue vendiendo
    session.iniciar(b2.login("Leo", "1357", crear=True, pin_admin="1234"))
    envio_ventas.vuelta(b2)
    assert not b2.sin_caja1 and cola.resumen()["n"] == 0


def test_pantalla_caja_adicional_dice_que_falta_la_aprobacion(caja2):
    page, listo, dlg, dd, campos, cs = _abrir(caja2)
    dd.value = "Leo"
    dd.on_select(None)
    pin, pin2, admin = [c for c in campos if c.password]
    pin.value, pin2.value, admin.value = "1357", "1357", "0000"
    _entrar(dlg)
    assert not listo and any("administrador" in (c.value or "") for c in cs if isinstance(c, ft.Text))
    admin.value = "1234"
    _entrar(dlg)
    assert listo[0]["nombre"] == "Leo" and admin.value == ""
