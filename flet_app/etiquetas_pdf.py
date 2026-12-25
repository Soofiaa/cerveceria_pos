"""PDF de etiquetas de precio: hoja (carta, oficio, A4) o rollo, una medida de página exacta.

El diseño está en flet_app/etiquetas_diseno.py, el mismo de la vista previa y de la impresión directa.
"""

import os
import webbrowser

from flet_app.etiquetas_diseno import BORDE_MM, disenar, latin, medidas_de, paginar

_PT = 72 / 25.4


def generar_pdf_etiquetas(etiquetas, plantilla, path=None, papel=None, tamano="normal"):
    """PDF de las etiquetas ya expandidas por copias. Con path lo escribe y devuelve la ruta; si no, los bytes."""
    if not etiquetas:
        raise ValueError("Elige al menos un producto para etiquetar.")
    from fpdf import FPDF  # al usarlo: importarlo al abrir la app costaba ~150 ms

    m = medidas_de(plantilla, papel, tamano)
    pdf = FPDF(orientation="P", unit="mm", format=(m["pagina_ancho"], m["pagina_alto"]))
    pdf.set_auto_page_break(False)
    pdf.set_margins(0, 0, 0)
    pdf.set_draw_color(0, 0, 0)
    pdf.set_text_color(0, 0, 0)
    pdf.set_line_width(BORDE_MM)
    for hoja in paginar(etiquetas, m):
        pdf.add_page()
        for i, et in enumerate(hoja):
            x, y = m["posicion"](i)
            pdf.rect(x, y, m["ancho"], m["alto"])
            for ln in disenar(et, m["ancho"], m["alto"]):
                pdf.set_font("Helvetica", "B" if ln["negrita"] else "", ln["mm"] * _PT)
                pdf.text(x + ln["x"], y + ln["base"], latin(ln["texto"]))
    if path:
        pdf.output(path)
        return path
    return bytes(pdf.output())


def abrir_pdf(path):
    """Abre el PDF en el visor por defecto del sistema para imprimir desde ahí."""
    if hasattr(os, "startfile"):  # Windows
        os.startfile(path)  # noqa: S606 - visor por defecto, ruta generada por la app
    else:
        webbrowser.open("file://" + os.path.abspath(path))
