"""0.2.12 fase 1: cola de ventas hechas sin conexion. Aqui vive plata ya cobrada: nada se pierde ni se repite."""
import os
import sqlite3
import subprocess
import sys
import textwrap
import threading
import uuid

import pytest

from core import cola_ventas as cola
from core import config as core_config


@pytest.fixture(autouse=True)
def _carpeta(tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))


def venta(**cambios):
    v = {
        "op_id": uuid.uuid4().hex, "fecha": "2026-12-24 18:05:09", "caja_id": "c" * 32, "caja_nombre": "Caja 2",
        "user_id": 3, "user_nombre": "Seba", "turno_id": 7, "turno_op": None,
        "lineas": [
            {"product_id": 1, "name": "Bebida", "barcode": "7801", "qty": 2, "sale_mode": "unidad",
             "unit_price": 1190, "monto_fijo": None, "line_total": 2380, "item_id": None},
            {"product_id": 2, "name": "Pan", "barcode": None, "qty": 350, "sale_mode": "peso",
             "unit_price": 1990, "monto_fijo": None, "line_total": 697, "item_id": None},
            {"product_id": 2, "name": "Pan", "barcode": None, "qty": 503, "sale_mode": "peso",
             "unit_price": 1990, "monto_fijo": 1000, "line_total": 1000, "item_id": None},
        ],
        "subtotal": 4077, "redondeo": 3, "total": 4080, "pay_method": "efectivo",
        "monto_efectivo": None, "monto_tarjeta": None, "desfase_s": 0,
        "turno_abierto_en": "2026-12-24 09:00:00", "ticket": None,
    }
    v.update(cambios)
    return v


def test_guarda_la_venta_tal_como_se_cobro():
    v = venta()
    cola.encolar(v, "origen-1")
    (p,) = cola.pendientes()
    assert p["venta"] == v and p["origen"] == "origen-1" and p["intentos"] == 0
    assert cola.resumen() == {"n": 1, "total": 4080}


def test_salen_en_el_orden_en_que_se_vendieron():
    ids = [cola.encolar(venta(fecha=f), "o")["op_id"]
           for f in ("2026-12-24 18:00:00", "2026-12-24 17:00:00", "2026-12-24 19:00:00")]
    assert [p["op_id"] for p in cola.pendientes()] == ids  # orden de cobro, no del reloj


def test_doble_toque_no_guarda_dos_veces():
    v = venta()
    assert cola.encolar(v, "o")["id"] == cola.encolar(dict(v), "o")["id"]
    assert cola.resumen()["n"] == 1


def test_mismo_identificador_con_otros_datos_se_rechaza():
    v = venta()
    cola.encolar(v, "o")
    with pytest.raises(cola.ColaError):
        cola.encolar(dict(v, user_id=9), "o")
    assert cola.pendientes()[0]["venta"] == v


def test_dos_ventas_iguales_son_dos_ventas():
    cola.encolar(venta(), "o")
    cola.encolar(venta(), "o")
    assert cola.resumen() == {"n": 2, "total": 8160}


@pytest.mark.parametrize("cambios", [
    {"total": 4070}, {"subtotal": 4000}, {"redondeo": 0, "total": 4077}, {"lineas": []},
    {"pay_method": "fiado"}, {"pay_method": "debito"},  # con tarjeta no hay redondeo
    {"pay_method": "mixto", "redondeo": 0, "total": 4077, "monto_efectivo": 1000, "monto_tarjeta": 3000},
    {"op_id": "corto"}, {"op_id": None}, {"fecha": "ayer"}, {"user_id": None}, {"turno_id": None}, {"caja_id": ""},
    {"propina": 500}, {"descuento": 100},
])
def test_no_acepta_una_venta_que_no_cuadra_o_fuera_de_alcance(cambios):
    with pytest.raises(ValueError):
        cola.encolar(venta(**cambios), "o")
    assert cola.resumen() == {"n": 0, "total": 0}


@pytest.mark.parametrize("cambios", [
    {"pay_method": m, "redondeo": 0, "total": 4077} for m in ("debito", "credito", "transferencia")
] + [{"pay_method": "mixto", "redondeo": 0, "total": 4077, "monto_efectivo": 1000, "monto_tarjeta": 3077}])
def test_medios_permitidos(cambios):
    cola.encolar(venta(**cambios), "o")
    assert cola.resumen()["total"] == 4077


# ---------- nada sale de la cola sin confirmacion ----------
def test_solo_la_confirmacion_la_saca_de_pendientes():
    a, b = cola.encolar(venta(), "o"), cola.encolar(venta(), "o")
    cola.registrar_intento(a["op_id"], "la Caja 1 no respondió")
    p = cola.pendientes()
    assert [x["op_id"] for x in p] == [a["op_id"], b["op_id"]]
    assert p[0]["intentos"] == 1 and p[0]["ultimo_error"] == "la Caja 1 no respondió"
    cola.confirmar(a["op_id"], 501)
    assert [x["op_id"] for x in cola.pendientes()] == [b["op_id"]]
    assert cola.get(a["op_id"])["sale_id"] == 501  # queda el rastro
    cola.confirmar(a["op_id"], 501)  # confirmar dos veces es lo mismo
    with pytest.raises(cola.ColaError):
        cola.confirmar(a["op_id"], 502)
    with pytest.raises(cola.ColaError):
        cola.confirmar("f" * 32, 1)


@pytest.mark.parametrize("sql", [
    "DELETE FROM ventas", "UPDATE ventas SET datos='{}'", "UPDATE ventas SET op_id='x'", "UPDATE ventas SET total=0",
    "UPDATE ventas SET enviada_en='2026-01-01'",
])
def test_la_base_misma_impide_borrar_o_alterar_una_pendiente(sql):
    cola.encolar(venta(), "o")
    con = sqlite3.connect(cola.ruta())
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(sql)
    con.close()
    assert cola.resumen()["n"] == 1


def test_una_enviada_no_vuelve_a_pendiente():
    a = cola.encolar(venta(), "o")
    cola.confirmar(a["op_id"], 5)
    con = sqlite3.connect(cola.ruta())
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("UPDATE ventas SET sale_id=NULL, enviada_en=NULL")
    con.close()


# ---------- cierres, reinicios y cortes de luz ----------
def _proceso(cuerpo):
    codigo = (f"import os\nfrom core import config; config.CONFIG_PATH = {core_config.CONFIG_PATH!r}\n"
              "from core import cola_ventas as cola\nfrom tests.test_cola_ventas_0212 import venta\n"
              + textwrap.dedent(cuerpo))
    return subprocess.run([sys.executable, "-c", codigo], cwd=os.getcwd(), capture_output=True, text=True)


def test_muere_el_programa_justo_despues_de_cobrar():
    r = _proceso("""
        for _ in range(3): cola.encolar(venta(), "o")
        os.kill(os.getpid(), 9)""")
    assert r.returncode in (-9, 9), r.stderr  # 9: asi lo informa Windows
    assert cola.resumen() == {"n": 3, "total": 12240}


def test_muere_a_mitad_de_guardar_no_deja_media_venta():
    cola.encolar(venta(), "o")
    r = _proceso("""
        con = cola._conectar()
        con.execute("BEGIN IMMEDIATE")
        con.execute("INSERT INTO ventas (op_id, origen, datos, total, turno, guardada_en) "
                    "VALUES ('x', 'o', '{}', 1, 1, 'z')")
        os.kill(os.getpid(), 9)""")
    assert r.returncode in (-9, 9), r.stderr  # 9: asi lo informa Windows
    assert cola.resumen()["n"] == 1
    cola.encolar(venta(), "o")  # y se puede seguir vendiendo
    assert cola.resumen()["n"] == 2


def test_cada_venta_se_fuerza_al_disco():
    con = cola._conectar()
    assert con.execute("PRAGMA synchronous").fetchone()[0] == 3  # EXTRA
    assert con.execute("PRAGMA journal_mode").fetchone()[0] == "delete"  # un solo archivo, sin -wal aparte
    con.close()


def test_archivo_danado_se_avisa_y_no_se_toca():
    cola.encolar(venta(), "o")
    with open(cola.ruta(), "r+b") as f:
        f.write(b"basura" * 200)
    antes = open(cola.ruta(), "rb").read()
    for accion in (cola.resumen, cola.pendientes, lambda: cola.encolar(venta(), "o")):
        with pytest.raises(cola.ColaDanada):
            accion()
    assert open(cola.ruta(), "rb").read() == antes


def test_si_no_se_pudo_guardar_lo_dice(monkeypatch):
    class Lleno(sqlite3.Connection):
        def execute(self, sql, *a):
            if sql.startswith("INSERT"):
                raise sqlite3.OperationalError("database or disk is full")
            return super().execute(sql, *a)
    real = sqlite3.connect
    monkeypatch.setattr(cola.sqlite3, "connect", lambda *a, **k: real(*a, **dict(k, factory=Lleno)))
    with pytest.raises(cola.ColaError, match="no quedó guardada"):
        cola.encolar(venta(), "o")


def test_cobros_a_la_vez_no_se_pisan():
    errores = []

    def cobrar():
        try:
            for _ in range(5):
                cola.encolar(venta(), "o")
        except Exception as exc:  # noqa: BLE001
            errores.append(exc)
    hilos = [threading.Thread(target=cobrar) for _ in range(4)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert errores == [] and cola.resumen()["n"] == 20


def test_resumen_no_crea_archivos_en_la_caja_1():
    assert cola.resumen() == {"n": 0, "total": 0} and cola.pendientes() == []
    assert not os.path.exists(cola.ruta())
