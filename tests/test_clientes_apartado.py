"""Apartado Clientes (reemplaza Fiados) y selector compacto en la venta."""

import asyncio

import flet as ft

from core import config as core_config
from core import fiado_service as fs
from core import product_service as ps
from core import sales_service, ticket_service as ts
from flet_app import main as pos_main
from flet_app.backend import LocalBackend
from flet_app.fiados_view import ClientesView
from flet_app.theme import get_theme
from tests.test_flet_reportes_config import FakePage, _pestanas


def _recorrer(controles):
    for c in controles or []:
        yield c
        yield from _recorrer(getattr(c, "controls", None))
        contenido = getattr(c, "content", None)
        if contenido is not None and not isinstance(contenido, str):
            yield from _recorrer([contenido])
        if isinstance(c, ft.ListTile):
            yield from _recorrer([c.title, c.subtitle, c.trailing])


def _textos(controles):
    textos = [c.value for c in _recorrer(controles) if isinstance(getattr(c, "value", None), str)]
    textos += [c.content for c in _recorrer(controles) if isinstance(getattr(c, "content", None), str)]
    return textos


def _boton(controles, texto):
    return next(c for c in _recorrer(controles) if getattr(c, "content", None) == texto)


def _vender(cliente_id, price=2000, medio="efectivo"):
    pid = ps.create_product(f"Prod-{price}-{medio}", price, stock=10)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 1, price)
    ts.set_ticket_cliente(tid, cliente_id)
    return sales_service.cobrar_ticket(tid, pay_method=medio)[0]


def _vista(page=None, fiados=True, on_usar=None):
    page = page or FakePage()
    vista = ClientesView(page, get_theme("lila"), LocalBackend(),
                         fiados_enabled=lambda: fiados, on_usar_cliente=on_usar)
    vista.load_data()
    return page, vista


def test_historial_trae_ventas_asociadas_en_cualquier_medio(temp_db):
    cid = fs.create_cliente("Juana")
    _vender(cid, 2000, "efectivo")
    _vender(cid, 3000, "fiado")
    h = fs.historial(cid)
    assert [v["pay_method"] for v in h["ventas"]] == ["fiado", "efectivo"]
    assert [v["total"] for v in h["ventas"]] == [3000, 2000]
    assert len(h["compras"]) == 1  # compras fiadas sigue siendo solo fiado


def test_apartado_lista_todos_ficha_sin_ojo(temp_db):
    ana = fs.create_cliente("Ana", "+56 9 1111 2222", "Prefiere pan amasado")
    fs.create_cliente("Bruno")
    _vender(ana, 5000, "fiado")
    _vender(ana, 2000, "debito")
    usados = []
    _page, vista = _vista(on_usar=usados.append)
    assert [t.title.value for t in vista.lista.controls] == ["Ana", "Bruno"]
    assert vista.lista.controls[0].trailing.content.value == "Debe $5.000"
    assert vista.lista.controls[1].trailing.content.value == "Sin deuda"

    vista.search.value = "amasado"  # busca también por nota
    vista.load_data()
    assert [t.title.value for t in vista.lista.controls] == ["Ana"]
    vista.search.value = ""
    vista.load_data()

    vista.lista.controls[0].on_click(None)
    textos = _textos(vista.detalle.controls)
    assert "Ana" in textos and "Debe $5.000" in textos
    assert any("pan amasado" in t for t in textos)
    assert any("Última compra" in t for t in textos)
    assert any("Débito" in t for t in textos)
    _boton(vista.detalle.controls, "Usar en el ticket actual").on_click(None)
    assert usados == [ana]

    # Sin ojito: nombre, teléfono, nota y deuda siempre visibles.
    assert not hasattr(vista, "ojo_btn")
    textos = _textos([vista.lista, vista.detalle])
    assert "Ana" in textos and "Bruno" in textos
    assert any("amasado" in t for t in textos)
    assert any("1111" in t for t in textos)
    assert any("$5.000" in t for t in textos)
    assert "Cliente oculto" not in textos


def test_apartado_nuevo_y_editar_cliente(temp_db):
    page, vista = _vista()
    vista.nuevo_btn.on_click(None)
    (dlg,) = [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open]
    nombre, telefono, notas, _error = dlg.content.controls
    nombre.value, telefono.value, notas.value = "Vecina", "+56 9 9999 8888", "Alergia al maní"
    _boton(dlg.actions, "Guardar").on_click(None)
    (vecina,) = fs.list_clientes("Vecina")
    assert vecina["notas"] == "Alergia al maní" and dlg.open is False
    assert "Vecina" in _textos(vista.detalle.controls)

    _boton(vista.detalle.controls, "Editar").on_click(None)
    (dlg,) = [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open]
    dlg.content.controls[2].value = "Sin sal"
    _boton(dlg.actions, "Guardar").on_click(None)
    assert fs.get_cliente(vecina["id"])["notas"] == "Sin sal"


def test_fiados_apagado_clientes_visible_y_abono_sigue(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    debe = fs.create_cliente("Rosa")
    _vender(debe, 3000, "fiado")  # la deuda nace con fiados encendidos
    al_dia = fs.create_cliente("Luz", notas="Solo notas")
    core_config.save_config({**core_config.DEFAULT_CONFIG, "fiados_enabled": False})
    page = FakePage()
    pos_main.main(page)
    tabs = _pestanas(page)
    assert "Clientes" in tabs and "Fiados" not in tabs
    assert tabs["Clientes"].visible is True

    _page, vista = _vista(fiados=False)
    vista.show_detalle(debe)
    textos = _textos(vista.detalle.controls)
    assert "Debe $3.000" in textos
    assert _boton(vista.detalle.controls, "Registrar abono").disabled is False
    vista.show_detalle(al_dia)
    textos = _textos(vista.detalle.controls)
    assert "Nota: Solo notas" in textos and "Sin deuda" not in textos
    assert not any(getattr(c, "content", None) == "Registrar abono"
                   for c in _recorrer(vista.detalle.controls))


def test_venta_elegir_crear_y_quitar_cliente(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    cid = fs.create_cliente("Juana")
    page = FakePage()
    pos_main.main(page)
    (ticket,) = ts.list_open_tickets()

    _boton(page.controls, "Elegir cliente").on_click(None)
    (dlg,) = [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open]
    lista = dlg.content.controls[1]
    lista.controls[0].on_click(None)
    assert ts.get_ticket(ticket["id"])["cliente_fiado_id"] == cid
    assert "Juana" in _textos(page.controls)

    _boton(page.controls, "Quitar").on_click(None)
    assert ts.get_ticket(ticket["id"])["cliente_fiado_id"] is None

    _boton(page.controls, "+ Nuevo").on_click(None)
    (dlg,) = [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open]
    nombre, telefono, notas, _error = dlg.content.controls
    nombre.value, notas.value = "Nuevo Vecino", "Toca el timbre"
    _boton(dlg.actions, "Guardar").on_click(None)
    (nuevo,) = fs.list_clientes("Nuevo Vecino")
    assert ts.get_ticket(ticket["id"])["cliente_fiado_id"] == nuevo["id"]
    assert "Nuevo Vecino" in _textos(page.controls)


def test_nav_clientes_y_usar_en_ticket_vuelve_al_pos(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    cid = fs.create_cliente("Juana")
    page = FakePage()
    pos_main.main(page)
    tabs = _pestanas(page)
    assert "Clientes" in tabs and "Fiados" not in tabs
    asyncio.run(tabs["Clientes"].on_click(None))
    assert "Clientes" in _textos(page.controls)
    # La ficha ofrece usarlo en el ticket y vuelve a la venta con él elegido.
    fila = next(c for c in _recorrer(page.controls)
                if isinstance(c, ft.ListTile) and c.data == cid)
    fila.on_click(None)
    _boton(page.controls, "Usar en el ticket actual").on_click(None)
    (ticket,) = ts.list_open_tickets()
    assert ts.get_ticket(ticket["id"])["cliente_fiado_id"] == cid
    assert "Juana" in _textos(page.controls) and "Quitar" in _textos(page.controls)


def test_deudores_en_rojo_primero_y_pastillas(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    chico = fs.create_cliente("Deudor Chico")
    grande = fs.create_cliente("Deudor Grande")
    fs.create_cliente("Al Día")
    _vender(chico, 1000, "fiado")
    _vender(grande, 9000, "fiado")
    _page, vista = _vista()
    filas = vista.lista.controls
    assert [f.title.value for f in filas] == ["Deudor Grande", "Deudor Chico", "Al Día"]
    assert filas[0].bgcolor == "#fdecea" and filas[0].leading.bgcolor == "#c0392b"
    assert filas[0].trailing.bgcolor == "#c0392b"
    assert filas[0].trailing.content.value == "Debe $9.000"
    assert filas[2].bgcolor is None and filas[2].leading is None
    assert filas[2].trailing.content.value == "Sin deuda"

    vista.show_detalle(grande)
    assert "Debe $9.000" in _textos(vista.detalle.controls)
    assert not hasattr(vista, "ojo_btn")
    assert any("$9.000" in t for t in _textos([vista.lista, vista.detalle]))

    # En la venta: pastilla suave si debe, nada si no debe; diálogo con deudores primero.
    page = FakePage()
    pos_main.main(page)
    _boton(page.controls, "Elegir cliente").on_click(None)
    (dlg,) = [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open]
    lista = dlg.content.controls[1].controls
    assert [f.title.value for f in lista] == ["Deudor Grande", "Deudor Chico", "Al Día"]
    assert lista[0].trailing.content.value == "Debe $9.000"
    assert lista[2].trailing is None
    lista[0].on_click(None)
    assert "Debe $9.000" in _textos(page.controls)
    _boton(page.controls, "Quitar").on_click(None)
    assert "Debe $9.000" not in _textos(page.controls)


def _lupa(controles):
    return next(c for c in _recorrer(controles)
                if isinstance(c, ft.IconButton) and c.tooltip == "Buscar cliente")


def test_lupa_en_venta_busca_y_elige(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    ana = fs.create_cliente("Ana", "+56 9 1111 2222", "Prefiere pan amasado")
    fs.create_cliente("Bruno", "+56 9 3333 4444", "Sin sal")
    _vender(ana, 5000, "fiado")
    page = FakePage()
    pos_main.main(page)
    (ticket,) = ts.list_open_tickets()

    _lupa(page.controls).on_click(None)
    (dlg,) = [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open]
    assert dlg.title.value == "Buscar cliente"
    buscar, lista, _error = dlg.content.controls
    assert buscar.autofocus is True
    # Deudores primero, con pastilla roja «Debe $X».
    assert [f.title.value for f in lista.controls] == ["Ana", "Bruno"]
    assert lista.controls[0].trailing.content.value == "Debe $5.000"

    for texto, esperado in (("bruno", ["Bruno"]), ("3333", ["Bruno"]),
                            ("amasado", ["Ana"])):  # nombre, teléfono, nota
        buscar.value = texto
        buscar.on_change(None)
        assert [f.title.value for f in lista.controls] == esperado

    buscar.value = "zzz"
    buscar.on_change(None)
    assert lista.controls[0].value == "No se encontró ningún cliente con ese texto"

    # Cancelar no cambia nada.
    _boton(dlg.actions, "Cancelar").on_click(None)
    assert dlg.open is False
    assert ts.get_ticket(ticket["id"])["cliente_fiado_id"] is None

    # Elegir desde la lupa deja el cliente en el ticket.
    _lupa(page.controls).on_click(None)
    (dlg,) = [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open]
    buscar, lista, _error = dlg.content.controls
    buscar.value = "ana"
    buscar.on_change(None)
    lista.controls[0].on_click(None)
    assert dlg.open is False
    assert ts.get_ticket(ticket["id"])["cliente_fiado_id"] == ana
    assert "Ana" in _textos(page.controls) and "Debe $5.000" in _textos(page.controls)


def test_lupa_en_fiado_elige_existente(temp_db, tmp_path, monkeypatch):
    from tests.test_usuarios_w import _main
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    ana = fs.create_cliente("Ana", "+56 9 1111 2222", "Pan amasado")
    _vender(ana, 4000, "fiado")
    pid = ps.create_product("Prod lupa", 2500, stock=10)
    page = _main()
    (actual,) = ts.list_open_tickets()
    ts.add_item(actual["id"], pid, 1, 2500)

    cobrar = next(c for c in _recorrer(page.controls)
                  if str(getattr(c, "content", "")).startswith("Cobrar")
                  or str(getattr(getattr(c, "content", None), "value", "")).startswith("Cobrar"))
    cobrar.on_click(None)
    (dlg,) = [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open]
    metodo = next(c for c in dlg.content.controls if c.__class__.__name__ == "SelectorPagos")
    metodo.value = "fiado"
    asyncio.run(metodo.on_change(None))
    fiado_box = dlg.content.controls[dlg.content.controls.index(metodo) + 2]
    _titulo, bloque_existente, _sep, bloque_nuevo = fiado_box.content.controls
    existente = bloque_existente.content.controls[1]
    _tit, nuevo, tel = bloque_nuevo.content.controls
    nuevo.value, tel.value = "Escrito", "+56900000000"
    nuevo.on_change(None)
    assert existente.value is None

    _lupa([fiado_box]).on_click(None)
    abiertos = [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open]
    buscador = abiertos[-1]
    assert buscador.title.value == "Buscar cliente"
    buscar, lista, _error = buscador.content.controls
    buscar.value = "amasado"
    buscar.on_change(None)
    assert [f.title.value for f in lista.controls] == ["Ana"]
    assert lista.controls[0].trailing.content.value == "Debe $4.000"
    lista.controls[0].on_click(None)
    assert buscador.open is False and dlg.open is True
    assert existente.value == str(ana)
    assert nuevo.value == "" and tel.value == ""  # exclusión mutua
    assert bloque_nuevo.opacity < 1 and bloque_existente.opacity == 1
    assert dlg.actions[0].disabled is False
