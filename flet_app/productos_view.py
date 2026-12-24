"""Mi POS en Flet - Vista Productos (Fase 2).

Lista, busqueda, crear/editar, quitar (borrar o desactivar) y reactivar
productos, y exportacion CSV. Reutiliza core/product_service y
core/product_backup_service sin modificarlos.

Reglas:
- Flet 1.1.2: no existen page.dialog ni page.snack_bar: los dialogos van
  en page.overlay y se quitan en on_dismiss. focus() es asincrono.
- ft.UserControl NO existe en Flet 1.1.2 (AttributeError al importar):
  la vista es subclase de ft.Column y construye sus controles en __init__.
- FilePicker es un Service: al construirlo se registra solo en la pagina.
  NO va en page.overlay (ahi el cliente lo trata como control visual y
  muestra "Unknown control: FilePicker"). save_file es async y devuelve
  la ruta elegida (o None si se cancela).
- "Producto comun" es especial: se muestra pero no se puede quitar ni
  desactivar.
"""

import asyncio
import base64
import os
from datetime import datetime

import flet as ft

import base64
from core import foto_service as fotos
from core import product_service as ps
from core.db_manager import sin_tildes
from core import category_service as cs
from core import config as core_config
from core import licencia as core_licencia
from core import etiquetas_service as etq
from core import session as core_session
from core.utils_format import fmt_money as _fmt_money, parse_money
from core.venta_peso import PESO, UNIDAD, fmt_kg_input, fmt_precio, fmt_qty, parse_kilos
from flet_app import boletas as bol
from flet_app import etiquetas_impresora
from flet_app import multicaja
from flet_app.api_client import ApiError, RespuestaPerdida, SinConexion
from flet_app.backend import LocalBackend, inventario_enabled as backend_inventario_enabled
from flet_app.config_view import _ip_local, _qr_svg, INVENTARIO_PUERTO
from flet_app.envases_view import MOSTRAR_ENVASES
from flet_app.etiquetas_pdf import abrir_pdf as _abrir_pdf_etiquetas, generar_pdf_etiquetas

TEXT = "#1c2833"
PRIMARY = "#6c3483"
PRIMARY_TEXT = "#ffffff"
WHITE = "#ffffff"
MUTED = "#5d6d7e"
ERROR = "#a93226"
WARN_BG = "#fff4d6"
WARN_TEXT = "#6e4500"
SURFACE2 = "#efe3f1"
BORDER = "#e2d0e6"

COMMON_PRODUCT_NAME = "Producto común"


def _parse_money(txt):
    """'$10.500', '10.500', '10,500' -> 10500; vacio o invalido -> 0."""
    return parse_money(txt) or 0


_parse_money_or_none = parse_money  # entero del texto, o None si esta vacio o tiene letras


def is_common_product(product):
    return (product.get("name") or "").strip().lower() == COMMON_PRODUCT_NAME.lower()


# ---------- Venta por peso (Fase AE) ----------
def etiquetas_formulario(sale_mode):
    """Etiquetas de precio y stock del formulario segun como se vende el producto."""
    if sale_mode == PESO:
        return {"sale": "Precio por kilo*", "purchase": "Costo por kilo",
                "stock": "Stock (kg)", "min_stock": "Alerta de stock (kg)"}
    return {"sale": "Precio venta*", "purchase": "Precio compra",
            "stock": "Stock actual", "min_stock": "Stock mínimo"}


def valor_stock_campo(cantidad, sale_mode):
    """Texto inicial de un campo de stock: kilos sin ceros de sobra (2,5) o unidades."""
    return fmt_kg_input(cantidad) if sale_mode == PESO else str(cantidad)


def leer_stock_campo(txt, sale_mode):
    """Texto de un campo de stock -> entero guardado (gramos en peso, unidades si no).

    Por peso acepta kilos con coma o punto ('2,5' -> 2500 g); un texto invalido
    lanza ValueError. Por unidad se conserva el comportamiento de siempre:
    vacio o ilegible -> 0.
    """
    if sale_mode == PESO:
        return parse_kilos(txt) or 0
    v = _parse_money_or_none(txt)
    return 0 if v is None else v


def texto_envase(p):
    """Fase AS: 'Botella 1L × 2' o '' si el producto no lleva envase."""
    if not p.get("envase_tipo_id"):
        return ""
    cant = int(p.get("envase_cantidad") or 1)
    return f"{p.get('envase_nombre') or ''}" + (f" × {cant}" if cant != 1 else "")


def foto_img(data, width, height=None):
    """Fase AL: imagen de una foto ya leida (bytes). Solo se llama con bytes reales; si aun asi
    no se puede dibujar, queda un cuadro vacio en vez del error rojo de Flet."""
    height = width if height is None else height
    return ft.Image(src=data, width=width, height=height, fit=ft.BoxFit.COVER, border_radius=8,
                    error_content=ft.Container(width=width, height=height), gapless_playback=True)


def _state_style(bg, fg, radius=10):
    """Boton con radio 10, como en la maqueta."""
    return ft.ButtonStyle(
        shape=ft.RoundedRectangleBorder(radius=radius),
        bgcolor=bg,
        color=fg,
    )


COSTO_TAPADO = "••••"
POR_PAGINA = 50  # filas de cada página: con el catálogo real, mostrar más filas a la vez era lento


def _miles(n):
    return f"{n:,}".replace(",", ".")


class ProductosView(ft.Column):
    """Vista Productos: tabla, busqueda, crear/editar, quitar, reactivar."""

    def __init__(self, page, on_products_changed=None, backend=None):
        super().__init__(expand=True, spacing=10)
        self._page = page
        self.on_products_changed = on_products_changed
        self.backend = backend or LocalBackend()
        self.read_only = False  # Fase U: lo fija main() segun la licencia
        self._pagina = 1  # la pedida
        self._vista = (1, None)  # (página, filtros) de lo que esta en pantalla
        self._busqueda_seq = 0
        self._filas = {}  # {id: (firma, DataRow)} de la ultima carga: lo que no cambia se reutiliza

        self.search = ft.TextField(
            hint_text="Buscar por nombre o código",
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
            on_submit=lambda e: self._recargar_desde_cero(),
            on_change=self._buscar_con_espera,
            expand=True,
        )
        self.filter_category = ft.Dropdown(
            label="Categoría",
            width=160,
            options=[
                ft.DropdownOption(key="all", text="Todas"),
                ft.DropdownOption(key="", text="Sin categoría"),
            ],
            value="all",
            on_select=lambda e: self._recargar_desde_cero(),
        )
        # Switch no tiene label_style en Flet 1.1.2: la etiqueta va aparte
        # para que se lea (antes quedaba texto claro sobre fondo claro).
        # Chips grandes de categorías (departamentos), sincronizados con el selector.
        self.chips_categorias = ft.Row([], spacing=8, scroll=ft.ScrollMode.AUTO)
        self.chk_inactivos = ft.Switch(
            value=False,
            on_change=lambda e: self._recargar_desde_cero(),
        )
        self.solo_stock_bajo = False
        self.stock_bajo_text = ft.Text("", color=WARN_TEXT, size=13, weight=ft.FontWeight.W_600)
        self.btn_solo_bajos = ft.TextButton(
            "Ver solo estos", on_click=lambda e: self._toggle_solo_bajos(),
            style=ft.ButtonStyle(color=PRIMARY))
        self.stock_bajo_bar = ft.Container(
            content=ft.Row([ft.Icon(ft.Icons.WARNING_AMBER, color=WARN_TEXT, size=18),
                            self.stock_bajo_text, self.btn_solo_bajos], spacing=8, wrap=True),
            bgcolor=WARN_BG, padding=10, border_radius=10, visible=False)
        self.count_lbl = ft.Text("", color=MUTED, size=12)
        self.pagina_lbl = ft.Text("", color=TEXT, size=13.5)
        # Desactivado se tiene que notar: con un solo color se veia igual que activo.
        estilo_pagina = ft.ButtonStyle(
            shape=ft.RoundedRectangleBorder(radius=10),
            color={ft.ControlState.DISABLED: ft.Colors.with_opacity(0.45, MUTED), ft.ControlState.DEFAULT: PRIMARY},
            side={ft.ControlState.DISABLED: ft.BorderSide(1, ft.Colors.with_opacity(0.45, BORDER)),
                  ft.ControlState.DEFAULT: ft.BorderSide(1, PRIMARY)})
        self.btn_anterior = ft.OutlinedButton("Anterior", on_click=lambda e: self._ir_a(self._pagina - 1),
                                              style=estilo_pagina, height=44, disabled=True)
        self.btn_siguiente = ft.OutlinedButton("Siguiente", on_click=lambda e: self._ir_a(self._pagina + 1),
                                               style=estilo_pagina, height=44, disabled=True)
        self.empty_lbl = ft.Text(
            "No hay productos. Agrega uno con el botón de abajo.",
            color=MUTED,
            visible=False,
        )
        # 0.2.10: el ojo tapa el precio de compra a quien mira la pantalla.
        self.costo_oculto = core_config.costo_oculto()
        self.btn_ojo = ft.IconButton(icon_size=18, icon_color=MUTED, padding=4,
                                     on_click=lambda e: self._alternar_costo())
        self._pintar_ojo()
        self._columnas = [
                ft.DataColumn(ft.Text("Nombre", color=TEXT, weight=ft.FontWeight.BOLD)),
                ft.DataColumn(ft.Text("Categoría", color=TEXT, weight=ft.FontWeight.BOLD)),
                ft.DataColumn(ft.Text("Código", color=TEXT, weight=ft.FontWeight.BOLD)),
                ft.DataColumn(ft.Text("Venta", color=TEXT, weight=ft.FontWeight.BOLD)),
                ft.DataColumn(ft.Row([ft.Text("Compra", color=TEXT, weight=ft.FontWeight.BOLD),
                                      self.btn_ojo], spacing=0, tight=True)),
                ft.DataColumn(ft.Text("Stock", color=TEXT, weight=ft.FontWeight.BOLD)),
                ft.DataColumn(ft.Text("Stock mín.", color=TEXT, weight=ft.FontWeight.BOLD)),
                ft.DataColumn(ft.Text("Estado", color=TEXT, weight=ft.FontWeight.BOLD)),
                ft.DataColumn(ft.Text("Acciones", color=TEXT, weight=ft.FontWeight.BOLD)),
                ft.DataColumn(ft.Text("Foto", color=TEXT, weight=ft.FontWeight.BOLD)),
                # Fase AT: al final (como Envase) para no mover los indices de las demas.
                ft.DataColumn(ft.Text("Pack", color=TEXT, weight=ft.FontWeight.BOLD)),
        ]
        self.table = ft.DataTable(
            column_spacing=16,
            horizontal_margin=8,
            columns=list(self._columnas),
            data_row_max_height=72,  # Fase AL: cabe la miniatura de 56 px
        )
        # FilePicker es un Service: al construirlo se registra solo en la
        # pagina. NO va en page.overlay: ahi el cliente lo trata como
        # control visual y muestra "Unknown control: FilePicker".
        self.picker = ft.FilePicker()
        self.btn_add = ft.FilledButton(
            "Agregar producto",
            on_click=self._on_add,
            style=_state_style(PRIMARY, PRIMARY_TEXT),
        )
        self.btn_categories = ft.TextButton(
            "Categorías",
            on_click=self._open_categories_dialog,
            style=ft.ButtonStyle(color=PRIMARY),
        )
        self.btn_telefono = ft.TextButton(
            "Ver en el teléfono",
            on_click=self._open_telefono_dialog,
            style=ft.ButtonStyle(color=PRIMARY),
        )
        # QA 0.2.2: el QR de inventario es solo del admin en la Caja 1. En una
        # caja adicional no se genera clave ni IP locales: queda esta nota.
        self.nota_telefono = ft.Text(
            "El QR de inventario se genera en la Caja 1.",
            color=MUTED, size=12.5, visible=False,
        )
        # Fase AU: al final de la fila, para no mover los controles de antes.
        self.btn_importar = ft.TextButton(
            "Importar lista...",
            on_click=self._importar_lista,
            style=ft.ButtonStyle(color=PRIMARY),
        )
        self.nota_importar = ft.Text(
            "La importación se hace en la Caja 1.",
            color=MUTED, size=12.5, visible=False,
        )
        self.btn_etiquetas = ft.TextButton(
            "Etiquetas",
            on_click=self._open_etiquetas_dialog,
            style=ft.ButtonStyle(color=PRIMARY),
            height=48,
        )

        # Scroll horizontal (Acciones nunca queda cortada) y vertical; la
        # tabla queda arriba, no centrada con un hueco encima.
        self.zona_tabla = ft.Column(
            [ft.Row([self.table], scroll=ft.ScrollMode.AUTO)],
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        )

        self.controls = [
            ft.Row(
                [
                    self.search,
                    self.filter_category,
                    ft.FilledButton(
                        "Buscar",
                        on_click=lambda e: self._recargar_desde_cero(),
                        style=_state_style(PRIMARY, PRIMARY_TEXT),
                        height=44,
                    ),
                    ft.Row(
                        [self.chk_inactivos, ft.Text("Ver inactivos", color=TEXT, size=13.5)],
                        spacing=4,
                    ),
                ]
            ),
            self.chips_categorias,
            ft.Row(
                [
                    self.btn_add,
                    self.btn_categories,
                    self.btn_telefono,
                    ft.TextButton(
                        "Guardar lista...",
                        on_click=self._export_csv,
                        style=ft.ButtonStyle(color=PRIMARY),
                    ),
                    self.btn_importar,
                    self.nota_importar,
                    self.btn_etiquetas,
                    self.nota_telefono,
                ]
            ),
            self.stock_bajo_bar,
            self.empty_lbl,
            self.zona_tabla,
            # Fuera del scroll: siempre a la vista, debajo de la tabla.
            ft.Row([ft.Container(self.count_lbl, expand=True),
                    self.btn_anterior, self.pagina_lbl, self.btn_siguiente], spacing=8),
        ]

    async def focus_search(self):
        try:
            await self.search.focus()
        except Exception:
            pass

    # ---------- Ojo del precio de compra (0.2.10) ----------
    def _pintar_ojo(self):
        self.btn_ojo.icon = ft.Icons.VISIBILITY_OFF if self.costo_oculto else ft.Icons.VISIBILITY
        self.btn_ojo.tooltip = ("Mostrar" if self.costo_oculto else "Ocultar") + " precio de compra"

    def _alternar_costo(self):
        self.costo_oculto = not self.costo_oculto
        try:
            core_config.guardar_costo_oculto(self.costo_oculto)
        except OSError:
            pass  # sin poder recordarlo, igual vale para esta sesion
        self._pintar_ojo()
        self.load_data()

    # ---------- Solo lectura (Fase U) ----------
    def set_read_only(self, value):
        """Deshabilita crear/editar/quitar/reactivar y categorias. Ver, buscar
        y exportar siguen disponibles; el telefono, solo admin en la Caja 1."""
        self.read_only = bool(value)
        self.btn_add.disabled = self.read_only
        self.btn_categories.disabled = self.read_only
        self._sync_btn_etiquetas()
        self._sync_btn_importar()

    def _blocked(self):
        if self.read_only:
            self._show_message(core_licencia.get_aviso() or core_licencia.MENSAJE_SOLO_LECTURA)
            return True
        return False

    # ---------- Avisos y confirmaciones (page.overlay, como en main.py) ----------
    def _display_dialog(self, dlg):
        async def on_dismiss(e):
            if dlg in self._page.overlay:
                self._page.overlay.remove(dlg)
            self._page.update()

        dlg.on_dismiss = on_dismiss
        self._page.overlay.append(dlg)
        dlg.open = True
        self._page.update()

    def _close_dialog(self, dlg):
        dlg.open = False
        self._page.update()

    def _show_message(self, text):
        dlg = ft.AlertDialog(
            title=ft.Text("Mi POS", color=TEXT),
            content=ft.Text(text, color=TEXT),
            bgcolor=WHITE,
            actions=[
                ft.TextButton(
                    "Aceptar",
                    autofocus=True,
                    on_click=lambda e: self._close_dialog(dlg),
                    style=ft.ButtonStyle(color=PRIMARY),
                )
            ],
        )
        self._display_dialog(dlg)

    def _ask_confirm(self, title, text, on_yes):
        dlg = ft.AlertDialog(
            title=ft.Text(title, color=TEXT),
            content=ft.Text(text, color=TEXT),
            bgcolor=WHITE,
        )

        def yes(e):
            self._close_dialog(dlg)
            on_yes()

        dlg.actions = [
            ft.TextButton("Sí", on_click=yes, style=ft.ButtonStyle(color=ERROR)),
            ft.TextButton(
                "No",
                autofocus=True,
                on_click=lambda e: self._close_dialog(dlg),
                style=ft.ButtonStyle(color=PRIMARY),
            ),
        ]
        self._display_dialog(dlg)

    def _notify_changed(self):
        if self.on_products_changed is not None:
            self.on_products_changed()

    # ---------- Lista ----------
    def _toggle_solo_bajos(self):
        self.solo_stock_bajo = not self.solo_stock_bajo
        self._recargar_desde_cero()

    def _refresh_category_filters(self):
        self._cargar_categorias()
        self._page.update()

    def _cargar_categorias(self):
        """Selector y chips al dia, sin repintar: load_data repinta una vez al final."""
        try:
            cats = self.backend.list_categories()
        except (SinConexion, ApiError):
            return  # sin respuesta se conservan las que habia y la elegida
        opts = [
            ft.DropdownOption(key="all", text="Todas"),
            ft.DropdownOption(key="", text="Sin categoría"),
        ]
        for c in cats:
            opts.append(ft.DropdownOption(key=str(c["id"]), text=c["name"]))
        curr_val = self.filter_category.value
        self.filter_category.options = opts
        if curr_val != "all" and curr_val != "" and not any(o.key == curr_val for o in opts):
            self.filter_category.value = "all"
        self._paint_chips_categorias(cats)

    def _paint_chips_categorias(self, cats):
        def chip(nombre, key):
            elegido = self.filter_category.value == key
            def handler(e):
                self.filter_category.value = key
                self._recargar_desde_cero()
            return ft.Container(
                ft.Text(nombre, size=13.5, weight=ft.FontWeight.BOLD,
                        color=PRIMARY_TEXT if elegido else TEXT),
                bgcolor=PRIMARY if elegido else SURFACE2,
                border=ft.Border.all(1, PRIMARY if elegido else BORDER),
                border_radius=999,
                padding=ft.Padding.symmetric(horizontal=14, vertical=8),
                on_click=handler, ink=True)
        con_productos = [c for c in cats if c.get("product_count")]
        self.chips_categorias.controls = [chip("Todas", "all")] + \
            [chip(c["name"], str(c["id"])) for c in con_productos]
        self.chips_categorias.visible = bool(con_productos)

    async def _buscar_con_espera(self, e=None):
        """Debounce: buscar cuando la persona deja de escribir (250 ms)."""
        self._busqueda_seq += 1
        seq = self._busqueda_seq
        await asyncio.sleep(0.25)
        if seq == self._busqueda_seq:
            self._recargar_desde_cero()

    def _recargar_desde_cero(self):
        """La persona cambio un filtro o toco Buscar: pagina 1, desde arriba."""
        self._pagina = 1
        if self.load_data():
            self._subir_tabla()

    def _ir_a(self, pagina):
        self._pagina = max(1, pagina)
        if self.load_data():
            self._subir_tabla()

    def _subir_tabla(self):
        async def subir():
            try:
                await self.zona_tabla.scroll_to(offset=0)
            except Exception:
                pass  # la vista ya no esta en pantalla

        run_task = getattr(self._page, "run_task", None)
        if run_task is not None:
            run_task(subir)

    def load_data(self, e=None):
        """Carga la pagina pedida; las filas de la anterior se reemplazan. True si se pudo cargar.

        Si cambio algun filtro vuelve a la 1; si la pagina quedo vacia, retrocede a la ultima que existe."""
        self._sync_btn_etiquetas()
        self._cargar_categorias()
        q = (self.search.value or "").strip()
        cat_filter = self.filter_category.value
        category_id = None if cat_filter in (None, "all") else (
            "" if cat_filter == "" else int(cat_filter))
        # Fase AN: sin inventario no hay columnas de stock ni "Stock bajo"; el costo sigue.
        inventario = backend_inventario_enabled(self.backend)
        # Aviso suave de stock bajo (sin popup): resumen acotado, sin traer
        # miles de productos bajos a la UI.
        resumen = {"n": 0, "critico": False, "nombres": []}
        if inventario:
            try:
                resumen = self.backend.resumen_stock_bajo()
            except Exception:
                resumen = None
        if resumen is None:
            pass  # sin respuesta: el aviso y su filtro quedan como estaban
        elif resumen["n"]:
            nombres = ", ".join(resumen["nombres"])
            if resumen["n"] > len(resumen["nombres"]):
                nombres += f" y {resumen['n'] - len(resumen['nombres'])} más"
            plural = "producto" if resumen["n"] == 1 else "productos"
            self.stock_bajo_text.value = f"{resumen['n']} {plural} con stock bajo: {nombres}"
        else:
            self.stock_bajo_text.value = ""
            self.solo_stock_bajo = False
        if resumen is not None:
            self.stock_bajo_bar.visible = bool(resumen["n"])
        self.btn_solo_bajos.content = "Quitar filtro" if self.solo_stock_bajo else "Ver solo estos"
        self.sync_telefono(inventario)
        filtros = {"incluir_inactivos": bool(self.chk_inactivos.value), "category_id": category_id,
                   "solo_stock_bajo": bool(self.solo_stock_bajo and inventario)}
        clave = (q, *filtros.values())
        pagina_vista, clave_vista = self._vista
        if clave_vista is not None and clave != clave_vista:
            self._pagina = 1
        # Pagina acotada en SQL. Primero el total, para no pedir una pagina que ya no existe.
        try:
            total = self.backend.count_products(q, **filtros)
            paginas = max(1, -(-total // POR_PAGINA))
            pagina = min(self._pagina, paginas)
            desde = (pagina - 1) * POR_PAGINA
            prods = self.backend.list_products(q, limit=POR_PAGINA, offset=desde, **filtros)
        except (SinConexion, ApiError):
            # Lo que se ve sigue siendo esa pagina; de otro filtro no se deja nada en pantalla.
            self._pagina = pagina_vista
            self.count_lbl.value = "No se pudo cargar la lista de productos. Inténtalo de nuevo."
            self.count_lbl.color = ERROR
            self.empty_lbl.visible = False
            if clave != clave_vista:
                self.table.rows, self._filas = [], {}
                self.pagina_lbl.value = ""
                self.btn_anterior.disabled = self.btn_siguiente.disabled = True
            self._page.update()
            return False
        self._pagina, self._vista = pagina, (pagina, clave)
        sin_stock = (lambda xs: xs) if inventario else (lambda xs: xs[:5] + xs[7:])
        # Fase AS: columna Envase solo con envases visibles y (tipos activos o
        # algun producto con uno). Escondidos, una asignacion vieja no la hace
        # reaparecer (QA 0.2.2: el `or` quedaba fuera del MOSTRAR_ENVASES).
        con_envase = MOSTRAR_ENVASES and (bool(self.backend.listar_envase_tipos(solo_activos=True))
                                          or any(p.get("envase_tipo_id") for p in prods))
        self.table.columns = sin_stock(list(self._columnas)) + (
            [ft.DataColumn(ft.Text("Envase", color=TEXT, weight=ft.FontWeight.BOLD))] if con_envase else [])
        rows, filas = [], {}
        for p in prods:
            pid = p["id"]
            # Lo que no cambio reutiliza sus controles. Packs y fotos no: su celda
            # depende de los componentes o del archivo, no solo del producto.
            firma = None if p.get("es_pack") or p.get("foto") else (
                tuple(p.items()), inventario, con_envase, self.read_only, self.costo_oculto)
            previa = self._filas.get(pid)
            if firma is not None and previa is not None and previa[0] == firma:
                filas[pid] = previa
                rows.append(previa[1])
                continue
            stock = int(p["stock"] or 0)
            min_stock = int(p["min_stock"] or 0)
            lleva = p.get("lleva_inventario", True)
            low = (inventario and lleva and p["is_active"] and min_stock > 0 and stock <= min_stock
                   and not p.get("es_pack") and not is_common_product(p))  # Fase AT: sin stock propio
            estado = ("Inactivo" if not p["is_active"]
                      else "Activo · Agotado" if low and stock <= 0
                      else "Activo · Stock bajo" if low else "Activo")
            modo = p.get("sale_mode") or UNIDAD
            stock_text = ft.Text(
                fmt_qty(stock, modo) if lleva else "—",
                color=ERROR if low else TEXT,
                weight=ft.FontWeight.BOLD if low else None,
            )
            acciones = [
                ft.TextButton(
                    "Editar",
                    on_click=self._make_edit_handler(pid),
                    disabled=self.read_only,
                    style=ft.ButtonStyle(color=PRIMARY),
                )
            ]
            if p["is_active"]:
                acciones.append(
                    ft.TextButton(
                        "Quitar",
                        tooltip="Producto especial, no se puede quitar"
                        if is_common_product(p)
                        else None,
                        disabled=is_common_product(p) or self.read_only,
                        on_click=lambda e, pid=pid, name=p["name"]: self._confirm_delete(pid, name),
                        style=ft.ButtonStyle(color=ERROR),
                    )
                )
            else:
                acciones.append(
                    ft.TextButton(
                        "Reactivar",
                        disabled=self.read_only,
                        on_click=lambda e, pid=pid, name=p["name"]: self._confirm_reactivar(pid, name),
                        style=ft.ButtonStyle(color=PRIMARY),
                    )
                )
            rows.append(
                ft.DataRow(
                    cells=sin_stock([
                        ft.DataCell(ft.Text(p["name"], color=TEXT)),
                        ft.DataCell(ft.Text(p.get("category_name") or "Sin categoría", color=TEXT)),
                        ft.DataCell(ft.Text(p["barcode"] or "", color=TEXT)),
                        ft.DataCell(ft.Text(fmt_precio(p["sale_price"], modo), color=TEXT)),
                        ft.DataCell(ft.Text(COSTO_TAPADO if self.costo_oculto
                                            else fmt_precio(p["purchase_price"], modo), color=TEXT)),
                        ft.DataCell(stock_text),
                        ft.DataCell(ft.Text(fmt_qty(min_stock, modo) if lleva else "—", color=TEXT)),
                        ft.DataCell(ft.Text(estado, color=ERROR if low else TEXT)),
                        ft.DataCell(ft.Row(acciones, spacing=0)),
                        ft.DataCell(self._celda_foto(p)),
                        ft.DataCell(self._celda_pack(p)),
                    ]) + ([ft.DataCell(ft.Text(texto_envase(p), color=TEXT))] if con_envase else [])
                )
            )
            if firma is not None:
                filas[pid] = (firma, rows[-1])
        self._filas = filas
        self.table.rows = rows
        rango = f"{_miles(desde + 1)}–{_miles(desde + len(prods))}" if prods else "0"
        self.count_lbl.value = f"Mostrando {rango} de {_miles(total)} producto{'' if total == 1 else 's'}"
        self.count_lbl.color = MUTED
        self.pagina_lbl.value = f"Página {pagina} de {paginas}"
        self.btn_anterior.disabled = pagina == 1
        self.btn_siguiente.disabled = pagina == paginas
        self.empty_lbl.visible = not prods
        self._page.update()
        return True

    def sync_telefono(self, inventario=None):
        """QR de inventario: solo admin en la Caja 1 (QA 0.2.2 punto 11).

        Cajero: ni boton ni nota. Admin en caja adicional: nota de que se
        genera en la Caja 1, sin clave ni IP de esta maquina.
        """
        if inventario is None:
            inventario = backend_inventario_enabled(self.backend)
        admin = core_session.es_admin()
        remoto = bool(getattr(self.backend, "is_remote", False))
        self.btn_telefono.visible = bool(inventario and admin and not remoto)
        self.nota_telefono.visible = bool(inventario and admin and remoto)
        self._sync_btn_importar()

    # ---------- Crear / editar ----------
    # Flet solo hace await de un handler si el handler mismo es async def.
    # Un lambda que llama a una funcion async solo crea la corrutina y la
    # descarta ("coroutine ... was never awaited"): por eso los botones
    # que abren el dialogo usan estos handlers async.
    async def _on_add(self, e=None):
        await self._open_dialog()

    async def open_new_with_barcode(self, barcode):
        """Desde el POS (código desconocido): formulario nuevo con el código ya cargado."""
        await self._open_dialog(barcode=barcode)

    def _make_edit_handler(self, product_id):
        async def handler(e=None):
            await self._open_dialog(product_id)

        return handler

    async def _open_dialog(self, product_id=None, barcode=None):
        if self._blocked():
            return
        is_edit = product_id is not None
        data = None
        if is_edit:
            data = ps.get_product(product_id)
            if data is None:
                self._show_message("No se pudo cargar el producto.")
                return

        def field(label, value="", keyboard_number=False):
            return ft.TextField(
                label=label,
                value=value,
                color=TEXT,
                label_style=ft.TextStyle(color=MUTED),
                bgcolor=WHITE,
                keyboard_type=ft.KeyboardType.NUMBER if keyboard_number else ft.KeyboardType.TEXT,
            )

        modo_inicial = (data.get("sale_mode") or UNIDAD) if data else UNIDAD
        labels = etiquetas_formulario(modo_inicial)
        in_name = field("Nombre*", data.get("name", "") if data else "")
        # Fase AE: como se vende. Cambia el significado de precios y stock, por
        # eso va antes de ellos; el texto escrito se lee en la unidad elegida.
        in_mode = ft.RadioGroup(
            value=modo_inicial,
            content=ft.Row(
                [
                    ft.Text("Se vende:", color=TEXT),
                    ft.Radio(value=UNIDAD, label="por unidad", label_style=ft.TextStyle(color=TEXT)),
                    ft.Radio(value=PESO, label="por peso", label_style=ft.TextStyle(color=TEXT)),
                ],
                spacing=4,
            ),
        )
        in_sale = field(
            labels["sale"],
            _fmt_money(data.get("sale_price")) if data else "",
            keyboard_number=True,
        )
        in_purchase = field(
            labels["purchase"],
            _fmt_money(data.get("purchase_price")) if data else "",
            keyboard_number=True,
        )
        if is_edit and self.costo_oculto:  # tapado tambien en la ficha, con su propio ojo
            in_purchase.password = in_purchase.can_reveal_password = True
        in_barcode = field("Código de barras", (data.get("barcode") or "") if data else (barcode or ""))
        in_stock = field(
            labels["stock"],
            valor_stock_campo(data.get("stock", 0), modo_inicial) if data else "",
            keyboard_number=True,
        )
        in_min_stock = field(
            labels["min_stock"],
            valor_stock_campo(data.get("min_stock", 0), modo_inicial) if data else "",
            keyboard_number=True,
        )
        # Fase AN: sin inventario no se muestran (el servicio ignora lo que llegue y deja lo guardado).
        in_stock.visible = in_min_stock.visible = core_config.inventario_enabled()

        # Fase AS: envase retornable. Solo por unidad, solo si hay tipos activos y nunca en el
        # producto comun. Por defecto 1 envase por unidad.
        tipos_envase = self.backend.listar_envase_tipos(solo_activos=True)
        envase_tipo_actual = (data or {}).get("envase_tipo_id")
        if envase_tipo_actual and not any(t["id"] == envase_tipo_actual for t in tipos_envase):
            tipos_envase = tipos_envase + [self.backend.get_envase_tipo(envase_tipo_actual)]  # tipo inactivo ya asignado
        in_envase = ft.Dropdown(
            label="Envase retornable", width=240, color=TEXT, bgcolor=WHITE,
            label_style=ft.TextStyle(color=MUTED), value=str(envase_tipo_actual or ""),
            options=[ft.DropdownOption(key="", text="Sin envase")]
            + [ft.DropdownOption(key=str(t["id"]), text=f'{t["nombre"]} ({_fmt_money(t["deposito"])})')
               for t in tipos_envase],
        )
        in_envase_cant = field("Envases por unidad", str((data or {}).get("envase_cantidad") or 1),
                               keyboard_number=True)
        envase_box = ft.Row([in_envase, in_envase_cant], spacing=10)

        def sync_envase(e=None):
            envase_box.visible = MOSTRAR_ENVASES and (bool(tipos_envase) and in_mode.value == UNIDAD
                                  and not (data and is_common_product(data)))
            in_envase_cant.visible = bool(in_envase.value)

        in_envase.on_select = lambda e: (sync_envase(), self._page.update())

        def on_mode_change(e=None):
            lab = etiquetas_formulario(in_mode.value)
            in_sale.label, in_purchase.label = lab["sale"], lab["purchase"]
            in_stock.label, in_min_stock.label = lab["stock"], lab["min_stock"]
            sync_envase()
            self._page.update()

        in_mode.on_change = on_mode_change
        sync_envase()
        
        cats = cs.list_categories()
        cat_options = [ft.DropdownOption(key="", text="Sin categoría")]
        for c in cats:
            cat_options.append(ft.DropdownOption(key=str(c["id"]), text=c["name"]))
        
        default_cat = str(data.get("category_id") or "") if data else ""
        in_category = ft.Dropdown(
            label="Categoría",
            options=cat_options,
            value=default_cat,
            color=TEXT,
            bgcolor=WHITE,
            expand=True,
        )

        async def _on_new_category(e=None):
            in_cat_name = ft.TextField(label="Nombre de categoría", color=TEXT, bgcolor=WHITE)
            err_cat = ft.Text("", color=ERROR)
            dlg_cat = ft.AlertDialog(
                title=ft.Text("Nueva categoría", color=TEXT),
                content=ft.Column([in_cat_name, err_cat], tight=True, width=300),
                bgcolor=WHITE,
            )
            def save_cat(ev):
                cname = (in_cat_name.value or "").strip()
                try:
                    new_id = cs.create_category(cname)
                except (ValueError, core_licencia.SoloLecturaError) as exc:
                    err_cat.value = str(exc)
                    self._page.update()
                    return
                self._close_dialog(dlg_cat)
                updated_cats = cs.list_categories()
                new_opts = [ft.DropdownOption(key="", text="Sin categoría")]
                for c in updated_cats:
                    new_opts.append(ft.DropdownOption(key=str(c["id"]), text=c["name"]))
                in_category.options = new_opts
                in_category.value = str(new_id)
                self._refresh_category_filters()
                self._page.update()

            dlg_cat.actions = [
                ft.FilledButton("Guardar", on_click=save_cat, style=_state_style(PRIMARY, PRIMARY_TEXT)),
                ft.TextButton("Cancelar", on_click=lambda ev: self._close_dialog(dlg_cat), style=ft.ButtonStyle(color=PRIMARY)),
            ]
            self._display_dialog(dlg_cat)

        btn_new_cat = ft.TextButton("Nueva", on_click=_on_new_category, style=ft.ButtonStyle(color=PRIMARY))
        
        error_lbl = ft.Text("", color=ERROR)

        # Fase AT: el pack se marca aca y sus componentes se editan en la lista de abajo
        # (al final del dialogo para no mover los indices de los campos anteriores).
        es_comun = bool(data and is_common_product(data))
        # Inventario por producto: encendido por defecto; apagado esconde
        # stock/mínimo y el producto no descuenta ni avisa stock bajo.
        in_lleva = ft.Switch(
            value=bool((data or {}).get("lleva_inventario", True)),
            disabled=es_comun)
        lleva_box = ft.Row(
            [in_lleva, ft.Text("Llevar inventario", color=TEXT, size=13.5)],
            spacing=4, visible=core_config.inventario_enabled() and not es_comun)
        in_pack = ft.Switch(value=bool((data or {}).get("es_pack")), disabled=es_comun)
        pack_box = ft.Row([in_pack, ft.Text("Es pack (se arma con otros productos)", color=TEXT, size=13.5)],
                          spacing=4, visible=not es_comun)

        pack_component_rows = []  # [(dropdown, qty_field, fila)]
        pack_editor_box = ft.Column(tight=True, width=360, spacing=6)
        pack_add_btn = ft.TextButton("Agregar componente", icon=ft.Icons.ADD, height=48,
                                     style=ft.ButtonStyle(color=PRIMARY), visible=False)
        pack_err = ft.Text("", color=ERROR)

        def armar_fila(comp_id=None, qty=1, nombre=""):
            """Busca en todo el catalogo y ofrece pocos resultados; lo elegido siempre queda en la lista."""
            in_comp = ft.Dropdown(label="Producto", value=str(comp_id) if comp_id else "",
                                  width=240, color=TEXT, bgcolor=WHITE,
                                  label_style=ft.TextStyle(color=MUTED))
            in_buscar = ft.TextField(label="Buscar por nombre o código", width=340, color=TEXT, bgcolor=WHITE,
                                     prefix_icon=ft.Icons.SEARCH, label_style=ft.TextStyle(color=MUTED))
            pista = ft.Text("", size=12, color=MUTED)
            nombres = {str(comp_id): nombre} if comp_id else {}

            def buscar(e=None):
                hallados, total = ps.buscar_componentes(in_buscar.value, product_id if is_edit else None)
                nombres.update((str(p["id"]), p["name"]) for p in hallados)
                claves = [str(p["id"]) for p in hallados]
                if in_comp.value and in_comp.value not in claves:
                    claves.insert(0, in_comp.value)
                in_comp.options = [ft.DropdownOption(key="", text="Seleccionar producto")] + [
                    ft.DropdownOption(key=k, text=nombres[k]) for k in claves]
                if not hallados:
                    pista.value = "Ningún producto calza con esa búsqueda."
                elif total > len(hallados):
                    pista.value = f"Se muestran {len(hallados)} de {total}: escribe más para acotar."
                else:
                    pista.value = f"{total} resultado{'' if total == 1 else 's'}."
                self._page.update()
                return hallados

            def elegir_unico(e=None):
                hallados = buscar()
                if len(hallados) == 1:  # Enter o la pistola lectora con un solo resultado
                    in_comp.value = str(hallados[0]["id"])
                    self._page.update()

            in_buscar.on_change = buscar
            in_buscar.on_submit = elegir_unico
            buscar()
            in_qty = ft.TextField(label="Unidades o gramos", value=str(qty), width=100,
                                  keyboard_type=ft.KeyboardType.NUMBER,
                                  color=TEXT, bgcolor=WHITE, label_style=ft.TextStyle(color=MUTED))
            btn_quitar = ft.IconButton(ft.Icons.DELETE, icon_color=ERROR, tooltip="Quitar componente",
                                       width=48, height=48)

            def quitar(e=None):
                pack_editor_box.controls.remove(fila)
                pack_component_rows.remove((in_comp, in_qty, fila))
                pack_err.value = ""
                self._page.update()

            btn_quitar.on_click = quitar
            fila = ft.Column([in_buscar,
                              ft.Row([in_comp, in_qty, btn_quitar], alignment=ft.MainAxisAlignment.START,
                                     vertical_alignment=ft.CrossAxisAlignment.CENTER),
                              pista], tight=True, spacing=12)
            pack_component_rows.append((in_comp, in_qty, fila))
            return fila

        def agregar_componente(e=None):
            pack_editor_box.controls.append(armar_fila())
            pack_err.value = ""
            self._page.update()

        pack_add_btn.on_click = agregar_componente

        def sync_pack(e=None):
            # Fase AT: el pack no tiene stock propio; el stock viene de sus componentes.
            en_stock = (core_config.inventario_enabled() and not in_pack.value
                        and in_lleva.value)
            in_stock.visible = in_min_stock.visible = en_stock
            lleva_box.visible = (core_config.inventario_enabled()
                                 and not es_comun and not in_pack.value)
            es_pack_val = bool(in_pack.value)
            pack_editor_box.visible = es_pack_val and not es_comun
            pack_add_btn.visible = es_pack_val and not es_comun
            if es_pack_val and not es_comun and is_edit and not pack_component_rows:
                for c in self.backend.get_receta_pack(product_id):
                    pack_editor_box.controls.append(armar_fila(c["componente_id"], c["qty"], c["nombre"]))
            self._page.update()

        in_pack.on_change = sync_pack
        in_lleva.on_change = sync_pack
        sync_pack()

        dlg = ft.AlertDialog(
            title=ft.Text(
                "Editar producto" if is_edit else "Nuevo producto", color=TEXT
            ),
            content=ft.Column(
                [in_name, in_mode, in_sale, in_purchase, in_barcode, in_stock, in_min_stock,
                 ft.Row([in_category, btn_new_cat], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                 error_lbl, envase_box,
                 lleva_box, pack_box, pack_add_btn, pack_editor_box, pack_err],
                tight=True,
                width=380,
                scroll=ft.ScrollMode.AUTO,
            ),
            bgcolor=WHITE,
        )

        def save(e):
            name = (in_name.value or "").strip()
            if not name:
                error_lbl.value = "El nombre es obligatorio."
                self._page.update()
                return
            sale = _parse_money_or_none(in_sale.value)
            if sale is None:
                error_lbl.value = "El precio de venta es obligatorio (solo números, $ y puntos)."
                self._page.update()
                return
            purchase = _parse_money_or_none(in_purchase.value)
            if purchase is None:
                purchase = 0
            sale_mode = in_mode.value or UNIDAD
            # Fase AE: por peso el stock se escribe en kilos y se guarda en gramos enteros.
            try:
                stock = leer_stock_campo(in_stock.value, sale_mode)
                min_stock = leer_stock_campo(in_min_stock.value, sale_mode)
            except ValueError as exc:
                error_lbl.value = f"Stock: {exc}"
                self._page.update()
                return
            barcode = (in_barcode.value or "").strip() or None
            
            cat_val = in_category.value
            category_id = int(cat_val) if cat_val else None

            # Fase AS: envase solo por unidad; en peso o sin tipo elegido se quita.
            envase_tipo = int(in_envase.value) if (in_envase.value and sale_mode == UNIDAD) else None
            try:
                envase_cant = int((in_envase_cant.value or "1").strip() or 1) if envase_tipo else 1
            except ValueError:
                error_lbl.value = "Los envases por unidad deben ser un número entero mayor que 0."
                self._page.update()
                return
            # Fase AT: la receta se valida antes de guardar nada (el core vuelve a validar).
            es_pack_val = bool(in_pack.value) and not es_comun
            componentes = []
            if es_pack_val:
                for in_comp, in_qty, _f in pack_component_rows:
                    if not in_comp.value:
                        continue
                    try:
                        qty = int((in_qty.value or "").strip())
                    except ValueError:
                        qty = 0
                    if qty < 1:
                        pack_err.value = "Cada componente necesita una cantidad entera mayor que 0."
                        self._page.update()
                        return
                    componentes.append({"componente_id": int(in_comp.value), "qty": qty})
                if not componentes:
                    pack_err.value = "Agrega al menos un componente al pack."
                    self._page.update()
                    return
                # Receta completa validada ANTES de crear/guardar el producto:
                # un componente repetido no deja un pack creado sin receta.
                try:
                    componentes = ps.validar_receta_pack(
                        componentes, pack_id=product_id if is_edit else None)
                except ValueError as exc:
                    pack_err.value = str(exc)
                    self._page.update()
                    return
            try:
                if is_edit:
                    ps.update_product(
                        product_id,
                        name=name,
                        sale_price=sale,
                        purchase_price=purchase,
                        barcode=barcode,
                        stock=stock,
                        min_stock=min_stock,
                        category_id=category_id,
                        sale_mode=sale_mode,
                        lleva_inventario=bool(in_lleva.value),
                    )
                    if MOSTRAR_ENVASES:  # escondidos: la asignacion vieja queda guardada, no se toca
                        self.backend.asignar_envase_a_producto(product_id, envase_tipo, envase_cant)
                else:
                    pid = ps.create_product(
                        name,
                        sale,
                        purchase_price=purchase,
                        barcode=barcode,
                        stock=stock,
                        min_stock=min_stock,
                        category_id=category_id,
                        sale_mode=sale_mode,
                        lleva_inventario=bool(in_lleva.value),
                    )
                    if envase_tipo and MOSTRAR_ENVASES:
                        self.backend.asignar_envase_a_producto(pid, envase_tipo, envase_cant)
                pack_pid = product_id if is_edit else pid
                if es_pack_val:
                    self.backend.marcar_pack(pack_pid, True)
                    self.backend.set_receta_pack(pack_pid, componentes)
                elif data and data.get("es_pack"):
                    self.backend.marcar_pack(pack_pid, False)  # tambien borra la receta
            except (ValueError, core_licencia.SoloLecturaError, SinConexion, ApiError) as exc:
                error_lbl.value = str(exc)
                self._page.update()
                return
            self._close_dialog(dlg)
            self.load_data()
            self._notify_changed()
            self._show_message(
                "Producto actualizado." if is_edit else "Producto creado."
            )

        dlg.actions = [
            ft.FilledButton(
                "Guardar", on_click=save, style=_state_style(PRIMARY, PRIMARY_TEXT)
            ),
            ft.TextButton(
                "Cancelar",
                on_click=lambda e: self._close_dialog(dlg),
                style=ft.ButtonStyle(color=PRIMARY),
            ),
        ]
        self._display_dialog(dlg)
        try:
            await in_name.focus()
        except Exception:
            pass

    # ---------- Quitar / desactivar / reactivar ----------
    # Son sincronas a proposito (no esperan nada): se llaman desde lambdas
    # de botones y desde do_delete, y asi siempre se ejecutan.
    def _confirm_delete(self, product_id, name):
        if self._blocked():
            return
        if name.strip().lower() == COMMON_PRODUCT_NAME.lower():
            self._show_message(
                "Producto común es un producto especial y no se puede quitar."
            )
            return

        def do_delete():
            try:
                ps.delete_product(product_id)
            except core_licencia.SoloLecturaError as exc:
                self._show_message(exc.mensaje)
                return
            except ValueError as exc:
                self._offer_deactivate(product_id, str(exc))
                return
            self.load_data()
            self._notify_changed()
            self._show_message("Producto eliminado.")

        self._ask_confirm("Quitar producto", f'¿Quitar "{name}"?', do_delete)

    def _offer_deactivate(self, product_id, reason):
        dlg = ft.AlertDialog(
            title=ft.Text("Quitar producto", color=TEXT),
            content=ft.Text(
                f"{reason}\n\n¿Deseas desactivarlo? Ya no aparecerá en las ventas, "
                "pero se podrá reactivar después.",
                color=TEXT,
            ),
            bgcolor=WHITE,
        )

        def do_deactivate(e):
            try:
                ps.desactivar_producto(product_id)
            except (ValueError, core_licencia.SoloLecturaError) as exc:
                self._close_dialog(dlg)
                self._show_message(str(exc))
                return
            self._close_dialog(dlg)
            self.load_data()
            self._notify_changed()
            self._show_message("Producto desactivado.")

        dlg.actions = [
            ft.TextButton("Sí, desactivar", on_click=do_deactivate, style=ft.ButtonStyle(color=ERROR)),
            ft.TextButton(
                "No",
                autofocus=True,
                on_click=lambda e: self._close_dialog(dlg),
                style=ft.ButtonStyle(color=PRIMARY),
            ),
        ]
        self._display_dialog(dlg)

    def _confirm_reactivar(self, product_id, name):
        if self._blocked():
            return

        def do_reactivate():
            try:
                ps.reactivar_producto(product_id)
            except core_licencia.SoloLecturaError as exc:
                self._show_message(exc.mensaje)
                return
            self.load_data()
            self._notify_changed()
            self._show_message("Producto reactivado.")

        self._ask_confirm(
            "Reactivar producto", f'¿Reactivar "{name}"?', do_reactivate
        )

    # ---------- Pack (Fase AT) ----------
    def _celda_pack(self, p):
        """Etiqueta "Pack" y su disponibilidad (cuantos se pueden armar con el stock de hoy)."""
        if not p.get("es_pack"):
            return ft.Text("")
        try:
            disp = self.backend.disponibilidad_pack(p["id"])["disponibilidad"]
            receta = self.backend.get_receta_pack(p["id"])
        except (SinConexion, ApiError, ValueError):
            return ft.Text("Pack", color=TEXT, weight=ft.FontWeight.BOLD)
        # La receta se ve aqui en solo lectura (el cajero no abre el editor).
        detalle = ", ".join(f'{c["nombre"]} × {fmt_qty(c["qty"], c["sale_mode"])}' for c in receta) or "Sin componentes"
        return ft.Column([
            ft.Text("Pack", color=TEXT, weight=ft.FontWeight.BOLD, size=12.5),
            ft.Text(detalle, color=MUTED, size=11.5),
            ft.Text(f"Alcanza para {disp}", color=ERROR if disp == 0 else MUTED, size=11.5),
        ], spacing=0, tight=True)

    # ---------- Foto (Fase AL) ----------
    def _celda_foto(self, p):
        """Miniatura de la foto (tocar = cambiarla), o "Agregar foto" para el admin."""
        data = self.backend.foto(p.get("foto"))
        puede = not self.read_only and not is_common_product(p)

        async def abrir(e=None):
            await self.open_foto_dialog(p, self.backend)

        if data is not None:
            return ft.Container(
                foto_img(data, 56), width=56, height=56, border_radius=8,
                on_click=abrir if puede else None, tooltip="Cambiar foto" if puede else None,
            )
        if not puede:
            return ft.Text("")
        return ft.TextButton("Agregar foto", on_click=abrir, height=48, style=ft.ButtonStyle(color=PRIMARY))

    async def open_foto_dialog(self, product, backend):
        """Elegir, cambiar o quitar la foto de un producto. Va por `backend`: en una caja cliente
        la foto se sube a la Caja 1, que la valida y la guarda."""
        if self._blocked():
            return
        pid, name = product["id"], product["name"]
        actual = {"foto": product.get("foto")}
        preview = ft.Container(width=240, height=240, border_radius=12, bgcolor=SURFACE2,
                               alignment=ft.Alignment.CENTER)
        error_lbl = ft.Text("", color=ERROR)
        btn_quitar = ft.TextButton("Quitar foto", height=48, style=ft.ButtonStyle(color=ERROR))

        def pintar():
            data = backend.foto(actual["foto"]) if actual["foto"] else None
            preview.content = foto_img(data, 240) if data is not None else ft.Text("Sin foto", color=MUTED)
            btn_quitar.visible = bool(actual["foto"])

        def listo():
            pintar()
            self._page.update()
            if not backend.is_remote:  # en una caja cliente esta vista no se usa
                self.load_data()
            self._notify_changed()

        async def elegir(e=None):
            try:
                files = await self.picker.pick_files(
                    dialog_title="Elegir foto", file_type=ft.FilePickerFileType.CUSTOM,
                    allowed_extensions=["jpg", "jpeg", "png", "webp"],
                )
            except Exception as exc:
                error_lbl.value = f"No se pudo abrir el diálogo: {exc}"
                self._page.update()
                return
            if not files:
                return
            try:
                with open(files[0].path, "rb") as f:
                    data = f.read(fotos.MAX_BYTES + 1)
                actual["foto"] = backend.set_foto(pid, data)
            except (OSError, TypeError):
                error_lbl.value = "No se pudo leer el archivo elegido."
            except (ValueError, core_licencia.SoloLecturaError, SinConexion, ApiError) as exc:
                error_lbl.value = str(exc)
            else:
                error_lbl.value = ""
            listo()

        def quitar(e=None):
            try:
                backend.quitar_foto(pid)
            except (ValueError, core_licencia.SoloLecturaError, SinConexion, ApiError) as exc:
                error_lbl.value = str(exc)
                self._page.update()
                return
            actual["foto"] = None
            error_lbl.value = ""
            listo()

        btn_quitar.on_click = quitar
        pintar()
        dlg = ft.AlertDialog(
            title=ft.Text(f"Foto de {name}", color=TEXT),
            content=ft.Column(
                [preview, ft.Text("JPG, PNG o WebP. Se achica sola a 800 px.", color=MUTED, size=12), error_lbl],
                tight=True, width=260,
            ),
            bgcolor=WHITE,
        )
        dlg.actions = [
            ft.FilledButton("Elegir foto...", on_click=elegir, height=48, style=_state_style(PRIMARY, PRIMARY_TEXT)),
            btn_quitar,
            ft.TextButton("Cerrar", height=48, on_click=lambda e: self._close_dialog(dlg),
                          style=ft.ButtonStyle(color=PRIMARY)),
        ]
        self._display_dialog(dlg)

    # ---------- Etiquetas (Fase AU) ----------
    def _sync_btn_etiquetas(self):
        """Solo admin genera etiquetas. En solo lectura sí se puede generar
        (lo bloqueado es asignar códigos), así que read_only no lo apaga."""
        self.btn_etiquetas.disabled = not core_session.es_admin()

    def _open_etiquetas_dialog(self, e=None):
        if not core_session.es_admin():
            self._show_message("Solo un administrador puede generar etiquetas.")
            return
        try:
            productos = [p for p in self.backend.list_products("")
                          if not is_common_product(p)]
        except (ApiError, SinConexion) as exc:
            self._show_message(str(exc))
            return
        categorias = {}
        for p in productos:
            if p.get("category_id") is not None:
                categorias[str(p["category_id"])] = p.get("category_name") or "Categoría"
        elegidos = {}  # id -> copias (texto del campo, se valida al generar)

        in_buscar = ft.TextField(label="Buscar", color=TEXT, bgcolor=WHITE, height=48,
                                 label_style=ft.TextStyle(color=MUTED), expand=True)
        in_categoria = ft.Dropdown(
            label="Categoría", width=180, height=48, color=TEXT, bgcolor=WHITE,
            label_style=ft.TextStyle(color=MUTED), value="all",
            options=[ft.DropdownOption(key="all", text="Todas"),
                     ft.DropdownOption(key="", text="Sin categoría")]
            + [ft.DropdownOption(key=k, text=v) for k, v in sorted(categorias.items(), key=lambda kv: kv[1])],
        )
        in_plantilla = ft.Dropdown(
            label="Plantilla", width=280, height=48, color=TEXT, bgcolor=WHITE,
            label_style=ft.TextStyle(color=MUTED),
            value=core_config.plantilla_etiquetas(),
            options=[ft.DropdownOption(key=k, text=v["nombre"])
                     for k, v in etq.PLANTILLAS.items()],
        )
        # 0.2.10: directo a la impresora de etiquetas; sin impresoras instaladas queda solo el PDF.
        impresoras = bol.list_windows_printers()
        guardada = core_config.load_config().get("etiquetas_impresora")
        in_impresora = ft.Dropdown(
            label="Impresora de etiquetas", width=280, height=48, color=TEXT, bgcolor=WHITE,
            label_style=ft.TextStyle(color=MUTED), visible=bool(impresoras),
            value=guardada if guardada in impresoras else None,
            options=[ft.DropdownOption(key=n, text=n) for n in impresoras],
        )
        contador = ft.Text("", color=TEXT)
        aviso = ft.Text("", color=WARN_TEXT)
        in_asignar = ft.Switch(value=False, disabled=self.read_only)
        error_lbl = ft.Text("", color=ERROR)
        lista = ft.Column(tight=True, spacing=2, scroll=ft.ScrollMode.AUTO,
                          height=190 if impresoras else 300)

        def visibles():
            q = (in_buscar.value or "").strip().lower()
            q_nombre = sin_tildes(q)
            cat = in_categoria.value
            out = []
            for p in productos:
                if q and q_nombre not in sin_tildes(p["name"]) and q not in (p.get("barcode") or "").lower():
                    continue
                if cat == "" and p.get("category_id") is not None:
                    continue
                if cat not in (None, "all", "") and str(p.get("category_id")) != cat:
                    continue
                out.append(p)
            return out

        def refrescar_resumen():
            total = 0
            for copias in elegidos.values():
                try:
                    total += int(str(copias).strip())
                except ValueError:
                    pass
            contador.value = f"{len(elegidos)} producto(s) elegido(s) · {total} etiqueta(s) en total."
            sin_codigo = [p for p in productos
                          if p["id"] in elegidos and not (p.get("barcode") or "").strip()]
            aviso.value = (f"{len(sin_codigo)} producto(s) elegido(s) sin código de barras: "
                           "su etiqueta saldrá solo con nombre y precio."
                           if sin_codigo else "")
            self._page.update()

        def pintar():
            filas = []
            for p in visibles()[:100]:  # tanda acotada: buscar para acotar
                pid = p["id"]
                chk = ft.Checkbox(value=pid in elegidos, height=48)
                in_copias = ft.TextField(
                    label="Copias", value=str(elegidos.get(pid, 1)), width=90, height=48,
                    keyboard_type=ft.KeyboardType.NUMBER, color=TEXT, bgcolor=WHITE,
                    label_style=ft.TextStyle(color=MUTED), disabled=pid not in elegidos,
                )

                def al_marcar(ev, pid=pid, chk=chk, in_copias=in_copias):
                    if chk.value:
                        elegidos[pid] = in_copias.value
                    else:
                        elegidos.pop(pid, None)
                    in_copias.disabled = pid not in elegidos
                    refrescar_resumen()

                def al_copias(ev, pid=pid, in_copias=in_copias):
                    if pid in elegidos:
                        elegidos[pid] = in_copias.value
                    refrescar_resumen()

                chk.on_change = al_marcar
                in_copias.on_change = al_copias
                precio = fmt_precio(p["sale_price"], p.get("sale_mode") or UNIDAD)
                filas.append(ft.Row(
                    [chk,
                     ft.Text(f"{p['name']} · {precio}" + ("" if (p.get("barcode") or "").strip()
                                                          else " · sin código"),
                             color=TEXT, expand=True),
                     in_copias],
                    spacing=6,
                ))
            lista.controls = filas or [ft.Text("No hay productos para etiquetar.", color=MUTED)]
            refrescar_resumen()

        in_buscar.on_change = lambda ev: pintar()
        in_categoria.on_select = lambda ev: pintar()

        def marcar_todos(ev=None):
            for p in visibles():
                elegidos.setdefault(p["id"], "1")
            pintar()

        def desmarcar_todos(ev=None):
            for p in visibles():
                elegidos.pop(p["id"], None)
            pintar()

        dlg = ft.AlertDialog(
            title=ft.Text("Etiquetas de precio", color=TEXT),
            content=ft.Column(
                [
                    ft.Row([in_buscar, in_categoria], spacing=10),
                    ft.Row([in_plantilla,
                            ft.TextButton("Marcar todos", on_click=marcar_todos, height=48,
                                          style=ft.ButtonStyle(color=PRIMARY)),
                            ft.TextButton("Desmarcar", on_click=desmarcar_todos, height=48,
                                          style=ft.ButtonStyle(color=PRIMARY))],
                           spacing=6),
                    lista,
                    contador,
                    aviso,
                    ft.Row([in_asignar,
                            ft.Text("Asignar código interno a los sin código (MP000123)",
                                    color=TEXT, size=13.5)],
                           spacing=4),
                    ft.Row([in_impresora, ft.Text("Usa el tamaño de etiqueta elegido en Windows.", color=MUTED,
                                                  size=12.5, visible=bool(impresoras))],
                           spacing=10, visible=bool(impresoras)),
                    error_lbl,
                ],
                tight=True, width=620, spacing=8,
            ),
            bgcolor=WHITE,
        )

        def preparar(hacer):
            """Valida, asigna codigos si se pidio y entrega las etiquetas a `hacer`. None si hubo error."""
            error_lbl.value = ""
            if not elegidos:
                error_lbl.value = "Elige al menos un producto."
                self._page.update()
                return None
            copias = {}
            try:
                for pid, texto in elegidos.items():
                    if not str(texto).strip().isdigit():
                        raise ValueError("Las copias deben ser un número entero.")
                    copias[pid] = etq.validar_copias(int(str(texto).strip()))
            except ValueError as exc:
                error_lbl.value = str(exc)
                self._page.update()
                return None
            ids = [p["id"] for p in productos if p["id"] in elegidos]
            try:
                if in_asignar.value:
                    sin_codigo = [p["id"] for p in productos
                                  if p["id"] in elegidos and not (p.get("barcode") or "").strip()]
                    if sin_codigo:
                        self.backend.asignar_codigos_internos(sin_codigo)
                datos = self.backend.datos_etiquetas(ids)
                return hacer(etq.expandir_etiquetas(datos, copias))
            except (ValueError, ApiError, SinConexion,
                    core_licencia.SoloLecturaError) as exc:
                error_lbl.value = str(getattr(exc, "mensaje", exc))
                self._page.update()
                return None

        def imprimir(ev=None):
            if not in_impresora.value:
                error_lbl.value = "Elige la impresora de etiquetas."
                self._page.update()
                return

            def mandar(etiquetas):
                etiquetas_impresora.imprimir(etiquetas, in_impresora.value)
                return len(etiquetas)

            n = preparar(mandar)
            if n is None:
                return
            core_config.guardar_impresora_etiquetas(in_impresora.value)
            self._close_dialog(dlg)
            self.load_data()
            self._notify_changed()
            self._show_message(f"{n} etiqueta(s) enviada(s) a «{in_impresora.value}».")

        def generar(ev=None):
            pdf_bytes = preparar(lambda etiquetas: generar_pdf_etiquetas(etiquetas, in_plantilla.value))
            if pdf_bytes is None:
                return
            carpeta = os.path.join(core_config.USER_DATA_DIR, "etiquetas")
            os.makedirs(carpeta, exist_ok=True)
            path = os.path.join(
                carpeta,
                "etiquetas-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".pdf",
            )
            with open(path, "wb") as f:
                f.write(pdf_bytes)
            core_config.guardar_plantilla_etiquetas(in_plantilla.value)
            self._close_dialog(dlg)
            _abrir_pdf_etiquetas(path)
            self.load_data()
            self._notify_changed()

        dlg.actions = [
            ft.FilledButton("Imprimir etiquetas", on_click=imprimir, height=48, visible=bool(impresoras),
                            style=_state_style(PRIMARY, PRIMARY_TEXT)),
            ft.FilledButton("Generar PDF", on_click=generar, height=48,
                            style=_state_style(PRIMARY, PRIMARY_TEXT)),
            ft.TextButton("Cancelar", on_click=lambda ev: self._close_dialog(dlg),
                          height=48, style=ft.ButtonStyle(color=PRIMARY)),
        ]
        pintar()
        self._display_dialog(dlg)

    # ---------- Exportar CSV ----------
    async def _export_csv(self, e=None):
        try:
            path = await self.picker.save_file(
                dialog_title="Guardar lista de productos",
                file_name="productos.csv",
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["csv"],
            )
        except Exception as exc:
            self._show_message(f"No se pudo abrir el diálogo para guardar: {exc}")
            return
        if not path:
            return
        self._save_csv_to(path)

    def _save_csv_to(self, path):
        try:
            # Local: su base. Caja adicional: lo arma la Caja 1 por API y
            # aqui solo se escribe el archivo, sin crear base local vacia.
            self.backend.export_products_csv(path)
        except Exception as exc:
            self._show_message(f"No se pudo guardar la lista: {exc}")
            return
        self._show_message(f"Lista guardada en:\n{path}")

    # ---------- Importar CSV / Excel ----------
    def _sync_btn_importar(self):
        """Importar: solo admin en la Caja 1 y con licencia de escritura."""
        admin = core_session.es_admin()
        remoto = bool(getattr(self.backend, "is_remote", False))
        self.btn_importar.visible = bool(admin and not remoto)
        self.btn_importar.disabled = bool(getattr(self, "read_only", False))
        self.nota_importar.visible = bool(admin and remoto)

    async def _importar_lista(self, e=None):
        if self._blocked():
            return
        if not core_session.es_admin():
            self._show_message("Solo un administrador puede importar productos.")
            return
        if getattr(self.backend, "is_remote", False):
            self._show_message("La importación se hace en la Caja 1.")
            return
        try:
            files = await self.picker.pick_files(
                dialog_title="Importar productos (CSV o Excel)",
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["csv", "xlsx"],
            )
        except Exception as exc:
            self._show_message(f"No se pudo abrir el diálogo: {exc}")
            return
        if not files:
            return
        path = files[0].path
        leyendo = ft.AlertDialog(
            modal=True,
            title=ft.Text("Importar productos", color=TEXT),
            content=ft.Row(
                [ft.ProgressRing(width=22, height=22, color=PRIMARY),
                 ft.Text("Leyendo archivo…", color=TEXT, size=14)],
                tight=True, spacing=12,
            ),
            bgcolor=WHITE,
        )
        self._display_dialog(leyendo)
        try:
            plan = await asyncio.to_thread(
                self.backend.importar_productos_preview, path)
        except Exception as exc:
            self._close_dialog(leyendo)
            self._show_message(f"No se pudo leer el archivo:\n{exc}")
            return
        self._close_dialog(leyendo)
        self._confirmar_importacion(path, plan)

    def _confirmar_importacion(self, path, plan):
        lineas = [
            f"Productos nuevos: {plan['nuevos']}",
            f"Productos que se actualizan: {plan['actualizados']}",
            f"Filas con error (no se aplican): {len(plan['errores'])}",
        ]
        lineas += list(plan.get("avisos") or [])
        for item in plan["items"][:8]:
            tipo = "actualiza" if item["product_id"] else "nuevo"
            precio = _fmt_money(item["sale"]) if item["sale"] is not None else "precio sin cambio"
            lineas.append(f"· Fila {item['fila']}: {item['name']} ({tipo}, {precio})")
        if len(plan["items"]) > 8:
            lineas.append(f"· …y {len(plan['items']) - 8} más")
        for err in plan["errores"][:8]:
            lineas.append(f"✗ Fila {err['fila']}: {err['motivo']}")
        if len(plan["errores"]) > 8:
            lineas.append(f"✗ …y {len(plan['errores']) - 8} errores más")
        lineas.append("Antes de aplicar se guarda un respaldo automático. "
                      "Las celdas vacías no pisan los valores actuales.")
        dlg = ft.AlertDialog(
            title=ft.Text("Importar productos", color=TEXT),
            content=ft.Column(
                [ft.Text(t, color=TEXT, size=13.5) for t in lineas],
                tight=True, width=460, scroll=ft.ScrollMode.AUTO,
            ),
            bgcolor=WHITE,
        )

        async def confirmar(ev):
            if getattr(self, "_importando", False):
                return
            self._importando = True
            self._close_dialog(dlg)
            total = len(plan["items"])
            barra = ft.ProgressBar(value=0, width=420, color=PRIMARY,
                                   bgcolor=SURFACE2)
            avance = ft.Text(f"Importando productos… no cierres Mi POS\n0 de {total} (0%)",
                             color=TEXT, size=14)
            progreso_dlg = ft.AlertDialog(
                modal=True,
                title=ft.Text("Importar productos", color=TEXT),
                content=ft.Column([avance, barra], tight=True, spacing=12,
                                  width=440),
                bgcolor=WHITE,
            )
            self._display_dialog(progreso_dlg)
            loop = asyncio.get_running_loop()

            def pintar(hechos, total_items):
                pct = int(hechos * 100 / total_items) if total_items else 100
                barra.value = hechos / total_items if total_items else 1
                avance.value = (f"Importando productos… no cierres Mi POS\n{hechos} de "
                                f"{total_items} ({pct}%)")
                self._page.update()

            def progreso(hechos, total_items):
                # Corre en el hilo que importa; la UI se pinta en el suyo.
                loop.call_soon_threadsafe(pintar, hechos, total_items)

            try:
                res = await asyncio.to_thread(
                    self.backend.importar_productos_aplicar, path,
                    progreso=progreso)
            except Exception as exc:
                progreso_dlg.title = ft.Text("No se pudo importar", color=ERROR)
                if isinstance(exc, RespuestaPerdida):  # la Caja 1 pudo terminar igual
                    progreso_dlg.title = ft.Text("No se supo si se importó", color=ERROR)
                    avance.value = (
                        "La Caja 1 no alcanzó a responder. Revisa allá si los productos "
                        "quedaron. Importar el mismo archivo otra vez no los repite.")
                else:
                    avance.value = (
                        f"{exc}\n\nLa importación se deshizo completa: no quedó "
                        "aplicado ningún cambio. El respaldo previo quedó "
                        "guardado en Respaldos.")
                barra.visible = False
                progreso_dlg.actions = [
                    ft.FilledButton(
                        "Cerrar", height=48,
                        on_click=lambda ev2: self._close_dialog(progreso_dlg),
                        style=_state_style(PRIMARY, PRIMARY_TEXT)),
                ]
                self._page.update()
                return
            finally:
                self._importando = False
            barra.value = 1
            progreso_dlg.title = ft.Text("Importación lista", color=TEXT)
            avance.value = (
                f"{res['created']} productos nuevos, {res['updated']} "
                f"actualizados, {res['skipped']} filas con error.")
            progreso_dlg.actions = [
                ft.FilledButton(
                    "Cerrar", height=48, autofocus=True,
                    on_click=lambda ev2: self._close_dialog(progreso_dlg),
                    style=_state_style(PRIMARY, PRIMARY_TEXT)),
            ]
            self.load_data()
            self._notify_changed()
            self._page.update()

        dlg.actions = [
            ft.FilledButton("Confirmar importación", on_click=confirmar, height=48,
                            disabled=not plan["items"],
                            style=_state_style(PRIMARY, PRIMARY_TEXT)),
            ft.TextButton("Cancelar", on_click=lambda ev: self._close_dialog(dlg),
                          height=48, style=ft.ButtonStyle(color=PRIMARY)),
        ]
        self._display_dialog(dlg)

    # ---------- Telefono (QR) ----------
    def _open_telefono_dialog(self, e=None):
        if getattr(self.backend, "is_remote", False):
            # Nunca generar clave/IP de esta caja: el enlace valido es el de la Caja 1.
            self._show_message("El QR de inventario se genera en la Caja 1, "
                               "en Productos o en Configuración → Cajas.")
            return
        if not core_session.es_admin():
            self._show_message("Solo un administrador puede ver el QR de inventario.")
            return
        inv_key = multicaja.ensure_inventory_key()
        ip = _ip_local()
        url = f"http://{ip}:{INVENTARIO_PUERTO}/inventario?clave={inv_key}"
        
        try:
            qr_src = "data:image/svg+xml;base64," + base64.b64encode(_qr_svg(url).encode("utf-8")).decode("ascii")
        except Exception:
            qr_src = ""

        contenido = []
        if qr_src:
            contenido.append(ft.Image(src=qr_src, width=220, height=220))
        else:
            contenido.append(ft.Text("No se pudo generar el código QR. Copia el enlace y ábrelo en el teléfono.", color=TEXT))
        url_field = ft.TextField(value=url, read_only=True, width=380, color=TEXT)
        tip_text = ft.Text("En el teléfono, agrega la página a la pantalla de inicio para abrirla después con un toque.", size=13, color=TEXT)
        how_text = ft.Text("Cómo funciona: el teléfono muestra el inventario de la Caja 1. Para que la lista se actualice, la Caja 1 tiene que estar encendida y con la aplicación abierta. Si está apagada, el teléfono muestra la última copia guardada, con su fecha, y no se actualiza hasta que la caja vuelva a estar disponible.", size=13, color=TEXT)

        dlg = ft.AlertDialog(
            title=ft.Text("Inventario en el teléfono", color=TEXT),
            content=ft.Column(contenido + [url_field, tip_text, how_text], tight=True, spacing=10),
            bgcolor=WHITE,
        )

        def close(e2):
            dlg.open = False
            self._page.update()

        dlg.actions = [ft.TextButton("Aceptar", autofocus=True, on_click=close,
                                     style=ft.ButtonStyle(color=PRIMARY))]

        async def on_dismiss(e2):
            if dlg in self._page.overlay:
                self._page.overlay.remove(dlg)
            self._page.update()

        dlg.on_dismiss = on_dismiss
        self._page.overlay.append(dlg)
        dlg.open = True
        self._page.update()

    # ---------- Categorías ----------
    def _open_categories_dialog(self, e=None):
        if self._blocked():
            return
        cats = cs.list_categories()
        rows = [
            ft.Row([
                ft.Text(f"{c['name']} ({c['product_count']})", color=TEXT, expand=True),
                ft.TextButton("Renombrar", style=ft.ButtonStyle(color=PRIMARY),
                              on_click=lambda ev, cid=c['id'], cname=c['name']: self._open_rename_category_dialog(dlg, cid, cname)),
                ft.TextButton("Eliminar", style=ft.ButtonStyle(color=ERROR),
                              on_click=lambda ev, cid=c['id'], cname=c['name']: self._confirm_delete_category(dlg, cid, cname)),
            ])
            for c in cats
        ]
        if not rows:
            rows = [ft.Text("No hay categorías todavía.", color=MUTED)]
        dlg = ft.AlertDialog(
            title=ft.Text("Categorías", color=TEXT),
            content=ft.Column(rows, tight=True, width=420, scroll=ft.ScrollMode.AUTO),
            bgcolor=WHITE,
        )

        def close(ev):
            self._close_dialog(dlg)
            self.load_data()  # filtro y selectores reflejan los cambios

        dlg.actions = [ft.TextButton("Cerrar", autofocus=True, on_click=close, style=ft.ButtonStyle(color=PRIMARY))]
        self._display_dialog(dlg)

    def _open_rename_category_dialog(self, list_dlg, category_id, current_name):
        in_name = ft.TextField(label="Nombre", value=current_name, color=TEXT, bgcolor=WHITE)
        err_cat = ft.Text("", color=ERROR)
        dlg = ft.AlertDialog(title=ft.Text("Renombrar categoría", color=TEXT),
                             content=ft.Column([in_name, err_cat], tight=True, width=300), bgcolor=WHITE)

        def save(e):
            try:
                cs.rename_category(category_id, in_name.value)
            except (ValueError, core_licencia.SoloLecturaError) as exc:
                err_cat.value = str(exc)
                self._page.update()
                return
            self._close_dialog(dlg)
            self._close_dialog(list_dlg)
            self._open_categories_dialog()  # lista con el nombre nuevo

        dlg.actions = [
            ft.FilledButton("Guardar", on_click=save, style=_state_style(PRIMARY, PRIMARY_TEXT)),
            ft.TextButton("Cancelar", on_click=lambda e: self._close_dialog(dlg), style=ft.ButtonStyle(color=PRIMARY)),
        ]
        self._display_dialog(dlg)

    def _confirm_delete_category(self, list_dlg, category_id, name):
        def do_delete():
            try:
                cs.delete_category(category_id)
            except core_licencia.SoloLecturaError as exc:
                self._show_message(exc.mensaje)
                return
            self._close_dialog(list_dlg)
            self._open_categories_dialog()

        self._ask_confirm("Eliminar categoría",
                          f'¿Eliminar "{name}"? Sus productos quedarán sin categoría (no se borra ningún producto).',
                          do_delete)

