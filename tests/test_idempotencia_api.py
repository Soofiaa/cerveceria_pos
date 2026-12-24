"""QA fase 2 (B2): identificador de operacion en la API de la Caja 1.

X-Operacion-Id: la primera vez aplica y guarda el resultado en la misma transaccion; repetido
devuelve el resultado original sin aplicar nada. Todo contra la base temporal en disco.
"""

import json
import socket
import sqlite3
import threading
import time

import pytest

from core import compras_service as cs
from core import config as core_config
from core import db_manager
from core import dte_service
from core import envase_service as es
from core import fiado_service as fs
from core import licencia
from core import operaciones_service as ops
from core import session
from core import ticket_service as ts
from core import user_service as us
from flet_app import api_client, multicaja
from flet_app.api_client import ApiError, SinConexion
from flet_app.api_server import create_app
from flet_app.backend import RemoteBackend
from flet_app.intencion import Intencion
from tests.test_respuesta_perdida_ui import TOKEN, Red, _n, _producto, _q, _venta

HOY = int(time.time())


@pytest.fixture
def app(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN, fiados_enabled=True,
                                 inventario_enabled=True, envases_enabled=True))
    multicaja.ensure_api_session_secret()  # como en el login: ya existe cuando llegan varias a la vez
    return create_app()


def _post(app, ruta, cuerpo=None, op=None, **headers):
    h = {"X-Caja-Token": TOKEN, **headers}
    if op is not None:
        h["X-Operacion-Id"] = op
    return app.test_client().post(ruta, json=cuerpo, headers=h)


def _foto():
    """Todo el contenido de la base salvo lo que cambia con cada visita de una caja."""
    with db_manager.get_conn() as con:
        tablas = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT IN ('cajas_cliente')")]
        return {t: con.execute(f"SELECT * FROM {t}").fetchall() for t in tablas}


def _cliente_con_deuda():
    cid = fs.create_cliente("Pedro")
    _venta("fiado", cliente=cid)
    return cid



def _r_abono():
    return f"/api/fiados/clientes/{_cliente_con_deuda()}/abonos", {"monto": 5000, "medio": "efectivo"}


def _r_devolucion():
    _pid, sid = _venta()
    linea = _n("SELECT id FROM sale_items WHERE sale_id=?", sid)
    return f"/api/sales/{sid}/devoluciones", {"lineas": [{"sale_item_id": linea, "qty": 1}], "medio": "efectivo"}


def _r_anulacion():
    return f"/api/sales/{_venta()[1]}/annul", None


def _r_mov(tipo):
    return lambda: ("/api/caja/movimientos", {"tipo": tipo, "monto": 5000, "motivo": "Hielo"})


def _r_anular_mov():
    from conftest import CAJA_ID_TESTS
    from core import caja_service
    m = caja_service.registrar_movimiento("salida", 900, "x", user_id=1, caja_id=CAJA_ID_TESTS)
    return f"/api/caja/movimientos/{m['id']}/anular", None


def _r_compra():
    return "/api/compras", {"lineas": [{"product_id": _producto(), "qty": 10, "costo_unitario": 100}]}


def _r_anular_compra():
    c = cs.registrar_compra([{"product_id": _producto(), "qty": 10, "costo_unitario": 100}])
    return f"/api/compras/{c['id']}/anular", None


def _r_envase_ticket():
    t = es.crear_tipo("Botella", 300)["id"]
    return f"/api/tickets/{ts.create_ticket()}/devoluciones_envase", {"tipo_id": t, "cantidad": 2}


RUTAS = {
    "abono": _r_abono, "devolucion": _r_devolucion, "anular_venta": _r_anulacion,
    "entrada": _r_mov("entrada"), "salida": _r_mov("salida"), "anular_movimiento": _r_anular_mov,
    "compra": _r_compra, "anular_compra": _r_anular_compra,
    "merma": lambda: (f"/api/products/{_producto()}/merma", {"qty": 1, "motivo": "Rotura"}),
    "ajuste": lambda: (f"/api/products/{_producto()}/ajuste", {"delta": 3, "motivo": "Conteo"}),
    "cerrar_turno": lambda: ("/api/turno/cerrar", {"contado": 1000}),
    "abrir_turno": lambda: ("/api/turno/abrir", {"fondo": 1000}),
    "envase_solo": lambda: ("/api/envases/devolucion_sola",
                            {"tipo_id": es.crear_tipo("Botella", 300)["id"], "cantidad": 2}),
    "envase_ticket": _r_envase_ticket,
    "cliente": lambda: ("/api/fiados/clientes", {"nombre": "Rosa"}),
    "proveedor": lambda: ("/api/proveedores", {"nombre": "Sur"}),
}
SOLO_ADMIN = {"devolucion", "anular_venta", "anular_movimiento", "compra", "anular_compra", "merma", "ajuste",
              "proveedor"}


@pytest.fixture
def pedir(app):
    def f(op):
        if op == "abrir_turno":
            assert _post(app, "/api/turno/cerrar", {"contado": 0}).status_code == 200
        return RUTAS[op]()
    return f


# ---------- repetir devuelve el original y no toca nada ----------
@pytest.mark.parametrize("op", RUTAS)
def test_repetir_el_identificador_devuelve_el_original_sin_tocar_la_base(op, app, pedir):
    ruta, cuerpo = pedir(op)
    antes = _foto()
    r1 = _post(app, ruta, cuerpo, "9" * 32)
    assert r1.status_code in (200, 201), r1.get_json()
    despues = _foto()
    assert despues != antes
    for _ in range(3):
        r = _post(app, ruta, cuerpo, "9" * 32)
        assert (r.status_code, r.get_json()) == (r1.status_code, r1.get_json())
    assert _foto() == despues


@pytest.mark.parametrize("op", ["abono", "devolucion", "salida", "compra", "merma", "ajuste", "envase_solo"])
def test_identificador_nuevo_con_los_mismos_datos_se_aplica(op, app, pedir):
    ruta, cuerpo = pedir(op)
    assert _post(app, ruta, cuerpo, "a" * 32).status_code in (200, 201)
    medio = _foto()
    assert _post(app, ruta, cuerpo, "b" * 32).status_code in (200, 201)
    assert _foto() != medio and _n("SELECT COUNT(*) FROM operaciones_api") == 2


@pytest.mark.parametrize("op", RUTAS)
def test_dos_envios_simultaneos_aplican_uno_solo(op, app, pedir):
    ruta, cuerpo = pedir(op)
    n, salida, barrera = 6, [], threading.Barrier(6)

    def enviar():
        barrera.wait()
        r = _post(app, ruta, cuerpo, "c" * 32)
        salida.append((r.status_code, json.dumps(r.get_json(), sort_keys=True)))

    hilos = [threading.Thread(target=enviar) for _ in range(n)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert len(salida) == n and len(set(salida)) == 1 and salida[0][0] in (200, 201), salida
    assert _n("SELECT COUNT(*) FROM operaciones_api") == 1
    if op in ("abono", "devolucion", "salida", "compra", "envase_solo"):
        tabla = {"abono": "abonos", "devolucion": "devoluciones", "salida": "movimientos_caja",
                 "compra": "compras", "envase_solo": "movimientos_envase"}[op]
        assert _n(f"SELECT COUNT(*) FROM {tabla}") == 1


# ---------- conflicto ----------
def test_mismo_identificador_con_otros_datos_se_rechaza(app):
    ruta, cuerpo = _r_abono()
    assert _post(app, ruta, cuerpo, "d" * 32).status_code == 201
    antes = _foto()
    for otra in ({"monto": 6000, "medio": "efectivo"}, {"monto": 5000, "medio": "tarjeta"}):
        r = _post(app, ruta, otra, "d" * 32)
        assert r.status_code == 409 and r.get_json()["codigo"] == "operacion_conflicto"
        assert "otros datos" in r.get_json()["error"]
    r = _post(app, "/api/caja/movimientos", {"tipo": "salida", "monto": 5000, "motivo": "x"}, "d" * 32)
    assert r.status_code == 409
    assert _foto() == antes


@pytest.mark.parametrize("malo", ["corto", "x" * 65, "con espacio 1234567", "ñ" * 20])
def test_identificador_mal_formado_se_rechaza_sin_aplicar(app, malo):
    r = _post(app, "/api/caja/movimientos", {"tipo": "salida", "monto": 1, "motivo": "x"}, malo.encode("utf-8").decode("latin-1"))
    assert r.status_code == 400 and _n("SELECT COUNT(*) FROM movimientos_caja") == 0


# ---------- permisos ----------
def _token(uid):
    from conftest import CAJA_ID_TESTS
    from flet_app import api_server
    return api_server._emitir_token_sesion(uid, CAJA_ID_TESTS)


@pytest.mark.parametrize("op", RUTAS)
def test_un_duplicado_no_filtra_el_resultado(op, app, pedir):
    jefa, ana = us.create_user("Jefa", "admin", "2468"), us.create_user("Ana", "cajero", "1357")
    ruta, cuerpo = pedir(op)
    id_ = "e" * 32
    r1 = _post(app, ruta, cuerpo, id_, **{"X-Session-Token": _token(jefa)})
    assert r1.status_code in (200, 201)
    antes = _foto()
    # Sin sesion, con sesion falsa o con clave de caja mala: 401 como siempre.
    assert _post(app, ruta, cuerpo, id_, **{"X-Session-Token": ""}).status_code == 401
    assert _post(app, ruta, cuerpo, id_, **{"X-Session-Token": "v1.x.y"}).status_code == 401
    r = app.test_client().post(ruta, json=cuerpo, headers={"X-Caja-Token": "mala", "X-Operacion-Id": id_})
    assert r.status_code == 401
    # Otra persona de la misma caja: la cajera no recibe un resultado de admin ni ajeno.
    r = _post(app, ruta, cuerpo, id_, **{"X-Session-Token": _token(ana)})
    assert r.status_code == (403 if op in SOLO_ADMIN else 409)
    assert set(r.get_json()) <= {"error", "codigo"}
    # Otra caja con el mismo identificador tampoco.
    from flet_app import api_server
    r = _post(app, ruta, cuerpo, id_, **{"X-Caja-Id": "9" * 32,
                                       "X-Session-Token": api_server._emitir_token_sesion(jefa, "9" * 32)})
    assert r.status_code == 409 and r.get_json()["codigo"] == "operacion_conflicto"
    # Quien la hizo y perdio el permiso (o fue desactivado) ya no la ve.
    if op in SOLO_ADMIN:
        with db_manager.get_conn() as con:
            con.execute("UPDATE users SET rol='cajero' WHERE id=?", (jefa,))
        assert _post(app, ruta, cuerpo, id_, **{"X-Session-Token": _token(jefa)}).status_code == 403
    with db_manager.get_conn() as con:
        con.execute("UPDATE users SET activo=0 WHERE id=?", (jefa,))
    assert _post(app, ruta, cuerpo, id_, **{"X-Session-Token": _token(jefa)}).status_code == 401
    antes.pop("users")
    ahora = _foto()
    ahora.pop("users")
    assert ahora == antes


# ---------- atomicidad ----------
def test_si_no_se_puede_guardar_el_registro_tampoco_queda_la_operacion(app, monkeypatch):
    ruta, cuerpo = _r_compra()
    antes = _foto()
    monkeypatch.setattr(ops, "_guardar", lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("disco lleno")))
    assert _post(app, ruta, cuerpo, "f" * 32).status_code == 500
    assert _foto() == antes


def test_un_rechazo_no_gasta_el_identificador(app):
    ruta, cuerpo = _r_abono()
    r = _post(app, ruta, {"monto": 999999, "medio": "efectivo"}, "1" * 32)
    assert r.status_code == 409 and "supera la deuda" in r.get_json()["error"]
    assert _n("SELECT COUNT(*) FROM operaciones_api") == 0
    assert _post(app, ruta, cuerpo, "1" * 32).status_code == 201


def test_solo_lectura_rechaza_lo_nuevo_pero_reconoce_lo_ya_hecho(app):
    ruta, cuerpo = _r_abono()
    r1 = _post(app, ruta, cuerpo, "2" * 32)
    licencia.set_modo("solo_lectura")
    assert _post(app, ruta, cuerpo, "3" * 32).status_code == 403
    r = _post(app, ruta, cuerpo, "2" * 32)
    assert (r.status_code, r.get_json()) == (201, r1.get_json())
    assert _n("SELECT COUNT(*) FROM abonos") == 1


@pytest.mark.parametrize("op,gancho", [("devolucion", "tras_devolucion"), ("anular_venta", "tras_anulacion")])
def test_la_boleta_se_gatilla_una_vez_y_despues_de_confirmar(op, gancho, app, pedir, monkeypatch):
    ruta, cuerpo = pedir(op)
    vistos = []

    def espia(sale_id):
        with sqlite3.connect(db_manager.DB_PATH) as otra:  # otra conexion ya ve la operacion confirmada
            vistos.append(otra.execute("SELECT COUNT(*) FROM operaciones_api").fetchone()[0])

    monkeypatch.setattr(dte_service, gancho, espia)
    for _ in range(3):
        assert _post(app, ruta, cuerpo, "4" * 32).status_code in (200, 201)
    assert vistos == [1]


# ---------- reinicio y migracion ----------
@pytest.mark.parametrize("op", ["abono", "devolucion", "salida", "compra", "merma", "cerrar_turno"])
def test_reinicio_de_la_caja1_entre_la_operacion_y_el_reintento(op, app, pedir):
    ruta, cuerpo = pedir(op)
    r1 = _post(app, ruta, cuerpo, "5" * 32)
    db_manager.bootstrap()  # la Caja 1 vuelve a abrir: migra y levanta otra API
    antes = _foto()
    r2 = _post(create_app(), ruta, cuerpo, "5" * 32)
    assert (r2.status_code, r2.get_json()) == (r1.status_code, r1.get_json()) and _foto() == antes


def test_migracion_desde_el_esquema_13_conserva_los_datos(app):
    ruta, cuerpo = _r_abono()
    db_manager.migrar()  # deja creado lo que migrar() agrega siempre (usuario Developer)
    with db_manager.get_conn() as con:  # base tal como la deja la 0.2.7
        con.execute("DROP TABLE operaciones_api")
        con.execute("PRAGMA user_version = 13")
    antes = _foto()
    db_manager.migrar()
    db_manager.migrar()  # idempotente
    despues = _foto()
    assert despues.pop("operaciones_api") == [] and despues == antes
    assert _n("PRAGMA user_version") == db_manager.SCHEMA_VERSION == 15
    assert _post(app, ruta, cuerpo, "6" * 32).status_code == 201
    db_manager.migrar()
    assert _n("SELECT COUNT(*) FROM operaciones_api") == 1  # migrar no borra los registros


# ---------- poda ----------
def _sembrar(n, edad_dias):
    with db_manager.get_conn() as con:
        con.executemany(
            "INSERT INTO operaciones_api (op_id, huella, user_id, caja_id, status, resultado, creado_en) "
            "VALUES (?, 'h', 1, 'c', 200, '{}', ?)",
            [(f"viejo-{edad_dias}-{i:06d}", HOY - edad_dias * 86400) for i in range(n)])


def _quedan(edad):
    return _n("SELECT COUNT(*) FROM operaciones_api WHERE op_id LIKE ?", f"viejo-{edad}-%")


def test_poda_solo_lo_viejo_y_siempre_deja_los_ultimos(app):
    _sembrar(ops.MINIMO_CONSERVADO + 40, ops.DIAS_CONSERVACION + 1)
    _sembrar(10, ops.DIAS_CONSERVACION - 1)
    assert _post(app, "/api/caja/movimientos", {"tipo": "salida", "monto": 1, "motivo": "x"}, "7" * 32).status_code == 201
    assert _quedan(ops.DIAS_CONSERVACION - 1) == 10
    assert _n("SELECT COUNT(*) FROM operaciones_api") == ops.MINIMO_CONSERVADO


def test_un_reloj_adelantado_no_borra_los_reintentos_recientes(app):
    _sembrar(20, 400)  # el reloj de la Caja 1 salto mas de un año
    _post(app, "/api/caja/movimientos", {"tipo": "salida", "monto": 1, "motivo": "x"}, "8" * 32)
    assert _quedan(400) == 20


# ---------- mezcla de versiones ----------
ACUMULAN = ["abono", "devolucion", "entrada", "salida", "compra", "merma", "ajuste", "envase_solo", "envase_ticket"]


@pytest.mark.parametrize("op", ACUMULAN)
def test_caja_antigua_que_reintenta_recibe_un_aviso_y_no_duplica(op, app, pedir):
    ruta, cuerpo = pedir(op)
    assert _post(app, ruta, cuerpo).status_code in (200, 201)
    antes = _foto()
    for _ in range(3):
        r = _post(app, ruta, cuerpo)
        assert r.status_code == 409 and r.get_json()["codigo"] == "posible_repeticion"
        assert "versión anterior" in r.get_json()["error"] and "No se aplicó" in r.get_json()["error"]
    assert _foto() == antes


def test_caja_antigua_sigue_operando_con_datos_distintos_o_mas_tarde(app):
    ruta = "/api/caja/movimientos"
    cuerpo = {"tipo": "salida", "monto": 5000, "motivo": "Hielo"}
    assert _post(app, ruta, cuerpo).status_code == 201
    assert _post(app, ruta, dict(cuerpo, motivo="Pan")).status_code == 201
    assert _post(app, ruta, cuerpo, "a" * 32).status_code == 201  # una caja nueva no se ve afectada
    with db_manager.get_conn() as con:
        con.execute("UPDATE operaciones_api SET creado_en = creado_en - ?", (ops.VENTANA_SIN_ID_S + 1,))
    assert _post(app, ruta, cuerpo).status_code == 201
    assert _n("SELECT COUNT(*) FROM movimientos_caja") == 4


def test_caja_antigua_puede_corregir_un_rechazo_y_abrir_y_cerrar_turnos(app):
    ruta, cuerpo = _r_abono()
    assert _post(app, ruta, dict(cuerpo, monto=999999)).status_code == 409
    assert "supera la deuda" in _post(app, ruta, dict(cuerpo, monto=999999)).get_json()["error"]
    for _ in range(2):
        assert _post(app, "/api/turno/cerrar", {"contado": 0}).status_code == 200
        assert _post(app, "/api/turno/abrir", {"fondo": 0}).status_code == 201


class RedAntigua(Red):
    """Caja 1 de la 0.2.7: ignora el identificador y no anuncia que lo reconoce."""

    antigua = True

    def request(self, method, url, headers=None, **kw):
        if self.antigua:
            headers = {k: v for k, v in (headers or {}).items() if k != "X-Operacion-Id"}
        r = super().request(method, url, headers=headers, **kw)
        if self.antigua and url.endswith(("/api/health", "/api/config")):
            cuerpo = r.json()
            cuerpo.pop("operaciones", None)
            r.json = lambda: cuerpo
        return r


def _remota(red):
    return RemoteBackend("http://caja1:8780", red, TOKEN)


def test_caja_nueva_contra_caja1_antigua_no_reenvia_a_ciegas(app):
    red = RedAntigua(app)
    b, i = _remota(red), Intencion()
    b.config()
    cid = _cliente_con_deuda()
    red.perder = 1
    with pytest.raises(SinConexion) as exc:
        i.ejecutar(b.registrar_abono, cid, 5000, "efectivo")
    aviso = i.mensaje(exc.value, "el abono quedó registrado", "el abono no se registró")
    assert "No se supo" in aviso and "Revisa en la Caja 1" in aviso and "aquí mismo" not in aviso
    n = len(red.escrituras)
    for _ in range(3):
        with pytest.raises(ApiError) as exc:
            i.ejecutar(b.registrar_abono, cid, 5000, "efectivo")
        assert "versión anterior" in str(exc.value) and "Actualiza" in str(exc.value)
    assert len(red.escrituras) == n and _n("SELECT COUNT(*) FROM abonos") == 1
    # Una operacion nueva (sin duda pendiente) se manda normal.
    Intencion().ejecutar(b.registrar_abono, cid, 4000, "efectivo")
    assert _n("SELECT COUNT(*) FROM abonos") == 2


def test_caja1_actualizada_entre_el_envio_y_el_reintento_no_duplica(app):
    red = RedAntigua(app)
    b, i, cid = _remota(red), Intencion(), _cliente_con_deuda()
    b.config()
    red.perder = 1
    with pytest.raises(SinConexion):
        i.ejecutar(b.registrar_abono, cid, 5000, "efectivo")
    red.antigua = False  # ahora anuncia, pero el primer envio no lo registro nadie
    with pytest.raises(ApiError, match="versión anterior"):
        i.ejecutar(b.registrar_abono, cid, 5000, "efectivo")
    assert _n("SELECT COUNT(*) FROM abonos") == 1


# ---------- cliente: que se sabe tras cada fallo ----------
def test_si_el_reintento_vuelve_sin_sesion_la_duda_se_mantiene(app):
    red = Red(app)
    b, i, cid = _remota(red), Intencion(), _cliente_con_deuda()
    red.perder = 1
    with pytest.raises(SinConexion):
        i.ejecutar(b.registrar_abono, cid, 5000, "efectivo")
    b._headers["X-Session-Token"] = ""
    with pytest.raises(ApiError) as exc:
        i.ejecutar(b.registrar_abono, cid, 5000, "efectivo")
    assert exc.value.status == 401 and i.dudosa
    assert "no se supo" in i.mensaje(exc.value, "el abono quedó registrado", "x").lower()
    del b._headers["X-Session-Token"]
    assert i.ejecutar(b.registrar_abono, cid, 5000, "efectivo") == _n("SELECT id FROM abonos")


def test_un_error_500_o_una_respuesta_rota_tambien_es_duda(app, monkeypatch):
    red = Red(app)
    b, i, cid = _remota(red), Intencion(), _cliente_con_deuda()
    monkeypatch.setattr(ops, "_guardar", lambda *a, **k: 1 / 0)
    with pytest.raises(api_client.RespuestaPerdida):
        i.ejecutar(b.registrar_abono, cid, 5000, "efectivo")
    assert i.dudosa


def test_el_identificador_solo_viaja_en_la_operacion_con_intencion(app):
    vistos = []

    class Espia(Red):
        def request(self, method, url, headers=None, **kw):
            vistos.append((method, (headers or {}).get("X-Operacion-Id")))
            return super().request(method, url, headers=headers, **kw)

    b, i, cid = _remota(Espia(app)), Intencion(), _cliente_con_deuda()
    i.ejecutar(b.registrar_abono, cid, 1000, "efectivo")
    b.historial_fiado(cid)
    b.registrar_abono(cid, 1000, "efectivo")
    assert vistos == [("POST", i.id), ("GET", None), ("POST", None)]


def test_caja1_local_no_usa_registro(temp_db):
    from flet_app.backend import LocalBackend
    cid = _cliente_con_deuda()
    Intencion().ejecutar(LocalBackend().registrar_abono, cid, 1000, "efectivo")
    assert _n("SELECT COUNT(*) FROM operaciones_api") == 0 and session.user_id() == 1


# ---------- excluidas a proposito: repetirlas deja lo mismo ----------
def test_importar_dos_veces_el_mismo_archivo_no_repite_productos_ni_stock(app):
    b = _remota(Red(app))
    filas = [["Nombre", "Precio de venta", "Stock", "Código"], ["Pan", "1000", "7", ""], ["Queso", "5000", "3", "780"]]
    ruta = db_manager.DB_PATH + ".csv"
    with open(ruta, "w", encoding="utf-8") as f:
        f.write("\n".join(";".join(x) for x in filas))
    for _ in range(2):
        b.importar_productos_aplicar(ruta)
    assert _q("SELECT name, stock FROM products WHERE name IN ('Pan', 'Queso') ORDER BY name") == [("Pan", 7), ("Queso", 3)]


# ---------- red de verdad: distinguir «nunca salio» de «no se supo» ----------
def _puerto():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    return s


def test_conexion_rechazada_de_verdad_se_sabe_que_no_salio():
    s = _puerto()
    puerto = s.getsockname()[1]
    s.close()
    i = Intencion()
    with pytest.raises(SinConexion) as exc:
        i.ejecutar(RemoteBackend(f"http://127.0.0.1:{puerto}", None, TOKEN).registrar_abono, 1, 1000, "efectivo")
    assert not isinstance(exc.value, api_client.RespuestaPerdida) and not i.dudosa


def test_conexion_cortada_despues_de_enviar_es_duda():
    s = _puerto()
    s.listen(1)

    def leer_y_cortar():
        c, _ = s.accept()
        c.recv(65536)
        c.close()

    h = threading.Thread(target=leer_y_cortar)
    h.start()
    i = Intencion()
    with pytest.raises(api_client.RespuestaPerdida):
        i.ejecutar(RemoteBackend(f"http://127.0.0.1:{s.getsockname()[1]}", None, TOKEN).registrar_abono,
                   1, 1000, "efectivo")
    h.join()
    s.close()
    assert i.dudosa
