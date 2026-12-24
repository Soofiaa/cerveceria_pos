"""0.2.12: un producto que se pesa parte en «Por monto» (cuanto quiere gastar el cliente) y Esc cancela."""
import flet as ft
import pytest

from core import product_service as ps
from core import ticket_service as ts
from flet_app.main import monto_peso_preview
from tests.test_atajos_0210 import _abiertos, _tecla, _texto, pos  # noqa: F401
from tests.test_venta_peso_ae import _run, _walk


@pytest.fixture
def queso(pos):  # noqa: F811
    ps.create_product("Queso", 10000, sale_mode="peso", stock=5000, barcode="200")
    pos.escanear("200")
    return pos


def _partes(page):
    (dlg,) = _abiertos(page)
    chips, campo, preview, error = dlg.content.controls
    return dlg, chips.controls, campo, preview, error


def _escribir(page, texto):
    dlg, _, campo, preview, error = _partes(page)
    campo.value = texto
    campo.on_change(None)
    return dlg, preview, error


def _lineas():
    return [(i["product_name"], i["qty"], i["line_total"]) for t in ts.list_open_tickets() for i in ts.list_items(t["id"])]


def test_parte_por_precio(queso):
    _dlg, (primero, segundo), campo, _p, _e = _partes(queso)
    assert campo.label == "Monto ($)" and (primero.content.value, segundo.content.value) == ("Por monto", "Por peso")
    assert primero.bgcolor != segundo.bgcolor
    dlg, preview, _e = _escribir(queso, "1.000")
    assert "0,100 kg" in preview.value
    _run(dlg.actions[0].on_click)
    assert _lineas()[-1] == ("Queso", 100, 1000)


def test_por_peso_queda_a_un_toque(queso):
    _dlg, (_monto, peso), campo, _p, _e = _partes(queso)
    peso.on_click(None)
    assert campo.label == "Peso (en gramos)"
    dlg, _p, _e = _escribir(queso, "350")
    _run(dlg.actions[0].on_click)
    assert _lineas()[-1] == ("Queso", 350, 3500)


@pytest.mark.parametrize("texto", ["0,350", "0.350", "1,5", "1.5", "0350"])
def test_un_peso_escrito_como_monto_no_se_cobra(queso, texto):
    """Quien venia de escribir kilos cobraria $350 por 350 gramos."""
    dlg, _p, error = _escribir(queso, texto)
    assert dlg.actions[0].disabled and "Por peso" in error.value


def test_montos_normales_siguen_sirviendo():
    for texto, monto in (("1000", 1000), ("1.000", 1000), ("$ 12.500", 12500), ("50", 50), ("1,000", 1000)):
        assert monto_peso_preview(texto, 10000)[1] == monto, texto


def test_al_cambiar_una_linea_se_abre_como_se_ingreso(queso):
    dlg, _p, _e = _escribir(queso, "1000")
    _run(dlg.actions[0].on_click)
    queso.escanear("200")
    _partes(queso)[1][1].on_click(None)
    dlg, _p, _e = _escribir(queso, "350")
    _run(dlg.actions[0].on_click)
    tabla = next(c for c in _walk(queso.controls[0]) if isinstance(c, ft.DataTable))
    for fila, label, valor in ((-2, "Monto ($)", "1000"), (-1, "Peso (en gramos)", "0,350")):
        _run(tabla.rows[fila].cells[1].content.controls[1].on_click)
        dlg, _c, campo, _p, _e = _partes(queso)
        assert (campo.label, campo.value, dlg.actions[0].disabled) == (label, valor, False)
        _tecla(queso, "Escape")


def test_esc_cancela_el_pesable_y_el_producto_comun(queso):
    antes = _lineas()
    assert _partes(queso)[0].actions[1].content == "Cancelar (Esc)"
    _tecla(queso, "Escape")
    assert _abiertos(queso) == []
    queso.escanear("0")
    (dlg,) = _abiertos(queso)
    assert "Producto común" in _texto(dlg) and dlg.actions[1].content == "Cancelar (Esc)"
    _tecla(queso, "F1")
    assert len(_abiertos(queso)) == 1
    _tecla(queso, "Escape")
    assert _abiertos(queso) == [] and _lineas() == antes
