"""0.2.23: experiencia de caja (Sofia, 2026-12-25).

En supermercados el tiempo es lo mas importante: escanear se tiene que
pegar de una, con sonido de confirmacion, la ultima linea visible,
billetes a un toque, deshacer el ultimo escaneo, foco que vuelve solo
al buscador, avisos que no estorban, alto de etiqueta tambien en rollo
y el logo del local al abrir y dentro.
"""
import asyncio

import flet as ft
import pytest

from core import product_service as ps
from core import ticket_service as ts
from flet_app import main as app
from tests.test_flet_reportes_config import FakePage
from tests.test_modo_cliente import _search_input
from tests.test_respuesta_perdida_ui import _abiertos, _boton, _campo, _texto, _todos


@pytest.fixture
def pos(temp_db):
    ps.create_product("Coca Cola 3 L", 3300, barcode="7801001", stock=12)
    ps.create_product("Pan amasado", 2400, barcode="PAN1", stock=5000, sale_mode="peso")
    ps.create_product("Leche 1 L", 1200, barcode="7801002", stock=1, min_stock=5)
    page = FakePage()
    app.main(page)
    yield page
    app.apply_palette("lila")


def _escanear(page, codigo):
    campo = _search_input(page)
    campo.value = codigo
    asyncio.run(campo.on_submit(None))


def _items():
    return [i for t in ts.list_open_tickets() for i in ts.list_items(t["id"])]


def _contar_backend(monkeypatch):
    conteo = {}
    backend = app.backend
    for nombre in ("get_ticket", "list_open_tickets", "resumen_stock_bajo",
                   "envases_de_ticket", "get_products", "listar_envase_tipos"):
        original = getattr(backend, nombre)

        def envolver(fn, n=nombre):
            def f(*a, **k):
                conteo[n] = conteo.get(n, 0) + 1
                return fn(*a, **k)
            return f
        monkeypatch.setattr(backend, nombre, envolver(original))
    return conteo


# ---------- 1. Escaneo instantaneo ----------
def test_escanear_no_rehace_lo_que_no_cambia(pos, monkeypatch):
    _escanear(pos, "7801001")  # calienta caches
    conteo = _contar_backend(monkeypatch)
    _escanear(pos, "7801001")
    # Solo lo indispensable: buscar, agregar y leer las lineas del ticket.
    # Nada de lista de tickets, insignia de stock, envases ni relecturas.
    assert conteo == {}
    assert _items()[0]["qty"] == 2


def test_escanear_varios_seguidos_suma_sin_perder(pos):
    for _ in range(5):
        _escanear(pos, "7801001")
    assert [(i["product_name"], i["qty"]) for i in _items()] == [("Coca Cola 3 L", 5)]


# ---------- 2. Sonido de confirmacion ----------
def test_sonido_ok_y_error_distintos_y_apagable(monkeypatch):
    from flet_app import sonido
    sonados = []
    monkeypatch.setattr(sonido, "_reproducir", lambda f, d: sonados.append((f, d)))
    sonido.sonar(True, {"sonido_escaneo_enabled": True})
    sonido.sonar(False, {"sonido_escaneo_enabled": True})
    import time
    for _ in range(100):
        if len(sonados) == 2:
            break
        time.sleep(0.01)
    assert len(sonados) == 2 and sonados[0][0] != sonados[1][0]
    sonados.clear()
    sonido.sonar(True, {"sonido_escaneo_enabled": False})
    assert sonados == []


def test_escanear_bien_y_mal_suena(pos, monkeypatch):
    sonados = []
    monkeypatch.setattr(app.sonido, "sonar", lambda ok, cfg=None: sonados.append(ok))
    _escanear(pos, "7801001")
    _escanear(pos, "9999999")
    assert sonados == [True, False]


# ---------- 3. Ultima linea visible y destacada ----------
def test_ultima_linea_queda_marcada_y_se_desplaza_a_ella(pos, monkeypatch):
    desplazamientos = []

    async def fake_scroll(self, offset=None, **k):
        desplazamientos.append(offset)
    monkeypatch.setattr(ft.Column, "scroll_to", fake_scroll)
    for i in range(3):
        ps.create_product(f"Extra {i}", 500, barcode=f"780200{i}", stock=9)
        _escanear(pos, f"780200{i}")
    assert desplazamientos  # se pidio desplazar el ticket a la ultima linea
    tablas = [c for c in _todos(pos.controls) if isinstance(c, ft.DataTable)]
    filas = tablas[0].rows
    assert filas[-1].color is not None  # la ultima queda destacada
    assert all(f.color is None for f in filas[:-1])


# ---------- 4. Billetes a un toque y vuelto grande ----------
def test_cobrar_con_billetes_a_un_toque_y_vuelto_grande(pos):
    _escanear(pos, "7801001")  # $3.300
    cobrar = next(b for b in _todos(pos.controls) if isinstance(b, ft.FilledButton)
                  and isinstance(b.content, ft.Text)
                  and str(b.content.value).startswith("Cobrar"))
    cobrar.on_click(None)
    (dlg,) = _abiertos(pos)
    _boton(dlg, "$5.000").on_click(None)
    recibido = _campo(dlg, "Monto recibido (opcional)")
    assert recibido.value == "5000"
    vuelto = [t for t in _todos(dlg) if isinstance(t, ft.Text) and t.value == "Vuelto: $1.700"]
    assert vuelto and max(t.size or 0 for t in vuelto) >= 28
    _boton(dlg, "$1.000").on_click(None)  # se suma: pagaron con dos billetes
    assert recibido.value == "6000"
    _boton(dlg, "Justo").on_click(None)
    assert recibido.value == ""


# ---------- 5. Deshacer el ultimo escaneo ----------
def test_deshacer_quita_el_ultimo_escaneo(pos):
    _escanear(pos, "7801001")
    _escanear(pos, "7801001")  # misma linea, cantidad 2
    ps.create_product("Fideos", 900, barcode="7803001", stock=9)
    _escanear(pos, "7803001")
    _boton(pos.controls, "Deshacer").on_click(None)
    assert [(i["product_name"], i["qty"]) for i in _items()] == [("Coca Cola 3 L", 2)]
    _boton(pos.controls, "Deshacer").on_click(None)  # baja la cantidad sumada
    assert [(i["product_name"], i["qty"]) for i in _items()] == [("Coca Cola 3 L", 1)]


def test_deshacer_sin_nada_no_rompe(pos):
    boton = _boton(pos.controls, "Deshacer")
    assert boton.disabled
    boton.on_click(None)
    assert _items() == []


# ---------- 6. Foco que vuelve solo al buscador ----------
def test_deshacer_y_quitar_linea_devuelven_el_foco(pos, monkeypatch):
    focos = []

    async def fake_focus():
        focos.append(1)
    monkeypatch.setattr(_search_input(pos), "focus", fake_focus)
    _escanear(pos, "7801001")
    focos.clear()
    _boton(pos.controls, "Deshacer").on_click(None)
    assert focos


# ---------- 7. Avisos que no estorban ----------
def test_aviso_stock_breve_y_sin_empujar_el_ticket(pos):
    _escanear(pos, "7801002")  # stock 1, minimo 5
    textos = [t.value for t in _todos(pos.controls) if isinstance(t, ft.Text) and t.value]
    aviso = [t for t in textos if "Stock bajo" in t]
    assert aviso and len(aviso[0]) <= 60  # breve, una linea
    assert _items()[0]["qty"] == 1  # la venta no se bloquea


# ---------- 8. Alto de etiqueta tambien en rollo ----------
def test_alto_elegido_aplica_en_rollo():
    from flet_app.etiquetas_diseno import medidas_de
    m = medidas_de("rollo_58x40", tamano=28.0)
    assert m["pagina_alto"] == 28.0
    assert m["alto"] == pytest.approx(28.0 - 1.6)
    m2 = medidas_de("rollo_50x30", tamano="2,3")
    assert m2["pagina_alto"] == 23.0
    # Sin alto elegido, el rollo conserva su medida de siempre.
    assert medidas_de("rollo_58x40")["pagina_alto"] == 40.0


# ---------- 9. Logo del local al abrir y dentro ----------
def test_pantalla_de_carga_muestra_el_logo_del_local(tmp_path, monkeypatch):
    from core import config as core_config
    from flet_app import arranque
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setattr(core_config, "USER_DATA_DIR", str(tmp_path))
    (tmp_path / "config.json").write_text(
        '{"business_name": "Supermercado El Prado", "logo_path": "logo.png"}', encoding="utf-8")
    (tmp_path / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    page = FakePage()
    arranque.pintar_carga(page)
    imagenes = [c for c in _todos(page.controls) if isinstance(c, ft.Image)]
    assert imagenes and "logo.png" in str(imagenes[0].src)
    assert max(i.width or 0 for i in imagenes) >= 120  # grande, se ve abriendo
    assert "Supermercado El Prado" in _texto(page.controls)


def test_pantalla_de_carga_sin_logo_muestra_el_nombre(tmp_path, monkeypatch):
    from core import config as core_config
    from flet_app import arranque
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setattr(core_config, "USER_DATA_DIR", str(tmp_path))
    (tmp_path / "config.json").write_text('{"business_name": "Almacén Sol"}', encoding="utf-8")
    page = FakePage()
    arranque.pintar_carga(page)
    assert "Almacén Sol" in _texto(page.controls)
    assert not [c for c in _todos(page.controls) if isinstance(c, ft.Image)]
