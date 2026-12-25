# core/ticket_service.py
import sqlite3
from typing import List, Dict, Optional, Any, Tuple
from core.db_manager import get_conn, ensure_common_product_exists
from core.licencia import exigir_escritura, solo_lectura
from core import config as core_config
from core import borrados_service, session
from core.time_utils import now_local_str
from core.venta_peso import UNIDAD, line_total as _peso_line_total, sql_line_total

_SQL_DEPOSITO_LINEA = """
    SELECT IFNULL(SUM(
        (CASE WHEN p.envase_tipo_id IS NULL THEN 0 ELSE i.qty * COALESCE(p.envase_cantidad,0) END
         - CASE WHEN p.envase_tipo_id IS NULL THEN 0 ELSE COALESCE(i.envases_traidos,0) END)
        * CASE WHEN p.envase_tipo_id IS NULL THEN 0 ELSE COALESCE(t.deposito,0) END), 0)
    FROM open_ticket_items i
    LEFT JOIN products p ON p.id = i.product_id
    LEFT JOIN envase_tipos t ON t.id = p.envase_tipo_id
    WHERE i.ticket_id=?
"""


# Ticket sin nada adentro (0.2.11): tocar una mesa le abre un ticket, y eso no la ocupa.
_SQL_VACIO = """(open_tickets.cliente_fiado_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM open_ticket_items i WHERE i.ticket_id = open_tickets.id)
    AND NOT EXISTS (SELECT 1 FROM open_ticket_devoluciones_envase d WHERE d.ticket_id = open_tickets.id))"""


def deposito_ticket(ticket_id: int) -> int:
    """Fase AS: deposito de envases del ticket (sin contar las devoluciones hechas).
    Con los envases escondidos es 0 aunque haya una asignacion vieja."""
    if not core_config.envases_enabled():
        return 0
    with get_conn() as con:
        r = con.execute(_SQL_DEPOSITO_LINEA, (int(ticket_id),)).fetchone()
    return int(r[0] or 0)


def envase_neto_ticket(cur, ticket_id: int) -> int:
    """Fase AS: depositos cobrados - devoluciones de envase hechas, del ticket abierto.
    Escondidos: 0, el total del ticket no lleva deposito invisible."""
    if not core_config.envases_enabled():
        return 0
    dep = cur.execute(_SQL_DEPOSITO_LINEA, (int(ticket_id),)).fetchone()[0]
    dev = cur.execute("SELECT COALESCE(SUM(d.cantidad*d.deposito_unitario), 0) "
                      "FROM open_ticket_devoluciones_envase d WHERE d.ticket_id=?",
                      (int(ticket_id),)).fetchone()[0]
    return int(dep or 0) - int(dev or 0)


def envases_de_ticket(ticket_id: int) -> Dict[str, Any]:
    session.exigir_no_developer()
    """Para la UI del ticket: deposito por linea y devoluciones de envase del ticket.
    Escondidos: vacio (la asignacion vieja no se muestra ni se cobra)."""
    if not core_config.envases_enabled():
        return {"lineas": [], "deposito": 0, "devoluciones": []}
    from core import envase_service as es
    with get_conn() as con:
        rows = con.execute("""
            SELECT i.id, i.qty, COALESCE(i.envases_traidos,0), p.envase_tipo_id, t.nombre, t.deposito,
                   COALESCE(p.envase_cantidad,0)
            FROM open_ticket_items i JOIN products p ON p.id=i.product_id
            JOIN envase_tipos t ON t.id=p.envase_tipo_id
            WHERE i.ticket_id=? ORDER BY i.id
        """, (int(ticket_id),)).fetchall()
    lineas = [{"item_id": r[0], "qty": r[1], "traidos": r[2], "envase_tipo_id": r[3], "nombre": r[4],
               "deposito_unitario": r[5], "por_unidad": r[6], "corresponden": int(r[1]) * int(r[6]),
               "monto": es.deposito_de_linea(r[1], r[6], r[2], r[5])} for r in rows]
    return {"lineas": lineas, "deposito": sum(l["monto"] for l in lineas),
            "devoluciones": es.devoluciones_de_ticket(ticket_id)}

# -------- Helpers internos --------
def _line_total(qty: int, unit_price: int, sale_mode: str = UNIDAD) -> int:
    """Unidades * precio, o (Fase AE) gramos * precio_kilo / 1000 con redondeo comercial."""
    return _peso_line_total(qty, unit_price, sale_mode)

def _recalc_ticket_totals(con, ticket_id: int) -> Tuple[int, int]:
    """Recalcula subtotal y total (son iguales porque no hay descuentos) y actualiza pending_total/updated_at."""
    cur = con.cursor()
    # Fase AS: si bajo la cantidad, los envases traidos no pueden pasar los que corresponden.
    cur.execute("""
        UPDATE open_ticket_items SET envases_traidos = MIN(envases_traidos,
            qty * COALESCE((SELECT envase_cantidad FROM products p WHERE p.id = product_id
                            AND p.envase_tipo_id IS NOT NULL), 0))
        WHERE ticket_id=? AND envases_traidos > 0
    """, (ticket_id,))
    cur.execute(f"""
        SELECT IFNULL(SUM({sql_line_total()}), 0)
        FROM open_ticket_items
        WHERE ticket_id=?
    """, (ticket_id,))
    subtotal = cur.fetchone()[0] or 0
    total = subtotal
    # Fase AS: el total del ticket se muestra CON depositos de envase netos.
    total += envase_neto_ticket(cur, ticket_id)
    cur.execute("""
        UPDATE open_tickets
           SET pending_total=?,
               updated_at=?
         WHERE id=?
    """, (total, now_local_str(), ticket_id))
    return subtotal, total

# -------- Tickets (cabecera) --------
def _insert_ticket(cur, name, table_name):
    ts_now = now_local_str()
    cur.execute("""
        INSERT INTO open_tickets (name, created_at, updated_at, pay_method, pending_total, table_name)
        VALUES (?, ?, ?, NULL, 0, ?)
    """, (table_name or name, ts_now, ts_now, table_name))
    return cur.lastrowid


MAX_NOMBRE = 40


def create_ticket(name: Optional[str] = None, table_name: Optional[str] = None) -> int:
    session.exigir_no_developer()
    """Con table_name el nombre visible es el de la mesa. Para no duplicar una mesa usa ticket_for_table."""
    exigir_escritura()
    with get_conn() as con:
        cur = con.cursor()
        tid = _insert_ticket(cur, name, table_name)
        con.commit()
        return tid


def ticket_for_table(table_name: str) -> int:
    session.exigir_no_developer()
    """Id del ticket abierto de la mesa; si no hay, lo crea. Nunca dos para la misma mesa."""
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        cur.execute("SELECT id FROM open_tickets WHERE table_name=? ORDER BY id LIMIT 1", (table_name,))
        row = cur.fetchone()
        if not row:
            exigir_escritura()  # devolver la mesa existente es lectura; crearla no
        tid = row[0] if row else _insert_ticket(cur, None, table_name)
        if row and not solo_lectura():
            # Estaba vacia: «hace N min» cuenta desde que se ocupa, no desde que alguien la toco.
            cur.execute(f"UPDATE open_tickets SET created_at=? WHERE id=? AND {_SQL_VACIO}", (now_local_str(), tid))
        con.commit()
        return tid


def tables_state() -> List[Dict[str, Any]]:
    session.exigir_no_developer()
    """Estado de cada mesa configurada y de "Mostrador" (siempre al final):
    {name, ticket_id | None, total, created_at | None, vacia}. `vacia`: sin ticket, o con uno sin nada."""
    from core import config as core_config

    names = core_config.get_tables(core_config.load_config()) + [core_config.MOSTRADOR]
    with get_conn() as con:
        rows = con.execute(
            f"SELECT table_name, id, pending_total, created_at, {_SQL_VACIO} FROM open_tickets "
            "WHERE table_name IS NOT NULL ORDER BY id DESC"
        ).fetchall()
    by_table = {r[0]: r for r in rows}  # ORDER BY id DESC: gana el ticket mas antiguo si hubiera dos
    out = []
    for n in names:
        r = by_table.get(n)
        out.append({"name": n, "ticket_id": r[1] if r else None,
                    "total": int(r[2] or 0) if r else 0, "created_at": r[3] if r else None,
                    "vacia": bool(r[4]) if r else True})
    return out

def limpiar_nombre(name: Optional[str]) -> str:
    """Nombre de un ticket como se guarda: una linea, sin espacios de mas y corto."""
    limpio = " ".join(str(name or "").split())[:MAX_NOMBRE].strip()
    if not limpio:
        raise ValueError("Escribe un nombre para el ticket.")
    return limpio


def rename_ticket(ticket_id: int, name: Optional[str]) -> None:
    """Nombre opcional de un ticket (0.2.18). Una mesa conserva el suyo. No reordena la lista."""
    session.exigir_no_developer()
    exigir_escritura()
    limpio = limpiar_nombre(name)
    with get_conn() as con:
        cur = con.execute("UPDATE open_tickets SET name=? WHERE id=? AND table_name IS NULL", (limpio, int(ticket_id)))
        con.commit()
    if cur.rowcount == 0:
        raise ValueError("Ese ticket ya no está abierto o es una mesa.")

def set_pay_method(ticket_id: int, pay_method: Optional[str]) -> None:
    session.exigir_no_developer()
    exigir_escritura()
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            UPDATE open_tickets
               SET pay_method=?,
                   updated_at=?
             WHERE id=?
        """, (pay_method, now_local_str(), ticket_id))
        con.commit()

def delete_ticket(ticket_id: int, marca=None) -> None:
    session.exigir_no_developer()
    exigir_escritura()
    with get_conn() as con:
        con.execute("BEGIN IMMEDIATE")
        fila = con.execute("SELECT name FROM open_tickets WHERE id=?", (ticket_id,)).fetchone()
        if fila:
            borrados_service.anotar(con, "ticket", fila[0], _items(con, "i.ticket_id=?", ticket_id), marca)
        con.execute("DELETE FROM open_tickets WHERE id=?", (ticket_id,))
        con.commit()

def get_ticket(ticket_id: int) -> Optional[Dict[str, Any]]:
    session.exigir_no_developer()
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            SELECT id, name, created_at, updated_at, pay_method, pending_total, table_name, cliente_fiado_id
              FROM open_tickets
             WHERE id=?
        """, (ticket_id,))
        r = cur.fetchone()
        if not r:
            return None
        return {
            "id": r[0],
            "name": r[1],
            "created_at": r[2],
            "updated_at": r[3],
            "pay_method": r[4],
            "pending_total": r[5],
            "table_name": r[6],
            "cliente_fiado_id": r[7],
        }

def list_open_tickets() -> List[Dict[str, Any]]:
    session.exigir_no_developer()
    with get_conn() as con:
        cur = con.cursor()
        cur.execute(f"""
            SELECT id, name, created_at, updated_at, pay_method, pending_total, table_name, cliente_fiado_id,
                   {_SQL_VACIO}
              FROM open_tickets
          ORDER BY updated_at DESC, id DESC
        """)
        rows = cur.fetchall()
        return [{
            "id": r[0],
            "name": r[1],
            "created_at": r[2],
            "updated_at": r[3],
            "pay_method": r[4],
            "pending_total": r[5],
            "table_name": r[6],
            "cliente_fiado_id": r[7],
            "vacio": bool(r[8]),
        } for r in rows]

def set_ticket_cliente(ticket_id: int, cliente_id: Optional[int]) -> None:
    session.exigir_no_developer()
    """Cliente opcional de ESTE ticket (no de la sesión): al cambiar de
    ticket/mesa se ve el suyo. None lo quita. No reordena la lista."""
    exigir_escritura()
    with get_conn() as con:
        if not con.execute("SELECT 1 FROM open_tickets WHERE id=?", (int(ticket_id),)).fetchone():
            raise ValueError("Ticket no existe.")
        if cliente_id is not None:
            c = con.execute("SELECT activo FROM clientes_fiado WHERE id=?", (int(cliente_id),)).fetchone()
            if not c or not c[0]:
                raise ValueError("El cliente no existe o está desactivado.")
        con.execute("UPDATE open_tickets SET cliente_fiado_id=? WHERE id=?",
                    (int(cliente_id) if cliente_id is not None else None, int(ticket_id)))
        con.commit()


# -------- Ítems de ticket --------
def get_item(item_id: int) -> Optional[Dict[str, Any]]:
    session.exigir_no_developer()
    """Devuelve una línea de ticket abierto por su id (o None)."""
    with get_conn() as con:
        return next(iter(_items(con, "i.id=?", item_id)), None)


def _items(con, donde: str, valor: int) -> List[Dict[str, Any]]:
    rows = con.execute(f"""
        SELECT i.id, i.ticket_id, i.product_id, COALESCE(i.display_name, p.name), i.qty, i.unit_price, i.sale_mode,
               i.monto_fijo
          FROM open_ticket_items i
          JOIN products p ON p.id = i.product_id
         WHERE {donde}
         ORDER BY i.id ASC
    """, (valor,)).fetchall()
    return [{
        "id": r[0],
        "ticket_id": r[1],
        "product_id": r[2],
        "product_name": r[3],  # nombre final (producto normal o común)
        "qty": r[4],
        "unit_price": r[5],
        "sale_mode": r[6],
        "monto_fijo": r[7],
        "line_total": r[7] if r[7] is not None else _line_total(r[4], r[5], r[6]),
    } for r in rows]


def list_items(ticket_id: int) -> List[Dict[str, Any]]:
    session.exigir_no_developer()
    with get_conn() as con:
        return _items(con, "i.ticket_id=?", ticket_id)


def _cambiar_cantidad(con, item_id: int, qty: int, monto_fijo=None, marca=None) -> None:
    """Deja la línea en qty y, si baja, anota lo rebajado (0.2.17), en la transacción de quien llama."""
    for item in _items(con, "i.id=?", item_id):
        menos = borrados_service.rebaja(item, qty, monto_fijo)
        if menos:
            nombre = con.execute("SELECT name FROM open_tickets WHERE id=?", (item["ticket_id"],)).fetchone()[0]
            borrados_service.anotar(con, "rebaja", nombre, [menos], marca)
    con.execute("UPDATE open_ticket_items SET qty=?, monto_fijo=? WHERE id=?",
                (qty, int(monto_fijo) if monto_fijo is not None else None, item_id))


def _quitar_linea(con, item_id: int, marca=None) -> None:
    """Borra la línea y la deja anotada (0.2.17), en la transacción de quien llama."""
    for item in _items(con, "i.id=?", item_id):
        nombre = con.execute("SELECT name FROM open_tickets WHERE id=?", (item["ticket_id"],)).fetchone()[0]
        borrados_service.anotar(con, "linea", nombre, [item], marca)
    con.execute("DELETE FROM open_ticket_items WHERE id=?", (item_id,))


def clear_ticket(ticket_id: int, marca=None) -> None:
    """Quita todos los productos del ticket de una vez."""
    session.exigir_no_developer()
    exigir_escritura()
    with get_conn() as con:
        con.execute("BEGIN IMMEDIATE")
        items = _items(con, "i.ticket_id=?", ticket_id)
        if items:
            nombre = con.execute("SELECT name FROM open_tickets WHERE id=?", (ticket_id,)).fetchone()[0]
            borrados_service.anotar(con, "limpiar", nombre, items, marca)
            con.execute("DELETE FROM open_ticket_items WHERE ticket_id=?", (ticket_id,))
            _recalc_ticket_totals(con, ticket_id)
        con.commit()


def add_item(ticket_id: int, product_id: int, qty: int, unit_price: int, monto_fijo=None) -> int:
    session.exigir_no_developer()
    """Si existe línea del mismo producto, mismo precio y mismo modo de venta, acumula
    cantidad; si no, crea línea nueva.

    Fase AE: la línea copia el sale_mode del producto (snapshot). En un producto por
    peso qty son GRAMOS enteros y unit_price es el precio por kilo: 350 + 150 g del
    mismo producto quedan en una línea de 500 g.
    """
    exigir_escritura()
    qty = int(qty)
    unit_price = int(unit_price)
    if qty <= 0 or unit_price < 0:
        raise ValueError("Cantidad y precio deben ser positivos.")

    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        # Modo de venta del producto, leído en esta misma transacción.
        cur.execute("SELECT sale_mode FROM products WHERE id=?", (product_id,))
        prow = cur.fetchone()
        sale_mode = prow[0] if prow else UNIDAD
        # ¿Ya existe línea de ese producto, precio y modo? Una línea por
        # monto («$1.000 de pan») no se acumula: queda con su monto exacto.
        row = None
        if monto_fijo is None:
            cur.execute("""
                SELECT id, qty
                  FROM open_ticket_items
                 WHERE ticket_id=? AND product_id=? AND unit_price=? AND sale_mode=?
                   AND monto_fijo IS NULL
              ORDER BY id ASC LIMIT 1
            """, (ticket_id, product_id, unit_price, sale_mode))
            row = cur.fetchone()
        if row:
            line_id, old_qty = row
            new_qty = int(old_qty) + qty
            cur.execute("""
                UPDATE open_ticket_items
                   SET qty=?
                 WHERE id=?
            """, (new_qty, line_id))
            result_id = line_id
        else:
            try:
                cur.execute("""
                    INSERT INTO open_ticket_items (ticket_id, product_id, qty, unit_price, sale_mode, monto_fijo)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (ticket_id, product_id, qty, unit_price, sale_mode,
                      int(monto_fijo) if monto_fijo is not None else None))
            except sqlite3.IntegrityError:
                # La FK falla si el ticket se cobró o borró entre la revisión de la ruta y este INSERT.
                raise ValueError("Ticket no existe.")
            result_id = cur.lastrowid

        _recalc_ticket_totals(con, ticket_id)
        con.commit()
        return result_id


def add_common_item(
    ticket_id: int,
    name: Optional[str],
    qty: int,
    unit_price: int,
    gain_per_unit: int = 0,
) -> int:
    """
    Agrega un producto común usando el product_id especial 'Producto común'.
    - gain_per_unit: ganancia por unidad (ya calculada en la UI).
    """
    session.exigir_no_developer()
    exigir_escritura()
    qty = int(qty)
    unit_price = int(unit_price)
    gain_per_unit = int(gain_per_unit)

    if qty <= 0 or unit_price <= 0:
        raise ValueError("Cantidad y precio deben ser positivos.")

    common_product_id = ensure_common_product_exists()

    if name and name.strip():
        display_name = f"{name.strip()} (Producto común)"
    else:
        display_name = "Producto común"

    with get_conn() as con:
        cur = con.cursor()
        try:
            cur.execute("""
                INSERT INTO open_ticket_items
                    (ticket_id, product_id, qty, unit_price, display_name, gain_per_unit)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (ticket_id, common_product_id, qty, unit_price, display_name, gain_per_unit))
        except sqlite3.IntegrityError:
            # La FK falla si el ticket no existe (se cobró o borró antes del INSERT).
            raise ValueError("Ticket no existe.")
        line_id = cur.lastrowid

        _recalc_ticket_totals(con, ticket_id)
        con.commit()
        return line_id


def remove_item(item_id: int, marca=None) -> None:
    session.exigir_no_developer()
    exigir_escritura()
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        cur.execute("SELECT ticket_id FROM open_ticket_items WHERE id=?", (item_id,))
        r = cur.fetchone()
        if not r:
            return
        ticket_id = r[0]
        _quitar_linea(con, item_id, marca)
        _recalc_ticket_totals(con, ticket_id)
        con.commit()

def adjust_item_qty(item_id: int, delta: int, marca=None) -> Optional[int]:
    session.exigir_no_developer()
    """
    Ajusta la cantidad de una línea (en gramos si la línea es por peso).
    Usa BEGIN IMMEDIATE para atomicidad.
    Si la cantidad resultante es <= 0, elimina la línea.
    Recalcula totales.
    """
    exigir_escritura()
    if delta == 0:
        raise ValueError("El delta debe ser distinto de 0.")

    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        
        # Obtener ticket_id y cantidad actual
        cur.execute("SELECT ticket_id, qty FROM open_ticket_items WHERE id=?", (item_id,))
        r = cur.fetchone()
        if not r:
            return None
        
        ticket_id, current_qty = r
        new_qty = current_qty + delta
        
        if new_qty <= 0:
            _quitar_linea(con, item_id, marca)
            final_qty = 0
        else:
            _cambiar_cantidad(con, item_id, new_qty, None, marca)
            final_qty = new_qty
            
        _recalc_ticket_totals(con, ticket_id)
        con.commit()
        return final_qty

def update_item_qty(item_id: int, new_qty: int, monto_fijo=None, marca=None) -> None:
    session.exigir_no_developer()
    """Actualiza la cantidad de una línea (gramos si es por peso). Si new_qty <= 0, elimina la línea."""
    exigir_escritura()
    new_qty = int(new_qty)
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        cur.execute("SELECT ticket_id FROM open_ticket_items WHERE id=?", (item_id,))
        r = cur.fetchone()
        if not r:
            return
        ticket_id = r[0]

        if new_qty <= 0:
            _quitar_linea(con, item_id, marca)
        else:
            _cambiar_cantidad(con, item_id, new_qty, monto_fijo, marca)

        _recalc_ticket_totals(con, ticket_id)
        con.commit()

def calc_ticket_totals(ticket_id: int) -> Tuple[int, int, int]:
    """Devuelve (subtotal, 0, total). Segundo valor queda 0 por compatibilidad con UI previa."""
    exigir_escritura()  # recalcula y guarda pending_total
    with get_conn() as con:
        subtotal, total = _recalc_ticket_totals(con, ticket_id)
        con.commit()
        return subtotal, 0, total
