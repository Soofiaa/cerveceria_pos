"""0.2.16: registro de errores de uso, acotado y sin datos sensibles."""
import logging
import sqlite3
import threading

import pytest

from core import registro_errores as reg


@pytest.fixture(autouse=True)
def limpio(tmp_path, monkeypatch):
    monkeypatch.setattr(reg.core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setattr(reg, "_vistos", {})
    monkeypatch.setattr(reg, "_pantalla", {"nombre": "Inicio"})


def _texto():
    try:
        with open(reg.ruta(), encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def _lanzado(exc, causa=None):
    try:
        raise exc from causa
    except Exception as e:
        return e


def test_anota_fecha_pantalla_operacion_y_error():
    reg.poner_pantalla("POS")
    reg.registrar("Cobrar", _lanzado(sqlite3.OperationalError("database is locked")))
    partes = _texto().strip().split(" | ")
    assert len(partes[0]) == 19 and partes[1:4] == ["POS", "Cobrar", "OperationalError"]
    assert "_lanzado" in partes[4] and partes[5] == "database is locked"


@pytest.mark.parametrize("exc", [
    ValueError("PIN 4821 incorrecto para Juana Pérez"),
    sqlite3.IntegrityError("datatype mismatch 'Juana Pérez' juana@correo.cl +56 9 8765 4321"),
    sqlite3.OperationalError("clave MIPOS-AB12CD34EF56GH78IJ90KL token=9f8e7d6c5b4a39281706f5e4d3c2b1a0"),
    sqlite3.OperationalError("cliente 12.345.678-5 y http://192.168.1.10:8780/x?q=Juana"),
    FileNotFoundError(2, "No such file or directory", "/home/Juana Pérez/MiPOS/x"),
])
def test_no_guarda_datos_sensibles(exc):
    reg.registrar("Prueba", _lanzado(ValueError("Juana 4821"), causa=exc))
    t = _texto()
    assert type(exc).__name__ in t
    for secreto in ("Juana", "4821", "correo.cl", "8765", "AB12CD34", "9f8e7d6c", "345", "Pérez"):
        assert secreto not in t, t


def test_no_crece_sin_limite(monkeypatch):
    monkeypatch.setattr(reg, "MAX_BYTES", 2000)
    for i in range(200):
        reg.registrar(f"Operación {chr(65 + i % 26)}{i}")
    import os
    assert os.path.getsize(reg.ruta()) <= 2000 and os.path.getsize(reg.ruta_anterior()) <= 2000
    assert "199" in _texto()
    assert sorted(os.listdir(os.path.dirname(reg.ruta()))) == ["errores.anterior.log", "errores.log"]


def test_lo_repetido_se_anota_una_vez_cada_10_minutos(monkeypatch):
    ahora = {"t": 1000.0}
    monkeypatch.setattr(reg.time, "monotonic", lambda: ahora["t"])
    for _ in range(5):
        reg.registrar("Sincronizar")
    assert _texto().count("Sincronizar") == 1
    ahora["t"] += reg.REPETIDO_S
    reg.registrar("Sincronizar")
    assert _texto().count("Sincronizar") == 2


def test_nunca_lanza(monkeypatch):
    monkeypatch.setattr(reg.core_config, "CONFIG_PATH", "/dev/null/no/config.json")
    reg.registrar("Cobrar", ValueError("x"))


def test_queda_lo_que_nadie_atrapa(monkeypatch):
    raiz = logging.getLogger()
    monkeypatch.setattr(raiz, "handlers", [h for h in raiz.handlers if h is not reg._oyente])
    monkeypatch.setattr(reg.sys, "excepthook", lambda *a: None)
    monkeypatch.setattr(threading, "excepthook", lambda a: None)
    reg.instalar()
    reg.instalar()  # reintentar el arranque no lo duplica
    assert raiz.handlers.count(reg._oyente) == 1
    # Asi reporta Flet el error de un boton.
    try:
        {}.vacio
    except AttributeError:
        logging.getLogger("flet").exception("Error handling a message from the client.")
    h = threading.Thread(target=lambda: 1 / 0, name="hilo-x")
    h.start()
    h.join()
    t = _texto()
    assert "'dict' object has no attribute 'vacio'" in t and "hilo-x" in t and "ZeroDivisionError" in t


# ---------- Lo que antes se tragaba en silencio ----------
def test_respaldo_diario_que_falla(temp_db):
    import os
    from core import db_manager
    with open(os.path.join(os.path.dirname(db_manager.DB_PATH), "respaldos"), "w"):
        pass  # un archivo donde va la carpeta
    db_manager._backup_db_if_exists(db_manager.DB_PATH)
    assert "Respaldo diario de la base" in _texto()


def _que_lanza(exc):
    def f(*a, **k):
        raise exc
    return f


def test_boleta_tras_el_cobro(temp_db, monkeypatch):
    from core import dte_service
    monkeypatch.setattr(dte_service, "procesar_pendientes", _que_lanza(sqlite3.OperationalError("disk I/O error")))
    dte_service.tras_cobro(1)
    assert "Boleta tras el cobro" in _texto() and "disk I/O error" in _texto()


def test_impresora_que_falla(monkeypatch):
    from flet_app import boletas
    monkeypatch.setattr(boletas, "escpos_bytes", lambda *a: b"x")
    monkeypatch.setattr(boletas.socket, "create_connection", _que_lanza(ConnectionRefusedError(111, "Connection refused")))
    with pytest.raises(boletas.BoletaError):
        boletas.print_receipt({}, {"print_mode": "escpos_red", "host": "192.168.1.50"})
    t = _texto()
    assert "Imprimir comprobante" in t and "Connection refused" in t and "192.168" not in t


def test_envio_de_ventas_rechazado(monkeypatch):
    from flet_app import envio_ventas
    from flet_app.api_client import ApiError
    reg.registrar(envio_ventas.OP, _lanzado(ApiError("La venta de Juana no cuadra", 409)))
    assert "respuesta 409" in _texto() and "Juana" not in _texto()


def test_puerto_ocupado_y_arranque(temp_db, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from flet_app import arranque
    monkeypatch.setattr(reg, "instalar", lambda: None)
    monkeypatch.setattr(arranque, "preparar_ventana", _que_lanza(sqlite3.DatabaseError("file is not a database")))
    monkeypatch.setattr(arranque, "pantalla_error", lambda page, exc: None)
    asyncio.run(arranque.iniciar(SimpleNamespace()))
    assert "Abrir Mi POS" in _texto() and "file is not a database" in _texto()
