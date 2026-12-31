"""Mi POS - Fase 1.1 en Flet: POS con base de datos real.

Reutiliza core/ sin modificarlo (product_service, ticket_service,
sales_service, config, db_manager). No toca la app Qt (main.py, ui/).

Reglas que este archivo cumple:
- Busqueda: exacto primero (find_product_by_exact_code_or_name); sin
  exacto, 1 candidato -> se agrega; mas de 1 -> lista para elegir (nunca
  el primero automatico); 0 -> "No encontrado: <texto>". "Producto comun"
  nunca se agrega por busqueda ni aparece en la grilla.
- Limpiar ticket, borrar una linea (X o "-" con cantidad 1) y eliminar
  ticket siempre piden confirmacion.
- Medios de pago con los mismos valores que Qt (ui/charge_dialog.py):
  efectivo, credito, debito, transferencia. Solo efectivo pide monto y
  calcula vuelto.
- Foco: tras agregar (busqueda, candidato o grilla) y al cerrarse
  cualquier dialogo, el foco vuelve al buscador (await focus()).
- Flet 1.1.2: ft.run(main), ft.FilledButton, ft.Icons, ft.Colors. No
  existen page.dialog ni page.snack_bar: los dialogos van en page.overlay
  y se quitan de ahi en on_dismiss (Flutter lo avisa al terminar de
  cerrarse). focus() es asincrono: se usa con await en handlers async.
  border_color esta deprecado: se usa border=OutlineInputBorder(...).
- Fase 2: la barra lateral cambia entre POS y Productos
  (flet_app/productos_view.py); al volver al POS la grilla se actualiza.
- La grilla de productos solo aparece al escribir en el buscador (con
  muchos productos llenaria la pantalla) y se esconde al agregar.
"""

import asyncio
import os
import re
import sys
import threading
import time
import types
import webbrowser
from datetime import date, datetime

import flet as ft

# Reutilizar core/ del repo (el padre de flet_app/).
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import actualizacion, cola_ventas, copia_caja1, db_manager, registro_errores, respaldo_externo  # noqa: E402
from core import config as core_config  # noqa: E402
from core import dte_service as core_dte  # noqa: E402
from core import licencia as core_licencia  # noqa: E402
from core import session as core_session  # noqa: E402
from core import sales_service as core_sales  # noqa: E402  (validar_mixto: logica pura, sin base)
from flet_app import copia_auto, turnos_view  # noqa: E402
from flet_app import arranque, ayuda, primer_inicio, sonido, usuarios_view  # noqa: E402
from core import version  # noqa: E402
from core.ticket_service import MAX_NOMBRE  # noqa: E402
from core.utils_format import fmt_money, parse_money  # noqa: E402
from core.venta_peso import (  # noqa: E402
    PASO_GRAMOS, PESO, UNIDAD, fmt_linea, fmt_precio, fmt_qty, parse_peso, resumen_cantidades, total_parcial,
    total_peso,
)
from flet_app import boletas as bol  # noqa: E402
from flet_app.api_client import ApiError, RespuestaPerdida, SinConexion  # noqa: E402
from flet_app.backend import LocalBackend, make_backend  # noqa: E402
from flet_app import acerca, envio_ventas, respaldo_auto, sin_caja1, version_auto  # noqa: E402
from flet_app.backend import inventario_enabled as backend_inventario_enabled  # noqa: E402
from flet_app.backend import propina_enabled as backend_propina_enabled  # noqa: E402
from flet_app.intencion import Intencion  # noqa: E402
from flet_app.multicaja import ensure_api_token, get_caja_settings  # noqa: E402
from flet_app import productos_view as productos_view_module  # noqa: E402
from flet_app.productos_view import ProductosView, foto_img  # noqa: E402
from flet_app.reportes_view import ReportesView, VentasHoy  # noqa: E402
from flet_app.config_view import ConfigView
from flet_app.envases_view import MOSTRAR_ENVASES  # noqa: E402
from flet_app.fiados_view import ClientesView  # noqa: E402
from flet_app.pagos_view import METODOS_COBRO, SelectorPagos  # noqa: E402
from flet_app.mesas_view import MesasView, mesa_ocupada, hace_cuanto  # noqa: E402
from flet_app.compras_view import ComprasView  # noqa: E402
from flet_app.theme import THEMES, get_theme  # noqa: E402

# Paleta activa. Arranca con el tema de config.json (por defecto lila) y
# se reasigna en apply_palette() cuando el usuario cambia de tema. Todas
# las vistas leen estas constantes al construir sus controles.
TEXT = PRIMARY = PRIMARY_TEXT = WHITE = MUTED = BORDER = SURFACE2 = ERROR = ICON = None
WARN_BG = WARN_TEXT = WARN_BADGE = DISABLED_BG = DISABLED_TEXT = BG = None
# Montos en monoespaciada, como la maqueta (Consolas viene con Windows).
MONO = "Consolas"


def apply_palette(theme_name):
    """Carga el tema por nombre en las constantes de color de este modulo.

    Lila conserva los valores de la maqueta aprobada (PRIMARY #6c3483 etc.).
    """
    global TEXT, PRIMARY, PRIMARY_TEXT, BG, WHITE, SURFACE2, BORDER, MUTED, ICON, ERROR
    global WARN_BG, WARN_TEXT, WARN_BADGE, DISABLED_BG, DISABLED_TEXT
    t = get_theme(theme_name)
    TEXT = t["text"]
    PRIMARY = t["primary"]
    PRIMARY_TEXT = t["primary_text"]
    BG = t["background"]
    WHITE = t["surface"]
    SURFACE2 = t["surface2"]
    BORDER = t["border"]
    MUTED = t["secondary"]
    ICON = t["icon"]
    ERROR = t["danger"]
    WARN_BG = t["warn_bg"]
    WARN_TEXT = t["warn_text"]
    WARN_BADGE = t["warn_badge"]
    DISABLED_BG = t["disabled_bg"]
    DISABLED_TEXT = t["disabled_text"]
    # ProductosView lee sus colores de constantes de su modulo.
    for k, v in (("TEXT", TEXT), ("PRIMARY", PRIMARY), ("PRIMARY_TEXT", PRIMARY_TEXT),
                 ("WHITE", WHITE), ("MUTED", MUTED), ("ERROR", ERROR), ("WARN_BG", WARN_BG),
                 ("WARN_TEXT", WARN_TEXT), ("SURFACE2", SURFACE2), ("BORDER", BORDER)):
        setattr(productos_view_module, k, v)
    return t


def _saved_theme():
    """Tema guardado en config.json, o lila si el archivo no lo trae.

    core.config.load_config() rellena con DEFAULT_CONFIG (theme "neutro"),
    asi que aqui se lee el archivo crudo: la app Flet arranca en lila.
    """
    import json

    try:
        with open(core_config.CONFIG_PATH, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return "lila"
    name = raw.get("theme") if isinstance(raw, dict) else None
    return name if name in THEMES else "lila"


apply_palette("lila")

COMMON_PRODUCT_NAME = "Producto común"
TIP_BUSQUEDA = ("Escribe el nombre o escanea el código de barras. "
                "Si el producto tiene código corto, escribe # y el código. "
                "Para vender algo que no está en el catálogo, escribe 0 y Enter: "
                "se abre Producto común.")
GRID_LIMIT = 12
FOTO_ALTO = 96  # Fase AL: alto de la foto en la tarjeta del POS

# Acceso a datos del POS. Por defecto es la base local (standalone / Caja 1) y
# main() lo cambia a la API de la Caja 1 en modo cliente. Las funciones de
# logica pura de abajo lo leen de aqui.
backend = LocalBackend()

# Mismos valores internos que la app Qt (ui/charge_dialog.py).
PAY_METHODS = [
    ("efectivo", "Efectivo"),
    ("credito", "Tarjeta de crédito"),
    ("debito", "Tarjeta de débito"),
    ("transferencia", "Transferencia"),
    ("fiado", "Fiado"),
    ("mixto", "Mixto (efectivo + tarjeta)"),
]


# ---------- Logica pura (sin UI, se prueba en tests/test_flet_logic.py) ----------
def parse_price(txt):
    """'$10.500', '10.500', '10,500' -> 10500; vacio o invalido -> 0."""
    return parse_money(txt) or 0


def get_next_ticket_number(prefix="Ticket"):
    """Numero libre mas bajo entre los tickets abiertos con ese prefijo.

    Si existen "Ticket 1" y "Ticket 3", devuelve 2. Si no hay tickets,
    devuelve 1. Solo cuentan los nombres "<prefijo> N".
    """
    taken = set()
    head = f"{prefix} "
    for t in backend.list_open_tickets():
        name = (t.get("name") or "").strip()
        if name.startswith(head):
            try:
                taken.add(int(name.replace(head, "", 1)))
            except ValueError:
                continue
    n = 1
    while n in taken:
        n += 1
    return n


DOBLE_CLIC_S = 0.5
_ahora_clic = time.monotonic


def es_nombre_automatico(nombre):
    return re.fullmatch(r"(Ticket|Mesa) \d+", nombre or "") is not None


def new_ticket_name():
    """Nombre del ticket nuevo: "Ticket N" o "Mesa N" segun config.json."""
    prefix = core_config.load_config().get("ticket_prefix")
    if prefix not in ("Ticket", "Mesa"):
        prefix = "Ticket"
    return f"{prefix} {get_next_ticket_number(prefix)}"


def is_common_product(product):
    # Sin tildes ni mayúsculas, igual que en etiquetas: «Producto comun»
    # también es el común y no se consulta ni se agrega por búsqueda.
    return db_manager.sin_tildes((product.get("name") or "").strip()) == db_manager.sin_tildes(COMMON_PRODUCT_NAME)


def find_product(query):
    """Resuelve el texto del buscador.

    Devuelve ("empty", None), ("one", producto), ("many", [productos]) o
    ("none", None). "Producto común" se trata como no encontrado. Con varios
    devuelve la lista ordenada por relevancia: Enter agrega el destacado,
    nunca se abre una ventana con solo dos candidatos.
    """
    q = (query or "").strip()
    if not q:
        return "empty", None
    if q.startswith("#"):
        codigo = q[1:].strip()
        if not codigo:
            return "none", None
        exact = backend.find_product_by_exact_code_or_name(codigo)
        if exact is not None and not is_common_product(exact) and codigo.casefold() in (
                (exact.get("codigo_corto") or "").strip().casefold(),
                (exact.get("barcode") or "").strip().casefold()):
            return "one", exact
        return "none", None
    exact = backend.find_product_by_exact_code_or_name(q)
    if exact is not None and not is_common_product(exact):
        return "one", exact
    cand, total = search_grid_products(q)
    if total == 1 and cand:
        return "one", cand[0]
    if total > 1:
        return "many", cand
    return "none", None


def search_grid_products(query, limit=GRID_LIMIT):
    """Productos que calzan: (los que se muestran, cuántos son), en una consulta.

    Misma búsqueda y orden en POS y Consultar precio; Producto común nunca
    aparece. En caja adicional es una sola petición a la Caja 1.
    """
    q = (query or "").strip()
    if not q:
        return [], 0
    buscar = getattr(backend, "buscar_productos", None)
    if buscar is not None:
        return buscar(q, limit=limit, excluir_comun=True)
    if q.startswith("#"):
        kind, result = find_product(q)
        return ([result], 1) if kind == "one" else ([], 0)
    matches = backend.list_products(q, limit=limit, excluir_comun=True)
    total = backend.count_products(q, excluir_comun=True)
    return matches, total


CONSULTA_LIMITE = 8


def consultar_precio_buscar(query, limit=CONSULTA_LIMITE):
    """«Consultar precio»: misma búsqueda del POS, solo lectura."""
    return search_grid_products(query, limit=limit)


def consultar_precio_detalle(product, inventario=True):
    """Lo que muestra la consulta de un producto, ya formateado. Solo lectura."""
    modo = product.get("sale_mode") or UNIDAD
    codigo = (product.get("barcode") or "").strip()
    corto = (product.get("codigo_corto") or "").strip().upper()
    con_stock = (inventario and not product.get("es_pack")
                 and product.get("lleva_inventario", True))
    stock = None
    if con_stock:
        aprox = "aprox. " if product.get("stock_estimado") else ""
        stock = f"Stock {aprox}{fmt_qty(int(product.get('stock') or 0), modo)}"
    return {
        "nombre": product.get("name") or "",
        "precio": fmt_precio(product.get("sale_price") or 0, modo),
        "codigo": codigo or None,
        "codigo_corto": corto or None,
        "categoria": (product.get("category_name") or "").strip() or None,
        "stock": stock,
        "pack": bool(product.get("es_pack")),
        "granel": modo == PESO,
    }

class LectorRafaga:
    """Detecta la pistola lectora: ráfaga de caracteres + Enter.

    Sofia: el código se veía medio segundo en el buscador. Cuando los
    caracteres llegan en ráfaga (intervalo muy corto), se acumulan en un
    buffer y el campo se limpia al tiro para que el código no se pinte;
    al Enter se agrega directo al ticket. Escribir a mano (intervalos
    normales) busca como siempre.
    """

    INTERVALO_RAFAGA = 0.035   # s entre caracteres de la pistola
    MIN_RAFAGA = 4             # caracteres seguidos en ráfaga para ocultar

    def __init__(self):
        self.buffer = ""
        self._ultimo_t = None
        self._ultimo_valor = ""
        self._seguidos = 0
        self.ocultando = False

    def feed(self, valor, t):
        """Procesa un on_change. Devuelve "buscar" (tipeo manual) u
        "ocultar" (ráfaga: limpiar el campo, el código va en el buffer)."""
        valor = valor or ""
        if self.ocultando:
            # El campo se limpió: lo nuevo que llega es continuación del código.
            if valor:
                self.buffer += valor
            self._ultimo_t = t
            return "ocultar"
        intervalo = None if self._ultimo_t is None else t - self._ultimo_t
        crece = len(valor) > len(self._ultimo_valor)
        if crece and intervalo is not None and intervalo <= self.INTERVALO_RAFAGA:
            self._seguidos += 1
        else:
            self._seguidos = 0
        self._ultimo_t = t
        self._ultimo_valor = valor
        if self._seguidos >= self.MIN_RAFAGA and len(valor) >= self.MIN_RAFAGA:
            self.buffer = valor
            self.ocultando = True
            return "ocultar"
        return "buscar"

    def tomar_codigo(self, valor_campo):
        """Al Enter: el código completo (buffer + lo que quede en el campo)."""
        codigo = (self.buffer + (valor_campo or "")).strip() if self.ocultando \
            else (valor_campo or "").strip()
        self.buffer = ""
        self.ocultando = False
        self._seguidos = 0
        self._ultimo_valor = ""
        self._ultimo_t = None
        return codigo


NETO_NEGATIVO_MSG = ("La devolución de envases supera la compra: solo se paga en efectivo al cliente. "
                     "Fiado, tarjeta y dividir quedan bloqueados.")


def items_total(items):
    """Total del ticket calculado en memoria (no toca updated_at)."""
    return sum(int(i["line_total"]) for i in items)


def low_stock_remaining(product, items):
    """Stock que quedaria tras vender lo que hay en el ticket, si queda en
    o bajo el minimo (como Qt _maybe_alert_low_stock). Si no, None."""
    if (is_common_product(product) or product.get("es_pack")
            or not product.get("lleva_inventario", True)):
        return None  # pack sin stock propio / sin inventario: no avisa
    stock = int(product.get("stock") or 0)
    min_stock = int(product.get("min_stock") or 0)
    in_ticket = sum(int(i["qty"]) for i in items if i["product_id"] == product["id"])
    remaining = stock - in_ticket
    if remaining <= 0:
        return remaining  # stock en cero: aviso suave, la venta no se bloquea
    return remaining if min_stock > 0 and remaining <= min_stock else None


def low_stock_messages(products, items):
    """Avisos vigentes para el ticket actual, recalculados desde sus lineas.

    Se usa en cada refresco del POS: agregar, editar, subir/bajar cantidad o
    quitar una linea actualiza o retira el aviso, tambien en productos por peso.
    """
    messages = []
    for product in products:
        if not product:
            continue
        remaining = low_stock_remaining(product, items)
        if remaining is not None:
            messages.append(low_stock_message(product, remaining))
    return messages


def es_por_peso(product_or_item):
    """Fase AE: el producto (o la linea) se vende por peso."""
    return (product_or_item or {}).get("sale_mode") == PESO


def peso_preview(texto, precio_kilo):
    """Dialogo de peso: (gramos | None, mensaje).

    Acepta gramos (350) o kilos (0,350 / 0.350). Con un peso valido el mensaje es
    '0,350 kg × $9.990/kg = $3.497'; sin peso, vacio; si no se entiende o no es
    mayor que cero, el motivo y gramos None (no se puede confirmar).
    """
    try:
        gramos = parse_peso(texto)
    except ValueError as exc:
        return None, str(exc)
    if gramos is None:
        return None, ""
    if gramos <= 0:
        return None, "El peso debe ser mayor que cero."
    return gramos, f"{fmt_linea(gramos, precio_kilo, PESO)} = {fmt_money(total_peso(gramos, precio_kilo))}"


def monto_peso_preview(texto, precio_kilo):
    """«$1.000 de pan»: (gramos, monto, mensaje) o (None, None, motivo).

    Gramos equivalentes al monto según precio por kilo; la línea guarda el
    monto exacto pedido y el stock descuenta esos gramos.
    """
    limpio = (texto or "").replace("$", "").strip()
    if re.fullmatch(r"0\d+|\d+[.,]\d{1,2}|0[.,]\d+", limpio):  # «0,350» se leeria como $350
        return None, None, "Eso parece un peso. Toca «Por peso», o escribe el monto, por ejemplo 1000."
    monto = parse_money(texto)
    if monto is None:
        return None, None, "" if not (texto or "").strip() else "Escribe el monto, por ejemplo 1000."
    if monto <= 0:
        return None, None, "El monto debe ser mayor que cero."
    if not precio_kilo:
        return None, None, "Este producto no tiene precio por kilo."
    gramos = max(1, round(monto * 1000 / precio_kilo))
    return gramos, monto, (f"{fmt_money(monto)} ≈ {fmt_qty(gramos, PESO)} "
                           f"a {fmt_precio(precio_kilo, PESO)}")


def warning_detail(w):
    """Un aviso de stock del cobro. Fase AT: en un pack nombra el componente que falta."""
    if w.get("faltantes"):
        falta = ", ".join(f'{f["nombre"]} (hay {fmt_qty(f["stock"], f.get("sale_mode") or UNIDAD)}, '
                          f'necesita {fmt_qty(f["necesario"], f.get("sale_mode") or UNIDAD)})'
                          for f in w["faltantes"])
        return f'{w["product_name"]}: falta {falta}'
    return f'{w["product_name"]} (quedaría en {fmt_qty(w["stock_resultante"], w.get("sale_mode") or UNIDAD)})'


def low_stock_message(product, remaining):
    """Aviso de stock bajo, en kg si el producto es por peso."""
    modo = product.get("sale_mode") or UNIDAD
    minimo = int(product.get("min_stock") or 0)
    # 0.2.23: aviso breve de una linea, flotante sobre el ticket: no
    # empuja nada ni bloquea la venta.
    if remaining <= 0 and minimo <= 0:
        return f'Sin stock: "{product["name"]}" (se vende igual)'
    return f'Stock bajo: "{product["name"]}" quedaría con {fmt_qty(remaining, modo)}'


def hoy_label(total, tickets):
    """Resumen del dia: 'Hoy: $8.277 · 1 venta' / '· 3 ventas'."""
    n = int(tickets or 0)
    return f"Hoy: {fmt_money(total)} · {n} {'venta' if n == 1 else 'ventas'}"


def mesa_sin_uso(t):
    """Ticket de una mesa que solo se toco: sin nada adentro (una Caja 1 anterior no manda `vacio`)."""
    return bool(t.get("table_name") and t.get("vacio"))


def cash_status(total, text):
    """Estado del pago en efectivo: (puede_confirmar, mensaje).

    0.2.13 (Sofia): el monto recibido es opcional. Vacio = pagaron el
    minimo, o sea el total justo, vuelto $0. Con monto escrito se calcula
    el vuelto como siempre, y si es menor que el total bloquea.
    """
    if not (text or "").strip():
        return True, f"Vuelto: {fmt_money(0)}"
    received = parse_price(text)
    if received >= total:
        return True, f"Vuelto: {fmt_money(received - total)}"
    return False, f"Faltan {fmt_money(total - received)}."


def descuento_preview(subtotal, tipo, texto):
    """Fase AH: (descuento | None, mensaje) del dialogo de cobro. tipo '' = sin descuento (0).
    `subtotal` SIEMPRE es productos (sin envases): el descuento ataca solo a los productos.
    El servicio vuelve a calcularlo sobre el subtotal real; esto es solo la vista previa."""
    if not tipo:
        return 0, ""
    t = (texto or "").strip().rstrip("%").strip()
    if not t:
        return None, ""
    if tipo == "porcentaje":
        if not t.isdigit():
            return None, "El porcentaje debe ser un número entero."
        valor = int(t)
    else:
        valor = parse_price(t)
    try:
        return core_sales.calcular_descuento(subtotal, tipo, valor), ""
    except ValueError as exc:
        return None, str(exc)


def env_neto_cobro(items, envases, seleccion=None):
    """Fase AS: neto de envases (depositos - devoluciones) de lo que se cobra.
    Ticket entero: el neto del ticket. Subcuenta: el deposito de sus lineas; si se lleva todo
    el ticket, tambien sus devoluciones (mismo criterio que core.sales_service.cobrar_ticket)."""
    if seleccion is None:
        return int(envases["neto"])
    pedido = {s["item_id"]: int(s["qty"]) for s in seleccion}
    todo = all(pedido.get(i["id"], 0) >= int(i["qty"]) for i in items)
    dep = deposito_seleccion(envases["lineas"], seleccion)
    return dep - int(envases["devoluciones"]) if todo else dep


def totales_cobro(subtotal_productos, descuento, env_neto):
    """Fase AS: una sola fuente para la pantalla de cobro.
    Devuelve (neto_productos, neto_total) con la misma formula del nucleo:
        neto_productos = productos - descuento
        neto_total     = productos - descuento + depositos - devoluciones_envase
    El descuento es solo sobre los productos; los envases nunca entran en la base del descuento."""
    neto_productos = int(subtotal_productos) - int(descuento or 0)
    neto_total = neto_productos + int(env_neto or 0)
    return neto_productos, neto_total


def atajo_accion(key, dialogo_abierto=False, vista="pos", cobrando=False, hay_resultados=False):
    """Atajos de caja: F2 buscar, F3 Productos, F6 consultar precio, F12 cobrar (F4 tambien, de
    antes), Suprimir quita la linea marcada, Escape cierra el dialogo. `cobrando`: la ventana de
    Cobrar tiene los suyos. Con otro dialogo abierto solo Escape actua; las demas teclas escriben normal."""
    k = str(key or "").strip().lower()
    if cobrando:
        return {"f1": "cobrar_imprimir", "f2": "cobrar_sin_imprimir",
                "escape": "cancelar_cobro", "esc": "cancelar_cobro"}.get(k)
    if k in ("escape", "esc"):
        return "cerrar_dialogo" if dialogo_abierto else None
    if dialogo_abierto:
        return None
    if k == "f3":
        return "productos"
    if vista != "pos":
        return None
    if k == "f2":
        return "buscar"
    if k == "f6":
        return "consultar_precio"
    if k in ("f12", "f4"):
        return "cobrar"
    if k == "delete":
        return "quitar_linea"
    if hay_resultados and k in ("arrowdown", "arrow down", "down"):
        return "resultado_siguiente"
    if hay_resultados and k in ("arrowup", "arrow up", "up"):
        return "resultado_anterior"
    return None


def propina_sugerida(neto_productos):
    """10% sugerido, redondeado a la decena; editable y puede quedar en $0."""
    neto = max(0, int(neto_productos or 0))
    return int(round(neto * 0.10 / 10.0)) * 10


def deposito_seleccion(lineas, seleccion):
    """Fase AS: depósito que se cobra en una subcuenta (dividir por consumo).

    Mismo criterio que core.sales_service._envases_cobro: por línea, los envases que corresponden a
    la cantidad cobrada menos los traídos que alcanzan a cubrirla. Las devoluciones del ticket
    quedan en el resto, así que no entran aquí.
    """
    por_item = {l["item_id"]: l for l in lineas}
    total = 0
    for s in seleccion:
        l = por_item.get(s["item_id"])
        if not l:
            continue
        corresponden = int(s["qty"]) * int(l["por_unidad"])
        total += max(0, corresponden - int(l["traidos"])) * int(l["deposito_unitario"])
    return total


def cobro_preview(neto, method):
    """(redondeo, a_pagar) que vera la cajera. Solo el efectivo puro se redondea, legal
    siempre; el servicio lo vuelve a calcular dentro del cobro."""
    redondeo = core_sales.redondeo_efectivo(neto) if method == "efectivo" else 0
    return redondeo, neto + redondeo


def consumo_preview(items, textos):
    """Fase AM, dividir por consumo: (seleccion | None, subtotal, mensaje).

    textos[i] es lo que se lleva esa persona de items[i]: unidades, o gramos/kilos si la linea
    es por peso. Vacio = nada. Nunca mas de lo que hay en la cuenta (el servicio lo revalida)."""
    seleccion, subtotal = [], 0
    for item, texto in zip(items, textos):
        t = (texto or "").strip()
        if not t:
            continue
        nombre, modo = item["product_name"], item.get("sale_mode") or UNIDAD
        if modo == PESO:
            try:
                qty = parse_peso(t)
            except ValueError as exc:
                return None, 0, f"{nombre}: {exc}"
        else:
            qty = int(t) if t.isdigit() else None
        if not qty or qty <= 0:
            return None, 0, f"{nombre}: la cantidad debe ser mayor que cero."
        if qty > int(item["qty"]):
            return None, 0, f"De «{nombre}» quedan {fmt_qty(item['qty'], modo)} en la cuenta."
        seleccion.append({"item_id": item["id"], "qty": qty})
        subtotal += total_parcial(qty, item)
    if not seleccion:
        return None, 0, "Marca lo que paga esta persona."
    return seleccion, subtotal, f"Subcuenta: {fmt_money(subtotal)}"


def monto_preview(neto, filas):
    """Fase AM, dividir por monto: (pagos | None, mensaje, redondeo). filas = [(medio, texto)].
    Bloquea mientras la suma no sea exacta al neto y dice cuanto falta o sobra."""
    pagos = [{"medio": m, "monto": parse_price(t)} for m, t in filas]
    suma = sum(p["monto"] for p in pagos)
    if suma != neto:
        return None, (f"Faltan {fmt_money(neto - suma)}." if suma < neto
                      else f"Sobran {fmt_money(suma - neto)}."), 0
    try:
        validos = core_sales.validar_pagos(neto, pagos)
    except ValueError as exc:
        return None, str(exc), 0
    redondeo = core_sales.redondeo_por_monto(validos)
    msg = f"Cuadra: {fmt_money(neto)}."
    if redondeo:
        msg += (f" Redondeo {'+' if redondeo > 0 else ''}{fmt_money(redondeo)}: el último paga "
                f"{fmt_money(validos[-1][1] + redondeo)} · Total {fmt_money(neto + redondeo)}")
    return pagos, msg, redondeo


def charge_summary(sale_id, method, change, warnings):
    """Aviso final: 'Venta N cobrada. Vuelto: $800. Stock negativo: P1'."""
    if isinstance(sale_id, str):  # sin conexion: todavia no tiene numero
        parts = ["Venta cobrada y guardada en esta caja. Se envía sola a la Caja 1 cuando vuelva la conexión."]
    else:
        parts = [f"Venta {sale_id} fiada." if method == "fiado" else f"Venta {sale_id} cobrada."]
    if method == "efectivo":
        parts.append(f"Vuelto: {fmt_money(change)}.")
    if warnings:
        parts.append("Stock negativo: " + ", ".join(w["product_name"] for w in warnings))
    return " ".join(parts)


def _state_style(bg, fg, radius=12):
    """Boton con colores distintos cuando esta deshabilitado."""
    return ft.ButtonStyle(
        shape=ft.RoundedRectangleBorder(radius=radius),
        bgcolor={ft.ControlState.DISABLED: DISABLED_BG, ft.ControlState.DEFAULT: bg},
        color={ft.ControlState.DISABLED: DISABLED_TEXT, ft.ControlState.DEFAULT: fg},
    )


def _outline(color=PRIMARY):
    return ft.OutlineInputBorder(side=ft.BorderSide(width=1, color=color))


def _card(content, padding=16, **kwargs):
    """Tarjeta de la maqueta: blanca, borde de 1px, radio 14, sombra suave."""
    return ft.Container(
        content=content,
        bgcolor=WHITE,
        border=ft.Border.all(1, BORDER),
        border_radius=14,
        padding=padding,
        shadow=ft.BoxShadow(blur_radius=10, spread_radius=0, color="#140f1e2d", offset=ft.Offset(0, 2)),
        **kwargs,
    )


def _qty_style():
    """Botones - / + chicos con borde, como la maqueta."""
    return ft.ButtonStyle(
        shape=ft.RoundedRectangleBorder(radius=8),
        side=ft.BorderSide(width=1, color=BORDER),
        bgcolor=SURFACE2,
        padding=4,
    )


def _caps(text):
    """Etiqueta chica en mayusculas atenuada ("TOTAL A COBRAR")."""
    return ft.Text(text.upper(), size=11, weight=ft.FontWeight.W_800, color=MUTED)


def start_copia_if_needed():
    """Caja adicional: mantiene al dia la copia de productos y envia solas las ventas hechas sin conexion
    (0.2.12). En la Caja 1 no hace nada."""
    if backend.is_remote:
        copia_auto.iniciar(lambda: backend)
        envio_ventas.iniciar(lambda: backend)
        backend.al_vender = envio_ventas.despertar


def start_respaldo_externo_if_needed(al_cambiar):
    """0.2.16: solo la Caja 1 respalda; una caja adicional no tiene base propia."""
    if not backend.is_remote:
        respaldo_auto.iniciar(al_cambiar)


def start_version_if_needed(al_cambiar):
    """En todas las cajas, cada una mira una sola vez al abrir si hay una version nueva."""
    version_auto.iniciar(al_cambiar)


# ---------- Servidor de la Caja 1 ----------
_api_thread = None


def start_api_server_if_needed(settings=None):
    """En modo "server" levanta la API en un hilo propio (una sola vez por proceso).

    Devuelve True si la API quedo corriendo. En standalone y client no hace nada.
    Reconstruir la UI por cambio de tema vuelve a llamar a main(): el hilo no se duplica.
    """
    global _api_thread
    settings = settings or get_caja_settings()
    if settings["mode"] != "server":
        return False
    # Antes del hilo: asi la clave ya existe cuando se arma Configuracion y se
    # puede copiar a las cajas adicionales (el hilo tambien la garantiza).
    ensure_api_token()
    if _api_thread is not None and _api_thread.is_alive():
        return True
    import threading

    from flet_app import api_server

    def _run():
        try:
            # La base ya la preparo main() con backend.start(): no se repite aqui.
            api_server.run(port=settings["api_port"], bootstrap=False)
        except OSError as exc:  # puerto ocupado u otra Caja 1 ya corriendo
            registro_errores.registrar("Iniciar el servidor de la Caja 1", exc)

    _api_thread = threading.Thread(target=_run, name="mipos-api", daemon=True)
    _api_thread.start()
    return True


# Como se llama cada pantalla en el registro de errores.
TABS_REGISTRO = {"pos": "POS", "mesas": "Mesas", "productos": "Productos", "compras": "Compras",
                 "clientes": "Clientes", "reportes": "Reportes", "config": "Configuración"}


# ---------- UI ----------
def main(page: ft.Page, restore=None, listo=None):
    """Arma la app. `restore` trae el estado al reconstruir por cambio de tema. `listo` es el backend
    ya preparado por flet_app.arranque, que mientras tanto mostro «Abriendo Mi POS…».
    Devuelve una columna de la pantalla inicial, para que arranque confirme que ya se dibujo."""
    restore = restore or {}
    global backend
    # Antes de cualquier load_config(): esa funcion crea config.json con
    # "neutro" si no existe, y el tema debe leerse del archivo tal como estaba.
    theme_name = restore.get("theme") or _saved_theme()
    # En modo cliente el backend es la API de la Caja 1 y NO se abre ninguna
    # base local. Al reconstruir por cambio de tema se reutiliza el mismo.
    backend = restore.get("backend") or listo or make_backend(get_caja_settings())
    cfg = core_config.load_config()
    business_name = (cfg.get("business_name") or "Mi POS").strip() or "Mi POS"
    current_theme = {"name": theme_name}
    apply_palette(current_theme["name"])
    page.theme_mode = ft.ThemeMode.DARK if get_theme(theme_name).get("dark") else ft.ThemeMode.LIGHT
    page.title = "Mi POS - Flet"
    page.bgcolor = BG
    page.padding = 0
    # Semilla lila: radios, switches y focos toman el primario del tema.
    page.theme = ft.Theme(color_scheme_seed=PRIMARY, font_family="Segoe UI")
    # El modo (claro/oscuro) sigue al tema, no a Windows: con un tema claro
    # y Windows oscuro, los controles sin color propio salian con texto casi
    # blanco. Los temas oscuros piden modo oscuro por la misma razon.
    # Tamano de la ventana solo en el primer armado. Al cambiar de tema main()
    # se vuelve a ejecutar (restore no vacio): fijar width/height ahi achica la
    # ventana y le quita el maximizado.
    if not restore and listo is None:
        arranque.preparar_ventana(page)
    if listo is None:
        backend.start()
    # Licencia (Fase U): el modo se decide UNA vez al abrir y queda fijo; si la
    # licencia vence con la app abierta, el bloqueo rige en el proximo arranque.
    # Al reconstruir por cambio de tema se conserva. En una caja cliente manda
    # la Caja 1 (su /api/config trae el modo). Va antes de levantar la API: la
    # Caja 1 comparte este modo con sus cajas cliente.
    licencia_state = {"r": restore.get("licencia") or core_licencia.leer_licencia_archivo()}
    if backend.is_remote:
        lic_mode = {"modo": "normal", "aviso": None}
        try:
            server_cfg = backend.config()
            lic_mode = {"modo": server_cfg.get("licencia_modo") or "normal",
                        "aviso": server_cfg.get("licencia_aviso")}
        except (SinConexion, ApiError):
            pass  # sin conexion no se vende igual; el aviso llega al reconectar
    elif restore:
        lic_mode = {"modo": core_licencia.get_modo(), "aviso": core_licencia.get_aviso()}
    else:
        lic_mode = core_licencia.decidir_modo_al_abrir(licencia_state["r"])
    if listo is None:  # si no, arranque lo levanta apenas se ve la primera pantalla
        start_api_server_if_needed()
    if not backend.is_remote and not restore:
        # Fase AA: la cola de boletas pendientes se procesa al partir (nunca bloquea).
        threading.Thread(target=core_dte.procesar_cola, daemon=True).start()

    # 0.2.13: al reconstruir por tema se parte en la vista restaurada, no en
    # POS: partir en POS y corregir al final mostraba POS medio segundo.
    current_view = {"name": restore.get("view") or "pos"}
    carga_inicial = {"pendiente": True}  # ticket y su total: recien con sesion
    stock_bajo_state = {"n": 0, "critico": False}  # insignia en Productos, sin popup

    current_ticket_id = restore.get("ticket_id")
    # Ultima venta cobrada en esta sesion (para reimprimir o reenviar).
    last_sale = dict(restore.get("last_sale") or {})

    # ---------- Componentes ----------
    # 0.2.23: logo del local mas presente dentro de la app (cabecera
    # grande y ticket vacio). En caja adicional viaja de la Caja 1.
    _logo_b64 = core_config.logo_b64(cfg)
    if not _logo_b64 and backend.is_remote:
        try:
            _logo_b64 = backend.config().get("logo_b64") or ""
        except Exception:
            _logo_b64 = ""
    sonido_state = {"on": core_config.sonido_escaneo(cfg)}

    def _sonar(ok):
        sonido.sonar(ok, {"sonido_escaneo_enabled": sonido_state["on"]})

    search_input = ft.TextField(
        hint_text="Buscar producto o código (Enter)",
        autofocus=True,
        color=TEXT,
        hint_style=ft.TextStyle(color=MUTED),
        bgcolor=SURFACE2,
        filled=True,
        prefix_icon=ft.Icons.SEARCH,
        border={
            ft.ControlState.DEFAULT: ft.OutlineInputBorder(
                side=ft.BorderSide(width=1, color=BORDER), border_radius=10
            ),
            ft.ControlState.FOCUSED: ft.OutlineInputBorder(
                side=ft.BorderSide(width=2, color=PRIMARY), border_radius=10
            ),
        },
        expand=True,
    )
    ticket_list = ft.ListView(expand=True, spacing=6)
    grid = ft.ListView(expand=True, spacing=4)
    lector = LectorRafaga()
    grid_info = ft.Text("", color=MUTED, size=12, visible=False)
    grid_empty = ft.Text("", color=MUTED, visible=False)
    # 0.2.13: la zona de resultados tiene alto FIJO y siempre esta. Antes la
    # grilla aparecia y desaparecia segun el texto: la tarjeta de busqueda
    # crecia y se achicaba, el ticket se movia y en el local sentian que la
    # barra «se movia / desaparecia» al hacer clic en otro lado. Ahora la
    # barra queda siempre en el mismo lugar y nada se mueve al buscar.
    grid_hint = ft.Text(TIP_BUSQUEDA, color=MUTED, size=12)
    grid_box = ft.Container(
        content=ft.Column([grid_hint, grid_empty, grid_info, grid], spacing=2, expand=True),
        height=196, visible=True)
    def _head(text, numeric=False):
        return ft.DataColumn(
            ft.Text(text.upper(), size=11, weight=ft.FontWeight.W_800, color=MUTED),
            numeric=numeric,
        )

    table = ft.DataTable(
        column_spacing=18,
        horizontal_margin=6,
        heading_row_height=36,
        data_row_min_height=48,
        divider_thickness=1,
        columns=[
            _head("Producto"),
            _head("Cant"),
            _head("Precio", numeric=True),
            _head("Subtotal", numeric=True),
            _head(""),
        ],
    )
    logo_vacio = ft.Image(
        src=f"data:image/png;base64,{_logo_b64}" if _logo_b64 else "data:image/png;base64,iVBORw0KGgo=",
        width=150, height=92, fit=ft.BoxFit.CONTAIN, visible=bool(_logo_b64))
    ticket_empty = ft.Container(
        content=ft.Column(
            [
                logo_vacio,
                ft.Text("Ticket vacío.", color=MUTED, size=14, weight=ft.FontWeight.W_600),
                ft.Text(
                    "Escanea un código o escribe el nombre: los productos aparecen al buscar.",
                    color=MUTED,
                    size=13,
                ),
            ],
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            spacing=6,
        ),
        alignment=ft.Alignment.CENTER,
        padding=ft.Padding.symmetric(vertical=22),
        visible=False,
    )
    # Estado de la conexion con la Caja 1 (solo modo cliente). `online` es si se puede vender: con la Caja 1
    # o, sin ella, con la copia de esta caja (0.2.12, flet_app/sin_caja1.py).
    conn = {"online": True}
    conn_text = ft.Text("", color=ERROR, weight=ft.FontWeight.W_600, expand=True)
    conn_badge = ft.Container(
        content=ft.Row(
            [ft.Icon(ft.Icons.WIFI_OFF, color=ERROR, size=18),
             ft.Text("Sin conexión con la Caja 1", color=ERROR, weight=ft.FontWeight.W_700, size=13)],
            spacing=6, tight=True,
        ),
        padding=ft.Padding.symmetric(horizontal=10, vertical=6),
        border=ft.Border.all(1, ERROR), border_radius=8, visible=False, tooltip="Sin conexión con la Caja 1",
    )
    conn_bar = ft.Container(
        content=ft.Row(
            [ft.Icon(ft.Icons.WIFI_OFF, color=ERROR, size=20), conn_text,
             ft.TextButton("Reintentar", on_click=lambda e: retry_connection(),
                           style=ft.ButtonStyle(color=ERROR)),
             ft.TextButton("Entendido", visible=False, on_click=lambda e: avisos_vistos(),
                           style=ft.ButtonStyle(color=ERROR))],
            spacing=8,
        ),
        bgcolor=WARN_BG, padding=10, border_radius=10, visible=False,
    )
    stock_text = ft.Text("", color=WARN_TEXT, size=13, weight=ft.FontWeight.W_600,
                         max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
    # 0.2.23: aviso flotante sobre el ticket (Stack en la tarjeta): aparece
    # sin mover ni achicar la lista, y la venta sigue normal.
    stock_bar = ft.Container(
        content=ft.Row([ft.Icon(ft.Icons.WARNING_AMBER, color=WARN_TEXT, size=17), stock_text],
                       spacing=6, tight=True),
        bgcolor=WARN_BG, padding=ft.Padding.symmetric(horizontal=12, vertical=7),
        border_radius=999, visible=False, left=12, right=12, bottom=10,
        alignment=ft.Alignment.CENTER,
    )
    # Solo sobre el comprobante (fallo la impresora, o se pidio imprimir de nuevo): una venta cobrada no deja aviso (lo
    # pidio el local); su vuelto queda en «Último comprobante». Se va con la X o
    # en la proxima venta.
    venta_aviso_text = ft.Text("", color=TEXT, weight=ft.FontWeight.W_600, expand=True)
    venta_aviso = ft.Container(
        content=ft.Row(
            [ft.Icon(ft.Icons.PRINT, color=PRIMARY, size=20), venta_aviso_text,
             ft.IconButton(ft.Icons.CLOSE, icon_size=18, tooltip="Cerrar aviso",
                           on_click=lambda e: _cerrar_venta_aviso())],
            spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        bgcolor=SURFACE2, border=ft.Border.all(1, BORDER),
        padding=ft.Padding.only(left=10, right=2, top=4, bottom=4),
        border_radius=10, visible=False,
    )

    def _cerrar_venta_aviso():
        venta_aviso.visible = False
        page.update()
    # 0.2.24: el ticket sin conexion no se pudo guardar en esta caja. Franja y no cuadro: avisa sin frenar la venta.
    guardado_banner_text = ft.Text("", color=WARN_TEXT, weight=ft.FontWeight.W_600, size=13, expand=True)
    guardado_banner = ft.Container(
        content=ft.Row([ft.Icon(ft.Icons.SAVE, color=WARN_TEXT, size=20), guardado_banner_text], spacing=8),
        bgcolor=WARN_BG, padding=ft.Padding.symmetric(horizontal=16, vertical=4), visible=False,
    )

    def paint_guardado():
        guardado_banner_text.value = getattr(backend, "aviso_guardado", "")
        guardado_banner.visible = bool(guardado_banner_text.value)
    # Fase AS: envases retornables del ticket (depositos por linea y devoluciones del ticket).
    envases_col = ft.Column(spacing=6, tight=True, scroll=ft.ScrollMode.AUTO, height=132)
    neto_aviso = ft.Text(NETO_NEGATIVO_MSG, color=ERROR, size=13, visible=False)
    envases_box = ft.Container(content=envases_col, bgcolor=SURFACE2, padding=10, border_radius=10,
                               visible=False)
    # Estado del ticket: envases que corresponden por linea y neto (lo lee el cobro para bloquear medios).
    env_state = {"neto": 0, "deposito": 0, "devoluciones": 0, "lineas": [], "activo": False}
    total_lbl = ft.Text(
        "$0", size=34, weight=ft.FontWeight.BOLD, color=TEXT, font_family=MONO
    )
    subtotal_lbl = ft.Text("$0", color=TEXT, font_family=MONO, weight=ft.FontWeight.W_600)
    items_lbl = ft.Text("0", color=TEXT, font_family=MONO, weight=ft.FontWeight.W_600)
    ventas_hoy_btn = ft.TextButton(  # anular y devolver: solo admin, igual que en Reportes
        "Ventas de hoy", visible=False, on_click=lambda e: abrir_ventas_hoy())
    ticket_title = ft.Text("Ticket actual", size=15, weight=ft.FontWeight.BOLD, color=TEXT)
    hoy_lbl = ft.Text("Hoy: …", size=13, color=MUTED)

    # ---------- Descuento visible antes de cobrar (tarjeta bajo el total) ----------
    # Estado por ticket en memoria de sesion: cambiar de ticket/mesa conserva
    # el descuento de cada uno; al vender o eliminar el ticket se limpia.
    # El PIN vive solo aqui, en la sesion del ticket, y lo valida el core.
    DESC_VERDE = "#22734a"
    descuentos_ticket = {tid: dict(est) for tid, est in (restore.get("descuentos") or {}).items()}
    desc_ui = {"subtotal": 0, "env_neto": 0, "hay_items": False}
    desc_tag_lbl = ft.Text("", color=DESC_VERDE, size=12, weight=ft.FontWeight.W_800)
    desc_monto_lbl = ft.Text("", color=DESC_VERDE, font_family=MONO, weight=ft.FontWeight.W_700)
    desc_line_row = ft.Row([desc_tag_lbl, desc_monto_lbl],
                           alignment=ft.MainAxisAlignment.SPACE_BETWEEN, visible=False)
    desc_chips = {}
    desc_valor_card = ft.TextField(label="Valor", color=TEXT, bgcolor=WHITE, visible=False,
                                   label_style=ft.TextStyle(color=MUTED), border=_outline(),
                                   keyboard_type=ft.KeyboardType.NUMBER)
    desc_motivo_card = ft.TextField(label="Motivo (opcional)", color=TEXT, bgcolor=WHITE, visible=False,
                                    label_style=ft.TextStyle(color=MUTED), border=_outline())
    desc_pin_card = ft.TextField(label="PIN de administrador", password=True, color=TEXT, bgcolor=WHITE,
                                 visible=False, label_style=ft.TextStyle(color=MUTED), border=_outline(),
                                 keyboard_type=ft.KeyboardType.NUMBER)
    desc_error_card = ft.Text("", color=ERROR, size=12.5, visible=False)

    def _desc_estado(tid=None):
        tid = current_ticket_id if tid is None else tid
        if tid is None:
            return {"chip": "sin", "valor": "", "motivo": "", "pin": ""}
        return descuentos_ticket.setdefault(
            tid, {"chip": "sin", "valor": "", "motivo": "", "pin": ""})

    def _desc_tipo_valor(estado):
        chip = estado.get("chip") or "sin"
        if chip == "sin":
            return "", ""
        if chip in ("5", "10", "15"):
            return "porcentaje", chip
        if chip == "otro":
            return "porcentaje", estado.get("valor") or ""
        return "monto", estado.get("valor") or ""

    def _desc_actual(subtotal, tid=None):
        """(descuento | None, mensaje, estado): None = invalido, bloquea Cobrar."""
        if basica(tid):  # el elegido queda anotado por si vuelve la Caja 1
            return 0, "", {"chip": "sin", "valor": "", "motivo": "", "pin": ""}
        estado = _desc_estado(tid)
        tipo, valor = _desc_tipo_valor(estado)
        descuento, msg = descuento_preview(subtotal, tipo, valor)
        if descuento is None and not msg:
            msg = ("Escribe el porcentaje del descuento." if tipo == "porcentaje"
                   else "Escribe el monto del descuento.")
        return descuento, msg, estado

    def _desc_bloquea(subtotal, tid=None):
        descuento, _msg, estado = _desc_actual(subtotal, tid)
        if descuento is None:
            return True
        # Cajero con descuento sin PIN de admin: no se cobra (lo valida el core).
        return bool(descuento) and not core_session.es_admin() and not (estado.get("pin") or "").strip()

    def paint_descuento_card():
        estado = _desc_estado()
        chip = "sin" if basica() else estado.get("chip") or "sin"
        sin_escribir = read_only() or not conn["online"] or basica()
        for key, cont in desc_chips.items():
            elegido = key == chip
            cont.bgcolor = SURFACE2 if elegido else WHITE
            cont.border = ft.Border.all(2 if elegido else 1, PRIMARY if elegido else BORDER)
            cont.content.color = PRIMARY if elegido else TEXT
            cont.opacity = 0.45 if sin_escribir else 1
        desc_valor_card.visible = chip in ("otro", "monto")
        desc_valor_card.label = "Valor (%)" if chip == "otro" else "Monto ($)"
        if (desc_valor_card.value or "") != (estado.get("valor") or ""):
            desc_valor_card.value = estado.get("valor") or ""
        desc_motivo_card.visible = chip != "sin"
        if (desc_motivo_card.value or "") != (estado.get("motivo") or ""):
            desc_motivo_card.value = estado.get("motivo") or ""
        desc_pin_card.visible = chip != "sin" and not core_session.es_admin()
        if (desc_pin_card.value or "") != (estado.get("pin") or ""):
            desc_pin_card.value = estado.get("pin") or ""
        for campo in (desc_valor_card, desc_motivo_card, desc_pin_card):
            campo.disabled = sin_escribir
        descuento, msg, _e = _desc_actual(desc_ui["subtotal"])
        desc_error_card.value = f"{motivo_basica()}, sin descuento." if basica() else msg if descuento is None else ""
        desc_error_card.visible = bool(desc_error_card.value)

    def paint_total_descuento():
        """Total neto, linea verde de descuento y texto/estado de Cobrar."""
        subtotal, env_neto = desc_ui["subtotal"], desc_ui["env_neto"]
        descuento, _msg, estado = _desc_actual(subtotal)
        _neto_prod, neto = totales_cobro(subtotal, descuento or 0, env_neto)
        total_lbl.value = fmt_money(neto)
        subtotal_lbl.value = fmt_money(subtotal)
        subtotal_lbl.style = (ft.TextStyle(decoration=ft.TextDecoration.LINE_THROUGH, color=MUTED)
                              if descuento else None)
        desc_line_row.visible = bool(descuento)
        if not descuento:
            desc_tag_lbl.value = desc_monto_lbl.value = ""
        if descuento:
            tipo, valor = _desc_tipo_valor(estado)
            desc_tag_lbl.value = f"−{valor}%" if tipo == "porcentaje" else "Descuento"
            desc_monto_lbl.value = f"−{fmt_money(descuento)}"
        cobrar_btn.content.value = f"Cobrar {fmt_money(neto)}" if desc_ui["hay_items"] else "Cobrar"
        bloqueado = (not desc_ui["hay_items"] or not conn["online"] or read_only()
                     or _desc_bloquea(subtotal))
        cobrar_btn.disabled = bloqueado
        dividir_btn.disabled = bloqueado or neto < 0 or basica()
        # Fiar es dejar pendiente, no cobrar: su propio boton, con el mismo neto y los mismos bloqueos.
        fiar_btn.content.value = f"Dejar fiado {fmt_money(neto)}"
        fiar_btn.visible = desc_ui["hay_items"] and neto > 0 and fiados_on()
        fiar_btn.disabled = bloqueado or basica()

    def aplicar_descuento_ui():
        paint_descuento_card()
        paint_total_descuento()
        page.update()

    def elegir_desc_chip(chip):
        if read_only() or not conn["online"] or current_ticket_id is None or basica():
            return
        estado = _desc_estado()
        estado["chip"] = chip
        if chip == "sin":
            estado.update(valor="", motivo="", pin="")
        aplicar_descuento_ui()

    for _key, _label in (("sin", "Sin descuento"), ("5", "5%"), ("10", "10%"), ("15", "15%"),
                         ("otro", "Otro %"), ("monto", "Monto $")):
        desc_chips[_key] = ft.Container(
            content=ft.Text(_label, size=12, weight=ft.FontWeight.W_700, color=TEXT),
            padding=ft.Padding.symmetric(horizontal=8, vertical=5),
            border=ft.Border.all(1, BORDER), border_radius=999, bgcolor=WHITE, ink=True,
            on_click=lambda e, k=_key: elegir_desc_chip(k),
        )

    def _desc_campo_cambio(campo, clave):
        if current_ticket_id is None:
            return
        _desc_estado()[clave] = campo.value or ""
        aplicar_descuento_ui()

    desc_valor_card.on_change = lambda e: _desc_campo_cambio(desc_valor_card, "valor")
    desc_motivo_card.on_change = lambda e: _desc_campo_cambio(desc_motivo_card, "motivo")
    desc_pin_card.on_change = lambda e: _desc_campo_cambio(desc_pin_card, "pin")
    escribiendo = set()  # campos de la columna con el cursor adentro (Suprimir ahi borra letras)
    for _campo_desc in (desc_valor_card, desc_motivo_card, desc_pin_card):
        _campo_desc.on_focus = lambda e, c=_campo_desc: escribiendo.add(id(c))
        _campo_desc.on_blur = lambda e, c=_campo_desc: escribiendo.discard(id(c))
        _campo_desc.dense, _campo_desc.expand = True, 5 if _campo_desc is desc_valor_card else 6
        _campo_desc.text_size = 13
        _campo_desc.label_style = ft.TextStyle(color=MUTED, size=12, letter_spacing=0)
        _campo_desc.content_padding = ft.Padding.symmetric(horizontal=8, vertical=8)

    def refresh_hoy():
        """Total y N° de ventas de hoy (las anuladas ya no cuentan). Nunca bloquea la venta."""
        # Fase W: el resumen trae ganancia, solo admin lo pide.
        hoy_lbl.visible = ventas_hoy_btn.visible = core_session.es_admin()
        if not hoy_lbl.visible:
            return
        try:
            hoy = date.today().strftime("%Y-%m-%d")
            s = backend.report_summary(hoy, hoy)
            hoy_lbl.value = hoy_label(s["total"], s["tickets"])
        except (SinConexion, ApiError):
            hoy_lbl.value = "Hoy: sin conexión"

    ventas_hoy = {"v": None}

    def abrir_ventas_hoy():
        if backend.is_remote and backend.sin_caja1:
            show_message(f"{sin_caja1.SIN}: las ventas de hoy se ven cuando vuelva.")
            return
        if ventas_hoy["v"] is None:
            ventas_hoy["v"] = VentasHoy(page, _colors(), backend, on_cambio=lambda: (
                refresh_hoy(), refresh_grid(), refrescar_insignia_stock()))
        v = ventas_hoy["v"]
        v.colors = _colors()
        v.set_read_only(read_only())
        v.abrir()

    # ---------- Cliente de la venta: fila compacta sobre Cobrar ----------
    # La ficha (nota, deuda, ojito) vive en el apartado Clientes; aqui solo
    # elegir, crear o quitar, para no apretar la columna de cobro.
    cliente_state = {"cliente": None}
    cliente_nombre = ft.Text("", color=TEXT, size=13.5, weight=ft.FontWeight.BOLD, expand=True, max_lines=1,
                             overflow=ft.TextOverflow.ELLIPSIS, visible=False)
    cliente_deuda_txt = ft.Text("", color="#c0392b", size=12, weight=ft.FontWeight.W_800)
    cliente_deuda_pill = ft.Container(
        content=cliente_deuda_txt, bgcolor="#fdecea", border_radius=999,
        padding=ft.Padding.symmetric(horizontal=8, vertical=2), visible=False)
    cliente_elegir_btn = ft.OutlinedButton("Elegir cliente", expand=True,
                                           on_click=lambda e: open_elegir_cliente())
    cliente_buscar_btn = ft.IconButton(ft.Icons.SEARCH, tooltip="Buscar cliente", icon_size=20, width=34, height=34,
                                       padding=0,
                                       on_click=lambda e: open_elegir_cliente())
    cliente_nuevo_btn = ft.OutlinedButton("+ Nuevo",
                                          on_click=lambda e: open_cliente_form())
    cliente_quitar_btn = ft.TextButton("Quitar",
                                       on_click=lambda e: quitar_cliente_ticket(), visible=False)

    def paint_cliente_row():
        cliente = cliente_state["cliente"]
        sin_escribir = read_only() or not conn["online"] or basica()
        cliente_nombre.value = cliente["nombre"] if cliente else ""
        cliente_nombre.visible = cliente is not None
        saldo = int(cliente.get("saldo") or 0) if cliente else 0
        cliente_deuda_txt.value = f"Debe {fmt_money(saldo)}" if saldo > 0 else ""
        cliente_deuda_pill.visible = saldo > 0
        cliente_elegir_btn.visible = cliente_nuevo_btn.visible = cliente is None
        cliente_buscar_btn.visible = cliente is None
        cliente_quitar_btn.visible = cliente is not None
        cliente_elegir_btn.disabled = cliente_nuevo_btn.disabled = sin_escribir
        cliente_buscar_btn.disabled = sin_escribir
        cliente_quitar_btn.disabled = sin_escribir

    def refresh_cliente_card(ticket=None):
        if ticket is None:
            ticket = backend.get_ticket(current_ticket_id) if current_ticket_id is not None else None
        cliente_id = (ticket or {}).get("cliente_fiado_id")
        if not cliente_id:
            cliente_state["cliente"] = None
        else:
            try:
                cliente_state["cliente"] = backend.get_cliente_fiado(cliente_id)
            except (SinConexion, ApiError):
                cliente_state["cliente"] = None
        paint_cliente_row()

    def _cliente_error(exc):
        if isinstance(exc, SinConexion):
            set_offline()
        else:
            show_message(read_only_message(exc) if _is_read_only_error(exc) else str(exc))
        page.update()

    def quitar_cliente_ticket():
        if blocked() or current_ticket_id is None:
            return
        try:
            backend.set_ticket_cliente(current_ticket_id, None)
        except (SinConexion, ApiError, ValueError, core_licencia.SoloLecturaError) as exc:
            _cliente_error(exc)
            return
        refresh_ui()

    def open_buscar_cliente(on_elegir):
        """Dialogo «Buscar cliente»: filtra en vivo por nombre, telefono o
        nota, deudores primero con pastilla «Debe $X». Elegir un resultado
        cierra y avisa on_elegir(cliente_id); Cancelar no cambia nada."""
        buscar = ft.TextField(label="Buscar por nombre, teléfono o nota", autofocus=True, color=TEXT,
                              bgcolor=WHITE, border=_outline())
        lista = ft.Column(spacing=4, tight=True, scroll=ft.ScrollMode.AUTO, height=260)
        error = ft.Text("", color=ERROR)

        def elegir(cliente_id):
            close_dialog(dlg)
            on_elegir(cliente_id)

        def cargar(e=None):
            try:
                clientes = backend.list_clientes_fiado(buscar.value or "")
            except (SinConexion, ApiError) as exc:
                error.value = str(exc)
                clientes = []
            lista.controls = [ft.ListTile(
                title=ft.Text(c["nombre"], color=TEXT, weight=ft.FontWeight.W_600),
                subtitle=ft.Text(c.get("telefono") or "", color=MUTED),
                leading=(ft.Container(width=4, height=42, bgcolor="#c0392b", border_radius=2)
                         if c.get("saldo", 0) > 0 else None),
                bgcolor="#fdecea" if c.get("saldo", 0) > 0 else None,
                trailing=(ft.Container(
                    content=ft.Text(f'Debe {fmt_money(c["saldo"])}', color="#ffffff", size=12,
                                    weight=ft.FontWeight.W_800),
                    bgcolor="#c0392b", border_radius=999,
                    padding=ft.Padding.symmetric(horizontal=9, vertical=3))
                    if c.get("saldo", 0) > 0 else None),
                data=c["id"], on_click=lambda e, cid=c["id"]: elegir(cid)) for c in clientes] or [
                ft.Text("No se encontró ningún cliente con ese texto"
                        if (buscar.value or "").strip()
                        else "No hay clientes. Crea uno con «Nuevo».", color=MUTED)]
            page.update()

        buscar.on_change = cargar
        dlg = ft.AlertDialog(
            modal=True, title=ft.Text("Buscar cliente", color=TEXT), bgcolor=WHITE,
            content=ft.Column([buscar, lista, error], tight=True, width=380),
            actions=[ft.TextButton("Cancelar", on_click=lambda e: close_dialog(dlg),
                                   style=ft.ButtonStyle(color=PRIMARY))],
        )
        cargar()
        open_dialog(dlg)

    def open_elegir_cliente():
        if blocked():
            return
        tid = ensure_ticket()
        if tid is None:
            return

        def elegir(cliente_id):
            try:
                backend.set_ticket_cliente(tid, cliente_id)
            except (SinConexion, ApiError, ValueError, core_licencia.SoloLecturaError) as exc:
                _cliente_error(exc)
                return
            refresh_ui()

        open_buscar_cliente(elegir)

    def open_cliente_form(cliente=None):
        if blocked():
            return
        tid = ensure_ticket()
        if tid is None:
            return
        cliente = cliente or {}
        nombre = ft.TextField(label="Nombre *", value=cliente.get("nombre") or "", autofocus=True,
                              color=TEXT, bgcolor=WHITE, border=_outline())
        telefono = ft.TextField(label="Teléfono (opcional)", value=cliente.get("telefono") or "",
                                color=TEXT, bgcolor=WHITE, border=_outline(),
                                keyboard_type=ft.KeyboardType.PHONE)
        notas = ft.TextField(label="Nota (preferencias, alergias, dirección…)",
                             value=cliente.get("notas") or "", color=TEXT, bgcolor=WHITE,
                             border=_outline(), multiline=True, min_lines=2, max_lines=4,
                             helper_max_lines=4, helper="Nota operativa visible para el equipo: no pongas datos sensibles.")
        error = ft.Text("", color=ERROR)
        op = Intencion()

        def guardar(e):
            try:
                nuevo_id = op.ejecutar(backend.create_cliente_fiado, nombre.value, telefono.value, notas.value)
                backend.set_ticket_cliente(tid, nuevo_id)
            except (SinConexion, ApiError, ValueError, core_licencia.SoloLecturaError) as exc:
                error.value = op.mensaje(exc, "el cliente quedó guardado en el ticket",
                                         "el cliente no quedó en el ticket")
                page.update()
                return
            close_dialog(dlg)
            refresh_ui()

        dlg = ft.AlertDialog(
            modal=True, bgcolor=WHITE,
            title=ft.Text("Nuevo cliente", color=TEXT),
            content=ft.Column([nombre, telefono, notas, error], tight=True, width=380,
                              horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
            actions=[ft.FilledButton("Guardar", on_click=guardar,
                                     style=_state_style(PRIMARY, PRIMARY_TEXT)),
                     ft.TextButton("Cancelar", on_click=lambda e: close_dialog(dlg),
                                   style=ft.ButtonStyle(color=PRIMARY))],
        )
        open_dialog(dlg)

    # ---------- Dialogos (page.overlay) ----------
    def any_dialog_open():
        return any(isinstance(c, ft.AlertDialog) and c.open for c in page.overlay)

    async def focus_search():
        if any_dialog_open() or current_view["name"] != "pos":
            return
        try:
            await search_input.focus()
        except Exception:
            # El foco es best-effort: si el control no esta visible, no
            # tiene que romper el flujo (tambien lo usan los tests).
            pass

    def _search_blur(e=None):
        """0.2.13: clic en otro lado no deja la barra muerta.

        El lector escribe donde esta el cursor: si el foco se va de la barra,
        escanear no agrega nada y parece que la barra desaparecio. Al perder
        el foco vuelve solo, salvo que haya un dialogo abierto, se este en
        otra pantalla o la cajera este escribiendo en otro campo (descuento).
        Se espera un instante para que el clic que saco el foco termine.
        """
        async def volver():
            await asyncio.sleep(0.15)
            if escribiendo:
                return
            await focus_search()

        run_task = getattr(page, "run_task", None)
        if run_task is not None:
            try:
                run_task(volver)
            except Exception:
                pass

    search_input.on_blur = _search_blur

    def _tarea(fn):
        """Corre una corrutina sin frenar el escaneo (foco, desplazamiento)."""
        run_task = getattr(page, "run_task", None)
        if run_task is not None:
            try:
                run_task(fn)
                return
            except Exception:
                pass
        try:
            asyncio.get_running_loop().create_task(fn())
        except RuntimeError:
            asyncio.run(fn())

    def _volver_al_buscador():
        # 0.2.23: tras cada accion el foco vuelve solo al buscador, para
        # que el siguiente escaneo nunca caiga en un campo equivocado.
        _tarea(focus_search)

    def open_dialog(dlg):
        # on_dismiss llega cuando Flutter termina de cerrar el dialogo (por
        # boton, Escape o clic fuera): ahi se quita del overlay y el foco
        # vuelve al buscador.
        async def on_dismiss(e):
            if dlg in page.overlay:
                page.overlay.remove(dlg)
            page.update()
            await focus_search()

        dlg.on_dismiss = on_dismiss
        page.overlay.append(dlg)
        dlg.open = True
        page.update()

    def close_dialog(dlg):
        dlg.open = False
        page.update()

    def show_message(text, width=None):
        dlg = ft.AlertDialog(
            title=ft.Text("Mi POS", color=TEXT),
            content=ft.Text(text, color=TEXT, width=width),
            bgcolor=WHITE,
            actions=[
                ft.TextButton(
                    "Aceptar",
                    autofocus=True,
                    on_click=lambda e: close_dialog(dlg),
                    style=ft.ButtonStyle(color=PRIMARY),
                )
            ],
        )
        open_dialog(dlg)

    def ask_confirm(title, text, on_yes):
        dlg = ft.AlertDialog(
            title=ft.Text(title, color=TEXT),
            content=ft.Text(text, color=TEXT),
            bgcolor=WHITE,
        )

        def yes(e):
            close_dialog(dlg)
            on_yes()

        dlg.actions = [
            ft.TextButton("Sí", on_click=yes, style=ft.ButtonStyle(color=ERROR)),
            ft.TextButton(
                "No",
                autofocus=True,
                on_click=lambda e: close_dialog(dlg),
                style=ft.ButtonStyle(color=PRIMARY),
            ),
        ]
        open_dialog(dlg)

    # ---------- Licencia: solo lectura (Fase U) ----------
    def read_only():
        return lic_mode["modo"] == core_licencia.SOLO_LECTURA

    def read_only_message(exc=None):
        """Mensaje claro de solo lectura (nunca el error crudo)."""
        if isinstance(exc, core_licencia.SoloLecturaError):
            return exc.mensaje
        if isinstance(exc, ApiError) and str(exc):
            return str(exc)  # el 403 de la Caja 1 ya trae el mensaje claro
        return lic_mode.get("aviso") or core_licencia.MENSAJE_SOLO_LECTURA

    def refrescar_modo_remoto():
        """La Caja 1 pudo salir de solo lectura (licencia nueva, fecha confirmada) con esta caja abierta."""
        if not (backend.is_remote and read_only()):
            return
        try:
            server_cfg = backend.config()
        except (SinConexion, ApiError):
            return
        lic_mode.update(modo=server_cfg.get("licencia_modo") or "normal", aviso=server_cfg.get("licencia_aviso"))
        paint_licencia_badge()
        page.update()

    licencia_por_ver = {"si": False}

    def revisar_licencia_caja1():
        """0.2.12: volvio la Caja 1 y su licencia pudo vencer durante el corte. Se avisa y rige recien cuando no
        hay una venta a medias en la pantalla."""
        if not licencia_por_ver["si"] or backend.sin_caja1 or filas_ticket:
            return
        try:
            server_cfg = backend.config()
        except (SinConexion, ApiError):
            return
        licencia_por_ver["si"] = False
        lic_mode.update(modo=server_cfg.get("licencia_modo") or "normal", aviso=server_cfg.get("licencia_aviso"))
        paint_licencia_badge()

    def blocked():
        """True (y avisa) si la app esta en solo lectura: el boton no escribe."""
        refrescar_modo_remoto()
        if read_only():
            show_message(read_only_message())
            return True
        return False

    def _is_read_only_error(exc):
        return isinstance(exc, core_licencia.SoloLecturaError) or (
            isinstance(exc, ApiError) and exc.status == 403)

    def guarded(fn):
        """Handler de la UI que tolera la caida de la Caja 1: marca "sin conexion"
        y sigue, en vez de dejar escapar la excepcion de red (sync o async).
        Una escritura rechazada por solo lectura se muestra como mensaje claro."""
        if asyncio.iscoroutinefunction(fn):
            async def awrapper(*a, **k):
                try:
                    return await fn(*a, **k)
                except SinConexion:
                    set_offline()
                    page.update()
                except (ApiError, core_licencia.SoloLecturaError) as exc:
                    if _is_read_only_error(exc):
                        show_message(read_only_message(exc))
                        return
                    if exc.status != 401:
                        raise
                    set_offline(str(exc))
                    page.update()
            return awrapper

        def wrapper(*a, **k):
            try:
                return fn(*a, **k)
            except SinConexion:
                set_offline()
                page.update()
            except (ApiError, core_licencia.SoloLecturaError) as exc:
                if _is_read_only_error(exc):
                    show_message(read_only_message(exc))
                    return
                if exc.status != 401:
                    raise
                set_offline(str(exc))
                page.update()
        return wrapper

    # ---------- Conexion con la Caja 1 (modo cliente) ----------
    def set_offline(reason=None):
        """Marca la caja como sin conexion: muestra el aviso y bloquea el cobro.

        `reason` explica una causa distinta de la red caida (por ejemplo, clave incorrecta)."""
        if backend.is_remote:
            registro_errores.registrar("Se perdió la conexión con la Caja 1")
        if not reason and backend.is_remote and backend.activar_sin_caja1():
            set_online()  # 0.2.12: se sigue vendiendo con la copia de esta caja
            return
        conn["online"] = False
        conn_text.value = reason or "Sin conexión con la Caja 1. No se puede vender hasta que vuelva."
        if not reason and backend.is_remote:
            falta = backend.motivo_no_vende()
            conn_text.value += f" {falta}" if falta else ""
        conn_bar.visible = True
        conn_badge.visible = True
        conn_bar.content.controls[2].visible, conn_bar.content.controls[3].visible = True, False
        cobrar_btn.disabled = dividir_btn.disabled = fiar_btn.disabled = True

    def basica(tid=None):
        """Solo venta basica: no esta la Caja 1, o este ticket se toco sin ella."""
        return backend.is_remote and backend.venta_basica(current_ticket_id if tid is None else tid)

    def motivo_basica():
        return sin_caja1.SIN if backend.sin_caja1 else "Ticket armado sin conexión: solo venta básica"

    def _por_enviar(n):
        return f"{n} venta por enviar" if n == 1 else f"{n} ventas por enviar"

    def paint_conexion():
        """Aviso fijo: vendiendo sin la Caja 1, enviando lo pendiente o algo que revisar."""
        try:
            n, avisos, turnos = cola_ventas.resumen()["n"], cola_ventas.avisos(), cola_ventas.turnos_por_enviar()
        except cola_ventas.ColaError as exc:
            n, turnos, avisos = 0, 0, [str(exc)]
        sin, envio, partes = backend.sin_caja1, backend.envio, []
        faltan = _por_enviar(n) + (f" · {'apertura o cierre' if turnos == 1 else 'aperturas y cierres'} de turno por enviar"
                                   if turnos else "")
        if envio["enviando"]:
            partes.append(f"Volvió la Caja 1: enviando solas las ventas · {faltan}.")
        elif sin and backend.falta_pin:
            partes.append(f"Volvió la Caja 1: toca «Cambiar usuario» y escribe tu PIN para seguir con ella · {faltan}. "
                          "Mientras tanto se puede seguir vendiendo aquí.")
        elif sin:
            estado = copia_caja1.estado(backend.origen)
            partes.append(f"Sin conexión con la Caja 1: {'licencia vencida, no se puede vender' if read_only() else 'vendiendo igual'} · {faltan}.")
            if estado["disponible"]:
                partes.append(f"Productos y precios de las {estado['comprobada_en']:%H:%M del %d-%m}"
                              + (", una copia antigua: algún precio puede haber cambiado" if estado["antigua"] else "")
                              + ". El stock es estimado. Sin fiado, mesas, descuento ni propina hasta que vuelva.")
        elif n or turnos:
            partes.append(f"{faltan}. Se reintenta solo.")
        if (n or turnos) and envio["error"] and not envio["enviando"]:
            partes.append(f"No se pudo enviar: {envio['error']}")
        if avisos:
            partes.append("Revisa: " + " ".join(avisos))
        conn_text.value = "\n".join(partes)
        conn_bar.visible = bool(partes)
        conn_badge.visible = sin
        conn_bar.content.controls[2].visible = sin
        conn_bar.content.controls[3].visible = bool(avisos)

    def avisos_vistos():
        cola_ventas.marcar_avisos_vistos()
        paint_conexion()
        page.update()

    def paint_basica():
        """Lo que no se puede hacer sin la Caja 1 queda apagado y dice por que."""
        on, motivo = basica(), None
        if on:
            motivo = motivo_basica()
        for b in (common_btn, dividir_btn, fiar_btn, cliente_elegir_btn, cliente_nuevo_btn, cliente_buscar_btn,
                  cliente_quitar_btn):
            b.opacity = .4 if on else 1  # su color es fijo: sin esto, apagados se ven encendidos
            b.tooltip = motivo or ("Buscar cliente" if b is cliente_buscar_btn else None)
        common_btn.disabled = read_only() or on
        caja_mov_btn.disabled = backend.sin_caja1  # no depende del ticket
        caja_mov_btn.opacity = .4 if backend.sin_caja1 else 1
        caja_mov_btn.tooltip = sin_caja1.MSG_MOVIMIENTOS if backend.sin_caja1 else None
        paint_cliente_row()

    def avisar_cambio_caja1(volvio):
        """El envio corre en su propio hilo; la pantalla se toca solo desde el suyo."""
        if threading.current_thread().name != envio_ventas.HILO:
            al_cambiar_caja1(volvio)
            return

        async def pintar():
            try:
                al_cambiar_caja1(volvio)
            except Exception as exc:  # noqa: BLE001 - un repintado no puede cortar el envio
                registro_errores.registrar("Repintar el aviso de conexión", exc)

        page.run_task(pintar)

    def al_cambiar_caja1(volvio):
        """Avance de la sincronizacion y vuelta de la Caja 1."""
        if volvio:
            set_online()
            licencia_por_ver["si"] = True  # pudo vencer durante el corte
            if current_view["name"] == "pos":
                refresh_grid()
                sync_modo()
                refresh_ui()
        elif conn["online"]:
            paint_conexion()
            paint_basica()
        revisar_licencia_caja1()
        page.update()

    def set_online():
        volvio = not conn["online"]
        conn["online"] = True
        if backend.is_remote:
            paint_conexion()
        else:
            conn_bar.visible = conn_badge.visible = False
        if volvio:  # 0.2.9: sin esto el resumen quedaba en «Hoy: sin conexión» hasta la venta siguiente
            refresh_hoy()

    def retry_connection():
        """Vuelve a consultar la Caja 1; si responde, la caja retoma su estado normal."""
        if backend.ping():
            set_online()
            refresh_grid()
            refresh_ui()
        else:
            set_offline()
            page.update()

    # ---------- Tickets ----------
    ultimo_clic = {"tid": None, "t": 0.0}

    def make_load_handler(tid):
        """Un clic abre el ticket al tiro. Un segundo clic seguido en el mismo pide el nombre (0.2.18): se cuenta aqui
        porque el doble clic de Flet demora todos los clics, y porque el primero vuelve a pintar la lista."""
        async def handler(e):
            if ultimo_clic["tid"] == tid and _ahora_clic() - ultimo_clic["t"] <= DOBLE_CLIC_S:
                ultimo_clic["tid"] = None
                ask_ticket_name(tid)
                return
            load_ticket(tid)
            await focus_search()
            ultimo_clic.update(tid=tid, t=_ahora_clic())  # desde que termino: con red lenta el segundo llega despues

        return handler

    @guarded
    def ask_ticket_name(tid):
        if blocked():
            return
        ticket = backend.get_ticket(tid)
        if ticket is None or ticket.get("table_name"):
            return
        actual = ticket["name"] or ""
        automatico = es_nombre_automatico(actual)
        campo = _field("Nombre del ticket (opcional)", "" if automatico else actual, autofocus=True,
                       max_length=MAX_NOMBRE, hint_text=actual if automatico else "Ej.: Señora Rosa")
        error = ft.Text("", color=ERROR)

        @guarded
        def guardar(e=None):
            nombre = (campo.value or "").strip()
            try:
                if nombre and nombre != actual:
                    backend.rename_ticket(tid, nombre)
                elif not nombre and not automatico:
                    backend.rename_ticket(tid, new_ticket_name())
            except ValueError as exc:
                error.value = str(exc)
                page.update()
                return
            close_dialog(dlg)
            refresh_ui()

        campo.on_submit = guardar
        dlg = ft.AlertDialog(
            title=ft.Text("Nombre del ticket", color=TEXT), bgcolor=WHITE,
            content=ft.Column([campo, ft.Text("Déjalo vacío para usar el nombre de siempre.", size=12, color=MUTED), error],
                              tight=True, width=340),
            actions=[ft.TextButton("Cancelar (Esc)", on_click=lambda e: close_dialog(dlg),
                                   style=ft.ButtonStyle(color=PRIMARY)),
                     ft.FilledButton("Guardar", on_click=guardar, style=_state_style(PRIMARY, PRIMARY_TEXT))],
        )
        open_dialog(dlg)

    # Fiados (Fase Z).
    def fiados_enabled():
        """Fiados segun la Caja 1; habilitado por defecto."""
        try:
            cfg_now = backend.config() if backend.is_remote else core_config.load_config()
        except (SinConexion, ApiError):
            return True
        return bool(cfg_now.get("fiados_enabled", True))

    fiados_state = {"on": None}

    def fiados_on(refrescar=False):
        """fiados_enabled() guardado: en caja adicional no se pregunta a la Caja 1 por cada producto.
        Se relee al volver al POS."""
        if refrescar or fiados_state["on"] is None:
            fiados_state["on"] = fiados_enabled()
        return fiados_state["on"]

    def envases_tipos(solo_activos=True):
        """Fase AS: tipos de envase (de la Caja 1 por API en cliente). [] sin conexion o sin funcion."""
        try:
            return backend.listar_envase_tipos(solo_activos)
        except (SinConexion, ApiError):
            return []

    inv_state = {"on": None}

    def inventario_on(refrescar=False):
        """Fase AN: inventario segun la Caja 1; activado por defecto. Se guarda para no
        preguntarle a la Caja 1 en cada tecla; se relee al cambiar de vista o guardar Configuración."""
        if refrescar or inv_state["on"] is None:
            inv_state["on"] = backend_inventario_enabled(backend)
        return inv_state["on"]

    # ---------- Modo mesas ----------
    def tables_mode_on():
        """Modo mesas segun la Caja 1 (en una caja cliente, de /api/config); apagado por defecto."""
        try:
            cfg_now = backend.config() if backend.is_remote else core_config.load_config()
        except (SinConexion, ApiError):
            return False
        # Sin la Caja 1 no hay mesas: se trabaja con tickets sueltos.
        return bool(cfg_now.get("tables_enabled")) and not (backend.is_remote and backend.sin_caja1)

    def sync_modo():
        """«Dividir cuenta» es solo del Modo restorán (0.2.11). Al pasar a Modo local se suelta la mesa
        vacia que estaba en pantalla. Sin respuesta de la Caja 1 todo queda como estaba."""
        nonlocal current_ticket_id
        try:
            cfg_now = backend.config() if backend.is_remote else core_config.load_config()
            mesas = bool(cfg_now.get("tables_enabled"))
            if backend.is_remote and backend.sin_caja1:
                return
            if dividir_btn.visible and not mesas and current_ticket_id is not None:
                if any(t["id"] == current_ticket_id and mesa_sin_uso(t) for t in backend.list_open_tickets()):
                    current_ticket_id = None  # refresh_ui toma un ticket normal
        except (SinConexion, ApiError):
            return
        dividir_btn.visible = mesas

    def inicio_en_mesas():
        """Fase AK: pagina inicial "Mesas" de la Caja 1; se ignora si el modo mesas esta apagado."""
        try:
            cfg_now = backend.config() if backend.is_remote else core_config.load_config()
        except (SinConexion, ApiError):
            return False
        return core_config.pagina_inicial(cfg_now) == "mesas"

    def make_table_handler(name):
        async def handler(e):
            open_table(name)
            await focus_search()

        return handler

    @guarded
    def open_table(name):
        """Deja la mesa como ticket activo (el servidor lo crea si estaba libre)."""
        nonlocal current_ticket_id
        current_ticket_id = backend.ticket_for_table(name)
        stock_bar.visible = False
        refresh_ui()
        return True

    def refresh_tables_grid():
        state = backend.tables_state()
        cards = []
        for m in state:
            ocupada = mesa_ocupada(m)
            is_current = m["ticket_id"] is not None and m["ticket_id"] == current_ticket_id
            lineas = [ft.Text(m["name"], size=18, weight=ft.FontWeight.BOLD, color=TEXT)]
            if ocupada:
                lineas.append(ft.Text(fmt_money(m["total"]), color=PRIMARY, font_family=MONO,
                                      weight=ft.FontWeight.W_700, size=14))
                lineas.append(ft.Text(hace_cuanto(m["created_at"]), color=MUTED, size=12))
            else:
                lineas.append(ft.Text("Sin productos" if is_current else "Libre", color=MUTED, size=12))
            cards.append(
                ft.Container(
                    content=ft.Column(lineas, spacing=2, tight=True),
                    bgcolor=SURFACE2 if is_current else WHITE,  # rellena, solo la que esta en pantalla
                    border=ft.Border.all(2 if is_current else 1, PRIMARY if (ocupada or is_current) else BORDER),
                    border_radius=12,
                    padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                    on_click=make_table_handler(m["name"]),
                    ink=True,
                )
            )
        ticket_list.controls = [ft.GridView(cards, runs_count=1, max_extent=190, child_aspect_ratio=1.9,
                                            spacing=8, run_spacing=8, expand=True)]

    def refresh_ticket_list():
        ticket_list.controls = []
        if tables_mode_on():
            try:
                refresh_tables_grid()
            except (SinConexion, ApiError) as exc:
                if isinstance(exc, ApiError) and exc.status != 401:
                    raise
                set_offline(str(exc) if isinstance(exc, ApiError) else None)
            new_ticket_btn.visible = False
            return
        new_ticket_btn.visible = True
        tarjetas_ticket.clear()
        try:
            open_tickets_now = backend.list_open_tickets()
        except (SinConexion, ApiError) as exc:
            if isinstance(exc, ApiError) and exc.status != 401:
                raise
            set_offline(str(exc) if isinstance(exc, ApiError) else None)
            return
        for t in open_tickets_now:
            tid = t["id"]
            is_current = tid == current_ticket_id
            if mesa_sin_uso(t) and not is_current:
                continue  # mesa que solo se toco en Modo restorán: no hay nada que cobrar
            texto_total = ft.Text(
                fmt_money(t["pending_total"]),
                color=TEXT if is_current else MUTED,
                font_family=MONO,
                size=13,
            )
            tarjetas_ticket[tid] = texto_total
            ticket_list.controls.append(
                ft.Container(
                    content=ft.Row(
                        [
                            ft.Icon(
                                ft.Icons.RECEIPT_LONG,
                                size=18,
                                color=PRIMARY if is_current else MUTED,
                            ),
                            ft.Text(
                                t["name"] or "",
                                color=TEXT,
                                weight=ft.FontWeight.BOLD if is_current else ft.FontWeight.W_600,
                                expand=True,
                                max_lines=2,
                                overflow=ft.TextOverflow.ELLIPSIS,
                            ),
                            texto_total,
                        ],
                        spacing=8,
                    ),
                    bgcolor=SURFACE2 if is_current else WHITE,
                    border=ft.Border.all(1.5 if is_current else 1, PRIMARY if is_current else BORDER),
                    border_radius=10,
                    padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                    on_click=make_load_handler(tid),
                    tooltip=None if t.get("table_name") else f'{t["name"]} · doble clic para ponerle nombre',
                    ink=True,
                )
            )

    @guarded
    def load_ticket(tid):
        nonlocal current_ticket_id
        if backend.get_ticket(tid) is None:
            return
        current_ticket_id = tid
        stock_bar.visible = False
        refresh_ui()

    def ensure_ticket():
        """Ticket activo. En solo lectura no se crea ninguno: puede quedar None
        (sin ticket la tabla sale vacia y Cobrar deshabilitado)."""
        nonlocal current_ticket_id
        if current_ticket_id is not None and backend.get_ticket(current_ticket_id) is not None:
            return current_ticket_id
        try:
            return _find_or_create_ticket()
        except (core_licencia.SoloLecturaError, ApiError) as exc:
            if not _is_read_only_error(exc):
                raise
            current_ticket_id = None
            return None

    def _find_or_create_ticket():
        nonlocal current_ticket_id
        # Modo mesas: sin mesa elegida se trabaja en "Mostrador" (la mesa fija).
        if tables_mode_on():
            current_ticket_id = backend.ticket_for_table(core_config.MOSTRADOR)
            return current_ticket_id
        # En modo cliente nunca se adopta un ticket abierto del servidor:
        # si no hay ticket en memoria, se crea uno nuevo.
        if backend.is_remote:
            current_ticket_id = backend.create_ticket(new_ticket_name())
            return current_ticket_id
        open_tickets = [t for t in backend.list_open_tickets() if not mesa_sin_uso(t)]
        if open_tickets:
            open_tickets.sort(key=lambda t: bool(t.get("table_name")))  # antes un ticket normal que una mesa
            current_ticket_id = open_tickets[0]["id"]
            return current_ticket_id
        current_ticket_id = backend.create_ticket(new_ticket_name())
        return current_ticket_id

    @guarded
    async def new_ticket(e):
        nonlocal current_ticket_id
        if blocked():
            return
        current_ticket_id = backend.create_ticket(new_ticket_name())
        stock_bar.visible = False
        refresh_ui()
        await focus_search()

    def ask_delete_ticket():
        if blocked():
            return
        ensure_ticket()

        def do_delete():
            nonlocal current_ticket_id
            descuentos_ticket.pop(current_ticket_id, None)
            backend.delete_ticket(current_ticket_id)
            if tables_mode_on():
                # La mesa vuelve a libre; se trabaja en Mostrador hasta tocar otra.
                current_ticket_id = backend.ticket_for_table(core_config.MOSTRADOR)
            else:
                remaining = [t for t in backend.list_open_tickets() if not mesa_sin_uso(t)]
                if remaining:
                    current_ticket_id = remaining[0]["id"]
                else:
                    current_ticket_id = backend.create_ticket(new_ticket_name())
            stock_bar.visible = False
            refresh_ui()

        ask_confirm("Eliminar ticket", "¿Eliminar este ticket sin cobrar?", do_delete)

    # ---------- Tabla y total ----------
    def make_qty_handler(item_id, delta):
        @guarded
        async def handler(e):
            if blocked():
                return
            item = backend.get_item(item_id)
            if item is None:
                return
            # Fase AE: una linea por peso sube o baja de a 50 g; nunca queda en
            # peso negativo: si no alcanza, se pide confirmar quitar la linea.
            step = PASO_GRAMOS if es_por_peso(item) else 1
            if delta < 0 and item["qty"] <= step:
                ask_delete_item(item_id)
                return
            backend.adjust_item_qty(item_id, delta * step)
            refresh_ui(rapido=True)
            await focus_search()

        return handler

    def refresh_envases(tid):
        """Fase AS: pinta depositos por linea y devoluciones del ticket, y guarda el neto.
        Sin envases en el ticket, la seccion no aparece."""
        env_state.update(neto=0, deposito=0, devoluciones=0, lineas=[])
        if tid is None:
            envases_box.visible = False
            return
        try:
            data = backend.envases_de_ticket(tid)
        except (SinConexion, ApiError):
            envases_box.visible = False
            return
        lineas, devs = data["lineas"], data["devoluciones"]
        env_state["activo"] = bool(lineas or devs)
        deposito = data["deposito"]
        dev_total = sum(d["monto"] for d in devs)
        env_state.update(neto=deposito - dev_total, deposito=deposito, devoluciones=dev_total, lineas=lineas)
        filas = []
        for l in lineas:
            filas.append(envase_linea_row(l))
        for d in devs:
            filas.append(ft.Row([
                ft.Text(f'Devolución envase · {d["nombre"]} × {d["cantidad"]}', color=TEXT, size=13, expand=True),
                ft.Text("-" + fmt_money(d["monto"]), color=TEXT, font_family=MONO),
                ft.IconButton(ft.Icons.CLOSE, icon_color=ERROR, icon_size=18, tooltip="Quitar devolución",
                              disabled=read_only(),
                              on_click=lambda e, did=d["id"]: quitar_devolucion(did)),
            ]))
        if deposito or dev_total:
            filas.append(ft.Row([ft.Text("Depósitos netos", color=TEXT, weight=ft.FontWeight.W_700, expand=True),
                                 ft.Text(fmt_money(deposito - dev_total), color=TEXT, font_family=MONO,
                                         weight=ft.FontWeight.W_700)]))
        envases_col.controls = filas
        envases_col.height = min(132, len(filas) * 50)  # tope: el resto se desplaza
        envases_box.visible = MOSTRAR_ENVASES and bool(lineas or devs)

    def envase_linea_row(l):
        """Una linea con envase: su monto, un toque para marcar que trajo todos y un campo parcial (0..corresponden)."""
        corresponden = l["corresponden"]
        campo = ft.TextField(value=str(l["traidos"]), width=70, height=44, color=TEXT, bgcolor=WHITE,
                             border=_outline(BORDER), keyboard_type=ft.KeyboardType.NUMBER, disabled=read_only(),
                             text_align=ft.TextAlign.CENTER, tooltip="Envases traídos (0 a los que corresponden)")

        def set_traidos(valor):
            try:
                backend.set_envases_traidos(l["item_id"], int(valor))
            except (ValueError, ApiError, core_licencia.SoloLecturaError) as exc:
                if _is_read_only_error(exc):
                    show_message(read_only_message(exc))
                elif isinstance(exc, ApiError) and exc.status not in (400, 409):
                    raise
                else:
                    show_message(str(exc))
            refresh_ui()

        campo.on_submit = lambda e: set_traidos(campo.value or "0")
        campo.on_blur = lambda e: set_traidos(campo.value or "0")
        return ft.Row([
            ft.Text(f'Depósito · {l["nombre"]}', color=TEXT, size=13, expand=True),
            ft.TextButton(f"Trajo {corresponden}", height=44, disabled=read_only() or l["traidos"] >= corresponden,
                          on_click=lambda e, c=corresponden: set_traidos(c), style=ft.ButtonStyle(color=PRIMARY)),
            campo,
            ft.Text(fmt_money(l["monto"]), color=TEXT, font_family=MONO, width=70, text_align=ft.TextAlign.RIGHT),
        ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def quitar_devolucion(dev_id):
        if blocked():
            return
        try:
            backend.quitar_devolucion_envase(dev_id)
        except (ApiError, core_licencia.SoloLecturaError) as exc:
            if _is_read_only_error(exc):
                show_message(read_only_message(exc))
                return
            if not (isinstance(exc, ApiError) and exc.status in (400, 404, 409)):
                raise
        refresh_ui()

    filas_ticket = {}  # {item_id: (firma, DataRow)} del ticket en pantalla
    linea_marcada = {"id": None}  # la que quita Suprimir: la ultima agregada, o la que se toque
    # 0.2.23 camino rapido de escaneo: lo que no cambia no se vuelve a
    # pedir ni a dibujar. En caja adicional cada pedido es un viaje por
    # la red y la pantalla se veia dibujarse.
    items_actuales = {"items": []}
    productos_cache = {}  # id -> producto, para el aviso de stock sin re-pedir
    ticket_cache = {"id": None, "name": "", "cliente": None}
    tarjetas_ticket = {}  # tid -> texto de total en la lista de tickets
    deshacer_pila = []  # [{tid, item_id, qty_antes, monto_antes}] ultimos agregados

    def pintar_linea_marcada():
        for item_id, (_firma, fila) in filas_ticket.items():
            fila.color = SURFACE2 if item_id == linea_marcada["id"] else None

    def marcar_linea(item_id):
        linea_marcada["id"] = item_id
        pintar_linea_marcada()
        page.update()
        _volver_al_buscador()

    def refresh_ui(rapido=False):
        """Refresca el ticket. `rapido` (0.2.23, escaneo): solo la linea y
        el total; lo que no cambia (lista de tickets, insignia de stock,
        licencia, cliente) no se vuelve a pedir ni a dibujar."""
        paint_guardado()
        try:
            if not (rapido and current_ticket_id is not None):
                ensure_ticket()
            items = backend.list_items(current_ticket_id) if current_ticket_id is not None else []
        except SinConexion:
            set_offline()
            page.update()
            return
        except ApiError as exc:
            if exc.status != 401:
                raise
            set_offline(str(exc))
            page.update()
            return
        if backend.is_remote:
            set_online()
        rows, filas, cambiada = [], {}, None
        for item in items:
            item_id = item["id"]
            # Agregar una linea no rehace las demas: con tickets largos era lo mas caro.
            firma = tuple(item.items())
            previa = filas_ticket.get(item_id)
            if previa is not None and previa[0] == firma:
                filas[item_id] = previa
                rows.append(previa[1])
                continue
            peso = es_por_peso(item)
            modo = PESO if peso else UNIDAD
            name_cell = ft.Text(item["product_name"], color=TEXT, weight=ft.FontWeight.W_600,
                            width=240, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                            tooltip=item["product_name"])
            qty_text = ft.Text(fmt_qty(item["qty"], modo), color=TEXT, font_family=MONO,
                               weight=ft.FontWeight.BOLD)
            if peso:
                # Fase AE: "0,350 kg × $9.990/kg" bajo el nombre; tocar el peso lo edita.
                name_cell = ft.Column(
                    [name_cell, ft.Text(fmt_linea(item["qty"], item["unit_price"], PESO), color=MUTED, size=12)],
                    spacing=0, tight=True,
                )
                qty_box = ft.Container(qty_text, width=84, alignment=ft.Alignment.CENTER, ink=True,
                                       tooltip="Cambiar peso", border_radius=6,
                                       on_click=make_weight_edit_handler(item_id))
            else:
                qty_box = ft.Container(qty_text, width=28, alignment=ft.Alignment.CENTER)
            cambiada = item_id  # nueva o con otra cantidad: queda marcada
            fila = (
                ft.DataRow(
                    on_select_change=lambda e, item_id=item_id: marcar_linea(item_id),
                    cells=[
                        ft.DataCell(name_cell),
                        ft.DataCell(
                            ft.Row(
                                [
                                    ft.IconButton(
                                        ft.Icons.REMOVE,
                                        icon_color=ICON,
                                        icon_size=16,
                                        tooltip=f"Quitar {PASO_GRAMOS} g" if peso else "Quitar uno",
                                        style=_qty_style(),
                                        on_click=make_qty_handler(item_id, -1),
                                    ),
                                    qty_box,
                                    ft.IconButton(
                                        ft.Icons.ADD,
                                        icon_color=ICON,
                                        icon_size=16,
                                        tooltip=f"Agregar {PASO_GRAMOS} g" if peso else "Agregar uno",
                                        style=_qty_style(),
                                        on_click=make_qty_handler(item_id, 1),
                                    ),
                                ],
                                spacing=2,
                            )
                        ),
                        ft.DataCell(
                            ft.Text(fmt_precio(item["unit_price"], modo), color=TEXT, font_family=MONO)
                        ),
                        ft.DataCell(
                            ft.Text(fmt_money(item["line_total"]), color=TEXT, font_family=MONO)
                        ),
                        ft.DataCell(
                            ft.IconButton(
                                ft.Icons.DELETE_OUTLINE,
                                icon_color=ERROR,
                                icon_size=19,
                                tooltip="Quitar línea",
                                on_click=lambda e, item_id=item_id: delete_item_directo(item_id),
                            )
                        ),
                    ]
                )
            )
            filas[item_id] = (firma, fila)
            rows.append(fila)
        filas_ticket.clear()
        filas_ticket.update(filas)
        if cambiada is not None:
            linea_marcada["id"] = cambiada
        elif linea_marcada["id"] not in filas:
            linea_marcada["id"] = items[-1]["id"] if items else None
        pintar_linea_marcada()
        table.rows = rows
        table.visible = bool(items)
        ticket_empty.visible = not items
        items_actuales["items"] = items
        subtotal = items_total(items)
        if env_state["activo"] or not rapido:
            refresh_envases(current_ticket_id)
        total = subtotal + env_state["neto"]
        # Descuento visible: el total de la tarjeta ya es el neto y Cobrar lo muestra.
        desc_ui.update(subtotal=subtotal, env_neto=env_state["neto"], hay_items=bool(items))
        paint_descuento_card()
        paint_total_descuento()
        if backend.is_remote:
            paint_basica()  # estado local: botones apagados sin la Caja 1
            if not rapido:
                revisar_licencia_caja1()
        # Fase AE: unidades y kilos por separado ("3 + 0,500 kg"), nunca sumados.
        items_lbl.value = resumen_cantidades(items)
        if rapido and ticket_cache["id"] == current_ticket_id:
            current = {"name": ticket_cache["name"],
                       "cliente_fiado_id": ticket_cache["cliente"]}
        else:
            current = backend.get_ticket(current_ticket_id) if current_ticket_id is not None else None
            ticket_cache.update(id=current_ticket_id,
                                name=(current or {}).get("name") or "",
                                cliente=(current or {}).get("cliente_fiado_id"))
            refresh_cliente_card(current)
        ticket_title.value = f'Ticket actual · {(current or {}).get("name") or ""}'.rstrip(" ·")
        # Fase AS: dividir y fiado bloqueados si el neto final es negativo (solo efectivo), con porque visible.
        neto_negativo = total < 0
        neto_aviso.visible = neto_negativo
        # Fase AS: boton "Devolver envases" solo si hay tipos configurados; sin tipos nada estorba.
        if not rapido:
            devolver_env_btn.visible = MOSTRAR_ENVASES and bool(envases_tipos(solo_activos=False)) and not read_only()
        product_ids = []
        for item in items:
            if item["product_id"] not in product_ids:
                product_ids.append(item["product_id"])
        if inventario_on():  # Fase AN: sin inventario no se avisa stock bajo
            if not rapido:
                productos_cache.clear()  # stock fresco tras cobrar o editar
            faltan = [pid for pid in product_ids if pid not in productos_cache]
            if faltan or not rapido:
                for prod in backend.get_products(product_ids if not rapido else faltan):
                    if prod:
                        productos_cache[prod["id"]] = prod
            messages = low_stock_messages(
                [productos_cache[pid] for pid in product_ids if pid in productos_cache], items)
        else:
            messages = []
        stock_text.value = " · ".join(messages)
        stock_bar.visible = bool(messages)
        deshacer_btn.disabled = not any(
            e["tid"] == current_ticket_id for e in deshacer_pila) or read_only()
        if rapido:
            # El total de la tarjeta del ticket se actualiza en su lugar,
            # sin rehacer la lista completa de tickets.
            texto_total = tarjetas_ticket.get(current_ticket_id)
            if texto_total is not None:
                texto_total.value = fmt_money(total)
        else:
            refresh_ticket_list()
            refrescar_insignia_stock()
        page.update()
        if rapido and cambiada is not None:
            _desplazar_a_ultima_linea()
        return cambiada

    def _desplazar_a_ultima_linea():
        # 0.2.23: la linea recien escaneada siempre a la vista, aunque el
        # ticket sea largo. Sin frenar el siguiente escaneo.
        async def ir():
            try:
                await ticket_scroll.scroll_to(offset=-1, duration=120)
            except Exception:
                pass
        _tarea(ir)

    def _registrar_agregado(item_id):
        """Guarda como estaba la linea antes de agregar, para Deshacer."""
        antes = next((i for i in items_actuales["items"] if i["id"] == item_id), None)
        deshacer_pila.append({
            "tid": current_ticket_id, "item_id": item_id,
            "qty_antes": antes["qty"] if antes else None,
            "monto_antes": antes.get("monto_fijo") if antes else None,
        })
        del deshacer_pila[:-50]  # solo los ultimos agregados de la sesion

    def deshacer_ultimo(e=None):
        """0.2.23: deshace el ultimo escaneo/agregado de este ticket: si la
        linea era nueva se quita; si sumo cantidad, vuelve a la anterior."""
        if blocked():
            return
        for i in range(len(deshacer_pila) - 1, -1, -1):
            if deshacer_pila[i]["tid"] == current_ticket_id:
                entrada = deshacer_pila.pop(i)
                break
        else:
            return
        try:
            if entrada["qty_antes"] is None:
                backend.remove_item(entrada["item_id"])
            else:
                backend.update_item_qty(entrada["item_id"], entrada["qty_antes"],
                                        monto_fijo=entrada["monto_antes"])
        except (SinConexion, ApiError, ValueError, PermissionError,
                core_licencia.SoloLecturaError):
            pass  # la linea ya no estaba: se refresca y listo
        refresh_ui(rapido=True)
        _volver_al_buscador()

    def delete_item_directo(item_id):
        """Deshacer rápido: quitar la línea de un toque, sin diálogos."""
        if blocked():
            return
        backend.remove_item(item_id)
        refresh_ui(rapido=True)
        _volver_al_buscador()

    def ask_delete_item(item_id):
        if blocked():
            return
        item = backend.get_item(item_id)
        if item is None:
            return

        def do_delete():
            try:
                backend.remove_item(item_id)
            except SinConexion:
                set_offline()
                page.update()
                return
            except (ApiError, ValueError, core_licencia.SoloLecturaError, PermissionError) as exc:
                show_message(read_only_message(exc) if _is_read_only_error(exc) else str(exc))
                return
            refresh_ui()
            _volver_al_buscador()

        ask_confirm("Quitar línea", f'¿Quitar "{item["product_name"]}" del ticket?', do_delete)

    def ask_clear_ticket():
        if blocked():
            return
        ensure_ticket()
        items = backend.list_items(current_ticket_id)
        if not items:
            show_message("El ticket ya está vacío.")
            return

        def do_clear():
            backend.clear_ticket(current_ticket_id)
            stock_bar.visible = False
            deshacer_pila[:] = [e for e in deshacer_pila if e["tid"] != current_ticket_id]
            refresh_ui()
            _volver_al_buscador()

        ask_confirm(
            "Limpiar ticket",
            f"¿Vaciar todo el ticket (Total: {fmt_money(items_total(items))})?",
            do_clear,
        )

    # ---------- Grilla de productos ----------
    def make_grid_handler(product):
        async def handler(e):
            # Como al escanear: se agrega, el buscador se limpia y la
            # grilla se esconde para seguir con el siguiente producto.
            search_input.value = ""
            refresh_grid()
            add_product(product)
            await focus_search()

        return handler

    def make_foto_handler(product):
        async def handler(e):
            await abrir_vista("productos").open_foto_dialog(product, backend)  # al cambiar refresca la grilla

        return handler

    grilla_pintada = {"firma": None}
    busqueda = {"texto": "", "productos": [], "total": 0, "indice": 0,
                "error": None, "secuencia": 0}

    def _pintar_resultados():
        shown = busqueda["productos"]
        total_matches = busqueda["total"]
        q = busqueda["texto"]
        error_busqueda = busqueda["error"]
        inventario = inventario_on()

        def fila(p, indice):
            stock = int(p.get("stock") or 0)
            con_stock = (inventario and not p.get("es_pack")
                         and p.get("lleva_inventario", True))
            low = con_stock and int(p.get("min_stock") or 0) > 0 and stock <= int(p.get("min_stock") or 0)
            code = (p.get("barcode") or "").strip()
            corto = (p.get("codigo_corto") or "").strip().upper()
            modo = p.get("sale_mode") or UNIDAD
            partes = (([f"#{corto}"] if corto else [])
                      + ([f"Cód. {code}"] if code else [])
                      + ([f"Stock {'aprox. ' if p.get('stock_estimado') else ''}{fmt_qty(stock, modo)}"]
                         if con_stock else [])
                      + (["Pack"] if p.get("es_pack") else [])
                      + (["Granel"] if modo == PESO else [])
                      + (["Stock bajo"] if low else []))
            destacado = indice == busqueda["indice"]
            textos = ft.Column([
                ft.Text(p["name"], color=TEXT, weight=ft.FontWeight.BOLD, size=13.5,
                        max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                ft.Text(" · ".join(partes), color=MUTED, size=11.5, max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS, visible=bool(partes)),
            ], spacing=0, tight=True, expand=True)
            controles = [textos]
            data = fotos_de.get(p["id"])
            if data is not None:
                controles.insert(0, foto_img(data, 38, 38))
            controles.append(ft.Text(
                fmt_precio(p["sale_price"], modo), color=PRIMARY,
                weight=ft.FontWeight.BOLD, size=15, font_family=MONO))
            return ft.Container(
                content=ft.Row(controles, spacing=10,
                               vertical_alignment=ft.CrossAxisAlignment.CENTER),
                bgcolor=SURFACE2 if destacado else WHITE,
                border=ft.Border.all(2 if destacado else 1, PRIMARY if destacado else BORDER),
                border_radius=10,
                padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                on_click=make_grid_handler(p),
                on_long_press=make_foto_handler(p) if core_session.es_admin() and not is_common_product(p) else None,
                ink=True,
            )

        fotos_de = {}
        if not (backend.is_remote and not conn["online"]):
            # Solo las primeras filas visibles: no cargar fotos que no se ven.
            for p in shown[:3]:
                if p.get("foto"):
                    data = backend.foto(p["foto"])
                    if data is not None:
                        fotos_de[p["id"]] = data
        firma = ([tuple(p.items()) for p in shown], sorted(fotos_de), inventario,
                 core_session.es_admin(), busqueda["indice"])
        if firma != grilla_pintada["firma"]:
            grilla_pintada["firma"] = firma
            grid.controls = [fila(p, i) for i, p in enumerate(shown)]
        grid_box.visible = True
        grid.visible = bool(shown)
        grid_hint.visible = True  # el tip queda siempre bajo la barra
        sin_conexion = backend.is_remote and not conn["online"]
        grid_empty.visible = total_matches == 0 and bool(q or error_busqueda or sin_conexion)
        if error_busqueda:
            grid_empty.value = error_busqueda
        elif sin_conexion:
            grid_empty.value = "Sin conexión con la Caja 1. Toca Reintentar arriba."
        elif q.startswith("#"):
            grid_empty.value = f'Código no encontrado: {q}. Revisa el código después del #.'
        elif q:
            grid_empty.value = f'Sin resultados para "{q}". Revisa el nombre o el código.'
        grid_info.visible = total_matches > GRID_LIMIT
        grid_info.value = (
            f"Mostrando {GRID_LIMIT} de {total_matches} coincidencias. "
            "Escribe más del nombre o el código para acotar. "
            "Flechas para elegir y Enter para agregar."
        )

    def refresh_grid():
        q = (search_input.value or "").strip()
        error_busqueda = None
        try:
            shown, total_matches = search_grid_products(q)
        except (SinConexion, ApiError) as exc:
            if isinstance(exc, ApiError) and exc.status != 401:
                raise
            set_offline(str(exc) if isinstance(exc, ApiError) else None)
            shown, total_matches = [], 0
        except Exception as exc:
            registro_errores.registrar("Buscar productos", exc)
            shown, total_matches = [], 0
            error_busqueda = ("No se pudo buscar. Revisa la conexión con la "
                              "Caja 1 y vuelve a escribir.")
        busqueda.update(texto=q, productos=shown, total=total_matches,
                        indice=0, error=error_busqueda)
        _pintar_resultados()

    def mover_resultado(delta):
        if not busqueda["productos"]:
            return
        busqueda["indice"] = max(0, min(len(busqueda["productos"]) - 1,
                                        busqueda["indice"] + delta))
        _pintar_resultados()
        page.update()

    def on_search_change(e):
        import time as _time
        if lector.feed(search_input.value, _time.monotonic()) == "ocultar":
            busqueda["secuencia"] += 1  # el escaneo nunca espera
            if search_input.value:
                search_input.value = ""
                page.update()
            return
        busqueda["secuencia"] += 1
        secuencia = busqueda["secuencia"]
        if not (search_input.value or "").strip():
            refresh_grid()
            page.update()
            return
        run_task = getattr(page, "run_task", None)
        if run_task is None:
            refresh_grid()
            page.update()
            return
        async def buscar_despues():
            await asyncio.sleep(0.1)
            if secuencia != busqueda["secuencia"]:
                return
            refresh_grid()
            page.update()
        run_task(buscar_despues)

    @guarded
    def add_product(product):
        if blocked():
            return
        if es_por_peso(product):
            # Fase AE: tocar, buscar o escanear un producto por peso no agrega
            # 1 unidad: se pide el peso.
            open_weight_dialog(product)
            return
        add_quantity(product, 1)

    def add_quantity(product, qty, monto_fijo=None):
        """Agrega qty (unidades, o gramos si es por peso) y avisa si el stock queda bajo."""
        nonlocal current_ticket_id
        if current_ticket_id is None:
            ensure_ticket()
        try:
            item_id = backend.add_item(current_ticket_id, product["id"], qty, product["sale_price"],
                                       monto_fijo=monto_fijo)
        except (ValueError, ApiError) as exc:
            if isinstance(exc, ApiError) and exc.status != 404:
                raise
            # El ticket ya no existia (otra caja lo cerro): se toma otro y
            # se agrega ahi, sin perder el escaneo.
            current_ticket_id = None
            ensure_ticket()
            item_id = backend.add_item(current_ticket_id, product["id"], qty, product["sale_price"],
                                       monto_fijo=monto_fijo)
        _registrar_agregado(item_id)
        if product.get("envase_tipo_id"):
            env_state["activo"] = True  # el deposito entra al total al tiro
        if "stock" in product:  # el aviso de stock no re-pide este producto
            productos_cache[product["id"]] = product
        _sonar(True)
        refresh_ui(rapido=True)

    # ---------- Venta por peso (Fase AE) ----------
    def open_weight_dialog(product, item=None):
        """Pide el peso: gramos (350) o kilos (0,350). Muestra el total antes de
        confirmar. Sin `item` agrega al ticket; con `item` cambia el peso de esa linea."""
        precio = int(item["unit_price"] if item else product["sale_price"])
        nombre = item["product_name"] if item else product["name"]
        peso_in = ft.TextField(
            helper_max_lines=4,
            helper_style=ft.TextStyle(color=MUTED),
            autofocus=True,
            color=TEXT,
            label_style=ft.TextStyle(color=MUTED),
            hint_style=ft.TextStyle(color=MUTED),
            bgcolor=WHITE,
            border=_outline(),
            keyboard_type=ft.KeyboardType.NUMBER,
        )
        modo = {"por_monto": True}

        def poner_modo(por_monto):
            modo["por_monto"] = por_monto
            peso_in.label = "Monto ($)" if por_monto else "Peso (en gramos)"
            peso_in.hint_text = "Ej. 1000 de pan" if por_monto else "Gramos (350) o kilos (0,350)"
            peso_in.helper = ("Escribe cuánto quieres cobrar; se calculan los gramos."
                              if por_monto else
                              "Escribe los gramos, por ejemplo 350. También acepta kilos con coma: 0,350.")
            peso_in.value = ""
            for c, pm in ((chip_peso, False), (chip_monto, True)):
                c.bgcolor = PRIMARY if pm == por_monto else SURFACE2
                c.content.color = PRIMARY_TEXT if pm == por_monto else TEXT

        def _chip_modo(nombre, por_monto):
            def handler(e):
                poner_modo(por_monto)
                update_preview()
            return ft.Container(
                ft.Text(nombre, size=13.5, weight=ft.FontWeight.BOLD),
                border_radius=999, padding=ft.Padding.symmetric(horizontal=14, vertical=8),
                on_click=handler, ink=True)
        chip_peso = _chip_modo("Por peso", False)
        chip_monto = _chip_modo("Por monto", True)
        # 0.2.12 (Sofia): lo nuevo parte por monto; una linea se cambia como se ingreso.
        fijo = item.get("monto_fijo") if item else None
        poner_modo(item is None or fijo is not None)
        if item:
            # Siempre con 3 decimales: "2" se leeria como 2 gramos, "2,000" son 2 kg.
            peso_in.value = str(fijo) if fijo is not None else f'{int(item["qty"]) // 1000},{int(item["qty"]) % 1000:03d}'
        preview = ft.Text("", size=18, weight=ft.FontWeight.BOLD, color=PRIMARY)
        error = ft.Text("", color=ERROR)
        confirm_btn = ft.FilledButton("Agregar" if item is None else "Guardar",
                                      style=_state_style(PRIMARY, PRIMARY_TEXT))
        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(f"{nombre} · {fmt_precio(precio, PESO)}", color=TEXT),
            content=ft.Column([ft.Row([chip_monto, chip_peso], spacing=8), peso_in, preview, error], tight=True, width=360),
            bgcolor=WHITE,
        )

        def update_preview(e=None):
            if modo["por_monto"]:
                gramos, _monto, msg = monto_peso_preview(peso_in.value, precio)
            else:
                gramos, msg = peso_preview(peso_in.value, precio)
            preview.value = msg if gramos else ""
            error.value = "" if gramos else msg
            confirm_btn.disabled = gramos is None
            page.update()

        @guarded
        async def confirm(e=None):
            if modo["por_monto"]:
                gramos, monto, msg = monto_peso_preview(peso_in.value, precio)
            else:
                gramos, msg = peso_preview(peso_in.value, precio)
                monto = None
            if gramos is None:
                error.value = msg or "Escribe el peso o el monto."
                page.update()
                return
            close_dialog(dlg)
            if item is None:
                add_quantity(product, gramos, monto_fijo=monto)
            else:
                backend.update_item_qty(item["id"], gramos, monto_fijo=monto)
                refresh_ui(rapido=True)
            await focus_search()

        peso_in.on_change = update_preview
        peso_in.on_submit = confirm
        confirm_btn.on_click = confirm
        dlg.data = {"cancelar_cobro": lambda e: close_dialog(dlg)}
        dlg.actions = [
            confirm_btn,
            ft.TextButton("Cancelar (Esc)", on_click=lambda e: close_dialog(dlg), style=ft.ButtonStyle(color=PRIMARY)),
        ]
        update_preview()
        open_dialog(dlg)

    def make_weight_edit_handler(item_id):
        """Tocar el peso de una linea por peso abre el mismo dialogo para cambiarlo."""
        def handler(e=None):
            if blocked():
                return
            item = backend.get_item(item_id)
            if item is not None:
                open_weight_dialog(None, item=item)

        return handler

    # ---------- Busqueda ----------
    @guarded
    async def add_item_by_search(e):
        escaneo = lector.ocultando
        q = lector.tomar_codigo(search_input.value).strip()
        busqueda["secuencia"] += 1  # Enter/escaneo cancela la espera manual
        if not q:
            await focus_search()
            return
        if q == "0" and not _codigo_cero_es_producto():
            search_input.value = ""
            refresh_grid()
            if basica():
                show_message(f"{motivo_basica()}: no se puede agregar un Producto común.")
            else:
                open_common_dialog()
            return
        kind, result = find_product(q)
        if kind == "many":
            # Enter agrega el destacado de la lista visible; si la lista era
            # de otro texto, el primero de la búsqueda fresca.
            if busqueda["texto"] == q and busqueda["productos"]:
                result = busqueda["productos"][busqueda["indice"]]
            else:
                result = result[0]
            kind = "one"
        if kind == "none":
            _sonar(False)
            if escaneo:
                # Escaneo desconocido: limpia para el siguiente código.
                search_input.value = ""
                refresh_grid()
            else:
                # Escrito a mano: conserva el texto para corregirlo.
                search_input.value = q
                refresh_grid()
            if q.startswith("#"):
                show_message(f"Código no encontrado: {q}. Revisa el código después del #.")
            elif " " in q or backend.is_remote or read_only() or not core_session.es_admin():
                show_message(f"No encontrado: {q}. Revisa el nombre o el código.")
            else:
                offer_create_with_code(q)
            await focus_search()
            return
        search_input.value = ""
        refresh_grid()
        add_product(result)
        await focus_search()

    def _codigo_cero_es_producto():
        """0 abre «Producto común», salvo que el local tenga un producto con ese codigo."""
        p = backend.find_product_by_exact_code_or_name("0")
        return p is not None and not is_common_product(p)

    def offer_create_with_code(code):
        """Código desconocido: avisa y ofrece crear el producto con el código ya cargado."""
        dlg = ft.AlertDialog(
            title=ft.Text("Mi POS", color=TEXT),
            content=ft.Text(f"No encontrado: {code}\n\nNingún producto tiene ese código.", color=TEXT),
            bgcolor=WHITE,
        )

        async def create(e):
            close_dialog(dlg)
            search_input.value = ""
            apply_view("productos")
            await abrir_vista("productos").open_new_with_barcode(code)

        dlg.actions = [
            ft.TextButton("Crear producto con este código", on_click=create,
                          style=ft.ButtonStyle(color=PRIMARY)),
            ft.TextButton("Cerrar", autofocus=True, on_click=lambda e: close_dialog(dlg),
                          style=ft.ButtonStyle(color=PRIMARY)),
        ]
        open_dialog(dlg)

    search_input.on_submit = add_item_by_search
    search_input.on_change = on_search_change

    # ---------- Consultar precio (0.2.20, solo lectura) ----------
    def open_consultar_precio(e=None):
        """«¿Cuánto cuesta esto?» sin agregar al ticket ni modificar nada.

        Busca por nombre o código, o escaneando con el lector; al elegir (o al
        escanear un código exacto) el precio se ve grande. Cerrar vuelve al POS
        tal como estaba: open_dialog devuelve el foco al buscador al cerrarse.
        Para cajero y admin; en caja adicional consulta la Caja 1 o, sin
        conexión, la copia local, igual que la búsqueda para vender.
        """
        lector_consulta = LectorRafaga()
        campo = ft.TextField(
            label="Buscar por nombre o código",
            hint_text="Escribe o pasa el lector…",
            autofocus=True, color=TEXT, bgcolor=WHITE,
            label_style=ft.TextStyle(color=MUTED), hint_style=ft.TextStyle(color=MUTED),
            prefix_icon=ft.Icons.SEARCH, border=_outline(),
        )
        aviso = ft.Text(TIP_BUSQUEDA, color=MUTED, size=12)
        resultados = ft.Column(spacing=4, tight=True, scroll=ft.ScrollMode.AUTO, height=320)
        detalle = ft.Column(spacing=2, tight=True, visible=False)
        dlg = ft.AlertDialog(
            modal=True, bgcolor=WHITE,
            title=ft.Text("Consultar precio", color=TEXT),
            content=ft.Column([campo, aviso, resultados, detalle], spacing=8, tight=True, width=420),
        )

        def mostrar_detalle(product):
            d = consultar_precio_detalle(product, inventario=inventario_on())
            partes = ([f"#{d['codigo_corto']}"] if d["codigo_corto"] else []) + \
                ([f"Cód. {d['codigo']}"] if d["codigo"] else [])
            if d["categoria"]:
                partes.append(d["categoria"])
            if d["stock"]:
                partes.append(d["stock"])
            if d["pack"]:
                partes.append("Pack")
            if d["granel"]:
                partes.append("Granel")
            detalle.controls = [
                ft.Text(d["nombre"], color=TEXT, size=18, weight=ft.FontWeight.BOLD),
                ft.Text(d["precio"], color=PRIMARY, size=44, weight=ft.FontWeight.BOLD,
                        font_family=MONO),
                ft.Text(" · ".join(partes), color=MUTED, size=13.5, visible=bool(partes)),
            ]
            detalle.visible = True
            resultados.controls = []
            aviso.value = "Consulta otro producto o cierra para volver a vender."
            page.update()

        def fila_resultado(p):
            d = consultar_precio_detalle(p, inventario=inventario_on())
            sub = " · ".join(x for x in (f"#{d['codigo_corto']}" if d["codigo_corto"] else None,
                                         f"Cód. {d['codigo']}" if d["codigo"] else None,
                                         d["categoria"], d["stock"],
                                         "Pack" if d["pack"] else None,
                                         "Granel" if d["granel"] else None) if x)
            return ft.Container(
                content=ft.Row(
                    [ft.Column([ft.Text(d["nombre"], color=TEXT, weight=ft.FontWeight.BOLD, size=14,
                                        max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                                ft.Text(sub, color=MUTED, size=12, visible=bool(sub), max_lines=1,
                                        overflow=ft.TextOverflow.ELLIPSIS)],
                               spacing=0, tight=True, expand=True),
                     ft.Text(d["precio"], color=PRIMARY, weight=ft.FontWeight.BOLD, size=15,
                             font_family=MONO)],
                    spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                bgcolor=SURFACE2, border=ft.Border.all(1, BORDER), border_radius=10,
                padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                on_click=lambda e, p=p: mostrar_detalle(p), ink=True)

        def buscar(texto, exacto=False):
            """exacto=True al Enter/escanear: un solo producto se muestra al tiro."""
            q = (texto or "").strip()
            detalle.visible = False
            if not q:
                resultados.controls = []
                aviso.value = TIP_BUSQUEDA
                page.update()
                return
            try:
                if exacto:
                    kind, result = find_product(q)
                    if kind in ("one", "many"):
                        mostrar_detalle(result if kind == "one" else result[0])
                        return
                    if kind == "none":
                        resultados.controls = []
                        aviso.value = f"No encontrado: {q}. Revisa el código o búscalo por nombre."
                        page.update()
                        return
                mostrados, total = consultar_precio_buscar(q)
            except (SinConexion, ApiError) as exc:
                if isinstance(exc, ApiError) and exc.status != 401:
                    raise
                set_offline(str(exc) if isinstance(exc, ApiError) else None)
                resultados.controls = []
                aviso.value = "Sin conexión con la Caja 1 y sin copia en esta caja: no se puede consultar."
                page.update()
                return
            except Exception as exc:
                registro_errores.registrar("Consultar precio", exc)
                resultados.controls = []
                aviso.value = "No se pudo consultar. Revisa la conexión con la Caja 1 y vuelve a escribir."
                page.update()
                return
            resultados.controls = [fila_resultado(p) for p in mostrados]
            if not mostrados:
                aviso.value = f'Sin resultados para "{q}". Revisa el nombre o el código.'
            elif total > len(mostrados):
                aviso.value = (f"Mostrando {len(mostrados)} de {total} coincidencias. "
                               "Escribe más del nombre o el código para acotar.")
            else:
                aviso.value = "Toca un producto para ver su precio en grande."
            page.update()

        secuencia_consulta = {"n": 0}

        def on_change_consulta(e=None):
            import time as _time
            if lector_consulta.feed(campo.value, _time.monotonic()) == "ocultar":
                secuencia_consulta["n"] += 1
                if campo.value:
                    campo.value = ""
                    page.update()
                return
            secuencia_consulta["n"] += 1
            secuencia = secuencia_consulta["n"]
            run_task = getattr(page, "run_task", None)
            if run_task is None or not (campo.value or "").strip():
                buscar(campo.value)
                return
            async def buscar_despues():
                await asyncio.sleep(0.1)
                if secuencia == secuencia_consulta["n"]:
                    buscar(campo.value)
            run_task(buscar_despues)

        async def on_submit_consulta(e=None):
            escaneo = lector_consulta.ocultando
            q = lector_consulta.tomar_codigo(campo.value)
            secuencia_consulta["n"] += 1
            campo.value = "" if escaneo else q
            buscar(q, exacto=True)
            if detalle.visible:
                campo.value = ""
            try:
                await campo.focus()
            except Exception:
                pass

        async def consultar_otro(e=None):
            secuencia_consulta["n"] += 1
            campo.value = ""
            buscar("")
            try:
                await campo.focus()
            except Exception:
                pass

        campo.on_change = on_change_consulta
        campo.on_submit = on_submit_consulta
        dlg.actions = [
            ft.TextButton("Consultar otro", on_click=consultar_otro,
                          style=ft.ButtonStyle(color=PRIMARY)),
            ft.TextButton("Cerrar (Esc)", on_click=lambda e: close_dialog(dlg),
                          style=ft.ButtonStyle(color=PRIMARY)),
        ]
        open_dialog(dlg)

    # ---------- Cobro ----------
    @guarded
    def after_charge(mesa=None):
        """Tras cobrar: siempre crea un ticket nuevo, nunca reutiliza uno vacio."""
        nonlocal current_ticket_id
        try:
            if tables_mode_on():
                # La mesa cobrada ya quedo libre; se vuelve a Mostrador (sin ticket suelto fuera de la grilla).
                current_ticket_id = backend.ticket_for_table(core_config.MOSTRADOR)
            else:
                current_ticket_id = backend.create_ticket(new_ticket_name())
        except (core_licencia.SoloLecturaError, ApiError) as exc:
            if not _is_read_only_error(exc):
                raise
            current_ticket_id = None  # 0.2.12: la licencia vencio durante el corte; lo cobrado no queda en pantalla
        stock_bar.visible = False
        refresh_hoy()
        refresh_ui()
        # Buscador siempre listo: foco de vuelta tras cobrar.
        run_task = getattr(page, "run_task", None)
        if run_task is not None:
            try:
                run_task(focus_search)
            except Exception:
                pass
        # Fase AK: con pagina inicial Mesas, cobrar una mesa (no Mostrador) vuelve al salon.
        if mesa and mesa != core_config.MOSTRADOR and inicio_en_mesas():
            apply_view("mesas")

    # ---------- Boleta (comprobante interno): imprimir y enviar ----------
    def _field(label, value="", **kwargs):
        return ft.TextField(
            label=label,
            value="" if value is None else str(value),
            color=TEXT,
            label_style=ft.TextStyle(color=MUTED),
            bgcolor=WHITE,
            border=_outline(BORDER),
            **kwargs,
        )

    # ---------- Producto comun ----------
    def open_common_dialog():
        if blocked():
            return

        def entero(txt):
            """'1.500', '$1500' -> 1500; vacio -> None; texto no numerico -> -1 (invalido)."""
            if not (txt or "").strip():
                return None
            n = parse_money(txt)
            return -1 if n is None else n

        nombre = _field("Nombre (opcional)", autofocus=True)
        cantidad = _field("Cantidad", "1", width=120)
        precio = _field("Precio", width=160)
        costo = _field("Costo (opcional)", width=160)
        error = ft.Text("", color=ERROR, size=13, visible=False)
        ayuda = ft.Text(
            "Si no sabes el costo, déjalo vacío: la venta cuenta igual y la ganancia de este ítem queda en $0.",
            color=MUTED,
            size=12.5,
        )
        dlg = ft.AlertDialog(
            title=ft.Text("Producto común", color=TEXT),
            content=ft.Column(
                [nombre, ft.Row([cantidad, precio, costo], spacing=10), ayuda, error],
                tight=True,
                width=520,
            ),
            bgcolor=WHITE,
        )

        def fail(msg):
            error.value = msg
            error.visible = True
            page.update()

        def accept(e=None):
            qty, price, cost = entero(cantidad.value), entero(precio.value), entero(costo.value)
            if qty is None or qty < 1:
                return fail("La cantidad debe ser un número entero mayor que 0.")
            if price is None or price < 1:
                return fail("El precio debe ser un número entero mayor que 0.")
            if cost == -1:
                return fail("El costo, si lo escribes, debe ser un número entero de 0 o más.")
            gain = price - cost if cost is not None else 0
            try:
                ensure_ticket()
                item_id = backend.add_common_item(current_ticket_id, nombre.value, qty, price, gain)
            except SinConexion:
                close_dialog(dlg)
                set_offline()
                page.update()
                return
            except core_licencia.SoloLecturaError as exc:
                return fail(exc.mensaje)
            except ApiError as exc:
                if exc.status == 401:
                    close_dialog(dlg)
                    set_offline(str(exc))
                    page.update()
                    return
                return fail(str(exc))
            except ValueError as exc:
                return fail(str(exc))
            _registrar_agregado(item_id)
            _sonar(True)
            close_dialog(dlg)
            refresh_ui(rapido=True)

        for tf in (nombre, cantidad, precio, costo):
            tf.on_submit = accept
        dlg.data = {"cancelar_cobro": lambda e: close_dialog(dlg)}
        dlg.actions = [
            ft.FilledButton(
                "Agregar", on_click=accept, style=_state_style(PRIMARY, PRIMARY_TEXT, radius=10)
            ),
            ft.TextButton("Cancelar (Esc)", on_click=lambda e: close_dialog(dlg), style=ft.ButtonStyle(color=PRIMARY)),
        ]
        open_dialog(dlg)

    def receipt_for(sale_id, received):
        return backend.receipt(sale_id, received)

    async def print_sale(sale_id, received, avisar=False):
        """Imprime sin frenar la venta siguiente (0.2.13). `avisar`: tambien si salio bien,
        cuando la persona pidio imprimir desde «Último comprobante».

        Si la impresora falla, el aviso queda en la pantalla de venta (no un
        cuadro que cerrar) y dice donde reintentar: «Último comprobante» o
        Reportes > Ventas > detalle de la venta.
        """
        _cfg, boleta_cfg, _smtp = bol.load_settings()
        try:
            data = receipt_for(sale_id, received)
            await asyncio.to_thread(bol.print_receipt, data, boleta_cfg)
        except Exception as exc:  # BoletaError, driver o cola de impresion de Windows (print_receipt ya lo registro)
            venta_aviso_text.value = (
                f"No se pudo imprimir: {exc} La venta quedó registrada; "
                "reintenta desde «Último comprobante» o en Reportes, en el detalle de la venta.")
        else:
            if not avisar:
                return
            venta_aviso_text.value = "Comprobante enviado a imprimir."
        venta_aviso.visible = True
        page.update()

    # FilePicker es un Service: al construirlo se registra solo en la pagina
    # (no va en page.overlay). save_file es async: quien lo llama debe ser
    # async def y hacer await.
    receipt_picker = ft.FilePicker()

    async def save_sale_pdf(sale_id, received):
        # Primero la ruta: si la persona cancela no se genera ningun PDF.
        try:
            path = await receipt_picker.save_file(
                dialog_title="Guardar comprobante",
                file_name=bol.nombre_archivo({"created_at": datetime.now().strftime("%Y-%m-%d %H:%M")}),
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["pdf"],
            )
        except Exception as exc:
            show_message(f"No se pudo abrir el diálogo para guardar: {exc}")
            return
        if not path:
            return
        _cfg, boleta_cfg, _smtp = bol.load_settings()
        try:
            # Mismos datos que print_sale: el PDF y el impreso salen iguales.
            data = receipt_for(sale_id, received)
            saved = bol.build_pdf(data, path=path, paper_mm=int(boleta_cfg.get("paper_mm") or 80))
        except Exception as exc:
            show_message(f"No se pudo guardar el comprobante: {exc}")
            return
        if not os.path.isfile(saved):
            show_message(f"No se pudo guardar el comprobante en {path}.")
            return
        show_message(f"Comprobante guardado en {saved}")

    def ask_email_sale(sale_id, received):
        _cfg, _boleta, smtp_cfg = bol.load_settings()
        to_input = _field("Correo del cliente", autofocus=True, keyboard_type=ft.KeyboardType.EMAIL)
        status = ft.Text("", color=ERROR)
        dlg = ft.AlertDialog(
            title=ft.Text("Enviar comprobante por correo", color=TEXT),
            bgcolor=WHITE,
        )
        smtp_ok = bol.smtp_is_configured(smtp_cfg)
        hint = (
            f'Se envía desde {smtp_cfg.get("sender") or smtp_cfg.get("user")} con el PDF adjunto.'
            if smtp_ok
            else "El envío directo no está configurado: usa «Abrir programa de correo» "
            "o actívalo en Configuración."
        )
        dlg.content = ft.Column(
            [to_input, ft.Text(hint, color=MUTED, size=12), status], tight=True, width=380
        )

        def validate():
            to = (to_input.value or "").strip()
            if not bol.is_valid_email(to):
                status.value = "Escribe un correo válido, por ejemplo cliente@correo.cl."
                page.update()
                return None
            return to

        async def send_smtp(e):
            to = validate()
            if to is None:
                return
            send_btn.disabled = True
            status.color = MUTED
            status.value = "Enviando…"
            page.update()
            try:
                data = receipt_for(sale_id, received)
                pdf_path = bol.build_pdf(data, paper_mm=80)
                await asyncio.to_thread(bol.send_email_smtp, smtp_cfg, to, data, pdf_path)
            except bol.BoletaError as exc:
                send_btn.disabled = False
                status.color = ERROR
                status.value = str(exc)
                page.update()
                return
            close_dialog(dlg)
            show_message(f"Comprobante enviado a {to}.")

        def open_mail_client(e):
            to = validate()
            if to is None:
                return
            data = receipt_for(sale_id, received)
            webbrowser.open(bol.mailto_url(to, data))
            close_dialog(dlg)

        send_btn = ft.FilledButton(
            "Enviar", on_click=send_smtp, style=_state_style(PRIMARY, PRIMARY_TEXT, radius=10),
            disabled=not smtp_ok,
        )
        to_input.on_submit = send_smtp if smtp_ok else open_mail_client
        dlg.actions = [
            send_btn,
            ft.TextButton("Abrir programa de correo", on_click=open_mail_client,
                          style=ft.ButtonStyle(color=PRIMARY)),
            ft.TextButton("Cancelar", on_click=lambda e: close_dialog(dlg),
                          style=ft.ButtonStyle(color=PRIMARY)),
        ]
        open_dialog(dlg)

    def registrar_venta_cobrada(sale_id, summary, received, titulo="Venta cobrada"):
        """Tras cobrar no sale cuadro ni aviso: el foco vuelve a la barra de
        busqueda para el siguiente cliente. El resumen con el vuelto queda en
        "Último comprobante" (columna derecha), donde tambien se imprime o guarda.
        """
        last_sale.update(sale_id=sale_id, summary=summary, received=received, titulo=titulo)
        last_receipt_btn.visible = True
        venta_aviso.visible = False  # una falla de impresion anterior ya no aplica
        page.update()

    def abrir_ultimo_comprobante(sale_id, summary, received, titulo="Último comprobante"):
        """Comprobante de la ultima venta, solo cuando la cajera lo pide."""
        dlg = ft.AlertDialog(
            title=ft.Text(titulo, color=TEXT),
            content=ft.Text(summary, color=TEXT),
            bgcolor=WHITE,
        )

        async def do_print(e):
            close_dialog(dlg)
            await print_sale(sale_id, received, avisar=True)

        async def do_save(e):
            close_dialog(dlg)
            await save_sale_pdf(sale_id, received)

        def do_email(e):
            close_dialog(dlg)
            ask_email_sale(sale_id, received)

        actions = [
            ft.TextButton("Guardar comprobante", icon=ft.Icons.SAVE_ALT, on_click=do_save,
                          style=ft.ButtonStyle(color=PRIMARY)),
            ft.TextButton("Imprimir", icon=ft.Icons.PRINT, on_click=do_print,
                          style=ft.ButtonStyle(color=PRIMARY)),
        ]
        # El correo es opcional: solo aparece si se activo en Configuracion.
        _cfg, _boleta, smtp_cfg = bol.load_settings()
        if bol.email_enabled(smtp_cfg):
            actions.append(
                ft.TextButton("Enviar por correo", icon=ft.Icons.EMAIL_OUTLINED, on_click=do_email,
                              style=ft.ButtonStyle(color=PRIMARY))
            )
        actions.append(
            ft.FilledButton("Cerrar", autofocus=True, on_click=lambda e: close_dialog(dlg),
                            style=_state_style(PRIMARY, PRIMARY_TEXT, radius=10))
        )
        dlg.actions = actions
        open_dialog(dlg)
        return dlg

    MSG_PIN_DESCUENTO = ("Falta el PIN de administrador: cancela y ponlo en la "
                         "tarjeta Descuento antes de cobrar.")

    def _desc_pin_falta(descuento, estado):
        return bool(descuento) and not core_session.es_admin() and not (estado.get("pin") or "").strip()

    def descuento_kwargs(descuento, estado):
        """Kwargs de venta desde la tarjeta Descuento del ticket (sin controles
        en el cuadro de cobrar: ahi solo se ve la linea resumen)."""
        if not descuento:
            return {}
        tipo, valor = _desc_tipo_valor(estado)
        return dict(
            descuento_tipo=tipo,
            descuento_valor=(int(str(valor).strip().rstrip("%").strip()) if tipo == "porcentaje"
                             else parse_price(valor)),
            descuento_motivo=(estado.get("motivo") or "").strip() or None,
            pin_admin=(estado.get("pin") or "").strip() or None)

    def sugerencia_propina(subtotal_productos, tid):
        """10% del total ya con descuento (0.2.9), sin envases. Con el descuento mal escrito, del subtotal."""
        descuento, _msg, _estado = _desc_actual(subtotal_productos, tid)
        return str(propina_sugerida(subtotal_productos - (descuento or 0)))

    def panel_cliente_fiado(cliente_ticket, al_cambiar):
        """Quien se lleva el fiado: un cliente existente (con lupa) o uno nuevo. Lo usan «Dejar fiado»
        y el fiado de una subcuenta. No escribe nada: el que confirma crea o elige."""
        # Fase Z: fiado = cliente existente o uno nuevo creado aqui mismo.
        # Separados en dos bloques con un «o» al medio, para que se
        # entienda que es una cosa o la otra y nadie se confunda.
        existente = ft.Dropdown(label="Buscar cliente", options=[], width=360, color=TEXT,
                                    label_style=ft.TextStyle(color=MUTED))
        nuevo = ft.TextField(label="Nombre del cliente nuevo", color=TEXT, bgcolor=WHITE,
                                   label_style=ft.TextStyle(color=MUTED), border=_outline())
        tel = ft.TextField(label="Teléfono (opcional)", color=TEXT, bgcolor=WHITE,
                                 label_style=ft.TextStyle(color=MUTED), border=_outline(),
                                 keyboard_type=ft.KeyboardType.PHONE)
        buscar_btn = ft.IconButton(ft.Icons.SEARCH, tooltip="Buscar cliente")
        bloque_existente = ft.Container(
            content=ft.Column([
                ft.Row([ft.Text("Elegir cliente existente", size=14,
                                weight=ft.FontWeight.BOLD, color=TEXT),
                        buscar_btn], spacing=2,
                       vertical_alignment=ft.CrossAxisAlignment.CENTER),
                existente,
            ], tight=True, spacing=6),
            border=ft.Border.all(1.2, BORDER), border_radius=12,
            padding=10, bgcolor=WHITE)
        bloque_nuevo = ft.Container(
            content=ft.Column([
                ft.Text("Crear cliente nuevo", size=14,
                        weight=ft.FontWeight.BOLD, color=TEXT),
                nuevo, tel,
            ], tight=True, spacing=6),
            border=ft.Border.all(1.2, BORDER), border_radius=12,
            padding=10, bgcolor=WHITE)
        separador_o = ft.Row([
            ft.Divider(expand=True),
            ft.Text("o", size=14, weight=ft.FontWeight.BOLD, color=MUTED),
            ft.Divider(expand=True),
        ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        box = ft.Container(
            content=ft.Column([
                ft.Text("Cliente del fiado", size=15,
                        weight=ft.FontWeight.BOLD, color=TEXT),
                bloque_existente, separador_o, bloque_nuevo,
            ], tight=True, spacing=8),
            border=ft.Border.all(1.2, BORDER), border_radius=16,
            padding=12, bgcolor=SURFACE2)
        saldos = {}

        def cargar():
            clientes = backend.list_clientes_fiado()
            saldos.clear()
            saldos.update({str(c["id"]): int(c.get("saldo") or 0) for c in clientes})
            existente.options = [
                ft.DropdownOption(key=str(c["id"]), text=f'{c["nombre"]} · debe {fmt_money(c["saldo"])}')
                for c in clientes]
            if cliente_ticket and not existente.value and not hay_nuevo():
                existente.value = str(cliente_ticket)

        def hay_nuevo():
            return bool((nuevo.value or "").strip())

        def pintar():
            # Una cosa o la otra: el bloque que no se está usando se atenúa y el activo lleva borde.
            elegido = bool(existente.value) and not hay_nuevo()
            bloque_existente.opacity = 0.45 if hay_nuevo() else 1.0
            bloque_nuevo.opacity = 0.45 if elegido else 1.0
            for bloque, activo in ((bloque_existente, elegido), (bloque_nuevo, hay_nuevo())):
                bloque.border = ft.Border.all(2 if activo else 1.2, PRIMARY if activo else BORDER)

        def elegir_existente(e=None):
            if existente.value:  # elegir uno existente limpia lo escrito para uno nuevo
                nuevo.value = tel.value = ""
            al_cambiar()

        def escribir_nuevo(e=None):
            if hay_nuevo():  # escribir uno nuevo deja el existente sin elegir
                existente.value = None
            al_cambiar()

        def buscar(e=None):
            def elegir(cliente_id):
                cargar()
                existente.value = str(cliente_id)
                elegir_existente()

            open_buscar_cliente(elegir)

        def resolver(op_cliente):
            """Id del cliente elegido; si es nuevo lo crea una sola vez aunque se reintente."""
            if hay_nuevo():
                cid = op_cliente.ejecutar(backend.create_cliente_fiado, nuevo.value.strip(), tel.value)
                nuevo.value = ""
                existente.value = str(cid)
                cargar()
            return int(existente.value)

        buscar_btn.on_click = buscar
        existente.on_select = elegir_existente
        nuevo.on_change = escribir_nuevo
        tel.on_change = lambda e: al_cambiar()
        return types.SimpleNamespace(
            box=box, existente=existente, cargar=cargar, pintar=pintar, resolver=resolver,
            hay=lambda: hay_nuevo() or bool(existente.value),
            deuda=lambda: 0 if hay_nuevo() else saldos.get(str(existente.value), 0))

    def open_charge_dialog(e, seleccion=None, sub_total=None):
        """Cobro normal. Con `seleccion` (Fase AM) cobra solo esa subcuenta de `sub_total`."""
        if blocked():
            return
        if backend.is_remote and not conn["online"]:
            show_message("Sin conexión con la Caja 1. No se puede cobrar hasta que vuelva.")
            return
        try:
            tid = ensure_ticket()
            items = backend.list_items(tid)
            ticket_actual = backend.get_ticket(tid) if tid is not None else None
            mesa = (ticket_actual or {}).get("table_name")
            cliente_ticket = (ticket_actual or {}).get("cliente_fiado_id")
            # Fase AS: separar productos y envases hasta el final. El descuento ataca a los
            # productos; el neto final (lo que se cobra, el vuelto, el redondeo) suma los envases.
            if not items:
                show_message("El ticket está vacío.")
                return
            subtotal_productos = items_total(items) if seleccion is None else sub_total
            if subtotal_productos <= 0:
                show_message("El ticket está vacío.")
                return
            refresh_envases(tid)
            env_neto = env_neto_cobro(items, env_state, seleccion)
            total = subtotal_productos + env_neto  # total mostrado al abrir
            # Los avisos de stock son del ticket entero; en una subcuenta llegan con la venta.
            warnings = backend.stock_warnings_for_ticket(tid) if seleccion is None else []
            state = {"charging": False}
            # QA fase 3: una subcuenta deja el ticket abierto, asi que repetirla cobraria de nuevo; con
            # identificador, reintentar recupera la venta. Al cobro completo lo protege el ticket ya cerrado.
            op = Intencion() if seleccion is not None else None
            op_cliente = Intencion()
            envio = {}  # lo que se mando, para reintentar exactamente lo mismo
            aviso_op = ft.Text("", color=ERROR, visible=False)
            # Fase AS: con neto negativo (devoluciones > compra) solo se permite efectivo.
            neto_negativo = total < 0

            # Tarjetas ilustradas grandes (antes radios con texto): misma
            # interfaz value/on_change, la logica de cobro no cambia. Con
            # neto negativo solo efectivo. Fiar el ticket completo tiene su
            # propio boton («Dejar fiado»); aqui queda solo para la parte de
            # una persona al dividir, si los fiados estan encendidos.
            opciones = [op for op in METODOS_COBRO
                        if op[0] != "fiado" or (seleccion is not None and fiados_enabled())]
            metodo = SelectorPagos(
                _colors(), opciones=opciones, value="efectivo",
                deshabilitados=({op[0] for op in opciones if op[0] != "efectivo"}
                                if neto_negativo else ()))
            recibido = ft.TextField(
                label="Monto recibido (opcional)",
                autofocus=True,
                color=TEXT,
                label_style=ft.TextStyle(color=MUTED),
                hint_text="Si pagaron justo, déjalo vacío",
                hint_style=ft.TextStyle(color=MUTED),
                bgcolor=WHITE,
                border=_outline(),
                keyboard_type=ft.KeyboardType.NUMBER,
            )
            status_lbl = ft.Text("", size=18, weight=ft.FontWeight.BOLD, color=PRIMARY)
            # 0.2.23: billetes frecuentes a un toque; se suman (pagaron con
            # dos billetes) y «Justo» vuelve al monto exacto.
            async def _foco_recibido():
                try:
                    await recibido.focus()
                except Exception:
                    pass

            def _billete(monto):
                def handler(e):
                    recibido.value = str(parse_price(recibido.value) + monto)
                    update_charge_state()
                    _tarea(_foco_recibido)
                return handler

            def _justo(e):
                recibido.value = ""
                update_charge_state()
                _tarea(_foco_recibido)

            billetes_row = ft.Row(
                [ft.OutlinedButton(fmt_money(m), on_click=_billete(m), height=44,
                                   style=ft.ButtonStyle(color=PRIMARY,
                                                        shape=ft.RoundedRectangleBorder(radius=10)))
                 for m in (1000, 2000, 5000, 10000, 20000)]
                + [ft.OutlinedButton("Justo", on_click=_justo, height=44,
                                     style=ft.ButtonStyle(color=PRIMARY,
                                                          shape=ft.RoundedRectangleBorder(radius=10)))],
                spacing=6, wrap=True)
            TXT_SIN = "Cobrar sin imprimir (F2)"
            imprimir_btn = ft.FilledButton("Cobrar e imprimir (F1)", style=_state_style(PRIMARY, PRIMARY_TEXT))
            confirmar_btn = ft.OutlinedButton(TXT_SIN, style=ft.ButtonStyle(color={
                ft.ControlState.DISABLED: DISABLED_TEXT, ft.ControlState.DEFAULT: PRIMARY}))

            def refrescar_cobro():
                """Los dos botones cobran lo mismo: se habilitan juntos. En duda queda solo «Reintentar»."""
                imprimir_btn.disabled = confirmar_btn.disabled
                imprimir_btn.visible = not (op is not None and op.dudosa)
                page.update()

            fiado = panel_cliente_fiado(cliente_ticket, lambda: update_charge_state())
            # Fase AC: mixto = efectivo escrito aqui + el resto con tarjeta.
            mixto_efectivo = ft.TextField(
                label="Monto en efectivo (el resto con tarjeta)", visible=False, color=TEXT, bgcolor=WHITE,
                label_style=ft.TextStyle(color=MUTED), border=_outline(), keyboard_type=ft.KeyboardType.NUMBER,
            )

            estado_desc = _desc_estado(tid)
            desc_resumen = ft.Text("", color=TEXT, font_family=MONO)
            propina_on = backend_propina_enabled(backend) and not basica(tid)
            propina_campo = ft.TextField(
                label="Propina (sugerida 10%, editable)", visible=propina_on,
                value=sugerencia_propina(subtotal_productos, tid) if propina_on else "0",
                color=TEXT, bgcolor=WHITE, label_style=ft.TextStyle(color=MUTED),
                border=_outline(), keyboard_type=ft.KeyboardType.NUMBER,
                helper_max_lines=4, helper="No es venta ni ganancia; va aparte. Déjala en 0 si no quieren dejar.")
            total_lbl = ft.Text(fmt_money(total), color=TEXT, size=30, weight=ft.FontWeight.BOLD, font_family=MONO)

            def descuento_actual():
                # El descuento viene de la tarjeta del ticket; solo mira los
                # productos, nunca los envases.
                descuento, msg, _estado = _desc_actual(subtotal_productos, tid)
                return descuento, msg

            content = [_caps("Total"), total_lbl]
            if warnings:
                detail = ", ".join(
                    warning_detail(w) for w in warnings
                )
                content.append(
                    ft.Container(
                        content=ft.Text(
                            f"Atención, stock negativo tras cobrar: {detail}. La venta se puede confirmar igual.",
                            color=WARN_TEXT,
                        ),
                        bgcolor=WARN_BG,
                        padding=8,
                        border_radius=8,
                    )
                )
            content += [desc_resumen, metodo, recibido, billetes_row,
                        *([fiado.box] if "fiado" in metodo.tarjetas else []),
                        mixto_efectivo, status_lbl, propina_campo, aviso_op]

            def update_charge_state():
                descuento, desc_msg = descuento_actual()
                _neto_prod, neto = totales_cobro(subtotal_productos, descuento or 0, env_neto)
                propina = parse_price(propina_campo.value) if propina_on and metodo.value != "fiado" else 0
                neto += max(0, propina)
                redondeo, a_pagar = cobro_preview(neto, metodo.value)
                total_lbl.value = fmt_money(a_pagar)
                if descuento or redondeo or env_neto or propina:
                    partes = [f"Subtotal {fmt_money(subtotal_productos)}"]
                    if descuento:
                        partes.append(f"Descuento -{fmt_money(descuento)}")
                    if env_neto:
                        signo = "+" if env_neto > 0 else "-"
                        partes.append(f"Envases {signo}{fmt_money(abs(env_neto))}")
                    if propina:
                        partes.append(f"Propina {fmt_money(propina)}")
                    if redondeo:
                        partes.append(f"Redondeo {'+' if redondeo > 0 else ''}{fmt_money(redondeo)}")
                    desc_resumen.value = " · ".join(partes + [f"Total {fmt_money(a_pagar)}"])
                    desc_resumen.color = TEXT
                else:
                    desc_resumen.value = desc_msg
                    desc_resumen.color = ERROR
                if _desc_pin_falta(descuento, estado_desc):
                    desc_resumen.value = ((desc_resumen.value + " · ") if desc_resumen.value else "") + MSG_PIN_DESCUENTO
                    desc_resumen.color = ERROR
                desc_resumen.visible = bool(desc_resumen.value)
                desc_ok = descuento is not None and not _desc_pin_falta(descuento, estado_desc)
                propina_campo.visible = propina_on and metodo.value != "fiado"
                fiado.box.visible = metodo.value == "fiado"
                fiado.pintar()
                mixto_efectivo.visible = metodo.value == "mixto"
                billetes_row.visible = metodo.value == "efectivo" and a_pagar >= 0
                status_lbl.size = 18
                if metodo.value == "mixto":
                    recibido.visible = False
                    try:
                        efectivo, tarjeta = core_sales.validar_mixto(a_pagar, parse_price(mixto_efectivo.value))
                        status_lbl.value = f"Efectivo {fmt_money(efectivo)} + tarjeta {fmt_money(tarjeta)}"
                        status_lbl.color = PRIMARY
                        ok = True
                    except ValueError as exc:
                        status_lbl.value = str(exc) if (mixto_efectivo.value or "").strip() else ""
                        status_lbl.color = ERROR
                        ok = False
                    confirmar_btn.disabled = state["charging"] or not ok
                elif metodo.value == "fiado":
                    recibido.visible = False
                    con_cliente = fiado.hay()
                    status_lbl.value = "" if con_cliente else "Elige o crea un cliente para fiar."
                    status_lbl.color = ERROR
                    confirmar_btn.disabled = state["charging"] or not con_cliente
                elif metodo.value != "efectivo":
                    recibido.visible = False
                    status_lbl.value = ""
                    confirmar_btn.disabled = state["charging"]
                elif a_pagar < 0:
                    # Fase AS: devolucion en efectivo al cliente: no se pide recibido.
                    recibido.visible = False
                    status_lbl.size = 30
                    status_lbl.value = f"Se devuelven {fmt_money(-a_pagar)} en efectivo."
                    status_lbl.color = PRIMARY
                    confirmar_btn.disabled = state["charging"]
                else:
                    recibido.visible = True
                    ok, msg = cash_status(a_pagar, recibido.value)
                    status_lbl.size = 32 if ok else 18  # vuelto grande, de un vistazo
                    status_lbl.value = msg
                    status_lbl.color = PRIMARY if ok else ERROR
                    confirmar_btn.disabled = state["charging"] or not ok
                if not desc_ok:
                    confirmar_btn.disabled = True
                refrescar_cobro()

            async def on_method_change(e):
                if metodo.value == "fiado" and not fiado.existente.options:
                    fiado.cargar()
                update_charge_state()
                if metodo.value == "efectivo":
                    await recibido.focus()
                elif metodo.value == "mixto":
                    try:
                        await mixto_efectivo.focus()
                    except RuntimeError:  # best-effort, como focus_search
                        pass

            dlg = ft.AlertDialog(
                modal=op is not None,  # un clic afuera no debe botar el identificador de la subcuenta
                title=ft.Text("Cobrar" if seleccion is None else "Cobrar subcuenta", color=TEXT),
                content=ft.Column(content, tight=True, width=412,
                                  scroll=ft.ScrollMode.AUTO),
                bgcolor=WHITE,
            )

            async def confirmar(e, imprimir=False):
                # Flag + boton deshabilitado: un doble clic (o Enter + clic)
                # nunca cobra dos veces ni muestra errores del ticket nuevo.
                if state["charging"]:
                    return
                reintento = op is not None and op.dudosa
                method = metodo.value
                received = parse_price(recibido.value)
                descuento, _msg = descuento_actual()
                _neto_prod, neto = totales_cobro(subtotal_productos, descuento or 0, env_neto)
                propina = max(0, parse_price(propina_campo.value)) if propina_on and method != "fiado" else 0
                neto += propina
                _redondeo, neto = cobro_preview(neto, method)
                if method == "efectivo" and not (recibido.value or "").strip():
                    received = neto  # 0.2.13: vacio = pagaron el minimo (total justo, vuelto $0)
                if confirmar_btn.disabled or descuento is None or (method == "efectivo" and received < neto):
                    # Enter con monto insuficiente: Flutter saca el foco del
                    # campo al enviar; se devuelve para que siga escribiendo.
                    if method == "efectivo":
                        try:
                            await recibido.focus()
                        except RuntimeError:  # best-effort, como focus_search
                            pass
                    return
                state["charging"] = True
                if not reintento:  # «Reintentar» conserva lo que se pidio la primera vez
                    state["imprimir"] = imprimir
                confirmar_btn.disabled = True
                refrescar_cobro()
                try:
                    cliente_id = cliente_ticket
                    if method == "fiado":
                        if not reintento:  # al reintentar ya se creo o eligio; se reenvia tal cual
                            cliente_id = fiado.resolver(op_cliente)
                        if not reintento and cliente_id != cliente_ticket:
                            backend.set_ticket_cliente(tid, cliente_id)
                    # expected_total es el total mostrado al abrir el dialogo;
                    # si el ticket cambio, cobrar_ticket lanza ValueError.
                    if not reintento:
                        envio.clear()
                        envio.update(
                            expected_total=subtotal_productos, cliente_fiado_id=cliente_id,
                            monto_efectivo=parse_price(mixto_efectivo.value) if method == "mixto" else None,
                            propina=propina or None, **descuento_kwargs(descuento, estado_desc))
                        if seleccion is not None:
                            envio["seleccion"] = seleccion  # Fase AM: solo la subcuenta
                    if op is None:
                        sale_id, sale_warnings = backend.cobrar(tid, method, **envio)
                    else:
                        sale_id, sale_warnings = op.ejecutar(backend.cobrar, tid, method, **envio)
                except SinConexion as exc:
                    registro_errores.registrar("Cobrar", exc)
                    if op is not None:
                        state["charging"] = False
                        set_offline()
                        update_charge_state()
                        aviso_op.value = op.mensaje(exc, "la subcuenta quedó cobrada", "la subcuenta no se cobró")
                        aviso_op.visible = True
                        # Con el envio en duda no se cambia nada: reintentar pregunta por ese mismo cobro.
                        dlg.content.disabled = op.dudosa
                        confirmar_btn.content = "Reintentar" if op.dudosa else TXT_SIN
                        confirmar_btn.disabled = False
                        refrescar_cobro()
                        return
                    # No se sabe si la Caja 1 llego a cobrar: se cierra el cobro,
                    # se marca sin conexion y el ticket queda abierto. Al volver
                    # la conexion la cajera revisa antes de cobrar de nuevo.
                    close_dialog(dlg)
                    set_offline()
                    if not isinstance(exc, RespuestaPerdida) and backend.sin_caja1:
                        show_message(f"No se cobró. {sin_caja1.MSG_BASICA} Toca Cobrar de nuevo para seguir.")
                    elif backend.en_duda(tid):
                        show_message(
                            "Se perdió la conexión con la Caja 1 mientras se cobraba y no se supo si la venta quedó. "
                            "No la cobres de nuevo: el ticket queda apartado. Cuando vuelva la conexión, si no "
                            "quedó cobrada, el ticket aparece otra vez en la lista.")
                    else:
                        show_message(
                            "Se perdió la conexión con la Caja 1 mientras se cobraba. "
                            "Revisa en la Caja 1 si la venta quedó registrada antes de cobrar de nuevo."
                        )
                    refresh_ui()
                    return
                except (ValueError, ApiError, core_licencia.SoloLecturaError, PermissionError,
                        cola_ventas.ColaError) as exc:
                    state["charging"] = False
                    estado_desc["pin"] = ""  # el PIN no queda escrito tras un rechazo
                    if op is not None and not op.dudosa:  # contesto: no se cobro, se puede corregir
                        aviso_op.visible = dlg.content.disabled = False
                        confirmar_btn.content = TXT_SIN
                    update_charge_state()
                    if reintento and op.dudosa:
                        confirmar_btn.disabled = False  # sigue sin saberse: se puede volver a preguntar
                    if isinstance(exc, PermissionError):  # Fase W: sin sesion no se vende
                        show_message(getattr(exc, "mensaje", None) or str(exc))
                    else:
                        show_message(read_only_message(exc) if _is_read_only_error(exc) else str(exc))
                    # Si el total no calza, refrescar para que la cajera vea
                    # el total nuevo antes de reintentar.
                    refresh_ui()
                    return
                if method == "efectivo" or (method == "mixto" and envio["monto_efectivo"]):
                    bol.abrir_cajon_al_cobrar()
                close_dialog(dlg)
                if op is not None and not conn["online"]:
                    set_online()
                try:
                    queda_resto = seleccion is not None and backend.get_ticket(tid) is not None
                except SinConexion:  # la venta ya quedo: que se corte ahora no puede esconderla
                    queda_resto = True
                if queda_resto:
                    # El resto conserva su descuento: el porcentaje se recalcula
                    # solo; de un monto fijo queda solo lo no aplicado todavia.
                    estado = _desc_estado(tid)
                    if estado.get("chip") == "monto" and descuento:
                        resto = parse_price(estado.get("valor")) - descuento
                        if resto > 0:
                            estado["valor"] = str(resto)
                        else:
                            descuentos_ticket.pop(tid, None)
                    refresh_ui()  # Fase AM: el resto sigue en la mesa con su total nuevo
                else:
                    descuentos_ticket.pop(tid, None)
                    after_charge(mesa)
                registrar_venta_cobrada(
                    sale_id,
                    charge_summary(sale_id, method, received - neto, sale_warnings),
                    received if method == "efectivo" else None,
                )
                if state.get("imprimir"):
                    await print_sale(sale_id, received if method == "efectivo" else None)
                await focus_search()

            async def confirmar_e_imprimir(e):
                await confirmar(e, imprimir=True)

            metodo.on_change = on_method_change
            recibido.on_change = lambda e: update_charge_state()
            mixto_efectivo.on_change = lambda e: update_charge_state()
            propina_campo.on_change = lambda e: update_charge_state()
            mixto_efectivo.on_submit = confirmar
            recibido.on_submit = confirmar
            confirmar_btn.on_click = confirmar
            imprimir_btn.on_click = confirmar_e_imprimir

            def cancelar_cobro(e):
                # Cambiar el descuento se hace en la tarjeta, antes de cobrar.
                close_dialog(dlg)
                refresh_ui()

            dlg.actions = [
                imprimir_btn, confirmar_btn,
                ft.TextButton("Cancelar (Esc)", on_click=cancelar_cobro, style=ft.ButtonStyle(color=PRIMARY)),
            ]
            dlg.data = {"cobrar_imprimir": confirmar_e_imprimir, "cobrar_sin_imprimir": confirmar,
                        "cancelar_cobro": cancelar_cobro}  # F1, F2 y Esc (ver _atajos_teclado)
            if cliente_ticket and "fiado" in metodo.tarjetas:
                fiado.cargar()
            update_charge_state()
            open_dialog(dlg)
        except SinConexion:
            set_offline()
            show_message("Sin conexión con la Caja 1. No se puede cobrar hasta que vuelva.")
            page.update()
        except Exception as exc:
            registro_errores.registrar("Abrir el cobro", exc)
            show_message(f"Error al cobrar: {exc}")

    # ---------- Dejar fiado (0.2.10): el ticket completo queda pendiente ----------
    def open_fiar_dialog(e=None):
        """Elegir o crear el cliente, ver como queda su deuda y confirmar. Cancelar no cambia nada."""
        if blocked():
            return
        if backend.is_remote and not conn["online"]:
            show_message("Sin conexión con la Caja 1. No se puede fiar hasta que vuelva.")
            return
        try:
            tid = ensure_ticket()
            items = backend.list_items(tid)
            ticket_actual = backend.get_ticket(tid) or {}
            subtotal = items_total(items)
            if not items or subtotal <= 0:
                show_message("El ticket está vacío.")
                return
            refresh_envases(tid)
            env_neto = env_neto_cobro(items, env_state, None)
            warnings = backend.stock_warnings_for_ticket(tid)
            descuento, msg, estado_desc = _desc_actual(subtotal, tid)
            if descuento is None or _desc_pin_falta(descuento, estado_desc):
                show_message(msg or MSG_PIN_DESCUENTO)
                return
            _neto_prod, neto = totales_cobro(subtotal, descuento, env_neto)
            fiado = panel_cliente_fiado(ticket_actual.get("cliente_fiado_id"), lambda: pintar())
            fiado.cargar()
        except SinConexion:
            set_offline()
            show_message("Sin conexión con la Caja 1. No se puede fiar hasta que vuelva.")
            return
        except ApiError as exc:
            show_message(str(exc))
            return
        op, op_cliente = Intencion(), Intencion()
        state, envio = {"enviando": False}, {}
        anterior, compra, nueva = (ft.Text("", color=TEXT, font_family=MONO, weight=ft.FontWeight.W_700)
                                   for _ in range(3))
        nueva.size, nueva.color = 18, "#c0392b"

        def fila(texto, valor, fuerte=False):
            return ft.Row([ft.Text(texto, color=TEXT if fuerte else MUTED,
                                   weight=ft.FontWeight.BOLD if fuerte else None), valor],
                          alignment=ft.MainAxisAlignment.SPACE_BETWEEN)

        deuda_box = ft.Container(
            content=ft.Column([fila("Deuda anterior", anterior), fila("Esta compra", compra),
                               ft.Divider(height=1, color=BORDER), fila("Deuda nueva", nueva, True)],
                              tight=True, spacing=3),
            border=ft.Border.all(1.2, BORDER), border_radius=12, bgcolor=WHITE, expand=True,
            padding=ft.Padding.symmetric(horizontal=12, vertical=8))
        falta = ft.Text("Elige o crea un cliente para fiar.", color=ERROR)
        aviso = ft.Text("", color=ERROR, visible=False)
        # La deuda va arriba, al lado del total: abajo quedaba cortada en pantallas bajas.
        content = [ft.Row([
            ft.Column([_caps("Total a dejar fiado"),
                       ft.Text(fmt_money(neto), color=TEXT, size=28, weight=ft.FontWeight.BOLD, font_family=MONO)],
                      tight=True, spacing=4), deuda_box], spacing=14)]
        partes = [f"Subtotal {fmt_money(subtotal)}"]
        if descuento:
            partes.append(f"Descuento -{fmt_money(descuento)}")
        if env_neto:
            partes.append(f"Envases {'+' if env_neto > 0 else '-'}{fmt_money(abs(env_neto))}")
        if len(partes) > 1:
            content.append(ft.Text(" · ".join(partes), color=TEXT, font_family=MONO))
        if warnings:
            content.append(ft.Container(
                content=ft.Text("Atención, stock negativo tras fiar: "
                                + ", ".join(warning_detail(w) for w in warnings)
                                + ". Se puede confirmar igual.", color=WARN_TEXT),
                bgcolor=WARN_BG, padding=8, border_radius=8))
        content += [fiado.box, falta, aviso]
        confirmar_btn = ft.FilledButton("Confirmar fiado", style=_state_style(PRIMARY, PRIMARY_TEXT))

        def pintar():
            fiado.pintar()
            hay = fiado.hay()
            falta.visible, deuda_box.visible = not hay, hay
            anterior.value, compra.value = fmt_money(fiado.deuda()), fmt_money(neto)
            nueva.value = fmt_money(fiado.deuda() + neto)
            confirmar_btn.disabled = state["enviando"] or not hay
            page.update()

        def confirmar(e=None):
            if state["enviando"] or confirmar_btn.disabled:
                return
            state["enviando"] = confirmar_btn.disabled = True  # doble toque: nunca fia dos veces
            page.update()
            reintento = op.dudosa
            try:
                if not reintento:  # al reintentar se reenvia exactamente lo mismo
                    envio.clear()
                    envio.update(expected_total=subtotal, cliente_fiado_id=fiado.resolver(op_cliente),
                                 **descuento_kwargs(descuento, estado_desc))
                sale_id, sale_warnings = op.ejecutar(backend.cobrar, tid, "fiado", **envio)
            except (SinConexion, ValueError, ApiError, core_licencia.SoloLecturaError, PermissionError) as exc:
                state["enviando"] = False
                pintar()
                if _is_read_only_error(exc):
                    aviso.value = read_only_message(exc)
                else:
                    aviso.value = op.mensaje(exc, "la venta quedó fiada", "la venta no se fió")
                aviso.visible = True
                dlg.content.disabled = op.dudosa  # con el envio en duda solo se puede reintentar lo mismo
                confirmar_btn.content = "Reintentar" if op.dudosa else "Confirmar fiado"
                confirmar_btn.disabled = not op.dudosa and not fiado.hay()
                if isinstance(exc, SinConexion):
                    set_offline()
                elif not op.dudosa:
                    refresh_ui()  # si el ticket cambio, que se vea el total nuevo detras
                page.update()
                return
            close_dialog(dlg)
            if not conn["online"]:
                set_online()
            descuentos_ticket.pop(tid, None)
            after_charge(ticket_actual.get("table_name"))
            registrar_venta_cobrada(sale_id, charge_summary(sale_id, "fiado", 0, sale_warnings), None, "Venta fiada")

        confirmar_btn.on_click = confirmar

        def cancelar(e=None):
            close_dialog(dlg)
            if op.pudo_quedar:  # hubo un envio sin respuesta: mostrar como quedo de verdad
                refresh_ui()

        dlg = ft.AlertDialog(
            modal=True, title=ft.Text("Dejar fiado", color=TEXT), bgcolor=WHITE,
            content=ft.Column(content, tight=True, width=412, scroll=ft.ScrollMode.AUTO),
            actions=[confirmar_btn, ft.TextButton("Cancelar", on_click=cancelar,
                                                  style=ft.ButtonStyle(color=PRIMARY))])
        dlg.data = {"cancelar_cobro": cancelar}  # Esc
        pintar()
        open_dialog(dlg)

    # ---------- Fase AS: devolver envases ----------
    def open_devolver_envases_dialog():
        """Elegir tipo y cantidad y devolver como crédito del ticket abierto o solo en efectivo.
        La devolución sola exige turno abierto; sin turno avisa y no registra nada."""
        if blocked():
            return
        if backend.is_remote and not conn["online"]:
            show_message("Sin conexión con la Caja 1. No se puede devolver envases hasta que vuelva.")
            return
        tipos = envases_tipos(solo_activos=False)
        if not tipos:
            show_message("No hay tipos de envase configurados. Crea uno en Configuración.")
            return
        # Mostrar activos primero, inactivos al final marcados como tales.
        tipos = sorted(tipos, key=lambda t: (not t.get("activo", 1), t["nombre"]))
        tipo = ft.Dropdown(label="Tipo de envase", width=320, color=TEXT, label_style=ft.TextStyle(color=MUTED),
                           value=str(tipos[0]["id"]),
                           options=[ft.DropdownOption(key=str(t["id"]),
                                                       text=(f'{t["nombre"]} ({fmt_money(t["deposito"])})'
                                                             + ("" if t.get("activo") else " (inactivo)")))
                                    for t in tipos])
        cantidad = ft.TextField(label="Cantidad", width=160, color=TEXT, bgcolor=WHITE, border=_outline(),
                                label_style=ft.TextStyle(color=MUTED), keyboard_type=ft.KeyboardType.NUMBER, value="1")
        destino = ft.RadioGroup(value="ticket", content=ft.Column([
            ft.Radio(value="ticket", label="Crédito del ticket abierto", label_style=ft.TextStyle(color=TEXT)),
            ft.Radio(value="efectivo", label="Devolución sola en efectivo (sale del turno)",
                     label_style=ft.TextStyle(color=TEXT)),
        ]))
        error = ft.Text("", color=ERROR, size=13)
        op = Intencion()
        dlg = ft.AlertDialog(title=ft.Text("Devolver envases", color=TEXT), bgcolor=WHITE,
                             content=ft.Column([tipo, cantidad, destino, error], tight=True, width=380))

        def confirmar(e=None):
            try:
                n = int((cantidad.value or "").strip())
            except ValueError:
                n = 0
            if n <= 0:
                error.value = "La cantidad debe ser un número entero mayor que 0."
                page.update()
                return
            tipo_id = int(tipo.value)
            try:
                if destino.value == "ticket":
                    tid = ensure_ticket()
                    op.ejecutar(backend.devolucion_envase_a_ticket, tid, tipo_id, n)
                else:
                    op.ejecutar(backend.devolucion_envase_sola, tipo_id, n)
            except SinConexion as exc:
                if op.dudosa:  # el dialogo queda abierto: reintentar aqui no lo repite
                    error.value = op.mensaje(exc, "la devolución quedó registrada", "la devolución no se registró")
                else:
                    close_dialog(dlg)
                set_offline()
                page.update()
                return
            except (ValueError, ApiError, core_licencia.SoloLecturaError) as exc:
                if _is_read_only_error(exc):
                    error.value = read_only_message(exc)
                else:  # "sin turno", tipo inexistente, etc.
                    error.value = op.mensaje(exc, "la devolución quedó registrada", "la devolución no se registró")
                page.update()
                return
            close_dialog(dlg)
            refresh_hoy()
            refresh_ui()
            if destino.value == "efectivo":
                show_message(f"Devolución registrada: {n} envase(s).")

        cantidad.on_submit = confirmar
        dlg.actions = [ft.FilledButton("Devolver", on_click=confirmar, style=_state_style(PRIMARY, PRIMARY_TEXT)),
                       ft.TextButton("Cancelar", on_click=lambda e: close_dialog(dlg),
                                     style=ft.ButtonStyle(color=PRIMARY))]
        open_dialog(dlg)

    # ---------- Fase AM: dividir la cuenta ----------
    def open_split_dialog():
        """Dos pestañas: por consumo (subcuenta con el cobro normal) y por monto (varios pagadores,
        una sola venta). Cancelar no cambia nada."""
        if blocked():
            return
        if backend.is_remote and not conn["online"]:
            show_message("Sin conexión con la Caja 1. No se puede cobrar hasta que vuelva.")
            return
        try:
            tid = ensure_ticket()
            items = backend.list_items(tid)
            mesa = (backend.get_ticket(tid) or {}).get("table_name")
        except SinConexion:
            set_offline()
            show_message("Sin conexión con la Caja 1. No se puede cobrar hasta que vuelva.")
            page.update()
            return
        subtotal_productos = items_total(items)
        if not items or subtotal_productos <= 0:
            show_message("El ticket está vacío.")
            return
        # Fase AS: por monto se reparte el total CON envases; el descuento sigue siendo solo
        # de productos. refresh_envases ya dejo env_state al dia con este ticket.
        refresh_envases(tid)
        env_neto = env_state["neto"]
        total = subtotal_productos + env_neto
        dlg = ft.AlertDialog(modal=True, title=ft.Text("Dividir cuenta", color=TEXT), bgcolor=WHITE)

        # --- Por consumo ---
        cant_fields = []
        filas_consumo = []
        for it in items:
            peso = es_por_peso(it)
            campo = ft.TextField(
                label="Peso (en gramos)" if peso else "Cantidad", width=150, color=TEXT, bgcolor=WHITE,
                label_style=ft.TextStyle(color=MUTED), border=_outline(), keyboard_type=ft.KeyboardType.NUMBER,
                helper_max_lines=4, helper="Escribe los gramos, por ejemplo 350. También acepta kilos con coma: 0,350." if peso else None,
                helper_style=ft.TextStyle(color=MUTED),
            )
            cant_fields.append(campo)
            filas_consumo.append(ft.Row([
                ft.Column([ft.Text(it["product_name"], color=TEXT, weight=ft.FontWeight.BOLD),
                           ft.Text(f"En la cuenta: {fmt_qty(it['qty'], it.get('sale_mode') or UNIDAD)}",
                                   color=MUTED, size=12)], tight=True, expand=True),
                campo,
            ]))
        consumo_lbl = ft.Text("", size=16, weight=ft.FontWeight.BOLD, color=PRIMARY)
        consumo_btn = ft.FilledButton("Cobrar subcuenta", height=48, style=_state_style(PRIMARY, PRIMARY_TEXT))

        def update_consumo(e=None):
            sel, sub, msg = consumo_preview(items, [c.value for c in cant_fields])
            if sel:
                # Fase AS: la subcuenta lleva el deposito de SUS lineas (y las devoluciones del
                # ticket solo si se lleva todo). Mismo calculo que usara el cobro.
                env = env_neto_cobro(items, env_state, sel)
                msg = f"Subcuenta: {fmt_money(sub + env)}"
                if env:
                    signo = "+" if env > 0 else "-"
                    msg += f" (productos {fmt_money(sub)} · envases {signo}{fmt_money(abs(env))})"
            consumo_lbl.value = msg
            consumo_lbl.color = PRIMARY if sel else ERROR
            consumo_btn.disabled = sel is None
            page.update()

        def cobrar_consumo(e):
            sel, sub, _msg = consumo_preview(items, [c.value for c in cant_fields])
            if sel is None:
                return
            close_dialog(dlg)
            open_charge_dialog(None, seleccion=sel, sub_total=sub)

        for c in cant_fields:
            c.on_change = update_consumo
        consumo_btn.on_click = cobrar_consumo
        tab_consumo = ft.Column(
            [ft.Text("Marca lo que paga esta persona. El resto queda en la cuenta.", color=MUTED),
             *filas_consumo, consumo_lbl, consumo_btn],
            scroll=ft.ScrollMode.AUTO, spacing=10)

        # --- Por monto ---
        state = {"charging": False}
        op, envio = Intencion(), {}
        estado_desc = _desc_estado(tid)
        desc_resumen = ft.Text("", color=TEXT, font_family=MONO)
        neto_lbl = ft.Text(fmt_money(total), color=TEXT, size=24, weight=ft.FontWeight.BOLD, font_family=MONO)
        pagadores = []  # [(dropdown medio, campo monto, fila)]
        pagadores_col = ft.Column(spacing=8, tight=True)
        monto_lbl = ft.Text("", size=16, weight=ft.FontWeight.BOLD, color=ERROR)
        monto_btn = ft.FilledButton("Cobrar", height=48, style=_state_style(PRIMARY, PRIMARY_TEXT))

        # 0.2.9: propina igual que en el cobro completo; se reparte segun lo que paga cada uno.
        propina_on = backend_propina_enabled(backend)
        propina_campo = ft.TextField(
            label="Propina (sugerida 10%, editable)", visible=propina_on,
            value=sugerencia_propina(subtotal_productos, tid) if propina_on else "0",
            color=TEXT, bgcolor=WHITE, label_style=ft.TextStyle(color=MUTED),
            border=_outline(), keyboard_type=ft.KeyboardType.NUMBER,
            helper_max_lines=2, helper="Se reparte según lo que paga cada uno.")

        def propina_actual():
            return max(0, parse_price(propina_campo.value)) if propina_on else 0

        def neto_actual():
            # Fase AS: descuento solo sobre productos; lo que se reparte es el neto con envases.
            descuento, msg, _estado = _desc_actual(subtotal_productos, tid)
            if descuento is None:
                return None, None, msg
            _neto_prod, neto = totales_cobro(subtotal_productos, descuento, env_neto)
            return neto + propina_actual(), descuento, msg

        def update_monto(e=None):
            neto, descuento, desc_msg = neto_actual()
            propina = propina_actual()
            if descuento or env_neto or (propina and descuento is not None):
                partes = [f"Subtotal {fmt_money(subtotal_productos)}"]
                if descuento:
                    partes.append(f"Descuento -{fmt_money(descuento)}")
                if env_neto:
                    partes.append(f"Envases {'+' if env_neto > 0 else '-'}{fmt_money(abs(env_neto))}")
                if propina:
                    partes.append(f"Propina {fmt_money(propina)}")
                desc_resumen.value = " · ".join(partes)
                desc_resumen.color = TEXT
            else:
                desc_resumen.value = desc_msg
                desc_resumen.color = ERROR
            for i, (_m, _c, fila) in enumerate(pagadores):
                fila.controls[0].value = f"{i + 1}."
                fila.controls[3].visible = len(pagadores) > 2
            if neto is None:
                monto_lbl.value, ok = "", False
            else:
                neto_lbl.value = fmt_money(neto)
                pagos, msg, _r = monto_preview(neto, [(m.value, c.value) for m, c, _f in pagadores])
                monto_lbl.value, ok = msg, pagos is not None
            monto_lbl.color = PRIMARY if ok else ERROR
            if _desc_pin_falta(descuento, estado_desc):
                desc_resumen.value = ((desc_resumen.value + " · ") if desc_resumen.value else "") + MSG_PIN_DESCUENTO
                desc_resumen.color = ERROR
            desc_resumen.visible = bool(desc_resumen.value)
            pin_ok = not _desc_pin_falta(descuento, estado_desc)
            monto_btn.disabled = state["charging"] or not ok or not pin_ok
            page.update()

        def quitar(fila):
            if len(pagadores) <= 2:
                return
            pagadores[:] = [p for p in pagadores if p[2] is not fila]
            pagadores_col.controls.remove(fila)
            update_monto()

        def agregar(e=None, refrescar=True):
            medio = ft.Dropdown(value="efectivo", width=180, color=TEXT, label="Medio",
                                label_style=ft.TextStyle(color=MUTED),
                                options=[ft.DropdownOption(key=v, text=l) for v, l in PAY_METHODS
                                         if v in core_sales.MEDIOS_POR_MONTO])
            monto = ft.TextField(label="Monto", width=130, color=TEXT, bgcolor=WHITE, border=_outline(),
                                 label_style=ft.TextStyle(color=MUTED), keyboard_type=ft.KeyboardType.NUMBER)
            fila = ft.Row([ft.Text("", color=MUTED, width=24), medio, monto, None], spacing=8)
            fila.controls[3] = ft.IconButton(ft.Icons.REMOVE_CIRCLE_OUTLINE, icon_color=ERROR,
                                             tooltip="Quitar pagador", width=48, height=48,
                                             on_click=lambda e: quitar(fila))
            medio.on_select = update_monto
            monto.on_change = update_monto
            pagadores.append((medio, monto, fila))
            pagadores_col.controls.append(fila)
            if refrescar:
                update_monto()

        def iguales(e):
            neto, _d, _m = neto_actual()
            if neto is None:
                return
            for (_m, campo, _f), parte in zip(pagadores, core_sales.partes_iguales(neto, len(pagadores))):
                campo.value = fmt_money(parte)
            update_monto()

        def bloquear_reparto(si):
            pagadores_col.disabled = botones_reparto.disabled = tab_consumo.disabled = propina_campo.disabled = si
            monto_btn.content = "Reintentar" if si else "Cobrar"

        async def cobrar_monto(e):
            if state["charging"] or monto_btn.disabled:
                return
            neto, descuento, _msg = neto_actual()
            pagos, _m, _r = monto_preview(neto, [(m.value, c.value) for m, c, _f in pagadores])
            if pagos is None:
                return
            if not op.dudosa:  # con el envio en duda se reenvia exactamente lo mismo
                envio.clear()
                envio.update(pagos=pagos, expected_total=subtotal_productos, propina=propina_actual() or None,
                             **descuento_kwargs(descuento, estado_desc))
            state["charging"] = True
            monto_btn.disabled = True
            page.update()
            try:
                sale_id, sale_warnings = op.ejecutar(backend.cobrar_por_monto, tid, **envio)
            except SinConexion as exc:
                registro_errores.registrar("Dividir la cuenta", exc)
                state["charging"] = False
                set_offline()
                bloquear_reparto(op.dudosa)
                update_monto()
                monto_lbl.value = op.mensaje(exc, "la venta quedó registrada", "la venta no se cobró")
                monto_lbl.color = ERROR
                monto_btn.disabled = False
                page.update()
                return
            except (ValueError, ApiError, core_licencia.SoloLecturaError, PermissionError) as exc:
                state["charging"] = False
                estado_desc["pin"] = ""
                bloquear_reparto(op.dudosa)
                update_monto()
                if op.dudosa:
                    monto_btn.disabled = False
                if isinstance(exc, PermissionError):
                    show_message(getattr(exc, "mensaje", None) or str(exc))
                else:
                    show_message(read_only_message(exc) if _is_read_only_error(exc) else str(exc))
                refresh_ui()
                return
            if any(p["medio"] == "efectivo" for p in envio["pagos"]):
                bol.abrir_cajon_al_cobrar()
            close_dialog(dlg)
            if not conn["online"]:
                set_online()
            descuentos_ticket.pop(tid, None)
            after_charge(mesa)
            registrar_venta_cobrada(sale_id, charge_summary(sale_id, "dividido", 0, sale_warnings), None)
            await focus_search()

        agregar(refrescar=False)
        agregar(refrescar=False)
        monto_btn.on_click = cobrar_monto
        propina_campo.on_change = update_monto
        botones_reparto = ft.Row([
            ft.TextButton("Agregar pagador", icon=ft.Icons.PERSON_ADD, height=48, on_click=agregar,
                          style=ft.ButtonStyle(color=PRIMARY)),
            ft.TextButton("Partes iguales", icon=ft.Icons.DRAG_HANDLE, height=48, on_click=iguales,
                          style=ft.ButtonStyle(color=PRIMARY))], wrap=True)
        tab_monto = ft.Column(
            [_caps("Total a repartir"), neto_lbl, desc_resumen, propina_campo,
             ft.Text("Cada pagador: efectivo, crédito, débito o transferencia.", color=MUTED),
             pagadores_col, botones_reparto,
             monto_lbl, monto_btn],
            scroll=ft.ScrollMode.AUTO, spacing=10)

        dlg.content = ft.Container(
            width=520, height=min(520, max(320, (getattr(page, 'height', None) or 768) - 140)),
            content=ft.Tabs(length=2, content=ft.Column([
                ft.TabBar(tabs=[ft.Tab(label="Por consumo"), ft.Tab(label="Por monto")],
                          label_color=PRIMARY, unselected_label_color=MUTED, indicator_color=PRIMARY),
                ft.TabBarView(controls=[tab_consumo, tab_monto], expand=True),
            ], expand=True)),
        )
        def cancelar_dividir(e):
            close_dialog(dlg)
            refresh_ui()

        dlg.actions = [ft.TextButton("Cancelar", height=48, on_click=cancelar_dividir,
                                     style=ft.ButtonStyle(color=PRIMARY))]
        update_consumo()
        update_monto()
        open_dialog(dlg)

    # ---------- Layout (maqueta moderna) ----------
    # Pestanas arriba (POS / Productos), tickets abiertos en la columna
    # izquierda y el total en su propia tarjeta a la derecha.

    # Columna izquierda: tickets abiertos (solo se ve en el POS).
    tickets_caption = _caps("Tickets abiertos")
    new_ticket_btn = ft.FilledButton(
        content=ft.Row(
            [ft.Icon(ft.Icons.ADD, size=18), ft.Text("Nuevo ticket", weight=ft.FontWeight.BOLD)],
            alignment=ft.MainAxisAlignment.CENTER,
            spacing=6,
        ),
        on_click=new_ticket,
        style=_state_style(PRIMARY, PRIMARY_TEXT, radius=10),
        height=44,
    )
    delete_ticket_btn = ft.TextButton(
        "Eliminar ticket",
        icon=ft.Icons.DELETE_OUTLINE,
        on_click=lambda e: ask_delete_ticket(),
        style=ft.ButtonStyle(color=ERROR, shape=ft.RoundedRectangleBorder(radius=10)),
    )
    version_btn = ft.TextButton(f"Mi POS {version.VERSION}", tooltip="Acerca de Mi POS y diagnóstico", height=32,
                                on_click=lambda e: acerca.abrir(page, _colors(), backend),
                                style=ft.ButtonStyle(color=MUTED, text_style=ft.TextStyle(size=12)))
    tickets_box = ft.Container(
        width=220,
        bgcolor=WHITE,
        border=ft.Border.only(right=ft.BorderSide(width=1, color=BORDER)),
        padding=ft.Padding.only(left=12, right=12, top=16, bottom=12),
        content=ft.Column(
            [
                tickets_caption,
                ticket_list,
                new_ticket_btn,
                delete_ticket_btn,
                version_btn,
            ],
            expand=True,
            spacing=10,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        ),
    )

    # Tarjeta de busqueda + grilla de productos. Alto fijo (0.2.13): la barra
    # queda siempre en el mismo lugar, se busque o no.
    consultar_precio_btn = ft.OutlinedButton(
        "Consultar precio",
        icon=ft.Icons.PRICE_CHECK,
        tooltip="Ver cuánto cuesta un producto sin agregarlo al ticket (F6)",
        on_click=lambda e: open_consultar_precio(),
        height=48,
        style=ft.ButtonStyle(
            shape=ft.RoundedRectangleBorder(radius=10),
            side=ft.BorderSide(width=1.5, color=PRIMARY),
            color=PRIMARY,
        ),
    )
    search_card = _card(
        ft.Column(
            [
                ft.Row([search_input, consultar_precio_btn], spacing=10),
                grid_box,
            ],
            spacing=10,
        )
    )

    # Tarjeta del ticket actual.
    common_btn = ft.TextButton(
        "Producto común",
        icon=ft.Icons.EDIT_NOTE,
        on_click=lambda e: open_common_dialog(),
        style=ft.ButtonStyle(color=PRIMARY, shape=ft.RoundedRectangleBorder(radius=10)),
    )
    dividir_btn = ft.TextButton(
        "Dividir cuenta",
        icon=ft.Icons.CALL_SPLIT,
        on_click=lambda e: open_split_dialog(),
        height=48,
        visible=False,  # lo decide sync_modo
        style=ft.ButtonStyle(color=PRIMARY, shape=ft.RoundedRectangleBorder(radius=10)),
    )
    devolver_env_btn = ft.TextButton(
        "Devolver envases",
        icon=ft.Icons.KEYBOARD_RETURN,
        on_click=lambda e: open_devolver_envases_dialog(),
        style=ft.ButtonStyle(color=PRIMARY, shape=ft.RoundedRectangleBorder(radius=10)),
        height=48,
        visible=False,  # Fase AS: visible solo si hay tipos activos
    )
    deshacer_btn = ft.TextButton(
        "Deshacer",
        icon=ft.Icons.UNDO,
        tooltip="Deshacer el último escaneo",
        on_click=deshacer_ultimo,
        disabled=True,
        style=ft.ButtonStyle(color=PRIMARY, shape=ft.RoundedRectangleBorder(radius=10)),
    )
    clear_btn = ft.TextButton(
        "Limpiar ticket",
        on_click=lambda e: ask_clear_ticket(),
        style=ft.ButtonStyle(
            color=ERROR,
            shape=ft.RoundedRectangleBorder(radius=10),
            side=ft.BorderSide(width=1, color=BORDER),
        ),
    )
    ticket_scroll = ft.Column(
        [
            # Scroll horizontal: las acciones nunca quedan cortadas.
            ft.Row([table], scroll=ft.ScrollMode.AUTO),
            ticket_empty,
        ],
        scroll=ft.ScrollMode.AUTO,
        expand=True,
    )
    ticket_card = _card(
        ft.Stack(
            [
                ft.Column(
                    [
                        ft.Row(
                            [
                                ticket_title,
                                hoy_lbl,
                                deshacer_btn,
                                common_btn,
                                devolver_env_btn,
                                dividir_btn,
                                clear_btn,
                            ],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN, wrap=True, run_spacing=4,
                        ),
                        conn_bar,
                        venta_aviso,
                        envases_box,
                        neto_aviso,
                        ticket_scroll,
                    ],
                    spacing=8,
                    expand=True,
                ),
                stock_bar,  # flotante: avisa sin empujar el ticket
            ],
            expand=True,
        ),
        expand=True,
    )

    main_col = ft.Column([search_card, ticket_card], expand=True, spacing=14)

    # Tarjeta del total: lo unico que "grita" junto al boton Cobrar.
    cobrar_btn = ft.FilledButton(
        content=ft.Text("Cobrar", size=17, weight=ft.FontWeight.W_800),
        on_click=open_charge_dialog,
        style=_state_style(PRIMARY, PRIMARY_TEXT, radius=12),
        height=56,
        disabled=True,  # hasta que haya sesion y ticket (paint_total_descuento)
    )

    # Fiar: contorno en vez de relleno, para no tocarlo creyendo que es Cobrar.
    fiar_btn = ft.OutlinedButton(
        content=ft.Text("Dejar fiado", size=15, weight=ft.FontWeight.W_700),
        icon=ft.Icons.MENU_BOOK, on_click=open_fiar_dialog, height=48, visible=False,
        style=ft.ButtonStyle(
            shape=ft.RoundedRectangleBorder(radius=12),
            side={ft.ControlState.DISABLED: ft.BorderSide(width=1, color=BORDER),
                  ft.ControlState.DEFAULT: ft.BorderSide(width=2, color=PRIMARY)},
            color={ft.ControlState.DISABLED: DISABLED_TEXT, ft.ControlState.DEFAULT: PRIMARY}),
    )

    # Comprobante de la ultima venta, solo si la cajera lo pide (0.2.13: ya no
    # sale solo tras cobrar).
    last_receipt_btn = ft.TextButton(
        "Último comprobante",
        visible=False,
        on_click=lambda e: abrir_ultimo_comprobante(
            last_sale["sale_id"], last_sale["summary"], last_sale["received"]
        ),
        style=ft.ButtonStyle(color=PRIMARY, shape=ft.RoundedRectangleBorder(radius=10)),
    )

    # Cierre de turno
    def _close_turn(e=None):
        def cerrado():
            refresh_hoy()
            if backend.is_remote:
                paint_conexion()  # el cierre puede quedar por enviar
            page.update()

        turnos_view.close_turn_dialog(page, cerrado, backend)

    close_turn_btn = ft.TextButton(
        "Cerrar turno",
        on_click=_close_turn,
        style=ft.ButtonStyle(color=ERROR, shape=ft.RoundedRectangleBorder(radius=10)),
    )

    # Fase AG: entradas y salidas de efectivo del turno (no son ventas).
    caja_mov_btn = ft.TextButton(
        "Movimiento de caja",
        on_click=lambda e: turnos_view.movimientos_caja_dialog(page, backend, read_only()),
        style=ft.ButtonStyle(color=PRIMARY, shape=ft.RoundedRectangleBorder(radius=10)),
    )


    def _sum_row(label, value):
        return ft.Row(
            [ft.Text(label, color=MUTED, size=13.5), value],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        )

    summary_card = _card(
        ft.Column(
            [
                _caps("Total a cobrar"),
                total_lbl,
                desc_line_row,
                _sum_row("Subtotal", subtotal_lbl),
                _sum_row("Ítems", items_lbl),
                ft.Divider(height=5, thickness=1, color=BORDER),
                ft.Row([ventas_hoy_btn, last_receipt_btn], spacing=0,
                       alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                ft.Row([caja_mov_btn, close_turn_btn], spacing=0, wrap=False,
                       alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            ],
            spacing=2,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        ),
        padding=ft.Padding.symmetric(horizontal=12, vertical=9),
        width=270,
    )
    descuento_card = _card(
        ft.Column(
            [
                ft.Row([_caps("Descuento"), ft.Container(expand=True),
                        ft.Text("opcional", color=MUTED, size=12)], spacing=4),
                ft.Row(list(desc_chips.values()), spacing=6, wrap=True),
                ft.Row([desc_valor_card, desc_motivo_card], spacing=6),
                ft.Row([desc_pin_card]), desc_error_card,
            ],
            spacing=6,
        ),
        padding=ft.Padding.symmetric(horizontal=12, vertical=9),
        width=270,
    )
    cliente_row = ft.Container(
        content=ft.Row(
            [cliente_nombre, cliente_deuda_pill, cliente_elegir_btn, cliente_buscar_btn,
             cliente_nuevo_btn, cliente_quitar_btn],
            spacing=4, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        width=270, height=38, padding=ft.Padding.symmetric(horizontal=2),
    )
    # Lo de arriba se desplaza si no cabe; Cobrar y Dejar fiado quedan fijos abajo, siempre a la vista.
    right_col = ft.Column(
        [ft.Column([summary_card, descuento_card, cliente_row], spacing=8, expand=True,
                   scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
         cobrar_btn, fiar_btn],
        width=270, spacing=8, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    for _b in (ventas_hoy_btn, last_receipt_btn, caja_mov_btn, close_turn_btn, cliente_elegir_btn, cliente_nuevo_btn,
               cliente_quitar_btn):  # columna compacta: entera a la vista a 1366x768, sin bajar
        _b.height = 32
        _b.style = ft.ButtonStyle(
            color=ERROR if _b is close_turn_btn else PRIMARY, text_style=ft.TextStyle(size=12.5),
            padding=ft.Padding.symmetric(horizontal=8), shape=ft.RoundedRectangleBorder(radius=10))

    # El area central cambia entre el POS y la vista Productos sin
    # reconstruir nada: el ticket actual y la busqueda se conservan.
    content_area = ft.Row(
        [main_col, right_col],
        expand=True,
        spacing=14,
        vertical_alignment=ft.CrossAxisAlignment.START,
    )

    # Pestanas arriba: la activa en primario, la otra texto atenuado sin
    # fondo (un FilledButton transparente se veia gris, como deshabilitado).
    nav_pos_btn = ft.Container(border_radius=10, ink=True)
    nav_prod_btn = ft.Container(border_radius=10, ink=True)
    nav_rep_btn = ft.Container(border_radius=10, ink=True)
    nav_cfg_btn = ft.Container(border_radius=10, ink=True)
    nav_fia_btn = ft.Container(border_radius=10, ink=True)
    nav_com_btn = ft.Container(border_radius=10, ink=True)
    nav_mes_btn = ft.Container(border_radius=10, ink=True, visible=tables_mode_on())
    tabs = (
        (nav_pos_btn, "pos", "POS", ft.Icons.POINT_OF_SALE),
        (nav_mes_btn, "mesas", "Mesas", ft.Icons.TABLE_RESTAURANT),
        (nav_prod_btn, "productos", "Productos", ft.Icons.INVENTORY_2),
        (nav_com_btn, "compras", "Compras", ft.Icons.LOCAL_SHIPPING),
        (nav_fia_btn, "clientes", "Clientes", ft.Icons.PEOPLE),
        (nav_rep_btn, "reportes", "Reportes", ft.Icons.BAR_CHART),
        (nav_cfg_btn, "config", "Configuración", ft.Icons.SETTINGS_OUTLINED),
    )
    # Caja cliente: Productos se ve solo lectura con datos de la Caja 1.
    # Clientes siempre visible: con fiados apagados igual sirve para notas y
    # datos, y los abonos de saldos pendientes siguen permitidos.
    clientes_visible_inicial = True

    tabs_pintadas = {}
    barra = {"nivel": 0, "lista": False}

    def nivel_barra():
        """0 = barra completa, 1 = pestañas sin icono, 2 = ventana chica. Asi «Cambiar usuario» y «Ayuda»
        siempre caben (a 1366 de ancho la barra completa se salia por la derecha)."""
        ancho = getattr(page, "width", None) or 1920
        return 0 if ancho >= 1640 else 1 if ancho >= 1240 else 2

    def ajustar_barra(e=None):
        """Al partir, al cambiar el tamaño de la ventana y al cambiar los nombres."""
        nivel = nivel_barra()
        if e not in ("inicio", "nombres") and nivel == barra["nivel"]:
            return
        barra["nivel"] = nivel
        fila = top_bar.content
        fila.spacing = (6, 4, 0)[nivel]
        fila.controls[1].width = (24, 8, 2)[nivel]
        user_lbl.visible = nivel == 0
        brand_sub.visible = nivel == 0
        brand_user.visible = nivel > 0
        for b in (users_btn, cambiar_btn, ayuda_btn):
            b.style = ft.ButtonStyle(color=PRIMARY, padding=ft.Padding.symmetric(horizontal=(12, 10, 7)[nivel]))
        users_btn.icon = None if nivel == 2 else ft.Icons.MANAGE_ACCOUNTS
        cambiar_btn.icon = None if nivel == 2 else ft.Icons.SWITCH_ACCOUNT
        # El nombre del negocio, si es largo, va completo en dos lineas (0.2.11): con letra y margen
        # menores la barra no crece. El de usuario se corta con «…», sin empujar los botones afuera.
        ancho = (None, 170, 112)[nivel]
        for t in (brand_name, brand_user):
            t.width = ancho if ancho and len(t.value or "") * (8.5 if t is brand_name else 6.2) > ancho else None
        dos_lineas = brand_name.width is not None
        brand_name.max_lines = 2 if dos_lineas else 1
        brand_name.size = (13 if nivel == 1 else 12) if dos_lineas else 16
        brand_name.style = ft.TextStyle(height=1.15) if dos_lineas else None
        top_bar.padding = ft.Padding.symmetric(horizontal=(16, 12, 8)[nivel], vertical=6 if dos_lineas else 10)
        conn_corto = conn_badge.content.controls[1]
        conn_corto.value = "Sin conexión con la Caja 1" if nivel == 0 else "Sin conexión"
        conn_corto.visible = nivel < 2
        paint_licencia_badge()  # «vence en N días»: en la barra si cabe; si no, en la franja de abajo
        paint_tabs(current_view["name"])
        if e not in ("inicio", "nombres"):
            page.update()

    def paint_tabs(active):
        nivel = barra["nivel"]
        for btn, name, label, icon in tabs:
            on = name == active
            insignia = (stock_bajo_state["n"], stock_bajo_state["critico"]) if name == "productos" else None
            if tabs_pintadas.get(name) == (on, insignia, nivel):
                continue
            tabs_pintadas[name] = (on, insignia, nivel)
            fg = PRIMARY_TEXT if on else MUTED
            controles = [
                ft.Icon(icon, size=19, color=fg, visible=nivel == 0),
                ft.Text(label, color=fg, weight=ft.FontWeight.BOLD, size=13 if nivel == 2 else 14),
            ]
            if name == "productos" and stock_bajo_state["n"]:
                controles.append(ft.Container(
                    content=ft.Text(str(stock_bajo_state["n"]), color="#ffffff", size=11,
                                    weight=ft.FontWeight.W_800),
                    bgcolor="#c0392b" if stock_bajo_state["critico"] else "#d97706",
                    border_radius=999,
                    padding=ft.Padding.symmetric(horizontal=7, vertical=1),
                    tooltip=f'{stock_bajo_state["n"]} producto(s) con stock bajo',
                ))
            btn.content = ft.Row(controles, spacing=(8, 6, 4)[nivel], tight=True)
            btn.bgcolor = PRIMARY if on else None
            btn.padding = ft.Padding.symmetric(horizontal=(16, 11, 7)[nivel], vertical=10)

    def refrescar_insignia_stock():
        """Insignia de stock bajo en Productos: ambar, roja si alguno llego a 0.
        Sin dato (sin conexion, sin inventario, Developer) no hay insignia."""
        n, critico = 0, False
        if not core_session.es_developer() and inventario_on():
            try:
                resumen = backend.resumen_stock_bajo()
                n, critico = resumen["n"], resumen["critico"]
            except Exception as exc:
                registro_errores.registrar("Contar el stock bajo", exc)
                n, critico = 0, False
        if (n, critico) != (stock_bajo_state["n"], stock_bajo_state["critico"]):
            stock_bajo_state.update(n=n, critico=critico)
            paint_tabs(current_view["name"])

    def _colors():
        """Paleta activa como diccionario para las vistas nuevas."""
        return get_theme(current_theme["name"])

    def change_theme(name):
        """Aplica el tema sin reiniciar: reconstruye la interfaz con la paleta
        nueva y restaura el estado (ticket actual, busqueda, vista, rango de
        fechas y lo escrito en Configuracion). No toca la base de datos.
        """
        state = {
            "theme": name,
            "ticket_id": current_ticket_id,
            "descuentos": {tid: dict(est) for tid, est in descuentos_ticket.items()},
            "last_sale": dict(last_sale),
            "search": search_input.value or "",
            "view": current_view["name"],
            # Una vista que nunca se abrio no tiene nada propio que conservar.
            "desde": vistas["reportes"].in_desde.value if "reportes" in vistas else restore.get("desde"),
            "hasta": vistas["reportes"].in_hasta.value if "reportes" in vistas else restore.get("hasta"),
            "cfg_fields": vistas["config"].snapshot() if "config" in vistas else restore.get("cfg_fields"),
            "backend": backend,
            "licencia": licencia_state["r"],
        }
        # Los dialogos abiertos se pierden (pertenecen a la interfaz vieja).
        # No se limpia page.controls: main() reemplaza la raiz de una vez,
        # sin blanco ni paso por POS (0.2.13).
        page.overlay.clear()
        main(page, restore=state)

    def on_config_saved(cfg):
        """Tras Guardar en Configuracion: nombre del negocio en la barra."""
        if core_session.es_developer():
            return
        new_name = (cfg.get("business_name") or "Mi POS").strip() or "Mi POS"
        brand_name.value = brand_name.tooltip = new_name
        ajustar_barra("nombres")
        brand_initial.value = (new_name[:1] or "M").upper()
        _b64 = core_config.logo_b64(cfg)
        brand_logo.visible = bool(_b64)
        brand_initial.visible = not _b64
        logo_vacio.visible = bool(_b64)
        sonido_state["on"] = core_config.sonido_escaneo(cfg)
        if _b64:
            brand_logo.src = logo_vacio.src = f"data:image/png;base64,{_b64}"
        nav_mes_btn.visible = tables_mode_on()
        sync_modo()
        nav_com_btn.visible = core_session.es_admin() and inventario_on(refrescar=True)
        page.update()

    # Licencia (Fase U): aviso visible en "aviso" y permanente en gracia y solo
    # lectura. El modo (lic_mode) se decidio al abrir, arriba.
    lic_text = ft.Text("", color=WARN_TEXT, size=12.5, weight=ft.FontWeight.W_600)
    lic_icon = ft.Icon(ft.Icons.INFO_OUTLINE, color=WARN_TEXT, size=16)
    lic_badge = ft.Container(
        content=ft.Row([lic_icon, lic_text], spacing=6, tight=True),
        bgcolor=WARN_BG, border_radius=8, padding=ft.Padding.symmetric(horizontal=10, vertical=6),
        tooltip="Ver la licencia en Configuración", visible=False,
    )
    # Franja bajo la barra superior: no se puede cerrar mientras dure la gracia
    # o el solo lectura.
    lic_banner_text = ft.Text("", color=WARN_TEXT, weight=ft.FontWeight.W_700, size=13.5, expand=True)
    lic_banner_icon = ft.Icon(ft.Icons.LOCK_OUTLINE, color=WARN_TEXT, size=20)
    lic_banner_btn = ft.FilledButton("Confirmar la fecha", height=40, visible=False,
                                     style=_state_style(PRIMARY, PRIMARY_TEXT),
                                     on_click=lambda e: open_confirmar_fecha())
    lic_banner = ft.Container(
        content=ft.Row([lic_banner_icon, lic_banner_text, lic_banner_btn], spacing=8),
        bgcolor=WARN_BG, padding=ft.Padding.symmetric(horizontal=16, vertical=8), visible=False,
    )

    # 0.2.16: respaldo externo con problemas. Franja y no cuadro: avisa sin frenar la venta.
    resp_banner_text = ft.Text("", color=WARN_TEXT, weight=ft.FontWeight.W_600, size=13, expand=True)
    resp_banner = ft.Container(
        content=ft.Row([ft.Icon(ft.Icons.SAVE, color=WARN_TEXT, size=20), resp_banner_text], spacing=8),
        bgcolor=WARN_BG, padding=ft.Padding.symmetric(horizontal=16, vertical=4), visible=False,
    )

    def paint_respaldo_externo():
        resp_banner_text.value = "" if backend.is_remote else respaldo_externo.aviso()
        resp_banner.visible = bool(resp_banner_text.value)

    # 0.2.25: hay una version nueva publicada y se actualiza de un clic. La franja no frena la
    # venta: descargar corre en otro hilo, instalar pide confirmacion y solo lo hace un admin.
    version_banner_text = ft.Text("", color=TEXT, size=13, expand=True)
    version_progress = ft.ProgressBar(value=0, width=170, color=PRIMARY, visible=False)
    act_estado = {"fase": "aviso", "mensaje": "", "progreso": 0.0, "instalador": None, "release": None}
    resultado_act = actualizacion.resultado_anterior()

    def cerrar_aviso_version(e=None):
        if act_estado["fase"] == "lista":
            # «Ahora no» tambien con la descarga lista: se esconde mientras el programa siga
            # abierto y el instalador verificado queda guardado para la proxima apertura.
            version_auto.descartar()
        elif resultado_act and not resultado_act.get("ok"):
            actualizacion.marcar_resultado_visto()
            resultado_act["visto"] = True
        elif act_estado["fase"] in ("aviso", "error"):
            version_auto.descartar()
            act_estado.update(fase="aviso", mensaje="")
        paint_version()
        page.update()

    def cobro_en_curso():
        """Cobrar, cobrar subcuenta, dividir o fiar abiertos: no se instala encima de eso."""
        titulos = {"Cobrar", "Cobrar subcuenta", "Dividir cuenta", "Dejar fiado"}
        return any(isinstance(c, ft.AlertDialog) and c.open
                   and getattr(c.title, "value", None) in titulos for c in page.overlay)

    def pintar_version_desde_hilo():
        async def pintar():
            paint_version()
            page.update()
        page.run_task(pintar)

    def descargar_actualizacion():
        """En un hilo: orden entre cajas, descarga verificada y aviso. La venta sigue."""
        try:
            rel = act_estado["release"] or version_auto.release() or version.buscar_release()
            if not rel:
                raise actualizacion.ErrorActualizacion(
                    "Ya no se encontró la actualización publicada. Inténtalo más tarde.")
            act_estado["release"] = rel
            ok, mensaje = actualizacion.revisar_orden(backend, rel["version"])
            if not ok:
                raise actualizacion.ErrorActualizacion(mensaje)

            ultimo = [-1]

            def progreso(hecho, total):
                porcentaje = int(100 * hecho / total) if total else 0
                act_estado["progreso"] = hecho / total if total else 0
                if porcentaje != ultimo[0]:  # repintar por porcentaje, no por pedazo
                    ultimo[0] = porcentaje
                    pintar_version_desde_hilo()
            act_estado["instalador"] = actualizacion.descargar(rel, progreso=progreso)
            version_auto.marcar_instalador_listo(act_estado["instalador"])
            act_estado.update(fase="lista", mensaje="", progreso=1.0)
        except actualizacion.ErrorActualizacion as exc:
            act_estado.update(fase="error", mensaje=str(exc))
        except version.SinRespuesta:
            act_estado.update(fase="error", mensaje="No se pudo descargar por la conexión. "
                                                    "Puedes seguir vendiendo e intentarlo de nuevo.")
        except Exception as exc:  # noqa: BLE001 - actualizar nunca puede botar la venta
            registro_errores.registrar("Actualizar Mi POS", exc)
            act_estado.update(fase="error", mensaje="No se pudo preparar la actualización. "
                                                    "Inténtalo de nuevo o pide ayuda a soporte.")
        pintar_version_desde_hilo()
        if act_estado["fase"] == "lista":
            async def confirmar_si_se_puede():
                if not any_dialog_open():
                    confirmar_instalar()
            page.run_task(confirmar_si_se_puede)

    def tocar_actualizar(e=None):
        if act_estado["fase"] == "descargando":
            return
        if not core_session.es_admin():
            show_message("Solo un administrador puede actualizar Mi POS. Usa «Cambiar usuario» "
                         "para que entre con su PIN y toque «Actualizar ahora».", 440)
            return
        if act_estado["fase"] == "lista":
            confirmar_instalar()
            return
        act_estado.update(fase="descargando", mensaje="", progreso=0.0)
        paint_version()
        page.update()
        threading.Thread(target=descargar_actualizacion, name="mipos-actualizar", daemon=True).start()

    def confirmar_instalar():
        rel = act_estado["release"] or {}
        if cobro_en_curso():
            show_message("Termina el cobro que está abierto y después toca «Instalar ahora». "
                         "La actualización ya quedó descargada.", 440)
            return
        dlg = ft.AlertDialog(
            modal=True, title=ft.Text("Actualizar Mi POS", color=TEXT), bgcolor=WHITE,
            content=ft.Text(f"Mi POS se cerrará y volverá a abrir actualizado a la {rel.get('version', '')}. "
                            "Los tickets abiertos quedan guardados y tus datos no se borran.", color=TEXT, width=420),
            actions=[
                ft.TextButton("Ahora no", autofocus=True, on_click=lambda e: close_dialog(dlg),
                              style=ft.ButtonStyle(color=PRIMARY)),
                ft.FilledButton("Actualizar ahora", style=_state_style(PRIMARY, PRIMARY_TEXT),
                                on_click=lambda e: instalar_actualizacion(dlg)),
            ])
        open_dialog(dlg)

    def instalar_actualizacion(dlg):
        if not core_session.es_admin():
            close_dialog(dlg)
            show_message("Solo un administrador puede actualizar Mi POS.", 440)
            return
        if cobro_en_curso():
            close_dialog(dlg)
            show_message("Termina el cobro que está abierto y después toca «Instalar ahora».", 440)
            return
        rel = act_estado["release"]
        programa = actualizacion.programa_instalado()
        if not programa:
            close_dialog(dlg)
            show_message("Esta copia de Mi POS no está instalada como programa, así que no se puede "
                         "actualizar sola. Descarga el instalador desde la página de descargas.", 440)
            return
        ok, mensaje = actualizacion.revisar_orden(backend, rel["version"])
        if not ok:
            close_dialog(dlg)
            act_estado.update(fase="error", mensaje=mensaje)
            paint_version()
            page.update()
            return
        try:
            script, plan_ruta, _plan = actualizacion.preparar_ayudante(rel, act_estado["instalador"], programa)
            actualizacion.lanzar_ayudante(script, plan_ruta)
        except Exception as exc:  # noqa: BLE001
            registro_errores.registrar("Partir el ayudante de actualizacion", exc)
            close_dialog(dlg)
            show_message("No se pudo partir la actualización. Mi POS sigue como estaba; "
                         "inténtalo de nuevo o pide ayuda a soporte.", 440)
            return
        close_dialog(dlg)
        act_estado.update(fase="instalando", mensaje="Actualizando Mi POS… se cerrará y volverá a abrir solo.")
        paint_version()
        page.update()
        # El ayudante espera este cierre. Si la ventana no se cierra sola, se sale igual:
        # los tickets ya estan guardados en la base.
        threading.Timer(6, lambda: os._exit(0)).start()

        async def cerrar_programa():
            await asyncio.sleep(0.6)
            try:
                await page.window.destroy()
            except Exception:
                os._exit(0)
        page.run_task(cerrar_programa)

    version_update_btn = ft.TextButton("Actualizar ahora", style=ft.ButtonStyle(color=PRIMARY),
                                       on_click=tocar_actualizar)
    version_banner = ft.Container(
        content=ft.Row([ft.Icon(ft.Icons.SYSTEM_UPDATE, color=PRIMARY, size=20), version_banner_text,
                        version_progress, version_update_btn,
                        ft.TextButton("Ahora no", style=ft.ButtonStyle(color=PRIMARY),
                                      on_click=cerrar_aviso_version)],
                       spacing=8),
        bgcolor=SURFACE2, padding=ft.Padding.symmetric(horizontal=16, vertical=0), visible=False,
    )

    def paint_version():
        fase = act_estado["fase"]
        if resultado_act and not resultado_act.get("ok") and not resultado_act.get("visto") and fase == "aviso":
            version_banner_text.value = resultado_act.get("mensaje") or "La actualización no resultó."
            version_progress.visible = False
            version_update_btn.visible = False
            version_banner.visible = True
            return
        version_update_btn.visible = True
        v = version_auto.por_avisar()
        rel = act_estado["release"] or version_auto.release() or {}
        destino = rel.get("version") or v
        if fase == "descargando":
            version_banner_text.value = (f"Descargando la actualización {destino or ''}… "
                                         "Puedes seguir vendiendo.")
            version_progress.value = act_estado["progreso"]
            version_progress.visible = True
            version_update_btn.content = "Descargando…"
            version_update_btn.disabled = True
            version_banner.visible = True
        elif fase == "lista":
            version_banner_text.value = (f"La actualización {destino or ''} ya está descargada y verificada. "
                                         "Puedes seguir vendiendo hasta que la instales.")
            version_progress.value = 1
            version_progress.visible = True
            version_update_btn.content = "Instalar ahora"
            version_update_btn.disabled = False
            # Pospuesta con «Ahora no»: escondida en esta apertura, sin perder el instalador.
            version_banner.visible = not version_auto.pospuesta()
        elif fase == "error":
            version_banner_text.value = act_estado["mensaje"]
            version_progress.visible = False
            version_update_btn.content = "Reintentar"
            version_update_btn.disabled = False
            version_banner.visible = True
        elif fase == "instalando":
            version_banner_text.value = act_estado["mensaje"]
            version_progress.visible = False
            version_update_btn.disabled = True
            version_banner.visible = True
        elif v:
            version_banner_text.value = (f"Hay una versión nueva de Mi POS: {v} (esta caja tiene la "
                                         f"{version.VERSION}). Puedes seguir vendiendo.")
            version_progress.visible = False
            version_update_btn.content = "Actualizar ahora"
            version_update_btn.disabled = False
            version_banner.visible = True
        else:
            version_banner.visible = False

    def version_lista():
        """Corre en el hilo que busca versiones: la pantalla se toca solo desde el suyo."""
        pintar_version_desde_hilo()

    def respaldo_externo_listo():
        """Termino una copia (bien o mal). Corre en el hilo del respaldo: la pantalla se toca solo desde el suyo."""
        async def pintar():
            paint_respaldo_externo()
            if "config" in vistas:
                vistas["config"].respaldo_externo_listo()
            page.update()

        page.run_task(pintar)

    def paint_licencia_badge():
        modo, aviso = lic_mode["modo"], lic_mode.get("aviso")
        lic_text.value = aviso or ""
        por_vencer = modo == "aviso" and bool(aviso)
        lic_badge.visible = por_vencer and barra["nivel"] == 0
        lic_banner.visible = modo in ("gracia", core_licencia.SOLO_LECTURA) or (por_vencer and barra["nivel"] > 0)
        lic_banner_btn.visible = bloqueada_por_reloj()
        if modo == core_licencia.SOLO_LECTURA:
            lic_banner_icon.name = ft.Icons.LOCK_OUTLINE
            lic_banner_icon.color = lic_banner_text.color = ERROR
            lic_banner_text.value = f"Solo lectura. {aviso or core_licencia.MENSAJE_SOLO_LECTURA}"
        else:
            lic_banner_icon.name = ft.Icons.WARNING_AMBER
            lic_banner_icon.color = lic_banner_text.color = WARN_TEXT
            lic_banner_text.value = aviso or ""
        # Botones de escritura del POS: deshabilitados en solo lectura.
        for b in (new_ticket_btn, delete_ticket_btn, common_btn, clear_btn):
            b.disabled = read_only()
        deshacer_btn.disabled = read_only() or not any(
            e["tid"] == current_ticket_id for e in deshacer_pila)
        for nombre in vistas:
            sincronizar_solo_lectura(nombre)

    def bloqueada_por_reloj():
        return not backend.is_remote and core_licencia.bloqueada_por_reloj()

    def open_confirmar_fecha():
        """QA B3: la salida del solo lectura cuando la app ya vio una fecha posterior a la de hoy."""
        if not core_session.es_admin():
            show_message("Solo un administrador puede confirmar la fecha del equipo. "
                         "Usa «Cambiar usuario» para que entre con su PIN y toque «Confirmar la fecha».", 440)
            return
        hoy = date.today()
        pin = ft.TextField(label="PIN de administrador", password=True, can_reveal_password=True, width=360,
                           autofocus=True, color=TEXT, bgcolor=WHITE, border=_outline(),
                           label_style=ft.TextStyle(color=MUTED))
        error = ft.Text("", color=ERROR)
        fecha_lbl = ft.Text("", size=22, weight=ft.FontWeight.BOLD, color=PRIMARY)

        def pintar_fecha():
            fecha_lbl.value = f"Hoy es {hoy.strftime('%d-%m-%Y')}"

        def confirmar(e=None):
            nonlocal hoy
            if hoy != date.today():  # la corrigieron con esta ventana abierta
                hoy = date.today()
                pintar_fecha()
                error.value = "La fecha del equipo cambió. Revisa que esta sea la correcta y confirma de nuevo."
                page.update()
                return
            try:
                lic_mode.update(core_licencia.recuperar_reloj(pin.value, hoy))
            except (PermissionError, ValueError) as exc:
                pin.value = ""
                error.value = getattr(exc, "mensaje", None) or str(exc)
                page.update()
                return
            close_dialog(dlg)
            paint_licencia_badge()
            if "config" in vistas:
                vistas["config"].refrescar_licencia()
            refresh_ui()
            page.update()
            if read_only():
                show_message(f"La fecha quedó confirmada, pero la app sigue en solo lectura. {read_only_message()}")
            elif not _preguntar_modo_si_falta():
                _pedir_turno_si_falta()

        pintar_fecha()
        pin.on_submit = confirmar
        dlg = ft.AlertDialog(
            modal=True, bgcolor=WHITE, title=ft.Text("Confirmar la fecha del equipo", color=TEXT),
            content=ft.Column([
                ft.Text("Mi POS ya registró una fecha posterior a la de hoy, y por eso no deja vender. "
                        "Pasa cuando el reloj del equipo está atrasado o estuvo adelantado.", color=TEXT),
                fecha_lbl,
                ft.Text("Si no es la fecha de hoy, corrígela en Windows antes de seguir. Si es la correcta, "
                        "confírmala con tu PIN. Queda registrado quién la confirmó y cuándo.", color=TEXT),
                pin, error], tight=True, width=440),
            actions=[ft.FilledButton("La fecha es correcta", on_click=confirmar,
                                     style=_state_style(PRIMARY, PRIMARY_TEXT)),
                     ft.TextButton("Cancelar", on_click=lambda e: close_dialog(dlg),
                                   style=ft.ButtonStyle(color=PRIMARY))])
        open_dialog(dlg)

    def on_licencia_change(resultado):
        """Se cargo una licencia en Configuracion. Si permite operar, la app
        desbloquea sin reiniciar; nunca se bloquea a mitad de la sesion."""
        licencia_state["r"] = resultado
        if backend.is_remote:
            pass  # en una caja cliente manda la Caja 1: se carga alla
        else:
            lic_mode.update(core_licencia.aplicar_licencia_cargada(resultado))
        paint_licencia_badge()
        refresh_ui()
        page.update()
        # Si el modo quedó pendiente por falta de licencia, ahora que ya se
        # puede guardar se pregunta al tiro, sin esperar a reabrir la app.
        if not read_only():
            _preguntar_modo_si_falta()

    def on_restaurado():
        """Fase AO: se restauro un respaldo. core ya dejo la app en solo lectura hasta reiniciar."""
        lic_mode.update({"modo": core_licencia.get_modo(), "aviso": core_licencia.get_aviso()})
        paint_licencia_badge()
        page.update()

    # ---------- Vistas de la barra ----------
    # Cada una se arma la primera vez que se abre (0.2.10): al partir solo se necesita el POS, y armar
    # las seis demoraba la primera pantalla (Configuración ademas consulta las impresoras de Windows).
    vistas, tarjetas = {}, {}

    def _titulo_vista(texto):
        return ft.Text(texto, size=22, weight=ft.FontWeight.BOLD, color=TEXT)

    def abrir_vista(nombre):
        """La vista `nombre`, armandola si es la primera vez."""
        if nombre in vistas:
            return vistas[nombre]
        contenido = None
        if nombre == "productos":
            # Al crear/editar/quitar un producto, la grilla del POS se actualiza.
            v = ProductosView(page, on_products_changed=lambda: (
                refresh_grid(), refrescar_insignia_stock()), backend=backend)
            contenido = ft.Column(
                [_titulo_vista("Productos"),
                 ft.Text("Crea, edita y desactiva productos. El stock bajo se marca en rojo.",
                         color=MUTED, size=13.5), v], spacing=6, expand=True)
        elif nombre == "reportes":
            v = ReportesView(page, _colors(), backend=backend)
            if restore.get("desde") is not None:
                v.in_desde.value, v.in_hasta.value = restore["desde"], restore["hasta"]
            contenido = ft.Column([_titulo_vista("Reportes"), v], spacing=6, expand=True)
        elif nombre == "config":
            v = ConfigView(page, _colors(), on_theme_change=change_theme, on_saved=on_config_saved,
                           backend=backend, licencia=licencia_state["r"],
                           on_licencia_change=on_licencia_change, on_restaurado=on_restaurado,
                           on_llave=lambda: after_login(), on_respaldo_externo=paint_respaldo_externo)
            if restore:
                v.restore(restore.get("cfg_fields"))
        elif nombre == "clientes":
            v = ClientesView(page, _colors(), backend, fiados_enabled=fiados_enabled,
                             on_usar_cliente=usar_cliente_en_ticket)
        elif nombre == "compras":
            v = ComprasView(page, _colors(), backend, on_stock_changed=refrescar_insignia_stock)
        else:
            v = MesasView(page, _colors(), backend, on_open=open_table_from_mesas)
        vistas[nombre] = v
        tarjetas[nombre] = _card(contenido or v, expand=True)
        sincronizar_solo_lectura(nombre)
        sincronizar_sesion(nombre)
        return v

    def sincronizar_solo_lectura(nombre):
        if nombre == "productos":  # cajero/caja adicional: solo ver
            vistas[nombre].set_read_only(read_only() or not core_session.es_admin() or backend.is_remote)
        elif nombre != "config":
            vistas[nombre].set_read_only(read_only())

    def sincronizar_sesion(nombre):
        """Lo que cada vista muestra u oculta segun quien entro."""
        if nombre == "productos":
            vistas[nombre].sync_telefono(inventario_on())  # QR solo admin en la Caja 1
        elif nombre == "config":
            vistas[nombre].refresh_boleta_session()
            vistas[nombre].refresh_inventario_session()  # clave/QR solo admin local; nota en caja adicional

    def usar_cliente_en_ticket(cliente_id):
        """Desde la ficha de Clientes: lo deja elegido en la venta y vuelve al POS."""
        if blocked():
            return
        tid = ensure_ticket()
        if tid is None:
            return
        try:
            backend.set_ticket_cliente(tid, cliente_id)
        except (SinConexion, ApiError, ValueError, core_licencia.SoloLecturaError) as exc:
            _cliente_error(exc)
            return
        apply_view("pos")

    async def open_table_from_mesas(name):
        """Fase AK: elegir una mesa en Mesas abre su cuenta en el POS."""
        if open_table(name):
            await show_view("pos")

    def paint_session():
        """Fase W: pestañas y botones segun el rol de la sesion."""
        u = core_session.actual()
        admin = core_session.es_admin()
        dev = core_session.es_developer()
        user_lbl.value = brand_user.value = f'{u["nombre"]} · {u["rol"]}' if u else "Sin sesión"
        # Developer: sin permiso a nada más que Boleta electrónica.
        for btn, *_ in tabs:
            btn.visible = not dev
        nav_rep_btn.visible = admin and not dev  # Reportes trae ganancia y margen
        nav_cfg_btn.visible = admin and not dev
        nav_com_btn.visible = admin and not dev and inventario_on()  # Fase AD: compras solo admin; Fase AN: con inventario
        nav_mes_btn.visible = (not dev) and tables_mode_on()
        sync_modo()
        nav_fia_btn.visible = (not dev) and clientes_visible_inicial
        users_btn.visible = admin and not backend.is_remote  # los usuarios viven en la Caja 1
        ayuda_btn.visible = not dev
        if barra["lista"]:
            ajustar_barra("nombres")  # incluye el aviso de licencia
        else:
            paint_licencia_badge()
        if dev:
            lic_badge.visible = False
        for nombre in vistas:
            sincronizar_sesion(nombre)
        if dev:
            apply_view("config")
        elif not admin and current_view["name"] in ("reportes", "config", "compras"):
            apply_view("pos")

    # Modo de trabajo pendiente (primer inicio saltado o sin licencia): el
    # diálogo se abre una sola vez por vez y vuelve en cada ingreso del
    # admin hasta que el modo quede elegido y guardado.
    _modo_dialogo_abierto = {"si": False}

    def _tras_elegir_modo(modo, cfg):
        _modo_dialogo_abierto["si"] = False
        # Refresco al tiro, sin reiniciar: Configuración sincronizada con lo
        # guardado (un Guardar posterior no pisa mesas/página/modo), pestaña
        # Mesas según el modo y vista inicial del perfil.
        if "config" in vistas:  # si aun no se abre, leera lo guardado al armarse
            vistas["config"].sincronizar_modo(cfg)
        paint_session()
        apply_view("mesas" if inicio_en_mesas() else "pos")
        page.update()
        _pedir_turno_si_falta()

    def _ir_a_cargar_licencia():
        _modo_dialogo_abierto["si"] = False
        apply_view("config")
        abrir_vista("config").mostrar_seccion("Licencia")
        page.update()

    def _dejar_modo_para_despues():
        _modo_dialogo_abierto["si"] = False
        _pedir_turno_si_falta()
        refrescar_insignia_stock()

    def _preguntar_modo_si_falta():
        """Abre el diálogo de modo si está pendiente; True si lo abrió.

        Solo admin en la Caja 1: el cajero no puede guardar configuración,
        así que a él no se le pregunta (queda para el próximo admin)."""
        if (_modo_dialogo_abierto["si"] or backend.is_remote
                or not core_session.es_admin()
                or not core_config.modo_pendiente(core_config.load_config())):
            return False
        _modo_dialogo_abierto["si"] = True
        primer_inicio.abrir_dialogo_tipo_negocio(
            page, _colors(), on_done=_tras_elegir_modo,
            on_cargar_licencia=_ir_a_cargar_licencia,
            on_saltar=_dejar_modo_para_despues,
            solo_lectura=read_only())
        return True

    def after_login():
        if core_session.es_developer():
            # Directo a Boleta electrónica: sin turno, sin stock, sin primer inicio.
            paint_session()
            page.update()
            return
        if backend.is_remote and not conn["online"]:
            retry_connection()  # la conexion pudo corregirse desde el login
        if backend.is_remote:
            enviar_turnos_primero()
        refrescar_modo_remoto()
        paint_session()
        if backend.is_remote:
            # Recien con sesion (token emitido en el login) se toca el negocio:
            # ticket, grilla y la vista actual se cargan ahora. Tambien cubre
            # sesion vencida: Cambiar usuario y entrar de nuevo deja todo listo.
            apply_view(current_view["name"])
            start_copia_if_needed()
        elif carga_inicial["pendiente"]:
            t0 = time.perf_counter()
            ensure_ticket()
            apply_view("pos")
            if inicio_en_mesas():
                apply_view("mesas")  # Fase AK: el local abre en el salon
            arranque.marca(f"catálogo y categorías cargados en {time.perf_counter() - t0:.2f} s (tras ingresar)")
        refresh_hoy()
        page.update()
        # Primer inicio: el admin elige el modo antes de abrir turno. No es
        # solo la instalación nueva: si se saltó o no había licencia, se
        # vuelve a preguntar en cada ingreso hasta que quede elegido.
        if bloqueada_por_reloj():
            # Sin esto no se puede ni abrir turno: el admin lo resuelve al entrar y el cajero ve que hacer.
            open_confirmar_fecha() if core_session.es_admin() else show_message(read_only_message(), 440)
            return
        if _preguntar_modo_si_falta():
            return
        _pedir_turno_si_falta()
        avisar_ticket_a_medias()
        refrescar_insignia_stock()  # sin popup: solo la insignia en Productos

    def enviar_turnos_primero():
        """Se abrio el programa con un cierre o una apertura de turno por enviar: la Caja 1 tiene que saberlo antes
        de preguntarle que turno hay, o se venderia en el anterior."""
        try:
            if cola_ventas.turnos_por_enviar():
                envio_ventas.vuelta(backend)
        except cola_ventas.ColaError:
            pass  # el aviso de conexion lo muestra

    def avisar_ticket_a_medias():
        """0.2.12: el programa se cerro con una venta sin cobrar. Se avisa una vez."""
        tickets = backend.tickets_a_medias() if backend.is_remote else []
        if not tickets:
            return
        lineas = []
        for t in tickets:
            lineas.append(f"• {t['nombre']}: {t['n']} producto{'' if t['n'] == 1 else 's'} por {fmt_money(t['total'])}")
        partes = ["Cuando se cerró el programa había una venta sin cobrar:", *lineas]
        if any(t["cobrando"] for t in tickets):
            partes.append("Se estaba cobrando justo en ese momento. Antes de repetirla, revisa en la Caja 1 si quedó.")
        if any(t.get("recuperado") for t in tickets):
            partes.append("Esos productos quedaron guardados en esta caja: el ticket ya está en la lista, "
                          "listo para seguir marcando o cobrar.")
        if any(t["local"] and not t.get("recuperado") for t in tickets):
            partes.append("Esos productos no quedaron guardados. Si la venta sigue, márcalos de nuevo.")
        if any(not t["local"] and not t.get("recuperado") for t in tickets):
            partes.append("Lo que estaba en la Caja 1 vuelve a aparecer cuando haya conexión. Si lo cobras ahora en "
                          "un ticket nuevo, elimina después el antiguo para no cobrarlo dos veces.")
        dlg = ft.AlertDialog(modal=True, bgcolor=WHITE, title=ft.Text("Quedó un ticket a medio armar", color=TEXT),
                             content=ft.Text("\n".join(partes), color=TEXT, width=440))

        def visto(e):
            backend.olvidar_tickets_a_medias()
            close_dialog(dlg)
        dlg.actions = [ft.FilledButton("Entendido", on_click=visto)]
        open_dialog(dlg)

    def _pedir_turno_si_falta():
        # Fase Y: tras login, si no hay turno abierto, pedir fondo inicial.
        # Fase AR: la caja cliente tambien, pero su turno vive en la Caja 1 (API).
        try:
            sin_turno = backend.turno_actual() is None
        except (SinConexion, ApiError):
            sin_turno = False  # sin conexion o caja rechazada: no se abre turno (ya se ve el motivo)
        if sin_turno:
            turnos_view.open_turn_dialog(page, lambda: page.update(), backend)

    async def _atajos_teclado(e):
        arriba = next((c for c in reversed(page.overlay) if isinstance(c, ft.AlertDialog) and c.open), None)
        teclas = arriba.data if arriba is not None and isinstance(arriba.data, dict) else {}
        accion = atajo_accion(getattr(e, "key", ""), any_dialog_open(), current_view["name"],
                              bool(teclas), hay_resultados=bool(busqueda["productos"]))
        if accion == "buscar":
            await focus_search()
        elif accion == "consultar_precio":
            open_consultar_precio()
        elif accion == "cobrar":
            if not cobrar_btn.disabled:
                open_charge_dialog(None)
        elif accion == "productos":
            await show_view("productos")
        elif accion == "resultado_siguiente":
            mover_resultado(1)
        elif accion == "resultado_anterior":
            mover_resultado(-1)
        elif accion == "quitar_linea":
            # Suprimir tambien borra letras: solo actua si no hay nada escrito ni otro campo en uso.
            if linea_marcada["id"] is not None and not search_input.value and not escribiendo:
                ask_delete_item(linea_marcada["id"])
        elif accion in teclas:
            r = teclas[accion](None)
            if asyncio.iscoroutine(r):
                await r
        elif accion == "cerrar_dialogo":
            for c in reversed(page.overlay):
                if isinstance(c, ft.AlertDialog) and c.open and not c.modal:
                    close_dialog(c)
                    break

    page.on_keyboard_event = _atajos_teclado
    if backend.is_remote:
        backend.en_venta = lambda: current_view["name"] in ("pos", "mesas")
        backend.al_cambiar = avisar_cambio_caja1

    def change_user(e=None):
        # No cerrar la sesion todavia: si cancela, sigue como estaba.
        usuarios_view.require_session(page, backend, after_login,
                                      on_cancel=lambda: (paint_session(), page.update()))

    def apply_view(name):
        """Muestra la vista `name` en el area central (sin foco)."""
        if core_session.es_developer():
            name = "config"  # Developer: solo Boleta electrónica
        if name in ("reportes", "compras") and not core_session.es_admin():
            name = "pos"  # Fase W: solo admin (ganancia, licencia); Fase AD: compras
        if name == "config" and not (core_session.es_admin() or core_session.es_developer()):
            name = "pos"
        if name == "mesas" and not tables_mode_on():
            name = "pos"
        nav_com_btn.visible = core_session.es_admin() and inventario_on(refrescar=True)
        if name == "compras" and not nav_com_btn.visible:
            name = "pos"  # Fase AN: sin inventario no hay pestaña Compras
        current_view["name"] = name
        registro_errores.poner_pantalla(TABS_REGISTRO.get(name, name))
        refrescar_insignia_stock()
        paint_tabs(name)
        if name != "pos":
            v = abrir_vista(name)
            content_area.controls = [tarjetas[name]]
            tickets_box.visible = False
            if name == "mesas":
                v.load_data(current_ticket_id)
            elif name != "config":
                v.load_data()
        else:
            content_area.controls = [main_col, right_col]
            tickets_box.visible = True
            carga_inicial["pendiente"] = False
            fiados_on(refrescar=True)
            sync_modo()
            refresh_grid()
            refresh_hoy()
            refresh_ui()
        if name == "config":
            page.update()  # las demas ya repintan al terminar de cargar

    async def show_view(name):
        # Salir de Configuración con cambios sin guardar pregunta antes:
        # Guardar / Descartar / Seguir editando (lo resuelve ConfigView).
        if (current_view["name"] == "config" and name != "config"
                and vistas["config"].hay_cambios_pendientes()):
            async def salir():
                await show_view(name)
            vistas["config"].confirmar_salida(salir)
            return
        if backend.is_remote and backend.sin_caja1 and name not in ("pos", "config"):
            show_message(f"{sin_caja1.SIN}: esta sección se abre cuando vuelva. Mientras tanto se puede vender en POS.")
            return
        # Clic responde al tiro: se pinta la pestaña y se cede el control
        # antes de cargar la vista (ninguna precarga el catálogo completo).
        paint_tabs(name)
        page.update()
        await asyncio.sleep(0.01)
        apply_view(name)
        if name == "productos":
            await vistas["productos"].focus_search()
        elif name == "pos":
            await focus_search()

    async def show_pos(e):
        await show_view("pos")

    async def show_productos(e):
        await show_view("productos")

    async def show_reportes(e):
        await show_view("reportes")

    async def show_config(e):
        await show_view("config")

    async def show_clientes(e):
        await show_view("clientes")

    async def show_compras(e):
        await show_view("compras")

    async def show_mesas(e):
        await show_view("mesas")

    user_lbl = ft.Text("", size=12.5, color=MUTED)
    users_btn = ft.TextButton("Usuarios", icon=ft.Icons.MANAGE_ACCOUNTS,
                              on_click=lambda e: usuarios_view.open_users_admin(page),
                              style=ft.ButtonStyle(color=PRIMARY))
    nav_pos_btn.on_click = show_pos
    nav_prod_btn.on_click = show_productos
    nav_rep_btn.on_click = show_reportes
    nav_cfg_btn.on_click = show_config
    nav_fia_btn.on_click = show_clientes
    nav_com_btn.on_click = show_compras
    nav_mes_btn.on_click = show_mesas
    lic_badge.on_click = show_config
    paint_licencia_badge()
    paint_tabs("pos")

    brand_initial = ft.Text(
        (business_name[:1] or "M").upper(), color=PRIMARY_TEXT, weight=ft.FontWeight.W_800, size=20
    )
    # 0.2.13: con logo configurado, la cabecera muestra el logo en el cuadrado
    # (sin deformar); sin logo o corrupto, la letra inicial. 0.2.23: mas
    # grande, para que el local se reconozca de un vistazo.
    brand_logo = ft.Image(
        src=f"data:image/png;base64,{_logo_b64}" if _logo_b64 else "data:image/png;base64,iVBORw0KGgo=",
        width=48, height=48, fit=ft.BoxFit.CONTAIN, visible=bool(_logo_b64),
    )
    if _logo_b64:
        brand_initial.visible = False
    brand_name = ft.Text(business_name, size=18, weight=ft.FontWeight.BOLD, color=TEXT, max_lines=1,
                         overflow=ft.TextOverflow.ELLIPSIS, tooltip=business_name)
    brand_sub = ft.Text("Punto de venta", size=11.5, color=MUTED)
    brand_user = ft.Text("", size=11.5, color=MUTED, visible=False, max_lines=1,
                         overflow=ft.TextOverflow.ELLIPSIS)  # quien atiende, en barra compacta
    brand = ft.Row(
        [
            ft.Container(
                ft.Stack([brand_initial, brand_logo], width=48, height=48),
                width=48,
                height=48,
                bgcolor=PRIMARY if not _logo_b64 else WHITE,
                border_radius=9,
                alignment=ft.Alignment.CENTER,
                clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            ),
            ft.Column(
                [brand_name, brand_sub, brand_user],
                spacing=0,
            ),
        ],
        spacing=10,
    )
    # Ayuda vive en la barra, junto a «Cambiar usuario»: mismo lugar en todas las paginas y nunca
    # encima del contenido (hasta la 0.2.9 flotaba y tapaba Cobrar en pantallas chicas).
    cambiar_btn = ft.TextButton("Cambiar usuario", icon=ft.Icons.SWITCH_ACCOUNT, on_click=change_user,
                                style=ft.ButtonStyle(color=PRIMARY))
    ayuda_btn = ft.TextButton("Ayuda", icon=ft.Icons.HELP_OUTLINE, tooltip="Ayuda · Manual",
                              on_click=lambda e: ayuda.abrir_ayuda(page, _colors()),
                              style=ft.ButtonStyle(color=PRIMARY))
    top_bar = ft.Container(
        bgcolor=WHITE,
        border=ft.Border.only(bottom=ft.BorderSide(width=1, color=BORDER)),
        padding=ft.Padding.symmetric(horizontal=16, vertical=10),
        content=ft.Row(
            [
                brand,
                ft.Container(width=24),
                nav_pos_btn,
                nav_prod_btn,
                nav_mes_btn,
                nav_com_btn,
                nav_fia_btn,
                nav_rep_btn,
                nav_cfg_btn,
                ft.Container(expand=True),
                user_lbl,
                users_btn,
                cambiar_btn,
                ayuda_btn,
                lic_badge,
                conn_badge,
            ],
            spacing=6,
        ),
    )

    paint_respaldo_externo()
    start_respaldo_externo_if_needed(respaldo_externo_listo)
    paint_version()
    start_version_if_needed(version_lista)
    ajustar_barra("inicio")
    barra["lista"] = True
    page.on_resize = ajustar_barra
    raiz = (
        ft.Column(
            [
                top_bar,
                # Arriba: en un notebook de poca altura lo de abajo queda fuera de la pantalla.
                ft.Column([resp_banner, guardado_banner, version_banner], spacing=0, tight=True),
                ft.Row(
                    [tickets_box, ft.Container(content_area, padding=16, expand=True)],
                    expand=True,
                    spacing=0,
                    vertical_alignment=ft.CrossAxisAlignment.STRETCH,
                ),
                # Al final para no mover la barra ni el area central (indices fijos).
                lic_banner,
            ],
            expand=True,
            spacing=0,
        )
    )
    if restore and restore.get("view") and restore["view"] != "pos" \
            and core_session.actual() is not None:
        # La vista restaurada (p. ej. Configuracion al cambiar el tema) se
        # aplica ANTES de pintar: nunca se ve POS entremedio.
        apply_view(restore["view"])
    if listo is None and not restore:
        page.add(raiz)
    else:
        # Sin pintar todavia: sale «Abriendo Mi POS…» y entran juntos la app y el ingreso.
        # Al reconstruir por tema tambien: reemplazo atomico, sin blanco ni POS.
        page.controls[:] = [raiz]

    # Si la Caja 1 esta apagada al abrir, la caja cliente abre igual y muestra
    # "sin conexion" (no hay modo offline: espera y deja reintentar).
    # Sin sesion no se carga nada del negocio: en caja adicional los endpoints exigen token de login
    # (QA 0.2.2) y en la Caja 1 solo atrasaria el ingreso (0.2.10). after_login carga ticket y vistas.
    _dev_inicio = core_session.es_developer()
    _sin_sesion = core_session.actual() is None
    try:
        if not _dev_inicio and not _sin_sesion:
            ensure_ticket()
    except SinConexion:
        set_offline()
    except ApiError as exc:
        if exc.status != 401:
            raise
        set_offline(str(exc))
    search_input.value = restore.get("search", "")
    if not _dev_inicio and not _sin_sesion:
        carga_inicial["pendiente"] = False
        refresh_grid()
        refresh_hoy()
        refresh_ui()
    if restore:
        last_receipt_btn.visible = bool(last_sale)
        if restore.get("view") and restore["view"] != "pos" and not _sin_sesion:
            apply_view(restore["view"])
            if restore["view"] == "config" and "config" in vistas:
                # Volver a la posicion en Configuracion donde estaba.
                pos = getattr(vistas["config"], "_scroll", 0) or 0
                if pos:
                    async def _volver_posicion(v=vistas["config"], p=pos):
                        try:
                            await v.scroll_to(offset=p, duration=0)
                        except Exception:
                            pass
                    run_task = getattr(page, "run_task", None)
                    if run_task is not None:
                        run_task(_volver_posicion)
        page.update()
    elif inicio_en_mesas() and not _sin_sesion:
        apply_view("mesas")  # Fase AK: el local abre en el salon
    # Fase W: sin sesion no se vende. La sesion sobrevive al cambio de tema.
    paint_session()
    if core_session.actual() is None:
        # Sin repintar antes: el ingreso se pinta junto con la caja, que sola se veia un instante.
        usuarios_view.require_session(page, backend, after_login)
    else:
        page.update()
    return right_col.controls[0]


if __name__ == "__main__":
    # Escritorio por defecto. "--web" abre la app en el navegador (prueba en vivo).
    if "--web" in sys.argv:
        ft.run(arranque.iniciar, view=ft.AppView.WEB_BROWSER, port=8551)
    else:
        ft.run(arranque.iniciar)
