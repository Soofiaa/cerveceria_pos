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
    btn_abrir = dlg.actions[0]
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
    btn_aceptar = res_dlg.actions[0]
    btn_aceptar.on_click(None)
    assert done is True
