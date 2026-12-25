"""Venta rápida 0.2.6: lector sin pintar código, frecuentes,
categorías, quitar de un toque (lógica) y stock cero que avisa suave."""
import types

import flet as ft

from core import product_service as ps
from core.category_service import create_category
from core.db_manager import get_conn
from flet_app.main import (LectorRafaga, low_stock_messages,
                           search_grid_products)
from flet_app.productos_view import ProductosView

from tests.test_rendimiento import _controles


def test_lector_rafaga_oculta_codigo_y_manual_busca():
    lector = LectorRafaga()
    # Pistola: caracteres cada 8 ms.
    codigo = "7801234567890"
    campo = ""
    for i, ch in enumerate(codigo):
        campo += ch
        if lector.feed(campo, i * 0.008) == "ocultar":
            campo = ""  # la UI limpia el campo: el código no se pinta
    assert lector.ocultando
    assert lector.tomar_codigo(campo) == codigo
    # Tipeo manual: 200 ms entre teclas, siempre busca.
    manual = LectorRafaga()
    assert [manual.feed("coca"[:i], i * 0.2) for i in range(1, 5)] == ["buscar"] * 4
    assert manual.tomar_codigo("coca") == "coca"


def _venta(product_id, status="pagada"):
    with get_conn() as con:
        cur = con.execute(
            "INSERT INTO sales (subtotal, total, pay_method, status) VALUES (100,100,'efectivo',?)",
            (status,))
        con.execute(
            "INSERT INTO sale_items (sale_id, product_id, qty, unit_price, line_total) VALUES (?,?,1,100,100)",
            (cur.lastrowid, product_id))
        con.commit()


def test_frecuentes_salen_de_ventas_reales(temp_db):
    a = ps.create_product("A frecuente", 100)
    b = ps.create_product("B ocasional", 100)
    assert ps.productos_frecuentes() == []
    _venta(b); _venta(a); _venta(a)
    _venta(b, status="anulada")
    assert [p["name"] for p in ps.productos_frecuentes()] == ["A frecuente", "B ocasional"]
    # 0.2.12: siguen para una caja adicional con version anterior; la grilla sin texto queda vacia.
    assert search_grid_products("") == ([], 0)


def test_la_categoria_se_elige_en_un_solo_lugar(temp_db):
    bebidas = create_category("Bebidas")
    ps.create_product("Coca", 100, category_id=bebidas)
    ps.create_product("Pan", 100)

    class FakePage:
        def __init__(self):
            self.overlay = []
            self.window = types.SimpleNamespace(width=1280, height=720)
        def update(self):
            pass

    view = ProductosView(FakePage())
    view.load_data()
    # 0.2.12: solo el selector; antes la misma lista se repetia en una fila de botones debajo.
    assert not [c for c in _controles(view) if isinstance(c, ft.Container) and isinstance(c.content, ft.Text)
                and c.content.value in ("Todas", "Bebidas")]
    assert [o.text for o in view.filter_category.options] == ["Todas", "Sin categoría", "Bebidas"]
    view.filter_category.value = str(bebidas)
    view.filter_category.on_select(None)
    assert [r.cells[0].content.value for r in view.table.rows] == ["Coca"]
    assert view.table.rows[0].cells[1].content.value == "Bebidas"


def test_stock_cero_avisa_suave_sin_bloquear():
    prod = {"id": 1, "name": "Importado", "stock": 0, "min_stock": 0,
            "sale_mode": "unidad", "lleva_inventario": True}
    msgs = low_stock_messages([prod], [{"product_id": 1, "qty": 1}])
    assert msgs and "Sin stock" in msgs[0] and "se vende igual" in msgs[0]  # 0.2.23: aviso breve
    # Sin inventario por producto no avisa.
    prod2 = dict(prod, lleva_inventario=False)
    assert low_stock_messages([prod2], [{"product_id": 1, "qty": 1}]) == []


def test_por_monto_gramos_y_ticket_monto_exacto(temp_db):
    from core import ticket_service as ts
    from flet_app.main import monto_peso_preview
    # $1.000 de pan a $2.400/kg = 417 g aprox., monto exacto en la línea.
    gramos, monto, msg = monto_peso_preview("1000", 2400)
    assert (gramos, monto) == (417, 1000) and "0,417 kg" in msg
    assert monto_peso_preview("$1.000", 2400)[:2] == (417, 1000)
    assert monto_peso_preview("0", 2400)[0] is None
    pid = ps.create_product("Pan amasado", 2400, stock=5000, sale_mode="peso")
    tid = ts.create_ticket("Ticket 1")
    ts.add_item(tid, pid, gramos, 2400, monto_fijo=monto)
    item = ts.list_items(tid)[0]
    assert item["qty"] == 417 and item["line_total"] == 1000
    # Editar cantidad limpia el monto fijo y vuelve a precio por kilo.
    ts.update_item_qty(item["id"], 500)
    assert ts.list_items(tid)[0]["line_total"] == 1200


def test_por_monto_cobrar_descuenta_gramos_y_total_exacto(temp_db):
    from core import sales_service as ss, ticket_service as ts
    pid = ps.create_product("Pan amasado", 2400, stock=5000, sale_mode="peso")
    tid = ts.create_ticket("Ticket 1")
    ts.add_item(tid, pid, 417, 2400, monto_fijo=1000)
    sale_id, _ = ss.cobrar_ticket(tid, "efectivo", expected_total=1000)
    assert sale_id
    assert ps.get_product(pid)["stock"] == 5000 - 417
