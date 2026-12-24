"""Mi POS - Envia a la Caja 1 las ventas hechas sin conexion (0.2.12). Nadie tiene que hacer nada.

Una venta sale de la cola solo cuando la Caja 1 confirma su numero. Si la respuesta se pierde se manda de
nuevo con el mismo identificador y la Caja 1 devuelve la original. Una venta con problema no frena a las
demas: queda guardada, se ve en el aviso y se reintenta sola.
"""

import sys
import threading

from core import cola_ventas as cola
from flet_app import copia_auto
from flet_app.api_client import ApiError, SinConexion

HILO = "mipos-envio"
CADA_S = 5
CON_PROBLEMA_S = 60

MSG_VERSION = ("la Caja 1 tiene una versión anterior de Mi POS y no puede recibirlas. "
               "Actualiza la Caja 1; aquí siguen guardadas.")

_una = threading.Lock()
_candado = threading.Lock()
_hilo = None


def _enviar(backend):
    """Envia lo pendiente, en orden. True si la Caja 1 siguio respondiendo hasta el final."""
    con_problema = set()
    while True:
        faltan = [p for p in cola.pendientes() if p["op_id"] not in con_problema]
        if not faltan:
            return True
        for p in faltan:
            try:
                r = backend.registrar_venta_sin_caja1(p["venta"])
            except SinConexion as exc:
                cola.registrar_intento(p["op_id"], exc)
                if not backend.responde():
                    return False
                con_problema.add(p["op_id"])  # contesta, pero esta venta le falla
                backend.envio["error"] = str(exc)
            except ApiError as exc:
                cola.registrar_intento(p["op_id"], exc)
                backend.envio["error"] = MSG_VERSION if exc.status == 404 else str(exc)
                if exc.status in (401, 403, 404):
                    return True  # no es de esta venta: a todas les pasaria lo mismo
                con_problema.add(p["op_id"])
            else:
                cola.confirmar(p["op_id"], r["sale_id"], r.get("avisos") or ())
                backend.venta_enviada(p["venta"])
                backend.al_cambiar(False)


def vuelta(backend):
    """Una pasada: si la Caja 1 responde, recibe lo pendiente y recien despues se vuelve a trabajar con ella."""
    with _una:
        try:
            n = cola.resumen()["n"]
        except cola.ColaError as exc:
            n, backend.envio["error"] = 0, str(exc)
        if not backend.sin_caja1 and not n:
            return
        if not backend.responde():
            return
        backend.envio.update(enviando=n > 0, error=None)
        try:
            if n:
                backend.al_cambiar(False)
                try:
                    sigue = _enviar(backend)
                except cola.ColaError as exc:
                    sigue, backend.envio["error"] = True, str(exc)
                if not sigue:
                    backend.activar_sin_caja1()
                    return
            backend.volver()
            if n:
                copia_auto.actualizar(backend)  # si se corta de nuevo, el stock parte del real
        finally:
            backend.envio["enviando"] = False
            backend.al_cambiar(False)


class _Hilo(threading.Thread):
    def __init__(self, obtener_backend):
        super().__init__(name=HILO, daemon=True)
        self.obtener_backend = obtener_backend
        self.despertar = threading.Event()
        self.fin = False

    def run(self):
        while not self.fin:
            self.despertar.clear()
            backend = self.obtener_backend()
            if backend.is_remote and backend.con_sesion:
                try:
                    vuelta(backend)
                except Exception as exc:  # noqa: BLE001 - el hilo no puede morir con ventas por enviar
                    print(f"No se enviaron las ventas: {exc!r}", file=sys.stderr)
                espera = CON_PROBLEMA_S if backend.envio["error"] and not backend.sin_caja1 else CADA_S
            else:
                espera = CADA_S
            self.despertar.wait(espera)


def iniciar(obtener_backend):
    """Un solo hilo por programa. Llamarla de nuevo (otro ingreso) envia al tiro."""
    global _hilo
    with _candado:
        if _hilo is None or not _hilo.is_alive():
            _hilo = _Hilo(obtener_backend)
            _hilo.start()
        else:
            _hilo.obtener_backend = obtener_backend
            _hilo.despertar.set()
        return _hilo


def despertar():
    if _hilo is not None:
        _hilo.despertar.set()


def detener():
    global _hilo
    with _candado:
        if _hilo is not None:
            _hilo.fin = True
            _hilo.despertar.set()
            _hilo.join(timeout=10)
        _hilo = None
