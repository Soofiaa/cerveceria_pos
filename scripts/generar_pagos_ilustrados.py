"""Genera las ilustraciones de metodos de pago del dialogo Cobrar.

Dibuja cada escena con Pillow (sin fotos ni logos de bancos) y las guarda
como PNG transparente en assets/pagos/, en dos formas con los mismos bytes:
<nombre>.png, que es la que muestra la app, y <nombre>.png.b64 en texto, su
respaldo como data URI (ver flet_app/pagos_view.py).

Uso:  python scripts/generar_pagos_ilustrados.py [--hoja /ruta/hoja.png]
"""

import argparse
import base64
import io
import os

from PIL import Image, ImageDraw, ImageFilter, ImageFont

# Se dibuja en unidades de la maqueta aprobada (96x64) a 10x y se reduce a
# 480x320: el suavizado sale del downscale, sin bordes dentados.
U = 10
ANCHO, ALTO = 96 * U, 64 * U
FINAL = (480, 320)

VERDE_CLARO, VERDE, VERDE_OSCURO = (168, 230, 176), (111, 191, 134), (46, 125, 79)
LILA_CLARO, LILA, LILA_OSCURO = (196, 174, 242), (123, 95, 199), (78, 55, 134)
AZUL_CLARO, AZUL, AZUL_OSCURO = (169, 215, 245), (67, 133, 201), (53, 97, 143)
ROSA_CLARO, ROSA, ROSA_OSCURO = (255, 217, 232), (236, 123, 160), (224, 90, 131)
AMARILLO_CLARO, AMARILLO, AMARILLO_OSCURO = (255, 227, 174), (237, 168, 58), (217, 138, 31)
DORADO, DORADO_CLARO, DORADO_BORDE = (246, 196, 83), (255, 217, 122), (217, 154, 38)
CREMA, BLANCO, OSCURO = (234, 255, 241), (255, 255, 255), (57, 67, 79)


def _fuente(size):
    for ruta in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
    ):
        if os.path.exists(ruta):
            return ImageFont.truetype(ruta, size)
    return ImageFont.load_default(size=size)


def _caja(x0, y0, x1, y1):
    return [x0 * U, y0 * U, x1 * U, y1 * U]


def _degradado(size, c1, c2):
    """Degradado diagonal c1 -> c2."""
    base = Image.linear_gradient("L").resize(size)
    capa = Image.new("RGB", size, c1)
    capa.paste(Image.new("RGB", size, c2), (0, 0), base)
    return capa.convert("RGBA")


def _rr_grad(img, box, radio, c1, c2):
    x0, y0, x1, y1 = [int(v) for v in box]
    mascara = Image.new("L", (x1 - x0, y1 - y0), 0)
    ImageDraw.Draw(mascara).rounded_rectangle(
        [0, 0, x1 - x0 - 1, y1 - y0 - 1], radius=radio * U, fill=255)
    img.paste(_degradado((x1 - x0, y1 - y0), c1, c2), (x0, y0), mascara)


def _sombra(img, cx=48, cy=57, rx=30, ry=4):
    capa = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(capa).ellipse(_caja(cx - rx, cy - ry, cx + rx, cy + ry),
                                 fill=(70, 40, 100, 42))
    img.alpha_composite(capa.filter(ImageFilter.GaussianBlur(3 * U // 2)))


def _rotada(img, angulo, dibujar):
    """Dibuja en una capa y la pega rotada sobre img (angulo en grados)."""
    capa = Image.new("RGBA", img.size, (0, 0, 0, 0))
    dibujar(capa, ImageDraw.Draw(capa))
    img.alpha_composite(capa.rotate(angulo, resample=Image.BICUBIC))


def _texto(d, cx, cy, texto, size, color):
    d.text((cx * U, cy * U), texto, font=_fuente(size * U), fill=color,
           anchor="mm")


def _moneda(d, cx, cy, r):
    d.ellipse(_caja(cx - r, cy - r, cx + r, cy + r), fill=DORADO,
              outline=DORADO_BORDE, width=int(2.2 * U))
    d.ellipse(_caja(cx - r + 2.4, cy - r + 2.4, cx + r - 2.4, cy + r - 2.4),
              outline=(255, 240, 200), width=int(1.4 * U))
    _texto(d, cx, cy + 0.4, "$", r * 1.15, (138, 90, 0))


def _billete(capa, d, x0, y0, x1, y1):
    _rr_grad(capa, _caja(x0, y0, x1, y1), 5, VERDE_CLARO, (79, 174, 109))
    d.rounded_rectangle(_caja(x0 + 5, y0 + 5, x1 - 5, y1 - 5), radius=3.5 * U,
                        outline=CREMA, width=int(1.8 * U))
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    d.ellipse(_caja(cx - 9.5, cy - 9.5, cx + 9.5, cy + 9.5), fill=CREMA)
    _texto(d, cx, cy + 0.5, "$", 14, VERDE_OSCURO)
    for px, py in ((x0 + 8, y0 + 8), (x1 - 8, y1 - 8)):
        d.ellipse(_caja(px - 2.6, py - 2.6, px + 2.6, py + 2.6),
                  fill=CREMA + (210,))


def _chip(d, x, y, w=15, h=11):
    d.rounded_rectangle(_caja(x, y, x + w, y + h), radius=2.4 * U,
                        fill=(255, 224, 138))
    d.line(_caja(x, y + h / 2, x + w, y + h / 2), fill=DORADO_BORDE,
           width=int(1.2 * U))
    d.line(_caja(x + w / 2, y, x + w / 2, y + h), fill=DORADO_BORDE,
           width=int(1.2 * U))


def _tarjeta(capa, d, x0, y0, x1, y1, c1, c2, banda):
    _rr_grad(capa, _caja(x0, y0, x1, y1), 8, c1, c2)
    d.rectangle(_caja(x0, y0 + 9, x1, y0 + 17.5), fill=banda + (190,))
    d.line(_caja(x0 + 7, y0 + 4.5, x0 + 30, y0 + 4.5), fill=BLANCO + (130,),
           width=int(2.6 * U))


def _destellos(d, puntos):
    for cx, cy, r, color in puntos:
        d.line(_caja(cx - r, cy, cx + r, cy), fill=color + (200,),
               width=int(1.8 * U))
        d.line(_caja(cx, cy - r, cx, cy + r), fill=color + (200,),
               width=int(1.8 * U))


def efectivo():
    img = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
    _sombra(img)
    _rotada(img, 9, lambda c, d: _billete(c, d, 9, 13, 72, 50))
    d = ImageDraw.Draw(img)
    _moneda(d, 78, 44, 11)
    _moneda(d, 63, 52, 7.5)
    _destellos(d, [(88, 14, 3, DORADO), (8, 10, 2.4, VERDE)])
    return img


def credito():
    img = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
    _sombra(img)
    d = ImageDraw.Draw(img)
    _tarjeta(img, d, 11, 10, 85, 54, LILA_CLARO, LILA, LILA_OSCURO)
    d = ImageDraw.Draw(img)
    _chip(d, 20, 36)
    for r in (6, 10.5):
        d.arc(_caja(66 - r, 41.5 - r, 66 + r, 41.5 + r), start=-55, end=55,
              fill=BLANCO, width=int(2.6 * U))
    _destellos(d, [(90, 8, 2.6, LILA_CLARO)])
    return img


def debito():
    img = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
    _sombra(img)

    def tarjeta(c, d):
        _tarjeta(c, d, 6, 19, 54, 50, AZUL_CLARO, AZUL, AZUL_OSCURO)
        _chip(d, 13, 36, 12, 9)

    _rotada(img, 11, tarjeta)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(_caja(53, 4, 88, 56), radius=6.5 * U, fill=OSCURO)
    d.rounded_rectangle(_caja(60, 11, 81, 27), radius=3 * U,
                        fill=(205, 239, 253))
    d.line([(64 * U, 19 * U), (68 * U, 23 * U), (76 * U, 14.5 * U)],
           fill=(46, 158, 98), width=int(2.8 * U), joint="curve")
    for fila, y in enumerate((35, 44)):
        for col, x in enumerate((63, 70.5, 78)):
            color = (127, 201, 143) if (fila, col) == (1, 1) else BLANCO
            d.ellipse(_caja(x - 2.5, y - 2.5, x + 2.5, y + 2.5), fill=color)
    return img


def transferencia():
    img = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
    _sombra(img, rx=24, cy=58)

    def flecha(d, x0, x1, y):
        d.line(_caja(x0, y, x1, y), fill=(46, 158, 98), width=int(3.6 * U))
        signo = 1 if x1 > x0 else -1
        d.line([(x1 - signo * 7) * U, (y - 7) * U, x1 * U, y * U,
                (x1 - signo * 7) * U, (y + 7) * U],
               fill=(46, 158, 98), width=int(3.6 * U), joint="curve")

    d = ImageDraw.Draw(img)
    flecha(d, 10, 29, 23)
    flecha(d, 86, 67, 42)
    _rr_grad(img, _caja(34, 3, 63, 58), 8.5, ROSA_CLARO, ROSA)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(_caja(39, 11, 58, 46), radius=4 * U, fill=BLANCO)
    d.ellipse(_caja(42, 14.5, 55, 27.5), fill=VERDE)
    _texto(d, 48.5, 21.4, "$", 10.5, BLANCO)
    for y, largo in ((34, 11), (39.5, 7)):
        d.line(_caja(43, y, 43 + largo, y), fill=(201, 184, 196),
               width=int(2.6 * U))
    d.ellipse(_caja(46, 50.5, 51, 55.5), fill=BLANCO + (220,))
    return img


def fiado():
    img = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
    _sombra(img, rx=26, cy=58)
    _rr_grad(img, _caja(23, 4, 68, 57), 6.5, AMARILLO_CLARO, AMARILLO)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(_caja(23, 4, 33.5, 57), radius=6.5 * U,
                        fill=AMARILLO_OSCURO + (165,))
    d.rectangle(_caja(29, 4, 33.5, 57), fill=AMARILLO_OSCURO + (165,))
    d.rounded_rectangle(_caja(38.5, 12, 62, 49), radius=3 * U, fill=BLANCO)
    for y, largo in ((20.5, 13), (27.5, 13), (34.5, 8.5)):
        d.line(_caja(43, y, 43 + largo, y), fill=(216, 189, 141),
               width=int(3 * U))
    # Lapiz rosado en diagonal, con punta y goma.
    _rotada(img, 0, lambda c, dd: None)  # capa vacia: mantiene el orden
    lapiz = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(lapiz)
    ld.rounded_rectangle(_caja(62, 42, 88, 49.5), radius=3 * U, fill=ROSA)
    ld.polygon([(62 * U, 42 * U), (53 * U, 45.75 * U), (62 * U, 49.5 * U)],
               fill=(255, 230, 200))
    ld.polygon([(56.5 * U, 44.2 * U), (53 * U, 45.75 * U), (56.5 * U, 47.3 * U)],
               fill=OSCURO)
    ld.rectangle(_caja(84, 42, 88, 49.5), fill=ROSA_CLARO)
    img.alpha_composite(lapiz.rotate(38, resample=Image.BICUBIC,
                                     center=(72 * U, 46 * U)))
    return img


def mixto():
    img = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
    _sombra(img)
    _rotada(img, 7, lambda c, d: _billete(c, d, 4, 18, 58, 50))

    def tarjeta(c, d):
        _tarjeta(c, d, 43, 12, 92, 47, LILA_CLARO, LILA, LILA_OSCURO)
        _chip(d, 50, 33, 12, 9)

    _rotada(img, -7, tarjeta)
    d = ImageDraw.Draw(img)
    d.ellipse(_caja(38, 20, 58, 40), fill=BLANCO)
    d.ellipse(_caja(38, 20, 58, 40), outline=(228, 218, 245),
              width=int(1.6 * U))
    _texto(d, 48, 30.4, "+", 15, LILA)
    return img


ESCENAS = {
    "efectivo": efectivo,
    "credito": credito,
    "debito": debito,
    "transferencia": transferencia,
    "fiado": fiado,
    "mixto": mixto,
}


def generar(destino):
    os.makedirs(destino, exist_ok=True)
    imagenes = {}
    for nombre, dibujar in ESCENAS.items():
        img = dibujar().resize(FINAL, Image.LANCZOS)
        imagenes[nombre] = img
        buf = io.BytesIO()
        # Paleta de 256 colores: el degradado pastel no se nota y el .b64
        # baja de ~340 KB a ~65 KB entre las seis.
        img.quantize(256, method=Image.FASTOCTREE).save(
            buf, format="PNG", optimize=True)
        texto = base64.encodebytes(buf.getvalue()).decode("ascii")
        with open(os.path.join(destino, f"{nombre}.png.b64"), "w",
                  encoding="ascii") as f:
            f.write(texto)
        with open(os.path.join(destino, f"{nombre}.png"), "wb") as f:
            f.write(buf.getvalue())
        print(f"{nombre}: {len(buf.getvalue())} bytes PNG")
    return imagenes


def hoja_contacto(imagenes, ruta):
    """Grilla 3x2 sobre fondos pastel para revisar el render a ojo."""
    fondos = [(253, 238, 244), (238, 233, 251), (227, 240, 251),
              (226, 244, 232), (253, 240, 215), (251, 231, 228)]
    hoja = Image.new("RGB", (FINAL[0] * 3, FINAL[1] * 2), BLANCO)
    for i, (nombre, img) in enumerate(imagenes.items()):
        x, y = (i % 3) * FINAL[0], (i // 3) * FINAL[1]
        hoja.paste(Image.new("RGB", FINAL, fondos[i]), (x, y))
        hoja.paste(img, (x, y), img)
        ImageDraw.Draw(hoja).text((x + 18, y + FINAL[1] - 42), nombre,
                                  font=_fuente(34), fill=(70, 50, 79))
    hoja.save(ruta)
    print(f"hoja de contacto: {ruta}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hoja", help="ruta PNG de la hoja de contacto")
    args = parser.parse_args()
    raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    imagenes = generar(os.path.join(raiz, "assets", "pagos"))
    if args.hoja:
        hoja_contacto(imagenes, args.hoja)
