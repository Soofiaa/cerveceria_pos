"""0.2.16: respaldo externo automatico (todo en carpetas temporales)."""
import io
import json
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta

import pytest

from core import config as core_config
from core import db_manager, foto_service, licencia, product_service, registro_errores, respaldo_service
from core import respaldo_externo as ext
from core import sales_service, session, ticket_service, turno_service
from flet_app import respaldo_auto

AHORA = datetime(2026, 12, 25, 21, 30, 0)


@pytest.fixture
def caja1(temp_db, tmp_path, monkeypatch):
    """Caja 1 con config, licencia, logo y una foto propios, y un «pendrive» en otra carpeta."""
    datos = os.path.dirname(db_manager.DB_PATH)
    monkeypatch.setattr(core_config, "CONFIG_PATH", os.path.join(datos, "config.json"))
    monkeypatch.setattr(licencia, "LICENCIA_PATH", os.path.join(datos, "licencia.json"))
    monkeypatch.setattr(registro_errores, "_vistos", {})
    cfg = core_config.load_config()
    cfg.update(mode="standalone", business_name="Kiosko", api_session_secret="secreto-de-sesion", api_token="clave")
    core_config.save_config(cfg)
    with open(licencia.LICENCIA_PATH, "w") as f:
        f.write('{"licencia": 1}')
    pen = tmp_path / "pendrive"
    pen.mkdir()
    ext.guardar_ajustes(str(pen))
    return pen


def _foto(pid=None):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (20, 20), "red").save(b, "PNG")
    if pid is None:
        return foto_service.guardar(b.getvalue())
    foto_service.set_foto(pid, b.getvalue())
    return os.listdir(foto_service.carpeta())[0][:-4]


def _vender(pid):
    tid = ticket_service.create_ticket("x")
    ticket_service.add_item(tid, pid, 1, 1000)
    return sales_service.cobrar_ticket(tid, "efectivo")[0]


def _copias(pen):
    raiz = ext.carpeta_mipos(str(pen))
    return sorted(n for n in os.listdir(raiz) if n != "fotos")


def _ventas(path):
    con = sqlite3.connect(path)
    try:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return con.execute("SELECT COUNT(*) FROM sales").fetchone()[0]
    finally:
        con.close()


# ---------- La copia ----------
def test_incluye_todo_y_no_saca_el_secreto_de_sesion(caja1, monkeypatch):
    logo = os.path.join(os.path.dirname(db_manager.DB_PATH), "logo.png")
    with open(logo, "wb") as f:
        f.write(b"logo")
    monkeypatch.setattr(core_config, "ruta_logo", lambda cfg=None: logo)
    h = _foto()
    r = ext.respaldar(AHORA)
    assert r["ok"] and os.path.basename(r["ruta"]) == "2026-12-25_213000"
    assert sorted(os.listdir(r["ruta"])) == ["cerveceria.db", "config.json", "licencia.json", "logo.png"]
    assert os.listdir(os.path.join(os.path.dirname(r["ruta"]), "fotos")) == [h + ".jpg"]
    with open(os.path.join(r["ruta"], "config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    assert cfg["business_name"] == "Kiosko" and "api_session_secret" not in cfg
    assert ext.estado()["ultimo_bueno"] == AHORA and ext.aviso() == ""
    assert not [n for n in os.listdir(os.path.dirname(db_manager.DB_PATH)) if n.startswith(ext._TEMPORAL)]


def test_es_consistente_con_el_wal_vivo_y_vendiendo_a_la_vez(caja1):
    """Lo confirmado que todavia vive solo en el -wal va en la copia; y copiar no molesta a quien vende."""
    pid = product_service.create_product("Pan", 1000, 500, stock=5000)
    abierta = db_manager.get_conn()  # mantiene vivo el -wal
    try:
        for _ in range(3):
            _vender(pid)
        assert os.path.getsize(db_manager.DB_PATH + "-wal") > 0
        fin, errores = threading.Event(), []
        usuario = session.actual()

        def vender():
            session.iniciar(usuario)
            while not fin.is_set():
                try:
                    _vender(pid)
                except Exception as exc:
                    errores.append(exc)

        h = threading.Thread(target=vender)
        h.start()
        try:
            rutas = [ext.respaldar(AHORA + timedelta(minutes=i)) for i in range(5)]
        finally:
            fin.set()
            h.join()
    finally:
        abierta.close()
    assert not errores and all(r["ok"] for r in rutas)
    n = [_ventas(os.path.join(r["ruta"], ext.BASE)) for r in rutas]
    assert n[0] >= 3 and n == sorted(n)
    for r in rutas:
        con = sqlite3.connect(os.path.join(r["ruta"], ext.BASE))
        assert con.execute("SELECT COUNT(*) FROM sales s WHERE NOT EXISTS "
                           "(SELECT 1 FROM sale_items i WHERE i.sale_id = s.id)").fetchone()[0] == 0
        con.close()
        assert not os.path.exists(os.path.join(r["ruta"], ext.BASE + "-wal"))


def test_guarda_solo_las_ultimas_y_no_toca_lo_ajeno(caja1):
    raiz = ext.carpeta_mipos(str(caja1))
    ext.guardar_ajustes(str(caja1), copias=3)
    ext.respaldar(AHORA)
    os.makedirs(os.path.join(raiz, "mis cosas"))
    (caja1 / "tesis.docx").write_text("x")
    with open(os.path.join(raiz, "2026-12-25_213000", "nota.txt"), "w") as f:
        f.write("de la dueña")
    for i in range(1, 6):
        assert ext.respaldar(AHORA + timedelta(hours=i))["ok"]
    quedan = _copias(caja1)
    assert [n for n in quedan if ext._ES_COPIA.fullmatch(n)][-3:] == [
        (AHORA + timedelta(hours=i)).strftime(ext._NOMBRE) for i in (3, 4, 5)]
    assert "mis cosas" in quedan and (caja1 / "tesis.docx").exists()
    assert os.listdir(os.path.join(raiz, "2026-12-25_213000")) == ["nota.txt"]  # lo ajeno no se borra


def test_una_copia_cortada_a_la_mitad_no_parece_buena_ni_borra_las_anteriores(caja1, monkeypatch):
    ext.guardar_ajustes(str(caja1), copias=3)
    for i in range(3):
        ext.respaldar(AHORA + timedelta(hours=i))
    original, veces = ext._copiar, []

    def se_corta(origen, destino):
        veces.append(1)
        if len(veces) == 2:
            raise OSError(5, "Input/output error")
        original(origen, destino)
    monkeypatch.setattr(ext, "_copiar", se_corta)
    r = ext.respaldar(AHORA + timedelta(hours=5))
    assert not r["ok"] and len(ext.listar()) == 3
    assert "25-12-2026 23:30" in ext.aviso() and "Puedes seguir vendiendo" in ext.aviso()
    monkeypatch.setattr(ext, "_copiar", original)
    assert ext.respaldar(AHORA + timedelta(hours=6))["ok"] and ext.aviso() == ""
    assert not [n for n in _copias(caja1) if n.startswith("incompleta")]


def test_un_pendrive_que_guarda_mal_se_detecta(caja1, monkeypatch):
    original = ext._huella
    monkeypatch.setattr(ext, "_huella", lambda p: original(p) + ("x" if str(caja1) in p else ""))
    r = ext.respaldar(AHORA)
    assert not r["ok"] and "dañado" in r["error"] and ext.listar() == []


# ---------- La carpeta no esta ----------
def test_sin_pendrive_avisa_no_crea_la_carpeta_y_se_puede_vender(caja1):
    pid = product_service.create_product("Pan", 1000, 500, stock=5)
    ext.respaldar(AHORA)
    caja1.rename(str(caja1) + "-sacado")
    assert ext.toca() is True  # se nota sin esperar al cierre de turno
    assert respaldo_auto.vuelta()["ok"] is False
    assert not caja1.exists()
    assert "sacaron el pendrive" in ext.aviso() and "25-12-2026 21:30" in ext.aviso()
    assert ext.toca() is False  # ya esta avisado: no insiste en vano
    assert _vender(pid)
    with open(registro_errores.ruta(), encoding="utf-8") as f:
        assert "Respaldo externo" in f.read()
    os.rename(str(caja1) + "-sacado", caja1)
    assert ext.toca() is True and respaldo_auto.vuelta()["ok"] and ext.aviso() == ""


def test_otro_fallo_se_reintenta_con_calma(caja1, monkeypatch):
    monkeypatch.setattr(ext, "_preparar", lambda tmp: (_ for _ in ()).throw(ValueError("raro")))
    assert ext.respaldar(AHORA)["ok"] is False and ext.aviso()
    assert ext.toca(AHORA + timedelta(minutes=5)) is False
    assert ext.toca(AHORA + timedelta(minutes=10)) is True


# ---------- Cuando ----------
def test_cada_tantas_horas_y_al_cerrar_turno(caja1):
    ext.guardar_ajustes(str(caja1), al_cerrar_turno=True, cada_horas=4)
    assert ext.toca(AHORA)  # la primera, al elegir la carpeta
    ext.respaldar(AHORA)
    assert not ext.toca(AHORA + timedelta(hours=3, minutes=59)) and ext.toca(AHORA + timedelta(hours=4))
    ext.guardar_ajustes(str(caja1), al_cerrar_turno=True, cada_horas=0)
    assert not ext.toca(AHORA + timedelta(days=9))
    from flet_app.backend import LocalBackend
    LocalBackend().cerrar_turno(0)
    assert ext.toca(AHORA)  # queda pedida en el archivo: sobrevive a cerrar el programa


def test_si_no_se_pidio_al_cerrar_turno_no_copia(caja1):
    ext.guardar_ajustes(str(caja1), al_cerrar_turno=False, cada_horas=24)
    ext.respaldar(AHORA)
    respaldo_auto.turno_cerrado()
    assert not ext.toca(AHORA)


def test_el_turno_de_otra_caja_tambien_y_ya_confirmado(caja1, monkeypatch):
    """La ruta corre dentro de una transaccion: la copia se pide recien despues de confirmarla."""
    from flet_app import api_server
    visto = []

    def cerrados():
        con = sqlite3.connect(db_manager.DB_PATH)
        try:
            return con.execute("SELECT COUNT(*) FROM turnos WHERE cerrado_en IS NOT NULL").fetchone()[0]
        finally:
            con.close()
    monkeypatch.setattr(api_server.respaldo_auto, "turno_cerrado", lambda: visto.append(cerrados()))
    antes = cerrados()
    r = api_server.create_app().test_client().post(  # el turno lo dejo abierto temp_db
        "/api/turno/cerrar", json={"contado": 0}, headers={"X-Caja-Token": "clave", "X-Operacion-Id": "a" * 32})
    assert r.status_code == 200, r.get_json()
    assert visto == [antes + 1]


def test_el_hilo_copia_y_avisa(caja1):
    listo = threading.Event()
    try:
        respaldo_auto.iniciar(listo.set)
        assert listo.wait(20) and len(ext.listar()) == 1
        listo.clear()
        time.sleep(1.1)
        respaldo_auto.despertar(forzar=True)
        assert listo.wait(20) and len(ext.listar()) == 2
    finally:
        respaldo_auto.detener()


# ---------- Quien ----------
def test_solo_el_admin_configura(caja1):
    session.iniciar({"id": 99, "nombre": "Caja", "rol": "cajero", "activo": 1})
    with pytest.raises(PermissionError):
        ext.guardar_ajustes(str(caja1), copias=3)
    assert ext.ajustes()["copias"] == 14


@pytest.mark.parametrize("mala", ["relativa", "/no/existe"])
def test_rechaza_carpetas_que_no_sirven(caja1, mala):
    with pytest.raises(ValueError):
        ext.guardar_ajustes(mala)
    with pytest.raises(ValueError):
        ext.guardar_ajustes(os.path.dirname(db_manager.DB_PATH))
    assert ext.ajustes()["carpeta"] == str(caja1)


def test_una_caja_adicional_no_respalda_ni_avisa(caja1):
    ext._guardar_estado({"error": "algo", "pendiente": False})
    cfg = core_config.load_config()
    cfg["mode"] = "client"
    core_config.save_config(cfg)
    assert not ext.toca() and ext.aviso() == "" and ext.listar() == []
    respaldo_auto.turno_cerrado()
    assert not ext.estado()["pendiente"]
    with pytest.raises(ValueError):
        ext.respaldar()


# ---------- Restaurar ----------
def _cerrar_turnos():
    con = db_manager.get_conn()
    con.execute("UPDATE turnos SET cerrado_en='2026-12-25 22:00' WHERE cerrado_en IS NULL")
    con.commit()
    con.close()


def test_se_restaura_con_el_flujo_de_siempre(caja1):
    pid = product_service.create_product("Pan", 1000, 500, stock=50)
    h = _foto(pid)
    _vender(pid)
    ext.respaldar(AHORA)
    _vender(pid)
    os.remove(foto_service.ruta(h))
    _cerrar_turnos()
    copia = ext.listar()[0]
    assert copia["origen"] == "Externo" and copia["fecha"] == "2026-12-25 21:30"
    r = respaldo_service.restaurar(copia["path"])
    assert r["fotos"] == 1 and foto_service.ruta(h)
    assert _ventas(db_manager.DB_PATH) == 1


def test_equipo_nuevo_siguiendo_el_manual(caja1, tmp_path, monkeypatch):
    """El computador se perdio: MiPOS vacio, se copian config y licencia y se restaura la base del pendrive."""
    pid = product_service.create_product("Pan", 1000, 500, stock=50)
    h = _foto(pid)
    _vender(pid)
    ruta = ext.respaldar(AHORA)["ruta"]
    nuevo = tmp_path / "MiPOS-nuevo"
    nuevo.mkdir()
    monkeypatch.setattr(db_manager, "DB_PATH", str(nuevo / "cerveceria.db"))
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(nuevo / "config.json"))
    monkeypatch.setattr(licencia, "LICENCIA_PATH", str(nuevo / "licencia.json"))
    db_manager.bootstrap()
    for n in ("config.json", "licencia.json"):
        with open(os.path.join(ruta, n), "rb") as f:
            (nuevo / n).write_bytes(f.read())
    _cerrar_turnos()
    respaldo_service.restaurar(os.path.join(ruta, ext.BASE))
    assert _ventas(db_manager.DB_PATH) == 1 and foto_service.ruta(h)
    assert core_config.load_config()["business_name"] == "Kiosko"
    licencia.set_modo("normal")


# ---------- Pantalla ----------
@pytest.fixture
def vista(caja1, monkeypatch):
    from types import SimpleNamespace
    from flet_app.config_view import ConfigView
    from flet_app.theme import get_theme
    page = SimpleNamespace(update=lambda *a: None, overlay=[], run_task=lambda f, *a: None)
    avisos = []
    v = ConfigView(page, get_theme("lila"), on_theme_change=lambda n: None, on_saved=lambda c: None,
                   on_respaldo_externo=lambda: avisos.append(1))
    return v, avisos


def test_configuracion_guarda_al_tiro_y_muestra_el_estado(vista, caja1):
    v, avisos = vista
    caja = v.externo_box
    assert caja.carpeta.value == str(caja1) and caja.opciones.visible
    caja.dd_copias.value = "7"
    caja.dd_copias.on_select(None)
    assert ext.ajustes()["copias"] == 7 and avisos and not v.hay_cambios_pendientes()
    ext.respaldar(AHORA)
    v.respaldo_externo_listo()
    assert "25-12-2026 21:30" in caja.estado.value
    assert any("Externo" in f.controls[0].value for f in v.resp_list.controls)
    caja.sw_turno.value, caja.dd_horas.value = False, "0"
    caja.guardar()
    assert "No se guardó" in caja.msg.value and ext.ajustes()["al_cerrar_turno"] and caja.sw_turno.value
    caja.btn_quitar.on_click(None)
    assert not ext.activo() and not caja.opciones.visible


def test_configuracion_dice_donde_esta_el_registro(vista):
    v, _ = vista
    assert registro_errores.ruta() in [getattr(c, "value", None) for c in v.registro_box.controls]
