"""0.2.25: actualizacion de un clic desde el aviso de version nueva."""
import hashlib
import json
import os
from datetime import datetime, timedelta

import pytest
import requests

from core import actualizacion, config as core_config, version

CONTENIDO = b"MZ" + b"x" * 2_000_000
SHA = hashlib.sha256(CONTENIDO).hexdigest()


def _release(v="9.9.9", **cambios):
    datos = {"tag_name": f"v{v}", "draft": False, "prerelease": False,
             "body": f"Instalador de Mi POS para Windows.\n\nSHA256: `{SHA}`",
             "assets": [{"name": f"MiPOS-Setup-{v}.exe", "size": len(CONTENIDO),
                         "browser_download_url":
                             f"https://github.com/{version.DESCARGAS}/releases/download/v{v}/MiPOS-Setup-{v}.exe"}]}
    datos.update(cambios)
    return datos


# ---------- metadatos de la release ----------
def test_release_completa_con_huella_tamano_y_url_fija():
    r = version.release_desde_datos(_release())
    assert r == {"version": "9.9.9", "archivo": "MiPOS-Setup-9.9.9.exe", "tamano": len(CONTENIDO),
                 "sha256": SHA,
                 "url": f"https://github.com/{version.DESCARGAS}/releases/download/v9.9.9/MiPOS-Setup-9.9.9.exe"}


def test_huella_desde_digest_del_asset():
    datos = _release(body="sin huella aqui")
    datos["assets"][0]["digest"] = f"sha256:{SHA}"
    assert version.release_desde_datos(datos)["sha256"] == SHA


@pytest.mark.parametrize("cambios", [
    {"body": "sin huella"},                                            # falta la huella
    {"body": "SHA256: `xyz`"},                                         # huella invalida
    {"assets": []},                                                    # sin instalador
    {"assets": [{"name": "otro.exe", "size": 10,
                 "browser_download_url": "https://github.com/x/y/releases/download/v9.9.9/otro.exe"}]},
    {"assets": [{"name": "MiPOS-Setup-9.9.9.exe", "size": 10,          # url de otro repo
                 "browser_download_url": "https://github.com/otro/repo/releases/download/v9.9.9/MiPOS-Setup-9.9.9.exe"}]},
    {"assets": [{"name": "MiPOS-Setup-9.9.9.exe", "size": 10,          # url http, no https
                 "browser_download_url": f"http://github.com/{version.DESCARGAS}/releases/download/v9.9.9/MiPOS-Setup-9.9.9.exe"}]},
    {"assets": [{"name": "MiPOS-Setup-9.9.9.exe", "size": 5,           # tamano absurdo
                 "browser_download_url": f"https://github.com/{version.DESCARGAS}/releases/download/v9.9.9/MiPOS-Setup-9.9.9.exe"}]},
    {"draft": True}, {"prerelease": True}, {"tag_name": "cualquiera"},
])
def test_release_incompleta_o_ajena_no_se_ofrece(cambios):
    assert version.release_desde_datos(_release(**cambios)) is None


def test_version_igual_o_menor_no_se_ofrece():
    assert version.release_desde_datos(_release(version.VERSION)) is None
    assert version.release_desde_datos(_release("0.0.1")) is None


# ---------- «Ahora no» persistido por version ----------
def test_ahora_no_esconde_hasta_el_dia_siguiente(tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    hoy = datetime(2026, 12, 27, 13, 0)
    assert not actualizacion.pospuesta("9.9.9", hoy)
    actualizacion.posponer("9.9.9", hoy)
    assert actualizacion.pospuesta("9.9.9", hoy + timedelta(hours=5))       # reabrir hoy: sigue escondido
    assert not actualizacion.pospuesta("9.9.9", hoy + timedelta(days=1))    # manana vuelve
    assert not actualizacion.pospuesta("9.9.10", hoy)                       # otra version avisa igual


# ---------- descarga verificada ----------
class Respuesta:
    def __init__(self, contenido=CONTENIDO, status=200, url=None):
        self.contenido, self.status_code = contenido, status
        self.url = url or _release()["assets"][0]["browser_download_url"]
        self.headers = {"Content-Length": str(len(contenido))}

    def iter_content(self, chunk_size=1):
        for i in range(0, len(self.contenido), 65536):
            yield self.contenido[i:i + 65536]

    def close(self):
        pass


def test_descarga_con_progreso_y_verifica_huella(tmp_path):
    progreso = []
    ruta = actualizacion.descargar(version.release_desde_datos(_release()),
                                   progreso=lambda hecho, total: progreso.append((hecho, total)),
                                   get=lambda url, **kw: Respuesta(), carpeta=str(tmp_path))
    assert os.path.basename(ruta) == "MiPOS-Setup-9.9.9.exe"
    with open(ruta, "rb") as f:
        assert f.read() == CONTENIDO
    assert progreso and progreso[-1] == (len(CONTENIDO), len(CONTENIDO))
    assert not [n for n in os.listdir(tmp_path) if n.endswith(".part")]


def test_descarga_ya_verificada_no_se_baja_de_nuevo(tmp_path):
    rel = version.release_desde_datos(_release())
    ruta = actualizacion.descargar(rel, get=lambda url, **kw: Respuesta(), carpeta=str(tmp_path))

    def no_debe(url, **kw):
        raise AssertionError("no debia descargar de nuevo")
    assert actualizacion.descargar(rel, get=no_debe, carpeta=str(tmp_path)) == ruta


def test_huella_distinta_borra_y_no_deja_instalador(tmp_path):
    rel = version.release_desde_datos(_release())
    with pytest.raises(actualizacion.ErrorActualizacion, match="no calza"):
        actualizacion.descargar(rel, get=lambda url, **kw: Respuesta(b"MZ" + b"y" * (len(CONTENIDO) - 2)),
                                carpeta=str(tmp_path))
    assert os.listdir(tmp_path) == []


def test_descarga_interrumpida_no_deja_parcial_ejecutable(tmp_path):
    class Cortada(Respuesta):
        def iter_content(self, chunk_size=1):
            yield self.contenido[:1000]
            raise requests.ConnectionError("se corto")
    with pytest.raises(actualizacion.ErrorActualizacion, match="interrumpió|conexión"):
        actualizacion.descargar(version.release_desde_datos(_release()),
                                get=lambda url, **kw: Cortada(), carpeta=str(tmp_path))
    assert os.listdir(tmp_path) == []


def test_sin_internet_mensaje_simple(tmp_path):
    def sin_red(url, **kw):
        raise requests.ConnectionError("no route")
    with pytest.raises(actualizacion.ErrorActualizacion, match="internet|conexión"):
        actualizacion.descargar(version.release_desde_datos(_release()), get=sin_red, carpeta=str(tmp_path))


def test_redireccion_a_host_ajeno_se_rechaza(tmp_path):
    with pytest.raises(actualizacion.ErrorActualizacion):
        actualizacion.descargar(version.release_desde_datos(_release()),
                                get=lambda url, **kw: Respuesta(url="https://malo.example/MiPOS-Setup-9.9.9.exe"),
                                carpeta=str(tmp_path))
    assert os.listdir(tmp_path) == []


# ---------- orden entre cajas ----------
def test_caja1_puede_actualizar_siempre():
    assert actualizacion.orden_ok(False, None, "9.9.9")[0]


@pytest.mark.parametrize("caja1,espera", [("9.9.9", True), ("9.9.10", True), ("9.9.8", False),
                                         (None, False), ("anterior", False)])
def test_adicional_solo_si_la_caja1_ya_esta_actualizada(caja1, espera):
    ok, mensaje = actualizacion.orden_ok(True, caja1, "9.9.9")
    assert ok is espera
    if not espera:
        assert "Caja 1" in mensaje


class BackendFalso:
    is_remote = True
    sin_caja1 = False

    def __init__(self, version_caja1="9.9.9", falla=False):
        self._v, self._falla = version_caja1, falla

    def config(self):
        if self._falla:
            raise ConnectionError("sin red")
        return {"version": self._v}


def test_adicional_sin_conexion_no_confia_en_la_copia():
    b = BackendFalso()
    b.sin_caja1 = True
    ok, mensaje = actualizacion.revisar_orden(b, "9.9.9")
    assert not ok and "Caja 1" in mensaje


def test_adicional_si_no_se_puede_verificar_no_instala():
    ok, mensaje = actualizacion.revisar_orden(BackendFalso(falla=True), "9.9.9")
    assert not ok and "Caja 1" in mensaje


# ---------- ayudante fuera del programa ----------
def test_plan_y_script_del_ayudante(tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "datos" / "config.json"))
    programa = tmp_path / "Programs" / "Mi POS"
    programa.mkdir(parents=True)
    (programa / "MiPOS.exe").write_bytes(b"MZ")
    instalador = tmp_path / "MiPOS-Setup-9.9.9.exe"
    instalador.write_bytes(CONTENIDO)
    script, plan_ruta, plan = actualizacion.preparar_ayudante(
        version.release_desde_datos(_release()), str(instalador), str(programa), pid=4242)
    # El ayudante y su plan viven fuera de la carpeta del programa.
    assert not script.startswith(str(programa)) and not plan_ruta.startswith(str(programa))
    assert plan["pid"] == 4242 and plan["version"] == "9.9.9"
    assert plan["programa"] == str(programa) and plan["instalador"] == str(instalador)
    assert plan["respaldo"] and not plan["respaldo"].startswith(str(programa))
    texto = open(script, encoding="utf-8").read()
    for paso in ("Get-Process", "Copy-Item", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                 "Start-Process", "resultado"):
        assert paso in texto, paso
    # Espera el cierre, respalda antes de instalar y restaura si falla: en ese orden.
    assert texto.index("Get-Process") < texto.index("Copy-Item") < texto.index("/VERYSILENT")
    assert "restaurar" in texto.lower()


def test_programa_instalado_solo_si_es_el_exe():
    assert actualizacion.programa_instalado(r"C:\Users\x\AppData\Local\Programs\Mi POS\MiPOS.exe")
    assert actualizacion.programa_instalado("/usr/bin/python3") is None
    assert actualizacion.programa_instalado("") is None


# ---------- pantalla: franja, permiso y confirmacion ----------
import asyncio
import time

import flet as ft

from core import session as core_session
from flet_app import main as pos_main
from flet_app import version_auto
from tests.test_modo_cliente import _dialogs
from tests.test_vender_sin_caja1_0212 import _controles
from tests.test_venta_rapida_0213 import _abrir_pos


def _pos_con_version(tmp_path, monkeypatch):
    llamado = []
    monkeypatch.setattr(pos_main, "start_version_if_needed", llamado.append)
    page = _abrir_pos(tmp_path, monkeypatch)
    page.run_task = lambda f, *a: asyncio.run(f(*a))
    monkeypatch.setattr(version_auto, "nueva", lambda: "9.9.9")
    monkeypatch.setattr(version_auto, "release", lambda: version.release_desde_datos(_release()))
    monkeypatch.setattr(version_auto, "por_avisar", lambda: "9.9.9")
    llamado[0]()
    page._aviso_version = llamado[0]
    return page


def _boton(page, texto):
    return next(c for c in _controles(page.controls[0])
                if isinstance(c, ft.TextButton) and c.content == texto)


def _textos_dialogo(dlg):
    return " ".join(c.value for c in _controles(dlg) if isinstance(c, ft.Text) and c.value)


def _franja_version(page):
    for c in _controles(page.controls[0]):
        if not isinstance(c, ft.Container) or not isinstance(c.content, ft.Row):
            continue
        textos = [x.content for x in c.content.controls if isinstance(x, ft.TextButton)]
        if "Ahora no" in textos and any(isinstance(x, ft.Text) and "actualización" in (x.value or "")
                                        for x in c.content.controls):
            return c
    raise AssertionError("no se encontró la franja de actualización")


def test_franja_ofrece_actualizar_ahora_y_ahora_no(temp_db, tmp_path, monkeypatch):
    page = _pos_con_version(tmp_path, monkeypatch)
    assert _boton(page, "Actualizar ahora") and _boton(page, "Ahora no")
    textos = [c.value for c in _controles(page.controls[0]) if isinstance(c, ft.Text) and c.value]
    assert any("versión nueva" in t and "seguir vendiendo" in t for t in textos)


def test_cajera_ve_el_aviso_pero_no_actualiza(temp_db, tmp_path, monkeypatch):
    core_session.iniciar({"id": 2, "nombre": "Cajera", "rol": "cajero", "activo": 1})
    descargo = []
    monkeypatch.setattr(actualizacion, "descargar", lambda *a, **k: descargo.append(1))
    page = _pos_con_version(tmp_path, monkeypatch)
    _boton(page, "Actualizar ahora").on_click(None)
    assert descargo == []
    assert any("administrador" in _textos_dialogo(d) for d in _dialogs(page))


def test_admin_descarga_y_confirma_antes_de_instalar(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(actualizacion, "descargar",
                        lambda rel, progreso=None: (progreso(rel["tamano"], rel["tamano"]),
                                                    str(tmp_path / rel["archivo"]))[1])
    page = _pos_con_version(tmp_path, monkeypatch)
    _boton(page, "Actualizar ahora").on_click(None)
    limite = time.time() + 10
    while time.time() < limite and not _dialogs(page):
        time.sleep(0.05)
    dlg = _dialogs(page)[-1]
    assert "se cerrará y volverá a abrir actualizado" in _textos_dialogo(dlg)
    assert "tickets abiertos quedan guardados" in _textos_dialogo(dlg)


def test_con_cobro_abierto_no_se_instala(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(actualizacion, "descargar",
                        lambda rel, progreso=None: str(tmp_path / rel["archivo"]))
    page = _pos_con_version(tmp_path, monkeypatch)
    cobro = ft.AlertDialog(modal=True, title=ft.Text("Cobrar"))
    cobro.open = True
    page.overlay.append(cobro)
    _boton(page, "Actualizar ahora").on_click(None)
    limite = time.time() + 10
    while time.time() < limite:
        try:
            if _boton(page, "Instalar ahora"):
                break
        except StopIteration:
            time.sleep(0.05)
    _boton(page, "Instalar ahora").on_click(None)
    assert any("Termina el cobro" in _textos_dialogo(d) for d in _dialogs(page))


def test_ahora_no_con_descarga_lista_esconde_sin_perder_el_instalador(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    instalador = tmp_path / "actualizaciones" / "MiPOS-Setup-9.9.9.exe"
    instalador.parent.mkdir(parents=True)

    def descargar(rel, progreso=None):
        instalador.write_bytes(b"MZ verificado")
        return str(instalador)

    monkeypatch.setattr(actualizacion, "descargar", descargar)
    page = _pos_con_version(tmp_path, monkeypatch)
    monkeypatch.setattr(version_auto, "por_avisar",
                        lambda: None if actualizacion.pospuesta("9.9.9") else "9.9.9")
    _boton(page, "Actualizar ahora").on_click(None)
    limite = time.time() + 10
    while time.time() < limite and not _dialogs(page):
        time.sleep(0.05)
    assert _franja_version(page).visible

    _boton(page, "Ahora no").on_click(None)

    assert actualizacion.pospuesta("9.9.9")
    assert not _franja_version(page).visible
    assert instalador.read_bytes() == b"MZ verificado"

    # Al reabrir, vencida la postergación, el aviso vuelve y el instalador sigue ahí.
    monkeypatch.setattr(version_auto, "pospuesta", lambda ahora=None: False)
    page._aviso_version()
    assert _franja_version(page).visible
    assert _boton(page, "Instalar ahora")
    assert instalador.exists()


def test_ahora_no_no_reaparece_al_cambiar_el_dia_con_el_programa_abierto(tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    version_auto.detener()
    monkeypatch.setitem(version_auto._estado, "nueva", "9.9.9")
    monkeypatch.setattr(actualizacion, "posponer",
                        lambda v, ahora=None: datetime(2026, 12, 28, 0, 0))

    version_auto.descartar()

    assert version_auto.pospuesta(datetime(2026, 12, 27, 23, 59))
    assert version_auto.por_avisar(datetime(2026, 12, 27, 23, 59)) is None
    # Aunque cambie el dia, con el programa abierto no vuelve a salir.
    assert version_auto.pospuesta(datetime(2026, 12, 28, 0, 0))
    assert version_auto.por_avisar(datetime(2026, 12, 28, 0, 0)) is None
    version_auto.detener()


def test_al_reabrir_se_evalua_la_postergacion_guardada(monkeypatch):
    consultas, avisos = [], []
    pospuestas = [True, False]  # guardada vigente al abrir; vencida en la apertura siguiente

    def buscar():
        consultas.append(1)
        return {"version": "9.9.9"}

    monkeypatch.setattr(version, "buscar_release", buscar)
    monkeypatch.setattr(actualizacion, "pospuesta",
                        lambda v, ahora=None: pospuestas.pop(0) if pospuestas else False)
    monkeypatch.setattr(version_auto, "_REVISAR_POSPUESTA_S", 0.01, raising=False)
    version_auto.detener()
    try:
        version_auto.iniciar(lambda: avisos.append(1))
        version_auto._hilo.join(5)
        assert not version_auto._hilo.is_alive()
        assert consultas == [1] and version_auto.nueva() == "9.9.9"
        assert version_auto.por_avisar() is None  # la postergacion guardada manda en esta apertura
        version_auto.iniciar(lambda: avisos.append(1))
        assert consultas == [1]  # sin segunda consulta mientras siga abierto
    finally:
        version_auto.detener()

    try:  # al reabrir, con la postergacion vencida, el aviso sale normal
        version_auto.iniciar(lambda: avisos.append(1))
        version_auto._hilo.join(5)
        assert not version_auto._hilo.is_alive()
        assert consultas == [1, 1] and version_auto.por_avisar() == "9.9.9"
    finally:
        version_auto.detener()


def test_limpieza_deja_solo_el_ultimo_respaldo(tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    base = tmp_path / "actualizaciones"
    for nombre in ("respaldo-9.9.8-20260101-000000", "respaldo-9.9.9-20260102-000000"):
        (base / nombre).mkdir(parents=True)
        (base / nombre / "x.txt").write_text("x")
    (base / "MiPOS-Setup-9.9.8.exe").write_bytes(b"MZ")
    (base / "MiPOS-Setup-9.9.9.exe").write_bytes(b"MZ")
    actualizacion.limpiar_antiguos()
    quedan = sorted(os.listdir(base))
    assert quedan == ["MiPOS-Setup-9.9.9.exe", "respaldo-9.9.9-20260102-000000"]


def test_limpieza_ordena_por_version_y_conserva_el_instalador_listo(tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    base = tmp_path / "actualizaciones"
    base.mkdir(parents=True)
    for nombre in ("respaldo-0.2.99-20260101-000000", "respaldo-0.2.100-20260102-000000"):
        (base / nombre).mkdir()
        (base / nombre / "x.txt").write_text("x")
    for nombre in ("MiPOS-Setup-0.2.99.exe", "MiPOS-Setup-0.2.100.exe"):
        (base / nombre).write_bytes(b"MZ")

    actualizacion.limpiar_antiguos()

    assert sorted(os.listdir(base)) == [
        "MiPOS-Setup-0.2.100.exe",
        "respaldo-0.2.100-20260102-000000",
    ]

    # Aunque después aparezca uno más nuevo, el que ya está listo para instalar no se borra.
    for nombre in ("MiPOS-Setup-0.2.98.exe", "MiPOS-Setup-0.2.99.exe"):
        (base / nombre).write_bytes(b"MZ")
    listo = base / "MiPOS-Setup-0.2.98.exe"
    actualizacion.limpiar_antiguos(conservar=str(listo))

    assert sorted(os.listdir(base)) == [
        "MiPOS-Setup-0.2.100.exe",
        "MiPOS-Setup-0.2.98.exe",
        "respaldo-0.2.100-20260102-000000",
    ]
