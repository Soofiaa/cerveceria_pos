"""Mi POS - La caja adicional sigue vendiendo cuando la Caja 1 no responde (0.2.12).

La pantalla llama a los mismos metodos de siempre. Mientras hay conexion van a la Caja 1 y aqui se recuerda
lo ultimo que se vio de cada ticket. Si la Caja 1 deja de responder a mitad de una venta, esos tickets siguen
en memoria, con los precios de la copia (core/copia_caja1.py), y la venta se guarda en core/cola_ventas.py.

Reglas de plata:
- cada ticket tiene UN identificador de cobro. Si se pierde la respuesta de un cobro, la venta entra a la cola
  con ese mismo identificador y la Caja 1 reconoce que es la misma;
- un ticket cobrado aqui no se vuelve a ofrecer en esta caja, aunque en la Caja 1 siga abierto;
- un cobro dudoso que no es venta basica (fiado, descuento, propina, dividido) no se puede repetir aqui: el
  ticket queda apartado hasta que la Caja 1 diga que paso.
"""

import threading
from datetime import timedelta

from core import cola_ventas, session
from core import copia_caja1 as copia
from core.sales_service import redondeo_efectivo, validar_mixto
from core.utils_format import fmt_money
from core.venta_peso import line_total
from flet_app.api_client import ApiClient, ApiError, ReintentoInseguro, RespuestaPerdida, SinConexion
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
_RUTAS_SIN_CAJA1 = ("/api/health", _RUTA_VENTA)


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
        self.sin_caja1 = False
        self.envio = {"enviando": False, "error": None}
        self.al_cambiar = lambda volvio: None   # la pantalla se repinta
        self.al_vender = lambda: None           # despierta el envio
        self.en_venta = lambda: True            # las otras vistas no se llenan con la copia
        self._turno = None
        self._candado = threading.RLock()
        self._vistos, self._locales, self._cobros = {}, {}, {}
        self._apartados = None                  # {id: creado} de la Caja 1, ya cobrados aqui y por enviar
        self._dudosos, self._por_borrar = set(), {}
        self._vendido = {}                      # {product_id: cantidad} vendida aqui que la copia no descuenta
        self._ultimo_id = 0

    def _request(self, method, path, **kwargs):
        if self.sin_caja1 and path not in _RUTAS_SIN_CAJA1:
            raise SinConexion(SIN)  # sin esperar la red en cada tecla
        return super()._request(method, path, **kwargs)

    # ---------- entrar y salir ----------
    def motivo_no_vende(self):
        """Por que no se puede vender sin la Caja 1, en palabras simples; None si se puede."""
        estado = copia.estado(self.origen)
        if not estado["disponible"]:
            return estado["motivo"]
        if not self.caja_id or session.actual() is None or session.es_developer():
            return "Para vender sin conexión alguien tiene que haber ingresado en esta caja."
        if self._turno is None:
            return "Esta caja no tiene un turno abierto conocido, y sin conexión no se puede abrir uno."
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
        for tid, (creado, vistos) in borrar.items():
            try:  # si es otro ticket u otra caja le agrego algo, no se borra
                fila, actual = super().get_ticket(tid), super().list_items(tid)
                if fila and fila["created_at"] == creado and _Ticket(tid, items=actual).foto() == vistos:
                    super().delete_ticket(tid)
            except (SinConexion, ApiError):
                pass  # sigue abierto en la Caja 1 y se ve en la lista
        self.al_cambiar(True)

    # ---------- tickets ----------
    def es_ticket_local(self, tid):
        return tid in self._locales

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

    def delete_ticket(self, ticket_id):
        with self._candado:
            t = self._locales.pop(ticket_id, None)
            if t is not None:
                if t.de_caja1 and self.sin_caja1:
                    self._por_borrar[ticket_id] = (t.creado, t.vistos)
                if not t.de_caja1 or self.sin_caja1:
                    return
        try:
            super().delete_ticket(ticket_id)
        except SinConexion:
            if t is not None:
                self._locales[ticket_id] = t
            if not self.activar_sin_caja1():
                raise
            return self.delete_ticket(ticket_id)
        self._vistos.pop(ticket_id, None)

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
                return r["items"][-1]["id"]
            except SinConexion as exc:
                if not self.activar_sin_caja1():
                    raise
                dudosa = isinstance(exc, RespuestaPerdida)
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

    def _cambiar_linea(self, item_id, remoto, nueva):
        """nueva(item) -> (cantidad, monto_fijo). Devuelve la cantidad que quedo, o None si no hay linea."""
        t, item = self._de_linea(item_id)
        if item is None and not self.sin_caja1 and item_id >= 0:
            try:
                res = remoto()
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
            t.cambiado = True
            t.cambiar_qty(item, qty, monto)
        return max(0, qty)

    def adjust_item_qty(self, item_id, delta):
        return self._cambiar_linea(item_id, lambda: super(VentaSinCaja1, self).adjust_item_qty(item_id, delta),
                                   lambda i: (i["qty"] + int(delta), None))

    def update_item_qty(self, item_id, new_qty, monto_fijo=None):
        self._cambiar_linea(item_id, lambda: super(VentaSinCaja1, self).update_item_qty(item_id, new_qty, monto_fijo),
                            lambda i: (int(new_qty), int(monto_fijo) if monto_fijo is not None else None))

    def remove_item(self, item_id):
        self._cambiar_linea(item_id, lambda: super(VentaSinCaja1, self).remove_item(item_id), lambda i: (0, None))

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

    def productos_frecuentes(self, limit=12):
        return self._leer("productos_frecuentes", limit)

    def find_product_by_exact_code_or_name(self, q):
        return self._leer("find_product_by_exact_code_or_name", q)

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
    def turno_actual(self):
        def remoto():
            self._turno = super(VentaSinCaja1, self).turno_actual()
            return self._turno
        return self._con_respaldo(remoto, lambda: self._turno)

    def abrir_turno(self, fondo):
        tid = super().abrir_turno(fondo)
        try:
            self.turno_actual()  # con su hora de apertura, para poder vender si se corta
        except (SinConexion, ApiError):
            pass
        return tid

    def cerrar_turno(self, contado):
        if self._turno is not None and any(
                p["venta"]["turno_id"] == self._turno["id"] for p in cola_ventas.pendientes()):
            raise ValueError("Este turno tiene ventas por enviar a la Caja 1. Se envían solas; "
                             "cierra el turno cuando desaparezca el aviso, para que el efectivo cuadre.")
        res = super().cerrar_turno(contado)
        self._turno = None
        return res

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
                except (ValueError, cola_ventas.ColaError):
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
        usuario = session.exigir_sesion_de(None)
        if self._turno is None:
            raise ValueError("No se puede cobrar sin un turno abierto.")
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
        desfase = copia.estado(self.origen).get("desfase_s", 0)
        op = self._intencion(t.id)
        venta = {
            "op_id": op.id, "fecha": (copia._ahora() + timedelta(seconds=desfase)).strftime(copia._FECHA),
            "caja_id": self.caja_id, "caja_nombre": self.caja_nombre, "user_id": usuario["id"],
            "user_nombre": usuario["nombre"], "turno_id": self._turno["id"],
            "turno_abierto_en": self._turno["abierto_en"],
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

    def venta_enviada(self, venta):
        """La Caja 1 confirmo: su ticket ya se cerro alla (o quedo solo con lo de otra caja)."""
        with self._candado:
            if venta["ticket"] and self._apartados:
                self._apartados.pop(venta["ticket"]["id"], None)
