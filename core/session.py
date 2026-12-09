"""Mi POS - Sesion del usuario (Fase W).

Quien esta usando la caja ahora. Lo fija el login (elegir usuario + PIN) y
cambia solo al cambiar de usuario desde la interfaz. Vive en memoria del
proceso: cerrar la app deja la sesion sin iniciar.

Los permisos se revisan aqui y en los servicios de core/, no solo en los
botones: asi la API y la UI quedan cubiertas por la misma regla.
"""

ROLES = ("admin", "cajero")

# Usuario de la sesion, o None sin sesion iniciada.
_actual = {"user": None}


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
    return _actual["user"]


def user_id():
    """Id del usuario de la sesion, o None sin sesion (ventas antiguas quedan NULL)."""
    u = _actual["user"]
    return u["id"] if u else None


def rol():
    """Rol de la sesion, o None sin sesion."""
    u = _actual["user"]
    return u["rol"] if u else None


def es_admin():
    return rol() == "admin"


def exigir_sesion():
    """Lanza SinSesionError si no hay sesion iniciada (sin sesion no se vende)."""
    if _actual["user"] is None:
        raise SinSesionError()
    return _actual["user"]


def exigir_admin():
    """Lanza SinSesionError sin sesion, o SinPermisoError si no es admin."""
    exigir_sesion()
    if not es_admin():
        raise SinPermisoError()
    return _actual["user"]


def exigir_sesion_de(uid=None):
    """Valida sesion activa si uid es None, o valida ese usuario activo en BD."""
    if uid is None:
        return exigir_sesion()
    from core import user_service
    u = user_service.get_user(int(uid))
    if not u or not u.get("activo"):
        raise SinSesionError("Usuario inválido o desactivado.")
    return u


def exigir_admin_de(uid=None):
    """Valida admin en sesion activa si uid es None, o valida ese usuario en BD."""
    if uid is None:
        return exigir_admin()
    u = exigir_sesion_de(uid)
    if u.get("rol") != "admin":
        raise SinPermisoError()
    return u
