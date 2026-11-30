# tests/test_config_respaldo_m.py
"""
Tests para la configuración atómica y el respaldo automático de la base de datos.

- save_config escribe en temporal y reemplaza con os.replace (atómico).
- load_config con JSON corrupto renombra el archivo a .corrupt-<timestamp> y devuelve defaults.
- bootstrap() hace respaldo automático de la base existente antes de migrar:
  * copia con Connection.backup a respaldos/cerveceria-<AAAA-MM-DD>.db
  * no duplica si ya existe el respaldo del día
  * poda: conserva solo los 14 más recientes
  * fallo del respaldo nunca impide el arranque
"""

import json
import os
import shutil
import sqlite3
import tempfile
from datetime import datetime, timedelta

import pytest

import core.config as config
import core.db_manager as db_manager


# ---------- CONFIGURACIÓN ATÓMICA ----------

def test_save_config_atomic_write_and_load_roundtrip(tmp_path, monkeypatch):
    """save_config + load_config conservan los datos; tras guardar no queda ningún .tmp."""
    test_config_path = tmp_path / "config.json"
    monkeypatch.setattr(config, "CONFIG_PATH", str(test_config_path))

    custom = {
        "business_name": "Mi Cervecería",
        "rut": "76.123.456-7",
        "address": "Calle Falsa 123",
        "phone": "+56 9 1234 5678",
        "logo_path": "",
        "theme": "oscuro"
    }

    config.save_config(custom)
    # No debe quedar archivo .tmp
    tmp_files = list(tmp_path.glob("*.tmp"))
    assert len(tmp_files) == 0, f"Quedaron archivos temporales: {tmp_files}"

    loaded = config.load_config()
    assert loaded == {**config.DEFAULT_CONFIG, **custom}  # las claves no guardadas salen por defecto


def test_load_config_corrupt_json_renames_and_returns_defaults(tmp_path, monkeypatch):
    """JSON corrupto: load_config devuelve defaults y renombra el archivo a .corrupt-<timestamp>."""
    test_config_path = tmp_path / "config.json"
    monkeypatch.setattr(config, "CONFIG_PATH", str(test_config_path))

    # Escribir JSON inválido a mano
    test_config_path.write_text("{ invalid json ", encoding="utf-8")

    loaded = config.load_config()

    # Debe devolver los valores por defecto
    assert loaded == config.DEFAULT_CONFIG

    # El archivo original ya no existe en la ruta
    assert not test_config_path.exists()

    # Debe existir un archivo .corrupt-<timestamp>
    corrupt_files = list(tmp_path.glob("config.json.corrupt-*"))
    assert len(corrupt_files) == 1
    corrupt_path = corrupt_files[0]
    # Verificar que el contenido corrupto se preservó
    assert corrupt_path.read_text(encoding="utf-8") == "{ invalid json "


def test_load_config_missing_file_creates_and_returns_defaults(tmp_path, monkeypatch):
    """Archivo ausente: comportamiento unchanged - crea y devuelve defaults."""
    test_config_path = tmp_path / "config.json"
    monkeypatch.setattr(config, "CONFIG_PATH", str(test_config_path))

    loaded = config.load_config()
    assert loaded == config.DEFAULT_CONFIG
    assert test_config_path.exists()
    # Debe ser JSON válido con los defaults
    saved = json.loads(test_config_path.read_text(encoding="utf-8"))
    assert saved == config.DEFAULT_CONFIG


# ---------- RESPALDO AUTOMÁTICO DE LA BASE ----------

def _count_sales(db_path):
    with sqlite3.connect(db_path) as con:
        return con.execute("SELECT COUNT(*) FROM sales").fetchone()[0]


def _count_backups(backup_dir):
    if not os.path.exists(backup_dir):
        return 0
    return len([f for f in os.listdir(backup_dir) if f.startswith("cerveceria-") and f.endswith(".db")])


def _latest_backup_path(backup_dir):
    files = sorted([f for f in os.listdir(backup_dir) if f.startswith("cerveceria-") and f.endswith(".db")])
    if not files:
        return None
    return os.path.join(backup_dir, files[-1])


def test_bootstrap_creates_backup_of_existing_db(temp_db, monkeypatch, tmp_path):
    """
    bootstrap() con base existente: crea respaldo en ~/MiPOS/respaldos/cerveceria-<AAAA-MM-DD>.db
    usando Connection.backup, y el respaldo es SQLite válido con los mismos datos.
    """
    # temp_db ya tiene la base creada por el fixture con bootstrap()
    # Insertar algunas ventas para verificar que se copian
    with sqlite3.connect(temp_db) as con:
        con.execute("INSERT INTO sales (subtotal, total, pay_method, status) VALUES (1000, 1190, 'cash', 'pagada')")
        con.execute("INSERT INTO sales (subtotal, total, pay_method, status) VALUES (2000, 2380, 'card', 'pagada')")
        con.commit()

    ventas_antes = _count_sales(temp_db)
    assert ventas_antes == 2

    # Simular que la base ya existe ANTES de llamar bootstrap de nuevo
    # (el fixture ya corrió bootstrap una vez; llamamos bootstrap de nuevo)
    db_manager.bootstrap()

    # Verificar que se creó la carpeta respaldos junto a la base
    backup_dir = os.path.join(os.path.dirname(temp_db), "respaldos")
    assert os.path.exists(backup_dir)

    # Debe haber exactamente 1 respaldo (el de hoy)
    assert _count_backups(backup_dir) == 1

    backup_path = _latest_backup_path(backup_dir)
    assert backup_path is not None

    # El respaldo debe ser SQLite válido y tener las mismas ventas
    ventas_respaldo = _count_sales(backup_path)
    assert ventas_respaldo == ventas_antes

    # Verificar integridad del respaldo
    with sqlite3.connect(backup_path) as con:
        res = con.execute("PRAGMA integrity_check;").fetchone()
        assert res and res[0] == "ok"


def test_bootstrap_no_duplicate_backup_same_day(temp_db):
    """
    Si el respaldo de hoy ya existe, no se duplica.
    """
    backup_dir = os.path.join(os.path.dirname(temp_db), "respaldos")
    os.makedirs(backup_dir, exist_ok=True)

    # Crear un respaldo "de hoy" manualmente
    today_str = datetime.now().strftime("%Y-%m-%d")
    existing_backup = os.path.join(backup_dir, f"cerveceria-{today_str}.db")
    shutil.copy2(temp_db, existing_backup)

    # Llamar bootstrap de nuevo
    db_manager.bootstrap()

    # Debe seguir habiendo solo 1 respaldo
    assert _count_backups(backup_dir) == 1


def test_bootstrap_backup_pruning_keeps_14_most_recent(temp_db, monkeypatch):
    """
    Poda: conserva solo los 14 respaldos más recientes y borra los demás.
    """
    backup_dir = os.path.join(os.path.dirname(temp_db), "respaldos")
    os.makedirs(backup_dir, exist_ok=True)

    # Crear 16 respaldos con fechas distintas (simulando días anteriores)
    base_date = datetime.now() - timedelta(days=20)
    for i in range(16):
        day = base_date + timedelta(days=i)
        day_str = day.strftime("%Y-%m-%d")
        backup_path = os.path.join(backup_dir, f"cerveceria-{day_str}.db")
        shutil.copy2(temp_db, backup_path)

    assert _count_backups(backup_dir) == 16

    # Llamar bootstrap -> debe podar a 14
    db_manager.bootstrap()

    assert _count_backups(backup_dir) == 14

    # Los que quedan deben ser los 14 más recientes (días 7 a 20)
    remaining = sorted([f for f in os.listdir(backup_dir) if f.startswith("cerveceria-") and f.endswith(".db")])
    assert len(remaining) == 14
    # 16 viejos + el de hoy = 17; se borran los 3 más antiguos
    expected_oldest = (base_date + timedelta(days=3)).strftime("%Y-%m-%d")
    assert remaining[0] == f"cerveceria-{expected_oldest}.db"
    assert remaining[-1] == f"cerveceria-{datetime.now().strftime('%Y-%m-%d')}.db"


def test_bootstrap_backup_failure_does_not_block_startup(temp_db, monkeypatch):
    """
    Un fallo en el respaldo (p.ej. permiso denegado, disco lleno) nunca impide que la app arranque.
    """
    # Un ARCHIVO llamado "respaldos" impide crear la carpeta: el respaldo falla.
    open(os.path.join(os.path.dirname(temp_db), "respaldos"), "w").close()

    db_manager.bootstrap()  # no debe lanzar

    with sqlite3.connect(temp_db) as con:
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()]
    assert "sales" in tables and "products" in tables