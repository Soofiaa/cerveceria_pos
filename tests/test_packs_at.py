"""Fase AT: tests de packs y productos compuestos.

Usa fixture `temp_db` para base temporal. Nunca toca ~/MiPOS.
"""

import pytest

from core import config as core_config
from core import db_manager
from core import product_service as ps
from core import sales_service as ss
from core import ticket_service as ts
from core import session as core_session
from core.turno_service import get_open_turn, open_turn
from core.venta_peso import UNIDAD



@pytest.fixture(autouse=True)
def _envases_encendidos(monkeypatch):
    """Estos tests prueban la funcion envases: en produccion parten escondidos
    (envases_enabled=False) y no cobran deposito."""
    from core import config as _cfg
    monkeypatch.setattr(_cfg, "envases_enabled", lambda cfg=None: True)

ADMIN = {"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1}


def _setup_inventario_on(temp_db):
    """Configura admin y entorno con inventario activado."""
    core_session.iniciar(ADMIN)
    t = get_open_turn(1, "Caja 1")
    if not t:
        t = open_turn(1, "Caja 1", 0)
    cfg = core_config.load_config()
    cfg["inventario_enabled"] = True
    core_config.save_config(cfg)


def _producto(name, price, stock=0, costo=0, sale_mode=UNIDAD):
    return ps.create_product(name, price, stock=stock, purchase_price=costo, sale_mode=sale_mode)


def _pack_con_receta(temp_db):
    """Crea el pack 'Picada' y sus componentes con inventario ON."""
    _setup_inventario_on(temp_db)
    queso = _producto("Queso", 2000, stock=20, costo=1200)
    jamon = _producto("Jamón", 1500, stock=12, costo=900)
    pan = _producto("Pan", 500, stock=30, costo=200)
    pack = _producto("Picada", 9000, stock=0, costo=0)
    ps.marcar_pack(pack, True)
    ps.crear_receta_pack(pack, [
        {"componente_id": queso, "qty": 1},
        {"componente_id": jamon, "qty": 1},
        {"componente_id": pan, "qty": 2},
    ])
    return {"pack": pack, "queso": queso, "jamon": jamon, "pan": pan}


def _cobrar_ticket(temp_db, tid):
    core_session.iniciar(ADMIN)
    return ss.cobrar_ticket(tid, "efectivo")[0]


# ---------- receta ----------
def test_admin_crea_y_obtiene_receta_de_pack(temp_db):
    ids = _pack_con_receta(temp_db)
    receta = ps.receta_de_pack(ids["pack"])
    assert len(receta) == 3
    por_id = {c["componente_id"]: c for c in receta}
    assert por_id[ids["queso"]]["qty"] == 1
    assert por_id[ids["pan"]]["qty"] == 2


def test_costo_pack_suma_componentes(temp_db):
    ids = _pack_con_receta(temp_db)
    assert ps.costo_pack(ids["pack"]) == 1200 + 900 + 2 * 200


def test_disponibilidad_pack(temp_db):
    ids = _pack_con_receta(temp_db)
    # Queso 20/1=20, Jamón 12/1=12, Pan 30/2=15 -> minimo 12
    # Jamón es el limitante, aparece en faltantes porque d[0] <= minimo
    disp, faltantes = ps.disponibilidad_pack(ids["pack"])
    assert disp == 12
    assert {f["nombre"] for f in faltantes} == {"Jamón"}


def test_validar_disponibilidad_venta(temp_db):
    ids = _pack_con_receta(temp_db)
    ok, falt = ps.validar_disponibilidad_venta(ids["pack"], 12)
    assert ok is True and falt == []
    ok, falt = ps.validar_disponibilidad_venta(ids["pack"], 13)
    assert ok is False
    assert {f["nombre"] for f in falt} == {"Jamón"}


# ---------- validaciones de receta ----------
def test_no_pack_no_receta(temp_db):
    p = _producto("Cerveza", 1000, stock=10)
    with pytest.raises(ValueError):
        ps.crear_receta_pack(p, [{"componente_id": p, "qty": 1}])


def test_comun_no_es_componente(temp_db):
    ids = _pack_con_receta(temp_db)
    comun = _producto("Producto común", 100, stock=999)
    with pytest.raises(ValueError):
        ps.crear_receta_pack(ids["pack"], [{"componente_id": ids["queso"], "qty": 1},
                                            {"componente_id": comun, "qty": 1}])


# ---------- venta: descuenta componentes ----------
def test_venta_pack_descuenta_componentes_y_snapshot(temp_db):
    ids = _pack_con_receta(temp_db)
    tid = ts.create_ticket()
    ts.add_item(tid, ids["pack"], 2, 9000)
    sale_id = _cobrar_ticket(temp_db, tid)

    with db_manager.get_conn() as con:
        # Componentes descontados: queso 2, jamon 2, pan 4
        assert con.execute("SELECT stock FROM products WHERE id=?", (ids["queso"],)).fetchone()[0] == 18
        assert con.execute("SELECT stock FROM products WHERE id=?", (ids["jamon"],)).fetchone()[0] == 10
        assert con.execute("SELECT stock FROM products WHERE id=?", (ids["pan"],)).fetchone()[0] == 26
        # pack no tiene stock
        assert con.execute("SELECT stock FROM products WHERE id=?", (ids["pack"],)).fetchone()[0] == 0

        # Snapshot en pack_venta_componentes
        rows = con.execute("SELECT componente_id, qty, costo_unitario, line_total FROM pack_venta_componentes "
                           "WHERE sale_item_id IN (SELECT id FROM sale_items WHERE product_id=?)",
                           (ids["pack"],)).fetchall()
        assert len(rows) == 3
        por_comp = {r[0]: r for r in rows}
        assert por_comp[ids["queso"]] == (ids["queso"], 2, 1200, 2400)
        assert por_comp[ids["jamon"]] == (ids["jamon"], 2, 900, 1800)
        assert por_comp[ids["pan"]] == (ids["pan"], 4, 200, 800)


# ---------- anulacion ----------
def test_anular_venta_pack_devuelve_componentes(temp_db):
    ids = _pack_con_receta(temp_db)
    tid = ts.create_ticket()
    ts.add_item(tid, ids["pack"], 2, 9000)
    sale_id = _cobrar_ticket(temp_db, tid)

    # Anulacion: todo vuelve (con inventario ON)
    ss.annul_sale(sale_id, user_id=ADMIN["id"])

    with db_manager.get_conn() as con:
        assert con.execute("SELECT stock FROM products WHERE id=?", (ids["queso"],)).fetchone()[0] == 20
        assert con.execute("SELECT stock FROM products WHERE id=?", (ids["jamon"],)).fetchone()[0] == 12
        assert con.execute("SELECT stock FROM products WHERE id=?", (ids["pan"],)).fetchone()[0] == 30
        # pack no se mueve (no tiene stock propio)
        assert con.execute("SELECT stock FROM products WHERE id=?", (ids["pack"],)).fetchone()[0] == 0
        # Kardex: movimientos de anulacion_venta
        cnt = con.execute("SELECT COUNT(*) FROM movimientos_stock "
                          "WHERE ref_tipo='venta_pack' AND tipo='anulacion_venta'").fetchone()[0]
        assert cnt == 3


# ---------- devolucion parcial ----------
def test_devolucion_parcial_pack_devuelve_proporcion(temp_db):
    ids = _pack_con_receta(temp_db)
    tid = ts.create_ticket()
    ts.add_item(tid, ids["pack"], 2, 9000)
    sale_id = _cobrar_ticket(temp_db, tid)

    # Devuelvo 1 de 2 packs: queso -1, jamon -1, pan -2 (proporcional)
    ss.devolver_venta(sale_id, [{"sale_item_id": 1, "qty": 1, "vuelve_stock": True}], "efectivo",
                      user_id=ADMIN["id"])

    with db_manager.get_conn() as con:
        assert con.execute("SELECT stock FROM products WHERE id=?", (ids["queso"],)).fetchone()[0] == 19
        assert con.execute("SELECT stock FROM products WHERE id=?", (ids["jamon"],)).fetchone()[0] == 11
        assert con.execute("SELECT stock FROM products WHERE id=?", (ids["pan"],)).fetchone()[0] == 28


# ---------- validaciones adicionales de receta ----------
def test_pack_no_puede_ser_componente_de_otro_pack(temp_db):
    """Un pack no puede ser componente de otro pack."""
    _setup_inventario_on(temp_db)
    pan = _producto("Pan", 500, stock=30, costo=200)
    pack1 = _producto("Pack1", 3000)
    ps.marcar_pack(pack1, True)
    pack2 = _producto("Pack2", 9000)
    ps.marcar_pack(pack2, True)
    # Intento agregar pack2 como componente de pack1
    with pytest.raises(ValueError) as exc:
        ps.crear_receta_pack(pack1, [{"componente_id": pack2, "qty": 1}])
    assert "packs dentro de packs" in str(exc.value).lower()


def test_componente_no_puede_ser_elligible_mismo_pack(temp_db):
    """Un pack no puede contenerse a sí mismo."""
    _setup_inventario_on(temp_db)
    pack = _producto("Pack", 5000)
    ps.marcar_pack(pack, True)
    with pytest.raises(ValueError) as exc:
        ps.crear_receta_pack(pack, [{"componente_id": pack, "qty": 1}])
    assert "sí mismo" in str(exc.value).lower()


def test_cantidad_minima_en_receta(temp_db):
    """La cantidad de cada componente debe ser al menos 1."""
    ids = _pack_con_receta(temp_db)
    with pytest.raises(ValueError) as exc:
        ps.crear_receta_pack(ids["pack"], [{"componente_id": ids["queso"], "qty": 0}])
    assert "mínimo 1" in str(exc.value).lower() or "al menos 1" in str(exc.value).lower()


# ---------- componente por peso ----------
def test_pack_con_componente_por_peso(temp_db):
    """Un pack puede tener componentes vendidos por peso."""
    _setup_inventario_on(temp_db)
    # Carne por peso: 1 kg = $2000, stock en gramos = 5000
    carne = _producto("Carne", 2000, stock=5000, costo=800, sale_mode="peso")
    pan = _producto("Pan", 500, stock=30, costo=200)
    pack = _producto("Sandwich", 5000, stock=0)
    ps.marcar_pack(pack, True)
    ps.crear_receta_pack(pack, [
        {"componente_id": carne, "qty": 1000},  # 1 kg de carne
        {"componente_id": pan, "qty": 2},
    ])
    # Disponibilidad: carne 5000/1000=5, pan 30/2=15 -> minimo 5.
    # Carne es el limitante y aparece en faltantes (d[0] <= minimo).
    disp, faltantes = ps.disponibilidad_pack(pack)
    assert disp == 5
    assert {f["nombre"] for f in faltantes} == {"Carne"}


def test_pack_con_componente_por_peso_ya_ventas(temp_db):
    """Componente por peso se descuenta en gramos al vender pack."""
    _setup_inventario_on(temp_db)
    carne = _producto("Carne", 2000, stock=5000, costo=800, sale_mode="peso")
    pan = _producto("Pan", 500, stock=30, costo=200)
    pack = _producto("Sandwich", 5000)
    ps.marcar_pack(pack, True)
    ps.crear_receta_pack(pack, [
        {"componente_id": carne, "qty": 1000},  # 1 kg = 1000 gramos
        {"componente_id": pan, "qty": 2},
    ])
    tid = ts.create_ticket()
    ts.add_item(tid, pack, 2, 5000)  # Vendo 2 sandwiches
    sale_id = _cobrar_ticket(temp_db, tid)

    with db_manager.get_conn() as con:
        # Carne: 5000 - 2*1000 = 3000 gramos
        assert con.execute("SELECT stock FROM products WHERE id=?", (carne,)).fetchone()[0] == 3000
        # Pan: 30 - 2*2 = 26
        assert con.execute("SELECT stock FROM products WHERE id=?", (pan,)).fetchone()[0] == 26


# ---------- kardex y ganancia ----------
def test_venta_pack_genera_kardex_y_ganancia(temp_db):
    """La venta de pack registra ganancia correcta calculada del costo de componentes."""
    ids = _pack_con_receta(temp_db)
    # Costo pack = 1200 + 900 + 2*200 = 2500
    # Precio venta = 9000 -> ganancia = 9000 - 2500 = 6500 por pack
    tid = ts.create_ticket()
    ts.add_item(tid, ids["pack"], 3, 9000)  # 3 packs
    sale_id = _cobrar_ticket(temp_db, tid)

    with db_manager.get_conn() as con:
        item = con.execute("SELECT gain_per_unit FROM sale_items WHERE sale_id=? ORDER BY id",
                          (sale_id,)).fetchone()
        assert item[0] == 6500  # Ganancia por unidad = 6500


def test_cambio_receta_despues_venta_no_reescribe_ventas_viejas(temp_db):
    """Cambiar receta después de vender no reescribe ventas pasadas.
    La reversión usa el snapshot de componentes vendidos."""
    ids = _pack_con_receta(temp_db)
    tid = ts.create_ticket()
    ts.add_item(tid, ids["pack"], 1, 9000)
    sale_id = _cobrar_ticket(temp_db, tid)

    # Ahora agrego pan adicional a la receta
    pan_extra = _producto("Pan extra", 400, stock=100, costo=200)
    ps.crear_receta_pack(ids["pack"], [
        {"componente_id": ids["queso"], "qty": 1},
        {"componente_id": ids["jamon"], "qty": 1},
        {"componente_id": ids["pan"], "qty": 2},
        {"componente_id": pan_extra, "qty": 1},  # Nuevo componente
    ])

    # Anular la venta: debe devolver SOLO los componentes originales (no el pan_extra)
    ss.annul_sale(sale_id, user_id=ADMIN["id"])
    with db_manager.get_conn() as con:
        # Queso y jamon vuelven a 20, 12
        assert con.execute("SELECT stock FROM products WHERE id=?", (ids["queso"],)).fetchone()[0] == 20
        assert con.execute("SELECT stock FROM products WHERE id=?", (ids["jamon"],)).fetchone()[0] == 12
        # Pan vuelve a 30 (2 unidades vendidas)
        assert con.execute("SELECT stock FROM products WHERE id=?", (ids["pan"],)).fetchone()[0] == 30
        # Pan extra no se movió
        assert con.execute("SELECT stock FROM products WHERE id=?", (pan_extra,)).fetchone()[0] == 100


# ---------- inventario apagado ----------
def test_pack_con_inventario_apagado(temp_db):
    """Con inventario apagado, el pack se vende sin descuento de componentes."""
    core_session.iniciar(ADMIN)
    cfg = core_config.load_config()
    cfg["inventario_enabled"] = False
    core_config.save_config(cfg)

    queso = _producto("Queso", 2000, stock=0, costo=1200)
    jamon = _producto("Jamón", 1500, stock=0, costo=900)
    pan = _producto("Pan", 500, stock=0, costo=200)
    pack = _producto("Picada", 9000)
    ps.marcar_pack(pack, True)
    ps.crear_receta_pack(pack, [
        {"componente_id": queso, "qty": 1},
        {"componente_id": jamon, "qty": 1},
        {"componente_id": pan, "qty": 2},
    ])

    tid = ts.create_ticket()
    ts.add_item(tid, pack, 1, 9000)
    sale_id = _cobrar_ticket(temp_db, tid)

    with db_manager.get_conn() as con:
        # Stock no cambió (inventario apagado: queda en 0)
        assert con.execute("SELECT stock FROM products WHERE id=?", (queso,)).fetchone()[0] == 0
        assert con.execute("SELECT stock FROM products WHERE id=?", (jamon,)).fetchone()[0] == 0
        assert con.execute("SELECT stock FROM products WHERE id=?", (pan,)).fetchone()[0] == 0
        # Sale items sí se crea
        item = con.execute("SELECT * FROM sale_items WHERE sale_id=? ORDER BY id", (sale_id,)).fetchone()
        assert item is not None


# ---------- venta: aviso de componente faltante ----------
def test_venta_pack_avisa_cuando_componente_falta(temp_db):
    """Al cobrar, el aviso indica qué componente falta."""
    ids = _pack_con_receta(temp_db)  # Jamón: stock=12
    with db_manager.get_conn() as con:
        # Consumimos jamón para quedar en 0
        con.execute("UPDATE products SET stock=0 WHERE id=?", (ids["jamon"],))
        con.commit()

    tid = ts.create_ticket()
    ts.add_item(tid, ids["pack"], 5, 9000)  # Intentamos vender 5 packs (necesita 5 jamones)
    # Necesita 5 jamones pero stock=0
    sale_id, warnings = ss.cobrar_ticket(tid, "efectivo")

    assert len(warnings) == 1
    assert "Jamón" in warnings[0]["faltantes"][0]["nombre"]


# ---------- marca-packs ----------
def test_marcar_pack_y_quitar(temp_db):
    """Marcar/desmarcar un producto como pack."""
    _setup_inventario_on(temp_db)
    pack = _producto("Pack Test", 5000)
    assert ps.es_pack(pack) is False
    ps.marcar_pack(pack, True)
    assert ps.es_pack(pack) is True
    ps.marcar_pack(pack, False)
    assert ps.es_pack(pack) is False


def test_quitar_receta_pack(temp_db):
    """Se puede eliminar la receta de un pack sin eliminar el producto."""
    ids = _pack_con_receta(temp_db)
    ps.quitar_receta_pack(ids["pack"])
    receta = ps.receta_de_pack(ids["pack"])
    assert receta == []
    # El pack sigue siendo pack
    assert ps.es_pack(ids["pack"]) is True


# ---------- permisos: cajero y solo lectura ----------
def _cajero():
    from core import user_service as us
    return us.get_user(us.create_user("Cajero", "cajero", "1111"))


def test_cajero_no_crea_receta(temp_db):
    """El cajero puede ver la receta pero no crearla ni modificarla."""
    ids = _pack_con_receta(temp_db)
    core_session.iniciar(_cajero())
    # Ver la receta sí puede
    assert len(ps.receta_de_pack(ids["pack"])) == 3
    # Crear receta no
    with pytest.raises(core_session.SinPermisoError):
        ps.crear_receta_pack(ids["pack"], [{"componente_id": ids["queso"], "qty": 5}])
    with pytest.raises(core_session.SinPermisoError):
        ps.marcar_pack(ids["pack"], False)
    with pytest.raises(core_session.SinPermisoError):
        ps.quitar_receta_pack(ids["pack"])


def test_solo_lectura_bloquea_escritura_de_receta(temp_db):
    """En solo lectura no se puede cambiar la receta, pero sí verla."""
    from core import licencia
    ids = _pack_con_receta(temp_db)
    licencia.set_modo("solo_lectura")
    try:
        assert len(ps.receta_de_pack(ids["pack"])) == 3  # leer sí
        with pytest.raises(licencia.SoloLecturaError):
            ps.crear_receta_pack(ids["pack"], [{"componente_id": ids["queso"], "qty": 5}])
        with pytest.raises(licencia.SoloLecturaError):
            ps.marcar_pack(ids["pack"], False)
    finally:
        licencia.set_modo("normal")


# ---------- envase propio del pack ----------
def test_pack_cobra_su_envase_y_no_el_de_sus_componentes(temp_db):
    """El pack lleva su propio envase; el envase de un componente no se cobra."""
    from core import envase_service as es
    _setup_inventario_on(temp_db)
    caja = es.crear_tipo("Caja regalo", 300)
    botella = es.crear_tipo("Botella", 150)
    cerveza = _producto("Cerveza", 1500, stock=24, costo=700)
    es.asignar_envase_a_producto(cerveza, botella["id"])  # la cerveza sola si cobra botella
    pack = _producto("Six pack", 8000)
    ps.marcar_pack(pack, True)
    ps.crear_receta_pack(pack, [{"componente_id": cerveza, "qty": 6}])
    es.asignar_envase_a_producto(pack, caja["id"])
    tid = ts.create_ticket()
    ts.add_item(tid, pack, 1, 8000)
    sale_id = _cobrar_ticket(temp_db, tid)
    with db_manager.get_conn() as con:
        total, dep = con.execute("SELECT total, deposito_envases FROM sales WHERE id=?", (sale_id,)).fetchone()
        env = con.execute("SELECT envase_tipo_id, envases_cobrados FROM sale_items WHERE sale_id=?",
                          (sale_id,)).fetchall()
    assert (total, dep) == (8300, 300)  # 8000 + una caja; las 6 botellas no
    assert env == [(caja["id"], 1)]
    assert ps.get_product(cerveza)["stock"] == 18


# ---------- validaciones de marca ----------
def test_comun_y_componente_no_pueden_ser_pack(temp_db):
    ids = _pack_con_receta(temp_db)
    comun = ps.find_product_by_exact_code_or_name("Producto común")["id"]
    with pytest.raises(ValueError, match="común"):
        ps.marcar_pack(comun, True)
    with pytest.raises(ValueError, match="componente"):
        ps.marcar_pack(ids["queso"], True)
    ps.marcar_pack(ids["pack"], False)  # desmarcar borra la receta
    assert ps.receta_de_pack(ids["pack"]) == []


def test_receta_rechaza_entradas_invalidas(temp_db):
    ids = _pack_con_receta(temp_db)
    for malo in ([], [{"componente_id": ids["queso"], "qty": "2"}],
                 [{"componente_id": ids["queso"], "qty": 1}, {"componente_id": ids["queso"], "qty": 1}],
                 [{"componente_id": 9999, "qty": 1}], ["x"]):
        with pytest.raises(ValueError):
            ps.crear_receta_pack(ids["pack"], malo)
    assert len(ps.receta_de_pack(ids["pack"])) == 3  # la receta anterior queda intacta


# ---------- costo y ganancia con componente por peso ----------
def test_costo_con_componente_por_peso_usa_precio_por_kilo(temp_db):
    _setup_inventario_on(temp_db)
    queso = _producto("Queso kg", 10000, stock=5000, costo=6000, sale_mode="peso")  # $6.000/kg
    pan = _producto("Pan", 500, stock=30, costo=200)
    pack = _producto("Tabla", 5000)
    ps.marcar_pack(pack, True)
    ps.crear_receta_pack(pack, [{"componente_id": queso, "qty": 250}, {"componente_id": pan, "qty": 2}])
    assert ps.costo_pack(pack) == 1500 + 400  # 250 g a $6.000/kg + 2 panes
    tid = ts.create_ticket()
    ts.add_item(tid, pack, 2, 5000)
    sale_id = _cobrar_ticket(temp_db, tid)
    with db_manager.get_conn() as con:
        assert con.execute("SELECT gain_per_unit FROM sale_items WHERE sale_id=?", (sale_id,)).fetchone()[0] == 3100
        snap = dict(con.execute("SELECT componente_id, line_total FROM pack_venta_componentes").fetchall())
    assert snap == {queso: 3000, pan: 800}
    assert ps.get_product(queso)["stock"] == 4500


# ---------- kardex ----------
def test_kardex_de_componente_muestra_venta_pack(temp_db):
    from core import compras_service as cs
    ids = _pack_con_receta(temp_db)
    tid = ts.create_ticket()
    ts.add_item(tid, ids["pack"], 3, 9000)
    sale_id = _cobrar_ticket(temp_db, tid)
    movs = cs.kardex(ids["pan"])["movimientos"]
    venta = [m for m in movs if m["ref_tipo"] == "venta_pack"]
    assert len(venta) == 1 and venta[0]["qty"] == -6 and venta[0]["ref_id"] == sale_id and venta[0]["saldo"] == 24


# ---------- reportes: sin doble conteo ----------
def test_reporte_no_cuenta_doble_y_devolucion_cierra_exacto(temp_db):
    from core import report_service as rs
    from core.time_utils import now_local_str
    ids = _pack_con_receta(temp_db)
    tid = ts.create_ticket()
    ts.add_item(tid, ids["pack"], 3, 9000)
    sale_id = _cobrar_ticket(temp_db, tid)
    hoy = now_local_str()[:10]
    r = rs.summary(hoy, hoy)
    assert (r["total"], r["profit"]) == (27000, 3 * 6500)  # solo la linea del pack, no sus componentes
    item = ts_item = None
    with db_manager.get_conn() as con:
        item = con.execute("SELECT id FROM sale_items WHERE sale_id=?", (sale_id,)).fetchone()[0]
    for _ in range(3):  # devolucion parcial de a uno: el stock vuelve exacto desde el snapshot
        ss.devolver_venta(sale_id, [{"sale_item_id": item, "qty": 1}], "efectivo", user_id=ADMIN["id"])
    assert [ps.get_product(ids[k])["stock"] for k in ("queso", "jamon", "pan")] == [20, 12, 30]
    r = rs.summary(hoy, hoy)
    assert (r["total"], r["profit"]) == (0, 0)


# ---------- inventario apagado: anular y devolver no mueven stock ----------
def test_inventario_apagado_anular_no_mueve_componentes(temp_db):
    ids = _pack_con_receta(temp_db)
    cfg = core_config.load_config()
    cfg["inventario_enabled"] = False
    core_config.save_config(cfg)
    tid = ts.create_ticket()
    ts.add_item(tid, ids["pack"], 2, 9000)
    sale_id = _cobrar_ticket(temp_db, tid)
    ss.annul_sale(sale_id, user_id=ADMIN["id"])
    assert [ps.get_product(ids[k])["stock"] for k in ("queso", "jamon", "pan")] == [20, 12, 30]
    with db_manager.get_conn() as con:
        assert con.execute("SELECT COUNT(*) FROM movimientos_stock WHERE ref_tipo='venta_pack'").fetchone()[0] == 0


# ---------- compras y ajustes: solo componentes ----------
def test_compra_y_ajuste_rechazan_pack(temp_db):
    from core import compras_service as cs
    ids = _pack_con_receta(temp_db)
    with pytest.raises(ValueError, match="pack"):
        cs.registrar_compra([{"product_id": ids["pack"], "qty": 5, "costo_unitario": 100}])
    with pytest.raises(ValueError, match="pack"):
        cs.ajustar_stock(ids["pack"], 5, "conteo")
    ps.update_product(ids["pack"], stock=50)  # la edicion tampoco le da stock propio
    assert ps.get_product(ids["pack"])["stock"] == 0
    cs.registrar_compra([{"product_id": ids["queso"], "qty": 5, "costo_unitario": 1200}])
    assert ps.get_product(ids["queso"])["stock"] == 25


# ---------- CSV ----------
def test_csv_viejo_conserva_receta_y_export_sin_columnas_nuevas(temp_db, tmp_path):
    import csv
    from core import product_backup_service as pbs
    ids = _pack_con_receta(temp_db)
    out = tmp_path / "prod.csv"
    pbs.export_products_csv(str(out))
    with open(out, encoding="utf-8-sig") as f:
        header = next(csv.reader(f, delimiter=";"))
    assert header == ["Nombre", "PrecioVenta", "PrecioCompra", "CodigoBarras", "Stock", "StockMinimo",
                      "Categoria", "Activo", "ModoVenta", "LlevarInventario", "CodigoCorto"]
    viejo = tmp_path / "viejo.csv"
    viejo.write_text("Nombre;PrecioVenta;PrecioCompra;CodigoBarras;Stock;StockMinimo;Categoria;Activo\n"
                     "Picada;9500;0;;40;0;;1\n", encoding="utf-8")
    pbs.import_products_csv(str(viejo))
    p = ps.get_product(ids["pack"])
    assert (p["sale_price"], p["es_pack"], p["stock"]) == (9500, True, 0)
    assert len(ps.receta_de_pack(ids["pack"])) == 3


# ---------- descuento y division de cuenta ----------
def test_pack_con_descuento_y_cuenta_dividida(temp_db):
    from core import report_service as rs
    from core.time_utils import now_local_str
    ids = _pack_con_receta(temp_db)
    jugo = _producto("Jugo", 1000, stock=10, costo=400)
    tid = ts.create_ticket()
    ts.add_item(tid, ids["pack"], 2, 9000)
    ts.add_item(tid, jugo, 1, 1000)
    items = {i["product_id"]: i["id"] for i in ts.list_items(tid)}
    # Subcuenta: un pack con 10 % de descuento.
    s1, _ = ss.cobrar_ticket(tid, "efectivo", descuento_tipo="porcentaje", descuento_valor=10,
                             seleccion=[{"item_id": items[ids["pack"]], "qty": 1}])
    s2, _ = ss.cobrar_ticket(tid, "debito")  # el resto: un pack + jugo
    with db_manager.get_conn() as con:
        t1 = con.execute("SELECT total FROM sales WHERE id=?", (s1,)).fetchone()[0]
        t2 = con.execute("SELECT total FROM sales WHERE id=?", (s2,)).fetchone()[0]
        snaps = con.execute("SELECT si.sale_id, SUM(pv.qty) FROM pack_venta_componentes pv "
                            "JOIN sale_items si ON si.id = pv.sale_item_id GROUP BY si.sale_id").fetchall()
    assert (t1, t2) == (8100, 10000)
    assert dict(snaps) == {s1: 4, s2: 4}  # cada subcuenta descuenta su pack: 1 queso + 1 jamon + 2 panes
    assert [ps.get_product(ids[k])["stock"] for k in ("queso", "jamon", "pan")] == [18, 10, 26]
    hoy = now_local_str()[:10]
    r = rs.summary(hoy, hoy)
    assert r["total"] == 18100 and r["profit"] == 2 * 6500 - 900 + 600


# ---------- migracion desde esquema 4 ----------
def test_migracion_desde_base_v4(tmp_path):
    p = str(tmp_path / "v4.db")
    with db_manager.usar_base(p):
        db_manager.migrar()
        with db_manager.get_conn() as con:
            con.execute("DROP TABLE pack_venta_componentes")
            con.execute("DROP TABLE pack_componentes")
            con.execute("ALTER TABLE products DROP COLUMN es_pack")
            con.execute("PRAGMA user_version = 4")
            con.commit()
        db_manager.migrar()
        db_manager.migrar()  # idempotente
        with db_manager.get_conn() as con:
            assert con.execute("PRAGMA user_version").fetchone()[0] == db_manager.SCHEMA_VERSION == 18
            con.execute("SELECT es_pack FROM products").fetchall()
            con.execute("SELECT pack_id, componente_id, cantidad FROM pack_componentes").fetchall()
            con.execute("SELECT sale_item_id, componente_id, qty, costo_unitario, line_total, sale_mode "
                        "FROM pack_venta_componentes").fetchall()


# ---------- Remota: todo por la API de la Caja 1 ----------
API_TOKEN = "clave-packs-at"


@pytest.fixture
def remota(temp_db, tmp_path, monkeypatch):
    from flet_app import api_server
    from flet_app.backend import RemoteBackend
    from tests.test_modo_cliente import Caja1Session
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setattr(core_config, "USER_DATA_DIR", str(tmp_path / "caja2"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=API_TOKEN, inventario_enabled=True))
    return RemoteBackend("http://caja1:8780", Caja1Session(api_server.create_app().test_client()), API_TOKEN)


def test_remota_receta_disponibilidad_y_venta_por_api(remota):
    from flet_app.api_client import ApiError
    queso = _producto("Queso", 2000, stock=20, costo=1200)
    pan = _producto("Pan", 500, stock=30, costo=200)
    pack = _producto("Picada", 9000)
    remota.marcar_pack(pack, True)
    remota.set_receta_pack(pack, [{"componente_id": queso, "qty": 1}, {"componente_id": pan, "qty": 2}])
    assert [c["qty"] for c in remota.get_receta_pack(pack)] == [1, 2]
    assert remota.disponibilidad_pack(pack)["disponibilidad"] == 15
    with pytest.raises(ApiError) as exc:
        remota.set_receta_pack(pack, [{"componente_id": pack, "qty": 1}])
    assert exc.value.status in (400, 409)
    tid = remota.create_ticket("Caja 2")
    remota.add_item(tid, pack, 2, 1)  # el precio lo fija la Caja 1
    sale_id, warnings = remota.cobrar(tid, "efectivo")
    assert warnings == []
    assert (ps.get_product(queso)["stock"], ps.get_product(pan)["stock"]) == (18, 26)
    remota.annul_sale(sale_id)
    assert (ps.get_product(queso)["stock"], ps.get_product(pan)["stock"]) == (20, 30)


def test_remota_cajero_no_edita_receta_y_solo_lectura_403(remota):
    from core import licencia
    from flet_app.api_client import ApiError
    ids = {"queso": _producto("Queso", 2000, stock=5), "pack": _producto("Picada", 9000)}
    ps.marcar_pack(ids["pack"], True)
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(ApiError) as exc:
        remota.set_receta_pack(ids["pack"], [{"componente_id": ids["queso"], "qty": 1}])
    assert exc.value.status == 403
    assert remota.disponibilidad_pack(ids["pack"])["disponibilidad"] == 0  # ver si se puede
    licencia.set_modo("normal")
    core_session.iniciar(_cajero())
    for llamada in (lambda: remota.set_receta_pack(ids["pack"], [{"componente_id": ids["queso"], "qty": 1}]),
                    lambda: remota.marcar_pack(ids["pack"], False),
                    lambda: remota.quitar_receta_pack(ids["pack"])):
        with pytest.raises(ApiError) as exc:
            llamada()
        assert exc.value.status == 403
    assert remota.get_receta_pack(ids["pack"]) == []
    assert ps.es_pack(ids["pack"]) is True


# ---------- POS: busqueda, codigo de barras y aviso ----------
def test_pos_encuentra_pack_por_codigo_y_aviso_nombra_componente(temp_db):
    from flet_app import main as pos_main
    ids = _pack_con_receta(temp_db)
    ps.update_product(ids["pack"], barcode="7800001")
    kind, prod = pos_main.find_product("7800001")
    assert kind == "one" and prod["id"] == ids["pack"] and prod["es_pack"] is True
    kind, prod = pos_main.find_product("Picada")
    assert kind == "one" and prod["id"] == ids["pack"]
    assert pos_main.low_stock_remaining(prod, [{"product_id": prod["id"], "qty": 1}]) is None
    with db_manager.get_conn() as con:
        con.execute("UPDATE products SET stock=1 WHERE id=?", (ids["jamon"],))
        con.commit()
    tid = ts.create_ticket()
    ts.add_item(tid, ids["pack"], 2, 9000)
    w = ss.stock_warnings_for_ticket(tid)
    assert len(w) == 1
    assert pos_main.warning_detail(w[0]) == "Picada: falta Jamón (hay 1, necesita 2)"


# ---------- UI Productos (pagina falsa) ----------
def _ui():
    import asyncio
    import flet as ft
    from flet_app.productos_view import ProductosView
    from tests.test_flet_productos import FakePage
    page = FakePage()
    return asyncio, ft, page, ProductosView(page)


def _dlg(page, ft):
    return [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open][-1]


def test_ui_admin_crea_pack_con_componentes(temp_db):
    asyncio, ft, page, view = _ui()
    _setup_inventario_on(temp_db)
    queso = _producto("Queso", 2000, stock=20, costo=1200)
    pan = _producto("Pan", 500, stock=30, costo=200)
    asyncio.run(view._open_dialog())
    dlg = _dlg(page, ft)
    f = dlg.content.controls
    pack_box, add_btn, editor, err = f[-4:]
    assert pack_box.visible and not add_btn.visible and add_btn.height == 48
    f[0].value, f[2].value = "Picada", "$9.000"
    switch = pack_box.controls[0]
    switch.value = True
    switch.on_change(None)
    assert add_btn.visible and not f[5].visible  # sin stock propio
    add_btn.on_click(None)
    add_btn.on_click(None)
    (c1, q1, b1), (c2, q2, b2) = [fila.controls[1].controls for fila in editor.controls]
    assert b1.width == b1.height == 48
    keys = [o.key for o in c1.options]
    assert str(queso) in keys and str(pan) in keys
    assert not any(o.text == "Producto común" for o in c1.options)
    c1.value, q1.value = str(queso), "1"
    c2.value, q2.value = str(pan), "0"
    dlg.actions[0].on_click(None)
    assert "mayor que 0" in err.value  # no se guardo nada
    assert ps.find_product_by_exact_code_or_name("Picada") is None
    q2.value = "2"
    dlg.actions[0].on_click(None)
    p = ps.find_product_by_exact_code_or_name("Picada")
    assert p["es_pack"] and [(c["componente_id"], c["qty"]) for c in ps.receta_de_pack(p["id"])] == [(queso, 1), (pan, 2)]
    # La tabla muestra la receta y cuanto alcanza (ultima columna fija: Pack).
    view.load_data()
    row = next(r for r in view.table.rows if r.cells[0].content.value == "Picada")
    textos = [t.value for t in row.cells[10].content.controls]
    assert textos == ["Pack", "Queso × 1, Pan × 2", "Alcanza para 15"]
    # Al editar, el editor trae la receta y el pack no se ofrece como su propio componente.
    asyncio.run(view._open_dialog(p["id"]))
    editor = _dlg(page, ft).content.controls[-2]
    assert len(editor.controls) == 2
    assert str(p["id"]) not in [o.key for o in editor.controls[0].controls[1].controls[0].options]


def test_ui_cajero_y_solo_lectura_ven_pero_no_editan(temp_db):
    from core import licencia
    asyncio, ft, page, view = _ui()
    ids = _pack_con_receta(temp_db)
    core_session.iniciar(_cajero())
    view.set_read_only(True)  # asi la deja paint_session para el cajero
    view.load_data()
    row = next(r for r in view.table.rows if r.cells[0].content.value == "Picada")
    assert [t.value for t in row.cells[10].content.controls][0] == "Pack"
    editar = [c for c in row.cells[8].content.controls if c.content == "Editar"][0]
    assert editar.disabled
    asyncio.run(view._open_dialog(ids["pack"]))
    assert not [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open
                and c.title.value == "Editar producto"]
    core_session.iniciar(ADMIN)
    licencia.set_modo(licencia.SOLO_LECTURA)
    view.set_read_only(True)
    view.load_data()
    row = next(r for r in view.table.rows if r.cells[0].content.value == "Picada")
    assert "Alcanza para 12" in [t.value for t in row.cells[10].content.controls]
