"""Mi POS - Compras a proveedores y kardex (Fase AD).

Una compra suma stock y actualiza el costo promedio ponderado del producto
(products.purchase_price); el precio de venta no se toca. Cada cambio de stock,
de cualquier origen, deja un movimiento en movimientos_stock con el saldo
resultante, en la misma transaccion que lo cambia: la suma del kardex de un
producto es su stock.

Por peso (core/venta_peso): cantidades en gramos y costos por kilo; el costo
promedio pondera por gramos y el total de linea usa el redondeo comercial.
Solo admin compra, anula, ajusta y registra mermas (y ve costos y kardex).
"""

import re
from typing import Any, Dict, List, Optional

from core import session
from core.config import exigir_inventario
from core.db_manager import get_conn
from core.licencia import exigir_escritura
from core.time_utils import now_local_str
from core.venta_peso import fmt_precio, fmt_qty, line_total

COMUN = "Producto común"
TIPOS = {
    "saldo_inicial": "Saldo inicial", "compra": "Compra", "anulacion_compra": "Anulación de compra",
    "venta": "Venta", "anulacion_venta": "Anulación de venta", "devolucion": "Devolución",
    "ajuste": "Ajuste", "merma": "Merma",
}


def _redondeo(num: int, den: int) -> int:
    """num/den con redondeo comercial (mitad hacia arriba); num >= 0, den > 0."""
    return (2 * num + den) // (2 * den)


def costo_promedio(stock: int, costo: int, entrada: int, costo_nuevo: int) -> int:
    """Costo tras sumar `entrada` a `costo_nuevo`. Sin stock previo positivo, queda el nuevo."""
    if stock <= 0:
        return int(costo_nuevo)
    return _redondeo(stock * costo + entrada * costo_nuevo, stock + entrada)


def costo_sin_compra(stock: int, costo: int, salida: int, costo_compra: int) -> int:
    """Costo tras sacar una compra anulada. Sin stock restante el costo no cambia; nunca negativo."""
    restante = stock - salida
    if restante <= 0:
        return int(costo)
    num = stock * costo - salida * costo_compra
    return _redondeo(num, restante) if num > 0 else 0


def aviso_costo(nombre: str, costo: int, precio: int, sale_mode: str) -> Optional[str]:
    """Texto de aviso si el costo alcanza o pasa el precio de venta, o None."""
    if int(costo) < int(precio):
        return None
    return (f"«{nombre}»: el costo {fmt_precio(costo, sale_mode)} es igual o mayor que el precio de venta "
            f"{fmt_precio(precio, sale_mode)}.")


def mover_stock(cur, product_id: int, delta: int, tipo: str, user_id: Optional[int] = None,
                motivo: Optional[str] = None, costo: Optional[int] = None,
                ref_tipo: Optional[str] = None, ref_id: Optional[int] = None, fecha: Optional[str] = None) -> int:
    """Suma delta al stock y deja su movimiento con el saldo resultante. Usa la
    transaccion de quien llama (no hace commit). Devuelve el saldo.
    fecha: cuando ocurrio, si no es ahora (venta hecha sin conexion).
    Producto sin inventario («Llevar inventario» apagado): no se mueve ni
    deja kardex; el stock guardado queda intacto para cuando se encienda."""
    fila = cur.execute("SELECT stock, COALESCE(lleva_inventario, 1) FROM products WHERE id=?",
                       (product_id,)).fetchone()
    if fila is not None and not fila[1]:
        return fila[0]
    cur.execute("UPDATE products SET stock = stock + ? WHERE id=?", (int(delta), product_id))
    saldo = cur.execute("SELECT stock FROM products WHERE id=?", (product_id,)).fetchone()[0]
    cur.execute("""
        INSERT INTO movimientos_stock (product_id, creado_en, user_id, tipo, qty, saldo, costo_unitario, motivo,
                                       ref_tipo, ref_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (product_id, fecha or now_local_str(), user_id, tipo, int(delta), saldo, costo, motivo, ref_tipo, ref_id))
    return saldo


def _entero(valor, campo: str, minimo: int) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ValueError(f"{campo} debe ser un número entero.")
    if valor < minimo:
        raise ValueError(f"{campo} debe ser al menos {minimo}.")
    return valor


def _producto(cur, product_id) -> Dict[str, Any]:
    r = cur.execute("SELECT id, name, sale_price, purchase_price, stock, sale_mode, is_active, es_pack, "
                    "COALESCE(lleva_inventario, 1) FROM products WHERE id=?", (int(product_id),)).fetchone()
    if not r:
        raise ValueError("El producto no existe.")
    if r[1] == COMUN:
        raise ValueError("El producto común no lleva stock.")
    return {"id": r[0], "name": r[1], "sale_price": r[2], "purchase_price": int(r[3] or 0), "stock": r[4],
            "sale_mode": r[5], "is_active": r[6], "es_pack": bool(r[7]),
            "lleva_inventario": bool(r[8])}


def _sin_pack(p):
    """Fase AT: el pack no tiene stock propio; se compran y ajustan sus componentes."""
    if p["es_pack"]:
        raise ValueError(f"«{p['name']}» es un pack: compra o ajusta sus componentes.")
    return p


# ---------- proveedores ----------
_CAMPOS_PROVEEDOR = ("nombre", "rut", "telefono", "contacto", "correo", "sitio_web", "direccion", "notas")
_CORREO_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def url_sitio(sitio) -> Optional[str]:
    """URL lista para abrir: antepone https:// si el sitio guardado no trae esquema."""
    sitio = str(sitio or "").strip()
    if not sitio:
        return None
    return sitio if re.match(r"^https?://", sitio, re.IGNORECASE) else f"https://{sitio}"


def _datos_proveedor(nombre, rut, telefono, contacto, correo, sitio_web, direccion, notas):
    datos = {k: (str(v).strip() or None if v is not None else None)
             for k, v in zip(_CAMPOS_PROVEEDOR,
                             (nombre, rut, telefono, contacto, correo, sitio_web, direccion, notas))}
    if not datos["nombre"]:
        raise ValueError("El nombre del proveedor es obligatorio.")
    if datos["correo"] and not _CORREO_RE.match(datos["correo"]):
        raise ValueError("El correo del proveedor no tiene un formato válido.")
    sitio = datos["sitio_web"]
    if sitio and (any(c.isspace() for c in sitio) or
                  ("://" in sitio and not re.match(r"^https?://", sitio, re.IGNORECASE))):
        raise ValueError("El sitio web del proveedor no tiene un formato válido.")
    return datos


def _proveedor_dict(r) -> Dict[str, Any]:
    d = dict(zip(("id",) + _CAMPOS_PROVEEDOR + ("activo",), r))
    d["activo"] = bool(d["activo"])
    return d


def list_proveedores(q: str = "", incluir_inactivos: bool = False,
                     user_id: Optional[int] = None) -> List[Dict[str, Any]]:
    session.exigir_admin_de(user_id)
    q = str(q or "").strip()
    with get_conn() as con:
        rows = con.execute(
            "SELECT id, nombre, rut, telefono, contacto, correo, sitio_web, direccion, notas, activo "
            "FROM proveedores WHERE (? OR activo=1) AND (nombre LIKE ? OR contacto LIKE ? OR rut LIKE ? "
            "OR telefono LIKE ? OR correo LIKE ? OR sitio_web LIKE ? OR direccion LIKE ? OR notas LIKE ?) "
            "ORDER BY activo DESC, nombre COLLATE NOCASE",
            (1 if incluir_inactivos else 0, *([f"%{q}%"] * 8))).fetchall()
    return [_proveedor_dict(r) for r in rows]


def create_proveedor(nombre, rut=None, telefono=None, contacto=None, correo=None, sitio_web=None,
                     direccion=None, notas=None, user_id: Optional[int] = None) -> int:
    exigir_escritura()
    session.exigir_admin_de(user_id)
    datos = _datos_proveedor(nombre, rut, telefono, contacto, correo, sitio_web, direccion, notas)
    with get_conn() as con:
        if con.execute("SELECT 1 FROM proveedores WHERE nombre=? COLLATE NOCASE", (datos["nombre"],)).fetchone():
            raise ValueError("Ya existe un proveedor con ese nombre.")
        cur = con.execute(
            "INSERT INTO proveedores (nombre, rut, telefono, contacto, correo, sitio_web, direccion, notas) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", tuple(datos[k] for k in _CAMPOS_PROVEEDOR))
        con.commit()
        return cur.lastrowid


def update_proveedor(proveedor_id, nombre, rut=None, telefono=None, contacto=None, correo=None,
                     sitio_web=None, direccion=None, notas=None, activo=True,
                     user_id: Optional[int] = None) -> Dict[str, Any]:
    exigir_escritura()
    session.exigir_admin_de(user_id)
    datos = _datos_proveedor(nombre, rut, telefono, contacto, correo, sitio_web, direccion, notas)
    with get_conn() as con:
        if not con.execute("SELECT 1 FROM proveedores WHERE id=?", (int(proveedor_id),)).fetchone():
            raise ValueError("El proveedor no existe.")
        if con.execute("SELECT 1 FROM proveedores WHERE nombre=? COLLATE NOCASE AND id<>?",
                       (datos["nombre"], int(proveedor_id))).fetchone():
            raise ValueError("Ya existe un proveedor con ese nombre.")
        con.execute(
            "UPDATE proveedores SET nombre=?, rut=?, telefono=?, contacto=?, correo=?, sitio_web=?, "
            "direccion=?, notas=?, activo=? WHERE id=?",
            (*[datos[k] for k in _CAMPOS_PROVEEDOR], 1 if activo else 0, int(proveedor_id)))
        con.commit()
    return get_proveedor(proveedor_id, user_id=user_id)


def get_proveedor(proveedor_id, user_id: Optional[int] = None) -> Dict[str, Any]:
    """Ficha + qué le compramos: último costo/fecha, anterior, veces y cantidad,
    armado solo desde compras vigentes (sin lista manual de precios)."""
    session.exigir_admin_de(user_id)
    with get_conn() as con:
        r = con.execute(
            "SELECT id, nombre, rut, telefono, contacto, correo, sitio_web, direccion, notas, activo "
            "FROM proveedores WHERE id=?", (int(proveedor_id),)).fetchone()
        if not r:
            raise ValueError("El proveedor no existe.")
        filas = con.execute("""
            SELECT ci.product_id, p.name, ci.sale_mode, ci.qty, ci.costo_unitario, c.creado_en, c.id
            FROM compra_items ci
            JOIN compras c ON c.id = ci.compra_id
            JOIN products p ON p.id = ci.product_id
            WHERE c.proveedor_id=? AND c.estado='vigente'
            ORDER BY c.id DESC, ci.id DESC
        """, (int(proveedor_id),)).fetchall()
    productos = {}
    for pid, nombre, modo, qty, costo, fecha, _compra in filas:
        clave = (pid, modo)
        if clave not in productos:
            productos[clave] = {"product_id": pid, "product_name": nombre, "sale_mode": modo,
                                "ultimo_costo": costo, "ultima_fecha": fecha,
                                "costo_anterior": None, "fecha_anterior": None,
                                "veces": 0, "cantidad_total": 0}
        item = productos[clave]
        if item["veces"] == 1:
            item["costo_anterior"], item["fecha_anterior"] = costo, fecha
        item["veces"] += 1
        item["cantidad_total"] += qty
    ficha = _proveedor_dict(r)
    ficha["productos"] = sorted(productos.values(), key=lambda x: x["product_name"].lower())
    return ficha


# ---------- compras ----------
def registrar_compra(lineas, proveedor_id: Optional[int] = None, documento=None,
                     user_id: Optional[int] = None) -> Dict[str, Any]:
    """Ingresa una compra. lineas: [{"product_id", "qty", "costo_unitario"}]; por peso qty en
    gramos y costo por kilo. Un producto repetido se rechaza. Devuelve id, total y avisos
    (costo >= precio de venta)."""
    exigir_escritura()
    uid = session.exigir_admin_de(user_id)["id"]
    exigir_inventario()
    if not isinstance(lineas, list) or not lineas:
        raise ValueError("Agrega al menos un producto a la compra.")
    pedidas = []
    for ln in lineas:
        if not isinstance(ln, dict):
            raise ValueError("Cada línea debe traer producto, cantidad y costo.")
        pid = _entero(ln.get("product_id"), "El producto", 1)
        qty = _entero(ln.get("qty"), "La cantidad", 1)
        costo = _entero(ln.get("costo_unitario"), "El costo", 0)
        if any(p[0] == pid for p in pedidas):
            raise ValueError("Un producto aparece dos veces en la compra: deja una sola línea con el total.")
        pedidas.append((pid, qty, costo))
    documento = str(documento or "").strip() or None

    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")  # stock y costo se leen y escriben sin otra caja entremedio
        if proveedor_id is not None:
            prov = cur.execute("SELECT activo FROM proveedores WHERE id=?", (int(proveedor_id),)).fetchone()
            if not prov or not prov[0]:
                raise ValueError("El proveedor no existe o está desactivado.")
        productos = []
        for pid, qty, costo in pedidas:
            p = _sin_pack(_producto(cur, pid))
            if not p["is_active"]:
                raise ValueError(f"«{p['name']}» está desactivado: reactívalo antes de comprarlo.")
            productos.append((p, qty, costo, line_total(qty, costo, p["sale_mode"])))
        total = sum(t for *_, t in productos)
        cur.execute("INSERT INTO compras (proveedor_id, user_id, creado_en, documento, total) VALUES (?, ?, ?, ?, ?)",
                    (proveedor_id, uid, now_local_str(), documento, total))
        compra_id = cur.lastrowid
        avisos = []
        for p, qty, costo, total_linea in productos:
            cur.execute("INSERT INTO compra_items (compra_id, product_id, qty, costo_unitario, line_total, sale_mode) "
                        "VALUES (?, ?, ?, ?, ?, ?)", (compra_id, p["id"], qty, costo, total_linea, p["sale_mode"]))
            # Sin inventario la compra igual registra costo/proveedor, pero
            # no mueve stock: el costo queda el de esta compra.
            nuevo = costo if not p["lleva_inventario"] else costo_promedio(
                p["stock"], p["purchase_price"], qty, costo)
            cur.execute("UPDATE products SET purchase_price=? WHERE id=?", (nuevo, p["id"]))
            mover_stock(cur, p["id"], qty, "compra", uid, costo=costo, ref_tipo="compra", ref_id=compra_id)
            aviso = aviso_costo(p["name"], costo, p["sale_price"], p["sale_mode"])
            if aviso:
                avisos.append(aviso)
        con.commit()
    return {"id": compra_id, "total": total, "avisos": avisos}


def anular_compra(compra_id: int, user_id: Optional[int] = None) -> Dict[str, Any]:
    """Revierte el stock de cada linea y saca la compra del costo promedio. Solo si el
    stock actual alcanza para todas las lineas; si no, pide un ajuste."""
    exigir_escritura()
    uid = session.exigir_admin_de(user_id)["id"]
    exigir_inventario()
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        c = cur.execute("SELECT estado FROM compras WHERE id=?", (int(compra_id),)).fetchone()
        if not c:
            raise ValueError("La compra no existe.")
        if c[0] == "anulada":
            raise ValueError("La compra ya está anulada.")
        items = cur.execute("SELECT product_id, qty, costo_unitario FROM compra_items WHERE compra_id=? ORDER BY id",
                            (int(compra_id),)).fetchall()
        productos = [(_producto(cur, pid), qty, costo) for pid, qty, costo in items]
        for p, qty, _ in productos:
            if p["lleva_inventario"] and p["stock"] < qty:
                raise ValueError(
                    f"No hay stock para anular: de «{p['name']}» hay {fmt_qty(p['stock'], p['sale_mode'])} y la "
                    f"compra ingresó {fmt_qty(qty, p['sale_mode'])}. Registra un ajuste antes de anular.")
        for p, qty, costo in productos:
            if p["lleva_inventario"]:
                nuevo = costo_sin_compra(p["stock"], p["purchase_price"], qty, costo)
                cur.execute("UPDATE products SET purchase_price=? WHERE id=?", (nuevo, p["id"]))
            mover_stock(cur, p["id"], -qty, "anulacion_compra", uid, costo=costo, ref_tipo="compra",
                        ref_id=int(compra_id))
        cur.execute("UPDATE compras SET estado='anulada', anulada_en=? WHERE id=?", (now_local_str(), int(compra_id)))
        con.commit()
    return detalle_compra(compra_id, user_id=uid)


def list_compras(user_id: Optional[int] = None, limit: int = 200) -> List[Dict[str, Any]]:
    session.exigir_admin_de(user_id)
    with get_conn() as con:
        rows = con.execute("""
            SELECT c.id, c.creado_en, pr.nombre, c.documento, c.total, c.estado, c.anulada_en, u.nombre
            FROM compras c LEFT JOIN proveedores pr ON pr.id = c.proveedor_id
            LEFT JOIN users u ON u.id = c.user_id
            ORDER BY c.id DESC LIMIT ?
        """, (int(limit),)).fetchall()
    return [{"id": r[0], "fecha": r[1], "proveedor": r[2], "documento": r[3], "total": r[4], "estado": r[5],
             "anulada_en": r[6], "usuario": r[7]} for r in rows]


def detalle_compra(compra_id: int, user_id: Optional[int] = None) -> Dict[str, Any]:
    session.exigir_admin_de(user_id)
    with get_conn() as con:
        r = con.execute("""
            SELECT c.id, c.creado_en, pr.nombre, c.documento, c.total, c.estado, c.anulada_en, u.nombre
            FROM compras c LEFT JOIN proveedores pr ON pr.id = c.proveedor_id
            LEFT JOIN users u ON u.id = c.user_id WHERE c.id=?
        """, (int(compra_id),)).fetchone()
        if not r:
            raise ValueError("La compra no existe.")
        items = con.execute("""
            SELECT ci.product_id, p.name, ci.qty, ci.costo_unitario, ci.line_total, ci.sale_mode
            FROM compra_items ci JOIN products p ON p.id = ci.product_id WHERE ci.compra_id=? ORDER BY ci.id
        """, (int(compra_id),)).fetchall()
    return {"id": r[0], "fecha": r[1], "proveedor": r[2], "documento": r[3], "total": r[4], "estado": r[5],
            "anulada_en": r[6], "usuario": r[7],
            "items": [{"product_id": i[0], "product_name": i[1], "qty": i[2], "costo_unitario": i[3],
                       "line_total": i[4], "sale_mode": i[5]} for i in items]}


# ---------- ajustes, mermas y kardex ----------
def _ajustar(product_id, delta: int, tipo: str, motivo, user_id) -> Dict[str, Any]:
    exigir_escritura()
    uid = session.exigir_admin_de(user_id)["id"]
    exigir_inventario()
    motivo = str(motivo or "").strip()
    if not motivo:
        raise ValueError("El motivo es obligatorio.")
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        p = _sin_pack(_producto(cur, product_id))
        if not p["lleva_inventario"]:
            raise ValueError(f"«{p['name']}» no lleva inventario: enciéndelo en su ficha "
                             "antes de ajustar o registrar mermas.")
        if tipo == "merma" and p["stock"] + delta < 0:
            raise ValueError(f"La merma dejaría el stock negativo: de «{p['name']}» hay "
                             f"{fmt_qty(p['stock'], p['sale_mode'])}.")
        saldo = mover_stock(cur, p["id"], delta, tipo, uid, motivo=motivo)
        con.commit()
    return {"product_id": p["id"], "stock": saldo}


def ajustar_stock(product_id: int, delta, motivo, user_id: Optional[int] = None) -> Dict[str, Any]:
    """Ajuste positivo o negativo (conteo fisico, correccion). Motivo obligatorio."""
    delta = _entero(delta, "El ajuste", -10**12)
    if delta == 0:
        raise ValueError("El ajuste debe ser distinto de 0.")
    return _ajustar(product_id, delta, "ajuste", motivo, user_id)


def registrar_merma(product_id: int, qty, motivo, user_id: Optional[int] = None) -> Dict[str, Any]:
    """Merma (rotura, vencido): siempre resta y nunca deja el stock negativo."""
    qty = _entero(qty, "La merma", 1)
    return _ajustar(product_id, -qty, "merma", motivo, user_id)


def kardex(product_id: int, user_id: Optional[int] = None) -> Dict[str, Any]:
    """Producto y sus movimientos en orden (el ultimo saldo es el stock)."""
    session.exigir_admin_de(user_id)
    exigir_inventario()  # Fase AN: apagado no se consulta, pero el historial queda guardado
    with get_conn() as con:
        p = con.execute("SELECT id, name, stock, sale_mode, COALESCE(lleva_inventario, 1) "
                        "FROM products WHERE id=?", (int(product_id),)).fetchone()
        if not p:
            raise ValueError("El producto no existe.")
        if not p[4]:
            raise ValueError(f"«{p[1]}» no lleva inventario: no tiene kardex. "
                             "Enciéndelo en su ficha para verlo.")
        rows = con.execute("""
            SELECT m.id, m.creado_en, m.tipo, m.qty, m.saldo, m.costo_unitario, u.nombre, m.motivo, m.ref_tipo, m.ref_id
            FROM movimientos_stock m LEFT JOIN users u ON u.id = m.user_id
            WHERE m.product_id=? ORDER BY m.id
        """, (int(product_id),)).fetchall()
    return {"producto": {"id": p[0], "name": p[1], "stock": p[2], "sale_mode": p[3]},
            "movimientos": [{"id": r[0], "fecha": r[1], "tipo": r[2], "qty": r[3], "saldo": r[4],
                             "costo_unitario": r[5], "usuario": r[6], "motivo": r[7], "ref_tipo": r[8],
                             "ref_id": r[9]} for r in rows]}
