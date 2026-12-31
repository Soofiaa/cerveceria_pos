"""Ayuda dentro de la app: visor del manual visual, índice, buscador y acceso cajero."""

import os
from pathlib import Path

from flet_app import ayuda
from flet_app.theme import get_theme


def test_indice_cubre_las_26_paginas():
    assert [pag for _, pag in ayuda.INDICE] == list(range(1, 27))
    assert ayuda.TOTAL_PAGINAS == 26
    assert len(ayuda.TEXTO_PAGINAS) == 26
    temas = {tema for tema, _ in ayuda.INDICE}
    assert {"Vender", "Cobrar", "Ver el inventario", "Varias cajas",
            "Si algo sale mal"} <= temas


def test_manual_viaja_en_base64_y_se_extrae(tmp_path, monkeypatch):
    # En el repo solo va texto: manual.b64 (zip con 26 WebP + PDF).
    b64 = Path(ayuda._dir_manual()) / "manual.b64"
    assert b64.exists()
    b64.read_text(encoding="ascii")  # es texto, sube por la vía UTF-8
    assert b64.stat().st_size < 3_500_000
    # Sin binarios junto a la app, se extrae a la carpeta destino.
    monkeypatch.setattr(ayuda, "_dir_manual", lambda: str(b64.parent))
    destino = ayuda.materializar_manual(str(tmp_path / "cache"))
    total = 0
    for pag in range(1, 27):
        ruta = ayuda.ruta_pagina(pag, destino)
        assert os.path.exists(ruta), ruta
        total += os.path.getsize(ruta)
    assert os.path.exists(ayuda.ruta_pdf(destino))
    assert total < 2_500_000
    # Segunda vez no re-extrae: mismo destino, marcador presente.
    assert ayuda.materializar_manual(destino) == destino


def test_manual_ausente_da_mensaje_claro(tmp_path, monkeypatch):
    monkeypatch.setattr(ayuda, "_dir_manual", lambda: str(tmp_path))
    try:
        ayuda.materializar_manual(str(tmp_path / "cache"))
        raise AssertionError("debió fallar")
    except FileNotFoundError as exc:
        assert "manual" in str(exc).lower()


def test_buscador_salta_a_la_pagina_sin_tildes():
    assert ("Clientes y fiado", 9) in ayuda.buscar_paginas("fiado")
    assert ("Ver el inventario", 12) in ayuda.buscar_paginas("inventario")
    assert ("Vender", 5) in ayuda.buscar_paginas("#hue")
    assert ("Productos y stock", 11) in ayuda.buscar_paginas("codigo corto")
    assert ("Producto común, código desconocido y nombre del ticket", 6) in ayuda.buscar_paginas("#hue")
    assert ayuda.buscar_paginas("xyzzy") == []
    assert len(ayuda.buscar_paginas("")) == 26


class _PaginaFalsa:
    def __init__(self):
        self.overlay = []

    def update(self):
        pass


def _controles(dlg):
    indice_col, visor_col = dlg.content.controls
    buscador, lista = indice_col.controls
    barra, visor = visor_col.controls
    imagen = visor.controls[1].controls[0]
    return buscador, lista, barra, imagen


def test_visor_abre_en_portada_con_indice_y_navegacion():
    page = _PaginaFalsa()
    dlg = ayuda.abrir_ayuda(page, get_theme("lila"))
    assert dlg.open is True and page.overlay == [dlg]
    assert dlg.modal is False
    buscador, lista, barra, imagen = _controles(dlg)
    assert buscador.label == "Buscar en el manual"
    assert len(lista.controls) == 26
    assert imagen.src.endswith("pagina-01.webp")
    anterior, etiqueta, siguiente = barra.controls[0], barra.controls[1], barra.controls[2]
    assert etiqueta.value == "Página 1 de 26"
    assert anterior.disabled is True and siguiente.disabled is False
    siguiente.on_click(None)
    assert imagen.src.endswith("pagina-02.webp")
    assert etiqueta.value == "Página 2 de 26"
    lista.controls[11].on_click(None)
    assert imagen.src.endswith("pagina-12.webp")
    barra.controls[6].on_click(None)
    assert imagen.width > ayuda.ANCHO_BASE
    barra.controls[7].on_click(None)
    assert imagen.width == ayuda.ANCHO_BASE


def test_ayuda_no_flota_ni_usa_floating_action_button():
    # 0.2.10: va en la barra superior (tests/test_fiado_visible_0210.py); la pastilla tapaba Cobrar.
    fuente = (Path(__file__).parent.parent / "flet_app" / "main.py").read_text(encoding="utf-8")
    assert "ayuda_pill" not in fuente and "FloatingActionButton" not in fuente
