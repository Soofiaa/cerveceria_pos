"""Fase AC: pago mixto (efectivo + tarjeta)."""

import asyncio
import sqlite3
from datetime import date

import pytest

from core import db_manager
from core import licencia
from core import product_service as ps
from core import report_service as rs
from core import sales_service as ss
from core import ticket_service as ts
from core import turno_service
from flet_app import main as pos_main
from flet_app.api_client import ApiError

from tests.test_api_client import api  # noqa: F401
from tests.test_modo_cliente import FakePage, _cobrar_btn, _dialogs, _search_input, caja1, cliente  # noqa: F401

HOY = date.today().isoformat()


def _ticket(total=3000):
    pid = ps.create_product(f"P{total}", total, stock=10)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 1, total)
    return tid


def _venta(sale_id):
    with db_manager.get_conn() as con:
        return con.execute("SELECT pay_method, total, monto_efectivo, monto_tarjeta, status FROM sales WHERE id=?",
                           (sale_id,)).fetchone()


def _turno():
    return turno_service.get_open_turn(1, "Caja 1")["id"]


# ---------- Validación y guardado ----------
def test_mixto_valido_guarda_ambas_partes(temp_db):
    sale_id, _ = ss.cobrar_ticket(_ticket(3000), pay_method="mixto", monto_efectivo=1000)
    assert _venta(sale_id) == ("mixto", 3000, 1000, 2000, "pagada")


def test_venta_no_mixta_queda_con_medio_unico(temp_db):
    sale_id, _ = ss.cobrar_ticket(_ticket(3000), pay_method="efectivo")
    assert _venta(sale_id) == ("efectivo", 3000, None, None, "pagada")


@pytest.mark.parametrize("efectivo", [None, 0, -5, 3000, 3500])
def test_mixto_invalido_se_rechaza_y_el_ticket_sigue_abierto(temp_db, efectivo):
    tid = _ticket(3000)
    with pytest.raises(ValueError, match="mixto"):
        ss.cobrar_ticket(tid, pay_method="mixto", monto_efectivo=efectivo)
    assert ts.get_ticket(tid) is not None
    with db_manager.get_conn() as con:
        assert con.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 0


def test_suma_distinta_del_total_se_rechaza():
    with pytest.raises(ValueError, match="igual al total"):
        ss.validar_mixto(3000, 1000, 1500)
    assert ss.validar_mixto(3000, 1000, 2000) == (1000, 2000)


def test_migracion_mixto_es_idempotente(tmp_path, monkeypatch):
    db = str(tmp_path / "vieja.db")
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE sales (id INTEGER PRIMARY KEY, datetime DATETIME, subtotal INTEGER NOT NULL, "
                "total INTEGER NOT NULL, pay_method TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pagada')")
    con.execute("INSERT INTO sales (subtotal, total, pay_method) VALUES (500, 500, 'efectivo')")
    con.commit()
    con.close()
    monkeypatch.setattr(db_manager, "DB_PATH", db)
    db_manager.bootstrap()
    db_manager.bootstrap()
    with db_manager.get_conn() as con:
        assert con.execute("SELECT pay_method, monto_efectivo, monto_tarjeta FROM sales").fetchone() == \
            ("efectivo", None, None)


# ---------- Turno, reportes y anulación ----------
def test_cierre_de_turno_suma_solo_el_efectivo(temp_db):
    turno = _turno()
    ss.cobrar_ticket(_ticket(3000), pay_method="mixto", monto_efectivo=1000)
    ss.cobrar_ticket(_ticket(500), pay_method="efectivo")
    ss.cobrar_ticket(_ticket(700), pay_method="debito")
    assert turno_service.get_expected_cash(turno) == 1500
    res = turno_service.close_turn(turno, 1500, 1)
    assert (res["efectivo_esperado"], res["diferencia"], res["tarjeta"]) == (1500, 0, 2700)


def test_reportes_separan_cada_parte_en_su_medio(temp_db):
    ss.cobrar_ticket(_ticket(3000), pay_method="mixto", monto_efectivo=1000)
    ss.cobrar_ticket(_ticket(500), pay_method="efectivo")
    ss.cobrar_ticket(_ticket(700), pay_method="credito")
    ss.cobrar_ticket(_ticket(400), pay_method="transferencia")
    s = rs.summary(HOY, HOY)
    assert (s["total"], s["efectivo"], s["tarjeta"]) == (4600, 1500, 2700)


def test_anular_mixta_revierte_ambas_partes(temp_db):
    turno = _turno()
    sale_id, _ = ss.cobrar_ticket(_ticket(3000), pay_method="mixto", monto_efectivo=1000)
    ss.annul_sale(sale_id)
    assert turno_service.get_expected_cash(turno) == 0
    assert turno_service.get_card_total(turno) == 0
    s = rs.summary(HOY, HOY)
    assert (s["total"], s["efectivo"], s["tarjeta"]) == (0, 0, 0)


def test_solo_lectura_bloquea_el_cobro_mixto(temp_db):
    tid = _ticket(3000)
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(licencia.SoloLecturaError):
        ss.cobrar_ticket(tid, pay_method="mixto", monto_efectivo=1000)


# ---------- Multi-caja ----------
def test_cobro_mixto_por_api(api):  # noqa: F811
    pid = ps.create_product("Rubia", 3000, stock=10)
    tid = api.create_ticket()
    api.add_item(tid, pid, 1, 0)
    with pytest.raises(ApiError) as exc:
        api.cobrar(tid, "mixto", expected_total=3000, monto_efectivo=3000)
    assert exc.value.status == 409 and "mixto" in str(exc.value)
    sale_id, _ = api.cobrar(tid, "mixto", expected_total=3000, monto_efectivo=1200)
    assert _venta(sale_id) == ("mixto", 3000, 1200, 1800, "pagada")
    assert api.receipt(sale_id)["total"] == 3000  # comprobante por el total


# ---------- Pantalla de cobro ----------
def _cobrar_mixto(page, efectivo):
    _cobrar_btn(page).on_click(None)
    dlg = _dialogs(page)[-1]
    metodo = next(c for c in dlg.content.controls if c.__class__.__name__ == "SelectorPagos")
    metodo.value = "mixto"
    asyncio.run(metodo.on_change(None))
    campo = next(c for c in dlg.content.controls if str(getattr(c, "label", "")).startswith("Monto en efectivo"))
    assert campo.visible is True
    campo.value = efectivo
    campo.on_change(None)
    return dlg, campo


def test_pantalla_cobra_mixto_en_caja_cliente(cliente):  # noqa: F811
    ps.create_product("Rubia", 3000, barcode="7801", stock=10)
    page = FakePage()
    pos_main.main(page)
    search = _search_input(page)
    search.value = "7801"
    asyncio.run(search.on_submit(None))
    dlg, campo = _cobrar_mixto(page, "3.000")
    assert dlg.actions[1].disabled is True        # tarjeta en cero: no se puede confirmar
    campo.value = "1.000"
    campo.on_change(None)
    assert dlg.actions[1].disabled is False
    asyncio.run(dlg.actions[1].on_click(None))
    with db_manager.get_conn() as con:
        assert con.execute("SELECT pay_method, monto_efectivo, monto_tarjeta FROM sales").fetchone() == \
            ("mixto", 1000, 2000)
