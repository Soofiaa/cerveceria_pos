"""0.2.18: las pruebas corren solas en GitHub y lo que no corre esta declarado."""
import os
import re

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _leer(*partes):
    with open(os.path.join(RAIZ, *partes), encoding="utf-8") as f:
        return f.read()


def test_corren_en_cada_pull_request_y_en_main():
    flujo = _leer(".github", "workflows", "pruebas.yml")
    disparo = flujo.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert re.search(r"^  pull_request:\s*$", disparo, re.M)  # sin filtro de ramas ni de archivos
    assert re.search(r"^  push:\n    branches: \[main\]$", disparo, re.M)
    assert "contents: read" in flujo and "contents: write" not in flujo and "secrets." not in flujo
    assert "continue-on-error" not in flujo and '"@tests/excluidas_qt.txt"' in flujo


def test_solo_se_excluye_lo_que_exige_la_pantalla_qt():
    lineas = [x for x in _leer("tests", "excluidas_qt.txt").splitlines() if x]
    archivos = {x.split("=", 1)[1] for x in lineas if x.startswith("--ignore=")}
    sueltas = {x.split("=", 1)[1] for x in lineas if x.startswith("--deselect=")}
    assert archivos == {"tests/test_apply_theme.py", "tests/test_config.py", "tests/test_theme.py"}
    assert len(sueltas) == 7 and len(lineas) == 10
    for a in archivos:
        assert re.search(r"PySide6|\bui\b", _leer(*a.split("/")))
    for s in sueltas:  # si se renombra una prueba, la exclusion vieja no queda ahi
        archivo, nombre = s.split("::")
        assert f"def {nombre}(" in _leer(*archivo.split("/"))
