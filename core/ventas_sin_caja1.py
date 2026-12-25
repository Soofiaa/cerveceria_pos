"""Mi POS - La Caja 1 registra las ventas y los turnos que una caja adicional hizo sin conexion (0.2.12).

La plata ya se recibio, asi que aqui no se rechaza por stock, precio, producto borrado, turno cerrado ni
licencia: se registra lo cobrado y, si algo merece una revision, se avisa. Lo unico que no entra es una venta
que no cuadra o que no es de este local.

Una sola vez: el identificador queda en la venta misma (sales.op_id, unico y sin plazo). La venta, su stock y
el cierre del ticket se confirman juntos, y ya estan en el disco cuando se responde: la caja adicional da por
enviado lo que aqui se confirma.
"""

from core import cola_ventas, db_manager, turno_service
from core import sales_service as ss
from core.db_manager import sin_tildes
from core.utils_format import fmt_fecha_hora, fmt_money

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
        avisos.append(f"La venta {r[0]} ya había quedado en la Caja 1 como {MEDIOS.get(r[1], r[1])} por "
                      f"{fmt_money(r[2])}, y en esta caja se cobró como {MEDIOS[v['pay_method']]} por "
                      f"{fmt_money(v['total'])}. No se registró dos veces: revisa cuál es la correcta.")
    return {"sale_id": r[0], "ya_estaba": True, "avisos": avisos}


def _revisar_persona(con, d):
    if con.execute("SELECT 1 FROM users WHERE id=?", (d["user_id"],)).fetchone() is None:
        raise VentaAjena("La persona que hizo esto no existe en esta Caja 1. Sigue guardado en esta caja.")


def _turno_de(con, d):
    """Numero del turno de la venta o del cierre. Numero, caja y hora de apertura: otro local puede tener un turno
    con el mismo numero. Uno abierto sin conexion se busca por el identificador de su apertura."""
    if d["turno_op"] is not None:
        r = con.execute("SELECT id FROM turnos WHERE op_id=? AND caja_id=?", (d["turno_op"], d["caja_id"])).fetchone()
        if r is None:
            raise VentaAjena("El turno que se abrió sin conexión todavía no llega a la Caja 1. "
                             "Lo demás espera guardado en esta caja.")
        return r[0]
    r = con.execute("SELECT caja_id, abierto_en FROM turnos WHERE id=?", (d["turno_id"],)).fetchone()
    if r is None or tuple(r) != (d["caja_id"], d["turno_abierto_en"]):
        raise VentaAjena("El turno de esta venta no existe en esta Caja 1. ¿Es la Caja 1 de siempre? "
                         "Todo sigue guardado en esta caja.")
    return d["turno_id"]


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
    with db_manager.transaccion_compartida(al_disco=True) as con:
        previa = _ya_registrada(con, v)
        if previa is not None:
            return previa
        turno_id = _turno_de(con, v)
        _revisar_persona(con, v)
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
            turno_id=turno_id, cliente_fiado_id=cliente, monto_efectivo=v["monto_efectivo"],
            monto_tarjeta=v["monto_tarjeta"], redondeo=v["redondeo"], created_at=v["fecha"], op_id=v["op_id"]))
        if v["ticket"] is not None:
            if abierto is None:
                avisos.append(f"La venta {sale_id} quedó registrada, pero su ticket ya no estaba abierto en la "
                              "Caja 1. Revisa que otra caja no lo haya cobrado también durante el corte.")
            else:
                _cerrar_ticket(con, v["ticket"], avisos)
        cerrado, marca = con.execute("SELECT cerrado_en, por_enviar_cierre FROM turnos WHERE id=?", (turno_id,)).fetchone()
        if cerrado and v["op_id"] not in (marca or ""):
            avisos.append(f"La venta {sale_id} por {fmt_money(v['total'])} quedó en el turno {turno_id}, que ya estaba "
                          "cerrado. Su cierre no se cambió y no la incluye: tenla en cuenta al revisar la diferencia.")
    return {"sale_id": sale_id, "ya_estaba": False, "avisos": avisos}


def registrar_turno(evento):
    """Apertura o cierre de turno hecho sin conexion: {"turno_id", "ya_estaba", "avisos"}. Una sola vez."""
    cola_ventas.validar_turno(evento)
    e, avisos = evento, []
    with db_manager.transaccion_compartida(al_disco=True) as con:
        _revisar_persona(con, e)
        tid, ya_estaba = (_abrir if e["tipo"] == "abrir" else _cerrar)(con, e, avisos)
    return {"turno_id": tid, "ya_estaba": ya_estaba, "avisos": avisos}


def _abrir(con, e, avisos):
    previo = con.execute("SELECT id, fondo_inicial FROM turnos WHERE op_id=?", (e["op_id"],)).fetchone()
    if previo is not None:
        if previo[1] != e["fondo"]:
            avisos.append(f"El turno {previo[0]} ya había quedado abierto en la Caja 1 con fondo {fmt_money(previo[1])}, y "
                          f"en esta caja se escribió {fmt_money(e['fondo'])}. Vale el de la Caja 1.")
        return previo[0], True
    otro = con.execute("SELECT id, abierto_en FROM turnos WHERE caja_id=? AND cerrado_en IS NULL ORDER BY id",
                       (e["caja_id"],)).fetchone()
    tid = turno_service._insertar_turno(con.cursor(), e["user_id"], e["caja_nombre"] or "Caja adicional", e["fondo"],
                                        e["fecha"], e["caja_id"], e["op_id"])
    if otro is not None:  # esta caja no lo sabia; juntar los dos mezclaria sus fondos y sus ventas
        avisos.append(f"Esta caja quedó con dos turnos abiertos: el {otro[0]}, que la Caja 1 tenía abierto desde el "
                      f"{fmt_fecha_hora(otro[1])}, y el {tid}, que se abrió sin conexión. Cada uno tiene sus ventas: "
                      "ciérralos uno por uno.")
    return tid, False


def _cerrar(con, e, avisos):
    tid = _turno_de(con, e)
    cerrado, op = con.execute("SELECT cerrado_en, op_cierre FROM turnos WHERE id=?", (tid,)).fetchone()
    if cerrado is None:
        turno_service._cerrar(con.cursor(), tid, e["contado"], e["user_id"], e["fecha"], e["op_id"], e["por_enviar"])
    r = turno_service.resumen_cierre(tid)
    def _contado_txt(v):
        return "sin conteo" if v is None else f"con {fmt_money(v)} contados"
    if cerrado and (op != e["op_id"] or r["efectivo_contado"] != e["contado"]):
        avisos.append(f"El turno {tid} ya estaba cerrado en la Caja 1 {_contado_txt(r['efectivo_contado'])}, y en "
                      f"esta caja se cerró {_contado_txt(e['contado'])}. No se cambió: revisa cuál es el correcto.")
    elif r["sin_conteo"]:
        avisos.append(f"El turno que se cerró sin conexión el {fmt_fecha_hora(e['fecha'])} ya está en la Caja 1: esperado "
                      f"{fmt_money(r['efectivo_esperado'])}, cerrado sin conteo.")
    else:
        avisos.append(f"El turno que se cerró sin conexión el {fmt_fecha_hora(e['fecha'])} ya está en la Caja 1: esperado "
                      f"{fmt_money(r['efectivo_esperado'])}, contado {fmt_money(r['efectivo_contado'])}, "
                      f"diferencia {fmt_money(r['diferencia'])}.")
    return tid, cerrado is not None
