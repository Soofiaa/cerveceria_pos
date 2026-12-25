"""Fase AS: montos de punta a punta. Lo que muestra la pantalla (cobro y dividir) contra lo
que queda guardado en la venta. Una sola fuente: productos - descuento + depositos - devoluciones.

Escenario fijo: producto $1.000 x 2 = $2.000, deposito $150 por botella x 2 = $300.
"""

import asyncio

import flet as ft
import pytest

from core import db_manager, envase_service as es
from core import product_service as ps
from core import ticket_service as ts
from flet_app.pagos_view import SelectorPagos
from tests.test_envases_as import _crear_turno_caja1, _licencia
from tests.test_envases_as_ui import _btn, _pos_con, _textos, _walk


# Los montos fijos del escenario terminan en 0: el redondeo legal (siempre activo) no los toca.



@pytest.fixture(autouse=True)
def _envases_encendidos(monkeypatch):
    """Estos tests prueban la funcion envases: en produccion parten escondidos
    (envases_enabled=False) y no cobran deposito."""
    from core import config as _cfg
    monkeypatch.setattr(_cfg, "envases_enabled", lambda cfg=None: True)

def _escenario(deposito=150, precio=1000, unidades=2):
    _licencia(1)
    _crear_turno_caja1()
    b = es.crear_tipo("Botella", deposito)
    p = ps.create_product("Cerveza", precio, barcode="7801", stock=100)
    es.asignar_envase_a_producto(p, b["id"])
    page = _pos_con("7801", cantidad=unidades)
    return b, page


def _dialogo(page):
    return [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open][-1]


def _abrir_cobro(page):
    from tests.test_modo_cliente import _cobrar_btn
    _cobrar_btn(page).on_click(None)
    return _dialogo(page)


def _campo(dlg, label):
    return [c for c in _walk(dlg) if isinstance(c, ft.TextField) and str(c.label).startswith(label)][0]


def _radio_grupo(dlg):
    return [c for c in _walk(dlg) if isinstance(c, SelectorPagos)][0]


def _total_cobro(dlg):
    """El total grande del dialogo de cobro (el primer Text en MONO tamaño 30)."""
    return [c for c in _walk(dlg) if isinstance(c, ft.Text) and c.size == 30][0].value


def _confirmar(dlg):
    asyncio.run([b for b in dlg.actions if getattr(b, "content", None) == "Cobrar sin imprimir (F2)"][0].on_click(None))


def _venta():
    with db_manager.get_conn() as con:
        r = con.execute("SELECT id, subtotal, descuento, deposito_envases, devolucion_envases, total, "
                        "pay_method, redondeo FROM sales ORDER BY id DESC LIMIT 1").fetchone()
    keys = ("id", "subtotal", "descuento", "deposito", "devolucion", "total", "pay_method", "redondeo")
    return dict(zip(keys, r))


def _ventas():
    with db_manager.get_conn() as con:
        rows = con.execute("SELECT subtotal, descuento, deposito_envases, devolucion_envases, total "
                           "FROM sales ORDER BY id").fetchall()
    return [dict(zip(("subtotal", "descuento", "deposito", "devolucion", "total"), r)) for r in rows]


def _pagos(sale_id):
    with db_manager.get_conn() as con:
        return con.execute("SELECT medio, monto FROM venta_pagos WHERE sale_id=? ORDER BY orden",
                           (sale_id,)).fetchall()


# ---------- 1. Cobro normal con deposito: una sola vez ----------
def test_cobro_con_deposito_2000_mas_300_es_2300_en_pantalla_y_venta(temp_db):
    _b, page = _escenario()
    assert "$2.300" in _textos(page)  # total del ticket en el POS
    dlg = _abrir_cobro(page)
    assert _total_cobro(dlg) == "$2.300"
    recibido = _campo(dlg, "Monto recibido")
    recibido.value = "5.000"
    recibido.on_change(None)
    assert "Vuelto: $2.700" in _textos(page)
    _confirmar(dlg)
    v = _venta()
    assert (v["subtotal"], v["descuento"], v["deposito"], v["devolucion"], v["total"]) == (2000, 0, 300, 0, 2300)


# ---------- 2. Descuento 10% con deposito: $200, no $230 ----------
def test_descuento_10_por_ciento_solo_productos_200_total_2100(temp_db):
    """El descuento 10% se calcula SOBRE los $2.000 de productos, no sobre $2.300."""
    _b, page = _escenario()
    # El descuento se elige en la tarjeta, antes de cobrar.
    chip = [c for c in _walk(page) if getattr(getattr(c, "content", None), "value", None) == "10%"][0]
    chip.on_click(None)
    dlg = _abrir_cobro(page)
    # En el cuadro no hay descuento editable, solo la linea resumen.
    assert not [c for c in _walk(dlg) if getattr(c, "label", None) in
                ("Descuento", "Valor", "Motivo (opcional)", "PIN de administrador")]
    resumen = " ".join(_textos(page))
    # 3) descuento $200 (10% de $2000), no $230 (10% de $2300)
    assert "Descuento -$200" in resumen and "Descuento -$230" not in resumen
    assert "Envases +$300" in resumen
    assert "Total $2.100" in resumen
    # 4) confirmar con efectivo
    recibido = _campo(dlg, "Monto recibido")
    recibido.value = "3.000"
    recibido.on_change(None)
    assert "Vuelto: $900" in _textos(page)
    _confirmar(dlg)
    v = _venta()
    # 5) la venta guarda: subtotal=$2000, descuento=$200, deposito=$300, total=$2100
    assert (v["subtotal"], v["descuento"], v["deposito"], v["total"]) == (2000, 200, 300, 2100)


# ---------- 3. Devolucion en ticket + pago mixto ----------
def test_devolucion_en_ticket_y_mixto_las_partes_suman_el_neto(temp_db):
    """$2.000 + $300 deposito - 1 envase devuelto ($150) = $2.150; efectivo $1.000 + tarjeta $1.150."""
    b, page = _escenario()
    _btn(page, "Devolver envases").on_click(None)
    dev = _dialogo(page)
    _tipo, cantidad, destino, _err = dev.content.controls
    cantidad.value, destino.value = "1", "ticket"
    dev.actions[0].on_click(None)
    assert "$2.150" in _textos(page)
    dlg = _abrir_cobro(page)
    assert _total_cobro(dlg) == "$2.150"
    metodo = _radio_grupo(dlg)
    metodo.value = "mixto"
    asyncio.run(metodo.on_change(None))
    efectivo = _campo(dlg, "Monto en efectivo (el resto con tarjeta)")
    efectivo.value = "1.000"
    efectivo.on_change(None)
    assert "Efectivo $1.000 + tarjeta $1.150" in _textos(page)
    _confirmar(dlg)
    v = _venta()
    assert (v["subtotal"], v["deposito"], v["devolucion"], v["total"], v["pay_method"]) == \
        (2000, 300, 150, 2150, "mixto")
    with db_manager.get_conn() as con:
        mixto = con.execute("SELECT monto_efectivo FROM sales WHERE id=?", (v["id"],)).fetchone()
    assert mixto and mixto[0] == 1000


# ---------- 4. Dividir por monto con deposito ----------
def test_dividir_por_monto_reparte_el_total_con_envases(temp_db):
    _b, page = _escenario()
    _btn(page, "Dividir cuenta").on_click(None)
    dlg = _dialogo(page)
    assert "$2.300" in [c.value for c in _walk(dlg) if isinstance(c, ft.Text)]
    _btn(page, "Partes iguales").on_click(None)
    montos = [c for c in _walk(dlg) if isinstance(c, ft.TextField) and c.label == "Monto"]
    assert [m.value for m in montos] == ["$1.150", "$1.150"]
    cobrar = [c for c in _walk(dlg) if isinstance(c, ft.FilledButton) and c.content == "Cobrar"][0]
    assert cobrar.disabled is False
    asyncio.run(cobrar.on_click(None))
    v = _venta()
    assert (v["subtotal"], v["deposito"], v["total"], v["pay_method"]) == (2000, 300, 2300, "dividido")
    assert sum(m for _medio, m in _pagos(v["id"])) == 2300


def test_dividir_por_monto_sin_envases_no_suma_2000_bloquea(temp_db):
    """Pagar solo los $2.000 de productos deja $300 sin cubrir: no deja cobrar."""
    _b, page = _escenario()
    _btn(page, "Dividir cuenta").on_click(None)
    dlg = _dialogo(page)
    montos = [c for c in _walk(dlg) if isinstance(c, ft.TextField) and c.label == "Monto"]
    montos[0].value, montos[1].value = "1.000", "1.000"
    montos[1].on_change(None)
    cobrar = [c for c in _walk(dlg) if isinstance(c, ft.FilledButton) and c.content == "Cobrar"][0]
    assert cobrar.disabled is True
    assert any("Faltan $300" in t for t in _textos(page))


# ---------- 5. Dividir por consumo: ni un peso perdido ni repetido ----------
def test_dividir_por_consumo_subcuenta_lleva_su_deposito_y_el_resto_el_suyo(temp_db):
    """2 cervezas con botella. Subcuenta: 1 ($1.000 + $150 = $1.150). Resto: 1 ($1.150).
    Suma de las dos ventas: $2.300, igual al ticket entero."""
    _b, page = _escenario()
    total_ticket = 2300
    _btn(page, "Dividir cuenta").on_click(None)
    dlg = _dialogo(page)
    cant = [c for c in _walk(dlg) if isinstance(c, ft.TextField) and c.label == "Cantidad"][0]
    cant.value = "1"
    cant.on_change(None)
    assert any(t.startswith("Subcuenta: $1.150") for t in _textos(page))
    asyncio.run(_btn(page, "Cobrar subcuenta").on_click(None)) if asyncio.iscoroutinefunction(
        _btn(page, "Cobrar subcuenta").on_click) else _btn(page, "Cobrar subcuenta").on_click(None)
    sub = _dialogo(page)
    assert _total_cobro(sub) == "$1.150"
    rec = _campo(sub, "Monto recibido")
    rec.value = "1.150"
    rec.on_change(None)
    _confirmar(sub)
    # el resto queda en la mesa con su propio deposito
    tid = ts.list_open_tickets()[0]["id"]
    assert ts.envases_de_ticket(tid)["deposito"] == 150
    assert "$1.150" in _textos(page)
    resto = _abrir_cobro(page)
    assert _total_cobro(resto) == "$1.150"
    rec = _campo(resto, "Monto recibido")
    rec.value = "1.150"
    rec.on_change(None)
    _confirmar(resto)
    ventas = _ventas()
    assert [(v["subtotal"], v["deposito"], v["total"]) for v in ventas] == [(1000, 150, 1150), (1000, 150, 1150)]
    assert sum(v["total"] for v in ventas) == total_ticket
    assert sum(v["deposito"] for v in ventas) == 300


# ---------- 6. Neto negativo: solo efectivo ----------
def test_neto_negativo_solo_efectivo_y_venta_guarda_el_negativo(temp_db):
    """$2.000 + $300 - 20 envases devueltos ($3.000) = -$700: solo efectivo, la venta queda en -$700."""
    _b, page = _escenario()
    _btn(page, "Devolver envases").on_click(None)
    dev = _dialogo(page)
    _tipo, cantidad, destino, _err = dev.content.controls
    cantidad.value, destino.value = "20", "ticket"
    dev.actions[0].on_click(None)
    assert _btn(page, "Dividir cuenta").disabled is True
    dlg = _abrir_cobro(page)
    assert _total_cobro(dlg) == "-$700"
    selector = _radio_grupo(dlg)
    assert selector.tarjetas["efectivo"].on_click is not None
    assert selector.deshabilitados == set(selector.tarjetas) - {"efectivo"}
    assert all(t.on_click is None and t.opacity < 1
               for v, t in selector.tarjetas.items() if v != "efectivo")
    assert selector.seleccionar("debito") is False
    assert selector.value == "efectivo"
    assert "Se devuelven $700 en efectivo." in _textos(page)
    _confirmar(dlg)
    v = _venta()
    assert (v["subtotal"], v["deposito"], v["devolucion"], v["total"], v["pay_method"]) == \
        (2000, 300, 3000, -700, "efectivo")
