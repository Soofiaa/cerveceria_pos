"""Cliente de la venta y apartado Clientes: ticket, cobro, API y privacidad."""

import asyncio

import flet as ft
import pytest

from core import config as core_config
from core import db_manager, licencia, sales_service, session
from core import fiado_service as fs
from core import product_service as ps
from core import ticket_service as ts
from core import user_service as us
from flet_app import main as pos_main
from flet_app.api_client import ApiClient, ApiError
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend
from tests.test_flet_reportes_config import FakePage
from tests.test_usuarios_w import _FlaskSession

TOKEN = "tok-clientes"


def _ticket(nombre="Ticket 1", price=2000, cliente=None):
    pid = ps.create_product(f"Prod-{nombre}", price, stock=10)
    tid = ts.create_ticket(nombre)
    ts.add_item(tid, pid, 1, price)
    if cliente:
        ts.set_ticket_cliente(tid, cliente)
    return tid, pid


def _cliente_de_venta(sale_id):
    with db_manager.get_conn() as con:
        return con.execute("SELECT cliente_fiado_id FROM sales WHERE id=?", (sale_id,)).fetchone()[0]


def test_migracion_notas_y_cliente_en_ticket(temp_db):
    with db_manager.get_conn() as con:
        cols_c = {r[1] for r in con.execute("PRAGMA table_info(clientes_fiado)")}
        cols_t = {r[1] for r in con.execute("PRAGMA table_info(open_tickets)")}
        version = con.execute("PRAGMA user_version").fetchone()[0]
    assert "notas" in cols_c and "cliente_fiado_id" in cols_t
    assert db_manager.SCHEMA_VERSION == 10 and version == 10
    db_manager.migrate_clientes_notas_ticket()
    db_manager.migrate_clientes_notas_ticket()


def test_crear_editar_buscar_con_notas_sin_fiados(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config({**core_config.DEFAULT_CONFIG, "fiados_enabled": False})
    cid = fs.create_cliente("Don Pedro", "+56 9 1111 2222", "Sin sal, alergia al maní")
    assert fs.get_cliente(cid)["notas"] == "Sin sal, alergia al maní"
    assert [c["id"] for c in fs.list_clientes("maní")] == [cid]
    editado = fs.update_cliente(cid, "Don Pedro", "+56 9 3333 4444", "Entregar en portería")
    assert editado["telefono"] == "+56 9 3333 4444" and editado["notas"] == "Entregar en portería"
    with pytest.raises(ValueError, match="no existe"):
        fs.update_cliente(999, "X")


def test_cliente_es_del_ticket_no_de_la_sesion(temp_db):
    cid = fs.create_cliente("Juana", notas="Sin sal")
    con_cliente, _ = _ticket("Ticket A", cliente=cid)
    sin_cliente, _ = _ticket("Ticket B")
    assert ts.get_ticket(con_cliente)["cliente_fiado_id"] == cid
    assert ts.get_ticket(sin_cliente)["cliente_fiado_id"] is None
    ts.set_ticket_cliente(con_cliente, None)
    assert ts.get_ticket(con_cliente)["cliente_fiado_id"] is None
    with pytest.raises(ValueError, match="no existe"):
        ts.set_ticket_cliente(con_cliente, 999)


@pytest.mark.parametrize("medio,kw", [("efectivo", {}), ("debito", {}),
                                      ("mixto", {"monto_efectivo": 500})])
def test_venta_guarda_cliente_del_ticket_en_cualquier_medio(temp_db, medio, kw):
    cid = fs.create_cliente("Juana")
    tid, _ = _ticket(cliente=cid)
    sale_id, _ = sales_service.cobrar_ticket(tid, pay_method=medio, **kw)
    assert _cliente_de_venta(sale_id) == cid
    assert fs.get_cliente(cid)["saldo"] == 0


def test_fiado_usa_cliente_preseleccionado_del_ticket(temp_db):
    cid = fs.create_cliente("Juana")
    tid, _ = _ticket(cliente=cid)
    sale_id, _ = sales_service.cobrar_ticket(tid, pay_method="fiado")  # sin pasar cliente
    assert _cliente_de_venta(sale_id) == cid
    assert fs.get_cliente(cid)["saldo"] == 2000


def test_dividir_por_consumo_y_por_monto_guardan_cliente(temp_db):
    cid = fs.create_cliente("Juana")
    tid, _ = _ticket("Mesa 1", cliente=cid)
    pid2 = ps.create_product("Extra", 1000, stock=5)
    ts.add_item(tid, pid2, 1, 1000)
    items = ts.list_items(tid)
    sale_id, _ = sales_service.cobrar_ticket(
        tid, pay_method="efectivo", seleccion=[{"item_id": items[0]["id"], "qty": 1}])
    assert _cliente_de_venta(sale_id) == cid
    assert ts.get_ticket(tid)["cliente_fiado_id"] == cid  # el resto sigue con su cliente

    tid2, _ = _ticket("Ticket monto", cliente=cid)
    sale_id2, _ = sales_service.cobrar_por_monto(
        tid2, [{"medio": "efectivo", "monto": 1000}, {"medio": "debito", "monto": 1000}])
    assert _cliente_de_venta(sale_id2) == cid


def test_cajero_puede_crear_y_editar_nota_solo_lectura_no(temp_db):
    cajero = us.create_user("CajeCli", "cajero", "1357")
    session.iniciar(us.get_user(cajero))
    cid = fs.create_cliente("Juana", notas="Sin sal")
    assert fs.update_cliente(cid, "Juana", notas="Sin azúcar")["notas"] == "Sin azúcar"
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(licencia.SoloLecturaError):
        fs.update_cliente(cid, "Juana", notas="Otra")
    with pytest.raises(licencia.SoloLecturaError):
        ts.set_ticket_cliente(_ticket()[0], cid)


@pytest.fixture
def api(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    app = create_app()
    return ApiClient("http://caja1:8780", _FlaskSession(app.test_client()), token=TOKEN)


def test_api_paridad_cliente_y_ticket(api):
    cid = api.create_cliente_fiado("Juana", "+56 9 1111 2222", "Sin sal")
    local = LocalBackend()
    assert api.get_cliente_fiado(cid) == local.get_cliente_fiado(cid)
    assert api.update_cliente_fiado(cid, "Juana", notas="Sin azúcar")["notas"] == "Sin azúcar"
    tid = api.create_ticket("Ticket API")
    api.set_ticket_cliente(tid, cid)
    assert api.get_ticket(tid)["cliente_fiado_id"] == cid
    assert local.get_ticket(tid)["cliente_fiado_id"] == cid
    api.set_ticket_cliente(tid, None)
    assert api.get_ticket(tid)["cliente_fiado_id"] is None
    with pytest.raises(ApiError):
        api.set_ticket_cliente(tid, 999)


def _recorrer(controles):
    for c in controles or []:
        yield c
        yield from _recorrer(getattr(c, "controls", None))
        contenido = getattr(c, "content", None)
        if contenido is not None and not isinstance(contenido, str):
            yield from _recorrer([contenido])
        if isinstance(c, ft.ListTile):
            yield from _recorrer([c.title, c.subtitle])


def _textos(page):
    textos = [c.value for c in _recorrer(page.controls) if isinstance(getattr(c, "value", None), str)]
    textos += [c.content for c in _recorrer(page.controls) if isinstance(getattr(c, "content", None), str)]
    return textos


def test_ui_selector_compacto_sin_nota_ni_deuda_y_cambio_de_ticket(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    cid = fs.create_cliente("Juana Secreta", "+56 9 1111 2222", "Alergia al maní")
    _ticket("Ticket A", cliente=cid)
    _ticket("Ticket B")
    page = FakePage()
    pos_main.main(page)
    # Parte en el ticket más nuevo (B, sin cliente): no se arrastra el de A.
    textos = _textos(page)
    assert "Elegir cliente" in textos and "+ Nuevo" in textos
    assert "Juana Secreta" not in textos
    assert "Cliente (opcional)" not in textos  # la tarjetita grande se fue

    def tocar_ticket(nombre):
        for c in _recorrer(page.controls):
            if getattr(c, "on_click", None) and nombre in [
                    x.value for x in _recorrer([c]) if isinstance(getattr(x, "value", None), str)]:
                resultado = c.on_click(None)
                if asyncio.iscoroutine(resultado):
                    asyncio.run(resultado)
                return
        raise AssertionError(f"ticket {nombre} no encontrado")

    tocar_ticket("Ticket A")
    textos = _textos(page)
    # En la venta solo el nombre: sin nota, sin teléfono, sin deuda, sin ojito.
    assert "Juana Secreta" in textos and "Quitar" in textos
    assert "Alergia al maní" not in textos
    assert not any("1111 2222" in t for t in textos)
    # Sin ojito de privacidad; la lupa «Buscar cliente» sí está.
    assert not any(isinstance(c, ft.IconButton)
                   and any(p in (c.tooltip or "").lower()
                           for p in ("ocultar", "mostrar", "privacidad"))
                   for c in _recorrer(page.controls))
    tocar_ticket("Ticket B")
    textos = _textos(page)
    assert "Elegir cliente" in textos and "Juana Secreta" not in textos
