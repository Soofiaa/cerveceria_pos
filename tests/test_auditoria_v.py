"""Fase V: Tests de auditoría (respaldo al cobrar, CSV sin pérdida con categoría/activo, reloj contra ventas, load_config seguro, ruta de inventario única, add_item repetido con mismo ID).
"""

import os
import csv
import json
import sqlite3
from datetime import date, datetime, timedelta
import pytest

from core import config as core_config
from core import db_manager
from core import licencia
from core import product_service as ps
from core import category_service as cs
from core import ticket_service as ts
from core import sales_service as ss
from core import product_backup_service as pbs
from flet_app.backend import LocalBackend
from flet_app.api_server import create_app


def test_backup_diario_al_cobrar(temp_db, tmp_path, monkeypatch):
    # Apuntar respaldos a un directorio temporal
    db_path = temp_db
    monkeypatch.setattr(db_manager, "DB_PATH", db_path)
    
    # Crear un ticket y cobrarlo usando LocalBackend
    backend = LocalBackend()
    
    # Crear categoría necesaria
    cat_id = cs.create_category("Bebidas")
    pid = ps.create_product("Cerveza", 1000, category_id=cat_id, stock=10)
    tid = ts.create_ticket("Mesa 1")
    ts.add_item(tid, pid, 2, 1000)
    
    # Cobrar debe generar un respaldo en la carpeta respaldos/ junto a db_path
    sale_id, _ = backend.cobrar(tid, "efectivo")
    assert sale_id > 0
    
    respaldos_path = os.path.join(os.path.dirname(db_path), "respaldos")
    assert os.path.exists(respaldos_path)
    archivos = [f for f in os.listdir(respaldos_path) if f.startswith("cerveceria-") and f.endswith(".db")]
    assert len(archivos) == 1
    
    # Cobrar de nuevo el mismo día no debe duplicar el respaldo
    tid2 = ts.create_ticket("Mesa 2")
    pid2 = ps.create_product("Agua", 500, category_id=cat_id, stock=5)
    ts.add_item(tid2, pid2, 1, 500)
    backend.cobrar(tid2, "efectivo")
    
    archivos_despues = [f for f in os.listdir(respaldos_path) if f.startswith("cerveceria-") and f.endswith(".db")]
    assert len(archivos_despues) == 1


def test_csv_productos_categoria_y_activo(temp_db, tmp_path):
    csv_path = tmp_path / "productos.csv"
    
    # 1. Crear productos con categoría e inactivos
    cat_id = cs.create_category("Artesanal")
    ps.create_product("IPA", 2500, purchase_price=1000, barcode="7801", stock=20, category_id=cat_id)
    # Crear producto inactivo
    pid2 = ps.create_product("Stout Vieja", 2000, purchase_price=800, barcode="7802", stock=0, category_id=cat_id)
    ps.desactivar_producto(pid2)
    
    # 2. Exportar a CSV
    pbs.export_products_csv(str(csv_path))
    
    # Verificar que el CSV contiene las columnas Categoria y Activo
    with open(csv_path, "r", encoding="utf-8-sig") as f:
        reader = csv.reader(f, delimiter=";")
        header = next(reader)
        assert "Categoria" in header
        assert "Activo" in header
        
        rows = list(reader)
        # 2 productos creados + 'Producto común' del bootstrap
        assert len(rows) == 3

    # 3. Limpiar base y probar importación (ida y vuelta)
    with db_manager.get_conn() as con:
        con.execute("DELETE FROM sale_items")
        con.execute("DELETE FROM sales")
        con.execute("DELETE FROM movimientos_stock")  # Fase AD: kardex con FK a products
        con.execute("DELETE FROM products")
        con.execute("DELETE FROM categories")
        con.commit()
        
    pbs.import_products_csv(str(csv_path))
    
    # Verificar que se recreó la categoría y el estado activo/inactivo
    prods = {p["name"]: p for p in ps.list_products(incluir_inactivos=True)}
    assert "IPA" in prods
    assert prods["IPA"]["category_name"] == "Artesanal"
    assert prods["IPA"]["is_active"] == 1
    
    assert "Stout Vieja" in prods
    assert prods["Stout Vieja"]["is_active"] == 0


def test_csv_productos_compatibilidad_antigua_y_negativos(temp_db, tmp_path):
    csv_path = tmp_path / "antiguo.csv"
    
    # CSV antiguo sin columnas Categoria ni Activo, y con filas con precio/stock negativo o no numérico
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(["Nombre", "PrecioVenta", "PrecioCompra", "CodigoBarra", "Stock", "StockMinimo"])
        writer.writerow(["Normal", "1000", "500", "111", "10", "2"])
        writer.writerow(["Precio Negativo", "-500", "100", "222", "5", "1"])      # Debe saltarse
        writer.writerow(["Stock Negativo", "1000", "500", "333", "-5", "1"])      # Debe saltarse
        writer.writerow(["No numérico", "abc", "500", "444", "10", "1"])          # Debe saltarse

    pbs.import_products_csv(str(csv_path))
    prods = {p["name"] for p in ps.list_products()}
    
    assert "Normal" in prods
    assert "Precio Negativo" not in prods
    assert "Stock Negativo" not in prods
    assert "No numérico" not in prods


def test_reloj_atrasado_contra_ventas(temp_db, clean_licencia_path, monkeypatch):
    reloj_path = str(clean_licencia_path / "reloj.txt")
    
    # Crear una venta en la base con fecha 2026-12-07 12:00:00
    with db_manager.get_conn() as con:
        con.execute(
            "INSERT INTO sales (subtotal, total, pay_method, status, created_at) VALUES (?, ?, ?, ?, ?)",
            (1000, 1000, "efectivo", "pagada", "2026-12-07 12:00:00")
        )
        con.commit()
        
    # Si verificamos con un día anterior (2026-12-06), debe detectar reloj atrasado
    ayer = date(2026, 12, 6)
    atrasado, _ = licencia.verificar_reloj(ayer, reloj_path, db_path=temp_db)
    assert atrasado is True


@pytest.fixture
def clean_licencia_path(tmp_path, monkeypatch):
    monkeypatch.setattr(licencia, "RELOJ_PATH", str(tmp_path / "reloj.txt"))
    return tmp_path


def test_load_config_seguro_y_copia(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.json"
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(cfg_path))
    
    # 1. load_config no muta DEFAULT_CONFIG
    c1 = core_config.load_config(str(cfg_path))
    c1["business_name"] = "Mutado"
    c2 = core_config.load_config(str(cfg_path))
    assert c2["business_name"] == "Mi POS"
    
    # 2. Archivo corrupto / no dict / codificación ANSI o malformado sobrevive y devuelve defaults
    cfg_path.write_text("esto no es json válido {", encoding="utf-8")
    c3 = core_config.load_config(str(cfg_path))
    assert c3["business_name"] == "Mi POS"


def test_ruta_inventario_protegida(temp_db, tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(cfg))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, inventory_key="secreto"))
    
    app = create_app()
    client = app.test_client()
    
    # Sin clave -> 401
    r = client.get("/api/inventory")
    assert r.status_code == 401
    
    # Con clave correcta -> 200
    r2 = client.get("/api/inventory", headers={"X-Inventory-Key": "secreto"})
    assert r2.status_code == 200


def test_remote_backend_add_item_retorna_id():
    from flet_app.api_client import ApiClient
    
    class MockResponse:
        def __init__(self, json_data, status_code=200):
            self._json = json_data
            self.status_code = status_code
        def json(self):
            return self._json
            
    client = ApiClient("http://localhost:5000", token="tok")
    
    # Mockear _request para simular respuesta del servidor con items incluyendo id
    def mock_request(method, path, json=None, headers=None):
        return {
            "items": [
                {"id": 42, "product_id": 1, "name": "Cerveza", "qty": 2, "unit_price": 1000, "subtotal": 2000}
            ]
        }
    
    client._request = mock_request
    
    item_id = client.add_item(1, 1, 2, 1000)
    assert item_id == 42
