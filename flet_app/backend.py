"""Mi POS - Acceso a datos del POS, local o por API (Fase 5.1, multi-caja).

main.py llama siempre a este objeto (`backend`) en vez de a core/ directo:
- LocalBackend (standalone y server): usa los servicios de core/ con la base
  de esta maquina, exactamente como antes de esta fase.
- RemoteBackend (client): usa la API de la Caja 1 y NUNCA abre ni crea una
  base local (no llama a bootstrap ni a get_conn).

Mismos nombres que core: ts.list_open_tickets -> backend.list_open_tickets,
etc. Las diferencias estan en cobrar() y receipt(), que cubren las dos formas.
"""

import hashlib
import os

from core import borrados_service, limite_pin
from core import caja_service as caja
from core import category_service as cats
from core import compras_service as cs
from core import cola_ventas, copia_caja1
from core import config as core_config
from core import db_manager
from core import foto_service as fotos
from core import dte_service as dte
from core import envase_service as es
from core import etiquetas_service as etq
from core import fiado_service as fs
from core import product_backup_service as pbs
from core import product_service as ps
from core import report_service as rs
from core import sales_service as ss
from core import ticket_service as ts
from core import session, turno_service
from core import user_service as us
from flet_app import boletas as bol
from flet_app import respaldo_auto
from flet_app.api_client import ApiError, SinConexion  # noqa: F401  (re-export)
from flet_app.multicaja import ensure_caja_id, get_caja_settings
from flet_app.sin_caja1 import VentaSinCaja1


def carpeta_cache_fotos():
    """Fase AL: copia local de las fotos de la Caja 1 en una caja cliente (no tiene base propia)."""
    return os.path.join(core_config.USER_DATA_DIR, "fotos_cache")


def inventario_enabled(backend):
    """Fase AN: inventario segun la Caja 1 (en una caja cliente, de /api/config); activado por defecto."""
    if not getattr(backend, "is_remote", False):
        return core_config.inventario_enabled()
    try:
        return backend.config().get("inventario_enabled", True) is not False
    except (SinConexion, ApiError):
        return True


def propina_enabled(backend):
    """Propina segun la Caja 1 (en una caja cliente, de /api/config); apagada por defecto."""
    if not getattr(backend, "is_remote", False):
        return core_config.propina_enabled()
    try:
        return backend.config().get("propina_enabled", False) is True
    except (SinConexion, ApiError):
        return False


def contar_efectivo_cierre(backend):
    """0.2.15: conteo al cerrar segun la Caja 1 (en caja cliente, de /api/config o su copia); encendido por defecto."""
    if not getattr(backend, "is_remote", False):
        return core_config.contar_efectivo_cierre()
    try:
        return backend.config().get("contar_efectivo_cierre_enabled", True) is not False
    except (SinConexion, ApiError):
        return True


class LocalBackend:
    """Base local: standalone y Caja 1 (server)."""

    is_remote = False

    def start(self):
        db_manager.bootstrap()

    # productos
    list_products = staticmethod(ps.list_products)
    count_products = staticmethod(ps.count_products)
    list_low_stock_products = staticmethod(ps.list_low_stock_products)
    resumen_stock_bajo = staticmethod(ps.resumen_stock_bajo)
    list_categories = staticmethod(cats.list_categories)
    find_product_by_exact_code_or_name = staticmethod(ps.find_product_by_exact_code_or_name)
    get_product = staticmethod(ps.get_product)
    get_products = staticmethod(ps.get_products)
    shopping_list = staticmethod(ps.shopping_list)
    productos_frecuentes = staticmethod(ps.productos_frecuentes)

    def export_products_csv(self, path):
        # Caja 1 local: lee su propia base. En caja adicional lo arma la
        # Caja 1 por API (ApiClient.export_products_csv), sin base local.
        return pbs.export_products_csv(path)

    def importar_productos_preview(self, path):
        return pbs.analizar_importacion(pbs.leer_filas_importacion(path))

    def importar_productos_aplicar(self, path, progreso=None):
        return pbs.aplicar_importacion(pbs.leer_filas_importacion(path),
                                       progreso=progreso)

    # tickets y lineas
    list_open_tickets = staticmethod(ts.list_open_tickets)
    get_ticket = staticmethod(ts.get_ticket)
    create_ticket = staticmethod(ts.create_ticket)
    ticket_for_table = staticmethod(ts.ticket_for_table)
    tables_state = staticmethod(ts.tables_state)
    delete_ticket = staticmethod(ts.delete_ticket)
    set_pay_method = staticmethod(ts.set_pay_method)
    set_ticket_cliente = staticmethod(ts.set_ticket_cliente)
    list_items = staticmethod(ts.list_items)
    get_item = staticmethod(ts.get_item)
    add_item = staticmethod(ts.add_item)
    add_common_item = staticmethod(ts.add_common_item)
    update_item_qty = staticmethod(ts.update_item_qty)
    adjust_item_qty = staticmethod(ts.adjust_item_qty)
    remove_item = staticmethod(ts.remove_item)
    clear_ticket = staticmethod(ts.clear_ticket)
    rename_ticket = staticmethod(ts.rename_ticket)
    stock_warnings_for_ticket = staticmethod(ss.stock_warnings_for_ticket)
    report_summary = staticmethod(rs.summary)
    detalle_venta = staticmethod(rs.detalle_venta)
    report_sales = staticmethod(rs.list_sales)
    report_top_products = staticmethod(rs.top_products)
    report_devoluciones = staticmethod(rs.list_devoluciones)
    report_borrados = staticmethod(borrados_service.listar)

    # envases retornables (Fase AS): mismos nombres que RemoteBackend
    envases_de_ticket = staticmethod(ts.envases_de_ticket)
    set_envases_traidos = staticmethod(es.set_envases_traidos)
    devolucion_envase_a_ticket = staticmethod(es.devolucion_a_ticket)
    quitar_devolucion_envase = staticmethod(es.quitar_devolucion_de_ticket)
    devolucion_envase_sola = staticmethod(es.devolucion_sola)  # Caja 1 local: caja "Caja 1", caja_id NULL

    def listar_envase_tipos(self, solo_activos=False):
        return es.listar_tipos(solo_activos)

    def get_envase_tipo(self, tipo_id):
        return es.get_tipo(tipo_id)

    def asignar_envase_a_producto(self, product_id, tipo_id, cantidad=1):
        return es.asignar_envase_a_producto(product_id, tipo_id, cantidad)

    def report_envases(self, date_from, date_to):
        return es.resumen_por_tipo(date_from, date_to)

    # devoluciones (Fase AF)
    detalle_devolucion = staticmethod(ss.detalle_devolucion)

    def devolver_venta(self, sale_id, lineas, medio, motivo=None):
        dev = ss.devolver_venta(sale_id, lineas, medio, motivo)
        dte.tras_devolucion(sale_id)
        return dev

    # movimientos de caja (Fase AG)
    list_movimientos_caja = staticmethod(caja.list_movimientos)
    registrar_movimiento_caja = staticmethod(caja.registrar_movimiento)
    anular_movimiento_caja = staticmethod(caja.anular_movimiento)

    # turno propio de la Caja 1 local (Fase AR: misma forma que la API)
    def turno_actual(self):
        t = turno_service.get_open_turn(session.user_id(), "Caja 1")
        return {k: t[k] for k in ("id", "caja", "fondo_inicial", "abierto_en")} if t else None

    def abrir_turno(self, fondo):
        return turno_service.open_turn(session.exigir_sesion_de(None)["id"], "Caja 1", fondo)

    def cerrar_turno(self, contado=None):
        r = turno_service.cerrar_turno_propio(session.exigir_sesion_de(None)["id"], contado, "Caja 1")
        respaldo_auto.turno_cerrado()
        return r

    # historial de turnos (Fase AI)
    list_turns = staticmethod(turno_service.list_turns)
    detalle_turno = staticmethod(turno_service.detalle_turno)

    # compras y kardex (Fase AD)
    list_proveedores = staticmethod(cs.list_proveedores)
    create_proveedor = staticmethod(cs.create_proveedor)
    update_proveedor = staticmethod(cs.update_proveedor)
    get_proveedor = staticmethod(cs.get_proveedor)
    list_compras = staticmethod(cs.list_compras)
    registrar_compra = staticmethod(cs.registrar_compra)
    detalle_compra = staticmethod(cs.detalle_compra)
    anular_compra = staticmethod(cs.anular_compra)
    kardex = staticmethod(cs.kardex)
    ajustar_stock = staticmethod(cs.ajustar_stock)
    registrar_merma = staticmethod(cs.registrar_merma)

    # usuarios (Fase W)
    def list_users(self):
        return us.list_users(solo_activos=True)

    def login(self, nombre, pin="", crear=False, pin_admin=None):
        """Usuario o None. 0.2.17: mismo tope de intentos que en caja adicional (limite_pin.PinBloqueado)."""
        if crear:
            return us.crear_pin_cajero(nombre, pin, pin_admin)
        if not us.pide_pin(nombre):
            return us.authenticate(nombre, pin)
        try:
            return limite_pin.ingreso(nombre).comprobar(lambda: us.authenticate(nombre, pin), "")
        except limite_pin.PinBloqueado:
            raise
        except session.SinPermisoError:
            return None

    # fiados (Fase Z)
    list_clientes_fiado = staticmethod(fs.list_clientes)
    create_cliente_fiado = staticmethod(fs.create_cliente)
    update_cliente_fiado = staticmethod(fs.update_cliente)
    get_cliente_fiado = staticmethod(fs.get_cliente)
    historial_fiado = staticmethod(fs.historial)

    def registrar_abono(self, cliente_id, monto, medio):
        return fs.registrar_abono(cliente_id, monto, medio)

    def cobrar(self, ticket_id, method, expected_total=None, cliente_fiado_id=None, monto_efectivo=None,
               descuento_tipo=None, descuento_valor=None, descuento_motivo=None, pin_admin=None, seleccion=None,
               propina=None):
        sale_id, warnings = ss.cobrar_ticket(ticket_id, pay_method=method, expected_total=expected_total,
                                             cliente_fiado_id=cliente_fiado_id, monto_efectivo=monto_efectivo,
                                             descuento_tipo=descuento_tipo, descuento_valor=descuento_valor,
                                             descuento_motivo=descuento_motivo, pin_admin=pin_admin,
                                             seleccion=seleccion, propina=propina)
        db_manager.backup_diario_if_needed()
        dte.tras_cobro(sale_id)
        return sale_id, warnings

    def cobrar_por_monto(self, ticket_id, pagos, expected_total=None, descuento_tipo=None, descuento_valor=None,
                         descuento_motivo=None, pin_admin=None, propina=None):
        sale_id, warnings = ss.cobrar_por_monto(ticket_id, pagos, expected_total=expected_total,
                                                descuento_tipo=descuento_tipo, descuento_valor=descuento_valor,
                                                descuento_motivo=descuento_motivo, pin_admin=pin_admin, propina=propina)
        db_manager.backup_diario_if_needed()
        dte.tras_cobro(sale_id)
        return sale_id, warnings

    def annul_sale(self, sale_id):
        sale = ss.annul_sale(sale_id)
        dte.tras_anulacion(sale_id)
        return sale

    def receipt(self, sale_id, received=None):
        return bol.build_receipt(sale_id, received=received)

    def ping(self):
        return True

    # fotos (Fase AL)
    def set_foto(self, product_id, data):
        return fotos.set_foto(product_id, data)

    quitar_foto = staticmethod(fotos.quitar_foto)
    foto = staticmethod(fotos.leer)

    # packs (Fase AT)
    def get_receta_pack(self, product_id):
        return ps.receta_de_pack(product_id)

    def set_receta_pack(self, product_id, componentes):
        ps.crear_receta_pack(product_id, componentes)
        return {"ok": True}

    def quitar_receta_pack(self, product_id):
        ps.quitar_receta_pack(product_id)
        return {"ok": True}

    def disponibilidad_pack(self, product_id):
        disp, faltantes = ps.disponibilidad_pack(product_id)
        return {"disponibilidad": disp, "faltantes": faltantes}

    def marcar_pack(self, product_id, es_pack=True):
        ps.marcar_pack(product_id, es_pack)
        return {"ok": True}


    # etiquetas (Fase AU): mismos nombres que RemoteBackend
    def datos_etiquetas(self, ids):
        return etq.datos_etiquetas(ids)

    def asignar_codigos_internos(self, ids):
        return etq.asignar_codigos_internos(ids)


class RemoteBackend(VentaSinCaja1):
    """Caja cliente: todo por la API de la Caja 1. Sin base local; si no responde, flet_app/sin_caja1.py."""

    is_remote = True

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._fotos_sin_archivo = set()

    def foto(self, h):
        """Fase AL: bytes de la foto desde la cache local; si falta, se baja de la Caja 1 una sola vez.
        Sin red, sin foto en la Caja 1 o con datos que no calzan con el hash: None (tarjeta sin foto)."""
        if not fotos.es_hash(h):
            return None
        p = fotos.ruta(h, carpeta_cache_fotos())
        if p:
            with open(p, "rb") as f:
                return f.read()
        if h in self._fotos_sin_archivo:
            return None
        try:
            data = self.descargar_foto(h)
        except ApiError:
            self._fotos_sin_archivo.add(h)  # no esta en la Caja 1: no preguntar en cada tecla
            return None
        except (SinConexion, ValueError):
            return None
        if hashlib.sha256(data).hexdigest() != h:
            return None
        try:
            fotos.escribir_atomico(os.path.join(carpeta_cache_fotos(), h + ".jpg"), data)
        except OSError:
            pass  # sin cache igual se muestra; se vuelve a bajar la proxima vez
        return data

    def set_foto(self, product_id, data):
        h = super().set_foto(product_id, data)
        self._fotos_sin_archivo.discard(h)
        return h

    def receipt(self, sale_id, received=None):
        """Datos de la venta que devuelve el servidor; el recibido y vuelto se calculan aqui
        (no se guardan en la base) y la impresion sigue siendo local a esta caja."""
        if isinstance(sale_id, str):  # cobrada sin conexion: todo esta en esta caja
            return bol.receipt_sin_caja1(cola_ventas.get(sale_id)["venta"], copia_caja1.config(), received)
        data = super().receipt(sale_id)
        if data.get("pay_method") == "efectivo" and received is not None and int(received) >= int(data["total"]):
            data["received"] = int(received)
            data["change"] = int(received) - int(data["total"])
        return data


def make_backend(settings=None, session=None):
    """Backend segun el modo de config.json."""
    settings = settings or get_caja_settings()
    if settings["mode"] == "client":
        return RemoteBackend(settings["server_url"], session, settings.get("api_token", ""),
                             caja_id=ensure_caja_id(), caja_nombre=settings.get("caja_name", ""))
    return LocalBackend()
