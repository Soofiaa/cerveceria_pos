"""Mi POS - La caja adicional sigue vendiendo cuando la Caja 1 no responde (0.2.12).

La pantalla llama a los mismos metodos de siempre. Mientras hay conexion van a la Caja 1 y aqui se recuerda
lo ultimo que se vio de cada ticket. Si la Caja 1 deja de responder a mitad de una venta, esos tickets siguen
en memoria, con los precios de la copia (core/copia_caja1.py), y la venta se guarda en core/cola_ventas.py.

Reglas de plata:
- cada ticket tiene UN identificador de cobro. Si se pierde la respuesta de un cobro, la venta entra a la cola
  con ese mismo identificador y la Caja 1 reconoce que es la misma;
- un ticket cobrado aqui no se vuelve a ofrecer en esta caja, aunque en la Caja 1 siga abierto;
- un cobro dudoso que no es venta basica (fiado, descuento, propina, dividido) no se puede repetir aqui: el
  ticket queda apartado hasta que la Caja 1 diga que paso;
- abrir y cerrar turno sin conexion van en la misma cola, en orden. Mientras falte enviar uno se sigue trabajando
  aqui: la Caja 1 todavia ve el turno anterior y las ventas caerian en el equivocado.

Sesion: quien ya estaba dentro sigue dentro mientras dure el corte. Un cajero entra sin PIN, como siempre. El admin
no: su PIN solo lo revisa la Caja 1. Al volver, la sesion se renueva sola (_renovar_sesion).

PIN de cajeros (0.2.17, opcional): los PIN no se guardan en esta caja ni cifrados (con 4 a 6 digitos se adivinan en
minutos), asi que sin la Caja 1 no hay como revisarlos. Un cajero entra igual, para que el local pueda vender, y
queda anotado para el administrador. Al volver, si entro asi, se le pide el PIN (falta_pin): mientras no lo escriba
se sigue vendiendo en esta caja y las ventas esperan guardadas.
"""

import functools
import threading
import uuid
from datetime import timedelta

from core import borrados_service, cola_ventas, licencia, registro_errores, session, ticket_a_medias
from core import copia_caja1 as copia
from core.sales_service import redondeo_efectivo, validar_mixto
from core.ticket_service import limpiar_nombre
from core.utils_format import fmt_money
from core.venta_peso import line_total
from flet_app.api_client import ApiClient, ApiError, ReintentoInseguro, RespuestaPerdida, SinConexion, _intencion, con_intencion, id_linea_agregada
from flet_app.intencion import Intencion

SIN = "Sin conexión con la Caja 1"
MSG_BASICA = (f"{SIN} solo se hace venta básica: efectivo, tarjeta, transferencia o mixto, sin descuento, "
              "propina, fiado ni cuenta dividida.")
MSG_TICKET_LOCAL = ("Este ticket se armó sin conexión: se termina con una venta básica, sin cliente, descuento, "
                    "fiado, producto común ni dividir. En un ticket nuevo está todo disponible.")
MSG_ENVASE = (f"{SIN} no se pueden vender productos con envase retornable: el depósito lo lleva la Caja 1. "
              "Quítalos del ticket para cobrar el resto.")
# Lo unico que se le pide a la Caja 1 mientras no responde: si volvio, y que reciba las ventas.
_RUTA_VENTA = "/api/ventas/sin-conexion"
_RUTA_TURNO = "/api/turno/sin-conexion"
_RUTA_BORRADOS = "/api/borrados/sin-conexion"
_RUTAS_SIN_CAJA1 = ("/api/health", "/api/config", "/api/users", "/api/login", _RUTA_VENTA, _RUTA_TURNO, _RUTA_BORRADOS)
_RUTAS_SIN_SESION = ("/api/health", "/api/config", "/api/users", "/api/login")
MSG_ADMIN = (f"{SIN} el administrador no puede ingresar: su PIN se revisa solo en la Caja 1 y, por seguridad, no se "
             "guarda en esta caja. ")
MSG_ADMIN_CAJERO = MSG_ADMIN + ("Puede ingresar un cajero y seguir vendiendo. Cuando vuelva la conexión, el "
                                "administrador ingresa como siempre.")
MSG_ADMIN_SOLO = MSG_ADMIN + ("Este local no tiene cajeros. Cuando vuelva la conexión, crea uno en Usuarios de la "
                              "Caja 1: así, en otro corte, alguien podrá ingresar y vender.")
MSG_MOVIMIENTOS = (f"{SIN}: las entradas y salidas de efectivo las lleva la Caja 1. Anótalas y regístralas cuando vuelva.")
MSG_SIN_TURNO = ("No se puede cobrar sin un turno abierto. Para abrir uno, toca «Cambiar usuario» e ingresa de nuevo.")


class IngresoSinConexion(SinConexion):
    """Esa persona no puede ingresar sin la Caja 1. El texto es para ella."""


def motivo_ingreso(backend, nombre):
    """Por que esa persona no puede ingresar ahora; None si puede."""
    if not getattr(backend, "sin_caja1", False) or not backend._es_admin(nombre):
        return None
    try:
        backend._ingresar_aqui(nombre)
    except IngresoSinConexion as exc:
        return str(exc)
    return None


def _anota(fn):
    """Despues de tocar un ticket queda anotado que hay algo sin cobrar (core/ticket_a_medias.py)."""
    @functools.wraps(fn)
    def envuelta(self, *a, **k):
        try:
            return fn(self, *a, **k)
        finally:
            self._anotar()
    return envuelta


class _Ticket:
    def __init__(self, tid, nombre="", mesa=None, cliente=None, items=None, de_caja1=True):
        self.id, self.nombre, self.mesa, self.cliente = tid, nombre or "", mesa, cliente
        self.items = items          # None: todavia no se sabe que tiene
        self.de_caja1 = de_caja1
        self.creado = None          # la Caja 1 reutiliza los numeros: id + hora de apertura es el ticket
        self.vistos = []            # lo que tenia en la Caja 1 al cortarse
        self.dudosas = []           # lo que se envio justo en el corte
        self.cambiado = False       # se toco sin conexion: ya no es igual al de la Caja 1

    def total(self):
        return sum(i["line_total"] for i in self.items or [])

    def fila(self):
        return {"id": self.id, "name": self.nombre, "created_at": self.creado, "updated_at": None, "pay_method": None,
                "pending_total": self.total(), "table_name": self.mesa, "cliente_fiado_id": self.cliente,
                "vacio": not self.items and self.cliente is None}

    def foto(self):
        return [{"item_id": i["id"], "product_id": i["product_id"], "qty": i["qty"]} for i in self.items or []]

    def cambiar_qty(self, item, qty, monto_fijo=None):
        if qty <= 0:
            self.items.remove(item)
            return
        item.update(qty=qty, monto_fijo=monto_fijo, line_total=monto_fijo if monto_fijo is not None else
                    line_total(qty, item["unit_price"], item["sale_mode"]))


class VentaSinCaja1(ApiClient):
    """Los metodos de venta de ApiClient, que siguen funcionando si la Caja 1 no responde."""

    def __init__(self, base_url, session=None, token="", caja_id="", caja_nombre=""):
        super().__init__(base_url, session, token, caja_id=caja_id, caja_nombre=caja_nombre)
        self.caja_id, self.caja_nombre = caja_id, caja_nombre
        self._esta_caja = f"{self.origen}:{caja_id}"  # de quien es el turno anotado en la cola
        self.sin_caja1 = False
        self.envio = {"enviando": False, "error": None}
        self.al_cambiar = lambda volvio: None   # la pantalla se repinta
        self.al_vender = lambda: None           # despierta el envio
        self.en_venta = lambda: True            # las otras vistas no se llenan con la copia
        self._candado = threading.RLock()
        self._hubo_corte = False                # desde la ultima vez que la Caja 1 acepto esta sesion
        self._cierre = (None, {})               # (identificador, datos) del ultimo cierre pedido a la Caja 1
        self.borrados_desde = 0.0               # con una Caja 1 antigua no se insiste a cada rato
        self.falta_pin = False                  # volvio la Caja 1 y quien entro sin conexion no ha puesto su PIN
        self._sesion_local = False              # ingreso sin conexion: la llave se pide al volver
        self._renovando = threading.Lock()
        self._anotado = None
        self.guardado_pendiente = False         # el ultimo guardado en disco fallo: se reintenta y se avisa
        self._vistos, self._locales, self._cobros = {}, {}, {}
        self._apartados = None                  # {id: creado} de la Caja 1, ya cobrados aqui y por enviar
        self._dudosos, self._por_borrar = set(), {}
        self._por_nombrar = {}                  # {id: (creado, nombre)} puestos sin conexion a tickets de la Caja 1
        self._vendido = {}                      # {product_id: cantidad} vendida aqui que la copia no descuenta
        self._ultimo_id = 0
        self._avisados = set()                  # tickets recuperados cuyo aviso ya se vio
        self._recuperados = []                  # avisos de tickets guardados que volvieron a la lista (0.2.24)
        self._antes = []                        # lo que quedo sin cobrar y no se pudo retomar: solo el aviso
        self._restaurar(ticket_a_medias.leer())

    def _request(self, method, path, **kwargs):
        if self.sin_caja1 and path not in _RUTAS_SIN_CAJA1:
            raise SinConexion(SIN)  # sin esperar la red en cada tecla
        usada = self._session_token
        try:
            r = super()._request(method, path, **kwargs)
        except SinConexion:
            self._hubo_corte = True
            raise
        except ApiError as exc:
            # 401 por la sesion: la Caja 1 no hizo nada, se puede repetir tal cual.
            if exc.codigo != "sesion" or not self._renovar_sesion(usada):
                raise
            r = super()._request(method, path, **kwargs)
        if path not in _RUTAS_SIN_SESION:
            self._hubo_corte = False
        return r

    # ---------- sesion ----------
    @property
    def con_sesion(self):
        return bool(self._session_token) or self._sesion_local

    def _renovar_sesion(self, usada):
        """La sesion vencio durante un corte, o se ingreso sin conexion: pide otra llave sin molestar a nadie.
        Sin un corte de por medio no hace nada: la sesion vence como siempre."""
        with self._renovando:
            if self._session_token and self._session_token != usada:
                return True  # la renovo otro hilo
            user = session.actual()
            if not self._hubo_corte or user is None or session.es_developer():
                return False
            pedidos = [("/api/sesion/renovar", None)] if usada else []
            pide_pin = user["rol"] == "cajero" and self._pide_pin_cajeros()
            if user["rol"] == "cajero" and not pide_pin:
                pedidos.append(("/api/login", {"nombre": user["nombre"], "pin": ""}))
            for ruta, cuerpo in pedidos:
                try:
                    with con_intencion(None):
                        r = super()._request("POST", ruta, json=cuerpo)
                except ApiError:
                    continue
                if r.get("id") != user["id"] or session.user_id() != user["id"]:
                    continue
                self._session_token = str(r.pop("session_token", "") or "")
                self._sesion_local = False
                self.falta_pin = False
                session.iniciar(r)  # con el rol que tiene hoy
                return True
            self.falta_pin = pide_pin
            return False

    def _pide_pin_cajeros(self):
        """Lo que dice hoy la Caja 1. Se pregunta antes de intentar entrar sin PIN: cada intento cuenta para el tope."""
        try:
            with con_intencion(None):
                return super()._request("GET", "/api/config").get("cajero_pin_enabled") is True
        except ApiError:
            return True  # ante la duda se pide: un intento de mas podria dejar a la persona bloqueada

    def puede_volver(self):
        """La Caja 1 responde. ¿Se puede trabajar con ella, o antes falta que la persona escriba su PIN?"""
        if not self._sesion_local:
            return True
        try:
            self._renovar_sesion("")
        except SinConexion:
            return False
        except ApiError:
            pass
        return not self.falta_pin

    def list_users(self):
        def local():
            dentro = (session.actual() or {}).get("nombre")
            return [{"nombre": u["nombre"], "requiere_pin": u["rol"] == "admin" and u["nombre"] != dentro}
                    for u in copia.usuarios()]
        if self.falta_pin:
            try:
                return super().list_users()
            except (SinConexion, ApiError):
                return local()
        return self._con_respaldo(super().list_users, local)

    def login(self, nombre, pin, crear=False, pin_admin=None):
        """Con la Caja 1, como siempre. Sin ella: el cajero entra sin PIN; el admin, solo si ya estaba dentro."""
        if self.sin_caja1 and not ((self.falta_pin or self._es_admin(nombre)) and self.responde()):
            return self._ingresar_aqui(nombre)
        try:
            user = super().login(nombre, pin, crear, pin_admin)
        except SinConexion:
            if not self.activar_sin_caja1():
                raise
            return self._ingresar_aqui(nombre)
        if user is not None:
            self._sesion_local = self.falta_pin = False
        return user

    def _es_admin(self, nombre):
        return any(u["nombre"] == nombre and u["rol"] == "admin" for u in copia.usuarios())

    def _ingresar_aqui(self, nombre):
        dentro = session.actual()
        if dentro is not None and dentro["nombre"] == nombre:
            return dict(dentro)  # sigue siendo la misma persona: no entra nadie nuevo
        user = next((u for u in copia.usuarios() if u["nombre"] == nombre), None)
        if user is None:
            return None
        if user["rol"] != "cajero":
            raise IngresoSinConexion(MSG_ADMIN_CAJERO if any(u["rol"] == "cajero" for u in copia.usuarios())
                                     else MSG_ADMIN_SOLO)
        self._session_token, self._sesion_local, self._hubo_corte = "", True, True
        if copia.config().get("cajero_pin_enabled"):
            self._anotar_borrado(borrados_service.INGRESO, None, [], user=user)
        return dict(user, activo=1)

    def cerrar_sesion_api(self):
        super().cerrar_sesion_api()
        self._sesion_local = False

    # ---------- el ticket que quedo sin cobrar ----------
    def _restaurar(self, entradas):
        """0.2.24: el ticket armado aqui sin conexion vuelve a la lista tal como estaba. Lo que solo se vio en la
        Caja 1 (sin tocarlo aqui) no se restaura: sigue alla y aqui solo queda el aviso."""
        for e in entradas:
            g = e.get("guardado")
            if not isinstance(g, dict) or not g.get("items") or (g.get("de_caja1") and not g.get("cambiado")):
                self._antes.append(e)
                continue
            try:
                if cola_ventas.get(e.get("op_id") or "") is not None:
                    continue  # ya se cobro y esta en la cola: no se ofrece de nuevo
            except cola_ventas.ColaError:
                pass
            try:
                t = _Ticket(g["id"], g.get("nombre") or "", g.get("mesa"), g.get("cliente"),
                            [dict(i) for i in g["items"]], bool(g.get("de_caja1")))
                t.creado, t.vistos = g.get("creado"), g.get("vistos") or []
                t.dudosas, t.cambiado = g.get("dudosas") or [], bool(g.get("cambiado"))
                t.total()
            except (KeyError, TypeError, ValueError):
                self._antes.append({k: e[k] for k in ("nombre", "n", "total", "local", "op_id", "cobrando")
                                    if k in e})
                continue
            self._locales[t.id] = t
            op = Intencion()
            if e.get("op_id"):
                op.id = e["op_id"]  # el mismo identificador de cobro: no se cobra dos veces
            self._cobros[t.id] = (t.creado, op)
            self._ultimo_id = min([self._ultimo_id, t.id, *[i["id"] for i in t.items]])
            if e.get("avisado"):
                self._avisados.add(t.id)
            else:
                self._recuperados.append({"nombre": t.nombre or "Ticket", "n": len(t.items), "total": t.total(),
                                          "local": not t.de_caja1, "op_id": op.id, "cobrando": bool(e.get("cobrando")),
                                          "recuperado": True})

    def _anotar(self, cobrando=None):
        with self._candado:
            tickets = []
            for t in self._locales.values():
                if not t.items:
                    continue
                # 0.2.24: el ticket de esta caja se guarda entero, a medida que se arma.
                tickets.append({"nombre": t.nombre or "Ticket", "n": len(t.items), "total": t.total(),
                                "local": not t.de_caja1, "op_id": self._intencion(t.id).id,
                                "cobrando": t.id == cobrando, "avisado": t.id in self._avisados,
                                "guardado": {"id": t.id, "nombre": t.nombre, "mesa": t.mesa, "cliente": t.cliente,
                                             "de_caja1": t.de_caja1, "creado": t.creado, "cambiado": t.cambiado,
                                             "vistos": t.vistos, "dudosas": t.dudosas,
                                             "items": [dict(i) for i in t.items]}})
            tickets += [{"nombre": t.nombre or "Ticket", "n": len(t.items), "total": t.total(),
                         "local": not t.de_caja1, "op_id": self._intencion(t.id).id, "cobrando": t.id == cobrando}
                        for t in self._vistos.values() if t.items]
            datos = self._antes + tickets
            # Hallazgo Codex PR #93: si escribir falla, la copia no se da por guardada; queda pendiente y
            # cada _anotar siguiente (tocar un ticket, listar, cobrar) la reintenta tal cual.
            if datos != self._anotado or self.guardado_pendiente:
                if ticket_a_medias.guardar(datos):
                    self._anotado, self.guardado_pendiente = datos, False
                else:
                    self.guardado_pendiente = True

    @property
    def aviso_guardado(self):
        """Aviso no bloqueante para la cajera mientras el ticket no se pueda guardar en esta caja."""
        if not self.guardado_pendiente:
            return ""
        return ("No se pudo guardar el ticket en esta caja (disco lleno o permisos). "
                "Puedes seguir vendiendo; se reintenta solo, pero si cierras el programa el ticket se pierde.")

    def tickets_a_medias(self):
        """Lo que quedo sin cobrar cuando se cerro el programa. Con conexion, los de la Caja 1 ya se ven alla.
        Los recuperados (0.2.24) ya estan en la lista: el aviso solo cuenta que quedaron guardados."""
        def en_cola(t):
            try:
                return cola_ventas.get(t.get("op_id") or "") is not None
            except cola_ventas.ColaError:
                return False
        return ([t for t in self._recuperados if not en_cola(t)]
                + [t for t in self._antes if not en_cola(t) and (self.sin_caja1 or t["local"])])

    def olvidar_tickets_a_medias(self):
        """«Entendido»: se olvida el aviso. El ticket recuperado sigue en la lista hasta cobrarlo o eliminarlo."""
        self._avisados.update(self._locales)
        self._antes, self._recuperados = [], []
        self._anotar()

    # ---------- entrar y salir ----------
    def start(self):
        """Al abrir el programa: si la Caja 1 no contesta, se parte de inmediato con la copia de esta caja."""
        self.ping()

    def motivo_no_vende(self):
        """Por que no se puede vender sin la Caja 1, en palabras simples; None si se puede."""
        estado = copia.estado(self.origen)
        if not estado["disponible"]:
            return estado["motivo"]
        if not self.caja_id or session.es_developer():
            return "Para vender sin conexión alguien tiene que haber ingresado en esta caja."
        if copia._ahora() < estado["comprobada_en"] - timedelta(minutes=5):
            return ("La fecha u hora de este equipo está atrasada: las ventas quedarían en otro día. "
                    "Corrígela en Windows para vender sin conexión.")
        try:
            cola_ventas.resumen()
        except cola_ventas.ColaError as exc:
            return str(exc)
        return None

    def activar_sin_caja1(self):
        """La Caja 1 no respondio: ¿se puede seguir vendiendo aqui? Los tickets vistos pasan a esta caja."""
        with self._candado:
            if self.sin_caja1:
                return True
            if not self.en_venta() or self.motivo_no_vende() is not None:
                return False
            self._vendido = {}
            for p in cola_ventas.pendientes():
                self._sumar_vendido(p["venta"]["lineas"])
            for tid, t in list(self._vistos.items()):
                if t.items is not None and tid not in self._locales and not self._oculto(tid):
                    t.vistos, t.dudosas, t.cambiado = t.foto(), [], False
                    self._locales[tid] = t
            self._vistos.clear()
            self.sin_caja1 = True
        self.al_vender()
        return True

    def responde(self):
        """¿La Caja 1 contesta? No cambia nada mas."""
        try:
            return bool(self.health().get("ok"))
        except (SinConexion, ApiError):
            return False

    def ping(self):
        if self.responde():
            try:
                turnos = cola_ventas.turnos_por_enviar()
            except cola_ventas.ColaError:
                turnos = 0
            if self.sin_caja1 and (turnos or not self.puede_volver()):
                self.al_vender()  # primero el turno, o el PIN de quien entro sin conexion; mientras, se sigue aqui
            else:
                self.volver()
            return True
        self.activar_sin_caja1()
        return False

    def volver(self):
        """La Caja 1 respondio: lo que no se toco sigue alla. Un ticket tocado sin conexion se termina aqui."""
        with self._candado:
            if not self.sin_caja1:
                return
            self.sin_caja1 = False
            for tid, t in list(self._locales.items()):
                if t.de_caja1 and not t.cambiado:
                    self._vistos[tid] = self._locales.pop(tid)
                elif not t.de_caja1 and not t.items:
                    del self._locales[tid]
            self._dudosos.clear()
            borrar, self._por_borrar = self._por_borrar, {}
            nombrar, self._por_nombrar = self._por_nombrar, {}
        for tid, (creado, nombre) in nombrar.items():
            try:
                fila = super().get_ticket(tid)
                if fila and fila["created_at"] == creado:
                    super().rename_ticket(tid, nombre)
            except (SinConexion, ApiError, ValueError):
                pass  # conserva el nombre que tenia en la Caja 1
        if borrar:  # antes que el borrado de abajo: vale lo que el ticket tenia en esta caja
            try:
                self._enviar_borrados_si_se_puede()
            except SinConexion:
                pass
        for tid, (creado, vistos, borrado) in borrar.items():
            try:  # si es otro ticket u otra caja le agrego algo, no se borra
                fila, actual = super().get_ticket(tid), super().list_items(tid)
                if fila and fila["created_at"] == creado and _Ticket(tid, items=actual).foto() == vistos:
                    super().delete_ticket(tid, borrado)
            except (SinConexion, ApiError):
                pass  # sigue abierto en la Caja 1 y se ve en la lista
        self.al_cambiar(True)

    # ---------- tickets ----------

    def venta_basica(self, tid=None):
        return self.sin_caja1 or tid in self._locales

    def en_duda(self, tid):
        return tid in self._dudosos

    def _ocultos(self):
        if self._apartados is None:
            try:
                self._apartados = {p["venta"]["ticket"]["id"]: p["venta"]["ticket"]["creado"]
                                   for p in cola_ventas.pendientes() if p["venta"]["ticket"]}
            except cola_ventas.ColaError:
                return self._dudosos | set(self._por_borrar)
        return set(self._apartados) | self._dudosos | set(self._por_borrar)

    def _oculto(self, tid):
        return tid in self._ocultos()

    def _nuevo_id(self):
        self._ultimo_id -= 1  # negativos: nunca se confunden con los de la Caja 1
        return self._ultimo_id

    def _ver(self, tid, items=None, fila=None):
        """Recuerda lo que la Caja 1 dijo de un ticket."""
        with self._candado:
            t = self._vistos.get(tid)
            creado = (fila or {}).get("created_at")
            if t is None or (creado and t.creado and creado != t.creado):
                t = self._vistos[tid] = _Ticket(tid)  # nuevo, u otro que reutilizo el numero
            t.creado = creado or t.creado
            if items is not None:
                t.items = [dict(i) for i in items]
            if fila:
                t.nombre, t.mesa, t.cliente = fila.get("name") or "", fila.get("table_name"), fila.get("cliente_fiado_id")

    def _con_respaldo(self, remoto, local):
        """Lectura: de la Caja 1 o, si no responde y se puede, de esta caja."""
        if not self.sin_caja1:
            try:
                return remoto()
            except SinConexion:
                if not self.activar_sin_caja1():
                    raise
        return local()

    def _exigir_escritura(self):
        """Sin la Caja 1 vale la licencia de la copia. Si vence durante el corte, se sigue vendiendo."""
        if self.sin_caja1 and copia.config().get("licencia_modo") == licencia.SOLO_LECTURA:
            raise licencia.SoloLecturaError(copia.config().get("licencia_aviso"))

    @_anota
    def create_ticket(self, name=None, table_name=None):
        def remoto():
            tid = super(VentaSinCaja1, self).create_ticket(name, table_name)
            if not table_name:  # recien creado: nada de lo recordado con ese numero es de este
                self._vistos.pop(tid, None)
                self._cobros.pop(tid, None)
                if self._oculto(tid) and self._apartados:
                    self._apartados.pop(tid, None)
            self._ver(tid, items=None if table_name else [], fila={"name": table_name or name, "table_name": table_name})
            return tid

        def local():
            self._exigir_escritura()
            with self._candado:
                t = _Ticket(self._nuevo_id(), name or table_name, items=[], de_caja1=False)
                self._locales[t.id] = t
                return t.id
        return self._con_respaldo(remoto, local)

    def ticket_for_table(self, table_name):
        for t in self._locales.values():
            if table_name in (t.mesa, f"{t.nombre} (esta caja)"):
                return t.id
        tid = self.create_ticket(table_name=table_name)
        # La mesa ya se cobro aqui y falta enviarla: lo que venga ahora es otra cuenta.
        return self.create_ticket(table_name) if self._oculto(tid) else tid

    def tables_state(self):
        mesas = super().tables_state()
        with self._candado:
            locales = dict(self._locales)
            for m in mesas:
                t = locales.pop(m["ticket_id"], None)
                if t is not None:
                    m.update(total=t.total(), vacia=not t.items)
                elif m["ticket_id"] is not None and self._oculto(m["ticket_id"]):
                    m.update(ticket_id=None, total=0, created_at=None, vacia=True)
            return mesas + [{"name": f"{t.nombre} (esta caja)", "ticket_id": t.id, "total": t.total(),
                             "created_at": None, "vacia": not t.items} for t in locales.values()]

    @_anota
    def list_open_tickets(self):
        def remoto():
            filas = super(VentaSinCaja1, self).list_open_tickets()
            with self._candado:
                porid = {f["id"]: f for f in filas}
                for tid, t in list(self._vistos.items()):
                    f = porid.get(tid)
                    if f is None or (t.items is not None and t.total() != f["pending_total"]):
                        del self._vistos[tid]  # se cobro o cambio en otra caja: no se ofrece sin conexion
                for tid, f in porid.items():
                    self._ver(tid, fila=f)
                self._ocultos()  # carga los apartados
                for tid, creado in list((self._apartados or {}).items()):
                    if tid in porid and porid[tid]["created_at"] != creado:
                        del self._apartados[tid]  # el cobrado aqui ya no esta: este es otro
                ocultos = self._ocultos()
                aqui = [t.fila() for tid, t in self._locales.items() if tid not in porid]
                return aqui + [self._locales[f["id"]].fila() if f["id"] in self._locales else f
                               for f in filas if f["id"] not in ocultos]
        return self._con_respaldo(remoto, lambda: [t.fila() for t in reversed(list(self._locales.values()))])

    def get_ticket(self, ticket_id):
        t = self._locales.get(ticket_id)
        if t is not None:
            return t.fila()
        if ticket_id < 0 or self._oculto(ticket_id):
            return None

        def remoto():
            fila = super(VentaSinCaja1, self).get_ticket(ticket_id)
            if fila is None:
                self._vistos.pop(ticket_id, None)
            else:
                self._ver(ticket_id, fila=fila)
            return fila
        return self._con_respaldo(remoto, lambda: self._fila_local(ticket_id))

    def _fila_local(self, tid):
        t = self._locales.get(tid)
        return t.fila() if t else None

    def _anotar_borrado(self, tipo, ticket, items, borrado=None, user=None):
        """0.2.17: lo borrado en esta caja se guarda aqui y viaja con las ventas. Si no se puede anotar, se borra igual:
        el registro nunca frena a quien vende."""
        u = user or session.actual() or {}
        try:
            cola_ventas.encolar_borrado({
                "id": borrado or borrados_service.nuevo_id(), "tipo": tipo, "fecha": self._hora_caja1()[0],
                "user_id": u.get("id"), "user_nombre": u.get("nombre"), "ticket": ticket,
                "lineas": [borrados_service.linea(i) for i in items]})
        except (ValueError, cola_ventas.ColaError) as exc:
            registro_errores.registrar("Anotar lo borrado", exc)

    def enviar_borrados(self):
        while lote := cola_ventas.borrados_por_enviar(borrados_service.MAX_ENVIO):
            self._request("POST", _RUTA_BORRADOS, json={"borrados": lote})
            cola_ventas.borrados_enviados([e["id"] for e in lote])

    @_anota
    def delete_ticket(self, ticket_id, borrado=None):
        borrado = borrado or borrados_service.nuevo_id()
        with self._candado:
            t = self._locales.pop(ticket_id, None)
            if t is not None:
                self._anotar_borrado("ticket", t.nombre, t.items, borrado)
                if t.de_caja1 and self.sin_caja1:
                    self._por_borrar[ticket_id] = (t.creado, t.vistos, borrado)
                if not t.de_caja1 or self.sin_caja1:
                    return
        try:
            if t is not None:  # se cambio aqui durante el corte: lo que vale es lo que esta caja tenia
                self._enviar_borrados_si_se_puede()
            super().delete_ticket(ticket_id, borrado)
        except SinConexion:
            if t is not None:
                self._locales[ticket_id] = t
            if not self.activar_sin_caja1():
                raise
            return self.delete_ticket(ticket_id, borrado)
        self._vistos.pop(ticket_id, None)

    def _enviar_borrados_si_se_puede(self):
        try:
            self.enviar_borrados()
        except (ApiError, cola_ventas.ColaError) as exc:
            registro_errores.registrar("Enviar lo borrado sin conexión", exc)

    @_anota
    def clear_ticket(self, ticket_id):
        """Quita todos los productos del ticket de una vez."""
        borrado = borrados_service.nuevo_id()
        if ticket_id not in self._locales and not self.sin_caja1:
            try:
                super().clear_ticket(ticket_id, borrado)
                if ticket_id in self._vistos:
                    self._vistos[ticket_id].items = []
                return
            except SinConexion:
                if not self.activar_sin_caja1():
                    raise
        with self._candado:
            t = self._locales.get(ticket_id)
            if t is not None and t.items:
                self._anotar_borrado("limpiar", t.nombre, t.items, borrado)
                t.items.clear()
                t.cambiado = True

    @_anota
    def rename_ticket(self, ticket_id, name):
        nombre = limpiar_nombre(name)
        if ticket_id not in self._locales and not self.sin_caja1:
            try:
                return super().rename_ticket(ticket_id, nombre)
            except SinConexion:
                if not self.activar_sin_caja1():
                    raise
        with self._candado:
            t = self._locales.get(ticket_id)
            if t is None or t.mesa:
                raise ValueError("Ese ticket ya no está abierto o es una mesa.")
            t.nombre = nombre
            if t.de_caja1:
                self._por_nombrar[ticket_id] = (t.creado, nombre)

    def set_pay_method(self, ticket_id, method):
        if ticket_id not in self._locales:
            super().set_pay_method(ticket_id, method)

    def set_ticket_cliente(self, ticket_id, cliente_id):
        self._solo_completa(ticket_id)
        super().set_ticket_cliente(ticket_id, cliente_id)

    def _solo_completa(self, tid):
        if self.sin_caja1:
            raise ValueError(MSG_BASICA)
        if tid in self._locales:
            raise ValueError(MSG_TICKET_LOCAL)

    # ---------- lineas ----------
    def _de_linea(self, item_id):
        """(ticket local, linea) o (None, None)."""
        for t in self._locales.values():
            for i in t.items:
                if i["id"] == item_id:
                    return t, i
        return None, None

    def _linea_vista(self, item_id):
        return next(((t, i) for t in list(self._vistos.values()) for i in t.items or [] if i["id"] == item_id),
                    (None, None))

    def list_items(self, ticket_id):
        t = self._locales.get(ticket_id)
        if t is not None:
            return [dict(i) for i in t.items]
        if ticket_id < 0 or self._oculto(ticket_id):
            return []

        def remoto():
            items = super(VentaSinCaja1, self).list_items(ticket_id)
            self._ver(ticket_id, items=items)
            return items
        return self._con_respaldo(remoto, lambda: self.list_items(ticket_id) if ticket_id in self._locales else [])

    def get_item(self, item_id):
        _t, item = self._de_linea(item_id)
        if item is not None:
            return dict(item)
        if item_id < 0:
            return None
        return self._con_respaldo(lambda: super(VentaSinCaja1, self).get_item(item_id),
                                  lambda: dict(self._de_linea(item_id)[1] or {}) or None)

    @_anota
    def add_item(self, ticket_id, product_id, qty, unit_price, monto_fijo=None):
        """El precio nunca lo pone la pantalla: es el de la Caja 1 o, sin conexion, el de la copia."""
        dudosa = False
        if ticket_id not in self._locales and not self.sin_caja1:
            cuerpo = {"product_id": int(product_id), "qty": int(qty)}
            if monto_fijo is not None:
                cuerpo["monto_fijo"] = int(monto_fijo)
            try:
                r = self._request("POST", f"/api/tickets/{int(ticket_id)}/items", json=cuerpo)
                self._ver(ticket_id, items=r["items"], fila=r.get("ticket"))
                return id_linea_agregada(r, product_id, monto_fijo)
            except SinConexion as exc:
                if not self.activar_sin_caja1():
                    raise
                dudosa = isinstance(exc, RespuestaPerdida)
        self._exigir_escritura()
        with self._candado:
            t = self._locales.get(ticket_id)
            if t is None:
                raise ValueError("Ticket no existe.")
            p = copia.get_product(product_id)
            if p is None:
                raise ValueError("Ese producto no está en la copia de esta caja.")
            if dudosa:
                t.dudosas.append({"product_id": int(product_id), "qty": int(qty)})
            t.cambiado = True
            return self._agregar(t, p, int(qty), monto_fijo)

    def _agregar(self, t, p, qty, monto_fijo):
        if qty <= 0 or (monto_fijo is not None and p["sale_mode"] != "peso"):
            raise ValueError("Cantidad inválida.")
        if monto_fijo is None:
            for i in t.items:  # misma regla que en la Caja 1: un monto fijo nunca se acumula
                if (i["product_id"], i["unit_price"], i["sale_mode"], i["monto_fijo"]) == (
                        p["id"], p["sale_price"], p["sale_mode"], None):
                    t.cambiar_qty(i, i["qty"] + qty)
                    return i["id"]
        item = {"id": self._nuevo_id(), "ticket_id": t.id, "product_id": p["id"], "product_name": p["name"],
                "qty": qty, "unit_price": p["sale_price"], "sale_mode": p["sale_mode"], "monto_fijo": None,
                "line_total": 0}
        t.items.append(item)
        t.cambiar_qty(item, qty, int(monto_fijo) if monto_fijo is not None else None)
        return item["id"]

    def add_common_item(self, ticket_id, name, qty, unit_price, gain_per_unit=0):
        self._solo_completa(ticket_id)
        return super().add_common_item(ticket_id, name, qty, unit_price, gain_per_unit)

    @_anota
    def _cambiar_linea(self, item_id, remoto, nueva):
        """nueva(item) -> (cantidad, monto_fijo). Devuelve la cantidad que quedo, o None si no hay linea."""
        borrado = borrados_service.nuevo_id()
        t, item = self._de_linea(item_id)
        if item is None and not self.sin_caja1 and item_id >= 0:
            try:
                res = remoto(borrado)
                visto, item = self._linea_vista(item_id)
                if item is not None:
                    visto.cambiar_qty(item, *nueva(item))
                return res
            except SinConexion as exc:
                if not self.activar_sin_caja1():
                    raise
                t, item = self._de_linea(item_id)
                if item is not None and isinstance(exc, RespuestaPerdida) and nueva(item)[0] > item["qty"]:
                    t.dudosas.append({"product_id": item["product_id"], "qty": nueva(item)[0] - item["qty"]})
        if item is None:
            return None
        with self._candado:
            qty, monto = nueva(item)
            if qty <= 0:
                self._anotar_borrado("linea", t.nombre, [item], borrado)
            elif menos := borrados_service.rebaja(item, qty, monto):
                self._anotar_borrado("rebaja", t.nombre, [menos], borrado)
            t.cambiado = True
            t.cambiar_qty(item, qty, monto)
        return max(0, qty)

    def adjust_item_qty(self, item_id, delta):
        return self._cambiar_linea(item_id, lambda m: super(VentaSinCaja1, self).adjust_item_qty(item_id, delta, m),
                                   lambda i: (i["qty"] + int(delta), None))

    def update_item_qty(self, item_id, new_qty, monto_fijo=None):
        self._cambiar_linea(item_id, lambda m: super(VentaSinCaja1, self).update_item_qty(item_id, new_qty, monto_fijo, m),
                            lambda i: (int(new_qty), int(monto_fijo) if monto_fijo is not None else None))

    def remove_item(self, item_id):
        self._cambiar_linea(item_id, lambda m: super(VentaSinCaja1, self).remove_item(item_id, m), lambda i: (0, None))

    def envases_de_ticket(self, ticket_id):
        if self.venta_basica(ticket_id):
            return {"lineas": [], "deposito": 0, "devoluciones": []}
        return super().envases_de_ticket(ticket_id)

    # ---------- productos y configuracion: los de la copia, con el stock estimado ----------
    def _sumar_vendido(self, lineas):
        for ln in lineas:
            receta = copia.receta_de_pack(ln["product_id"])
            for pid, n in receta or [(ln["product_id"], 1)]:
                self._vendido[pid] = self._vendido.get(pid, 0) + n * ln["qty"]

    def _estimado(self, p):
        return None if p is None else dict(p, stock=p["stock"] - self._vendido.get(p["id"], 0), stock_estimado=True)

    def _leer(self, nombre, *a, **k):
        def local():
            r = getattr(copia, nombre)(*a, **k)
            if isinstance(r, dict):
                return self._estimado(r)
            return [self._estimado(p) for p in r] if isinstance(r, list) else r
        return self._con_respaldo(lambda: getattr(super(VentaSinCaja1, self), nombre)(*a, **k), local)

    def list_products(self, *a, **k):
        return self._leer("list_products", *a, **k)

    def count_products(self, *a, **k):
        return self._leer("count_products", *a, **k)

    def get_product(self, product_id):
        return self._leer("get_product", product_id)

    def get_products(self, ids):
        return self._leer("get_products", ids)

    def find_product_by_exact_code_or_name(self, q):
        return self._leer("find_product_by_exact_code_or_name", q)

    def buscar_productos(self, q="", limit=12, excluir_comun=True):
        def local():
            productos, total = copia.buscar_productos(
                q, limit=limit, excluir_comun=excluir_comun)
            return [self._estimado(p) for p in productos], total
        return self._con_respaldo(
            lambda: super(VentaSinCaja1, self).buscar_productos(
                q, limit=limit, excluir_comun=excluir_comun), local)

    def list_categories(self):
        return self._con_respaldo(super().list_categories, copia.list_categories)

    def config(self):
        return self._con_respaldo(super().config, copia.config)

    def stock_warnings_for_ticket(self, ticket_id):
        if ticket_id not in self._locales and not self.sin_caja1:
            try:
                return super().stock_warnings_for_ticket(ticket_id)
            except SinConexion:
                if not self.activar_sin_caja1():
                    raise
        t = self._locales.get(ticket_id)
        return self._avisos_stock(t.items) if t else []

    def _avisos_stock(self, items):
        if copia.config().get("inventario_enabled", True) is False:
            return []
        avisos = []
        for i in items:
            p = self._estimado(copia.get_product(i["product_id"]))
            if p is None or p["name"] == "Producto común":
                continue
            aviso = {"product_name": p["name"], "stock_actual": p["stock"], "qty": i["qty"], "stock_resultante": 0,
                     "sale_mode": i["sale_mode"]}
            if p["es_pack"]:
                faltantes = []
                for cid, n in copia.receta_de_pack(p["id"]):
                    c = self._estimado(copia.get_product(cid))
                    if c and c["lleva_inventario"] and c["stock"] < n * i["qty"]:
                        faltantes.append({"nombre": c["name"], "stock": c["stock"], "necesario": n * i["qty"],
                                          "sale_mode": c["sale_mode"]})
                if faltantes:
                    avisos.append(dict(aviso, faltantes=faltantes))
            elif p["lleva_inventario"] and p["stock"] < i["qty"]:
                avisos.append(dict(aviso, stock_resultante=p["stock"] - i["qty"]))
        return avisos

    # ---------- turno ----------
    def _hora_caja1(self):
        """(fecha y hora segun el reloj de la Caja 1, desfase)."""
        desfase = copia.estado(self.origen).get("desfase_s", 0)
        return (copia._ahora() + timedelta(seconds=desfase)).strftime(copia._FECHA), desfase

    @staticmethod
    def _ref_turno(turno):
        return {"turno_id": turno["id"], "turno_op": turno.get("op"), "turno_abierto_en": turno["abierto_en"]}

    def turno_actual(self):
        def remoto():
            turno = super(VentaSinCaja1, self).turno_actual()
            try:
                cola_ventas.anotar_turno(turno, self._esta_caja)
            except cola_ventas.ColaError:
                pass  # solo importa si se corta; ahi se avisa que la cola no funciona
            return turno
        return self._con_respaldo(remoto, lambda: cola_ventas.turno_conocido(self._esta_caja))

    def _evento_turno(self, tipo, **datos):
        """El identificador es el del dialogo: si la Caja 1 ya lo habia hecho, lo reconoce."""
        usuario, intencion = session.exigir_sesion_de(None), _intencion.get()
        return {"tipo": tipo, "op_id": intencion.id if intencion else uuid.uuid4().hex, "fecha": self._hora_caja1()[0],
                "caja_id": self.caja_id, "caja_nombre": self.caja_nombre, "user_id": usuario["id"],
                "user_nombre": usuario["nombre"], **datos}

    def abrir_turno(self, fondo):
        if not self.sin_caja1:
            try:
                tid = super().abrir_turno(fondo)
            except SinConexion:
                if not self.activar_sin_caja1():
                    raise
            else:
                try:
                    self.turno_actual()  # con su hora de apertura, para poder vender si se corta
                except (SinConexion, ApiError):
                    pass
                return tid
        self._exigir_escritura()
        if cola_ventas.turno_conocido(self._esta_caja) is not None:
            raise ValueError("Esta caja ya tiene un turno abierto: se sigue en ese turno.")
        evento = self._evento_turno("abrir", fondo=fondo)
        cola_ventas.encolar_turno(evento, self.origen, {
            "id": None, "op": evento["op_id"], "caja": self.caja_nombre, "fondo_inicial": fondo,
            "abierto_en": evento["fecha"]}, self._esta_caja)
        self.al_vender()
        return evento["op_id"]

    def ventas_por_enviar_turno(self):
        """{"n", "total"} del turno abierto de esta caja que la Caja 1 todavia no tiene."""
        turno = cola_ventas.turno_conocido(self._esta_caja)
        ventas = cola_ventas.de_turno(turno) if turno else []
        return {"n": len(ventas), "total": sum(v["total"] for v in ventas)}

    def cerrar_turno(self, contado=None):
        """Con ventas por enviar tambien se cierra: van en el cierre, que asi cuadra desde el primer momento.
        Sin conexion el esperado se sabe recien cuando el cierre llega a la Caja 1."""
        turno = cola_ventas.turno_conocido(self._esta_caja)
        ventas = cola_ventas.de_turno(turno) if turno else []
        if not self.sin_caja1:
            datos = {"turno_id": turno["id"]} if turno and turno["id"] else {}
            if ventas:
                datos["por_enviar"] = ventas
            # Repetir el mismo cierre (se perdio la respuesta) lleva lo mismo, aunque entre medio la Caja 1 haya
            # dicho que ya no hay turno o hayan llegado ventas: asi lo reconoce y devuelve el mismo resumen.
            op = _intencion.get()
            if op is not None and self._cierre[0] == op.id:
                datos = self._cierre[1]
            self._cierre = (op.id if op else None, datos)
            try:
                res = super().cerrar_turno(contado, **datos)
            except SinConexion:
                if not self.activar_sin_caja1():
                    raise
            else:
                cola_ventas.anotar_turno(None, self._esta_caja)
                return res
        self._exigir_escritura()
        if turno is None:
            raise ValueError("No hay ningún turno abierto en esta caja.")
        cola_ventas.encolar_turno(self._evento_turno("cerrar", **self._ref_turno(turno), contado=contado,
                                                     por_enviar=ventas), self.origen, None, self._esta_caja)
        self.al_vender()
        return {"sin_conexion": True, "efectivo_contado": contado, "sin_conteo": contado is None,
                "por_enviar": {"n": len(ventas), "total": sum(v["total"] for v in ventas)}}

    # ---------- cobro ----------
    def _intencion(self, tid):
        """El identificador de cobro de este ticket, el mismo en cada reintento."""
        t = self._locales.get(tid) or self._vistos.get(tid)
        creado = t.creado if t else None
        antes, op = self._cobros.get(tid, (creado, None))
        if op is None or (antes and creado and antes != creado):
            op = Intencion()  # otro ticket con el numero reutilizado es otra venta
        self._cobros[tid] = (creado or antes, op)
        return op

    @_anota
    def cobrar(self, ticket_id, method, expected_total=None, cliente_fiado_id=None, monto_efectivo=None,
               descuento_tipo=None, descuento_valor=None, descuento_motivo=None, pin_admin=None, seleccion=None,
               propina=None):
        """(numero de venta, avisos). Sin conexion el numero es el identificador (texto) hasta que llegue a la Caja 1."""
        basica = (method in cola_ventas.MEDIOS and descuento_tipo is None and seleccion is None and not propina)
        if self.venta_basica(ticket_id):
            if not basica:
                raise ValueError(MSG_BASICA if self.sin_caja1 else MSG_TICKET_LOCAL)
            with self._candado:
                t = self._locales.get(ticket_id)
                if t is None:
                    raise ValueError("Ticket no existe.")
                return self._cobrar_aqui(t, method, expected_total, monto_efectivo)
        enviar = super().cobrar
        datos = dict(expected_total=expected_total, cliente_fiado_id=cliente_fiado_id, monto_efectivo=monto_efectivo,
                     descuento_tipo=descuento_tipo, descuento_valor=descuento_valor, descuento_motivo=descuento_motivo,
                     pin_admin=pin_admin, seleccion=seleccion, propina=propina)
        if seleccion is not None:  # la subcuenta trae su propio identificador
            return self._apartar_si_dudoso(ticket_id, enviar, ticket_id, method, **datos)
        op = self._intencion(ticket_id)
        self._anotar(cobrando=ticket_id)  # si se va la luz justo ahora, no se sabe si alcanzo a quedar
        try:
            try:
                res = op.ejecutar(enviar, ticket_id, method, **datos)
            except ReintentoInseguro:
                # Una Caja 1 antigua no reconoce identificadores; alla protege el ticket, que ya no existe.
                op.renovar()
                res = op.ejecutar(enviar, ticket_id, method, **datos)
        except SinConexion as exc:
            return self._cobro_cortado(exc, ticket_id, method, expected_total, monto_efectivo, basica)
        self._cobros.pop(ticket_id, None)
        self._vistos.pop(ticket_id, None)
        return res

    @_anota
    def cobrar_por_monto(self, ticket_id, pagos, **kwargs):
        self._solo_completa(ticket_id)
        return self._apartar_si_dudoso(ticket_id, super().cobrar_por_monto, ticket_id, pagos, **kwargs)

    def _apartar_si_dudoso(self, tid, fn, *a, **k):
        try:
            return fn(*a, **k)
        except RespuestaPerdida:
            self._apartar(tid)
            raise

    def _apartar(self, tid):
        """No se sabe si la Caja 1 cobro este ticket: aqui no se ofrece hasta que ella conteste."""
        with self._candado:
            self._dudosos.add(tid)
            self._vistos.pop(tid, None)
            self._locales.pop(tid, None)
            if not self.activar_sin_caja1():
                self._dudosos.discard(tid)

    def _cobro_cortado(self, exc, tid, method, expected_total, monto_efectivo, basica):
        """Se corto justo al cobrar. Con el mismo identificador, la venta sigue aqui y se registra una sola vez."""
        perdida = isinstance(exc, RespuestaPerdida) or self._cobros[tid][1].dudosa
        with self._candado:
            visto = self._vistos.get(tid)
            cuadra = visto is not None and visto.items and expected_total in (None, visto.total())
            if basica and cuadra and self.activar_sin_caja1() and tid in self._locales:
                try:
                    return self._cobrar_aqui(self._locales[tid], method, expected_total, monto_efectivo)
                except (ValueError, cola_ventas.ColaError, licencia.SoloLecturaError):
                    if not perdida:
                        raise
                    # No se pudo guardar aqui y la Caja 1 quizas la tiene: no se ofrece de nuevo.
                    self._apartar(tid)
                    raise exc from None
        if perdida:
            self._apartar(tid)
        else:
            self.activar_sin_caja1()
        raise exc

    def _cobrar_aqui(self, t, method, expected_total, monto_efectivo):
        """Primero queda en el disco; recien entonces se da por cobrada."""
        subtotal = t.total()
        if not t.items:
            raise ValueError("El ticket no tiene ítems.")
        if expected_total is not None and expected_total != subtotal:
            raise ValueError(f"El total del ticket cambió a {fmt_money(subtotal)}. Revísalo antes de cobrar.")
        self._exigir_escritura()
        usuario = session.exigir_sesion_de(None)
        try:
            turno = cola_ventas.turno_conocido(self._esta_caja)
        except cola_ventas.ColaDanada:
            raise
        except cola_ventas.ColaError as exc:
            raise cola_ventas.ColaError(f"La venta no quedó guardada en esta caja: no la des por cobrada. {exc}") from exc
        if turno is None:
            raise ValueError(MSG_SIN_TURNO)
        productos = {i["product_id"]: copia.get_product(i["product_id"]) or {} for i in t.items}
        if copia.config().get("envases_enabled") and any(p.get("envase_tipo_id") for p in productos.values()):
            raise ValueError(MSG_ENVASE)
        for pid, p in productos.items():
            if p.get("es_pack") and not copia.receta_de_pack(pid):
                raise ValueError(f"«{p['name']}» es un pack sin componentes: no se puede vender todavía.")
        efectivo = tarjeta = None
        if method == "mixto":
            efectivo, tarjeta = validar_mixto(subtotal, monto_efectivo)
        redondeo = redondeo_efectivo(subtotal) if method == "efectivo" else 0
        fecha, desfase = self._hora_caja1()
        op = self._intencion(t.id)
        venta = {
            "op_id": op.id, "fecha": fecha,
            "caja_id": self.caja_id, "caja_nombre": self.caja_nombre, "user_id": usuario["id"],
            "user_nombre": usuario["nombre"], **self._ref_turno(turno),
            "lineas": [{"product_id": i["product_id"], "name": i["product_name"],
                        "barcode": productos[i["product_id"]].get("barcode"), "qty": i["qty"],
                        "sale_mode": i["sale_mode"], "unit_price": i["unit_price"], "monto_fijo": i["monto_fijo"],
                        "line_total": i["line_total"], "item_id": i["id"] if i["id"] > 0 else None} for i in t.items],
            "subtotal": subtotal, "redondeo": redondeo, "total": subtotal + redondeo, "pay_method": method,
            "monto_efectivo": efectivo, "monto_tarjeta": tarjeta, "desfase_s": desfase,
            "ticket": {"id": t.id, "creado": t.creado, "items": t.vistos, "dudosas": t.dudosas} if t.de_caja1 else None,
        }
        avisos = self._avisos_stock(t.items)
        cola_ventas.encolar(venta, self.origen)
        self._sumar_vendido(venta["lineas"])
        self._locales.pop(t.id, None)
        self._cobros.pop(t.id, None)
        if t.de_caja1:
            self._ocultos()
            self._apartados = {**(self._apartados or {}), t.id: t.creado}
        self.al_vender()
        return op.id, avisos

    # ---------- envio (flet_app/envio_ventas.py) ----------
    def registrar_venta_sin_caja1(self, venta):
        return self._request("POST", _RUTA_VENTA, json={"venta": venta})

    def registrar_turno_sin_caja1(self, evento):
        return self._request("POST", _RUTA_TURNO, json={"evento": evento})

    def venta_enviada(self, venta):
        """La Caja 1 confirmo: su ticket ya se cerro alla (o quedo solo con lo de otra caja)."""
        with self._candado:
            if venta["ticket"] and self._apartados:
                self._apartados.pop(venta["ticket"]["id"], None)
