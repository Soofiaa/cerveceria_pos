"""Mi POS - Un hilo pregunta una sola vez, al abrir, si hay una version nueva publicada.

Sin internet o sin respuesta de GitHub no pasa nada: no avisa, no queda en el registro de
errores y no vuelve a preguntar hasta la proxima apertura del programa.
0.2.25: guarda tambien los metadatos de la release (instalador, tamano, huella) para
actualizar de un clic. «Ahora no» esconde el aviso mientras el programa siga abierto y se
guarda por version hasta el dia siguiente; al reabrir se evalua esa postergacion guardada.
"""
import threading

from core import actualizacion, registro_errores, version

HILO = "mipos-version"

_candado = threading.Lock()
_hilo = None
_revisado = False  # una sola consulta por apertura, aunque la pantalla se reconstruya
_estado = {"nueva": None, "release": None, "descartada": None,
           "pospuesta_al_abrir": False, "instalador_listo": None}


def nueva():
    """La version nueva encontrada al abrir, o None."""
    return _estado["nueva"]


def release():
    """Metadatos de la version nueva (instalador, tamano, huella, url), o None."""
    return _estado["release"]


def pospuesta(ahora=None):
    """El aviso esta escondido en esta apertura.

    La decision se toma al abrir (postergacion guardada) o al tocar «Ahora no», y no cambia
    mientras el programa siga abierto, aunque cambie el dia. `ahora` se acepta por
    compatibilidad con quien llama, pero no reevalua nada en esta apertura.
    """
    v = nueva()
    return bool(v and (_estado["descartada"] == v or _estado["pospuesta_al_abrir"]))


def por_avisar(ahora=None):
    """La version nueva, salvo que el aviso este escondido en esta apertura."""
    v = nueva()
    return None if not v or pospuesta(ahora) else v


def descartar():
    """«Ahora no»: no reaparece en esta apertura y queda guardado hasta el dia siguiente."""
    v = nueva()
    if v:
        _estado["descartada"] = v
        actualizacion.posponer(v)


def marcar_instalador_listo(ruta):
    """La limpieza de antiguos nunca borra el instalador verificado que espera instalarse."""
    _estado["instalador_listo"] = ruta


class _Hilo(threading.Thread):
    def __init__(self, al_cambiar):
        super().__init__(name=HILO, daemon=True)
        self.al_cambiar = al_cambiar
        self.fin = threading.Event()

    def run(self):
        try:
            actualizacion.limpiar_antiguos(conservar=_estado["instalador_listo"])
        except Exception as exc:  # noqa: BLE001 - limpiar nunca puede impedir el aviso
            registro_errores.registrar("Limpiar actualizaciones antiguas", exc)
        try:
            rel = version.buscar_release()
        except version.SinRespuesta:
            return  # sin reintento: se vuelve a preguntar recien al reabrir el programa
        except Exception as exc:  # noqa: BLE001 - un aviso nunca puede botar el programa
            registro_errores.registrar("Buscar una version nueva", exc)
            return
        if self.fin.is_set():
            return
        v = rel["version"] if rel else None
        _estado["nueva"], _estado["release"] = v, rel
        _estado["pospuesta_al_abrir"] = bool(v and actualizacion.pospuesta(v))
        if v:
            self.al_cambiar()


def iniciar(al_cambiar):
    """Parte la unica consulta de esta apertura. Llamarlo de nuevo no vuelve a preguntar."""
    global _hilo, _revisado
    with _candado:
        if _revisado:
            if _hilo is not None:
                _hilo.al_cambiar = al_cambiar
            return
        _revisado = True
        _hilo = _Hilo(al_cambiar)
        _hilo.start()


def detener():
    """Cierre del programa (y de las pruebas): la proxima apertura vuelve a preguntar."""
    global _hilo, _revisado
    with _candado:
        if _hilo is not None:
            _hilo.fin.set()
            _hilo.join(timeout=20)
        _hilo = None
        _revisado = False
        _estado.update(nueva=None, release=None, descartada=None,
                       pospuesta_al_abrir=False, instalador_listo=None)
