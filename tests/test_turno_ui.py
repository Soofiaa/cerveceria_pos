import pytest
import flet as ft
from core import session, turno_service
from flet_app import turnos_view

class FakePage:
    def __init__(self):
        self.overlay = []
    def update(self):
        pass

def test_turno_pide_fondo_inicial_al_entrar(temp_db):
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})
    # Cerrar el turno abierto por defecto para simular entrada sin turno
    turn = turno_service.get_open_turn(1, "Caja 1")
    if turn:
        turno_service.close_turn(turn["id"], 5000, 1)

    page = FakePage()
    done = False
    def on_done():
        nonlocal done
        done = True

    turnos_view.open_turn_dialog(page, on_done)
    assert len(page.overlay) == 1
    dlg = page.overlay[0]
    assert dlg.title.value == "Abrir Turno"
    
    # Simular ingreso de fondo y click en Abrir
    tf = dlg.content.controls[1]
    tf.value = "10000"
    
    # Ejecutar accion de abrir
    btn_abrir = dlg.actions[-1]
    btn_abrir.on_click(None)
    
    assert done is True
    assert turno_service.get_open_turn(1, "Caja 1") is not None

def test_cierre_turno_dialog_muestra_conteo_ciego(temp_db):
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})
    # Asegurar turno abierto
    if not turno_service.get_open_turn(1, "Caja 1"):
        turno_service.open_turn(1, "Caja 1", 5000)

    page = FakePage()
    done = False
    def on_done():
        nonlocal done
        done = True

    turnos_view.close_turn_dialog(page, on_done)
    assert len(page.overlay) == 1
    dlg = page.overlay[0]
    assert dlg.title.value == "Cerrar Turno (Ciego)"
    
    # Ingresar conteo ciego
    tf = dlg.content.controls[1]
    tf.value = "5000"
    
    btn_cerrar = dlg.actions[1]
    btn_cerrar.on_click(None)
    
    # Debe aparecer el dialogo de resumen despues de cerrar
    assert len(page.overlay) == 2
    res_dlg = page.overlay[1]
    assert res_dlg.title.value == "Resumen de Cierre de Turno"
    
    # Aceptar resumen
    btn_aceptar = res_dlg.actions[-1]
    btn_aceptar.on_click(None)
    assert done is True


def _buscar(control, pred):
    """Recorre el arbol de controles de Flet y devuelve el primero que cumple pred."""
    if pred(control):
        return control
    hijos = []
    for attr in ("controls", "content", "actions"):
        v = getattr(control, attr, None)
        hijos += v if isinstance(v, list) else [v] if isinstance(v, ft.Control) else []
    for h in hijos:
        r = _buscar(h, pred)
        if r is not None:
            return r
    return None


def test_pos_muestra_boton_cerrar_turno_que_abre_conteo_ciego(temp_db, tmp_path, monkeypatch):
    from core import config as core_config
    from tests.test_usuarios_w import _abiertos, _main
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    page = _main()  # temp_db deja sesion de admin con turno abierto: no hay dialogos
    assert _abiertos(page) == []
    btn = next(b for b in (_buscar(c, lambda x: getattr(x, "content", None) == "Cerrar turno")
                           for c in page.controls) if b)
    assert btn.visible is not False
    btn.on_click(None)
    assert [d.title.value for d in _abiertos(page)] == ["Cerrar Turno (Ciego)"]

def test_abrir_turno_cancelar_no_abre_ni_atrapa(temp_db):
    # En solo lectura abrir falla; Cancelar debe cerrar sin abrir turno ni llamar on_done.
    session.iniciar({"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1})
    turn = turno_service.get_open_turn(1, "Caja 1")
    if turn:
        turno_service.close_turn(turn["id"], 0, 1)
    page = FakePage()
    done = False
    def on_done():
        nonlocal done
        done = True
    turnos_view.open_turn_dialog(page, on_done)
    dlg = page.overlay[0]
    cancelar = dlg.actions[0]
    cancelar.on_click(None)
    assert dlg.open is False
    assert done is False
    assert turno_service.get_open_turn(1, "Caja 1") is None
