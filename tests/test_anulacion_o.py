"""Tests de la Fase O: anulación de venta (core, reportes, API y paridad)."""

import pytest

from core import config as core_config
from core import db_manager
from core import product_service as ps
from core import report_service as rs
from core import sales_service as ss
from core import ticket_service as ts
from tests.test_api_client import DeadSession, FlaskSession
from flet_app.api_client import ApiError, SinConexion
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend, RemoteBackend


TOKEN = "clave-anulacion-test"


class ClienteConClave:
    def __init__(self, flask_client, token=TOKEN):
        self._c, self._token = flask_client, token

    def sin_clave(self):
        return self._c

    def _h(self, kw):
        headers = dict(kw.pop("headers", None) or {})
        if self._token is not None:
            headers.setdefault("X-Caja-Token", self._token)
        return headers

    def get(self, *a, **kw):
        return self._c.get(*a, headers=self._h(kw), **kw)

    def post(self, *a, **kw):
        return self._c.post(*a, headers=self._h(kw), **kw)


@pytest.fixture
def client(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    return ClienteConClave(create_app().test_client())


def test_anular_devuelve_stock_y_salta_producto_comun(temp_db):
    p1 = ps.create_product("Cerveza Rubia", 1500, 1000, stock=10)
    p_common = db_manager.ensure_common_product_exists()

    t_id = ts.create_ticket("Ticket 1")
    ts.add_item(t_id, p1, 3, 1500)
    ts.add_common_item(t_id, "Maní", 2, 800)

    # Stock de p1 pasa de 10 a 7
    sale_id, _ = ss.cobrar_ticket(t_id, "efectivo", 6100)
    assert ps.get_product(p1)["stock"] == 7

    # Anular restablece el stock de p1 a 10
    sale = ss.annul_sale(sale_id)
    assert sale["status"] == "anulada"
    assert sale["annulled_at"] is not None
    assert ps.get_product(p1)["stock"] == 10


def test_anular_dos_veces_o_id_inexistente_lanza_value_error(temp_db):
    p1 = ps.create_product("IPA", 2000, 1200, stock=5)
    t_id = ts.create_ticket("Ticket 2")
    ts.add_item(t_id, p1, 1, 2000)
    sale_id, _ = ss.cobrar_ticket(t_id, "efectivo", 2000)

    ss.annul_sale(sale_id)

    with pytest.raises(ValueError, match="ya está anulada"):
        ss.annul_sale(sale_id)

    with pytest.raises(ValueError, match="no existe"):
        ss.annul_sale(99999)


def test_reportes_excluyen_ventas_anuladas_y_list_sales_la_mantiene(temp_db):
    p1 = ps.create_product("Stout", 2000, 1000, stock=10)
    t1 = ts.create_ticket("T1")
    ts.add_item(t1, p1, 2, 2000)
    s1, _ = ss.cobrar_ticket(t1, "efectivo", 4000)

    t2 = ts.create_ticket("T2")
    ts.add_item(t2, p1, 1, 2000)
    s2, _ = ss.cobrar_ticket(t2, "efectivo", 2000)

    from datetime import date
    hoy = date.today().isoformat()
    # Antes de anular: 2 ventas, total 6000, profit 3000
    summ_before = rs.summary(hoy, hoy)
    assert summ_before["tickets"] == 2
    assert summ_before["total"] == 6000

    # Anular s2
    ss.annul_sale(s2)

    # Después de anular s2: 1 venta, total 4000, profit 2000
    summ_after = rs.summary(hoy, hoy)
    assert summ_after["tickets"] == 1
    assert summ_after["total"] == 4000
    assert summ_after["profit"] == 2000

    # top_products excluye la venta anulada
    top = rs.top_products(hoy, hoy)
    assert len(top) == 1
    assert top[0]["qty"] == 2
    assert top[0]["revenue"] == 4000

    # daily_totals excluye la venta anulada
    dt = rs.daily_totals(hoy, hoy)
    assert len(dt) == 1
    assert dt[0]["total"] == 4000

    # list_sales SIGUE mostrando s2 marcada como anulada
    all_sales = rs.list_sales(hoy, hoy)
    assert len(all_sales) == 2
    s2_dict = next(s for s in all_sales if s["id"] == s2)
    assert s2_dict["status"] == "anulada"
    assert s2_dict["annulled_at"] is not None


def test_api_ruta_y_paridad_backend(client, temp_db):
    c_flask = client.sin_clave()
    # 401 sin token
    res_no_auth = c_flask.post("/api/sales/1/annul")
    assert res_no_auth.status_code == 401

    # 404 venta inexistente
    res_404 = client.post("/api/sales/999/annul")
    assert res_404.status_code == 404

    # Crear venta real
    p1 = ps.create_product("Porter", 1500, 800, stock=5)
    t_id = ts.create_ticket("API T")
    ts.add_item(t_id, p1, 2, 1500)
    sale_id, _ = ss.cobrar_ticket(t_id, "efectivo", 3000)

    # Anular por API (200)
    res_ok = client.post(f"/api/sales/{sale_id}/annul")
    assert res_ok.status_code == 200
    data = res_ok.get_json()
    assert data["status"] == "anulada"
    assert data["annulled_at"] is not None

    # Anular por API de nuevo (409)
    res_409 = client.post(f"/api/sales/{sale_id}/annul")
    assert res_409.status_code == 409

    # Paridad LocalBackend vs RemoteBackend
    local_b = LocalBackend()
    t2 = ts.create_ticket("Paridad T")
    ts.add_item(t2, p1, 1, 1500)
    s2, _ = ss.cobrar_ticket(t2, "efectivo", 1500)

    res_local = local_b.annul_sale(s2)
    assert res_local["status"] == "anulada"

    flask_session = FlaskSession(client.sin_clave())
    remote_b = RemoteBackend("http://127.0.0.1:8780", session=flask_session, token=TOKEN)
    t3 = ts.create_ticket("Paridad Remote")
    ts.add_item(t3, p1, 1, 1500)
    s3, _ = ss.cobrar_ticket(t3, "efectivo", 1500)

    res_remote = remote_b.annul_sale(s3)
    assert res_remote["status"] == "anulada"
    
    # Test SinConexion
    dead_b = RemoteBackend("http://127.0.0.1:8780", session=DeadSession(), token=TOKEN)
    with pytest.raises(SinConexion):
        dead_b.annul_sale(s3)

