"""Fase T: verificacion y estado de la licencia.

Usa un par de claves Ed25519 de juguete generado aqui; nunca la clave real.
"""

import base64
import json
from datetime import date

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from core import licencia

_PRIV = Ed25519PrivateKey.generate()
PEM = _PRIV.public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
).decode("ascii")
HOY = date(2026, 12, 7)


def _payload(**cambios):
    p = {
        "version": 1, "licencia_id": "LIC-TEST", "local_nombre": "Bar Ñandú",
        "local_rut": "76.123.456-7", "plan": "mensual", "cajas": 2,
        "emitida_en": "2026-12-01", "vence_en": "2027-01-01",
        "aviso_dias": 7, "gracia_dias": 10,
    }
    p.update(cambios)
    return p


def _firmar(payload):
    canon = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    firma = base64.urlsafe_b64encode(_PRIV.sign(canon)).decode("ascii").rstrip("=")
    return {"payload": payload, "firma": firma}


# ---------- Firma ----------
def test_firma_valida():
    r = licencia.verificar_licencia(_firmar(_payload()), clave_publica_pem=PEM)
    assert r["valida"] is True
    assert r["payload"]["local_nombre"] == "Bar Ñandú"


def test_firma_valida_desde_texto_json():
    texto = json.dumps(_firmar(_payload()), ensure_ascii=False)
    assert licencia.verificar_licencia(texto, clave_publica_pem=PEM)["valida"] is True


def test_payload_alterado():
    datos = _firmar(_payload())
    datos["payload"]["cajas"] = 99
    r = licencia.verificar_licencia(datos, clave_publica_pem=PEM)
    assert r["valida"] is False and r["payload"] is None
    assert "firma" in r["motivo"].lower()


def test_firmada_por_otra_clave_no_vale_con_la_real():
    r = licencia.verificar_licencia(_firmar(_payload()))  # clave embebida por defecto
    assert r["valida"] is False


@pytest.mark.parametrize("datos", [
    "{esto no es json",
    b"\xff\xfe basura",
    "[1, 2, 3]",
    {},
    {"payload": _payload()},
    {"firma": "abc"},
    {"payload": "texto", "firma": "abc"},
    {"payload": _payload(), "firma": "%%%no-base64%%%"},
    {"payload": _payload(), "firma": "abc"},
    None,
])
def test_archivo_corrupto_o_incompleto_nunca_lanza(datos):
    r = licencia.verificar_licencia(datos, clave_publica_pem=PEM)
    assert r["valida"] is False
    assert r["motivo"]


# ---------- Estado ----------
def test_perpetua():
    r = licencia.estado_licencia(_payload(plan="perpetua", vence_en=None), HOY)
    assert r == {"estado": "perpetua", "dias_restantes": None}


@pytest.mark.parametrize("vence, estado, dias", [
    ("2026-12-15", "vigente", 8),
    ("2026-12-14", "por_vencer", 7),   # borde: faltan exactamente aviso_dias
    ("2026-12-07", "por_vencer", 0),   # vence hoy
    ("2026-12-06", "gracia", -1),
    ("2026-11-27", "gracia", -10),     # borde: vencida hace exactamente gracia_dias
    ("2026-11-26", "vencida", -11),
])
def test_estados_por_fecha(vence, estado, dias):
    r = licencia.estado_licencia(_payload(vence_en=vence), HOY)
    assert r == {"estado": estado, "dias_restantes": dias}


# Formato exacto del emisor: ISO con microsegundos y +00:00. Mediodía UTC cae en
# el mismo día local en cualquier zona entre UTC-11 y UTC+11.
@pytest.mark.parametrize("vence, estado, dias", [
    ("2026-12-15T12:00:00.123456+00:00", "vigente", 8),
    ("2026-12-08T12:00:00.123456+00:00", "por_vencer", 1),
    ("2026-11-26T12:00:00.123456+00:00", "vencida", -11),
])
def test_estados_formato_emisor(vence, estado, dias):
    assert licencia.estado_licencia(_payload(vence_en=vence), HOY) == {"estado": estado, "dias_restantes": dias}


def test_describir_formato_emisor_muestra_fecha():
    lineas, aviso = licencia.describir(_ok(_payload(vence_en="2026-12-08T12:00:00.123456+00:00")), HOY)
    assert "Vence el 08-12-2026 (queda 1 día)." in lineas
    assert lineas[-1] == "Estado: Por vencer" and aviso == "La licencia vence en 1 día."


def test_formato_emisor_se_pasa_a_fecha_local():
    from datetime import datetime
    txt = "2026-12-08T23:30:00.123456+00:00"
    assert licencia._parse_fecha_dia(txt) == datetime.fromisoformat(txt).astimezone().date()


def test_mensual_sin_vencimiento_cuenta_como_vencida():
    assert licencia.estado_licencia(_payload(vence_en=None), HOY)["estado"] == "vencida"


# ---------- Archivo licencia.json ----------
def test_sin_licencia(tmp_path):
    r = licencia.leer_licencia_archivo(str(tmp_path / "licencia.json"))
    assert r["existe"] is False and r["valida"] is False


def test_guardar_y_leer(tmp_path, monkeypatch):
    monkeypatch.setattr(licencia, "CLAVE_PUBLICA_PEM", PEM)
    path = str(tmp_path / "licencia.json")
    licencia.guardar_licencia(_firmar(_payload()), path)
    r = licencia.leer_licencia_archivo(path)
    assert r["existe"] is True and r["valida"] is True


def test_cargar_valida_guarda_copia(tmp_path, monkeypatch):
    monkeypatch.setattr(licencia, "CLAVE_PUBLICA_PEM", PEM)
    origen = tmp_path / "descarga.json"
    origen.write_text(json.dumps(_firmar(_payload(vence_en="2099-01-01")), ensure_ascii=False), encoding="utf-8")
    destino = tmp_path / "MiPOS" / "licencia.json"
    r = licencia.cargar_licencia(str(origen), str(destino))
    assert r["valida"] is True
    assert json.loads(destino.read_text(encoding="utf-8")) == json.loads(origen.read_text(encoding="utf-8"))


@pytest.mark.parametrize("contenido", ["{roto", None])
def test_cargar_invalida_no_guarda_nada(tmp_path, monkeypatch, contenido):
    monkeypatch.setattr(licencia, "CLAVE_PUBLICA_PEM", PEM)
    if contenido is None:  # firma valida pero payload alterado
        datos = _firmar(_payload())
        datos["payload"]["plan"] = "perpetua"
        contenido = json.dumps(datos)
    origen = tmp_path / "descarga.json"
    origen.write_text(contenido, encoding="utf-8")
    destino = tmp_path / "licencia.json"
    destino.write_text("anterior", encoding="utf-8")
    r = licencia.cargar_licencia(str(origen), str(destino))
    assert r["valida"] is False
    assert destino.read_text(encoding="utf-8") == "anterior"  # la licencia previa queda intacta


def test_cargar_archivo_inexistente(tmp_path):
    r = licencia.cargar_licencia(str(tmp_path / "no-existe.json"), str(tmp_path / "licencia.json"))
    assert r["valida"] is False and not (tmp_path / "licencia.json").exists()


# ---------- Texto de Configuracion y aviso ----------
def _ok(payload):
    return {"existe": True, "valida": True, "payload": payload, "motivo": ""}


def test_describir_sin_licencia_no_avisa():
    assert licencia.describir({"existe": False, "valida": False}) == (["Sin licencia."], None)


def test_describir_invalida_no_avisa():
    lineas, aviso = licencia.describir({"existe": True, "valida": False, "motivo": "firma rota"})
    assert "inválida" in lineas[0] and aviso is None


def test_describir_vigente():
    lineas, aviso = licencia.describir(_ok(_payload(vence_en="2027-01-01")), HOY)
    assert lineas == [
        "Local: Bar Ñandú (76.123.456-7)", "Plan: Mensual · Cajas: 2",
        "Vence el 01-01-2027 (quedan 25 días).", "Estado: Vigente",
    ]
    assert aviso is None


@pytest.mark.parametrize("vence, aviso", [
    ("2026-12-10", "La licencia vence en 3 días."),
    ("2026-12-01", "La licencia está vencida. Renuévala en Configuración."),
    ("2026-10-01", "La licencia está vencida. Renuévala en Configuración."),
])
def test_describir_avisa_por_vencer_y_vencida(vence, aviso):
    assert licencia.describir(_ok(_payload(vence_en=vence)), HOY)[1] == aviso


def test_describir_perpetua():
    lineas, aviso = licencia.describir(_ok(_payload(plan="perpetua", vence_en=None)), HOY)
    assert "Vencimiento: no vence (perpetua)." in lineas and aviso is None


# ---------- Configuracion (Flet) ----------
class _Page:
    def __init__(self):
        self.overlay, self.controls = [], []

    def update(self):
        pass


@pytest.fixture
def cfg_aislada(tmp_path, monkeypatch):
    from core import config as core_config
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setattr(licencia, "LICENCIA_PATH", str(tmp_path / "licencia.json"))
    monkeypatch.setattr(licencia, "CLAVE_PUBLICA_PEM", PEM)
    return tmp_path


def _textos(view):
    return [c.value for c in view.lic_info.controls]


def test_config_muestra_sin_licencia_y_carga_una(temp_db, cfg_aislada):
    from flet_app.config_view import ConfigView
    from flet_app.theme import get_theme

    avisos = []
    view = ConfigView(_Page(), get_theme("lila"), lambda n: None, lambda c: None,
                      on_licencia_change=avisos.append)
    assert view.lic_box in view._secciones["Licencia"].controls
    assert _textos(view) == ["Sin licencia."]

    origen = cfg_aislada / "descarga.json"
    origen.write_text(json.dumps(_firmar(_payload(vence_en="2099-01-01"))), encoding="utf-8")
    view.cargar_licencia(str(origen))
    assert (cfg_aislada / "licencia.json").exists()
    assert _textos(view)[0] == "Local: Bar Ñandú (76.123.456-7)"
    assert "guardada" in view.lic_msg.value and len(avisos) == 1


def test_config_rechaza_invalida_con_mensaje(temp_db, cfg_aislada):
    from flet_app.config_view import ConfigView
    from flet_app.theme import get_theme

    view = ConfigView(_Page(), get_theme("lila"), lambda n: None, lambda c: None)
    origen = cfg_aislada / "malo.json"
    origen.write_text("{roto", encoding="utf-8")
    view.cargar_licencia(str(origen))
    assert view.lic_msg.value.startswith("Licencia rechazada:")
    assert not (cfg_aislada / "licencia.json").exists()
    assert _textos(view) == ["Sin licencia."]


def _arrancar(cfg_aislada, contenido):
    """main() con licencia.json = contenido (None = sin archivo); devuelve (page, badge)."""
    from flet_app import main as pos_main
    from tests.test_flet_reportes_config import FakePage

    if contenido is not None:
        (cfg_aislada / "licencia.json").write_text(contenido, encoding="utf-8")
    page = FakePage()
    try:
        pos_main.main(page)
    finally:
        pos_main.apply_palette("lila")
    top_row = page.controls[0].controls[0].content.controls
    badge = next(c for c in top_row if getattr(c, "tooltip", None) == "Ver la licencia en Configuración")
    return page, badge


# Fase U cambio la regla de la Fase T ("nada se bloquea"): sin licencia valida
# la app abre igual, pero en solo lectura y con el aviso permanente (banner).
@pytest.mark.parametrize("contenido", [
    None,
    "{roto",
    json.dumps(_firmar(_payload(vence_en="2000-01-01"))),
], ids=["sin_archivo", "archivo_roto", "vencida"])
def test_arranque_abre_siempre_y_sin_licencia_valida_queda_en_solo_lectura(
        temp_db, cfg_aislada, escalera_real, contenido):
    page, badge = _arrancar(cfg_aislada, contenido)
    banner = page.controls[0].controls[-1]
    assert badge.visible is False
    assert banner.visible is True and banner.content.controls[1].value.startswith("Solo lectura.")
    assert licencia.get_modo() == licencia.SOLO_LECTURA


def test_arranque_avisa_por_vencer(temp_db, cfg_aislada, escalera_real):
    from datetime import timedelta
    vence = (date.today() + timedelta(days=3)).isoformat()
    page, badge = _arrancar(cfg_aislada, json.dumps(_firmar(_payload(vence_en=vence))))
    # El badge (aviso "faltan X días") sigue visible solo en modo "aviso".
    assert badge.visible is True and "vence en 3 días" in badge.content.controls[1].value
    assert licencia.get_modo() == "aviso"


def test_licencia_json_corrupto(tmp_path):
    path = tmp_path / "licencia.json"
    path.write_text("{roto", encoding="utf-8")
    r = licencia.leer_licencia_archivo(str(path))
    assert r["existe"] is True and r["valida"] is False


# ---------- Pegar licencia en la app ----------
def test_cargar_texto_valida_guarda_y_respalda_anterior(tmp_path, monkeypatch):
    monkeypatch.setattr(licencia, "CLAVE_PUBLICA_PEM", PEM)
    destino = tmp_path / "licencia.json"
    destino.write_text("anterior", encoding="utf-8")
    texto = json.dumps(_firmar(_payload(plan="perpetua", vence_en=None)), ensure_ascii=False)
    r = licencia.cargar_licencia_texto(texto, str(destino))
    assert r["valida"] is True and r["payload"]["plan"] == "perpetua"
    assert json.loads(destino.read_text(encoding="utf-8"))["payload"]["plan"] == "perpetua"
    assert (tmp_path / "licencia.json.bak").read_text(encoding="utf-8") == "anterior"


@pytest.mark.parametrize("texto", ["", "   ", "{roto", '{"payload": {}, "firma": "x"}'])
def test_cargar_texto_invalida_no_guarda(tmp_path, monkeypatch, texto):
    monkeypatch.setattr(licencia, "CLAVE_PUBLICA_PEM", PEM)
    destino = tmp_path / "licencia.json"
    destino.write_text("anterior", encoding="utf-8")
    r = licencia.cargar_licencia_texto(texto, str(destino))
    assert r["valida"] is False
    assert destino.read_text(encoding="utf-8") == "anterior"


def test_codigo_mipos1_ida_y_vuelta(tmp_path, monkeypatch):
    monkeypatch.setattr(licencia, "CLAVE_PUBLICA_PEM", PEM)
    codigo = licencia.codificar_codigo(_firmar(_payload(plan="perpetua", vence_en=None, cajas=2)))
    assert codigo.startswith("MIPOS1.")
    destino = tmp_path / "licencia.json"
    # con saltos de linea de por medio, como llega por WhatsApp
    pegado = codigo[:40] + "\n" + codigo[40:]
    r = licencia.cargar_licencia_texto(pegado, str(destino))
    assert r["valida"] is True and r["payload"]["cajas"] == 2
    assert json.loads(destino.read_text(encoding="utf-8"))["payload"]["plan"] == "perpetua"


def test_codigo_mipos1_alterado_no_guarda(tmp_path, monkeypatch):
    monkeypatch.setattr(licencia, "CLAVE_PUBLICA_PEM", PEM)
    datos = _firmar(_payload())
    datos["payload"]["cajas"] = 99  # alterado despues de firmar
    destino = tmp_path / "licencia.json"
    destino.write_text("anterior", encoding="utf-8")
    r = licencia.cargar_licencia_texto(licencia.codificar_codigo(datos), str(destino))
    assert r["valida"] is False
    assert destino.read_text(encoding="utf-8") == "anterior"


def test_cargar_archivo_txt_con_codigo(tmp_path, monkeypatch):
    monkeypatch.setattr(licencia, "CLAVE_PUBLICA_PEM", PEM)
    origen = tmp_path / "codigo.txt"
    origen.write_text(licencia.codificar_codigo(_firmar(_payload(vence_en="2099-01-01"))), encoding="utf-8")
    destino = tmp_path / "licencia.json"
    r = licencia.cargar_licencia(str(origen), str(destino))
    assert r["valida"] is True and destino.exists()
