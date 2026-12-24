"""Los textos de ayuda bajo un campo se leen completos: Flutter los corta con «…» si no se les dan líneas."""
import ast
import pathlib

FUENTES = sorted((pathlib.Path(__file__).parent.parent / "flet_app").glob("*.py"))


def test_todo_texto_de_ayuda_largo_tiene_lineas_para_verse():
    cortados = []
    for f in FUENTES:
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if not isinstance(n, ast.Call):
                continue
            args = {k.arg: k.value for k in n.keywords}
            textos = [c.value for c in ast.walk(args.get("helper", ast.Constant(0)))
                      if isinstance(c, ast.Constant) and isinstance(c.value, str)]
            if max(map(len, textos), default=0) > 30 and "helper_max_lines" not in args:
                cortados.append(f"{f.name}:{n.lineno}")
    assert cortados == []
