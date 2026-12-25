"""Mi POS - Configuracion › Respaldos: carpeta externa y registro de errores (0.2.16)."""

import os
import webbrowser

import flet as ft

from core import registro_errores
from core import respaldo_externo as externo
from flet_app import respaldo_auto

_HORAS = {0: "No copiar por horas", 1: "Cada hora", 2: "Cada 2 horas", 4: "Cada 4 horas", 8: "Cada 8 horas",
          24: "Una vez al día"}


def _titulo(texto, colors):
    return ft.Text(texto.upper(), size=11, weight=ft.FontWeight.W_800, color=colors["secondary"])


class RespaldoExternoBox(ft.Column):
    """Cada cambio se guarda al tiro: no pasa por el boton Guardar de Configuracion."""

    def __init__(self, page, colors, on_cambio=lambda: None):
        super().__init__(tight=True, spacing=8)
        self._page, self.colors, self._on_cambio = page, colors, on_cambio
        self.picker = ft.FilePicker()
        self.carpeta = ft.Text("", size=14, weight=ft.FontWeight.W_600, color=colors["text"], selectable=True)
        self.estado = ft.Text("", size=13, color=colors["text"])
        self.msg = ft.Text("", size=13, visible=False)
        self.btn_elegir = ft.OutlinedButton("Elegir carpeta", icon=ft.Icons.FOLDER_OPEN, height=48,
                                            on_click=self._elegir)
        self.btn_ahora = ft.FilledButton("Respaldar ahora", icon=ft.Icons.SAVE, height=48, on_click=self._ahora)
        self.btn_quitar = ft.TextButton("Dejar de usarla", height=48, on_click=lambda e: self.guardar(carpeta=""))
        self.sw_turno = ft.Switch(label="Copiar al cerrar cada turno",
                                  label_text_style=ft.TextStyle(color=colors["text"]),
                                  on_change=lambda e: self.guardar())
        self.dd_horas = ft.Dropdown(label="Además, mientras Mi POS está abierto", width=320, color=colors["text"],
                                    options=[ft.DropdownOption(key=str(h), text=_HORAS[h]) for h in externo.HORAS],
                                    on_select=lambda e: self.guardar())
        self.dd_copias = ft.Dropdown(label="Copias que se guardan", width=220, color=colors["text"],
                                     options=[ft.DropdownOption(key=str(n), text=f"Las últimas {n}")
                                              for n in externo.COPIAS],
                                     on_select=lambda e: self.guardar())
        self.opciones = ft.Column([self.sw_turno, ft.Row([self.dd_horas, self.dd_copias], spacing=12, wrap=True)],
                                  tight=True, spacing=8)
        self.controls = [
            _titulo("Respaldo externo", colors),
            ft.Text("Una copia fuera de este computador, por si se daña o se pierde. Elige un pendrive o la carpeta de "
                    "Google Drive u OneDrive de este equipo; Mi POS solo copia ahí, no sube nada a internet.",
                    size=12.5, color=colors["secondary"]),
            self.carpeta,
            ft.Row([self.btn_elegir, self.btn_ahora, self.btn_quitar], spacing=8, wrap=True),
            self.opciones, self.estado, self.msg,
            ft.Text("La copia lleva todo: ventas, clientes, usuarios, licencia y claves del local. Guárdala donde solo "
                    "entre gente de confianza.", size=12.5, color=colors["secondary"]),
        ]
        self.pintar()

    def pintar(self):
        a, e = externo.ajustes(), externo.estado()
        hay = bool(a["carpeta"])
        self.carpeta.value = a["carpeta"] or "Todavía no hay una carpeta elegida."
        self.btn_elegir.content = "Cambiar carpeta" if hay else "Elegir carpeta"
        self.btn_ahora.visible = self.btn_quitar.visible = self.opciones.visible = self.estado.visible = hay
        self.sw_turno.value = a["al_cerrar_turno"]
        self.dd_horas.value, self.dd_copias.value = str(a["cada_horas"]), str(a["copias"])
        if e["error"]:
            self.estado.value, self.estado.color = externo.aviso(), self.colors["danger"]
        else:
            self.estado.value = (f"Último respaldo externo bueno: {e['ultimo_bueno']:%d-%m-%Y %H:%M}."
                                 if e["ultimo_bueno"] else "Haciendo la primera copia…")
            self.estado.color = self.colors["text"]

    def _decir(self, texto, ok=True):
        self.msg.value, self.msg.visible = texto, bool(texto)
        self.msg.color = self.colors["primary"] if ok else self.colors["danger"]

    def guardar(self, carpeta=None):
        try:
            externo.guardar_ajustes(externo.ajustes()["carpeta"] if carpeta is None else carpeta,
                                    al_cerrar_turno=bool(self.sw_turno.value), cada_horas=int(self.dd_horas.value),
                                    copias=int(self.dd_copias.value))
        except (ValueError, PermissionError) as exc:
            self._decir(f"No se guardó: {getattr(exc, 'mensaje', None) or exc}", ok=False)
        except OSError as exc:
            registro_errores.registrar("Guardar la configuración del respaldo externo", exc)
            self._decir("No se pudo guardar la configuración en este equipo.", ok=False)
        else:
            self._decir("Guardado." if externo.activo() else "Mi POS ya no copia a esa carpeta. Lo copiado sigue ahí.")
            respaldo_auto.despertar()
        self.pintar()
        self._on_cambio()
        self._page.update()

    async def _elegir(self, e=None):
        try:
            carpeta = await self.picker.get_directory_path(dialog_title="Carpeta para el respaldo externo")
        except Exception as exc:
            registro_errores.registrar("Elegir la carpeta del respaldo externo", exc)
            self._decir("No se pudo abrir la ventana para elegir la carpeta.", ok=False)
            self._page.update()
            return
        if carpeta:
            self.guardar(carpeta=carpeta)

    def _ahora(self, e=None):
        self._decir("Copiando… puedes seguir usando Mi POS.")
        self._page.update()
        respaldo_auto.despertar(forzar=True)

    def al_terminar(self):
        """Termino una copia hecha por el hilo (quien llama actualiza la pagina)."""
        self._decir("")
        self.pintar()


class RegistroErroresBox(ft.Column):
    def __init__(self, page, colors):
        ruta = registro_errores.ruta()

        def abrir(e=None):
            carpeta = os.path.dirname(ruta)
            try:
                os.startfile(carpeta)  # noqa: S606 - carpeta de datos de la app
            except (AttributeError, OSError):
                webbrowser.open("file://" + os.path.abspath(carpeta))

        super().__init__([
            _titulo("Registro de errores", colors),
            ft.Text("Si algo falla, queda anotado aquí con la fecha y la hora. Sirve para mostrárselo a soporte. No guarda "
                    "PIN, claves ni datos de clientes, y no se envía a ninguna parte.",
                    size=12.5, color=colors["secondary"]),
            ft.Text(ruta, size=13, color=colors["text"], selectable=True),
            ft.OutlinedButton("Abrir la carpeta", icon=ft.Icons.FOLDER_OPEN, height=48, on_click=abrir),
        ], tight=True, spacing=8)
