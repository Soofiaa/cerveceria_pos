"""Etiquetas de precio directo a la impresora, por su driver de Windows (cualquier marca).

El papel es el que la impresora tenga elegido en Windows. Con carta, oficio o A4 sale la hoja completa de
etiquetas; con un rollo, una etiqueta por página. Si lo elegido no calza, se explica antes de gastar papel.
"""

from core import registro_errores
from core.etiquetas_service import PLANTILLAS, plantilla_valida
from flet_app.etiquetas_diseno import ASCENSO, BORDE_MM, MAX_ROLLO_MM, disenar, medidas_de, paginar


def _parecido(a, b):
    return abs(a - b) <= 3


def _tipo_de_papel(ancho, alto):
    if ancho <= MAX_ROLLO_MM:
        return "rollo"
    if _parecido(ancho, 210) and _parecido(alto, 297):
        return "a4"
    if _parecido(ancho, 216):
        if _parecido(alto, 279):
            return "carta"
        if 327 <= alto <= 359:  # 330 (Folio), 340 y 356 (Legal): según la marca, todos dicen «Oficio»
            return "oficio"
    return None


def _leer_papel(dc):
    dpi = dc.GetDeviceCaps(88), dc.GetDeviceCaps(90)                        # LOGPIXELSX/Y
    ancho, alto = (dc.GetDeviceCaps(n) * 25.4 / d for n, d in zip((110, 111), dpi))  # PHYSICALWIDTH/HEIGHT
    util = tuple(dc.GetDeviceCaps(n) * 25.4 / d for n, d in zip((8, 10), dpi))       # HORZRES, VERTRES
    return {"tipo": _tipo_de_papel(ancho, alto), "ancho": round(ancho), "alto": round(alto), "util": util,
            "horizontal": ancho > MAX_ROLLO_MM and ancho > alto}


def _abrir(impresora):
    try:
        import win32ui  # pywin32
    except ImportError as exc:
        raise ValueError("Imprimir directo solo funciona en Windows. Usa «Guardar PDF».") from exc
    dc = win32ui.CreateDC()
    try:
        dc.CreatePrinterDC(impresora)
    except Exception as exc:  # win32ui.error: apagada, desinstalada
        raise ValueError(f"No se pudo usar «{impresora}»: {exc}") from exc
    return win32ui, dc


def papel_de(impresora):
    """{tipo: carta | oficio | a4 | rollo | None, ancho, alto, util, horizontal}: lo que tiene puesto en Windows."""
    _win, dc = _abrir(impresora)
    try:
        return _leer_papel(dc)
    finally:
        dc.DeleteDC()


def no_calza(impresora, papel, plantilla):
    """Qué cambiar si la impresora no sirve para lo elegido, en palabras simples; None si calza."""
    clave = plantilla_valida(plantilla)
    es_rollo = PLANTILLAS[clave]["tipo"] == "rollo"
    medida = f"{papel['ancho']} × {papel['alto']} mm"
    if papel["tipo"] == "rollo":
        return None if es_rollo else (
            f"«{impresora}» es de rollo ({medida}) y elegiste {PLANTILLAS[clave]['corto']}. "
            "En «Hoja o rollo» elige un rollo, o elige una impresora de hojas.")
    if papel["horizontal"]:
        return (f"«{impresora}» tiene la hoja en horizontal. Ponla en vertical en las preferencias de la "
                "impresora en Windows, o usa «Guardar PDF».")
    if papel["tipo"] is None:
        return (f"«{impresora}» tiene puesto papel de {medida}. Ponle carta, oficio o A4 en las preferencias de "
                "la impresora en Windows, o usa «Guardar PDF».")
    puesto = PLANTILLAS[papel["tipo"]]["corto"]
    if es_rollo:
        return (f"«{impresora}» usa hojas ({medida}) y elegiste un rollo. En «Hoja o rollo» elige {puesto}, "
                "o elige tu impresora de etiquetas.")
    if papel["tipo"] != clave:
        return (f"«{impresora}» tiene puesto papel {puesto} en Windows y elegiste {PLANTILLAS[clave]['corto']}. "
                f"Elige {puesto} aquí, o cambia el papel de la impresora en Windows.")
    return None


def imprimir(etiquetas, impresora, plantilla, tamano="normal"):
    """Imprime las etiquetas ya expandidas por copias. ValueError con el motivo."""
    win32ui, dc = _abrir(impresora)
    fuentes = {}

    def fuente(alto, negrita):
        if (alto, negrita) not in fuentes:
            fuentes[alto, negrita] = win32ui.CreateFont(
                {"name": "Arial", "height": -alto, "weight": 700 if negrita else 400})
        return fuentes[alto, negrita]

    iniciado = False
    try:
        papel = _leer_papel(dc)
        problema = no_calza(impresora, papel, plantilla)
        if problema:
            raise ValueError(problema)
        m = medidas_de(plantilla, papel, tamano)
        ex, ey = dc.GetDeviceCaps(88) / 25.4, dc.GetDeviceCaps(90) / 25.4  # puntos por mm
        # En hoja se mide desde el borde del papel; en rollo, desde donde la impresora empieza a imprimir.
        ox, oy = (dc.GetDeviceCaps(112), dc.GetDeviceCaps(113)) if m["tipo"] == "hoja" else (0, 0)
        grosor = max(1, round(BORDE_MM * ex))
        ancho_util, alto_util = dc.GetDeviceCaps(8), dc.GetDeviceCaps(10)  # con mas margen, el borde se entra
        dc.StartDoc("Etiquetas de precio")
        iniciado = True
        for hoja in paginar(etiquetas, m):
            dc.StartPage()
            dc.SetBkMode(1)  # letras sin fondo: FillSolidRect deja el fondo negro
            for i, et in enumerate(hoja):
                x, y = m["posicion"](i)
                for ln in disenar(et, m["ancho"], m["alto"]):
                    dc.SelectObject(fuente(int(ln["mm"] * ey), ln["negrita"]))
                    w = dc.GetTextExtent(ln["texto"])[0]
                    dc.TextOut(round((x + ln["x"] + ln["ancho"] / 2) * ex - ox - w / 2),
                               round((y + ln["base"] - ASCENSO * ln["mm"]) * ey - oy), ln["texto"])
                izq, der = max(0, round(x * ex) - ox), min(ancho_util, round((x + m["ancho"]) * ex) - ox)
                sup, inf = max(0, round(y * ey) - oy), min(alto_util, round((y + m["alto"]) * ey) - oy)
                for r in ((izq, sup, der, sup + grosor), (izq, inf - grosor, der, inf),
                          (izq, sup, izq + grosor, inf), (der - grosor, sup, der, inf)):
                    dc.FillSolidRect(r, 0)
            dc.EndPage()
        dc.EndDoc()
        iniciado = False
    except ValueError:
        raise
    except Exception as exc:  # win32ui.error: apagada, sin papel, desinstalada
        registro_errores.registrar("Imprimir etiquetas", exc)
        raise ValueError(f"No se pudo imprimir en «{impresora}»: {exc}") from exc
    finally:
        if iniciado:
            try:
                dc.AbortDoc()
            except Exception:
                pass
        dc.DeleteDC()
