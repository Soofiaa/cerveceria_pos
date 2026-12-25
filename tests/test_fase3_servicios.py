"""QA 0.2.8 fase 3, servicios y API: subcuenta con identificador, reloj, PIN del descuento, packs,
Developer abierto en la Caja 1, busqueda sin tildes y licencia vencida."""

import json
import threading
import time
from datetime import date, timedelta

import pytest

from core import db_manager
from core import licencia
from core import product_service as ps
from core import sales_service as ss
from core import session
from core import ticket_service as ts
from core import user_service as us
from flet_app.api_client import ApiError, RespuestaPerdida
from flet_app.backend import RemoteBackend
from flet_app.intencion import Intencion
from tests.test_licencia_t import PEM, _firmar, _payload
from tests.test_respuesta_perdida_ui import TOKEN, _n, _producto, _q, red, remota  # noqa: F401


# ---------- 1. subcuenta con identificador ----------
def _ticket(remota, qty=3):
    pid = _producto()
    tid = remota.create_ticket()
    remota.add_item(tid, pid, qty, 10000)
    return pid, tid, [{"item_id": remota.list_items(tid)[0]["id"], "qty": 1}]


def _cobrar_sub(remota, op, tid, sel, **kw):
    return op.ejecutar(remota.cobrar, tid, "efectivo", expected_total=10000, seleccion=sel, **kw)


def test_subcuenta_con_respuesta_perdida_devuelve_la_venta_original(red, remota):  # noqa: F811
    pid, tid, sel = _ticket(remota)
    op = Intencion()
    red.perder = 1
    with pytest.raises(RespuestaPerdida):
        _cobrar_sub(remota, op, tid, sel)
    ids = {_cobrar_sub(remota, op, tid, sel)[0] for _ in range(3)}
    assert _q("SELECT id, total FROM sales") == [(ids.pop(), 10000)] and not ids
    assert ts.list_items(tid)[0]["qty"] == 2 and ps.get_product(pid)["stock"] == 49
    # otra persona paga lo mismo del mismo ticket: es otra subcuenta y se cobra
    _cobrar_sub(remota, Intencion(), tid, sel)
    assert _n("SELECT COUNT(*) FROM sales") == 2 and ts.list_items(tid)[0]["qty"] == 1


def test_subcuenta_que_se_lleva_todo_tambien_recupera_la_venta(red, remota):  # noqa: F811
    _pid, tid, sel = _ticket(remota, qty=1)
    op = Intencion()
    red.perder = 1
    with pytest.raises(RespuestaPerdida):
        _cobrar_sub(remota, op, tid, sel)
    assert _cobrar_sub(remota, op, tid, sel)[0] == _n("SELECT id FROM sales")
    assert _n("SELECT COUNT(*) FROM sales") == 1


def test_dividir_por_monto_con_respuesta_perdida_devuelve_la_venta_original(red, remota):  # noqa: F811
    pid, tid, _sel = _ticket(remota)
    pagos = [{"medio": "debito", "monto": 15000}] * 2
    op = Intencion()
    red.perder = 1
    with pytest.raises(RespuestaPerdida):
        op.ejecutar(remota.cobrar_por_monto, tid, pagos, expected_total=30000)
    assert op.ejecutar(remota.cobrar_por_monto, tid, pagos, expected_total=30000)[0] == _n("SELECT id FROM sales")
    assert _n("SELECT COUNT(*) FROM sales") == 1 and ps.get_product(pid)["stock"] == 47


def test_subcuentas_simultaneas_con_el_mismo_identificador_cobran_una_vez(red, remota):  # noqa: F811
    _pid, tid, sel = _ticket(remota)
    op, salida, barrera = Intencion(), [], threading.Barrier(4)

    def cobrar():
        barrera.wait()
        salida.append(_cobrar_sub(remota, op, tid, sel)[0])

    hilos = [threading.Thread(target=cobrar) for _ in range(4)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert len(salida) == 4 and len(set(salida)) == 1 and _n("SELECT COUNT(*) FROM sales") == 1


def test_subcuenta_con_otros_datos_es_conflicto_y_el_pin_no_queda_en_la_base(red, remota):  # noqa: F811
    us.create_user("Jefa", "admin", "4321")
    _pid, tid, sel = _ticket(remota)
    cajero = us.get_user(us.create_user("Caro", "cajero"))
    session.iniciar(cajero)
    remota.abrir_turno(0) if remota.turno_actual() is None else None
    op = Intencion()
    desc = dict(descuento_tipo="porcentaje", descuento_valor=10)
    venta = _cobrar_sub(remota, op, tid, sel, pin_admin="4321", **desc)[0]
    # El reintento no necesita el PIN otra vez, y la huella guardada no permite deducirlo.
    assert _cobrar_sub(remota, op, tid, sel, **desc)[0] == venta
    with pytest.raises(ApiError) as exc:
        op.ejecutar(remota.cobrar, tid, "debito", expected_total=10000, seleccion=sel)
    assert exc.value.codigo == "operacion_conflicto" and _n("SELECT COUNT(*) FROM sales") == 1


def test_cobro_completo_lleva_identificador_y_no_se_repite(red, remota):  # noqa: F811
    _pid, tid, _sel = _ticket(remota)
    remota.cobrar(tid, "efectivo", expected_total=30000)
    with pytest.raises(ApiError) as exc:
        remota.cobrar(tid, "efectivo", expected_total=30000)
    assert exc.value.status == 404 and _n("SELECT COUNT(*) FROM sales") == 1
    # 0.2.12: tambien el cobro completo lleva identificador, para reconocerlo si llega por la cola.
    assert _n("SELECT COUNT(*) FROM operaciones_api") == 1 == _n("SELECT COUNT(*) FROM sales WHERE op_id IS NOT NULL")


# ---------- 2. reloj adelantado ----------
HOY = date.today()
FUTURO = HOY + timedelta(days=40)


@pytest.fixture
def local(temp_db, tmp_path, monkeypatch, escalera_real):
    """Caja 1 con licencia vigente que estuvo 40 dias adelantada y vendio asi."""
    monkeypatch.setattr(licencia, "LICENCIA_PATH", str(tmp_path / "licencia.json"))
    monkeypatch.setattr(licencia, "CLAVE_PUBLICA_PEM", PEM)
    _licencia(tmp_path)
    admin = us.get_user(us.create_user("Sofia", "admin", "1234"))
    us.create_user("Caro", "cajero")
    pid = _producto()
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 1, 10000)
    sid = ss.cobrar_ticket(tid, "efectivo")[0]
    _fechar(sid, FUTURO)
    licencia.decidir_modo_al_abrir(hoy=FUTURO)
    session.iniciar(admin)
    return tmp_path


def _fechar(sid, dia):
    with db_manager.get_conn() as con:
        con.execute("UPDATE sales SET created_at=? WHERE id=?", (f"{dia.isoformat()} 12:00:00", sid))
        con.commit()


def _licencia(carpeta, **kw):
    p = _payload(**{"emitida_en": "2026-01-01", "plan": "perpetua", "vence_en": None, **kw})
    (carpeta / "licencia.json").write_text(json.dumps(_firmar(p)), encoding="utf-8")


def _registros(carpeta):
    f = carpeta / "reloj_recuperaciones.log"
    return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []


def test_admin_con_pin_recupera_la_app_y_queda_registrado(local):
    assert licencia.decidir_modo_al_abrir()["modo"] == "solo_lectura"
    aviso = licencia.get_aviso()
    assert HOY.strftime("%d-%m-%Y") in aviso and FUTURO.strftime("%d-%m-%Y") in aviso
    assert "administrador" in aviso and "confirm" in aviso.lower()
    assert licencia.recuperar_reloj("1234")["modo"] == "normal"
    assert not licencia.solo_lectura()
    r, = _registros(local)
    assert (r["usuario"], r["fecha_equipo"], r["ultima_fecha_vista"]) == ("Sofia", HOY.isoformat(), FUTURO.isoformat())
    assert r["cuando"].startswith(HOY.isoformat())
    # sigue operando en los arranques siguientes, aunque la venta del futuro este en la base
    for d in (HOY, HOY + timedelta(days=1)):
        assert licencia.decidir_modo_al_abrir(hoy=d)["modo"] == "normal"


def test_el_control_del_reloj_sigue_vivo_despues_de_recuperar(local):
    licencia.decidir_modo_al_abrir()
    licencia.recuperar_reloj("1234")
    assert licencia.decidir_modo_al_abrir(hoy=HOY - timedelta(days=1))["modo"] == "solo_lectura"
    licencia.decidir_modo_al_abrir(hoy=HOY)
    pid = _producto("Otra")
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 1, 10000)
    _fechar(ss.cobrar_ticket(tid, "efectivo")[0], HOY + timedelta(days=5))  # se volvio a adelantar
    assert licencia.decidir_modo_al_abrir(hoy=HOY)["modo"] == "solo_lectura"


@pytest.mark.parametrize("dias, modo", [(5, "aviso"), (-5, "gracia"), (-30, "solo_lectura")])
def test_recuperar_el_reloj_no_salta_la_escalera_de_la_licencia(local, dias, modo):
    _licencia(local, plan="mensual", vence_en=(HOY + timedelta(days=dias)).isoformat())
    licencia.decidir_modo_al_abrir()
    assert licencia.recuperar_reloj("1234")["modo"] == modo
    if modo == "solo_lectura":
        assert "vencida" in licencia.get_aviso()


def test_no_se_confirma_una_fecha_anterior_a_la_emision_de_la_licencia(local):
    _licencia(local, plan="mensual", emitida_en=(HOY - timedelta(days=2)).isoformat(),
              vence_en=(HOY + timedelta(days=30)).isoformat())
    atras = HOY - timedelta(days=60)
    licencia.decidir_modo_al_abrir(hoy=atras)
    with pytest.raises(ValueError, match="emiti"):
        licencia.recuperar_reloj("1234", hoy=atras)
    assert licencia.solo_lectura() and _registros(local) == []


def test_cajero_sin_sesion_o_pin_malo_no_recuperan(local):
    licencia.decidir_modo_al_abrir()
    with pytest.raises(PermissionError):
        licencia.recuperar_reloj("0000")
    session.iniciar(us.authenticate("Caro"))
    with pytest.raises(PermissionError):
        licencia.recuperar_reloj("1234")
    session.cerrar()
    with pytest.raises(PermissionError):
        licencia.recuperar_reloj("1234")
    assert licencia.solo_lectura() and _registros(local) == []


def test_si_no_se_puede_registrar_no_se_recupera(local, monkeypatch):
    licencia.decidir_modo_al_abrir()
    (local / "reloj_recuperaciones.log").mkdir()
    with pytest.raises(ValueError, match="registr"):
        licencia.recuperar_reloj("1234")
    assert licencia.solo_lectura()


def test_recuperar_no_levanta_el_bloqueo_por_respaldo_restaurado(local):
    licencia.decidir_modo_al_abrir()
    licencia.bloquear_hasta_reiniciar("Reinicia")
    with pytest.raises(ValueError):
        licencia.recuperar_reloj("1234")
    assert licencia.get_aviso() == "Reinicia"


# ---------- 3. PIN de admin desde el descuento ----------
@pytest.fixture
def cajero(red):  # noqa: F811
    us.create_user("Jefa", "admin", "4321")
    u = us.get_user(us.create_user("Caro", "cajero"))
    pid = _producto()
    session.iniciar(u)
    return u, pid


def _intento(pid, pin, backend=None):
    if backend is not None and backend.turno_actual() is None:
        backend.abrir_turno(0)
    tid = ts.create_ticket()
    ts.add_item(tid, pid, 1, 10000)
    kw = dict(expected_total=10000, descuento_tipo="porcentaje", descuento_valor=10, pin_admin=pin)
    if backend is None:
        return ss.cobrar_ticket(tid, "efectivo", **kw)
    return backend.cobrar(tid, "efectivo", **kw)


def test_30_pin_malos_en_pantalla_bloquean_y_el_correcto_no_entra(cajero):
    _u, pid = cajero
    mensajes = []
    for n in range(30):
        with pytest.raises(PermissionError) as exc:
            _intento(pid, f"{n:04d}")
        mensajes.append(exc.value.mensaje)
    assert all("no se cobró" in m for m in mensajes[:5])
    assert all("Espera 10 minutos" in m for m in mensajes[5:])
    with pytest.raises(PermissionError, match="Espera"):
        _intento(pid, "4321")
    assert _n("SELECT COUNT(*) FROM sales") == 0


def test_pantalla_y_api_cuentan_juntas(cajero, remota):  # noqa: F811
    _u, pid = cajero
    for n in range(3):
        with pytest.raises(PermissionError):
            _intento(pid, f"{n:04d}")
    for n in range(2):
        with pytest.raises(ApiError, match="no se cobró"):
            _intento(pid, f"{n:04d}", remota)
    with pytest.raises(ApiError, match="Espera") as exc:
        _intento(pid, "4321", remota)
    assert exc.value.status == 429
    with pytest.raises(PermissionError, match="Espera"):
        _intento(pid, "4321")


def test_cambiar_de_cajero_no_reinicia_la_cuenta(cajero):
    _u, pid = cajero
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})
    otra = us.get_user(us.create_user("Beto", "cajero"))
    for n in range(5):
        session.iniciar(otra if n % 2 else cajero[0])
        with pytest.raises(PermissionError):
            _intento(pid, f"{n:04d}")
    with pytest.raises(PermissionError, match="Espera"):
        _intento(pid, "4321")


def test_intentos_simultaneos_no_se_saltan_el_limite(cajero):
    u, _pid = cajero
    salida, barrera = [], threading.Barrier(12)

    def probar(n):
        barrera.wait()
        try:
            ss._autoriza_descuento(u, f"{n:04d}")
        except PermissionError as exc:
            salida.append("no se cobró" in str(exc))

    hilos = [threading.Thread(target=probar, args=(n,)) for n in range(12)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert sum(salida) == 5 and len(salida) == 12


def test_pin_correcto_antes_del_limite_y_despues_de_la_espera(cajero, monkeypatch):
    _u, pid = cajero
    for n in range(4):
        with pytest.raises(PermissionError):
            _intento(pid, f"{n:04d}")
    _intento(pid, "4321")
    for n in range(5):
        with pytest.raises(PermissionError, match="no se cobró"):
            _intento(pid, f"{n:04d}")
    real = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: real() + 601)
    _intento(pid, "4321")
    assert _n("SELECT COUNT(*) FROM sales") == 2


def test_el_bloqueo_del_descuento_no_toca_el_login_ni_al_admin(cajero, remota):  # noqa: F811
    _u, pid = cajero
    for n in range(6):
        with pytest.raises(PermissionError):
            _intento(pid, f"{n:04d}")
    assert us.authenticate("Jefa", "4321") and remota.login("Jefa", "4321")
    session.iniciar(us.authenticate("Jefa", "4321"))
    remota._session_token = ""
    _intento(pid, None)  # el admin no necesita PIN para su descuento
    assert _n("SELECT COUNT(*) FROM sales") == 1


# ---------- 5. Developer abierto en la Caja 1 ----------
@pytest.fixture
def con_developer(red, remota, monkeypatch):  # noqa: F811
    """La caja adicional entro como Caro; despues, en la Caja 1, soporte abre Developer."""
    dev = us.get_user(us.crear_developer("2468"))
    pid = _producto("Bebida")
    us.create_user("Caro", "cajero")
    assert remota.login("Caro", "")
    session.iniciar(dev)
    return remota, pid, dev


def test_developer_en_la_caja_1_no_frena_la_caja_adicional(con_developer):
    r, pid, _dev = con_developer
    assert [p["name"] for p in r.list_products("bebida")] == ["Bebida"]
    assert r.count_products("") >= 1 and r.get_product(pid)["id"] == pid
    if r.turno_actual() is None:
        r.abrir_turno(0)
    tid = r.create_ticket()
    r.add_item(tid, pid, 1, 10000)
    cid = r.create_cliente_fiado("Ana", "")
    assert [c["id"] for c in r.list_clientes_fiado("Ana")] == [cid]
    r.cobrar(tid, "efectivo", expected_total=10000)
    assert _n("SELECT COUNT(*) FROM sales") == 1


def test_developer_sigue_limitado_en_la_caja_1_y_no_entra_por_api(con_developer):
    r, pid, dev = con_developer
    r.list_products("")
    assert session.actual()["id"] == dev["id"]  # la sesion local no cambio
    for fn in (lambda: ps.list_products(""), ts.create_ticket, lambda: ps.get_product(pid)):
        with pytest.raises(session.SinPermisoError):
            fn()
    assert r.login("Developer", "2468") is None
    otra = RemoteBackend("http://caja1:8780", r._session, TOKEN)
    otra._headers["X-User-Id"] = str(dev["id"])
    with pytest.raises(ApiError) as exc:
        otra.list_products("")
    assert exc.value.status == 403


# ---------- 6. busqueda ----------
def _nombres(fuente, q):
    return [p["name"] for p in fuente.list_products(q)]


@pytest.mark.parametrize("donde", ["local", "adicional"])
def test_busqueda_sin_tildes_ene_ni_mayusculas(red, remota, donde):  # noqa: F811
    for n in ("PIÑA EN TARRO", "Café molido", "Pina colada", "Ñoquis"):
        ps.create_product(n, 1000)
    f = ps if donde == "local" else remota
    for q in ("piña", "pina", "PIÑA", "Piña"):
        assert sorted(_nombres(f, q)) == ["PIÑA EN TARRO", "Pina colada"]
        assert f.count_products(q) == 2
    for q in ("cafe", "CAFÉ", "café"):
        assert _nombres(f, q) == ["Café molido"]
    assert _nombres(f, "noquis") == ["Ñoquis"] and _nombres(f, "pin\u0303a en") == ["PIÑA EN TARRO"]


def test_el_codigo_sigue_calzando_exacto(red):  # noqa: F811
    a = ps.create_product("Uno", 1000, barcode="N1234")
    b = ps.create_product("Dos", 1000, barcode="Ñ1234")
    c = ps.create_product("Volumen 5²", 1000, barcode="780")
    assert ps.find_product_by_exact_code_or_name("N1234")["id"] == a
    assert ps.find_product_by_exact_code_or_name("Ñ1234")["id"] == b
    assert ps.find_product_by_exact_code_or_name("n1234")["id"] == a  # 0.2.13: codigo sin distinguir mayusculas (hue=HUE)
    assert _nombres(ps, "Ñ1234") == ["Dos"] and _nombres(ps, "N1234") == ["Uno"]
    assert _nombres(ps, "52") == [] and _nombres(ps, "780") == ["Volumen 5²"] and c


# ---------- 7. licencia vencida ----------
@pytest.fixture
def lic(tmp_path, monkeypatch):
    monkeypatch.setattr(licencia, "CLAVE_PUBLICA_PEM", PEM)
    monkeypatch.setattr(licencia, "LICENCIA_PATH", str(tmp_path / "licencia.json"))
    _licencia(tmp_path, plan="mensual", vence_en="2099-01-01")
    return tmp_path


def _vence(dias, **kw):
    return _firmar(_payload(plan="mensual", vence_en=(HOY + timedelta(days=dias)).isoformat(), **kw))


@pytest.mark.parametrize("dias", [-400, -11, -3])
@pytest.mark.parametrize("via", ["pegar", "archivo"])
def test_licencia_vencida_no_reemplaza_a_la_vigente(lic, dias, via):
    antes = (lic / "licencia.json").read_bytes()
    texto = json.dumps(_vence(dias))
    if via == "pegar":
        r = licencia.cargar_licencia_texto(texto)
    else:
        (lic / "vieja.json").write_text(texto, encoding="utf-8")
        r = licencia.cargar_licencia(str(lic / "vieja.json"))
    assert not r["valida"] and "vencida" in r["motivo"]
    assert (lic / "licencia.json").read_bytes() == antes and not (lic / "licencia.json.bak").exists()
    assert licencia.modo_licencia(licencia.leer_licencia_archivo())["modo"] == "normal"


def test_licencia_en_gracia_entra_solo_si_la_actual_no_deja_operar(lic):
    (lic / "licencia.json").write_text(json.dumps(_vence(-50)), encoding="utf-8")
    assert licencia.cargar_licencia_texto(json.dumps(_vence(-3)))["valida"]
    assert licencia.modo_licencia(licencia.leer_licencia_archivo())["modo"] == "gracia"


def test_licencia_valida_reemplaza_y_conserva_respaldo(lic):
    antes = (lic / "licencia.json").read_bytes()
    assert licencia.cargar_licencia_texto(json.dumps(_vence(30, cajas=5)))["valida"]
    assert licencia.leer_licencia_archivo()["payload"]["cajas"] == 5
    assert (lic / "licencia.json.bak").read_bytes() == antes
