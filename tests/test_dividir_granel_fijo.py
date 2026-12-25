"""QA 0.2.8 fase 1: dividir por consumo una línea de granel vendida «por monto».

Regla de plata: lo cobrado en las subcuentas más lo que queda en la cuenta es
siempre el total original, al peso; y marcar la línea completa cobra su monto exacto.
"""

import asyncio

import pytest

from core import db_manager
from core import product_service as ps
from core import sales_service as ss
from core import ticket_service as ts
from core.venta_peso import total_peso
from flet_app import main as pos_main
from flet_app.backend import LocalBackend

from tests.test_api_client import api  # noqa: F401
from tests.test_dividir_am import _abrir_dividir, _boton, _con_ticket, _find
from tests.test_modo_cliente import FakePage, _dialogs, caja1, cliente  # noqa: F401

STOCK = 100000
MONTOS = (500, 1000, 1500, 2000, 3000, 5000)
PRECIOS_KILO = (8990, 1990, 4590, 12490, 990)


def _gramos(monto, precio):
    """Los gramos que calcula la pantalla al vender por monto."""
    return max(1, round(monto * 1000 / precio))


def _granel(tid, precio=8990, monto=1000, gramos=None, nombre="Queso"):
    """Agrega una línea por monto. Devuelve (item_id, product_id, gramos)."""
    gramos = gramos or _gramos(monto, precio)
    pid = ps.create_product(f"{nombre}-{tid}", precio, stock=STOCK, sale_mode="peso")
    return ts.add_item(tid, pid, gramos, precio, monto_fijo=monto), pid, gramos


def _linea(tid, item_id):
    return next((i for i in ts.list_items(tid) if i["id"] == item_id), None)


def _cobrar(tid, *seleccion, backend=None, **kw):
    """Cobra la subcuenta como la pantalla: el total esperado sale de la vista previa.
    Devuelve el total de la venta."""
    backend = backend or LocalBackend()
    items = backend.list_items(tid)
    pedido = dict(seleccion)
    sel, sub, msg = pos_main.consumo_preview(items, [str(pedido.get(i["id"], "")) for i in items])
    assert sel, msg
    sale_id, _ = backend.cobrar(tid, kw.pop("medio", "debito"), expected_total=sub, seleccion=sel, **kw)
    return _total_venta(sale_id)


def _total_venta(sale_id):
    with db_manager.get_conn() as con:
        subtotal, total = con.execute("SELECT subtotal, total FROM sales WHERE id=?", (sale_id,)).fetchone()
        lineas = con.execute("SELECT SUM(line_total) FROM sale_items WHERE sale_id=?", (sale_id,)).fetchone()[0]
    assert lineas == subtotal
    return total


def _ticket_informe():
    """Queso por monto $1.000 (111 g a $8.990/kg) + bebida $1.990 = $2.990."""
    tid = ts.create_ticket()
    queso, pid, gramos = _granel(tid)
    assert gramos == 111
    ts.add_item(tid, ps.create_product(f"Bebida-{tid}", 1990, stock=10), 1, 1990)
    assert ts.get_ticket(tid)["pending_total"] == 2990
    return tid, queso, pid


# ---------- Escenario del informe ----------
def test_b1_subcuenta_mas_resto_es_el_total_original(temp_db):
    tid, queso, pid = _ticket_informe()
    assert _cobrar(tid, (queso, 50)) == 450
    resto = _linea(tid, queso)
    assert (resto["qty"], resto["monto_fijo"], resto["line_total"]) == (61, 550, 550)
    assert ts.get_ticket(tid)["pending_total"] == 2540
    sale_id, _ = ss.cobrar_ticket(tid, pay_method="debito", expected_total=2540)
    assert _total_venta(sale_id) == 2540
    assert ps.get_product(pid)["stock"] == STOCK - 111
    assert ts.get_ticket(tid) is None


def test_alto1_marcar_la_linea_completa_cobra_el_monto_exacto(temp_db):
    tid, queso, pid = _ticket_informe()
    assert _cobrar(tid, (queso, 111)) == 1000
    assert _linea(tid, queso) is None
    assert ts.get_ticket(tid)["pending_total"] == 1990
    assert ps.get_product(pid)["stock"] == STOCK - 111


# ---------- Matriz precio por kilo x monto x gramos marcados ----------
@pytest.mark.parametrize("precio", PRECIOS_KILO)
@pytest.mark.parametrize("monto", MONTOS)
def test_matriz_subcuenta_mas_resto_igual_al_original(temp_db, precio, monto):
    total = _gramos(monto, precio)
    for marcados in sorted({1, 50, total // 3, total // 2, total - 1} & set(range(1, total))):
        tid = ts.create_ticket()
        linea, pid, _ = _granel(tid, precio, monto)
        cobrado = _cobrar(tid, (linea, marcados))
        resto = _linea(tid, linea)
        assert abs(cobrado - monto * marcados / total) <= 0.5, marcados
        assert (cobrado + resto["line_total"], resto["qty"]) == (monto, total - marcados), marcados
        assert _cobrar(tid, (linea, total - marcados)) == monto - cobrado
        assert ts.get_ticket(tid) is None
        assert ps.get_product(pid)["stock"] == STOCK - total


@pytest.mark.parametrize("precio", PRECIOS_KILO)
@pytest.mark.parametrize("monto", MONTOS)
def test_matriz_marcar_todo_cobra_el_monto_exacto(temp_db, precio, monto):
    tid = ts.create_ticket()
    linea, pid, gramos = _granel(tid, precio, monto)
    assert _cobrar(tid, (linea, gramos)) == monto
    assert ts.get_ticket(tid) is None
    assert ps.get_product(pid)["stock"] == STOCK - gramos


# ---------- Varias subcuentas ----------
@pytest.mark.parametrize("partes", [(37, 37, 37), (50, 60, 1), (1, 1, 109), (13, 29, 31, 38)])
def test_varias_subcuentas_seguidas_suman_exacto(temp_db, partes):
    tid = ts.create_ticket()
    linea, pid, gramos = _granel(tid)
    assert sum(partes) == gramos
    cobrado = 0
    for g in partes:
        cobrado += _cobrar(tid, (linea, g))
        resto = _linea(tid, linea)
        assert cobrado + (resto["line_total"] if resto else 0) == 1000
    assert cobrado == 1000 and ts.get_ticket(tid) is None
    assert ps.get_product(pid)["stock"] == STOCK - gramos


def test_medio_peso_sube_en_la_pantalla_y_en_el_cobro(temp_db):
    # $5 en 10 g: 1 g vale $0,5 y sube a $1, igual que el resto de la venta por peso.
    tid = ts.create_ticket()
    linea, _pid, _g = _granel(tid, precio=500, monto=5, gramos=10)
    assert _cobrar(tid, (linea, 1)) == 1
    assert _linea(tid, linea)["line_total"] == 4


def test_mezcla_con_lineas_por_unidad_por_peso_y_pack(temp_db):
    tid = ts.create_ticket()
    fijo, pid_fijo, _ = _granel(tid)
    pid_peso = ps.create_product("Jamón", 9990, stock=STOCK, sale_mode="peso")
    peso = ts.add_item(tid, pid_peso, 1000, 9990)
    pid_un = ps.create_product("Bebida", 1990, stock=10)
    unidad = ts.add_item(tid, pid_un, 3, 1990)
    pid_pan = ps.create_product("Pan", 200, stock=10)
    pid_pack = ps.create_product("Promo", 3990)
    ps.marcar_pack(pid_pack, True)
    ps.crear_receta_pack(pid_pack, [{"componente_id": pid_pan, "qty": 2}])
    pack = ts.add_item(tid, pid_pack, 2, 3990)

    assert _cobrar(tid, (fijo, 50), (peso, 350), (unidad, 1), (pack, 1)) == 450 + 3497 + 1990 + 3990
    assert _linea(tid, fijo)["line_total"] == 550
    resto_peso = _linea(tid, peso)
    assert (resto_peso["qty"], resto_peso["monto_fijo"], resto_peso["line_total"]) == (650, None, total_peso(650, 9990))
    assert (_linea(tid, unidad)["qty"], _linea(tid, unidad)["monto_fijo"]) == (2, None)
    assert _cobrar(tid, (fijo, 61), (peso, 650), (unidad, 2), (pack, 1)) == 550 + 6494 + 3980 + 3990
    assert ts.get_ticket(tid) is None
    assert [ps.get_product(p)["stock"] for p in (pid_fijo, pid_peso, pid_un, pid_pan)] == \
        [STOCK - 111, STOCK - 1000, 7, 6]


def test_subcuenta_con_descuento_no_toca_el_resto(temp_db):
    tid, queso, _pid = _ticket_informe()
    assert _cobrar(tid, (queso, 50), descuento_tipo="porcentaje", descuento_valor=10) == 405
    assert ts.get_ticket(tid)["pending_total"] == 2540


def test_dividir_por_monto_el_resto_cobra_el_saldo(temp_db):
    tid, queso, _pid = _ticket_informe()
    _cobrar(tid, (queso, 50))
    sale_id, _ = ss.cobrar_por_monto(tid, [{"medio": "debito", "monto": 1270}] * 2, expected_total=2540)
    assert _total_venta(sale_id) == 2540


# ---------- Caja adicional ----------
def test_api_caja_adicional_divide_igual(api):  # noqa: F811
    tid, queso, pid = _ticket_informe()
    assert _cobrar(tid, (queso, 50), backend=api) == 450
    resto = next(i for i in api.list_items(tid) if i["id"] == queso)
    assert (resto["qty"], resto["line_total"]) == (61, 550)
    assert _cobrar(tid, (queso, 61), backend=api) == 550
    assert api.get_ticket(tid)["pending_total"] == 1990
    assert ps.get_product(pid)["stock"] == STOCK - 111


def test_ui_caja_adicional_marca_todo_y_cobra(cliente):  # noqa: F811
    ps.create_product("Bebida", 1990, barcode="7801", stock=10)
    page = FakePage()
    _con_ticket(page)
    tid = ts.list_open_tickets()[0]["id"]
    _granel(tid)
    dlg = _abrir_dividir(page)
    campo = _find(dlg.content, lambda c: getattr(c, "label", None) == "Peso (en gramos)")[0]
    campo.value = "111"
    campo.on_change(None)
    assert _find(dlg.content, lambda c: getattr(c, "value", None) == "Subcuenta: $1.000")
    _boton(dlg.content, "Cobrar subcuenta").on_click(None)
    cobro = _dialogs(page)[-1]
    recibido = _find(cobro.content, lambda c: str(getattr(c, "label", "")).startswith("Monto recibido"))[0]
    recibido.value = "1.000"
    recibido.on_change(None)
    asyncio.run(cobro.actions[1].on_click(None))
    with db_manager.get_conn() as con:
        assert con.execute("SELECT total FROM sales").fetchall() == [(1000,)]
    assert ts.get_ticket(tid)["pending_total"] == 1990
