"""0.2.16: lo cobrado en la Caja 1 queda escrito en el disco antes de darse por cobrado.

Con WAL, synchronous=NORMAL (1) no fuerza al disco cada confirmacion y un corte de luz puede borrar las ultimas;
FULL (2) si. Aqui se mira la garantia en cada commit que escribe de verdad, no el corte mismo.
"""
import sqlite3

import pytest

from core import caja_service, db_manager, fiado_service, product_service, sales_service, session, ticket_service
from core import turno_service

FULL = 2


@pytest.fixture
def commits(temp_db, monkeypatch):
    """Nivel de escritura de cada commit con cambios, sea explicito o al salir de un `with`."""
    vistos = []

    class Espia(sqlite3.Connection):
        def _anotar(self):
            if self.in_transaction:
                vistos.append(super().execute("PRAGMA synchronous").fetchone()[0])

        def commit(self):
            self._anotar()
            super().commit()

        def __exit__(self, tipo, *a):
            if tipo is None:
                self._anotar()
            return super().__exit__(tipo, *a)

    original = db_manager._abrir
    monkeypatch.setattr(db_manager, "_abrir", lambda p, **o: original(p, **{"factory": Espia, **o}))
    return vistos


def _ticket(pid):
    tid = ticket_service.create_ticket("x")
    ticket_service.add_item(tid, pid, 2, 1000)
    return tid


def test_cada_operacion_de_plata_se_confirma_en_el_disco(commits):
    pid = product_service.create_product("Pan", 1000, 500, stock=50)
    cli = fiado_service.create_cliente("Cliente")
    venta, _ = sales_service.cobrar_ticket(_ticket(pid), "efectivo")
    otra, _ = sales_service.cobrar_ticket(_ticket(pid), "debito")
    linea = sales_service.detalle_devolucion(venta)["lineas"][0]
    clave = "id" if "id" in linea else "sale_item_id"
    a_dividir, a_fiar = _ticket(pid), _ticket(pid)
    pasos = {
        "cobro": lambda: sales_service.cobrar_ticket(_ticket(pid), "efectivo"),
        "dividir": lambda: sales_service.cobrar_por_monto(
            a_dividir, [{"medio": "efectivo", "monto": 1000}, {"medio": "debito", "monto": 1000}]),
        "fiado": lambda: sales_service.cobrar_ticket(a_fiar, "fiado", cliente_fiado_id=cli),
        "abono": lambda: fiado_service.registrar_abono(cli, 500, "efectivo"),
        "devolucion": lambda: sales_service.devolver_venta(
            venta, [{"sale_item_id": linea[clave], "qty": 1}], "efectivo"),
        "anulacion": lambda: sales_service.annul_sale(otra),
        "movimiento": lambda: caja_service.registrar_movimiento("salida", 100, "banco"),
        "cierre de turno": lambda: turno_service.cerrar_turno_propio(session.user_id(), 1000),
    }
    for nombre, hacer in pasos.items():
        commits.clear()
        hacer()
        assert commits and set(commits) == {FULL}, (nombre, commits)


def test_lo_que_llega_por_la_api_de_otra_caja_tambien(temp_db):
    with db_manager.transaccion_compartida() as con:
        assert con.execute("PRAGMA synchronous").fetchone()[0] == FULL
