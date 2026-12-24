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
import sqlite3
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

# Reloj atrasado: ultima fecha en que se vio la app abierta. Archivo aparte:
# licencia.json es el archivo firmado y se guarda tal como llega del emisor.
RELOJ_PATH = os.path.join(core_config.USER_DATA_DIR, "licencia.ultima_fecha_vista")

ESTADOS = ("vigente", "por_vencer", "gracia", "vencida", "perpetua")

# ---------- Escalera (Fase U) ----------
MODOS = ("normal", "aviso", "gracia", "solo_lectura")
SOLO_LECTURA = "solo_lectura"

MENSAJE_SIN_LICENCIA = ("Sin licencia: la app abre en solo lectura. "
                        "Carga una licencia vigente en Configuración para operar.")
MENSAJE_SOLO_LECTURA = ("La licencia no permite escribir: la app está en solo lectura. "
                        "Carga una licencia vigente en Configuración.")
# QA fase 3 (B3). Junto a RELOJ_PATH: hasta que venta llega lo ya confirmado, y quien lo confirmo.
SUFIJO_CONFIRMADA = ".confirmada"
REGISTRO_RELOJ = "reloj_recuperaciones.log"


def _dmy(d):
    return d.strftime("%d-%m-%Y")


def mensaje_reloj(hoy, ultima):
    return (f"La fecha de la Caja 1 es {_dmy(hoy)}, pero Mi POS ya registró el {_dmy(ultima)}: el reloj está "
            "atrasado ahora o estuvo adelantado antes. Corrige la fecha del equipo si está mal; cuando sea la "
            "correcta, un administrador debe confirmarla con su PIN en la Caja 1.")


class SoloLecturaError(PermissionError):
    """Se intentó escribir con la app en solo lectura.

    Subclase de PermissionError a propósito: quien no la conozca la trata como
    error de permisos, y la UI la atrapa para mostrar el mensaje claro.
    """

    def __init__(self, mensaje=None):
        self.mensaje = mensaje or MENSAJE_SOLO_LECTURA
        super().__init__(self.mensaje)


# Modo vigente. Lo fija main() al abrir la app (o la API de la Caja 1) y solo
# cambia al cargar una licencia válida en Configuración: nunca por el paso del
# tiempo, para no bloquear a mitad de una venta.
# shortcut: arranca en "normal" para no romper los tests de servicios, que
# mutan datos sin pasar por la app. La app siempre llama a set_modo() al abrir.
_estado = {"modo": "normal", "aviso": None}


def set_modo(modo, aviso=None):
    """Fija el modo de la app. Devuelve el modo efectivo (uno de MODOS)."""
    _estado["modo"] = modo if modo in MODOS else SOLO_LECTURA
    _estado["aviso"] = aviso
    _estado["reiniciar"] = False
    _estado["reloj"] = False
    return _estado["modo"]


def bloquear_hasta_reiniciar(aviso):
    """Fase AO: solo lectura hasta cerrar la app; cargar una licencia no lo quita."""
    set_modo(SOLO_LECTURA, aviso)
    _estado["reiniciar"] = True


def _bloquear_por_reloj(hoy, reloj_path=None):
    set_modo(SOLO_LECTURA, mensaje_reloj(hoy, ultima_fecha_conocida(reloj_path)))
    _estado["reloj"] = True


def bloqueada_por_reloj():
    """True si la app quedo en solo lectura por la fecha del equipo (un admin puede confirmarla)."""
    return bool(_estado.get("reloj"))


def get_modo():
    """Modo vigente (ver MODOS)."""
    return _estado["modo"]


def get_aviso():
    """Aviso del modo vigente (None en normal)."""
    return _estado["aviso"]


def decidir_modo_al_abrir(resultado=None, hoy=None, reloj_path=None):
    """Decide el modo UNA vez, al abrir la app, y lo deja fijo.

    Si la licencia vence con la app abierta el modo no cambia: el bloqueo rige
    en el próximo arranque y nunca interrumpe un cobro en curso. Devuelve
    {"modo", "aviso"}.
    """
    atrasado, hoy = verificar_reloj(hoy, reloj_path)
    if atrasado:
        _bloquear_por_reloj(hoy, reloj_path)
    else:
        if resultado is None:
            resultado = leer_licencia_archivo()
        m = modo_licencia(resultado, hoy)
        set_modo(m["modo"], m["aviso"])
    return {"modo": get_modo(), "aviso": get_aviso()}


def aplicar_licencia_cargada(resultado, hoy=None, reloj_path=None):
    """Única vía para cambiar el modo con la app abierta: la persona cargó una
    licencia en Configuración. Si la licencia permite operar, desbloquea sin
    reiniciar. Nunca baja el modo a solo lectura a mitad de una sesión. Con el reloj
    atrasado sigue en solo lectura. Devuelve {"modo", "aviso"}.
    """
    if _estado.get("reiniciar"):
        return {"modo": get_modo(), "aviso": get_aviso()}  # Fase AO: se restauro un respaldo
    atrasado, hoy = verificar_reloj(hoy, reloj_path)
    if atrasado:
        _bloquear_por_reloj(hoy, reloj_path)
    else:
        m = modo_licencia(resultado, hoy)
        if m["modo"] != SOLO_LECTURA:
            set_modo(m["modo"], m["aviso"])
    return {"modo": get_modo(), "aviso": get_aviso()}


def solo_lectura():
    """True si la app está en solo lectura (ninguna escritura debe pasar)."""
    return _estado["modo"] == SOLO_LECTURA


def exigir_escritura():
    """Lanza SoloLecturaError si la app está en solo lectura.

    La llaman los servicios de core/ antes de cualquier mutación (tickets,
    productos, ventas, config): así el bloqueo cubre UI y API por igual, no
    solo los botones.
    """
    if solo_lectura():
        raise SoloLecturaError(_estado.get("aviso"))


def _dias_texto(n):
    n = int(n)
    return f"{n} día" if abs(n) == 1 else f"{n} días"


def modo_licencia(resultado, ahora=None):
    """Modo de la app desde el resultado COMPLETO de la licencia.

    Recibe {"existe": bool, "valida": bool, "motivo": str, "payload": dict|None}
    porque sin licencia y con licencia inválida también son solo lectura.
    Devuelve {"modo": uno de MODOS, "aviso": str|None}.
    - perpetua y vigente -> "normal" (perpetua nunca entra a la escalera).
    - por_vencer -> "aviso": se avisa y todo funciona.
    - gracia -> "gracia": se avisa y todo funciona.
    - vencida, sin licencia o inválida -> "solo_lectura".
    """
    ahora = ahora or date.today()
    if not isinstance(resultado, dict) or not resultado.get("existe"):
        return {"modo": SOLO_LECTURA, "aviso": MENSAJE_SIN_LICENCIA}
    if not resultado.get("valida"):
        motivo = resultado.get("motivo") or "firma incorrecta"
        return {"modo": SOLO_LECTURA, "aviso": f"Licencia inválida ({motivo}). La app abre en solo lectura."}
    est = estado_licencia(resultado.get("payload"), ahora)
    estado, dias = est["estado"], est["dias_restantes"]
    if estado == "perpetua":
        return {"modo": "normal", "aviso": None}
    if estado == "vigente":
        return {"modo": "normal", "aviso": None}
    if estado == "por_vencer":
        return {"modo": "aviso", "aviso": f"La licencia vence en {_dias_texto(dias)}."}
    if estado == "gracia":
        return {"modo": "gracia",
                "aviso": f"La licencia está vencida, en período de gracia (hace {_dias_texto(-dias)}). Todo sigue funcionando."}
    return {"modo": SOLO_LECTURA,
            "aviso": "La licencia está vencida. La app queda en solo lectura hasta que cargues una licencia vigente."}


def _leer_ultima_fecha(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return _parse_fecha_dia(f.read().strip())
    except (OSError, ValueError):
        return None


def _max_venta_fecha(db_path=None, desde_id=0):
    """Fecha (date) de la venta más reciente según MAX(created_at) de sales, entre las de id mayor
    a desde_id. None si no hay ventas, no hay base o la columna no existe."""
    if db_path is None:
        from core import db_manager as _dbm
        db_path = _dbm.DB_PATH
    if not os.path.exists(db_path):
        return None
    try:
        con = sqlite3.connect(db_path)
        try:
            cur = con.cursor()
            cur.execute("SELECT MAX(created_at) FROM sales WHERE id > ?", (desde_id,))
            r = cur.fetchone()
            if r and r[0]:
                return _parse_fecha_dia(r[0])
        finally:
            con.close()
    except (sqlite3.Error, OSError):
        return None
    return None


def _escribir(path, texto):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(texto)
    os.replace(tmp, path)


def _venta_confirmada(path):
    """Id de la ultima venta que habia al confirmar la fecha: las de antes ya no cuentan (pueden
    haber quedado con la fecha adelantada). 0 si nunca se confirmo."""
    try:
        with open(path + SUFIJO_CONFIRMADA, "r", encoding="utf-8") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return 0


def ultima_fecha_conocida(path=None, db_path=None):
    """Ultima fecha que vio la app: al abrir o en una venta. None si no hay ninguna."""
    path = path or RELOJ_PATH
    fechas = [_leer_ultima_fecha(path), _max_venta_fecha(db_path, _venta_confirmada(path))]
    return max((f for f in fechas if f), default=None)


def recuperar_reloj(pin, hoy=None, reloj_path=None):
    """Un administrador confirma con su PIN que la fecha del equipo ya es la correcta (QA B3).

    Queda registrado y despues se decide el modo como al abrir la app: la fecha confirmada pasa por
    la misma escalera de la licencia. Devuelve {"modo", "aviso"}. Lanza PermissionError (rol o PIN)
    o ValueError (no se puede confirmar); en ambos casos no cambia nada.
    """
    from core import db_manager, limite_pin, session, user_service
    if _estado.get("reiniciar"):
        raise ValueError(get_aviso())
    admin = session.exigir_admin()
    limite_pin.reloj.comprobar(
        lambda: (user_service.authenticate(admin["nombre"], pin) or {}).get("id") == admin["id"],
        "PIN incorrecto: no se cambió nada.")
    hoy = hoy or date.today()
    path = reloj_path or RELOJ_PATH
    lic = leer_licencia_archivo()
    emitida = _parse_fecha_dia((lic["payload"] or {}).get("emitida_en")) if lic["valida"] else None
    if emitida and hoy < emitida:
        raise ValueError(f"La fecha del equipo ({_dmy(hoy)}) no puede ser la correcta: la licencia se emitió el "
                         f"{_dmy(emitida)}. Corrige la fecha del equipo.")
    ultima = ultima_fecha_conocida(path)
    registro = {"cuando": datetime.now().isoformat(sep=" ", timespec="seconds"), "usuario": admin["nombre"],
                "usuario_id": admin["id"], "fecha_equipo": hoy.isoformat(),
                "ultima_fecha_vista": ultima.isoformat() if ultima else None}
    try:
        with db_manager.get_conn() as con:
            venta = con.execute("SELECT COALESCE(MAX(id), 0) FROM sales").fetchone()[0]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(os.path.join(os.path.dirname(path), REGISTRO_RELOJ), "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False) + "\n")
        _escribir(path + SUFIJO_CONFIRMADA, str(venta))
        _escribir(path, hoy.isoformat())
    except (OSError, sqlite3.Error) as exc:
        raise ValueError(f"No se pudo registrar la confirmación, así que la app sigue en solo lectura: {exc}") from exc
    return decidir_modo_al_abrir(lic, hoy, path)


def ultima_recuperacion_reloj():
    """La ultima confirmacion de fecha registrada (dict), o None. Se muestra en Configuracion."""
    try:
        with open(os.path.join(os.path.dirname(RELOJ_PATH), REGISTRO_RELOJ), "r", encoding="utf-8") as f:
            return json.loads(f.read().splitlines()[-1])
    except (OSError, ValueError, IndexError):
        return None


def verificar_reloj(hoy=None, path=None, db_path=None):
    """Control de reloj atrasado. Devuelve (atrasado: bool, hoy: date).

    `atrasado` es True cuando hoy es anterior a la última fecha en que se abrió
    la app (alguien movió el reloj del equipo hacia atrás) O anterior a la
    última venta registrada en sales (no se puede vender con el reloj atrás).
    El archivo solo se actualiza cuando hoy es mayor o igual: un reloj atrasado
    nunca puede "desactualizar" el registro. Si no se puede escribir, se sigue
    comparando.
    """
    hoy = hoy or date.today()
    path = path or RELOJ_PATH
    ultima = _leer_ultima_fecha(path)
    if ultima is not None and hoy < ultima:
        return True, hoy
    # Comparar contra la última venta: no permitir reloj atrasado respecto a ventas.
    max_venta = _max_venta_fecha(db_path, _venta_confirmada(path))
    if max_venta is not None and hoy < max_venta:
        return True, hoy
    if ultima is None or hoy > ultima:
        try:
            _escribir(path, hoy.isoformat())
        except OSError:
            pass
    return False, hoy


def _b64url_decode(texto):
    """base64url sin padding -> bytes. Lanza ValueError si no es válido."""
    return base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4))


def _json_canonico(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def firmar(payload, clave_privada):
    """{"payload", "firma"} como lo espera verificar_licencia. La app no trae la clave privada."""
    firma = base64.urlsafe_b64encode(clave_privada.sign(_json_canonico(payload))).decode("ascii").rstrip("=")
    return {"payload": payload, "firma": firma}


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
    # Acepta el .json firmado o un .txt con el código MIPOS1.
    try:
        texto = crudo.decode("utf-8")
    except UnicodeDecodeError:
        return {"valida": False, "motivo": "El archivo no es una licencia legible.", "payload": None, "existe": False}
    return cargar_licencia_texto(texto, destino)


CODIGO_PREFIJO = "MIPOS1."


def codificar_codigo(datos):
    """Licencia firmada (dict payload+firma) como código pegable MIPOS1.<base64url>.

    Es la misma licencia offline, sin adjuntar archivos: se manda por WhatsApp o
    correo y se pega en Configuración. No acorta la firma; por eso es largo."""
    crudo = json.dumps(datos, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return CODIGO_PREFIJO + base64.urlsafe_b64encode(crudo).decode("ascii").rstrip("=")


def _texto_a_datos(texto):
    """Texto pegado -> dict de licencia. Acepta el JSON completo o el código
    MIPOS1. (con saltos de línea o espacios de por medio). Lanza ValueError."""
    limpio = "".join(texto.split())
    if limpio.upper().startswith(CODIGO_PREFIJO):
        crudo = _b64url_decode(limpio[len(CODIGO_PREFIJO):])
        return json.loads(crudo.decode("utf-8"))
    return json.loads(texto)


def _motivo_vencida(payload, destino):
    """Por que una licencia firmada pero ya vencida no se guarda, o None si se puede guardar.

    Vencida del todo nunca se guarda: al reiniciar dejaria la app en solo lectura. En su periodo de
    gracia todavia deja operar: se guarda solo si la actual no esta mejor."""
    est = estado_licencia(payload)
    if est["estado"] not in ("gracia", "vencida"):
        return None
    vence = _parse_fecha_dia(payload.get("vence_en"))
    motivo = (f"está vencida desde el {_dmy(vence)} (hoy es {_dmy(date.today())} en este equipo)."
              if vence else "está vencida: no trae una fecha de vencimiento válida.")
    if est["estado"] == "vencida":
        return motivo
    actual = leer_licencia_archivo(destino)
    if modo_licencia(actual)["modo"] == SOLO_LECTURA:
        return None
    dias = estado_licencia(actual["payload"])["dias_restantes"]
    return motivo if dias is None or dias > est["dias_restantes"] else None


def cargar_licencia_texto(texto, destino=None):
    """Igual que cargar_licencia pero desde texto pegado en la app: el contenido
    completo del archivo .json o el código MIPOS1. Verifica la firma y que no esté
    vencida antes de guardar; si no vale no escribe nada. Nunca lanza."""
    texto = (texto or "").strip()
    if not texto:
        return {"valida": False, "motivo": "No pegaste ninguna licencia.", "payload": None, "existe": False}
    try:
        datos = _texto_a_datos(texto)
    except (ValueError, UnicodeDecodeError):
        return {"valida": False, "motivo": "Eso no es una licencia ni un código MIPOS1 válido.",
                "payload": None, "existe": False}
    resultado = verificar_licencia(datos)
    if resultado["valida"]:
        vencida = _motivo_vencida(resultado["payload"], destino)
        if vencida:
            return {"valida": False, "vencida": True, "motivo": vencida, "payload": None, "existe": False}
        try:
            guardar_licencia(datos, destino)
        except OSError as exc:
            return {"valida": False, "motivo": f"La licencia es válida pero no se pudo guardar: {exc}",
                    "payload": None, "existe": False}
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
            lineas.append(f"Vence el {vence} ({'queda' if dias == 1 else 'quedan'} {_dias_texto(dias)}).")
        else:
            lineas.append(f"Venció el {vence} (hace {_dias_texto(-dias)}).")
        if est["estado"] == "por_vencer":
            aviso = f"La licencia vence en {_dias_texto(dias)}."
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
    from core import session
    session.exigir_no_developer()
    path = path or LICENCIA_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):  # respaldo de la licencia anterior, por si hay que volver
        try:
            with open(path, "rb") as f:
                anterior = f.read()
            with open(f"{path}.bak", "wb") as f:
                f.write(anterior)
        except OSError:
            pass
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path
