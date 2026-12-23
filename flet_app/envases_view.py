"""Mi POS - Envases retornables en la interfaz (Fase AS).

- EnvasesConfig: seccion de Configuracion (solo admin y solo en la Caja 1) para crear,
  editar y activar/desactivar tipos de envase. Usa core.envase_service directo: los tipos
  viven en la base de la Caja 1 y una caja cliente no los configura.
- texto_saldo: saldo de envases por tipo para Reportes (el negativo se ve como negativo).
Botones de 48 px de alto y sin depender de hover.
"""

import sqlite3

import flet as ft

from core import config as core_config
from core import envase_service as es
from core import licencia as core_licencia
from core.utils_format import fmt_money, parse_money

# Decision de Sofia (2026-12-22): envases escondidos de la pantalla y sin
# cobrar deposito, aunque un producto conserve una asignacion vieja. Los
# datos quedan guardados; "envases_enabled": true en config.json (y
# reiniciar) los vuelve a mostrar y cobrar: una sola llave para ambas cosas.
MOSTRAR_ENVASES = core_config.envases_enabled()

TOQUE = 48  # alto minimo de un objetivo de toque


def leer_deposito(txt):
    """'$1.500' -> 1500. Vacio, letras o 0 -> ValueError con el motivo."""
    n = parse_money(txt)
    if not n:
        raise ValueError("El depósito debe ser un número entero mayor que $0.")
    return n


def texto_saldo(fila):
    """'Botella 1L · cobrados 3 · devueltos 5 · fuera -2 · depósitos vigentes -$600'."""
    return (f"{fila['nombre']} · cobrados {fila['cobrados']} · devueltos {fila['devueltos']} · "
            f"fuera {fila['fuera']} · depósitos vigentes {fmt_money(fila['monto_vigente'])}")


class EnvasesConfig(ft.Column):
    """Tipos de envase con su deposito. Solo lectura de la licencia: se ven, no se cambian."""

    def __init__(self, page, colors):
        super().__init__(tight=True, spacing=6)
        self._page = page
        self.colors = colors
        self.lista = ft.Column(spacing=4, tight=True)
        self.msg = ft.Text("", size=12, visible=False)
        self.btn_agregar = ft.OutlinedButton("Agregar envase", icon=ft.Icons.ADD, height=TOQUE,
                                             on_click=lambda e: self.abrir_editor())
        self.controls = [
            ft.Text("ENVASES RETORNABLES", size=11, weight=ft.FontWeight.W_800, color=colors["secondary"]),
            ft.Text("Depósito que se cobra por botella o barril y se devuelve al traerlo. Sin envases activos "
                    "no aparece nada en el POS ni en Productos.", size=12, color=colors["secondary"]),
            self.lista, self.btn_agregar, self.msg,
        ]
        self.cargar()

    def _solo_lectura(self):
        return core_licencia.get_modo() == core_licencia.SOLO_LECTURA

    def cargar(self):
        ro = self._solo_lectura()
        self.btn_agregar.disabled = ro
        try:
            tipos = es.listar_tipos()
        except sqlite3.Error as exc:  # como los cupos de cajas: un error de lectura no rompe Configuracion
            self.lista.controls = [ft.Text(f"No se pudieron leer los envases: {exc}", size=13,
                                           color=self.colors["danger"])]
            return
        filas = []
        for t in tipos:
            estado = "activo" if t["activo"] else "inactivo"
            filas.append(ft.Row([
                ft.Text(f"{t['nombre']} · depósito {fmt_money(t['deposito'])} · {estado}", size=13, expand=True,
                        color=self.colors["text"] if t["activo"] else self.colors["secondary"]),
                ft.TextButton("Editar", height=TOQUE, disabled=ro, on_click=lambda e, t=t: self.abrir_editor(t)),
                ft.TextButton("Desactivar" if t["activo"] else "Activar", height=TOQUE, disabled=ro,
                              on_click=lambda e, t=t: self.cambiar_activo(t)),
            ]))
        self.lista.controls = filas or [ft.Text("No hay envases configurados.", size=13,
                                                color=self.colors["secondary"])]

    def _aviso(self, texto, ok):
        self.msg.value = texto
        self.msg.color = self.colors["primary"] if ok else self.colors["danger"]
        self.msg.visible = True
        self._page.update()

    def cambiar_activo(self, t):
        try:
            es.actualizar_tipo(t["id"], activo=not t["activo"])
        except (ValueError, PermissionError, core_licencia.SoloLecturaError) as exc:
            return self._aviso(getattr(exc, "mensaje", None) or str(exc), ok=False)
        self.cargar()
        self._aviso(f"«{t['nombre']}» {'desactivado' if t['activo'] else 'activado'}.", ok=True)

    def abrir_editor(self, t=None):
        nombre = ft.TextField(label="Nombre (ej: Botella 1L)", value=t["nombre"] if t else "", width=320)
        deposito = ft.TextField(label="Depósito", value=fmt_money(t["deposito"]) if t else "", width=200,
                                keyboard_type=ft.KeyboardType.NUMBER)
        error = ft.Text("", color=self.colors["danger"], size=13)
        dlg = ft.AlertDialog(modal=True, title=ft.Text("Editar envase" if t else "Nuevo envase"),
                             content=ft.Column([nombre, deposito, error], tight=True))

        def cerrar(e=None):
            dlg.open = False
            self._page.update()

        def guardar(e=None):
            try:
                monto = leer_deposito(deposito.value)
                if t:
                    es.actualizar_tipo(t["id"], deposito=monto, nombre=nombre.value)
                else:
                    es.crear_tipo(nombre.value, monto)
            except (ValueError, PermissionError, core_licencia.SoloLecturaError) as exc:
                error.value = getattr(exc, "mensaje", None) or str(exc)
                self._page.update()
                return
            cerrar()
            self.cargar()
            self._aviso("Envase guardado.", ok=True)

        dlg.actions = [ft.FilledButton("Guardar", height=TOQUE, on_click=guardar),
                       ft.TextButton("Cancelar", height=TOQUE, on_click=cerrar)]
        self._page.overlay.append(dlg)
        dlg.open = True
        self._page.update()
