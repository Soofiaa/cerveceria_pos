"""Mi POS - La Caja 1 hace sola el respaldo externo (0.2.16).

Un hilo aparte mira cada minuto si toca copiar (ver core/respaldo_externo.py). Copiar no detiene la venta, y un
fallo solo deja un aviso. Una caja adicional nunca arranca este hilo: no tiene base propia.
"""

import threading

from core import registro_errores
from core import respaldo_externo as externo

CADA_S = 60
HILO = "mipos-respaldo-externo"

_candado = threading.Lock()
_hilo = None


def vuelta(forzar=False):
    """Una pasada: copia si toca (o si se pide). Devuelve lo de respaldar(), o None si no tocaba."""
    if forzar or externo.toca():
        return externo.respaldar()
    return None


class _Hilo(threading.Thread):
    def __init__(self, al_cambiar):
        super().__init__(name=HILO, daemon=True)
        self.al_cambiar = al_cambiar
        self.despertar = threading.Event()
        self.forzar = False
        self.fin = False

    def run(self):
        while not self.fin:
            self.despertar.clear()
            forzar, self.forzar = self.forzar, False
            try:
                if vuelta(forzar) is not None:
                    self.al_cambiar()
            except Exception as exc:  # noqa: BLE001 - el hilo no puede morir y dejar de respaldar
                registro_errores.registrar("Respaldo externo", exc)
            self.despertar.wait(CADA_S)


def iniciar(al_cambiar):
    """Un solo hilo por programa. Al reconstruir la pantalla solo cambia a quien se avisa."""
    global _hilo
    with _candado:
        if _hilo is None or not _hilo.is_alive():
            _hilo = _Hilo(al_cambiar)
            _hilo.start()
        else:
            _hilo.al_cambiar = al_cambiar
        return _hilo


def despertar(forzar=False):
    if _hilo is not None:
        _hilo.forzar = _hilo.forzar or forzar
        _hilo.despertar.set()


def turno_cerrado():
    """Se cerro un turno (de cualquier caja): si asi esta configurado, pide una copia. Nunca lanza."""
    try:
        if externo.activo() and externo.ajustes()["al_cerrar_turno"]:
            externo.pedir()
            despertar()
    except Exception as exc:  # noqa: BLE001 - el turno ya quedo cerrado
        registro_errores.registrar("Pedir el respaldo externo al cerrar turno", exc)


def detener():
    global _hilo
    with _candado:
        if _hilo is not None:
            _hilo.fin = True
            _hilo.despertar.set()
            _hilo.join(timeout=10)
        _hilo = None
