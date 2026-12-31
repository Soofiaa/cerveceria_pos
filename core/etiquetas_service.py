"""Etiquetas de precio: qué productos la llevan, sus datos y las medidas de cada hoja o rollo.

Núcleo compartido por la Caja 1 y la API:
- valida qué productos pueden llevar etiqueta (activos, nunca el común),
- arma los datos de cada etiqueta (precio como se cobra, depósito de envase si lleva),
- asigna códigos internos MP000123: la pantalla de etiquetas ya no los pide ni los imprime; queda para
  una caja adicional con versión anterior.

El dibujo está en flet_app/etiquetas_diseno.py. En una caja cliente los datos van por la API de la Caja 1;
nunca se toca una base local de la caja cliente.
"""

from core import config as core_config
from core import product_service as ps
from core import session
from core.db_manager import get_conn
from core.licencia import exigir_escritura
from core.utils_format import fmt_money, parse_money
from core.venta_peso import PESO

PRODUCTO_COMUN = "Producto común"

# Medidas en mm. Carta = «Letter» de Windows (8,5 × 11 pulgadas). Oficio = «Folio» (8,5 × 13 pulgadas), que es el
# oficio chileno; varias impresoras llaman «Oficio» al Legal (8,5 × 14): ahi solo sobra papel abajo.
# El margen es lo que una impresora comun no alcanza a imprimir (Canon G3000: 6,4 mm a los lados en carta).
_CARTA, _OFICIO, _A4 = (215.9, 279.4), (215.9, 330.2), (210.0, 297.0)


def _hoja(corto, medida, filas, margen):
    # 0.2.21 (Sofia): en hoja oficio salían de 6,8 × 4,5 cm y las encontró
    # muy grandes; pidió 1 cm menos de ancho y alto máximo 3,4 cm: etiqueta
    # fija de 5,8 × 3,4 cm, centrada en la hoja. El rollo no se toca.
    return {"tipo": "hoja", "corto": corto,
            "nombre": f"{corto} · {round(medida[0])} × {round(medida[1])} mm",
            "pagina_ancho": medida[0], "pagina_alto": medida[1], "columnas": 3, "filas": filas,
            "margen": margen, "etiqueta": (58.0, 34.0)}


def _rollo(ancho, alto):
    return {"tipo": "rollo", "corto": "Rollo", "nombre": f"Rollo {ancho} × {alto} mm", "pagina_ancho": float(ancho),
            "pagina_alto": float(alto), "columnas": 1, "filas": 1, "margen": (0.8, 0.8)}


PLANTILLAS = {
    "carta": _hoja("Carta", _CARTA, 7, (6.5, 6.0)),
    "oficio": _hoja("Oficio", _OFICIO, 9, (6.5, 6.0)),
    "a4": _hoja("A4", _A4, 8, (5.0, 5.5)),
    "rollo_50x30": _rollo(50, 30),
    "rollo_58x40": _rollo(58, 40),
}
PLANTILLA_DEFECTO = "carta"

# 0.2.21 (Sofia): en hoja se elige el alto de la etiqueta (ancho fijo
# 5,8 cm). 2,3 cm calza en el porta precios del congelador (~2,5 cm) y
# 3,4 cm es el alto máximo que pidió. En rollo no aplica.
TAMANOS_HOJA = {
    "alto_23": {"nombre": "Congelador · 2,3 cm de alto", "etiqueta": (58.0, 23.0)},
    "alto_25": {"nombre": "2,5 cm de alto", "etiqueta": (58.0, 25.0)},
    "alto_30": {"nombre": "3,0 cm de alto", "etiqueta": (58.0, 30.0)},
    "alto_34": {"nombre": "3,4 cm de alto", "etiqueta": (58.0, 34.0)},
}
TAMANO_DEFECTO = "alto_34"


def tamano_valido(clave):
    return clave if clave in TAMANOS_HOJA else TAMANO_DEFECTO


# 0.2.22 (Sofia): el alto lo escribe la usuaria en cm, no solo de la lista.
# Los atajos de TAMANOS_HOJA quedan como valores sugeridos.
ALTO_MIN_CM, ALTO_MAX_CM = 1.5, 6.0
ANCHO_ETIQUETA_MM = 58.0


def parse_alto_etiqueta(texto):
    """Alto escrito en cm (coma o punto decimal) -> mm. ValueError claro."""
    limpio = str(texto or "").strip().replace(",", ".")
    try:
        cm = float(limpio)
    except ValueError:
        cm = None
    if cm is None or not (ALTO_MIN_CM <= cm <= ALTO_MAX_CM):
        raise ValueError(
            "Escribe el alto de la etiqueta entre 1,5 y 6,0 cm, por ejemplo 2,8.")
    return round(cm * 10, 1)


def alto_mm_de(tamano):
    """Alto en mm desde un atajo («alto_23»), un número en mm o texto en cm."""
    if isinstance(tamano, (int, float)) and not isinstance(tamano, bool):
        mm = float(tamano)
        if not (ALTO_MIN_CM * 10 <= mm <= ALTO_MAX_CM * 10):
            raise ValueError(
                "Escribe el alto de la etiqueta entre 1,5 y 6,0 cm, por ejemplo 2,8.")
        return mm
    if tamano in TAMANOS_HOJA:
        return TAMANOS_HOJA[tamano]["etiqueta"][1]
    if tamano in (None, "", "normal"):
        return TAMANOS_HOJA[TAMANO_DEFECTO]["etiqueta"][1]
    return parse_alto_etiqueta(tamano)

MAX_COPIAS_POR_PRODUCTO = 100
MAX_ETIQUETAS_TOTAL = 1000
MAX_PRODUCTOS = 500


def plantilla_valida(clave):
    return clave if clave in PLANTILLAS else PLANTILLA_DEFECTO


def codigo_interno(product_id):
    """Código interno de un producto sin código de fábrica: MP + id con ceros.

    No es un EAN inventado: no choca con códigos de fabricante ni con los
    de balanza, y el POS ya busca por código exacto, así que se vende igual.
    """
    return f"MP{int(product_id):06d}"


def _ids_validos(ids):
    if not isinstance(ids, (list, tuple)) or not ids:
        raise ValueError("Elige al menos un producto para etiquetar.")
    if len(ids) > MAX_PRODUCTOS:
        raise ValueError(f"Demasiados productos de una vez (máximo {MAX_PRODUCTOS}).")
    out = []
    for pid in ids:
        if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
            raise ValueError("La lista de productos no es válida.")
        if pid not in out:
            out.append(pid)
    return out


def _es_comun(nombre):
    # Sin tildes ni mayúsculas: «Producto comun» también es el común y no
    # debe colarse en etiquetas (Sofia lo vio con precio $10.000).
    from core.db_manager import sin_tildes
    return sin_tildes((nombre or "").strip()) == sin_tildes(PRODUCTO_COMUN)


def es_producto_comun(nombre):
    """El producto común (con o sin tilde) nunca lleva etiqueta."""
    return _es_comun(nombre)


def _etiqueta_de(p):
    """Datos de una etiqueta desde el dict completo del producto."""
    modo = p.get("sale_mode") or "unidad"
    precio = fmt_money(p.get("sale_price"))
    if modo == PESO:
        precio = f"{precio} / kilo"
    deposito = None
    if core_config.envases_enabled() and p.get("envase_tipo_id") and int(p.get("envase_deposito") or 0) > 0:
        total = int(p["envase_deposito"]) * int(p.get("envase_cantidad") or 1)
        deposito = f"+ depósito {fmt_money(total)}"
    return {
        "id": p["id"],
        "nombre": p["name"],
        "precio": precio,
        "deposito": deposito,
        "barcode": (p.get("barcode") or "").strip() or None,
        "codigo_corto": (p.get("codigo_corto") or "").strip().upper() or None,
        "es_pack": bool(p.get("es_pack")),
        "sale_mode": modo,
    }


MAX_NOMBRE_MANUAL = 120


def etiqueta_manual(nombre, precio):
    """0.2.20: etiqueta escrita a mano, sin producto en el catálogo.

    Mismo dict que una etiqueta de producto (id/barcode/deposito en None),
    para imprimir con el mismo formato y tamaños. No crea ni modifica nada.
    """
    nombre = " ".join(str(nombre or "").split())
    if not nombre:
        raise ValueError("Escribe el nombre de la etiqueta manual.")
    if len(nombre) > MAX_NOMBRE_MANUAL:
        raise ValueError(f"El nombre de la etiqueta manual es muy largo (máximo {MAX_NOMBRE_MANUAL} letras).")
    monto = precio if isinstance(precio, int) and not isinstance(precio, bool) else parse_money(precio)
    if monto is None or monto <= 0:
        raise ValueError("Escribe el precio de la etiqueta manual, por ejemplo 2500.")
    return {"id": None, "nombre": nombre, "precio": fmt_money(monto), "deposito": None,
            "barcode": None, "codigo_corto": None, "es_pack": False, "sale_mode": "unidad", "manual": True}


def datos_etiquetas(ids, user_id=None):
    """Etiquetas de los productos elegidos, con datos frescos de la base.

    Solo admin (generar etiquetas es tarea de administración, igual que
    crear productos). En solo lectura sí se puede: no escribe nada.
    """
    session.exigir_admin_de(user_id)
    etiquetas = []
    for pid in _ids_validos(ids):
        p = ps.get_product(pid)
        if p is None:
            raise ValueError("Uno de los productos elegidos ya no existe.")
        if not p.get("is_active"):
            raise ValueError(f"«{p['name']}» está inactivo y no lleva etiqueta.")
        if _es_comun(p["name"]):
            raise ValueError("El producto común no lleva etiqueta.")
        etiquetas.append(_etiqueta_de(p))
    return etiquetas


def asignar_codigos_internos(ids, user_id=None):
    """Asigna el código interno a los elegidos que no tienen código.

    Idempotente: quien ya tiene código (de fábrica o interno) lo conserva
    y se devuelve tal cual. Si el código interno de uno ya lo usa otro
    producto activo, error claro y no se asigna nada (una transacción).
    Devuelve {id: código} con el código final de cada elegido.
    """
    exigir_escritura()
    session.exigir_admin_de(user_id)
    ids = _ids_validos(ids)
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        filas = {}
        for pid in ids:
            r = cur.execute(
                "SELECT name, barcode, is_active, codigo_corto FROM products WHERE id=?", (pid,)
            ).fetchone()
            if r is None:
                raise ValueError("Uno de los productos elegidos ya no existe.")
            if not r[2]:
                raise ValueError(f"«{r[0]}» está inactivo y no lleva etiqueta.")
            if _es_comun(r[0]):
                raise ValueError("El producto común no lleva etiqueta.")
            filas[pid] = r
        # Primero se valida todo; recién después se escribe.
        codigos = {}
        for pid, (_nombre, barcode, _activo, _corto) in filas.items():
            actual = (barcode or "").strip()
            if actual:
                codigos[pid] = actual
                continue
            nuevo = codigo_interno(pid)
            choque = cur.execute(
                "SELECT name FROM products WHERE (barcode=? COLLATE NOCASE OR codigo_corto=? COLLATE NOCASE) "
                "AND is_active=1 AND id<>?",
                (nuevo, nuevo, pid),
            ).fetchone()
            if choque:
                raise ValueError(
                    f"El código interno {nuevo} ya lo usa «{choque[0]}». "
                    "No se asignó ningún código."
                )
            codigos[pid] = nuevo
        for pid, (_nombre, barcode, _activo, _corto) in filas.items():
            if not (barcode or "").strip():
                cur.execute(
                    "UPDATE products SET barcode=? WHERE id=?", (codigos[pid], pid)
                )
        con.commit()
    return codigos


def validar_copias(copias):
    """Copias de un producto: entero entre 1 y el tope, con mensaje claro."""
    if isinstance(copias, bool) or not isinstance(copias, int):
        raise ValueError("Las copias deben ser un número entero.")
    if copias < 1:
        raise ValueError("Las copias deben ser al menos 1.")
    if copias > MAX_COPIAS_POR_PRODUCTO:
        raise ValueError(
            f"Demasiadas copias de un producto (máximo {MAX_COPIAS_POR_PRODUCTO})."
        )
    return copias


def expandir_etiquetas(etiquetas, copias_por_id):
    """Repite cada etiqueta según sus copias, en el orden elegido."""
    out = []
    for et in etiquetas:
        copias = validar_copias(
            copias_por_id.get(et["id"], copias_por_id.get(str(et["id"]), 1))
        )
        out.extend([et] * copias)
    if not out:
        raise ValueError("Elige al menos un producto para etiquetar.")
    if len(out) > MAX_ETIQUETAS_TOTAL:
        raise ValueError(
            f"Demasiadas etiquetas de una vez (máximo {MAX_ETIQUETAS_TOTAL})."
        )
    return out
