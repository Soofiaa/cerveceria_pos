
import pytest
from core import turno_service, sales_service, db_manager, session, ticket_service, product_service

@pytest.fixture(autouse=True)
def _cerrar_turno_automatico_de_conftest():
    # El conftest abre un turno al arrancar temp_db; para probar apertura propia lo cerramos primero si se desea
    pass

def test_cierre_conteo_ciego_y_diferencia(temp_db):
    # Cerrar el turno que abre temp_db por defecto en Caja 1
    turno_abierto = turno_service.get_open_turn(1, "Caja 1")
    if turno_abierto:
        turno_service.close_turn(turno_abierto["id"], 0, 1)
        
    turno_id = turno_service.open_turn(1, "Caja 1", 1000)
    
    pid = product_service.create_product("Producto", 500, 200, stock=10)
    tid = ticket_service.create_ticket()
    ticket_service.add_item(tid, pid, 2, 500)
    ticket_service.set_pay_method(tid, "efectivo")
    sales_service.cobrar_ticket(tid, turno_id=turno_id)
    
    resultado = turno_service.close_turn(turno_id, 1900, 1)
    
    assert resultado["efectivo_esperado"] == 2000
    assert resultado["efectivo_contado"] == 1900
    assert resultado["diferencia"] == -100

def test_esperado_tarjeta_fuera_del_conteo(temp_db):
    turno_abierto = turno_service.get_open_turn(1, "Caja 1")
    if turno_abierto:
        turno_service.close_turn(turno_abierto["id"], 0, 1)

    turno_id = turno_service.open_turn(1, "Caja 1", 1000)
    pid = product_service.create_product("Producto", 500, 200, stock=10)
    
    tid1 = ticket_service.create_ticket()
    ticket_service.add_item(tid1, pid, 1, 500)
    ticket_service.set_pay_method(tid1, "efectivo")
    sales_service.cobrar_ticket(tid1, turno_id=turno_id)
    
    tid2 = ticket_service.create_ticket()
    ticket_service.add_item(tid2, pid, 1, 500)
    ticket_service.set_pay_method(tid2, "credito")
    sales_service.cobrar_ticket(tid2, turno_id=turno_id)
    
    esperado = turno_service.get_expected_cash(turno_id)
    assert esperado == 1500

def test_admin_cierra_turno_ajeno(temp_db):
    from core import user_service
    cajero_id = user_service.create_user("Cajero", "cajero", "1111")
    
    turno_abierto = turno_service.get_open_turn(1, "Caja 1")
    if turno_abierto:
        turno_service.close_turn(turno_abierto["id"], 0, 1)
        
    turno_id = turno_service.open_turn(cajero_id, "Caja 1", 0)
    turno_service.close_turn(turno_id, 0, 1)
    
    turn = turno_service.get_turn_by_id(turno_id)
    assert turn["cerrado"] is True

def test_caja_cliente_nombre_distinto(temp_db, tmp_path, monkeypatch):
    from flet_app import api_server
    from core import config as core_config
    # Simular que la config tiene el token correcto
    token = "tok-y"
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config({"api_token": token})
    
    app = api_server.create_app()
    client = app.test_client()
    
    tid = ticket_service.create_ticket()
    pid = product_service.create_product("P", 100, 50, stock=10)
    ticket_service.add_item(tid, pid, 1, 100)
    
    r = client.post(f"/api/tickets/{tid}/charge", 
                    json={"pay_method": "efectivo"},
                    headers={"X-Caja-Id": "1" * 32, "X-User-Id": "1", "X-Caja-Token": token})  # caja sin turno
    
    assert r.status_code == 403
