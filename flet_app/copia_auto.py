"""Mi POS - La caja adicional mantiene al dia su copia de productos (0.2.12).

Un hilo aparte pregunta a la Caja 1 cada minuto. Si nada cambio, la respuesta es de unos bytes. Un
fallo aqui nunca interrumpe la venta: queda la copia anterior y se intenta en la vuelta siguiente.
"""

import sqlite3
import threading

from core import copia_caja1 as copia
from core import registro_errores
from flet_app.api_client import ApiError, SinConexion

CADA_S = 60

_candado = threading.Lock()
_hilo = None


def actualizar(backend):
    """Una vuelta. True si la copia quedo al dia."""
    try:
        datos = backend.pedir_copia(copia.huella_guardada(backend.origen))
        if datos.get("sin_cambios"):
            copia.marcar_comprobada(datos.get("hora_caja1"))
        else:
            copia.guardar(datos, backend.origen)
        return True
    except SinConexion:
        return False
    except (ApiError, copia.CopiaInvalida, sqlite3.Error, OSError) as exc:
        # 404: la Caja 1 tiene una version anterior. 401: sesion vencida o clave cambiada.
        registro_errores.registrar("Actualizar la copia de productos", exc)
        return False


class _Hilo(threading.Thread):
    def __init__(self, obtener_backend):
        super().__init__(name="mipos-copia", daemon=True)
        self.obtener_backend = obtener_backend
        self.despertar = threading.Event()
        self.fin = False

    def run(self):
        while not self.fin:
            self.despertar.clear()
            backend = self.obtener_backend()
            if backend.is_remote and backend.con_sesion:
                try:
                    actualizar(backend)
                except Exception as exc:  # noqa: BLE001 - el hilo no puede morir y dejar la copia vieja
                    registro_errores.registrar("Actualizar la copia de productos", exc)
            self.despertar.wait(CADA_S)


def iniciar(obtener_backend):
    """Un solo hilo por programa. Llamarla de nuevo (otro ingreso) actualiza al tiro."""
    global _hilo
    with _candado:
        if _hilo is None or not _hilo.is_alive():
            _hilo = _Hilo(obtener_backend)
            _hilo.start()
        else:
            _hilo.obtener_backend = obtener_backend
            _hilo.despertar.set()
        return _hilo


def detener():
    global _hilo
    with _candado:
        if _hilo is not None:
            _hilo.fin = True
            _hilo.despertar.set()
            _hilo.join(timeout=10)
        _hilo = None
