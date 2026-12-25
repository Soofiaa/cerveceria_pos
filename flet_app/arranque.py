"""Mi POS - Arranque: algo en pantalla desde el primer momento, y tiempos por etapa (0.2.10).

Hasta la 0.2.9 la ventana aparecia blanca varios segundos: antes de pintar nada, Python importaba
toda la app, respaldaba y migraba la base y armaba todas las pantallas. Ahora:

1. pyproject.toml ([tool.flet.boot_screen]) muestra «Abriendo Mi POS…» desde que Windows crea la
   ventana, mientras parte Python (antes esa pantalla era blanca y sin texto).
2. iniciar() pinta la pantalla de carga con el nombre del negocio, antes de importar la app.
3. Lo pesado (importar, respaldar, migrar) corre en otro hilo y despues entra la pantalla inicial.
4. Si algo falla, un mensaje dice que paso y que hacer. Nunca queda en blanco.

Este modulo solo importa flet y lo minimo: es lo primero que se carga. No importar aqui nada mas.
Los tiempos quedan en ~/MiPOS/arranque.log (los ultimos arranques, sin datos del negocio).
"""

import asyncio
import json
import os
import sys
import threading
import time
from datetime import datetime

import flet as ft

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.append(RAIZ)
TEXTO_CARGA = "Abriendo Mi POS…"
MAX_LOG = 60_000  # bytes: unos 80 arranques
_T_CARGA = time.time()
_registro = {"ruta": None, "t0": None}


# ---------- Registro de tiempos ----------
def _inicio_del_proceso():
    """Hora (epoch) en que partio el proceso; en el paquete es el mismo de la ventana."""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.GetCurrentProcess.restype = wintypes.HANDLE
            k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
            creado, *otros = (wintypes.FILETIME() for _ in range(4))
            if k.GetProcessTimes(k.GetCurrentProcess(), ctypes.byref(creado), *(ctypes.byref(o) for o in otros)):
                return ((creado.dwHighDateTime << 32) + creado.dwLowDateTime) / 1e7 - 11644473600
        else:
            with open("/proc/self/stat") as f:
                ticks = int(f.read().rsplit(")", 1)[1].split()[19])
            with open("/proc/uptime") as f:
                return time.time() - float(f.read().split()[0]) + ticks / os.sysconf("SC_CLK_TCK")
    except Exception:
        pass
    return _T_CARGA


def empezar_registro(ruta):
    """Abre el registro de este arranque. Conserva los ultimos y nunca impide abrir la app."""
    _registro.update(ruta=ruta, t0=_inicio_del_proceso())
    try:
        if os.path.getsize(ruta) > MAX_LOG:
            with open(ruta, encoding="utf-8", errors="replace") as f:
                texto = f.read()[-MAX_LOG // 2:]
            with open(ruta, "w", encoding="utf-8") as f:
                f.write(texto[texto.find("\n== ") + 1:])
    except OSError:
        pass
    _escribir(f"\n== Arranque {datetime.fromtimestamp(_registro['t0']):%d-%m-%Y %H:%M:%S} ==\n")
    marca("Python listo para la ventana", _T_CARGA)


def _escribir(texto):
    if _registro["ruta"]:
        try:
            with open(_registro["ruta"], "a", encoding="utf-8") as f:
                f.write(texto)
        except OSError:
            pass


def marca(etapa, cuando=None):
    """Anota una etapa con los segundos desde que partio el proceso. Sin registro abierto no hace nada."""
    if _registro["ruta"]:
        _escribir(f"{(cuando or time.time()) - _registro['t0']:8.2f} s  {etapa}\n")


# ---------- Pantalla de carga ----------
def _config_cruda():
    """config.json tal como esta, sin crearlo. Dañado o ausente: valores por defecto."""
    from core import config as core_config
    try:
        with open(core_config.CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except (OSError, ValueError):
        return {}


def _colores():
    from flet_app.theme import THEMES, get_theme
    nombre = _config_cruda().get("theme")
    return get_theme(nombre if nombre in THEMES else "lila")


def preparar_ventana(page):
    """Tamaño, minimo, maximizado e icono. Solo al partir: al cambiar de tema se conserva la ventana."""
    page.window.width = 1280
    page.window.height = 720
    page.window.min_width = 1000
    page.window.min_height = 650
    # Parte maximizada (con barra de Windows y botones de ventana; no kiosco). Al restaurar, 1280x720.
    page.window.maximized = True
    # En el paquete de `flet build` el icono del ejecutable sale de assets/icon.png.
    icono = os.path.join(RAIZ, "assets", "icon.ico")
    if os.path.exists(icono):
        page.window.icon = icono


def _mostrar(page, c, controles, ancho=None):
    page.overlay.clear()
    page.controls.clear()
    page.title = "Mi POS"
    page.padding = 0
    page.bgcolor = c["background"]
    page.theme_mode = ft.ThemeMode.DARK if c.get("dark") else ft.ThemeMode.LIGHT
    columna = ft.Column(controles, spacing=16, tight=True, width=ancho, scroll=ft.ScrollMode.AUTO,
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER)
    page.add(ft.Container(
        content=ft.Column([columna], alignment=ft.MainAxisAlignment.CENTER,  # al medio de la ventana
                          horizontal_alignment=ft.CrossAxisAlignment.CENTER),
        expand=True, alignment=ft.Alignment.CENTER, bgcolor=c["background"], padding=24))
    page.update()
    return columna


def _logo(nombre, c, icono=None):
    dentro = (ft.Icon(icono, size=38, color=c["primary_text"]) if icono
              else ft.Text((nombre[:1] or "M").upper(), size=36, weight=ft.FontWeight.W_800, color=c["primary_text"]))
    return ft.Container(dentro, width=76, height=76, border_radius=18, bgcolor=c["primary"],
                        alignment=ft.Alignment.CENTER)


def _logo_del_local():
    """Ruta del logo guardado en la carpeta de datos, si existe. Nunca
    lanza: sin logo o corrupto, la carga muestra la letra inicial."""
    try:
        from core import config as core_config
        cfg = _config_cruda()
        nombre = os.path.basename(str(cfg.get("logo_path") or "").strip())
        if not nombre or os.path.splitext(nombre)[0] != "logo":
            return None
        ruta = os.path.join(os.path.dirname(core_config.CONFIG_PATH), nombre)
        return ruta if os.path.isfile(ruta) else None
    except Exception:
        return None


def pintar_carga(page):
    c = _colores()
    nombre = str(_config_cruda().get("business_name") or "Mi POS").strip() or "Mi POS"
    # 0.2.23 (Sofia): el logo del local se ve abriendo el programa, en
    # grande; sin logo, la letra inicial y el nombre como siempre.
    ruta_logo = _logo_del_local()
    marca = (ft.Container(
        ft.Image(src=ruta_logo, width=200, height=128, fit=ft.BoxFit.CONTAIN),
        bgcolor="#ffffff", border_radius=18, padding=14)
        if ruta_logo else _logo(nombre, c))
    return _mostrar(page, c, [
        marca,
        ft.Text(nombre, size=26, weight=ft.FontWeight.BOLD, color=c["text"], text_align=ft.TextAlign.CENTER),
        ft.ProgressRing(width=34, height=34, stroke_width=4, color=c["primary"]),
        ft.Text(TEXTO_CARGA, size=16, color=c["text"]),
    ])


async def _pintado(columna):
    """Espera a que la ventana confirme que `columna` ya esta dibujada: solo responde cuando existe en
    pantalla. No usar page.window.wait_until_ready_to_show(): des-maximiza la ventana."""
    try:
        await asyncio.wait_for(columna.scroll_to(offset=0, duration=0), 3)
    except Exception:
        await asyncio.sleep(0)  # pruebas sin ventana


# ---------- Errores al abrir ----------
def explicar(exc):
    """(que paso, que hacer) en palabras de quien atiende la caja."""
    import sqlite3
    texto = str(exc).lower()
    if isinstance(exc, sqlite3.Error) and ("malformed" in texto or "not a database" in texto):
        return ("El archivo con las ventas y productos (la base de datos) está dañado y no se pudo leer.",
                "No borres nada. Hay copias diarias en la carpeta MiPOS, dentro de «respaldos». "
                "Llama a soporte para recuperar la más reciente.")
    if isinstance(exc, sqlite3.Error) and "locked" in texto:
        return ("Otro programa está usando la base de datos de Mi POS.",
                "Cierra las otras ventanas de Mi POS que estén abiertas y toca «Reintentar». "
                "Si sigue igual, reinicia el computador.")
    if "disk is full" in texto or "no space left" in texto or getattr(exc, "errno", None) == 28:
        return ("El disco del computador está lleno y Mi POS no puede guardar.",
                "Libera espacio (por ejemplo, vacía la papelera) y toca «Reintentar».")
    if isinstance(exc, PermissionError) or "readonly" in texto or "unable to open" in texto:
        return ("Windows no dejó leer o guardar los archivos de Mi POS.",
                "Reinicia el computador y vuelve a abrir. Si sigue igual, revisa que el antivirus no esté "
                "bloqueando la carpeta MiPOS, o llama a soporte.")
    return ("Ocurrió un problema inesperado al abrir.",
            "Toca «Reintentar». Si vuelve a pasar, reinicia el computador; si continúa, manda una foto de "
            "esta pantalla a soporte.")


def pantalla_error(page, exc):
    try:
        c = _colores()
    except Exception:  # ni siquiera se pudo leer la configuracion
        c = {"background": "#f4f1f7", "text": "#2b2533", "primary": "#6c4a8f", "primary_text": "#ffffff",
             "surface": "#ffffff", "danger": "#c0392b"}
    que, hacer = explicar(exc)

    async def reintentar(e=None):
        await iniciar(page)

    async def cerrar(e=None):
        await page.window.destroy()

    _mostrar(page, c, [
        _logo("!", c, ft.Icons.WARNING_AMBER),
        ft.Text("Mi POS no pudo abrir", size=26, weight=ft.FontWeight.BOLD, color=c["text"]),
        ft.Text(que, size=17, color=c["text"], text_align=ft.TextAlign.CENTER),
        ft.Container(ft.Column([ft.Text("Qué hacer", size=14, weight=ft.FontWeight.BOLD, color=c["text"]),
                                ft.Text(hacer, size=16, color=c["text"])], tight=True, spacing=6),
                     bgcolor=c["surface"], padding=16, border_radius=12),
        ft.Row([ft.FilledButton("Reintentar", icon=ft.Icons.REFRESH, on_click=reintentar, height=48,
                                style=ft.ButtonStyle(bgcolor=c["primary"], color=c["primary_text"])),
                ft.OutlinedButton("Cerrar", on_click=cerrar, height=48,
                                  style=ft.ButtonStyle(color=c["primary"]))],
               alignment=ft.MainAxisAlignment.CENTER),
        ft.Text(f"Detalle para soporte: {type(exc).__name__}: {exc}"[:400], size=12, color=c["text"],
                selectable=True, text_align=ft.TextAlign.CENTER),
    ], ancho=620)


# ---------- Arranque ----------
def _preparar():
    """Lo pesado, fuera del hilo de la ventana: importar la app y dejar la base respaldada y al dia."""
    from flet_app import main as app
    marca("programa cargado")
    backend = app.make_backend(app.get_caja_settings())
    backend.start()
    marca("base abierta, respaldada y migrada")
    return app, backend


def _avisar_servidor(puerto):
    """Anota cuando el servidor de la Caja 1 empieza a responder de verdad."""
    import socket
    for _ in range(150):
        try:
            with socket.create_connection(("127.0.0.1", puerto), timeout=0.2):
                marca("servidor de caja respondiendo")
                return
        except OSError:
            time.sleep(0.1)
    marca("servidor de caja: sin respuesta en 15 s")
    from core import registro_errores
    registro_errores.registrar("Servidor de la Caja 1", detalle="sin respuesta en 15 s: las otras cajas no se conectan")


async def iniciar(page):
    """Entrada de la app: pantalla de carga, preparacion y pantalla inicial."""
    try:
        from core import config as core_config
        from core import registro_errores
        empezar_registro(os.path.join(os.path.dirname(core_config.CONFIG_PATH), "arranque.log"))
        registro_errores.instalar()
        marca("ventana conectada")
        preparar_ventana(page)
        await _pintado(pintar_carga(page))
        marca("primera pintura («Abriendo Mi POS…»)")
        app, backend = await asyncio.to_thread(_preparar)
        columna = app.main(page, listo=backend)
        page.update()
        await _pintado(columna)
        marca("pantalla inicial lista")
        ajustes = app.get_caja_settings()
        # En otro hilo: importar y levantar el servidor no debe congelar el ingreso.
        if await asyncio.to_thread(app.start_api_server_if_needed, ajustes):
            threading.Thread(target=_avisar_servidor, args=(ajustes["api_port"],), daemon=True).start()
    except Exception as exc:
        import traceback
        marca("ERROR al abrir: " + traceback.format_exc())
        from core import registro_errores
        registro_errores.registrar("Abrir Mi POS", exc)
        pantalla_error(page, exc)
