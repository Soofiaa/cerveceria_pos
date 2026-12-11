"""Fase N: carrera del ticket cobrado, ganancia historica estable y Top productos por nombre."""

import sqlite3

import pytest

from core import db_manager
from core import product_service as ps
from core import report_service as rs
from core import sales_service as ss
from core import ticket_service as ts
from core import config as core_config
from flet_app.api_server import create_app

HOY = "2026-01-15"


def _venta_manual(item_rows):
    """Crea una venta con created_at fijo y sus sale_items a mano. item_rows: tuplas
    (product_id, qty, unit_price, gain_per_unit, display_name)."""
    with db_manager.get_conn() as con:
        cur = con.cursor()
        cur.execute(
            "INSERT INTO sales (subtotal, total, pay_method, status, created_at) "
            "VALUES (0, 0, 'cash', 'pagada', ?)", (HOY + " 12:00:00",))
        sale_id = cur.lastrowid
        for pid, qty, price, gain, name in item_rows:
            cur.execute(
                "INSERT INTO sale_items (sale_id, product_id, qty, unit_price, line_total, "
                "gain_per_unit, display_name) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (sale_id, pid, qty, price, qty * price, gain, name))
        con.commit()
    return sale_id


def _como_base_antigua():
    """Quita gain_frozen para que bootstrap vuelva a correr la migracion de congelado."""
    with db_manager.get_conn() as con:
        con.execute("ALTER TABLE sale_items DROP COLUMN gain_frozen")
        con.commit()


def _subir_costo(pid, nuevo):
    with db_manager.get_conn() as con:
        con.execute("UPDATE products SET purchase_price=? WHERE id=?", (nuevo, pid))
        con.commit()


# ---------- 1. Carrera del ticket cobrado ----------
def test_add_item_en_ticket_inexistente_lanza_value_error(temp_db):
    pid = ps.create_product("Rubia", 1500, 1000, stock=5)
    with pytest.raises(ValueError, match="Ticket no existe."):
        ts.add_item(9999, pid, 1, 1500)


@pytest.fixture
def client(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token="tok"))
    c = create_app().test_client()
    c.environ_base["HTTP_X_CAJA_TOKEN"] = "tok"
    return c


def test_ruta_items_responde_201_normal_y_409_si_add_item_falla(client, monkeypatch):
    pid = ps.create_product("Rubia", 1500, 1000, stock=5)
    tid = ts.create_ticket("T")

    r = client.post(f"/api/tickets/{tid}/items", json={"product_id": pid, "qty": 1})
    assert r.status_code == 201

    def cobrado_en_medio(*a, **k):
        raise ValueError("Ticket no existe.")
    monkeypatch.setattr(ts, "add_item", cobrado_en_medio)
    r = client.post(f"/api/tickets/{tid}/items", json={"product_id": pid, "qty": 1})
    assert r.status_code == 409
    assert "Ticket no existe." in r.get_json()["error"]


# ---------- 2. Ganancia historica estable ----------
def test_venta_legada_se_congela_con_el_costo_de_ese_momento(temp_db):
    pid = ps.create_product("Rubia", 1500, 1000, stock=5)
    _venta_manual([(pid, 2, 1500, 0, None)])
    _como_base_antigua()

    db_manager.bootstrap()
    assert rs.summary(HOY, HOY)["profit"] == 2 * 500

    _subir_costo(pid, 1400)
    assert rs.summary(HOY, HOY)["profit"] == 2 * 500


def test_venta_nueva_a_precio_de_costo_mantiene_ganancia_cero(temp_db):
    pid = ps.create_product("Costo", 1000, 1000, stock=5)
    tid = ts.create_ticket("T")
    ts.add_item(tid, pid, 1, 1000)
    sale_id, _ = ss.cobrar_ticket(tid, "efectivo", 1000)
    with db_manager.get_conn() as con:
        con.execute("UPDATE sales SET created_at=? WHERE id=?", (HOY + " 12:00:00", sale_id))
        frozen = con.execute("SELECT gain_frozen FROM sale_items WHERE sale_id=?", (sale_id,)).fetchone()[0]
        con.commit()
    assert frozen == 1
    assert rs.summary(HOY, HOY)["profit"] == 0

    _subir_costo(pid, 400)  # el costo cambia despues: la venta cerrada no se mueve
    assert rs.summary(HOY, HOY)["profit"] == 0


def test_item_comun_legado_conserva_su_ganancia_guardada(temp_db):
    common = db_manager.ensure_common_product_exists()
    _venta_manual([(common, 1, 3000, 700, "Llavero (Producto común)")])
    _como_base_antigua()

    db_manager.bootstrap()
    with db_manager.get_conn() as con:
        gain, frozen = con.execute("SELECT gain_per_unit, gain_frozen FROM sale_items").fetchone()
    assert (gain, frozen) == (700, 1)
    assert rs.summary(HOY, HOY)["profit"] == 700


def test_migracion_de_congelado_corre_una_sola_vez(temp_db):
    pid = ps.create_product("Rubia", 1500, 1000, stock=5)
    _venta_manual([(pid, 1, 1500, 0, None)])
    _como_base_antigua()
    db_manager.bootstrap()
    _subir_costo(pid, 1400)
    db_manager.bootstrap()  # segundo arranque: no recalcula
    assert rs.summary(HOY, HOY)["profit"] == 500


# ---------- 3. Top productos por nombre visible ----------
def test_top_productos_no_funde_items_comunes_con_nombres_distintos(temp_db):
    common = db_manager.ensure_common_product_exists()
    rubia = ps.create_product("Rubia", 1500, 1000, stock=5)
    _venta_manual([
        (common, 1, 3000, 700, "Llavero (Producto común)"),
        (common, 2, 500, 100, "Imán (Producto común)"),
        (rubia, 1, 1500, 500, None),
        (rubia, 2, 1500, 500, None),
    ])
    top = {r["name"]: r for r in rs.top_products(HOY, HOY)}
    # Fase AE: cada fila dice su modo de venta (unidades y kilos nunca se suman).
    assert top["Llavero (Producto común)"] == {"name": "Llavero (Producto común)", "sale_mode": "unidad",
                                               "qty": 1, "revenue": 3000}
    assert top["Imán (Producto común)"] == {"name": "Imán (Producto común)", "sale_mode": "unidad",
                                            "qty": 2, "revenue": 1000}
    assert top["Rubia"] == {"name": "Rubia", "sale_mode": "unidad", "qty": 3, "revenue": 4500}
    assert len(top) == 3
