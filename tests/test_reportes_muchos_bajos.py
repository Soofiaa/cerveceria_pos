"""Reportes con más de 100 productos con stock bajo: el aviso usaba un color inexistente y fallaba."""

import pytest

from core import db_manager
from flet_app.reportes_view import ReportesView
from flet_app.theme import THEMES, get_theme

from tests.test_modo_cliente import FakePage


@pytest.mark.parametrize("tema", sorted(THEMES))
def test_reportes_con_mas_de_100_productos_bajos_no_falla(temp_db, tema):
    with db_manager.get_conn() as con:
        con.executemany("INSERT INTO products(name, sale_price, stock, min_stock) VALUES (?, 1000, 0, 5)",
                        [(f"Bajo {i}",) for i in range(101)])
        con.commit()
    view = ReportesView(FakePage(), get_theme(tema))
    view.load_data()
    assert view.lista_compras_container.controls[-1].value.startswith("Mostrando 100")
