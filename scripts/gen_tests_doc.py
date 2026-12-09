#!/usr/bin/env python
"""Genera docs/TESTS.md desde la suite real.

Recorre los tests con la propia recoleccion de pytest (`--collect-only -q`), asi
el documento siempre refleja lo que de verdad existe: nada se escribe a mano.
Volver a correr este script tras cambiar la suite regenera el archivo.

    python scripts/gen_tests_doc.py
"""
import subprocess
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SALIDA = RAIZ / "docs" / "TESTS.md"
COMANDO = "python scripts/gen_tests_doc.py"


def recolectar():
    """node ids de la suite, p. ej. 'tests/test_x.py::test_algo'. Lanza si pytest falla."""
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "--no-header", "-p", "no:cacheprovider"],
        cwd=RAIZ, capture_output=True, text=True,
    )
    if r.returncode != 0:
        sys.stderr.write(r.stdout + r.stderr)
        raise SystemExit("pytest no pudo recolectar los tests.")
    ids = []
    for linea in r.stdout.splitlines():
        linea = linea.strip()
        if "::" in linea and linea.endswith(")") is False and ".py::" in linea:
            ids.append(linea)
    return ids


def agrupar(ids):
    """{archivo: [nombres de test...]} conservando el orden de recoleccion."""
    por_archivo = defaultdict(list)
    for node in ids:
        archivo, _, resto = node.partition("::")
        por_archivo[archivo].append(resto)
    return por_archivo


def render(por_archivo, total):
    lineas = [
        "# Tests de Mi POS",
        "",
        "> Archivo generado automaticamente. No lo edites a mano.",
        f"> Para regenerarlo tras cambiar la suite, corre: `{COMANDO}`",
        "",
        f"Generado el {date.today().isoformat()}.",
        "",
        f"**Total de tests: {total}** en {len(por_archivo)} archivos.",
        "",
    ]
    for archivo in sorted(por_archivo):
        tests = por_archivo[archivo]
        lineas.append(f"## {archivo} ({len(tests)})")
        lineas.append("")
        for nombre in tests:
            lineas.append(f"- {nombre}")
        lineas.append("")
    return "\n".join(lineas).rstrip() + "\n"


def main():
    ids = recolectar()
    por_archivo = agrupar(ids)
    SALIDA.parent.mkdir(parents=True, exist_ok=True)
    SALIDA.write_text(render(por_archivo, len(ids)), encoding="utf-8")
    print(f"{SALIDA.relative_to(RAIZ)}: {len(ids)} tests en {len(por_archivo)} archivos.")


if __name__ == "__main__":
    main()
