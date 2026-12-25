"""Sonido de confirmación al escanear (0.2.23, Sofia).

En caja no se puede mirar la pantalla por cada producto: un pitido corto
y agudo dice «entró» y uno grave y más largo dice «no se encontró».
Suena en otro hilo para nunca frenar el escaneo, y si el computador no
puede sonar, no pasa nada: vender nunca depende del sonido.
"""

import threading

_OK = (1568, 70)     # agudo y corto: entró
_ERROR = (220, 200)  # grave y largo: no entró


def _reproducir(frecuencia, duracion_ms):
    try:
        import winsound
        winsound.Beep(int(frecuencia), int(duracion_ms))
    except Exception:
        pass  # sin parlante o no Windows: silencio, la venta sigue


def sonar(ok, cfg=None):
    """Pitido de escaneo. Apagado en Configuración → Venta, no suena."""
    if cfg is not None and cfg.get("sonido_escaneo_enabled", True) is False:
        return
    frecuencia, duracion = _OK if ok else _ERROR
    threading.Thread(target=_reproducir, args=(frecuencia, duracion), daemon=True).start()
