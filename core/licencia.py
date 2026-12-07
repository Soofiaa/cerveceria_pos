"""Licencia de Mi POS (Fase T): verificación local de la licencia firmada.

El emisor firma licencias JSON con Ed25519. El archivo tiene la forma:
    {"payload": {...}, "firma": "<base64url sin padding>"}
La firma es sobre el JSON canónico del payload:
    json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

Clave pública embebida en la app (PEM). Los tests generan sus propias claves
de juguete y nunca usan esta.
"""

import base64
import json
import os
from datetime import date, datetime

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from core import config as core_config

CLAVE_PUBLICA_PEM = """-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEAfjXecbCXrifWeXh3dd8rdmpfg3nZf6XDXWKHFfySi2s=
-----END PUBLIC KEY-----
"""

LICENCIA_PATH = os.path.join(core_config.USER_DATA_DIR, "licencia.json")

ESTADOS = ("vigente", "por_vencer", "gracia", "vencida", "perpetua")


def _b64url_decode(texto):
    """base64url sin padding -> bytes. Lanza ValueError si no es válido."""
    return base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4))


def _json_canonico(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _parse_fecha_dia(valor):
    """ISO 'AAAA-MM-DD' (o con hora, microsegundos y offset) -> date local. None si no se entiende."""
    if not valor:
        return None
    try:
        dt = datetime.fromisoformat(str(valor).strip())
    except ValueError:
        return None
    # Con offset (el emisor manda +00:00) se pasa a la hora local antes de tomar el día.
    return (dt.astimezone() if dt.tzinfo else dt).date()


def _cargar_clave_publica(clave_publica_pem):
    clave = serialization.load_pem_public_key(clave_publica_pem.encode("utf-8"))
    if not isinstance(clave, Ed25519PublicKey):
        raise ValueError("La clave pública no es Ed25519")
    return clave


def verificar_licencia(datos, clave_publica_pem=None):
    """Verifica la firma de `datos` (dict con "payload" y "firma", o el texto JSON).

    Nunca lanza excepción por archivo corrupto o campos faltantes: devuelve
    {"valida": bool, "motivo": str, "payload": dict|None}.
    """
    clave_publica_pem = clave_publica_pem or CLAVE_PUBLICA_PEM
    try:
        if isinstance(datos, (bytes, bytearray)):
            datos = datos.decode("utf-8")
        if isinstance(datos, str):
            datos = json.loads(datos)
        if not isinstance(datos, dict):
            return {"valida": False, "motivo": "El archivo no es un objeto JSON.", "payload": None}
        payload = datos.get("payload")
        firma = datos.get("firma")
        if not isinstance(payload, dict):
            return {"valida": False, "motivo": "Falta el campo \"payload\" o no es un objeto.", "payload": None}
        if not isinstance(firma, str) or not firma:
            return {"valida": False, "motivo": "Falta el campo \"firma\".", "payload": None}
        clave = _cargar_clave_publica(clave_publica_pem)
        firma_bytes = _b64url_decode(firma)
        clave.verify(firma_bytes, _json_canonico(payload))
        return {"valida": True, "motivo": "", "payload": payload}
    except InvalidSignature:
        return {"valida": False, "motivo": "La firma no corresponde al contenido (archivo alterado o de otro emisor).", "payload": None}
    except (ValueError, TypeError, KeyError, UnicodeDecodeError) as exc:
        return {"valida": False, "motivo": f"Archivo de licencia corrupto o ilegible: {exc}", "payload": None}


def estado_licencia(payload, ahora=None):
    """Estado de la licencia a la fecha `ahora` (date; por defecto hoy).

    Devuelve {"estado": uno de ESTADOS, "dias_restantes": int|None}.
    - perpetua: plan "perpetua" (vence_en se ignora).
    - vigente: vence_en en el futuro y faltan más de aviso_dias.
    - por_vencer: faltan <= aviso_dias (incluye vence hoy, 0 restantes).
    - gracia: vencida hace <= gracia_dias días.
    - vencida: vencida hace más de gracia_dias días.
    Sin vence_en legible en plan mensual -> "vencida" (dias None).
    """
    ahora = ahora or date.today()
    if not isinstance(payload, dict):
        return {"estado": "vencida", "dias_restantes": None}
    plan = str(payload.get("plan") or "")
    if plan == "perpetua":
        return {"estado": "perpetua", "dias_restantes": None}
    aviso = payload.get("aviso_dias", 7)
    gracia = payload.get("gracia_dias", 10)
    try:
        aviso = int(aviso)
        gracia = int(gracia)
    except (TypeError, ValueError):
        aviso, gracia = 7, 10
    vence = _parse_fecha_dia(payload.get("vence_en"))
    if vence is None:
        return {"estado": "vencida", "dias_restantes": None}
    restantes = (vence - ahora).days
    if restantes > aviso:
        return {"estado": "vigente", "dias_restantes": restantes}
    if restantes >= 0:
        return {"estado": "por_vencer", "dias_restantes": restantes}
    if -restantes <= gracia:
        return {"estado": "gracia", "dias_restantes": restantes}
    return {"estado": "vencida", "dias_restantes": restantes}


def leer_licencia_archivo(path=None):
    """Lee y verifica licencia.json. Devuelve el resultado de verificar_licencia
    con "existe": False si el archivo no está."""
    path = path or LICENCIA_PATH
    if not os.path.exists(path):
        return {"valida": False, "existe": False, "motivo": "Sin licencia.", "payload": None}
    try:
        with open(path, "r", encoding="utf-8") as f:
            datos = json.load(f)
    except (OSError, ValueError) as exc:
        return {"valida": False, "existe": True, "motivo": f"No se pudo leer licencia.json: {exc}", "payload": None}
    resultado = verificar_licencia(datos)
    resultado["existe"] = True
    return resultado


def cargar_licencia(origen, destino=None):
    """Lee el archivo elegido por la persona y, solo si la firma es válida, lo
    guarda como licencia.json. Si no vale no escribe nada. Nunca lanza."""
    try:
        with open(origen, "rb") as f:
            crudo = f.read()
    except OSError as exc:
        return {"valida": False, "motivo": f"No se pudo abrir el archivo: {exc}", "payload": None}
    resultado = verificar_licencia(crudo)
    if resultado["valida"]:
        try:
            guardar_licencia(json.loads(crudo.decode("utf-8")), destino)
        except OSError as exc:
            return {"valida": False, "motivo": f"La licencia es válida pero no se pudo guardar: {exc}", "payload": None}
    resultado["existe"] = resultado["valida"]
    return resultado


PLANES = {"mensual": "Mensual", "perpetua": "Perpetua"}


def describir(resultado, ahora=None):
    """Texto para Configuración y aviso discreto del POS.

    Devuelve (lineas, aviso): aviso es None salvo licencia válida por vencer,
    en gracia o vencida. Sin licencia o inválida no se avisa fuera de Configuración.
    """
    if not resultado.get("existe"):
        return ["Sin licencia."], None
    if not resultado.get("valida"):
        return [f"Licencia inválida: {resultado.get('motivo') or 'firma incorrecta'}"], None
    p = resultado["payload"]
    est = estado_licencia(p, ahora)
    dias = est["dias_restantes"]
    local = str(p.get("local_nombre") or "")
    if p.get("local_rut"):
        local += f" ({p['local_rut']})"
    lineas = [
        f"Local: {local}",
        f"Plan: {PLANES.get(p.get('plan'), p.get('plan') or '')} · Cajas: {p.get('cajas', '')}",
    ]
    aviso = None
    if est["estado"] == "perpetua":
        lineas.append("Vencimiento: no vence (perpetua).")
    else:
        fecha = _parse_fecha_dia(p.get("vence_en"))
        vence = fecha.strftime("%d-%m-%Y") if fecha else "sin fecha"
        if dias is None:
            lineas.append(f"Vencimiento: {vence}.")
        elif dias >= 0:
            lineas.append(f"Vence el {vence} (quedan {dias} días).")
        else:
            lineas.append(f"Venció el {vence} (hace {-dias} días).")
        if est["estado"] == "por_vencer":
            aviso = f"La licencia vence en {dias} días."
        elif est["estado"] in ("gracia", "vencida"):
            aviso = "La licencia está vencida. Renuévala en Configuración."
    lineas.append(f"Estado: {ETIQUETAS[est['estado']]}")
    return lineas, aviso


ETIQUETAS = {
    "vigente": "Vigente", "por_vencer": "Por vencer", "gracia": "Vencida (en período de gracia)",
    "vencida": "Vencida", "perpetua": "Perpetua",
}


def guardar_licencia(datos, path=None):
    """Guarda `datos` (ya verificados por quien llama) como licencia.json en la
    carpeta de datos de MiPOS, con escritura atómica. Devuelve la ruta."""
    path = path or LICENCIA_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path
