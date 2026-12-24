"""QA fase 2 (B2): la Caja 1 procesa, la respuesta se pierde y la persona reintenta en pantalla.

Se usan las pantallas reales de la caja adicional contra la API real de la Caja 1 (Flask en
memoria, base temporal). `red.perder = n` hace que las proximas n escrituras SE PROCESEN en la
Caja 1 pero su respuesta no llegue; `red.caida = True` la apaga (la peticion nunca sale).
"""

import types

import flet as ft
import pytest
import requests
from urllib3.exceptions import MaxRetryError, NewConnectionError

from core import compras_service as cs
from core import config as core_config
from core import db_manager
from core import envase_service as es
from core import fiado_service as fs
from core import product_service as ps
from core import sales_service as ss
from core import ticket_service as ts
from flet_app import main as pos_main
from flet_app import turnos_view
from flet_app.api_server import create_app
from flet_app.backend import RemoteBackend
from flet_app.compras_view import ComprasView
from flet_app.fiados_view import ClientesView
from flet_app.reportes_view import ReportesView
from flet_app.theme import get_theme
from tests.test_modo_cliente import FakePage

TOKEN = "clave-f2"


class Red:
    """requests.Session falsa entre la caja adicional y la Caja 1."""

    def __init__(self, app):
        self.app = app
        self.perder, self.caida, self.escrituras = 0, False, []

    def request(self, method, url, params=None, json=None, timeout=None, headers=None):
        if self.caida:
            raise requests.ConnectionError(MaxRetryError(None, url, NewConnectionError(None, "rechazada")))
        path = "/" + url.split("/", 3)[3]
        r = self.app.test_client().open(path, method=method, query_string=params, json=json, headers=headers)
        if method != "GET":
            self.escrituras.append((method, path, r.status_code))
            if self.perder:
                self.perder -= 1
                raise requests.ReadTimeout("la respuesta no llego")
        return types.SimpleNamespace(status_code=r.status_code, json=lambda: r.get_json(silent=True))


@pytest.fixture
def red(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setattr(core_config, "USER_DATA_DIR", str(tmp_path / "caja2"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN, fiados_enabled=True,
                                 inventario_enabled=True, envases_enabled=True))
    return Red(create_app())


@pytest.fixture
def remota(red):
    return RemoteBackend("http://caja1:8780", red, TOKEN)


# ---------- helpers ----------
def _q(sql, *a):
    with db_manager.get_conn() as con:
        return con.execute(sql, a).fetchall()


def _n(sql, *a):
    return _q(sql, *a)[0][0]


def _abiertos(page):
    return [d for d in page.overlay if isinstance(d, ft.AlertDialog) and d.open]


def _todos(c):
    if c is None or isinstance(c, (str, int, float)):
        return
    if isinstance(c, (list, tuple)):
        for x in c:
            yield from _todos(x)
        return
    yield c
    for attr in ("controls", "content", "title", "actions"):
        yield from _todos(getattr(c, attr, None))


def _texto(c):
    return " ".join(str(t.value) for t in _todos(c) if isinstance(t, ft.Text) and t.value)


def _boton(c, texto):
    return next(b for b in _todos(c) if isinstance(b, (ft.FilledButton, ft.OutlinedButton, ft.TextButton))
                and b.content == texto)


def _campo(c, label):
    return next(t for t in _todos(c) if isinstance(t, ft.TextField) and str(t.label).startswith(label))


def _producto(nombre="Bebida", stock=50, precio=10000):
    return ps.create_product(nombre, precio, stock=stock)


def _venta(metodo="efectivo", qty=3, cliente=None):
    pid = _producto()
    tid = ts.create_ticket()
    ts.add_item(tid, pid, qty, 10000)
    return pid, ss.cobrar_ticket(tid, metodo, cliente_fiado_id=cliente)[0]


def _honesto(texto):
    """No afirma que NO se registro y dice que no se supo."""
    assert "no se supo" in texto.lower(), texto
    for mentira in ("no se registró", "no se guardó", "no se pudo anular"):
        assert mentira not in texto.lower(), texto


# ---------- cada pantalla: (preparar) -> (pulsar, texto visible, efecto en la Caja 1, efecto esperado) ----------
def _abono(remota):
    cid = fs.create_cliente("Pedro")
    _venta("fiado", cliente=cid)
    page = FakePage()
    v = ClientesView(page, get_theme("lila"), remota)
    v.open_abono_dialog(fs.get_cliente(cid))
    dlg = _abiertos(page)[-1]
    _campo(dlg, "Monto").value = "5000"
    return (lambda: _boton(dlg, "Registrar abono").on_click(None), lambda: _texto(dlg),
            lambda: _q("SELECT monto FROM abonos"), [(5000,)], lambda: not dlg.open)


def _devolucion(remota):
    pid, sid = _venta()
    page = FakePage()
    v = ReportesView(page, get_theme("lila"), backend=remota)
    v._open_devolucion(sid)
    dlg = _abiertos(page)[-1]
    _campo(dlg, "Cantidad").value = "1"
    return (lambda: _boton(dlg, "Devolver").on_click(None), lambda: _texto(dlg),
            lambda: (_q("SELECT monto_total FROM devoluciones"), ps.get_product(pid)["stock"]),
            ([(10000,)], 48), lambda: not dlg.open and "Devolución registrada por $10.000" in _texto(_abiertos(page)))


def _movimiento(tipo):
    def preparar(remota):
        page = FakePage()
        turnos_view.movimientos_caja_dialog(page, remota)
        dlg = _abiertos(page)[-1]
        next(r for r in _todos(dlg) if isinstance(r, ft.RadioGroup)).value = tipo
        _campo(dlg, "Monto").value, _campo(dlg, "Motivo").value = "5000", "Hielo"
        return (lambda: _boton(dlg, "Registrar").on_click(None), lambda: _texto(dlg),
                lambda: _q("SELECT tipo, monto FROM movimientos_caja"), [(tipo, 5000)],
                lambda: _campo(dlg, "Monto").value == "" and "Hielo" in _texto(dlg))
    return preparar


def _compra_prov(remota):
    pulsar, texto, efecto, _esperado, exito, v = _compra(remota, con_vista=True)
    v.in_nuevo_prov.value = "Distribuidora Sur"
    return pulsar, texto, efecto, (1, 1, 15), exito


def _compra(remota, con_vista=False):
    pid = _producto(stock=5)
    page = FakePage()
    v = ComprasView(page, get_theme("lila"), remota)
    v.show_nueva()
    v.in_buscar.value = "Bebida"
    v._agregar()
    v.lineas[0][1].value, v.lineas[0][2].value = "10", "4000"
    r = (v.guardar, lambda: v.error.value,
            lambda: (_n("SELECT COUNT(*) FROM compras"), _n("SELECT COUNT(*) FROM proveedores"),
                     ps.get_product(pid)["stock"]), (1, 0, 15), lambda: "Compra #" in _texto(v.detalle))
    return (*r, v) if con_vista else r


def _stock(merma):
    def preparar(remota):
        pid = _producto(stock=20)
        page = FakePage()
        v = ComprasView(page, get_theme("lila"), remota)
        v._dialogo_ajuste(ps.get_product(pid), merma=merma)
        dlg = _abiertos(page)[-1]
        _campo(dlg, "Cantidad").value, _campo(dlg, "Motivo").value = "1", "Rotura"
        return (lambda: _boton(dlg, "Guardar").on_click(None), lambda: _texto(dlg),
                lambda: (ps.get_product(pid)["stock"],
                         _n("SELECT COUNT(*) FROM movimientos_stock WHERE motivo='Rotura'")),
                (19 if merma else 21, 1), lambda: not dlg.open)
    return preparar


def _envase(remota):
    es.crear_tipo("Botella", 300)
    page = FakePage()
    pos_main_make = pos_main.make_backend
    mp = pytest.MonkeyPatch()
    mp.setattr(pos_main, "make_backend", lambda settings=None, session=None: remota)
    mp.setattr(pos_main, "get_caja_settings", lambda cfg=None: {
        "mode": "client", "server_url": "http://caja1:8780", "caja_number": 2, "caja_name": "Barra",
        "api_port": 8780, "api_token": TOKEN})
    pos_main.main(page)
    mp.undo()
    assert pos_main.make_backend is pos_main_make
    _boton(page.controls, "Devolver envases").on_click(None)
    dlg = _abiertos(page)[-1]
    next(r for r in _todos(dlg) if isinstance(r, ft.RadioGroup)).value = "efectivo"
    _campo(dlg, "Cantidad").value = "2"
    return (lambda: _boton(dlg, "Devolver").on_click(None), lambda: _texto(dlg),
            lambda: _q("SELECT cantidad, monto_total FROM movimientos_envase"), [(2, 600)],
            lambda: not dlg.open and "Devolución registrada: 2" in _texto(_abiertos(page)))


OPERACIONES = {"abono": _abono, "devolucion": _devolucion, "entrada": _movimiento("entrada"),
               "salida": _movimiento("salida"), "compra": _compra, "compra_prov": _compra_prov, "merma": _stock(True),
               "ajuste": _stock(False), "envase": _envase}


@pytest.mark.parametrize("op", OPERACIONES)
def test_respuesta_perdida_y_reintento_no_duplica(op, red, remota):
    pulsar, texto, efecto, esperado, exito = OPERACIONES[op](remota)
    red.perder = 1
    pulsar()
    if op != "compra_prov":  # aqui lo primero que se pierde es el alta del proveedor
        assert efecto() == esperado
    aviso = texto()
    pulsar()
    assert efecto() == esperado  # lo primero: la plata y el stock no se duplican
    _honesto(aviso)
    assert exito()


@pytest.mark.parametrize("op", OPERACIONES)
def test_reintentar_tres_veces_con_la_respuesta_siempre_perdida(op, red, remota):
    pulsar, texto, efecto, esperado, exito = OPERACIONES[op](remota)
    red.perder = 3
    for _ in range(3):
        pulsar()
        _honesto(texto())
    red.caida = True  # la Caja 1 se apaga: aviso de sin conexion y nada se acumula
    for _ in range(3):
        pulsar()
        assert "sin conexión" in texto().lower() and "no se registró" not in texto().lower()
    red.caida = False
    pulsar()
    assert efecto() == esperado and exito()


@pytest.mark.parametrize("op", OPERACIONES)
def test_caja1_apagada_desde_el_comienzo_no_registra_nada(op, red, remota):
    pulsar, texto, efecto, _esperado, _exito = OPERACIONES[op](remota)
    antes, red.caida = efecto(), True
    for _ in range(3):
        pulsar()
    assert "no se supo" not in texto().lower()  # nunca salio: aqui si se sabe
    red.caida = False
    assert efecto() == antes


# ---------- cierre de turno ----------
def test_cierre_con_respuesta_perdida_recupera_el_resumen(red, remota):
    remota.registrar_movimiento_caja("entrada", 7000, "Sencillo")
    page, listo = FakePage(), []
    turnos_view.close_turn_dialog(page, lambda: listo.append(1), remota)
    dlg = _abiertos(page)[-1]
    _campo(dlg, "Efectivo contado").value = "6000"
    red.perder = 1
    _boton(dlg, "Cerrar Turno").on_click(None)
    _honesto(_texto(dlg))
    assert dlg.open
    remota.abrir_turno(0)  # alguien ya abrio el turno siguiente: el reintento no lo puede cerrar
    _boton(dlg, "Cerrar Turno").on_click(None)
    resumen = _texto(_abiertos(page)[-1])
    assert "Efectivo esperado: $7.000" in resumen and "Efectivo contado: $6.000" in resumen
    assert "Diferencia: -$1.000" in resumen and "Sencillo" in resumen
    assert remota.turno_actual() is not None


# ---------- anulaciones ----------
def test_anular_venta_con_respuesta_perdida_muestra_el_exito_original(red, remota):
    pid, sid = _venta()
    page = FakePage()
    v = ReportesView(page, get_theme("lila"), backend=remota)
    red.perder = 1
    v._do_annul(sid)
    _honesto(_texto(_abiertos(page)[-1]))
    assert _n("SELECT status FROM sales WHERE id=?", sid) == "anulada" and ps.get_product(pid)["stock"] == 50
    _boton(_abiertos(page)[-1], "Reintentar").on_click(None)
    assert "Venta anulada." in _texto(_abiertos(page)[-1])
    assert ps.get_product(pid)["stock"] == 50


def test_anular_compra_con_respuesta_perdida(red, remota):
    pid = _producto(stock=5)
    cid = cs.registrar_compra([{"product_id": pid, "qty": 10, "costo_unitario": 100}])["id"]
    page = FakePage()
    v = ComprasView(page, get_theme("lila"), remota)
    v.show_detalle(cid)
    red.perder = 1
    v._confirmar_anular(cid)
    _boton(_abiertos(page)[-1], "Anular").on_click(None)
    _honesto(v.msg.value)
    v._confirmar_anular(cid)
    _boton(_abiertos(page)[-1], "Anular").on_click(None)
    assert v.msg.value == "" and "Anulada el" in _texto(v.detalle) and ps.get_product(pid)["stock"] == 5


# ---------- altas ----------
def test_crear_cliente_con_respuesta_perdida_no_dice_que_ya_existe(red, remota):
    page = FakePage()
    v = ClientesView(page, get_theme("lila"), remota)
    v.open_cliente_form()
    dlg = _abiertos(page)[-1]
    _campo(dlg, "Nombre").value = "Rosa"
    red.perder = 1
    _boton(dlg, "Guardar").on_click(None)
    _honesto(_texto(dlg))
    _boton(dlg, "Guardar").on_click(None)
    assert not dlg.open and _n("SELECT COUNT(*) FROM clientes_fiado") == 1


def test_crear_proveedor_con_respuesta_perdida_no_dice_que_ya_existe(red, remota):
    page = FakePage()
    v = ComprasView(page, get_theme("lila"), remota)
    v.show_proveedor()
    v.prov_campos["nombre"].value = "Sur"
    red.perder = 1
    v._guardar_proveedor(None)
    _honesto(v.prov_error.value)
    v._guardar_proveedor(None)
    assert v.prov_error.value == "" and _n("SELECT COUNT(*) FROM proveedores") == 1


def test_abrir_turno_con_respuesta_perdida_termina_en_exito(red, remota):
    remota.cerrar_turno(0)
    page, listo = FakePage(), []
    turnos_view.open_turn_dialog(page, lambda: listo.append(1), remota)
    dlg = _abiertos(page)[-1]
    red.perder = 1
    _boton(dlg, "Abrir Turno").on_click(None)
    _honesto(_texto(dlg))
    _boton(dlg, "Abrir Turno").on_click(None)
    assert not dlg.open and listo == [1]


# ---------- intenciones distintas ----------
def test_dos_abonos_iguales_en_dialogos_distintos_son_dos_abonos(red, remota):
    cid = fs.create_cliente("Pedro")
    _venta("fiado", cliente=cid)
    page = FakePage()
    v = ClientesView(page, get_theme("lila"), remota)
    for _ in range(2):
        v.open_abono_dialog(fs.get_cliente(cid))
        dlg = _abiertos(page)[-1]
        _campo(dlg, "Monto").value = "5000"
        _boton(dlg, "Registrar abono").on_click(None)
    assert _q("SELECT monto FROM abonos") == [(5000,), (5000,)]


def test_dos_salidas_iguales_seguidas_en_el_mismo_dialogo_son_dos(red, remota):
    page = FakePage()
    turnos_view.movimientos_caja_dialog(page, remota)
    dlg = _abiertos(page)[-1]
    for _ in range(2):
        _campo(dlg, "Monto").value, _campo(dlg, "Motivo").value = "5000", "Hielo"
        _boton(dlg, "Registrar").on_click(None)
    assert _n("SELECT COUNT(*) FROM movimientos_caja") == 2


def test_cambiar_el_monto_tras_una_respuesta_perdida_avisa_y_no_aplica(red, remota):
    pulsar, texto, efecto, esperado, _ = _abono(remota)
    red.perder = 1
    pulsar()
    page_dlg = texto()
    _honesto(page_dlg)
    # La persona corrige el monto creyendo que no habia quedado.
    dlg_campos = [t for t in _todos(pulsar.__closure__[0].cell_contents) if isinstance(t, ft.TextField)]
    dlg_campos[0].value = "6000"
    pulsar()
    assert efecto() == esperado
    assert "ya quedó registrada" in texto() and "otros datos" in texto()


def test_cobro_con_respuesta_perdida_sigue_sin_duplicar(red, remota):
    pid = _producto()
    tid = remota.create_ticket()
    remota.add_item(tid, pid, 2, 0)
    red.perder = 1
    from flet_app.api_client import SinConexion
    with pytest.raises(SinConexion):
        remota.cobrar(tid, "efectivo", expected_total=20000)
    # 0.2.12: el reintento devuelve la venta original en vez de «Ticket no existe».
    sale_id, _avisos = remota.cobrar(tid, "efectivo", expected_total=20000)
    assert _n("SELECT id FROM sales") == sale_id
    assert _n("SELECT COUNT(*) FROM sales") == 1 and ps.get_product(pid)["stock"] == 48
