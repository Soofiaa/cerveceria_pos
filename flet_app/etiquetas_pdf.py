"""Fase AU: PDF de etiquetas de precio y código de barras.

Se genera un PDF (fpdf2, dependencia existente) y se abre en el visor por
defecto para imprimir desde ahí: sirve para hoja A4 en impresora común y
para rollo térmico sin amarrarse a un modelo ni a drivers.

El código de barras va en Code128 dibujado como rectángulos vectoriales
(anchos de core.etiquetas_service), nunca como imagen borrosa.
"""

import os
import webbrowser

from core.etiquetas_service import PLANTILLAS, code128_anchos, plantilla_valida


def _s(texto):
    """Sanitiza para latin-1 (fuentes por defecto de fpdf2), como la lista de compras."""
    return str(texto).encode("latin-1", "replace").decode("latin-1")


def _fuente_que_cabe(pdf, texto, estilo, tam_max, tam_min, ancho_max):
    """Achica la fuente hasta que el texto cabe; devuelve el tamaño usado."""
    tam = tam_max
    while tam > tam_min:
        pdf.set_font("Helvetica", estilo, tam)
        if pdf.get_string_width(_s(texto)) <= ancho_max:
            return tam
        tam -= 0.5
    pdf.set_font("Helvetica", estilo, tam_min)
    return tam_min


def _nombre_que_cabe(pdf, nombre, ancho_max):
    """Nombre a 11 pt achicando hasta 7; si aún no cabe, elipsis con «...»."""
    _fuente_que_cabe(pdf, nombre, "B", 11, 7, ancho_max)
    if pdf.get_string_width(_s(nombre)) <= ancho_max:
        return nombre
    recorte = nombre
    while recorte and pdf.get_string_width(_s(recorte + "...")) > ancho_max:
        recorte = recorte[:-1]
    return recorte.rstrip() + "..."


def _dibujar_etiqueta(pdf, et, x, y, ancho, alto, con_borde):
    pad = 2.0 if ancho >= 58 else 1.5
    util = ancho - 2 * pad
    if con_borde:
        pdf.set_draw_color(200, 200, 200)
        pdf.set_line_width(0.2)
        pdf.rect(x, y, ancho, alto)
    cursor = y + pad

    # Nombre (una línea; se achica o se corta, nunca se sale).
    nombre = _nombre_que_cabe(pdf, et["nombre"], util)
    pdf.set_text_color(0, 0, 0)
    pdf.set_xy(x + pad, cursor)
    pdf.cell(util, 4.5, _s(nombre), align="C")
    cursor += 4.5

    # Precio grande, como se cobra. Nunca se trunca: se achica la fuente.
    alto_precio = 9.0 if alto >= 40 else 7.5
    _fuente_que_cabe(pdf, et["precio"], "B", 22, 10, util)
    pdf.set_xy(x + pad, cursor)
    pdf.cell(util, alto_precio, _s(et["precio"]), align="C")
    cursor += alto_precio

    if et.get("deposito"):
        pdf.set_font("Helvetica", "", 8)
        pdf.set_xy(x + pad, cursor)
        pdf.cell(util, 3.5, _s(et["deposito"]), align="C")
        cursor += 3.5

    codigo = et.get("barcode")
    if not codigo:
        return  # sin código asignado: solo nombre y precio, sin barras inventadas
    alto_codigo_texto = 3.5
    alto_barras = (y + alto - pad) - cursor - alto_codigo_texto
    if alto_barras < 4:
        alto_barras = 4
    anchos = code128_anchos(codigo)  # ValueError claro si no es imprimible
    modulos = sum(anchos) + 20  # zonas de silencio de 10 módulos por lado
    modulo = util / modulos
    pdf.set_fill_color(0, 0, 0)
    bx = x + pad + 10 * modulo
    for i, anchos_i in enumerate(anchos):
        w = anchos_i * modulo
        if i % 2 == 0:  # pares: barra; impares: espacio
            pdf.rect(bx, cursor, w, alto_barras, style="F")
        bx += w
    cursor += alto_barras
    _fuente_que_cabe(pdf, codigo, "", 8, 6, util)
    pdf.set_xy(x + pad, cursor)
    pdf.cell(util, alto_codigo_texto, _s(codigo), align="C")


def generar_pdf_etiquetas(etiquetas, plantilla, path=None):
    """PDF de las etiquetas ya expandidas por copias.

    Con path escribe el archivo y devuelve la ruta; sin path devuelve los
    bytes. La plantilla desconocida cae a la A4 por defecto.
    """
    if not etiquetas:
        raise ValueError("Elige al menos un producto para etiquetar.")
    clave = plantilla_valida(plantilla)
    tpl = PLANTILLAS[clave]
    from fpdf import FPDF  # al usarlo: importarlo al abrir la app costaba ~150 ms

    pdf = FPDF(
        orientation="P",
        unit="mm",
        format=(tpl["pagina_ancho"], tpl["pagina_alto"]),
    )
    pdf.set_auto_page_break(False)
    pdf.set_margins(0, 0, 0)
    por_pagina = tpl["columnas"] * tpl["filas"]
    ancho_et = tpl["pagina_ancho"] / tpl["columnas"]
    alto_et = tpl["pagina_alto"] / tpl["filas"]
    for i, et in enumerate(etiquetas):
        if i % por_pagina == 0:
            pdf.add_page()
        pos = i % por_pagina
        x = (pos % tpl["columnas"]) * ancho_et
        y = (pos // tpl["columnas"]) * alto_et
        _dibujar_etiqueta(pdf, et, x, y, ancho_et, alto_et, con_borde=clave == "a4_3x7")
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
