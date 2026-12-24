"""Regenera los assets del manual visual que muestra el botón Ayuda.

Uso (con PyMuPDF y Pillow instalados, no van en la app):
    python scripts/generar_manual_ayuda.py <ruta-al-manual.pdf>

Deja en assets/manual/: pagina-01.webp ... pagina-NN.webp (1200 px de
ancho, calidad 75), manual-mi-pos.pdf (original, para abrir/imprimir) y
texto_paginas.py se pega a mano en flet_app/ayuda.py (TEXTO_PAGINAS),
porque el build prohíbe .json/.txt/.md dentro del paquete.
"""

import base64
import io
import zipfile
import shutil
import sys
from pathlib import Path

import fitz  # PyMuPDF, solo para regenerar; la app no lo usa
from PIL import Image

ANCHO = 1200
CALIDAD = 69  # con 71, las 26 páginas de la 0.2.12 pasaban los 3,5 MB que admite test_ayuda


def main():
    pdf = Path(sys.argv[1])
    destino = Path(__file__).parent.parent / "assets" / "manual"
    destino.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(pdf)
    textos = []
    total = 0
    for i, pagina in enumerate(doc, 1):
        zoom = ANCHO / pagina.rect.width
        pix = pagina.get_pixmap(matrix=fitz.Matrix(zoom, zoom))
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        ruta = destino / f"pagina-{i:02d}.webp"
        img.save(ruta, "WEBP", quality=CALIDAD, method=6)
        total += ruta.stat().st_size
        textos.append(pagina.get_text())
        print(ruta.name, ruta.stat().st_size // 1024, "KB")
    shutil.copyfile(pdf, destino / "manual-mi-pos.pdf")
    # En el repo solo viaja texto: manual.b64 = zip(páginas + PDF) en base64.
    # La app lo extrae a ~/MiPOS/manual-ayuda al abrir Ayuda.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for archivo in sorted(destino.iterdir()):
            if archivo.suffix in (".webp", ".pdf"):
                z.writestr(archivo.name, archivo.read_bytes())
    b64 = base64.b64encode(buf.getvalue()).decode()
    (destino / "manual.b64").write_text(
        "\n".join(b64[i:i+100] for i in range(0, len(b64), 100)) + "\n")
    print("manual.b64", len(b64) // 1024, "KB")
    (destino / "texto_paginas.py").write_text(
        "TEXTO_PAGINAS = " + repr(textos) + "\n", encoding="utf-8")
    print(f"{len(doc)} páginas, imágenes {total // 1024} KB, "
          f"PDF {pdf.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
