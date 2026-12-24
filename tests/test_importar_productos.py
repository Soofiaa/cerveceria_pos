"""Importar productos CSV/Excel con vista previa (v0.2.4).

Cubre los fallos QA: celdas vacías que pisaban, formato con comas que creaba
productos a $0, nombre/código de productos distintos, cabeceras con acento.
"""
import pytest

from core import config as core_config
from core import product_backup_service as pbs
from core import product_service as ps
from core import session, user_service as us
from core.session import SinPermisoError, SinSesionError
from flet_app.api_server import create_app

CAB = "Nombre;PrecioVenta;PrecioCompra;CodigoBarras;Stock;StockMinimo;Categoria;Activo;ModoVenta\n"


def _csv(tmp_path, texto, nombre="productos.csv"):
    path = tmp_path / nombre
    path.write_text(texto, encoding="utf-8")
    return str(path)


def test_vista_previa_no_aplica_nada(temp_db, tmp_path):
    ps.create_product("Rubia", 1000, barcode="111")
    path = _csv(tmp_path, CAB + "Rubia;1200;;111;;;;\nNegra;1500;;;;;;;\n")
    plan = pbs.analizar_importacion(pbs.leer_filas_importacion(path))
    assert (plan["nuevos"], plan["actualizados"], plan["errores"]) == (1, 1, [])
    assert ps.list_products("Negra") == []
    assert ps.list_products("Rubia")[0]["sale_price"] == 1000


def test_celda_vacia_no_pisa_precio_ni_stock(temp_db, tmp_path):
    pid = ps.create_product("Rubia", 1000, purchase_price=500, barcode="111",
                            stock=7, min_stock=2)
    path = _csv(tmp_path, CAB + "Rubia;;;;;;;\n")
    res = pbs.aplicar_importacion(pbs.leer_filas_importacion(path))
    assert res["updated"] == 1
    p = ps.get_product(pid)
    assert (p["sale_price"], p["purchase_price"], p["stock"], p["min_stock"],
            p["barcode"]) == (1000, 500, 7, 2, "111")


def test_formato_con_comas_no_crea_producto_a_cero(temp_db, tmp_path):
    path = _csv(tmp_path, "Basura,1500\n")
    plan = pbs.analizar_importacion(pbs.leer_filas_importacion(path))
    # Con comas como separador la fila se entiende; lo que no puede pasar es
    # crear un producto basura a $0 sin precio.
    if plan["items"]:
        assert plan["items"][0]["sale"] == 1500
    res = pbs.aplicar_importacion(pbs.leer_filas_importacion(path))
    for p in ps.list_products("Basura"):
        assert p["sale_price"] == 1500


def test_fila_sin_precio_es_error_no_producto_cero(temp_db, tmp_path):
    path = _csv(tmp_path, CAB + "Solo nombre;;;;;;;\n")
    plan = pbs.analizar_importacion(pbs.leer_filas_importacion(path))
    assert plan["nuevos"] == 0 and len(plan["errores"]) == 1
    assert "precio" in plan["errores"][0]["motivo"]
    assert ps.list_products("Solo") == []


def test_nombre_y_codigo_de_otros_es_error(temp_db, tmp_path):
    a = ps.create_product("Rubia", 1000, barcode="111")
    b = ps.create_product("Negra", 1500, barcode="222")
    path = _csv(tmp_path, CAB + "Rubia;9999;;222;;;;\n")
    plan = pbs.analizar_importacion(pbs.leer_filas_importacion(path))
    assert len(plan["errores"]) == 1 and "otro" in plan["errores"][0]["motivo"]
    pbs.aplicar_importacion(pbs.leer_filas_importacion(path))
    assert ps.get_product(a)["sale_price"] == 1000
    assert ps.get_product(b)["name"] == "Negra"


def test_duplicados_en_el_archivo_se_reportan(temp_db, tmp_path):
    path = _csv(tmp_path, CAB + "Rubia;1000;;111;;;;\nOtra;1200;;111;;;;\nRubia;1300;;;;;;;\n")
    plan = pbs.analizar_importacion(pbs.leer_filas_importacion(path))
    assert plan["nuevos"] == 1
    assert len(plan["errores"]) == 2
    assert all("repetido" in e["motivo"] for e in plan["errores"])


def test_cabeceras_con_acento_y_precios_chilenos(temp_db, tmp_path):
    path = _csv(tmp_path,
                "Nombre;Precio de Venta;Costo;Código de Barras;Stock;Stock Mínimo;Categoría\n"
                "Bebida 1,5 L;$1.990;$1.200;780123;24;6;Bebidas\n")
    res = pbs.aplicar_importacion(pbs.leer_filas_importacion(path))
    assert res["created"] == 1
    p = ps.list_products("Bebida")[0]
    assert (p["sale_price"], p["purchase_price"], p["barcode"], p["stock"],
            p["min_stock"]) == (1990, 1200, "780123", 24, 6)


def test_excel_xlsx_con_numeros_reales(temp_db, tmp_path):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Nombre", "PrecioVenta", "PrecioCompra", "CodigoBarras", "Stock"])
    ws.append(["Queso", 8990, 6000, 780999, 12])
    ws.append(["Pan", 350.0, None, None, None])
    path = str(tmp_path / "productos.xlsx")
    wb.save(path)
    plan = pbs.analizar_importacion(pbs.leer_filas_importacion(path))
    assert (plan["nuevos"], plan["errores"]) == (2, [])
    res = pbs.aplicar_importacion(pbs.leer_filas_importacion(path))
    assert res["created"] == 2
    queso = ps.list_products("Queso")[0]
    assert (queso["sale_price"], queso["barcode"], queso["stock"]) == (8990, "780999", 12)


def test_stock_importado_queda_en_kardex(temp_db, tmp_path):
    from core import db_manager
    path = _csv(tmp_path, CAB + "Rubia;1000;;111;10;;;;\n")
    pbs.aplicar_importacion(pbs.leer_filas_importacion(path))
    with db_manager.get_conn() as con:
        movs = con.execute("SELECT qty, saldo, motivo FROM movimientos_stock").fetchall()
    assert movs and movs[0][0] == 10 and movs[0][1] == 10
    assert "Importación" in movs[0][2]


def test_inventario_apagado_avisa_y_ignora_stock(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, inventario_enabled=False))
    path = _csv(tmp_path, CAB + "Rubia;1000;;;50;9;;;\n")
    plan = pbs.analizar_importacion(pbs.leer_filas_importacion(path))
    assert plan["avisos"] and "inventario" in plan["avisos"][0].lower()
    pbs.aplicar_importacion(pbs.leer_filas_importacion(path))
    assert ps.list_products("Rubia")[0]["stock"] == 0


def test_solo_admin_importa(temp_db, tmp_path):
    cajero = us.create_user("Caje", "cajero")
    rows = [["Nombre", "PrecioVenta"], ["Rubia", 1000]]
    session.iniciar({"id": cajero, "nombre": "Caje", "rol": "cajero", "activo": 1})
    with pytest.raises(SinPermisoError):
        pbs.analizar_importacion(rows)
    with pytest.raises(SinPermisoError):
        pbs.aplicar_importacion(rows)
    session.cerrar()
    with pytest.raises(SinSesionError):
        pbs.aplicar_importacion(rows)


def test_api_importar_solo_admin(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token="tok-test"))
    cajero = us.create_user("Caje", "cajero")
    web = create_app().test_client()
    rows = [["Nombre", "PrecioVenta"], ["Rubia", 1000]]
    h = {"X-Caja-Token": "tok-test"}
    r = web.post("/api/products/import/preview", json={"rows": rows}, headers=h)
    assert r.status_code == 200 and r.get_json()["nuevos"] == 1
    assert ps.list_products("Rubia") == []  # preview no aplica
    session.iniciar({"id": cajero, "nombre": "Caje", "rol": "cajero", "activo": 1})
    r = web.post("/api/products/import/apply", json={"rows": rows}, headers=h)
    assert r.status_code == 403
    r = web.post("/api/products/import/apply", json={"rows": rows},
                 headers={**h, "X-Session-Token": ""})
    assert r.status_code == 401
    assert ps.list_products("Rubia") == []


def test_formato_excel_supermercado(temp_db, tmp_path):
    """Planilla real: P. Costo/P. Venta texto, «-» sin dato, GRANEL, nombres
    repetidos con códigos distintos."""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Código", "Producto", "P. Costo", "P. Venta", "P. Mayoreo",
               "Departamento", "Existencia", "Inv. Mínimo", "Inv. Máximo",
               "Tipo de Venta"])
    ws.append(["780001", "Bebida 1,5 L", "$1,200", "$1,990", "$0",
               "Bebidas", "-", "-", "-", "UNIDAD"])
    ws.append(["41", "Pan Amasado", "$1,800", "$2,400", "$0",
               "Panadería", "-", "-", "-", "GRANEL"])
    ws.append(["780002", "Bebida 1,5 L", "$1,100", "$1,890", "$0",
               "Bebidas", "-", "-", "-", "UNIDAD"])
    path = str(tmp_path / "precios.xlsx")
    wb.save(path)
    plan = pbs.analizar_importacion(pbs.leer_filas_importacion(path))
    assert (plan["nuevos"], plan["errores"]) == (3, [])
    res = pbs.aplicar_importacion(pbs.leer_filas_importacion(path))
    assert res["created"] == 3
    bebidas = ps.list_products("Bebida")
    assert len(bebidas) == 2  # mismo nombre, códigos distintos: no colapsan
    pan = ps.list_products("Pan Amasado")[0]
    assert pan["sale_mode"] == "peso" and pan["sale_price"] == 2400
    assert pan["stock"] == 0 and pan["min_stock"] == 0  # «-» = sin dato
    # Reimportar actualiza por código, no duplica.
    plan2 = pbs.analizar_importacion(pbs.leer_filas_importacion(path))
    assert (plan2["nuevos"], plan2["actualizados"], plan2["errores"]) == (0, 3, [])
