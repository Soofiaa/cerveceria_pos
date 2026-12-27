"""0.2.18: version a la vista, aviso de version nueva y archivo de diagnostico."""
import asyncio
import os
import re
import threading
import tomllib

import flet as ft
import pytest
import requests

from core import cola_ventas as cola
from core import config as core_config
from core import diagnostico, registro_errores, version
from core import product_service as ps
from core import user_service as us
from flet_app import acerca, usuarios_view, version_auto
from flet_app import main as pos_main
from flet_app.backend import LocalBackend
from flet_app.theme import get_theme
from tests.test_modo_cliente import FakePage, _dialogs
from tests.test_vender_sin_caja1_0212 import _backend, _controles, _cortar, _vender, b, prods, red  # noqa: F401
from tests.test_venta_rapida_0213 import _abrir_pos, _textos

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _release(v="9.9.9", **cambios):
    return {"tag_name": f"v{v}", "draft": False, "prerelease": False, "html_url": "https://malo.example",
            "body": "SHA256: `" + "a" * 64 + "`",
            "assets": [{"name": f"MiPOS-Setup-{v}.exe", "size": 42_000_000,
                        "browser_download_url": version.url_instalador(v)}], **cambios}


class Internet:
    """requests.get falso: anota lo que se pide."""

    def __init__(self, datos=None, status=200, error=None):
        self.datos, self.status, self.error, self.pedidos = datos, status, error, []

    def __call__(self, url, **kw):
        self.pedidos.append((url, kw))
        if self.error:
            raise self.error
        r = requests.Response()
        r.status_code = self.status
        r.json = lambda: self.datos
        return r


# ---------- version ----------
def test_la_version_del_programa_es_la_del_instalador():
    with open(os.path.join(RAIZ, "pyproject.toml"), "rb") as f:
        assert tomllib.load(f)["project"]["version"] == version.VERSION


@pytest.mark.parametrize("texto,numero", [("v0.2.18", (0, 2, 18)), ("0.2.9", (0, 2, 9)), ("v0.2.18-beta", None),
                                          ("", None), (None, None), ("v1", None), ("v0.2.18\n", None)])
def test_lee_la_version(texto, numero):
    assert version.numero(texto) == numero


def test_compara_como_numeros_y_no_como_texto():
    assert version.numero("v0.2.18") > version.numero("v0.2.9")


# ---------- aviso ----------
def test_avisa_solo_si_hay_una_mas_nueva_con_instalador(monkeypatch):
    casos = [(_release(), "9.9.9"), (_release(version.VERSION), None), (_release("0.0.1"), None),
             (_release(assets=[]), None), (_release(draft=True), None), (_release(prerelease=True), None),
             (_release(tag_name="cualquiera"), None), ([], None), (None, None)]
    for datos, espera in casos:
        monkeypatch.setattr(requests, "get", Internet(datos))
        assert version.buscar_nueva() == espera, datos


@pytest.mark.parametrize("red_", [Internet(status=404), Internet(status=403), Internet(error=requests.ConnectionError()),
                                  Internet(error=requests.Timeout())])
def test_sin_internet_o_sin_permiso_no_molesta(monkeypatch, red_):
    monkeypatch.setattr(requests, "get", red_)
    with pytest.raises(version.SinRespuesta):
        version.buscar_nueva()


def test_la_consulta_no_lleva_nada_del_local(monkeypatch, temp_db):
    red_ = Internet(_release())
    monkeypatch.setattr(requests, "get", red_)
    version.buscar_nueva()
    (url, kw), = red_.pedidos
    assert url == f"https://api.github.com/repos/{version.DESCARGAS}/releases/latest"
    assert set(kw) == {"headers", "timeout"} and set(kw["headers"]) == {"User-Agent", "Accept"}
    assert kw["headers"]["User-Agent"] == "MiPOS"


def test_el_enlace_lo_arma_mi_pos_y_no_la_respuesta():
    assert version.enlace("9.9.9") == f"https://github.com/{version.DESCARGAS}/releases/tag/v9.9.9"


def test_revisa_una_sola_vez_al_abrir_y_no_reintenta_si_fallo(monkeypatch):
    consultas, avisos = [], []

    def buscar():
        consultas.append(1)
        if len(consultas) == 1:
            raise version.SinRespuesta()
        return {"version": "9.9.9"}

    monkeypatch.setattr(version, "buscar_release", buscar)
    monkeypatch.setattr(version_auto, "REINTENTO_S", 0.01, raising=False)
    version_auto.detener()
    try:
        version_auto.iniciar(lambda: avisos.append(1))
        version_auto._hilo.join(5)
        assert not version_auto._hilo.is_alive()
        version_auto.iniciar(lambda: avisos.append(1))  # reconstruir la pantalla no revisa de nuevo
        threading.Event().wait(0.05)
        assert consultas == [1] and version_auto.nueva() is None and avisos == []
    finally:
        version_auto.detener()

    try:  # recien al reabrir el programa se vuelve a preguntar
        version_auto.iniciar(lambda: avisos.append(1))
        version_auto._hilo.join(5)
        assert not version_auto._hilo.is_alive()
        assert consultas == [1, 1] and version_auto.nueva() == "9.9.9" and avisos == [1]
    finally:
        version_auto.detener()


# ---------- pantalla ----------
def test_se_ve_en_el_pos_y_al_ingresar(temp_db, tmp_path, monkeypatch):
    us.create_user("Ana", "admin", "1234")
    page = _abrir_pos(tmp_path, monkeypatch)
    botones = [c.content for c in _controles(page.controls[0]) if isinstance(c, ft.TextButton)]
    assert f"Mi POS {version.VERSION}" in botones
    page2 = FakePage()
    usuarios_view.open_login(page2, LocalBackend(), lambda u: None)
    assert any(version.VERSION in str(getattr(c, "content", "")) for c in _controles(_dialogs(page2)[-1]))


def test_franja_de_version_nueva_y_ahora_no(temp_db, tmp_path, monkeypatch):
    llamado = []
    monkeypatch.setattr(pos_main, "start_version_if_needed", llamado.append)
    page = _abrir_pos(tmp_path, monkeypatch)
    tareas = []
    page.run_task = lambda f, *a: tareas.append(asyncio.run(f(*a)))
    assert not any("versión nueva" in t for t in _visibles(page))
    monkeypatch.setattr(version_auto, "nueva", lambda: "9.9.9")
    llamado[0]()
    franja = [t for t in _visibles(page) if "versión nueva" in t]
    assert franja and "9.9.9" in franja[0] and version.VERSION in franja[0]
    next(c for c in _controles(page.controls[0]) if isinstance(c, ft.TextButton) and c.content == "Ahora no").on_click(None)
    assert not any("versión nueva" in t for t in _visibles(page))
    llamado[0]()
    assert not any("versión nueva" in t for t in _visibles(page))  # hasta volver a abrir


def _visibles(page):
    def ver(c, visto):
        if c is None or id(c) in visto or not isinstance(c, ft.BaseControl) or getattr(c, "visible", True) is False:
            return
        visto.add(id(c))
        if isinstance(c, ft.Text) and c.value:
            yield c.value
        yield from ver(getattr(c, "content", None), visto)
        for h in getattr(c, "controls", None) or []:
            yield from ver(h, visto)
    return list(ver(page.controls[0], set()))


def _dlg_acerca(backend, monkeypatch, **kw):
    page = FakePage()
    acerca.abrir(page, get_theme("lila"), backend, **kw)
    return page, _dialogs(page)[-1]


def _txt(dlg):
    return " ".join(c.value for c in _controles(dlg) if isinstance(c, ft.Text) and c.value)


def test_caja_adicional_ve_la_version_de_la_caja1(b, red, monkeypatch):  # noqa: F811
    assert b.config()["version"] == version.VERSION
    assert "misma versión" in _txt(_dlg_acerca(b, monkeypatch)[1])
    monkeypatch.setattr(b, "config", lambda: {"version": "0.2.1"})
    assert "Caja 1 tiene la 0.2.1" in _txt(_dlg_acerca(b, monkeypatch)[1])
    monkeypatch.setattr(b, "config", lambda: {})  # Caja 1 anterior a la 0.2.18
    assert "Caja 1 tiene una versión anterior" in _txt(_dlg_acerca(b, monkeypatch)[1])


# ---------- diagnostico ----------
SECRETOS = {"business_name": "Botilleria Los Aromos", "rut": "76.543.210-K", "address": "Av. Siempreviva 742",
            "phone": "56987654321", "api_token": "token-super-secreto", "api_session_secret": "secreto-de-sesion",
            "inventory_key": "clave-inventario", "server_url": "http://192.168.7.33:8780"}


@pytest.fixture
def local(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setattr(registro_errores, "_vistos", {})
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, **SECRETOS))
    us.create_user("Valentina", "cajero")
    us.create_user("Ana", "admin", "4821")
    ps.create_product("Cerveza Secreta", 1500, stock=10)
    return LocalBackend()


def test_trae_version_estado_y_errores(local):
    registro_errores.registrar("Imprimir", ZeroDivisionError("x"))
    t = diagnostico.texto(local)
    assert f"Versión: {version.VERSION}" in t and "Caja: Caja 1" in t and "Imprimir | ZeroDivisionError" in t
    assert "Base de datos:" in t and "revisión ok" in t and "Licencia: normal" in t and "Respaldo externo:" in t


def test_no_lleva_nada_sensible_ni_aunque_este_en_el_registro(local):
    with open(registro_errores.ruta(), "a", encoding="utf-8") as f:
        f.write("2026-12-25 10:00:00 | POS | " + " | ".join(SECRETOS.values()) + f" | {os.path.expanduser('~')} | Valentina 10.0.0.25\n")
    t = diagnostico.texto(local)
    for dato in (*SECRETOS.values(), "192.168.7.33", "10.0.0.25", "Valentina", "Cerveza Secreta", "4821", os.path.expanduser("~")):
        assert dato not in t, dato
    assert "2026-12-25 10:00:00 | POS | [dato]" in t


def test_caja_adicional_cuenta_pendientes_sin_montos(b, red, prods):  # noqa: F811
    _cortar(b, red)
    _vender(b, prods["bebida"], 7)
    t = diagnostico.texto(b)
    assert "Caja: adicional" in t and "Sin conexión con la Caja 1: sí" in t and "Ventas por enviar: 1" in t
    assert "7000" not in t and "7.000" not in t and "Bebida" not in t


def test_sale_igual_aunque_una_parte_falle(local, monkeypatch):
    monkeypatch.setattr(cola, "resumen", lambda: 1 / 0)
    monkeypatch.setattr(diagnostico, "_base", lambda: 1 / 0)
    t = diagnostico.texto(local)
    assert "no se pudo leer (ZeroDivisionError)" in t and f"Versión: {version.VERSION}" in t


def test_registro_grande_se_recorta_a_lo_mas_nuevo(local):
    with open(registro_errores.ruta(), "w", encoding="utf-8") as f:
        f.writelines(f"2026-12-25 10:00:00 | linea-{i}\n" for i in range(60000))
    t = diagnostico.texto(local)
    assert len(t) < 450_000 and "linea-59999" in t and "linea-0\n" not in t


def test_boton_guarda_el_archivo_donde_se_elige(local, tmp_path, monkeypatch):
    abiertas = []
    monkeypatch.setattr(acerca, "abrir_carpeta", abiertas.append)
    page, dlg = _dlg_acerca(local, monkeypatch)
    pedido = {}

    async def save_file(self, **kw):
        pedido.update(kw)
        return str(tmp_path / "diag")
    monkeypatch.setattr(ft.FilePicker, "save_file", save_file)
    btn = next(c for c in _controles(dlg) if getattr(c, "content", None) == "Enviar diagnóstico")
    asyncio.run(btn.on_click(None))
    assert re.fullmatch(r"MiPOS-diagnostico-\d{4}-\d\d-\d\d_\d{4}\.txt", pedido["file_name"])
    with open(tmp_path / "diag.txt", encoding="utf-8-sig") as f:
        assert f"Versión: {version.VERSION}" in f.read()
    assert abiertas == [str(tmp_path)] and "soporte" in _txt(dlg)


def test_boton_si_no_se_puede_escribir_lo_dice(local, tmp_path, monkeypatch):
    page, dlg = _dlg_acerca(local, monkeypatch)

    async def save_file(self, **kw):
        return str(tmp_path / "no-existe" / "d.txt")
    monkeypatch.setattr(ft.FilePicker, "save_file", save_file)
    btn = next(c for c in _controles(dlg) if getattr(c, "content", None) == "Enviar diagnóstico")
    asyncio.run(btn.on_click(None))
    assert "No se pudo guardar" in _txt(dlg)


def test_desde_el_ingreso_tambien_y_cerrar_vuelve_a_el(b, red):  # noqa: F811
    page = FakePage()
    usuarios_view.open_login(page, b, lambda u: None)
    login = _dialogs(page)[-1]
    next(c for c in _controles(login) if version.VERSION in str(getattr(c, "content", ""))).on_click(None)
    dlg = _dialogs(page)[-1]
    assert dlg is not login and not login.open
    next(a for a in dlg.actions if a.content == "Cerrar").on_click(None)
    assert login.open
