"""Fase AU: etiquetas de precio y código de barras.

Este módulo es el núcleo compartido por la Caja 1 y la API:
- valida qué productos pueden llevar etiqueta (activos, nunca el común),
- arma los datos de cada etiqueta (precio como se cobra, depósito de
  envase si lleva, código de barras si tiene),
- asigna códigos internos MP000123 a productos sin código, en una sola
  transacción: si algo falla no se asigna nada a medias,
- codifica Code128 (subconjunto B) como anchos de barras para dibujarlo
  como vectores en el PDF, sin dependencias nuevas.

El PDF en sí vive en flet_app/etiquetas_pdf.py (fpdf2 es dependencia de
la app Flet, no del núcleo). En una caja cliente los datos y la
asignación van por la API de la Caja 1 y el PDF se genera localmente
con esos datos; nunca se toca una base local de la caja cliente.
"""

from core import config as core_config
from core import product_service as ps
from core import session
from core.db_manager import get_conn
from core.licencia import exigir_escritura
from core.utils_format import fmt_money
from core.venta_peso import PESO

PRODUCTO_COMUN = "Producto común"

# Plantillas fijas: nada de editor. A4 adhesivo 3x7 y dos rollos térmicos.
PLANTILLAS = {
    "a4_3x7": {
        "nombre": "Hoja A4 · 21 etiquetas (3 × 7)",
        "pagina_ancho": 210.0,
        "pagina_alto": 297.0,
        "columnas": 3,
        "filas": 7,
    },
    "rollo_50x30": {
        "nombre": "Rollo 50 × 30 mm",
        "pagina_ancho": 50.0,
        "pagina_alto": 30.0,
        "columnas": 1,
        "filas": 1,
    },
    "rollo_58x40": {
        "nombre": "Rollo 58 × 40 mm",
        "pagina_ancho": 58.0,
        "pagina_alto": 40.0,
        "columnas": 1,
        "filas": 1,
    },
}
PLANTILLA_DEFECTO = "a4_3x7"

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
    return (nombre or "").strip().lower() == PRODUCTO_COMUN.lower()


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
        "es_pack": bool(p.get("es_pack")),
        "sale_mode": modo,
    }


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
                "SELECT name, barcode, is_active FROM products WHERE id=?", (pid,)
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
        for pid, (_nombre, barcode, _activo) in filas.items():
            actual = (barcode or "").strip()
            if actual:
                codigos[pid] = actual
                continue
            nuevo = codigo_interno(pid)
            choque = cur.execute(
                "SELECT name FROM products WHERE barcode=? AND is_active=1 AND id<>?",
                (nuevo, pid),
            ).fetchone()
            if choque:
                raise ValueError(
                    f"El código interno {nuevo} ya lo usa «{choque[0]}». "
                    "No se asignó ningún código."
                )
            codigos[pid] = nuevo
        for pid, (_nombre, barcode, _activo) in filas.items():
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


# ---------- Code128 subconjunto B ----------
# Anchos (barra, espacio, barra, espacio, barra, espacio) de cada valor
# 0..105; el 106 es el stop (7 anchos). Tabla estándar de Code128.
_PATRONES = (
    "212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 "
    "221312 231212 112232 122132 122231 113222 123122 123221 223211 221132 "
    "221231 213212 223112 312131 311222 321122 321221 312212 322112 322211 "
    "212123 212321 232121 111323 131123 131321 112313 132113 132311 211313 "
    "231113 231311 112133 112331 132131 113123 113321 133121 313121 211331 "
    "231131 213113 213311 213131 311123 311321 331121 312113 312311 332111 "
    "314111 221411 431111 111224 111422 121124 121421 141122 141221 112214 "
    "112412 122114 122411 142112 142211 241211 221114 413111 241112 134111 "
    "111242 121142 121241 114212 124112 124211 411212 421112 421211 212141 "
    "214121 412121 111143 111341 131141 114113 114311 411113 411311 113141 "
    "114131 311141 411131 211412 211214 211232 2331112"
).split()

_INICIO_B = 104
_STOP = 106


def code128_valores(codigo):
    """Valores Code128 B de un código: [inicio, datos..., checksum, stop].

    Solo ASCII imprimible (32..126), que cubre códigos de fábrica e
    internos. Otro carácter es error claro, no una barra inventada.
    """
    texto = str(codigo or "")
    if not texto:
        raise ValueError("El código de barras está vacío.")
    valores = []
    for ch in texto:
        if not 32 <= ord(ch) <= 126:
            raise ValueError(
                f"El código «{texto}» tiene caracteres que no se pueden "
                "imprimir como código de barras."
            )
        valores.append(ord(ch) - 32)
    checksum = (_INICIO_B + sum((i + 1) * v for i, v in enumerate(valores))) % 103
    return [_INICIO_B] + valores + [checksum, _STOP]


def code128_anchos(codigo):
    """Anchos alternados barra/espacio (en módulos) de todo el símbolo,
    sin zonas de silencio: quien dibuja deja el margen a cada lado."""
    anchos = []
    for valor in code128_valores(codigo):
        anchos.extend(int(d) for d in _PATRONES[valor])
    return anchos
