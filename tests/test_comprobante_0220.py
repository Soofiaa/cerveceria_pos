"""0.2.20: continuacion del nombre alineada bajo el nombre y logo un poco mas grande.

Foto de Sofia (comprobante real 24-12-2026): «1500ml» quedaba pegado al borde
izquierdo, debajo del «1 x», y el logo se veia chico con «SUPERMERCADO» ilegible.
"""
import base64
import io
import os

import pytest
from PIL import Image

from flet_app import boletas as bol


def _data(items, logo_b64=""):
    total = sum(i["line_total"] for i in items)
    return {
        "business_name": "Supermercado El Prado", "rut": "", "address": "", "phone": "",
        "logo_b64": logo_b64, "sale_id": 1, "created_at": "2026-12-24 18:17:00",
        "items": items, "subtotal": total, "descuento": 0, "descuento_motivo": None,
        "redondeo": 0, "deposito_envases": 0, "devolucion_envases": 0, "propina": 0,
        "total": total, "pay_method": "debito", "pay_label": "Tarjeta de débito",
        "received": None, "change": None, "pagos": [], "mixto": [],
        "dte_estado": None, "dte_folio": None,
    }


def _item(name, qty=1, total=5500, modo="unidad"):
    return {"name": name, "qty": qty, "unit_price": total, "line_total": total, "sale_mode": modo}


@pytest.mark.parametrize("cols", [42, 32])
def test_continuacion_del_nombre_bajo_el_nombre_no_bajo_la_cantidad(cols):
    data = _data([_item("Vino Gato Navegado Botellon 1500ml")])
    lineas = bol.receipt_text(data, cols).splitlines()
    i = next(n for n, l in enumerate(lineas) if "Vino Gato" in l)
    assert lineas[i].startswith("1 x Vino Gato")
    assert lineas[i].rstrip().endswith("$5.500")
    # La continuacion lleva la sangria del «1 x » (4 espacios), no va al borde.
    assert lineas[i + 1].startswith("    ")
    assert lineas[i + 1].strip()
    assert all(len(l) <= cols for l in lineas)


def test_sangria_crece_con_la_cantidad():
    data = _data([_item("Producto con nombre muy largo que sigue y sigue", qty=12, total=12000)])
    lineas = bol.receipt_text(data, 42).splitlines()
    i = next(n for n, l in enumerate(lineas) if "Producto con nombre" in l)
    assert lineas[i].startswith("12 x Producto")
    assert lineas[i + 1].startswith("     ")  # «12 x » son 5 caracteres
    assert not lineas[i + 1].startswith("      ")


def test_producto_por_peso_continua_bajo_su_nombre():
    # En peso el nombre va primero: su continuacion parte en el borde, bajo el nombre.
    data = _data([_item("Pan Amasado Integral Con Semillas De La Casa", qty=1083, total=2600, modo="peso")])
    lineas = bol.receipt_text(data, 42).splitlines()
    i = next(n for n, l in enumerate(lineas) if "Pan Amasado" in l)
    assert lineas[i].startswith("Pan Amasado")
    assert lineas[i + 1] and not lineas[i + 1].startswith(" ")
    assert all(len(l) <= 42 for l in lineas)


def test_nombre_corto_no_cambia():
    data = _data([_item("Pan", total=1000)])
    lineas = bol.receipt_text(data, 42).splitlines()
    i = next(n for n, l in enumerate(lineas) if l.startswith("1 x Pan"))
    assert lineas[i].rstrip().endswith("$1.000")
    assert lineas[i + 1].startswith("=")


def _logo_b64(size=(600, 600)):
    buf = io.BytesIO()
    Image.new("RGB", size, (30, 30, 30)).save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def test_logo_un_poco_mas_grande_en_ambos_papeles():
    # Antes: 80 mm -> (40, 22) y 58 mm -> (32, 18). Un poco mas, sin gastar papel de mas.
    assert bol._logo_mm(80) == (48.0, 26.0)
    assert bol._logo_mm(58) == (38.0, 21.0)


@pytest.mark.parametrize("papel,cols,ancho_px", [(80, 42, 384), (58, 32, 304)])
def test_logo_termico_y_pdf_usan_el_tamano_nuevo(tmp_path, papel, cols, ancho_px):
    data = _data([_item("Pan", total=1000)], logo_b64=_logo_b64())
    esc = bol.escpos_bytes(data, cols)
    assert b"\x1dv0" in esc
    # El raster GS v 0 declara ancho en bytes y alto en px: el logo cuadrado
    # queda acotado por el alto nuevo (26 mm -> 208 px en 80; 21 mm -> 168 en 58).
    alto_px = 208 if papel == 80 else 168
    cabecera = esc[esc.index(b"\x1dv0") + 3: esc.index(b"\x1dv0") + 8]
    assert cabecera[0] == 0
    assert cabecera[1] + 256 * cabecera[2] == (alto_px + 7) // 8
    assert cabecera[3] + 256 * cabecera[4] == alto_px
    pdf = bol.build_pdf(data, str(tmp_path / f"c{papel}.pdf"), paper_mm=papel)
    assert os.path.getsize(pdf) > 0
