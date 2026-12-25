"""Mi POS - Limite de intentos de PIN de administrador (QA fase 3).

La misma regla del inicio de sesion por API: 5 fallos en 10 minutos bloquean, y mientras dure el
bloqueo ni el PIN correcto sirve. Vive en memoria de la Caja 1: la pantalla y la API corren en el
mismo proceso, asi que comparten la cuenta. No es la cuenta del inicio de sesion: agotar esta no
deja a nadie fuera de su propia sesion.
"""

import threading
import time

from core import session

MAX_FALLOS = 5
VENTANA_S = 10 * 60


class PinBloqueado(session.SinPermisoError):
    def __init__(self, espera_s, de=" de administrador"):
        self.espera_s = espera_s
        minutos = max(1, -(-espera_s // 60))
        super().__init__(f"Demasiados PIN{de} incorrectos. Espera {minutos} "
                         f"minuto{'' if minutos == 1 else 's'} antes de intentar de nuevo.")


class LimitePin:
    def __init__(self, de=" de administrador"):
        self._de = de
        self._fallos = []
        self._lock = threading.Lock()

    def reiniciar(self):
        with self._lock:
            self._fallos = []

    def comprobar(self, verificar, mensaje):
        """Resultado de verificar() si el PIN es correcto. Si no, SinPermisoError(mensaje) y cuenta
        un fallo; con la cuenta llena, PinBloqueado sin mirar el PIN.

        Se verifica con el candado tomado: varios intentos a la vez no pasan todos antes de que se
        anote el primero."""
        with self._lock:
            ahora = time.monotonic()
            self._fallos = [t for t in self._fallos if ahora - t < VENTANA_S]
            if len(self._fallos) >= MAX_FALLOS:
                raise PinBloqueado(max(1, int(VENTANA_S - (ahora - self._fallos[0]))), self._de)
            res = verificar()
            if not res:
                self._fallos.append(time.monotonic())
                raise session.SinPermisoError(mensaje)
            self._fallos = []
            return res


descuento = LimitePin()
reloj = LimitePin()
crear_pin = LimitePin()  # 0.2.18: aprobar el primer PIN de un cajero

# 0.2.17: ingreso en la Caja 1, por persona. La caja adicional lo cuenta en su API (/api/login), con el mismo tope.
_ingresos = {}


def ingreso(nombre):
    return _ingresos.setdefault(str(nombre or "").strip().casefold(), LimitePin(de=""))


def reiniciar_ingresos():
    _ingresos.clear()
