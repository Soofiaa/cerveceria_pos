"""0.2.10: etiquetas directo a la impresora de etiquetas (Windows). Nunca imprime de verdad."""
import sys
import types

import pytest

from core import config as core_config
from core import product_service as ps
from core.etiquetas_service import code128_anchos
from flet_app import boletas as bol
from flet_app import etiquetas_impresora as ei
from tests.test_etiquetas_au import _controles, _dlg_etiquetas, _ui

LECHE = {"id": 1, "nombre": "Leche entera", "precio": "$1.190", "deposito": None, "barcode": "7801234567890"}


class _DC:
    """Impresora falsa de 203 puntos por pulgada con el papel (mm) que se le diga."""

    def __init__(self, ancho, alto, falla_en=None):
        self.px = {88: 203, 90: 203, 8: round(ancho * 203 / 25.4), 10: round(alto * 203 / 25.4)}
        self.px.update({110: self.px[8], 111: self.px[10]})
        self.paginas, self.eventos, self.falla_en, self.alto_letra = [], [], falla_en, 0

    def CreatePrinterDC(self, nombre): self.nombre = nombre
    def GetDeviceCaps(self, n): return self.px[n]
    def SelectObject(self, f): self.alto_letra = -f["height"]
    def GetTextExtent(self, t): return (int(len(t) * self.alto_letra * 0.55), self.alto_letra)
    def StartDoc(self, t): self.eventos.append("inicio")
    def EndDoc(self): self.eventos.append("fin")
    def AbortDoc(self): self.eventos.append("anulado")
    def DeleteDC(self): self.eventos.append("cerrada")
    def EndPage(self): pass

    def StartPage(self):
        if self.falla_en == len(self.paginas):
            raise RuntimeError("sin papel")
        self.paginas.append(([], []))

    def TextOut(self, x, y, t): self.paginas[-1][0].append((x, y, t, self.GetTextExtent(t)[0], self.alto_letra))
    def FillSolidRect(self, r, c): self.paginas[-1][1].append(r)


def _con(monkeypatch, dc):
    monkeypatch.setitem(sys.modules, "win32ui", types.SimpleNamespace(CreateDC=lambda: dc, CreateFont=dict))
    return dc


@pytest.mark.parametrize("papel", [(50, 30), (58, 40), (40, 25), (100, 50), (80, 297)])
def test_nada_se_sale_de_la_etiqueta(monkeypatch, papel):
    dc = _con(monkeypatch, _DC(*papel))
    et = {**LECHE, "nombre": "Bebida cola sin azúcar retornable familiar 2,5 litros", "deposito": "+ depósito $300"}
    ei.imprimir([et], "Zebra")
    textos, barras = dc.paginas[0]
    alto = min(dc.px[10], round(ei.ALTO_ROLLO_CONTINUO * 203 / 25.4) if papel[1] > 115 else dc.px[10])
    assert all(x >= 0 and x + w <= dc.px[8] + 1 and y >= 0 and y + h <= alto + 1 for x, y, _t, w, h in textos)
    assert all(l >= 0 and r <= dc.px[8] and b <= alto for l, _t, r, b in barras)
    assert [t for _x, _y, t, _w, _h in textos][1:] == ["$1.190", "+ depósito $300", "7801234567890"]
    assert min(b[3] - b[1] for b in barras) >= 203 * 4 / 25.4


def test_las_barras_miden_puntos_enteros_para_que_el_lector_las_lea(monkeypatch):
    dc = _con(monkeypatch, _DC(50, 30))
    ei.imprimir([LECHE], "Zebra")
    barras = dc.paginas[0][1]
    anchos = code128_anchos(LECHE["barcode"])
    modulo = (barras[0][2] - barras[0][0]) // anchos[0]
    assert modulo == 2  # un punto (0,125 mm) no lo lee un lector comun
    assert [r - l for l, _t, r, _b in barras] == [a * modulo for a in anchos[::2]]


def test_una_pagina_por_copia_y_sin_codigo_no_inventa_barras(monkeypatch):
    dc = _con(monkeypatch, _DC(50, 30))
    ei.imprimir([LECHE, LECHE, {**LECHE, "barcode": None}], "Zebra")
    assert [bool(b) for _t, b in dc.paginas] == [True, True, False]
    assert dc.nombre == "Zebra" and dc.eventos == ["inicio", "fin", "cerrada"]


def test_impresora_de_hojas_se_rechaza_sin_gastar_papel(monkeypatch):
    dc = _con(monkeypatch, _DC(210, 297))
    with pytest.raises(ValueError, match="210 × 297 mm.*Generar PDF"):
        ei.imprimir([LECHE], "Laser")
    assert dc.paginas == [] and dc.eventos == ["cerrada"]


def test_codigo_que_no_cabe_avisa_antes_de_imprimir(monkeypatch):
    dc = _con(monkeypatch, _DC(40, 25))
    with pytest.raises(ValueError, match="Leche entera.*no cabe"):
        ei.imprimir([LECHE, {**LECHE, "barcode": "X" * 60}], "Zebra")
    assert dc.paginas == []


def test_si_la_impresora_falla_a_medias_se_anula_y_se_dice(monkeypatch):
    dc = _con(monkeypatch, _DC(50, 30, falla_en=1))
    with pytest.raises(ValueError, match="Zebra.*sin papel"):
        ei.imprimir([LECHE, LECHE], "Zebra")
    assert dc.eventos == ["inicio", "anulado", "cerrada"]


# ---------- Pantalla ----------
@pytest.fixture
def pantalla(temp_db, tmp_path, monkeypatch):
    import flet_app.productos_view as pv
    monkeypatch.setattr(core_config, "USER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setattr(pv, "_abrir_pdf_etiquetas", lambda p: pytest.fail("no debe abrir un PDF"))
    ps.create_product("Leche", 1190, barcode="7801234567890")

    def abrir(impresoras, impreso=None):
        monkeypatch.setattr(bol, "list_windows_printers", lambda: impresoras)
        monkeypatch.setattr(ei, "imprimir", impreso or (lambda *a: None))
        ft, page, view = _ui()
        view._open_etiquetas_dialog()
        dlg = _dlg_etiquetas(page, ft)
        combo = next(c for c in _controles(dlg.content)
                     if isinstance(c, ft.Dropdown) and c.label == "Impresora de etiquetas")
        boton = next(b for b in dlg.actions if b.content == "Imprimir etiquetas")

        def marcar(copias):
            chk = next(c for c in _controles(dlg.content) if isinstance(c, ft.Checkbox))
            campo = next(c for c in _controles(dlg.content) if isinstance(c, ft.TextField) and c.label == "Copias")
            chk.value, campo.value = True, copias
            chk.on_change(None)
        return ft, page, dlg, combo, boton, marcar
    return abrir


def _textos(ft, dlg):
    return " | ".join(str(c.value) for c in _controles(dlg.content) if isinstance(c, ft.Text) and c.value)


def test_imprimir_manda_las_copias_y_recuerda_la_impresora(pantalla):
    salida = []
    ft, _page, dlg, combo, boton, marcar = pantalla(["Caja", "Zebra"], lambda ets, imp: salida.append((ets, imp)))
    marcar("3")
    boton.on_click(None)
    assert not salida and "Elige la impresora" in _textos(ft, dlg)
    combo.value = "Zebra"
    boton.on_click(None)
    (etiquetas, impresora), = salida
    assert impresora == "Zebra" and [e["nombre"] for e in etiquetas] == ["Leche"] * 3 and not dlg.open
    assert pantalla(["Caja", "Zebra"])[3].value == "Zebra"
    assert pantalla(["Caja"])[3].value is None  # ya no esta instalada


def test_error_de_la_impresora_queda_a_la_vista_sin_cerrar(pantalla):
    def falla(*_a):
        raise ValueError("No se pudo imprimir en «Zebra»: sin papel")
    ft, _page, dlg, combo, boton, marcar = pantalla(["Zebra"], falla)
    combo.value = "Zebra"
    marcar("1")
    boton.on_click(None)
    assert dlg.open and "sin papel" in _textos(ft, dlg)


def test_sin_impresoras_no_se_ofrece_imprimir(pantalla):
    ft, _page, dlg, combo, boton, _marcar = pantalla([])
    assert not combo.visible and not boton.visible
    assert next(b for b in dlg.actions if b.content == "Generar PDF").visible
