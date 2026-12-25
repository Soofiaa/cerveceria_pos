"""0.2.10: atajos de teclado (F12, F3, Suprimir; en Cobrar F1, F2 y Esc) y columna derecha compacta."""

import asyncio
import types

import flet as ft
import pytest

from core import db_manager
from core import product_service as ps
from flet_app import boletas as bol
from flet_app import main as app
from flet_app.main import atajo_accion
from tests.test_flet_reportes_config import FakePage, _area
from tests.test_modo_cliente import _search_input
from tests.test_respuesta_perdida_ui import _abiertos, _campo, _texto


def _ventas():
    with db_manager.get_conn() as con:
        return con.execute("SELECT total, pay_method FROM sales").fetchall()


def _tecla(page, tecla):
    asyncio.run(page.on_keyboard_event(types.SimpleNamespace(key=tecla)))


@pytest.fixture
def impresos(monkeypatch):
    lista = []
    monkeypatch.setattr(bol, "print_receipt", lambda data, cfg: lista.append(data["total"]))
    return lista


@pytest.fixture
def pos(temp_db):
    ps.create_product("Full", 1000, barcode="7801", stock=20)
    ps.create_product("Pan", 500, barcode="7802", stock=20)
    page = FakePage()
    app.main(page)
    page.escanear = lambda c: (setattr(_search_input(page), "value", c),
                               asyncio.run(_search_input(page).on_submit(None)))
    page.escanear("7801")
    page.escanear("7802")
    yield page
    app.apply_palette("lila")


def test_tabla_de_atajos():
    assert atajo_accion("F12") == atajo_accion("F4") == "cobrar"  # F4 sigue sirviendo a quien ya lo usa
    assert atajo_accion("F2") == "buscar" and atajo_accion("Delete") == "quitar_linea"
    assert atajo_accion("F3") == atajo_accion("F3", vista="reportes") == "productos"
    for tecla in ("F12", "F3", "Delete", "F1", "F2"):
        assert atajo_accion(tecla, dialogo_abierto=True) is None
    assert atajo_accion("F12", vista="productos") is None and atajo_accion("Delete", vista="productos") is None
    assert atajo_accion("F1", dialogo_abierto=True, cobrando=True) == "cobrar_imprimir"
    assert atajo_accion("F2", dialogo_abierto=True, cobrando=True) == "cobrar_sin_imprimir"
    assert atajo_accion("Escape", dialogo_abierto=True, cobrando=True) == "cancelar_cobro"


def _cobrar(page, tecla):
    _tecla(page, "F12")
    (dlg,) = _abiertos(page)
    _campo(dlg, "Monto recibido").value = "2000"
    _campo(dlg, "Monto recibido").on_change(None)
    _tecla(page, tecla)


def test_f12_y_f1_cobra_e_imprime(pos, impresos):
    _cobrar(pos, "F1")
    assert _ventas() == [(1500, "efectivo")] and impresos == [1500]
    assert _abiertos(pos) == []  # sin cuadro ni aviso tras cobrar
    from tests.test_venta_rapida_0213 import _ultimo
    assert "$500" in _ultimo(pos) and "imprimir" not in _texto(pos.controls[0])


def test_f12_y_f2_cobra_sin_imprimir(pos, impresos):
    _cobrar(pos, "F2")
    assert _ventas() == [(1500, "efectivo")] and impresos == []
    assert _abiertos(pos) == []
    from tests.test_venta_rapida_0213 import _ultimo
    assert "$500" in _ultimo(pos)


def test_si_no_imprime_la_venta_queda_y_lo_dice(pos, monkeypatch):
    def falla(data, cfg):
        raise bol.BoletaError("sin papel")
    monkeypatch.setattr(bol, "print_receipt", falla)
    _cobrar(pos, "F1")
    assert len(_ventas()) == 1
    assert "sin papel" in _texto(pos.controls[0]) and "quedó registrada" in _texto(pos.controls[0])
    from tests.test_venta_rapida_0213 import _ultimo
    assert "$500" in _ultimo(pos)


def test_esc_cancela_el_cobro_sin_cambios(pos, impresos):
    _tecla(pos, "F12")
    _tecla(pos, "Escape")
    assert _abiertos(pos) == [] and _ventas() == [] and _lineas(pos)[0] == ["Full", "Pan"]


def test_f1_no_cobra_si_falta_plata(pos, impresos):
    _tecla(pos, "F12")
    (dlg,) = _abiertos(pos)
    _campo(dlg, "Monto recibido").value = "1000"  # menos que el total: bloquea (vacio seria pago justo)
    _campo(dlg, "Monto recibido").on_change(None)
    _tecla(pos, "F1")
    assert _ventas() == [] and impresos == [] and len(_abiertos(pos)) == 1


def test_los_botones_dicen_su_tecla(pos):
    _tecla(pos, "F12")
    assert [b.content for b in _abiertos(pos)[0].actions] == [
        "Cobrar e imprimir (F1)", "Cobrar sin imprimir (F2)", "Cancelar (Esc)"]


def test_f3_abre_productos(pos):
    _tecla(pos, "F3")
    assert "Crea, edita y desactiva productos" in _texto([_area(pos)])


def _lineas(page):
    tabla = next(c for c in _todos_de(_area(page)) if isinstance(c, ft.DataTable))
    return [r.cells[0].content.value for r in tabla.rows], tabla


def _todos_de(c):
    from tests.test_respuesta_perdida_ui import _todos
    return _todos([c])


def test_suprimir_quita_la_linea_marcada_solo_si_se_confirma(pos):
    _tecla(pos, "Delete")
    (dlg,) = _abiertos(pos)
    assert "Pan" in _texto(dlg)  # sin tocar nada, la ultima agregada
    next(b for b in dlg.actions if b.content == "No").on_click(None)
    assert _lineas(pos)[0] == ["Full", "Pan"]
    _lineas(pos)[1].rows[0].on_select_change(None)  # tocar una linea la marca
    assert _lineas(pos)[1].rows[0].color and not _lineas(pos)[1].rows[1].color
    _tecla(pos, "Delete")
    (dlg,) = _abiertos(pos)
    assert "Full" in _texto(dlg)
    next(b for b in dlg.actions if b.content == "Sí").on_click(None)
    assert _lineas(pos)[0] == ["Pan"]


def test_suprimir_no_molesta_mientras_se_escribe(pos):
    _search_input(pos).value = "ful"
    _tecla(pos, "Delete")
    assert _abiertos(pos) == []
    _search_input(pos).value = ""
    motivo = _campo(pos.controls, "Motivo (opcional)")
    motivo.on_focus(None)
    _tecla(pos, "Delete")
    assert _abiertos(pos) == []
    motivo.on_blur(None)
    _tecla(pos, "Delete")
    assert len(_abiertos(pos)) == 1


def test_esc_cancela_la_subcuenta_aunque_la_ventana_sea_modal(pos):
    from tests.test_fase3_ui import _abrir_subcuenta
    _abrir_subcuenta(pos)
    _tecla(pos, "Escape")
    assert _ventas() == [] and not any("Cobrar subcuenta" == d.title.value for d in _abiertos(pos))


def test_la_columna_derecha_es_compacta(pos):
    """Todo lo de arriba debe caber sin bajar a 1366x768 (medido en ventana real)."""
    columna = _area(pos).controls[1]
    fichas = [c for c in _todos_de(columna) if isinstance(c, ft.Container) and _texto(c) in ("15%", "Sin descuento")]
    assert fichas and all(c.padding.top <= 5 for c in fichas)
    motivo = _campo(columna.controls, "Motivo (opcional)")
    assert motivo.dense and motivo.expand  # va al lado del valor, no debajo
    fila = next(c for c in _todos_de(columna) if isinstance(c, ft.Row)
                and {getattr(x, "content", None) for x in c.controls} == {"Movimiento de caja", "Cerrar turno"})
    assert fila.wrap is False
