"""0.2.22: el alto de la etiqueta de hoja lo escribe la usuaria en cm."""
import pytest

from core import etiquetas_service as etq
from flet_app.etiquetas_diseno import medidas_de


def test_parse_alto_acepta_coma_y_punto():
    assert etq.parse_alto_etiqueta("2,8") == 28.0
    assert etq.parse_alto_etiqueta("2.8") == 28.0
    assert etq.parse_alto_etiqueta(" 3 ") == 30.0
    assert etq.parse_alto_etiqueta("1,5") == 15.0
    assert etq.parse_alto_etiqueta("6,0") == 60.0


@pytest.mark.parametrize("texto", ["", "abc", "1,4", "6,1", "0", "-2", "2,8,1"])
def test_parse_alto_invalido_mensaje_claro(texto):
    with pytest.raises(ValueError, match="1,5 y 6,0 cm"):
        etq.parse_alto_etiqueta(texto)


def test_medidas_con_alto_libre_recalcula_por_hoja():
    m = medidas_de("oficio", tamano=28.0)
    assert (m["ancho"], m["alto"]) == (58.0, 28.0)
    assert m["por_hoja"] == 33  # 3 x 11 filas
    for clave in ("carta", "a4"):
        assert medidas_de(clave, tamano="2,8")["alto"] == 28.0
    # Atajos anteriores siguen funcionando como claves.
    assert medidas_de("oficio", tamano="alto_23")["alto"] == 23.0


def test_rollo_aplica_alto_libre():
    # 0.2.23 (Sofia): el tamaño tambien aplica a los rollos chicos.
    assert medidas_de("rollo_58x40", tamano=28.0)["alto"] == 26.4
    assert medidas_de("rollo_58x40")["alto"] == 38.4  # sin elegir, el de siempre


def test_tamanos_predefinidos_persisten_y_se_borran(temp_db):
    from core import config as cfg
    nombres = [t["nombre"] for t in cfg.tamanos_etiquetas()]
    assert nombres == ["Congelador", "2,5 cm", "3,0 cm", "3,4 cm"]
    cfg.guardar_tamano_etiqueta("Repisa licores", "2,8")
    guardados = cfg.tamanos_etiquetas()  # relee config.json: persiste
    assert {"nombre": "Repisa licores", "alto_cm": 2.8} in guardados
    assert [t["nombre"] for t in guardados].count("Congelador") == 1
    cfg.borrar_tamano_etiqueta("Repisa licores")
    assert "Repisa licores" not in [t["nombre"] for t in cfg.tamanos_etiquetas()]


def test_ui_tamano_predefinido_respeta_precision_guardada(temp_db, tmp_path, monkeypatch):
    # Hallazgo Codex PR #91: 2,85 cm se guardaba como 28,5 mm, pero el
    # botón lo mostraba 2,9 cm y al elegirlo aplicaba 29 mm.
    from core import config as core_config
    from tests.test_etiqueta_manual_0220 import _abrir_etiquetas, _boton, _campo
    monkeypatch.setattr(core_config, "USER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.guardar_tamano_etiqueta("Repisa precisa", "2,85")
    assert {"nombre": "Repisa precisa", "alto_cm": 2.85} in core_config.tamanos_etiquetas()
    ft, page, dlg, _ = _abrir_etiquetas(tmp_path, monkeypatch)
    boton = _boton(dlg, "Repisa precisa · 2,85 cm")
    boton.on_click(None)
    assert _campo(dlg, "Alto de la etiqueta (cm)").value == "2,85"
    assert etq.parse_alto_etiqueta(_campo(dlg, "Alto de la etiqueta (cm)").value) == 28.5


def test_tamano_predefinido_duplicado_e_invalido(temp_db):
    from core import config as cfg
    with pytest.raises(ValueError, match="Ya existe"):
        cfg.guardar_tamano_etiqueta("congelador", "2,3")
    with pytest.raises(ValueError, match="nombre"):
        cfg.guardar_tamano_etiqueta("  ", "2,8")
    with pytest.raises(ValueError, match="1,5 y 6,0"):
        cfg.guardar_tamano_etiqueta("Muy alto", "9")


def test_ui_manuales_no_aplasta_lista_productos_1366x768(temp_db, tmp_path, monkeypatch):
    # Sofia (foto 2026-12-25): con 4 etiquetas manuales la lista de
    # productos quedaba achicada a un solo producto visible.
    from core import config as core_config
    from tests.test_etiqueta_manual_0220 import _abrir_etiquetas, _boton, _campo
    from tests.test_etiquetas_au import _controles, _producto
    for nombre in ("Arroz", "Fideos", "Azúcar", "Aceite"):
        _producto(nombre, 1000)
    ft, page, dlg, _ = _abrir_etiquetas(tmp_path, monkeypatch)
    for i in range(4):
        _campo(dlg, "Nombre de la etiqueta manual").value = f"Manual {i}"
        _campo(dlg, "Precio manual").value = "1000"
        _boton(dlg, "Agregar etiqueta manual").on_click(None)
    controles = _controles(dlg.content)
    manuales = next(c for c in controles if getattr(c, "data", None) == "manuales")
    assert len(manuales.controls) == 4
    assert manuales.scroll == ft.ScrollMode.AUTO
    assert manuales.height <= 76  # unas 2 visibles; el resto se desplaza
    atajos = next(c for c in controles if getattr(c, "data", None) == "atajos_alto")
    assert atajos.scroll == ft.ScrollMode.AUTO and atajos.height <= 40
    assert not atajos.wrap  # muchos tamaños guardados no suman filas


def test_ui_lista_productos_alto_minimo_y_mas_de_100(temp_db, tmp_path, monkeypatch):
    # Auditoría ventana: la lista conserva alto útil (la columna desplaza
    # en pantallas chicas) y avisa cuando hay más calces que la tanda.
    from tests.test_etiqueta_manual_0220 import _abrir_etiquetas, _campo
    from tests.test_etiquetas_au import _controles, _producto
    for i in range(105):
        _producto(f"Producto {i:03d} con un nombre bastante largo para la fila", 1000)
    ft, page, dlg, _ = _abrir_etiquetas(tmp_path, monkeypatch)
    controles = _controles(dlg.content)
    lista = next(c for c in controles if getattr(c, "data", None) == "productos")
    izquierda = next(c for c in controles if getattr(c, "data", None) == "izquierda")
    assert lista.height >= 168 and izquierda.scroll == ft.ScrollMode.AUTO
    textos = [c.value for c in controles if c.__class__.__name__ == "Text" and c.value]
    assert any("Mostrando 100 de 105" in t for t in textos)
    _campo(dlg, "Buscar").value = "no-existe-esto"
    _campo(dlg, "Buscar").on_change(None)
    textos = [c.value for c in _controles(dlg.content)
              if c.__class__.__name__ == "Text" and c.value]
    assert any("Ningún producto calza" in t for t in textos)


def test_auditoria_reportes_wrap_y_scroll_horizontal(temp_db):
    # Sofia: «pon a prueba todas las interfaces» (2026-12-25).
    import flet as ft
    from flet_app.reportes_view import ReportesView
    from flet_app.theme import get_theme
    from tests.test_flet_productos import FakePage
    v = ReportesView(FakePage(), get_theme("lila"))
    fila_secciones = v.controls[0]
    assert fila_secciones.wrap  # 7 botones no se cortan a 125%
    for columna in (v.ventas_box.controls[0], v.envases_box.controls[1],
                    v.resumen_box.controls[-1]):
        assert any(isinstance(c, ft.Row) and c.scroll == ft.ScrollMode.AUTO
                   for c in columna.controls), "tabla sin scroll horizontal"


def test_auditoria_ayuda_cabe_en_1093x614(temp_db):
    # 1366x768 con Windows al 125%: el diálogo fijo 1040x600 no cabía.
    from flet_app import ayuda
    from flet_app.theme import get_theme
    from tests.test_flet_productos import FakePage
    page = FakePage()
    page.width, page.height = 1093, 614
    page.overlay = []
    ayuda.abrir_ayuda(page, get_theme("lila"))
    dlg = page.overlay[-1]
    assert dlg.content.width <= 1093 - 80
    assert dlg.content.height <= 614 - 180


def test_auditoria_buscar_clientes_no_recarga_ficha(temp_db):
    from flet_app.fiados_view import ClientesView
    from flet_app.theme import get_theme
    from tests.test_flet_productos import FakePage
    from flet_app.backend import LocalBackend
    v = ClientesView(FakePage(), get_theme("lila"), LocalBackend())
    v.load_data()
    recargas = []
    v.show_detalle = recargas.append
    v.selected = 999
    v.search.value = "nadie"
    v.search.on_change(None)  # buscar: no debe re-consultar la ficha
    assert recargas == []
    v.load_data()  # carga normal: sí refresca
    assert recargas == [999]
