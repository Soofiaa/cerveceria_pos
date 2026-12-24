"""0.2.10: archivo llave que abre el candado de Boleta electronica.

Lo firma soporte con su clave privada (scripts/generar_llave_soporte.py); la app solo lleva la publica,
asi que nadie puede fabricar ni alargar una. Se lee del pendrive y no se copia al equipo. El vencimiento va en
`valida_hasta` y no en `vence_en`: con ese nombre la llave tambien pasaria por licencia.
"""

import json
from datetime import date

from core import db_manager, licencia, session

# Clave publica de soporte (PEM). Vacia: vale la de las licencias. Es publica, no un secreto.
CLAVE_PUBLICA_PEM = ""

TIPO = "llave_soporte"
_MAX_BYTES = 10_000
_NO_ES = "Ese archivo no es una llave de Mi POS."


def clave_publica():
    return CLAVE_PUBLICA_PEM or licencia.CLAVE_PUBLICA_PEM


def crear(clave_privada, valida_hasta, hoy=None):
    """Llave firmada (dict), valida hasta `valida_hasta` inclusive. La usa el generador de soporte."""
    return licencia.firmar({"tipo": TIPO, "emitida_en": (hoy or date.today()).isoformat(),
                            "valida_hasta": valida_hasta.isoformat()}, clave_privada)


def verificar(ruta):
    """Fecha hasta la que vale la llave. ValueError con el motivo si no sirve."""
    try:
        with open(ruta, "rb") as f:
            crudo = f.read(_MAX_BYTES + 1)
    except OSError as exc:
        raise ValueError(f"No se pudo abrir el archivo: {exc}") from exc
    try:
        datos = json.loads(crudo.decode("utf-8")) if len(crudo) <= _MAX_BYTES else None
    except ValueError:
        datos = None
    payload = datos.get("payload") if isinstance(datos, dict) else None
    if not isinstance(payload, dict) or payload.get("tipo") != TIPO:
        raise ValueError(_NO_ES)
    if not licencia.verificar_licencia(datos, clave_publica())["valida"]:
        raise ValueError("La llave no es válida: el archivo fue alterado o no lo emitió Mi POS.")
    try:
        hasta = date.fromisoformat(payload.get("valida_hasta"))
    except (TypeError, ValueError):
        raise ValueError("La llave no trae una fecha de vencimiento válida.") from None
    if date.today() > hasta:
        raise ValueError(f"La llave venció el {hasta.strftime('%d-%m-%Y')}. Genera una nueva.")
    return hasta


def abrir(ruta):
    """Un administrador abre el candado: la sesion pasa a Developer, que solo ve Boleta electronica.

    No activa al usuario ni le pone PIN: al cambiar de usuario hay que volver a mostrar la llave."""
    session.exigir_admin()
    verificar(ruta)
    db_manager.migrate_developer_oculto()  # por si la fila aun no se creo
    with db_manager.get_conn() as con:
        fila = con.execute("SELECT id, nombre FROM users WHERE rol = 'developer'").fetchone()
    if fila is None:
        raise ValueError("Hay un usuario llamado «Developer». Cámbiale el nombre y vuelve a intentar.")
    return session.iniciar({"id": fila[0], "nombre": fila[1], "rol": "developer", "activo": 1})
