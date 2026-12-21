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
    "cerveceria": {
        "dark": False,
        "primary": "#f2a72a", "primary_text": "#2b1d00",
        "secondary": "#9a5500", "background": "#fbf7ef", "text": "#4a3e2c",
        "accent": "#f6c058", "danger": "#c0392b", "warning": "#b9770e",
        "success": "#1e8449", "surface": "#ffffff", "input_text": "#4a3e2c",
        "surface2": "#fdf1d6", "border": "#f6c058", "icon": "#4a3e2c",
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
    "supermercado": {
        "dark": False,
        "primary": "#2e8b3a", "primary_text": "#ffffff",
        "secondary": "#4a6b50", "background": "#f2f9f0", "text": "#1e3a24",
        "accent": "#b5ddb0", "danger": "#c0392b", "warning": "#b9770e",
        "success": "#1e8449", "surface": "#ffffff", "input_text": "#1e3a24",
        "surface2": "#dff0da", "border": "#b5ddb0", "icon": "#2e5a38",
        **_WARN,
    },
    "minimarket": {
        "dark": False,
        "primary": "#d95f06", "primary_text": "#ffffff",
        "secondary": "#8a5f3d", "background": "#fff6ee", "text": "#472d17",
        "accent": "#ffc79a", "danger": "#c0392b", "warning": "#b9770e",
        "success": "#1e8449", "surface": "#ffffff", "input_text": "#472d17",
        "surface2": "#ffe7d2", "border": "#ffc79a", "icon": "#7a4a24",
        **_WARN,
    },
    "carniceria": {
        "dark": False,
        "primary": "#b02a2a", "primary_text": "#ffffff",
        "secondary": "#8a5a5a", "background": "#fdf3f3", "text": "#422222",
        "accent": "#efb8b8", "danger": "#8e1f1f", "warning": "#b9770e",
        "success": "#1e8449", "surface": "#ffffff", "input_text": "#422222",
        "surface2": "#f8e0e0", "border": "#efb8b8", "icon": "#6b3535",
        **_WARN,
    },
}

DEFAULT_THEME = "lila"


def get_theme(name=None):
    """Tema por nombre; si no existe o no viene, lila (el look aprobado)."""
    return THEMES.get(name, THEMES[DEFAULT_THEME])
