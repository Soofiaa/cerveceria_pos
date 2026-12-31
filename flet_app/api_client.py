"""Mi POS - Cliente de la API de la Caja 1 (Fase 5.1, multi-caja).

Expone los mismos metodos que usa el POS de core/ (productos, tickets,
lineas, cobro), pero llamando a la API en vez de abrir una base local. En
modo cliente la app no usa ni crea ninguna base: todo pasa por aqui.

Sin conexion: cualquier fallo de red lanza SinConexion. La venta basica
sigue en flet_app/sin_caja1.py (0.2.12); para todo lo demas, quien llama
debe avisar y no seguir.
"""

import base64
import hashlib
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import quote

import requests
from urllib3.exceptions import ConnectTimeoutError, NewConnectionError

CONNECT_TIMEOUT = 2.0   # s: detectar rapido que la Caja 1 no esta
READ_TIMEOUT = 6.0      # s: una venta no debe quedar colgada


class SinConexion(Exception):
    """La Caja 1 no responde (apagada, fuera de la red o sin servicio)."""


class RespuestaPerdida(SinConexion):
    """El cambio se envio y no llego una respuesta clara: la Caja 1 pudo haberlo aplicado o no."""


class ApiError(Exception):
    """La Caja 1 respondio, pero rechazo la operacion (datos invalidos, no existe...)."""

    def __init__(self, message, status, codigo=None):
        super().__init__(message)
        self.status = status
        self.codigo = codigo


class ReintentoInseguro(ApiError):
    """Hay un envio dudoso y la Caja 1 no reconoce identificadores: reenviar podria duplicar."""

    def __init__(self):
        super().__init__(
            "La Caja 1 tiene una versión anterior de Mi POS y no puede reconocer un reintento, así que no se envió "
            "de nuevo para no duplicar. Revisa en la Caja 1 si quedó registrado. Actualiza Mi POS en todas las cajas.",
            409, "caja1_antigua")


# QA fase 2: la Intencion (flet_app/intencion.py) cuyo identificador viaja en la escritura en curso.
_intencion = ContextVar("intencion", default=None)


@contextmanager
def con_intencion(intencion):
    marca = _intencion.set(intencion)
    try:
        yield
    finally:
        _intencion.reset(marca)


def _nunca_salio(exc):
    """True solo si es seguro que la Caja 1 no recibio nada: no hubo ni conexion."""
    if isinstance(exc, (requests.ConnectTimeout, requests.exceptions.InvalidURL,
                        requests.exceptions.MissingSchema, requests.exceptions.InvalidSchema)):
        return True
    causa = getattr(exc.args[0], "reason", None) if exc.args else None
    return isinstance(causa, (NewConnectionError, ConnectTimeoutError))


def id_linea_agregada(respuesta, product_id, monto_fijo=None):
    """Id de la linea que el POST de agregar creo o actualizo.

    La Caja 1 lo declara en item_id. Una Caja 1 antigua no lo manda: se
    deduce con la misma regla del core (acumula en la primera linea del
    producto sin monto fijo; un monto fijo siempre crea linea nueva, la
    ultima de ese producto y monto). Nunca "la ultima del ticket": si el
    producto ya estaba y hay una linea mas nueva, esa es otra (Deshacer
    registraba el id equivocado, hallazgo Codex PR #92)."""
    if respuesta.get("item_id"):
        return respuesta["item_id"]
    items = respuesta["items"]
    if monto_fijo is not None:
        candidatas = [i for i in items if i["product_id"] == int(product_id)
                      and i.get("monto_fijo") == int(monto_fijo)]
        if candidatas:
            return candidatas[-1]["id"]
    else:
        candidatas = [i for i in items if i["product_id"] == int(product_id)
                      and i.get("monto_fijo") is None]
        if candidatas:
            return candidatas[0]["id"]
    return items[-1]["id"]


class ApiClient:
    def __init__(self, base_url, session=None, token="", caja_id="", caja_nombre=""):
        self.base_url = base_url.rstrip("/")
        self._session = session or requests.Session()
        self._headers = {"X-Caja-Token": token} if token else {}
        # Distingue una Caja 1 de otra sin guardar la clave: la copia local lleva esta marca (0.2.12).
        self.origen = hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]
        # Token de sesion del usuario (QA 0.2.2): lo emite la Caja 1 al entrar
        # con PIN y vive SOLO en memoria de esta caja; nunca se guarda en disco.
        self._session_token = ""
        self._reconoce_operaciones = None  # lo dice la Caja 1 en /api/config y /api/health
        if caja_id:  # Fase AQ: la Caja 1 cuenta los cupos de la licencia por este id
            self._headers["X-Caja-Id"] = caja_id
            self._headers["X-Caja-Equipo"] = quote(caja_nombre or "")  # cabecera solo admite latin-1

    # ---------- transporte ----------
    def _request(self, method, path, **kwargs):
        headers = dict(self._headers)
        if self._session_token:
            # La identidad sale de este token firmado, no de un id suelto.
            headers["X-Session-Token"] = self._session_token
        escribe = method != "GET"
        intencion = _intencion.get() if escribe else None
        if intencion is not None:
            if intencion.dudosa and (intencion.caja1_antigua or not self._confirmar_operaciones()):
                raise ReintentoInseguro()
            headers["X-Operacion-Id"] = intencion.id

        def cortada(mensaje, perdida):
            if not (escribe and perdida):
                return SinConexion(mensaje)
            if intencion is not None and self._reconoce_operaciones is False:
                intencion.caja1_antigua = True
            return RespuestaPerdida(f"{mensaje}: no se supo si alcanzó a guardar el cambio")

        try:
            r = self._session.request(
                method, self.base_url + path, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
                headers=headers, **kwargs
            )
        except requests.RequestException as exc:  # sin red, timeout, rechazo, DNS
            raise cortada(f"sin conexión con la Caja 1 ({self.base_url})", not _nunca_salio(exc)) from exc
        try:
            body = r.json()
        except ValueError:
            # No es JSON: no es nuestro servidor (otro programa en ese puerto, proxy...).
            raise cortada(f"la dirección {self.base_url} no responde como la Caja 1", True) from None
        if r.status_code >= 500:
            raise cortada(f"la Caja 1 tuvo un error interno ({r.status_code})", True)
        if r.status_code >= 400:
            raise ApiError((body or {}).get("error") or f"Error {r.status_code}", r.status_code,
                           (body or {}).get("codigo"))
        if path in ("/api/config", "/api/health"):
            self._reconoce_operaciones = bool(body.get("operaciones"))
        return body

    def _confirmar_operaciones(self):
        """Antes de reenviar algo dudoso: ¿la Caja 1 que contesta AHORA reconoce identificadores?"""
        self.health()
        return self._reconoce_operaciones

    # ---------- estado ----------
    def health(self):
        return self._request("GET", "/api/health")

    def is_alive(self):
        try:
            return bool(self.health().get("ok"))
        except (SinConexion, ApiError):
            return False

    def config(self):
        return self._request("GET", "/api/config")

    @property
    def con_sesion(self):
        return bool(self._session_token)

    def pedir_copia(self, huella=""):
        """Foto completa para vender sin conexion, o {"sin_cambios": True} si `huella` sigue vigente."""
        return self._request("GET", "/api/copia", params={"huella": huella})

    # ---------- usuarios (Fase W: viven en la Caja 1) ----------
    def list_users(self):
        return self._request("GET", "/api/users")

    def login(self, nombre, pin, crear=False, pin_admin=None):
        """Usuario si el ingreso es valido en la Caja 1, o None. El cajero
        entra solo con su nombre (pin vacio); el admin exige su PIN.

        Al entrar bien guarda el token de sesion que emite la Caja 1 (en
        memoria) y lo manda en adelante; el dict devuelto no lo trae. Un
        ingreso rechazado (403) no toca la sesion anterior: cambiar de
        usuario y cancelar o equivocarse deja a quien estaba. El bloqueo
        por intentos (429) se propaga como ApiError para mostrar su mensaje.
        crear (0.2.17): el cajero esta creando su PIN; pin_admin (0.2.18): quien lo aprueba.
        """
        cuerpo = {"nombre": nombre, "pin": pin}
        if crear:
            cuerpo.update(crear_pin=True, pin_admin=pin_admin)
        try:
            user = self._request("POST", "/api/login", json=cuerpo)
        except ApiError as exc:
            if exc.status == 403:
                return None
            raise
        self._session_token = str(user.pop("session_token", "") or "")
        return user

    def cerrar_sesion_api(self):
        """Olvida el token de sesion (p. ej. al corregir la conexion con otra Caja 1)."""
        self._session_token = ""

    # ---------- productos ----------
    def _params_productos(self, q, incluir_inactivos, category_id,
                          solo_stock_bajo, excluir_comun):
        return {"q": q or "",
                "incluir_inactivos": "1" if incluir_inactivos else "",
                "category_id": "" if category_id == "" else (
                    category_id if category_id is not None else None),
                "solo_stock_bajo": "1" if solo_stock_bajo else "",
                "excluir_comun": "1" if excluir_comun else ""}

    def list_products(self, q="", incluir_inactivos=False, limit=None, offset=0,
                      category_id=None, solo_stock_bajo=False, excluir_comun=False):
        params = self._params_productos(q, incluir_inactivos, category_id,
                                        solo_stock_bajo, excluir_comun)
        if limit is not None:
            params.update(limit=int(limit), offset=int(offset))
        return self._request("GET", "/api/products", params=params)

    def count_products(self, q="", incluir_inactivos=False, category_id=None,
                       solo_stock_bajo=False, excluir_comun=False):
        params = self._params_productos(q, incluir_inactivos, category_id,
                                        solo_stock_bajo, excluir_comun)
        return self._request("GET", "/api/products/count", params=params)["n"]

    def list_categories(self):
        return self._request("GET", "/api/categories")

    def resumen_stock_bajo(self):
        return self._request("GET", "/api/products/low-stock",
                             params={"resumen": "1"})

    def export_products_csv(self, path):
        """«Guardar lista…» en caja adicional: el CSV lo arma la Caja 1 y
        aqui solo se escribe el archivo elegido. Sin base local (QA 0.2.2)."""
        texto = self._request("GET", "/api/products/export")["csv"]
        # utf-8 con BOM, igual que la exportacion local: Excel no pierde tildes.
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            f.write(texto)

    def importar_productos_preview(self, path):
        from core import product_backup_service as pbs
        rows = pbs.leer_filas_importacion(path)
        return self._request("POST", "/api/products/import/preview", json={"rows": rows})

    def importar_productos_aplicar(self, path, progreso=None):
        from core import product_backup_service as pbs
        rows = pbs.leer_filas_importacion(path)
        return self._request("POST", "/api/products/import/apply", json={"rows": rows})

    def buscar_productos(self, q="", limit=12, excluir_comun=True):
        """Una sola petición por búsqueda: resultados y total juntos."""
        r = self._request("GET", "/api/products/search", params={
            "q": q or "", "limit": int(limit),
            "excluir_comun": "1" if excluir_comun else ""})
        return r["productos"], r["total"]

    def find_product_by_exact_code_or_name(self, q):
        return self._request("GET", "/api/products/exact", params={"q": q or ""})

    def get_product(self, product_id):
        try:
            return self._request("GET", f"/api/products/{int(product_id)}")
        except ApiError as exc:
            if exc.status == 404:
                return None
            raise

    def get_products(self, ids):
        # La API no tiene lectura por lote: se pide uno a uno, como siempre.
        return [p for p in (self.get_product(i) for i in ids) if p is not None]

    # ---------- fotos (Fase AL): viajan en base64 dentro del JSON ----------
    def set_foto(self, product_id, data):
        body = {"data": base64.b64encode(data).decode("ascii")}
        return self._request("POST", f"/api/products/{int(product_id)}/foto", json=body)["foto"]

    def quitar_foto(self, product_id):
        self._request("DELETE", f"/api/products/{int(product_id)}/foto")

    def descargar_foto(self, h):
        return base64.b64decode(self._request("GET", f"/api/fotos/{h}")["data"])

    # ---------- tickets ----------
    def list_open_tickets(self):
        return self._request("GET", "/api/tickets")

    def get_ticket(self, ticket_id):
        try:
            return self._request("GET", f"/api/tickets/{int(ticket_id)}")
        except ApiError as exc:
            if exc.status == 404:
                return None
            raise

    def create_ticket(self, name=None, table_name=None):
        body = {"name": name}
        if table_name is not None:
            body["table_name"] = table_name
        return self._request("POST", "/api/tickets", json=body)["id"]

    def ticket_for_table(self, table_name):
        """Id del ticket abierto de la mesa (el servidor lo crea si no hay)."""
        return self.create_ticket(table_name=table_name)

    def tables_state(self):
        return self._request("GET", "/api/tables")

    # borrado (0.2.17): identificador de la accion, para que la Caja 1 la anote una sola vez aunque se repita.
    def delete_ticket(self, ticket_id, borrado=None):
        try:
            self._request("DELETE", f"/api/tickets/{int(ticket_id)}", params={"borrado": borrado})
        except ApiError as exc:
            if exc.status != 404:  # ya no existe: el resultado buscado
                raise

    def set_pay_method(self, ticket_id, method):
        self._request("PUT", f"/api/tickets/{int(ticket_id)}/pay_method", json={"pay_method": method})

    def set_ticket_cliente(self, ticket_id, cliente_id):
        self._request("PUT", f"/api/tickets/{int(ticket_id)}/cliente",
                      json={"cliente_id": int(cliente_id) if cliente_id is not None else None})

    # ---------- lineas ----------
    def list_items(self, ticket_id):
        try:
            return self._request("GET", f"/api/tickets/{int(ticket_id)}/items")
        except ApiError as exc:
            if exc.status == 404:
                return []
            raise

    def get_item(self, item_id):
        try:
            return self._request("GET", f"/api/items/{int(item_id)}")
        except ApiError as exc:
            if exc.status == 404:
                return None
            raise

    def add_product(self, ticket_id, product_id, qty=1):
        """Agrega una linea. El servidor fija el precio. Devuelve el cuerpo completo."""
        return self._request(
            "POST", f"/api/tickets/{int(ticket_id)}/items", json={"product_id": int(product_id), "qty": int(qty)}
        )

    def add_item(self, ticket_id, product_id, qty, unit_price, monto_fijo=None):
        """Misma firma que core.ticket_service.add_item. unit_price se ignora: manda el servidor."""
        body = {"product_id": int(product_id), "qty": int(qty)}
        if monto_fijo is not None:
            body["monto_fijo"] = int(monto_fijo)
        respuesta = self._request("POST", f"/api/tickets/{int(ticket_id)}/items", json=body)
        return id_linea_agregada(respuesta, product_id, monto_fijo)

    def add_common_item(self, ticket_id, name, qty, unit_price, gain_per_unit=0):
        """Misma firma que core.ticket_service.add_common_item. Devuelve el id de la linea."""
        body = {"name": name, "qty": int(qty), "unit_price": int(unit_price), "gain_per_unit": int(gain_per_unit)}
        try:
            return self._request("POST", f"/api/tickets/{int(ticket_id)}/common-item", json=body)["id"]
        except ApiError as exc:
            if exc.status in (404, 409):  # como el core: el ticket ya no existe
                raise ValueError("Ticket no existe.") from exc
            if exc.status == 400:
                raise ValueError(str(exc)) from exc
            raise

    def rename_ticket(self, ticket_id, name):
        """ValueError si no se puede, con el texto para la persona."""
        try:
            self._request("PUT", f"/api/tickets/{int(ticket_id)}/nombre", json={"nombre": str(name or "")})
        except ApiError as exc:
            if exc.status in (404, 405):
                raise ValueError("Actualiza Mi POS en la Caja 1 para ponerles nombre a los tickets.") from exc
            if exc.status in (400, 409):
                raise ValueError(str(exc)) from exc
            raise

    def clear_ticket(self, ticket_id, borrado=None):
        """Quita todos los productos del ticket de una vez."""
        try:
            self._request("DELETE", f"/api/tickets/{int(ticket_id)}/items", params={"borrado": borrado})
        except ApiError as exc:
            if exc.status != 405:
                raise
            for i in ApiClient.list_items(self, ticket_id):  # Caja 1 anterior a la 0.2.17
                ApiClient.remove_item(self, i["id"])

    def adjust_item_qty(self, item_id, delta, borrado=None):
        try:
            return self._request("POST", f"/api/items/{int(item_id)}/adjust", json={"delta": int(delta)},
                                 params={"borrado": borrado})["new_qty"]
        except ApiError as exc:
            if exc.status == 404:
                return None
            raise

    def update_item_qty(self, item_id, new_qty, monto_fijo=None, borrado=None):
        body = {"qty": int(new_qty)}
        if monto_fijo is not None:
            body["monto_fijo"] = int(monto_fijo)
        try:
            self._request("PUT", f"/api/items/{int(item_id)}", json=body, params={"borrado": borrado})
        except ApiError as exc:
            if exc.status != 404:
                raise

    def remove_item(self, item_id, borrado=None):
        try:
            self._request("DELETE", f"/api/items/{int(item_id)}", params={"borrado": borrado})
        except ApiError as exc:
            if exc.status != 404:
                raise

    # ---------- cobro ----------
    def stock_warnings_for_ticket(self, ticket_id):
        return self._request("GET", f"/api/tickets/{int(ticket_id)}/stock_warnings")

    def cobrar(self, ticket_id, method, expected_total=None, cliente_fiado_id=None, monto_efectivo=None,
               descuento_tipo=None, descuento_valor=None, descuento_motivo=None, pin_admin=None, seleccion=None,
               propina=None):
        """Cobra en la Caja 1. Devuelve (sale_id, warnings). Lanza ApiError si la rechaza.
        seleccion (Fase AM): cobra solo esas lineas como subcuenta."""
        payload = {"pay_method": method}
        if propina is not None:
            payload["propina"] = int(propina)
        if seleccion is not None:
            payload["seleccion"] = seleccion
        if descuento_tipo is not None:
            payload.update(descuento_tipo=descuento_tipo, descuento_valor=descuento_valor,
                           descuento_motivo=descuento_motivo, pin_admin=pin_admin)
        if expected_total is not None:
            payload["expected_total"] = expected_total
        if cliente_fiado_id is not None:
            payload["cliente_fiado_id"] = int(cliente_fiado_id)
        if monto_efectivo is not None:
            payload["monto_efectivo"] = int(monto_efectivo)
        body = self._request("POST", f"/api/tickets/{int(ticket_id)}/charge", json=payload)
        return body["sale_id"], body["warnings"]

    def cobrar_por_monto(self, ticket_id, pagos, expected_total=None, descuento_tipo=None, descuento_valor=None,
                         descuento_motivo=None, pin_admin=None, propina=None):
        """Fase AM: una venta pagada por varios. Devuelve (sale_id, warnings)."""
        payload = {"pagos": pagos}
        if propina is not None:
            payload["propina"] = int(propina)
        if descuento_tipo is not None:
            payload.update(descuento_tipo=descuento_tipo, descuento_valor=descuento_valor,
                           descuento_motivo=descuento_motivo, pin_admin=pin_admin)
        if expected_total is not None:
            payload["expected_total"] = expected_total
        body = self._request("POST", f"/api/tickets/{int(ticket_id)}/charge_por_monto", json=payload)
        return body["sale_id"], body["warnings"]

    def annul_sale(self, sale_id):
        return self._request("POST", f"/api/sales/{int(sale_id)}/annul")

    def detalle_devolucion(self, sale_id):
        return self._request("GET", f"/api/sales/{int(sale_id)}/devolucion")

    def devolver_venta(self, sale_id, lineas, medio, motivo=None):
        return self._request("POST", f"/api/sales/{int(sale_id)}/devoluciones",
                             json={"lineas": lineas, "medio": medio, "motivo": motivo})

    def receipt(self, sale_id):
        """Datos del comprobante tal como los arma el servidor (se imprime en esta caja)."""
        return self._request("GET", f"/api/sales/{int(sale_id)}/receipt")

    # ---------- envases retornables (Fase AS: viven en la Caja 1) ----------
    def listar_envase_tipos(self, solo_activos=False):
        return self._request("GET", "/api/envases/tipos", params={"activos": "1" if solo_activos else "0"})

    def envases_de_ticket(self, ticket_id):
        return self._request("GET", f"/api/tickets/{int(ticket_id)}/envases")

    def set_envases_traidos(self, item_id, traidos):
        self._request("PUT", f"/api/items/{int(item_id)}/envases", json={"traidos": traidos})

    def devolucion_envase_a_ticket(self, ticket_id, tipo_id, cantidad):
        return self._request("POST", f"/api/tickets/{int(ticket_id)}/devoluciones_envase",
                             json={"tipo_id": tipo_id, "cantidad": cantidad})

    def quitar_devolucion_envase(self, dev_id):
        self._request("DELETE", f"/api/devoluciones_envase/{int(dev_id)}")

    def devolucion_envase_sola(self, tipo_id, cantidad):
        return self._request("POST", "/api/envases/devolucion_sola", json={"tipo_id": tipo_id, "cantidad": cantidad})

    def report_envases(self, date_from, date_to):
        return self._request("GET", "/api/reports/envases", params={"from": date_from, "to": date_to})

    def get_envase_tipo(self, tipo_id):
        return next((t for t in self.listar_envase_tipos() if t["id"] == int(tipo_id)), None)

    def asignar_envase_a_producto(self, product_id, tipo_id, cantidad=1):
        """Fase AS: asigna (o quita con tipo_id=None) el envase de un producto en la Caja 1."""
        return self._request("PUT", f"/api/products/{int(product_id)}/envase",
                             json={"tipo_id": tipo_id, "cantidad": cantidad})

    # ---------- packs (Fase AT) ----------
    def get_receta_pack(self, product_id):
        """Receta del pack (lista de componentes con qty)."""
        return self._request("GET", f"/api/products/{int(product_id)}/receta")

    def set_receta_pack(self, product_id, componentes):
        """Fase AT: crea o reemplaza la receta. Solo admin."""
        return self._request("PUT", f"/api/products/{int(product_id)}/receta",
                             json={"componentes": componentes})

    def quitar_receta_pack(self, product_id):
        """Fase AT: elimina la receta del pack. Solo admin."""
        return self._request("DELETE", f"/api/products/{int(product_id)}/receta")

    def marcar_pack(self, product_id, es_pack=True):
        """Fase AT: marca (o desmarca) un producto como pack en la Caja 1."""
        return self._request("POST", f"/api/products/{int(product_id)}/pack", json={"es_pack": bool(es_pack)})

    def disponibilidad_pack(self, product_id):
        """Fase AT: packs armables y componentes limitantes."""
        return self._request("GET", f"/api/products/{int(product_id)}/disponibilidad")

    # ---------- etiquetas (Fase AU) ----------
    def datos_etiquetas(self, ids):
        """Datos frescos de la Caja 1 para generar el PDF en esta caja. Solo admin."""
        return self._request("POST", "/api/etiquetas/datos", json={"ids": list(ids)})

    def asignar_codigos_internos(self, ids):
        """Asigna códigos internos en la Caja 1; devuelve {id: código}."""
        body = self._request("POST", "/api/etiquetas/codigos-internos", json={"ids": list(ids)})
        return {int(k): v for k, v in body["codigos"].items()}

    # ---------- fiados (Fase Z: viven en la Caja 1) ----------
    def list_clientes_fiado(self, q="", solo_con_deuda=False):
        return self._request("GET", "/api/fiados/clientes",
                             params={"q": q or "", "deuda": "1" if solo_con_deuda else "0"})

    def create_cliente_fiado(self, nombre, telefono=None, notas=None):
        """Id del cliente nuevo. Lanza ValueError como el core si el nombre no sirve."""
        try:
            return self._request("POST", "/api/fiados/clientes",
                                 json={"nombre": nombre, "telefono": telefono, "notas": notas})["id"]
        except ApiError as exc:
            if exc.status in (400, 409):
                raise ValueError(str(exc)) from exc
            raise

    def update_cliente_fiado(self, cliente_id, nombre, telefono=None, notas=None):
        try:
            return self._request("PUT", f"/api/fiados/clientes/{int(cliente_id)}",
                                 json={"nombre": nombre, "telefono": telefono, "notas": notas})
        except ApiError as exc:
            if exc.status in (400, 409):
                raise ValueError(str(exc)) from exc
            raise

    def get_cliente_fiado(self, cliente_id):
        try:
            return self._request("GET", f"/api/fiados/clientes/{int(cliente_id)}/ficha")
        except ApiError as exc:
            if exc.status == 404:
                return None
            raise

    def historial_fiado(self, cliente_id):
        return self._request("GET", f"/api/fiados/clientes/{int(cliente_id)}")

    def registrar_abono(self, cliente_id, monto, medio):
        return self._request("POST", f"/api/fiados/clientes/{int(cliente_id)}/abonos",
                             json={"monto": int(monto), "medio": medio})["abono_id"]

    # ---------- turno propio de esta caja (Fase AR: vive en la Caja 1, ligado al id de esta caja) ----------
    def turno_actual(self):
        return self._request("GET", "/api/turno")["turno"]

    def abrir_turno(self, fondo):
        return self._request("POST", "/api/turno/abrir", json={"fondo": fondo})["id"]

    def cerrar_turno(self, contado=None, **datos):
        """datos: turno_id y por_enviar (0.2.12), ver turno_service.cerrar_turno_propio."""
        return self._request("POST", "/api/turno/cerrar", json={"contado": contado, **datos})

    # ---------- movimientos de caja (Fase AG: turno de quien opera en esta caja) ----------
    def list_movimientos_caja(self):
        return self._request("GET", "/api/caja/movimientos")

    def registrar_movimiento_caja(self, tipo, monto, motivo):
        return self._request("POST", "/api/caja/movimientos", json={"tipo": tipo, "monto": monto, "motivo": motivo})

    def anular_movimiento_caja(self, mov_id):
        return self._request("POST", f"/api/caja/movimientos/{int(mov_id)}/anular")

    # ---------- compras y kardex (Fase AD: viven en la Caja 1) ----------
    def list_proveedores(self, q="", incluir_inactivos=False):
        return self._request("GET", "/api/proveedores",
                             params={"q": q or "", "incluir_inactivos": 1 if incluir_inactivos else 0})

    def create_proveedor(self, nombre, rut=None, telefono=None, contacto=None, correo=None,
                         sitio_web=None, direccion=None, notas=None):
        return self._request("POST", "/api/proveedores", json={
            "nombre": nombre, "rut": rut, "telefono": telefono, "contacto": contacto,
            "correo": correo, "sitio_web": sitio_web, "direccion": direccion, "notas": notas})["id"]

    def get_proveedor(self, proveedor_id):
        return self._request("GET", f"/api/proveedores/{int(proveedor_id)}")

    def update_proveedor(self, proveedor_id, nombre, rut=None, telefono=None, contacto=None,
                         correo=None, sitio_web=None, direccion=None, notas=None, activo=True):
        return self._request("PUT", f"/api/proveedores/{int(proveedor_id)}", json={
            "nombre": nombre, "rut": rut, "telefono": telefono, "contacto": contacto,
            "correo": correo, "sitio_web": sitio_web, "direccion": direccion, "notas": notas,
            "activo": bool(activo)})

    def list_compras(self):
        return self._request("GET", "/api/compras")

    def registrar_compra(self, lineas, proveedor_id=None, documento=None):
        return self._request("POST", "/api/compras",
                             json={"lineas": lineas, "proveedor_id": proveedor_id, "documento": documento})

    def detalle_compra(self, compra_id):
        return self._request("GET", f"/api/compras/{int(compra_id)}")

    def anular_compra(self, compra_id):
        return self._request("POST", f"/api/compras/{int(compra_id)}/anular")

    def kardex(self, product_id):
        return self._request("GET", f"/api/products/{int(product_id)}/kardex")

    def ajustar_stock(self, product_id, delta, motivo):
        return self._request("POST", f"/api/products/{int(product_id)}/ajuste", json={"delta": delta, "motivo": motivo})

    def registrar_merma(self, product_id, qty, motivo):
        return self._request("POST", f"/api/products/{int(product_id)}/merma", json={"qty": qty, "motivo": motivo})

    # ---------- historial de turnos (Fase AI) ----------
    def list_turns(self, date_from, date_to):
        return self._request("GET", "/api/turnos", params={"from": date_from, "to": date_to})

    def detalle_turno(self, turno_id):
        return self._request("GET", f"/api/turnos/{int(turno_id)}")

    # ---------- reportes ----------
    def report_summary(self, date_from, date_to):
        return self._request("GET", "/api/reports/summary", params={"from": date_from, "to": date_to})

    def detalle_venta(self, sale_id):
        """Detalle de una venta para Reportes (0.2.13): solo admin, lo exige la Caja 1."""
        return self._request("GET", f"/api/sales/{int(sale_id)}/detalle")

    def report_sales(self, date_from, date_to):
        return self._request("GET", "/api/reports/sales", params={"from": date_from, "to": date_to})

    def report_devoluciones(self, date_from, date_to):
        return self._request("GET", "/api/reports/devoluciones", params={"from": date_from, "to": date_to})

    def report_borrados(self, date_from, date_to):
        return self._request("GET", "/api/reports/borrados", params={"from": date_from, "to": date_to})

    def report_horas_dias(self, date_from, date_to):
        return self._request("GET", "/api/reports/horas-dias", params={"from": date_from, "to": date_to})

    def report_top_products(self, date_from, date_to, limit=10):
        return self._request("GET", "/api/reports/top-products", params={"from": date_from, "to": date_to, "limit": limit})
