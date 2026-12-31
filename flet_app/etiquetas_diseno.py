"""Diseño de la etiqueta: código corto arriba si existe, nombre y precio grandes. Al pie, la fecha.

Un solo cálculo (en milímetros) para la vista previa, el PDF y la impresión directa: por eso los tres
muestran lo mismo. Las letras se miden como Helvetica, que calza con la Arial de Windows.
"""

from functools import lru_cache

from core.etiquetas_service import ANCHO_ETIQUETA_MM, PLANTILLAS, alto_mm_de, plantilla_valida

BORDE_MM = 0.3
ALTO_LINEA = 1.15     # de una línea del nombre a la siguiente
ASCENSO = 0.905       # de la línea base a lo alto de la letra, en Arial
ALTO_ROLLO_CONTINUO = 40  # rollo sin troquel (la térmica del comprobante): alto de cada etiqueta
MAX_ROLLO_MM = 115    # más ancho que esto no es un rollo de etiquetas

_NOMBRE, _PRECIO = 8.0, 10.5   # mm de letra en la etiqueta de hoja; en las demás, en proporción
_PRECIO_MAX = 1.5              # el precio destaca, pero no aplasta al nombre
_NOMBRE_MAX = 1.4


@lru_cache(maxsize=1)
def _medidor():
    from fpdf import FPDF  # al usarlo: importarlo al abrir la app costaba ~150 ms
    return FPDF(unit="pt")


@lru_cache(maxsize=20000)
def ancho_texto(texto, negrita=True):
    """Ancho del texto con letra de tamaño 1."""
    pdf = _medidor()
    pdf.set_font("Helvetica", "B" if negrita else "", 100)
    return pdf.get_string_width(latin(texto)) / 100


def latin(texto):
    """Solo lo que las letras del PDF saben dibujar."""
    return str(texto).encode("latin-1", "replace").decode("latin-1")


def medidas_de(clave, papel=None, tamano="normal"):
    """Hoja y etiquetas en mm. `papel`: el rollo puesto en la impresora, que manda sobre la plantilla."""
    tpl = PLANTILLAS[plantilla_valida(clave)]
    ancho, alto, col, filas = tpl["pagina_ancho"], tpl["pagina_alto"], tpl["columnas"], tpl["filas"]
    if tpl["tipo"] == "rollo" and papel and papel["tipo"] == "rollo":
        ancho, alto = papel.get("util") or (papel["ancho"], papel["alto"])
        if papel["alto"] > MAX_ROLLO_MM:
            alto = min(alto, ALTO_ROLLO_CONTINUO)
    if tpl["tipo"] == "rollo" and tamano not in (None, "", "normal"):
        # 0.2.23 (Sofia): el alto elegido tambien aplica a los rollos
        # chicos: la etiqueta del rollo mide ese alto (el ancho es el
        # del rollo). Sin alto elegido, la medida de la plantilla.
        alto = alto_mm_de(tamano)
    mx, my = tpl["margen"]
    if tpl.get("etiqueta"):
        # Etiqueta de medida fija (hoja): la grilla va centrada en la página.
        w, h = ANCHO_ETIQUETA_MM, alto_mm_de(tamano)
        filas = int((alto - 2 * my) // h)  # las que caben con ese alto
        mx, my = (ancho - col * w) / 2, (alto - filas * h) / 2
    else:
        w, h = (ancho - 2 * mx) / col, (alto - 2 * my) / filas
    return {"tipo": tpl["tipo"], "pagina_ancho": ancho, "pagina_alto": alto, "columnas": col, "filas": filas,
            "por_hoja": col * filas, "ancho": w, "alto": h,
            "posicion": lambda i: (mx + i % col * w, my + i // col * h)}


def paginar(etiquetas, medidas):
    n = medidas["por_hoja"]
    return [etiquetas[i:i + n] for i in range(0, len(etiquetas), n)]


def _partir(nombre, max_ancho):
    """(líneas, si hubo que partir una palabra)."""
    lineas, partida = [], False
    for palabra in nombre.split():
        junto = f"{lineas[-1]} {palabra}" if lineas else palabra
        if ancho_texto(junto) <= max_ancho:
            lineas[-1:] = [junto]
            continue
        while ancho_texto(palabra) > max_ancho and len(palabra) > 1:
            partida = True
            n = next((k for k in range(len(palabra) - 1, 1, -1) if ancho_texto(palabra[:k]) <= max_ancho), 1)
            lineas.append(palabra[:n])
            palabra = palabra[n:]
        lineas.append(palabra)
    return lineas or [""], partida


def _nombre_que_cabe(nombre, ancho, alto, maximo):
    """La letra más grande con la que el nombre entra completo, en las líneas que haga falta."""
    mm = maximo
    while True:
        lineas, partida = _partir(nombre, ancho / mm)
        cabe = len(lineas) * ALTO_LINEA * mm <= alto and (not partida or mm <= maximo * 0.6)
        if cabe or mm <= 1:
            for k in range(1, 12):  # líneas parejas: que no quede una palabra corta sola al final
                parejas, corta = _partir(nombre, ancho / mm * (1 - k * 0.04))
                if len(parejas) > len(lineas) or corta:
                    break
                lineas = parejas
            return mm, lineas
        mm = max(1, mm * 0.97)


def disenar(et, ancho, alto):
    """Líneas de una etiqueta: [{parte, texto, negrita, mm (letra), ancho, x, base}] desde su esquina."""
    k = max(0.45, min(1.6, ancho / 67, alto / 43))
    pad = 2.5 * k if ancho > 60 else 2.0
    util = ancho - 2 * pad
    precio = min(_PRECIO * k, util / ancho_texto(et["precio"]))
    deposito = et.get("deposito")
    # Al pie, chico: el depósito y la fecha. «Impresa el» para que nadie la lea como vencimiento.
    fecha = f"Impresa el {et['fecha']}" if et.get("fecha") else None
    mf = min(2.6 * k, util / 2 / ancho_texto(fecha, False)) if fecha else 0
    sitio = util / 2 - 1 if fecha else util
    dep = min(3.6 * k, sitio / ancho_texto(deposito, False)) if deposito else 0
    pie = max(dep, mf) * ALTO_LINEA
    corto = (et.get("codigo_corto") or "").strip().upper()
    texto_corto = f"#{corto}" if corto else None
    mm_corto = min(4.2 * k, util / 3 / ancho_texto(texto_corto)) if texto_corto else 0
    alto_corto = mm_corto * ALTO_LINEA + 0.8 * k if texto_corto else 0
    libre = alto - 2 * pad - pie - alto_corto
    for _ in range(2):  # si el nombre quedó chico, el precio baja y le deja más lugar
        espacio = libre - precio - k
        nombre, lineas = _nombre_que_cabe(et["nombre"], util, espacio, min(_NOMBRE * k, _NOMBRE_MAX * precio))
        if precio <= _PRECIO_MAX * nombre:
            break
        precio = _PRECIO_MAX * nombre
    out, y = [], pad + alto_corto + (libre - precio - k - len(lineas) * ALTO_LINEA * nombre) / 2

    def linea(parte, texto, mm, base, negrita=True, x=None):
        w = ancho_texto(texto, negrita) * mm
        out.append({"parte": parte, "texto": texto, "negrita": negrita, "mm": mm, "ancho": w,
                    "x": (ancho - w) / 2 if x is None else x, "base": base})
    if texto_corto:
        linea("codigo_corto", texto_corto, mm_corto, pad + ASCENSO * mm_corto, x=pad)
    for texto in lineas:
        linea("nombre", texto, nombre, y + ASCENSO * nombre)
        y += ALTO_LINEA * nombre
    abajo = alto - pad - pie
    linea("precio", et["precio"], precio, abajo - 0.22 * precio)
    base_pie = alto - pad - 0.22 * max(dep, mf)
    if deposito:
        linea("deposito", deposito, dep, base_pie, negrita=False, x=pad if fecha else None)
    if fecha:
        linea("fecha", fecha, mf, base_pie, negrita=False,
              x=ancho - pad - ancho_texto(fecha, False) * mf if deposito else None)
    return out
