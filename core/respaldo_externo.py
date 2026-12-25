# core/respaldo_externo.py
"""0.2.16: copia automatica a una carpeta externa (pendrive, o la carpeta local de Drive/OneDrive).

Se suma al respaldo diario de ~/MiPOS/respaldos, que esta en el mismo disco que la base. Mi POS no sube nada a
internet: solo escribe en la carpeta que eligio el administrador. Solo la Caja 1.

    <carpeta elegida>/Respaldo Mi POS (<equipo>)/
        2026-12-25_213000/   cerveceria.db, config.json, licencia.json y logo.*
        fotos/               una sola vez cada foto (su nombre es el hash del contenido); de aqui no se borran,
                             porque las copias antiguas pueden usarlas

Como se hace cada copia:
- La base se copia con la API de respaldo de SQLite a un temporal local (una sola foto, aunque se este vendiendo),
  se revisa con integrity_check y recien entonces se escribe afuera.
- Se escribe en una carpeta «incompleta-…», se relee para comprobarla y al final se le cambia el nombre: una carpeta
  con fecha siempre es una copia entera, aunque saquen el pendrive a mitad.
- Las antiguas se borran solo despues de que la nueva quedo bien, y solo las que tienen el formato de Mi POS.

La carpeta elegida nunca se crea: si no esta (pendrive sacado) es un error que se avisa, no una copia en otro lado.
"""
import hashlib
import json
import os
import platform
import re
import shutil
import sqlite3
import tempfile
import threading
from contextlib import closing
from datetime import datetime, timedelta

from core import config as core_config
from core import db_manager, foto_service, licencia, registro_errores

HORAS = (0, 1, 2, 4, 8, 24)  # 0: no por horas
COPIAS = (3, 7, 14, 30)
POR_DEFECTO = {"carpeta": "", "al_cerrar_turno": True, "cada_horas": 4, "copias": 14}
REINTENTO_S = 10 * 60  # tras un fallo que no es «la carpeta no esta»
_FECHA = "%Y-%m-%d %H:%M:%S"
_NOMBRE = "%Y-%m-%d_%H%M%S"
_ES_COPIA = re.compile(r"\d{4}-\d{2}-\d{2}_\d{6}")
_INCOMPLETA = "incompleta-"
_TEMPORAL = "respaldo_externo_tmp_"
BASE = "cerveceria.db"
# Firma las sesiones de las cajas adicionales. Se genera sola si falta: no hace falta sacarla del equipo.
_NO_SALE = ("api_session_secret",)

MSG_NO_ESTA = "no está la carpeta elegida (¿sacaron el pendrive?)"
MSG_CLIENTE = "El respaldo externo se hace en la Caja 1."

_una = threading.Lock()  # una copia a la vez
_estado_lock = threading.Lock()


class RespaldoExternoError(Exception):
    """No se pudo copiar; el texto es para la persona."""


# ---------- Configuracion ----------
def ajustes(cfg=None):
    """Lo guardado en config.json, con valores validos aunque el archivo venga raro."""
    cfg = core_config.load_config() if cfg is None else cfg
    g = cfg.get("respaldo_externo")
    g = g if isinstance(g, dict) else {}
    carpeta = g.get("carpeta")
    return {
        "carpeta": carpeta.strip() if isinstance(carpeta, str) else "",
        "al_cerrar_turno": g.get("al_cerrar_turno", True) is not False,
        "cada_horas": g["cada_horas"] if g.get("cada_horas") in HORAS else POR_DEFECTO["cada_horas"],
        "copias": g["copias"] if g.get("copias") in COPIAS else POR_DEFECTO["copias"],
    }


def _es_cliente(cfg=None):
    return (core_config.load_config() if cfg is None else cfg).get("mode") == "client"


def activo(cfg=None):
    cfg = core_config.load_config() if cfg is None else cfg
    return not _es_cliente(cfg) and bool(ajustes(cfg)["carpeta"])


def _dir_datos():
    return os.path.dirname(db_manager.DB_PATH)


def _dentro(hija, madre):
    hija, madre = (os.path.normcase(os.path.realpath(p)) for p in (hija, madre))
    try:
        return os.path.commonpath([hija, madre]) == madre
    except ValueError:  # otra unidad de disco
        return False


def guardar_ajustes(carpeta, al_cerrar_turno=True, cada_horas=4, copias=14):
    """Solo administrador, en la Caja 1 (save_config exige el rol). ValueError con el motivo si no sirve."""
    cfg = core_config.load_config()
    if _es_cliente(cfg):
        raise ValueError(MSG_CLIENTE)
    carpeta = str(carpeta or "").strip()
    if carpeta:
        if not os.path.isabs(carpeta) or not os.path.isdir(carpeta):
            raise ValueError("Esa carpeta no existe. Conecta el pendrive o elige otra carpeta.")
        if _dentro(carpeta, _dir_datos()):
            raise ValueError("Elige una carpeta fuera de MiPOS: si se daña este equipo, se perderían las dos.")
        if not al_cerrar_turno and not cada_horas:
            raise ValueError("Elige cuándo copiar: al cerrar turno, cada cierto tiempo o ambos.")
    if cada_horas not in HORAS or copias not in COPIAS:
        raise ValueError("Elige cada cuánto copiar y cuántas copias guardar.")
    antes = ajustes(cfg)["carpeta"]
    cfg["respaldo_externo"] = {"carpeta": carpeta, "al_cerrar_turno": bool(al_cerrar_turno),
                               "cada_horas": cada_horas, "copias": copias}
    core_config.save_config(cfg)
    if carpeta != antes:  # lo copiado en la carpeta anterior no cuenta para la nueva
        _guardar_estado({"pendiente": bool(carpeta)}, nuevo=True)
    return ajustes(cfg)


# ---------- Estado ----------
def _ruta_estado():
    return os.path.join(_dir_datos(), "respaldo_externo.json")


def estado():
    """{"ultimo_bueno", "error", "pendiente", "ultimo_intento"}. Sin archivo o dañado: nada hecho todavia."""
    try:
        with open(_ruta_estado(), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}
    return {"ultimo_bueno": _hora(d.get("ultimo_bueno")), "ultimo_intento": _hora(d.get("ultimo_intento")),
            "error": str(d.get("error") or ""), "pendiente": d.get("pendiente") is True}


def _hora(texto):
    try:
        return datetime.strptime(texto, _FECHA)
    except (TypeError, ValueError):
        return None


def _guardar_estado(cambios, nuevo=False):
    with _estado_lock:
        d = {} if nuevo else {k: v.strftime(_FECHA) if isinstance(v, datetime) else v for k, v in estado().items()}
        d.update({k: v.strftime(_FECHA) if isinstance(v, datetime) else v for k, v in cambios.items()})
        try:
            foto_service.escribir_atomico(_ruta_estado(), json.dumps(d, ensure_ascii=False).encode("utf-8"))
        except OSError as exc:
            registro_errores.registrar("Guardar el estado del respaldo externo", exc)


def pedir():
    """Deja pedida una copia. Queda anotada: si cierran el programa antes, se hace al volver a abrir."""
    _guardar_estado({"pendiente": True})


def toca(ahora=None):
    """¿Hay que copiar ahora?"""
    cfg = core_config.load_config()
    if not activo(cfg):
        return False
    a, e, ahora = ajustes(cfg), estado(), ahora or datetime.now()
    if not os.path.isdir(a["carpeta"]):
        return e["error"] != MSG_NO_ESTA  # aunque no toque copiar: se avisa al sacarlo, no al cerrar el turno
    if e["error"]:
        # Un pendrive que vuelve se nota al minuto; otro fallo se reintenta con calma.
        return (e["error"] == MSG_NO_ESTA or e["ultimo_intento"] is None
                or abs((ahora - e["ultimo_intento"]).total_seconds()) >= REINTENTO_S)
    if e["pendiente"] or e["ultimo_bueno"] is None:
        return True
    # abs(): con el reloj corregido hacia atras tampoco se queda sin copiar.
    return bool(a["cada_horas"]) and abs(ahora - e["ultimo_bueno"]) >= timedelta(hours=a["cada_horas"])


def aviso():
    """Texto para la pantalla de la Caja 1, o "" si no hay nada que avisar."""
    if not activo():
        return ""
    e = estado()
    if not e["error"]:
        return ""
    ultimo = f"Último bueno: {e['ultimo_bueno']:%d-%m-%Y %H:%M}" if e["ultimo_bueno"] else "Aún no hay ninguno bueno"
    return f"Sin respaldo externo: {e['error']}. {ultimo}. Puedes seguir vendiendo."


# ---------- Copia ----------
def carpeta_mipos(destino):
    equipo = re.sub(r"[^\w\-]+", "-", platform.node()).strip("-") or "Caja 1"
    return os.path.join(destino, f"Respaldo Mi POS ({equipo})")


def _listar(raiz):
    try:
        nombres = os.listdir(raiz)
    except OSError:
        return []
    return sorted((n for n in nombres if _ES_COPIA.fullmatch(n) and os.path.isfile(os.path.join(raiz, n, BASE))),
                  reverse=True)


def listar():
    """Copias externas que se pueden restaurar, la mas nueva primero: [{"path", "fecha", "bytes", "origen"}]."""
    if not activo():
        return []
    raiz, out = carpeta_mipos(ajustes()["carpeta"]), []
    for n in _listar(raiz):
        p = os.path.join(raiz, n, BASE)
        try:
            out.append({"path": p, "fecha": datetime.strptime(n, _NOMBRE).strftime("%Y-%m-%d %H:%M"),
                        "bytes": os.path.getsize(p), "origen": "Externo"})
        except (OSError, ValueError):
            continue
    return out


def _huella(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for trozo in iter(lambda: f.read(1024 * 1024), b""):
            h.update(trozo)
    return h.hexdigest()


def _copiar(origen, destino):
    """Copia, fuerza al disco y relee: un pendrive malo puede aceptar la escritura y devolver otra cosa."""
    with open(origen, "rb") as f, open(destino, "wb") as g:
        shutil.copyfileobj(f, g, 1024 * 1024)
        g.flush()
        os.fsync(g.fileno())
    if _huella(origen) != _huella(destino):
        raise RespaldoExternoError("la copia no quedó igual al original; el pendrive o disco puede estar dañado")


def _foto_de_la_base(destino):
    """Copia consistente de la base activa: lo confirmado hasta este momento, con ventas en curso o no."""
    with closing(sqlite3.connect(db_manager.DB_PATH, timeout=30)) as src, closing(sqlite3.connect(destino)) as dst:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")  # un solo archivo: sin -wal al lado
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RespaldoExternoError("la base de datos tiene un problema; llama a soporte y no borres nada")


def _preparar(tmp):
    """Los archivos de esta copia, listos en la carpeta temporal local."""
    _foto_de_la_base(os.path.join(tmp, BASE))
    cfg = core_config.load_config()
    with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in cfg.items() if k not in _NO_SALE}, f, indent=4, ensure_ascii=False)
    for origen in (licencia.LICENCIA_PATH, core_config.ruta_logo(cfg)):
        if origen and os.path.isfile(origen):
            shutil.copyfile(origen, os.path.join(tmp, os.path.basename(origen)))


def _copiar_fotos(destino):
    origen = foto_service.carpeta()
    if not os.path.isdir(origen):
        return
    os.makedirs(destino, exist_ok=True)
    ya = set(os.listdir(destino))
    for f in os.listdir(origen):
        if f.endswith(".jpg") and foto_service.es_hash(f[:-4]) and f not in ya:
            parcial = os.path.join(destino, f + ".tmp")
            try:
                _copiar(os.path.join(origen, f), parcial)
            except FileNotFoundError:
                if os.path.isfile(os.path.join(origen, f)):
                    raise
                continue  # la quitaron de su producto mientras tanto
            os.replace(parcial, os.path.join(destino, f))


def _borrar_copia(ruta):
    """Solo los archivos que escribe Mi POS: si alguien guardo algo ahi, esa carpeta se queda."""
    for n in os.listdir(ruta):
        if n in (BASE, "config.json", "licencia.json") or os.path.splitext(n)[0] == "logo":
            os.remove(os.path.join(ruta, n))
    os.rmdir(ruta)


def _podar(raiz, guardar, recien):
    viejas = [n for n in _listar(raiz) if n != recien][max(guardar - 1, 0):]
    restos = [n for n in os.listdir(raiz) if n.startswith(_INCOMPLETA)]
    for n in viejas + restos:
        try:
            _borrar_copia(os.path.join(raiz, n))
        except OSError as exc:
            registro_errores.registrar("Borrar un respaldo externo antiguo", exc)


def _hacer(a, ahora):
    if not os.path.isdir(a["carpeta"]):
        raise RespaldoExternoError(MSG_NO_ESTA)
    raiz = carpeta_mipos(a["carpeta"])
    for n in os.listdir(_dir_datos()):  # temporales de una copia que se corto con el programa
        if n.startswith(_TEMPORAL):
            shutil.rmtree(os.path.join(_dir_datos(), n), ignore_errors=True)
    tmp = tempfile.mkdtemp(prefix=_TEMPORAL, dir=_dir_datos())
    try:
        _preparar(tmp)
        if not os.path.isdir(raiz):
            os.mkdir(raiz)
        while os.path.exists(os.path.join(raiz, ahora.strftime(_NOMBRE))):
            ahora += timedelta(seconds=1)
        nombre = ahora.strftime(_NOMBRE)
        parcial = os.path.join(raiz, _INCOMPLETA + nombre)
        os.makedirs(parcial, exist_ok=True)
        for f in sorted(os.listdir(tmp)):
            _copiar(os.path.join(tmp, f), os.path.join(parcial, f))
        _copiar_fotos(os.path.join(raiz, "fotos"))
        os.rename(parcial, os.path.join(raiz, nombre))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    _podar(raiz, a["copias"], nombre)
    return os.path.join(raiz, nombre)


def _explicar(exc):
    if isinstance(exc, RespaldoExternoError):
        return str(exc)
    if isinstance(exc, OSError):
        if exc.errno == 28 or getattr(exc, "winerror", None) in (39, 112):
            return "no queda espacio en esa carpeta o en este equipo"
        if isinstance(exc, PermissionError):
            return "Windows no deja escribir en esa carpeta"
    return "la copia se interrumpió"


def respaldar(ahora=None):
    """Hace una copia ahora. {"ok", "ruta"} o {"ok": False, "error"}. Nunca lanza por un problema del destino."""
    cfg = core_config.load_config()
    if _es_cliente(cfg):
        raise ValueError(MSG_CLIENTE)
    a, ahora = ajustes(cfg), ahora or datetime.now()
    if not a["carpeta"]:
        return {"ok": False, "error": "no hay una carpeta elegida"}
    with _una:
        # Antes de copiar: un turno que se cierre mientras tanto deja pedida otra.
        _guardar_estado({"pendiente": False, "ultimo_intento": ahora})
        try:
            ruta = _hacer(a, ahora)
        except Exception as exc:  # noqa: BLE001 - cualquier fallo se avisa: nunca creer que quedo copiado
            if not os.path.isdir(a["carpeta"]):  # la sacaron a mitad de la copia
                exc = RespaldoExternoError(MSG_NO_ESTA)
            registro_errores.registrar("Respaldo externo", exc, detalle=_explicar(exc))
            _guardar_estado({"error": _explicar(exc)})
            return {"ok": False, "error": _explicar(exc)}
        _guardar_estado({"error": "", "ultimo_bueno": ahora})
        return {"ok": True, "ruta": ruta}
