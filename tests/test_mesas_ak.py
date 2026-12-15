"""Fase AK: pagina Mesas (listado + diagrama), editor del diagrama y pagina inicial."""

import asyncio

import pytest

from core import config as core_config
from core import licencia, turno_service
from core import product_service as ps
from core import session
from core import ticket_service as ts
from core import user_service as us
from flet_app import main as pos_main
from flet_app.api_client import ApiClient
from flet_app.api_server import create_app
from flet_app.backend import LocalBackend, RemoteBackend
from flet_app.mesas_view import MesasView, a_relativo
from flet_app.theme import get_theme
from tests.test_mesas_r import FakePage
from tests.test_modo_cliente import _cobrar_btn, _dialogs, caja1, cliente  # noqa: F401
from tests.test_usuarios_w import _FlaskSession

TOKEN = "clave-mesas-ak"


@pytest.fixture
def cfg(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN, tables_enabled=True,
                                 tables=["Mesa 1", "Mesa 2", "Barra"]))


def _set(**kw):
    core_config.save_config(dict(core_config.load_config(), **kw))


def _p(x=0, y=0, forma="cuadrada", tam="chico"):
    return {"x": x, "y": y, "forma": forma, "tam": tam}


# ---------- Posiciones ----------
def test_sin_posiciones_guardadas_va_la_grilla_por_defecto(cfg):
    layout = core_config.get_mesas_layout(core_config.load_config())
    assert list(layout) == ["Mesa 1", "Mesa 2", "Barra"]
    assert [(p["x"], p["y"]) for p in layout.values()] == [(0, 0), (200, 0), (400, 0)]
    assert all(p["forma"] == "cuadrada" and p["tam"] == "chico" for p in layout.values())


def test_posiciones_guardadas_se_respetan(cfg):
    core_config.guardar_mesas_layout({"Mesa 1": _p(500, 750, "redonda", "grande"), "Mesa 2": _p(0, 0)})
    layout = core_config.get_mesas_layout(core_config.load_config())
    assert layout["Mesa 1"] == _p(500, 750, "redonda", "grande")
    assert layout["Mesa 2"] == _p(0, 0)
    assert (layout["Barra"]["x"], layout["Barra"]["y"]) == (200, 0)  # sin posicion: primer lugar libre


def test_mesa_nueva_va_al_primer_lugar_libre_y_la_borrada_se_descarta(cfg):
    core_config.guardar_mesas_layout({"Mesa 1": _p(0, 0), "Mesa 2": _p(200, 0), "Barra": _p(400, 0)})
    _set(tables=["Mesa 1", "Barra", "Terraza"])  # se borra Mesa 2, se agrega Terraza
    layout = core_config.get_mesas_layout(core_config.load_config())
    assert list(layout) == ["Mesa 1", "Barra", "Terraza"]
    assert (layout["Terraza"]["x"], layout["Terraza"]["y"]) == (200, 0)  # el lugar que dejo Mesa 2
    core_config.guardar_mesas_layout(layout)
    assert "Mesa 2" not in core_config.load_config()["mesas_layout"]


@pytest.mark.parametrize("pos, msg", [
    (_p(-1, 0), "inválido"), (_p(0, 1001), "inválido"), (_p(0, 0, forma="ovalada"), "inválido"),
    (_p(0, 0, tam="enorme"), "inválido"), ({"x": "1", "y": 0, "forma": "cuadrada", "tam": "chico"}, "inválido"),
    ({"x": True, "y": 0, "forma": "cuadrada", "tam": "chico"}, "inválido"),
])
def test_guardar_valida_rango_forma_y_tamano(cfg, pos, msg):
    with pytest.raises(ValueError, match=msg):
        core_config.guardar_mesas_layout({"Mesa 1": pos})


def test_guardar_rechaza_mesas_que_no_existen_y_no_toca_nada(cfg):
    with pytest.raises(ValueError, match="no existe"):
        core_config.guardar_mesas_layout({"Patio": _p()})
    assert core_config.load_config()["mesas_layout"] == {}


def test_guardar_exige_admin_y_escritura(cfg):
    uid = us.create_user("Caje", "cajero", "1357")
    session.iniciar(us.get_user(uid))
    with pytest.raises(session.SinPermisoError):
        core_config.guardar_mesas_layout({"Mesa 1": _p()})
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(licencia.SoloLecturaError):
        core_config.guardar_mesas_layout({"Mesa 1": _p()})


def test_layout_roto_en_config_vuelve_a_la_grilla(cfg):
    _set(mesas_layout={"Mesa 1": "basura"})
    assert core_config.get_mesas_layout(core_config.load_config())["Mesa 1"] == _p(0, 0)
    _set(mesas_layout=[1, 2])
    assert len(core_config.get_mesas_layout(core_config.load_config())) == 3


def test_arrastre_se_ajusta_a_la_grilla_y_al_rango():
    assert a_relativo(0, 80, 640) == 0
    assert a_relativo(560, 80, 640) == 1000
    assert a_relativo(9999, 80, 640) == 1000 and a_relativo(-50, 80, 640) == 0
    assert a_relativo(281, 80, 640) % core_config.PASO_GRILLA == 0


# ---------- Pagina inicial ----------
@pytest.mark.parametrize("pagina, mesas, esperado", [
    ("mesas", True, "mesas"), ("mesas", False, "productos"),
    ("productos", True, "productos"), ("productos", False, "productos"),
])
def test_pagina_inicial_cuatro_combinaciones(pagina, mesas, esperado):
    assert core_config.pagina_inicial({"pagina_inicial": pagina, "tables_enabled": mesas}) == esperado
    assert core_config.pagina_inicial({}) == "productos"


def _abrir(monkeypatch, backend=None):
    backend = backend or LocalBackend()
    monkeypatch.setattr(pos_main, "make_backend", lambda settings=None, session=None: backend)
    page = FakePage()
    pos_main.main(page)
    return page


def _area(page):
    return page.controls[0].controls[1].controls[1].content


def _nav_mesas(page):
    return page.controls[0].controls[0].content.controls[4]


def _mesas_view(page):
    ctrls = _area(page).controls
    return ctrls[0].content if len(ctrls) == 1 and isinstance(ctrls[0].content, MesasView) else None


@pytest.mark.parametrize("pagina, mesas, abre_en_mesas", [
    ("mesas", True, True), ("mesas", False, False), ("productos", True, False), ("productos", False, False),
])
def test_la_app_abre_segun_la_pagina_inicial(cfg, monkeypatch, pagina, mesas, abre_en_mesas):
    _set(pagina_inicial=pagina, tables_enabled=mesas)
    page = _abrir(monkeypatch)
    assert (_mesas_view(page) is not None) is abre_en_mesas
    assert _nav_mesas(page).visible is mesas  # sin modo mesas no hay pagina Mesas


def _cobrar_efectivo(page, monto):
    _cobrar_btn(page).on_click(None)
    dlg = _dialogs(page)[-1]
    from flet import TextField
    recibido = next(c for c in dlg.content.controls if isinstance(c, TextField))
    recibido.value = str(monto)
    recibido.on_change(None)
    asyncio.run(recibido.on_submit(None))


@pytest.mark.parametrize("pagina, mesa, vuelve", [
    ("mesas", "Mesa 1", True), ("mesas", "Mostrador", False), ("productos", "Mesa 1", False),
])
def test_tras_cobrar_vuelve_a_mesas_solo_si_corresponde(cfg, monkeypatch, pagina, mesa, vuelve):
    _set(pagina_inicial=pagina)
    pid = ps.create_product("Rubia", 1500, barcode="7801", stock=10)
    page = _abrir(monkeypatch)
    vista = _mesas_view(page)
    if vista is None:
        asyncio.run(_nav_mesas(page).on_click(None))
        vista = _mesas_view(page)
    fila = next(f for f in vista.lista.controls if f.data == mesa)
    asyncio.run(fila.on_click(None))
    assert _mesas_view(page) is None  # la cuenta se abre en el POS
    ts.add_item(ts.ticket_for_table(mesa), pid, 1, 1500)
    _cobrar_efectivo(page, 1500)
    assert ts.ticket_for_table(mesa) and (_mesas_view(page) is not None) is vuelve


# ---------- Listado y diagrama ----------
def test_listado_y_diagrama_abren_la_misma_cuenta_con_el_mismo_total(cfg, monkeypatch):
    pid = ps.create_product("Rubia", 1500, stock=10)
    t = ts.ticket_for_table("Mesa 2")
    ts.add_item(t, pid, 2, 1500)
    _set(pagina_inicial="mesas")
    page = _abrir(monkeypatch)
    vista = _mesas_view(page)

    fila = next(f for f in vista.lista.controls if f.data == "Mesa 2")
    mesa = next(m for m in vista.salon.controls if m.data == "Mesa 2")
    textos = lambda c: [x.value for x in c.content.controls if hasattr(x, "value")]  # noqa: E731
    assert "$3.000" in textos(fila) and "$3.000" in textos(mesa)
    assert next(f for f in vista.lista.controls if f.data == "Mesa 1").content.controls[1].value == "Libre"
    assert vista.mostrador.visible and vista.mostrador.data == "Mostrador"
    assert "Mostrador" in [f.data for f in vista.lista.controls]
    assert "Mostrador" not in [m.data for m in vista.salon.controls]  # fijo bajo el diagrama

    asyncio.run(mesa.on_click(None))
    asyncio.run(_nav_mesas(page).on_click(None))
    vista = _mesas_view(page)
    asyncio.run(next(f for f in vista.lista.controls if f.data == "Mesa 2").on_click(None))
    assert len([x for x in ts.list_open_tickets() if x["table_name"] == "Mesa 2"]) == 1
    asyncio.run(_nav_mesas(page).on_click(None))
    vista = _mesas_view(page)
    assert vista.current_id == t  # la mesa abierta queda resaltada
    assert next(m for m in vista.salon.controls if m.data == "Mesa 2").border.top.width == 3


def test_listado_y_diagrama_salen_de_una_sola_lectura(cfg, monkeypatch):
    llamadas = []
    backend = LocalBackend()
    real = ts.tables_state
    monkeypatch.setattr(backend, "tables_state", lambda: llamadas.append(1) or real(), raising=False)
    view = MesasView(FakePage(), get_theme("lila"), backend, on_open=lambda n: None)
    view.load_data()
    assert llamadas == [1]
    import inspect
    assert all(inspect.iscoroutinefunction(c.on_click) for c in view.lista.controls + view.salon.controls)
    assert [f.data for f in view.lista.controls] == ["Mesa 1", "Mesa 2", "Barra", "Mostrador"]
    assert all(f.height >= 48 for f in view.lista.controls)
    assert all(m.width >= 48 and m.height >= 48 for m in view.salon.controls)


def test_mesas_apagadas_no_hay_pagina(cfg, monkeypatch):
    _set(tables_enabled=False)
    page = _abrir(monkeypatch)
    asyncio.run(_nav_mesas(page).on_click(None))
    assert _mesas_view(page) is None


# ---------- Editor ----------
def _vista(backend=None):
    v = MesasView(FakePage(), get_theme("lila"), backend or LocalBackend(), on_open=lambda n: None)
    v.load_data()
    return v


class _Ev:
    def __init__(self, control, dx=0, dy=0):
        import types
        self.control, self.local_delta = control, types.SimpleNamespace(x=dx, y=dy)


def test_editor_arrastra_cambia_forma_y_guarda(cfg):
    v = _vista()
    v.editar()
    g = next(m for m in v.salon.controls if m.data == "Mesa 1")
    g.on_pan_update(_Ev(g, 283, 161))
    g.on_pan_end(_Ev(g))
    v.seleccionar("Mesa 1")
    v._cambiar("forma", ["redonda"])
    v._cambiar("tam", ["grande"])
    v.guardar()
    guardado = core_config.load_config()["mesas_layout"]["Mesa 1"]
    assert guardado["forma"] == "redonda" and guardado["tam"] == "grande"
    assert guardado["x"] % 50 == 0 and guardado["y"] % 50 == 0 and (guardado["x"], guardado["y"]) != (0, 0)
    assert v.editando is False and v.msg.value == "Diagrama guardado."


def test_salir_sin_guardar_descarta(cfg):
    v = _vista()
    v.editar()
    v.seleccionar("Mesa 1")
    v._cambiar("forma", ["redonda"])
    v.descartar()
    assert core_config.load_config()["mesas_layout"] == {}
    v.editar()
    v._cambiar("forma", ["redonda"])  # sin seleccion no cambia nada
    v.load_data()  # salir de la pagina y volver: se recarga sin el borrador
    assert v.editando is False and v.layout["Mesa 1"]["forma"] == "cuadrada"


def test_cajero_no_ve_el_editor(cfg):
    uid = us.create_user("Caje", "cajero", "1357")
    turno_service.open_turn(uid, "Caja 1", 0)
    session.iniciar(us.get_user(uid))
    v = _vista()
    assert v.btn_editar.visible is False
    v.editar()
    assert v.editando is False


def test_solo_lectura_ve_y_elige_pero_no_guarda(cfg):
    ts.ticket_for_table("Mesa 1")
    licencia.set_modo(licencia.SOLO_LECTURA)
    elegidas = []
    v = MesasView(FakePage(), get_theme("lila"), LocalBackend(), on_open=elegidas.append)
    v.set_read_only(True)
    v.load_data()
    asyncio.run(v.lista.controls[0].on_click(None))
    assert elegidas == ["Mesa 1"] and ts.ticket_for_table("Mesa 1")  # ver y elegir una mesa abierta: si
    assert v.btn_editar.disabled is True
    v.editar()
    assert v.editando is False
    v.editando, v.borrador = True, {"Mesa 1": _p(100, 100)}  # aun forzando el editor, no se guarda
    v.guardar()
    assert core_config.load_config()["mesas_layout"] == {} and "solo lectura" in v.msg.value.lower()


# ---------- API, cliente y paridad ----------
@pytest.fixture
def api(cfg):
    app = create_app()
    return ApiClient("http://caja1:8780", _FlaskSession(app.test_client()), token=TOKEN)


def test_api_config_expone_pagina_inicial_y_diagrama(api):
    core_config.guardar_mesas_layout({"Mesa 2": _p(600, 400, "redonda")})
    _set(pagina_inicial="mesas")
    body = api.config()
    assert body["pagina_inicial"] == "mesas"
    assert body["mesas_layout"] == core_config.get_mesas_layout(core_config.load_config())
    assert body["mesas_layout"]["Mesa 2"] == _p(600, 400, "redonda")


def test_paridad_local_y_remote(api):
    remota = RemoteBackend("http://caja1:8780", api._session, token=TOKEN)
    t = remota.ticket_for_table("Barra")
    assert LocalBackend().ticket_for_table("Barra") == t
    assert remota.tables_state() == LocalBackend().tables_state()
    lv, rv = _vista(LocalBackend()), _vista(remota)
    assert rv.layout == lv.layout
    assert [f.data for f in rv.lista.controls] == [f.data for f in lv.lista.controls]


def test_caja_cliente_ve_el_diagrama_de_la_caja_1_sin_editarlo(api):
    core_config.guardar_mesas_layout({"Mesa 1": _p(1000, 1000, "redonda", "grande")})
    v = _vista(RemoteBackend("http://caja1:8780", api._session, token=TOKEN))
    assert v.layout["Mesa 1"] == _p(1000, 1000, "redonda", "grande")
    assert v.btn_editar.visible is False
    v.editar()
    assert v.editando is False


def test_caja_cliente_abre_en_mesas_y_elige_por_la_api(cliente, monkeypatch):  # noqa: F811
    _set(tables_enabled=True, pagina_inicial="mesas")
    page = FakePage()
    pos_main.main(page)
    vista = _mesas_view(page)
    assert vista is not None and vista.btn_editar.visible is False
    asyncio.run(next(f for f in vista.lista.controls if f.data == "Mesa 3").on_click(None))
    assert ("POST", "/api/tickets") in cliente.calls
    assert next(m for m in ts.tables_state() if m["name"] == "Mesa 3")["ticket_id"] is not None


def test_config_view_guarda_la_pagina_inicial_y_cliente_no_la_edita(cfg, monkeypatch):
    from flet_app import boletas as bol
    from flet_app.config_view import ConfigView
    monkeypatch.setattr(bol, "list_windows_printers", lambda: [])
    view = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None, backend=LocalBackend())
    assert view.dd_pagina in view.tables_box.controls and view.dd_pagina.value == "productos"
    view.dd_pagina.value = "mesas"
    view._save()
    assert core_config.load_config()["pagina_inicial"] == "mesas"

    class Remoto:
        is_remote = True

        def config(self):
            return {"business_name": "X", "tables_enabled": True, "tables": ["Mesa 1"]}

    remoto = ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None, backend=Remoto())
    assert remoto.dd_pagina not in remoto.tables_box.controls and remoto.dd_pagina.disabled
