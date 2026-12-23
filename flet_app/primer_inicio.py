"""Primer inicio: elegir Modo local o Modo restorán y aplicar su perfil.

Se pregunta al admin en cada ingreso hasta que el modo quede elegido (no
solo en la instalación nueva): si la primera vez no había licencia, la app
parte en solo lectura y elegir modo no se puede guardar, así que el diálogo
siempre trae salida —cargar la licencia o dejarlo para después— y vuelve a
preguntar cuando ya se pueda guardar. Después se puede cambiar en
Configuración → Negocio, sin borrar productos ni ventas.
"""

import flet as ft

from core import config as core_config
from core import licencia as core_licencia


def abrir_dialogo_tipo_negocio(page, colors, on_done=None, on_cargar_licencia=None,
                               on_saltar=None, solo_lectura=None):
    """Diálogo modal con los dos modos y salida siempre.

    Al elegir y guardar llama on_done(modo, cfg). En solo lectura elegir no
    revienta ni atrapa: avisa que primero va la licencia y deja las salidas
    a la vista. "Cargar licencia" llama on_cargar_licencia() y "Dejar para
    después" on_saltar(); en ambos casos el modo queda pendiente."""
    if solo_lectura is None:
        solo_lectura = core_licencia.solo_lectura()
    dlg = ft.AlertDialog(modal=True, bgcolor=colors["surface"])
    msg = ft.Text("", size=12, color=colors["danger"], visible=False)

    def cerrar():
        dlg.open = False
        page.update()

    def elegir(modo):
        def handler(e=None):
            if solo_lectura:
                msg.value = ("Sin licencia vigente la app está en solo lectura y el modo "
                             "no se puede guardar todavía. Carga la licencia o déjalo "
                             "para después: te lo vuelvo a preguntar.")
                msg.visible = True
                page.update()
                return
            try:
                cfg = core_config.aplicar_modo(core_config.load_config(), modo)
                core_config.save_config(cfg)
            except Exception as ex:  # rechazo inesperado: se muestra y no se cierra
                msg.value = str(getattr(ex, "mensaje", ex))
                msg.visible = True
                page.update()
                return
            cerrar()
            if on_done:
                on_done(modo, cfg)
        return handler

    def cargar_licencia(e=None):
        cerrar()
        if on_cargar_licencia:
            on_cargar_licencia()

    def saltar(e=None):
        cerrar()
        if on_saltar:
            on_saltar()

    opciones = []
    for modo, datos in core_config.MODOS.items():
        opciones.append(ft.OutlinedButton(
            content=ft.Column([
                ft.Text(datos["etiqueta"], size=16, weight=ft.FontWeight.BOLD, color=colors["text"]),
                ft.Text(datos["descripcion"], size=12, color=colors["secondary"]),
            ], tight=True, spacing=2),
            width=460, height=72, on_click=elegir(modo),
        ))
    aviso = ft.Text(
        "Todavía no hay una licencia vigente: la app está en solo lectura. "
        "Puedes cargar la licencia ahora y elegir el modo al tiro, o dejarlo "
        "para después y te lo vuelvo a preguntar.",
        size=13, color=colors["danger"], visible=bool(solo_lectura))
    dlg.title = ft.Text("Modo de trabajo", color=colors["text"])
    dlg.content = ft.Column(
        [ft.Text("Con esto Mi POS se configura solo para tu local. "
                 "Se puede cambiar cuando quieras en Configuración → Negocio, "
                 "y no borra productos ni ventas.", size=13, color=colors["secondary"]),
         aviso]
        + opciones + [msg],
        tight=True, spacing=10, width=480,
    )
    dlg.actions = [
        ft.TextButton("Dejar para después", on_click=saltar),
        ft.FilledButton("Cargar licencia", on_click=cargar_licencia),
    ]
    page.overlay.append(dlg)
    dlg.open = True
    page.update()
    return dlg
