# core/user_service.py
import hashlib
import os
import sqlite3
from typing import List, Dict, Optional, Any
from core import config as core_config
from core import db_manager
from core.db_manager import get_conn
from core.licencia import exigir_escritura
from core import limite_pin, session

DEVELOPER_NOMBRE = "Developer"


def _hash_pin(pin: str, salt: bytes = None) -> str:
    if salt is None:
        salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, 100000)
    return f"{salt.hex()}${dk.hex()}"


def verify_pin(pin: str, stored_hash: str) -> bool:
    try:
        parts = stored_hash.split("$")
        if len(parts) != 2:
            return False
        salt = bytes.fromhex(parts[0])
        expected_dk = parts[1]
        dk = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, 100000)
        return dk.hex() == expected_dk
    except Exception:
        return False


def validate_pin_format(pin: str) -> str:
    pin = str(pin or "").strip()
    if not pin.isdigit() or not (4 <= len(pin) <= 6):
        raise ValueError("El PIN debe tener entre 4 y 6 dígitos numéricos.")
    return pin


def has_admin() -> bool:
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("SELECT COUNT(*) FROM users WHERE rol = 'admin' AND activo = 1")
        return (cur.fetchone()[0] or 0) > 0


def _hash_sin_pin() -> str:
    """Hash inutilizable para quien no usa PIN (cajero): la columna es
    obligatoria, pero ningún PIN de 4-6 dígitos calza con un secreto
    aleatorio largo. Si pasa a admin se le crea un PIN de verdad."""
    return _hash_pin(os.urandom(32).hex())


def create_user(nombre: str, rol: str, pin: str = "", activo: int = 1) -> int:
    if has_admin():
        exigir_escritura()
        session.exigir_admin()
    elif rol != "admin":
        raise ValueError("El primer usuario debe ser un administrador.")
    # Primer admin: se permite aun en solo lectura (como los guardados internos del
    # arranque); sin el nadie podria entrar a Configuracion a cargar la licencia.

    nombre = str(nombre or "").strip()
    if not nombre:
        raise ValueError("El nombre de usuario no puede estar vacío.")
    if nombre.casefold() == DEVELOPER_NOMBRE.casefold():
        raise ValueError("Ese nombre está reservado.")
    if rol not in ("admin", "cajero"):
        raise ValueError("Rol inválido.")
    # Solo el administrador usa PIN (decisión de Sofia, 2026-12-23): el
    # cajero entra tocando su nombre. Un PIN que venga para un cajero se
    # ignora, no se guarda como clave.
    pin_hash = _hash_pin(validate_pin_format(pin)) if rol == "admin" else _hash_sin_pin()

    with get_conn() as con:
        cur = con.cursor()
        try:
            cur.execute("""
                INSERT INTO users (nombre, rol, pin_hash, activo)
                VALUES (?, ?, ?, ?)
            """, (nombre, rol, pin_hash, int(bool(activo))))
            con.commit()
            uid = cur.lastrowid
        except sqlite3.IntegrityError:
            raise ValueError("Ya existe un usuario con ese nombre.")
    if rol == "admin":
        # Instalación: el código crea solo el Developer oculto, con el PIN
        # pendiente para que lo defina soporte al instalar.
        db_manager.migrate_developer_oculto()
    return uid


def authenticate(nombre: str, pin: str = "") -> Optional[Dict[str, Any]]:
    """Entra un usuario activo. El cajero entra solo con su nombre, sin
    PIN (aunque su fila vieja guarde uno), salvo que el local haya encendido
    el PIN de cajeros (0.2.17): ahi exige el que el mismo creo. Admin y
    Developer exigen su PIN correcto."""
    nombre = str(nombre or "").strip()
    pin = str(pin or "").strip()
    if not nombre:
        return None
    with get_conn() as con:
        cur = con.cursor()
        if nombre.casefold() == DEVELOPER_NOMBRE.casefold():
            cur.execute("""
                SELECT id, nombre, rol, pin_hash, activo, 1
                FROM users
                WHERE rol = 'developer' AND activo = 1 AND pin_pendiente = 0
            """)
        else:
            cur.execute("""
                SELECT id, nombre, rol, pin_hash, activo, rol = 'admin' OR pin_propio
                FROM users
                WHERE nombre = ? AND activo = 1 AND rol <> 'developer'
            """, (nombre,))
        row = cur.fetchone()
        if not row:
            return None
        user_id, uname, urol, upin_hash, uactivo, tiene_pin = row
        if (urol == "cajero" and not core_config.cajero_pin()) or (tiene_pin and pin and verify_pin(pin, upin_hash)):
            return {
                "id": user_id,
                "nombre": uname,
                "rol": urol,
                "activo": uactivo,
            }
    return None


def get_user(user_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            SELECT id, nombre, rol, activo, pin_pendiente
            FROM users
            WHERE id = ?
        """, (user_id,))
        row = cur.fetchone()
        if not row:
            return None
        return {
            "id": row[0],
            "nombre": row[1],
            "rol": row[2],
            "activo": row[3],
            "pin_pendiente": row[4],
        }


def list_users(solo_activos: bool = False) -> List[Dict[str, Any]]:
    with get_conn() as con:
        cur = con.cursor()
        # Developer es oculto: nunca sale en login ni en gestión de usuarios.
        query = "SELECT id, nombre, rol, activo, pin_propio FROM users WHERE rol <> 'developer' "
        if solo_activos:
            query += "AND activo = 1 "
        # Admins primero, y alfabetico por nombre dentro de cada grupo.
        query += "ORDER BY (rol <> 'admin'), nombre COLLATE NOCASE"
        cur.execute(query)
        con_pin = core_config.cajero_pin()
        return [
            {"id": r[0], "nombre": r[1], "rol": r[2], "activo": r[3],
             "requiere_pin": r[2] == "admin" or con_pin,
             "crear_pin": r[2] == "cajero" and con_pin and not r[4]}
            for r in cur.fetchall()
        ]


def pide_pin(nombre: str) -> bool:
    """False solo para un cajero activo con el PIN de cajeros apagado."""
    if core_config.cajero_pin():
        return True
    with get_conn() as con:
        return con.execute("SELECT 1 FROM users WHERE nombre = ? AND activo = 1 AND rol = 'cajero'",
                           (str(nombre or "").strip(),)).fetchone() is None


def _aprobar_crear_pin(pin_admin) -> None:
    """0.2.18: sin esto, el primero en llegar fijaba el PIN de un cajero y entraba como esa persona. ValueError, no
    permiso: quien crea su PIN aun no tiene sesion y la caja adicional tiene que mostrar este texto."""
    if not isinstance(pin_admin, str) or not pin_admin.strip():
        raise ValueError("Para crear el PIN de un cajero hace falta el PIN de un administrador.")
    with get_conn() as con:
        admins = con.execute("SELECT pin_hash FROM users WHERE rol = 'admin' AND activo = 1").fetchall()
    try:
        limite_pin.crear_pin.comprobar(lambda: any(verify_pin(pin_admin.strip(), h) for (h,) in admins),
                                       "PIN de administrador incorrecto: no se creó el PIN.")
    except limite_pin.PinBloqueado:
        raise
    except session.SinPermisoError as exc:
        raise ValueError(exc.mensaje) from None


def crear_pin_cajero(nombre: str, pin: str, pin_admin=None) -> Dict[str, Any]:
    """0.2.17: el cajero crea su PIN la primera vez que entra con el PIN de cajeros encendido, y queda dentro.
    0.2.18: un administrador lo aprueba ahi mismo con su PIN, que no se guarda ni se registra.
    Solo una vez: para cambiarlo, el administrador se lo borra. Como el primer admin, no mira la licencia:
    sin entrar nadie podria ver el aviso."""
    pin_hash = _hash_pin(validate_pin_format(pin))
    if not core_config.cajero_pin():
        raise ValueError("En este local los cajeros entran sin PIN.")
    _aprobar_crear_pin(pin_admin)
    with get_conn() as con:
        cur = con.execute("UPDATE users SET pin_hash = ?, pin_propio = 1 WHERE nombre = ? AND activo = 1 "
                          "AND rol = 'cajero' AND pin_propio = 0", (pin_hash, str(nombre or "").strip()))
        con.commit()
    if cur.rowcount == 0:
        raise ValueError("Ese usuario ya tiene su PIN. Si se olvidó, el administrador lo borra en Usuarios.")
    return authenticate(nombre, pin)


def borrar_pin_cajero(user_id: int) -> None:
    """El cajero crea uno nuevo la próxima vez que entre, con la aprobación de un administrador."""
    exigir_escritura()
    session.exigir_admin()
    with get_conn() as con:
        con.execute("UPDATE users SET pin_hash = ?, pin_propio = 0 WHERE id = ? AND rol = 'cajero'",
                    (_hash_sin_pin(), int(user_id)))
        con.commit()


def existe_developer() -> bool:
    with get_conn() as con:
        return con.execute("SELECT 1 FROM users WHERE rol = 'developer'").fetchone() is not None


def developer_pin_pendiente() -> bool:
    """True si el Developer oculto existe pero soporte aún no define su PIN."""
    with get_conn() as con:
        return con.execute(
            "SELECT 1 FROM users WHERE rol = 'developer' AND pin_pendiente = 1"
        ).fetchone() is not None


def crear_developer(pin: str) -> int:
    """Define el PIN del Developer oculto y lo activa. La fila la crea solo
    el código (migrate_developer_oculto) sin PIN utilizable. Solo lo define
    un administrador con sesión iniciada (al instalar, recién creado el
    admin; después, desde Usuarios): en el login, sin sesión, nadie puede
    fijarlo. Nada del PIN queda en el código."""
    if not has_admin():
        raise ValueError("Primero debe existir el administrador del local.")
    session.exigir_admin()
    exigir_escritura()
    pin = validate_pin_format(pin)
    db_manager.migrate_developer_oculto()  # por si la fila aún no se creó
    with get_conn() as con:
        row = con.execute(
            "SELECT id, pin_pendiente FROM users WHERE rol = 'developer'").fetchone()
        if row and not row[1]:
            raise ValueError("El usuario Developer ya existe.")
        if row:
            con.execute(
                "UPDATE users SET pin_hash = ?, activo = 1, pin_pendiente = 0 WHERE id = ?",
                (_hash_pin(pin), row[0]))
            con.commit()
            return row[0]
        cur = con.execute(
            "INSERT INTO users (nombre, rol, pin_hash, activo, pin_pendiente) "
            "VALUES (?, 'developer', ?, 1, 0)",
            (DEVELOPER_NOMBRE, _hash_pin(pin)))
        con.commit()
        return cur.lastrowid


def cambiar_pin_developer(pin_actual: str, pin_nuevo: str) -> None:
    """El Developer cambia su propio PIN pidiendo el actual. Nadie más."""
    user = session.exigir_developer()
    exigir_escritura()
    pin_nuevo = validate_pin_format(pin_nuevo)
    with get_conn() as con:
        row = con.execute("SELECT pin_hash FROM users WHERE id = ? AND rol = 'developer'",
                          (user["id"],)).fetchone()
        if not row or not verify_pin(str(pin_actual or "").strip(), row[0]):
            raise ValueError("El PIN actual no es correcto.")
        con.execute("UPDATE users SET pin_hash = ?, pin_pendiente = 0 WHERE id = ?",
                    (_hash_pin(pin_nuevo), user["id"]))
        con.commit()


def _exigir_no_developer(user_id: int) -> None:
    u = get_user(int(user_id))
    if u and u.get("rol") == "developer":
        raise session.SinPermisoError("Ese usuario no se puede modificar desde Usuarios.")


def update_user_pin(user_id: int, new_pin: str) -> None:
    exigir_escritura()
    session.exigir_admin()
    _exigir_no_developer(user_id)
    u = get_user(int(user_id))
    if u and u.get("rol") == "cajero":
        raise ValueError("El cajero crea su propio PIN al entrar. Si lo olvidó, usa Borrar PIN." if core_config.cajero_pin()
                         else "El cajero no usa PIN: entra tocando su nombre.")
    new_pin = validate_pin_format(new_pin)
    pin_hash = _hash_pin(new_pin)
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("UPDATE users SET pin_hash = ? WHERE id = ?", (pin_hash, user_id))
        if cur.rowcount == 0:
            raise ValueError("Usuario no existe.")
        con.commit()


def update_user_status(user_id: int, activo: int) -> None:
    exigir_escritura()
    session.exigir_admin()
    _exigir_no_developer(user_id)
    activo = int(bool(activo))
    with get_conn() as con:
        cur = con.cursor()
        if activo == 0:
            # Comprobar si es el último admin activo
            cur.execute("SELECT rol, activo FROM users WHERE id = ?", (user_id,))
            u = cur.fetchone()
            if u and u[0] == "admin" and u[1] == 1:
                cur.execute("SELECT COUNT(*) FROM users WHERE rol = 'admin' AND activo = 1 AND id <> ?", (user_id,))
                if cur.fetchone()[0] == 0:
                    raise ValueError("No se puede desactivar al último administrador activo.")
        cur.execute("UPDATE users SET activo = ? WHERE id = ?", (activo, user_id))
        if cur.rowcount == 0:
            raise ValueError("Usuario no existe.")
        con.commit()


def update_user_role(user_id: int, rol: str, pin: str = "") -> None:
    """Cambia el rol. Cajero→admin exige crear su PIN en el mismo paso
    (antes no tenía); admin→cajero borra su PIN guardado, porque el
    cajero entra sin PIN."""
    exigir_escritura()
    session.exigir_admin()
    _exigir_no_developer(user_id)
    if rol not in ("admin", "cajero"):
        raise ValueError("Rol inválido.")
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("SELECT rol, activo FROM users WHERE id = ?", (user_id,))
        u = cur.fetchone()
        if not u:
            raise ValueError("Usuario no existe.")
        if rol == "cajero" and u[0] == "admin" and u[1] == 1:
            cur.execute("SELECT COUNT(*) FROM users WHERE rol = 'admin' AND activo = 1 AND id <> ?", (user_id,))
            if cur.fetchone()[0] == 0:
                raise ValueError("No se puede cambiar el rol del último administrador activo.")
        if rol == "admin" and u[0] != "admin":
            pin_hash = _hash_pin(validate_pin_format(pin))
            cur.execute("UPDATE users SET rol = ?, pin_hash = ? WHERE id = ?",
                        (rol, pin_hash, user_id))
        elif rol == "cajero" and u[0] != "cajero":
            cur.execute("UPDATE users SET rol = ?, pin_hash = ?, pin_propio = 0 WHERE id = ?",
                        (rol, _hash_sin_pin(), user_id))
        else:
            cur.execute("UPDATE users SET rol = ? WHERE id = ?", (rol, user_id))
        con.commit()
