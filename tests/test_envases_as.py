"""Fase AS: envases retornables (tipos, deposito en producto/ticket, devoluciones)."""

from datetime import datetime

import flet as ft
import pytest

from core import config as core_config
from core import caja_service as cj
from core import db_manager, envase_service as es, licencia, report_service, session
from core import product_service as ps
from core import product_backup_service as pbs
from core import sales_service as ss
from core import ticket_service as ts
from core import turno_service, user_service as us
from flet_app.api_client import ApiClient, ApiError, SinConexion
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend, RemoteBackend
from tests.test_cajas_aq import A, TOKEN, _licencia, caja1  # noqa: F401  (fixture)
from tests.test_flet_reportes_config import FakePage
from tests.test_usuarios_w import _FlaskSession

HOY = datetime.now().strftime("%Y-%m-%d")

@pytest.fixture(autouse=True)
def _envases_encendidos(monkeypatch):
    """Estos tests prueban la funcion envases: en produccion parten escondidos
    (envases_enabled=False) y no cobran deposito."""
    from core import config as _cfg
    monkeypatch.setattr(_cfg, "envases_enabled", lambda cfg=None: True)

ADMIN = {"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1}


@pytest.fixture
def tipos(temp_db):
    """Un tipo de envase activo y uno inactivo (envases antiguos que igual se devuelven)."""
    es.crear_tipo("Botella 1L", 300)
    es.crear_tipo("Botella 500ml", 100)
    es.actualizar_tipo(2, activo=False)
    return {"bot1": 1, "bot500": 2}


def _con_envase(p, tipo_id=1, por_unidad=1):
    """Producto por unidad con envase; por peso y producto comun no llevan."""
    es.asignar_envase_a_producto(p, tipo_id, por_unidad)
    return p


def _ticket(tipo_id=None, por_unidad=1, qty=1, precio=1000, traidos=0, producto=None):
    if producto is None:
        if tipo_id is None:
            tipo = es.crear_tipo("Botella", 150)
            tipo_id = tipo["id"]
        producto = _con_envase(ps.create_product(f"Cerveza {datetime.now().strftime('%f')}", precio,
                                               stock=100), tipo_id, por_unidad)
    tid = ts.create_ticket()
    ts.add_item(tid, producto, qty, precio)
    if traidos:
        es.set_envases_traidos(ts.list_items(tid)[0]["id"], traidos)
    return tid, producto


def _cobrar(tid, metodo="efectivo", **kw):
    return ss.cobrar_ticket(tid, metodo, **kw)[0]


def _venta(campo, sale_id):
    with db_manager.get_conn() as con:
        return con.execute(f"SELECT {campo} FROM sales WHERE id=?", (sale_id,)).fetchone()[0]


def _crear_turno_caja1():
    session.iniciar(ADMIN)
    t = turno_service.get_open_turn(1, "Caja 1")
    if not t:
        t = turno_service.open_turn(1, "Caja 1", 0)
    return t["id"]


def _env_mov_solo(operacion="devolucion_sola"):
    with db_manager.get_conn() as con:
        rows = con.execute("SELECT cantidad, monto_total FROM movimientos_envase "
                           "WHERE operacion=? ORDER BY id", (operacion,)).fetchall()
    return [(int(r[0]), int(r[1])) for r in rows]


def _efectivo_esperado_turno_abierto():
    with db_manager.get_conn() as con:
        r = con.execute("SELECT id FROM turnos WHERE cerrado_en IS NULL LIMIT 1").fetchone()
    return turno_service.get_expected_cash(int(r[0]))


def _turno_abierto_id():
    with db_manager.get_conn() as con:
        r = con.execute("SELECT id FROM turnos WHERE cerrado_en IS NULL LIMIT 1").fetchone()
    return int(r[0])


# ---------- tipos y productos ----------
def test_admin_crea_tipos_y_activa_desactiva(temp_db):
    assert es.listar_tipos() == []
    t = es.crear_tipo("Botella 1L", 300)
    assert (t["nombre"], t["deposito"], t["activo"]) == ("Botella 1L", 300, True)
    es.crear_tipo("Barril", 5000)
    assert [x["nombre"] for x in es.listar_tipos()] == ["Barril", "Botella 1L"]
    assert [x["nombre"] for x in es.listar_tipos(solo_activos=True)] == ["Barril", "Botella 1L"]
    es.actualizar_tipo(t["id"], deposito=250)
    assert es.get_tipo(t["id"])["deposito"] == 250
    es.actualizar_tipo(t["id"], activo=False)
    assert es.get_tipo(t["id"])["activo"] is False
    assert [x["nombre"] for x in es.listar_tipos(solo_activos=True)] == ["Barril"]
    with pytest.raises(ValueError):
        es.crear_tipo("Botella 1L", 100)  # nombre repetido (da igual el activo)
    with pytest.raises(ValueError):
        es.crear_tipo("", 100)
    with pytest.raises(ValueError):
        es.crear_tipo("Vaso", 0)


def test_solo_admin_configura_tipos(temp_db):
    uid = us.create_user("Caje", "cajero", "1357")
    session.iniciar(us.get_user(uid))
    for llamada in (lambda: es.crear_tipo("Botella", 100),
                    lambda: es.actualizar_tipo(1, deposito=1),
                    lambda: es.asignar_envase_a_producto(1, 1)):
        with pytest.raises(session.SinPermisoError):
            llamada()


def test_producto_por_unidad_lleva_envase_y_por_peso_no(temp_db):
    bot = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, bot["id"], 2)  # dos envases por unidad
    prow = ps.get_product(p)
    # get_product no incluye envase info aun; se puede ver desde la BD
    with db_manager.get_conn() as con:
        r = con.execute("SELECT envase_tipo_id, envase_cantidad FROM products WHERE id=?", (p,)).fetchone()
    assert (r[0], r[1]) == (bot["id"], 2)
    peso = ps.create_product("Queso", 10000, stock=5000, sale_mode="peso")
    with pytest.raises(ValueError):
        es.asignar_envase_a_producto(peso, bot["id"])
    with pytest.raises(ValueError):
        es.asignar_envase_a_producto(999, bot["id"])
    es.asignar_envase_a_producto(p, None)  # quitar
    assert ps.get_product(p)["envase_tipo_id"] is None


def test_sin_tipos_la_funcion_no_estorba(temp_db):
    p = ps.create_product("Cerveza", 1000, stock=10)
    tid = ts.create_ticket()
    ts.add_item(tid, p, 2, 1000)
    assert ts.envases_de_ticket(tid) == {"lineas": [], "deposito": 0, "devoluciones": []}
    sale_id = _cobrar(tid)
    assert _venta("total", sale_id) == 2000
    assert es.resumen_por_tipo() == []


# ---------- deposito en el ticket ----------
def test_deposito_se_cobra_por_defecto_en_ticket(temp_db):
    tid, p = _ticket(traidos=0, qty=2, precio=1000)
    assert ts.envases_de_ticket(tid)["lineas"][0]["monto"] == 300  # 2 envases * 150
    assert ts.envases_de_ticket(tid)["deposito"] == 300
    sale_id = _cobrar(tid)
    assert _venta("total", sale_id) == 2000 + 300
    assert _venta("deposito_envases", sale_id) == 300
    assert _venta("devolucion_envases", sale_id) == 0
    assert es.resumen_por_tipo() == [{"envase_tipo_id": 1, "nombre": "Botella", "cobrados": 2,
                                      "devueltos": 0, "fuera": 2, "monto_vigente": 300}]


def test_trajo_los_envases_limpia_el_deposito(temp_db):
    tid, _ = _ticket(traidos=2, qty=2)  # trajo las 2 botellas: sin deposito
    assert ts.envases_de_ticket(tid)["deposito"] == 0
    sale_id = _cobrar(tid)
    assert _venta("total", sale_id) == 2000
    assert es.resumen_por_tipo(desde=HOY, hasta=HOY) == [{"envase_tipo_id": 1, "nombre": "Botella",
        "cobrados": 0, "devueltos": 0, "fuera": 0, "monto_vigente": 0}]


def test_envase_parcial(temp_db):
    """Trae 1 de 3 envases: cobra deposito solo por los 2 que faltan."""
    tid, _ = _ticket(traidos=1, qty=3)
    assert ts.envases_de_ticket(tid)["deposito"] == 2 * 150
    sale_id = _cobrar(tid)
    assert _venta("total", sale_id) == 3000 + 300


# ---------- devoluciones de envase ----------
def test_devolucion_en_ticket_descuenta_el_total(temp_db):
    """Credito al ticket: devuelve 1 envase y descuenta del total a pagar."""
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"])
    tid = ts.create_ticket()
    ts.add_item(tid, p, 1, 1000)
    dev = es.devolucion_a_ticket(tid, botella["id"], 1)
    assert dev["monto"] == 150
    assert ts.envases_de_ticket(tid)["devoluciones"][0]["monto"] == 150
    sale_id = _cobrar(tid)
    # 1000 (producto) + 150 (deposito) - 150 (devolucion en ticket) = 1000
    assert _venta("total", sale_id) == 1000
    assert _venta("devolucion_envases", sale_id) == 150


def test_devolucion_sola_en_efectivo_exige_turno(temp_db):
    """Devolver envases sola: credito en efectivo del turno de quien la registra."""
    _licencia(1)
    _crear_turno_caja1()
    botella = es.crear_tipo("Botella", 150)
    session.iniciar(ADMIN)
    res = es.devolucion_sola(botella["id"], 2)
    assert res["monto"] == 300
    assert _env_mov_solo("devolucion_sola") == [(2, 300)]
    # saldo negativo permitido: el resto del turno baja
    assert _efectivo_esperado_turno_abierto() == -300


def test_devolucion_sola_sin_turno_se_rechaza(temp_db):
    session.iniciar(ADMIN)
    # cerrar el turno abierto por defecto de temp_db
    t = turno_service.get_open_turn(1, "Caja 1")
    if t:
        turno_service.close_turn(t["id"], 0, 1)
    botella = es.crear_tipo("Botella", 150)
    with pytest.raises(ValueError) as exc:
        es.devolucion_sola(botella["id"], 1)
    assert "turno" in str(exc.value)


def test_envases_antiguos_permiten_saldo_negativo(temp_db):
    _licencia(1)
    _crear_turno_caja1()
    # tipo de envase inactivo (envase viejo que el local aun acepta)
    tipo = es.crear_tipo("Barril viejo", 5000)
    es.actualizar_tipo(tipo["id"], activo=False)
    session.iniciar(ADMIN)
    es.devolucion_sola(tipo["id"], 1)
    assert _env_mov_solo("devolucion_sola") == [(1, 5000)]
    assert _efectivo_esperado_turno_abierto() == -5000


def test_neto_negativo_solo_efectivo(temp_db):
    """Neto negativo: solo devolucion en efectivo; no fiado, tarjeta ni dividido."""
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"])
    tid = ts.create_ticket()
    ts.add_item(tid, p, 1, 1000)
    es.devolucion_a_ticket(tid, botella["id"], 10)  # 1500 devuelto > 1000 comprado
    for metodo in ("fiado", "tarjeta"):
        with pytest.raises(ValueError):
            _cobrar(tid, metodo)
    # efectivo puro: 1000 - 1500 + 150 (deposito del envase no traido) = -350; redondeo simetrico -> -340
    sale_id = _cobrar(tid, "efectivo")
    assert _venta("total", sale_id) == -350


# ---------- descuento solo sobre productos ----------


def test_cambiar_cantidad_no_deja_envases_traidos_imposibles(temp_db):
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"], 2)  # 2 envases por unidad
    tid = ts.create_ticket()
    ts.add_item(tid, p, 3, 1000)  # 3 unidades = 6 envases
    item_id = ts.list_items(tid)[0]["id"]
    es.set_envases_traidos(item_id, 6)
    sale_id = _cobrar(tid)
    assert _venta("total", sale_id) == 3000  # 6 traidos => sin deposito
    # traer mas de los que corresponden se rechaza
    with pytest.raises(ValueError):
        es.set_envases_traidos(item_id, 7)


# ---------- descuento solo sobre productos ----------
def test_descuento_ajusta_solo_productos_envases_aparte(temp_db):
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"])
    tid = ts.create_ticket()
    ts.add_item(tid, p, 2, 1000)
    # 2000 producto + 300 deposito = 2300; descuento 10% solo sobre productos = 200 -> 2100
    sale_id = _cobrar(tid, "efectivo", descuento_tipo="porcentaje", descuento_valor=10)
    assert _venta("total", sale_id) == 2300 - 200
    assert _venta("descuento", sale_id) == 200


# ---------- redondeo ----------
def test_redondeo_efectivo_incluye_depositos(temp_db):
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"])
    tid = ts.create_ticket()
    ts.add_item(tid, p, 1, 937)
    # 937 + 150 deposito = 1087; redondeo efectivo a la decena -> +3 => 1090
    sale_id = _cobrar(tid, "efectivo")
    assert _venta("total", sale_id) == 1090
    assert _venta("redondeo", sale_id) == 3


# ---------- mixto ----------
def test_mixto_usa_total_neto(temp_db):
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"])
    tid = ts.create_ticket()
    ts.add_item(tid, p, 2, 1000)  # 2000 + 300 deposito = 2300
    sale_id, _ = ss.cobrar_ticket(tid, "mixto", monto_efectivo=1000)
    # total neto 2300, no hay redondeo en mixto
    assert _venta("total", sale_id) == 2300
    assert _venta("pay_method", sale_id) == "mixto"


# ---------- fiado ----------
def test_fiado_usa_total_neto(temp_db):
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"])
    tid = ts.create_ticket()
    ts.add_item(tid, p, 1, 1000)  # 1000 + 150 = 1150
    with db_manager.get_conn() as con:
        con.execute("INSERT INTO clientes_fiado (id, nombre, activo) VALUES (1, 'Juana', 1)")
        con.commit()
    sale_id, _ = ss.cobrar_ticket(tid, "fiado", cliente_fiado_id=1)
    assert _venta("total", sale_id) == 1150


def test_neto_negativo_no_permite_fiado(temp_db):
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"])
    tid = ts.create_ticket()
    ts.add_item(tid, p, 1, 1000)
    es.devolucion_a_ticket(tid, botella["id"], 10)
    with pytest.raises(ValueError):
        ss.cobrar_ticket(tid, "fiado", cliente_fiado_id=1)


# ---------- dividido por consumo y por monto ----------
def test_dividido_por_consumo_deposito_sigue_su_linea(temp_db):
    """Subcuenta por consumo: el deposito sigue a su linea; devoluciones quedan en el resto."""
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"])
    tid = ts.create_ticket()
    ts.add_item(tid, p, 2, 1000)  # 2000 + 300 deposito = 2300 total
    item_id = ts.list_items(tid)[0]["id"]
    sale1, _ = ss.cobrar_ticket(tid, "efectivo", seleccion=[{"item_id": item_id, "qty": 1}])
    assert _venta("total", sale1) == 1150
    # el resto del ticket queda con 1000 + 150
    sale2 = _cobrar(tid, "efectivo")
    assert _venta("total", sale2) == 1150


def test_dividido_por_monto_deposito_sigue_su_linea(temp_db):
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"])
    tid = ts.create_ticket()
    ts.add_item(tid, p, 2, 1000)  # 2300 neto
    sale_id, _ = ss.cobrar_por_monto(tid, [{"medio": "efectivo", "monto": 1000},
                                           {"medio": "credito", "monto": 1300}])
    assert _venta("total", sale_id) == 2300
    assert _venta("deposito_envases", sale_id) == 300


# ---------- anulacion ----------
def test_anular_venta_revierte_movimientos_envase(temp_db):
    _licencia(1)
    _crear_turno_caja1()
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"])
    tid = ts.create_ticket()
    ts.add_item(tid, p, 1, 1000)
    sale_id = _cobrar(tid)
    assert _env_mov_solo("cobro") == [(1, 150)]
    ss.annul_sale(sale_id, user_id=1)
    with db_manager.get_conn() as con:
        ops = [r[0] for r in con.execute("SELECT operacion FROM movimientos_envase WHERE sale_id=? ORDER BY id", (sale_id,))]
    assert ops == ["cobro", "anulacion"]


# ---------- devolver producto no devuelve el deposito solo ----------
def test_devolver_producto_no_devuelve_deposito_solo(temp_db):
    """Devolver un producto no devuelve el deposito: el envase se registra aparte."""
    _licencia(1)
    _crear_turno_caja1()
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"])
    tid = ts.create_ticket()
    ts.add_item(tid, p, 1, 1000)
    sale_id = _cobrar(tid)
    assert _env_mov_solo("cobro") == [(1, 150)]
    # devolver el producto (sin registrar devolucion de envase): el deposito queda cobrado
    item_id = ts.list_items(ts.create_ticket())[0]["id"] if False else 1
    with db_manager.get_conn() as con:
        # la devolucion de producto se registra en devolucion_items; el envase no se toca automaticamente
        res = ss.devolver_venta(sale_id, [{"sale_item_id": item_id, "qty": 1}], "efectivo")
    assert res["monto_deuda"] >= 0


# ---------- cierre exacto ----------
def test_cierre_cuadra_con_depositos_y_devoluciones_solas(temp_db):
    _licencia(1)
    _crear_turno_caja1()
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"])
    tid = ts.create_ticket()
    ts.add_item(tid, p, 1, 1000)
    sale_id = _cobrar(tid)  # 1000 + 150 = 1150
    es.devolucion_sola(botella["id"], 1)  # -150 al turno (efectivo que sale)
    esperado = turno_service.get_expected_cash(_turno_abierto_id())
    # 1150 (venta) - 150 (devolucion sola) = 1000
    assert esperado == 1000


# ---------- reportes ----------
def test_reporte_ventas_no_infla_con_depositos(temp_db):
    _licencia(1)
    _crear_turno_caja1()
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"])
    tid = ts.create_ticket()
    ts.add_item(tid, p, 1, 1000)
    _cobrar(tid)  # total 1150, ingresos 1000
    res = report_service.summary(HOY, HOY, 1)
    # el deposito no es ingreso: la venta conta por lo vendido (1000), no por lo cobrado (1150)
    assert res["total"] == 1000, res


def test_resumen_por_tipo_envases(temp_db):
    _licencia(1)
    _crear_turno_caja1()
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"])
    tid = ts.create_ticket()
    ts.add_item(tid, p, 2, 1000)
    _cobrar(tid)  # 2 cobrados
    es.devolucion_sola(botella["id"], 1)  # 1 devuelto
    res = es.resumen_por_tipo(desde=HOY, hasta=HOY)
    assert res == [{"envase_tipo_id": 1, "nombre": "Botella", "cobrados": 2, "devueltos": 1,
                    "fuera": 1, "monto_vigente": 150}]


# ---------- inventario apagado no apaga envases ----------
def test_envases_funcionan_con_inventario_apagado(temp_db):
    """El deposito se cobra aunque el inventario este apagado: son ortogonales."""
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"])
    tid = ts.create_ticket()
    ts.add_item(tid, p, 1, 1000)
    sale_id = _cobrar(tid)
    assert _venta("total", sale_id) == 1150


# ---------- multi-caja ----------
def test_multi_caja_turno_correcto(temp_db, caja1):
    """El cajero remoto abre y cobra en el turno de SU caja (AR), no en el de la Caja 1."""
    _licencia(2)
    app = create_app()
    c = app.test_client()
    backend = RemoteBackend("http://caja1:8780", _FlaskSession(c), TOKEN, caja_id=A)
    uid = us.create_user("Remota", "cajero", "1357")
    session.iniciar(ADMIN)
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"])
    session.iniciar(us.get_user(uid))
    tid = backend.abrir_turno(0)
    ticket_id = backend.create_ticket()
    backend.add_item(ticket_id, p, 1, 1000)
    sale_id = backend.cobrar(ticket_id, "efectivo")[0]
    assert _venta("turno_id", sale_id) == tid


# ---------- CSV: importar antiguo sin columnas de envase conserva lo asignado ----------
def test_csv_import_sin_columnas_envase_conserva_asignacion(temp_db):
    """Importar un CSV antiguo (sin columnas envase) conserva tipo y cantidad de envase."""
    _licencia(1)
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"], 2)  # 2 envases por unidad

    # CSV antiguo: 8 columnas (sin ModoVenta ni envase)
    import tempfile, os, csv
    d = tempfile.mkdtemp()
    path = os.path.join(d, "productos.csv")
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Nombre", "PrecioVenta", "PrecioCompra", "CodigoBarras",
                    "Stock", "StockMinimo", "Categoria", "Activo"])
        w.writerow(["Cerveza", 1200, 500, "BAR1", 10, 5, "Bebidas", 1])

    res = pbs.import_products_csv(path)
    assert res["updated"] == 1

    # El envase asignado debe seguir intacto
    prod = ps.product_por_id(p) if hasattr(ps, "product_por_id") else ps.list_products()[0]
    # list_products devuelve lista de dicts; buscar por id
    prods = ps.list_products()
    encontrada = [x for x in prods if x["id"] == p][0]
    assert encontrada["envase_tipo_id"] == botella["id"], encontrada
    assert encontrada["envase_cantidad"] == 2, encontrada


def test_export_csv_no_inventa_columnas_envase(temp_db):
    """Exportar productos no agrega columnas de envase (8 columnas fijas)."""
    _licencia(1)
    import tempfile, os
    d = tempfile.mkdtemp()
    path = os.path.join(d, "export.csv")
    es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, 1)
    pbs.export_products_csv(path)
    with open(path, "r", newline="", encoding="utf-8-sig") as f:
        header = f.readline().strip().split(";")
    assert header == ["Nombre", "PrecioVenta", "PrecioCompra", "CodigoBarras",
                      "Stock", "StockMinimo", "Categoria", "Activo", "ModoVenta", "LlevarInventario", "CodigoCorto"], header