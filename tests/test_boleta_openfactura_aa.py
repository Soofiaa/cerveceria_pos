"""Fase AA: boleta electronica con OpenFactura. Sin red: un doble de requests
devuelve respuestas con la forma real del sandbox (FOLIO/TOKEN, OF-06...)."""

import json
import sqlite3

import pytest
import requests

from core import config as core_config
from core import db_manager, licencia, sales_service
from core import dte_service as dte
from core import fiado_service as fs
from core import product_service as ps
from core import ticket_service as ts
from flet_app import boletas as bol
from flet_app.backend import LocalBackend

APIKEY = "clave-de-prueba"
NEGOCIO = dict(business_name="Cervecería Test", rut="76.123.456-7", address="Calle 1", dte_giro="Bar",
               dte_comuna="Curicó")


class Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class FakeHttp:
    """Graba cada llamada; responde segun la Idempotency-Key como el sandbox."""

    def __init__(self):
        self.calls, self.emitidos, self.folio, self.caido = [], {}, 1000, False

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append(("post", url, json, headers))
        if self.caido:
            raise requests.ConnectionError("sin red")
        key = headers["Idempotency-Key"]
        if key in self.emitidos:  # el sandbox no duplica: OF-06 con el token original
            return Resp(400, {"error": {"code": "OF-06", "message": "Este DTE ya fue emitido (Idempotency-Key)",
                                        "details": [{"field": "token", "issue": self.emitidos[key][0]}]}})
        self.folio += 1
        self.emitidos[key] = (f"tok{self.folio}", self.folio)
        return Resp(200, {"TOKEN": f"tok{self.folio}", "FOLIO": self.folio})

    def get(self, url, headers=None, timeout=None):
        self.calls.append(("get", url, None, headers))
        token = url.split("/document/")[1].split("/")[0]
        folio = next(f for t, f in self.emitidos.values() if t == token)
        return Resp(200, {"json": {"Encabezado": {"IdDoc": {"Folio": str(folio)}}}})


@pytest.fixture
def http(temp_db, tmp_path, monkeypatch):
    """Caja con OpenFactura configurado (sandbox) y la red reemplazada por FakeHttp."""
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, dte_enabled=True, dte_proveedor="openfactura",
                                 openfactura_apikey=APIKEY, **NEGOCIO))
    fake = FakeHttp()
    real = dte.EmisorOpenFactura.__init__
    monkeypatch.setattr(dte.EmisorOpenFactura, "__init__", lambda self, cfg, http=None: real(self, cfg, fake))
    return fake


def _venta(total=2380, metodo="efectivo", **kw):
    pid = ps.create_product(f"Rubia {total}", total // 2, stock=10)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 2, total // 2)
    return LocalBackend().cobrar(tid, metodo, total, **kw)[0]


def _posts(http):
    return [c for c in http.calls if c[0] == "post"]


# ---------- defaults y configuracion ----------
def test_defaults_sandbox_y_boleta_apagada():
    d = core_config.DEFAULT_CONFIG
    assert d["dte_enabled"] is False and d["dte_ambiente"] == "sandbox" and d["openfactura_apikey"] == ""
    assert dte.OPENFACTURA_URLS == {"sandbox": "https://dev-api.haulmer.com",
                                    "produccion": "https://api.haulmer.com"}
    assert dte.EmisorOpenFactura({}).base_url == "https://dev-api.haulmer.com"
    assert dte.EmisorOpenFactura({"dte_ambiente": "otro"}).base_url == "https://dev-api.haulmer.com"
    assert dte.EmisorOpenFactura({"dte_ambiente": "produccion"}).base_url == "https://api.haulmer.com"


def test_la_api_key_no_esta_en_el_repo():
    import subprocess
    clave_publica = "928e15a2d14d4a62" + "92345f04960f4bd3"  # partida: este archivo no la contiene
    tracked = subprocess.run(["git", "grep", "-l", clave_publica], capture_output=True, text=True).stdout
    assert tracked == ""  # ni la clave publica de prueba: solo en config.json local


# ---------- emision ----------
def test_boleta_apagada_no_emite(http):
    core_config.save_config(dict(core_config.load_config(), dte_enabled=False))
    sale_id = _venta()
    assert dte.documento_de_venta(sale_id) is None and http.calls == []


def test_emision_ok_guarda_folio_estado_y_respuesta(http):
    sale_id = _venta(2380)
    doc = dte.documento_de_venta(sale_id)
    assert (doc["estado"], doc["folio"], doc["proveedor"], doc["referencia"]) == ("emitida", 1001, "openfactura", "tok1001")
    assert json.loads(doc["respuesta"]) == {"TOKEN": "tok1001", "FOLIO": 1001}
    (_, url, body, headers), = _posts(http)
    assert url == "https://dev-api.haulmer.com/v2/dte/document"
    assert headers == {"apikey": APIKEY, "Idempotency-Key": doc["idempotency_key"]}
    enc = body["dte"]["Encabezado"]
    assert enc["IdDoc"]["TipoDTE"] == 39 and enc["IdDoc"]["Folio"] == 0
    assert enc["Emisor"]["RUTEmisor"] == "76123456-7" and enc["Emisor"]["RznSocEmisor"] == "Cervecería Test"
    assert enc["Receptor"] == {"RUTRecep": "66666666-6"}
    assert enc["Totales"] == {"MntNeto": 2000, "IVA": 380, "MntTotal": 2380}
    assert body["dte"]["Detalle"] == [{"NroLinDet": 1, "NmbItem": "Rubia 2380", "QtyItem": 2,
                                       "PrcItem": 1190, "MontoItem": 2380}]
    assert f"Boleta electrónica N° 1001" in bol.receipt_text(bol.build_receipt(sale_id))


def test_error_de_red_deja_pendiente_y_la_venta_cobrada(http):
    http.caido = True
    sale_id = _venta()
    doc = dte.documento_de_venta(sale_id)
    assert doc["estado"] == "error" and doc["folio"] is None and "Sin conexión" in doc["error"]
    assert bol.get_sale(sale_id)["status"] == "pagada"


def test_reintento_no_duplica_folio(http):
    sale_id = _venta()
    primero = dte.documento_de_venta(sale_id)
    # La respuesta se perdio: el documento quedo en cola aunque el proveedor ya lo emitio.
    with db_manager.get_conn() as con:
        con.execute("UPDATE dte_documentos SET estado='error', folio=NULL WHERE id=?", (primero["id"],))
        con.commit()
    dte.procesar_pendientes()
    doc = dte.documento_de_venta(sale_id)
    assert doc["estado"] == "emitida" and doc["folio"] == 1001  # el mismo folio, recuperado
    assert len(http.emitidos) == 1  # el proveedor emitio una sola vez
    keys = {c[3]["Idempotency-Key"] for c in _posts(http)}
    assert keys == {primero["idempotency_key"]}
    dte.procesar_pendientes()  # emitida es final: no se vuelve a enviar
    assert len(_posts(http)) == 2


def test_cola_recupera_tras_volver_la_red_y_procesa_al_cobrar(http):
    http.caido = True
    s1 = _venta(1190)
    http.caido = False
    s2 = _venta(2380)  # el siguiente cobro procesa tambien la pendiente
    assert dte.documento_de_venta(s1)["estado"] == "emitida" and dte.documento_de_venta(s2)["estado"] == "emitida"
    assert {dte.documento_de_venta(s)["folio"] for s in (s1, s2)} == {1001, 1002}


def test_sin_red_la_cola_corta_en_el_primero(http):
    http.caido = True
    for total in (1190, 2380, 3570):
        _venta(total)
    http.calls.clear()
    dte.procesar_pendientes()
    assert len(_posts(http)) == 1  # no espera un timeout por documento


def test_rechazo_del_proveedor_queda_en_error(http, monkeypatch):
    monkeypatch.setattr(FakeHttp, "post", lambda self, url, **kw: Resp(400, {"error": {"code": "OF-01",
                                                                                        "message": "RUT inválido"}}))
    sale_id = _venta()
    doc = dte.documento_de_venta(sale_id)
    assert doc["estado"] == "error" and "RUT inválido" in doc["error"]


def test_faltan_datos_del_negocio_no_llama_al_proveedor(http):
    core_config.save_config(dict(core_config.load_config(), dte_giro="", dte_comuna=""))
    sale_id = _venta()
    doc = dte.documento_de_venta(sale_id)
    assert doc["estado"] == "error" and "giro" in doc["error"] and "comuna" in doc["error"]
    assert http.calls == []


def test_sin_apikey_no_llama_al_proveedor(http):
    core_config.save_config(dict(core_config.load_config(), openfactura_apikey=""))
    doc = dte.documento_de_venta(_venta())
    assert doc["estado"] == "error" and "API key" in doc["error"] and http.calls == []


def test_simulacion_sigue_igual(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, dte_enabled=True))
    doc = dte.documento_de_venta(_venta())
    assert doc["estado"] == "simulada" and doc["folio"] is None


# ---------- anulacion: nota de credito 61 ----------
def test_anular_boleta_emitida_encola_nota_de_credito(http):
    sale_id = _venta(2380)
    boleta = dte.documento_de_venta(sale_id)
    LocalBackend().annul_sale(sale_id)
    nc = dte.documento_de_venta(sale_id, 61)
    assert nc["ref_doc_id"] == boleta["id"] and nc["estado"] == "emitida" and nc["folio"] == 1002
    assert dte.documento_de_venta(sale_id)["estado"] == "emitida"  # la boleta original no se toca
    body = _posts(http)[-1][2]["dte"]
    assert body["Encabezado"]["IdDoc"]["TipoDTE"] == 61 and body["Encabezado"]["IdDoc"]["Folio"] == 0
    assert body["Referencia"] == [{"NroLinRef": 1, "TpoDocRef": 39, "FolioRef": 1001,
                                   "FchRef": body["Referencia"][0]["FchRef"], "CodRef": 1,
                                   "RazonRef": f"Anula venta {sale_id}"}]
    assert body["Encabezado"]["Totales"]["MntTotal"] == 2380


def test_anulacion_sin_red_deja_la_nota_en_cola_y_no_duplica(http):
    sale_id = _venta()
    http.caido = True
    LocalBackend().annul_sale(sale_id)
    assert dte.documento_de_venta(sale_id, 61)["estado"] == "error"
    dte.anular_documento(sale_id)  # anular dos veces no crea otra nota
    with db_manager.get_conn() as con:
        assert con.execute("SELECT COUNT(*) FROM dte_documentos WHERE tipo_dte=61").fetchone()[0] == 1
    http.caido = False
    dte.procesar_pendientes()
    assert dte.documento_de_venta(sale_id, 61)["estado"] == "emitida"


def test_anular_con_boleta_en_cola_emite_y_luego_encola_la_nota(http):
    http.caido = True
    sale_id = _venta()
    LocalBackend().annul_sale(sale_id)
    # Pudo haber llegado al proveedor: no se descarta, se espera su folio.
    assert dte.documento_de_venta(sale_id, 61) is None
    http.caido = False
    dte.procesar_pendientes()
    assert dte.documento_de_venta(sale_id)["estado"] == "emitida"
    assert dte.documento_de_venta(sale_id, 61)["estado"] == "emitida"


def test_anular_boleta_nunca_enviada_la_descarta(http):
    core_config.save_config(dict(core_config.load_config(), dte_enabled=False))
    sale_id = _venta()
    dte.registrar_documento(sale_id)  # pendiente, sin intento de envio
    LocalBackend().annul_sale(sale_id)
    assert dte.documento_de_venta(sale_id)["estado"] == "anulada"
    assert dte.documento_de_venta(sale_id, 61) is None and http.calls == []


def test_anular_por_api_encola_nota_de_credito(http):
    from flet_app.api_server import create_app
    from tests.test_mesas_r import ClienteConClave
    core_config.save_config(dict(core_config.load_config(), api_token="k"))
    sale_id = _venta()
    assert ClienteConClave(create_app().test_client(), "k").post(f"/api/sales/{sale_id}/annul").status_code == 200
    assert dte.documento_de_venta(sale_id, 61)["estado"] == "emitida"


# ---------- fiado ----------
def test_venta_fiada_emite_boleta_al_fiar(http):
    cid = fs.create_cliente("Juana")
    sale_id = _venta(2380, "fiado", cliente_fiado_id=cid)
    doc = dte.documento_de_venta(sale_id)
    assert (doc["estado"], doc["folio"]) == ("emitida", 1001)
    assert _posts(http)[0][2]["dte"]["Encabezado"]["Totales"]["MntTotal"] == 2380


def test_venta_fiada_sin_red_queda_en_cola(http):
    http.caido = True
    sale_id = _venta(2380, "fiado", cliente_fiado_id=fs.create_cliente("Juana"))
    assert dte.documento_de_venta(sale_id)["estado"] == "error"
    http.caido = False
    dte.procesar_pendientes()
    assert dte.documento_de_venta(sale_id)["estado"] == "emitida"


@pytest.mark.parametrize("monto", [1000, 2380])  # parcial y total
def test_abonar_no_emite_ningun_documento(http, monto):
    cid = fs.create_cliente("Juana")
    _venta(2380, "fiado", cliente_fiado_id=cid)
    http.calls.clear()
    fs.registrar_abono(cid, monto, "efectivo")
    if monto < 2380:
        fs.registrar_abono(cid, 2380 - monto, "tarjeta")  # salda el resto
    assert fs.get_cliente(cid)["saldo"] == 0 and http.calls == []
    with db_manager.get_conn() as con:
        assert con.execute("SELECT COUNT(*) FROM dte_documentos").fetchone()[0] == 1  # solo la boleta del fiado


# ---------- licencia y migracion ----------
def test_solo_lectura_no_emite(http):
    sale_id = _venta()
    with db_manager.get_conn() as con:
        con.execute("UPDATE dte_documentos SET estado='error' WHERE sale_id=?", (sale_id,))
        con.commit()
    licencia.set_modo(licencia.SOLO_LECTURA)
    http.calls.clear()
    dte.procesar_cola()
    assert http.calls == [] and dte.documento_de_venta(sale_id)["estado"] == "error"


def test_migracion_de_fase_s_conserva_datos_y_permite_nota(tmp_path, monkeypatch):
    db = tmp_path / "fase_s.db"
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE dte_documentos (id INTEGER PRIMARY KEY, sale_id INTEGER NOT NULL UNIQUE,
          tipo_dte INTEGER NOT NULL DEFAULT 39, folio INTEGER, estado TEXT NOT NULL DEFAULT 'pendiente',
          proveedor TEXT, referencia TEXT, neto INTEGER, iva INTEGER, total INTEGER, error TEXT,
          created_at TEXT, updated_at TEXT);
        INSERT INTO dte_documentos (sale_id, estado, proveedor, referencia, neto, iva, total)
          VALUES (7, 'simulada', 'simulacion', 'SIM-7', 1000, 190, 1190);
    """)
    con.commit()
    con.close()
    monkeypatch.setattr(db_manager, "DB_PATH", str(db))
    db_manager.bootstrap()
    db_manager.bootstrap()  # idempotente
    with db_manager.get_conn() as con:
        row = con.execute("SELECT sale_id, estado, referencia, total, idempotency_key FROM dte_documentos").fetchone()
        assert row[:4] == (7, "simulada", "SIM-7", 1190) and row[4].startswith("mipos-")
        con.execute("INSERT INTO dte_documentos (sale_id, tipo_dte) VALUES (7, 61)")  # ya cabe la nota
        con.execute("INSERT INTO dte_documentos (sale_id, tipo_dte) VALUES (7, 61)")  # Fase AF: varias 61
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("INSERT INTO dte_documentos (sale_id, tipo_dte) VALUES (7, 39)")  # una sola boleta


def test_venta_existente_por_otro_metodo_no_cambia(http):
    sale_id = _venta(1190, "debito")
    assert dte.documento_de_venta(sale_id)["estado"] == "emitida"
    assert sales_service.items_de_venta(sale_id)[0]["qty"] == 2
