"""Genera el archivo llave que abre el candado de Boleta electronica (solo soporte de Mi POS).

    python scripts/generar_llave_soporte.py --clave RUTA_CLAVE_PRIVADA.pem --dias 365 --salida mi.llave

La clave es la privada de las licencias (Ed25519, PEM). Se lee, no se copia ni se muestra; si tiene
contraseña, se pide sin mostrarla. No subas al repositorio ni la clave ni la llave.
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

from core import licencia, llave_soporte  # noqa: E402


def _leer_clave(ruta):
    with open(ruta, "rb") as f:
        pem = f.read()
    try:
        clave = serialization.load_pem_private_key(pem, None)
    except TypeError:  # tiene contraseña
        clave = serialization.load_pem_private_key(pem, getpass.getpass("Contraseña de la clave: ").encode())
    formato = (serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    publica = serialization.load_pem_public_key(licencia.CLAVE_PUBLICA_PEM.encode())
    if (not isinstance(clave, Ed25519PrivateKey)
            or clave.public_key().public_bytes(*formato) != publica.public_bytes(*formato)):
        raise ValueError("Esa clave privada no es la que usa Mi POS para las licencias.")
    return clave


def main(argv=None):
    p = argparse.ArgumentParser(description="Genera la llave de Boleta electrónica de Mi POS.")
    p.add_argument("--clave", required=True, help="clave privada de las licencias (.pem)")
    p.add_argument("--dias", type=int, default=365, help="días que vale la llave (365 si no se indica)")
    p.add_argument("--salida", default="mi-pos.llave", help="archivo que se crea")
    a = p.parse_args(argv)
    try:
        if not 1 <= a.dias <= 3650:
            raise ValueError("Los días deben ir de 1 a 3650.")
        hasta = date.today() + timedelta(days=a.dias)
        datos = llave_soporte.crear(_leer_clave(a.clave), hasta)
        with open(a.salida, "x", encoding="utf-8") as f:
            json.dump(datos, f, indent=2)
    except FileExistsError:
        print(f"Ya existe {a.salida}: elige otro nombre.")
        return 1
    except (OSError, ValueError) as exc:
        print(f"No se generó la llave: {exc}")
        return 1
    print(f"Llave creada en {a.salida}. Vale hasta el {hasta.strftime('%d-%m-%Y')}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
