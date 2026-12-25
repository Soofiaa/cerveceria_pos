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


def test_rollo_ignora_alto_libre():
    assert medidas_de("rollo_58x40", tamano=28.0)["alto"] == 38.4
