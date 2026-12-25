"""Mi POS - Ventas y turnos hechos sin conexion que esperan llegar a la Caja 1 (0.2.12).

Es plata ya cobrada. Por eso vive en su propio archivo, separado de la copia de productos, y:
- cada venta se fuerza al disco antes de responder (synchronous=EXTRA, un solo archivo);
- la base misma impide borrar o alterar una venta que la Caja 1 no ha confirmado (triggers);
- si el archivo se daña se avisa y no se toca: nunca se borra ni se crea otro encima;
- guardar dos veces el mismo identificador es guardar una vez.

Abrir y cerrar turno van en la misma lista: el orden es parte de la plata. Una venta llega despues de la apertura
de su turno, y el cierre llega despues de las ventas que conto. Aqui queda tambien el turno que esta caja conoce,
para seguir en el mismo si el programa se cierra durante el corte.
"""

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime

from core import borrados_service, copia_caja1
from core.operaciones_service import ID_RE
from core.sales_service import redondeo_efectivo, validar_mixto
from core.time_utils import now_local_str
from core.venta_peso import SALE_MODES, line_total

# "mixto" es efectivo + tarjeta, igual que en la venta con conexion.
MEDIOS = ("efectivo", "debito", "credito", "transferencia", "mixto")

_CAMPOS = {"op_id", "fecha", "caja_id", "caja_nombre", "user_id", "user_nombre", "turno_id", "turno_op", "lineas",
           "subtotal", "redondeo", "total", "pay_method", "monto_efectivo", "monto_tarjeta", "desfase_s",
           "turno_abierto_en", "ticket"}
_CAMPOS_TURNO = {"tipo", "op_id", "fecha", "caja_id", "caja_nombre", "user_id", "user_nombre"}
_CAMPOS_ABRIR = _CAMPOS_TURNO | {"fondo"}
_CAMPOS_CERRAR = _CAMPOS_TURNO | {"turno_id", "turno_op", "turno_abierto_en", "contado", "por_enviar"}
_CAMPOS_POR_ENVIAR = {"op_id", "total", "pay_method", "monto_efectivo", "monto_tarjeta"}
_CAMPOS_LINEA = {"product_id", "name", "barcode", "qty", "sale_mode", "unit_price", "monto_fijo", "line_total",
                 "item_id"}

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS ventas (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tipo TEXT NOT NULL DEFAULT 'venta' CHECK (tipo IN ('venta', 'abrir', 'cerrar')),
  op_id TEXT NOT NULL UNIQUE,
  origen TEXT NOT NULL,
  datos TEXT NOT NULL,
  total INTEGER NOT NULL,
  turno TEXT NOT NULL,
  guardada_en TEXT NOT NULL,
  intentos INTEGER NOT NULL DEFAULT 0,
  ultimo_error TEXT,
  sale_id INTEGER,
  enviada_en TEXT,
  aviso TEXT,
  CHECK ((sale_id IS NULL) = (enviada_en IS NULL))
);
CREATE TABLE IF NOT EXISTS borrados (
  id INTEGER PRIMARY KEY AUTOINCREMENT, grupo TEXT NOT NULL UNIQUE, datos TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS turno_conocido (
  caja TEXT PRIMARY KEY, turno TEXT);
CREATE INDEX IF NOT EXISTS idx_ventas_pendientes ON ventas(id) WHERE sale_id IS NULL;
CREATE TRIGGER IF NOT EXISTS no_borrar_pendiente BEFORE DELETE ON ventas WHEN OLD.sale_id IS NULL
BEGIN SELECT RAISE(ABORT, 'venta sin confirmar por la Caja 1'); END;
CREATE TRIGGER IF NOT EXISTS no_alterar_venta
BEFORE UPDATE OF id, tipo, op_id, origen, datos, total, turno, guardada_en ON ventas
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


def _validar_base(d):
    if not isinstance(d["op_id"], str) or not ID_RE.fullmatch(d["op_id"]):
        raise ValueError("Venta inválida: op_id.")
    try:
        datetime.strptime(d["fecha"], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        raise ValueError("Venta inválida: fecha.") from None
    if not d["caja_id"]:
        raise ValueError("Venta inválida: caja_id.")
    _entero(d, "user_id", 1)


def _validar_turno(d):
    """A que turno pertenece: su numero en la Caja 1 o, si se abrio sin conexion, el identificador de esa apertura."""
    if not isinstance(d["turno_abierto_en"], str) or not d["turno_abierto_en"]:
        raise ValueError("Venta inválida: turno_abierto_en.")
    if d["turno_op"] is None:
        _entero(d, "turno_id", 1)
    elif d["turno_id"] is not None or not isinstance(d["turno_op"], str) or not ID_RE.fullmatch(d["turno_op"]):
        raise ValueError("Venta inválida: turno_op.")


def validar_por_enviar(ventas):
    """Ventas con las que se cierra un turno antes de que lleguen: su plata entra al efectivo esperado."""
    if not isinstance(ventas, list):
        raise ValueError("Cierre inválido: ventas por enviar.")
    for v in ventas:
        if not isinstance(v, dict) or set(v) != _CAMPOS_POR_ENVIAR or v["pay_method"] not in MEDIOS or not (
                isinstance(v["op_id"], str) and ID_RE.fullmatch(v["op_id"])):
            raise ValueError("Cierre inválido: ventas por enviar.")
        _entero(v, "total", 0)
        if v["pay_method"] == "mixto" and _entero(v, "monto_efectivo", 1) + _entero(v, "monto_tarjeta", 1) != v["total"]:
            raise ValueError("Cierre inválido: un pago mixto no cuadra.")
    if len({v["op_id"] for v in ventas}) != len(ventas):
        raise ValueError("Cierre inválido: una venta viene repetida.")


def validar_turno(evento):
    """Apertura o cierre de turno hecho sin conexion."""
    if not isinstance(evento, dict) or evento.get("tipo") not in ("abrir", "cerrar"):
        raise ValueError("Turno inválido.")
    campos = _CAMPOS_ABRIR if evento["tipo"] == "abrir" else _CAMPOS_CERRAR
    if set(evento) != campos:
        raise ValueError(f"Turno inválido: campos {sorted(set(evento) ^ campos)}.")
    _validar_base(evento)
    if evento["tipo"] == "abrir":
        _entero(evento, "fondo", 0)
        return
    if evento["contado"] is not None:  # 0.2.15: None = cierre sin conteo
        _entero(evento, "contado", 0)
    _validar_turno(evento)
    validar_por_enviar(evento["por_enviar"])


def validar(venta):
    """Lo que entra a la cola tiene que cuadrar al peso: despues nadie lo puede corregir.

    ticket: None, o el ticket de la Caja 1 que se termino de cobrar aqui: {id, creado: su hora
    de apertura (los numeros de ticket se reutilizan), items: lo que tenia al cortarse [{item_id, product_id, qty}], dudosas: lo que se envio justo en el corte [{product_id, qty}]}."""
    if not isinstance(venta, dict):
        raise ValueError("Venta inválida.")
    if set(venta) != _CAMPOS:
        raise ValueError(f"Venta inválida: campos {sorted(set(venta) ^ _CAMPOS)}.")
    _validar_base(venta)
    _validar_turno(venta)
    if venta["ticket"] is not None:
        _validar_ticket(venta["ticket"])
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


_COLS = "id, tipo, op_id, origen, datos, guardada_en, intentos, ultimo_error, sale_id, enviada_en, aviso"


def _fila(r):
    d = dict(zip(_COLS.split(", "), r))
    d["venta" if d["tipo"] == "venta" else "evento"] = json.loads(d.pop("datos"))
    return d


def _por_id(con, op_id):
    r = con.execute(f"SELECT {_COLS} FROM ventas WHERE op_id=?", (op_id,)).fetchone()
    return _fila(r) if r else None


def clave_turno(d):
    """El turno de una venta o de un cierre, igual aunque despues se sepa su numero en la Caja 1."""
    return f"op:{d['turno_op']}" if d["turno_op"] else f"id:{d['turno_id']}"


def _guardar(con, tipo, datos, origen, total, turno):
    """La fila que ya estaba con ese identificador, o None si se guardo recien."""
    previa = _por_id(con, datos["op_id"])
    if previa is None:
        con.execute("INSERT INTO ventas (tipo, op_id, origen, datos, total, turno, guardada_en) VALUES (?,?,?,?,?,?,?)",
                    (tipo, datos["op_id"], origen, json.dumps(datos, ensure_ascii=False), total, turno, now_local_str()))
    return previa


def _igual(previa, datos, origen):
    return previa.get("venta", previa.get("evento")) == datos and previa["origen"] == origen


def encolar(venta, origen):
    """Guarda la venta y devuelve su fila. Cuando vuelve sin error, ya esta en el disco."""
    validar(venta)
    with _base("La venta no quedó guardada en esta caja: no la des por cobrada.") as con:
        con.execute("BEGIN IMMEDIATE")
        previa = _guardar(con, "venta", venta, origen, venta["total"], clave_turno(venta))
        if previa is None:
            return _por_id(con, venta["op_id"])
    if not _igual(previa, venta, origen):
        raise ColaError("Esta venta ya estaba guardada con otros datos. No se guardó de nuevo.")
    return previa


def encolar_turno(evento, origen, turno, caja):
    """Guarda la apertura o el cierre y, en el mismo paso, el turno con que sigue esta caja (None: sin turno)."""
    validar_turno(evento)
    abrir = evento["tipo"] == "abrir"
    with _base(f"El turno no se {'abrió' if abrir else 'cerró'}: no se pudo guardar en esta caja.") as con:
        con.execute("BEGIN IMMEDIATE")
        previa = _guardar(con, evento["tipo"], evento, origen, 0,
                          f"op:{evento['op_id']}" if abrir else clave_turno(evento))
        if previa is None:
            _anotar_turno(con, turno, caja)
            return
    if not _igual(previa, evento, origen):
        raise ColaError("Este turno ya estaba guardado con otros datos. No se guardó de nuevo.")


def _anotar_turno(con, turno, caja):
    con.execute("INSERT OR REPLACE INTO turno_conocido (caja, turno) VALUES (?, ?)",
                (caja, json.dumps(turno) if turno else None))


def anotar_turno(turno, caja):
    """El turno que la Caja 1 dijo que tiene esta caja. caja: que Caja 1 y que caja adicional."""
    if turno_conocido(caja) != turno:
        with _base() as con:
            _anotar_turno(con, turno, caja)


def turno_conocido(caja):
    if not os.path.exists(ruta()):
        return None
    with _base() as con:
        r = con.execute("SELECT turno FROM turno_conocido WHERE caja=?", (caja,)).fetchone()
    return json.loads(r[0]) if r and r[0] else None


def encolar_borrado(evento):
    """0.2.17: lo que se borro sin conexion (core/borrados_service.py). No es plata: vive en el mismo archivo, pero
    no cuenta como venta por enviar ni frena nada."""
    borrados_service.validar(evento)
    with _base("No se pudo anotar lo borrado en esta caja.") as con:
        con.execute("INSERT OR IGNORE INTO borrados (grupo, datos) VALUES (?, ?)",
                    (evento["id"], json.dumps(evento, ensure_ascii=False)))


def borrados_por_enviar(limit=-1):
    if not os.path.exists(ruta()):
        return []
    with _base() as con:
        return [json.loads(r[0]) for r in con.execute("SELECT datos FROM borrados ORDER BY id LIMIT ?", (int(limit),))]


def borrados_enviados(grupos):
    with _base() as con:
        con.executemany("DELETE FROM borrados WHERE grupo=?", [(g,) for g in grupos])


def _pendientes(filtro="", limit=-1):
    if not os.path.exists(ruta()):
        return []
    with _base() as con:
        return [_fila(r) for r in con.execute(
            f"SELECT {_COLS} FROM ventas WHERE sale_id IS NULL {filtro} ORDER BY id LIMIT ?", (int(limit),))]


def pendientes(limit=-1):
    """Ventas que la Caja 1 no ha confirmado, en el orden en que se cobraron."""
    return _pendientes("AND tipo='venta'", limit)


def por_enviar():
    """Todo lo que falta mandar, ventas y turnos, en el orden en que paso."""
    return _pendientes()


def resumen():
    """Cuantas ventas faltan por enviar y por cuanto."""
    if not os.path.exists(ruta()):
        return {"n": 0, "total": 0}
    with _base() as con:
        n, total = con.execute("SELECT COUNT(*), COALESCE(SUM(total), 0) FROM ventas "
                               "WHERE sale_id IS NULL AND tipo='venta'").fetchone()
    return {"n": n, "total": total}


def turnos_por_enviar():
    """Cuantas aperturas y cierres de turno faltan por enviar."""
    if not os.path.exists(ruta()):
        return 0
    with _base() as con:
        return con.execute("SELECT COUNT(*) FROM ventas WHERE sale_id IS NULL AND tipo<>'venta'").fetchone()[0]


def de_turno(turno):
    """Ventas por enviar de ese turno, con lo que necesita su cierre."""
    clave = clave_turno({"turno_id": turno["id"], "turno_op": turno.get("op")})
    return [{k: p["venta"][k] for k in ("op_id", "total", "pay_method", "monto_efectivo", "monto_tarjeta")}
            for p in pendientes() if clave_turno(p["venta"]) == clave]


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
