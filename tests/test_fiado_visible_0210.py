"""0.2.10: fiar no es cobrar. Boton «Dejar fiado» bajo Cobrar, Ayuda en la barra y columna fija."""

import asyncio

import flet as ft
import pytest

from core import config as core_config
from core import fiado_service as fs
from core import product_service as ps
from core import session
from core import ticket_service as ts
from core import user_service as us
from core.db_manager import get_conn
from tests.test_modo_cliente import _area, _cobrar_btn, caja1, cliente  # noqa: F401
from tests.test_respuesta_perdida_ui import _abiertos, _boton, _campo, _texto, _todos
from tests.test_usuarios_w import _main


def _correr(x):
    if asyncio.iscoroutine(x):
        asyncio.run(x)


@pytest.fixture
def pos(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))

    def abrir(precio=2500, **cfg):
        if cfg:
            core_config.save_config({**core_config.load_config(), **cfg})
        page = _main()
        if precio:
            (t,) = ts.list_open_tickets()
            pid = ps.create_product("Prod fiado", precio, stock=10)
            ts.add_item(t["id"], pid, 1, precio)
            _refrescar(page)
        return page

    return abrir


def _refrescar(page):
    """Volver a tocar el ticket: repinta el total."""
    pestana = next(c for c in _todos([page.controls[0].controls[0]])
                   if isinstance(c, ft.Container) and c.on_click and _texto([c]).startswith("POS"))
    asyncio.run(pestana.on_click(None))


def _fiar_btn(page):
    return _area(page).controls[1].controls[2]


def _fiar(page):
    _fiar_btn(page).on_click(None)
    return _abiertos(page)[-1]


def _ventas():
    with get_conn() as con:
        return con.execute("SELECT pay_method, total, descuento, propina, cliente_fiado_id FROM sales").fetchall()


def _selector(dlg):
    return next(c for c in _todos([dlg.content]) if isinstance(c, ft.Dropdown))


def test_boton_fiar_bajo_cobrar_con_el_total_neto(pos):
    page = pos(10000)
    btn = _fiar_btn(page)
    assert btn.visible is True and btn.content.value == "Dejar fiado $10.000"
    assert type(btn) is not type(_cobrar_btn(page))  # otro estilo: no se confunde el toque
    diez = next(c for c in _todos(page.controls) if isinstance(c, ft.Container)
                and getattr(c.content, "value", None) == "10%")
    diez.on_click(None)
    assert btn.content.value == "Dejar fiado $9.000"


def test_sin_productos_o_con_fiados_apagados_no_hay_boton(pos):
    assert _fiar_btn(pos(0)).visible is False
    page = pos(2500, fiados_enabled=False)
    assert _cobrar_btn(page).disabled is False and _fiar_btn(page).visible is False


def test_fiar_a_cliente_existente_muestra_las_tres_deudas(pos):
    rosa = fs.create_cliente("Rosa")
    page = pos(2500)
    tid = ts.create_ticket("Otra")
    ts.add_item(tid, ps.create_product("Previo", 4000, stock=5), 1, 4000)
    from core import sales_service as ss
    ss.cobrar_ticket(tid, "fiado", cliente_fiado_id=rosa)
    dlg = _fiar(page)
    assert dlg.title.value == "Dejar fiado"
    confirmar = _boton(dlg, "Confirmar fiado")
    assert confirmar.disabled is True  # sin cliente no se fia
    sel = _selector(dlg)
    sel.value = str(rosa)
    sel.on_select(None)
    texto = _texto([dlg.content])
    for parte in ("Deuda anterior", "$4.000", "Esta compra", "$2.500", "Deuda nueva", "$6.500"):
        assert parte in texto, parte
    assert confirmar.disabled is False
    _correr(confirmar.on_click(None))
    assert fs.get_cliente(rosa)["saldo"] == 6500
    assert _ventas()[-1] == ("fiado", 2500, 0, 0, rosa)
    # 0.2.13: sin cuadro tras fiar; el aviso queda en la pantalla de venta.
    assert _abiertos(page) == []
    from tests.test_venta_rapida_0213 import _ultimo
    assert "fiada" in _ultimo(page)
    assert _fiar_btn(page).visible is False  # ticket nuevo, vacio


def test_fiar_creando_el_cliente(pos):
    page = pos(2500)
    dlg = _fiar(page)
    _campo(dlg, "Nombre del cliente nuevo").value = "Juana"
    _campo(dlg, "Teléfono").value = "+56911112222"
    _campo(dlg, "Nombre del cliente nuevo").on_change(None)
    texto = _texto([dlg.content])
    assert "Deuda anterior" in texto and "$0" in texto and "Deuda nueva" in texto
    _correr(_boton(dlg, "Confirmar fiado").on_click(None))
    (juana,) = fs.list_clientes("Juana")
    assert juana["saldo"] == 2500 and juana["telefono"] == "+56911112222"


def test_cancelar_no_cambia_nada(pos):
    page = pos(2500)
    (t,) = ts.list_open_tickets()
    dlg = _fiar(page)
    _campo(dlg, "Nombre del cliente nuevo").value = "Fantasma"
    _campo(dlg, "Nombre del cliente nuevo").on_change(None)
    _boton(dlg, "Cancelar").on_click(None)
    assert _abiertos(page) == [] and _ventas() == [] and fs.list_clientes() == []
    assert ts.get_ticket(t["id"])["cliente_fiado_id"] is None and len(ts.list_items(t["id"])) == 1


def test_parte_con_el_cliente_del_ticket(pos):
    pedro = fs.create_cliente("Pedro")
    page = pos(3000)
    (t,) = ts.list_open_tickets()
    ts.set_ticket_cliente(t["id"], pedro)
    dlg = _fiar(page)
    assert _selector(dlg).value == str(pedro) and _boton(dlg, "Confirmar fiado").disabled is False
    _correr(_boton(dlg, "Confirmar fiado").on_click(None))
    assert fs.get_cliente(pedro)["saldo"] == 3000


def test_cobrar_ya_no_ofrece_fiado_pero_la_subcuenta_si(pos):
    from tests.test_dividir_am import _abrir_dividir
    page = pos(2500)
    _cobrar_btn(page).on_click(None)
    (dlg,) = _abiertos(page)
    metodo = next(c for c in dlg.content.controls if type(c).__name__ == "SelectorPagos")
    assert list(metodo.tarjetas) == ["efectivo", "credito", "debito", "transferencia", "mixto"]
    assert "Cliente del fiado" not in _texto([dlg.content])
    _boton(dlg, "Cancelar (Esc)").on_click(None)
    dividir = _abrir_dividir(page)
    cant = next(c for c in _todos([dividir.content]) if isinstance(c, ft.TextField) and c.label == "Cantidad")
    cant.value = "1"
    cant.on_change(None)
    _boton(dividir, "Cobrar subcuenta").on_click(None)
    sub = _abiertos(page)[-1]
    metodo = next(c for c in sub.content.controls if type(c).__name__ == "SelectorPagos")
    assert "fiado" in metodo.tarjetas


def test_descuento_de_cajero_exige_pin_para_fiar(pos):
    us.create_user("Jefa", "admin", "1234")
    cid = us.create_user("Caja", "cajero")
    rosa = fs.create_cliente("Rosa")
    page = pos(10000)
    session.iniciar(us.get_user(cid))
    next(c for c in _todos(page.controls) if isinstance(c, ft.Container)
         and getattr(c.content, "value", None) == "10%").on_click(None)
    btn = _fiar_btn(page)
    assert btn.disabled is True and _cobrar_btn(page).disabled is True
    pin = next(c for c in _todos(page.controls) if isinstance(c, ft.TextField) and c.label == "PIN de administrador")
    pin.value = "1234"
    pin.on_change(None)
    assert btn.disabled is False
    dlg = _fiar(page)
    _selector(dlg).value = str(rosa)
    _selector(dlg).on_select(None)
    _correr(_boton(dlg, "Confirmar fiado").on_click(None))
    assert _ventas()[-1] == ("fiado", 9000, 1000, 0, rosa)


def test_fiado_completo_sin_propina_aunque_este_encendida(pos):
    rosa = fs.create_cliente("Rosa")
    page = pos(10000, propina_enabled=True)
    dlg = _fiar(page)
    assert "Propina" not in _texto([dlg.content])
    _selector(dlg).value = str(rosa)
    _selector(dlg).on_select(None)
    _correr(_boton(dlg, "Confirmar fiado").on_click(None))
    assert _ventas()[-1][:4] == ("fiado", 10000, 0, 0)


def test_fiar_desde_caja_adicional(cliente):  # noqa: F811
    from tests.test_modo_cliente import FakePage, _agregar_producto_al_ticket
    from flet_app import main as pos_main
    rosa = fs.create_cliente("Rosa")
    ps.create_product("Rubia", 1500, barcode="7801", stock=10)
    page = FakePage()
    pos_main.main(page)
    _agregar_producto_al_ticket(page)
    dlg = _fiar(page)
    _selector(dlg).value = str(rosa)
    _selector(dlg).on_select(None)
    _correr(_boton(dlg, "Confirmar fiado").on_click(None))
    assert fs.get_cliente(rosa)["saldo"] > 0


# ---------- Ayuda y columna derecha ----------
def test_ayuda_en_la_barra_y_nunca_flotando(pos, monkeypatch):
    from flet_app import ayuda
    page = pos(2500)
    assert not [c for c in page.overlay if "Ayuda" in _texto([c])]
    barra = page.controls[0].controls[0].content.controls
    textos = [str(getattr(c, "content", "")) for c in barra]
    cambiar = next(i for i, t in enumerate(textos) if "Cambiar usuario" in t)
    assert "Ayuda" in textos[cambiar + 1]
    abierto = []
    monkeypatch.setattr(ayuda, "abrir_ayuda", lambda *a, **k: abierto.append(1))
    barra[cambiar + 1].on_click(None)
    assert abierto == [1]


def test_cobrar_y_fiar_fijos_abajo_y_lo_demas_se_desplaza(pos):
    col = _area(pos(2500)).controls[1]
    arriba, cobrar, fiar = col.controls
    assert arriba.scroll == ft.ScrollMode.AUTO and arriba.expand
    assert col.scroll is None and cobrar.content.value.startswith("Cobrar") and "fiado" in fiar.content.value


@pytest.mark.parametrize("ancho, iconos", [(1920, True), (1366, False), (1000, False)])
def test_la_barra_se_compacta_para_que_ayuda_siempre_quepa(pos, monkeypatch, ancho, iconos):
    from tests import test_flet_reportes_config as base
    monkeypatch.setattr(base.FakePage, "width", ancho, raising=False)
    page = pos(2500)
    pestanas = [c for c in page.controls[0].controls[0].content.controls
                if isinstance(c, ft.Container) and c.on_click and c.visible and isinstance(c.content, ft.Row)]
    assert len(pestanas) >= 6
    assert all(c.content.controls[0].visible is iconos for c in pestanas)
    # En chico el usuario baja al nombre del negocio, para no perder de vista quien esta atendiendo.
    assert "AdminTest · admin" in _texto([page.controls[0].controls[0]])


def test_al_cambiar_el_tamano_de_la_ventana_la_barra_se_adapta(pos):
    page = pos(2500)
    pestana = page.controls[0].controls[0].content.controls[2]
    assert pestana.content.controls[0].visible is True
    page.width = 1100
    page.on_resize(None)
    assert pestana.content.controls[0].visible is False


def test_en_barra_compacta_el_aviso_de_licencia_pasa_a_la_franja(pos, monkeypatch):
    from core import licencia
    from tests import test_flet_reportes_config as base
    monkeypatch.setattr(licencia, "decidir_modo_al_abrir", lambda *a, **k: {"modo": "aviso", "aviso": "La licencia vence en 3 días."})
    monkeypatch.setattr(base.FakePage, "width", 1366, raising=False)
    page = pos(2500)
    franja = page.controls[0].controls[-1]
    assert franja.visible is True and "vence en 3 días" in _texto([franja])
    page.width = 1920
    page.on_resize(None)
    assert franja.visible is False and "vence en 3 días" in _texto([page.controls[0].controls[0]])
