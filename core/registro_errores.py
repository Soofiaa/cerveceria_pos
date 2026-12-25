# core/registro_errores.py
"""0.2.16: registro de errores de uso en ~/MiPOS/errores.log.

Una linea por error: fecha y hora | pantalla | operacion | tipo de error | donde del programa | mensaje.
Hasta MAX_BYTES, mas un archivo anterior (errores.anterior.log): nunca crece sin limite.

Sin datos sensibles. El texto de un error puede traer lo que la persona escribio (un nombre, un PIN), asi que
solo se copia el de los tipos tecnicos, que hablan de archivos, base o red; del resto queda el tipo y el lugar.
A lo copiado se le tapan ademas los numeros largos, correos, claves y todo lo que venga entre comillas.

registrar() nunca lanza: anotar un error no puede provocar otro.
"""
import logging
import os
import re
import sqlite3
import sys
import threading
import time
from datetime import datetime

from core import config as core_config

MAX_BYTES = 512 * 1024
REPETIDO_S = 10 * 60  # el mismo error, a lo mas una linea cada 10 minutos (los hilos reintentan cada minuto)
_RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_candado = threading.Lock()
_vistos = {}
_pantalla = {"nombre": "Inicio"}

_DE_CODIGO = (AttributeError, NameError, ImportError)  # solo nombran variables o modulos del programa
_TECNICOS = (sqlite3.Error, MemoryError, RecursionError)

_TAPAR = (
    (re.compile(r"\S+@\S+"), "[correo]"),
    (re.compile(r"\?\S*"), "?…"),                       # parametros de una direccion: lo que se busco
    (re.compile(r"(?<!\w)[\w\-+/=]*\d[\w\-+/=]{15,}|(?<!\w)[\w\-+/=]{24,}"), "[clave]"),
    (re.compile(r"\d(?:[.\-\s]?\d){3,}(?:-[\dkK])?"), "[número]"),
)
_COMILLAS = re.compile(r"'[^']*'|\"[^\"]*\"|«[^»]*»|“[^”]*”")


def ruta():
    return os.path.join(os.path.dirname(core_config.CONFIG_PATH), "errores.log")


def ruta_anterior():
    return os.path.join(os.path.dirname(core_config.CONFIG_PATH), "errores.anterior.log")


def poner_pantalla(nombre):
    _pantalla["nombre"] = str(nombre)


def _limpiar(texto):
    texto = _COMILLAS.sub("[…]", " ".join(str(texto).split()))
    for patron, por in _TAPAR:
        texto = patron.sub(por, texto)
    return texto[:300]


def _mensaje(exc):
    if isinstance(getattr(exc, "status", None), int):  # ApiError: lo que contesto la Caja 1
        return f"respuesta {exc.status}"
    if type(exc).__module__ == "smtplib":  # su texto trae el correo de destino
        return f"respuesta {getattr(exc, 'smtp_code', '') or 'sin código'}"
    if isinstance(exc, OSError) and exc.strerror:  # sin la ruta: puede llevar el nombre del usuario de Windows
        return _limpiar(f"[{getattr(exc, 'winerror', None) or exc.errno}] {exc.strerror}")
    if type(exc).__module__ in ("pywintypes", "win32ui"):  # impresoras: (numero, funcion de Windows, texto)
        return _limpiar(" ".join(str(a) for a in exc.args[:3]))
    if isinstance(exc, _DE_CODIGO):
        return " ".join(str(exc).split())[:300]
    if isinstance(exc, _TECNICOS):
        return _limpiar(exc)
    return ""


def _lugar(exc):
    """archivo:linea funcion, del codigo de Mi POS mas cercano al error."""
    mejor, tb = "", exc.__traceback__
    while tb is not None:
        codigo = tb.tb_frame.f_code
        archivo = os.path.abspath(codigo.co_filename)
        propio = os.path.dirname(archivo) in (os.path.join(_RAIZ, "core"), os.path.join(_RAIZ, "flet_app"))
        if propio or not mejor:
            mejor = f"{os.path.basename(archivo)}:{tb.tb_lineno} {codigo.co_name}"
        tb = tb.tb_next
    return mejor


def _texto_error(exc):
    """Tipo, lugar y mensaje; y los de la causa, que es la tecnica cuando el error se tradujo para la persona."""
    partes, vistas = [], set()
    while exc is not None and id(exc) not in vistas and len(partes) < 3:
        vistas.add(id(exc))
        partes.append(" | ".join(p for p in (type(exc).__name__, _lugar(exc), _mensaje(exc)) if p))
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    return " <- ".join(partes)


def registrar(operacion, exc=None, detalle="", pantalla=None):
    """Anota un error. `operacion` y `detalle` son textos fijos del programa, nunca datos de una venta o persona."""
    try:
        cuerpo = " | ".join(p for p in (pantalla or _pantalla["nombre"], str(operacion), str(detalle),
                                        _texto_error(exc) if exc is not None else "") if p)
        cuerpo = cuerpo.replace("\n", " ")
        with _candado:
            ahora = time.monotonic()
            if ahora - _vistos.get(cuerpo, -REPETIDO_S) < REPETIDO_S:
                return
            if len(_vistos) > 500:
                _vistos.clear()
            _vistos[cuerpo] = ahora
            destino = ruta()
            os.makedirs(os.path.dirname(destino), exist_ok=True)
            linea = f"{datetime.now():%Y-%m-%d %H:%M:%S} | {cuerpo}\n"
            try:
                if os.path.getsize(destino) + len(linea.encode("utf-8")) > MAX_BYTES:
                    os.replace(destino, ruta_anterior())
            except FileNotFoundError:
                pass
            with open(destino, "a", encoding="utf-8") as f:
                f.write(linea)
    except Exception:  # noqa: BLE001 - disco lleno o sin permiso: la app sigue igual
        pass


class _Oyente(logging.Handler):
    """Errores que Flet, Flask o asyncio atrapan y solo escriben en una consola que en el local no existe."""

    def emit(self, record):
        exc = record.exc_info[1] if record.exc_info else None
        de_api = record.name.endswith("api_server")  # lo pidio otra caja: no es la pantalla de esta
        registrar("Error no controlado", exc, detalle=record.name, pantalla="Pedido de otra caja" if de_api else None)
        if logging.lastResort is not None:
            logging.lastResort.handle(record)


_oyente = _Oyente(level=logging.ERROR)


def instalar():
    """Una vez por programa: desde aqui ningun error no controlado queda solo en la consola."""
    raiz = logging.getLogger()
    if _oyente in raiz.handlers:
        return
    raiz.addHandler(_oyente)
    anterior, anterior_hilo = sys.excepthook, threading.excepthook

    def al_caer(tipo, exc, tb):
        if not issubclass(tipo, KeyboardInterrupt):
            registrar("Error no controlado", exc)
        anterior(tipo, exc, tb)

    def al_caer_hilo(args):
        if args.exc_value is not None:
            registrar("Error no controlado", args.exc_value, detalle=getattr(args.thread, "name", "") or "")
        anterior_hilo(args)

    sys.excepthook, threading.excepthook = al_caer, al_caer_hilo
