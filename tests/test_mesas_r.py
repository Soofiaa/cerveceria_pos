"""Tests de la Fase R: modo mesas (core, configuracion, API, paridad y vista de venta)."""

import types
from datetime import datetime, timedelta

import flet as ft
import pytest

from core import config as core_config
from core import db_manager
from core import product_service as ps
from core import sales_service as ss
from core import ticket_service as ts
from flet_app import main as pos_main
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend, RemoteBackend
from flet_app.config_view import ConfigView
from flet_app.theme import get_theme
from tests.test_api_client import FlaskSession

TOKEN = "clave-mesas"


@pytest.fixture
def cfg_file(tmp_path, monkeypatch):
    """Config temporal: nunca se lee ni escribe la config real del usuario."""
    path = tmp_path / "config.json"
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(path))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    return path


def _config(**extra):
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN, **extra))


class ClienteConClave:
    def __init__(self, flask_client, token=TOKEN):
        self._c, self._token = flask_client, token

    def sin_clave(self):
        return self._c

    def get(self, *a, **kw):
        return self._c.get(*a, headers={"X-Caja-Token": self._token}, **kw)

    def post(self, *a, **kw):
        return self._c.post(*a, headers={"X-Caja-Token": self._token}, **kw)


@pytest.fixture
def client(temp_db, cfg_file):
    return ClienteConClave(create_app().test_client())


def _libre(estado, nombre):
    return next(m for m in estado if m["name"] == nombre)


# ---------- Migracion ----------
def test_migracion_agrega_table_name_y_es_idempotente(temp_db):
    db_manager.migrate_tables_columns_if_missing()  # segunda vez: no falla
    with db_manager.get_conn() as con:
        for tabla in ("open_tickets", "sales"):
            cols = [r[1] for r in con.execute(f"PRAGMA table_info({tabla})")]
            assert "table_name" in cols


# ---------- Core: ticket_for_table ----------
def test_ticket_for_table_dos_veces_devuelve_el_mismo_ticket(temp_db):
    a = ts.ticket_for_table("Mesa 1")
    assert ts.ticket_for_table("Mesa 1") == a
    assert ts.get_ticket(a)["name"] == "Mesa 1" and ts.get_ticket(a)["table_name"] == "Mesa 1"
    assert len(ts.list_open_tickets()) == 1


def test_dos_mesas_distintas_tienen_tickets_distintos(temp_db):
    assert ts.ticket_for_table("Mesa 1") != ts.ticket_for_table("Mesa 2")


def test_create_ticket_con_mesa_usa_su_nombre_y_sin_mesa_queda_como_antes(temp_db):
    t = ts.create_ticket("Ignorado", table_name="Mesa 3")
    assert ts.get_ticket(t)["name"] == "Mesa 3"
    s = ts.create_ticket("Ticket 1")
    assert ts.get_ticket(s)["name"] == "Ticket 1" and ts.get_ticket(s)["table_name"] is None


def test_al_cobrar_la_mesa_queda_libre_y_la_venta_guarda_su_mesa(temp_db, cfg_file):
    _config(tables_enabled=True)
    pid = ps.create_product("Rubia", 1500, stock=10)
    t = ts.ticket_for_table("Mesa 2")
    ts.add_item(t, pid, 2, 1500)
    assert _libre(ts.tables_state(), "Mesa 2")["ticket_id"] == t

    sale_id, _ = ss.cobrar_ticket(t, "efectivo", 3000)

    assert _libre(ts.tables_state(), "Mesa 2")["ticket_id"] is None
    with db_manager.get_conn() as con:
        assert con.execute("SELECT table_name FROM sales WHERE id=?", (sale_id,)).fetchone()[0] == "Mesa 2"
    # Mesa libre otra vez: pedir su ticket crea uno nuevo y vacio (SQLite puede reutilizar el id).
    nuevo = ts.ticket_for_table("Mesa 2")
    assert ts.list_items(nuevo) == [] and ts.get_ticket(nuevo)["pending_total"] == 0
    assert _libre(ts.tables_state(), "Mesa 2")["ticket_id"] == nuevo


def test_venta_sin_mesa_guarda_table_name_nulo(temp_db):
    pid = ps.create_product("Rubia", 1500, stock=10)
    t = ts.create_ticket("Ticket 1")
    ts.add_item(t, pid, 1, 1500)
    sale_id, _ = ss.cobrar_ticket(t, "efectivo", 1500)
    with db_manager.get_conn() as con:
        assert con.execute("SELECT table_name FROM sales WHERE id=?", (sale_id,)).fetchone()[0] is None


def test_borrar_el_ticket_libera_la_mesa(temp_db, cfg_file):
    t = ts.ticket_for_table("Mesa 1")
    ts.delete_ticket(t)
    assert _libre(ts.tables_state(), "Mesa 1")["ticket_id"] is None


# ---------- Core: tables_state ----------
def test_tables_state_refleja_total_y_created_at_y_mostrador_va_al_final(temp_db, cfg_file):
    pid = ps.create_product("Rubia", 1500, stock=10)
    t = ts.ticket_for_table("Mesa 4")
    ts.add_item(t, pid, 3, 1500)

    estado = ts.tables_state()

    assert [m["name"] for m in estado] == [f"Mesa {i}" for i in range(1, 7)] + ["Mostrador"]
    m4 = _libre(estado, "Mesa 4")
    assert m4["ticket_id"] == t and m4["total"] == 4500
    assert m4["created_at"] == ts.get_ticket(t)["created_at"]
    libre = _libre(estado, "Mesa 1")
    assert libre == {"name": "Mesa 1", "ticket_id": None, "total": 0, "created_at": None, "vacia": True}


def test_mostrador_se_comporta_como_una_mesa_mas(temp_db, cfg_file):
    t = ts.ticket_for_table("Mostrador")
    assert _libre(ts.tables_state(), "Mostrador")["ticket_id"] == t
    assert ts.tables_state()[-1]["name"] == "Mostrador"


def test_tables_state_usa_las_mesas_configuradas(temp_db, cfg_file):
    _config(tables=["Terraza", "Barra"])
    assert [m["name"] for m in ts.tables_state()] == ["Terraza", "Barra", "Mostrador"]


# ---------- Configuracion ----------
def test_clean_table_names_quita_vacios_duplicados_y_mostrador():
    assert core_config.clean_table_names(
        ["  Mesa 1 ", "", "Mesa 2", "Mesa 1", "   ", "Mostrador", "Barra"]
    ) == ["Mesa 1", "Mesa 2", "Barra"]


def test_config_por_defecto_trae_modo_apagado_y_seis_mesas(cfg_file):
    cfg = core_config.load_config()
    assert cfg["tables_enabled"] is False
    assert core_config.get_tables(cfg) == [f"Mesa {i}" for i in range(1, 7)]


class FakePage:
    def __init__(self):
        self.controls, self.overlay = [], []
        self.bgcolor = self.title = ""
        self.window = types.SimpleNamespace(width=1280, height=720, min_width=1000, min_height=650,
                                            maximized=False)
        self.updates = 0

    def add(self, *c):
        self.controls.extend(c)

    def update(self):
        self.updates += 1


def test_la_vista_de_configuracion_guarda_la_lista_limpia(cfg_file, monkeypatch):
    from flet_app import boletas as bol
    monkeypatch.setattr(bol, "list_windows_printers", lambda: [])
    view = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None, backend=LocalBackend())
    view.sw_tables.value = True
    view.in_tables.value = "  Mesa 1  \n\nMesa 2\nMesa 1\n   \nMostrador\nBarra\n"
    view._save()
    saved = core_config.load_config()
    assert saved["tables_enabled"] is True
    assert saved["tables"] == ["Mesa 1", "Mesa 2", "Barra"]


def test_con_modo_apagado_el_estado_de_mesas_no_se_usa(temp_db, cfg_file, monkeypatch):
    """Apagado (por defecto) la vista de venta no consulta las mesas ni pide ticket de mesa."""
    espia = []
    monkeypatch.setattr(ts, "tables_state", lambda: espia.append(1) or [])
    monkeypatch.setattr(ts, "ticket_for_table", lambda n: espia.append(n) or 0)
    backend = LocalBackend()
    monkeypatch.setattr(pos_main, "make_backend", lambda settings=None, session=None: backend)
    monkeypatch.setattr(backend, "tables_state", ts.tables_state, raising=False)
    monkeypatch.setattr(backend, "ticket_for_table", ts.ticket_for_table, raising=False)
    page = FakePage()
    pos_main.main(page)
    assert espia == []
    assert [t["table_name"] for t in ts.list_open_tickets()] == [None]


def test_el_bloque_de_mesas_en_modo_cliente_solo_informa(cfg_file, monkeypatch):
    class Remoto:
        is_remote = True

        def config(self):
            return {"business_name": "X", "tables_enabled": True, "tables": ["Mesa 1"]}

    from flet_app import boletas as bol
    monkeypatch.setattr(bol, "list_windows_printers", lambda: [])
    view = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None, backend=Remoto())
    textos = [c.value for c in view.tables_box.controls if isinstance(c, ft.Text)]
    assert "Las mesas se configuran en la Caja 1." in textos
    assert view.sw_tables not in view.tables_box.controls and view.in_tables not in view.tables_box.controls


# ---------- API ----------
def test_post_tickets_con_mesa_repetida_devuelve_el_ticket_existente(client):
    a = client.post("/api/tickets", json={"table_name": "Mesa 1"})
    b = client.post("/api/tickets", json={"table_name": "Mesa 1"})
    assert a.status_code == 201 and b.status_code == 201
    assert a.get_json()["id"] == b.get_json()["id"]
    assert a.get_json()["table_name"] == "Mesa 1" and a.get_json()["name"] == "Mesa 1"
    otra = client.post("/api/tickets", json={"table_name": "Mesa 2"}).get_json()
    assert otra["id"] != a.get_json()["id"]
    assert len(ts.list_open_tickets()) == 2


def test_post_tickets_sin_mesa_sigue_creando_tickets_sueltos(client):
    a = client.post("/api/tickets", json={"name": "Ticket 1"}).get_json()
    b = client.post("/api/tickets", json={"name": "Ticket 2"}).get_json()
    assert a["id"] != b["id"] and a["table_name"] is None


@pytest.mark.parametrize("valor", [5, "", "   ", ["x"]])
def test_post_tickets_con_mesa_invalida_da_400(client, valor):
    assert client.post("/api/tickets", json={"table_name": valor}).status_code == 400


def test_get_tables_exige_token_y_devuelve_el_estado(client):
    assert client.sin_clave().get("/api/tables").status_code == 401
    t = ts.ticket_for_table("Mesa 3")
    res = client.get("/api/tables")
    assert res.status_code == 200
    estado = res.get_json()
    assert estado == ts.tables_state()
    assert _libre(estado, "Mesa 3")["ticket_id"] == t and estado[-1]["name"] == "Mostrador"


def test_api_config_expone_las_mesas_sin_el_token(client):
    _config(tables_enabled=True, tables=["Terraza", "Barra"])
    body = client.get("/api/config").get_json()
    assert body["tables_enabled"] is True and body["tables"] == ["Terraza", "Barra"]
    assert "api_token" not in body and TOKEN not in str(body)


# ---------- Paridad Local / Remote ----------
def test_paridad_local_y_remote_de_tables_state_y_ticket_for_table(client):
    local = LocalBackend()
    remote = RemoteBackend("http://127.0.0.1:8780", session=FlaskSession(client.sin_clave()), token=TOKEN)

    t = remote.ticket_for_table("Mesa 5")
    assert local.ticket_for_table("Mesa 5") == t           # misma mesa, mismo ticket
    assert remote.ticket_for_table("Mesa 5") == t
    assert local.ticket_for_table("Mesa 6") != t

    assert remote.tables_state() == local.tables_state()
    assert _libre(remote.tables_state(), "Mesa 5")["ticket_id"] == t
    assert remote.config()["tables"] == core_config.get_tables(core_config.load_config())


# ---------- Vista de venta ----------
def _abrir_pos(monkeypatch, backend=None):
    backend = backend or LocalBackend()
    monkeypatch.setattr(pos_main, "make_backend", lambda settings=None, session=None: backend)
    page = FakePage()
    pos_main.main(page)
    return page, backend


def _tickets_box(page):
    return page.controls[0].controls[2].controls[0]


def _tarjetas(page):
    lista = _tickets_box(page).content.controls[1]
    grid = lista.controls[0]
    return grid.controls


def _textos(tarjeta):
    return [c.value for c in tarjeta.content.controls]


def test_con_modo_mesas_la_lista_se_reemplaza_por_la_grilla(temp_db, cfg_file, monkeypatch):
    _config(tables_enabled=True)
    page, _ = _abrir_pos(monkeypatch)
    tarjetas = _tarjetas(page)
    assert [_textos(t)[0] for t in tarjetas] == [f"Mesa {i}" for i in range(1, 7)] + ["Mostrador"]
    assert _textos(tarjetas[0]) == ["Mesa 1", "Libre"]
    # El boton "Nuevo ticket" no tiene sentido con mesas.
    assert _tickets_box(page).content.controls[2].visible is False


def test_tocar_una_mesa_libre_la_crea_y_la_deja_activa_y_se_ve_ocupada(temp_db, cfg_file, monkeypatch):
    import asyncio

    _config(tables_enabled=True)
    pid = ps.create_product("Rubia", 1500, barcode="7801", stock=10)
    page, backend = _abrir_pos(monkeypatch)

    asyncio.run(_tarjetas(page)[1].on_click(None))      # Mesa 2
    t = _libre(ts.tables_state(), "Mesa 2")["ticket_id"]
    assert t is not None
    ts.add_item(t, pid, 2, 1500)
    asyncio.run(_tarjetas(page)[1].on_click(None))      # tocarla de nuevo no duplica el ticket
    assert len([x for x in ts.list_open_tickets() if x["table_name"] == "Mesa 2"]) == 1

    textos = _textos(_tarjetas(page)[1])
    assert textos[0] == "Mesa 2" and textos[1] == "$3.000" and textos[2].startswith("hace ")


def test_mesa_de_otro_dia_muestra_la_fecha_chilena(temp_db, cfg_file, monkeypatch):
    _config(tables_enabled=True)
    t = ts.ticket_for_table("Mesa 1")
    ts.add_item(t, ps.create_product("Rubia", 1500, stock=10), 1, 1500)
    ayer = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d 10:00:00")
    with db_manager.get_conn() as con:
        con.execute("UPDATE open_tickets SET created_at=? WHERE id=?", (ayer, t))
        con.commit()
    page, _ = _abrir_pos(monkeypatch)
    esperado = (datetime.now() - timedelta(days=2)).strftime("%d-%m-%Y")
    assert _textos(_tarjetas(page)[0])[2] == esperado


def test_al_cobrar_la_mesa_vuelve_a_libre_en_la_grilla(temp_db, cfg_file, monkeypatch):
    import asyncio

    _config(tables_enabled=True)
    ps.create_product("Rubia", 1500, barcode="7801", stock=10)
    page, backend = _abrir_pos(monkeypatch)
    asyncio.run(_tarjetas(page)[0].on_click(None))      # Mesa 1
    t = _libre(ts.tables_state(), "Mesa 1")["ticket_id"]
    ts.add_item(t, ps.find_product_by_exact_code_or_name("7801")["id"], 1, 1500)
    asyncio.run(_tarjetas(page)[0].on_click(None))      # refresca la vista con el ticket cargado
    assert _textos(_tarjetas(page)[0])[1] == "$1.500"

    # Cobro por el dialogo real de la vista.
    area = page.controls[0].controls[2].controls[1].content
    area.controls[1].controls[1].on_click(None)
    dlg = [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open][-1]
    recibido = next(c for c in dlg.content.controls if isinstance(c, ft.TextField))
    recibido.value = "2000"
    recibido.on_change(None)
    asyncio.run(recibido.on_submit(None))

    assert _libre(ts.tables_state(), "Mesa 1")["ticket_id"] is None
    assert _textos(_tarjetas(page)[0]) == ["Mesa 1", "Libre"]       # la grilla se refresco
    with db_manager.get_conn() as con:
        assert con.execute("SELECT table_name FROM sales").fetchone()[0] == "Mesa 1"


def test_sin_modo_mesas_la_vista_queda_como_hoy(temp_db, cfg_file, monkeypatch):
    page, _ = _abrir_pos(monkeypatch)
    caja = _tickets_box(page).content.controls
    assert caja[2].visible is True                       # "Nuevo ticket" visible
    assert all(not isinstance(c, ft.GridView) for c in caja[1].controls)
    assert [t["table_name"] for t in ts.list_open_tickets()] == [None]
