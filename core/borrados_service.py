"""Mi POS - Registro de lo que se borra de un ticket (0.2.17).

Cada producto quitado o rebajado, cada ticket limpiado y cada ticket eliminado sin cobrar queda con quien, cuando, que
producto, cuanto valia y en que caja. Solo registra: nunca impide borrar. Lo ve solo el administrador.

Va en la misma transaccion que el borrado: o quedan los dos o ninguno. Cada accion lleva un identificador (grupo):
si la caja adicional la repite porque se perdio la respuesta, o la manda despues de un corte, se anota una vez.

Tambien queda aqui quien entro sin su PIN porque no habia conexion con la Caja 1 (sin producto ni valor).
"""

import re
import uuid
from datetime import datetime

from core import db_manager, session
from core.time_utils import now_local_str
from core.venta_peso import SALE_MODES, line_total

INGRESO = "ingreso_sin_pin"
TIPOS = ("linea", "rebaja", "limpiar", "ticket", INGRESO)
MAX_FILAS = 300  # las que se muestran; los totales cuentan todas
MAX_ENVIO = 100
_GRUPO = re.compile(r"[0-9a-f]{32}")
_CAMPOS = {"id", "tipo", "fecha", "user_id", "user_nombre", "ticket", "lineas"}
_CAMPOS_LINEA = {"product_id", "producto", "qty", "sale_mode", "monto"}


def nuevo_id():
    return uuid.uuid4().hex


def linea(item):
    """De una linea de ticket (list_items) a lo que se guarda."""
    return {"product_id": item["product_id"], "producto": item["product_name"], "qty": item["qty"],
            "sale_mode": item["sale_mode"], "monto": item["line_total"]}


def rebaja(item, qty, monto_fijo=None):
    """La parte que se quita de una linea al dejarla en qty, con la forma de la linea. None si no baja.

    El valor es la diferencia entre lo que valia la linea y lo que vale ahora: rebajar de a poco y despues borrar suma
    justo el total original, tambien en granel por monto. Con los mismos gramos, bajar el monto es rebajar."""
    nuevo = int(monto_fijo) if monto_fijo is not None else line_total(qty, item["unit_price"], item["sale_mode"])
    if qty > item["qty"] or (qty == item["qty"] and nuevo >= item["line_total"]):
        return None
    return dict(item, qty=item["qty"] - qty, line_total=max(0, item["line_total"] - nuevo))


def _insertar(con, e, caja, caja_id, sin_conexion):
    if con.execute("SELECT 1 FROM borrados WHERE grupo=? LIMIT 1", (e["id"],)).fetchone():
        return
    vacia = dict.fromkeys(_CAMPOS_LINEA)
    con.executemany(
        "INSERT INTO borrados (grupo, tipo, fecha, user_id, user_nombre, caja, caja_id, ticket, product_id, producto, "
        "qty, sale_mode, monto, sin_conexion) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [(e["id"], e["tipo"], e["fecha"], e["user_id"], e["user_nombre"], caja, caja_id, e["ticket"], ln["product_id"],
          ln["producto"], ln["qty"] or 0, ln["sale_mode"], ln["monto"] or 0, int(sin_conexion))
         for ln in e["lineas"] or [vacia]])


def anotar(con, tipo, ticket, items, marca=None):
    """Dentro de la transaccion que borra. marca: {"id", "caja", "caja_id"} si lo pidio una caja adicional."""
    u, marca = session.actual() or {}, marca or {}
    _insertar(con, {"id": marca.get("id") or nuevo_id(), "tipo": tipo, "fecha": now_local_str(), "user_id": u.get("id"),
                    "user_nombre": u.get("nombre"), "ticket": ticket, "lineas": [linea(i) for i in items]},
              marca.get("caja") or "Caja 1", marca.get("caja_id"), False)


def id_valido(texto):
    return isinstance(texto, str) and _GRUPO.fullmatch(texto) is not None


def validar(e):
    """Lo que anoto una caja adicional sin conexion."""
    def entero(v):
        return type(v) is int and abs(v) < 2 ** 53

    def texto(v, nulo=False):
        return (nulo and v is None) or (isinstance(v, str) and len(v) <= 300)

    if not isinstance(e, dict) or set(e) != _CAMPOS or not id_valido(e["id"]) or e["tipo"] not in TIPOS:
        raise ValueError("Registro de borrado inválido.")
    try:
        datetime.strptime(e["fecha"], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        raise ValueError("Registro de borrado inválido: fecha.") from None
    if not ((e["user_id"] is None or entero(e["user_id"])) and texto(e["user_nombre"], True) and texto(e["ticket"], True)
            and isinstance(e["lineas"], list) and len(e["lineas"]) <= 1000):
        raise ValueError("Registro de borrado inválido.")
    for ln in e["lineas"]:
        if not (isinstance(ln, dict) and set(ln) == _CAMPOS_LINEA and texto(ln["producto"])
                and ln["sale_mode"] in SALE_MODES and all(entero(ln[k]) for k in ("product_id", "qty", "monto"))):
            raise ValueError("Registro de borrado inválido: producto.")


def registrar_sin_conexion(eventos, caja, caja_id):
    """Lo anotado por una caja adicional durante un corte. Repetirlo no agrega nada."""
    if not isinstance(eventos, list) or not 1 <= len(eventos) <= MAX_ENVIO:
        raise ValueError("Registro de borrados inválido.")
    for e in eventos:
        validar(e)
    with db_manager.transaccion_compartida() as con:
        for e in eventos:
            _insertar(con, e, caja, caja_id, True)


def listar(desde, hasta):
    """{"n": productos borrados y rebajas, "total": su valor, "filas": [...]}, del mas nuevo al mas antiguo. Solo admin."""
    session.exigir_admin()
    donde, args = "fecha >= ? AND fecha <= ?", (f"{desde} 00:00:00", f"{hasta} 23:59:59")
    with db_manager.get_conn() as con:
        n, total = con.execute(f"SELECT COUNT(product_id), COALESCE(SUM(monto), 0) FROM borrados WHERE {donde}",
                               args).fetchone()
        filas = con.execute("SELECT fecha, tipo, COALESCE(user_nombre, '—'), caja, ticket, producto, qty, sale_mode, "
                            f"monto, sin_conexion FROM borrados WHERE {donde} ORDER BY fecha DESC, id DESC LIMIT ?",
                            (*args, MAX_FILAS)).fetchall()
    claves = ("fecha", "tipo", "usuario", "caja", "ticket", "producto", "qty", "sale_mode", "monto", "sin_conexion")
    return {"n": n, "total": total, "filas": [dict(zip(claves, (*f[:-1], bool(f[-1])))) for f in filas]}
