# conftest.py (raíz del repo)
#
# Vive en la raíz (no dentro de tests/) para que pytest agregue este
# directorio a sys.path automáticamente y los tests puedan hacer
# "import core.xxx" / "import ui.xxx" sin configuración adicional.
import hashlib
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing

# ---------- Aislamiento de los datos reales del usuario ----------
# core/config.py y core/db_manager.py calculan CONFIG_PATH y DB_PATH con
# expanduser("~") AL IMPORTARSE, y en Windows eso lee USERPROFILE. Por eso
# esto va antes de cualquier import de core: durante los tests "~" es una
# carpeta temporal y las rutas por defecto nunca son las reales. Asi, un test
# que olvide pedir temp_db, o un monkeypatch.undo() que revierta su DB_PATH,
# cae en esa carpeta temporal y no en ~/MiPOS.
_REAL_HOME = os.path.expanduser("~")
_REAL_FILES = [
    os.path.join(_REAL_HOME, "MiPOS", "cerveceria.db"),
    os.path.join(_REAL_HOME, "MiPOS", "config.json"),
]
_FAKE_HOME = tempfile.mkdtemp(prefix="mipos_tests_home_")
os.environ["USERPROFILE"] = _FAKE_HOME
os.environ["HOME"] = _FAKE_HOME  # por si algo lo lee fuera de Windows

import pytest  # noqa: E402

import core.db_manager as db_manager  # noqa: E402

assert not db_manager.DB_PATH.startswith(os.path.join(_REAL_HOME, "MiPOS")), (
    "conftest: core se importo antes de aislar USERPROFILE; DB_PATH apunta a la base real"
)


def _huella(path):
    """sha256 del archivo, o None si no existe."""
    if not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


@pytest.fixture(scope="session", autouse=True)
def _datos_reales_intactos():
    """Red de seguridad: si la suite cambia la base o el config reales, la corrida falla."""
    antes = {p: _huella(p) for p in _REAL_FILES}
    yield
    cambiados = [p for p in _REAL_FILES if _huella(p) != antes[p]]
    shutil.rmtree(_FAKE_HOME, ignore_errors=True)
    if cambiados:
        pytest.fail("La suite modifico datos reales del usuario: " + ", ".join(cambiados))


@pytest.fixture(autouse=True)
def _modo_licencia_normal_por_defecto(monkeypatch, tmp_path):
    """Licencia (Fase U): cada test parte en modo "normal".

    La app decide el modo al abrir leyendo licencia.json; en los tests no hay
    licencia (USERPROFILE es temporal), asi que main() quedaria en solo lectura
    y ningun test de UI podria escribir. Por eso aqui decidir_modo_al_abrir
    conserva el modo vigente sin leer archivos. Los tests de la escalera piden
    la fixture `escalera_real` (tests/test_licencia_u.py) para usar la real.
    El reloj se guarda en una carpeta temporal por test.
    """
    from core import licencia

    licencia.set_modo("normal")
    monkeypatch.setattr(licencia, "RELOJ_PATH", str(tmp_path / "licencia.ultima_fecha_vista"))
    monkeypatch.setattr(licencia, "_decidir_modo_real", licencia.decidir_modo_al_abrir, raising=False)
    monkeypatch.setattr(licencia, "decidir_modo_al_abrir",
                        lambda *a, **k: {"modo": licencia.get_modo(), "aviso": licencia.get_aviso()})
    yield
    licencia.set_modo("normal")


@pytest.fixture(autouse=True)
def _sesion_admin_por_defecto():
    """Usuarios (Fase W/Y): cada test parte con sesión de admin activa."""
    from core import session
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})
    yield
    session.cerrar()


@pytest.fixture(autouse=True)
def _api_manda_usuario_de_la_sesion(monkeypatch):
    """QA 0.2.2: como una caja adicional YA logueada, cada llamada de negocio
    manda el token de sesion firmado del usuario que el test pone en sesion
    (o del X-User-Id explicito de los tests previos, que ahora solo sirve
    para decir "este test actua como este usuario ya logueado").

    Para probar "sin sesion" se manda X-Session-Token vacio (o X-User-Id
    vacio sin token): ahi no se emite nada y la API debe rechazar. Las rutas
    de arranque (config/users/login/health/inventory) no reciben token: el
    login de verdad lo emite y el ApiClient lo manda despues.
    """
    try:
        from flask.testing import FlaskClient
    except Exception:
        return
    from core import session
    from flet_app import api_server

    with api_server._login_lock:
        api_server._login_fallos.clear()  # el limite de login no se hereda entre tests

    from core import limite_pin
    limite_pin.descuento.reiniciar()
    limite_pin.reloj.reiniciar()
    limite_pin.crear_pin.reiniciar()
    limite_pin.reiniciar_ingresos()

    original = FlaskClient.open
    sin_sesion = ("/api/health", "/api/config", "/api/users", "/api/login",
                  "/api/inventory", "/inventario")

    def open_con_usuario(self, *a, **kw):
        headers = dict(kw.get("headers") or {})
        # Fase AQ: toda caja cliente manda su id; para probar "sin id" se manda vacio.
        headers.setdefault("X-Caja-Id", CAJA_ID_TESTS)
        path = str(a[0]) if a else str(kw.get("path") or "")
        if "X-Session-Token" not in headers and not path.startswith(sin_sesion):
            if "X-User-Id" in headers:
                try:
                    uid = int(headers["X-User-Id"])
                except (TypeError, ValueError):
                    uid = None  # X-User-Id vacio = sin usuario, no se emite token
            else:
                uid = session.user_id()
            if uid is not None:
                headers["X-Session-Token"] = api_server._emitir_token_sesion(
                    uid, headers.get("X-Caja-Id") or CAJA_ID_TESTS)
        kw["headers"] = headers
        return original(self, *a, **kw)

    monkeypatch.setattr(FlaskClient, "open", open_con_usuario)


CAJA_ID_TESTS = "0" * 32


@pytest.fixture(autouse=True)
def _licencia_con_cupos_por_defecto(monkeypatch):
    """Fase AQ: sin licencia hay 1 caja (cero clientes) y los tests previos de la API
    serian rechazados. Por defecto los tests tienen cupos de sobra; los de la Fase AQ
    piden la fixture `cupos_reales` para usar la cuenta real de la licencia."""
    from core import cajas_service

    monkeypatch.setattr(cajas_service, "_cajas_reales", cajas_service.cajas_licencia, raising=False)
    monkeypatch.setattr(cajas_service, "cajas_licencia", lambda resultado=None: 99)


@pytest.fixture
def cupos_reales(_licencia_con_cupos_por_defecto, monkeypatch):
    from core import cajas_service

    monkeypatch.setattr(cajas_service, "cajas_licencia", cajas_service._cajas_reales)


@pytest.fixture
def escalera_real(_modo_licencia_normal_por_defecto, monkeypatch):
    """Usa la decision real de la licencia al abrir la app (tests de la escalera)."""
    from core import licencia

    monkeypatch.setattr(licencia, "decidir_modo_al_abrir", licencia._decidir_modo_real)


_plantilla = {}


def _base_recien_creada():
    """Lo que deja bootstrap() en una base nueva. Se hace una vez por proceso y cada test parte de una copia:
    son unas 40 confirmaciones forzadas al disco, 4 segundos por test en el Windows de GitHub."""
    if "ruta" not in _plantilla:
        carpeta = tempfile.mkdtemp(prefix="mipos_plantilla_", dir=_FAKE_HOME)
        ruta = os.path.join(carpeta, "lista.db")
        anterior, db_manager.DB_PATH = db_manager.DB_PATH, os.path.join(carpeta, "test.db")
        try:
            db_manager.bootstrap()
            # backup() y no copiar el archivo: parte de lo guardado puede seguir en el -wal.
            with closing(sqlite3.connect(db_manager.DB_PATH)) as con, closing(sqlite3.connect(ruta)) as copia:
                con.backup(copia)
        finally:
            db_manager.DB_PATH = anterior
        _plantilla["ruta"] = ruta
    return _plantilla["ruta"]


@pytest.fixture
def temp_db(monkeypatch):
    """
    Apunta DB_PATH a un archivo SQLite temporal (no ':memory:'), ya pasado por
    bootstrap(), antes de cada test, para no tocar nunca la base de datos
    real del usuario (~/CerveceriaPOS/cerveceria.db).
    
    Además, inicializa sesión y turno de admin.
    """
    tmpdir = tempfile.mkdtemp(prefix="cerveceria_pos_test_")
    db_path = os.path.join(tmpdir, "test.db")

    shutil.copyfile(_base_recien_creada(), db_path)
    monkeypatch.setattr(db_manager, "DB_PATH", db_path)

    # Admin id=1 de la sesion por defecto: sales.user_id tiene FK a users.
    from core import session, turno_service
    with db_manager.get_conn() as con:
        con.execute("INSERT INTO users (id, nombre, rol, pin_hash, activo) "
                    "VALUES (1, 'AdminTest', 'admin', 'x$x', 1)")
        con.commit()
    
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})
    turno_service.open_turn(1, "Caja 1", 0)
    # Fase AR: la caja cliente de los tests (X-Caja-Id por defecto) tiene su propio turno.
    turno_service.open_turn(1, "Caja cliente", 0, caja_id=CAJA_ID_TESTS)

    yield db_path

    session.cerrar()
    shutil.rmtree(tmpdir, ignore_errors=True)


@pytest.fixture(autouse=True)
def _no_real_api_server(monkeypatch):
    """Ningun test abre un puerto real: en modo "server" main() arrancaria la API de la Caja 1."""
    try:
        from flet_app import main as pos_main
    except Exception:
        return
    calls = []

    def fake_start(settings=None):
        calls.append(settings)
        return False

    monkeypatch.setattr(pos_main, "start_api_server_if_needed", fake_start)
    monkeypatch.setattr(pos_main, "backend", pos_main.backend)  # main() lo reemplaza: no pasa a la prueba siguiente
    pos_main._api_start_calls = calls
    # 0.2.12: el hilo que copia productos tampoco; los tests llaman a copia_auto.actualizar().
    monkeypatch.setattr(pos_main, "start_copia_if_needed", lambda: None)
    monkeypatch.setattr(pos_main, "start_respaldo_externo_if_needed", lambda al_cambiar: None)
    # 0.2.18: ninguna prueba pregunta a GitHub por versiones nuevas.
    monkeypatch.setattr(pos_main, "start_version_if_needed", lambda al_cambiar: None)
    # Fase AA: la cola de boletas al partir corre en un hilo; en los tests no (base temporal).
    monkeypatch.setattr(pos_main.core_dte, "procesar_cola", lambda: None)



@pytest.fixture(autouse=True)
def _sin_hilos_heredados():
    """Un test que recarga main() arranca los hilos de verdad: no pasan al siguiente."""
    yield
    try:
        from flet_app import respaldo_auto, version_auto
    except Exception:
        return
    respaldo_auto.detener()
    version_auto.detener()
