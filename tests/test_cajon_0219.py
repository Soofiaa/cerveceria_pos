"""0.2.19: abrir el cajon de dinero al cobrar en efectivo. Apagado por defecto y nunca frena la venta."""
import socket
import threading

import flet as ft
import pytest

from core import config as core_config
from core import product_service as ps
from core import registro_errores
from flet_app import boletas as bol
from flet_app import main as pos_main
from flet_app.config_view import ConfigView
from flet_app.theme import get_theme
from tests.test_dividir_am import _abrir_dividir
from tests.test_fase3_ui import _pulsar, _correr
from tests.test_modo_cliente import FakePage, _cobrar_btn, _dialogs, _search_input
from tests.test_rendimiento import _controles
from tests.test_respuesta_perdida_ui import _n
from tests.test_vender_sin_caja1_0212 import _cobrar as _cobrar_sin_red
from tests.test_vender_sin_caja1_0212 import _escanear, b, pantalla, prods, red  # noqa: F401

PULSO = b"\x1bp\x00\x19\xfa\x1bp\x01\x19\xfa"  # ESC p: las dos conexiones posibles del cajon


@pytest.fixture(autouse=True)
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG))


@pytest.fixture
def anotado(monkeypatch):
    r = []
    monkeypatch.setattr(registro_errores, "registrar", lambda op, exc=None, **k: r.append((op, str(exc))))
    return r


def _esperar():
    for h in threading.enumerate():
        if h.name == "cajon":
            h.join(5)


# ---------- que se manda y a donde ----------
def test_por_red_manda_solo_el_pulso(monkeypatch):
    env = []
    monkeypatch.setattr(bol, "send_escpos_network", lambda p, h, port, timeout=6: env.append((p, h, port)))
    bol.abrir_cajon({"print_mode": "escpos_red", "host": "192.168.1.50", "port": 9100})
    assert env == [(PULSO, "192.168.1.50", 9100)]


@pytest.mark.parametrize("modo", ["windows", "escpos_windows"])
def test_impresora_de_windows_recibe_el_pulso_directo(monkeypatch, modo):
    env = []
    monkeypatch.setattr(bol, "send_raw_windows", lambda p, impresora, trabajo: env.append((p, impresora)))
    monkeypatch.setattr(bol, "default_windows_printer", lambda: "XP-80")
    bol.abrir_cajon({"print_mode": modo, "printer": "EPSON TM-T20"})
    bol.abrir_cajon({"print_mode": modo, "printer": ""})  # como al imprimir: la predeterminada
    assert env == [(PULSO, "EPSON TM-T20"), (PULSO, "XP-80")]


def test_el_comprobante_no_abre_el_cajon():
    """Reimprimir o imprimir un pago con tarjeta no puede abrirlo."""
    data = {"business_name": "X", "rut": "", "address": "", "phone": "", "sale_id": 1, "created_at": "2026-12-24 10:00:00",
            "items": [], "subtotal": 0, "descuento": 0, "descuento_motivo": None, "redondeo": 0, "deposito_envases": 0,
            "devolucion_envases": 0, "propina": 0, "total": 0, "pay_method": "efectivo", "pay_label": "Efectivo",
            "received": 0, "change": 0, "pagos": [], "mixto": [], "dte_estado": None, "dte_folio": None}
    assert b"\x1bp" not in bol.escpos_bytes(data)


# ---------- al cobrar ----------
def test_apagado_por_defecto_no_manda_nada(monkeypatch):
    monkeypatch.setattr(bol, "abrir_cajon", lambda c, **k: pytest.fail("apagado"))
    assert bol.load_settings()[1]["abrir_cajon"] is False
    bol.abrir_cajon_al_cobrar()
    assert not [h for h in threading.enumerate() if h.name == "cajon"]


@pytest.mark.parametrize("error", [bol.BoletaError("apagada"), OSError("sin red"), ImportError("sin pywin32")])
def test_si_falla_solo_queda_en_el_registro(monkeypatch, anotado, error):
    def falla(c, **k):
        raise error
    bol.save_settings(boleta={"abrir_cajon": True})
    monkeypatch.setattr(bol, "abrir_cajon", falla)
    bol.abrir_cajon_al_cobrar()
    _esperar()
    assert anotado == [("Abrir el cajón de dinero", str(error))]


def test_configuracion_ilegible_tampoco_frena(monkeypatch, anotado):
    monkeypatch.setattr(bol, "load_settings", lambda: 1 / 0)
    bol.abrir_cajon_al_cobrar()
    _esperar()
    assert anotado and anotado[0][0] == "Abrir el cajón de dinero"


def test_una_impresora_que_no_contesta_no_espera_el_cobro(monkeypatch):
    soltar, llego = threading.Event(), threading.Event()
    bol.save_settings(boleta={"abrir_cajon": True})
    monkeypatch.setattr(bol, "abrir_cajon", lambda c, **k: (llego.set(), soltar.wait(5)))
    bol.abrir_cajon_al_cobrar()  # vuelve al tiro
    assert llego.wait(5) and not soltar.is_set()
    soltar.set()
    _esperar()


def test_el_pulso_y_el_comprobante_no_se_pisan(monkeypatch):
    """Muchas termicas de red atienden una sola conexion a la vez."""
    juntos, dentro = [], []

    def enviar(p, *a, **k):
        dentro.append(1)
        juntos.append(len(dentro))
        threading.Event().wait(.05)
        dentro.pop()
    monkeypatch.setattr(bol, "send_escpos_network", enviar)
    monkeypatch.setattr(bol, "escpos_bytes", lambda d, c: b"x")
    c = {"print_mode": "escpos_red", "host": "h", "paper_mm": 80}
    hs = [threading.Thread(target=f) for f in (lambda: bol.abrir_cajon(c), lambda: bol.print_receipt({}, c))]
    for h in hs:
        h.start()
    for h in hs:
        h.join()
    assert juntos == [1, 1]


# ---------- pantalla de venta ----------
@pytest.fixture
def pos(temp_db, monkeypatch):
    abierto = []
    monkeypatch.setattr(bol, "abrir_cajon_al_cobrar", lambda: abierto.append(1))
    ps.create_product("Bebida", 10000, barcode="7801", stock=50)
    page = FakePage()
    pos_main.main(page)
    buscador = _search_input(page)
    buscador.value = "7801"
    _correr(buscador.on_submit(None))
    return page, abierto


def _cobrar(page, metodo, efectivo=None):
    _correr(_cobrar_btn(page).on_click(None))
    dlg = _dialogs(page)[-1]
    m = next(c for c in dlg.content.controls if c.__class__.__name__ == "SelectorPagos")
    m.value = metodo
    if metodo != "efectivo":  # ya viene elegido
        _correr(m.on_change(None))
    if efectivo:
        campo = next(c for c in _controles(dlg) if isinstance(c, ft.TextField) and "fectivo" in str(c.label))
        campo.value = efectivo
        campo.on_change(None)
    _pulsar(dlg, "Cobrar sin imprimir (F2)")
    assert not dlg.open


@pytest.mark.parametrize("metodo,efectivo,veces", [("efectivo", None, 1), ("mixto", "4000", 1), ("debito", None, 0),
                                                   ("transferencia", None, 0)])
def test_se_abre_solo_si_entro_efectivo(pos, metodo, efectivo, veces):
    page, abierto = pos
    _cobrar(page, metodo, efectivo)
    assert len(abierto) == veces


@pytest.mark.parametrize("medios,veces", [(("debito", "efectivo"), 1), (("debito", "debito"), 0)])
def test_dividir_por_monto_lo_abre_una_vez_si_alguien_paga_en_efectivo(pos, medios, veces):
    page, abierto = pos
    dlg = _abrir_dividir(page)
    pagos = [c for c in _controles(dlg) if isinstance(c, ft.Dropdown) and any(o.key == "efectivo" for o in c.options)]
    assert len(pagos) >= 2
    for c, medio in zip(pagos[-2:], medios):
        c.value = medio
    next(c for c in _controles(dlg) if getattr(c, "content", None) == "Partes iguales").on_click(None)
    _pulsar(dlg, "Cobrar")
    assert not dlg.open and len(abierto) == veces


def test_venta_rechazada_no_lo_abre(pos, monkeypatch):
    page, abierto = pos
    monkeypatch.setattr(pos_main.backend, "cobrar", lambda *a, **k: (_ for _ in ()).throw(ValueError("no")), raising=False)
    _correr(_cobrar_btn(page).on_click(None))
    _pulsar(_dialogs(page)[-1], "Cobrar sin imprimir (F2)")
    assert abierto == []


# ---------- configuracion ----------
def _config():
    return ConfigView(FakePage(), get_theme("lila"), lambda n: None, lambda c: None)


def test_configuracion_guarda_y_conserva_la_opcion(temp_db):
    v = _config()
    assert v.sw_cajon.value is False
    v.sw_cajon.value = True
    assert v.hay_cambios_pendientes()
    otra = _config()
    otra.restore(v.snapshot())  # cambio de tema sin guardar
    assert otra.sw_cajon.value is True
    v._save()
    assert bol.load_settings()[1]["abrir_cajon"] is True and _config().sw_cajon.value is True


def test_probar_usa_lo_escrito_y_dice_el_resultado(temp_db, monkeypatch):
    usado = []
    monkeypatch.setattr(bol, "abrir_cajon", lambda c, **k: usado.append(c))
    v = _config()
    v.dd_mode.value, v.in_host.value = "escpos_red", "10.0.0.9"  # sin guardar todavia
    _correr(v._probar_cajon())
    assert usado[0]["print_mode"] == "escpos_red" and usado[0]["host"] == "10.0.0.9"
    assert "Si no se abrió" in v.cajon_msg.value

    def falla(c, **k):
        raise bol.BoletaError("Revisa que esté encendida.")
    monkeypatch.setattr(bol, "abrir_cajon", falla)
    _correr(v._probar_cajon())
    assert "Revisa que esté encendida." in v.cajon_msg.value


# ---------- de punta a punta ----------
def test_cobro_real_con_una_impresora_de_red(temp_db, monkeypatch):
    """Un puerto TCP hace de impresora: recibe exactamente el pulso al cobrar y nada con tarjeta."""
    llego = []
    with socket.create_server(("127.0.0.1", 0)) as srv:
        srv.settimeout(5)

        def escuchar():
            con, _ = srv.accept()
            with con:
                llego.append(b"".join(iter(lambda: con.recv(64), b"")))
        hilo = threading.Thread(target=escuchar)
        hilo.start()
        bol.save_settings(boleta={"abrir_cajon": True, "print_mode": "escpos_red", "host": "127.0.0.1",
                                  "port": srv.getsockname()[1]})
        ps.create_product("Bebida", 10000, barcode="7801", stock=50)
        page = FakePage()
        pos_main.main(page)
        for medio in ("debito", "efectivo"):
            buscador = _search_input(page)
            buscador.value = "7801"
            _correr(buscador.on_submit(None))
            _cobrar(page, medio)
            _esperar()
            assert len(llego) == (0 if medio == "debito" else 1) or not hilo.join(5)
    assert llego == [PULSO] and _n("SELECT COUNT(*) FROM sales") == 2


def test_impresora_de_red_apagada_la_venta_se_guarda_igual(temp_db, anotado):
    with socket.create_server(("127.0.0.1", 0)) as srv:
        puerto = srv.getsockname()[1]
    bol.save_settings(boleta={"abrir_cajon": True, "print_mode": "escpos_red", "host": "127.0.0.1", "port": puerto})
    ps.create_product("Bebida", 10000, barcode="7801", stock=50)
    page = FakePage()
    pos_main.main(page)
    buscador = _search_input(page)
    buscador.value = "7801"
    _correr(buscador.on_submit(None))
    _cobrar(page, "efectivo")
    _esperar()
    assert _n("SELECT COUNT(*) FROM sales") == 1 and _dialogs(page) == []
    assert [op for op, _ in anotado] == ["Abrir el cajón de dinero"]


def test_caja_adicional_abre_su_propio_cajon_tambien_sin_conexion(pantalla, red, prods, monkeypatch):  # noqa: F811
    abierto = []
    monkeypatch.setattr(bol, "abrir_cajon_al_cobrar", lambda: abierto.append(1))
    red.alive = False
    _escanear(pantalla, "7801")
    _cobrar_sin_red(pantalla)
    assert abierto == [1]
