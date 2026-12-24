"""Punto de entrada de la app Flet empaquetada (`flet build windows`).

`flet build` busca <modulo>.py en la raiz de la app, y el main.py de la raiz
es otro. Este archivo solo arranca la app: no cambia ninguna logica.

Aqui arriba se importa SOLO flet y flet_app.arranque: lo que se importe antes de ft.run demora la
primera pintura (la app completa se carga despues, con «Abriendo Mi POS…» ya en pantalla).

Fase AP: con la variable MIPOS_AUTOCHEQUEO=<archivo> el exe empaquetado prueba sus
dependencias nativas y escribe el resultado ahi antes de abrir la app (lo usa
scripts/probar_instalador.ps1). Sin la variable no hace nada.
"""

import os

import flet as ft

from flet_app.arranque import iniciar


def _autochequeo(destino):
    import json
    import sys
    import traceback

    def prueba():
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        k = Ed25519PrivateKey.generate()
        k.public_key().verify(k.sign(b"x"), b"x")
        from core import foto_service
        import io
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (10, 10), "red").save(buf, "PNG")
        foto_service.procesar(buf.getvalue())
        from flet_app import config_view
        config_view._qr_svg("http://127.0.0.1")
        from flet_app import lista_compras_pdf  # noqa: F401
        from fpdf import FPDF
        pdf = FPDF()
        pdf.add_page()
        pdf.output()
        import win32crypt
        import win32print
        import win32ui  # noqa: F401
        assert win32crypt.CryptUnprotectData(win32crypt.CryptProtectData(b"x"))[1] == b"x"
        win32print.EnumPrinters(2)
        import requests  # noqa: F401
        from flet_app import api_server
        api_server.create_app()

    res = {"python": sys.version, "home": os.path.expanduser("~")}
    try:
        prueba()
        res["ok"] = True
    except BaseException:
        res["ok"] = False
        res["error"] = traceback.format_exc()
    with open(destino, "w", encoding="utf-8") as f:
        json.dump(res, f)


def _main_autochequeo(page):
    """Arma la app completa (base, migraciones, UI) y cierra el proceso: prueba sin manos."""
    import json
    import traceback

    destino = os.environ["MIPOS_AUTOCHEQUEO"]
    with open(destino, encoding="utf-8") as f:
        res = json.load(f)
    try:
        # Seguro de la prueba: si la carpeta personal no es la aislada pedida, no se abre la base.
        esperado = os.environ.get("MIPOS_AUTOCHEQUEO_HOME", "")
        if not esperado or os.path.normcase(os.path.expanduser("~")) != os.path.normcase(esperado):
            raise RuntimeError(f"carpeta personal {os.path.expanduser('~')!r} distinta de MIPOS_AUTOCHEQUEO_HOME")
        from flet_app.main import main
        main(page)
        from core import db_manager
        res["ui"] = True
        res["db"] = db_manager.DB_PATH
        res["db_existe"] = os.path.isfile(db_manager.DB_PATH)
    except BaseException:
        res["ui"] = False
        res["ui_error"] = traceback.format_exc()
    with open(destino, "w", encoding="utf-8") as f:
        json.dump(res, f)
    os._exit(0)


if os.environ.get("MIPOS_AUTOCHEQUEO"):
    _autochequeo(os.environ["MIPOS_AUTOCHEQUEO"])
    ft.run(_main_autochequeo)
else:
    ft.run(iniciar)
