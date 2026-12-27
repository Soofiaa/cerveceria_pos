"""Mi POS - Version de este programa y aviso de que hay una mas nueva publicada (0.2.18, un clic en 0.2.25).

VERSION es la misma de pyproject.toml (hay una prueba que lo exige). El aviso pregunta a GitHub cual es el
ultimo instalador publicado: no manda ningun dato del local. Solo se ofrece actualizar si la release trae
el instalador exacto, su tamano razonable, su huella SHA256 y la direccion de descarga del repositorio
fijo DESCARGAS; cualquier otra cosa se trata como «no hay version nueva» y nunca se descarga.
Si el repositorio se hace privado, hay que cambiar DESCARGAS: ver docs/PUBLICAR.md.
"""
import re

import requests

VERSION = "0.2.25"
DESCARGAS = "soofiaa/cerveceria_pos"  # repositorio publico donde estan los instaladores
_ESPERA = (5, 10)  # segundos: conectar, leer
TAMANO_MIN = 1_000_000        # el instalador real pesa decenas de MB
TAMANO_MAX = 500_000_000
_HUELLA = re.compile(r"\b[0-9a-fA-F]{64}\b")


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


def url_instalador(version):
    """Direccion exacta del instalador en el repositorio fijo. La arma Mi POS, no la respuesta."""
    return f"https://github.com/{DESCARGAS}/releases/download/v{version}/MiPOS-Setup-{version}.exe"


def _huella(datos, asset):
    """SHA256 publicado: el digest del asset si viene, o la huella escrita en las notas de la release."""
    digest = asset.get("digest")
    if isinstance(digest, str) and digest.lower().startswith("sha256:"):
        huella = digest[7:].strip().lower()
        if re.fullmatch(r"[0-9a-f]{64}", huella):
            return huella
    cuerpo = datos.get("body") if isinstance(datos.get("body"), str) else ""
    m = re.search(r"SHA256:?\s*`?([0-9a-fA-F]{64})`?", cuerpo)
    return m.group(1).lower() if m else None


def release_desde_datos(datos):
    """{version, archivo, tamano, sha256, url} si la release es una actualizacion ofrecible, o None.

    Exige version mayor que esta, el asset exacto MiPOS-Setup-<version>.exe, tamano razonable,
    huella SHA256 publicada y que la direccion del asset sea exactamente la del repositorio fijo.
    """
    if not isinstance(datos, dict) or datos.get("draft") or datos.get("prerelease"):
        return None
    n = numero(datos.get("tag_name"))
    if n is None or n <= numero(VERSION):
        return None
    v = _texto(n)
    archivo = f"MiPOS-Setup-{v}.exe"
    archivos = datos.get("assets") if isinstance(datos.get("assets"), list) else []
    asset = next((a for a in archivos if isinstance(a, dict) and a.get("name") == archivo), None)
    if asset is None:
        return None
    tamano = asset.get("size")
    if not isinstance(tamano, int) or not TAMANO_MIN <= tamano <= TAMANO_MAX:
        return None
    if asset.get("browser_download_url") != url_instalador(v):
        return None
    huella = _huella(datos, asset)
    if not huella:
        return None
    return {"version": v, "archivo": archivo, "tamano": tamano, "sha256": huella, "url": url_instalador(v)}


def buscar_release():
    """La release nueva ofrecible, o None si no hay. SinRespuesta si no se supo."""
    try:
        r = requests.get(f"https://api.github.com/repos/{DESCARGAS}/releases/latest", timeout=_ESPERA,
                         headers={"User-Agent": "MiPOS", "Accept": "application/vnd.github+json"})
        if r.status_code != 200:
            raise SinRespuesta(f"respuesta {r.status_code}")
        d = r.json()
    except (requests.RequestException, ValueError) as exc:
        raise SinRespuesta(type(exc).__name__) from exc
    return release_desde_datos(d)


def buscar_nueva():
    """La version publicada si es mayor que esta y se puede ofrecer; None si no hay."""
    rel = buscar_release()
    return rel["version"] if rel else None
