"""Fase AD: compras a proveedores, costo promedio ponderado y kardex."""

import csv

import flet as ft
import pytest

from core import config as core_config
from core import db_manager, licencia, sales_service, session, turno_service
from core import compras_service as cs
from core import product_backup_service as pbs
from core import product_service as ps
from core import ticket_service as ts
from core import user_service as us
from flet_app.api_client import ApiClient, ApiError
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend
from flet_app.compras_view import ComprasView
from flet_app.theme import get_theme
from tests.test_flet_reportes_config import FakePage
from tests.test_usuarios_w import _FlaskSession

TOKEN = "tok-ad"


def _kardex_cuadra(pid):
    k = cs.kardex(pid)
    movs = k["movimientos"]
    assert sum(m["qty"] for m in movs) == k["producto"]["stock"]
    saldo = 0
    for m in movs:
        saldo += m["qty"]
        assert m["saldo"] == saldo
    return movs


def _tipos(pid):
    return [m["tipo"] for m in cs.kardex(pid)["movimientos"]]


def _cajero():
    # Un solo turno por caja: hereda el turno abierto, no abre otro.
    return us.create_user("Caje", "cajero", "1357")


# ---------- compra ----------
def test_compra_por_unidad_suma_stock_y_kardex(temp_db):
    pid = ps.create_product("Rubia", 1500, purchase_price=0, stock=0)
    prov = cs.create_proveedor("Distribuidora Sur", rut="76.000.000-1")
    res = cs.registrar_compra([{"product_id": pid, "qty": 24, "costo_unitario": 800}], prov, "F-123")
    assert res["total"] == 24 * 800 and res["avisos"] == []
    p = ps.get_product(pid)
    assert (p["stock"], p["purchase_price"], p["sale_price"]) == (24, 800, 1500)
    d = cs.detalle_compra(res["id"])
    assert (d["proveedor"], d["documento"], d["estado"]) == ("Distribuidora Sur", "F-123", "vigente")
    movs = _kardex_cuadra(pid)
    assert [(m["tipo"], m["qty"], m["ref_id"]) for m in movs] == [("compra", 24, res["id"])]


def test_compra_por_peso_en_gramos_con_costo_por_kilo(temp_db):
    pid = ps.create_product("Queso", 9990, purchase_price=0, stock=0, sale_mode="peso")
    res = cs.registrar_compra([{"product_id": pid, "qty": 1255, "costo_unitario": 6001}])
    assert res["total"] == (6001 * 1255 + 500) // 1000  # redondeo comercial de venta_peso
    assert ps.get_product(pid)["stock"] == 1255
    _kardex_cuadra(pid)


def test_promedio_ponderado_con_stock_previo(temp_db):
    pid = ps.create_product("IPA", 3000, purchase_price=1000, stock=10)
    cs.registrar_compra([{"product_id": pid, "qty": 5, "costo_unitario": 1301}])
    # (10*1000 + 5*1301) / 15 = 1100,33 -> 1100
    assert ps.get_product(pid)["purchase_price"] == 1100
    assert cs.costo_promedio(1, 1000, 1, 1001) == 1001  # 1000,5 sube (mitad hacia arriba)


def test_promedio_ponderado_por_peso_pondera_gramos(temp_db):
    pid = ps.create_product("Jamon", 12000, purchase_price=6000, stock=500, sale_mode="peso")
    cs.registrar_compra([{"product_id": pid, "qty": 1500, "costo_unitario": 8000}])
    assert ps.get_product(pid)["purchase_price"] == 7500  # (500*6000 + 1500*8000) / 2000


@pytest.mark.parametrize("stock", [0, -3])
def test_promedio_sin_stock_previo_toma_costo_nuevo(temp_db, stock):
    pid = ps.create_product("Stout", 3000, purchase_price=500, stock=0)
    if stock:
        cs.ajustar_stock(pid, stock, "vendido sin stock")
    cs.registrar_compra([{"product_id": pid, "qty": 6, "costo_unitario": 1200}])
    p = ps.get_product(pid)
    assert (p["purchase_price"], p["stock"]) == (1200, stock + 6)
    _kardex_cuadra(pid)


def test_aviso_costo_mayor_o_igual_al_precio(temp_db):
    a = ps.create_product("Barata", 1000, stock=0)
    b = ps.create_product("Justa", 1000, stock=0)
    res = cs.registrar_compra([{"product_id": a, "qty": 1, "costo_unitario": 1200},
                               {"product_id": b, "qty": 1, "costo_unitario": 1000}])
    assert len(res["avisos"]) == 2 and "Barata" in res["avisos"][0]
    assert ps.get_product(a)["sale_price"] == 1000  # el precio de venta no cambia
    assert cs.aviso_costo("X", 999, 1000, "unidad") is None


def test_compra_rechaza_lineas_invalidas(temp_db):
    pid = ps.create_product("Rubia", 1500, stock=0)
    comun = ps.find_product_by_exact_code_or_name("Producto común")["id"]
    malas = [
        [],
        [{"product_id": pid, "qty": 1, "costo_unitario": 1}, {"product_id": pid, "qty": 2, "costo_unitario": 1}],
        [{"product_id": pid, "qty": 0, "costo_unitario": 1}],
        [{"product_id": pid, "qty": 1, "costo_unitario": -1}],
        [{"product_id": pid, "qty": 1.5, "costo_unitario": 1}],
        [{"product_id": comun, "qty": 1, "costo_unitario": 1}],
        [{"product_id": 9999, "qty": 1, "costo_unitario": 1}],
    ]
    for lineas in malas:
        with pytest.raises(ValueError):
            cs.registrar_compra(lineas)
    with db_manager.get_conn() as con:
        assert con.execute("SELECT COUNT(*) FROM compras").fetchone()[0] == 0
    assert ps.get_product(pid)["stock"] == 0


# ---------- permisos ----------
def test_cajero_rechazado(temp_db):
    pid = ps.create_product("Rubia", 1500, stock=5)
    uid = _cajero()
    for llamada in (lambda: cs.registrar_compra([{"product_id": pid, "qty": 1, "costo_unitario": 1}], user_id=uid),
                    lambda: cs.ajustar_stock(pid, 1, "conteo", user_id=uid),
                    lambda: cs.registrar_merma(pid, 1, "rota", user_id=uid),
                    lambda: cs.kardex(pid, user_id=uid),
                    lambda: cs.list_compras(user_id=uid),
                    lambda: cs.create_proveedor("X", user_id=uid)):
        with pytest.raises(session.SinPermisoError):
            llamada()
    assert ps.get_product(pid)["stock"] == 5


def test_solo_lectura_bloquea_todo(temp_db):
    pid = ps.create_product("Rubia", 1500, stock=5)
    compra = cs.registrar_compra([{"product_id": pid, "qty": 1, "costo_unitario": 1}])["id"]
    licencia.set_modo(licencia.SOLO_LECTURA)
    for llamada in (lambda: cs.registrar_compra([{"product_id": pid, "qty": 1, "costo_unitario": 1}]),
                    lambda: cs.anular_compra(compra),
                    lambda: cs.ajustar_stock(pid, 1, "conteo"),
                    lambda: cs.registrar_merma(pid, 1, "rota"),
                    lambda: cs.create_proveedor("X")):
        with pytest.raises(licencia.SoloLecturaError):
            llamada()
    assert ps.get_product(pid)["stock"] == 6


# ---------- kardex de cada origen ----------
def test_kardex_de_venta_anulacion_y_devolucion(temp_db):
    pid = ps.create_product("Rubia", 1500, stock=10)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 3, 1500)
    sale_id, _ = sales_service.cobrar_ticket(tid, pay_method="efectivo")
    with db_manager.get_conn() as con:
        item = con.execute("SELECT id FROM sale_items WHERE sale_id=?", (sale_id,)).fetchone()[0]
    sales_service.devolver_venta(sale_id, [{"sale_item_id": item, "qty": 1}], "efectivo", "fallada")
    assert _tipos(pid) == ["ajuste", "venta", "devolucion"]

    tid = ts.create_ticket()
    ts.add_item(tid, pid, 2, 1500)
    otra, _ = sales_service.cobrar_ticket(tid, pay_method="efectivo")
    sales_service.annul_sale(otra)
    movs = _kardex_cuadra(pid)
    assert [(m["tipo"], m["qty"]) for m in movs] == [("ajuste", 10), ("venta", -3), ("devolucion", 1),
                                                     ("venta", -2), ("anulacion_venta", 2)]
    assert movs[2]["motivo"] == "fallada" and movs[1]["ref_id"] == sale_id
    assert ps.get_product(pid)["stock"] == 8


def test_ajuste_y_merma_con_motivo(temp_db):
    pid = ps.create_product("Rubia", 1500, stock=5)
    for llamada in (lambda: cs.ajustar_stock(pid, 2, ""), lambda: cs.registrar_merma(pid, 1, "  "),
                    lambda: cs.ajustar_stock(pid, 0, "x"), lambda: cs.registrar_merma(pid, -1, "x")):
        with pytest.raises(ValueError):
            llamada()
    cs.ajustar_stock(pid, -7, "conteo fisico")  # el ajuste puede dejar negativo
    assert ps.get_product(pid)["stock"] == -2
    cs.ajustar_stock(pid, 4, "conteo fisico")
    assert cs.registrar_merma(pid, 2, "botellas rotas")["stock"] == 0
    movs = _kardex_cuadra(pid)
    assert [m["tipo"] for m in movs][-3:] == ["ajuste", "ajuste", "merma"]
    assert movs[-1]["motivo"] == "botellas rotas" and movs[-1]["usuario"] == "AdminTest"


def test_merma_que_dejaria_negativo_se_rechaza(temp_db):
    pid = ps.create_product("Rubia", 1500, stock=2)
    with pytest.raises(ValueError, match="negativo"):
        cs.registrar_merma(pid, 3, "rotas")
    assert ps.get_product(pid)["stock"] == 2
    assert _tipos(pid) == ["ajuste"]


def test_edicion_manual_y_ajuste_dejan_su_movimiento(temp_db):
    pid = ps.create_product("Rubia", 1500, stock=5)
    ps.update_product(pid, stock=9)
    ps.update_product(pid, name="Rubia 330")  # sin cambio de stock no hay movimiento
    cs.ajustar_stock(pid, -3, "conteo")
    movs = _kardex_cuadra(pid)
    assert [m["qty"] for m in movs] == [5, 4, -3]
    assert movs[1]["motivo"] == ps.MOTIVO_EDICION
    assert ps.get_product(pid)["name"] == "Rubia 330"


def test_kardex_de_importacion_csv(temp_db, tmp_path):
    pid = ps.create_product("Rubia", 1500, stock=5, barcode="R1")
    path = tmp_path / "p.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(pbs.CSV_HEADER)
        w.writerow(["Rubia", "1500", "800", "R1", "12", "0", "", "1", "unidad"])
        w.writerow(["Negra", "1800", "900", "N1", "7", "0", "", "1", "unidad"])
    pbs.import_products_csv(str(path))
    nueva = ps.find_product_by_exact_code_or_name("N1")["id"]
    assert [m["qty"] for m in _kardex_cuadra(pid)] == [5, 7]
    movs = _kardex_cuadra(nueva)
    assert [(m["tipo"], m["qty"], m["motivo"]) for m in movs] == [("ajuste", 7, pbs.MOTIVO_CSV)]


# ---------- anulacion ----------
def test_anular_compra_con_stock_suficiente(temp_db):
    pid = ps.create_product("IPA", 3000, purchase_price=1000, stock=10)
    compra = cs.registrar_compra([{"product_id": pid, "qty": 10, "costo_unitario": 2000}])["id"]
    assert ps.get_product(pid)["purchase_price"] == 1500
    d = cs.anular_compra(compra)
    assert d["estado"] == "anulada" and d["anulada_en"]
    p = ps.get_product(pid)
    assert (p["stock"], p["purchase_price"]) == (10, 1000)
    assert _tipos(pid)[-1] == "anulacion_compra"
    _kardex_cuadra(pid)
    with pytest.raises(ValueError, match="ya está anulada"):
        cs.anular_compra(compra)
    assert cs.list_compras()[0]["estado"] == "anulada"  # no se borra


def test_anular_compra_sin_stock_suficiente_pide_ajuste(temp_db):
    a = ps.create_product("A", 3000, stock=0)
    b = ps.create_product("B", 3000, stock=0)
    compra = cs.registrar_compra([{"product_id": a, "qty": 5, "costo_unitario": 100},
                                  {"product_id": b, "qty": 5, "costo_unitario": 100}])["id"]
    cs.registrar_merma(b, 1, "rota")
    with pytest.raises(ValueError, match="ajuste"):
        cs.anular_compra(compra)
    assert (ps.get_product(a)["stock"], ps.get_product(b)["stock"]) == (5, 4)  # nada a medias
    assert cs.detalle_compra(compra)["estado"] == "vigente"


def test_costo_sin_compra_nunca_negativo():
    assert cs.costo_sin_compra(10, 100, 5, 500) == 0
    assert cs.costo_sin_compra(5, 100, 5, 100) == 100  # sin stock restante el costo queda


def test_cajero_no_anula(temp_db):
    pid = ps.create_product("A", 3000, stock=0)
    compra = cs.registrar_compra([{"product_id": pid, "qty": 5, "costo_unitario": 100}])["id"]
    with pytest.raises(session.SinPermisoError):
        cs.anular_compra(compra, user_id=_cajero())


# ---------- migracion ----------
def test_migracion_con_datos_existentes_y_saldo_inicial_idempotente(temp_db):
    with db_manager.get_conn() as con:
        con.execute("INSERT INTO products (name, sale_price, purchase_price, stock) VALUES ('Vieja', 1000, 400, 7)")
        con.execute("INSERT INTO products (name, sale_price, purchase_price, stock) VALUES ('Fiada', 1000, 400, -2)")
        con.execute("INSERT INTO products (name, sale_price, purchase_price, stock) VALUES ('Cero', 1000, 400, 0)")
        con.execute("DROP TABLE movimientos_stock")  # base anterior a la Fase AD
        con.commit()
    db_manager.migrate_compras_ad()
    db_manager.migrate_compras_ad()
    db_manager.bootstrap()
    with db_manager.get_conn() as con:
        filas = con.execute("SELECT p.name, m.tipo, m.qty, m.saldo, m.costo_unitario FROM movimientos_stock m "
                            "JOIN products p ON p.id = m.product_id ORDER BY m.id").fetchall()
        sin_kardex = con.execute("SELECT COUNT(*) FROM products WHERE name='Producto común' AND id IN "
                                 "(SELECT product_id FROM movimientos_stock)").fetchone()[0]
    assert filas == [("Vieja", "saldo_inicial", 7, 7, 400), ("Fiada", "saldo_inicial", -2, -2, 400)]
    assert sin_kardex == 0
    vieja = ps.find_product_by_exact_code_or_name("Vieja")["id"]
    cs.registrar_compra([{"product_id": vieja, "qty": 3, "costo_unitario": 500}])
    db_manager.migrate_compras_ad()
    assert [m["saldo"] for m in _kardex_cuadra(vieja)] == [7, 10]


def test_eliminar_producto_con_compras_se_rechaza(temp_db):
    pid = ps.create_product("A", 3000, stock=0)
    cs.registrar_compra([{"product_id": pid, "qty": 1, "costo_unitario": 100}])
    with pytest.raises(ValueError, match="compras"):
        ps.delete_product(pid)
    sin = ps.create_product("B", 3000, stock=4)
    ps.delete_product(sin)
    assert ps.get_product(sin) is None


# ---------- API ----------
@pytest.fixture
def api(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    app = create_app()
    return ApiClient("http://caja1:8780", _FlaskSession(app.test_client()), token=TOKEN), app


def test_api_paridad_con_local(api):
    cliente, _ = api
    pid = ps.create_product("Rubia", 1500, purchase_price=700, stock=4)
    prov = cliente.create_proveedor("Sur")
    res = cliente.registrar_compra([{"product_id": pid, "qty": 6, "costo_unitario": 1800}], prov, "F-1")
    assert res["total"] == 10800 and len(res["avisos"]) == 1
    local = LocalBackend()
    assert cliente.list_proveedores() == local.list_proveedores()
    assert cliente.list_compras() == local.list_compras()
    assert cliente.detalle_compra(res["id"]) == local.detalle_compra(res["id"])
    assert cliente.ajustar_stock(pid, -1, "conteo") == {"product_id": pid, "stock": 9}
    assert cliente.registrar_merma(pid, 1, "rota") == {"product_id": pid, "stock": 8}
    assert cliente.kardex(pid) == local.kardex(pid)
    assert cliente.anular_compra(res["id"])["estado"] == "anulada"
    assert ps.get_product(pid)["stock"] == 2


def test_api_errores_y_permisos(api):
    cliente, app = api
    pid = ps.create_product("Rubia", 1500, stock=1)
    for llamada, status in ((lambda: cliente.detalle_compra(999), 404),
                            (lambda: cliente.kardex(999), 404),
                            (lambda: cliente.registrar_merma(pid, 5, "rota"), 409),
                            (lambda: cliente.registrar_compra([{"product_id": pid, "qty": "x",
                                                                "costo_unitario": 1}]), 409),
                            (lambda: cliente._request("POST", "/api/compras", json={"lineas": "x"}), 400)):
        with pytest.raises(ApiError) as exc:
            llamada()
        assert exc.value.status == status
    assert app.test_client().get("/api/compras").status_code == 401
    cajero = _cajero()
    session.iniciar(us.get_user(cajero))
    with pytest.raises(ApiError) as exc:
        cliente.list_compras()
    assert exc.value.status == 403
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(ApiError) as exc:
        cliente.ajustar_stock(pid, 1, "conteo")
    assert exc.value.status == 403
    assert ps.get_product(pid)["stock"] == 1


# ---------- interfaz ----------
def test_ui_nueva_compra_detalle_y_anular(temp_db):
    pid = ps.create_product("Rubia", 1500, purchase_price=700, stock=0, barcode="780")
    page = FakePage()
    view = ComprasView(page, get_theme("lila"), LocalBackend())
    view.load_data()
    view.show_nueva()
    view.in_buscar.value = "780"
    view._agregar()
    p, qty, costo, aviso = view.lineas[0]
    qty.value, costo.value = "12", "$1.600"
    view._recalcular()
    assert view.total_lbl.value == "Total: $19.200" and "Rubia" in aviso.value
    view.in_nuevo_prov.value = "Sur"
    view.guardar()
    assert ps.get_product(pid)["stock"] == 12 and "Ojo" in view.msg.value
    assert view.lista.controls[0].data == cs.list_compras()[0]["id"]
    anular = next(c for c in view.detalle.controls if isinstance(c, ft.OutlinedButton))
    anular.on_click(None)
    dlg = next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)
    next(a for a in dlg.actions if isinstance(a, ft.FilledButton)).on_click(None)
    assert ps.get_product(pid)["stock"] == 0 and cs.list_compras()[0]["estado"] == "anulada"


def test_ui_kardex_muestra_fecha_y_registra_merma(temp_db):
    pid = ps.create_product("Queso", 9990, stock=1500, sale_mode="peso", barcode="Q1")
    page = FakePage()
    view = ComprasView(page, get_theme("lila"), LocalBackend())
    view.buscar_kardex.value = "Q1"
    view.show_kardex_buscar()
    # La tabla va en una fila con scroll horizontal (auditoría 0.2.22).
    tabla = next(c.controls[0] for c in view.detalle.controls
                 if isinstance(c, ft.Row) and c.controls
                 and isinstance(c.controls[0], ft.DataTable))
    fecha = tabla.rows[0].cells[0].content.value
    assert len(fecha) == 10 and fecha[2] == "-" and fecha[5] == "-"  # dd-mm-aaaa
    assert "kg" in tabla.rows[0].cells[3].content.value
    merma = [c for c in view.detalle.controls if isinstance(c, ft.Row)][0].controls[1]
    merma.on_click(None)
    dlg = next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)
    qty, motivo, _ = dlg.content.controls
    qty.value, motivo.value = "0,250", "vencido"
    next(a for a in dlg.actions if isinstance(a, ft.FilledButton)).on_click(None)
    assert ps.get_product(pid)["stock"] == 1250
    view.set_read_only(True)
    view.show_kardex(pid)
    assert all(b.disabled for b in [c for c in view.detalle.controls if isinstance(c, ft.Row)][0].controls)
