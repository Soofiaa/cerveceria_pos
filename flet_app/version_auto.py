"""Mi POS - Un hilo pregunta al abrir y dos veces al dia si hay una version nueva publicada (0.2.18).

Sin internet no pasa nada: no avisa, no queda en el registro de errores y prueba mas tarde.
0.2.25: guarda tambien los metadatos de la release (instalador, tamano, huella) para
actualizar de un clic, y «Ahora no» esconde el aviso hasta el dia siguiente, por version.
"""
import threading
import time
from datetime import datetime

from core import actualizacion, registro_errores, version

CADA_S = 12 * 60 * 60
REINTENTO_S = 30 * 60
_REVISAR_POSPUESTA_S = 60
HILO = "mipos-version"

_candado = threading.Lock()
_hilo = None
_estado = {"nueva": None, "release": None, "descartada": None, "instalador_listo": None}


def nueva():
    """La version nueva encontrada, o None."""
    return _estado["nueva"]


def release():
    """Metadatos de la version nueva (instalador, tamano, huella, url), o None."""
    return _estado["release"]


def _descartada_vigente(v, ahora=None):
    descartada = _estado["descartada"]
    return bool(descartada and descartada[0] == v and descartada[1] > (ahora or datetime.now()))


def pospuesta(ahora=None):
    """«Ahora no» sigue vigente hoy, en esta sesion o persistido de una apertura anterior."""
    v = nueva()
    return bool(v and (_descartada_vigente(v, ahora) or actualizacion.pospuesta(v, ahora)))


def por_avisar(ahora=None):
    """La version nueva, salvo «Ahora no» vigente hasta el dia siguiente."""
    v = nueva()
    return None if not v or pospuesta(ahora) else v


def descartar():
    """«Ahora no»: no vuelve a salir hoy, ni reabriendo el programa; manana vuelve."""
    v = nueva()
    if v:
        _estado["descartada"] = (v, actualizacion.posponer(v))


def marcar_instalador_listo(ruta):
    """La limpieza periodica nunca borra el instalador verificado que espera instalarse."""
    _estado["instalador_listo"] = ruta


class _Hilo(threading.Thread):
    def __init__(self, al_cambiar):
        super().__init__(name=HILO, daemon=True)
        self.al_cambiar = al_cambiar
        self.fin = threading.Event()

    def run(self):
        pospuesta_vista = pospuesta()
        proxima_consulta = 0.0
        while not self.fin.is_set():
            cambio = False
            if time.monotonic() >= proxima_consulta:
                espera = CADA_S
                actualizacion.limpiar_antiguos(conservar=_estado["instalador_listo"])
                try:
                    rel = version.buscar_release()
                    v = rel["version"] if rel else None
                    if v != _estado["nueva"] and not self.fin.is_set():
                        _estado["nueva"], _estado["release"] = v, rel
                        cambio = True
                except version.SinRespuesta:
                    espera = REINTENTO_S
                except Exception as exc:  # noqa: BLE001 - un aviso nunca puede botar el programa
                    registro_errores.registrar("Buscar una version nueva", exc)
                proxima_consulta = time.monotonic() + espera
            pospuesta_ahora = pospuesta()
            if not self.fin.is_set() and (cambio or (pospuesta_vista and not pospuesta_ahora)):
                # Tambien al vencer un «Ahora no» de ayer con el programa abierto.
                self.al_cambiar()
            pospuesta_vista = pospuesta_ahora
            # Despertar cada minuto solo para ver si vencio la postergacion; GitHub, cada 12 h.
            self.fin.wait(max(0.01, min(_REVISAR_POSPUESTA_S,
                                         proxima_consulta - time.monotonic())))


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
        _estado.update(nueva=None, release=None, descartada=None, instalador_listo=None)
