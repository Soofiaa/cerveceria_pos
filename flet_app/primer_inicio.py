"""Primer inicio: elegir Modo local o Modo restorán y aplicar su perfil.

Se muestra una vez, en instalación nueva, tras el login del admin y antes de
abrir turno. Después se puede cambiar en Configuración → Negocio, sin borrar
productos ni ventas.
"""

import flet as ft

from core import config as core_config


def abrir_dialogo_tipo_negocio(page, colors, on_done=None):
    """Diálogo modal con los dos modos. Al elegir, guarda y llama on_done(modo)."""
    dlg = ft.AlertDialog(modal=True, bgcolor=colors["surface"])
    msg = ft.Text("", size=12, color=colors["danger"], visible=False)

    def elegir(modo):
        def handler(e=None):
            try:
                cfg = core_config.aplicar_modo(core_config.load_config(), modo)
                core_config.save_config(cfg)
            except Exception as ex:  # solo lectura u otro rechazo: se muestra y no se cierra
                msg.value = str(getattr(ex, "mensaje", ex))
                msg.visible = True
                page.update()
                return
            dlg.open = False
            page.update()
            if on_done:
                on_done(modo)
        return handler

    opciones = []
    for modo, datos in core_config.MODOS.items():
        opciones.append(ft.OutlinedButton(
            content=ft.Column([
                ft.Text(datos["etiqueta"], size=16, weight=ft.FontWeight.BOLD, color=colors["text"]),
                ft.Text(datos["descripcion"], size=12, color=colors["secondary"]),
            ], tight=True, spacing=2),
            width=460, height=72, on_click=elegir(modo),
        ))
    dlg.title = ft.Text("Modo de trabajo", color=colors["text"])
    dlg.content = ft.Column(
        [ft.Text("Con esto Mi POS se configura solo para tu local. "
                 "Se puede cambiar cuando quieras en Configuración → Negocio, "
                 "y no borra productos ni ventas.", size=13, color=colors["secondary"])]
        + opciones + [msg],
        tight=True, spacing=10, width=480,
    )
    dlg.actions = []
    page.overlay.append(dlg)
    dlg.open = True
    page.update()
    return dlg
