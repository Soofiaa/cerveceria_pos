"""Temas de la app Flet (Fase 3). Sin PySide6: diccionarios planos.

Cada tema trae las claves que usa la app. "lila" conserva EXACTAMENTE los
colores de la maqueta aprobada (flet_app/main.py antes de la fase 3), no el
lila de Qt (#7d3c98). Los demas son los presets de Qt (ui/theme.py).

Contraste: primary_text sobre primary >= 4.5:1, salvo "cerveceria" (texto
oscuro sobre dorado, a proposito).
"""

_WARN = {"warn_bg": "#fff4d6", "warn_text": "#6e4500", "warn_badge": "#f1c40f",
         "disabled_bg": "#d6d1db", "disabled_text": "#5f5966"}

THEMES = {
    "neutro": {
        "dark": False,
        "primary": "#2471a3", "primary_text": "#ffffff",
        "secondary": "#4a5a6a", "background": "#f2f5f8", "text": "#1c2833",
        "accent": "#aed6f1", "danger": "#c0392b", "warning": "#b9770e",
        "success": "#1e8449", "surface": "#ffffff", "input_text": "#1c2833",
        "surface2": "#e8f1f8", "border": "#c4dcee", "icon": "#34495e",
        **_WARN,
    },
    "cerveceria": {
        "dark": False,
        "primary": "#f2a72a", "primary_text": "#2b1d00",
        "secondary": "#9a5500", "background": "#fbf7ef", "text": "#4a3e2c",
        "accent": "#f6c058", "danger": "#c0392b", "warning": "#b9770e",
        "success": "#1e8449", "surface": "#ffffff", "input_text": "#4a3e2c",
        "surface2": "#fdf1d6", "border": "#f6c058", "icon": "#4a3e2c",
        **_WARN,
    },
    "oscuro": {
        "dark": True,
        "primary": "#2471a3", "primary_text": "#ffffff",
        "secondary": "#a8b8c4", "background": "#18222e", "text": "#ecf0f1",
        "accent": "#5dade2", "danger": "#e74c3c", "warning": "#f5b041",
        "success": "#2ecc71", "surface": "#243242", "input_text": "#ecf0f1",
        "surface2": "#2e4054", "border": "#42566b", "icon": "#ecf0f1",
        **_WARN,
    },
    "menta": {
        "dark": False,
        "primary": "#1e8449", "primary_text": "#ffffff",
        "secondary": "#3f6b55", "background": "#eef8f3", "text": "#1d3b30",
        "accent": "#a9dfbf", "danger": "#c0392b", "warning": "#b9770e",
        "success": "#1e8449", "surface": "#ffffff", "input_text": "#1d3b30",
        "surface2": "#e3f4ea", "border": "#a9dfbf", "icon": "#1d3b30",
        **_WARN,
    },
    "lila": {
        "dark": False,
        "primary": "#6c3483", "primary_text": "#ffffff",
        "secondary": "#6b5a78", "background": "#f6eff7", "text": "#1c2833",
        "accent": "#d7bde2", "danger": "#a93226", "warning": "#b9770e",
        "success": "#1e8449", "surface": "#ffffff", "input_text": "#1c2833",
        "surface2": "#efe3f1", "border": "#e2d0e6", "icon": "#34495e",
        **_WARN,
    },
    "grafito": {
        "dark": True,
        "primary": "#93a5bd", "primary_text": "#141a24",
        "secondary": "#a0aec0", "background": "#2d3748", "text": "#e2e8f0",
        "accent": "#a0aec0", "danger": "#fc8181", "warning": "#f6ad55",
        "success": "#68d391", "surface": "#3a4658", "input_text": "#e2e8f0",
        "surface2": "#4a5568", "border": "#4a5568", "icon": "#e2e8f0",
        **_WARN,
    },
    "rosa": {
        "dark": False,
        "primary": "#b03060", "primary_text": "#ffffff",
        "secondary": "#8a5a6b", "background": "#fdf2f5", "text": "#3d2430",
        "accent": "#f3c6d3", "danger": "#c0392b", "warning": "#b9770e",
        "success": "#1e8449", "surface": "#ffffff", "input_text": "#3d2430",
        "surface2": "#fbe7ee", "border": "#f3c6d3", "icon": "#6b3a4d",
        **_WARN,
    },
    "oceano": {
        "dark": False,
        "primary": "#0e7490", "primary_text": "#ffffff",
        "secondary": "#4a7a8a", "background": "#eef7fa", "text": "#173a45",
        "accent": "#a5d8e6", "danger": "#c0392b", "warning": "#b9770e",
        "success": "#1e8449", "surface": "#ffffff", "input_text": "#173a45",
        "surface2": "#e0f0f5", "border": "#a5d8e6", "icon": "#2c5a6b",
        **_WARN,
    },
    "cafe": {
        "dark": False,
        "primary": "#7a4a2b", "primary_text": "#ffffff",
        "secondary": "#8a6f5c", "background": "#faf5ef", "text": "#3d2b1f",
        "accent": "#e0c9ae", "danger": "#c0392b", "warning": "#b9770e",
        "success": "#1e8449", "surface": "#ffffff", "input_text": "#3d2b1f",
        "surface2": "#f3e8da", "border": "#e0c9ae", "icon": "#5c4230",
        **_WARN,
    },
    "noche": {
        "dark": True,
        "primary": "#9b59b6", "primary_text": "#ffffff",
        "secondary": "#a58bb5", "background": "#241a2e", "text": "#f0e8f5",
        "accent": "#c39bd3", "danger": "#e74c3c", "warning": "#f5b041",
        "success": "#2ecc71", "surface": "#33244a", "input_text": "#f0e8f5",
        "surface2": "#3f2d5c", "border": "#5d4a7a", "icon": "#f0e8f5",
        **_WARN,
    },
}

DEFAULT_THEME = "lila"


def get_theme(name=None):
    """Tema por nombre; si no existe o no viene, lila (el look aprobado)."""
    return THEMES.get(name, THEMES[DEFAULT_THEME])
