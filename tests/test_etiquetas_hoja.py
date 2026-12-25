"""Etiquetas grandes sin código, en carta, oficio o A4, con vista previa. Nunca imprime de verdad."""
import re
import sys
import types
import zlib

import pytest

from core import config as core_config
from core import etiquetas_service as etq
from core import product_service as ps
from core import session as core_session
from flet_app import etiquetas_impresora as ei
from flet_app import etiquetas_pdf as ep
from flet_app.etiquetas_diseno import ancho_texto, disenar, medidas_de, paginar

LARGO = "Mermelada artesanal de frambuesa con stevia edición especial del campo chileno 500 gramos"
HOJAS = {"carta": (215.9, 279.4, 7), "oficio": (215.9, 330.2, 9), "a4": (210.0, 297.0, 8)}  # 0.2.21: etiqueta fija 5,8 x 3,4 cm


def _et(nombre="Cerveza", precio="$1.500", **kw):
    return dict({"id": 1, "nombre": nombre, "precio": precio, "deposito": None, "barcode": "7800001",
                 "es_pack": False, "sale_mode": "unidad"}, **kw)


def _hojas_pdf(pdf):
    """Por página: (medida en mm, [textos], cantidad de rectángulos)."""
    flujos = [zlib.decompress(m) for m in re.findall(rb"/FlateDecode[^>]*>>\s*stream\n(.*?)\nendstream", pdf, re.S)]
    medidas = [tuple(round(float(x) * 25.4 / 72, 1) for x in m.split()[2:])
               for m in re.findall(rb"/MediaBox\s*\[([\d. ]+)\]", pdf)]
    flujos = [f for f in flujos if b" Tf" in f]
    out = []
    for i, f in enumerate(flujos):
        textos = [t.decode("latin-1").replace("\\(", "(").replace("\\)", ")")
                  for t in re.findall(rb"\((.*?)(?<!\\)\) Tj", f)]
        out.append((medidas[min(i, len(medidas) - 1)], textos, len(re.findall(rb" re\b", f))))
    return out


# ---------- hojas ----------
@pytest.mark.parametrize("hoja", HOJAS)
def test_pdf_con_la_medida_exacta_y_tres_por_fila(hoja):
    ancho, alto, filas = HOJAS[hoja]
    por_hoja = 3 * filas
    paginas = _hojas_pdf(ep.generar_pdf_etiquetas([_et(f"P{i}") for i in range(por_hoja + 1)], hoja))
    assert [p[0] for p in paginas] == [(ancho, alto)] * 2
    assert [len(p[1]) for p in paginas] == [2 * por_hoja, 2]  # nombre y precio, nada mas
    assert [p[2] for p in paginas] == [por_hoja, 1]           # un borde por etiqueta y ninguna barra
    m = medidas_de(hoja)
    assert (m["columnas"], m["filas"]) == (3, filas)


@pytest.mark.parametrize("hoja", HOJAS)
def test_etiquetas_dentro_de_lo_que_una_impresora_comun_alcanza(hoja):
    m = medidas_de(hoja)
    assert (m["ancho"], m["alto"]) == (58.0, 34.0)  # 0.2.21: 5,8 x 3,4 cm
    ultima = m["posicion"](3 * m["filas"] - 1)
    assert m["posicion"](0)[0] >= 5 and m["posicion"](0)[1] >= 5
    assert ultima[0] + m["ancho"] <= m["pagina_ancho"] - 5 + .01
    assert ultima[1] + m["alto"] <= m["pagina_alto"] - 5 + .01


def test_oficio_trae_mas_filas_que_carta():
    assert medidas_de("oficio")["filas"] > medidas_de("carta")["filas"]


@pytest.mark.parametrize("copias, hojas", [([1], 1), ([21], 1), ([22], 2), ([10, 5, 3], 1), ([100, 9], 6)])
def test_hojas_totales_con_productos_y_copias_variados(copias, hojas):
    ets = etq.expandir_etiquetas([_et(id=i) for i in range(len(copias))], dict(enumerate(copias)))
    assert len(paginar(ets, medidas_de("carta"))) == hojas


# ---------- diseño ----------
@pytest.mark.parametrize("medida", [(67.6, 44.9), (66.7, 41), (50, 30), (58, 40), (40, 25), (100, 50)])
@pytest.mark.parametrize("nombre", ["Té", "Cerveza", LARGO, "Supercalifragilisticoespialidosoextraordinariamente 1L"])
@pytest.mark.parametrize("precio", ["$990", "$99.990", "$99.990 / kilo"])
@pytest.mark.parametrize("deposito", [None, "+ depósito $1.000"])
@pytest.mark.parametrize("fecha", [None, "24-12-2026"])
def test_nada_se_corta_ni_se_sale_y_queda_nivelado(medida, nombre, precio, deposito, fecha):
    ancho, alto = medida
    lineas = disenar(_et(nombre, precio, deposito=deposito, fecha=fecha), ancho, alto)
    pie = [ln for ln in lineas if ln["parte"] in ("deposito", "fecha")]
    assert [ln["texto"] for ln in pie] == [t for t in (deposito, fecha and "Impresa el 24-12-2026") if t]
    if len(pie) == 2:  # van en la misma linea, uno a cada lado
        assert pie[0]["base"] == pie[1]["base"] and pie[0]["x"] + pie[0]["ancho"] < pie[1]["x"]
        lineas.remove(pie[1])
    nombres = [ln for ln in lineas if ln["parte"] == "nombre"]
    (p,) = [ln for ln in lineas if ln["parte"] == "precio"]
    assert "".join(ln["texto"] for ln in nombres).replace(" ", "") == nombre.replace(" ", "")  # completo
    assert p["texto"] == precio
    anterior = 0
    for ln in lineas:
        assert ln["x"] >= 1 and ln["x"] + ln["ancho"] <= ancho - 1 + .01
        arriba, abajo = ln["base"] - .75 * ln["mm"], ln["base"] + .22 * ln["mm"]
        assert arriba >= anterior - .01 and abajo <= alto - 1 + .01  # sin pisarse ni salirse
        anterior = ln["base"]
    assert .6 <= p["mm"] / nombres[0]["mm"] <= 1.6  # ninguno aplasta al otro


def test_en_hoja_se_lee_de_lejos():
    """0.2.21, etiqueta más chica: nombre largo y precio por kilo siguen legibles."""
    m = medidas_de("carta")
    for et, nombre_min in ((_et("Queso Gouda Laminado", "$12.990 / kilo", fecha="24-12-2026"), 6), (_et(LARGO, "$12.990", fecha="24-12-2026"), 4)):
        lineas = disenar(et, m["ancho"], m["alto"])
        assert min(ln["mm"] for ln in lineas if ln["parte"] == "nombre") >= nombre_min
        assert next(ln["mm"] for ln in lineas if ln["parte"] == "precio") >= 5.5


def test_rollos_mismo_diseno_sin_codigo():
    for rollo, medida in (("rollo_50x30", (50, 30)), ("rollo_58x40", (58, 40))):
        paginas = _hojas_pdf(ep.generar_pdf_etiquetas([_et(), _et()], rollo))
        assert [p[0] for p in paginas] == [medida] * 2
        assert [p[1] for p in paginas] == [["Cerveza", "$1.500"]] * 2


def test_no_deja_una_silaba_sola_al_final():
    m = medidas_de("oficio")
    lineas = [ln for ln in disenar(_et(LARGO), m["ancho"], m["alto"]) if ln["parte"] == "nombre"]
    assert min(ln["ancho"] for ln in lineas) >= .45 * max(ln["ancho"] for ln in lineas)


# ---------- impresora ----------
class DC:
    """Impresora falsa a 300 puntos por pulgada, con papel (mm) y margenes que no imprime."""

    def __init__(self, ancho, alto, margen=0):
        def px(mm): return round(mm * 300 / 25.4)
        self.px = {88: 300, 90: 300, 110: px(ancho), 111: px(alto), 112: px(margen), 113: px(margen),
                   8: px(ancho - 2 * margen), 10: px(alto - 2 * margen)}
        self.paginas, self.eventos, self.letra = [], [], None

    def CreatePrinterDC(self, nombre): self.nombre = nombre
    def GetDeviceCaps(self, n): return self.px[n]
    def SelectObject(self, f): self.letra = f

    def GetTextExtent(self, t):
        return (round(ancho_texto(t, self.letra["weight"] == 700) * -self.letra["height"]), -self.letra["height"])

    def SetBkMode(self, m): assert m == 1
    def StartDoc(self, t): self.eventos.append("inicio")
    def EndDoc(self): self.eventos.append("fin")
    def AbortDoc(self): self.eventos.append("anulado")
    def DeleteDC(self): pass
    def StartPage(self): self.paginas.append(([], []))
    def EndPage(self): pass
    def TextOut(self, x, y, t): self.paginas[-1][0].append((x, y, t, self.GetTextExtent(t)[0], -self.letra["height"]))
    def FillSolidRect(self, r, c): self.paginas[-1][1].append(r)


def _con(monkeypatch, dc):
    monkeypatch.setitem(sys.modules, "win32ui", types.SimpleNamespace(CreateDC=lambda: dc, CreateFont=dict))
    return dc


@pytest.mark.parametrize("papel, espera", [
    ((216, 279), "carta"), ((215.9, 330.2), "oficio"), ((216, 340), "oficio"), ((215.9, 355.6), "oficio"),
    ((210, 297), "a4"), ((50, 30), "rollo"), ((80, 297), "rollo"), ((148, 210), None), ((279, 216), None)])
def test_reconoce_el_papel_de_la_impresora(monkeypatch, papel, espera):
    _con(monkeypatch, DC(*papel))
    assert ei.papel_de("X")["tipo"] == espera


def test_canon_con_papel_carta_imprime_la_grilla_completa(monkeypatch):
    dc = _con(monkeypatch, DC(216, 279, margen=5))
    ets = [_et(f"Producto {i}", f"${i}.990 / kilo") for i in range(10, 30)]
    ei.imprimir(ets, "Canon G3000 series", "carta")
    assert [len(t) for t, _b in dc.paginas] == [40]  # 0.2.21: 21 por hoja carta, caben las 20 and dc.eventos == ["inicio", "fin"]
    assert dc.nombre == "Canon G3000 series"
    for textos, bordes in dc.paginas:
        for x, y, _t, w, h in textos:
            assert x >= 0 and x + w <= dc.px[8] and y >= 0 and y + h <= dc.px[10]
        for izq, t, r, b in bordes:
            assert izq >= 0 and r <= dc.px[8] and t >= 0 and b <= dc.px[10]


def test_con_mas_margen_que_la_hoja_el_borde_no_se_pierde(monkeypatch):
    dc = _con(monkeypatch, DC(216, 279, margen=9))
    ei.imprimir([_et()] * 18, "X", "carta")
    for izq, t, r, b in dc.paginas[0][1]:
        assert 0 <= izq < r <= dc.px[8] and 0 <= t < b <= dc.px[10]


def test_impresion_directa_y_pdf_muestran_lo_mismo(monkeypatch):
    dc = _con(monkeypatch, DC(216, 279, margen=5))
    ets = [_et("Queso Gouda", "$9.990 / kilo"), _et(LARGO), _et("Pack 6 Bebidas", "$5.990", es_pack=True)] * 7
    ei.imprimir(ets, "Canon", "carta")
    assert [[t[2] for t in textos] for textos, _b in dc.paginas] == \
        [p[1] for p in _hojas_pdf(ep.generar_pdf_etiquetas(ets, "carta"))]


@pytest.mark.parametrize("papel, elegido, dice", [
    ((216, 279), "rollo_50x30", ["Canon", "usa hojas", "elige Carta", "impresora de etiquetas"]),
    ((50, 30), "carta", ["Canon", "rollo", "50 × 30", "elige un rollo", "impresora de hojas"]),
    ((216, 279), "oficio", ["Canon", "papel Carta", "elegiste Oficio", "Windows"]),
    ((148, 210), "carta", ["148 × 210", "carta, oficio o A4", "Guardar PDF"]),
    ((279, 216), "carta", ["horizontal", "vertical"])])
def test_si_no_calza_explica_que_cambiar_y_no_gasta_papel(monkeypatch, papel, elegido, dice):
    dc = _con(monkeypatch, DC(*papel))
    with pytest.raises(ValueError) as exc:
        ei.imprimir([_et()], "Canon", elegido)
    assert all(d in str(exc.value) for d in dice), str(exc.value)
    assert dc.paginas == [] and dc.eventos == []


def test_oficio_en_una_hoja_mas_larga_parte_arriba(monkeypatch):
    """El «Oficio» de algunos equipos es Legal (356 mm): sobra papel abajo, no se corre nada."""
    largas, normales = _con(monkeypatch, DC(215.9, 355.6)), DC(215.9, 330.2)
    ei.imprimir([_et()] * 21, "X", "oficio")
    _con(monkeypatch, normales)
    ei.imprimir([_et()] * 21, "X", "oficio")
    assert largas.paginas == normales.paginas


# ---------- pantalla ----------
@pytest.fixture
def pantalla(temp_db, tmp_path, monkeypatch):
    from flet_app import boletas as bol
    from flet_app import etiquetas_view as ev
    monkeypatch.setattr(core_config, "USER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    abiertos, impresos = [], []
    monkeypatch.setattr(ev, "abrir_pdf", abiertos.append)
    monkeypatch.setattr(ei, "imprimir", lambda *a: impresos.append(a))
    papeles = {"Canon G3000": {"tipo": "carta", "ancho": 216, "alto": 279, "horizontal": False},
               "Zebra": {"tipo": "rollo", "ancho": 58, "alto": 40, "horizontal": False}}
    monkeypatch.setattr(ei, "papel_de", papeles.get)
    monkeypatch.setattr(bol, "list_windows_printers", lambda: list(papeles))
    ps.create_product("Arroz", 1100)
    ps.create_product("Queso", 9990, sale_mode="peso", stock=5000)
    return types.SimpleNamespace(abrir=lambda: _Dialogo(), abiertos=abiertos, impresos=impresos)


class _Dialogo:
    def __init__(self):
        import flet as ft
        from tests.test_etiquetas_au import _controles, _dlg_etiquetas, _ui
        _ft, self.page, self.view = _ui()
        self.view._open_etiquetas_dialog()
        self.dlg, self.ft, self._controles = _dlg_etiquetas(self.page, ft), ft, _controles

    def todos(self, cls):
        return [c for c in self._controles(self.dlg.content) if isinstance(c, cls)]

    def combo(self, label):
        return next(c for c in self.todos(self.ft.Dropdown) if c.label == label)

    def elegir(self, label, valor):
        c = self.combo(label)
        c.value = valor
        c.on_select(None)

    def marcar(self, n, copias="1"):
        chk = self.todos(self.ft.Checkbox)[n]
        campo = [c for c in self.todos(self.ft.TextField) if c.label == "Copias"][n]
        chk.value, campo.value = True, copias
        chk.on_change(None)
        campo.on_change(None)

    def boton(self, texto):
        return next(b for b in self.dlg.actions if b.content == texto)

    def textos(self):
        return " | ".join(str(c.value) for c in self.todos(self.ft.Text) if c.value and c.visible is not False)

    def previa(self, todo=False):
        """Los textos dibujados en la hoja, en orden (sin la fecha, salvo que se pida todo)."""
        cajas = self.todos(self.ft.Container)
        hoja = next(c.content.content for c in cajas if getattr(getattr(c.content, "content", None), "data", None) == "hoja")
        textos = [c.content.value for c in hoja.controls if isinstance(getattr(c, "content", None), self.ft.Text)]
        return [t for t in textos if todo or not t.startswith("Impresa el")]


def test_la_previa_se_actualiza_con_productos_copias_y_hoja(pantalla):
    d = pantalla.abrir()
    assert d.combo("Hoja o rollo").value == "carta"  # sin nada recordado, lo normal en Chile
    assert d.boton("Imprimir").disabled and d.boton("Guardar PDF").disabled and d.previa() == []
    d.marcar(0, "22")
    assert d.previa() == ["Arroz", "$1.100"] * 21
    assert "21 por hoja (3 por fila, 7 filas)" in d.textos() and "2 hojas en total" in d.textos()
    d.elegir("Hoja o rollo", "oficio")
    assert d.previa() == ["Arroz", "$1.100"] * 22
    assert "27 por hoja (3 por fila, 9 filas)" in d.textos() and "1 hoja en total" in d.textos()
    d.marcar(1, "1")
    assert d.previa()[-2:] == ["Queso", "$9.990 / kilo"]
    assert not d.boton("Imprimir").disabled and not d.boton("Guardar PDF").disabled
    assert "100%" in d.textos() and "ajustar a la página" in d.textos()


def test_la_hoja_entera_cabe_en_la_vista_previa_a_1366x768(pantalla):
    d = pantalla.abrir()
    d.marcar(0, "21")
    columna = next(c for c in d.todos(d.ft.Column) if any(getattr(x, "data", None) == "previa" for x in c.controls))
    marco = next(c for c in columna.controls if getattr(c, "data", None) == "previa")
    for hoja in HOJAS:
        d.elegir("Hoja o rollo", hoja)
        dibujo = marco.content.content
        assert columna.height - 2 * marco.padding - dibujo.height >= 68  # resumen (20), paso de hojas (40) y aire
        assert dibujo.width <= columna.width - 2 * marco.padding and dibujo.height >= 440
        letras = [c.content for c in dibujo.controls if isinstance(getattr(c, "content", None), d.ft.Text)]
        assert all(t.style.letter_spacing == 0 for t in letras)  # el tema las separa y dejaban de calzar


def test_la_etiqueta_lleva_la_fecha_en_que_se_hizo(pantalla, monkeypatch):
    from datetime import date

    from flet_app import etiquetas_view as ev

    class Hoy(date):
        dia = date(2026, 12, 24)

        @classmethod
        def today(cls): return cls.dia
    monkeypatch.setattr(ev, "date", Hoy)
    d = pantalla.abrir()
    d.marcar(0)
    assert d.previa(todo=True) == ["Arroz", "$1.100", "Impresa el 24-12-2026"]
    d.elegir("Impresora", "Canon G3000")
    Hoy.dia = date(2026, 12, 25)  # quedo abierta pasada la medianoche
    d.boton("Imprimir").on_click(None)
    assert pantalla.impresos[0][0][0]["fecha"] == "25-12-2026"
    Hoy.dia = date(2026, 1, 5)
    d = pantalla.abrir()
    d.marcar(0)
    d.boton("Guardar PDF").on_click(None)
    with open(pantalla.abiertos[0], "rb") as f:
        assert _hojas_pdf(f.read())[0][1] == ["Arroz", "$1.100", "Impresa el 05-01-2026"]


def test_ver_las_otras_hojas(pantalla):
    d = pantalla.abrir()
    d.marcar(0, "21")
    d.marcar(1, "2")
    sig = next(c for c in d.todos(d.ft.IconButton) if c.tooltip == "Hoja siguiente")
    assert "Hoja 1 de 2" in d.textos() and not sig.disabled
    sig.on_click(None)
    assert d.previa() == ["Queso", "$9.990 / kilo"] * 2 and "Hoja 2 de 2" in d.textos() and sig.disabled
    d.elegir("Hoja o rollo", "oficio")  # ahora cabe en una
    assert "Hoja 1 de 1" in d.textos() and len(d.previa()) == 46


def test_impresora_con_papel_carta_preselecciona_la_hoja_y_se_puede_cambiar(pantalla):
    core_config.guardar_plantilla_etiquetas("rollo_50x30")
    d = pantalla.abrir()
    d.marcar(0)
    d.elegir("Impresora", "Canon G3000")
    assert d.combo("Hoja o rollo").value == "carta"
    d.boton("Imprimir").on_click(None)
    (ets, impresora, hoja, tamano), = pantalla.impresos
    assert (impresora, hoja, tamano, [e["nombre"] for e in ets]) == ("Canon G3000", "carta", "alto_34", ["Arroz"]) and not d.dlg.open
    d.elegir("Hoja o rollo", "oficio")
    assert d.combo("Hoja o rollo").value == "oficio"


def test_impresora_de_rollo_entra_en_modo_rollo_con_su_etiqueta(pantalla):
    d = pantalla.abrir()
    d.marcar(0, "3")
    d.elegir("Impresora", "Zebra")
    assert d.combo("Hoja o rollo").value == "rollo_58x40"
    assert "58 × 40 mm" in d.textos() and "3 etiquetas en total" in d.textos() and "100%" not in d.textos()
    assert d.previa() == ["Arroz", "$1.100"]


def test_recuerda_la_hoja_y_la_impresora(pantalla):
    d = pantalla.abrir()
    d.marcar(0)
    d.elegir("Impresora", "Canon G3000")
    d.elegir("Hoja o rollo", "oficio")
    d.boton("Guardar PDF").on_click(None)
    assert len(pantalla.abiertos) == 1
    with open(pantalla.abiertos[0], "rb") as f:
        assert _hojas_pdf(f.read())[0][0] == (215.9, 330.2)
    d = pantalla.abrir()
    assert d.combo("Hoja o rollo").value == "oficio" and d.combo("Impresora").value == "Canon G3000"


def test_a4_de_antes_no_cuenta_como_elegida(pantalla):
    """La versión anterior guardaba A4 sola: con la Canon recordada se parte en carta."""
    core_config.save_config(dict(core_config.load_config(), etiquetas_plantilla="a4_3x7",
                                 etiquetas_impresora="Canon G3000"))
    assert pantalla.abrir().combo("Hoja o rollo").value == "carta"


def test_precio_cambiado_tras_la_previa_no_se_imprime_sin_mostrarlo(pantalla):
    d = pantalla.abrir()
    d.marcar(0)
    d.elegir("Impresora", "Canon G3000")
    ps.update_product(ps.find_product_by_exact_code_or_name("Arroz")["id"], sale_price=1300)
    d.boton("Imprimir").on_click(None)
    assert pantalla.impresos == [] and "Arroz" in d.textos() and "cambió" in d.textos()
    assert d.previa() == ["Arroz", "$1.300"]
    d.boton("Imprimir").on_click(None)
    assert pantalla.impresos[0][0][0]["precio"] == "$1.300"


def test_ya_no_ofrece_asignar_codigo_y_no_toca_los_guardados(pantalla):
    con = ps.create_product("Fideos", 900, barcode="7801234")
    d = pantalla.abrir()
    assert d.todos(d.ft.Switch) == [] and "código" not in d.textos()
    d.marcar(0)
    d.boton("Guardar PDF").on_click(None)
    assert ps.get_product(con)["barcode"] == "7801234"
    assert ps.find_product_by_exact_code_or_name("Arroz")["barcode"] is None


def test_errores_a_la_vista_y_sin_botones(pantalla):
    d = pantalla.abrir()
    for malas in ("0", "101", "abc", ""):
        d.marcar(0, malas)
        assert "opias" in d.textos() and d.boton("Imprimir").disabled and d.previa() == [], malas
    d.marcar(0, "2")
    assert not d.boton("Guardar PDF").disabled and d.previa() == ["Arroz", "$1.100"] * 2


def test_solo_administrador(pantalla):
    core_session.iniciar({"id": 2, "nombre": "C", "rol": "cajero", "activo": 1})
    with pytest.raises(IndexError):
        pantalla.abrir()
