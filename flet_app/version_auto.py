"""Mi POS - Un hilo pregunta al abrir y dos veces al dia si hay una version nueva publicada (0.2.18).

Sin internet no pasa nada: no avisa, no queda en el registro de errores y prueba mas tarde.
"""
import threading

from core import registro_errores, version

CADA_S = 12 * 60 * 60
REINTENTO_S = 30 * 60
HILO = "mipos-version"

_candado = threading.Lock()
_hilo = None
_estado = {"nueva": None, "descartada": None}


def nueva():
    """La version nueva encontrada, o None."""
    return _estado["nueva"]


def por_avisar():
    """La version nueva, salvo que ya hayan tocado «Ahora no» desde que se abrio el programa."""
    v = nueva()
    return None if v == _estado["descartada"] else v


def descartar():
    _estado["descartada"] = nueva()


class _Hilo(threading.Thread):
    def __init__(self, al_cambiar):
        super().__init__(name=HILO, daemon=True)
        self.al_cambiar = al_cambiar
        self.fin = threading.Event()

    def run(self):
        while not self.fin.is_set():
            espera = CADA_S
            try:
                v = version.buscar_nueva()
                if v != _estado["nueva"] and not self.fin.is_set():
                    _estado["nueva"] = v
                    self.al_cambiar()
            except version.SinRespuesta:
                espera = REINTENTO_S
            except Exception as exc:  # noqa: BLE001 - un aviso nunca puede botar el programa
                registro_errores.registrar("Buscar una version nueva", exc)
            self.fin.wait(espera)


def iniciar(al_cambiar):
    """Un solo hilo por programa. Al reconstruir la pantalla solo cambia a quien se avisa."""
    global _hilo
    with _candado:
        if _hilo is None or not _hilo.is_alive():
            _hilo = _Hilo(al_cambiar)
            _hilo.start()
        else:
            _hilo.al_cambiar = al_cambiar


def detener():
    global _hilo
    with _candado:
        if _hilo is not None:
            _hilo.fin.set()
            _hilo.join(timeout=20)
        _hilo = None
        _estado.update(nueva=None, descartada=None)
