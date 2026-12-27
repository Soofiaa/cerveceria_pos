"""Mi POS - «Acerca de Mi POS»: version de esta caja y de la Caja 1, version nueva y archivo de diagnostico (0.2.18).

La abre cualquiera, tambien antes de ingresar: cuando algo falla, quien esta en la caja no siempre es administrador.
"""
import asyncio
import os
import webbrowser

import flet as ft

from core import diagnostico, version
from flet_app import version_auto
from flet_app.api_client import ApiError, SinConexion


def abrir_carpeta(carpeta):
    try:
        os.startfile(carpeta)  # noqa: S606 - carpeta de datos de la app o elegida por la persona
    except (AttributeError, OSError):
        webbrowser.open("file://" + os.path.abspath(carpeta))


class BotonDiagnostico(ft.Column):
    """Prepara el archivo donde la persona elija y abre esa carpeta. No envia nada."""

    def __init__(self, page, colors, backend):
        self._page, self._backend, self._colors = page, backend, colors
        self.boton = ft.OutlinedButton("Enviar diagnóstico", icon=ft.Icons.TROUBLESHOOT, height=48,
                                       on_click=self._guardar)
        self.msg = ft.Text("", size=12.5, visible=False)
        super().__init__([self.boton, self.msg], tight=True, spacing=6)

    def _decir(self, texto, error=False):
        self.msg.value, self.msg.visible = texto, bool(texto)
        self.msg.color = self._colors["danger"] if error else self._colors["text"]
        self._page.update()

    async def _guardar(self, e=None):
        self._decir("")
        try:
            ruta = await ft.FilePicker().save_file(
                dialog_title="Guardar diagnóstico", file_name=diagnostico.nombre_archivo(),
                file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=["txt"])
            if not ruta:
                return
            self.boton.disabled = True
            self._decir("Preparando el archivo…")
            # En otro hilo: revisar una base grande toma unos segundos y no puede congelar la venta.
            ruta = await asyncio.to_thread(diagnostico.guardar, self._backend, ruta)
        except Exception as exc:  # noqa: BLE001 - justo cuando algo anda mal, esto tiene que explicarse solo
            self._decir(f"No se pudo guardar el archivo aquí ({type(exc).__name__}). Prueba con otra carpeta.", True)
            return
        finally:
            self.boton.disabled = False
        self._decir(f"Listo: {os.path.basename(ruta)}. Adjúntalo por WhatsApp o correo a soporte.")
        abrir_carpeta(os.path.dirname(ruta))


def _estado_version(backend):
    """(texto, si hay que fijarse)."""
    if not backend.is_remote:
        return "Esta es la Caja 1.", False
    try:
        cfg = backend.config()
    except (SinConexion, ApiError):
        return "No se pudo preguntar la versión de la Caja 1.", False
    otra = cfg.get("version")
    if otra == version.VERSION:
        return "La Caja 1 tiene la misma versión.", False
    tiene = f"la {otra}" if version.numero(otra) else "una versión anterior"
    return (f"La Caja 1 tiene {tiene}. Todas las cajas deben tener la misma versión: actualiza primero la Caja 1 "
            "y después las demás."), True


def abrir(page, colors, backend, al_cerrar=None):
    texto_caja, atencion = _estado_version(backend)
    nueva = version_auto.nueva()

    def cerrar(e=None):
        dlg.open = False
        page.update()
        if al_cerrar is not None:
            al_cerrar()

    def al_soltar(e=None):
        if dlg in page.overlay:
            page.overlay.remove(dlg)
        page.update()

    filas = [ft.Text(f"Versión {version.VERSION}", size=20, weight=ft.FontWeight.BOLD, color=colors["text"]),
             ft.Text(texto_caja, size=13, color=colors["danger"] if atencion else colors["secondary"])]
    if nueva:
        filas.append(ft.Row([
            ft.Text(f"Hay una versión nueva: {nueva}. Mi POS revisa si hay una versión nueva solo al "
                    "abrir el programa. Un administrador la instala desde la franja "
                    "«Actualizar ahora» del POS; Mi POS se cierra y vuelve a abrir actualizado.",
                    size=13, color=colors["text"], expand=True),
            ft.TextButton("Ver descarga", icon=ft.Icons.OPEN_IN_NEW, height=48,
                          on_click=lambda e: webbrowser.open(version.enlace(nueva)))]))
    filas += [
        ft.Divider(),
        ft.Text("¿Algo no funciona? Guarda este archivo y mándaselo a soporte por WhatsApp o correo. Lleva la versión, el "
                "estado de esta caja y el registro de errores. No lleva PIN, claves, ventas, productos ni clientes.",
                size=13, color=colors["secondary"]),
        BotonDiagnostico(page, colors, backend),
    ]
    dlg = ft.AlertDialog(modal=True, title=ft.Text("Acerca de Mi POS", color=colors["text"]), bgcolor=colors["surface"],
                         content=ft.Column(filas, tight=True, spacing=10, width=420),
                         actions=[ft.TextButton("Cerrar", height=48, on_click=cerrar)], on_dismiss=al_soltar)
    page.overlay.append(dlg)
    dlg.open = True
    page.update()
