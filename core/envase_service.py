"""Fase AS: envases retornables.

- Un tipo de envase tiene un deposito (garantia) y puede estar activo/inactivo.
- Un producto por unidad lleva opcionalmente un tipo y cuantos envases por unidad (por defecto 1).
  Productos por peso y el producto comun no llevan envase en esta fase.
- El deposito se cobra por defecto en el ticket y se ve separado del producto. Si la persona
  trae envases, se descuenta ese deposito (linea: `envases_traidos` de 0 a los que corresponden).
- "Devolver envases" en el POS: credito del ticket (descuenta el total) o devolucion sola en
  efectivo (plata que sale del turno). Queda registrado con usuario, caja, turno, fecha, tipo,
  cantidad y monto snapshot; nada se borra.
- El deposito NO es ingreso ni ganancia: vive aparte en sales.deposito_envases/devolucion_envases.
  Total a pagar = productos - descuento + depositos - devoluciones de envase (neto positivo salvo
  devolucion en efectivo).
- DTE: el deposito queda FUERA de las lineas de producto. El tratamiento tributario del deposito
  debe confirmarse con OpenFactura/SII antes de produccion (no se inventa aqui).
"""
from typing import Any, Dict, List, Optional

from core import config as core_config
from core import session
from core.db_manager import get_conn
from core.licencia import exigir_escritura
from core.time_utils import now_local_str


MSG_ENVASES_ESCONDIDOS = ("Los envases retornables están desactivados en este local: "
                          "no se cobra ni se devuelve depósito.")


def _exigir_envases():
    if not core_config.envases_enabled():
        raise ValueError(MSG_ENVASES_ESCONDIDOS)


# ---------- tipos de envase (solo admin) ----------
def _dict_tipo(r) -> Dict[str, Any]:
    return {"id": r[0], "nombre": r[1], "deposito": int(r[2]), "activo": bool(r[3])}


def crear_tipo(nombre: str, deposito: int) -> Dict[str, Any]:
    exigir_escritura()
    session.exigir_admin()
    nombre = str(nombre or "").strip()
    if not nombre:
        raise ValueError("El nombre del envase es obligatorio.")
    if isinstance(deposito, bool) or not isinstance(deposito, int) or deposito <= 0:
        raise ValueError("El depósito debe ser un número entero mayor que $0.")
    with get_conn() as con:
        try:
            cur = con.execute("INSERT INTO envase_tipos (nombre, deposito, activo, creado_en) VALUES (?, ?, 1, ?)",
                              (nombre, deposito, now_local_str()))
        except Exception:
            raise ValueError("Ya existe un envase con ese nombre.")
        con.commit()
        return _dict_tipo(con.execute("SELECT id, nombre, deposito, activo FROM envase_tipos WHERE id=?",
                                      (cur.lastrowid,)).fetchone())


def listar_tipos(solo_activos: bool = False) -> List[Dict[str, Any]]:
    with get_conn() as con:
        rows = con.execute("SELECT id, nombre, deposito, activo FROM envase_tipos "
                           + ("WHERE activo=1 " if solo_activos else "") + "ORDER BY nombre").fetchall()
    return [_dict_tipo(r) for r in rows]


def get_tipo(tipo_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as con:
        r = con.execute("SELECT id, nombre, deposito, activo FROM envase_tipos WHERE id=?", (int(tipo_id),)).fetchone()
    return _dict_tipo(r) if r else None


def actualizar_tipo(tipo_id: int, deposito: Optional[int] = None, activo: Optional[bool] = None,
                    nombre: Optional[str] = None) -> Dict[str, Any]:
    exigir_escritura()
    session.exigir_admin()
    if deposito is not None and (isinstance(deposito, bool) or not isinstance(deposito, int) or deposito <= 0):
        raise ValueError("El depósito debe ser un número entero mayor que $0.")
    if nombre is not None:
        nombre = str(nombre).strip()
        if not nombre:
            raise ValueError("El nombre del envase es obligatorio.")
    with get_conn() as con:
        if not con.execute("SELECT 1 FROM envase_tipos WHERE id=?", (int(tipo_id),)).fetchone():
            raise ValueError("El tipo de envase no existe.")
        if nombre is not None:
            try:
                con.execute("UPDATE envase_tipos SET nombre=? WHERE id=?", (nombre, int(tipo_id)))
            except Exception:
                raise ValueError("Ya existe un envase con ese nombre.")
        if deposito is not None:
            con.execute("UPDATE envase_tipos SET deposito=? WHERE id=?", (deposito, int(tipo_id)))
        if activo is not None:
            con.execute("UPDATE envase_tipos SET activo=? WHERE id=?", (1 if activo else 0, int(tipo_id)))
        con.commit()
        return _dict_tipo(con.execute("SELECT id, nombre, deposito, activo FROM envase_tipos WHERE id=?",
                                      (int(tipo_id),)).fetchone())


def asignar_envase_a_producto(product_id: int, tipo_id: Optional[int], cantidad: int = 1,
                              user_id: Optional[int] = None) -> None:
    """Liga un producto por unidad a un tipo de envase. tipo_id=None quita el envase.

    Solo admin: en la Caja 1 manda la sesion local; por API, el usuario
    autenticado con token de sesion (user_id), nunca la sesion de la Caja 1.
    """
    exigir_escritura()
    _exigir_envases()  # escondidos: la asignacion vieja se preserva, no se cambia
    session.exigir_admin_de(user_id)
    if isinstance(cantidad, bool) or not isinstance(cantidad, int) or cantidad < 1:
        raise ValueError("La cantidad de envases por unidad debe ser un entero mayor que 0.")
    with get_conn() as con:
        r = con.execute("SELECT sale_mode FROM products WHERE id=?", (int(product_id),)).fetchone()
        if not r:
            raise ValueError("El producto no existe.")
        if tipo_id is not None:
            if r[0] != "unidad":
                raise ValueError("Los envases solo van en productos por unidad, no por peso.")
            if not con.execute("SELECT 1 FROM envase_tipos WHERE id=? AND activo=1", (int(tipo_id),)).fetchone():
                raise ValueError("El tipo de envase no existe o está inactivo.")
        con.execute("UPDATE products SET envase_tipo_id=?, envase_cantidad=? WHERE id=?",
                    (int(tipo_id) if tipo_id is not None else None, cantidad, int(product_id)))
        con.commit()


# ---------- deposito en lineas del ticket ----------
def deposito_de_linea(qty: int, envase_cantidad: int, traidos: int, deposito_unitario: int) -> int:
    """Deposito neto a cobrar en una linea: (envases que corresponden - los que trajo) * deposito."""
    netos = max(0, int(qty) * int(envase_cantidad) - int(traidos))
    return netos * int(deposito_unitario)


def set_envases_traidos(item_id: int, traidos: int) -> None:
    """Marca cuantos envases trajo la persona en una linea del ticket (0..qty*envase_cantidad)."""
    exigir_escritura()
    _exigir_envases()
    if isinstance(traidos, bool) or not isinstance(traidos, int) or traidos < 0:
        raise ValueError("Los envases traídos deben ser un entero mayor o igual que 0.")
    with get_conn() as con:
        r = con.execute("""
            SELECT i.qty, COALESCE(p.envase_cantidad, 0) FROM open_ticket_items i
            JOIN products p ON p.id=i.product_id WHERE i.id=? AND p.envase_tipo_id IS NOT NULL
        """, (int(item_id),)).fetchone()
        if not r:
            raise ValueError("Esa línea no tiene envase retornable.")
        if traidos > int(r[0]) * int(r[1]):
            raise ValueError(f"No puede traer más de {int(r[0]) * int(r[1])} envases en esta línea.")
        con.execute("UPDATE open_ticket_items SET envases_traidos=? WHERE id=?", (traidos, int(item_id)))
        from core.ticket_service import _recalc_ticket_totals
        tid = con.execute("SELECT ticket_id FROM open_ticket_items WHERE id=?", (int(item_id),)).fetchone()[0]
        _recalc_ticket_totals(con, tid)
        con.commit()


# ---------- devolver envases (credito al ticket o sola en efectivo) ----------
def devolucion_a_ticket(ticket_id: int, tipo_id: int, cantidad: int, user_id: Optional[int] = None) -> Dict[str, Any]:
    """Credito al ticket abierto: descuenta el total a pagar. Tipo activo e inactivo (envases antiguos).
    user_id: quien opera en una caja cliente (la API no usa la sesion de la Caja 1)."""
    exigir_escritura()
    _exigir_envases()
    session.exigir_sesion_de(user_id)
    if isinstance(cantidad, bool) or not isinstance(cantidad, int) or cantidad <= 0:
        raise ValueError("La cantidad de envases a devolver debe ser un entero mayor que 0.")
    with get_conn() as con:
        if not con.execute("SELECT 1 FROM open_tickets WHERE id=?", (int(ticket_id),)).fetchone():
            raise ValueError("El ticket no existe.")
        t = con.execute("SELECT id, deposito FROM envase_tipos WHERE id=?", (int(tipo_id),)).fetchone()
        if not t:
            raise ValueError("El tipo de envase no existe.")
        cur = con.execute("INSERT INTO open_ticket_devoluciones_envase (ticket_id, envase_tipo_id, cantidad, "
                          "deposito_unitario) VALUES (?, ?, ?, ?)", (int(ticket_id), int(tipo_id), cantidad, t[1]))
        dev_id = cur.lastrowid
        from core.ticket_service import _recalc_ticket_totals
        _recalc_ticket_totals(con, int(ticket_id))
        con.commit()
        return {"id": dev_id, "cantidad": cantidad, "monto": cantidad * t[1]}


def devoluciones_de_ticket(ticket_id: int) -> List[Dict[str, Any]]:
    with get_conn() as con:
        rows = con.execute("""
            SELECT d.id, d.envase_tipo_id, t.nombre, d.cantidad, d.deposito_unitario
            FROM open_ticket_devoluciones_envase d JOIN envase_tipos t ON t.id=d.envase_tipo_id
            WHERE d.ticket_id=? ORDER BY d.id""", (int(ticket_id),)).fetchall()
    return [{"id": r[0], "envase_tipo_id": r[1], "nombre": r[2], "cantidad": r[3],
             "monto": r[3] * r[4]} for r in rows]


def quitar_devolucion_de_ticket(dev_id: int, user_id: Optional[int] = None) -> None:
    exigir_escritura()
    session.exigir_sesion_de(user_id)
    with get_conn() as con:
        r = con.execute("SELECT ticket_id FROM open_ticket_devoluciones_envase WHERE id=?", (int(dev_id),)).fetchone()
        con.execute("DELETE FROM open_ticket_devoluciones_envase WHERE id=?", (int(dev_id),))
        if r:
            from core.ticket_service import _recalc_ticket_totals
            _recalc_ticket_totals(con, r[0])
        con.commit()


def devolucion_sola(tipo_id: int, cantidad: int, user_id: Optional[int] = None,
                    caja: str = "Caja 1", caja_id: Optional[str] = None) -> Dict[str, Any]:
    """Devolucion sola en efectivo: plata que sale del turno de quien la registra.
    Exige turno abierto. Se aceptan envases antiguos (saldo negativo permitido)."""
    exigir_escritura()
    _exigir_envases()
    uid = session.exigir_sesion_de(user_id)["id"]
    if isinstance(cantidad, bool) or not isinstance(cantidad, int) or cantidad <= 0:
        raise ValueError("La cantidad de envases a devolver debe ser un entero mayor que 0.")
    from core import caja_service
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        turno_id = caja_service._turno_abierto(cur, uid, caja, caja_id)
        if turno_id is None:
            raise ValueError("No se puede devolver envases sin un turno abierto.")
        t = cur.execute("SELECT id, deposito FROM envase_tipos WHERE id=?", (int(tipo_id),)).fetchone()
        if not t:
            raise ValueError("El tipo de envase no existe.")
        monto = cantidad * t[1]
        cur.execute("INSERT INTO movimientos_envase (sale_id, turno_id, user_id, caja, caja_id, fecha, "
                    "envase_tipo_id, operacion, cantidad, deposito_unitario, monto_total) "
                    "VALUES (NULL, ?, ?, ?, ?, ?, ?, 'devolucion_sola', ?, ?, ?)",
                    (turno_id, uid, caja, caja_id, now_local_str(), int(tipo_id), cantidad, t[1], monto))
        con.commit()
        return {"id": cur.lastrowid, "monto": monto, "turno_id": turno_id, "cantidad": cantidad}


def neto_devoluciones_solas_turno(cur, turno_id: int) -> int:
    """Plata que salio del turno por devoluciones solas de envase (se resta del efectivo esperado)."""
    r = cur.execute("SELECT COALESCE(SUM(monto_total), 0) FROM movimientos_envase "
                    "WHERE turno_id=? AND operacion='devolucion_sola'", (int(turno_id),)).fetchone()
    return int(r[0] or 0)


def resumen_por_tipo(desde: Optional[str] = None, hasta: Optional[str] = None) -> List[Dict[str, Any]]:
    """Por tipo: cobrados, devueltos, fuera (neto) y monto de depositos vigentes.
    Los cobros y devoluciones ligados a ventas anuladas no cuentan (se revierten al anular)."""
    where, params = "", []
    if desde and hasta:
        where = "AND date(fecha) BETWEEN ? AND ?"
        params = [str(desde), str(hasta)]
    with get_conn() as con:
        tipos = {r[0]: r[1] for r in con.execute("SELECT id, nombre FROM envase_tipos")}
        cobrados, devueltos = {}, {}
        rows = con.execute("SELECT m.envase_tipo_id, m.operacion, m.cantidad, m.monto_total FROM movimientos_envase m "
                           "LEFT JOIN sales s ON s.id = m.sale_id "
                           "WHERE m.operacion IN ('cobro','devolucion_ticket','devolucion_sola') "
                           "AND COALESCE(s.status, '') <> 'anulada' " + where.replace("fecha", "m.fecha"), params)
        for tid, op, cant, monto in rows:
            if op == "cobro":
                c, m = cobrados.get(tid, (0, 0))
                cobrados[tid] = (c + cant, m + monto)
            else:
                d, m = devueltos.get(tid, (0, 0))
                devueltos[tid] = (d + cant, m + monto)
    out = []
    for tid in sorted(set(tipos) | set(cobrados) | set(devueltos)):
        c, cm = cobrados.get(tid, (0, 0))
        d, dm = devueltos.get(tid, (0, 0))
        out.append({"envase_tipo_id": tid, "nombre": tipos.get(tid, f"Envase {tid}"),
                    "cobrados": c, "devueltos": d, "fuera": c - d, "monto_vigente": cm - dm})
    return out
