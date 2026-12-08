"""Fase U: tests específicos de la escalera de licencia (aviso, gracia, solo lectura),
reloj atrasado, rechazo de servicios y API, y desbloqueo.
"""

from datetime import date, timedelta
import base64
import json
import pytest

from core import licencia, product_service as ps, sales_service as ss, ticket_service as ts
from core import config as core_config
from flet_app.api_server import create_app


@pytest.fixture
def clean_licencia(tmp_path, monkeypatch):
    monkeypatch.setattr(licencia, "LICENCIA_PATH", str(tmp_path / "licencia.json"))
    monkeypatch.setattr(licencia, "RELOJ_PATH", str(tmp_path / "reloj.txt"))
    return tmp_path


# 1. Modos por fecha vía modo_licencia
@pytest.mark.parametrize("dias_offset, modo_esperado", [
    (15, "normal"),      # vigente
    (3, "aviso"),        # por vencer (aviso_dias = 7)
    (0, "aviso"),        # vence hoy
    (-10, "gracia"),     # gracia día 10 (gracia_dias = 10)
    (-11, "solo_lectura"), # vencida día 11
])
def test_modo_licencia_por_fecha(dias_offset, modo_esperado):
    hoy = date(2026, 12, 7)
    vence = (hoy + timedelta(days=dias_offset)).isoformat()
    payload = {
        "version": 1, "licencia_id": "L-1", "local_nombre": "Bar",
        "plan": "mensual", "cajas": 1, "vence_en": vence,
        "aviso_dias": 7, "gracia_dias": 10,
    }
    res = {"existe": True, "valida": True, "payload": payload}
    m = licencia.modo_licencia(res, hoy)
    assert m["modo"] == modo_esperado


# 2. Sin licencia, inválida, perpetua
def test_modo_licencia_casos_especiales():
    hoy = date(2026, 12, 7)
    # Sin licencia
    assert licencia.modo_licencia({"existe": False, "valida": False}, hoy)["modo"] == "solo_lectura"
    # Inválida
    assert licencia.modo_licencia({"existe": True, "valida": False, "motivo": "firma"}, hoy)["modo"] == "solo_lectura"
    # Perpetua
    payload = {"plan": "perpetua", "vence_en": None}
    assert licencia.modo_licencia({"existe": True, "valida": True, "payload": payload}, hoy)["modo"] == "normal"


# 3. Reloj atrasado
def test_reloj_atrasado(clean_licencia):
    hoy = date(2026, 12, 7)
    path = str(clean_licencia / "reloj.txt")
    # Primera vez: guarda hoy
    atrasado, h = licencia.verificar_reloj(hoy, path)
    assert atrasado is False

    # Si hoy es anterior (equipo con reloj movido atrás)
    ayer = date(2026, 12, 6)
    atrasado, h = licencia.verificar_reloj(ayer, path)
    assert atrasado is True


# 4. Cobrar en solo lectura rechazado en servicios
def test_servicios_rechazan_escritura_en_solo_lectura(temp_db):
    licencia.set_modo("solo_lectura")
    try:
        with pytest.raises(licencia.SoloLecturaError):
            ps.create_product("Cerveza", 1000, stock=10)
    finally:
        licencia.set_modo("normal")


# 5. 403 en la API en solo lectura
def test_api_rechaza_escritura_con_403(temp_db, tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(cfg))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token="tok"))
    
    app = create_app()
    client = app.test_client()
    headers = {"X-Caja-Token": "tok"}

    licencia.set_modo("solo_lectura")
    try:
        r = client.post("/api/tickets", json={"name": "Mesa 1"}, headers=headers)
        assert r.status_code == 403
        assert "solo lectura" in r.get_json()["error"].lower()
    finally:
        licencia.set_modo("normal")


# 6. Desbloqueo al cargar licencia válida y vigente
def test_desbloqueo_al_cargar_licencia(clean_licencia, monkeypatch):
    # Simula clave y archivo de licencia válida futura
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    priv = Ed25519PrivateKey.generate()
    pem = priv.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode("ascii")
    monkeypatch.setattr(licencia, "CLAVE_PUBLICA_PEM", pem)

    payload = {
        "version": 1, "licencia_id": "L-OK", "local_nombre": "Bar",
        "plan": "mensual", "cajas": 1, "vence_en": "2099-01-01",
        "aviso_dias": 7, "gracia_dias": 10,
    }
    canon = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    firma = base64_url = base64.urlsafe_b64encode(priv.sign(canon)).decode("ascii").rstrip("=")
    
    descarga = clean_licencia / "descarga.json"
    descarga.write_text(json.dumps({"payload": payload, "firma": firma}, ensure_ascii=False), encoding="utf-8")

    licencia.set_modo("solo_lectura")
    assert licencia.solo_lectura() is True

    # Cargar licencia desbloquea
    res = licencia.cargar_licencia(str(descarga), str(clean_licencia / "licencia.json"))
    assert res["valida"] is True
    
    # Simular lo que hace ConfigView / on_licencia_change al cargar
    m = licencia.modo_licencia(res)
    licencia.set_modo(m["modo"], m["aviso"])
    assert licencia.solo_lectura() is False
