"""Mi POS - API HTTP de la Caja 1 (Fase 5.1, multi-caja).

Corre en la Caja 1 y expone las operaciones del POS usando los servicios de
core/ contra la base real de esa maquina. Las cajas cliente no tocan ninguna
base: todo pasa por aqui. Los IDs de venta y el stock los decide solo este
servidor (core.sales_service.cobrar_ticket).

Alcance: solo el flujo de POS. Autenticacion por clave compartida
(X-Caja-Token) MAS sesion de usuario: /api/login valida el PIN y emite un
token de sesion firmado (X-Session-Token) que exigen los endpoints de
negocio. X-User-Id ya no identifica a nadie. Sin TLS (shortcut: red WiFi del
local, agregar TLS si deja de ser de confianza).
"""

import base64
import binascii
import functools
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
from urllib.parse import unquote

from flask import Flask, after_this_request, g, jsonify, request
from werkzeug.serving import run_simple

from core import caja_service as caja
from core import cajas_service
from core import compras_service as compras
from core import config as core_config
from core import db_manager
from core import dte_service as dte
from core import envase_service as envases
from core import etiquetas_service as etiquetas
from core import fiado_service as fs
from core import foto_service as fotos
from core import licencia
from core import borrados_service, limite_pin
from core import cola_ventas
from core import copia_caja1
from core import operaciones_service as operaciones
from core import product_backup_service as pbs
from core import product_service as ps
from core import report_service as rs
from core import sales_service as ss
from core import session
from core import turno_service
from core import ventas_sin_caja1
from core import ticket_service as ts
from core import user_service, version
from flet_app import respaldo_auto
from flet_app.multicaja import ensure_api_session_secret, ensure_api_token, ensure_inventory_key

API_VERSION = 1
PAY_METHODS = ss.PAY_METHODS
_STARTED = time.time()  # para uptime_s en /api/health
MSG_INVENTARIO_TELEFONO_APAGADO = "El inventario está desactivado en este local."
MSG_SESION = ("Tu sesión en la Caja 1 venció o no es válida. "
              "Vuelve a iniciar sesión con Cambiar usuario.")
# Sesión API (QA 0.2.2 punto 6): token firmado con un secreto que solo vive
# en la Caja 1, ligado a la caja que hizo login y válido 12 horas desde que
# se emitió (una jornada). El rol NO viaja en el token: se lee de la base en
# cada llamada, así degradar o desactivar a alguien rige al tiro.
SESION_DURACION_S = 12 * 60 * 60
# Login: 5 PIN fallidos en 10 minutos bloquean ese usuario desde esa caja/IP
# por el resto de la ventana (429), aunque después acierte el PIN.
LOGIN_MAX_FALLOS = 5
LOGIN_VENTANA_S = 10 * 60
# Rutas que una caja adicional necesita ANTES de iniciar sesión (siempre con
# la clave de caja y su cupo): config de arranque, nombres para el login y el
# login mismo. Todo lo demás es negocio y exige token de sesión.
_RUTAS_SIN_SESION = ("/api/config", "/api/users", "/api/login", "/api/sesion/renovar")
# 0.2.12: hasta cuando una sesion que vencio durante un corte se renueva sola. Mas alla, se ingresa de nuevo.
SESION_RENOVABLE_S = 7 * 24 * 60 * 60
# Fase AL: la foto viaja en base64 (4/3 del archivo) dentro del JSON.
MAX_BODY_FOTO = fotos.MAX_BYTES * 4 // 3 + 4096

_LOG_SEGURIDAD = None
_LOG_PATH = os.path.join(core_config.USER_DATA_DIR, "api_seguridad.log")


def _logger_seguridad():
    """Logger de intentos de autenticacion fallida con archivo rotativo.

    Se crea una sola vez. Si no se puede abrir el archivo (disco, permisos),
    devuelve None y la API sigue funcionando igual: el registro nunca puede
    botar una request.
    """
    global _LOG_SEGURIDAD
    if _LOG_SEGURIDAD is not None:
        return _LOG_SEGURIDAD
    logger = logging.getLogger("api_seguridad")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        handler = RotatingFileHandler(
            _LOG_PATH, maxBytes=512 * 1024, backupCount=2, encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        logger.addHandler(handler)
    except Exception:
        logger = None
    _LOG_SEGURIDAD = logger
    return logger


def _registrar_intento_fallido(req):
    """Anota IP, metodo y ruta de un intento de autenticacion fallido.

    Nunca registra el valor de la clave ni ningun header. Si el registro
    falla, se traga la error y la request sigue su curso.
    """
    try:
        logger = _logger_seguridad()
        if logger is not None:
            logger.info("%s %s %s", req.remote_addr, req.method, req.path)
    except Exception:
        pass


def _err(message, status):
    return jsonify({"error": message}), status


def _json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _user_id_header():
    """X-User-Id tal como vino, o None. YA NO identifica a nadie (QA 0.2.2):
    solo se mira para seguir respondiendo 403 si alguien manda el id del
    Developer, que es solo local en la Caja 1."""
    try:
        return int(request.headers.get("X-User-Id", ""))
    except ValueError:
        return None


def _b64url(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(texto):
    return base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4))


def _firmar_sesion(payload_b64):
    secreto = ensure_api_session_secret().encode("utf-8")
    return hmac.new(secreto, ("v1." + payload_b64).encode("ascii"), hashlib.sha256).digest()


def _emitir_token_sesion(user_id, caja_id, ahora=None):
    """Token de sesión para quien entró con su PIN en esa caja adicional.

    Formato v1.<payload>.<firma HMAC>: el payload (usuario, caja, emisión,
    vencimiento) se puede leer, pero sin el secreto de la Caja 1 nadie puede
    fabricar ni alterar uno. El cliente lo guarda solo en memoria.
    """
    iat = int(time.time() if ahora is None else ahora)
    payload = {"uid": int(user_id), "caja": str(caja_id), "iat": iat,
               "exp": iat + SESION_DURACION_S, "nonce": secrets.token_hex(8)}
    payload_b64 = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    return f"v1.{payload_b64}.{_b64url(_firmar_sesion(payload_b64))}"


def _usuario_de_token_sesion(token, caja_id, ahora=None, gracia_s=0):
    """Usuario activo dueño del token en ESTA caja, o None si no sirve.

    None cubre: sin token, firma mala, vencido, emitido para otra caja,
    usuario borrado/desactivado. El Developer devuelve su usuario para que
    quien llama responda 403 (nunca se le emite token en el login).
    gracia_s: cuanto despues de vencido se acepta (solo para renovarlo).
    """
    if not token or not isinstance(token, str):
        return None
    partes = token.strip().split(".")
    if len(partes) != 3 or partes[0] != "v1":
        return None
    # Sin secreto guardado no se emitió ningún token válido: no generar uno
    # al validar (una caja adicional jamás debe crear este secreto).
    if not str(core_config.load_config().get("api_session_secret") or "").strip():
        return None
    try:
        firma = _b64url_decode(partes[2])
        payload = json.loads(_b64url_decode(partes[1]).decode("utf-8"))
    except (ValueError, binascii.Error, UnicodeDecodeError):
        return None
    if not hmac.compare_digest(firma, _firmar_sesion(partes[1])):
        return None
    if not isinstance(payload, dict):
        return None
    uid, iat, exp = payload.get("uid"), payload.get("iat"), payload.get("exp")
    if (isinstance(uid, bool) or not isinstance(uid, int)
            or isinstance(iat, bool) or not isinstance(iat, int)
            or isinstance(exp, bool) or not isinstance(exp, int)):
        return None
    ahora = int(time.time() if ahora is None else ahora)
    if exp + gracia_s <= ahora or iat > ahora + 300 or payload.get("caja") != str(caja_id):
        return None
    user = user_service.get_user(uid)
    if not user or not user.get("activo"):
        return None
    return user


# ---------- Límite de intentos de login ----------
_login_fallos = {}  # (ip, caja_id, nombre) -> [instantes monotonic de fallos]
_login_lock = threading.Lock()


def _clave_login(nombre):
    return (request.remote_addr or "", request.headers.get("X-Caja-Id", ""),
            str(nombre or "").strip().casefold())


def _login_bloqueado_s(nombre):
    """Segundos que faltan de bloqueo para ese usuario/caja, o 0 si puede intentar."""
    ahora = time.monotonic()
    with _login_lock:
        fallos = [t for t in _login_fallos.get(_clave_login(nombre), [])
                  if ahora - t < LOGIN_VENTANA_S]
        if fallos:
            _login_fallos[_clave_login(nombre)] = fallos
        else:
            _login_fallos.pop(_clave_login(nombre), None)
        if len(fallos) < LOGIN_MAX_FALLOS:
            return 0
        return max(1, int(LOGIN_VENTANA_S - (ahora - fallos[0])) + 1)


def _registrar_fallo_login(nombre):
    ahora = time.monotonic()
    with _login_lock:
        # Limpieza ocasional: el dict no crece con nombres inventados viejos.
        if len(_login_fallos) > 512:
            for clave in [c for c, ts in _login_fallos.items()
                          if not ts or ahora - ts[-1] >= LOGIN_VENTANA_S]:
                _login_fallos.pop(clave, None)
        fallos = [t for t in _login_fallos.get(_clave_login(nombre), [])
                  if ahora - t < LOGIN_VENTANA_S]
        fallos.append(ahora)
        _login_fallos[_clave_login(nombre)] = fallos


def _limpiar_fallos_login(nombre):
    with _login_lock:
        _login_fallos.pop(_clave_login(nombre), None)


def _caja_id():
    """Fase AR: la caja cliente que llama, por su id ya admitido en _auth (Fase AQ).
    Los turnos y la plata se deciden por este id; X-Caja-Nombre ya no se lee."""
    return request.headers["X-Caja-Id"]


def _int(value, name, minimum=None):
    """Entero valido o ValueError con el nombre del campo (no acepta bool ni texto)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} debe ser un numero entero.")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} debe ser al menos {minimum}.")
    return value


def create_app():
    app = Flask(__name__)
    app.json.ensure_ascii = False  # tildes y ñ legibles en la respuesta
    app.config["MAX_CONTENT_LENGTH"] = MAX_BODY_FOTO  # ninguna request lee un cuerpo mayor

    @app.before_request
    def _auth():
        """Toda ruta exige autenticacion:
           - /api/inventory exige X-Inventory-Key (clave de inventario).
           - Las demas rutas /api/ (salvo /api/health) exigen X-Caja-Token (clave de caja),
             un cupo de la licencia y, en los endpoints de negocio, el token de
             sesion que emite /api/login al entrar con PIN (X-Session-Token).
             X-User-Id solo no basta para actuar como nadie (QA 0.2.2).
        """
        g.api_user = None
        # Quien llama no es quien esta en la pantalla de la Caja 1 (p. ej. Developer abierto ahi).
        session.sesion_remota(None)
        if request.path in ("/api/inventory", "/inventario") and not core_config.inventario_enabled():
            # Fase AN: misma respuesta con o sin clave; la clave guardada no se borra.
            return _err(MSG_INVENTARIO_TELEFONO_APAGADO, 403)
        if request.path == "/api/health" or request.path == "/inventario":
            return None

        if request.path == "/api/inventory":
            key = request.headers.get("X-Inventory-Key", "")
            cfg = core_config.load_config()
            stored_key = str(cfg.get("inventory_key") or "").strip()
            if not stored_key or not hmac.compare_digest(key.encode("utf-8"), stored_key.encode("utf-8")):
                _registrar_intento_fallido(request)
                return _err("Clave de inventario incorrecta o ausente.", 401)
            return None

        token = str(core_config.load_config().get("api_token") or "").strip()
        sent = request.headers.get("X-Caja-Token", "")
        if not token or not hmac.compare_digest(sent.encode("utf-8"), token.encode("utf-8")):
            _registrar_intento_fallido(request)
            return _err("Clave de la Caja 1 incorrecta o ausente.", 401)
        # Developer es solo local en Caja 1: su id no opera por API.
        uid = _user_id_header()
        if uid is not None:
            u = user_service.get_user(uid)
            if u and u.get("rol") == "developer":
                return _err("El usuario Developer solo puede configurar la boleta electrónica en la Caja 1.", 403)
        # Fase AQ: con la clave valida, la caja cliente necesita su id y un cupo de la licencia.
        # 401 como la clave mala: la caja cliente muestra el motivo y deja de vender sin reintentar sola.
        try:
            cajas_service.admitir(request.headers.get("X-Caja-Id", ""),
                                  unquote(request.headers.get("X-Caja-Equipo", "")))  # nombre, solo para mostrar
        except cajas_service.CajaRechazada as exc:
            return _err(exc.mensaje, 401)
        # Sesión de usuario: la identidad sale SOLO del token firmado.
        user = _usuario_de_token_sesion(request.headers.get("X-Session-Token", ""),
                                         request.headers.get("X-Caja-Id", ""))
        if user is not None and user.get("rol") == "developer":
            return _err("El usuario Developer solo puede configurar la boleta electrónica en la Caja 1.", 403)
        g.api_user = user
        session.sesion_remota(user)
        if request.path in _RUTAS_SIN_SESION:
            return None  # arranque/login: con clave de caja y cupo alcanza
        if user is None:
            _registrar_intento_fallido(request)
            return jsonify({"error": MSG_SESION, "codigo": "sesion"}), 401
        return None

    @app.teardown_request
    def _fin_sesion(_exc):
        session.fin_sesion_remota()

    @app.errorhandler(404)
    def _not_found(_e):
        return _err("Ruta no encontrada.", 404)

    @app.errorhandler(405)
    def _bad_method(_e):
        return _err("Metodo no permitido.", 405)

    @app.errorhandler(413)
    def _muy_grande(_e):
        return _err(f"{fotos.MSG_NO_SIRVE}: pesa más de {fotos.MAX_BYTES // (1024 * 1024)} MB.", 413)

    @app.errorhandler(licencia.SoloLecturaError)
    def _solo_lectura(exc):
        # La Caja 1 esta en solo lectura: toda escritura (de esta caja o de una
        # cliente) la rechazan los servicios de core/ y aqui se informa con 403.
        return _err(exc.mensaje, 403)

    @app.errorhandler(session.SinSesionError)
    @app.errorhandler(session.SinPermisoError)
    def _sin_permiso(exc):
        # Fase W: sin usuario valido o rol insuficiente (anular como cajero) -> 403.
        return _err(exc.mensaje, 403)

    @app.errorhandler(limite_pin.PinBloqueado)
    def _pin_bloqueado(exc):
        return jsonify({"error": exc.mensaje}), 429, {"Retry-After": str(exc.espera_s)}

    @app.errorhandler(Exception)
    def _unexpected(exc):
        # Un error inesperado nunca debe devolver el traceback a la red.
        app.logger.exception("Error en la API")
        return _err("Error interno del servidor.", 500)

    def _respaldar_al_responder():
        """0.2.16: respaldo externo por turno cerrado. Despues de una_vez(), que es quien confirma: antes, la copia
        podria salir sin el cierre."""
        @after_this_request
        def _pedir(respuesta):
            respaldo_auto.turno_cerrado()
            return respuesta

    # ---------- Operaciones que se aplican una sola vez (QA fase 2) ----------
    def una_vez(admin=False, acumula=False):
        """Ruta que mueve plata, stock o crea fichas. Con X-Operacion-Id, repetirla devuelve el
        resultado original sin aplicar nada. Sin la cabecera es una caja con version anterior.

        admin: el mismo rol que exige el servicio, para revisarlo tambien antes de contestar un
        duplicado. acumula: repetirla suma plata o stock otra vez (no hay un estado que la frene),
        asi que tambien se cuida cuando llega sin identificador."""
        def decorar(ruta):
            @functools.wraps(ruta)
            def envuelta(**kw):
                op_id = request.headers.get("X-Operacion-Id")
                if op_id is None and not acumula:
                    return ruta(**kw)
                user = (session.exigir_admin_de if admin else session.exigir_sesion_de)(_uid())
                if op_id is not None and not operaciones.ID_RE.fullmatch(op_id):
                    return _err("Identificador de operación inválido.", 400)

                def hacer():
                    resp = app.make_response(ruta(**kw))
                    return resp.status_code, resp.get_json()

                try:
                    status, cuerpo = operaciones.aplicar_una_vez(
                        op_id, operaciones.huella(request.method, request.path, _json_body()),
                        user["id"], _caja_id(), hacer)
                except (operaciones.OperacionEnConflicto, operaciones.PosibleRepeticion) as exc:
                    return jsonify({"error": str(exc), "codigo": exc.codigo}), 409
                return jsonify(cuerpo), status
            return envuelta
        return decorar

    # ---------- Estado ----------
    @app.get("/api/health")
    def health():
        cfg = core_config.load_config()
        return jsonify({
            "ok": True,
            "api_version": API_VERSION,
            "operaciones": True,  # QA fase 2: reconoce X-Operacion-Id
            "business_name": cfg.get("business_name") or "Mi POS",
            "uptime_s": int(time.time() - _STARTED),
        })

    @app.get("/api/config")
    def config():
        """Datos del negocio para el comprobante (cada caja imprime con los de la Caja 1)."""
        return jsonify(_config_caja())

    def _config_caja():
        cfg = core_config.load_config()
        return {
            "operaciones": True,
            "version": version.VERSION,  # 0.2.18: la caja adicional avisa si tiene otra
            "business_name": str(cfg.get("business_name") or "Mi POS"),
            "logo_b64": core_config.logo_b64(cfg),  # viaja a caja adicional y a la copia sin conexion
            "rut": str(cfg.get("rut") or ""),
            "comprobante_rut": bool(cfg.get("comprobante_rut", True)),
            "address": str(cfg.get("address") or ""),
            "phone": str(cfg.get("phone") or ""),
            "ticket_prefix": cfg.get("ticket_prefix") if cfg.get("ticket_prefix") in ("Ticket", "Mesa") else "Ticket",
            "tables_enabled": bool(cfg.get("tables_enabled")),
            "fiados_enabled": core_config.fiados_enabled(cfg),
            # Fase AN: la caja cliente esconde compras, stock y avisos igual que la Caja 1.
            "inventario_enabled": core_config.inventario_enabled(cfg),
            "propina_enabled": core_config.propina_enabled(cfg),
            "contar_efectivo_cierre_enabled": core_config.contar_efectivo_cierre(cfg),
            "cajero_pin_enabled": core_config.cajero_pin(cfg),
            "envases_enabled": core_config.envases_enabled(cfg),  # sin conexion no se cobra el deposito
            "tables": core_config.get_tables(cfg),
            # Fase AK: la caja cliente abre en la misma pagina y ve el mismo diagrama (no lo edita).
            "pagina_inicial": "mesas" if cfg.get("pagina_inicial") == "mesas" else "productos",
            "mesas_layout": core_config.get_mesas_layout(cfg),
            # La Caja 1 manda: la caja cliente muestra este aviso (Fase U).
            "licencia_modo": licencia.get_modo(),
            "licencia_aviso": licencia.get_aviso(),
        }

    @app.get("/api/copia")
    def copia():
        """0.2.12: lo que una caja adicional guarda para seguir vendiendo si esta Caja 1 se cae."""
        _exigir_usuario()
        return jsonify(copia_caja1.foto(_config_caja(), request.args.get("huella", "")))

    # ---------- Productos ----------
    def _filtros_productos():
        cat = request.args.get("category_id")
        return {
            "q": request.args.get("q", ""),
            "incluir_inactivos": request.args.get("incluir_inactivos") == "1",
            "category_id": cat if cat in (None, "") else int(cat),
            "solo_stock_bajo": request.args.get("solo_stock_bajo") == "1",
            "excluir_comun": request.args.get("excluir_comun") == "1",
        }

    @app.get("/api/products")
    def products():
        limit = request.args.get("limit", type=int)
        offset = request.args.get("offset", 0, type=int)
        return jsonify(ps.list_products(limit=limit, offset=offset,
                                        **_filtros_productos()))

    @app.get("/api/categories")
    def categories():
        from core import category_service as cats
        return jsonify(cats.list_categories())

    @app.get("/api/products/frecuentes")
    def products_frecuentes():
        return jsonify(ps.productos_frecuentes(
            limit=request.args.get("limit", 12, type=int)))

    @app.get("/api/products/count")
    def products_count():
        return jsonify({"n": ps.count_products(**_filtros_productos())})

    @app.get("/api/products/low-stock")
    def products_low_stock():
        if request.args.get("resumen") == "1":
            return jsonify(ps.resumen_stock_bajo())
        return jsonify(ps.list_low_stock_products(
            limit=request.args.get("limit", type=int)))

    @app.get("/api/products/export")
    def products_export():
        """CSV «Guardar lista…» armado en la Caja 1 (QA 0.2.2 punto 10).

        La caja adicional solo escribe el archivo que elige la persona: no
        lee ni crea ninguna base local.
        """
        return jsonify({"csv": pbs.products_csv_text()})

    @app.post("/api/products/import/preview")
    def products_import_preview():
        """Vista previa de importación: solo admin con sesión, no aplica nada."""
        uid = session.exigir_admin_de(_uid())["id"]
        rows = _json_body().get("rows")
        if not isinstance(rows, list):
            return _err("Faltan las filas del archivo.", 400)
        return jsonify(pbs.analizar_importacion(rows, user_id=uid))

    @app.post("/api/products/import/apply")
    def products_import_apply():
        """Aplica la importación: solo admin con sesión, con respaldo previo."""
        uid = session.exigir_admin_de(_uid())["id"]
        rows = _json_body().get("rows")
        if not isinstance(rows, list):
            return _err("Faltan las filas del archivo.", 400)
        return jsonify(pbs.aplicar_importacion(rows, user_id=uid))

    @app.get("/api/inventory")
    def inventory():
        cfg = core_config.load_config()
        return jsonify({
            **ps.inventory_snapshot(),
            "business_name": str(cfg.get("business_name") or "Mi POS"),
            "generated_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        })

    @app.get("/inventario")
    def inventario_page():
        from flet_app.inventario_page import INVENTARIO_HTML
        return INVENTARIO_HTML, 200, {"Content-Type": "text/html; charset=utf-8"}

    @app.get("/api/products/search")
    def products_search():
        productos, total = ps.buscar_productos(
            request.args.get("q", ""),
            limit=request.args.get("limit", 12, type=int),
            excluir_comun=request.args.get("excluir_comun", "1") == "1")
        return jsonify({"productos": productos, "total": total})

    @app.get("/api/products/exact")
    def product_exact():
        product = ps.find_product_by_exact_code_or_name(request.args.get("q", ""))
        return jsonify(product)  # null si no hay coincidencia exacta

    @app.get("/api/products/<int:product_id>")
    def product_get(product_id):
        product = ps.get_product(product_id)
        if product is None:
            return _err("Producto no existe.", 404)
        return jsonify(product)

    @app.put("/api/products/<int:product_id>/envase")
    def product_set_envase(product_id):
        """Fase AS: asigna (o quita) el tipo de envase y la cantidad por unidad. Solo admin."""
        uid = _exigir_usuario()
        body = _json_body()
        tipo_id = body.get("tipo_id")
        try:
            tipo_id = int(tipo_id) if tipo_id is not None else None
        except (TypeError, ValueError):
            return _err("tipo_id debe ser un número o null.", 400)
        try:
            cantidad = _int(body.get("cantidad", 1), "cantidad", 1)
        except ValueError as exc:
            return _err(str(exc), 400)
        try:
            envases.asignar_envase_a_producto(product_id, tipo_id, cantidad, user_id=uid)
        except ValueError as exc:
            return _err(str(exc), 409)
        return jsonify({"ok": True})

    # ---------- Packs (Fase AT) ----------
    @app.get("/api/products/<int:product_id>/receta")
    def product_receta(product_id):
        """Devuelve la receta de un pack (solo lectura)."""
        _exigir_usuario()
        try:
            receta = ps.receta_de_pack(product_id)
        except ValueError as exc:
            return _err(str(exc), 404)
        return jsonify(receta)

    @app.put("/api/products/<int:product_id>/receta")
    def product_receta_set(product_id):
        """Crea o reemplaza la receta de un pack (solo admin)."""
        _exigir_usuario()
        body = _json_body()
        componentes = body.get("componentes")
        if not isinstance(componentes, list) or not componentes:
            return _err("componentes debe ser una lista no vacía.", 400)
        for c in componentes:
            if not isinstance(c, dict) or "componente_id" not in c or "qty" not in c:
                return _err("Cada componente debe tener componente_id y qty.", 400)
        try:
            ps.crear_receta_pack(product_id, componentes, user_id=_exigir_usuario())
        except ValueError as exc:
            return _err(str(exc), 409)
        return jsonify({"ok": True})

    @app.delete("/api/products/<int:product_id>/receta")
    def product_receta_del(product_id):
        """Elimina la receta de un pack (no el producto). Solo admin."""
        _exigir_usuario()
        try:
            ps.quitar_receta_pack(product_id, user_id=_exigir_usuario())
        except ValueError as exc:
            return _err(str(exc), 409)
        return jsonify({"ok": True})

    @app.post("/api/products/<int:product_id>/pack")
    def product_marcar_pack(product_id):
        """Fase AT: marca (o desmarca con es_pack=false) un producto como pack. Solo admin."""
        _exigir_usuario()
        es = _json_body().get("es_pack", True)
        if not isinstance(es, bool):
            return _err("es_pack debe ser true o false.", 400)
        try:
            ps.marcar_pack(product_id, es, user_id=_exigir_usuario())
        except ValueError as exc:
            return _err(str(exc), 404)
        return jsonify({"ok": True})

    @app.get("/api/products/<int:product_id>/disponibilidad")
    def product_disponibilidad(product_id):
        """Devuelve disponibilidad de un pack (max packs armables + componentes limitantes)."""
        _exigir_usuario()
        try:
            disp, faltantes = ps.disponibilidad_pack(product_id)
        except ValueError as exc:
            return _err(str(exc), 404)
        return jsonify({"disponibilidad": disp, "faltantes": faltantes})

    # ---------- Etiquetas (Fase AU) ----------
    @app.post("/api/etiquetas/datos")
    def etiquetas_datos():
        """Datos frescos para imprimir etiquetas desde una caja cliente. Solo admin."""
        uid = _exigir_usuario()
        try:
            return jsonify(etiquetas.datos_etiquetas(_json_body().get("ids"), user_id=uid))
        except ValueError as exc:
            return _err(str(exc), 409)

    @app.post("/api/etiquetas/codigos-internos")
    def etiquetas_codigos_internos():
        """Asigna códigos internos MP000123 en la Caja 1. Solo admin, nunca en solo lectura."""
        uid = _exigir_usuario()
        try:
            codigos = etiquetas.asignar_codigos_internos(_json_body().get("ids"), user_id=uid)
        except ValueError as exc:
            return _err(str(exc), 409)
        return jsonify({"codigos": {str(k): v for k, v in codigos.items()}})

    # ---------- Tickets ----------
    def _marca():
        """0.2.17: quien borra es esta caja. Su identificador evita anotar dos veces si se pierde la respuesta."""
        cid, borrado = _caja_id(), request.args.get("borrado")
        return {"id": borrado if borrados_service.id_valido(borrado) else None, "caja": cajas_service.nombre_de(cid),
                "caja_id": cid}

    @app.post("/api/borrados/sin-conexion")
    def borrados_sin_conexion():
        """0.2.17: lo que una caja adicional borro de sus tickets sin esta Caja 1. Repetirlo no agrega nada."""
        _exigir_usuario()
        cid = _caja_id()
        try:
            borrados_service.registrar_sin_conexion(_json_body().get("borrados"), cajas_service.nombre_de(cid), cid)
        except ValueError as exc:
            return _err(str(exc), 400)
        return jsonify({"ok": True})

    @app.get("/api/tickets")
    def tickets_list():
        return jsonify(ts.list_open_tickets())

    @app.post("/api/tickets")
    def tickets_create():
        body = _json_body()
        name, table_name = body.get("name"), body.get("table_name")
        if name is not None and not isinstance(name, str):
            return _err("name debe ser texto.", 400)
        if table_name is not None and (not isinstance(table_name, str) or not table_name.strip()):
            return _err("table_name debe ser texto.", 400)
        if table_name is not None:
            # Misma mesa: se devuelve su ticket abierto en vez de crear otro.
            tid = ts.ticket_for_table(table_name.strip())
        else:
            tid = ts.create_ticket(name)
        return jsonify(ts.get_ticket(tid)), 201

    @app.get("/api/tables")
    def tables_list():
        return jsonify(ts.tables_state())

    @app.get("/api/tickets/<int:ticket_id>")
    def ticket_get(ticket_id):
        ticket = ts.get_ticket(ticket_id)
        if ticket is None:
            return _err("Ticket no existe.", 404)
        return jsonify(ticket)

    @app.delete("/api/tickets/<int:ticket_id>")
    def ticket_delete(ticket_id):
        if ts.get_ticket(ticket_id) is None:
            return _err("Ticket no existe.", 404)
        ts.delete_ticket(ticket_id, _marca())
        return jsonify({"ok": True})

    @app.put("/api/tickets/<int:ticket_id>/pay_method")
    def ticket_pay_method(ticket_id):
        method = _json_body().get("pay_method")
        if method not in PAY_METHODS:
            return _err("Medio de pago no valido.", 400)
        if ts.get_ticket(ticket_id) is None:
            return _err("Ticket no existe.", 404)
        ts.set_pay_method(ticket_id, method)
        return jsonify(ts.get_ticket(ticket_id))

    @app.put("/api/tickets/<int:ticket_id>/nombre")
    def ticket_nombre(ticket_id):
        nombre = _json_body().get("nombre")
        if not isinstance(nombre, str):
            return _err("nombre debe ser texto.", 400)
        try:
            ts.rename_ticket(ticket_id, nombre)
        except ValueError as exc:
            return _err(str(exc), 409)
        return jsonify(ts.get_ticket(ticket_id))

    @app.put("/api/tickets/<int:ticket_id>/cliente")
    def ticket_cliente(ticket_id):
        _exigir_usuario()
        cliente_id = _json_body().get("cliente_id")
        try:
            if cliente_id is not None:
                cliente_id = _int(cliente_id, "cliente_id", 1)
            ts.set_ticket_cliente(ticket_id, cliente_id)
        except ValueError as exc:
            msg = str(exc)
            return _err(msg, 404 if "no existe" in msg else 409)
        return jsonify(ts.get_ticket(ticket_id))

    # ---------- Lineas del ticket ----------
    @app.get("/api/tickets/<int:ticket_id>/items")
    def items_list(ticket_id):
        if ts.get_ticket(ticket_id) is None:
            return _err("Ticket no existe.", 404)
        return jsonify(ts.list_items(ticket_id))

    @app.delete("/api/tickets/<int:ticket_id>/items")
    def items_clear(ticket_id):
        ts.clear_ticket(ticket_id, _marca())
        return jsonify({"items": ts.list_items(ticket_id)})

    @app.post("/api/tickets/<int:ticket_id>/items")
    def items_add(ticket_id):
        body = _json_body()
        try:
            product_id = _int(body.get("product_id"), "product_id", 1)
            qty = _int(body.get("qty", 1), "qty", 1)
        except ValueError as exc:
            return _err(str(exc), 400)
        if ts.get_ticket(ticket_id) is None:
            return _err("Ticket no existe.", 404)
        product = ps.get_product(product_id)
        if product is None or not product["is_active"]:
            return _err("Producto no existe o esta desactivado.", 404)
        # Fase AE: en un producto por peso qty son GRAMOS y es obligatorio; el
        # valor por defecto (1) agregaria 1 g sin que nadie lo pidiera.
        if product.get("sale_mode") == "peso" and "qty" not in body:
            return _err("qty (gramos) es obligatorio para un producto por peso.", 400)
        # El precio lo fija el servidor: una caja no puede vender a otro precio.
        try:
            monto_fijo = body.get("monto_fijo")
            if monto_fijo is not None:
                monto_fijo = _int(monto_fijo, "monto_fijo", 1)
                if product.get("sale_mode") != "peso":
                    return _err("monto_fijo solo aplica a productos por peso.", 400)
            item_id = ts.add_item(ticket_id, product_id, qty, product["sale_price"],
                                  monto_fijo=monto_fijo)
        except ValueError as exc:  # el ticket se cobró o borró tras la revisión de arriba
            return _err(str(exc), 409)
        # item_id: la linea creada o cuya cantidad se actualizo. Sin esto la
        # caja adicional adivinaba "la ultima" y Deshacer apuntaba a otra.
        return jsonify({"items": ts.list_items(ticket_id), "item_id": item_id,
                        "product": ps.get_product(product_id),
                        "ticket": ts.get_ticket(ticket_id)}), 201

    @app.post("/api/tickets/<int:ticket_id>/common-item")
    def common_item_add(ticket_id):
        body = _json_body()
        name = body.get("name")
        if name is not None and not isinstance(name, str):
            return _err("name debe ser texto.", 400)
        try:
            qty = _int(body.get("qty"), "qty", 1)
            unit_price = _int(body.get("unit_price"), "unit_price", 1)
            gain = _int(body.get("gain_per_unit", 0), "gain_per_unit")
        except ValueError as exc:
            return _err(str(exc), 400)
        if ts.get_ticket(ticket_id) is None:
            return _err("Ticket no existe.", 404)
        try:
            item_id = ts.add_common_item(ticket_id, name, qty, unit_price, gain)
        except ValueError as exc:
            # "Ticket no existe." aqui es una carrera (se cobro o borro tras el chequeo): 409.
            return _err(str(exc), 409 if str(exc) == "Ticket no existe." else 400)
        item = next(i for i in ts.list_items(ticket_id) if i["id"] == item_id)
        return jsonify(item), 201

    @app.get("/api/items/<int:item_id>")
    def item_get(item_id):
        item = ts.get_item(item_id)
        if item is None:
            return _err("Linea no existe.", 404)
        return jsonify(item)

    @app.put("/api/items/<int:item_id>")
    def item_qty(item_id):
        try:
            qty = _int(_json_body().get("qty"), "qty")  # <= 0 elimina la linea (core)
        except ValueError as exc:
            return _err(str(exc), 400)
        item = ts.get_item(item_id)
        if item is None:
            return _err("Linea no existe.", 404)
        monto_fijo = _json_body().get("monto_fijo")
        ts.update_item_qty(item_id, qty,
                           monto_fijo=int(monto_fijo) if monto_fijo is not None else None, marca=_marca())
        return jsonify({"items": ts.list_items(item["ticket_id"]), "ticket": ts.get_ticket(item["ticket_id"])})

    @app.post("/api/items/<int:item_id>/adjust")
    def item_adjust(item_id):
        body = _json_body()
        try:
            delta = _int(body.get("delta"), "delta")
        except ValueError as exc:
            return _err(str(exc), 400)
        if delta == 0:
            return _err("delta debe ser distinto de 0.", 400)
        item = ts.get_item(item_id)
        if item is None:
            return _err("Linea no existe.", 404)
        new_qty = ts.adjust_item_qty(item_id, delta, _marca())
        return jsonify({"new_qty": new_qty, "items": ts.list_items(item["ticket_id"]), "ticket": ts.get_ticket(item["ticket_id"])})

    @app.delete("/api/items/<int:item_id>")
    def item_delete(item_id):
        item = ts.get_item(item_id)
        if item is None:
            return _err("Linea no existe.", 404)
        ts.remove_item(item_id, _marca())
        return jsonify({"items": ts.list_items(item["ticket_id"]), "ticket": ts.get_ticket(item["ticket_id"])})

    # ---------- Cobro ----------
    @app.get("/api/tickets/<int:ticket_id>/stock_warnings")
    def stock_warnings(ticket_id):
        if ts.get_ticket(ticket_id) is None:
            return _err("Ticket no existe.", 404)
        return jsonify(ss.stock_warnings_for_ticket(ticket_id))

    @app.get("/api/users")
    def users_list():
        """Usuarios activos para elegir en el login.

        Sin sesion de admin solo van los NOMBRES y si piden PIN (el cajero
        entra sin PIN, el admin con PIN): ids y roles ya no se entregan a
        una caja que aun no inicia sesion (QA 0.2.2). Con sesion de admin
        va la lista completa, como antes.
        """
        users = user_service.list_users(solo_activos=True)
        if getattr(g, "api_user", None) and g.api_user.get("rol") == "admin":
            return jsonify(users)
        return jsonify([{"nombre": u["nombre"], "requiere_pin": u["requiere_pin"], **({"crear_pin": True} if u["crear_pin"] else {})}
                        for u in users])

    @app.post("/api/login")
    def login():
        """Valida el ingreso contra los usuarios de la Caja 1 (Fase W).

        El cajero entra solo con su nombre, o con su PIN si el local lo
        encendio (crear_pin: es la primera vez y lo esta creando, aprobado con
        pin_admin, 0.2.18); el admin exige su PIN. Al
        entrar bien emite el token de sesion firmado que la caja adicional
        manda despues en cada endpoint de negocio. Los intentos fallidos
        se cuentan: 5 en 10 minutos bloquean ese usuario (429).
        """
        body = _json_body()
        nombre = body.get("nombre")
        espera = _login_bloqueado_s(nombre)
        if espera:
            _registrar_intento_fallido(request)
            minutos = max(1, (espera + 59) // 60)
            resp, status = _err(
                f"Demasiados intentos fallidos. Espera {minutos} "
                f"{'minuto' if minutos == 1 else 'minutos'} y vuelve a intentar.", 429)
            resp.headers["Retry-After"] = str(espera)
            return resp, status
        if body.get("crear_pin") is True:
            try:
                user = user_service.crear_pin_cajero(nombre, body.get("pin"), body.get("pin_admin"))
            except ValueError as exc:
                _registrar_intento_fallido(request)
                return _err(str(exc), 400)
        else:
            user = user_service.authenticate(nombre, body.get("pin"))
        if user is not None and user.get("rol") == "developer":
            user = None  # Developer no entra en caja adicional
        if user is None:
            _registrar_fallo_login(nombre)
            _registrar_intento_fallido(request)
            return _err("Usuario o PIN incorrecto, o usuario desactivado.", 403)
        _limpiar_fallos_login(nombre)
        return jsonify({**user, "session_token": _emitir_token_sesion(user["id"], _caja_id())})

    @app.post("/api/sesion/renovar")
    def renovar_sesion():
        """0.2.12: la sesion vencio mientras esta caja no podia hablar con la Caja 1. Con la llave autentica de esa
        misma caja (firmada aqui, no hace mucho) se entrega otra. La persona tiene que seguir activa y el rol se
        lee de la base. Una caja con conexion vence a las 12 horas como siempre: no pide esto."""
        user = _usuario_de_token_sesion(request.headers.get("X-Session-Token", ""), _caja_id(),
                                        gracia_s=SESION_RENOVABLE_S)
        if user is None or user.get("rol") == "developer":
            _registrar_intento_fallido(request)
            return jsonify({"error": MSG_SESION, "codigo": "sesion"}), 401
        return jsonify({**{k: user[k] for k in ("id", "nombre", "rol", "activo")},
                        "session_token": _emitir_token_sesion(user["id"], _caja_id())})

    # Con identificador (subcuentas y dividir por monto) un reintento recupera la venta. El cobro
    # completo no lo manda: su proteccion es que el ticket ya no existe.
    @app.post("/api/tickets/<int:ticket_id>/charge")
    @una_vez()
    def charge(ticket_id):
        body = _json_body()
        method = body.get("pay_method")
        if method not in PAY_METHODS:
            return _err("Medio de pago no valido.", 400)
        # Quien cobra sale del token de sesion validado en _auth.
        user_id = _exigir_usuario()
        if ts.get_ticket(ticket_id) is None:
            return _err("Ticket no existe (puede haberlo cobrado otra caja).", 404)
        expected_total = body.get("expected_total")
        cliente_id = body.get("cliente_fiado_id")
        monto_efectivo = body.get("monto_efectivo")
        propina = body.get("propina")
        # Fase AH: el PIN de admin solo viaja en este cobro; no se registra ni se devuelve.
        desc_tipo, desc_valor = body.get("descuento_tipo"), body.get("descuento_valor")
        desc_motivo, pin_admin = body.get("descuento_motivo"), body.get("pin_admin")
        try:
            if desc_tipo is not None:
                if desc_tipo not in ss.TIPOS_DESCUENTO:
                    raise ValueError("descuento_tipo debe ser porcentaje o monto.")
                desc_valor = _int(desc_valor, "descuento_valor", 1)
                if desc_motivo is not None and not isinstance(desc_motivo, str):
                    raise ValueError("descuento_motivo debe ser texto.")
                if pin_admin is not None and not isinstance(pin_admin, str):
                    raise ValueError("pin_admin debe ser texto.")
            if expected_total is not None:
                expected_total = _int(expected_total, "expected_total", 0)
            if cliente_id is not None:
                cliente_id = _int(cliente_id, "cliente_fiado_id", 1)
            if monto_efectivo is not None:
                monto_efectivo = _int(monto_efectivo, "monto_efectivo")
            if propina is not None:
                propina = _int(propina, "propina", 0)
            # Fase AM: subcuenta por consumo; el servicio valida forma y cantidades.
            seleccion = body.get("seleccion")
            if seleccion is not None and not isinstance(seleccion, list):
                raise ValueError("seleccion debe ser una lista de lineas.")
        except ValueError as exc:
            return _err(str(exc), 400)
        
        # Fase AR: turno abierto del usuario en la caja que llama (su id admitido, no un nombre)
        try:
            turno = turno_service.get_open_turn(user_id, caja_id=_caja_id())
            if not turno:
                return _err("No se puede cobrar sin un turno abierto.", 403)
            turno_id = turno["id"]
            
            sale_id, warnings = ss.cobrar_ticket(
                ticket_id, pay_method=method, expected_total=expected_total, user_id=user_id, turno_id=turno_id,
                cliente_fiado_id=cliente_id, monto_efectivo=monto_efectivo,
                descuento_tipo=desc_tipo, descuento_valor=desc_valor, descuento_motivo=desc_motivo,
                pin_admin=pin_admin, seleccion=seleccion, propina=propina)
        except (ValueError,) as exc:  # ticket vacio, total no calza, metodo invalido
            return _err(str(exc), 409)
        ss.anotar_operacion(sale_id, request.headers.get("X-Operacion-Id"))
        operaciones.tras_confirmar(dte.tras_cobro, sale_id)  # emite la Caja 1, nunca la caja cliente
        return jsonify({"sale_id": sale_id, "warnings": warnings}), 201

    @app.post("/api/ventas/sin-conexion")
    def venta_sin_conexion():
        """0.2.12: venta que una caja adicional ya cobro sin esta Caja 1. El identificador va en la venta:
        repetirla devuelve la original. No revisa licencia, stock ni turno abierto: la plata ya se recibio."""
        _exigir_usuario()
        try:
            res = ventas_sin_caja1.registrar(_json_body().get("venta"))
        except ventas_sin_caja1.VentaAjena as exc:
            return _err(str(exc), 409)
        except ValueError as exc:
            return _err(str(exc), 400)
        if not res["ya_estaba"]:
            dte.tras_cobro(res["sale_id"])
        return jsonify(res), 200 if res["ya_estaba"] else 201

    @app.post("/api/turno/sin-conexion")
    def turno_sin_conexion():
        """0.2.12: turno que una caja adicional abrio o cerro sin esta Caja 1. Repetirlo no hace nada. Como la
        venta, no revisa licencia: ya paso."""
        _exigir_usuario()
        try:
            res = ventas_sin_caja1.registrar_turno(_json_body().get("evento"))
        except ventas_sin_caja1.VentaAjena as exc:
            return _err(str(exc), 409)
        except ValueError as exc:
            return _err(str(exc), 400)
        if not res["ya_estaba"] and _json_body()["evento"]["tipo"] == "cerrar":
            _respaldar_al_responder()
        return jsonify(res), 200 if res["ya_estaba"] else 201

    @app.post("/api/tickets/<int:ticket_id>/charge_por_monto")
    @una_vez()
    def charge_por_monto(ticket_id):
        """Fase AM: una venta pagada por varios; misma validacion que en la Caja 1 (servicio)."""
        body = _json_body()
        user_id = _exigir_usuario()
        if ts.get_ticket(ticket_id) is None:
            return _err("Ticket no existe (puede haberlo cobrado otra caja).", 404)
        pagos = body.get("pagos")
        expected_total = body.get("expected_total")
        desc_tipo, desc_valor = body.get("descuento_tipo"), body.get("descuento_valor")
        desc_motivo, pin_admin = body.get("descuento_motivo"), body.get("pin_admin")
        propina = body.get("propina")
        try:
            if propina is not None:
                propina = _int(propina, "propina", 0)
            if not isinstance(pagos, list):
                raise ValueError("pagos debe ser una lista de {medio, monto}.")
            if desc_tipo is not None:
                if desc_tipo not in ss.TIPOS_DESCUENTO:
                    raise ValueError("descuento_tipo debe ser porcentaje o monto.")
                desc_valor = _int(desc_valor, "descuento_valor", 1)
                if desc_motivo is not None and not isinstance(desc_motivo, str):
                    raise ValueError("descuento_motivo debe ser texto.")
                if pin_admin is not None and not isinstance(pin_admin, str):
                    raise ValueError("pin_admin debe ser texto.")
            if expected_total is not None:
                expected_total = _int(expected_total, "expected_total", 0)
        except ValueError as exc:
            return _err(str(exc), 400)
        turno = turno_service.get_open_turn(user_id, caja_id=_caja_id())
        if not turno:
            return _err("No se puede cobrar sin un turno abierto.", 403)
        try:
            sale_id, warnings = ss.cobrar_por_monto(
                ticket_id, pagos, expected_total=expected_total, user_id=user_id, turno_id=turno["id"],
                descuento_tipo=desc_tipo, descuento_valor=desc_valor, descuento_motivo=desc_motivo,
                pin_admin=pin_admin, propina=propina)
        except ValueError as exc:  # faltan o sobran pesos, ticket cambio, sin items
            return _err(str(exc), 409)
        ss.anotar_operacion(sale_id, request.headers.get("X-Operacion-Id"))
        operaciones.tras_confirmar(dte.tras_cobro, sale_id)
        return jsonify({"sale_id": sale_id, "warnings": warnings}), 201

    @app.post("/api/sales/<int:sale_id>/annul")
    @una_vez(admin=True)
    def annul_sale(sale_id):
        # Anular es solo de admin: lo valida el servicio con la sesion autenticada.
        uid = _uid()
        try:
            sale = ss.annul_sale(sale_id, user_id=uid, caja_id=_caja_id())
        except ValueError as exc:
            msg = str(exc)
            if "no existe" in msg:
                return _err(msg, 404)
            return _err(msg, 409)
        operaciones.tras_confirmar(dte.tras_anulacion, sale_id)
        return jsonify(sale), 200

    # ---------- Devoluciones (Fase AF) ----------
    @app.get("/api/sales/<int:sale_id>/devolucion")
    def sale_devolucion(sale_id):
        _exigir_usuario()
        try:
            return jsonify(ss.detalle_devolucion(sale_id))
        except ValueError as exc:
            return _err(str(exc), 404)

    @app.post("/api/sales/<int:sale_id>/devoluciones")
    @una_vez(admin=True, acumula=True)
    def sale_devolver(sale_id):
        uid = _uid()
        body = _json_body()
        motivo = body.get("motivo")
        if not isinstance(body.get("lineas"), list) or (motivo is not None and not isinstance(motivo, str)):
            return _err("lineas debe ser una lista y motivo texto.", 400)
        try:
            dev = ss.devolver_venta(sale_id, body["lineas"], body.get("medio"), motivo,
                                    user_id=uid, caja_id=_caja_id())
        except ValueError as exc:
            msg = str(exc)
            return _err(msg, 404 if "no existe" in msg else 409)
        operaciones.tras_confirmar(dte.tras_devolucion, sale_id)  # la nota parcial la emite la Caja 1
        return jsonify(dev), 201

    # ---------- Compras y kardex (Fase AD): solo admin, lo valida el servicio ----------
    def _uid():
        # Identidad autenticada por token de sesion (validada en _auth).
        return g.api_user["id"] if getattr(g, "api_user", None) else 0

    def _err_valor(exc):
        msg = str(exc)
        return _err(msg, 404 if "no existe" in msg else 409)

    _CAMPOS_PROV = ("nombre", "rut", "telefono", "contacto", "correo", "sitio_web", "direccion", "notas")

    def _body_proveedor():
        body = _json_body()
        if any(body.get(k) is not None and not isinstance(body.get(k), str) for k in _CAMPOS_PROV):
            return None
        return body

    @app.get("/api/proveedores")
    def proveedores_list():
        return jsonify(compras.list_proveedores(
            request.args.get("q", ""),
            incluir_inactivos=request.args.get("incluir_inactivos") in ("1", "true"),
            user_id=_uid()))

    @app.post("/api/proveedores")
    @una_vez(admin=True)
    def proveedores_create():
        body = _body_proveedor()
        if body is None:
            return _err("Los datos del proveedor deben ser texto.", 400)
        try:
            pid = compras.create_proveedor(*[body.get(k) for k in _CAMPOS_PROV], user_id=_uid())
        except ValueError as exc:
            return _err_valor(exc)
        return jsonify({"id": pid}), 201

    @app.get("/api/proveedores/<int:proveedor_id>")
    def proveedores_detalle(proveedor_id):
        try:
            return jsonify(compras.get_proveedor(proveedor_id, user_id=_uid()))
        except ValueError as exc:
            return _err_valor(exc)

    @app.put("/api/proveedores/<int:proveedor_id>")
    def proveedores_update(proveedor_id):
        body = _body_proveedor()
        if body is None or not isinstance(body.get("activo", True), bool):
            return _err("Los datos del proveedor deben ser texto y activo verdadero/falso.", 400)
        try:
            return jsonify(compras.update_proveedor(
                proveedor_id, *[body.get(k) for k in _CAMPOS_PROV],
                activo=body.get("activo", True), user_id=_uid()))
        except ValueError as exc:
            return _err_valor(exc)

    @app.get("/api/compras")
    def compras_list():
        return jsonify(compras.list_compras(user_id=_uid()))

    @app.post("/api/compras")
    @una_vez(admin=True, acumula=True)
    def compras_create():
        body = _json_body()
        prov, doc = body.get("proveedor_id"), body.get("documento")
        if not isinstance(body.get("lineas"), list) or (doc is not None and not isinstance(doc, str)):
            return _err("lineas debe ser una lista y documento texto.", 400)
        try:
            if prov is not None:
                prov = _int(prov, "proveedor_id", 1)
            return jsonify(compras.registrar_compra(body["lineas"], prov, doc, user_id=_uid())), 201
        except ValueError as exc:
            return _err_valor(exc)

    @app.get("/api/compras/<int:compra_id>")
    def compras_detalle(compra_id):
        try:
            return jsonify(compras.detalle_compra(compra_id, user_id=_uid()))
        except ValueError as exc:
            return _err_valor(exc)

    @app.post("/api/compras/<int:compra_id>/anular")
    @una_vez(admin=True)
    def compras_anular(compra_id):
        try:
            return jsonify(compras.anular_compra(compra_id, user_id=_uid()))
        except ValueError as exc:
            return _err_valor(exc)

    @app.get("/api/products/<int:product_id>/kardex")
    def product_kardex(product_id):
        try:
            return jsonify(compras.kardex(product_id, user_id=_uid()))
        except ValueError as exc:
            return _err_valor(exc)

    @app.post("/api/products/<int:product_id>/ajuste")
    @una_vez(admin=True, acumula=True)
    def product_ajuste(product_id):
        body = _json_body()
        try:
            return jsonify(compras.ajustar_stock(product_id, body.get("delta"), body.get("motivo"), user_id=_uid()))
        except ValueError as exc:
            return _err_valor(exc)

    @app.post("/api/products/<int:product_id>/merma")
    @una_vez(admin=True, acumula=True)
    def product_merma(product_id):
        body = _json_body()
        try:
            return jsonify(compras.registrar_merma(product_id, body.get("qty"), body.get("motivo"), user_id=_uid()))
        except ValueError as exc:
            return _err_valor(exc)

    # ---------- Fotos (Fase AL): solo admin sube o quita; se piden por hash ----------
    @app.post("/api/products/<int:product_id>/foto")
    def product_foto_set(product_id):
        if (request.content_length or 0) > MAX_BODY_FOTO:
            return _err(f"{fotos.MSG_NO_SIRVE}: pesa más de {fotos.MAX_BYTES // (1024 * 1024)} MB.", 413)
        data = _json_body().get("data")
        try:
            raw = base64.b64decode(data, validate=True) if isinstance(data, str) else None
        except (binascii.Error, ValueError):
            raw = None
        if not raw:
            return _err("data debe ser la imagen en base64.", 400)
        try:
            return jsonify({"foto": fotos.set_foto(product_id, raw, user_id=_uid())}), 201
        except ValueError as exc:
            if str(exc).startswith(fotos.MSG_NO_SIRVE):
                return _err(str(exc), 400)
            return _err_valor(exc)

    @app.delete("/api/products/<int:product_id>/foto")
    def product_foto_quitar(product_id):
        try:
            fotos.quitar_foto(product_id, user_id=_uid())
        except ValueError as exc:
            return _err_valor(exc)
        return jsonify({"ok": True})

    @app.get("/api/fotos/<h>")
    def foto_get(h):
        data = fotos.leer(h)  # solo un hash valido de un archivo de la carpeta de fotos
        if data is None:
            return _err("La foto no existe.", 404)
        return jsonify({"data": base64.b64encode(data).decode("ascii")})

    # ---------- Turno propio de la caja que llama (Fase AR) ----------
    @app.get("/api/turno")
    def turno_actual():
        """Conteo ciego: del turno abierto solo id, caja, fondo y apertura; nada de esperado."""
        _exigir_usuario()
        t = turno_service.get_open_turn(_uid(), caja_id=_caja_id())
        return jsonify({"turno": {k: t[k] for k in ("id", "caja", "fondo_inicial", "abierto_en")} if t else None})

    @app.post("/api/turno/abrir")
    @una_vez()
    def turno_abrir():
        _exigir_usuario()
        try:
            fondo = _int(_json_body().get("fondo"), "fondo", 0)
        except ValueError as exc:
            return _err(str(exc), 400)
        cid = _caja_id()
        try:
            tid = turno_service.open_turn(_uid(), cajas_service.nombre_de(cid), fondo, caja_id=cid,
                                          op_id=request.headers.get("X-Operacion-Id"))
        except ValueError as exc:
            return _err(str(exc), 409)
        return jsonify({"id": tid}), 201

    @app.post("/api/turno/cerrar")
    @una_vez()
    def turno_cerrar():
        _exigir_usuario()
        body = _json_body()
        turno_id, por_enviar = body.get("turno_id"), body.get("por_enviar") or []
        try:
            # 0.2.15: contado null = cierre sin conteo (lo valida la Caja 1 segun su interruptor).
            contado = None if body.get("contado") is None else _int(body.get("contado"), "contado", 0)
            if turno_id is not None:
                _int(turno_id, "turno_id", 1)
            cola_ventas.validar_por_enviar(por_enviar)  # 0.2.12: cobradas en esta caja y aun no llegan
        except ValueError as exc:
            return _err(str(exc), 400)
        try:
            r = turno_service.cerrar_turno_propio(
                _uid(), contado, caja_id=_caja_id(), op_id=request.headers.get("X-Operacion-Id"), turno_id=turno_id,
                por_enviar=por_enviar)
        except ValueError as exc:
            return _err(str(exc), 409)
        _respaldar_al_responder()
        return jsonify(r)

    # ---------- Movimientos de caja (Fase AG): turno de quien llama, en su caja ----------
    @app.get("/api/caja/movimientos")
    def caja_movimientos():
        return jsonify(caja.list_movimientos(user_id=_uid(), caja_id=_caja_id()))

    @app.post("/api/caja/movimientos")
    @una_vez(acumula=True)
    def caja_registrar():
        body = _json_body()
        if not isinstance(body.get("tipo"), str) or not isinstance(body.get("motivo"), str):
            return _err("tipo y motivo deben ser texto.", 400)
        try:
            monto = _int(body.get("monto"), "monto", 1)
        except ValueError as exc:
            return _err(str(exc), 400)
        try:
            mov = caja.registrar_movimiento(body["tipo"], monto, body["motivo"], user_id=_uid(), caja_id=_caja_id())
        except ValueError as exc:
            return _err(str(exc), 409)
        return jsonify(mov), 201

    @app.post("/api/caja/movimientos/<int:mov_id>/anular")
    @una_vez(admin=True)
    def caja_anular(mov_id):
        try:
            return jsonify(caja.anular_movimiento(mov_id, user_id=_uid()))
        except ValueError as exc:
            return _err_valor(exc)

    # ---------- Historial de turnos (Fase AI): solo admin y conteo ciego, lo valida el servicio ----------
    @app.get("/api/turnos")
    def turnos_list():
        d1, d2, err = _validate_range_args()
        if err:
            return _err(err, 400)
        return jsonify(turno_service.list_turns(d1, d2, user_id=_uid()))

    @app.get("/api/turnos/<int:turno_id>")
    def turnos_detalle(turno_id):
        try:
            return jsonify(turno_service.detalle_turno(turno_id, user_id=_uid()))
        except ValueError as exc:
            return _err_valor(exc)

    # ---------- Envases retornables (Fase AS): vender y devolver; los tipos se configuran en la Caja 1 ----------
    @app.get("/api/envases/tipos")
    def envases_tipos():
        _exigir_usuario()
        return jsonify(envases.listar_tipos(solo_activos=request.args.get("activos") == "1"))

    @app.get("/api/tickets/<int:ticket_id>/envases")
    def ticket_envases(ticket_id):
        if ts.get_ticket(ticket_id) is None:
            return _err("Ticket no existe.", 404)
        return jsonify(ts.envases_de_ticket(ticket_id))

    @app.put("/api/items/<int:item_id>/envases")
    def item_envases(item_id):
        _exigir_usuario()
        try:
            traidos = _int(_json_body().get("traidos"), "traidos", 0)
        except ValueError as exc:
            return _err(str(exc), 400)
        try:
            envases.set_envases_traidos(item_id, traidos)
        except ValueError as exc:
            return _err(str(exc), 409)
        return jsonify({"ok": True})

    @app.post("/api/tickets/<int:ticket_id>/devoluciones_envase")
    @una_vez(acumula=True)
    def ticket_devolver_envases(ticket_id):
        uid = _exigir_usuario()
        body = _json_body()
        try:
            tipo_id = _int(body.get("tipo_id"), "tipo_id", 1)
            cantidad = _int(body.get("cantidad"), "cantidad", 1)
        except ValueError as exc:
            return _err(str(exc), 400)
        try:
            return jsonify(envases.devolucion_a_ticket(ticket_id, tipo_id, cantidad, user_id=uid)), 201
        except ValueError as exc:
            return _err_valor(exc)

    @app.delete("/api/devoluciones_envase/<int:dev_id>")
    def quitar_devolucion_envase(dev_id):
        envases.quitar_devolucion_de_ticket(dev_id, user_id=_exigir_usuario())
        return jsonify({"ok": True})

    @app.post("/api/envases/devolucion_sola")
    @una_vez(acumula=True)
    def devolver_envases_solo():
        """Efectivo que sale del turno de quien llama, en SU caja (Fase AR)."""
        uid = _exigir_usuario()
        body = _json_body()
        try:
            tipo_id = _int(body.get("tipo_id"), "tipo_id", 1)
            cantidad = _int(body.get("cantidad"), "cantidad", 1)
        except ValueError as exc:
            return _err(str(exc), 400)
        try:
            return jsonify(envases.devolucion_sola(tipo_id, cantidad, user_id=uid, caja_id=_caja_id())), 201
        except ValueError as exc:
            return _err_valor(exc)

    @app.get("/api/reports/envases")
    def reports_envases():
        session.exigir_admin_de(_uid())
        d1, d2, err = _validate_range_args()
        if err:
            return _err(err, 400)
        return jsonify(envases.resumen_por_tipo(d1, d2))

    # ---------- Fiados (Fase Z) ----------
    def _exigir_usuario():
        # _auth ya exigio token de sesion en los endpoints de negocio; esto
        # deja la identidad explicita en la ruta que la usa.
        return session.exigir_sesion_de(_uid())["id"]

    @app.get("/api/fiados/clientes")
    def fiados_list():
        _exigir_usuario()
        return jsonify(fs.list_clientes(request.args.get("q", ""),
                                        solo_con_deuda=request.args.get("deuda") == "1"))

    @app.post("/api/fiados/clientes")
    @una_vez()
    def fiados_create():
        uid = _exigir_usuario()
        body = _json_body()
        nombre, telefono, notas = body.get("nombre"), body.get("telefono"), body.get("notas")
        if not isinstance(nombre, str) or any(
                v is not None and not isinstance(v, str) for v in (telefono, notas)):
            return _err("nombre, telefono y notas deben ser texto.", 400)
        try:
            cid = fs.create_cliente(nombre, telefono, notas, user_id=uid)
        except ValueError as exc:
            return _err(str(exc), 409 if "Ya existe" in str(exc) else 400)
        return jsonify(fs.get_cliente(cid)), 201

    @app.put("/api/fiados/clientes/<int:cliente_id>")
    def fiados_update(cliente_id):
        uid = _exigir_usuario()
        body = _json_body()
        nombre, telefono, notas = body.get("nombre"), body.get("telefono"), body.get("notas")
        if not isinstance(nombre, str) or any(
                v is not None and not isinstance(v, str) for v in (telefono, notas)):
            return _err("nombre, telefono y notas deben ser texto.", 400)
        try:
            return jsonify(fs.update_cliente(cliente_id, nombre, telefono, notas, user_id=uid))
        except ValueError as exc:
            msg = str(exc)
            return _err(msg, 404 if "no existe" in msg else 409)

    @app.get("/api/fiados/clientes/<int:cliente_id>/ficha")
    def fiados_ficha(cliente_id):
        _exigir_usuario()
        cliente = fs.get_cliente(cliente_id)
        if cliente is None:
            return _err("El cliente no existe.", 404)
        return jsonify(cliente)

    @app.get("/api/fiados/clientes/<int:cliente_id>")
    def fiados_detalle(cliente_id):
        _exigir_usuario()
        try:
            return jsonify(fs.historial(cliente_id))
        except ValueError as exc:
            return _err(str(exc), 404)

    @app.post("/api/fiados/clientes/<int:cliente_id>/abonos")
    @una_vez(acumula=True)
    def fiados_abono(cliente_id):
        uid = _exigir_usuario()
        body = _json_body()
        try:
            monto = _int(body.get("monto"), "monto", 1)
        except ValueError as exc:
            return _err(str(exc), 400)
        try:
            abono_id = fs.registrar_abono(cliente_id, monto, body.get("medio"), user_id=uid, caja_id=_caja_id())
        except ValueError as exc:
            msg = str(exc)
            return _err(msg, 404 if "no existe" in msg else 409)
        return jsonify({"abono_id": abono_id, "cliente": fs.get_cliente(cliente_id)}), 201

    @app.get("/api/sales/<int:sale_id>/receipt")
    def receipt(sale_id):
        """Datos del comprobante: los arma el servidor, la caja imprime."""
        # Import local: boletas importa fpdf solo al generar el PDF, no aqui.
        from flet_app import boletas as bol

        try:
            data = bol.build_receipt(sale_id)
        except bol.BoletaError:
            return _err("Venta no existe.", 404)
        return jsonify(data)

    # ---------- Reportes ----------
    def _parse_date_param(val, name):
        if not val:
            raise ValueError(f"El parámetro {name} es obligatorio (AAAA-MM-DD).")
        try:
            # strptime acepta "2026-1-5": el largo fijo exige AAAA-MM-DD estricto.
            if len(val) != 10:
                raise ValueError
            datetime.strptime(val, "%Y-%m-%d")
        except ValueError:
            raise ValueError(f"El parámetro {name} debe tener formato AAAA-MM-DD.") from None
        return val

    def _validate_range_args():
        d1_raw = request.args.get("from")
        d2_raw = request.args.get("to")
        try:
            d1 = _parse_date_param(d1_raw, "from")
            d2 = _parse_date_param(d2_raw, "to")
        except ValueError as exc:
            return None, None, str(exc)
        if d1 > d2:
            return None, None, "La fecha 'from' es posterior a 'to'."
        return d1, d2, None

    @app.get("/api/reports/summary")
    def reports_summary():
        d1, d2, err = _validate_range_args()
        if err:
            return _err(err, 400)
        uid = _uid()
        return jsonify(rs.summary(d1, d2, user_id=uid))

    @app.get("/api/sales/<int:sale_id>/detalle")
    def sale_detalle(sale_id):
        # 0.2.13: mismo criterio que reports/summary: el servicio exige admin
        # (SinPermisoError -> 403); un cajero no lee el detalle de una venta.
        try:
            return jsonify(rs.detalle_venta(sale_id, user_id=_uid()))
        except ValueError as exc:
            return _err(str(exc), 404)

    @app.get("/api/reports/sales")
    def reports_sales():
        d1, d2, err = _validate_range_args()
        if err:
            return _err(err, 400)
        return jsonify(rs.list_sales(d1, d2))

    @app.get("/api/reports/devoluciones")
    def reports_devoluciones():
        d1, d2, err = _validate_range_args()
        if err:
            return _err(err, 400)
        return jsonify(rs.list_devoluciones(d1, d2))

    @app.get("/api/reports/borrados")
    def reports_borrados():
        d1, d2, err = _validate_range_args()
        if err:
            return _err(err, 400)
        return jsonify(borrados_service.listar(d1, d2))

    @app.get("/api/reports/horas-dias")
    def reports_horas_dias():
        d1, d2, err = _validate_range_args()
        if err:
            return _err(err, 400)
        return jsonify(rs.horas_y_dias(d1, d2, user_id=_uid()))

    @app.get("/api/reports/top-products")
    def reports_top_products():
        d1, d2, err = _validate_range_args()
        if err:
            return _err(err, 400)
        limit_raw = request.args.get("limit", "10")
        try:
            lim = int(limit_raw)
        except (TypeError, ValueError):
            return _err("limit debe ser un número entero.", 400)
        if not (1 <= lim <= 50):
            return _err("limit debe estar entre 1 y 50.", 400)
        return jsonify(rs.top_products(d1, d2, limit=lim))

    return app


def run(host="0.0.0.0", port=8780, bootstrap=True):
    """Arranca la API en la Caja 1 con el servidor de desarrollo de Werkzeug.

    No se usa app.run() porque su banner (click.echo) escribe bytes y rompe
    en el exe empaquetado sin consola, donde stdout solo acepta str.
    """
    if bootstrap:
        db_manager.bootstrap()
        # API sola (sin la app): decide el modo de la licencia al partir.
        # Con la app, main() ya lo decidio y lo comparte (mismo proceso).
        licencia.decidir_modo_al_abrir()
    ensure_api_token()  # sin clave la API no arranca abierta: se genera y se guarda
    ensure_api_session_secret()  # firma las sesiones de las cajas adicionales; solo vive aqui
    ensure_inventory_key()  # clave de solo lectura para el inventario del telefono
    run_simple(host, port, create_app(), threaded=True, use_reloader=False, use_debugger=False)
