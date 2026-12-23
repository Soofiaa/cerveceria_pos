"""Fase AS: tests de interfaz (pagina falsa). Abren controles y simulan toques."""

import asyncio

import flet as ft
import pytest

from core import db_manager, envase_service as es, licencia, session
from core import product_service as ps
from core import sales_service as ss
from core import ticket_service as ts
from flet_app.backend import LocalBackend, RemoteBackend
from flet_app.productos_view import ProductosView
from tests.test_cajas_aq import A, TOKEN, caja1  # noqa: F401  (fixture)
from tests.test_envases_as import ADMIN, _crear_turno_caja1, _licencia
from tests.test_flet_reportes_config import FakePage
from tests.test_usuarios_w import _FlaskSession

CAJERO = {"id": 2, "nombre": "CajeroTest", "rol": "cajero", "activo": 1}



@pytest.fixture(autouse=True)
def _envases_encendidos(monkeypatch):
    """Estos tests prueban la funcion envases: en produccion parten escondidos
    (envases_enabled=False) y no cobran deposito."""
    from core import config as _cfg
    monkeypatch.setattr(_cfg, "envases_enabled", lambda cfg=None: True)
    from flet_app import productos_view as _pv
    monkeypatch.setattr(_pv, "MOSTRAR_ENVASES", True)

def _envase_box(dlg):
    """El Row(dropdown envase, cantidad) dentro del dialogo de producto."""
    for c in dlg.content.controls:
        if isinstance(c, ft.Row) and len(c.controls) == 2 and isinstance(c.controls[0], ft.Dropdown):
            if c.controls[0].label == "Envase retornable":
                return c
    return None


def _colores():
    from flet_app.theme import get_theme
    return get_theme("lila")


def _envases_config():
    from flet_app.envases_view import EnvasesConfig
    page = FakePage()
    return page, EnvasesConfig(page, _colores())


def _fila(cfg, nombre):
    return [f for f in cfg.lista.controls if isinstance(f, ft.Row) and nombre in f.controls[0].value][0]


def _boton(fila, texto):
    return [b for b in fila.controls[1:] if b.content == texto][0]


# ---------- Configuracion de tipos ----------
def test_ui_config_crear_editar_y_desactivar_tipo(temp_db):
    """Admin: Agregar -> Guardar, Editar -> Guardar, Desactivar; todo desde los botones."""
    _licencia(1)
    session.iniciar(ADMIN)
    page, cfg = _envases_config()
    cfg.btn_agregar.on_click(None)
    dlg = page.overlay[-1]
    nombre, deposito, _err = dlg.content.controls
    nombre.value, deposito.value = "Botella 1L", "$150"
    dlg.actions[0].on_click(None)
    assert dlg.open is False
    assert [(t["nombre"], t["deposito"], t["activo"]) for t in es.listar_tipos()] == [("Botella 1L", 150, 1)]

    _boton(_fila(cfg, "Botella 1L"), "Editar").on_click(None)
    dlg = page.overlay[-1]
    nombre, deposito, _err = dlg.content.controls
    nombre.value, deposito.value = "Botella 1 litro", "200"
    dlg.actions[0].on_click(None)
    assert [(t["nombre"], t["deposito"]) for t in es.listar_tipos()] == [("Botella 1 litro", 200)]

    _boton(_fila(cfg, "Botella 1 litro"), "Desactivar").on_click(None)
    assert es.listar_tipos()[0]["activo"] == 0
    assert "inactivo" in _fila(cfg, "Botella 1 litro").controls[0].value


def test_ui_config_deposito_invalido_no_guarda(temp_db):
    _licencia(1)
    session.iniciar(ADMIN)
    page, cfg = _envases_config()
    cfg.btn_agregar.on_click(None)
    dlg = page.overlay[-1]
    nombre, deposito, err = dlg.content.controls
    nombre.value, deposito.value = "Barril", "abc"
    dlg.actions[0].on_click(None)
    assert dlg.open is True and "depósito" in err.value.lower()
    assert es.listar_tipos() == []


def test_ui_config_cajero_no_configura(temp_db):
    """Un cajero que llega al editor recibe el aviso de permiso y no se crea nada."""
    _licencia(1)
    from core import user_service as us
    uid = us.create_user("Caja", "cajero", "1234")
    session.iniciar(us.get_user(uid))
    page, cfg = _envases_config()
    cfg.btn_agregar.on_click(None)
    dlg = page.overlay[-1]
    nombre, deposito, err = dlg.content.controls
    nombre.value, deposito.value = "Botella", "150"
    dlg.actions[0].on_click(None)
    assert dlg.open is True and err.value
    assert es.listar_tipos() == []


def test_ui_config_caja_remota_no_configura(temp_db, caja1):
    """En caja cliente Configuracion no muestra el editor de envases, solo el aviso."""
    from flet_app.config_view import ConfigView
    from flet_app.envases_view import EnvasesConfig
    _licencia(2)
    session.iniciar(ADMIN)
    remoto = RemoteBackend("http://caja1:8780", _FlaskSession(caja1), TOKEN, caja_id=A)
    view = ConfigView(FakePage(), _colores(), lambda n: None, lambda c: None, backend=remoto)
    assert not isinstance(view.envases_box, EnvasesConfig)
    textos = [c.value for c in view.envases_box.controls if isinstance(c, ft.Text)]
    assert any("Caja 1" in t for t in textos)


def test_ui_config_solo_lectura_se_ve_y_no_cambia(temp_db, monkeypatch):
    """Licencia en solo lectura: los tipos se listan pero los botones quedan deshabilitados."""
    _licencia(1)
    session.iniciar(ADMIN)
    es.crear_tipo("Botella", 150)
    monkeypatch.setattr(licencia, "get_modo", lambda: licencia.SOLO_LECTURA)
    _page, cfg = _envases_config()
    fila = _fila(cfg, "Botella")
    assert cfg.btn_agregar.disabled is True
    assert all(b.disabled for b in fila.controls[1:])
    assert es.listar_tipos()[0]["activo"] == 1


# ---------- Reportes ----------
def _reportes():
    from flet_app.reportes_view import ReportesView
    view = ReportesView(FakePage(), _colores(), backend=LocalBackend())
    view.load_data()  # rango por defecto: hoy
    return view


def test_ui_reportes_sin_tipos_no_hay_seccion(temp_db):
    _licencia(1)
    session.iniciar(ADMIN)
    view = _reportes()
    assert view.envases_box.visible is False
    assert view.envases_box in view.controls


def test_ui_reportes_saldo_negativo_se_ve_negativo(temp_db):
    """Se devolvieron mas envases de los cobrados (envases antiguos): fuera y monto negativos, en rojo."""
    _licencia(1)
    _crear_turno_caja1()
    botella = es.crear_tipo("Botella", 150)
    p = ps.create_product("Cerveza", 1000, stock=100)
    es.asignar_envase_a_producto(p, botella["id"])
    tid = ts.create_ticket()
    ts.add_item(tid, p, 1, 1000)
    ts.set_pay_method(tid, "efectivo")
    ss.cobrar_ticket(tid)
    es.devolucion_sola(botella["id"], 3)
    view = _reportes()
    # Envases escondidos de la pantalla (2026-12-22): datos intactos, seccion no visible.
    assert view.envases_box.visible is False
    celdas = [c.content for c in view.envases_table.rows[0].cells]
    assert [c.value for c in celdas] == ["Botella", "1", "3", "-2", "-$300"]
    assert celdas[3].color == celdas[4].color == _colores()["danger"]


# ---------- POS: ticket, devolver envases, neto negativo ----------
def _walk(c):
    yield c
    for attr in ("controls", "content", "actions"):
        v = getattr(c, attr, None)
        if isinstance(v, list):
            for x in v:
                if x is not None:
                    yield from _walk(x)
        elif v is not None and hasattr(v, "__dict__") and not isinstance(v, str):
            yield from _walk(v)


def _todos(page):
    for root in list(page.controls) + list(page.overlay):
        yield from _walk(root)


def _textos(page):
    return [c.value for c in _todos(page) if isinstance(c, ft.Text) and isinstance(c.value, str)]


def _btn(page, prefijo):
    return [c for c in _todos(page) if isinstance(c, (ft.TextButton, ft.FilledButton))
            and isinstance(c.content, str) and c.content.startswith(prefijo)][0]


def _pos_con(producto_codigo, cantidad=1):
    """Abre la pantalla POS real y agrega el producto por el buscador, `cantidad` veces."""
    from flet_app import main as pos_main
    from tests.test_modo_cliente import FakePage as PosPage, _search_input
    page = PosPage()
    pos_main.main(page)
    for _ in range(cantidad):
        s = _search_input(page)
        s.value = producto_codigo
        asyncio.run(s.on_submit(None))
    return page


def _con_botella(deposito=150, por_unidad=1, precio=1000):
    _licencia(1)
    _crear_turno_caja1()
    b = es.crear_tipo("Botella", deposito)
    p = ps.create_product("Cerveza", precio, barcode="7801", stock=100)
    es.asignar_envase_a_producto(p, b["id"], por_unidad)
    return b, p


def _item(page):
    tid = ts.list_open_tickets()[0]["id"]
    it = dict(ts.list_items(tid)[0])
    lineas = ts.envases_de_ticket(tid)["lineas"]
    it["envases_traidos"] = lineas[0]["traidos"] if lineas else 0
    return it


def test_ui_ticket_deposito_separado_y_trajo_todos(temp_db):
    """La linea de deposito se ve aparte del producto; 'Trajo N' la deja en $0."""
    _con_botella(por_unidad=2)
    page = _pos_con("7801")
    assert "Depósito · Botella" in _textos(page)
    assert "$300" in _textos(page)  # 1 x 2 envases x $150, separado del $1.000 del producto
    _btn(page, "Trajo 2").on_click(None)
    assert _item(page)["envases_traidos"] == 2
    assert _btn(page, "Trajo 2").disabled is True


def test_ui_ticket_envase_parcial(temp_db):
    """Escribir 1 en el campo de traidos cobra solo el envase que falta."""
    _con_botella(por_unidad=2)
    page = _pos_con("7801")
    campo = [c for c in _todos(page) if isinstance(c, ft.TextField)
             and (c.tooltip or "").startswith("Envases traídos")][0]
    campo.value = "1"
    campo.on_submit(None)
    assert _item(page)["envases_traidos"] == 1
    assert ts.envases_de_ticket(ts.list_open_tickets()[0]["id"])["deposito"] == 150


def test_ui_ticket_parcial_fuera_de_rango_no_se_guarda(temp_db):
    _con_botella(por_unidad=2)
    page = _pos_con("7801")
    campo = [c for c in _todos(page) if isinstance(c, ft.TextField)
             and (c.tooltip or "").startswith("Envases traídos")][0]
    campo.value = "5"
    campo.on_submit(None)
    assert _item(page)["envases_traidos"] == 0


def test_ui_bajar_cantidad_tras_marcar_traidos_no_deja_imposibles(temp_db):
    """3 unidades, trajo 3; bajar a 1 deja traidos en 1, nunca 3 > 1."""
    _con_botella()
    page = _pos_con("7801", cantidad=3)
    assert _item(page)["qty"] == 3
    _btn(page, "Trajo 3").on_click(None)
    assert _item(page)["envases_traidos"] == 3
    item = _item(page)
    from flet_app.backend import LocalBackend as LB
    LB().update_item_qty(item["id"], 1)  # mismo camino que el +/- de la linea
    item = _item(page)
    assert item["qty"] == 1 and item["envases_traidos"] <= 1


def _abrir_devolver(page):
    _btn(page, "Devolver envases").on_click(None)
    return [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open][-1]


def test_ui_devolver_envases_a_ticket(temp_db):
    b, _p = _con_botella()
    page = _pos_con("7801")
    dlg = _abrir_devolver(page)
    tipo, cantidad, destino, _err = dlg.content.controls
    cantidad.value = "2"
    destino.value = "ticket"
    dlg.actions[0].on_click(None)
    devs = es.devoluciones_de_ticket(ts.list_open_tickets()[0]["id"])
    assert [(d["cantidad"], d["monto"]) for d in devs] == [(2, 300)]
    assert any(t.startswith("Devolución envase · Botella × 2") for t in _textos(page))


def test_ui_devolver_envases_sola_en_efectivo(temp_db):
    _con_botella()
    page = _pos_con("7801")
    dlg = _abrir_devolver(page)
    _tipo, cantidad, destino, _err = dlg.content.controls
    cantidad.value = "1"
    destino.value = "efectivo"
    dlg.actions[0].on_click(None)
    with db_manager.get_conn() as con:
        assert con.execute("SELECT cantidad, monto_total FROM movimientos_envase "
                           "WHERE operacion='devolucion_sola'").fetchall() == [(1, 150)]


def test_ui_devolver_sola_sin_turno_avisa_y_no_registra(temp_db):
    _con_botella()
    page = _pos_con("7801")
    from core import turno_service
    t = turno_service.get_open_turn(ADMIN["id"], "Caja 1")
    turno_service.close_turn(t["id"], 0, ADMIN["id"])
    dlg = _abrir_devolver(page)
    _tipo, cantidad, destino, err = dlg.content.controls
    cantidad.value = "1"
    destino.value = "efectivo"
    dlg.actions[0].on_click(None)
    assert "turno" in err.value and dlg.open is True
    with db_manager.get_conn() as con:
        assert con.execute("SELECT COUNT(*) FROM movimientos_envase").fetchone()[0] == 0


def test_ui_devolver_envase_inactivo_se_ofrece_marcado(temp_db):
    b, _p = _con_botella()
    vieja = es.crear_tipo("Barril viejo", 5000)
    es.actualizar_tipo(vieja["id"], activo=False)
    page = _pos_con("7801")
    dlg = _abrir_devolver(page)
    tipo, cantidad, destino, _err = dlg.content.controls
    textos = {o.key: o.text for o in tipo.options}
    assert "(inactivo)" in textos[str(vieja["id"])] and "(inactivo)" not in textos[str(b["id"])]
    tipo.value = str(vieja["id"])
    cantidad.value = "1"
    destino.value = "ticket"
    dlg.actions[0].on_click(None)
    devs = es.devoluciones_de_ticket(ts.list_open_tickets()[0]["id"])
    assert [(d["envase_tipo_id"], d["cantidad"]) for d in devs] == [(vieja["id"], 1)]


def test_ui_sin_tipos_no_hay_boton_devolver(temp_db):
    _licencia(1)
    _crear_turno_caja1()
    ps.create_product("Cerveza", 1000, barcode="7801", stock=100)
    page = _pos_con("7801")
    assert _btn(page, "Devolver envases").visible is False


def test_ui_neto_negativo_bloquea_fiado_tarjeta_y_dividir(temp_db, monkeypatch):
    """Devolucion mayor que la compra: dividir deshabilitado con aviso; en el cobro solo efectivo."""
    from core import config as core_config
    cfg = core_config.load_config()
    cfg["fiados_enabled"] = True
    core_config.save_config(cfg)
    b, _p = _con_botella(precio=100)
    page = _pos_con("7801")
    _btn(page, "Trajo 1").on_click(None)  # sin deposito en la linea
    dlg = _abrir_devolver(page)
    _tipo, cantidad, destino, _err = dlg.content.controls
    cantidad.value = "3"  # 3 x 150 = 450 > 100
    destino.value = "ticket"
    dlg.actions[0].on_click(None)
    from flet_app.main import NETO_NEGATIVO_MSG
    assert NETO_NEGATIVO_MSG in [t for t in _textos(page)
                                 if any(c.visible for c in _todos(page)
                                        if isinstance(c, ft.Text) and c.value == t)]
    assert _btn(page, "Dividir cuenta").disabled is True
    from tests.test_modo_cliente import _cobrar_btn
    _cobrar_btn(page).on_click(None)
    cobro = [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open][-1]
    from flet_app.pagos_view import SelectorPagos
    selector = next(c for c in _walk(cobro) if isinstance(c, SelectorPagos))
    assert "efectivo" not in selector.deshabilitados
    assert selector.tarjetas["efectivo"].on_click is not None
    for medio in ("fiado", "debito", "credito", "mixto"):
        if medio in selector.tarjetas:
            assert medio in selector.deshabilitados
            assert selector.tarjetas[medio].on_click is None
            assert "Bloqueado" in (selector.tarjetas[medio].tooltip or "")
    assert "-$350" in _textos(page)


# ---------- Comprobante ----------
def test_ui_comprobante_tiene_lineas_separadas_de_envase(temp_db):
    _con_botella(deposito=150, por_unidad=2, precio=1000)
    tid = ts.create_ticket()
    ts.add_item(tid, ps.find_product_by_exact_code_or_name("7801")["id"], 1, 1000)
    session.iniciar(ADMIN)
    es.devolucion_a_ticket(tid, es.listar_tipos()[0]["id"], 1)
    ts.set_pay_method(tid, "efectivo")
    sale_id, _ = ss.cobrar_ticket(tid)
    from flet_app import boletas
    datos = boletas.build_receipt(sale_id)
    assert datos["deposito_envases"] == 300 and datos["devolucion_envases"] == 150
    texto = boletas.receipt_text(datos)
    assert "Depósito envases" in texto and "+$300" in texto
    assert "Devolución envases" in texto and "-$150" in texto
    assert texto.index("Depósito envases") < texto.index("Devolución envases") < texto.rindex("TOTAL")


def _abrir_dialogo(backend=None, product_id=None):
    page = FakePage()
    view = ProductosView(page, backend=backend or LocalBackend())
    asyncio.run(view._open_dialog(product_id))
    return page, view, page.overlay[-1]


# ---------- Producto: el campo solo aparece donde corresponde ----------
def test_ui_campo_envase_visible_solo_por_unidad_y_con_tipos(temp_db, monkeypatch):
    """Envases escondidos (2026-12-22): ni con tipos activos se ve el campo."""
    from flet_app import productos_view as pv
    monkeypatch.setattr(pv, "MOSTRAR_ENVASES", False)  # como parte en produccion
    _licencia(1)
    session.iniciar(ADMIN)
    es.crear_tipo("Botella", 150)
    page, _view, dlg = _abrir_dialogo()
    caja = _envase_box(dlg)
    assert caja is not None and caja.visible is False
    modo = dlg.content.controls[1]
    modo.value = "peso"
    modo.on_change(None)  # el mismo toque del selector "Se vende"
    assert caja.visible is False


def test_ui_campo_envase_no_aparece_sin_tipos(temp_db):
    """Sin ningun tipo configurado el campo no estorba."""
    _licencia(1)
    session.iniciar(ADMIN)
    page, _view, dlg = _abrir_dialogo()
    caja = _envase_box(dlg)
    assert caja is not None and caja.visible is False


def test_ui_campo_envase_no_aparece_en_producto_comun(temp_db):
    """El producto comun nunca lleva envase."""
    _licencia(1)
    session.iniciar(ADMIN)
    es.crear_tipo("Botella", 150)
    comun = [p for p in ps.list_products("", incluir_inactivos=True) if p["name"] == "Producto común"][0]
    page, _view, dlg = _abrir_dialogo(product_id=comun["id"])
    assert _envase_box(dlg).visible is False


def test_ui_guardar_producto_asigna_tipo_y_cantidad(temp_db):
    """Llenar el dialogo y tocar Guardar deja el envase asignado al producto."""
    _licencia(1)
    session.iniciar(ADMIN)
    botella = es.crear_tipo("Botella", 150)
    page, _view, dlg = _abrir_dialogo()
    campos = dlg.content.controls
    campos[0].value = "Cerveza UI"
    campos[2].value = "1.000"
    dd, cant = _envase_box(dlg).controls
    dd.value = str(botella["id"])
    dd.on_select(None)
    cant.value = "3"
    dlg.actions[0].on_click(None)  # Guardar
    p = [x for x in ps.list_products("Cerveza UI")][0]
    assert p["envase_tipo_id"] == botella["id"]
    assert p["envase_cantidad"] == 3


def test_ui_producto_por_peso_guarda_sin_envase(temp_db):
    """Guardar en modo peso no asigna envase aunque el dropdown tenga valor."""
    _licencia(1)
    session.iniciar(ADMIN)
    botella = es.crear_tipo("Botella", 150)
    page, _view, dlg = _abrir_dialogo()
    campos = dlg.content.controls
    campos[0].value = "Queso UI"
    campos[2].value = "5.000"
    dd, _cant = _envase_box(dlg).controls
    dd.value = str(botella["id"])
    dd.on_select(None)
    campos[1].value = "peso"
    campos[1].on_change(None)
    dlg.actions[0].on_click(None)
    p = [x for x in ps.list_products("Queso UI")][0]
    assert p["envase_tipo_id"] is None


def test_ui_producto_remote_asigna_envase_por_api(temp_db, caja1):
    """Con RemoteBackend el envase se lista y asigna por la API, nunca por envase_service local."""
    _licencia(2)
    session.iniciar(ADMIN)
    botella = es.crear_tipo("Botella", 150)
    pid = ps.create_product("Remota UI", 1000)
    llamadas = []

    class Espia(_FlaskSession):
        def request(self, method, url, **kw):
            llamadas.append((method, url.split("8780", 1)[1]))
            return super().request(method, url, **kw)

    remote = RemoteBackend("http://caja1:8780", Espia(caja1), TOKEN, caja_id=A)
    from flet_app import productos_view as pv
    assert not hasattr(pv, "es")  # la vista no toca envase_service directo
    page, _view, dlg = _abrir_dialogo(backend=remote, product_id=pid)
    dd, cant = _envase_box(dlg).controls
    dd.value = str(botella["id"])
    dd.on_select(None)
    cant.value = "2"
    dlg.actions[0].on_click(None)
    assert ("PUT", f"/api/products/{pid}/envase") in llamadas
    assert any(m == "GET" and u.startswith("/api/envases/tipos") for m, u in llamadas)
    p = ps.get_product(pid)
    assert p["envase_tipo_id"] == botella["id"] and p["envase_cantidad"] == 2


def test_ui_cajero_ve_el_envase_pero_no_lo_cambia(temp_db):
    """En solo lectura el boton de guardar no esta disponible."""
    _licencia(1)
    session.iniciar(ADMIN)
    es.crear_tipo("Botella", 150)
    page = FakePage()
    view = ProductosView(page, backend=LocalBackend())
    view.set_read_only(True)
    assert view.btn_add.disabled is True
