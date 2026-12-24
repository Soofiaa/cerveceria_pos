"""0.2.10: el candado de Boleta electronica se abre con el archivo llave firmado por soporte.

Claves de juguete generadas en cada prueba; la clave real nunca esta aqui."""
import asyncio
import json
import types
from datetime import date, timedelta

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from core import config as core_config
from core import db_manager, licencia, llave_soporte, session
from core import user_service as us
from flet_app.config_view import ConfigView
from scripts import generar_llave_soporte as generador
from tests.test_developer_boleta import cfg_file  # noqa: F401
from tests.test_flet_reportes_config import FakePage, _area, _pestanas

HOY = date.today()


def _pem_privada(clave, contrasena=None):
    cifrado = (serialization.BestAvailableEncryption(contrasena) if contrasena else serialization.NoEncryption())
    return clave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, cifrado)


@pytest.fixture
def clave(monkeypatch):
    k = Ed25519PrivateKey.generate()
    monkeypatch.setattr(llave_soporte, "CLAVE_PUBLICA_PEM", "", raising=False)
    monkeypatch.setattr(licencia, "CLAVE_PUBLICA_PEM", k.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode())
    return k


@pytest.fixture
def admin(temp_db, clave):
    uid = us.create_user("Ana", "admin", "1234")
    session.iniciar(us.get_user(uid))
    db_manager.migrate_developer_oculto()
    return uid


def _archivo(tmp_path, datos, nombre="mi.llave"):
    ruta = tmp_path / nombre
    ruta.write_text(datos if isinstance(datos, str) else json.dumps(datos), encoding="utf-8")
    return str(ruta)


def test_la_llave_abre_solo_boleta_y_no_deja_pin(admin, clave, tmp_path):
    ruta = _archivo(tmp_path, llave_soporte.crear(clave, HOY + timedelta(days=30)))
    llave_soporte.abrir(ruta)
    assert session.es_developer()
    with pytest.raises(session.SinPermisoError):
        session.exigir_sesion()
    assert us.developer_pin_pendiente() and us.authenticate("Developer", "1234") is None


def test_llave_que_no_vale_no_cambia_la_sesion(admin, clave, tmp_path):
    buena = llave_soporte.crear(clave, HOY + timedelta(days=30))
    alargada = json.loads(json.dumps(buena))
    alargada["payload"]["valida_hasta"] = "2099-01-01"
    otra = llave_soporte.crear(Ed25519PrivateKey.generate(), HOY + timedelta(days=30))
    vencida = llave_soporte.crear(clave, HOY - timedelta(days=1))
    sin_fecha = licencia.firmar({"tipo": llave_soporte.TIPO}, clave)
    de_cliente = licencia.firmar({"plan": "perpetua", "local_nombre": "Almacén", "cajas": 3}, clave)
    for datos, motivo in ((alargada, "alterado"), (otra, "alterado"), (vencida, "venció"), (sin_fecha, "fecha"),
                          (de_cliente, "no es una llave"), ("hola", "no es una llave"), ("[]", "no es una llave"),
                          ("x" * 20000, "no es una llave")):
        with pytest.raises(ValueError, match=motivo):
            llave_soporte.abrir(_archivo(tmp_path, datos))
        assert session.es_admin()
    with pytest.raises(ValueError, match="No se pudo abrir"):
        llave_soporte.abrir(str(tmp_path / "no-existe.llave"))


def test_vale_hasta_el_mismo_dia_del_vencimiento(admin, clave, tmp_path):
    llave_soporte.abrir(_archivo(tmp_path, llave_soporte.crear(clave, HOY)))
    assert session.es_developer()


def test_la_llave_no_sirve_como_licencia(clave, tmp_path):
    datos = llave_soporte.crear(clave, HOY + timedelta(days=365))
    destino = tmp_path / "licencia.json"
    assert licencia.cargar_licencia_texto(json.dumps(datos), str(destino))["valida"] is False
    assert not destino.exists()
    destino.write_text(json.dumps(datos), encoding="utf-8")
    assert licencia.modo_licencia(licencia.leer_licencia_archivo(str(destino)))["modo"] == licencia.SOLO_LECTURA


def test_solo_un_administrador_puede_usarla(admin, clave, tmp_path):
    ruta = _archivo(tmp_path, llave_soporte.crear(clave, HOY))
    cajero = us.create_user("Caja", "cajero", "")
    for dejar in (lambda: session.iniciar(us.get_user(cajero)), session.cerrar):
        dejar()
        with pytest.raises(PermissionError):
            llave_soporte.abrir(ruta)
        assert not session.es_developer()


# ---------- Generador de Sofia ----------
def test_generador_crea_una_llave_que_abre(admin, clave, tmp_path, monkeypatch, capsys):
    privada = tmp_path / "privada.pem"
    privada.write_bytes(_pem_privada(clave, b"secreta"))
    monkeypatch.setattr(generador.getpass, "getpass", lambda *_a: "secreta")
    salida = tmp_path / "sofia.llave"
    assert generador.main(["--clave", str(privada), "--dias", "90", "--salida", str(salida)]) == 0
    assert "PRIVATE" not in salida.read_text(encoding="utf-8") and "secreta" not in capsys.readouterr().out
    assert llave_soporte.verificar(str(salida)) == HOY + timedelta(days=90)
    antes = salida.read_bytes()
    assert generador.main(["--clave", str(privada), "--salida", str(salida)]) == 1  # no pisa
    assert salida.read_bytes() == antes


def test_generador_rechaza_una_clave_que_no_es_la_de_mi_pos(clave, tmp_path, capsys):
    privada, salida = tmp_path / "otra.pem", tmp_path / "x.llave"
    privada.write_bytes(_pem_privada(Ed25519PrivateKey.generate()))
    assert generador.main(["--clave", str(privada), "--salida", str(salida)]) == 1
    dicho = capsys.readouterr().out
    assert "no es la que usa Mi POS" in dicho and "BEGIN PUBLIC KEY" in dicho  # para poder registrarla
    assert "PRIVATE" not in dicho and not salida.exists()


def test_crear_clave_propia_la_guarda_cifrada_y_muestra_solo_la_publica(admin, tmp_path, monkeypatch, capsys):
    """Sin depender de la clave de las licencias: Sofia crea la suya y Mi POS registra la publica."""
    ruta, salida = tmp_path / "soporte.pem", tmp_path / "sofia.llave"
    monkeypatch.setattr(generador.getpass, "getpass", lambda *_a: "larga y secreta")
    assert generador.main(["--crear-clave", str(ruta)]) == 0
    dicho = capsys.readouterr().out
    assert "ENCRYPTED PRIVATE KEY" in ruta.read_text() and "PRIVATE" not in dicho and "secreta" not in dicho
    publica = dicho[dicho.index("-----BEGIN PUBLIC KEY-----"):dicho.index("-----END PUBLIC KEY-----") + 25]
    monkeypatch.setattr(llave_soporte, "CLAVE_PUBLICA_PEM", publica)
    assert generador.main(["--clave", str(ruta), "--salida", str(salida)]) == 0
    llave_soporte.abrir(str(salida))
    assert session.es_developer()
    antes = ruta.read_bytes()
    assert generador.main(["--crear-clave", str(ruta)]) == 1 and ruta.read_bytes() == antes  # no pisa


def test_crear_clave_pide_contrasena_de_verdad(tmp_path, monkeypatch, capsys):
    ruta = tmp_path / "soporte.pem"
    for respuestas in (["corta", "corta"], ["larga y secreta", "otra cosa larga"]):
        monkeypatch.setattr(generador.getpass, "getpass", lambda *_a, r=iter(respuestas): next(r))
        assert generador.main(["--crear-clave", str(ruta)]) == 1 and not ruta.exists()


def test_con_clave_propia_la_de_licencias_ya_no_abre(admin, clave, tmp_path, monkeypatch):
    ruta = _archivo(tmp_path, llave_soporte.crear(clave, HOY))
    propia = Ed25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    monkeypatch.setattr(llave_soporte, "CLAVE_PUBLICA_PEM", propia)
    with pytest.raises(ValueError, match="alterado"):
        llave_soporte.abrir(ruta)


# ---------- Pantalla ----------
@pytest.fixture
def pos(admin, cfg_file):  # noqa: F811
    from flet_app import main as pos_main
    page = FakePage()
    pos_main.main(page)
    asyncio.run(_pestanas(page)["Configuración"].on_click(None))
    vista = _area(page).controls[0].content
    assert isinstance(vista, ConfigView)
    yield page, vista
    pos_main.apply_palette("lila")


def _tocar(vista, ruta):
    async def elegir(**_k):
        return [types.SimpleNamespace(path=ruta)] if ruta else []
    vista.llave_picker = types.SimpleNamespace(pick_files=elegir)
    asyncio.run(vista.btn_llave.on_click(None))


def test_desde_el_candado_se_abre_y_solo_queda_boleta(pos, clave, tmp_path):
    page, vista = pos
    vista._mostrar_seccion("Boleta electrónica")
    assert vista.dte_locked_box.visible and vista.btn_llave.visible and not vista.dte_box.visible
    _tocar(vista, _archivo(tmp_path, llave_soporte.crear(clave, HOY)))
    assert session.es_developer() and vista.dte_box.visible and not vista.dte_locked_box.visible
    assert not vista.btn_cambiar_pin_dev.visible  # sin PIN no hay nada que cambiar
    assert all(t.visible is False for t in _pestanas(page).values())
    vista.in_dte_comuna.value = "Melipilla"
    vista._save()
    assert core_config.load_config()["dte_comuna"] == "Melipilla"


def test_llave_mala_o_cancelar_deja_el_candado(pos, tmp_path):
    _page, vista = pos
    vista._mostrar_seccion("Boleta electrónica")
    _tocar(vista, None)
    assert session.es_admin() and not vista.llave_msg.value
    _tocar(vista, _archivo(tmp_path, "hola"))
    assert session.es_admin() and vista.dte_locked_box.visible and "no es una llave" in vista.llave_msg.value


def test_con_cambios_sin_guardar_no_los_pierde(pos, clave, tmp_path):
    _page, vista = pos
    vista.in_name.value = "Otro nombre"
    _tocar(vista, _archivo(tmp_path, llave_soporte.crear(clave, HOY)))
    assert session.es_admin() and "Guarda" in vista.llave_msg.value and vista.in_name.value == "Otro nombre"
