"""QA 0.2.2 Fase B (plata): puntos 3, 4, 5, 8, 9 y anti-doble-clic.

3. Anular fiada con abonos: reembolso del exceso en el turno actual segun
   el medio de cada abono; saldo nunca negativo, nada de plata huerfana.
4. Un solo turno abierto por caja: cambiar de usuario lo hereda.
5. Anular efectivo de turno cerrado: salida en el turno actual con causa
   visible; sin turno abierto se bloquea con mensaje.
8. Pack: receta validada antes de crear; pack sin receta no se vende.
9. Envases escondidos: asignacion vieja no cobra deposito ni reaparece la
   columna; datos preservados.
"""

import asyncio

import flet as ft
import pytest

from core import caja_service as cj
from core import config as core_config
from core import db_manager, envase_service as es, session, turno_service
from core import fiado_service as fs
from core import product_service as ps
from core import sales_service as ss
from core import ticket_service as ts
from core import user_service as us
from flet_app.backend import LocalBackend
from flet_app.theme import get_theme
from tests.test_flet_productos import FakePage

ADMIN = {"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1}


def _turno(uid=1):
    return turno_service.get_open_turn(uid, "Caja 1")["id"]


def _venta(precio=10000, metodo="efectivo", qty=1, **kw):
    pid = ps.create_product(f"P{precio}-{metodo}-{qty}", precio, stock=100)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, qty, precio)
    sale_id, _ = ss.cobrar_ticket(tid, pay_method=metodo, **kw)
    return sale_id, pid


def _movimientos(turno_id):
    return cj.list_turno(turno_id)


# ---------- 3: anular fiada con abonos ----------

def test_anular_fiada_con_abonos_reembolsa_exceso_segun_medio(temp_db):
    cid = fs.create_cliente("Juana")
    sale_id, _ = _venta(10000, "fiado", cliente_fiado_id=cid)
    fs.registrar_abono(cid, 2500, "efectivo")
    fs.registrar_abono(cid, 1500, "tarjeta")
    assert fs.get_cliente(cid)["saldo"] == 6000
    turno = _turno()
    esperado_antes = turno_service.get_expected_cash(turno)  # fondo 0 + abono efectivo 2500

    venta = ss.annul_sale(sale_id)

    assert venta["status"] == "anulada"
    assert sorted((r["medio"], r["monto"]) for r in venta["reembolsos"]) == \
        [("efectivo", 2500), ("tarjeta", 1500)]
    assert fs.get_cliente(cid)["saldo"] == 0  # nunca negativo
    movs = _movimientos(turno)
    assert sorted((m["medio"], m["monto"], m["tipo"]) for m in movs) == \
        [("efectivo", 2500, "salida"), ("tarjeta", 1500, "salida")]
    assert all(f"venta #{sale_id}" in m["motivo"] for m in movs)  # causa visible
    # El efectivo esperado baja por la salida en efectivo; la tarjeta del turno
    # baja por el reembolso en tarjeta. Nada queda huerfano.
    assert turno_service.get_expected_cash(turno) == esperado_antes - 2500 == 0
    assert turno_service.get_card_total(turno) == -1500
    h = fs.historial(cid)
    assert sorted((r["medio"], r["monto"]) for r in h["reembolsos"]) == \
        [("efectivo", 2500), ("tarjeta", 1500)]
    # El reembolso no se puede anular a mano: la plata ya se devolvio.
    with pytest.raises(ValueError, match="reembolso de una anulación"):
        cj.anular_movimiento(movs[0]["id"])


def test_anular_fiada_con_otra_deuda_no_reembolsa(temp_db):
    cid = fs.create_cliente("Pedro")
    s1, _ = _venta(10000, "fiado", cliente_fiado_id=cid)
    _venta(10000, "fiado", cliente_fiado_id=cid)
    fs.registrar_abono(cid, 4000, "efectivo")
    venta = ss.annul_sale(s1)
    assert venta["reembolsos"] == []  # el abono cubre la otra deuda
    assert fs.get_cliente(cid)["saldo"] == 6000
    assert _movimientos(_turno()) == []


def test_anular_fiada_con_abonos_sin_turno_bloquea_con_mensaje(temp_db):
    cid = fs.create_cliente("Ana")
    sale_id, _ = _venta(10000, "fiado", cliente_fiado_id=cid)
    fs.registrar_abono(cid, 4000, "tarjeta")
    turno_service.close_turn(_turno(), 0, 1)
    with pytest.raises(ValueError, match="Abre un turno"):
        ss.annul_sale(sale_id)
    assert fs.get_cliente(cid)["saldo"] == 6000  # no se anulo nada
    turno_service.open_turn(1, "Caja 1", 0)
    ss.annul_sale(sale_id)
    assert fs.get_cliente(cid)["saldo"] == 0


# ---------- 4: un solo turno por caja ----------

def test_cambiar_de_usuario_hereda_el_turno_de_la_caja(temp_db):
    turno_admin = _turno()  # abierto por el admin (conftest, fondo 0)
    cajero = us.create_user("Caje", "cajero", "1357")
    pid = ps.create_product("Pan", 1000, stock=10)
    # No pide fondo ni abre otro: ve el mismo turno.
    assert turno_service.get_open_turn(cajero, "Caja 1")["id"] == turno_admin
    assert LocalBackend().turno_actual() is not None
    session.iniciar({"id": cajero, "nombre": "Caje", "rol": "cajero", "activo": 1})
    assert LocalBackend().turno_actual()["id"] == turno_admin
    with pytest.raises(ValueError, match="ya tiene un turno abierto"):
        turno_service.open_turn(cajero, "Caja 1", 5000)
    # Vende en el turno heredado, pero la venta queda a su nombre.
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 1, 1000)
    sale_id, _ = ss.cobrar_ticket(tid, pay_method="efectivo")
    with db_manager.get_conn() as con:
        user_id, turno_id = con.execute("SELECT user_id, turno_id FROM sales WHERE id=?",
                                        (sale_id,)).fetchone()
        abiertos = con.execute("SELECT COUNT(*) FROM turnos WHERE caja='Caja 1' AND caja_id IS NULL "
                               "AND cerrado_en IS NULL").fetchone()[0]
    assert (user_id, turno_id, abiertos) == (cajero, turno_admin, 1)
    # Y puede cerrar el turno de la caja; queda quien lo cerro.
    res = turno_service.cerrar_turno_propio(cajero, 1000, "Caja 1")
    assert res["diferencia"] == 0
    session.iniciar(ADMIN)
    assert turno_service.detalle_turno(turno_admin)["cerrado_por"] == "Caje"


# ---------- 5: anular venta de turno cerrado ----------

def test_anular_efectivo_de_turno_cerrado_sale_del_turno_actual(temp_db):
    viejo = _turno()
    sale_id, _ = _venta(4000, "efectivo")
    turno_service.close_turn(viejo, 4000, 1)
    actual = turno_service.open_turn(1, "Caja 1", 10000)

    venta = ss.annul_sale(sale_id)

    assert venta["reembolsos"] == [{"medio": "efectivo", "monto": 4000}]
    movs = _movimientos(actual)
    assert [(m["tipo"], m["monto"], m["medio"]) for m in movs] == [("salida", 4000, "efectivo")]
    assert f"venta #{sale_id}" in movs[0]["motivo"]
    # Cierre cuadra: fondo 10000 - salida 4000, con la causa en movimientos.
    res = turno_service.close_turn(actual, 6000, 1)
    assert res["diferencia"] == 0
    assert [m["motivo"] for m in res["movimientos"]] == [movs[0]["motivo"]]
    # El cierre viejo no se reescribe.
    assert turno_service.detalle_turno(viejo)["esperado"] == 4000


def test_anular_de_turno_cerrado_sin_turno_actual_bloquea(temp_db):
    sale_id, _ = _venta(4000, "efectivo")
    turno_service.close_turn(_turno(), 4000, 1)
    with pytest.raises(ValueError, match="Abre un turno"):
        ss.annul_sale(sale_id)
    with db_manager.get_conn() as con:
        assert con.execute("SELECT status FROM sales WHERE id=?", (sale_id,)).fetchone()[0] == "pagada"


def test_anular_mixto_de_turno_cerrado_reembolsa_por_medio(temp_db):
    sale_id, _ = _venta(5000, "mixto", monto_efectivo=2000)
    turno_service.close_turn(_turno(), 2000, 1)
    actual = turno_service.open_turn(1, "Caja 1", 0)
    venta = ss.annul_sale(sale_id)
    assert sorted((r["medio"], r["monto"]) for r in venta["reembolsos"]) == \
        [("efectivo", 2000), ("tarjeta", 3000)]
    assert turno_service.get_expected_cash(actual) == -2000
    assert turno_service.get_card_total(actual) == -3000


def test_anular_en_el_mismo_turno_no_registra_movimiento(temp_db):
    sale_id, _ = _venta(4000, "efectivo")
    venta = ss.annul_sale(sale_id)
    assert venta["reembolsos"] == []
    assert _movimientos(_turno()) == []
    assert turno_service.get_expected_cash(_turno()) == 0


# ---------- 8: pack ----------

def test_validar_receta_repetida_no_crea_nada(temp_db):
    queso = ps.create_product("Queso", 2000, stock=20)
    with pytest.raises(ValueError, match="repetir"):
        ps.validar_receta_pack([{"componente_id": queso, "qty": 1},
                                {"componente_id": queso, "qty": 2}])
    with pytest.raises(ValueError, match="al menos un componente"):
        ps.validar_receta_pack([])


def test_ui_pack_con_componente_repetido_no_deja_producto_creado(temp_db):
    from flet_app.productos_view import ProductosView
    queso = ps.create_product("Queso", 2000, stock=20)
    page = FakePage()
    view = ProductosView(page)
    asyncio.run(view._open_dialog())
    dlg = [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open][-1]
    f = dlg.content.controls
    pack_box, add_btn, editor, err = f[-4:]
    f[0].value, f[2].value = "Picada", "$9.000"
    switch = pack_box.controls[0]
    switch.value = True
    switch.on_change(None)
    add_btn.on_click(None)
    add_btn.on_click(None)
    (c1, q1, _b1), (c2, q2, _b2) = [fila.controls[1].controls for fila in editor.controls]
    c1.value, q1.value = str(queso), "1"
    c2.value, q2.value = str(queso), "2"  # repetido
    dlg.actions[0].on_click(None)
    assert "repetir" in err.value
    assert ps.find_product_by_exact_code_or_name("Picada") is None  # no quedo creado


def test_pack_sin_receta_no_se_vende(temp_db):
    pack = ps.create_product("Picada", 9000, stock=0)
    ps.marcar_pack(pack, True)  # sin receta
    tid = ts.create_ticket()
    ts.add_item(tid, pack, 1, 9000)
    with pytest.raises(ValueError, match="pack sin componentes"):
        ss.cobrar_ticket(tid, pay_method="efectivo")
    with pytest.raises(ValueError, match="pack sin componentes"):
        ss.cobrar_por_monto(tid, [{"medio": "efectivo", "monto": 4500},
                                  {"medio": "credito", "monto": 4500}])
    with db_manager.get_conn() as con:
        assert con.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 0
    # Con receta si se vende y descuenta el componente.
    queso = ps.create_product("Queso", 2000, stock=5)
    ps.crear_receta_pack(pack, [{"componente_id": queso, "qty": 2}])
    ss.cobrar_ticket(tid, pay_method="efectivo")
    assert ps.get_product(queso)["stock"] == 3


# ---------- 9: envases escondidos ----------

def test_envases_escondidos_no_cobran_deposito_viejo(temp_db):
    assert core_config.DEFAULT_CONFIG["envases_enabled"] is False
    assert core_config.envases_enabled({}) is False
    assert core_config.envases_enabled({"envases_enabled": True}) is True
    # Asignacion vieja (de cuando se mostraban): se inserta directo porque
    # asignar con envases escondidos esta bloqueado y el dato se preserva.
    pid = ps.create_product("Cerveza", 1000, stock=10)
    with db_manager.get_conn() as con:
        con.execute("INSERT INTO envase_tipos (nombre, deposito, activo, creado_en) "
                    "VALUES ('Botella', 300, 1, '2026-01-01 00:00:00')")
        con.execute("UPDATE products SET envase_tipo_id=1, envase_cantidad=1 WHERE id=?", (pid,))
        con.commit()
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 2, 1000)
    assert ts.get_ticket(tid)["pending_total"] == 2000  # sin deposito invisible
    assert ts.deposito_ticket(tid) == 0
    assert ts.envases_de_ticket(tid) == {"lineas": [], "deposito": 0, "devoluciones": []}
    sale_id, _ = ss.cobrar_ticket(tid, pay_method="efectivo")
    with db_manager.get_conn() as con:
        total, deposito = con.execute("SELECT total, deposito_envases FROM sales WHERE id=?",
                                      (sale_id,)).fetchone()
        asignacion = con.execute("SELECT envase_tipo_id FROM products WHERE id=?", (pid,)).fetchone()[0]
    assert (total, deposito) == (2000, 0)
    assert asignacion == 1  # dato preservado
    with pytest.raises(ValueError, match="desactivados"):
        es.devolucion_sola(1, 1)
    with pytest.raises(ValueError, match="desactivados"):
        es.asignar_envase_a_producto(pid, None)


def test_productos_sin_columna_envase_con_asignacion_vieja(temp_db):
    from flet_app.productos_view import ProductosView
    pid = ps.create_product("Cerveza", 1000, stock=10)
    with db_manager.get_conn() as con:
        con.execute("INSERT INTO envase_tipos (nombre, deposito, activo, creado_en) "
                    "VALUES ('Botella', 300, 1, '2026-01-01 00:00:00')")
        con.execute("UPDATE products SET envase_tipo_id=1 WHERE id=?", (pid,))
        con.commit()
    view = ProductosView(FakePage())
    view.load_data()
    titulos = [getattr(c.label, "value", None) for c in view.table.columns]
    assert "Envase" not in titulos


# ---------- anti-doble-clic ----------

def test_doble_clic_registrar_abono_registra_uno_solo(temp_db):
    from flet_app.fiados_view import ClientesView
    cid = fs.create_cliente("Juana")
    _venta(5000, "fiado", cliente_fiado_id=cid)
    page = FakePage()
    view = ClientesView(page, get_theme("lila"), LocalBackend())
    view.open_abono_dialog(fs.get_cliente(cid))
    dlg = [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open][-1]
    dlg.content.controls[1].value = "2.000"
    btn = dlg.actions[1]
    btn.on_click(None)
    btn.on_click(None)  # doble clic
    assert fs.get_cliente(cid)["saldo"] == 3000
    with db_manager.get_conn() as con:
        assert con.execute("SELECT COUNT(*) FROM abonos").fetchone()[0] == 1


def test_doble_clic_devolver_registra_una_sola(temp_db):
    from flet_app.reportes_view import ReportesView
    sale_id, pid = _venta(1000, "efectivo", qty=2)
    page = FakePage()
    view = ReportesView(page, get_theme("lila"))
    view._open_devolucion(sale_id)
    dlg = [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open][-1]
    campo = next(c for c in dlg.content.controls[0].controls[1].controls
                 if isinstance(c, ft.TextField))
    campo.value = "1"
    btn = next(a for a in dlg.actions if isinstance(a, ft.FilledButton))
    btn.on_click(None)
    btn.on_click(None)  # doble clic
    with db_manager.get_conn() as con:
        assert con.execute("SELECT COUNT(*) FROM devoluciones").fetchone()[0] == 1
    assert ps.get_product(pid)["stock"] == 100 - 2 + 1
