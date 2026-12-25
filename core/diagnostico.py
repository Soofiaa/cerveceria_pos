"""Mi POS - Archivo de diagnostico para soporte (0.2.18).

Un texto que la persona guarda y manda ella misma: Mi POS no lo envia. Trae la version, el estado de esta caja y el
registro de errores. Nunca PIN, claves, licencia, montos, productos, clientes ni el nombre del local. El registro ya
se escribe sin esos datos; aqui ademas se tapa cualquier texto de la configuracion de esta caja que aparezca.
"""
import os
import platform
import re
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime

from core import config as core_config
from core import db_manager, licencia, registro_errores, respaldo_externo, version
from core import cola_ventas as cola
from core import copia_caja1 as copia
from core import user_service

MAX_REGISTRO = 400_000  # bytes: lo mas nuevo de los dos archivos de errores

_OPCIONES = (
    ("tables_enabled", "Modo restorán"), ("fiados_enabled", "Fiados"), ("inventario_enabled", "Inventario"),
    ("propina_enabled", "Propina"), ("contar_efectivo_cierre_enabled", "Contar efectivo al cerrar turno"),
    ("cajero_pin_enabled", "PIN de cajeros"), ("dte_enabled", "Boleta electrónica"),
)
_NO_SON_DATOS = ("mode", "theme", "pagina_inicial", "ticket_prefix", "dte_ambiente", "dte_proveedor",
                 "tables", "mesas_layout", "etiquetas_plantilla")
_IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")


def _seguro(fn):
    """Una parte que falla no deja a soporte sin el resto."""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        return f"no se pudo leer ({type(exc).__name__})"


def _mb(n):
    return f"{n / 1_048_576:.1f} MB"


def _si_no(v):
    return "sí" if v else "no"


# ---------- Tapar datos ----------
def _textos(valor):
    if isinstance(valor, str):
        yield valor.strip()
    elif isinstance(valor, dict):
        for v in valor.values():
            yield from _textos(v)
    elif isinstance(valor, (list, tuple)):
        for v in valor:
            yield from _textos(v)


def _datos_del_local(es_remota):
    """Todo texto propio de esta configuracion (asi una clave nueva queda tapada sin acordarse) y los usuarios."""
    cfg = core_config.load_config()
    datos = {t for k, v in cfg.items() if k not in _NO_SON_DATOS and v != core_config.DEFAULT_CONFIG.get(k)
             for t in _textos(v) if len(t) >= 4}
    datos -= set(_textos(core_config.DEFAULT_CONFIG))
    datos |= {d.replace(".", "") for d in datos}
    casa = os.path.expanduser("~")
    datos |= {casa, os.path.basename(casa)}
    try:
        usuarios = copia.usuarios() if es_remota else user_service.list_users()
        datos |= {u["nombre"] for u in usuarios}
    except Exception:  # noqa: BLE001 - base dañada: el registro igual se escribe sin nombres
        pass
    return {d for d in datos if len(d) >= 3}


def _tapar(texto, datos):
    if datos:
        patron = "|".join(re.escape(d) for d in sorted(datos, key=len, reverse=True))
        texto = re.sub(rf"(?<!\w)(?:{patron})(?!\w)", "[dato]", texto, flags=re.IGNORECASE)
    return _IP.sub("[dirección]", texto)


# ---------- Estado ----------
def _base():
    ruta = db_manager.DB_PATH
    if not os.path.isfile(ruta):
        return "no existe"
    with closing(sqlite3.connect(ruta, timeout=10)) as con:
        r = con.execute("PRAGMA quick_check(1)").fetchone()[0]
    return f"{_mb(os.path.getsize(ruta))}, revisión {'ok' if r == 'ok' else 'CON PROBLEMAS'}"


def _disco():
    return f"{shutil.disk_usage(os.path.dirname(core_config.CONFIG_PATH)).free / 1_073_741_824:.1f} GB libres"


def _respaldo():
    e = respaldo_externo.estado()
    ultimo = f"{e['ultimo_bueno']:%Y-%m-%d %H:%M}" if e["ultimo_bueno"] else "ninguno"
    return (f"{'activado' if respaldo_externo.activo() else 'no configurado'}, último bueno {ultimo}, "
            f"error: {e['error'] or 'ninguno'}")


def _opciones():
    cfg = core_config.load_config()
    return ", ".join(f"{nombre}: {_si_no(cfg.get(k, core_config.DEFAULT_CONFIG.get(k)))}" for k, nombre in _OPCIONES)


def _registro():
    trozos = []
    for ruta in (registro_errores.ruta_anterior(), registro_errores.ruta()):
        if os.path.isfile(ruta):
            with open(ruta, "rb") as f:
                trozos.append(f.read())
    todo = b"".join(trozos)
    if len(todo) > MAX_REGISTRO:
        todo = todo[-MAX_REGISTRO:].split(b"\n", 1)[-1]  # desde una linea completa
    return todo.decode("utf-8", errors="replace").replace("\r\n", "\n").strip() or "Sin errores anotados."


def texto(backend):
    remota = bool(backend.is_remote)
    lineas = [
        "Mi POS - Diagnóstico para soporte", "",
        f"Versión: {version.VERSION}",
        f"Fecha: {datetime.now():%Y-%m-%d %H:%M:%S}",
        f"Sistema: {_seguro(platform.platform)}",
        f"Caja: {'adicional' if remota else 'Caja 1'}",
        f"Licencia: {_seguro(licencia.get_modo)}",
        f"Disco: {_seguro(_disco)}",
    ]
    if remota:
        lineas += [
            f"Versión de la Caja 1: {_seguro(lambda: backend.config().get('version') or 'anterior a la 0.2.18')}",
            f"Sin conexión con la Caja 1: {_seguro(lambda: _si_no(getattr(backend, 'sin_caja1', False)))}",
            f"Ventas por enviar: {_seguro(lambda: cola.resumen()['n'])}",
            f"Turnos por enviar: {_seguro(lambda: len(cola.turnos_por_enviar()))}",
            f"Borrados por enviar: {_seguro(lambda: len(cola.borrados_por_enviar()))}",
        ]
    else:
        lineas += [
            f"Base de datos: {_seguro(_base)}",
            f"Respaldo externo: {_seguro(_respaldo)}",
            f"Opciones: {_seguro(_opciones)}",
        ]
    datos = _datos_del_local(remota)
    return "\n".join([*lineas, "", "Registro de errores", "-------------------",
                      _tapar(_seguro(_registro), datos), ""])


def nombre_archivo():
    return f"MiPOS-diagnostico-{datetime.now():%Y-%m-%d_%H%M}.txt"


def guardar(backend, ruta):
    """Escribe el archivo y devuelve su ruta final. OSError si no se puede."""
    if not ruta.lower().endswith(".txt"):
        ruta += ".txt"
    with open(ruta, "w", encoding="utf-8-sig") as f:  # con BOM: el Bloc de notas antiguo muestra bien las tildes
        f.write(texto(backend))
    return ruta
