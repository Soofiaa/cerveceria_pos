"""0.2.10: comprobante compacto elegido por Sofia (58 y 80 mm). Sin numero de venta en ninguna parte."""

import itertools
import re
import sys
import types

import pytest

from core import config as core_config
from core import fiado_service as fs
from core import product_service as ps
from core import sales_service as ss
from core import ticket_service as ts
from flet_app import boletas as bol
from tests.test_flet_boletas import _pdf_content, _pdf_lines, _pdf_text

NEGOCIO = {"business_name": "Almacén Ñandú", "rut": "76.123.456-7", "address": "Av. Providencia 1234, Santiago",
           "phone": "+56 9 1234 5678"}
FECHA = re.compile(r"^\d{2}-\d{2}-\d{4} \d{2}:\d{2}$")
_codigos = itertools.count(1)
ANCHOS = pytest.mark.parametrize("cols", [32, 42])


def _venta(lineas=(("Full", 1300, 1),), medio="efectivo", **kw):
    tid = ts.create_ticket("Ticket 1")
    for nombre, precio, cant in lineas:
        pid = ps.create_product(name=nombre, sale_price=precio, barcode=f"99{next(_codigos)}", stock=100)
        ts.add_item(tid, pid, cant, precio)
    return ss.cobrar_ticket(tid, medio, **kw)[0]


def _lineas(sale_id, cols, recibido=None, cfg=NEGOCIO):
    return bol.receipt_text(bol.build_receipt(sale_id, received=recibido, cfg=cfg), cols).splitlines()


def _centrada(linea, cols):
    izq = len(linea) - len(linea.lstrip())
    return abs(izq - (cols - len(linea.strip())) / 2) <= 1


@ANCHOS
def test_el_ticket_completo_queda_como_la_maqueta(temp_db, cols):
    lineas = _lineas(_venta(), cols, 2000)
    assert all(len(x) <= cols for x in lineas)
    limpio = [re.sub(r"\s{2,}", " | ", x.strip()) for x in lineas]
    encabezado = limpio[:limpio.index("Comprobante de venta")]
    assert encabezado[0] == "Almacén Ñandú"
    assert " · ".join(encabezado[1:]) == "RUT 76.123.456-7 · Av. Providencia 1234, Santiago · +56 9 1234 5678"
    resto = limpio[len(encabezado):]
    disclaimer = resto.index("No válido como boleta tributaria")
    assert disclaimer == 1 and FECHA.match(resto[2])
    assert set(resto[3]) == {"-"}
    assert resto[4] == "1 x Full | $1.300"
    assert set(resto[5]) == {"="}
    assert resto[6:] == ["TOTAL | $1.300", "Efectivo · Recibido $2.000", "Vuelto $700", bol.THANKS]


@ANCHOS
def test_sin_numero_de_venta_y_con_la_fecha_centrada(temp_db, cols):
    for _ in range(3):  # que el numero no se confunda con una cantidad
        sale_id = _venta()
    lineas = _lineas(sale_id, cols, 2000)
    assert not any("N°" in x or "Nº" in x for x in lineas)
    fecha = next(x for x in lineas if FECHA.match(x.strip()))
    assert _centrada(fecha, cols)


@ANCHOS
def test_encabezado_solo_con_los_datos_configurados(temp_db, cols):
    sale_id = _venta()
    lineas = _lineas(sale_id, cols, cfg={"business_name": "", "rut": None, "address": " ", "phone": ""})
    assert [x.strip() for x in lineas[:2]] == ["Mi POS", "Comprobante de venta"]
    lineas = _lineas(sale_id, cols, cfg={"business_name": "Lo Full", "phone": 912345678})
    assert [x.strip() for x in lineas[:3]] == ["Lo Full", "912345678", "Comprobante de venta"]
    assert all(_centrada(x, cols) for x in lineas[:4])


@ANCHOS
def test_nombre_largo_se_envuelve_sin_descuadrar_montos(temp_db, cols):
    largo = "Cerveza artesanal rubia de trigo del sur botella retornable 1 litro"
    lineas = _lineas(_venta(((largo, 12500, 3), ("Pan", 100, 1))), cols, 40000)
    assert all(len(x) <= cols for x in lineas)
    con_monto = [x for x in lineas if x.endswith("$37.500") or x.endswith("$100")]
    assert len(con_monto[0]) == len(con_monto[1]) == cols  # misma columna de la derecha
    i = lineas.index(con_monto[0])
    bloque = lineas[i:lineas.index(con_monto[1])]
    assert len(bloque) > 1 and all("$" not in x for x in bloque[1:])
    assert " ".join(" ".join(bloque).replace("$37.500", " ").split()) == f"3 x {largo}"


@ANCHOS
def test_granel_va_en_una_linea_con_su_peso(temp_db, cols):
    pid = ps.create_product(name="Pan amasado", sale_price=2400, barcode="88", stock=10000, sale_mode="peso")
    tid = ts.create_ticket("T")
    ts.add_item(tid, pid, 417, 2400)
    sale_id = ss.cobrar_ticket(tid, "debito")[0]
    linea = next(x for x in _lineas(sale_id, cols) if x.startswith("Pan amasado"))
    assert re.sub(r"\s{2,}", " | ", linea) == "Pan amasado 0,417 kg | $1.001"


@ANCHOS
def test_descuento_y_propina_salen_solo_si_existen(temp_db, tmp_path, monkeypatch, cols):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config({**core_config.DEFAULT_CONFIG, "propina_enabled": True})
    simple = "\n".join(_lineas(_venta(), cols))
    assert not re.search("Subtotal|Descuento|Propina", simple)
    sale_id = _venta((("Full", 10000, 1),), "debito", descuento_tipo="porcentaje", descuento_valor=10, propina=900)
    limpio = [re.sub(r"\s{2,}", " | ", x) for x in _lineas(sale_id, cols)]
    i = limpio.index("Subtotal | $10.000")
    assert limpio[i:i + 3] == ["Subtotal | $10.000", "Descuento | -$1.000", "Propina | +$900"]
    assert set(limpio[i + 3]) == {"="} and limpio[i + 4] == "TOTAL | $9.900"
    assert limpio[i + 5] == "Tarjeta de débito"


@ANCHOS
def test_mixto_dividido_y_fiado_conservan_su_detalle(temp_db, cols):
    mixto = [re.sub(r"\s{2,}", " | ", x.strip()) for x in
             _lineas(_venta((("Full", 1300, 1),), "mixto", monto_efectivo=300), cols)]
    i = mixto.index("TOTAL | $1.300")
    assert mixto[i + 1:i + 4] == ["Mixto (efectivo + tarjeta)", "Efectivo | $300", "Tarjeta | $1.000"]
    cid = fs.create_cliente("Rosa")
    fiado = [x.strip() for x in _lineas(_venta(medio="fiado", cliente_fiado_id=cid), cols)]
    assert fiado[-2:] == ["Fiado", bol.THANKS]
    tid = ts.create_ticket("T")
    ts.add_item(tid, ps.create_product(name="Pizza", sale_price=9000, barcode="77", stock=5), 1, 9000)
    dividida = ss.cobrar_por_monto(tid, [{"medio": "efectivo", "monto": 4000},
                                                {"medio": "debito", "monto": 5000}])[0]
    texto = [re.sub(r"\s{2,}", " | ", x.strip()) for x in _lineas(dividida, cols)]
    i = texto.index("Cuenta dividida")
    assert texto[i + 1:i + 3] == ["1. Efectivo | $4.000", "2. Tarjeta de débito | $5.000"]


def test_ni_el_correo_ni_el_pdf_muestran_el_numero(temp_db, tmp_path, monkeypatch):
    data = bol.build_receipt(_venta(), received=2000, cfg=NEGOCIO)
    data["sale_id"] = 98765
    monkeypatch.setattr(bol, "boletas_dir", lambda: str(tmp_path))
    ruta = bol.build_pdf(data)
    with open(ruta, "rb") as f:
        assert b"98765" not in f.read()
    assert "98765" not in ruta.rsplit("/", 1)[-1]
    assert "98765" not in bol.email_subject(data) + bol.email_body(data) + _pdf_text(ruta)


@pytest.mark.parametrize("mm", [58, 80])
def test_pdf_total_mas_grande_letra_chica_y_poco_margen_arriba(temp_db, tmp_path, mm):
    data = bol.build_receipt(_venta(), received=2000, cfg=NEGOCIO)
    ruta = bol.build_pdf(data, str(tmp_path / "c.pdf"), paper_mm=mm)
    lineas = _pdf_lines(ruta)
    tam = {texto.strip(): size for size, texto in lineas}
    normal = next(s for t, s in tam.items() if t.startswith("1 x Full"))
    assert tam["TOTAL"] > normal and tam["$1.300"] > normal
    assert tam["Comprobante de venta"] < normal and tam["No válido como boleta tributaria"] < normal
    with open(ruta, "rb") as f:
        crudo = f.read()
    alto = float(re.search(rb"/MediaBox \[0 0 [\d.]+ ([\d.]+)\]", crudo).group(1)) / 72 * 25.4
    assert alto <= 4 * len(bol.receipt_blocks(data, bol.COLS_BY_PAPER[mm])) + 8  # papel justo
    primera = float(re.search(r"BT [\d.]+ ([\d.]+) Td", _pdf_content(ruta)[1]).group(1)) / 72 * 25.4
    assert alto - primera <= 6  # base de la primera linea: 2 mm de margen y su propia altura


def test_escpos_parte_imprimiendo_y_no_corta_el_nombre_del_negocio(temp_db):
    cfg = dict(NEGOCIO, business_name="Almacén y Panadería Los Tres Hermanos")
    data = bol.build_receipt(_venta(), received=2000, cfg=cfg)
    payload = bol.escpos_bytes(data, 42)
    assert "Almacén y Panadería Los Tres Hermanos".encode("cp850") in payload
    primera = payload.index("Almacén".encode("cp850"))
    assert b"\n" not in payload[:primera] and b"\x1bd" not in payload[:primera]  # nada en blanco antes


class _DC:
    """Impresora de Windows falsa: guarda (x, y, texto, alto de letra)."""

    def __init__(self):
        self.escrito, self.fuente = [], None

    def CreatePrinterDC(self, _n): pass
    def GetDeviceCaps(self, i): return {8: 576, 90: 203}[i]
    def StartDoc(self, nombre): self.doc = nombre
    def StartPage(self): pass
    def EndPage(self): pass
    def EndDoc(self): pass
    def DeleteDC(self): pass
    def SelectObject(self, f): self.fuente = f
    def GetTextExtent(self, t): return (int(len(t) * abs(self.fuente["height"]) * 0.55), abs(self.fuente["height"]))
    def TextOut(self, x, y, t): self.escrito.append((x, y, t, abs(self.fuente["height"])))


@ANCHOS
def test_windows_dibuja_centrado_y_alineado_a_la_derecha(temp_db, monkeypatch, cols):
    dc = _DC()
    monkeypatch.setitem(sys.modules, "win32ui", types.SimpleNamespace(CreateDC=lambda: dc, CreateFont=dict))
    data = bol.build_receipt(_venta(), received=2000, cfg=NEGOCIO)
    bol.print_windows_gdi(data, "Termica", cols)
    assert min(y for _x, y, _t, _h in dc.escrito) == 0  # nada de aire propio arriba
    por_texto = {t.strip(): (x, h, len(t.strip()) * h * 0.55) for x, _y, t, h in dc.escrito}
    normal = por_texto[next(t for t in por_texto if t.startswith("1 x Full"))][1]
    ancho = int(cols * normal * 0.55)
    x, h, w = por_texto["Comprobante de venta"]
    assert h < normal and abs(x + w / 2 - ancho / 2) <= normal
    x, h, w = por_texto["$1.300"]
    assert h > normal and abs(x + w - ancho) <= normal
    assert all(x >= 0 and x + len(t) * h * 0.55 <= 576 + 1 for x, _y, t, h in dc.escrito)
    assert str(data["sale_id"]) not in dc.doc


@pytest.mark.parametrize("mm", [58, 80])
def test_el_pdf_queda_centrado_en_el_papel(temp_db, tmp_path, mm, monkeypatch):
    """El detalle ocupa el papel con el mismo aire a cada lado."""
    from fpdf import FPDF
    xs, real = [], FPDF.cell
    monkeypatch.setattr(FPDF, "cell", lambda self, w, h, txt, *a, **k: (
        xs.append((self.get_x(), self.get_x() + w)), real(self, w, h, txt, *a, **k))[1])
    bol.build_pdf(bol.build_receipt(_venta(), received=2000, cfg=NEGOCIO), str(tmp_path / "c.pdf"), mm)
    izquierda, derecha = min(a for a, _b in xs), mm - max(b for _a, b in xs)
    assert abs(izquierda - derecha) < 0.5
