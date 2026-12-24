"""Mi POS - Ventas hechas sin conexion que esperan llegar a la Caja 1 (0.2.12).

Es plata ya cobrada. Por eso vive en su propio archivo, separado de la copia de productos, y:
- cada venta se fuerza al disco antes de responder (synchronous=EXTRA, un solo archivo);
- la base misma impide borrar o alterar una venta que la Caja 1 no ha confirmado (triggers);
- si el archivo se daña se avisa y no se toca: nunca se borra ni se crea otro encima;
- guardar dos veces el mismo identificador es guardar una vez.
"""

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime

from core import copia_caja1
from core.operaciones_service import ID_RE
from core.sales_service import redondeo_efectivo, validar_mixto
from core.time_utils import now_local_str
from core.venta_peso import SALE_MODES, line_total

# "mixto" es efectivo + tarjeta, igual que en la venta con conexion.
MEDIOS = ("efectivo", "debito", "credito", "transferencia", "mixto")

_CAMPOS = {"op_id", "fecha", "caja_id", "caja_nombre", "user_id", "user_nombre", "turno_id", "lineas", "subtotal",
           "redondeo", "total", "pay_method", "monto_efectivo", "monto_tarjeta", "desfase_s", "turno_abierto_en",
           "ticket"}
_CAMPOS_LINEA = {"product_id", "name", "barcode", "qty", "sale_mode", "unit_price", "monto_fijo", "line_total",
                 "item_id"}

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS ventas (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  op_id TEXT NOT NULL UNIQUE,
  origen TEXT NOT NULL,
  datos TEXT NOT NULL,
  total INTEGER NOT NULL,
  turno_id INTEGER NOT NULL,
  guardada_en TEXT NOT NULL,
  intentos INTEGER NOT NULL DEFAULT 0,
  ultimo_error TEXT,
  sale_id INTEGER,
  enviada_en TEXT,
  aviso TEXT,
  CHECK ((sale_id IS NULL) = (enviada_en IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_ventas_pendientes ON ventas(id) WHERE sale_id IS NULL;
CREATE TRIGGER IF NOT EXISTS no_borrar_pendiente BEFORE DELETE ON ventas WHEN OLD.sale_id IS NULL
BEGIN SELECT RAISE(ABORT, 'venta sin confirmar por la Caja 1'); END;
CREATE TRIGGER IF NOT EXISTS no_alterar_venta
BEFORE UPDATE OF id, op_id, origen, datos, total, turno_id, guardada_en ON ventas
BEGIN SELECT RAISE(ABORT, 'una venta cobrada no se modifica'); END;
CREATE TRIGGER IF NOT EXISTS no_desconfirmar BEFORE UPDATE OF sale_id, enviada_en ON ventas
WHEN OLD.sale_id IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'venta ya confirmada'); END;
"""


class ColaError(Exception):
    """La operacion no se hizo; el texto es para la persona."""


class ColaDanada(ColaError):
    def __init__(self):
        super().__init__(
            "No se pueden leer las ventas por enviar de esta caja: el archivo está dañado. No se borró nada. "
            f"No sigas vendiendo sin conexión y guarda una copia de este archivo para recuperarlas: {ruta()}")


def ruta():
    return os.path.join(copia_caja1.carpeta(), "ventas_por_enviar.db")


def _conectar():
    os.makedirs(os.path.dirname(ruta()), exist_ok=True)
    con = sqlite3.connect(ruta(), timeout=10)
    try:
        con.execute("PRAGMA journal_mode=DELETE")
        con.execute("PRAGMA synchronous=EXTRA")
        if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError("quick_check")
        con.executescript(_ESQUEMA)
    except BaseException:
        con.close()
        raise
    return con


@contextmanager
def _base(fallo="No se pudo leer la lista de ventas por enviar de esta caja."):
    """Una transaccion sobre la cola, con los errores en palabras simples."""
    try:
        with closing(_conectar()) as con, con:
            yield con
    except (sqlite3.OperationalError, OSError) as exc:  # disco lleno, sin permiso, ocupada
        raise ColaError(f"{fallo} Detalle: {exc}.") from exc
    except sqlite3.IntegrityError as exc:
        raise ColaError(f"{fallo} Detalle: {exc}.") from exc
    except sqlite3.DatabaseError as exc:
        raise ColaDanada() from exc


def _entero(d, campo, minimo=None):
    v = d.get(campo)
    if type(v) is not int or (minimo is not None and v < minimo):
        raise ValueError(f"Venta inválida: {campo}.")
    return v


def _validar_ticket(t):
    if not isinstance(t, dict) or set(t) != {"id", "creado", "items", "dudosas"} or not (
            t["creado"] is None or isinstance(t["creado"], str)):
        raise ValueError("Venta inválida: ticket.")
    _entero(t, "id", 1)
    for i in t["items"]:
        for campo in ("item_id", "product_id", "qty"):
            _entero(i, campo, 1)
    for d in t["dudosas"]:
        for campo in ("product_id", "qty"):
            _entero(d, campo, 1)


def validar(venta):
    """Lo que entra a la cola tiene que cuadrar al peso: despues nadie lo puede corregir.

    ticket: None, o el ticket de la Caja 1 que se termino de cobrar aqui: {id, creado: su hora
    de apertura (los numeros de ticket se reutilizan), items: lo que tenia al cortarse [{item_id, product_id, qty}], dudosas: lo que se envio justo en el corte [{product_id, qty}]}."""
    if not isinstance(venta, dict):
        raise ValueError("Venta inválida.")
    if set(venta) != _CAMPOS:
        raise ValueError(f"Venta inválida: campos {sorted(set(venta) ^ _CAMPOS)}.")
    if not isinstance(venta["op_id"], str) or not ID_RE.fullmatch(venta["op_id"]):
        raise ValueError("Venta inválida: op_id.")
    try:
        datetime.strptime(venta["fecha"], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        raise ValueError("Venta inválida: fecha.") from None
    if not venta["caja_id"]:
        raise ValueError("Venta inválida: caja_id.")
    if not isinstance(venta["turno_abierto_en"], str) or not venta["turno_abierto_en"]:
        raise ValueError("Venta inválida: turno_abierto_en.")
    if venta["ticket"] is not None:
        _validar_ticket(venta["ticket"])
    _entero(venta, "user_id", 1)
    _entero(venta, "turno_id", 1)
    _entero(venta, "desfase_s")
    if not venta["lineas"]:
        raise ValueError("Venta inválida: sin productos.")
    subtotal = 0
    for ln in venta["lineas"]:
        if set(ln) != _CAMPOS_LINEA or not ln["name"] or ln["sale_mode"] not in SALE_MODES:
            raise ValueError("Venta inválida: línea.")
        _entero(ln, "product_id", 1)
        if ln["item_id"] is not None:
            _entero(ln, "item_id", 1)
        esperado = line_total(_entero(ln, "qty", 1), _entero(ln, "unit_price", 0), ln["sale_mode"])
        if ln["monto_fijo"] is not None:
            esperado = _entero(ln, "monto_fijo", 1)
        if _entero(ln, "line_total", 0) != esperado:
            raise ValueError("Venta inválida: una línea no cuadra.")
        subtotal += esperado
    medio = venta["pay_method"]
    if medio not in MEDIOS:
        raise ValueError("Sin conexión con la Caja 1 solo se cobra con efectivo, tarjeta, transferencia o mixto.")
    redondeo = redondeo_efectivo(subtotal) if medio == "efectivo" else 0
    if (_entero(venta, "subtotal", 1), _entero(venta, "redondeo"), _entero(venta, "total", 0)) != (
            subtotal, redondeo, subtotal + redondeo):
        raise ValueError("Venta inválida: el total no cuadra.")
    if medio == "mixto":
        validar_mixto(subtotal, _entero(venta, "monto_efectivo", 1), _entero(venta, "monto_tarjeta", 1))
    elif venta["monto_efectivo"] is not None or venta["monto_tarjeta"] is not None:
        raise ValueError("Venta inválida: montos de un pago mixto.")


_COLS = "id, op_id, origen, datos, guardada_en, intentos, ultimo_error, sale_id, enviada_en, aviso"


def _fila(r):
    d = dict(zip(_COLS.split(", "), r))
    d["venta"] = json.loads(d.pop("datos"))
    return d


def _por_id(con, op_id):
    r = con.execute(f"SELECT {_COLS} FROM ventas WHERE op_id=?", (op_id,)).fetchone()
    return _fila(r) if r else None


def encolar(venta, origen):
    """Guarda la venta y devuelve su fila. Cuando vuelve sin error, ya esta en el disco."""
    validar(venta)
    with _base("La venta no quedó guardada en esta caja: no la des por cobrada.") as con:
        con.execute("BEGIN IMMEDIATE")
        previa = _por_id(con, venta["op_id"])
        if previa is None:
            con.execute("INSERT INTO ventas (op_id, origen, datos, total, turno_id, guardada_en) VALUES (?,?,?,?,?,?)",
                        (venta["op_id"], origen, json.dumps(venta, ensure_ascii=False), venta["total"],
                         venta["turno_id"], now_local_str()))
            return _por_id(con, venta["op_id"])
    if previa["venta"] != venta or previa["origen"] != origen:
        raise ColaError("Esta venta ya estaba guardada con otros datos. No se guardó de nuevo.")
    return previa


def pendientes(limit=-1):
    """Ventas que la Caja 1 no ha confirmado, en el orden en que se cobraron."""
    if not os.path.exists(ruta()):
        return []
    with _base() as con:
        return [_fila(r) for r in con.execute(
            f"SELECT {_COLS} FROM ventas WHERE sale_id IS NULL ORDER BY id LIMIT ?", (int(limit),))]


def resumen():
    """Cuantas ventas faltan por enviar y por cuanto."""
    if not os.path.exists(ruta()):
        return {"n": 0, "total": 0}
    with _base() as con:
        n, total = con.execute("SELECT COUNT(*), COALESCE(SUM(total), 0) FROM ventas WHERE sale_id IS NULL").fetchone()
    return {"n": n, "total": total}


def get(op_id):
    if not os.path.exists(ruta()):
        return None
    with _base() as con:
        return _por_id(con, op_id)


def registrar_intento(op_id, error):
    with _base() as con:
        con.execute("UPDATE ventas SET intentos=intentos+1, ultimo_error=? WHERE op_id=? AND sale_id IS NULL",
                    (str(error)[:300], op_id))


def confirmar(op_id, sale_id, avisos=()):
    """La Caja 1 respondio que la venta quedo con el numero `sale_id`. Unica salida de la cola.
    avisos: lo que conviene revisar; se guardan hasta que alguien los vea."""
    with _base("No se pudo anotar que la Caja 1 recibió la venta.") as con:
        con.execute("BEGIN IMMEDIATE")
        fila = _por_id(con, op_id)
        if fila is not None and fila["sale_id"] is None:
            con.execute("UPDATE ventas SET sale_id=?, enviada_en=?, ultimo_error=NULL, aviso=? WHERE op_id=?",
                        (int(sale_id), now_local_str(), "\n".join(avisos) or None, op_id))
            return
    if fila is None:
        raise ColaError("Esa venta no está en la lista de esta caja.")
    if fila["sale_id"] != int(sale_id):
        raise ColaError("Esa venta ya estaba confirmada con otro número.")


def avisos():
    """Avisos de ventas ya enviadas que nadie ha marcado como vistos."""
    if not os.path.exists(ruta()):
        return []
    with _base() as con:
        return [r[0] for r in con.execute("SELECT aviso FROM ventas WHERE aviso IS NOT NULL ORDER BY id")]


def marcar_avisos_vistos():
    with _base() as con:
        con.execute("UPDATE ventas SET aviso=NULL WHERE aviso IS NOT NULL")
