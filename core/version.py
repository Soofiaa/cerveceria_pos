"""Mi POS - Version de este programa y aviso de que hay una mas nueva publicada (0.2.18).

VERSION es la misma de pyproject.toml (hay una prueba que lo exige). El aviso solo pregunta a GitHub cual es el
ultimo instalador publicado: no manda ningun dato del local y no descarga ni instala nada.
Si el repositorio se hace privado, hay que cambiar DESCARGAS: ver docs/PUBLICAR.md.
"""
import re

import requests

VERSION = "0.2.21"
DESCARGAS = "soofiaa/cerveceria_pos"  # repositorio publico donde estan los instaladores
_ESPERA = (5, 10)  # segundos: conectar, leer


class SinRespuesta(Exception):
    """No se pudo saber: sin internet, o GitHub no contesto. Es normal en un local."""


def numero(texto):
    """(0, 2, 18) de "v0.2.18", o None si no es una version de Mi POS."""
    m = re.fullmatch(r"v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})", texto if isinstance(texto, str) else "")
    return tuple(int(n) for n in m.groups()) if m and not texto.endswith("\n") else None


def _texto(n):
    return ".".join(str(x) for x in n)


def enlace(version):
    """Pagina de descarga. La arma Mi POS: nunca se abre una direccion que venga en la respuesta."""
    n = numero(version)
    return f"https://github.com/{DESCARGAS}/releases/" + (f"tag/v{_texto(n)}" if n else "latest")


def buscar_nueva():
    """La version publicada si es mayor que esta y trae su instalador; None si no hay. SinRespuesta si no se supo."""
    try:
        r = requests.get(f"https://api.github.com/repos/{DESCARGAS}/releases/latest", timeout=_ESPERA,
                         headers={"User-Agent": "MiPOS", "Accept": "application/vnd.github+json"})
        if r.status_code != 200:
            raise SinRespuesta(f"respuesta {r.status_code}")
        d = r.json()
    except (requests.RequestException, ValueError) as exc:
        raise SinRespuesta(type(exc).__name__) from exc
    if not isinstance(d, dict) or d.get("draft") or d.get("prerelease"):
        return None
    n = numero(d.get("tag_name"))
    if n is None or n <= numero(VERSION):
        return None
    instalador = f"MiPOS-Setup-{_texto(n)}.exe"
    archivos = d.get("assets") if isinstance(d.get("assets"), list) else []
    return _texto(n) if any(isinstance(a, dict) and a.get("name") == instalador for a in archivos) else None
