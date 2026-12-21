"""Ayuda dentro de la app: secciones completas, buscador y acceso cajero."""

from pathlib import Path

from flet_app import ayuda
from flet_app.theme import get_theme

TITULOS_ESPERADOS = {
    "Vender", "Cobrar", "Descuentos", "Devoluciones y anulaciones", "Mesas",
    "Fiados", "Productos e inventario", "Inventario en el teléfono",
    "Compras, kardex y mermas", "Envases retornables",
    "Packs y productos compuestos", "Cierre del turno", "Reportes",
    "Respaldos", "Varias cajas", "Licencia", "Configuración",
    "Impresora y comprobantes", "Boleta electrónica (opcional)",
    "Usuarios y permisos", "Si algo sale mal",
}


def test_secciones_clave_completas():
    titulos = {t for t, _ in ayuda.SECCIONES}
    assert TITULOS_ESPERADOS <= titulos
    for titulo, texto in ayuda.SECCIONES:
        assert len(texto.strip()) > 80, titulo


def test_contenido_clave_en_lenguaje_simple():
    todo = "\n".join(x for _, x in ayuda.SECCIONES)
    for frase in ("F2 busca", "redondeo es el legal", "PIN de un administrador",
                  "QR", "misma red WiFi", "conteo sea honesto", "solo lectura",
                  "58 u 80 mm", "no valen ante el SII", "Sin turno abierto no se cobra"):
        assert frase in todo, frase


def test_buscador_sin_tildes():
    assert [t for t, _ in ayuda.buscar_secciones("fiado")]
    assert "Inventario en el teléfono" in [t for t, _ in ayuda.buscar_secciones("telefono")]
    assert ayuda.buscar_secciones("xyzzy") == []
    assert len(ayuda.buscar_secciones("")) == len(ayuda.SECCIONES)


class _PaginaFalsa:
    def __init__(self):
        self.overlay = []

    def update(self):
        pass


def test_dialogo_abre_con_buscador_y_secciones():
    page = _PaginaFalsa()
    dlg = ayuda.abrir_ayuda(page, get_theme("lila"))
    assert dlg.open is True and page.overlay == [dlg]
    columna_izquierda = dlg.content.controls[0]
    assert columna_izquierda.controls[0].label == "Buscar en la ayuda"
    botones = columna_izquierda.controls[1].controls
    assert len(botones) == len(ayuda.SECCIONES)


def test_boton_ayuda_visible_para_admin_y_cajero():
    """El botón no depende del rol: paint_session no lo esconde nunca."""
    fuente = (Path(__file__).parent.parent / "flet_app" / "main.py").read_text(encoding="utf-8")
    assert 'ft.TextButton("Ayuda"' in fuente
    assert "ayuda.abrir_ayuda(page, _colors())" in fuente
    # Nada lo oculta según rol (a diferencia de Reportes/Configuración).
    assert "ayuda_btn.visible" not in fuente
    paint = fuente.split("def paint_session")[1].split("def after_login")[0]
    assert "Ayuda" not in paint
