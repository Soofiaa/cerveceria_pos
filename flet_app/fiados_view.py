"""Mi POS - Apartado Clientes.

Un solo lugar para clientes: buscador, ficha con nota/deuda, historial de
fiados y abonos, últimas compras asociadas y abono. Reemplaza la antigua
pestaña Fiados y la tarjetita de cliente bajo Cobrar: en la venta solo queda
elegir/crear/quitar cliente. Los datos vienen del backend: base local en la
Caja 1, API en una caja cliente.
"""

import flet as ft

from core import licencia as core_licencia
from core.utils_format import fmt_fecha, fmt_money, parse_money
from flet_app.api_client import ApiError, SinConexion
from flet_app.pagos_view import SelectorPagos

MEDIOS = {"efectivo": "Efectivo", "credito": "Crédito", "debito": "Débito",
          "transferencia": "Transferencia", "fiado": "Fiado", "mixto": "Mixto"}


class ClientesView(ft.Column):
    def __init__(self, page, colors, backend, fiados_enabled=None, on_usar_cliente=None,
                 oculto=False):
        super().__init__(expand=True, spacing=12)
        self._page, self.c, self.backend = page, colors, backend
        self._fiados_enabled = fiados_enabled or (lambda: True)
        self._on_usar_cliente = on_usar_cliente
        self.read_only = False
        self.oculto = bool(oculto)  # ojito de privacidad, por sesión
        self.selected = None  # id del cliente en la ficha

        self.search = ft.TextField(
            label="Buscar por nombre, teléfono o nota", prefix_icon=ft.Icons.SEARCH,
            dense=True, width=340, on_change=lambda e: self.load_data(),
        )
        self.nuevo_btn = ft.FilledButton("Nuevo cliente", icon=ft.Icons.PERSON_ADD,
                                         on_click=lambda e: self.open_cliente_form())
        self.ojo_btn = ft.IconButton(
            ft.Icons.VISIBILITY if self.oculto else ft.Icons.VISIBILITY_OFF,
            tooltip="Mostrar clientes" if self.oculto else "Ocultar clientes",
            on_click=lambda e: self.toggle_oculto())
        self.lista = ft.ListView(expand=True, spacing=4)
        self.detalle = ft.Column(expand=True, spacing=8, scroll=ft.ScrollMode.AUTO,
                                 controls=[ft.Text("Elige un cliente para ver su ficha.",
                                                   color=colors["secondary"])])
        self.msg = ft.Text("", color=colors["danger"])
        self.controls = [
            ft.Row([ft.Text("Clientes", size=22, weight=ft.FontWeight.BOLD, color=colors["text"]),
                    ft.Container(expand=True), self.search, self.ojo_btn, self.nuevo_btn],
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            self.msg,
            ft.Row([ft.Container(self.lista, width=340), ft.VerticalDivider(width=1), self.detalle],
                   expand=True, vertical_alignment=ft.CrossAxisAlignment.START),
        ]

    def set_read_only(self, value):
        self.read_only = bool(value)
        self.nuevo_btn.disabled = self.read_only
        if self.selected is not None:
            self.show_detalle(self.selected)

    def _update(self):
        try:
            self._page.update()
        except Exception:
            pass  # vista aun no montada

    def toggle_oculto(self):
        self.oculto = not self.oculto
        self.ojo_btn.icon = ft.Icons.VISIBILITY if self.oculto else ft.Icons.VISIBILITY_OFF
        self.ojo_btn.tooltip = "Mostrar clientes" if self.oculto else "Ocultar clientes"
        self.load_data()

    # ---------- lista ----------
    def load_data(self, e=None):
        self.msg.value = ""
        try:
            clientes = self.backend.list_clientes_fiado(self.search.value or "")
        except (SinConexion, ApiError) as exc:
            self.msg.value = f"No se pudieron cargar los clientes: {exc}"
            clientes = []
        self.lista.controls = [self._fila(c) for c in clientes] or [
            ft.Text("No hay clientes. Crea uno con «Nuevo cliente».", color=self.c["secondary"])]
        if self.selected is not None:
            self.show_detalle(self.selected)
        self._update()

    def _pastilla_deuda(self, saldo):
        return ft.Container(
            content=ft.Text(f"Debe {fmt_money(saldo)}", color="#ffffff", size=12,
                            weight=ft.FontWeight.W_800),
            bgcolor="#c0392b", border_radius=999,
            padding=ft.Padding.symmetric(horizontal=9, vertical=3))

    def _pastilla_sin_deuda(self):
        return ft.Container(
            content=ft.Text("Sin deuda", color="#22734a", size=11.5,
                            weight=ft.FontWeight.W_700),
            bgcolor="#e2f4e8", border_radius=999,
            padding=ft.Padding.symmetric(horizontal=8, vertical=2))

    def _fila(self, c):
        if self.oculto:
            # Máscara real: ningún dato sensible queda en los controles.
            return ft.ListTile(
                title=ft.Text("Cliente oculto", color=self.c["text"], weight=ft.FontWeight.W_600),
                subtitle=ft.Text("••••••", color=self.c["secondary"]),
                trailing=ft.Text("••••", color=self.c["secondary"]),
                data=c["id"], on_click=lambda e, cid=c["id"]: self.show_detalle(cid),
            )
        saldo = int(c.get("saldo") or 0)
        muestra_deuda = self._fiados_enabled() or saldo > 0
        debe = saldo > 0
        return ft.ListTile(
            title=ft.Text(c["nombre"], color=self.c["text"], weight=ft.FontWeight.W_600),
            subtitle=ft.Text(" · ".join(x for x in [c.get("telefono"),
                             (c.get("notas") or "")[:60]] if x), color=self.c["secondary"]),
            leading=(ft.Container(width=4, height=42, bgcolor="#c0392b", border_radius=2)
                     if debe else None),
            bgcolor="#fdecea" if debe else None,
            trailing=(self._pastilla_deuda(saldo) if debe else
                      self._pastilla_sin_deuda() if muestra_deuda else None),
            data=c["id"],
            on_click=lambda e, cid=c["id"]: self.show_detalle(cid),
        )

    # ---------- ficha ----------
    def show_detalle(self, cliente_id):
        self.selected = cliente_id
        try:
            h = self.backend.historial_fiado(cliente_id)
        except (SinConexion, ApiError, ValueError) as exc:
            self.detalle.controls = [ft.Text(str(exc), color=self.c["danger"])]
            self._update()
            return
        c = h["cliente"]
        if self.oculto:
            self.detalle.controls = [
                ft.Text("Cliente oculto", size=18, weight=ft.FontWeight.BOLD, color=self.c["text"]),
                ft.Text("••••••", color=self.c["secondary"]),
                ft.Text("Toca el ojito para mostrar los datos.", color=self.c["secondary"]),
            ]
            self._update()
            return
        saldo = int(c.get("saldo") or 0)
        fiados_on = bool(self._fiados_enabled())
        muestra_deuda = fiados_on or saldo > 0
        ventas = h.get("ventas") or []
        cabecera = [ft.Text(c["nombre"], size=18, weight=ft.FontWeight.BOLD, color=self.c["text"])]
        if saldo > 0:
            cabecera.append(self._pastilla_deuda(saldo))
        elif muestra_deuda:
            cabecera.append(self._pastilla_sin_deuda())
        controles = [ft.Row(cabecera, spacing=10,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER)]
        if c.get("telefono"):
            controles.append(ft.Text(c["telefono"], color=self.c["secondary"]))
        if c.get("notas"):
            controles.append(ft.Text(f'Nota: {c["notas"]}', color=self.c["text"]))
        if ventas:
            ultima = ventas[0]
            controles.append(ft.Text(
                f'Última compra: {fmt_fecha(ultima["fecha"])} · {len(ventas)} compra(s) asociada(s)',
                color=self.c["secondary"]))
        acciones = [
            ft.FilledButton("Usar en el ticket actual", icon=ft.Icons.POINT_OF_SALE,
                            disabled=self.read_only,
                            on_click=lambda e: self._usar_en_ticket(c["id"])),
            ft.OutlinedButton("Editar", icon=ft.Icons.EDIT, disabled=self.read_only,
                              on_click=lambda e: self.open_cliente_form(c)),
        ]
        if saldo > 0:
            # Abonos siempre permitidos, incluso con fiados apagados.
            acciones.append(ft.FilledButton(
                "Registrar abono", icon=ft.Icons.PAYMENTS, disabled=self.read_only,
                on_click=lambda e: self.open_abono_dialog(c)))
        controles.append(ft.Row(acciones, spacing=8, wrap=True))

        controles.append(ft.Text("Últimas compras", weight=ft.FontWeight.BOLD, color=self.c["text"]))
        controles += [ft.Text(
            f'Venta {v["sale_id"]} · {fmt_fecha(v["fecha"])} · {fmt_money(v["total"])} · '
            f'{MEDIOS.get(v.get("pay_method"), v.get("pay_method") or "")}'
            + (" · anulada" if v["status"] == "anulada" else ""),
            color=self.c["secondary"] if v["status"] == "anulada" else self.c["text"])
            for v in ventas] or [ft.Text("Sin compras asociadas.", color=self.c["secondary"])]

        if fiados_on or saldo > 0 or h.get("abonos"):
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
            controles += [
                ft.Text("Compras fiadas", weight=ft.FontWeight.BOLD, color=self.c["text"]),
                *(compras or [ft.Text("Sin compras fiadas.", color=self.c["secondary"])]),
                ft.Text("Abonos", weight=ft.FontWeight.BOLD, color=self.c["text"]),
                *(abonos or [ft.Text("Sin abonos.", color=self.c["secondary"])]),
            ]
            if devoluciones:
                controles += [ft.Text("Devoluciones", weight=ft.FontWeight.BOLD, color=self.c["text"]),
                              *devoluciones]
        self.detalle.controls = controles
        self._update()

    def _usar_en_ticket(self, cliente_id):
        if self._on_usar_cliente is not None:
            self._on_usar_cliente(cliente_id)

    # ---------- crear / editar ----------
    def open_cliente_form(self, cliente=None):
        if self.read_only:
            return
        cliente = cliente or {}
        nombre = ft.TextField(label="Nombre *", value=cliente.get("nombre") or "", autofocus=True)
        telefono = ft.TextField(label="Teléfono (opcional)", value=cliente.get("telefono") or "",
                                keyboard_type=ft.KeyboardType.PHONE)
        notas = ft.TextField(label="Nota (preferencias, alergias, dirección…)",
                             value=cliente.get("notas") or "", multiline=True,
                             min_lines=2, max_lines=4,
                             helper="Nota operativa visible para el equipo: no pongas datos sensibles.")
        error = ft.Text("", color=self.c["danger"])

        def guardar(e):
            try:
                if cliente.get("id"):
                    self.backend.update_cliente_fiado(cliente["id"], nombre.value,
                                                      telefono.value, notas.value)
                    self.selected = cliente["id"]
                else:
                    self.selected = self.backend.create_cliente_fiado(
                        nombre.value, telefono.value, notas.value)
            except (ValueError, ApiError, core_licencia.SoloLecturaError, PermissionError) as exc:
                error.value = getattr(exc, "mensaje", None) or str(exc)
                self._update()
                return
            except SinConexion:
                error.value = "Sin conexión con la Caja 1: el cliente no se guardó."
                self._update()
                return
            dlg.open = False
            self.load_data()

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Editar cliente" if cliente.get("id") else "Nuevo cliente"),
            content=ft.Column([nombre, telefono, notas, error], tight=True, width=380),
            actions=[ft.TextButton("Cancelar", on_click=lambda e: (setattr(dlg, "open", False), self._update())),
                     ft.FilledButton("Guardar", on_click=guardar)],
        )
        self._page.overlay.append(dlg)
        dlg.open = True
        self._update()

    # ---------- abono ----------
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


# Nombre anterior, por si algo lo importa.
FiadosView = ClientesView
