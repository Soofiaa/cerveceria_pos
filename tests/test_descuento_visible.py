"""Tarjeta Descuento bajo el total: visible antes de cobrar, estado por ticket."""

import asyncio

import flet as ft

from core import config as core_config
from core import db_manager, session, turno_service
from core import product_service as ps
from core import ticket_service as ts
from core import user_service as us
from flet_app import main as pos_main
from tests.test_modo_cliente import FakePage, _area, _dialogs, _search_input


def _recorrer(controles):
    for c in controles or []:
        yield c
        yield from _recorrer(getattr(c, "controls", None))
        contenido = getattr(c, "content", None)
        if contenido is not None and not isinstance(contenido, str):
            yield from _recorrer([contenido])


def _ticket(nombre="Ticket 1", price=3000, barcode="7801"):
    pid = ps.create_product(f"Prod-{nombre}", price, barcode=barcode, stock=20)
    tid = ts.create_ticket(nombre)
    ts.add_item(tid, pid, 1, price)
    return tid, pid


def _abrir(tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    page = FakePage()
    pos_main.main(page)
    return page


def _chip(page, label):
    return next(c for c in _recorrer(page.controls)
                if isinstance(c, ft.Container) and getattr(c, "on_click", None)
                and getattr(c.content, "value", None) == label)


def _campo(page, label):
    return next(c for c in _recorrer(page.controls)
                if isinstance(c, ft.TextField) and c.label == label)


def _cobrar(page):
    return _area(page).controls[1].controls[1]


def _total(page):
    return next(c for c in _recorrer(page.controls)
                if isinstance(c, ft.Text) and c.size == 34)


def _textos(page):
    return [c.value for c in _recorrer(page.controls) if isinstance(getattr(c, "value", None), str)]


def _sin_controles_descuento(dlg):
    """En el cuadro de cobrar no hay descuento editable: solo la linea resumen."""
    controles = list(_recorrer([dlg.content]))
    assert not [c for c in controles if isinstance(c, ft.Dropdown) and c.label == "Descuento"]
    assert not [c for c in controles if isinstance(c, ft.TextField)
                and c.label in ("Valor", "Motivo (opcional)", "PIN de administrador")]
    return [c.value for c in controles if isinstance(getattr(c, "value", None), str)]


def _venta():
    with db_manager.get_conn() as con:
        return con.execute(
            "SELECT subtotal, total, descuento, descuento_motivo, descuento_autorizado_por "
            "FROM sales ORDER BY id DESC LIMIT 1").fetchone()


def test_chips_actualizan_total_boton_y_linea_verde(temp_db, tmp_path, monkeypatch):
    _ticket()
    page = _abrir(tmp_path, monkeypatch)
    assert _total(page).value == "$3.000"
    assert _cobrar(page).content.value == "Cobrar $3.000"

    _chip(page, "10%").on_click(None)
    assert _total(page).value == "$2.700"
    assert _cobrar(page).content.value == "Cobrar $2.700"
    assert "−10%" in _textos(page) and "−$300" in _textos(page)
    subtotal = next(c for c in _recorrer(page.controls)
                    if isinstance(c, ft.Text) and c.value == "$3.000" and c.style is not None)
    assert subtotal.style.decoration == ft.TextDecoration.LINE_THROUGH

    _chip(page, "Otro %").on_click(None)
    valor = _campo(page, "Valor (%)")
    assert valor.visible is True
    valor.value = "20"
    valor.on_change(None)
    assert _total(page).value == "$2.400"

    _chip(page, "Monto $").on_click(None)
    valor = _campo(page, "Monto ($)")
    valor.value = "500"
    valor.on_change(None)
    assert _total(page).value == "$2.500"
    assert "Descuento" in _textos(page) and "−$500" in _textos(page)

    _chip(page, "Sin descuento").on_click(None)
    assert _total(page).value == "$3.000"
    assert "−$500" not in _textos(page)


def test_porcentaje_se_recalcula_al_agregar_productos(temp_db, tmp_path, monkeypatch):
    _ticket()
    ps.create_product("Extra", 1000, barcode="7802", stock=20)
    page = _abrir(tmp_path, monkeypatch)
    _chip(page, "10%").on_click(None)
    assert _total(page).value == "$2.700"
    search = _search_input(page)
    search.value = "7802"
    asyncio.run(search.on_submit(None))
    assert _total(page).value == "$3.600"  # 10% de 4.000, solo
    assert _cobrar(page).content.value == "Cobrar $3.600"


def test_monto_invalido_bloquea_cobrar_hasta_corregirlo(temp_db, tmp_path, monkeypatch):
    _ticket()
    page = _abrir(tmp_path, monkeypatch)
    _chip(page, "Monto $").on_click(None)
    valor = _campo(page, "Monto ($)")
    assert _cobrar(page).disabled is True  # vacio todavia
    valor.value = "3.000"
    valor.on_change(None)
    assert _cobrar(page).disabled is True
    assert any("subtotal" in t for t in _textos(page))
    valor.value = "500"
    valor.on_change(None)
    assert _cobrar(page).disabled is False
    assert _total(page).value == "$2.500"


def test_estado_por_ticket_al_cambiar(temp_db, tmp_path, monkeypatch):
    _ticket("Ticket A", barcode="7801")
    _ticket("Ticket B", price=2000, barcode="7802")
    page = _abrir(tmp_path, monkeypatch)

    def tocar_ticket(nombre):
        for c in _recorrer(page.controls):
            if getattr(c, "on_click", None) and nombre in [
                    x.value for x in _recorrer([c]) if isinstance(getattr(x, "value", None), str)]:
                resultado = c.on_click(None)
                if asyncio.iscoroutine(resultado):
                    asyncio.run(resultado)
                return
        raise AssertionError(nombre)

    # Parte en el mas nuevo (B): descuento 10% ahi.
    _chip(page, "10%").on_click(None)
    assert _total(page).value == "$1.800"
    tocar_ticket("Ticket A")
    assert _total(page).value == "$3.000"  # A no hereda el de B
    tocar_ticket("Ticket B")
    assert _total(page).value == "$1.800"  # B conserva el suyo


def test_cobro_hereda_sin_duplicar_y_limpia_tras_venta(temp_db, tmp_path, monkeypatch):
    _ticket()
    page = _abrir(tmp_path, monkeypatch)
    _chip(page, "10%").on_click(None)
    motivo = _campo(page, "Motivo (opcional)")
    motivo.value = "Cliente frecuente"
    motivo.on_change(None)

    _cobrar(page).on_click(None)
    dlg = _dialogs(page)[-1]
    textos = _sin_controles_descuento(dlg)
    assert any("Subtotal $3.000" in t and "Descuento -$300" in t and "Total $2.700" in t
               for t in textos)
    recibido = next(c for c in dlg.content.controls if isinstance(c, ft.TextField)
                    and str(c.label).startswith("Monto recibido"))
    recibido.value = "2.700"
    recibido.on_change(None)
    assert dlg.actions[1].disabled is False
    asyncio.run(dlg.actions[1].on_click(None))
    assert _venta()[:4] == (3000, 2700, 300, "Cliente frecuente")
    # Ticket nuevo: sin descuento arrastrado.
    assert _total(page).value == "$0"
    assert _cobrar(page).content.value == "Cobrar"


def test_cancelar_cobro_no_cambia_la_tarjeta(temp_db, tmp_path, monkeypatch):
    # Cambiar el descuento se hace en la tarjeta, antes de cobrar: en el
    # cuadro no hay controles y cancelar deja todo como estaba.
    _ticket()
    page = _abrir(tmp_path, monkeypatch)
    _chip(page, "10%").on_click(None)
    _cobrar(page).on_click(None)
    dlg = _dialogs(page)[-1]
    _sin_controles_descuento(dlg)
    dlg.actions[2].on_click(None)  # Cancelar
    assert _total(page).value == "$2.700"
    assert "−10%" in _textos(page)


def test_cajero_sin_pin_no_cobra_y_con_pin_autoriza(temp_db, tmp_path, monkeypatch):
    jefa = us.create_user("Jefa", "admin", "2468")
    cajero = us.create_user("Cajero", "cajero", "1357")
    _ticket()
    # hereda el turno abierto de la caja
    session.iniciar(us.get_user(cajero))
    page = _abrir(tmp_path, monkeypatch)
    _chip(page, "10%").on_click(None)
    pin = _campo(page, "PIN de administrador")
    assert pin.visible is True
    assert _cobrar(page).disabled is True
    pin.value = "2468"
    pin.on_change(None)
    assert _cobrar(page).disabled is False
    _cobrar(page).on_click(None)
    dlg = _dialogs(page)[-1]
    _sin_controles_descuento(dlg)  # el PIN ya va en la tarjeta, no en el cuadro
    recibido = next(c for c in dlg.content.controls if isinstance(c, ft.TextField)
                    and str(c.label).startswith("Monto recibido"))
    recibido.value = "2.700"
    recibido.on_change(None)
    assert dlg.actions[1].disabled is False
    asyncio.run(dlg.actions[1].on_click(None))
    assert _venta() == (3000, 2700, 300, None, jefa)


def test_dividir_por_monto_hereda_sin_duplicar(temp_db, tmp_path, monkeypatch):
    _ticket()
    page = _abrir(tmp_path, monkeypatch)
    _chip(page, "10%").on_click(None)
    dividir = next(c for c in _recorrer(page.controls) if getattr(c, "content", None) == "Dividir cuenta")
    dividir.on_click(None)
    dlg = _dialogs(page)[-1]
    textos = _sin_controles_descuento(dlg)
    assert any("Subtotal $3.000" in t and "Descuento -$300" in t for t in textos)
    montos = [c for c in _recorrer([dlg.content])
              if isinstance(c, ft.TextField) and c.label == "Monto"]
    assert len(montos) == 2
    for campo in montos:
        campo.value = "1.350"
        campo.on_change(None)
    cobrar = next(c for c in _recorrer([dlg.content])
                  if isinstance(c, ft.FilledButton) and c.content == "Cobrar")
    assert cobrar.disabled is False
    asyncio.run(cobrar.on_click(None))
    assert _venta()[:3] == (3000, 2700, 300)


def test_dividir_por_consumo_monto_fijo_no_se_aplica_dos_veces(temp_db, tmp_path, monkeypatch):
    tid, _pid = _ticket()
    pid2 = ps.create_product("Extra", 1000, barcode="7802", stock=20)
    ts.add_item(tid, pid2, 1, 1000)
    page = _abrir(tmp_path, monkeypatch)
    _chip(page, "Monto $").on_click(None)
    valor = _campo(page, "Monto ($)")
    valor.value = "500"
    valor.on_change(None)
    assert _total(page).value == "$3.500"

    dividir = next(c for c in _recorrer(page.controls) if getattr(c, "content", None) == "Dividir cuenta")
    dividir.on_click(None)
    dlg = _dialogs(page)[-1]
    cantidades = [c for c in _recorrer([dlg.content])
                  if isinstance(c, ft.TextField) and c.label == "Cantidad"]
    cantidades[0].value = "1"
    cantidades[0].on_change(None)
    subcuenta = next(c for c in _recorrer([dlg.content])
                     if isinstance(c, ft.FilledButton) and c.content == "Cobrar subcuenta")
    subcuenta.on_click(None)
    cobro = _dialogs(page)[-1]
    textos = _sin_controles_descuento(cobro)
    assert any("Descuento -$500" in t for t in textos)
    recibido = next(c for c in cobro.content.controls if isinstance(c, ft.TextField)
                    and str(c.label).startswith("Monto recibido"))
    recibido.value = "2.500"
    recibido.on_change(None)
    asyncio.run(cobro.actions[1].on_click(None))
    assert _venta()[:3] == (3000, 2500, 500)
    # El resto ($1.000) ya no lleva el monto fijo otra vez.
    assert _total(page).value == "$1.000"


def test_cajero_sin_pin_cuadro_bloqueado_con_mensaje(temp_db, tmp_path, monkeypatch):
    us.create_user("Jefa", "admin", "2468")
    cajero = us.create_user("Cajero", "cajero", "1357")
    _ticket()
    # hereda el turno abierto de la caja
    session.iniciar(us.get_user(cajero))
    page = _abrir(tmp_path, monkeypatch)
    _chip(page, "10%").on_click(None)
    assert _cobrar(page).disabled is True  # sin PIN ni se abre desde la pantalla
    _cobrar(page).on_click(None)  # igual: el cuadro no deja confirmar
    dlg = _dialogs(page)[-1]
    textos = _sin_controles_descuento(dlg)
    assert any("tarjeta Descuento" in t for t in textos)
    recibido = next(c for c in dlg.content.controls if isinstance(c, ft.TextField)
                    and str(c.label).startswith("Monto recibido"))
    recibido.value = "2.700"
    recibido.on_change(None)
    assert dlg.actions[1].disabled is True


def test_cajero_sin_pin_dividir_por_monto_bloqueado(temp_db, tmp_path, monkeypatch):
    us.create_user("Jefa", "admin", "2468")
    cajero = us.create_user("Cajero", "cajero", "1357")
    _ticket()
    # hereda el turno abierto de la caja
    session.iniciar(us.get_user(cajero))
    page = _abrir(tmp_path, monkeypatch)
    _chip(page, "10%").on_click(None)
    dividir = next(c for c in _recorrer(page.controls) if getattr(c, "content", None) == "Dividir cuenta")
    dividir.on_click(None)
    dlg = _dialogs(page)[-1]
    textos = _sin_controles_descuento(dlg)
    assert any("tarjeta Descuento" in t for t in textos)
    montos = [c for c in _recorrer([dlg.content])
              if isinstance(c, ft.TextField) and c.label == "Monto"]
    for campo in montos:
        campo.value = "1.350"
        campo.on_change(None)
    cobrar = next(c for c in _recorrer([dlg.content])
                  if isinstance(c, ft.FilledButton) and c.content == "Cobrar")
    assert cobrar.disabled is True
