"""Mi POS - Envia a la Caja 1 las ventas y turnos hechos sin conexion (0.2.12). Nadie tiene que hacer nada.

Una venta sale de la cola solo cuando la Caja 1 confirma su numero. Si la respuesta se pierde se manda de
nuevo con el mismo identificador y la Caja 1 devuelve la original. Una venta con problema no frena a las
demas: queda guardada, se ve en el aviso y se reintenta sola. Un turno que no llega si: hasta que la Caja 1 lo
tenga (o diga que no es suyo) se sigue trabajando en esta caja, para no vender en el turno equivocado.
"""

import threading
import time

from core import cola_ventas as cola
from core import registro_errores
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
OP = "Enviar lo cobrado sin conexión"  # en el registro de errores


def _enviar(backend):
    """Envia lo pendiente, en orden. True si ya se puede volver a trabajar con la Caja 1."""
    con_problema, repetida = set(), None
    while True:
        faltan = [p for p in cola.por_enviar() if p["op_id"] not in con_problema]
        if not faltan:
            return True
        for p in faltan:
            venta = p["tipo"] == "venta"
            try:
                r = backend.registrar_venta_sin_caja1(p["venta"]) if venta else backend.registrar_turno_sin_caja1(p["evento"])
            except SinConexion as exc:
                cola.registrar_intento(p["op_id"], exc)
                if not backend.responde():
                    return False
                if repetida != p["op_id"]:
                    repetida = p["op_id"]
                    break  # se perdio la respuesta y la Caja 1 sigue ahi: se repite esta misma, sin perder el orden
                backend.envio["error"] = str(exc)
                registro_errores.registrar(OP, exc)
                if not venta:
                    return False
                con_problema.add(p["op_id"])  # contesta, pero esta venta le falla
            except ApiError as exc:
                cola.registrar_intento(p["op_id"], exc)
                backend.envio["error"] = MSG_VERSION if exc.status == 404 else str(exc)
                registro_errores.registrar(OP, exc)
                if exc.status in (401, 403, 404):
                    return not cola.turnos_por_enviar()  # no es de esta venta: a todas les pasaria lo mismo
                con_problema.add(p["op_id"])
            else:
                cola.confirmar(p["op_id"], r["sale_id" if venta else "turno_id"], r.get("avisos") or ())
                if venta:
                    backend.venta_enviada(p["venta"])
                backend.al_cambiar(False)


def _enviar_borrados(backend):
    """0.2.17: el registro de lo borrado va al final y aparte: si no llega, las ventas ya llegaron y se reintenta."""
    if time.monotonic() < backend.borrados_desde:
        return
    try:
        backend.enviar_borrados()
    except SinConexion:
        pass
    except (ApiError, cola.ColaError) as exc:
        backend.borrados_desde = time.monotonic() + CON_PROBLEMA_S
        registro_errores.registrar("Enviar lo borrado sin conexión", exc)


def vuelta(backend):
    """Una pasada: si la Caja 1 responde, recibe lo pendiente y recien despues se vuelve a trabajar con ella."""
    with _una:
        try:
            n = cola.resumen()["n"] + cola.turnos_por_enviar()
        except cola.ColaError as exc:
            n, backend.envio["error"] = 0, str(exc)
            registro_errores.registrar(OP, exc)
        if not backend.sin_caja1 and not n:
            _enviar_borrados(backend)
            return
        if not backend.responde():
            if backend.falta_pin:
                backend.falta_pin = False
                backend.al_cambiar(False)
            return
        if backend.sin_caja1 and not backend.puede_volver():
            backend.envio.update(enviando=False, error=None)
            backend.al_cambiar(False)
            return
        backend.envio.update(enviando=n > 0, error=None)
        try:
            if n:
                backend.al_cambiar(False)
                try:
                    sigue = _enviar(backend)
                except cola.ColaError as exc:
                    sigue, backend.envio["error"] = True, str(exc)
                    registro_errores.registrar(OP, exc)
                if not sigue:
                    backend.activar_sin_caja1()
                    return
            _enviar_borrados(backend)
            backend.volver()
            if n:
                try:
                    backend.turno_actual()  # con su numero de la Caja 1, por si se corta de nuevo
                except (SinConexion, ApiError):
                    pass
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
                    registro_errores.registrar(OP, exc)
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
