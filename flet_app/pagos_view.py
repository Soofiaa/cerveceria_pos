"""Selector de metodos de pago con tarjetas ilustradas (dialogo Cobrar).

Cada metodo es una tarjeta grande tocable con una escena dibujada
(billete con monedas, tarjeta con chip, maquinita, celular, cuaderno,
billete + tarjeta), su nombre siempre visible, sin subtexto. La
seleccionada se marca con borde grueso del tema, fondo suave y check.

Las ilustraciones viven como PNG transparente en base64 de texto en
assets/pagos/ (se regeneran con scripts/generar_pagos_ilustrados.py), junto
al mismo PNG binario. La tarjeta usa el archivo: el cliente lo guarda en su
cache por ruta. Con data URI cada apertura de Cobrar decodificaba copias
nuevas y la ventana sumaba cientos de MB en el dia. El data URI queda de
respaldo si el archivo no carga; si un asset falta o esta corrupto, la
tarjeta muestra un icono y sigue funcionando: nunca blanco silencioso.

La interfaz imita a ft.RadioGroup (value + on_change) para que la logica
de cobro no cambie.
"""

import base64
import os

import flet as ft

# (valor, etiqueta, ayuda, asset, icono de respaldo)
METODOS_COBRO = [
    ("efectivo", "Efectivo", "", "efectivo", ft.Icons.PAYMENTS),
    ("credito", "Crédito", "", "credito", ft.Icons.CREDIT_CARD),
    ("debito", "Débito", "", "debito", ft.Icons.POINT_OF_SALE),
    ("transferencia", "Transferencia", "", "transferencia",
     ft.Icons.PHONE_ANDROID),
    ("fiado", "Fiado", "", "fiado", ft.Icons.MENU_BOOK),
    ("mixto", "Mixto", "", "mixto", ft.Icons.CALL_SPLIT),
]

_cache = {}
ANCHO_DECODIFICADO = 276  # 3x los 92 px en pantalla: nitido aun con Windows al 300 %


def _dir_pagos():
    raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(raiz, "assets", "pagos")


def ilustracion_src(asset):
    """Data URI del PNG del asset, o None si falta/esta corrupto."""
    if asset in _cache:
        return _cache[asset]
    src = None
    try:
        with open(os.path.join(_dir_pagos(), f"{asset}.png.b64"),
                  encoding="ascii") as f:
            datos = base64.b64decode(f.read(), validate=False)
        if datos[:8] == b"\x89PNG\r\n\x1a\n":
            src = "data:image/png;base64," + base64.b64encode(datos).decode()
    except (OSError, ValueError):
        src = None
    _cache[asset] = src
    return src


class SelectorPagos(ft.Container):
    """Grilla de tarjetas de pago; value/on_change como RadioGroup."""

    def __init__(self, colors, opciones=METODOS_COBRO, value="efectivo",
                 deshabilitados=(), columnas=3, ancho_tarjeta=126):
        self.c = colors
        self.opciones = list(opciones)
        self.deshabilitados = set(deshabilitados)
        self.on_change = None
        self._value = value
        self.tarjetas = {}
        self._checks = {}
        filas = []
        for i in range(0, len(self.opciones), columnas):
            filas.append(ft.Row(
                [self._tarjeta(op, ancho_tarjeta)
                 for op in self.opciones[i:i + columnas]],
                spacing=8, alignment=ft.MainAxisAlignment.CENTER))
        super().__init__(
            content=ft.Column(filas, spacing=8, tight=True),
            padding=ft.Padding.symmetric(vertical=2))
        self._pintar()

    # -- interfaz tipo RadioGroup --
    @property
    def value(self):
        return self._value

    @value.setter
    def value(self, nuevo):
        self._value = nuevo
        self._pintar()

    def seleccionar(self, valor):
        """Toque en una tarjeta: cambia el metodo y avisa on_change."""
        if valor in self.deshabilitados or valor == self._value:
            return False
        self.value = valor
        if self.on_change is not None:
            resultado = self.on_change(None)
            if resultado is not None and hasattr(resultado, "__await__"):
                return resultado
        return True

    def _make_handler(self, valor):
        # El handler debe ser async def: un lambda que devuelve una
        # corrutina no se ejecuta en Flet y el toque se pierde (bug
        # reportado por Sofia: efectivo quedaba fijo).
        async def handler(e):
            resultado = self.seleccionar(valor)
            if hasattr(resultado, "__await__"):
                await resultado
            try:
                if self.page is not None:
                    self.update()
            except Exception:
                pass

        return handler

    # -- construccion --
    def _tarjeta(self, opcion, ancho):
        valor, etiqueta, ayuda, asset, icono = opcion
        src = ilustracion_src(asset)
        if src:
            medidas = dict(width=92, height=61, fit=ft.BoxFit.CONTAIN)
            dibujo = ft.Image(src=f"pagos/{asset}.png",
                              cache_width=ANCHO_DECODIFICADO,
                              error_content=ft.Image(src=src, **medidas),
                              **medidas)
        else:
            dibujo = ft.Container(
                ft.Icon(icono, size=44, color=self.c["primary"]),
                width=92, height=61, alignment=ft.Alignment.CENTER)
        check = ft.Container(
            ft.Icon(ft.Icons.CHECK, size=15, color=self.c["primary_text"]),
            width=23, height=23, border_radius=12, bgcolor=self.c["primary"],
            alignment=ft.Alignment.CENTER, visible=False)
        self._checks[valor] = check
        deshabilitada = valor in self.deshabilitados
        tarjeta = ft.Container(
            content=ft.Column([
                ft.Stack([dibujo, ft.Container(check, right=0, top=0)],
                         width=92, height=61),
                ft.Text(etiqueta, size=13.5, weight=ft.FontWeight.BOLD,
                        color=self.c["text"], text_align=ft.TextAlign.CENTER),
            ], spacing=1, tight=True,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            width=ancho, padding=ft.Padding.only(top=8, bottom=7),
            border_radius=16, ink=not deshabilitada,
            opacity=0.38 if deshabilitada else 1.0,
            tooltip=("Bloqueado: la devolución supera la compra"
                     if deshabilitada else None),
            on_click=(None if deshabilitada
                      else self._make_handler(valor)),
        )
        self.tarjetas[valor] = tarjeta
        return tarjeta

    def _pintar(self):
        for valor, tarjeta in self.tarjetas.items():
            elegida = valor == self._value
            tarjeta.border = ft.Border.all(
                2.6 if elegida else 1.2,
                self.c["primary"] if elegida else self.c["border"])
            tarjeta.bgcolor = self.c["surface2"] if elegida else self.c["surface"]
            self._checks[valor].visible = elegida
