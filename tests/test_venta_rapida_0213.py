"""0.2.13: venta mas rapida en caja, a pedido del local.

1. Tras cobrar no sale el cuadro «Venta cobrada» que habia que cerrar con
   Aceptar en cada venta, ni aviso en la pantalla: el vuelto queda en «Último
   comprobante» y el foco vuelve a la barra de busqueda.
2. La barra de busqueda queda siempre en el mismo lugar: la zona de
   resultados tiene alto fijo y el foco vuelve solo tras hacer clic fuera.
3. Codigos cortos con letras («HUE» para huevos) se guardan, se importan y
   se buscan escribiendo «hue» en minusculas.
"""
import asyncio
import types

import flet as ft
import pytest

from core import config as core_config
from core import product_backup_service as pbs
from core import product_service as ps
from core import ticket_service as ts
from flet_app import main as pos_main
from tests.test_modo_cliente import FakePage, _cobrar_btn, _dialogs, _search_input
from tests.test_rendimiento import _controles


def _textos(page):
    return [c.value for c in _controles(page.controls)
            if isinstance(c, ft.Text) and c.value]


def _abrir_pos(tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    page = FakePage()
    pos_main.main(page)
    return page


def _cobrar_efectivo(page, recibido="5000"):
    _cobrar_btn(page).on_click(None)
    (dlg,) = _dialogs(page)
    campo = next(c for c in _controles(dlg)
                 if isinstance(c, ft.TextField) and str(c.label).startswith("Monto recibido"))
    campo.value = recibido
    campo.on_change(None)
    asyncio.run(campo.on_submit(None))


def _ultimo(page):
    """Lo que dice «Último comprobante»: ahi queda el vuelto, sin aviso en la pantalla de venta."""
    assert not any("cobrada" in t for t in _textos(page))
    btn = next(c for c in _controles(page.controls)
               if isinstance(c, ft.TextButton) and c.content == "Último comprobante")
    assert btn.visible
    btn.on_click(None)
    dlg = _dialogs(page)[-1]
    dlg.open = False
    page.overlay.remove(dlg)
    return dlg.content.value


# ---------- 1. Sin cuadro tras cobrar ----------
def test_cobrar_no_abre_cuadro_y_el_vuelto_queda_en_ultimo_comprobante(temp_db, tmp_path, monkeypatch):
    ps.create_product("Rubia", 1500, barcode="7801", stock=10)
    page = _abrir_pos(tmp_path, monkeypatch)
    buscador = _search_input(page)
    buscador.value = "7801"
    asyncio.run(buscador.on_submit(None))
    _cobrar_efectivo(page)
    assert _dialogs(page) == []  # nada que cerrar con Aceptar
    assert "Venta 1 cobrada. Vuelto: $3.500" in _ultimo(page)
    # Ticket nuevo y vacio, listo para el siguiente cliente.
    assert ts.list_items(ts.list_open_tickets()[0]["id"]) == []


def test_tres_ventas_seguidas_sin_tocar_aceptar(temp_db, tmp_path, monkeypatch):
    ps.create_product("Rubia", 1000, barcode="7801", stock=10)
    page = _abrir_pos(tmp_path, monkeypatch)
    buscador = _search_input(page)
    for _ in range(3):
        buscador.value = "7801"
        asyncio.run(buscador.on_submit(None))
        _cobrar_efectivo(page, recibido="1000")
        assert _dialogs(page) == []
    assert "Venta 3 cobrada" in _ultimo(page)


def test_monto_recibido_vacio_es_pago_justo(temp_db, tmp_path, monkeypatch):
    """Sofia 21:27: vacío = pagaron el mínimo; botones habilitados, vuelto $0."""
    ps.create_product("Rubia", 1500, barcode="7801", stock=10)
    page = _abrir_pos(tmp_path, monkeypatch)
    buscador = _search_input(page)
    buscador.value = "7801"
    asyncio.run(buscador.on_submit(None))
    _cobrar_btn(page).on_click(None)
    (dlg,) = _dialogs(page)
    campo = next(c for c in _controles(dlg) if isinstance(c, ft.TextField) and str(c.label).startswith("Monto recibido"))
    assert not (campo.value or "").strip()
    botones = [c for c in dlg.actions if isinstance(c, (ft.FilledButton, ft.OutlinedButton))]
    assert botones and all(not b.disabled for b in botones)
    asyncio.run(campo.on_submit(None))  # Enter sin monto: cobra justo
    assert _dialogs(page) == []
    assert "Vuelto: $0" in _ultimo(page)


def test_monto_recibido_menor_bloquea_y_exacto_cobra(temp_db, tmp_path, monkeypatch):
    ps.create_product("Rubia", 1500, barcode="7801", stock=10)
    page = _abrir_pos(tmp_path, monkeypatch)
    buscador = _search_input(page)
    buscador.value = "7801"
    asyncio.run(buscador.on_submit(None))
    _cobrar_btn(page).on_click(None)
    (dlg,) = _dialogs(page)
    campo = next(c for c in _controles(dlg) if isinstance(c, ft.TextField) and str(c.label).startswith("Monto recibido"))
    campo.value = "1000"
    campo.on_change(None)
    botones = [c for c in dlg.actions if isinstance(c, (ft.FilledButton, ft.OutlinedButton))]
    assert all(b.disabled for b in botones)
    assert any("Faltan $500" in str(c.value) for c in _controles(dlg) if isinstance(c, ft.Text))
    campo.value = "1500"
    campo.on_change(None)
    assert all(not b.disabled for b in botones)
    asyncio.run(campo.on_submit(None))
    assert _dialogs(page) == []
    assert "Vuelto: $0" in _ultimo(page)


# ---------- 2. Barra siempre fija ----------
def test_la_zona_de_resultados_no_cambia_de_alto(temp_db, tmp_path, monkeypatch):
    ps.create_product("Cerveza Rubia", 1500, barcode="7801", stock=10)
    ps.create_product("Cerveza Negra", 1800, barcode="7802", stock=10)
    page = _abrir_pos(tmp_path, monkeypatch)
    buscador = _search_input(page)
    search_col = page.controls[0].controls[2].controls[1].content.controls[0].controls[0].content
    grid_box = search_col.controls[1]
    assert grid_box.visible is True
    alto = grid_box.height
    for texto in ("cerveza", "xyzzy", "", "rubia"):
        buscador.value = texto
        buscador.on_change(None)
        assert grid_box.visible is True and grid_box.height == alto
    # El texto escrito no se pierde al hacer clic en otro lado.
    buscador.value = "cerveza"
    buscador.on_change(None)
    buscador.on_blur(None)
    assert buscador.value == "cerveza"


def test_el_foco_vuelve_a_la_barra_tras_perderlo(temp_db, tmp_path, monkeypatch):
    ps.create_product("Rubia", 1500, barcode="7801", stock=10)
    page = _abrir_pos(tmp_path, monkeypatch)
    buscador = _search_input(page)
    enfocados = []

    async def fake_focus():
        enfocados.append(1)

    monkeypatch.setattr(buscador, "focus", fake_focus)
    tareas = []
    page.run_task = lambda fn: tareas.append(fn)
    buscador.on_blur(None)
    assert len(tareas) == 1
    asyncio.run(tareas[0]())
    assert enfocados == [1]


# ---------- 3. Codigo corto con letras: HUE ----------
def test_codigo_hue_se_busca_como_hue(temp_db):
    pid = ps.create_product("Huevos docena", 3000, barcode="HUE", stock=10)
    assert ps.get_product(pid)["barcode"] == "HUE"
    for escrito in ("hue", "Hue", "HUE", " hue "):
        encontrado = ps.find_product_by_exact_code_or_name(escrito)
        assert encontrado is not None and encontrado["id"] == pid, escrito
    # La busqueda por texto (grilla) tambien lo encuentra en minusculas.
    assert [p["id"] for p in ps.list_products("hue", excluir_comun=True)] == [pid]


def test_hue_y_hue_no_pueden_ser_dos_productos(temp_db):
    ps.create_product("Huevos docena", 3000, barcode="HUE", stock=10)
    with pytest.raises(ValueError):
        ps.create_product("Huevos bandeja", 5000, barcode="hue", stock=10)
    otro = ps.create_product("Pan", 1000, barcode="PAN", stock=10)
    with pytest.raises(ValueError):
        ps.update_product(otro, barcode="hue")


def test_codigo_hue_se_importa_y_actualiza_sin_duplicar(temp_db, tmp_path):
    ps.create_product("Huevos docena", 3000, barcode="HUE", stock=10)
    cab = "Nombre;PrecioVenta;PrecioCompra;CodigoBarras;Stock;StockMinimo;Categoria;Activo;ModoVenta\n"
    path = tmp_path / "productos.csv"
    path.write_text(cab + "Huevos docena;3200;;hue;;;;\n", encoding="utf-8")
    analisis = pbs.analizar_importacion(pbs.leer_filas_importacion(str(path)))
    assert analisis["errores"] == []
    assert analisis["actualizados"] == 1 and analisis["nuevos"] == 0
    # Y en el archivo, HUE + hue es codigo repetido.
    path.write_text(cab + "Huevos docena;3000;;HUE;;;;\nHuevos bandeja;5000;;hue;;;;\n",
                    encoding="utf-8")
    analisis2 = pbs.analizar_importacion(pbs.leer_filas_importacion(str(path)))
    assert len(analisis2["errores"]) == 1
    assert "repetido" in analisis2["errores"][0]["motivo"]


def test_escribir_hue_y_enter_agrega_al_ticket(temp_db, tmp_path, monkeypatch):
    ps.create_product("Huevos docena", 3000, barcode="HUE", stock=10)
    page = _abrir_pos(tmp_path, monkeypatch)
    buscador = _search_input(page)
    buscador.value = "hue"
    asyncio.run(buscador.on_submit(None))
    (ticket,) = ts.list_open_tickets()
    items = ts.list_items(ticket["id"])
    assert [i["product_name"] for i in items] == ["Huevos docena"]
    assert buscador.value == ""


def test_numeral_codigo_encuentra_hue_y_avisa_si_no_existe(temp_db, tmp_path, monkeypatch):
    """Sofia: «#hue» busca por código exacto HUE; sin # sigue como hoy."""
    ps.create_product("Huevos docena", 3500, barcode="HUE", stock=10)
    page = _abrir_pos(tmp_path, monkeypatch)
    buscador = _search_input(page)
    for texto in ("#hue", "#HUE", "hue"):
        buscador.value = texto
        asyncio.run(buscador.on_submit(None))
        items = ts.list_items(ts.list_open_tickets()[0]["id"])
        assert items and items[0]["product_name"] == "Huevos docena", texto
        # limpiar ticket para la siguiente vuelta
        for it in items:
            ts.remove_item(it["id"])
    buscador.value = "#inexistente"
    asyncio.run(buscador.on_submit(None))
    assert ts.list_items(ts.list_open_tickets()[0]["id"]) == []
    textos = [str(c.value) for c in _controles(page.controls) if isinstance(c, ft.Text)]
    dialogos = _dialogs(page)
    textos += [str(c.value) for d in dialogos for c in _controles(d) if isinstance(c, ft.Text)]
    assert any("Código no encontrado" in t and "#inexistente" in t for t in textos)
    assert not any("Crear producto" in t for t in textos)
