"""Fase S: preparacion interna para boleta electronica (sin proveedor)."""

from datetime import date

import flet as ft
import pytest

from core import config as core_config
from core import db_manager
from core import dte_service as dte
from core import product_service as ps
from core import report_service as rs
from core import session, user_service as us
from core import ticket_service as ts
from flet_app import boletas as bol
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend
from flet_app.config_view import ConfigView
from flet_app.theme import get_theme
from tests.test_mesas_r import ClienteConClave, FakePage

TOKEN = "clave-dte"
HOY = date.today().isoformat()


@pytest.fixture
def cfg_file(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(path))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    return path


def _config(**extra):
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN, **extra))


def _ticket(total=1190):
    pid = ps.create_product("Rubia", total, stock=10)
    t = ts.create_ticket("Ticket 1")
    ts.add_item(t, pid, 1, total)
    return t


def _venta(total=1190):
    return LocalBackend().cobrar(_ticket(total), "efectivo", total)[0]


def _contar_docs():
    with db_manager.get_conn() as con:
        return con.execute("SELECT COUNT(*) FROM dte_documentos").fetchone()[0]


class EmisorQueFalla:
    def emitir(self, documento):
        raise dte.EmisorError("proveedor caido")


# ---------- Datos y config ----------
def test_migracion_crea_la_tabla_y_es_idempotente(temp_db):
    db_manager.bootstrap()
    db_manager.bootstrap()
    with db_manager.get_conn() as con:
        cols = [r[1] for r in con.execute("PRAGMA table_info(dte_documentos)")]
    assert cols == ["id", "sale_id", "tipo_dte", "folio", "estado", "proveedor", "referencia",
                    "neto", "iva", "total", "error", "created_at", "updated_at",
                    "idempotency_key", "respuesta", "ref_doc_id"]  # Fase AA


def test_defaults_de_config(cfg_file):
    assert core_config.DEFAULT_CONFIG["dte_enabled"] is False
    assert core_config.DEFAULT_CONFIG["dte_proveedor"] == ""
    cfg = core_config.load_config()
    assert cfg["dte_enabled"] is False and cfg["dte_proveedor"] == ""


@pytest.mark.parametrize("total,neto,iva", [(1190, 1000, 190), (100, 84, 16), (0, 0, 0)])
def test_calcular_desglose(total, neto, iva):
    assert dte.calcular_desglose(total) == (neto, iva, total)


# ---------- Servicio ----------
def test_registrar_documento_es_idempotente(temp_db, cfg_file):
    sale_id = _venta()  # dte apagado: no crea documento
    assert _contar_docs() == 0
    a = dte.registrar_documento(sale_id)
    b = dte.registrar_documento(sale_id)
    assert a["id"] == b["id"] and _contar_docs() == 1
    assert a["estado"] == "pendiente" and a["tipo_dte"] == 39
    assert (a["neto"], a["iva"], a["total"]) == (1000, 190, 1190)


def test_emisor_simulado_deja_simulada_sin_folio(temp_db, cfg_file):
    doc = dte.registrar_documento(_venta())
    out = dte.procesar_documento(doc["id"])
    assert out["estado"] == "simulada"
    assert out["folio"] is None
    assert out["proveedor"] == "simulacion"
    assert out["referencia"] == f"SIM-{doc['sale_id']}"


def test_emisor_que_falla_deja_error_y_la_cola_lo_recupera(temp_db, cfg_file):
    doc = dte.registrar_documento(_venta())
    out = dte.procesar_documento(doc["id"], EmisorQueFalla())
    assert out["estado"] == "error" and out["error"] == "proveedor caido"
    dte.procesar_pendientes()
    rec = dte.documento_de_venta(doc["sale_id"])
    assert rec["estado"] == "simulada" and rec["folio"] is None


def test_documento_de_venta_none_si_no_hay(temp_db):
    assert dte.documento_de_venta(999) is None
    dte.anular_documento(999)  # sin documento: no hace nada


# ---------- Gancho en el cobro ----------
def test_cobro_local_con_dte_apagado_no_crea_documento(temp_db, cfg_file):
    sale_id = _venta()
    assert dte.documento_de_venta(sale_id) is None and _contar_docs() == 0


def test_cobro_local_con_dte_encendido_queda_simulada(temp_db, cfg_file):
    _config(dte_enabled=True)
    sale_id = _venta()
    doc = dte.documento_de_venta(sale_id)
    assert doc["estado"] == "simulada" and doc["folio"] is None


def test_cobro_por_api_crea_un_solo_documento(temp_db, cfg_file):
    _config(dte_enabled=True)
    t = _ticket()
    client = ClienteConClave(create_app().test_client(), TOKEN)
    r = client.post(f"/api/tickets/{t}/charge", json={"pay_method": "efectivo", "expected_total": 1190})
    assert r.status_code == 201
    sale_id = r.get_json()["sale_id"]
    assert _contar_docs() == 1
    assert dte.documento_de_venta(sale_id)["estado"] == "simulada"


def test_si_el_emisor_falla_el_cobro_se_completa(temp_db, cfg_file, monkeypatch):
    _config(dte_enabled=True)
    monkeypatch.setattr(dte, "EmisorSimulado", EmisorQueFalla)
    sale_id = _venta()
    assert bol.get_sale(sale_id)["status"] == "pagada"
    assert dte.documento_de_venta(sale_id)["estado"] == "error"


def test_si_el_dte_revienta_el_cobro_se_completa(temp_db, cfg_file, monkeypatch):
    _config(dte_enabled=True)

    def boom(sale_id):
        raise RuntimeError("base del dte rota")

    monkeypatch.setattr(dte, "registrar_documento", boom)
    sale_id = _venta()
    assert bol.get_sale(sale_id)["status"] == "pagada"


# ---------- Anulacion ----------
def test_anular_venta_deja_el_documento_anulado(temp_db, cfg_file):
    _config(dte_enabled=True)
    sale_id = _venta()
    LocalBackend().annul_sale(sale_id)
    assert dte.documento_de_venta(sale_id)["estado"] == "anulada"


def test_anular_por_api_deja_el_documento_anulado(temp_db, cfg_file):
    _config(dte_enabled=True)
    sale_id = _venta()
    client = ClienteConClave(create_app().test_client(), TOKEN)
    assert client.post(f"/api/sales/{sale_id}/annul").status_code == 200
    assert dte.documento_de_venta(sale_id)["estado"] == "anulada"


# ---------- Comprobante ----------
def _texto(sale_id):
    return bol.receipt_text(bol.build_receipt(sale_id))


def test_comprobante_lleva_linea_solo_si_simulada(temp_db, cfg_file):
    sin_doc = _venta()
    assert bol.DTE_SIMULADO not in _texto(sin_doc)
    pendiente = _venta()
    dte.registrar_documento(pendiente)
    assert bol.DTE_SIMULADO not in _texto(pendiente)
    dte.procesar_documento(dte.documento_de_venta(pendiente)["id"])
    assert bol.DTE_SIMULADO in _texto(pendiente)
    dte.anular_documento(pendiente)
    assert bol.DTE_SIMULADO not in _texto(pendiente)
    assert bol.DTE_SIMULADO == "DOCUMENTO SIMULADO — SIN VALOR TRIBUTARIO"


# ---------- Reportes ----------
def test_list_sales_incluye_dte_estado(temp_db, cfg_file):
    sin_doc = _venta()
    _config(dte_enabled=True)
    con_doc = _venta()
    estados = {v["id"]: v["dte_estado"] for v in rs.list_sales(HOY, HOY)}
    assert estados == {sin_doc: None, con_doc: "simulada"}


def test_etiqueta_de_boleta_en_reportes():
    from flet_app.reportes_view import ReportesView
    lab = ReportesView._dte_label
    assert [lab(e) for e in ("simulada", "pendiente", "error", "anulada", None)] == \
        ["Simulada", "Pendiente", "Error", "Anulada", "—"]


# ---------- Vista de configuracion ----------
def _textos(box):
    return [c.value for c in box.controls if isinstance(c, ft.Text)]


def test_bloque_dte_en_modo_servidor(temp_db, cfg_file, monkeypatch):
    # Solo el Developer ve/edita la boleta electrónica.
    session.iniciar(us.get_user(us.crear_developer("2468")))
    monkeypatch.setattr(bol, "list_windows_printers", lambda: [])
    view = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None, backend=LocalBackend())
    assert view.sw_dte in view.dte_box.controls and view.sw_dte.label == "Emitir boleta electrónica"
    # Fase AA: el proveedor se elige; por defecto simulacion, con OpenFactura oculto.
    assert view.dd_dte_proveedor.value == "simulacion" and view.of_box.visible is False
    assert view.dte_warning.visible is False  # apagado: sin aviso
    view.sw_dte.value = True
    view._sync_dte_warning()
    assert view.dte_warning.visible is True  # encendido y sin RUT
    view.in_rut.value = "76.123.456-7"
    view._sync_dte_warning()
    assert view.dte_warning.visible is False
    view._save()
    assert core_config.load_config()["dte_enabled"] is True


def test_bloque_dte_en_modo_cliente_solo_informa(cfg_file, monkeypatch):
    class Remoto:
        is_remote = True

        def config(self):
            return {"business_name": "X"}

    monkeypatch.setattr(bol, "list_windows_printers", lambda: [])
    view = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None, backend=Remoto())
    # En caja adicional (y para admin) se ve bloqueada, sin campos poblados.
    assert view.dte_locked_box.visible is True and view.dte_box.visible is False
    assert "Bloqueado" in view.dte_locked_box.controls[1].controls[1].value
    assert view.sw_dte.value is False and view._of_apikey == ""
