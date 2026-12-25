"""Mi POS en Flet - Vista Reportes (Fase 3).

Rango Desde/Hasta (campo de fecha + DatePicker), por defecto hoy. Muestra
Total vendido, N° de ventas, Ticket promedio, Ganancia y Margen (core.report_service.summary),
la tabla de ventas del rango (list_sales, mas nuevas primero) y los
productos mas vendidos (top_products). Exporta el rango a CSV.

Reglas:
- La ganancia usa el gain_per_unit congelado al cobrar (Fase D); las ventas anteriores
  a esa fase se calculan con el costo actual del producto.
- Flet 1.1.2: DatePicker se abre con page.show_dialog(dp) (no existe
  pick_date ni page.overlay para el). El FilePicker es un Service: va en
  la pagina, no en page.overlay; save_file es async.
- Los dialogos de aviso van en page.overlay y se quitan en on_dismiss.
"""

import asyncio
import csv
import os
from datetime import date, datetime, timedelta

import flet as ft

from core import config as core_config
from core import licencia
from flet_app import boletas as bol
from flet_app import horas_dias
from flet_app.api_client import ApiError, SinConexion
from flet_app.backend import LocalBackend, inventario_enabled
from flet_app.envases_view import MOSTRAR_ENVASES
from flet_app.intencion import Intencion
from flet_app.lista_compras_pdf import build_lista_compras_pdf
from flet_app.turnos_view import linea_por_enviar, lineas_medios
from core.utils_format import fmt_fecha, fmt_fecha_hora, fmt_money as _fmt_money
from core.venta_peso import fmt_qty, parse_peso


def _iso(d):
    return d.strftime("%Y-%m-%d")


def _vis(d):
    """Fecha como la ve la cajera: DD-MM-AAAA."""
    return d.strftime("%d-%m-%Y")


def parse_range(desde_txt, hasta_txt):
    """Valida el rango escrito en DD-MM-AAAA. Devuelve (desde, hasta) en ISO 'YYYY-MM-DD'
    (el contrato del backend) o lanza ValueError.

    Vacio = hoy. El mensaje de ValueError ya es para la cajera (sin texto
    tecnico de Python): se muestra tal cual en pantalla.
    """
    hoy = _iso(date.today())

    def one(txt, nombre):
        raw = (txt or "").strip()
        if not raw:
            return hoy
        try:
            return datetime.strptime(raw, "%d-%m-%Y").strftime("%Y-%m-%d")
        except ValueError:
            raise ValueError(
                f"La fecha «{nombre}» no es válida: «{raw}». "
                f"Escríbela como DD-MM-AAAA, por ejemplo {fmt_fecha(hoy)}."
            ) from None

    d1, d2 = one(desde_txt, "Desde"), one(hasta_txt, "Hasta")
    if d1 > d2:
        raise ValueError(
            f"La fecha «Desde» ({fmt_fecha(d1)}) es posterior a «Hasta» ({fmt_fecha(d2)}). Revisa el rango."
        )
    return d1, d2


class ReportesView(ft.Column):
    """Vista Reportes: rango, tarjetas, tabla de ventas, top productos, CSV."""

    titulo_avisos = "Reportes"

    def __init__(self, page, colors, backend=None):
        super().__init__(expand=True, spacing=14)
        self._page = page
        self.colors = colors
        self.backend = backend or LocalBackend()
        self._op_anular = {}  # {sale_id: Intencion}
        self.read_only = False  # Fase U: lo fija main() segun la licencia
        self._seccion = "resumen"  # subseccion visible de Reportes
        self._lista_disponible = True
        self._envases_disponible = False
        self._detalle_botones = []  # Anular/Devolver del detalle abierto (solo lectura)
        self._detalle_msg = None
        self._con_boleta = False
        self.picker = ft.FilePicker()

        today = _vis(date.today())
        self.in_desde = ft.TextField(
            label="Desde (DD-MM-AAAA)", value=today, width=180, color=colors["text"],
            on_submit=lambda e: self.load_data(),
        )
        self.in_hasta = ft.TextField(
            label="Hasta (DD-MM-AAAA)", value=today, width=180, color=colors["text"],
            on_submit=lambda e: self.load_data(),
        )
        self.dp_desde = ft.DatePicker(
            value=datetime.now(), on_change=self._on_dp_desde,
        )
        self.dp_hasta = ft.DatePicker(
            value=datetime.now(), on_change=self._on_dp_hasta,
        )

        self.txt_total = ft.Text("$0", size=24, weight=ft.FontWeight.BOLD)
        self.txt_count = ft.Text("0", size=24, weight=ft.FontWeight.BOLD)
        self.txt_avg = ft.Text("$0", size=24, weight=ft.FontWeight.BOLD)
        self.txt_profit = ft.Text("$0", size=24, weight=ft.FontWeight.BOLD)
        self.txt_margin = ft.Text("0%", size=24, weight=ft.FontWeight.BOLD)
        self.msg = ft.Text("", color=colors["secondary"])
        self.txt_medios = ft.Text("", color=colors["text"])
        self.txt_cuadre = ft.Text("", color=colors["secondary"])  # listado y total vendido, al peso

        self.sales_table = ft.DataTable(
            column_spacing=18, horizontal_margin=8, heading_row_height=36,
            columns=[
                ft.DataColumn(ft.Text("Fecha / hora")),
                ft.DataColumn(ft.Text("N° venta")),
                ft.DataColumn(ft.Text("Total"), numeric=True),
                ft.DataColumn(ft.Text("Acción")),
                ft.DataColumn(ft.Text("Cobró")),
                ft.DataColumn(ft.Text("Detalle")),
            ],
        )
        self.top_table = ft.DataTable(
            column_spacing=18, horizontal_margin=8, heading_row_height=36,
            columns=[
                ft.DataColumn(ft.Text("Producto")),
                ft.DataColumn(ft.Text("Cantidad"), numeric=True),
                ft.DataColumn(ft.Text("Recaudado"), numeric=True),
            ],
        )

        # Fase AI: historial de turnos (por fecha de apertura); un turno abierto no muestra dinero.
        self.turnos_table = ft.DataTable(
            column_spacing=18, horizontal_margin=8, heading_row_height=36,
            columns=[ft.DataColumn(ft.Text(t), numeric=t in ("Fondo", "Esperado", "Contado", "Diferencia"))
                     for t in ("Quién", "Caja", "Abierto", "Cerrado", "Fondo", "Esperado", "Contado",
                               "Diferencia", "")],
        )

        # 0.2.17: lo que se borro de los tickets. Informa, no acusa: borrar es parte de vender.
        self.txt_borrados = ft.Text("", color=colors["text"])
        self.borrados_table = ft.DataTable(
            column_spacing=18, horizontal_margin=8, heading_row_height=36,
            columns=[ft.DataColumn(ft.Text(t), numeric=t == "Valor")
                     for t in ("Fecha / hora", "Quién", "Caja", "Qué pasó", "Ticket", "Producto", "Cantidad", "Valor")],
        )
        self.borrados_box = ft.Column([
            self.txt_borrados,
            ft.Column([ft.Row([self.borrados_table], scroll=ft.ScrollMode.AUTO)], scroll=ft.ScrollMode.AUTO, expand=True),
        ], expand=True, visible=False)

        self.horas_box = ft.Column([], expand=True, visible=False, spacing=10)  # 0.2.19: horas y dias
        self._horas = None  # lo leido para estas fechas; se lee al abrir la seccion

        self.envases_table = ft.DataTable(
            column_spacing=18, horizontal_margin=8, heading_row_height=36,
            columns=[ft.DataColumn(ft.Text("Tipo"), numeric=False),
                     ft.DataColumn(ft.Text("Cobrados"), numeric=True),
                     ft.DataColumn(ft.Text("Devueltos"), numeric=True),
                     ft.DataColumn(ft.Text("Fuera"), numeric=True),
                     ft.DataColumn(ft.Text("Depósitos vigentes"), numeric=True)],
        )
        # Fase AS: reporte de envases por tipo (cobrados, devueltos, fuera, monto de depósitos vigentes).
        self.envases_box = ft.Column([
            ft.Text("Envases retornables", size=20, weight=ft.FontWeight.BOLD),
            ft.Column([ft.Row([self.envases_table], scroll=ft.ScrollMode.AUTO)],
                      scroll=ft.ScrollMode.AUTO, expand=True),
        ], expand=True, visible=False)

        self.btn_ver = ft.FilledButton("Ver", on_click=lambda e: self.load_data())
        self.btn_hoy = ft.OutlinedButton("Hoy", on_click=lambda e: self.set_rango("hoy"))
        self.btn_7dias = ft.OutlinedButton("Últimos 7 días", on_click=lambda e: self.set_rango("7dias"))
        self.btn_mes = ft.OutlinedButton("Este mes", on_click=lambda e: self.set_rango("mes"))
        self.btn_pdf = ft.TextButton("Exportar PDF...", on_click=self._export_pdf, style=ft.ButtonStyle(color=self.colors["primary"]))
        self.lista_compras_container = ft.Column(spacing=10, expand=True)
        # Fase AN: la seccion entera se esconde con el inventario apagado.
        self.lista_compras_box = ft.Column([
            ft.Row([ft.Text("Lista de compras", size=20, weight=ft.FontWeight.BOLD), self.btn_pdf], spacing=10),
            ft.Column([self.lista_compras_container], scroll=ft.ScrollMode.AUTO, expand=True),
        ], expand=True, visible=False)

        self.cards = ft.Row(
            [
                self._card("Total vendido", self.txt_total),
                self._card("N° de ventas", self.txt_count),
                self._card("Ticket promedio", self.txt_avg),
                self._card("Ganancia", self.txt_profit),
                self._card("Margen", self.txt_margin),
            ],
            spacing=14,
        )
        # Subsecciones. Resumen: cuadros, medios de pago y mas vendidos. Ventas:
        # solo el listado, porque con algo de alto fijo encima quedaba en cero
        # a 1366x768 y no se podia anular ni devolver.
        self.btn_secciones = {
            clave: ft.FilledButton(
                etiqueta, on_click=lambda e, c=clave: self._mostrar_seccion(c))
            for clave, etiqueta in (("resumen", "Resumen"), ("ventas", "Ventas"),
                                    ("horas", "Horas y días"), ("turnos", "Turnos"),
                                    ("borrados", "Borrados"),
                                    ("lista", "Lista de compras"),
                                    ("envases", "Envases retornables"))
        }
        self.btn_secciones["envases"].visible = False  # solo si hay envases que mostrar
        self.resumen_box = ft.Column([
            self.cards,
            self.txt_medios,
            self.txt_cuadre,
            ft.Text("Productos más vendidos", size=18, weight=ft.FontWeight.BOLD),
            ft.Column([ft.Row([self.top_table], scroll=ft.ScrollMode.AUTO)],
                      scroll=ft.ScrollMode.AUTO, expand=True),
        ], expand=True, spacing=10)
        self.ventas_box = ft.Column([
            ft.Column([ft.Row([self.sales_table], scroll=ft.ScrollMode.AUTO)],
                      scroll=ft.ScrollMode.AUTO, expand=True),
        ], expand=True, visible=False)
        self.turnos_box = ft.Column([
            ft.Text("Turnos", size=20, weight=ft.FontWeight.BOLD),
            ft.Column([ft.Row([self.turnos_table], scroll=ft.ScrollMode.AUTO)],
                      scroll=ft.ScrollMode.AUTO, expand=True),
        ], expand=True, visible=False)
        self.controls = [
            ft.Row(list(self.btn_secciones.values()), spacing=10, wrap=True, run_spacing=8),
            ft.Row(
                [
                    self.btn_hoy, self.btn_7dias, self.btn_mes,
                    self.in_desde,
                    ft.IconButton(ft.Icons.DATE_RANGE, tooltip="Elegir fecha desde",
                                  on_click=self._open_dp_desde),
                    self.in_hasta,
                    ft.IconButton(ft.Icons.DATE_RANGE, tooltip="Elegir fecha hasta",
                                  on_click=self._open_dp_hasta),
                    self.btn_ver,
                    ft.TextButton("Exportar CSV...", on_click=self._export_csv, style=ft.ButtonStyle(color=self.colors["primary"])),
                ],
                spacing=8, run_spacing=8, wrap=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            self.msg,
            self.resumen_box,
            self.ventas_box,
            self.horas_box,
            self.turnos_box,
            self.borrados_box,
            self.lista_compras_box,
            self.envases_box,
        ]
        self.apply_colors(colors)
        self._aplicar_seccion()

    # ---------- Subsecciones (0.2.13) ----------
    def _mostrar_seccion(self, clave):
        self._seccion = clave
        self._aplicar_seccion()
        self._cargar_horas()
        self._page.update()

    def _aplicar_seccion(self):
        disponible = {"resumen": True, "ventas": True, "horas": True, "turnos": True, "borrados": True,
                      "lista": self._lista_disponible, "envases": self._envases_disponible}
        if not disponible.get(self._seccion, False):
            self._seccion = "resumen"
        self.resumen_box.visible = self._seccion == "resumen"
        self.ventas_box.visible = self._seccion == "ventas"
        self.horas_box.visible = self._seccion == "horas"
        self.turnos_box.visible = self._seccion == "turnos"
        self.borrados_box.visible = self._seccion == "borrados"
        self.lista_compras_box.visible = self._seccion == "lista"
        self.envases_box.visible = self._seccion == "envases"
        for clave, btn in self.btn_secciones.items():
            btn.visible = disponible[clave]
            activa = clave == self._seccion
            btn.style = ft.ButtonStyle(
                bgcolor=self.colors["primary"] if activa else self.colors["surface"],
                color=self.colors["primary_text"] if activa else self.colors["text"])

    # ---------- Solo lectura (Fase U) ----------
    def set_read_only(self, value):
        """Deshabilita Anular y Devolver (listado y detalle). Ver el detalle,
        filtrar, imprimir/guardar comprobante y exportar siguen disponibles."""
        self.read_only = bool(value)
        for row in self.sales_table.rows or []:
            acciones = row.cells[3].content
            if isinstance(acciones, ft.Row):
                for btn in acciones.controls:
                    btn.disabled = self.read_only
        for btn in self._detalle_botones:
            btn.disabled = self.read_only

    # ---------- Colores (se repintan al cambiar de tema) ----------
    def apply_colors(self, colors):
        self.colors = colors
        self.txt_total.color = colors["primary"]
        self.txt_count.color = colors["primary"]
        self.txt_avg.color = colors["primary"]
        self.txt_profit.color = colors["primary"]
        self.txt_margin.color = colors["primary"]
        self.msg.color = colors["secondary"]
        self.btn_ver.style = ft.ButtonStyle(bgcolor=colors["primary"], color=colors["primary_text"])
        for tf in (self.in_desde, self.in_hasta):
            tf.color = colors["text"]
        if hasattr(self, "btn_secciones"):
            self._aplicar_seccion()
            if self._horas:
                self.horas_box.controls = horas_dias.pintar(self._horas, colors)

    def _card(self, title, value, color=None):
        return ft.Container(
            content=ft.Column(
                [ft.Text(title.upper(), size=11, weight=ft.FontWeight.W_800, color=self.colors["secondary"]),
                 value],
                spacing=4,
            ),
            padding=16,
            border_radius=14,
            expand=True,
            bgcolor=self.colors["surface"],
            border=ft.Border.all(1, color or self.colors["accent"]),
        )

    # ---------- DatePicker: se abre con page.show_dialog ----------
    def _open_dp_desde(self, e=None):
        self._page.show_dialog(self.dp_desde)

    def _open_dp_hasta(self, e=None):
        self._page.show_dialog(self.dp_hasta)

    def _on_dp_desde(self, e):
        if self.dp_desde.value:
            self.in_desde.value = _vis(self.dp_desde.value)
            self.load_data()

    def _on_dp_hasta(self, e):
        if self.dp_hasta.value:
            self.in_hasta.value = _vis(self.dp_hasta.value)
            self.load_data()

    # ---------- Rangos rapidos ----------
    def set_rango(self, cual):
        """Fija Desde/Hasta (visibles) y recarga: "hoy", "7dias" (hoy-6 a hoy) o "mes"."""
        hoy = date.today()
        desde = {"hoy": hoy, "7dias": hoy - timedelta(days=6), "mes": hoy.replace(day=1)}[cual]
        self.in_desde.value = _vis(desde)
        self.in_hasta.value = _vis(hoy)
        self.load_data()

    # ---------- Datos ----------
    def _rango(self):
        return parse_range(self.in_desde.value, self.in_hasta.value)

    def _alto_dialogo(self):
        # Tope según pantalla: a 125% de Windows quedan ~614 lógicos.
        return max(260, min(560, (getattr(self._page, "height", None) or 768) - 230))

    def load_data(self, e=None):
        self._horas, self.horas_box.controls = None, []  # eran de las fechas anteriores
        try:
            d1, d2 = self._rango()
        except ValueError as exc:
            # Con un rango invalido no se deja el resultado anterior a la
            # vista: parecería el total de las fechas escritas.
            self.msg.value = str(exc)
            self.msg.color = self.colors["danger"]
            self.txt_medios.value = self.txt_cuadre.value = ""
            self.txt_total.value = self.txt_avg.value = "$0"
            self.txt_count.value = "0"
            self.sales_table.rows = []
            self.top_table.rows = []
            self.turnos_table.rows = []
            self.borrados_table.rows, self.txt_borrados.value = [], ""
            self._pintar()
            return
        self.msg.color = self.colors["secondary"]

        try:
            s = self.backend.report_summary(d1, d2)
            sales = self.backend.report_sales(d1, d2)
            top = self.backend.report_top_products(d1, d2)
            turnos = self.backend.list_turns(d1, d2)
        except (SinConexion, ApiError):
            self.msg.value = "Sin conexión con la Caja 1: no se pueden cargar los reportes."
            self.msg.color = self.colors["danger"]
            self.txt_medios.value = self.txt_cuadre.value = ""
            self.txt_total.value = self.txt_avg.value = "$0"
            self.txt_count.value = "0"
            self.sales_table.rows = []
            self.top_table.rows = []
            self.turnos_table.rows = []
            self.borrados_table.rows, self.txt_borrados.value = [], ""
            self._pintar()
            return
        self.turnos_table.rows = [self._build_turno_row(t) for t in turnos]
        self._cargar_borrados(d1, d2)

        self.txt_total.value = _fmt_money(s["total"])
        self.txt_count.value = str(s["tickets"])
        self.txt_avg.value = _fmt_money(s["avg_ticket"])
        self.txt_profit.value = _fmt_money(s.get("profit", 0))
        tot = s["total"]
        prof = s.get("profit", 0)
        margin_val = (prof / tot * 100) if tot > 0 else 0.0
        self.txt_margin.value = f"{margin_val:.1f}%" if tot > 0 else "0%"
        # Fase AC: cada parte de una venta mixta cuenta en su medio.
        self.txt_medios.value = " · ".join(
            f"{t}: {_fmt_money(s.get(k, 0))}" for t, k in (("Efectivo", "efectivo"), ("Tarjeta", "tarjeta"),
                                                           ("Transferencia", "transferencia"), ("Fiado", "fiado")))
        # Fase AH: informativo; el total vendido ya viene neto del descuento.
        if s.get("descuentos"):
            self.txt_medios.value += f" · Descuentos: {_fmt_money(s['descuentos'])}"
        if s.get("propinas"):
            self.txt_medios.value += f" · Propinas: {_fmt_money(s['propinas'])}"
        self.txt_cuadre.value = self._cuadre(s) if sales or s.get("devoluciones") else ""
        self.msg.value = "" if sales else f"No hay ventas entre {fmt_fecha(d1)} y {fmt_fecha(d2)}."
        self._llenar_ventas(sales)
        self.top_table.rows = [
            ft.DataRow(cells=[
                ft.DataCell(ft.Text(p["name"])),
                # Fase AE: unidades o kilos segun el modo de la fila (nunca mezclados).
                ft.DataCell(ft.Text(fmt_qty(p["qty"], p.get("sale_mode") or "unidad"))),
                ft.DataCell(ft.Text(_fmt_money(p["revenue"]))),
            ])
            for p in top
        ]

        # Fase AS: envases por tipo (no mezclados con ingresos ni ganancia). Sin tipos ni
        # movimientos la seccion entera no aparece.
        try:
            envases = self.backend.report_envases(d1, d2)
        except (SinConexion, ApiError):
            envases = []
            self.msg.value = (self.msg.value + " · Sin conexión: no se pudieron leer los envases.").strip(" ·")
        self._envases_disponible = MOSTRAR_ENVASES and bool(envases)
        self.envases_table.rows = [
            ft.DataRow(cells=[
                ft.DataCell(ft.Text(e["nombre"])),
                ft.DataCell(ft.Text(str(e["cobrados"]))),
                ft.DataCell(ft.Text(str(e["devueltos"]))),
                ft.DataCell(ft.Text(str(e["fuera"]), color=self.colors["danger"] if e["fuera"] < 0 else None)),
                ft.DataCell(ft.Text(_fmt_money(e["monto_vigente"]),
                                    color=self.colors["danger"] if e["monto_vigente"] < 0 else None)),
            ]) for e in envases
        ]

        # Lista de compras
        self.lista_compras_container.controls = []
        self._lista_disponible = inventario_enabled(self.backend)
        if not self._lista_disponible:
            pass
        elif getattr(self.backend, "is_remote", False):
            self.lista_compras_container.controls = [ft.Text("La lista de compras se genera en la Caja 1.")]
            self.btn_pdf.visible = False
        else:
            self.btn_pdf.visible = True
            items = self.backend.shopping_list(limit=101)
            if not items:
                self.lista_compras_container.controls = [ft.Text("Nada falta por ahora.")]
            else:
                for item in items[:100]:  # tanda acotada, no miles de tarjetas
                    agotado = item['agotado']
                    card = ft.Container(
                        content=ft.Row(
                            [
                                ft.Column([
                                    ft.Text(item['name'], weight=ft.FontWeight.BOLD, size=16),
                                    ft.Text(spans=[
                                        ft.TextSpan(f"Quedan {fmt_qty(item['stock'], item.get('sale_mode') or 'unidad')}", style=ft.TextStyle(weight=ft.FontWeight.BOLD, color=self.colors["danger"])),
                                        ft.TextSpan(" · Comprar")
                                    ], size=13),
                                ], expand=True),
                                ft.Container(
                                    content=ft.Text("AGOTADO" if agotado else "QUEDA POCO", weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE, size=12),
                                    padding=5,
                                    bgcolor=self.colors["danger"] if agotado else "#b97d0a",
                                    border_radius=5
                                )
                            ],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN
                        ),
                        padding=10,
                        border=ft.Border.all(1, self.colors["accent"]),
                        border_radius=10
                    )
                    self.lista_compras_container.controls.append(card)
                if len(items) > 100:
                    self.lista_compras_container.controls.append(ft.Text(
                        "Mostrando 100: exporta el PDF para ver la lista completa.",
                        color=self.colors["secondary"]))

        self._aplicar_seccion()
        self._cargar_horas()
        self._pintar()

    def _pintar(self):
        self.msg.visible = bool(self.msg.value)  # vacio no ocupa una linea
        self._page.update()

    @staticmethod
    def _cuadre(s):
        """Por que la suma del listado no es el total vendido: cada diferencia con su nombre."""
        izq = f"listado de ventas {_fmt_money(s.get('listado', 0))}"
        if s.get("devoluciones"):
            izq += f" - devoluciones {_fmt_money(s['devoluciones'])}"
        der = f"total vendido {_fmt_money(s['total'])}"
        for clave, nombre in (("propinas", "propinas"), ("envases", "envases")):
            if s.get(clave):
                der += f" {'+' if s[clave] > 0 else '-'} {nombre} {_fmt_money(abs(s[clave]))}"
        return f"Cuadre: {izq} = {der}"

    # ---------- Exportar CSV (mismo patron que Productos) ----------
    async def _export_csv(self, e=None):
        try:
            d1, d2 = self._rango()
        except ValueError as exc:
            self._show_message(str(exc))
            return
        try:
            path = await self.picker.save_file(
                dialog_title="Exportar reporte de ventas",
                file_name=f"ventas_{d1}_a_{d2}.csv",
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["csv"],
            )
        except Exception as exc:
            self._show_message(f"No se pudo abrir el diálogo para guardar: {exc}")
            return
        if not path:
            return
        self._save_csv_to(path, d1, d2)

    def _save_csv_to(self, path, d1, d2):
        try:
            sales = self.backend.report_sales(d1, d2)
            devs = self.backend.report_devoluciones(d1, d2)
        except (SinConexion, ApiError):
            self._show_message("Sin conexión con la Caja 1: no se puede exportar el reporte.")
            return

        # Fase AF: la devolucion va en su propia fecha con total negativo; sumar la columna da el neto.
        # La anulada se lista para que se vea, pero en 0: no suma al neto.
        # Fase AH: Total es lo cobrado (neto); Descuento es informativo y no se suma.
        # Propina va incluida en Total: Total - Propina es lo vendido.
        filas = [(v["created_at"], "Venta anulada", v["id"], 0, 0, 0) if v.get("status") == "anulada"
                 else (v["created_at"], "Venta", v["id"], v["total"], v.get("descuento", 0), v.get("propina", 0))
                 for v in sales]
        filas += [(d["created_at"], "Devolución", d["sale_id"], -d["monto_total"], 0, -d.get("propina", 0))
                  for d in devs]
        filas.sort(key=lambda r: r[0], reverse=True)
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["Fecha/hora", "Tipo", "N° venta", "Total", "Descuento", "Propina"])
                for fecha, *resto in filas:
                    w.writerow([fmt_fecha_hora(fecha), *resto])
        except Exception as exc:
            self._show_message(f"No se pudo guardar el reporte: {exc}")
            return
        self._show_message(f"Reporte guardado en:\n{path}")

    # ---------- Exportar PDF (Lista de compras) ----------
    async def _export_pdf(self, e=None):
        try:
            path = await self.picker.save_file(
                dialog_title="Exportar lista de compras",
                file_name="lista-de-compras.pdf",
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["pdf"],
            )
        except Exception as exc:
            self._show_message(f"No se pudo abrir el diálogo para guardar: {exc}")
            return
        if not path:
            return
        self._save_pdf_to(path)

    @staticmethod
    def _dte_label(estado):
        return {
            "simulada": "Simulada",
            "emitida": "Emitida",
            "pendiente": "Pendiente",
            "error": "Error",
            "anulada": "Anulada",
        }.get(estado, "—")

    def _llenar_ventas(self, sales):
        """La columna Boleta solo sale si alguna venta la tiene: sin DTE eran puras rayas."""
        self._con_boleta = any(v.get("dte_estado") for v in sales)
        fijas = [c for c in self.sales_table.columns if c.label.value != "Boleta"]
        if self._con_boleta:
            fijas.insert(4, ft.DataColumn(ft.Text("Boleta")))
        self.sales_table.columns = fijas
        self.sales_table.rows = [self._build_sale_row(v) for v in sales]

    def _build_sale_row(self, v):
        is_annulled = v.get("status", "pagada") == "anulada"
        cells = [
            ft.DataCell(ft.Text(fmt_fecha_hora(v["created_at"]), color=self.colors["danger"] if is_annulled else None)),
            ft.DataCell(ft.Text(str(v["id"]), color=self.colors["danger"] if is_annulled else None)),
            ft.DataCell(ft.Text(_fmt_money(v["total"]), color=self.colors["danger"] if is_annulled else None)),
        ]
        if is_annulled:
            cells.append(ft.DataCell(ft.Text("Anulada", color=self.colors["danger"], weight=ft.FontWeight.BOLD)))
        else:
            cells.append(ft.DataCell(ft.Row([
                ft.FilledButton("Anular", style=ft.ButtonStyle(bgcolor=self.colors["danger"], color=ft.Colors.WHITE),
                                disabled=self.read_only, tooltip="Anula la venta entera",
                                on_click=lambda e, id=v["id"], tot=v["total"]: self._confirm_annul(id, tot)),
                ft.OutlinedButton("Devolver", disabled=self.read_only, tooltip="Devuelve solo una parte de la venta",
                                  on_click=lambda e, id=v["id"]: self._open_devolucion(id)),
            ], spacing=6, tight=True)))
        if self._con_boleta:
            cells.append(ft.DataCell(ft.Text(self._dte_label(v.get("dte_estado")))))
        cells.append(ft.DataCell(ft.Text(v.get("user_nombre") or "—")))  # ventas antiguas: sin usuario
        cells.append(ft.DataCell(ft.OutlinedButton(
            "Detalle", on_click=lambda e, id=v["id"]: self._open_detalle(id))))
        return ft.DataRow(cells=cells)

    # ---------- Detalle de una venta (0.2.13) ----------
    _MEDIO_LABEL = {"efectivo": "Efectivo", "credito": "Tarjeta de crédito",
                    "debito": "Tarjeta de débito", "tarjeta": "Tarjeta",
                    "transferencia": "Transferencia", "fiado": "Fiado",
                    "mixto": "Mixto", "dividido": "Dividido por monto"}

    @classmethod
    def _medio_texto(cls, d):
        metodo = d.get("pay_method") or ""
        if metodo == "mixto":
            return (f"Mixto: efectivo {_fmt_money(d.get('monto_efectivo') or 0)} · "
                    f"tarjeta {_fmt_money(d.get('monto_tarjeta') or 0)}")
        if metodo == "dividido" and d.get("pagos"):
            partes = []
            for p in d["pagos"]:
                txt = (f"Pagador {p['orden']}: {cls._MEDIO_LABEL.get(p['medio'], p['medio'])} "
                       f"{_fmt_money(p['monto'])}")
                if p.get("propina"):
                    txt += f" (incluye propina {_fmt_money(p['propina'])})"
                partes.append(txt)
            return "Dividido por monto — " + " · ".join(partes)
        return cls._MEDIO_LABEL.get(metodo, metodo or "—")

    def _open_detalle(self, sale_id):
        try:
            d = self.backend.detalle_venta(sale_id)
        except SinConexion:
            self._show_message("Sin conexión con la Caja 1: no se puede leer el detalle de la venta.")
            return
        except (ApiError, ValueError, PermissionError) as exc:
            self._show_message(str(exc))
            return
        c = self.colors["text"]
        anulada = d.get("status") == "anulada"
        lineas = [
            ft.Text(f"{fmt_fecha_hora(d['created_at'])} · Cobró: {d.get('user_nombre') or '—'} · "
                    f"Caja: {d.get('caja') or '—'}", color=c, width=560),
            ft.Text("Estado: " + (f"Anulada el {fmt_fecha_hora(d['annulled_at'])}"
                                  if anulada and d.get("annulled_at") else
                                  "Anulada" if anulada else "Pagada"),
                    color=self.colors["danger"] if anulada else c, width=560),
        ]
        if d.get("cliente_fiado_nombre"):
            lineas.append(ft.Text(f"Cliente fiado: {d['cliente_fiado_nombre']}", color=c, width=560))
        if d.get("dte_estado"):
            boleta = f"Boleta DTE: {self._dte_label(d['dte_estado'])}"
            if d.get("dte_folio"):
                boleta += f" · folio {d['dte_folio']}"
            lineas.append(ft.Text(boleta, color=c, width=560))
        lineas.append(ft.Text("Productos", weight=ft.FontWeight.BOLD, color=c))
        for i in d.get("items") or []:
            modo = i.get("sale_mode") or "unidad"
            txt = (f"{i['product_name']} — {fmt_qty(i['qty'], modo)} × "
                   f"{_fmt_money(i['unit_price'])}{' /kg' if modo == 'peso' else ''} "
                   f"= {_fmt_money(i['line_total'])}")
            if i.get("descuento_linea"):
                txt += f" (descuento de línea -{_fmt_money(i['descuento_linea'])})"
            lineas.append(ft.Text(txt, color=c, width=560))
        lineas.append(ft.Text(f"Subtotal: {_fmt_money(d.get('subtotal', 0))}", color=c))
        if d.get("descuento"):
            txt = f"Descuento: -{_fmt_money(d['descuento'])}"
            if d.get("descuento_motivo"):
                txt += f" ({d['descuento_motivo']})"
            lineas.append(ft.Text(txt, color=c, width=560))
        if d.get("propina"):
            lineas.append(ft.Text(f"Propina: {_fmt_money(d['propina'])}", color=c))
        if d.get("redondeo"):
            signo = "+" if d["redondeo"] > 0 else "-"
            lineas.append(ft.Text(f"Redondeo: {signo}{_fmt_money(abs(d['redondeo']))}", color=c))
        if d.get("deposito_envases"):
            lineas.append(ft.Text(f"Depósito envases: {_fmt_money(d['deposito_envases'])}", color=c))
        if d.get("devolucion_envases"):
            lineas.append(ft.Text(f"Devolución envases: -{_fmt_money(d['devolucion_envases'])}", color=c))
        lineas.append(ft.Text(f"Total: {_fmt_money(d.get('total', 0))}",
                              weight=ft.FontWeight.BOLD, color=c))
        lineas.append(ft.Text(f"Medio de pago: {self._medio_texto(d)}", color=c, width=560))
        # El recibido/vuelto no se guarda en la base (solo se conoce al cobrar):
        # se dice tal cual en vez de inventar un monto.
        if (d.get("pay_method") in ("efectivo", "mixto")
                or any(p.get("medio") == "efectivo" for p in d.get("pagos") or [])):
            lineas.append(ft.Text("Recibido/vuelto: no registrado.", color=self.colors["secondary"]))
        lineas.append(ft.Text("Devoluciones", weight=ft.FontWeight.BOLD, color=c))
        if d.get("devoluciones"):
            for dev in d["devoluciones"]:
                txt = (f"{fmt_fecha_hora(dev['creado_en'])} · {_fmt_money(dev['monto_total'])} · "
                       f"{self._MEDIO_LABEL.get(dev['medio'], dev['medio'])}")
                if dev.get("monto_deuda"):
                    txt += f" · rebaja deuda {_fmt_money(dev['monto_deuda'])}"
                if dev.get("motivo"):
                    txt += f" · {dev['motivo']}"
                lineas.append(ft.Text(txt, color=c, width=560))
                lineas += [ft.Text(f"   {i['product_name']}: "
                                   f"{fmt_qty(i['qty'], i.get('sale_mode') or 'unidad')} · "
                                   f"{_fmt_money(i['monto'])}", color=self.colors["secondary"], width=560)
                           for i in dev.get("items") or []]
        else:
            lineas.append(ft.Text("Sin devoluciones.", color=self.colors["secondary"]))
        self._detalle_msg = ft.Text("", color=self.colors["secondary"], width=560)
        lineas.append(self._detalle_msg)
        dlg = ft.AlertDialog(
            title=ft.Text(f"Venta #{d['id']}", color=c),
            content=ft.Column(lineas, tight=True, scroll=ft.ScrollMode.AUTO, spacing=6,
                              width=580, height=self._alto_dialogo()),
            bgcolor=self.colors["surface"],
        )

        def close(e=None):
            dlg.open = False
            self._page.update()

        async def _imprimir(e=None):
            await self._print_detalle(d["id"])

        async def _guardar(e=None):
            await self._save_detalle_pdf(d["id"], d.get("created_at"))

        acciones = [
            ft.OutlinedButton("Imprimir comprobante", on_click=_imprimir),
            ft.OutlinedButton("Guardar comprobante", on_click=_guardar),
        ]
        self._detalle_botones = []
        if not anulada:
            btn_anular = ft.FilledButton(
                "Anular", disabled=self.read_only,
                style=ft.ButtonStyle(bgcolor=self.colors["danger"], color=ft.Colors.WHITE),
                on_click=lambda e: (close(), self._confirm_annul(d["id"], d.get("total", 0))))
            btn_devolver = ft.OutlinedButton(
                "Devolver", disabled=self.read_only,
                on_click=lambda e: (close(), self._open_devolucion(d["id"])))
            self._detalle_botones = [btn_anular, btn_devolver]
            acciones += self._detalle_botones
        acciones.append(ft.TextButton("Cerrar", on_click=close,
                                      style=ft.ButtonStyle(color=self.colors["primary"])))
        dlg.actions = acciones

        async def on_dismiss(e):
            if dlg in self._page.overlay:
                self._page.overlay.remove(dlg)
            self._page.update()

        dlg.on_dismiss = on_dismiss
        self._page.overlay.append(dlg)
        dlg.open = True
        self._page.update()

    def _detalle_aviso(self, texto, error=False):
        if self._detalle_msg is not None:
            self._detalle_msg.value = texto
            self._detalle_msg.color = self.colors["danger"] if error else self.colors["secondary"]
            self._page.update()
        else:
            self._show_message(texto)

    async def _print_detalle(self, sale_id):
        """Mismo patrón que print_sale de main.py, sin importar main (circular)."""
        _cfg, boleta_cfg, _smtp = bol.load_settings()
        try:
            data = self.backend.receipt(sale_id)
            await asyncio.to_thread(bol.print_receipt, data, boleta_cfg)
        except Exception as exc:  # impresora/driver/cola: aviso claro, el detalle sigue abierto
            self._detalle_aviso(f"No se pudo imprimir: {exc}", error=True)
            return
        self._detalle_aviso("Comprobante enviado a imprimir.")

    async def _save_detalle_pdf(self, sale_id, created_at=None):
        try:
            path = await self.picker.save_file(
                dialog_title="Guardar comprobante",
                file_name=bol.nombre_archivo({"created_at": created_at or ""}),
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["pdf"],
            )
        except Exception as exc:
            self._detalle_aviso(f"No se pudo abrir el diálogo para guardar: {exc}", error=True)
            return
        if not path:
            return
        _cfg, boleta_cfg, _smtp = bol.load_settings()
        try:
            data = self.backend.receipt(sale_id)
            saved = bol.build_pdf(data, path=path, paper_mm=int(boleta_cfg.get("paper_mm") or 80))
        except Exception as exc:
            self._detalle_aviso(f"No se pudo guardar el comprobante: {exc}", error=True)
            return
        if not os.path.isfile(saved):
            self._detalle_aviso(f"No se pudo guardar el comprobante en {path}.", error=True)
            return
        self._detalle_aviso(f"Comprobante guardado en {saved}")

    # ---------- Horas y dias (0.2.19) ----------
    def _cargar_horas(self):
        """Solo con la seccion a la vista: el resto de Reportes no espera este calculo."""
        if self._seccion != "horas" or self._horas is not None:
            return
        try:
            d1, d2 = self._rango()
        except ValueError:
            return  # load_data ya lo dijo
        try:
            r = self.backend.report_horas_dias(d1, d2)
        except (SinConexion, ApiError) as exc:
            texto = ("Sin conexión con la Caja 1: no se pueden leer las horas y los días." if isinstance(exc, SinConexion)
                     else "Actualiza Mi POS en la Caja 1 para ver las horas y los días." if exc.status == 404
                     else "No se pudo leer lo vendido por hora y por día.")
            self.horas_box.controls = [ft.Text(texto, color=self.colors["danger"])]
            return
        self._horas = horas_dias.analizar(r, d1, d2)
        self.horas_box.controls = horas_dias.pintar(self._horas, self.colors)

    # ---------- Borrados (0.2.17) ----------
    _BORRADO_LABEL = {"linea": "Producto quitado", "rebaja": "Cantidad rebajada", "limpiar": "Ticket limpiado", "ticket": "Ticket eliminado",
                      "ingreso_sin_pin": "Entró sin PIN (sin conexión)"}

    def _cargar_borrados(self, d1, d2):
        self.borrados_table.rows = []
        try:
            r = self.backend.report_borrados(d1, d2)
        except (SinConexion, ApiError) as exc:
            self.txt_borrados.value = ("Actualiza Mi POS en la Caja 1 para ver los borrados."
                                       if getattr(exc, "status", None) == 404 else "No se pudieron leer los borrados.")
            return
        n, filas = r["n"], r["filas"]
        self.txt_borrados.value = (
            f"{n} {'borrado o rebaja' if n == 1 else 'borrados y rebajas'} por {_fmt_money(r['total'])}, sin cobrar."
            if n else "No se borraron ni rebajaron productos en estas fechas.")
        if n > len(filas):
            self.txt_borrados.value += f" Se muestran los {len(filas)} más nuevos: elige menos días para ver el resto."
        self.borrados_table.rows = [ft.DataRow(cells=[ft.DataCell(ft.Text(t)) for t in (
            fmt_fecha_hora(f["fecha"]) + (" · sin conexión" if f["sin_conexion"] else ""), f["usuario"], f["caja"],
            self._BORRADO_LABEL.get(f["tipo"], f["tipo"]), f["ticket"] or "—",
            f["producto"] or ("—" if f["tipo"] == "ingreso_sin_pin" else "(sin productos)"),
            fmt_qty(f["qty"], f["sale_mode"]) if f["producto"] else "—",
            _fmt_money(f["monto"]) if f["producto"] else "—")]) for f in filas]

    # ---------- Historial de turnos (Fase AI) ----------
    def _build_turno_row(self, t):
        txt = lambda s, color=None: ft.DataCell(ft.Text(s, color=color))  # noqa: E731
        if t["estado"] == "abierto":
            # Conteo ciego: mientras el turno siga abierto no se muestra nada de dinero salvo el fondo.
            return ft.DataRow(cells=[txt(t["usuario"]), txt(t["caja"]), txt(fmt_fecha_hora(t["abierto"])),
                                     txt("Abierto"), txt(_fmt_money(t["fondo"])), txt("—"), txt("—"), txt("—"),
                                     txt("")])
        sin_conteo = t.get("sin_conteo")  # 0.2.15: sin conteo no hay diferencia que mostrar
        dif = t["diferencia"] or 0
        return ft.DataRow(cells=[
            txt(t["usuario"]), txt(t["caja"]), txt(fmt_fecha_hora(t["abierto"])), txt(fmt_fecha_hora(t["cerrado"])),
            txt(_fmt_money(t["fondo"])), txt(_fmt_money(t["esperado"] or 0)),
            txt("Sin conteo" if sin_conteo else _fmt_money(t["contado"] or 0)),
            txt("—" if sin_conteo else _fmt_money(dif),
                None if sin_conteo else self.colors["danger"] if dif < 0 else None),
            ft.DataCell(ft.TextButton("Detalle", on_click=lambda e, tid=t["id"]: self._open_turno(tid))),
        ])

    def _open_turno(self, turno_id):
        try:
            d = self.backend.detalle_turno(turno_id)
        except SinConexion:
            self._show_message("Sin conexión con la Caja 1.")
            return
        except (ApiError, ValueError) as exc:
            self._show_message(str(exc))
            return
        c = self.colors["text"]
        lineas = [
            ft.Text(f'{d["usuario"]} · {d["caja"]} · {fmt_fecha_hora(d["abierto"])} a {fmt_fecha_hora(d["cerrado"])}',
                    color=c),
            ft.Text(f'Fondo: {_fmt_money(d["fondo"])} · Esperado: {_fmt_money(d["esperado"] or 0)} · '
                    + ('Contado: sin conteo' if d.get("sin_conteo")
                       else f'Contado: {_fmt_money(d["contado"] or 0)}'), color=c),
            *([] if d.get("sin_conteo") else [
                ft.Text(f'Diferencia: {_fmt_money(d["diferencia"] or 0)}',
                        color=self.colors["danger"] if (d["diferencia"] or 0) < 0 else c)]),
            ft.Text(f'Cerró: {d.get("cerrado_por") or "—"}', color=c),
            ft.Text(f'Tarjeta: {_fmt_money(d["tarjeta"])}' + (" (calculada)" if d["tarjeta_calculada"] else ""),
                    color=c),
            *[ft.Text(linea, color=c)
              for linea in lineas_medios(d, " (calculada)" if d.get("medios_calculados") else "")],
            *[ft.Text(linea, color=c, width=460) for linea in linea_por_enviar(d.get("por_enviar"))],
            ft.Text("Movimientos de caja", weight=ft.FontWeight.BOLD, color=c),
        ]
        lineas += [ft.Text(f'{m["tipo"]} · {_fmt_money(m["monto"])} · {m["motivo"]} · {m.get("usuario") or "—"}'
                           + (f' · ANULADO por {m.get("anulado_por") or "—"}' if m["estado"] == "anulado" else ""),
                           color=self.colors["secondary"] if m["estado"] == "anulado" else c)
                   for m in d["movimientos"]] or [ft.Text("Sin movimientos.", color=self.colors["secondary"])]
        lineas.append(ft.Text("Devoluciones", weight=ft.FontWeight.BOLD, color=c))
        lineas += [ft.Text(f'Venta #{x["sale_id"]} · {_fmt_money(x["monto_total"])} · {x["medio"]}'
                       + (f' · incluye propina {_fmt_money(x["propina"])}' if x.get("propina") else ""), color=c)
                   for x in d["devoluciones"]] or [ft.Text("Sin devoluciones.", color=self.colors["secondary"])]
        dlg = ft.AlertDialog(
            title=ft.Text(f"Turno #{turno_id}", color=c),
            content=ft.Column(lineas, tight=True, scroll=ft.ScrollMode.AUTO, spacing=6,
                              width=580, height=self._alto_dialogo()),
            bgcolor=self.colors["surface"],
        )

        def close(e):
            dlg.open = False
            self._page.update()

        dlg.actions = [ft.TextButton("Cerrar", on_click=close, style=ft.ButtonStyle(color=self.colors["primary"]))]

        async def on_dismiss(e):
            if dlg in self._page.overlay:
                self._page.overlay.remove(dlg)
            self._page.update()

        dlg.on_dismiss = on_dismiss
        self._page.overlay.append(dlg)
        dlg.open = True
        self._page.update()

    def _confirm_annul(self, sale_id, total):
        if licencia.solo_lectura():
            self._show_message(licencia.get_aviso() or licencia.MENSAJE_SOLO_LECTURA)
            return
        dlg = ft.AlertDialog(
            title=ft.Text(f"Anular venta #{sale_id}", color=self.colors["text"]),
            content=ft.Text(
                f"¿Anular la venta #{sale_id} por {_fmt_money(total)}? "
                + ("El stock de sus productos vuelve al inventario y la venta "
                   if inventario_enabled(self.backend) else "La venta ")
                + "deja de contar en los reportes. "
                "Esta acción no se puede deshacer.",
                color=self.colors["text"],
            ),
            bgcolor=self.colors["surface"],
        )

        def close(e):
            dlg.open = False
            self._page.update()

        def confirm(e):
            dlg.open = False
            self._page.update()
            self._do_annul(sale_id)

        dlg.actions = [
            ft.TextButton("Cancelar", on_click=close, style=ft.ButtonStyle(color=self.colors["secondary"])),
            ft.FilledButton("Anular", on_click=confirm, style=ft.ButtonStyle(bgcolor=self.colors["danger"], color=ft.Colors.WHITE)),
        ]

        async def on_dismiss(e):
            if dlg in self._page.overlay:
                self._page.overlay.remove(dlg)
            self._page.update()

        dlg.on_dismiss = on_dismiss
        self._page.overlay.append(dlg)
        dlg.open = True
        self._page.update()

    def _do_annul(self, sale_id):
        # Una venta se anula una sola vez: el identificador es de la venta, no del dialogo.
        op = self._op_anular.setdefault(sale_id, Intencion())
        try:
            if hasattr(self.backend, "annul_sale"):
                venta = op.ejecutar(self.backend.annul_sale, sale_id)
            else:
                from core import sales_service as ss
                venta = ss.annul_sale(sale_id)
        except (SinConexion, ApiError) as exc:
            self._show_message(op.mensaje(exc, f"la venta #{sale_id} quedó anulada", "la venta no se anuló"),
                               reintentar=(lambda: self._do_annul(sale_id)) if op.dudosa else None,
                               al_cerrar=self.load_data if op.pudo_quedar else None)
            return
        except licencia.SoloLecturaError as exc:
            self._show_message(exc.mensaje)
            return
        except ValueError as exc:
            self._show_message(str(exc))
            return
        self.load_data()
        reembolsos = (venta or {}).get("reembolsos") or []
        if reembolsos:
            detalle = ", ".join(f"{_fmt_money(r['monto'])} en {r['medio']}" for r in reembolsos)
            self._show_message(f"Venta anulada. Devolver {detalle}: quedó registrado "
                               "en el turno actual.")
        else:
            self._show_message("Venta anulada.")

    # ---------- Devolucion parcial (Fase AF) ----------
    def _open_devolucion(self, sale_id):
        if licencia.solo_lectura():
            self._show_message(licencia.get_aviso() or licencia.MENSAJE_SOLO_LECTURA)
            return
        try:
            det = self.backend.detalle_devolucion(sale_id)
        except (SinConexion, ApiError, ValueError) as exc:
            msg = str(exc) if not isinstance(exc, SinConexion) else "Sin conexión con la Caja 1."
            self._show_message(msg)
            return
        lineas = [ln for ln in det["lineas"] if ln["devolvible"] > 0]
        historial = [ft.Text("Devoluciones anteriores", weight=ft.FontWeight.BOLD, color=self.colors["text"])]
        for d in det["devoluciones"]:
            historial.append(ft.Text(
                f'{fmt_fecha_hora(d["fecha"])} · {_fmt_money(d["monto_total"])} · {d["medio"]}'
                + (f' · incluye propina {_fmt_money(d["propina"])}' if d.get("propina") else "")
                + (f' · {d["motivo"]}' if d.get("motivo") else ""), color=self.colors["text"]))
            historial += [ft.Text(f'   {i["product_name"]}: {fmt_qty(i["qty"], i.get("sale_mode") or "unidad")} · '
                                  f'{_fmt_money(i["monto"])}' + ("" if i["vuelve_stock"] else " · no vuelve al stock"),
                                  color=self.colors["secondary"]) for i in d["items"]]
        if len(historial) == 1:
            historial = []
        campos = []  # (linea, campo cantidad, casilla vuelve al stock)
        filas = []
        inventario = inventario_enabled(self.backend)  # Fase AN: apagado, sin casilla
        for ln in lineas:
            modo = ln.get("sale_mode") or "unidad"
            qty = ft.TextField(label="Peso (0,350 o 350 g)" if modo == "peso" else "Cantidad", width=170,
                               keyboard_type=ft.KeyboardType.NUMBER, color=self.colors["text"])
            stock = ft.Checkbox(label="Vuelve al stock", value=True, visible=inventario)
            campos.append((ln, qty, stock))
            filas.append(ft.Column([
                ft.Text(f'{ln["product_name"]} · quedan {fmt_qty(ln["devolvible"], modo)}', color=self.colors["text"]),
                ft.Row([qty, stock], spacing=10),
            ], spacing=4))
        medio = ft.RadioGroup(value=det.get("medio_sugerido") or "efectivo", content=ft.Row([
            ft.Radio(value="efectivo", label="Efectivo"), ft.Radio(value="tarjeta", label="Tarjeta")]))
        motivo = ft.TextField(label="Motivo (opcional)", color=self.colors["text"])
        error = ft.Text("", color=self.colors["danger"])
        op = Intencion()  # esta devolucion, aunque se toque varias veces
        nota = ("Venta fiada: lo devuelto rebaja primero la deuda del cliente."
                if det["venta"]["pay_method"] == "fiado" else "")
        propina = det["venta"].get("propina") or 0
        nota_propina = (f"La venta tuvo propina de {_fmt_money(propina)}: se devuelve en la misma proporción que los "
                        "productos (si devuelves todo, vuelve completa).") if propina else ""
        if lineas:
            formulario = [*filas, ft.Text("Reembolso en:", color=self.colors["text"]), medio, motivo,
                          *[ft.Text(n, color=self.colors["secondary"]) for n in (nota, nota_propina) if n]]
        else:
            formulario = [ft.Text("Ya no queda nada por devolver en esta venta.", color=self.colors["secondary"])]
        dlg = ft.AlertDialog(
            title=ft.Text(f"Devolver de la venta #{sale_id}", color=self.colors["text"]),
            content=ft.Column([*formulario, error, *historial],
                              tight=True, scroll=ft.ScrollMode.AUTO, spacing=8,
                              width=580, height=self._alto_dialogo()),
            bgcolor=self.colors["surface"],
        )

        def close(e=None):
            dlg.open = False
            self._page.update()

        def cancelar(e=None):
            close()
            if op.pudo_quedar:
                self.load_data()

        btn_devolver = ft.FilledButton("Devolver", on_click=lambda e: confirm(),
                                       style=ft.ButtonStyle(bgcolor=self.colors["primary"],
                                                            color=self.colors["primary_text"]))

        def confirm():
            # Anti-doble-clic: se apaga al primer toque; vuelve solo si fallo.
            if btn_devolver.disabled:
                return
            btn_devolver.disabled = True
            self._page.update()
            pedido = []
            try:
                for ln, qty, stock in campos:
                    if not (qty.value or "").strip():
                        continue
                    if (ln.get("sale_mode") or "unidad") == "peso":
                        n = parse_peso(qty.value)
                    elif qty.value.strip().isdigit():
                        n = int(qty.value.strip())
                    else:
                        raise ValueError(f'La cantidad de «{ln["product_name"]}» debe ser un número entero.')
                    if n:
                        pedido.append({"sale_item_id": ln["id"], "qty": n, "vuelve_stock": bool(stock.value)})
                if not pedido:
                    raise ValueError("Escribe la cantidad a devolver de al menos un producto.")
                dev = op.ejecutar(self.backend.devolver_venta, sale_id, pedido, medio.value, motivo.value)
            except (ValueError, ApiError, SinConexion, licencia.SoloLecturaError, PermissionError) as exc:
                error.value = op.mensaje(exc, "la devolución quedó registrada", "la devolución no se registró")
                btn_devolver.disabled = False
                self._page.update()
                return
            close()
            texto = f"Devolución registrada por {_fmt_money(dev['monto_total'])}."
            if dev.get("monto_deuda"):
                texto += f" Rebaja la deuda en {_fmt_money(dev['monto_deuda'])}."
            if dev.get("reembolso"):
                texto += f" Entregar {_fmt_money(dev['reembolso'])} en {dev['medio']}."
            if dev.get("propina"):
                texto += f" Incluye {_fmt_money(dev['propina'])} de propina."
            self.load_data()
            self._show_message(texto)

        dlg.actions = [
            ft.TextButton("Cancelar" if lineas else "Cerrar", on_click=cancelar,
                          style=ft.ButtonStyle(color=self.colors["secondary"])),
            *([btn_devolver] if lineas else []),
        ]

        async def on_dismiss(e):
            if dlg in self._page.overlay:
                self._page.overlay.remove(dlg)
            self._page.update()

        dlg.on_dismiss = on_dismiss
        self._page.overlay.append(dlg)
        dlg.open = True
        self._page.update()

    def _save_pdf_to(self, path):
        try:
            items = self.backend.shopping_list()
        except Exception as exc:
            self._show_message(f"No se pudo obtener la lista de compras: {exc}")
            return

        cfg = core_config.load_config()
        business_name = cfg.get("business_name", "")
        generado_el = datetime.now().strftime("%d-%m-%Y %H:%M")

        try:
            build_lista_compras_pdf(items, business_name, generado_el, path)
        except Exception as exc:
            self._show_message(f"No se pudo generar el PDF: {exc}")
            return
        self._show_message(f"Lista de compras guardada en:\n{path}")

    # ---------- Avisos (page.overlay, se quitan en on_dismiss) ----------
    def _show_message(self, text, reintentar=None, al_cerrar=None):
        dlg = ft.AlertDialog(
            title=ft.Text(self.titulo_avisos, color=self.colors["text"]),
            content=ft.Text(text, color=self.colors["text"]),
            bgcolor=self.colors["surface"],
        )

        def close(e, y_luego=None):
            dlg.open = False
            self._page.update()
            if y_luego is not None:
                y_luego()

        dlg.actions = [ft.TextButton("Aceptar", autofocus=True, on_click=lambda e: close(e, al_cerrar),
                                     style=ft.ButtonStyle(color=self.colors["primary"]))]
        if reintentar is not None:
            dlg.actions.append(ft.FilledButton(
                "Reintentar", on_click=lambda e: close(e, reintentar),
                style=ft.ButtonStyle(bgcolor=self.colors["primary"], color=self.colors["primary_text"])))

        async def on_dismiss(e):
            if dlg in self._page.overlay:
                self._page.overlay.remove(dlg)
            self._page.update()

        dlg.on_dismiss = on_dismiss
        self._page.overlay.append(dlg)
        dlg.open = True
        self._page.update()


class VentasHoy(ReportesView):
    """Ventas de hoy desde el POS: el mismo listado, detalle, anulacion y devolucion de Reportes."""

    titulo_avisos = "Ventas de hoy"

    def __init__(self, page, colors, backend, on_cambio):
        super().__init__(page, colors, backend)
        self._on_cambio = on_cambio  # el POS repinta «Hoy» y el stock
        self._dlg = None

    def abrir(self):
        c = self.colors
        alto = getattr(self._page, "height", None) or 740
        self.vacio = ft.Text("", color=c["secondary"])
        dlg = self._dlg = ft.AlertDialog(
            title=ft.Text(self.titulo_avisos, color=c["text"]),
            content=ft.Column([
                ft.Text("Anular: la venta entera. Devolver: solo algunos productos.", color=c["secondary"], size=13),
                self.vacio,
                ft.Column([self.sales_table], scroll=ft.ScrollMode.AUTO, expand=True,
                          horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
            ], width=880, height=max(260, min(560, alto - 230)), spacing=8),
            bgcolor=c["surface"],
        )

        def cerrar(e=None):
            dlg.open = False
            self._page.update()

        def on_dismiss(e):
            if dlg in self._page.overlay:
                self._page.overlay.remove(dlg)
            self._page.update()

        dlg.actions = [ft.TextButton("Cerrar", on_click=cerrar, style=ft.ButtonStyle(color=c["primary"]))]
        dlg.on_dismiss = on_dismiss
        if not self._leer():
            return
        self._page.overlay.append(dlg)
        dlg.open = True
        self._page.update()

    def _leer(self):
        hoy = date.today().strftime("%Y-%m-%d")
        try:
            sales = self.backend.report_sales(hoy, hoy)
        except SinConexion:
            self._show_message("Sin conexión con la Caja 1: no se pueden ver las ventas de hoy.")
            return False
        except (ApiError, PermissionError) as exc:
            self._show_message(str(exc))
            return False
        self._llenar_ventas(sales)
        self.vacio.value = "" if sales else "Todavía no hay ventas hoy."
        self.vacio.visible = not sales
        return True

    def load_data(self, e=None):
        """Lo llaman la anulacion y la devolucion al terminar."""
        self._leer()
        self._on_cambio()
        self._page.update()
