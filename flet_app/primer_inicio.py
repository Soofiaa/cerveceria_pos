"""Primer inicio: preguntar el tipo de negocio y aplicar su perfil.

Se muestra una vez, en instalación nueva, tras el login del admin y antes de
abrir turno. También se puede reabrir desde Configuración para cambiar el
perfil sin borrar productos ni ventas.
"""

import flet as ft

from core import config as core_config

DESCRIPCIONES = {
    "almacen": "Venta por mostrador, fiados e inventario activados, sin mesas.",
    "cerveceria": "Venta por mostrador y por peso, fiados e inventario, sin mesas.",
    "restoran": "Mesas activadas y la app parte en el salón, para dividir cuentas.",
    "otro": "Sin cambios: configuras todo a tu manera en Configuración.",
}


def abrir_dialogo_tipo_negocio(page, colors, on_done=None):
    """Diálogo modal con los tres perfiles. Al elegir, guarda y llama on_done(tipo)."""
    dlg = ft.AlertDialog(modal=True, bgcolor=colors["surface"])
    msg = ft.Text("", size=12, color=colors["danger"], visible=False)

    def elegir(tipo):
        def handler(e=None):
            try:
                cfg = core_config.aplicar_perfil_negocio(core_config.load_config(), tipo)
                core_config.save_config(cfg)
            except Exception as ex:  # solo lectura u otro rechazo: se muestra y no se cierra
                msg.value = str(getattr(ex, "mensaje", ex))
                msg.visible = True
                page.update()
                return
            dlg.open = False
            page.update()
            if on_done:
                on_done(tipo)
        return handler

    opciones = []
    for tipo, etiqueta in core_config.ETIQUETAS_NEGOCIO.items():
        opciones.append(ft.OutlinedButton(
            content=ft.Column([
                ft.Text(etiqueta, size=15, weight=ft.FontWeight.BOLD, color=colors["text"]),
                ft.Text(DESCRIPCIONES[tipo], size=12, color=colors["secondary"]),
            ], tight=True, spacing=2),
            width=460, height=64, on_click=elegir(tipo),
        ))
    dlg.title = ft.Text("¿Qué tipo de negocio es?", color=colors["text"])
    dlg.content = ft.Column(
        [ft.Text("Con esto Mi POS se configura solo para tu local. "
                 "Puedes cambiarlo después en Configuración.", size=13, color=colors["secondary"])]
        + opciones + [msg],
        tight=True, spacing=10, width=480,
    )
    dlg.actions = []
    page.overlay.append(dlg)
    dlg.open = True
    page.update()
    return dlg
