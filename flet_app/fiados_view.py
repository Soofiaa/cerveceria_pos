"""Mi POS - Pestaña Fiados (Fase Z).

Deudores ordenados por saldo (mayor primero), buscador por nombre y detalle
con historial de compras fiadas y abonos. Desde el detalle se registra un
abono en efectivo o tarjeta. Los datos vienen del backend: base local en la
Caja 1, API en una caja cliente.
"""

import flet as ft

from core import licencia as core_licencia
from core.utils_format import fmt_fecha, fmt_money, parse_money
from flet_app.api_client import ApiError, SinConexion
from flet_app.pagos_view import SelectorPagos


class FiadosView(ft.Column):
    def __init__(self, page, colors, backend):
        super().__init__(expand=True, spacing=12)
        self._page, self.c, self.backend = page, colors, backend
        self.read_only = False
        self.selected = None  # id del cliente en el detalle

        self.search = ft.TextField(
            label="Buscar cliente", prefix_icon=ft.Icons.SEARCH, dense=True, width=320,
            on_change=lambda e: self.load_data(),
        )
        self.lista = ft.ListView(expand=True, spacing=4)
        self.detalle = ft.Column(expand=True, spacing=8, scroll=ft.ScrollMode.AUTO)
        self.msg = ft.Text("", color=colors["danger"])
        self.controls = [
            ft.Row([ft.Text("Fiados", size=22, weight=ft.FontWeight.BOLD, color=colors["text"]), self.search],
                   alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            self.msg,
            ft.Row([ft.Container(self.lista, width=340), ft.VerticalDivider(width=1), self.detalle],
                   expand=True, vertical_alignment=ft.CrossAxisAlignment.START),
        ]

    def set_read_only(self, value):
        self.read_only = bool(value)

    def _update(self):
        try:
            self._page.update()
        except Exception:
            pass  # vista aun no montada

    # ---------- lista ----------
    def load_data(self, e=None):
        self.msg.value = ""
        try:
            deudores = self.backend.list_clientes_fiado(self.search.value or "", solo_con_deuda=True)
        except (SinConexion, ApiError) as exc:
            self.msg.value = f"No se pudieron cargar los fiados: {exc}"
            deudores = []
        self.lista.controls = [self._fila(c) for c in deudores] or [
            ft.Text("No hay clientes con deuda.", color=self.c["secondary"])]
        if self.selected is not None:
            self.show_detalle(self.selected)
        self._update()

    def _fila(self, c):
        return ft.ListTile(
            title=ft.Text(c["nombre"], color=self.c["text"], weight=ft.FontWeight.W_600),
            subtitle=ft.Text(" · ".join(x for x in [c.get("telefono"),
                             (c.get("notas") or "")[:60]] if x), color=self.c["secondary"]),
            trailing=ft.Text(fmt_money(c["saldo"]), color=self.c["danger"], weight=ft.FontWeight.BOLD),
            data=c["id"],
            on_click=lambda e, cid=c["id"]: self.show_detalle(cid),
        )

    # ---------- detalle ----------
    def show_detalle(self, cliente_id):
        self.selected = cliente_id
        try:
            h = self.backend.historial_fiado(cliente_id)
        except (SinConexion, ApiError, ValueError) as exc:
            self.detalle.controls = [ft.Text(str(exc), color=self.c["danger"])]
            self._update()
            return
        c = h["cliente"]
        abonar = ft.FilledButton("Registrar abono", icon=ft.Icons.PAYMENTS,
                                 disabled=self.read_only or c["saldo"] <= 0,
                                 on_click=lambda e: self.open_abono_dialog(c))
        compras = [ft.Text(f'Venta {v["sale_id"]} · {fmt_fecha(v["fecha"])} · {fmt_money(v["total"])}'
                           + (" · anulada" if v["status"] == "anulada" else ""),
                           color=self.c["secondary"] if v["status"] == "anulada" else self.c["text"])
                   for v in h["compras"]]
        abonos = [ft.Text(f'{fmt_fecha(a["fecha"])} · {fmt_money(a["monto"])} · {a["medio"]}'
                          + (f' · {a["usuario"]}' if a.get("usuario") else ""), color=self.c["text"])
                  for a in h["abonos"]]
        devoluciones = [ft.Text(f'Venta {d["sale_id"]} · {fmt_fecha(d["fecha"])} · {fmt_money(d["monto"])}'
                                + (f' · rebaja deuda {fmt_money(d["monto_deuda"])}' if d["monto_deuda"] else ""),
                                color=self.c["text"])
                        for d in h.get("devoluciones", [])]
        self.detalle.controls = [
            ft.Text(c["nombre"], size=18, weight=ft.FontWeight.BOLD, color=self.c["text"]),
            ft.Text(f'Saldo: {fmt_money(c["saldo"])}', size=16, color=self.c["danger"], weight=ft.FontWeight.BOLD),
            *([ft.Text(f'Nota: {c["notas"]}', color=self.c["text"])] if c.get("notas") else []),
            abonar,
            ft.Text("Compras fiadas", weight=ft.FontWeight.BOLD, color=self.c["text"]),
            *(compras or [ft.Text("Sin compras.", color=self.c["secondary"])]),
            ft.Text("Abonos", weight=ft.FontWeight.BOLD, color=self.c["text"]),
            *(abonos or [ft.Text("Sin abonos.", color=self.c["secondary"])]),
            *([ft.Text("Devoluciones", weight=ft.FontWeight.BOLD, color=self.c["text"]), *devoluciones]
              if devoluciones else []),
        ]
        self._update()

    def open_abono_dialog(self, cliente):
        monto = ft.TextField(label="Monto", value=fmt_money(cliente["saldo"]), keyboard_type=ft.KeyboardType.NUMBER,
                             autofocus=True)
        medio = SelectorPagos(
            self.c, value="efectivo", columnas=2, ancho_tarjeta=152,
            opciones=[("efectivo", "Efectivo", "entra al turno", "efectivo",
                       ft.Icons.PAYMENTS),
                      ("tarjeta", "Tarjeta", "maquinita", "debito",
                       ft.Icons.POINT_OF_SALE)])
        error = ft.Text("", color=self.c["danger"])

        def guardar(e):
            try:
                self.backend.registrar_abono(cliente["id"], parse_money(monto.value) or 0, medio.value)
            except (ValueError, ApiError, core_licencia.SoloLecturaError, PermissionError) as exc:
                error.value = getattr(exc, "mensaje", None) or str(exc)
                self._update()
                return
            except SinConexion:
                error.value = "Sin conexión con la Caja 1: el abono no se registró."
                self._update()
                return
            dlg.open = False
            self.load_data()

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(f'Abono de {cliente["nombre"]}'),
            content=ft.Column([ft.Text(f'Deuda: {fmt_money(cliente["saldo"])}'), monto, medio, error],
                              tight=True, width=330),
            actions=[ft.TextButton("Cancelar", on_click=lambda e: (setattr(dlg, "open", False), self._update())),
                     ft.FilledButton("Registrar abono", on_click=guardar)],
        )
        self._page.overlay.append(dlg)
        dlg.open = True
        self._update()
