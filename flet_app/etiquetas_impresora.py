"""0.2.10: etiquetas de precio directo a la impresora de etiquetas, por su driver de Windows.

Sirve con cualquier marca. El tamaño de la etiqueta es el papel que la impresora tenga elegido en
Windows, asi no hay que mantener una lista de rollos. Las barras se dibujan en puntos enteros: un
ancho a medio punto sale borroso y el lector no lo lee.
"""

from core.etiquetas_service import code128_anchos

MAX_MM = 115  # mas ancho que esto no es una impresora de etiquetas
ALTO_ROLLO_CONTINUO = 40  # rollo sin troquel (la termica del comprobante): alto de cada etiqueta
_BLANCO_BARRAS = 5  # modulos a cada lado; el resto del blanco lo pone el borde de la etiqueta


def _modulo(et, ancho):
    """Puntos por modulo del codigo de barras, o error claro si no cabe."""
    if not et.get("barcode"):
        return 0
    modulo = ancho // (sum(code128_anchos(et["barcode"])) + 2 * _BLANCO_BARRAS)
    if modulo < 1:
        raise ValueError(f"El código de barras de «{et['nombre']}» no cabe en esta etiqueta.")
    return modulo


def _dibujar(dc, et, ancho, alto, dpi, crear_fuente):
    mm = dpi / 25.4
    k = max(0.6, min(2.0, ancho / mm / 50, alto / mm / 30))  # 1 = etiqueta de 50 x 30 mm
    pad = int(1.5 * mm * min(k, 1))
    util = ancho - 2 * pad
    y = pad

    def linea(texto, alto_mm, negrita=False, cortar=False):
        nonlocal y
        alto_linea = int(alto_mm * k * mm)
        letra = alto_linea
        dc.SelectObject(crear_fuente(letra, negrita))
        w = dc.GetTextExtent(texto)[0]
        if w > util:
            letra = max(int(letra * (0.65 if cortar else 0)), int(letra * util / w), 6)
            dc.SelectObject(crear_fuente(letra, negrita))
            if dc.GetTextExtent(texto)[0] > util and cortar:
                while texto and dc.GetTextExtent(texto + "...")[0] > util:
                    texto = texto[:-1]
                texto = texto.rstrip() + "..."
        w = dc.GetTextExtent(texto)[0]
        dc.TextOut(max(0, (ancho - w) // 2), y + (alto_linea - letra) // 2, texto)
        y += alto_linea

    linea(et["nombre"], 4, negrita=True, cortar=True)
    linea(et["precio"], 7.5, negrita=True)
    if et.get("deposito"):
        linea(et["deposito"], 3)
    modulo = _modulo(et, ancho)
    if not modulo:
        return
    anchos = code128_anchos(et["barcode"])
    abajo = max(alto - pad - int(3 * k * mm), y + int(4 * mm))
    arriba = y + int(0.5 * mm)
    x = (ancho - sum(anchos) * modulo) // 2
    for i, n in enumerate(anchos):
        if i % 2 == 0:
            dc.FillSolidRect((x, arriba, x + n * modulo, abajo), 0)
        x += n * modulo
    y = abajo
    linea(et["barcode"], 3)


def imprimir(etiquetas, impresora):
    """Imprime las etiquetas ya expandidas por copias, una por pagina. ValueError con el motivo."""
    try:
        import win32ui  # pywin32
    except ImportError as exc:
        raise ValueError("Imprimir etiquetas directo solo funciona en Windows. Usa «Generar PDF».") from exc
    fuentes = {}

    def crear_fuente(alto, negrita):
        if (alto, negrita) not in fuentes:
            fuentes[alto, negrita] = win32ui.CreateFont(
                {"name": "Arial", "height": -alto, "weight": 700 if negrita else 400})
        return fuentes[alto, negrita]

    dc = win32ui.CreateDC()
    iniciado = False
    try:
        dc.CreatePrinterDC(impresora)
        dpi = dc.GetDeviceCaps(88)  # LOGPIXELSX; en estas impresoras es igual a lo alto
        papel = [round(dc.GetDeviceCaps(n) * 25.4 / dpi) for n in (110, 111)]  # PHYSICALWIDTH/HEIGHT
        ancho, alto = dc.GetDeviceCaps(8), dc.GetDeviceCaps(10)  # HORZRES, VERTRES: lo imprimible
        if papel[0] > MAX_MM:
            raise ValueError(
                f"«{impresora}» tiene elegido papel de {papel[0]} × {papel[1]} mm y gastaría una hoja por "
                "etiqueta. Elige el tamaño de tu etiqueta en las preferencias de la impresora en Windows, "
                "o usa «Generar PDF» con la plantilla A4.")
        if papel[1] > MAX_MM:
            alto = min(alto, int(ALTO_ROLLO_CONTINUO * dpi / 25.4))
        for et in etiquetas:  # antes de gastar papel
            _modulo(et, ancho)
        dc.StartDoc("Etiquetas de precio")
        iniciado = True
        for et in etiquetas:
            dc.StartPage()
            _dibujar(dc, et, ancho, alto, dpi, crear_fuente)
            dc.EndPage()
        dc.EndDoc()
        iniciado = False
    except ValueError:
        raise
    except Exception as exc:  # win32ui.error: apagada, sin papel, desinstalada
        raise ValueError(f"No se pudo imprimir en «{impresora}»: {exc}") from exc
    finally:
        if iniciado:
            try:
                dc.AbortDoc()
            except Exception:
                pass
        dc.DeleteDC()
