"""Tests de la Fase Q: producto comun en Flet (core, API, paridad y dialogo)."""

import asyncio
import types
from datetime import date

import flet as ft
import pytest

from core import config as core_config
from core import product_service as ps
from core import report_service as rs
from core import sales_service as ss
from core import ticket_service as ts
from flet_app import backend as backend_mod
from flet_app import main as pos_main
from flet_app.api_client import SinConexion
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend, RemoteBackend
from tests.test_api_client import DeadSession, FlaskSession

TOKEN = "clave-producto-comun"


class ClienteConClave:
    def __init__(self, flask_client, token=TOKEN):
        self._c, self._token = flask_client, token

    def sin_clave(self):
        return self._c

    def post(self, *a, **kw):
        return self._c.post(*a, headers={"X-Caja-Token": self._token}, **kw)


@pytest.fixture
def client(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    return ClienteConClave(create_app().test_client())


# ---------- Core ----------
def test_add_common_item_con_ticket_inexistente_lanza_value_error(temp_db):
    with pytest.raises(ValueError, match=r"^Ticket no existe\.$"):
        ts.add_common_item(99999, "Mani", 1, 500, 0)


# ---------- Ruta ----------
def test_ruta_exige_token(client):
    t = ts.create_ticket("T")
    res = client.sin_clave().post(f"/api/tickets/{t}/common-item", json={"qty": 1, "unit_price": 500})
    assert res.status_code == 401


def test_ruta_ticket_inexistente_da_404(client):
    res = client.post("/api/tickets/999/common-item", json={"qty": 1, "unit_price": 500})
    assert res.status_code == 404


@pytest.mark.parametrize("cuerpo", [
    {"qty": 0, "unit_price": 500},
    {"qty": 1, "unit_price": 0},
    {"qty": "1", "unit_price": 500},
    {"unit_price": 500},
])
def test_ruta_cantidad_o_precio_invalidos_dan_400(client, cuerpo):
    t = ts.create_ticket("T")
    res = client.post(f"/api/tickets/{t}/common-item", json=cuerpo)
    assert res.status_code == 400
    assert ts.list_items(t) == []


def test_ruta_carrera_ticket_borrado_tras_el_chequeo_da_409(client, monkeypatch):
    t = ts.create_ticket("T")
    real = ts.add_common_item

    def borra_y_agrega(*a, **k):
        ts.delete_ticket(t)  # el ticket desaparece entre el pre-chequeo y el insert
        return real(*a, **k)

    monkeypatch.setattr(ts, "add_common_item", borra_y_agrega)
    res = client.post(f"/api/tickets/{t}/common-item", json={"qty": 1, "unit_price": 500})
    assert res.status_code == 409 and "Ticket no existe" in res.get_json()["error"]


@pytest.mark.parametrize("nombre, esperado", [("Mani", "Mani (Producto común)"), (None, "Producto común"), ("  ", "Producto común")])
def test_ruta_crea_el_item_con_su_display_name(client, nombre, esperado):
    t = ts.create_ticket("T")
    cuerpo = {"qty": 2, "unit_price": 800, "gain_per_unit": 300}
    if nombre is not None:
        cuerpo["name"] = nombre
    res = client.post(f"/api/tickets/{t}/common-item", json=cuerpo)
    assert res.status_code == 201
    item = res.get_json()
    assert item["product_name"] == esperado and item["qty"] == 2 and item["unit_price"] == 800
    assert [(i["id"], i["product_name"]) for i in ts.list_items(t)] == [(item["id"], esperado)]


# ---------- Paridad Local / Remote ----------
def test_paridad_local_y_remote_de_add_common_item(client):
    local = LocalBackend()
    remote = RemoteBackend("http://127.0.0.1:8780", session=FlaskSession(client.sin_clave()), token=TOKEN)

    t1, t2 = ts.create_ticket("L"), ts.create_ticket("R")
    id_l = local.add_common_item(t1, "Mani", 3, 500, 200)
    id_r = remote.add_common_item(t2, "Mani", 3, 500, 200)
    assert isinstance(id_l, int) and isinstance(id_r, int)
    a, b = ts.list_items(t1)[0], ts.list_items(t2)[0]
    assert (a["product_name"], a["qty"], a["unit_price"]) == (b["product_name"], b["qty"], b["unit_price"])

    for backend in (local, remote):
        with pytest.raises(ValueError, match="Ticket no existe"):
            backend.add_common_item(99999, "x", 1, 500)
        with pytest.raises(ValueError):
            backend.add_common_item(t1, "x", 0, 500)

    muerto = RemoteBackend("http://127.0.0.1:8780", session=DeadSession(), token=TOKEN)
    with pytest.raises(SinConexion):
        muerto.add_common_item(t2, "x", 1, 500)


# ---------- Dialogo ----------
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


class Espia(LocalBackend):
    """LocalBackend que anota las llamadas a add_common_item."""

    def __init__(self):
        self.llamadas = []

    def add_common_item(self, ticket_id, name, qty, unit_price, gain_per_unit=0):
        self.llamadas.append((name, qty, unit_price, gain_per_unit))
        return ts.add_common_item(ticket_id, name, qty, unit_price, gain_per_unit)


def _abrir(monkeypatch, tmp_path, backend):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setattr(pos_main, "make_backend", lambda settings=None, session=None: backend)
    page = FakePage()
    pos_main.main(page)
    return page


def _boton_producto_comun(page):
    area = page.controls[0].controls[2].controls[1].content
    cabecera = area.controls[0].controls[1].content.controls[0].controls[0]
    return next(c for c in cabecera.controls if getattr(c, "content", None) == "Producto común" or getattr(c, "text", None) == "Producto común")


def _dialogo(page):
    return [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open][-1]


def _campos(dlg):
    nombre = dlg.content.controls[0]
    cantidad, precio, costo = dlg.content.controls[1].controls
    return nombre, cantidad, precio, costo


def _aceptar(dlg):
    next(a for a in dlg.actions if isinstance(a, ft.FilledButton)).on_click(None)


def _abrir_dialogo(monkeypatch, tmp_path, backend):
    page = _abrir(monkeypatch, tmp_path, backend)
    _boton_producto_comun(page).on_click(None)
    return page, _dialogo(page)


def test_dialogo_con_costo_manda_ganancia_precio_menos_costo(monkeypatch, temp_db, tmp_path):
    espia = Espia()
    page, dlg = _abrir_dialogo(monkeypatch, tmp_path, espia)
    nombre, cantidad, precio, costo = _campos(dlg)
    nombre.value, precio.value, costo.value = "Mani", "1000", "700"
    _aceptar(dlg)
    assert espia.llamadas == [("Mani", 1, 1000, 300)]
    assert dlg.open is False
    tid = pos_main_ticket(espia)
    assert [i["product_name"] for i in ts.list_items(tid)] == ["Mani (Producto común)"]


def test_dialogo_sin_costo_manda_ganancia_cero(monkeypatch, temp_db, tmp_path):
    espia = Espia()
    page, dlg = _abrir_dialogo(monkeypatch, tmp_path, espia)
    _nombre, cantidad, precio, _costo = _campos(dlg)
    cantidad.value, precio.value = "2", "$1.500"
    _aceptar(dlg)
    assert espia.llamadas == [("", 2, 1500, 0)]
    assert [i["product_name"] for i in ts.list_items(pos_main_ticket(espia))] == ["Producto común"]


@pytest.mark.parametrize("cant, prec, cost, texto", [
    ("1", "", "", "precio"),
    ("1", "0", "", "precio"),
    ("0", "1000", "", "cantidad"),
    ("abc", "1000", "", "cantidad"),
    ("1", "1000", "xyz", "costo"),
])
def test_dialogo_invalido_muestra_el_error_dentro_y_no_llama_al_backend(monkeypatch, temp_db, tmp_path, cant, prec, cost, texto):
    espia = Espia()
    page, dlg = _abrir_dialogo(monkeypatch, tmp_path, espia)
    _nombre, cantidad, precio, costo = _campos(dlg)
    cantidad.value, precio.value, costo.value = cant, prec, cost
    _aceptar(dlg)
    error = dlg.content.controls[-1]
    assert error.visible is True and texto in error.value.lower()
    assert dlg.open is True and espia.llamadas == []


def test_dialogo_trae_la_ayuda_y_la_cantidad_parte_en_1(monkeypatch, temp_db, tmp_path):
    page, dlg = _abrir_dialogo(monkeypatch, tmp_path, Espia())
    _n, cantidad, _p, _c = _campos(dlg)
    assert cantidad.value == "1"
    assert dlg.content.controls[2].value == (
        "Si no sabes el costo, déjalo vacío: la venta cuenta igual y la ganancia de este ítem queda en $0."
    )


def test_dialogo_sin_conexion_avisa_sin_excepciones(monkeypatch, temp_db, tmp_path):
    class Caido(Espia):
        def add_common_item(self, *a, **k):
            raise SinConexion("sin red")

    page, dlg = _abrir_dialogo(monkeypatch, tmp_path, Caido())
    _n, _c, precio, _k = _campos(dlg)
    precio.value = "1000"
    _aceptar(dlg)  # no debe lanzar
    assert dlg.open is False


def pos_main_ticket(backend):
    return backend.list_open_tickets()[0]["id"]


# ---------- Extremo a extremo ----------
def test_ticket_con_item_comun_cobrado_suma_su_ganancia_al_summary(temp_db):
    t = ts.create_ticket("E2E")
    ts.add_common_item(t, "Mani", 2, 1000, 300)
    ss.cobrar_ticket(t, "efectivo", 2000)
    hoy = date.today().isoformat()
    s = rs.summary(hoy, hoy)
    assert s["total"] == 2000 and s["tickets"] == 1
    assert s["profit"] == 600  # 2 x 300
