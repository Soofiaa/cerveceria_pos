"""0.2.10: Mi POS ya no pide ni muestra el PIN de Developer. El candado de Boleta electronica sigue."""

from core import config as core_config
from core import session
from core import user_service as us
from tests.test_developer_boleta import _abiertos, _sin_usuarios
from tests.test_flet_reportes_config import FakePage
from tests.test_respuesta_perdida_ui import _texto


def test_crear_el_primer_admin_entra_directo(temp_db, tmp_path, monkeypatch):
    from flet_app import usuarios_view
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    _sin_usuarios()
    page, entrados = FakePage(), []
    usuarios_view.open_first_admin(page, entrados.append)
    (dlg,) = _abiertos(page)
    _, nombre, pin, pin2, _ = dlg.content.controls
    nombre.value, pin.value, pin2.value = "Ana", "1234", "1234"
    dlg.actions[0].on_click(None)
    assert _abiertos(page) == [] and entrados[0]["nombre"] == "Ana"


def test_usuarios_no_nombra_el_pin_de_soporte(temp_db):
    from flet_app import usuarios_view
    us.create_user("Ana", "admin", "1234")
    page = FakePage()
    usuarios_view.open_users_admin(page)
    texto = _texto(_abiertos(page))
    assert "Ana" in texto and "soporte" not in texto and "Developer" not in texto


def test_el_acceso_sigue_cerrado_sin_pin(temp_db):
    from core import db_manager
    db_manager.migrate_developer_oculto()
    session.cerrar()
    assert us.authenticate("Developer", "") is None and us.authenticate("Developer", "1234") is None
