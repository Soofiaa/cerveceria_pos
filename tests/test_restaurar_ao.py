"""Fase AO: restaurar un respaldo desde la app (Caja 1, solo admin)."""

import hashlib
import os
import shutil
import sqlite3
from datetime import date

import flet as ft
import pytest

from core import config as core_config
from core import db_manager, licencia, respaldo_service as rs, session, turno_service
from core import user_service as us
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend, RemoteBackend
from flet_app.config_view import ConfigView
from flet_app.theme import get_theme
from tests.test_flet_reportes_config import FakePage
from tests.test_usuarios_w import _FlaskSession

TOKEN = "tok-ao"
FOTO = b"\xff\xd8foto-ao"
FOTO_H = hashlib.sha256(FOTO).hexdigest()


def _productos():
    with db_manager.get_conn() as con:
        return sorted(r[0] for r in con.execute("SELECT name FROM products"))


def _hash(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _cerrar_turnos():
    with db_manager.get_conn() as con:
        con.execute("UPDATE turnos SET cerrado_en='2026-01-01 00:00:00' WHERE cerrado_en IS NULL")
        con.commit()


@pytest.fixture
def base(temp_db, tmp_path, monkeypatch):
    """Base con 'Viejo' y foto, un respaldo de ese momento, y luego 'Nuevo' en la base activa."""
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN, mode="server"))
    with db_manager.get_conn() as con:
        con.execute("INSERT INTO products (name, sale_price, foto) VALUES ('Viejo', 100, ?)", (FOTO_H,))
        con.commit()
    _cerrar_turnos()
    respaldo = str(tmp_path / "respaldo.db")
    with db_manager.get_conn() as src, sqlite3.connect(respaldo) as dst:
        src.backup(dst)
    fotos_resp = os.path.join(rs.carpeta(), "fotos")
    os.makedirs(fotos_resp)
    with open(os.path.join(fotos_resp, FOTO_H + ".jpg"), "wb") as f:
        f.write(FOTO)
    with db_manager.get_conn() as con:
        con.execute("INSERT INTO products (name, sale_price) VALUES ('Nuevo', 200)")
        con.commit()
    _cerrar_turnos()
    yield respaldo
    licencia.set_modo("normal")


def test_restaura_datos_y_fotos_y_bloquea_hasta_reiniciar(base):
    assert "Nuevo" in _productos()
    r = rs.restaurar(base)
    assert "Viejo" in _productos() and "Nuevo" not in _productos()
    assert r["fotos"] == 1 and os.path.isfile(os.path.join(os.path.dirname(db_manager.DB_PATH), "fotos", FOTO_H + ".jpg"))
    assert licencia.solo_lectura() and licencia.get_aviso() == rs.MENSAJE_REINICIAR
    licencia.aplicar_licencia_cargada(None)  # cargar licencia no quita el bloqueo
    assert licencia.solo_lectura()
    log = open(os.path.join(os.path.dirname(db_manager.DB_PATH), "restauraciones.log"), encoding="utf-8").read()
    assert "AdminTest" in log and base in log and r["previo"] in log


def test_respaldo_previo_permite_volver(base):
    r = rs.restaurar(base)
    assert os.path.basename(r["previo"]).startswith("pre-restauracion-")
    assert any(x["origen"] == "Antes de restaurar" for x in rs.listar())
    licencia.set_modo("normal")
    rs.restaurar(r["previo"])
    assert "Nuevo" in _productos()


def test_fotos_existentes_no_se_recopian_y_faltantes_no_fallan(base):
    os.remove(os.path.join(rs.carpeta(), "fotos", FOTO_H + ".jpg"))
    assert rs.restaurar(base)["fotos"] == 0  # falta: producto sin foto, sin error
    licencia.set_modo("normal")
    destino = os.path.join(os.path.dirname(db_manager.DB_PATH), "fotos", FOTO_H + ".jpg")
    os.makedirs(os.path.dirname(destino))
    with open(destino, "wb") as f:
        f.write(FOTO)
    mtime = os.path.getmtime(destino)
    with open(os.path.join(rs.carpeta(), "fotos", FOTO_H + ".jpg"), "wb") as f:
        f.write(FOTO)
    assert rs.restaurar(base)["fotos"] == 0 and os.path.getmtime(destino) == mtime
    assert LocalBackend.foto("f" * 64) is None


def _sin_cambios(fn):
    antes = _hash(db_manager.DB_PATH), _productos()
    with pytest.raises((ValueError, PermissionError)) as exc:
        fn()
    assert (_hash(db_manager.DB_PATH), _productos()) == antes
    assert not [x for x in rs.listar() if x["origen"] == "Antes de restaurar"]
    return exc.value


@pytest.mark.parametrize("contenido,msg", [
    (b"hola, no soy una base", rs.MSG_NO_MIPOS),
    (b"", rs.MSG_NO_MIPOS),
])
def test_archivo_ajeno_se_rechaza(base, tmp_path, contenido, msg):
    p = tmp_path / "x.db"
    p.write_bytes(contenido)
    assert str(_sin_cambios(lambda: rs.restaurar(str(p)))) == msg


def test_sqlite_ajena_se_rechaza(base, tmp_path):
    p = str(tmp_path / "otra.db")
    with sqlite3.connect(p) as c:
        c.execute("CREATE TABLE cosas (x)")
    assert str(_sin_cambios(lambda: rs.restaurar(p))) == rs.MSG_NO_MIPOS


def test_truncado_y_corrupto_se_rechazan(base, tmp_path):
    data = open(base, "rb").read()
    trunc = tmp_path / "trunc.db"
    trunc.write_bytes(data[: len(data) // 2])
    assert str(_sin_cambios(lambda: rs.restaurar(str(trunc)))) in (rs.MSG_DANADO, rs.MSG_NO_MIPOS)
    corr = bytearray(data)
    corr[4096:8192] = b"\x55" * 4096
    p = tmp_path / "corr.db"
    p.write_bytes(bytes(corr))
    assert str(_sin_cambios(lambda: rs.restaurar(str(p)))) in (rs.MSG_DANADO, rs.MSG_NO_MIPOS)


def test_version_mas_nueva_se_rechaza(base):
    with sqlite3.connect(base) as c:
        c.execute(f"PRAGMA user_version = {db_manager.SCHEMA_VERSION + 1}")
    assert str(_sin_cambios(lambda: rs.restaurar(base))) == rs.MSG_NUEVO


def test_base_vieja_se_migra_en_la_copia(base, tmp_path):
    viejo = str(tmp_path / "vieja.db")
    with sqlite3.connect(viejo) as c:
        c.executescript("""
            CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT NOT NULL, sale_price INTEGER NOT NULL,
                                   purchase_price INTEGER NOT NULL DEFAULT 0, barcode TEXT UNIQUE);
            CREATE TABLE sales (id INTEGER PRIMARY KEY, datetime TEXT NOT NULL, total INTEGER NOT NULL,
                                pay_method TEXT NOT NULL);
            CREATE TABLE sale_items (id INTEGER PRIMARY KEY, sale_id INTEGER NOT NULL, product_id INTEGER,
                                     qty INTEGER NOT NULL, unit_price INTEGER NOT NULL);
            CREATE TABLE open_tickets (id INTEGER PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL);
            INSERT INTO products (name, sale_price) VALUES ('Antiguo', 50);
        """)
    antes = _hash(viejo)
    rs.restaurar(viejo)
    assert _hash(viejo) == antes  # el archivo elegido no se toca
    assert "Antiguo" in _productos()
    with db_manager.get_conn() as con:
        assert db_manager._column_exists(con, "products", "foto")
        assert con.execute("PRAGMA user_version").fetchone()[0] == db_manager.SCHEMA_VERSION
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_corte_a_mitad_deja_la_base_anterior(base, monkeypatch):
    with db_manager.get_conn() as con:  # base grande: el reemplazo toma varios pasos
        con.executemany("INSERT INTO products (name, sale_price) VALUES (?, 1)",
                        [(f"Relleno {i} " + "x" * 300,) for i in range(2000)])
        con.commit()
    antes = _productos()
    pasos = []

    def corte(status, remaining, total):
        pasos.append(remaining)
        if len(pasos) == 2:
            raise KeyboardInterrupt  # como apagar el PC
    monkeypatch.setattr(rs, "_progreso", corte)
    monkeypatch.setattr(rs, "_PAGINAS_POR_PASO", 1)
    with pytest.raises(KeyboardInterrupt):
        rs.restaurar(base)
    assert _productos() == antes
    with db_manager.get_conn() as con:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert not licencia.solo_lectura()


def test_si_falla_el_respaldo_previo_no_restaura(base, monkeypatch):
    def falla(*a, **k):
        raise OSError("disco lleno")
    with monkeypatch.context() as m:
        m.setattr(rs.shutil, "copyfile", falla)
        _sin_cambios(lambda: rs.restaurar(base))
    antes = _productos()
    real = shutil.copyfile

    def falla_previo(src, dst, *a, **k):
        if "pre-restauracion" in dst:
            raise OSError("disco lleno")
        return real(src, dst, *a, **k)
    monkeypatch.setattr(rs.shutil, "copyfile", falla_previo)
    with pytest.raises(OSError):
        rs.restaurar(base)
    assert _productos() == antes
    assert not [f for f in os.listdir(rs.carpeta()) if f.startswith("pre-restauracion")]


def test_respaldo_previo_copia_tal_cual_aunque_este_danada(base):
    with open(db_manager.DB_PATH, "r+b") as f:
        f.seek(0)
        f.write(b"basura")
    p = rs.respaldo_previo()
    assert open(p, "rb").read() == open(db_manager.DB_PATH, "rb").read()


def test_turno_abierto_bloquea(base):
    turno_service.open_turn(1, "Caja 1", 0)
    assert str(_sin_cambios(lambda: rs.restaurar(base))) == rs.MSG_TURNO


def test_cajero_bloquea(base):
    uid = us.create_user("Caje", "cajero", "1357")
    session.iniciar(us.get_user(uid))
    assert isinstance(_sin_cambios(lambda: rs.restaurar(base)), session.SinPermisoError)


def test_solo_lectura_bloquea(base):
    licencia.set_modo(licencia.SOLO_LECTURA)
    assert isinstance(_sin_cambios(lambda: rs.restaurar(base)), licencia.SoloLecturaError)


def test_caja_cliente_no_restaura(base):
    core_config.save_config({**core_config.load_config(), "mode": "client"})
    assert str(_sin_cambios(lambda: rs.restaurar(base))) == rs.MSG_CLIENTE


def test_paridad_local_remota_cliente_no_puede(base):
    remoto = RemoteBackend("http://caja1:8780", _FlaskSession(create_app().test_client()), TOKEN)
    assert not any("restaur" in r.rule or "respaldo" in r.rule for r in create_app().url_map.iter_rules())
    assert not hasattr(remoto, "restaurar") and not hasattr(LocalBackend(), "restaurar")
    view = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None, backend=remoto)
    assert view.resp_box.visible is False


# ---------- Configuracion ----------
def _dialogo(page):
    return next(c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open)


def test_config_lista_confirma_y_restaura(base):
    page, avisado = FakePage(), []
    db_manager.backup_diario_if_needed()
    view = ConfigView(page, get_theme("lila"), lambda n: None, lambda c: None, on_restaurado=lambda: avisado.append(1))
    assert view.resp_box.visible is True
    fila = view.resp_list.controls[0].controls[0].value
    assert "Automático" in fila
    assert rs.listar()[0]["fecha"] not in fila
    assert date.today().strftime("%d-%m-%Y") in fila
    view.pedir_restaurar(base, "2026-12-01 10:00")
    dlg = _dialogo(page)
    for palabra in ("ventas, caja, fiados, productos", "01-12-2026 10:00", "después de esa fecha se pierde"):
        assert palabra in dlg.content.value
    assert "2026-12-01" not in dlg.content.value
    dlg.actions[1].on_click(None)  # Cancelar
    assert "Nuevo" in _productos()
    view.pedir_restaurar(base, "2026-12-01 10:00")
    _dialogo(page).actions[0].on_click(None)
    assert "Nuevo" not in _productos() and avisado == [1]
    assert "Cierra y vuelve a abrir" in view.resp_msg.value


def test_config_turno_abierto_avisa_sin_dialogo(base):
    turno_service.open_turn(1, "Caja 1", 0)
    page = FakePage()
    view = ConfigView(page, get_theme("lila"), lambda n: None, lambda c: None)
    view.pedir_restaurar(base, "hoy")
    assert not [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open]
    assert view.resp_msg.value == rs.MSG_TURNO
