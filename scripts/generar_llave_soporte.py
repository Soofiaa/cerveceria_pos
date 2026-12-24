"""Genera el archivo llave que abre el candado de Boleta electronica (solo soporte de Mi POS).

1. Una sola vez: crear la clave de soporte. Muestra la parte publica, que va en core/llave_soporte.py.

    python scripts/generar_llave_soporte.py --crear-clave soporte.pem

2. Cada vez que haga falta una llave:

    python scripts/generar_llave_soporte.py --clave soporte.pem --dias 30 --salida mi.llave

La clave privada se guarda cifrada con contraseña y nunca se muestra. No subas al repositorio ni la
clave ni la llave.
"""

import argparse
import getpass
import json
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from core import llave_soporte  # noqa: E402


def _publica(clave):
    return clave.public_key().public_bytes(serialization.Encoding.PEM,
                                           serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def _crear_clave(ruta):
    if os.path.exists(ruta):
        raise FileExistsError(ruta)
    contrasena = getpass.getpass("Contraseña nueva para la clave (10 caracteres o más): ")
    if len(contrasena) < 10:
        raise ValueError("La contraseña debe tener al menos 10 caracteres.")
    if getpass.getpass("Repite la contraseña: ") != contrasena:
        raise ValueError("Las contraseñas no coinciden.")
    clave = Ed25519PrivateKey.generate()
    pem = clave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.BestAvailableEncryption(contrasena.encode()))
    with open(os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(pem)
    print(f"Clave creada en {ruta}. Guárdala en un lugar seguro y respáldala: no se puede recuperar.\n"
          f"Esta es la parte pública, la que se registra en Mi POS (se puede compartir):\n\n{_publica(clave)}")


def _leer_clave(ruta):
    with open(ruta, "rb") as f:
        pem = f.read()
    try:
        clave = serialization.load_pem_private_key(pem, None)
    except TypeError:  # tiene contraseña
        clave = serialization.load_pem_private_key(pem, getpass.getpass("Contraseña de la clave: ").encode())
    if not isinstance(clave, Ed25519PrivateKey):
        raise ValueError("Esa clave no es Ed25519.")
    if _publica(clave).split() != llave_soporte.clave_publica().split():
        raise ValueError("esa clave no es la que usa Mi POS. Para usarla hay que registrar su parte "
                         f"pública:\n\n{_publica(clave)}")
    return clave


def main(argv=None):
    p = argparse.ArgumentParser(description="Genera la llave de Boleta electrónica de Mi POS.")
    que = p.add_mutually_exclusive_group(required=True)
    que.add_argument("--crear-clave", metavar="ARCHIVO", help="crea la clave de soporte (una sola vez)")
    que.add_argument("--clave", metavar="ARCHIVO", help="clave de soporte con que se firma la llave")
    p.add_argument("--dias", type=int, default=365, help="días que vale la llave (365 si no se indica)")
    p.add_argument("--salida", default="mi-pos.llave", help="archivo que se crea")
    a = p.parse_args(argv)
    try:
        if a.crear_clave:
            _crear_clave(a.crear_clave)
            return 0
        if not 1 <= a.dias <= 3650:
            raise ValueError("Los días deben ir de 1 a 3650.")
        hasta = date.today() + timedelta(days=a.dias)
        datos = llave_soporte.crear(_leer_clave(a.clave), hasta)
        with open(a.salida, "x", encoding="utf-8") as f:
            json.dump(datos, f, indent=2)
    except FileExistsError:
        print(f"Ya existe {a.crear_clave or a.salida}: elige otro nombre.")
        return 1
    except (OSError, ValueError) as exc:
        print(f"No se pudo: {exc}")
        return 1
    print(f"Llave creada en {a.salida}. Vale hasta el {hasta.strftime('%d-%m-%Y')}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
