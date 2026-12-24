"""0.2.12 fase 1: copia local de productos y configuracion en la caja adicional."""
import os
import subprocess
import sys
import sqlite3
import textwrap
import threading
from datetime import datetime, timedelta

import pytest

from core import category_service as cats
from core import config as core_config
from core import copia_caja1 as copia
from core import product_service as ps
from flet_app import backend as backend_mod
from flet_app import copia_auto
from flet_app import main as pos_main
from tests.test_modo_cliente import TOKEN, FakePage, _conn_bar, caja1, cliente  # noqa: F401


@pytest.fixture
def remoto(caja1):  # noqa: F811
    return backend_mod.RemoteBackend("http://caja1:8780", caja1, TOKEN)


@pytest.fixture
def catalogo(remoto):
    cat = cats.create_category("Bebidas")
    return {
        "piña": ps.create_product("Jugo Piña", 1500, purchase_price=900, barcode="7801", stock=10, category_id=cat),
        "pan": ps.create_product("Pan", 2000, stock=5000, sale_mode="peso"),
        "cat": cat,
    }


def _nombres(**kw):
    return [p["name"] for p in copia.list_products(excluir_comun=True, **kw)]


def test_guarda_lo_necesario_para_vender(remoto, catalogo):
    assert copia_auto.actualizar(remoto) is True
    assert _nombres() == ["Jugo Piña", "Pan"]
    assert _nombres(q="pina") == ["Jugo Piña"] and _nombres(category_id=catalogo["cat"]) == ["Jugo Piña"]
    assert copia.count_products(excluir_comun=True) == 2
    assert [c["name"] for c in copia.list_categories()] == ["Bebidas"]
    p = copia.find_product_by_exact_code_or_name("7801")
    assert (p["id"], p["sale_price"], p["stock"], p["category_name"]) == (catalogo["piña"], 1500, 10, "Bebidas")
    assert copia.get_product(catalogo["pan"])["sale_mode"] == "peso"
    cfg = copia.config()
    assert (cfg["business_name"], cfg["rut"]) == ("Cervecería Ñandú", "76.1-7")
    assert {"tables_enabled", "fiados_enabled", "inventario_enabled", "licencia_modo"} <= set(cfg)


def test_no_guarda_costos_ni_la_clave(remoto, catalogo):
    copia_auto.actualizar(remoto)
    assert copia.get_product(catalogo["piña"])["purchase_price"] == 0
    crudo = b"".join(open(os.path.join(copia.carpeta(), f), "rb").read() for f in os.listdir(copia.carpeta()))
    assert TOKEN.encode() not in crudo


def test_se_pone_al_dia_y_quita_lo_borrado(remoto, catalogo):
    copia_auto.actualizar(remoto)
    ps.update_product(catalogo["piña"], sale_price=1800)
    ps.desactivar_producto(catalogo["pan"])
    copia_auto.actualizar(remoto)
    assert copia.get_product(catalogo["piña"])["sale_price"] == 1800
    assert _nombres() == ["Jugo Piña"]


def test_sin_cambios_no_vuelve_a_bajar_el_catalogo(remoto, catalogo, monkeypatch):
    copia_auto.actualizar(remoto)
    guardadas = []
    monkeypatch.setattr(copia, "guardar", lambda *a, **k: guardadas.append(1))
    antes = copia.estado(remoto.origen)["comprobada_en"]
    monkeypatch.setattr(copia, "_ahora", lambda: datetime.now() + timedelta(minutes=5))
    assert copia_auto.actualizar(remoto) is True
    assert guardadas == [] and copia.estado(remoto.origen)["comprobada_en"] > antes


def test_receta_de_packs_viaja_en_la_copia(remoto, catalogo):
    pack = ps.create_product("Promo", 2500, es_pack=True)
    ps.crear_receta_pack(pack, [{"componente_id": catalogo["piña"], "qty": 2}])
    copia_auto.actualizar(remoto)
    assert copia.receta_de_pack(pack) == [(catalogo["piña"], 2)]


def test_sobrevive_a_cerrar_y_abrir(remoto, catalogo):
    copia_auto.actualizar(remoto)
    out = subprocess.run([sys.executable, "-c", textwrap.dedent(f"""
        from core import config; config.CONFIG_PATH = {core_config.CONFIG_PATH!r}
        from core import copia_caja1 as c
        print(len(c.list_products(excluir_comun=True)), c.config()["rut"])""")],
        capture_output=True, text=True, cwd=os.getcwd())
    assert out.stdout.split() == ["2", "76.1-7"], out.stderr


# ---------- la copia nunca queda a medias ----------
def test_falla_a_mitad_de_guardar_deja_la_copia_anterior(remoto, catalogo):
    copia_auto.actualizar(remoto)
    datos = remoto.pedir_copia()
    datos["productos"][-1]["id"] = datos["productos"][0]["id"]  # id repetido: revienta al insertar
    datos["productos"][0]["sale_price"] = 1
    datos["huella"] = copia.huella(datos)
    with pytest.raises(copia.CopiaInvalida):
        copia.guardar(datos, remoto.origen)
    assert _nombres() == ["Jugo Piña", "Pan"] and copia.get_product(catalogo["piña"])["sale_price"] == 1500


def test_corte_de_luz_a_mitad_deja_la_copia_anterior(remoto, catalogo):
    copia_auto.actualizar(remoto)
    codigo = textwrap.dedent(f"""
        import os
        from core import config; config.CONFIG_PATH = {core_config.CONFIG_PATH!r}
        from core import copia_caja1 as c
        con = c._conectar()
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM products")
        con.execute("PRAGMA cache_spill=1")
        os._exit(9)""")
    assert subprocess.run([sys.executable, "-c", codigo], cwd=os.getcwd()).returncode == 9
    assert _nombres() == ["Jugo Piña", "Pan"]


@pytest.mark.parametrize("romper", [
    lambda d: d["productos"].pop(), lambda d: d.pop("productos"), lambda d: d["config"].clear(),
    lambda d: d["productos"][0].update(sale_price="gratis"),
])
def test_respuesta_incompleta_o_alterada_no_reemplaza_nada(remoto, catalogo, romper):
    copia_auto.actualizar(remoto)
    datos = remoto.pedir_copia()
    romper(datos)
    with pytest.raises(copia.CopiaInvalida):
        copia.guardar(datos, remoto.origen)
    assert _nombres() == ["Jugo Piña", "Pan"]


def test_se_puede_buscar_mientras_se_actualiza(remoto, catalogo):
    copia_auto.actualizar(remoto)
    datos, fallas, vistos, fin = remoto.pedir_copia(), [], set(), threading.Event()

    def leer():
        from core import session
        session.iniciar({"id": 1, "nombre": "A", "rol": "admin", "activo": 1})
        while not fin.is_set():
            try:
                vistos.add(len(_nombres()))
            except Exception as exc:  # noqa: BLE001
                fallas.append(exc)
    h = threading.Thread(target=leer)
    h.start()
    for _ in range(40):
        copia.guardar(datos, remoto.origen)
    fin.set()
    h.join()
    assert fallas == [] and vistos == {2}


# ---------- cuando no hay copia que usar ----------
def test_sin_copia_lo_explica(remoto):
    est = copia.estado(remoto.origen)
    assert est["disponible"] is False and "primera vez" in est["motivo"]


def test_copia_de_otra_caja_1_no_sirve(remoto, catalogo, caja1):  # noqa: F811
    copia_auto.actualizar(remoto)
    otra = backend_mod.RemoteBackend("http://caja1:8780", caja1, "clave-de-otro-local")
    assert copia.estado(remoto.origen)["disponible"] is True
    est = copia.estado(otra.origen)
    assert est["disponible"] is False and "otra Caja 1" in est["motivo"]


def test_copia_antigua_se_avisa(remoto, catalogo, monkeypatch):
    copia_auto.actualizar(remoto)
    assert copia.estado(remoto.origen)["antigua"] is False
    monkeypatch.setattr(copia, "_ahora", lambda: datetime.now() + timedelta(hours=copia.HORAS_ANTIGUA + 1))
    est = copia.estado(remoto.origen)
    assert est["disponible"] is True and est["antigua"] is True


def test_archivo_danado_no_bota_la_app_y_se_vuelve_a_bajar(remoto, catalogo):
    copia_auto.actualizar(remoto)
    for f in os.listdir(copia.carpeta()):
        with open(os.path.join(copia.carpeta(), f), "wb") as fh:
            fh.write(b"basura" * 500)
    assert copia.estado(remoto.origen)["disponible"] is False
    assert copia_auto.actualizar(remoto) is True
    assert _nombres() == ["Jugo Piña", "Pan"]


def test_sin_conexion_o_caja_1_antigua_conserva_la_copia(remoto, catalogo, caja1, monkeypatch):  # noqa: F811
    copia_auto.actualizar(remoto)
    caja1.alive = False
    assert copia_auto.actualizar(remoto) is False
    caja1.alive = True
    monkeypatch.setattr(remoto, "pedir_copia",
                        lambda *a: (_ for _ in ()).throw(backend_mod.ApiError("No existe", 404)))
    assert copia_auto.actualizar(remoto) is False
    assert _nombres() == ["Jugo Piña", "Pan"]


def test_disco_lleno_no_detiene_la_venta(remoto, catalogo, monkeypatch):
    monkeypatch.setattr(copia, "guardar",
                        lambda *a: (_ for _ in ()).throw(sqlite3.OperationalError("database or disk is full")))
    assert copia_auto.actualizar(remoto) is False


def test_desfase_de_reloj_con_la_caja_1(remoto, catalogo):
    datos = remoto.pedir_copia()
    datos["hora_caja1"] = (datetime.now() + timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
    copia.guardar(datos, remoto.origen)
    assert 595 <= copia.estado(remoto.origen)["desfase_s"] <= 605


# ---------- API ----------
def test_api_copia_exige_sesion(caja1):  # noqa: F811
    r = caja1._c.get("/api/copia", headers={"X-Caja-Token": TOKEN, "X-Session-Token": ""})
    assert r.status_code == 401


def test_api_copia_es_una_foto_de_un_solo_momento(remoto, catalogo, monkeypatch):
    """Un cambio a mitad de la lectura no puede mezclar precios de antes y de despues."""
    from core import db_manager
    real = copia._filas_productos

    def y_justo_cambia(con):
        filas = real(con)
        otra = sqlite3.connect(db_manager.DB_PATH)
        otra.execute("UPDATE categories SET name='Cambiada'")
        otra.commit()
        otra.close()
        return filas
    monkeypatch.setattr(copia, "_filas_productos", y_justo_cambia)
    assert [c["name"] for c in remoto.pedir_copia()["categorias"]] == ["Bebidas"]


# ---------- pantalla y hilo ----------
def test_sin_copia_la_pantalla_explica_que_falta(cliente):  # noqa: F811
    page = FakePage()
    pos_main.main(page)
    cliente.alive = False
    textos = _texto_corte(page)
    assert "Sin conexión con la Caja 1" in textos and "copia" in textos


def test_con_copia_no_dice_que_falta(cliente, remoto, catalogo):  # noqa: F811
    copia_auto.actualizar(remoto)
    page = FakePage()
    pos_main.main(page)
    cliente.alive = False
    assert "copia" not in _texto_corte(page)


def _texto_corte(page):
    from tests.test_modo_cliente import _agregar_producto_al_ticket
    _agregar_producto_al_ticket(page)
    return " ".join(str(getattr(c, "value", "")) for c in _conn_bar(page).content.controls)


def test_el_hilo_actualiza_solo_y_no_se_duplica(remoto, catalogo, monkeypatch):
    vueltas = threading.Semaphore(0)
    monkeypatch.setattr(copia_auto, "actualizar", lambda b: vueltas.release())
    monkeypatch.setattr(copia_auto, "CADA_S", 0.01)
    monkeypatch.setattr(remoto, "_session_token", "x")
    a = copia_auto.iniciar(lambda: remoto)
    b = copia_auto.iniciar(lambda: remoto)
    try:
        assert a is b
        assert vueltas.acquire(timeout=3) and vueltas.acquire(timeout=3)
    finally:
        copia_auto.detener()
    assert not a.is_alive()
