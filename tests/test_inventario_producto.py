"""Inventario por producto (v0.2.5) y listados acotados con catálogo grande."""
import pytest

from core import compras_service as cs
from core import db_manager
from core import product_backup_service as pbs
from core import product_service as ps
from core import sales_service as ss
from core import session, ticket_service as ts, user_service as us
from core.session import SinPermisoError


def test_sin_inventario_vender_no_descuenta_ni_avisa(temp_db):
    pid = ps.create_product("Servicio", 5000, stock=3, min_stock=5,
                            lleva_inventario=False)
    t = ts.create_ticket("Ticket 1")
    ts.add_item(t, pid, 10, 5000)
    assert ss.stock_warnings_for_ticket(t) == []
    _sale, warnings = ss.cobrar_ticket(t, "efectivo", 50000)
    assert warnings == []
    p = ps.get_product(pid)
    assert p["stock"] == 3 and p["lleva_inventario"] is False


def test_sin_inventario_fuera_de_insignia_y_lista_compras(temp_db):
    ps.create_product("Sin inv", 1000, stock=0, min_stock=5, lleva_inventario=False)
    ps.create_product("Con inv", 1000, stock=0, min_stock=5)
    assert [p["name"] for p in ps.list_low_stock_products()] == ["Con inv"]
    assert [p["name"] for p in ps.shopping_list()] == ["Con inv"]
    resumen = ps.resumen_stock_bajo()
    assert resumen == {"n": 1, "critico": True, "nombres": ["Con inv"]}


def test_apagar_y_encender_conserva_stock_guardado(temp_db):
    pid = ps.create_product("Rubia", 1000, stock=7, min_stock=2)
    ps.update_product(pid, lleva_inventario=False)
    t = ts.create_ticket("Ticket 1")
    ts.add_item(t, pid, 2, 1000)
    ss.cobrar_ticket(t, "efectivo", 2000)
    assert ps.get_product(pid)["stock"] == 7  # no descontó apagado
    ps.update_product(pid, lleva_inventario=True)
    assert ps.get_product(pid)["stock"] == 7  # parte del guardado
    t2 = ts.create_ticket("Ticket 2")
    ts.add_item(t2, pid, 2, 1000)
    ss.cobrar_ticket(t2, "efectivo", 2000)
    assert ps.get_product(pid)["stock"] == 5  # encendido descuenta


def test_ajuste_merma_kardex_bloqueados_sin_inventario(temp_db):
    pid = ps.create_product("Servicio", 1000, lleva_inventario=False)
    with pytest.raises(ValueError, match="no lleva inventario"):
        cs.ajustar_stock(pid, 5, "conteo")
    with pytest.raises(ValueError, match="no lleva inventario"):
        cs.registrar_merma(pid, 1, "rotura")
    with pytest.raises(ValueError, match="no lleva inventario"):
        cs.kardex(pid)


def test_compra_sin_inventario_registra_costo_sin_mover_stock(temp_db):
    pid = ps.create_product("Insumo", 2000, purchase_price=500, stock=4,
                            lleva_inventario=False)
    res = cs.registrar_compra([{"product_id": pid, "qty": 10, "costo_unitario": 800}])
    p = ps.get_product(pid)
    assert p["stock"] == 4 and p["purchase_price"] == 800
    cs.anular_compra(res["id"])  # no exige stock que nunca entró
    assert ps.get_product(pid)["stock"] == 4


def test_pack_componente_sin_inventario_no_bloquea(temp_db):
    comp = ps.create_product("Pan", 500, stock=0, lleva_inventario=False)
    otro = ps.create_product("Bebida", 1000, stock=10)
    pack = ps.create_product("Promo", 1500, es_pack=True)
    ps.crear_receta_pack(pack, [{"componente_id": comp, "qty": 1},
                                {"componente_id": otro, "qty": 1}])
    ok, faltantes = ps.validar_disponibilidad_venta(pack, 5)
    assert ok and faltantes == []
    disp, _ = ps.disponibilidad_pack(pack)
    assert disp == 10  # limita solo el componente con inventario
    t = ts.create_ticket("Ticket 1")
    ts.add_item(t, pack, 2, 1500)
    ss.cobrar_ticket(t, "efectivo", 3000)
    assert ps.get_product(comp)["stock"] == 0
    assert ps.get_product(otro)["stock"] == 8


def test_migracion_columna_e_indices(temp_db):
    with db_manager.get_conn() as con:
        cols = [r[1] for r in con.execute("PRAGMA table_info(products)")]
        idx = {r[1] for r in con.execute("PRAGMA index_list(products)")}
        version = con.execute("PRAGMA user_version").fetchone()[0]
    assert "lleva_inventario" in cols
    assert {"idx_products_name", "idx_products_barcode",
            "idx_products_category"} <= idx
    assert version == db_manager.SCHEMA_VERSION == 17
    pid = ps.create_product("Nuevo", 1000)  # encendido por defecto
    assert ps.get_product(pid)["lleva_inventario"] is True


def test_solo_admin_cambia_inventario(temp_db):
    pid = ps.create_product("Rubia", 1000)
    cajero = us.create_user("Caje", "cajero")
    session.iniciar({"id": cajero, "nombre": "Caje", "rol": "cajero", "activo": 1})
    with pytest.raises(SinPermisoError):
        ps.update_product(pid, lleva_inventario=False)


def test_import_export_llevar_inventario_ida_y_vuelta(temp_db):
    rows = [["Nombre", "PrecioVenta", "CodigoBarras", "Stock", "LlevarInventario"],
            ["Servicio", 5000, "111", 3, 0],
            ["Rubia", 1000, "222", 9, 1],
            ["Sin columna", 1000, "333", 1, None]]
    res = pbs.aplicar_importacion(rows)
    assert res["created"] == 3
    servicio = ps.list_products("Servicio")[0]
    assert servicio["lleva_inventario"] is False and servicio["stock"] == 3
    assert ps.list_products("Sin columna")[0]["lleva_inventario"] is True
    texto = pbs.products_csv_text()
    assert "LlevarInventario" in texto.splitlines()[0]
    assert "Servicio;5000;0;111;3;0;;1;unidad;0" in texto


def test_listado_acotado_y_conteo(temp_db):
    for i in range(30):
        ps.create_product(f"Prod {i:02d}", 1000, barcode=f"9{i:03d}")
    pagina = ps.list_products("Prod", limit=10, offset=10, excluir_comun=True)
    assert len(pagina) == 10 and pagina[0]["name"] == "Prod 10"
    assert ps.count_products("Prod", excluir_comun=True) == 30
    assert len(ps.list_products("", limit=5)) == 5


def test_stock_cero_minimo_cero_no_es_bajo(temp_db):
    for i in range(5):
        ps.create_product(f"Importado {i}", 1000, stock=0, min_stock=0)
    assert ps.list_low_stock_products() == []
    assert ps.resumen_stock_bajo()["n"] == 0
    assert ps.shopping_list() == []


def test_productos_inventario_apagado_sin_banner_ni_columnas(temp_db, tmp_path,
                                                             monkeypatch):
    import types

    from core import config as core_config
    from flet_app.productos_view import ProductosView

    for i in range(300):
        ps.create_product(f"Importado {i:03d}", 1000, stock=0, min_stock=0)
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG,
                                 inventario_enabled=False))

    class FakePage:
        def __init__(self):
            self.overlay = []
            self.controls = []
            self.window = types.SimpleNamespace(
                width=1280, height=720, min_width=1000, min_height=650)

        def add(self, *controls):
            self.controls.extend(controls)

        def update(self):
            pass

    view = ProductosView(FakePage())
    view.load_data()
    assert view.stock_bajo_bar.visible is False
    assert view.stock_bajo_text.value == ""
    columnas = [getattr(c.label, "controls", [c.label])[0].value for c in view.table.columns]
    assert "Stock" not in columnas and "Stock mín." not in columnas
    assert len(view.table.rows) == 50  # una página, nunca miles
    assert "de 301" in view.count_lbl.value
    assert view.pagina_lbl.value == "Página 1 de 7" and not view.btn_siguiente.disabled
