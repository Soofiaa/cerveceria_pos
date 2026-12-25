#!/usr/bin/env python
"""Genera docs/TESTS.md desde la suite real.

Cuenta con la propia recoleccion de pytest y con las mismas exclusiones que usa GitHub
(tests/excluidas_qt.txt): nada se escribe a mano. Volver a correrlo tras cambiar la suite.

    python scripts/gen_tests_doc.py
"""
import ast
import subprocess
import sys
from collections import Counter
from datetime import date
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SALIDA = RAIZ / "docs" / "TESTS.md"
EXCLUIDAS = "tests/excluidas_qt.txt"


def recolectar():
    """{archivo: cantidad de pruebas}. Lanza si pytest falla."""
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "--no-header", "-p", "no:cacheprovider",
         f"@{EXCLUIDAS}"], cwd=RAIZ, capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        sys.stderr.write(r.stdout + r.stderr)
        raise SystemExit("pytest no pudo recolectar los tests.")
    return Counter(x.split("::", 1)[0] for x in r.stdout.splitlines() if x.startswith("tests/") and ".py::" in x)


def que_prueba(archivo):
    """Primera frase del encabezado del archivo."""
    doc = ast.get_docstring(ast.parse((RAIZ / archivo).read_text(encoding="utf-8"))) or ""
    return " ".join(doc.split("\n\n")[0].split()).replace("|", "/")


def render(por_archivo):
    lineas = (RAIZ / EXCLUIDAS).read_text(encoding="utf-8").split()
    archivos = [x.split("=", 1)[1] for x in lineas if x.startswith("--ignore=")]
    sueltas = [x for x in lineas if x.startswith("--deselect=")]
    return "\n".join([
        "# Tests de Mi POS", "",
        "> Archivo generado: no lo edites a mano. Para regenerarlo: `python scripts/gen_tests_doc.py`", "",
        f"Generado el {date.today():%d-%m-%Y}.", "",
        f"**{sum(por_archivo.values())} pruebas** en {len(por_archivo)} archivos. Son las que corren en Linux y en "
        "Windows en cada pull request y en `main`.", "",
        "```bash", f'python -m pytest -q "@{EXCLUIDAS}"', "```", "",
        f"Fuera de esa cuenta, y declaradas en `{EXCLUIDAS}`, quedan {len(archivos)} archivos completos y "
        f"{len(sueltas)} pruebas sueltas de la interfaz antigua, que ya no se usa.", "",
        "| Archivo | Pruebas | Qué revisa |", "|---|---:|---|",
        *(f"| `{a}` | {por_archivo[a]} | {que_prueba(a)} |" for a in sorted(por_archivo)), ""])


def main():
    por_archivo = recolectar()
    SALIDA.write_text(render(por_archivo), encoding="utf-8", newline="\n")
    print(f"{SALIDA.relative_to(RAIZ)}: {sum(por_archivo.values())} pruebas en {len(por_archivo)} archivos.")


if __name__ == "__main__":
    main()
