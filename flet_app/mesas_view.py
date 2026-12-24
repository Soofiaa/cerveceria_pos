"""Mi POS - Pagina Mesas (Fase AK): listado y diagrama del local.

Listado a la izquierda y diagrama a la derecha, ambos armados con UNA sola
lectura de tables_state (nunca muestran totales distintos). Elegir una mesa
en cualquiera de los dos abre su cuenta en el POS (ticket_for_table).
Mostrador va en el listado y fijo bajo el diagrama.

El editor del diagrama (arrastrar con ajuste a grilla, forma y tamano) es
solo para admin en la Caja 1; guarda con Guardar y al salir sin guardar se
descarta. Las posiciones son relativas (0..1000 por eje), no pixeles.
"""

from datetime import date, datetime

import flet as ft

from core import config as core_config
from core import session as core_session
from core.utils_format import fmt_fecha, fmt_money
from flet_app.api_client import ApiError, SinConexion

ANCHO, ALTO = 640, 400                  # salon dibujado, en pixeles
LADO = {"chico": 80, "grande": 112}     # lado de la mesa (>= 48 px para tocar)
ALTO_FILA = 56


def hace_cuanto(created_at):
    """'hace N min' (o 'hace N h'); si es de otro dia, la fecha dd-mm-aaaa."""
    try:
        d = datetime.strptime(str(created_at)[:19], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return ""
    if d.date() != date.today():
        return fmt_fecha(created_at)
    mins = max(0, int((datetime.now() - d).total_seconds() // 60))
    return f"hace {mins} min" if mins < 60 else f"hace {mins // 60} h"


def a_pixeles(valor, lado, total):
    return round(valor / 1000 * (total - lado))


def a_relativo(px, lado, total):
    """Pixeles -> 0..1000 ajustado a la grilla del diagrama."""
    v = px / (total - lado) * 1000
    v = round(v / core_config.PASO_GRILLA) * core_config.PASO_GRILLA
    return int(min(1000, max(0, v)))


def mesa_ocupada(m):
    """Con algo en su ticket. Tocar una mesa y salir no la ocupa (una Caja 1 anterior no manda `vacia`)."""
    return m["ticket_id"] is not None and not m.get("vacia")


class MesasView(ft.Column):
    def __init__(self, page, colors, backend, on_open):
        super().__init__(expand=True, spacing=10)
        self._page, self.c, self.backend, self.on_open = page, colors, backend, on_open
        self.read_only = False
        self.current_id = None
        self.estado, self.layout = [], {}
        self.editando, self.borrador, self.sel = False, {}, None

        self.msg = ft.Text("", color=colors["danger"])
        self.lista = ft.ListView(spacing=6, expand=True)
        self.salon = ft.Stack(width=ANCHO, height=ALTO)
        self.mostrador = ft.Container(width=ANCHO, height=ALTO_FILA)
        self.btn_editar = ft.OutlinedButton("Editar diagrama", icon=ft.Icons.EDIT_OUTLINED,
                                            on_click=lambda e: self.editar(), height=48)
        self.forma = ft.SegmentedButton(
            segments=[ft.Segment("cuadrada", label="Cuadrada"), ft.Segment("redonda", label="Redonda")],
            selected=["cuadrada"], on_change=lambda e: self._cambiar("forma", e.control.selected))
        self.tam = ft.SegmentedButton(
            segments=[ft.Segment("chico", label="Chica"), ft.Segment("grande", label="Grande")],
            selected=["chico"], on_change=lambda e: self._cambiar("tam", e.control.selected))
        self.btn_guardar = ft.FilledButton("Guardar", icon=ft.Icons.SAVE, on_click=lambda e: self.guardar(),
                                           height=48, style=ft.ButtonStyle(bgcolor=colors["primary"],
                                                                           color=colors["primary_text"]))
        self.btn_descartar = ft.TextButton("Descartar", on_click=lambda e: self.descartar(), height=48)
        self.ayuda = ft.Text("Arrastra cada mesa. Toca una para cambiar su forma y tamaño.",
                             size=12, color=colors["secondary"])
        self.editor_bar = ft.Row([self.forma, self.tam, ft.Container(expand=True),
                                  self.btn_descartar, self.btn_guardar], visible=False, wrap=True)
        self.controls = [
            ft.Row([ft.Text("Mesas", size=22, weight=ft.FontWeight.BOLD, color=colors["text"]), self.btn_editar],
                   alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            self.msg,
            self.editor_bar,
            ft.Row([
                ft.Container(self.lista, width=300),
                ft.VerticalDivider(width=1),
                ft.Column([ft.Container(self.salon, bgcolor=colors.get("background"),
                                        border=ft.Border.all(1, colors["border"]), border_radius=12),
                           self.mostrador, self.ayuda], spacing=8, scroll=ft.ScrollMode.AUTO),
            ], expand=True, vertical_alignment=ft.CrossAxisAlignment.START),
        ]

    def set_read_only(self, value):
        self.read_only = bool(value)

    def puede_editar(self):
        """Solo admin en la Caja 1 (una caja cliente ve el diagrama de la Caja 1 sin editarlo)."""
        return not self.backend.is_remote and core_session.es_admin()

    def _update(self):
        try:
            self._page.update()
        except Exception:
            pass  # vista aun no montada

    # ---------- datos ----------
    def load_data(self, current_id=None):
        """Una sola lectura de tables_state para listado y diagrama. Recargar descarta lo no guardado."""
        self.current_id = current_id
        self.editando, self.borrador, self.sel = False, {}, None
        self.msg.value = ""
        try:
            cfg = self.backend.config() if self.backend.is_remote else core_config.load_config()
            self.layout = core_config.get_mesas_layout(cfg)
            self.estado = self.backend.tables_state()
        except (SinConexion, ApiError) as exc:
            self.msg.value = f"No se pudieron cargar las mesas: {exc}"
            self.estado = []
        self.render()

    def render(self):
        self.btn_editar.visible = self.puede_editar() and not self.editando
        self.btn_editar.disabled = self.read_only
        self.editor_bar.visible = self.ayuda.visible = self.editando
        self.lista.controls = [self._fila(m) for m in self.estado]
        layout = self.borrador if self.editando else self.layout
        self.salon.controls = [self._mesa(m, layout[m["name"]]) for m in self.estado if m["name"] in layout]
        most = next((m for m in self.estado if m["name"] == core_config.MOSTRADOR), None)
        self.mostrador.visible = most is not None
        if most:
            self._pintar(self.mostrador, most, core_config.MOSTRADOR, [
                ft.Text(core_config.MOSTRADOR, weight=ft.FontWeight.BOLD, color=self.c["text"]),
                *self._detalle(most, 13)], fila=True)
        self._update()

    def _pintar(self, ctrl, m, nombre, contenido, fila=False):
        ocupada = mesa_ocupada(m)
        actual = m["ticket_id"] is not None and m["ticket_id"] == self.current_id
        ctrl.content = (ft.Row(contenido, spacing=10) if fila else
                        ft.Column(contenido, spacing=0, tight=True,
                                  horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                                  alignment=ft.MainAxisAlignment.CENTER))
        ctrl.bgcolor = self.c["surface2"] if ocupada else self.c["surface"]
        ctrl.border = ft.Border.all(3 if actual else 1, self.c["primary"] if (ocupada or actual) else self.c["border"])
        ctrl.padding = ft.Padding.symmetric(horizontal=12 if fila else 4, vertical=4)
        ctrl.alignment = ft.Alignment.CENTER_LEFT if fila else ft.Alignment.CENTER
        ctrl.data = nombre
        if not self.editando:
            ctrl.on_click = self._abrir(nombre)
            ctrl.ink = True
        return ctrl

    def _abrir(self, nombre):
        # async def de verdad: Flet solo espera handlers que son corrutinas (no lambdas que devuelven una).
        async def handler(e):
            res = self.on_open(nombre)
            if hasattr(res, "__await__"):
                await res
        return handler

    def _detalle(self, m, size):
        if not mesa_ocupada(m):
            return [ft.Text("Libre", color=self.c["secondary"], size=size - 1)]
        return [ft.Text(fmt_money(m["total"]), color=self.c["primary"], weight=ft.FontWeight.W_700, size=size),
                ft.Text(hace_cuanto(m["created_at"]), color=self.c["secondary"], size=size - 2)]

    def _fila(self, m):
        return self._pintar(ft.Container(height=ALTO_FILA, border_radius=10), m, m["name"], [
            ft.Text(m["name"], weight=ft.FontWeight.BOLD, color=self.c["text"], expand=True),
            *self._detalle(m, 14)], fila=True)

    def _mesa(self, m, p):
        lado = LADO[p["tam"]]
        caja = ft.Container(width=lado, height=lado,
                            shape=ft.BoxShape.CIRCLE if p["forma"] == "redonda" else ft.BoxShape.RECTANGLE,
                            border_radius=None if p["forma"] == "redonda" else 10)
        self._pintar(caja, m, m["name"], [
            ft.Text(m["name"], weight=ft.FontWeight.BOLD, color=self.c["text"], size=13, no_wrap=True),
            *self._detalle(m, 12)])
        if self.editando and m["name"] == self.sel:
            caja.border = ft.Border.all(3, self.c["danger"])
        left, top = a_pixeles(p["x"], lado, ANCHO), a_pixeles(p["y"], lado, ALTO)
        if not self.editando:
            caja.left, caja.top = left, top
            return caja
        return ft.GestureDetector(content=caja, left=left, top=top, data=m["name"],
                                  mouse_cursor=ft.MouseCursor.MOVE,
                                  on_tap=lambda e, n=m["name"]: self.seleccionar(n),
                                  on_pan_update=self._arrastrar, on_pan_end=self._soltar)

    # ---------- editor ----------
    def editar(self):
        if not self.puede_editar() or self.read_only:
            return
        self.editando, self.sel, self.msg.value = True, None, ""
        self.borrador = {n: dict(p) for n, p in self.layout.items()}
        self.render()

    def descartar(self):
        self.editando, self.borrador, self.sel = False, {}, None
        self.render()

    def seleccionar(self, nombre):
        self.sel = nombre
        self.forma.selected = [self.borrador[nombre]["forma"]]
        self.tam.selected = [self.borrador[nombre]["tam"]]
        self.render()

    def _cambiar(self, clave, seleccion):
        if self.sel and seleccion:
            self.borrador[self.sel][clave] = seleccion[0]
            self.render()

    def _arrastrar(self, e):
        g = e.control
        lado = LADO[self.borrador[g.data]["tam"]]
        g.left = min(ANCHO - lado, max(0, g.left + e.local_delta.x))
        g.top = min(ALTO - lado, max(0, g.top + e.local_delta.y))
        self._update()

    def _soltar(self, e):
        g = e.control
        p = self.borrador[g.data]
        lado = LADO[p["tam"]]
        p["x"], p["y"] = a_relativo(g.left, lado, ANCHO), a_relativo(g.top, lado, ALTO)
        self.render()

    def guardar(self):
        try:
            core_config.guardar_mesas_layout(self.borrador)
        except (ValueError, TypeError, PermissionError) as exc:
            self.msg.value = getattr(exc, "mensaje", None) or str(exc)
            self.msg.color = self.c["danger"]
            self._update()
            return
        self.layout = core_config.get_mesas_layout(core_config.load_config())
        self.editando, self.borrador, self.sel = False, {}, None
        self.msg.value, self.msg.color = "Diagrama guardado.", self.c["primary"]
        self.render()
