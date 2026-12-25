"""Fase Z: fiados (clientes con deuda, ventas fiadas y abonos)."""

import pytest

from core import config as core_config
from core import db_manager, licencia, sales_service, session, turno_service
from core import fiado_service as fs
from core import product_service as ps
from core import ticket_service as ts
from core import user_service as us
from flet_app.api_client import ApiClient, ApiError
from flet_app.api_server import create_app
from tests.test_usuarios_w import _FlaskSession

TOKEN = "tok-z"


def _ticket(price=2000, qty=1, stock=10):
    pid = ps.create_product(f"Prod{price}-{qty}", price, stock=stock)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, qty, price)
    return tid, pid


def _fiar(cliente_id, price=2000):
    tid, _ = _ticket(price)
    sale_id, _ = sales_service.cobrar_ticket(tid, pay_method="fiado", cliente_fiado_id=cliente_id)
    return sale_id


def _turno():
    return turno_service.get_open_turn(1, "Caja 1")["id"]  # conftest abre turno con fondo 0


# ---------- fiar ----------
def test_fiar_sin_cliente_se_rechaza_y_no_toca_nada(temp_db):
    tid, pid = _ticket(2000, stock=10)
    with pytest.raises(ValueError, match="cliente"):
        sales_service.cobrar_ticket(tid, pay_method="fiado")
    assert ts.get_ticket(tid) is not None and ps.get_product(pid)["stock"] == 10
    with db_manager.get_conn() as con:
        assert con.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 0


def test_fiar_a_cliente_inexistente_o_inactivo_se_rechaza(temp_db):
    tid, _ = _ticket()
    with pytest.raises(ValueError, match="no existe"):
        sales_service.cobrar_ticket(tid, pay_method="fiado", cliente_fiado_id=999)
    cid = fs.create_cliente("Pedro")
    with db_manager.get_conn() as con:
        con.execute("UPDATE clientes_fiado SET activo=0 WHERE id=?", (cid,))
        con.commit()
    with pytest.raises(ValueError, match="desactivado"):
        sales_service.cobrar_ticket(tid, pay_method="fiado", cliente_fiado_id=cid)


def test_venta_fiada_descuenta_stock_y_suma_deuda(temp_db):
    cid = fs.create_cliente("Juana", "+56911112222")
    tid, pid = _ticket(1500, qty=2, stock=10)
    sale_id, _ = sales_service.cobrar_ticket(tid, pay_method="fiado", cliente_fiado_id=cid)
    assert ps.get_product(pid)["stock"] == 8
    assert fs.get_cliente(cid) == {"id": cid, "nombre": "Juana", "telefono": "+56911112222",
                                   "activo": True, "notas": None, "saldo": 3000}
    _fiar(cid, 500)
    assert fs.get_cliente(cid)["saldo"] == 3500
    with db_manager.get_conn() as con:
        assert con.execute("SELECT pay_method, cliente_fiado_id FROM sales WHERE id=?",
                           (sale_id,)).fetchone() == ("fiado", cid)


def test_otro_medio_guarda_cliente_sin_sumar_deuda(temp_db):
    cid = fs.create_cliente("Juana")
    tid, _ = _ticket()
    sale_id, _ = sales_service.cobrar_ticket(tid, pay_method="efectivo", cliente_fiado_id=cid)
    with db_manager.get_conn() as con:
        assert con.execute("SELECT cliente_fiado_id FROM sales WHERE id=?", (sale_id,)).fetchone()[0] == cid
    assert fs.get_cliente(cid)["saldo"] == 0


def test_fiado_no_entra_al_efectivo_esperado_del_turno(temp_db):
    turno = _turno()
    tid, _ = _ticket(1000)
    sales_service.cobrar_ticket(tid, pay_method="efectivo")
    _fiar(fs.create_cliente("Juana"), 5000)
    assert turno_service.get_expected_cash(turno) == 1000


def test_cliente_nombre_obligatorio_y_unico(temp_db):
    with pytest.raises(ValueError):
        fs.create_cliente("  ")
    fs.create_cliente("Juana")
    with pytest.raises(ValueError, match="Ya existe"):
        fs.create_cliente("juana")  # sin distinguir mayusculas


# ---------- abonos ----------
def test_abono_parcial_y_total(temp_db):
    cid = fs.create_cliente("Juana")
    _fiar(cid, 3000)
    fs.registrar_abono(cid, 1000, "tarjeta")
    assert fs.get_cliente(cid)["saldo"] == 2000
    fs.registrar_abono(cid, 2000, "efectivo")
    assert fs.get_cliente(cid)["saldo"] == 0
    with pytest.raises(ValueError, match="supera"):
        fs.registrar_abono(cid, 1, "efectivo")  # sin deuda no hay saldo a favor


@pytest.mark.parametrize("monto,medio", [(0, "efectivo"), (-5, "efectivo"), (True, "efectivo"),
                                         ("100", "efectivo"), (100, "transferencia"), (100, "fiado")])
def test_abono_invalido_se_rechaza(temp_db, monto, medio):
    cid = fs.create_cliente("Juana")
    _fiar(cid, 3000)
    with pytest.raises(ValueError):
        fs.registrar_abono(cid, monto, medio)
    assert fs.get_cliente(cid)["saldo"] == 3000


def test_abono_en_efectivo_suma_al_turno_de_quien_lo_recibe(temp_db):
    turno = _turno()
    cid = fs.create_cliente("Juana")
    _fiar(cid, 3000)
    fs.registrar_abono(cid, 1200, "efectivo")
    fs.registrar_abono(cid, 800, "tarjeta")  # tarjeta no entra al conteo de caja
    assert turno_service.get_expected_cash(turno) == 1200
    with db_manager.get_conn() as con:
        assert con.execute("SELECT turno_id, user_id FROM abonos WHERE medio='efectivo'").fetchone() == (turno, 1)
        assert con.execute("SELECT turno_id FROM abonos WHERE medio='tarjeta'").fetchone()[0] == turno  # 0.2.9: el cierre lo informa
    assert turno_service.close_turn(turno, 1200, 1)["diferencia"] == 0


def test_sin_turno_abierto_no_se_recibe_abono_en_efectivo(temp_db):
    cid = fs.create_cliente("Juana")
    _fiar(cid, 3000)
    turno_service.close_turn(_turno(), 0, 1)
    with pytest.raises(ValueError, match="turno abierto"):
        fs.registrar_abono(cid, 1000, "efectivo")
    fs.registrar_abono(cid, 1000, "tarjeta")  # tarjeta no necesita turno
    assert fs.get_cliente(cid)["saldo"] == 2000


def test_anular_venta_fiada_rebaja_la_deuda(temp_db):
    cid = fs.create_cliente("Juana")
    s1 = _fiar(cid, 3000)
    _fiar(cid, 1000)
    sales_service.annul_sale(s1)
    assert fs.get_cliente(cid)["saldo"] == 1000
    h = fs.historial(cid)
    assert [(c["sale_id"], c["status"]) for c in h["compras"]][-1] == (s1, "anulada")  # queda en el historial


def test_deudores_ordenados_por_saldo_y_buscador(temp_db):
    for nombre, monto in (("Ana", 1000), ("Bruno", 5000), ("Carla", 3000)):
        _fiar(fs.create_cliente(nombre), monto)
    fs.create_cliente("Dino")  # sin deuda
    assert [c["nombre"] for c in fs.list_clientes(solo_con_deuda=True)] == ["Bruno", "Carla", "Ana"]
    assert [c["nombre"] for c in fs.list_clientes()] == ["Bruno", "Carla", "Ana", "Dino"]
    assert [c["nombre"] for c in fs.list_clientes("ar")] == ["Carla"]


def test_historial_compras_y_abonos(temp_db):
    cid = fs.create_cliente("Juana")
    s1 = _fiar(cid, 3000)
    fs.registrar_abono(cid, 500, "tarjeta")
    h = fs.historial(cid)
    assert h["cliente"]["saldo"] == 2500
    assert [(c["sale_id"], c["total"]) for c in h["compras"]] == [(s1, 3000)]
    assert [(a["monto"], a["medio"], a["usuario"]) for a in h["abonos"]] == [(500, "tarjeta", "AdminTest")]
    with pytest.raises(ValueError):
        fs.historial(999)


# ---------- licencia ----------
def test_solo_lectura_no_fia_ni_abona(temp_db):
    cid = fs.create_cliente("Juana")
    _fiar(cid, 3000)
    tid, _ = _ticket()
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(licencia.SoloLecturaError):
        sales_service.cobrar_ticket(tid, pay_method="fiado", cliente_fiado_id=cid)
    with pytest.raises(licencia.SoloLecturaError):
        fs.registrar_abono(cid, 1000, "efectivo")
    with pytest.raises(licencia.SoloLecturaError):
        fs.create_cliente("Otro")
    assert fs.get_cliente(cid)["saldo"] == 3000  # leer sigue permitido


# ---------- multi-caja: por API ----------
@pytest.fixture
def caja_cliente(temp_db, tmp_path, monkeypatch):
    """ApiClient de una caja cliente contra la API de la Caja 1, con un cajero logueado y su turno."""
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    uid = us.create_user("Remota", "cajero", "2468")
    from conftest import CAJA_ID_TESTS  # Fase AR: el turno del cajero remoto es de su caja cliente
    # Un solo turno por caja: la caja cliente ya tiene el suyo (conftest) y el cajero lo hereda.
    turno = turno_service.get_open_turn(uid, caja_id=CAJA_ID_TESTS)["id"]
    tid, pid = _ticket(4000)  # productos y ticket los arma el admin antes de pasar al cajero
    cliente = ApiClient("http://caja1:8780", _FlaskSession(create_app().test_client()), token=TOKEN)
    session.cerrar()
    session.iniciar(cliente.login("Remota", "2468"))
    return cliente, uid, turno, tid, pid


def test_fiar_y_abonar_por_api(caja_cliente):
    cliente, uid, turno, tid, pid = caja_cliente
    with pytest.raises(ApiError) as exc:
        cliente.cobrar(tid, "fiado")
    assert exc.value.status == 409 and ps.get_product(pid)["stock"] == 10

    cid = cliente.create_cliente_fiado("Juana", "+56911112222")
    sale_id, _ = cliente.cobrar(tid, "fiado", cliente_fiado_id=cid)
    with db_manager.get_conn() as con:
        assert con.execute("SELECT user_id, turno_id, cliente_fiado_id FROM sales WHERE id=?",
                           (sale_id,)).fetchone() == (uid, turno, cid)
    assert [(c["nombre"], c["saldo"]) for c in cliente.list_clientes_fiado(solo_con_deuda=True)] == [("Juana", 4000)]

    cliente.registrar_abono(cid, 1500, "efectivo")
    assert cliente.historial_fiado(cid)["cliente"]["saldo"] == 2500
    assert turno_service.get_expected_cash(turno) == 1500  # el abono entra al turno del cajero remoto
    with pytest.raises(ApiError) as exc:
        cliente.registrar_abono(cid, 9999, "efectivo")
    assert exc.value.status == 409


def test_api_fiados_valida_entrada_y_usuario(caja_cliente):
    cliente = caja_cliente[0]
    cliente.create_cliente_fiado("Juana")
    with pytest.raises(ValueError, match="Ya existe"):
        cliente.create_cliente_fiado("Juana")
    cid = fs.list_clientes("Juana")[0]["id"]
    with pytest.raises(ApiError) as exc:
        cliente._request("POST", f"/api/fiados/clientes/{cid}/abonos", json={"monto": "100", "medio": "efectivo"})
    assert exc.value.status == 400
    with pytest.raises(ApiError) as exc:
        cliente.historial_fiado(999)
    assert exc.value.status == 404
    session.cerrar()
    cliente.cerrar_sesion_api()  # sin token de sesion la API no muestra deudas (QA 0.2.2)
    with pytest.raises(ApiError) as exc:
        cliente.list_clientes_fiado()
    assert exc.value.status == 401


def test_api_solo_lectura_bloquea_fiar_y_abonar(caja_cliente):
    cliente, _, _, tid, _ = caja_cliente
    cid = cliente.create_cliente_fiado("Juana")
    licencia.set_modo(licencia.SOLO_LECTURA)
    for llamada in (lambda: cliente.cobrar(tid, "fiado", cliente_fiado_id=cid),
                    lambda: cliente.registrar_abono(cid, 100, "tarjeta")):
        with pytest.raises(ApiError) as exc:
            llamada()
        assert exc.value.status == 403


# ---------- interfaz ----------
def _abiertos(page):
    import flet as ft
    return [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open]


def test_ui_cobro_fiado_crea_cliente_ahi_mismo(temp_db, tmp_path, monkeypatch):
    import asyncio
    from tests.test_usuarios_w import _main
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    pid = ps.create_product("Prod fiado", 2500, stock=10)
    page = _main()
    # El POS cobra su ticket actual (el que abrio al arrancar): se le agrega la linea.
    (actual,) = ts.list_open_tickets()
    ts.add_item(actual["id"], pid, 1, 2500)

    cobrar = next(c for c in _recorrer(page) if getattr(c, "content", None) is not None
                  and str(getattr(c.content, "value", "")).startswith("Dejar fiado"))
    cobrar.on_click(None)
    (dlg,) = _abiertos(page)
    confirmar = dlg.actions[0]
    assert confirmar.disabled is True  # sin cliente no se fia

    # Separado en dos bloques con un «o» al medio: una cosa o la otra.
    fiado_box = next(c for c in dlg.content.controls if len(getattr(getattr(c, "content", None), "controls", [])) == 4
                     and getattr(c.content.controls[0], "value", "") == "Cliente del fiado")
    titulo, bloque_existente, separador, bloque_nuevo = fiado_box.content.controls
    assert titulo.value == "Cliente del fiado"
    fila_existente = bloque_existente.content.controls[0]
    assert fila_existente.controls[0].value == "Elegir cliente existente"
    assert fila_existente.controls[1].tooltip == "Buscar cliente"  # lupa
    assert [c.value for c in separador.controls if getattr(c, "value", None)] == ["o"]
    assert bloque_nuevo.content.controls[0].value == "Crear cliente nuevo"
    existente = bloque_existente.content.controls[1]
    _tit, nuevo, tel = bloque_nuevo.content.controls
    assert nuevo.label == "Nombre del cliente nuevo"

    nuevo.value, tel.value = "Juana", "+56911112222"
    nuevo.on_change(None)
    assert existente.value is None  # escribir nuevo deselege el existente
    assert bloque_existente.opacity < 1 and bloque_nuevo.opacity == 1
    assert confirmar.disabled is False
    confirmar.on_click(None)

    (juana,) = fs.list_clientes("Juana")
    assert juana["saldo"] == 2500 and juana["telefono"] == "+56911112222"
    assert ps.get_product(pid)["stock"] == 9
    assert _abiertos(page) == []  # 0.2.13: sin cuadro tras fiar
    from tests.test_respuesta_perdida_ui import _texto
    from tests.test_venta_rapida_0213 import _ultimo
    assert "fiada" in _ultimo(page)


def test_ui_cobro_fiado_existente_preseleccionado_y_exclusion(temp_db, tmp_path, monkeypatch):
    import asyncio
    from tests.test_usuarios_w import _main
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    cid = fs.create_cliente("Pedro")
    pid = ps.create_product("Prod fiado 2", 3000, stock=10)
    page = _main()
    (actual,) = ts.list_open_tickets()
    ts.add_item(actual["id"], pid, 1, 3000)
    ts.set_ticket_cliente(actual["id"], cid)  # cliente del ticket: preseleccionado

    cobrar = next(c for c in _recorrer(page) if getattr(c, "content", None) is not None
                  and str(getattr(c.content, "value", "")).startswith("Dejar fiado"))
    cobrar.on_click(None)
    (dlg,) = _abiertos(page)
    confirmar = dlg.actions[0]

    fiado_box = next(c for c in dlg.content.controls if len(getattr(getattr(c, "content", None), "controls", [])) == 4
                     and getattr(c.content.controls[0], "value", "") == "Cliente del fiado")
    _titulo, bloque_existente, _sep, bloque_nuevo = fiado_box.content.controls
    existente = bloque_existente.content.controls[1]
    _tit, nuevo, tel = bloque_nuevo.content.controls
    assert existente.value == str(cid)  # preselección intacta
    assert bloque_nuevo.opacity < 1 and bloque_existente.opacity == 1
    assert confirmar.disabled is False

    # Escribir un nuevo deselege el existente; volver a elegirlo limpia el nuevo.
    nuevo.value, tel.value = "Otra", "+56900000000"
    nuevo.on_change(None)
    assert existente.value is None
    existente.value = str(cid)
    existente.on_select(None)
    assert nuevo.value == "" and tel.value == ""
    assert confirmar.disabled is False

    confirmar.on_click(None)
    assert fs.get_cliente(cid)["saldo"] == 3000
    assert fs.list_clientes("Otra") == []


def _recorrer(control_o_page):
    """Todos los controles del arbol de la pagina (controls, content y actions)."""
    import flet as ft
    pend = list(getattr(control_o_page, "controls", []))
    while pend:
        c = pend.pop()
        yield c
        for attr in ("controls", "content", "actions"):
            v = getattr(c, attr, None)
            pend += v if isinstance(v, list) else [v] if isinstance(v, ft.Control) else []


def test_ui_pestana_clientes_lista_detalle_y_abono(temp_db, tmp_path, monkeypatch):
    import asyncio
    from tests.test_flet_reportes_config import _pestanas, _area
    from tests.test_usuarios_w import _main
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    _fiar(fs.create_cliente("Ana"), 1000)
    bruno = fs.create_cliente("Bruno")
    _fiar(bruno, 5000)
    page = _main()
    asyncio.run(_pestanas(page)["Clientes"].on_click(None))
    vista = _area(page).controls[0].content
    assert [t.title.value for t in vista.lista.controls] == ["Bruno", "Ana"]

    vista.search.value = "an"
    vista.load_data()
    assert [t.title.value for t in vista.lista.controls] == ["Ana"]
    vista.search.value = ""
    vista.load_data()

    vista.lista.controls[0].on_click(None)  # Bruno
    abonar = next(c for c in _recorrer(vista) if getattr(c, "content", None) == "Registrar abono")
    abonar.on_click(None)
    (dlg,) = _abiertos(page)
    monto, medio = dlg.content.controls[1], dlg.content.controls[2]
    assert monto.value == "$5.000"
    monto.value, medio.value = "2.000", "efectivo"
    dlg.actions[1].on_click(None)
    assert fs.get_cliente(bruno)["saldo"] == 3000 and dlg.open is False
    assert [t.title.value for t in vista.lista.controls] == ["Bruno", "Ana"]  # 3000 > 1000

    licencia.set_modo(licencia.SOLO_LECTURA)
    vista.set_read_only(True)
    vista.show_detalle(bruno)
    abonar = next(c for c in _recorrer(vista) if getattr(c, "content", None) == "Registrar abono")
    assert abonar.disabled is True


# ---------- fiados opcionales por local ----------
def test_fiados_desactivados_bloquean_fiar_pero_no_abonar(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    cid = fs.create_cliente("Rosa")
    _fiar(cid, 3000)
    assert fs.hay_saldos_pendientes() is True
    core_config.save_config({**core_config.DEFAULT_CONFIG, "fiados_enabled": False})
    tid, _ = _ticket(1000)
    with pytest.raises(ValueError, match="desactivados"):
        sales_service.cobrar_ticket(tid, pay_method="fiado", cliente_fiado_id=cid)
    # Crear/editar cliente ya no depende de fiados (sirve para notas).
    assert fs.create_cliente("Nuevo", notas="Sin sal")
    # La deuda anterior sigue cobrable: abonar no se bloquea.
    fs.registrar_abono(cid, 3000, "tarjeta")
    assert fs.get_cliente(cid)["saldo"] == 0
    assert fs.hay_saldos_pendientes() is False
