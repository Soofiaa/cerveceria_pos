"""0.2.20: etiqueta manual en Etiquetas de precio.

Sofia (2026-12-25): escribir nombre y precio a mano, sin que exista como
producto en el catálogo. Mismo formato/tamaños que las demás, con copias,
sin crear ni modificar productos ni precios en la base.
"""
import pytest

from core import config as core_config
from core import db_manager
from core import etiquetas_service as etq
from core import product_service as ps
from tests.test_etiquetas_au import _controles, _dlg_etiquetas, _producto, _ui


def _productos_db():
    with db_manager.get_conn() as con:
        return con.execute("SELECT id, name, sale_price, stock FROM products ORDER BY id").fetchall()


def test_etiqueta_manual_valida_nombre_y_precio(temp_db):
    antes = _productos_db()
    et = etq.etiqueta_manual("  Queque casero  ", "$2.500")
    assert et["nombre"] == "Queque casero" and et["precio"] == "$2.500"
    assert et["id"] is None and et["barcode"] is None and et["deposito"] is None
    for nombre, precio in (("", 1000), ("   ", 1000), ("Pan", ""), ("Pan", "abc"),
                           ("Pan", 0), ("Pan", -5), ("x" * 121, 1000)):
        with pytest.raises(ValueError):
            etq.etiqueta_manual(nombre, precio)
    assert _productos_db() == antes  # no crea producto


def _abrir_etiquetas(tmp_path, monkeypatch):
    import flet_app.etiquetas_view as ev
    monkeypatch.setattr(core_config, "USER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    abiertos = []
    monkeypatch.setattr(ev, "abrir_pdf", abiertos.append)
    ft, page, view = _ui()
    view._open_etiquetas_dialog()
    return ft, page, _dlg_etiquetas(page, ft), abiertos


def _campo(dlg, label):
    return next(c for c in _controles(dlg.content)
                if c.__class__.__name__ == "TextField" and c.label == label)


def _boton(dlg, texto):
    return next(c for c in _controles(dlg.content)
                if c.__class__.__name__ in ("FilledButton", "OutlinedButton", "TextButton")
                and c.content == texto)


def _textos(dlg):
    return [c.value for c in _controles(dlg.content) if c.__class__.__name__ == "Text" and c.value]


def test_ui_etiqueta_manual_con_copias_sin_crear_producto(temp_db, tmp_path, monkeypatch):
    _producto("Arroz", 1100, barcode="7800001")
    antes = _productos_db()
    ft, page, dlg, abiertos = _abrir_etiquetas(tmp_path, monkeypatch)
    _campo(dlg, "Nombre de la etiqueta manual").value = "Queque casero"
    _campo(dlg, "Precio manual").value = "2500"
    _campo(dlg, "Copias manuales").value = "3"
    _boton(dlg, "Agregar etiqueta manual").on_click(None)
    textos = _textos(dlg)
    assert any("Queque casero" in t and "$2.500" in t for t in textos)  # previa/lista
    assert any("3 etiquetas" in t for t in textos)
    generar = [c for c in dlg.actions if c.content == "Guardar PDF"][0]
    assert generar.disabled is False
    generar.on_click(None)
    assert len(abiertos) == 1 and abiertos[0].endswith(".pdf")
    assert _productos_db() == antes  # ni crea ni modifica productos/precios


def test_ui_etiqueta_manual_se_mezcla_con_catalogo(temp_db, tmp_path, monkeypatch):
    _producto("Arroz", 1100, barcode="7800001")
    antes = _productos_db()
    ft, page, dlg, abiertos = _abrir_etiquetas(tmp_path, monkeypatch)
    chk = [c for c in _controles(dlg.content) if isinstance(c, ft.Checkbox)][0]
    chk.value = True
    chk.on_change(None)
    _campo(dlg, "Nombre de la etiqueta manual").value = "Empanada de pino"
    _campo(dlg, "Precio manual").value = "$1.800"
    _campo(dlg, "Copias manuales").value = "2"
    _boton(dlg, "Agregar etiqueta manual").on_click(None)
    assert any("3 etiquetas" in t for t in _textos(dlg))  # 1 de catálogo + 2 manuales
    [c for c in dlg.actions if c.content == "Guardar PDF"][0].on_click(None)
    assert len(abiertos) == 1
    assert _productos_db() == antes


def test_ui_etiqueta_manual_invalida_avisa_y_no_agrega(temp_db, tmp_path, monkeypatch):
    antes = _productos_db()
    ft, page, dlg, abiertos = _abrir_etiquetas(tmp_path, monkeypatch)
    for nombre, precio, copias in (("", "1000", "1"), ("Pan", "", "1"),
                                   ("Pan", "abc", "1"), ("Pan", "1000", "0"),
                                   ("Pan", "1000", "101")):
        _campo(dlg, "Nombre de la etiqueta manual").value = nombre
        _campo(dlg, "Precio manual").value = precio
        _campo(dlg, "Copias manuales").value = copias
        _boton(dlg, "Agregar etiqueta manual").on_click(None)
        assert any("manual" in t.lower() or "copias" in t.lower() or "precio" in t.lower()
                   or "nombre" in t.lower() for t in _textos(dlg))
    generar = [c for c in dlg.actions if c.content == "Guardar PDF"][0]
    assert generar.disabled is True
    assert _productos_db() == antes


def test_producto_comun_no_aparece_en_etiquetas_aunque_varie_el_nombre(temp_db, tmp_path, monkeypatch):
    # Sofia: en el menú de etiquetas se veía un «producto común» de $10.000.
    # El nombre exacto ya se filtraba; una variante sin tilde se colaba.
    ps.create_product("Producto comun", 10000, barcode="COM10000")
    ps.create_product("Arroz", 1100, barcode="7800001")
    antes = _productos_db()
    ft, page, dlg, abiertos = _abrir_etiquetas(tmp_path, monkeypatch)
    textos = _textos(dlg)
    assert not any("Producto comun" in t or "$10.000" in t for t in textos)
    assert any("Arroz" in t for t in textos)
    assert _productos_db() == antes  # sigue en la base, solo fuera de etiquetas
