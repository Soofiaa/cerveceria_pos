"""Mi POS - Sesion del usuario (Fase W).

Quien esta usando la caja ahora. Lo fija el login (elegir usuario + PIN) y
cambia solo al cambiar de usuario desde la interfaz. Vive en memoria del
proceso: cerrar la app deja la sesion sin iniciar.

Los permisos se revisan aqui y en los servicios de core/, no solo en los
botones: asi la API y la UI quedan cubiertas por la misma regla.

La API de la Caja 1 atiende a otras personas en el mismo proceso: mientras dura una peticion, la
sesion de ESE hilo es la de quien llama (sesion_remota), nunca la de quien esta en la pantalla.
"""

import threading

ROLES = ("admin", "cajero", "developer")

# Usuario de la sesion, o None sin sesion iniciada.
_actual = {"user": None}
_hilo = threading.local()


def sesion_remota(user):
    """La peticion que atiende este hilo es de `user` (None: todavia sin identificar)."""
    _hilo.remota = (dict(user) if user else None,)


def fin_sesion_remota():
    _hilo.remota = None


class SinSesionError(PermissionError):
    """Se intento operar sin sesion iniciada.

    Subclase de PermissionError: quien no la conozca la trata como error de
    permisos, y la UI y la API la atrapan para dar el mensaje claro.
    """

    def __init__(self, mensaje=None):
        self.mensaje = mensaje or "Inicia sesión para vender."
        super().__init__(self.mensaje)


class SinPermisoError(PermissionError):
    """El rol de la sesion no alcanza para esta operacion."""

    def __init__(self, mensaje=None):
        self.mensaje = mensaje or "Tu rol no permite esta operación."
        super().__init__(self.mensaje)


def iniciar(user):
    """Deja al usuario como sesion activa. `user` es el dict de user_service."""
    if not isinstance(user, dict) or not user.get("id"):
        raise ValueError("Usuario inválido.")
    if not user.get("activo"):
        raise ValueError("El usuario está desactivado.")
    _actual["user"] = dict(user)
    return _actual["user"]


def cerrar():
    """Cierra la sesion (cambiar de usuario)."""
    _actual["user"] = None


def actual():
    """Usuario de la sesion, o None."""
    remota = getattr(_hilo, "remota", None)
    return remota[0] if remota is not None else _actual["user"]


def user_id():
    """Id del usuario de la sesion, o None sin sesion (ventas antiguas quedan NULL)."""
    u = actual()
    return u["id"] if u else None


def rol():
    """Rol de la sesion, o None sin sesion."""
    u = actual()
    return u["rol"] if u else None


def es_admin():
    return rol() == "admin"


def es_developer():
    return rol() == "developer"


def exigir_no_developer():
    """El Developer solo configura boleta electrónica: nada de negocio."""
    if es_developer():
        raise SinPermisoError("El usuario Developer solo puede configurar la boleta electrónica.")


def exigir_sesion():
    """Sesión operativa (admin/cajero). Developer no vende ni opera la caja."""
    if actual() is None:
        raise SinSesionError()
    exigir_no_developer()
    return actual()


def exigir_developer():
    """Solo la sesión Developer local, para boleta electrónica y su propio PIN."""
    if actual() is None:
        raise SinSesionError()
    if not es_developer():
        raise SinPermisoError("Solo el usuario Developer puede configurar la boleta electrónica.")
    return actual()


def exigir_admin():
    """Lanza SinSesionError sin sesion, o SinPermisoError si no es admin."""
    exigir_sesion()
    if not es_admin():
        raise SinPermisoError()
    return actual()


def exigir_sesion_de(uid=None):
    """Valida sesion activa si uid es None, o valida ese usuario activo en BD."""
    if uid is None:
        return exigir_sesion()
    from core import user_service
    u = user_service.get_user(int(uid))
    if not u or not u.get("activo"):
        raise SinSesionError("Usuario inválido o desactivado.")
    if u.get("rol") == "developer":
        raise SinPermisoError("El usuario Developer solo puede configurar la boleta electrónica.")
    return u


def exigir_admin_de(uid=None):
    """Valida admin en sesion activa si uid es None, o valida ese usuario en BD."""
    if uid is None:
        return exigir_admin()
    u = exigir_sesion_de(uid)
    if u.get("rol") != "admin":
        raise SinPermisoError()
    return u
