"""Mi POS - Recuerda que habia un ticket sin cobrar, para avisarlo si el programa se cierra (0.2.12).

Desde la 0.2.24 el ticket armado en esta caja sin conexion se guarda entero (lineas, cantidades y precios) y se
retoma al reabrir; lo que solo se vio en la Caja 1 sigue siendo un aviso: nombre, cuantos productos y cuanto
sumaba. Un error aqui nunca interrumpe la venta.
"""

import json
import os

from core import copia_caja1


def ruta():
    return os.path.join(copia_caja1.carpeta(), "ticket_sin_cobrar.json")


def leer():
    """[{"nombre", "n", "total", "local", "op_id", "cobrando"}]. Ilegible o ausente: nada que avisar."""
    try:
        with open(ruta(), encoding="utf-8") as f:
            datos = json.load(f)
        return [t for t in datos if isinstance(t, dict) and "nombre" in t] if isinstance(datos, list) else []
    except (OSError, ValueError):
        return []


def guardar(tickets):
    """True si quedo guardado. False (disco lleno, permisos): quien llama reintenta y avisa, sin frenar la venta."""
    try:
        os.makedirs(copia_caja1.carpeta(), exist_ok=True)
        temporal = ruta() + ".tmp"
        with open(temporal, "w", encoding="utf-8") as f:
            json.dump(tickets, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporal, ruta())
        return True
    except OSError:
        return False
