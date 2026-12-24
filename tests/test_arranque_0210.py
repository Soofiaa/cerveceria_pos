"""0.2.10: la ventana nunca parte en blanco. Primero se pinta «Abriendo Mi POS…» y despues se carga."""

import asyncio
import json
import os
import re
import sqlite3
import subprocess
import sys
import tomllib

import flet as ft
import pytest

from core import config as core_config
from core import db_manager
from core import session
from core import user_service as us
from tests.test_flet_reportes_config import FakePage, _area
from tests.test_respuesta_perdida_ui import _abiertos, _boton, _texto, _todos

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def carpeta(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    from flet_app import arranque
    from flet_app import main as app
    monkeypatch.setattr(app, "start_api_server_if_needed", lambda s=None: False)
    yield tmp_path
    arranque._registro.update(ruta=None, t0=None)
    app.apply_palette("lila")


def _iniciar(page):
    from flet_app import arranque
    asyncio.run(arranque.iniciar(page))
    return page


def test_la_entrada_no_carga_la_app_antes_de_abrir_la_ventana(tmp_path):
    codigo = ("import sys, flet as ft\n"
              "def run(main, **k):\n"
              "    pesados = [m for m in ('flet_app.main', 'flet_app.config_view', 'core.db_manager', 'flask',\n"
              "               'fpdf', 'cryptography', 'PIL', 'requests', 'qrcode', 'openpyxl') if m in sys.modules]\n"
              "    print('PESADOS', pesados, main.__name__)\n"
              "ft.run = run\n"
              "import flet_entry\n")
    env = {**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("MIPOS_AUTOCHEQUEO", None)
    r = subprocess.run([sys.executable, "-c", codigo], cwd=RAIZ, env=env, capture_output=True, text=True, timeout=60)
    assert "PESADOS [] iniciar" in r.stdout, r.stdout + r.stderr


def test_la_pantalla_de_carga_se_ve_antes_de_tocar_la_base(carpeta, monkeypatch):
    core_config.save_config({**core_config.DEFAULT_CONFIG, "business_name": "Almacén Ñandú"})
    page, visto = FakePage(), []
    real = db_manager.bootstrap
    monkeypatch.setattr(db_manager, "bootstrap", lambda: (visto.append((_texto(page.controls), page.updates)), real()))
    _iniciar(page)
    ((texto, repintados),) = visto  # una sola vez: main no repite el respaldo ni las migraciones
    assert "Abriendo Mi POS…" in texto and "Almacén Ñandú" in texto and repintados >= 1
    assert "Abriendo Mi POS…" not in _texto(page.controls)  # y despues queda la app
    assert len(page.controls) == 1 and _area(page) is not None


def test_la_caja_y_el_ingreso_aparecen_juntos(carpeta, monkeypatch):
    """Sin esto se veia la caja vacia un instante antes de pedir quien entra."""
    session.cerrar()
    _con_admin()
    page, pintadas, real = FakePage(), [], FakePage.update
    monkeypatch.setattr(FakePage, "update", lambda self, *a: (
        pintadas.append((_texto(self.controls)[:400], len(_abiertos(self)))), real(self, *a))[1])
    _iniciar(page)
    caja = [n for texto, n in pintadas if "POS" in texto and "Abriendo Mi POS…" not in texto and texto]
    assert caja and all(n == 1 for n in caja)


def test_la_ventana_nativa_tampoco_parte_en_blanco():
    with open(os.path.join(RAIZ, "pyproject.toml"), "rb") as f:
        cfg = tomllib.load(f)["tool"]["flet"]["boot_screen"]
    assert cfg["name"] == "flet" and cfg["flet"]["startup_message"] == "Abriendo Mi POS…"
    assert cfg["flet"]["spinner_size"] > 0 and cfg["flet"]["bgcolor_light"].lower() != "#ffffff"


@pytest.mark.parametrize("error, que, hacer", [
    (sqlite3.DatabaseError("database disk image is malformed"), "dañado", "respaldos"),
    (sqlite3.OperationalError("database is locked"), "Otro programa", "Reintentar"),
    (PermissionError("denegado"), "Windows no dejó", "antivirus"),
    (OSError(28, "No space left on device"), "lleno", "Libera espacio"),
    (RuntimeError("algo raro"), "inesperado", "soporte"),
])
def test_si_falla_dice_que_paso_y_que_hacer_y_se_puede_reintentar(carpeta, monkeypatch, error, que, hacer):
    real, page = db_manager.bootstrap, FakePage()

    def falla():
        raise error

    monkeypatch.setattr(db_manager, "bootstrap", falla)
    _iniciar(page)
    texto = _texto(page.controls)
    assert "Mi POS no pudo abrir" in texto and que in texto and hacer in texto
    assert "ERROR al abrir" in (carpeta / "arranque.log").read_text(encoding="utf-8")
    monkeypatch.setattr(db_manager, "bootstrap", real)
    asyncio.run(_boton(page.controls, "Reintentar").on_click(None))
    assert "no pudo abrir" not in _texto(page.controls) and _area(page) is not None


def test_un_error_al_armar_la_pantalla_tampoco_queda_en_blanco(carpeta, monkeypatch):
    from flet_app import main as app
    monkeypatch.setattr(app.core_licencia, "leer_licencia_archivo", lambda *a: 1 / 0)
    assert "Mi POS no pudo abrir" in _texto(_iniciar(FakePage()).controls)


def test_registro_con_las_etapas_en_orden_y_tamano_acotado(carpeta):
    log = carpeta / "arranque.log"
    log.write_text("\n== Arranque viejo ==\n" + "x" * 90_000 + "\n== Arranque reciente ==\n", encoding="utf-8")
    session.cerrar()
    us_admin = _con_admin()
    page = _iniciar(FakePage())
    _entrar(page, us_admin)
    texto = log.read_text(encoding="utf-8")
    assert len(texto) < 40_000 and "reciente" in texto and "viejo" not in texto
    etapas = ["Python listo", "ventana conectada", "primera pintura", "programa cargado", "base abierta",
              "pantalla inicial lista", "catálogo y categorías"]
    lugares = [texto.index(e) for e in etapas]
    assert lugares == sorted(lugares)
    tiempos = [float(x) for x in re.findall(r"^ *([\d.]+) s  ", texto, re.M)]
    assert tiempos == sorted(tiempos)


def _con_admin():
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})
    us.create_user("Ana", "admin", "1234")
    session.cerrar()
    return "Ana"


def _entrar(page, nombre):
    (dlg,) = _abiertos(page)
    elegido, _manual, pin = dlg.content.controls[:3]
    elegido.value, pin.value = nombre, "1234"
    _boton(dlg, "Entrar").on_click(None)


def test_antes_de_entrar_no_se_cargan_catalogo_ni_pantallas_que_no_se_ven(carpeta, monkeypatch):
    from core import category_service as cats
    from core import product_service as ps
    from flet_app import main as app
    ps.create_product("Pan", 1000, category_id=cats.create_category("Panadería"), stock=5)
    ana, armadas, pedidos = _con_admin(), [], []
    for nombre in ("ProductosView", "ReportesView", "ConfigView", "ClientesView", "ComprasView", "MesasView"):
        real = getattr(app, nombre)
        monkeypatch.setattr(app, nombre, lambda *a, _r=real, _n=nombre, **k: (armadas.append(_n), _r(*a, **k))[1])
    for nombre in ("productos_frecuentes", "list_categories", "report_summary", "list_items"):
        real = getattr(app.LocalBackend, nombre)
        monkeypatch.setattr(app.LocalBackend, nombre,
                            lambda self, *a, _r=real, _n=nombre, **k: (pedidos.append(_n), _r(*a, **k))[1])
    page = FakePage()
    app.main(page)
    assert _abiertos(page) and armadas == [] and pedidos == []
    detras = [c for c in _todos(page.controls) if isinstance(c, (ft.FilledButton, ft.Button))
              and "Cobrar" in _texto([c])]
    assert detras and all(b.disabled for b in detras)  # detras del ingreso no se ve nada listo para cobrar
    _entrar(page, ana)
    assert "Ticket actual" in _texto([_area(page)]) and armadas == []  # ya se puede vender


def test_cada_pantalla_se_arma_una_vez_al_abrirla(carpeta, monkeypatch):
    from flet_app import main as app
    from tests.test_flet_reportes_config import _pestanas
    armadas, real = [], app.ReportesView
    monkeypatch.setattr(app, "ReportesView", lambda *a, **k: (armadas.append(1), real(*a, **k))[1])
    page = FakePage()
    app.main(page)
    for destino in ("Reportes", "POS", "Reportes"):
        asyncio.run(_pestanas(page)[destino].on_click(None))
    assert armadas == [1] and "Reportes" in _texto([_area(page)])


def test_config_danado_no_impide_la_pantalla_de_carga(carpeta):
    from flet_app import arranque
    (carpeta / "config.json").write_text("{roto", encoding="utf-8")
    page = FakePage()
    arranque.pintar_carga(page)
    assert "Abriendo Mi POS…" in _texto(page.controls)
    (carpeta / "config.json").write_text(json.dumps({"theme": "no existe", "business_name": None}), encoding="utf-8")
    arranque.pintar_carga(page)
    assert "Mi POS" in _texto(page.controls)


def test_confirmar_la_pintura_no_toca_la_ventana(carpeta):
    """wait_until_ready_to_show() de Flet des-maximiza la ventana: visto en ventana real a 1366x768."""
    page, llamadas = FakePage(), []

    async def espia():
        llamadas.append(1)

    page.window.wait_until_ready_to_show = page.window.center = espia
    _iniciar(page)
    assert llamadas == [] and page.window.maximized is True
