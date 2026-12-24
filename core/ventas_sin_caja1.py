"""Mi POS - La Caja 1 registra las ventas que una caja adicional cobro sin conexion (0.2.12).

La plata ya se recibio, asi que aqui no se rechaza por stock, precio, producto borrado, turno cerrado ni
licencia: se registra lo cobrado y, si algo merece una revision, se avisa. Lo unico que no entra es una venta
que no cuadra o que no es de este local.

Una sola vez: el identificador queda en la venta misma (sales.op_id, unico y sin plazo). La venta, su stock y
el cierre del ticket se confirman juntos.
"""

from core import cola_ventas, db_manager
from core import sales_service as ss
from core.db_manager import sin_tildes

MEDIOS = {"efectivo": "Efectivo", "debito": "Tarjeta de débito", "credito": "Tarjeta de crédito",
          "transferencia": "Transferencia", "mixto": "Mixto", "fiado": "Fiado", "dividido": "Cuenta dividida"}


class VentaAjena(Exception):
    """El turno o la persona de la venta no existen en esta Caja 1."""


def _ya_registrada(con, v):
    r = con.execute("SELECT id, pay_method, total FROM sales WHERE op_id=?", (v["op_id"],)).fetchone()
    if r is None:
        return None
    avisos = []
    if (r[1], r[2]) != (v["pay_method"], v["total"]):
        from core.utils_format import fmt_money
        avisos.append(f"La venta {r[0]} ya había quedado en la Caja 1 como {MEDIOS.get(r[1], r[1])} por "
                      f"{fmt_money(r[2])}, y en esta caja se cobró como {MEDIOS[v['pay_method']]} por "
                      f"{fmt_money(v['total'])}. No se registró dos veces: revisa cuál es la correcta.")
    return {"sale_id": r[0], "ya_estaba": True, "avisos": avisos}


def _revisar_origen(con, v):
    turno = con.execute("SELECT caja_id, abierto_en FROM turnos WHERE id=?", (v["turno_id"],)).fetchone()
    # Numero, caja y hora de apertura: otro local puede tener un turno con el mismo numero.
    if turno is None or tuple(turno) != (v["caja_id"], v["turno_abierto_en"]):
        raise VentaAjena("El turno de esta venta no existe en esta Caja 1. ¿Es la Caja 1 de siempre? "
                         "La venta sigue guardada en esta caja.")
    if con.execute("SELECT 1 FROM users WHERE id=?", (v["user_id"],)).fetchone() is None:
        raise VentaAjena("La persona que hizo esta venta no existe en esta Caja 1. La venta sigue guardada en esta caja.")


def _es_el_mismo(con, ln):
    """El producto `ln.product_id` sigue siendo el que se vendio. El numero no basta: SQLite entrega de nuevo
    el del ultimo producto borrado. Y si paso de unidades a peso, su stock ya se cuenta en gramos."""
    r = con.execute("SELECT name, barcode, sale_mode FROM products WHERE id=?", (ln["product_id"],)).fetchone()
    if r is None or r[2] != ln["sale_mode"]:
        return False
    return sin_tildes(r[0]) == sin_tildes(ln["name"]) or bool(ln["barcode"] and r[1] == ln["barcode"])


def _lineas(con, v, comun_id, avisos):
    """Lineas en la forma de sales_service._registrar_venta."""
    out = []
    for ln in v["lineas"]:
        pid, ganancia, nombre = ln["product_id"], 0, None
        if pid == comun_id:
            nombre = ln["name"]
            r = con.execute("SELECT gain_per_unit FROM open_ticket_items WHERE id=? AND product_id=?",
                            (ln["item_id"], comun_id)).fetchone()
            ganancia = r[0] if r else 0
        elif not _es_el_mismo(con, ln):
            # Queda con su nombre y precio, sin tocar el stock de nadie. Sin costo conocido la ganancia es $0,
            # igual que un producto comun vendido sin costo.
            pid, nombre = comun_id, ln["name"]
            avisos.append(f"«{ln['name']}» cambió o se borró en la Caja 1 mientras no había conexión: la venta "
                          "quedó registrada, pero no se descontó stock.")
        elif con.execute("SELECT name FROM products WHERE id=?", (pid,)).fetchone()[0] != ln["name"]:
            nombre = ln["name"]
        out.append((ln["item_id"], pid, ln["qty"], ln["unit_price"], ganancia, nombre, ln["sale_mode"], ln["qty"],
                    ln["monto_fijo"]))
    return out


def _cerrar_ticket(con, t, avisos):
    """Saca del ticket lo que esta caja vio y cobro. Lo que otra caja agrego despues queda por cobrar."""
    from core.ticket_service import _recalc_ticket_totals
    vistos = {(i["item_id"], i["product_id"]): i["qty"] for i in t["items"]}
    dudosas = {}
    for d in t["dudosas"]:
        dudosas[d["product_id"]] = dudosas.get(d["product_id"], 0) + d["qty"]
    for iid, pid, qty in con.execute("SELECT id, product_id, qty FROM open_ticket_items WHERE ticket_id=? ORDER BY id",
                                     (t["id"],)).fetchall():
        extra = max(0, qty - vistos.get((iid, pid), 0))
        usadas = min(extra, dudosas.get(pid, 0))
        dudosas[pid] = dudosas.get(pid, 0) - usadas
        if extra - usadas > 0:
            if extra - usadas != qty:
                con.execute("UPDATE open_ticket_items SET qty=?, monto_fijo=NULL WHERE id=?", (extra - usadas, iid))
        else:
            con.execute("DELETE FROM open_ticket_items WHERE id=?", (iid,))
    if con.execute("SELECT 1 FROM open_ticket_items WHERE ticket_id=? LIMIT 1", (t["id"],)).fetchone():
        _recalc_ticket_totals(con, t["id"])
        nombre = con.execute("SELECT name FROM open_tickets WHERE id=?", (t["id"],)).fetchone()[0]
        avisos.append(f"«{nombre}» sigue abierto en la Caja 1: otra caja le agregó productos durante el corte "
                      "y esos no se han cobrado.")
    else:
        con.execute("DELETE FROM open_tickets WHERE id=?", (t["id"],))


def registrar(venta):
    """{"sale_id", "ya_estaba", "avisos"}. ValueError si no cuadra; VentaAjena si no es de este local."""
    cola_ventas.validar(venta)
    v, avisos = venta, []
    with db_manager.transaccion_compartida() as con:
        previa = _ya_registrada(con, v)
        if previa is not None:
            return previa
        _revisar_origen(con, v)
        comun_id = db_manager.ensure_common_product_exists()
        lineas = _lineas(con, v, comun_id, avisos)
        mesa = cliente = abierto = None
        if v["ticket"] is not None:
            # Los numeros de ticket se reutilizan: solo es el mismo si ademas se abrio a la misma hora.
            abierto = con.execute("SELECT table_name, cliente_fiado_id FROM open_tickets WHERE id=? AND created_at=?",
                                  (v["ticket"]["id"], v["ticket"]["creado"])).fetchone()
            if abierto is not None:
                mesa, cliente = abierto
        sale_id, _stock = ss._registrar_venta(con.cursor(), lineas, v["subtotal"], 0, dict(
            total=v["total"], pay_method=v["pay_method"], table_name=mesa, user_id=v["user_id"],
            turno_id=v["turno_id"], cliente_fiado_id=cliente, monto_efectivo=v["monto_efectivo"],
            monto_tarjeta=v["monto_tarjeta"], redondeo=v["redondeo"], created_at=v["fecha"], op_id=v["op_id"]))
        if v["ticket"] is not None:
            if abierto is None:
                avisos.append(f"La venta {sale_id} quedó registrada, pero su ticket ya no estaba abierto en la "
                              "Caja 1. Revisa que otra caja no lo haya cobrado también durante el corte.")
            else:
                _cerrar_ticket(con, v["ticket"], avisos)
    return {"sale_id": sale_id, "ya_estaba": False, "avisos": avisos}
