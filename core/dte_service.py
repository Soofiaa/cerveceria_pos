"""Mi POS - Preparacion interna para boleta electronica (Fase S).

Sin proveedor real: la "emision" es una simulacion sin valor tributario,
que deja el sistema listo para conectar un proveedor mas adelante.
"""

from typing import Any, Dict, List, Optional, Tuple
from core import config as core_config
from core import db_manager
from core import licencia
from core.time_utils import now_local_str


class EmisorError(Exception):
    """El emisor (simulado o real) no pudo procesar el documento."""


def calcular_desglose(total: int) -> Tuple[int, int, int]:
    """Desglosa un precio que YA incluye IVA al 19%.

    Devuelve (neto, iva, total). neto = round(total / 1.19), iva = total - neto.
    """
    total = int(total or 0)
    neto = round(total / 1.19)
    iva = total - neto
    return neto, iva, total


def _doc_to_dict(row) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    return {
        "id": row[0],
        "sale_id": row[1],
        "tipo_dte": row[2],
        "folio": row[3],
        "estado": row[4],
        "proveedor": row[5],
        "referencia": row[6],
        "neto": row[7],
        "iva": row[8],
        "total": row[9],
        "error": row[10],
        "created_at": row[11],
        "updated_at": row[12],
    }


def registrar_documento(sale_id: int) -> Optional[Dict[str, Any]]:
    """Registra un documento DTE para una venta en estado 'pendiente'.

    IDEMPOTENTE: si ya existe un documento para esa venta, lo devuelve sin
    duplicar (apoyado en el UNIQUE de sale_id).
    """
    licencia.exigir_escritura()
    with db_manager.get_conn() as con:
        cur = con.cursor()
        cur.execute("SELECT total FROM sales WHERE id=?", (sale_id,))
        r = cur.fetchone()
        if r is None:
            return None
        total = int(r[0] or 0)
        neto, iva, total = calcular_desglose(total)

        cur.execute("SELECT id FROM dte_documentos WHERE sale_id=?", (sale_id,))
        existe = cur.fetchone()
        if existe:
            return _doc_to_dict(cur.execute(
                "SELECT id, sale_id, tipo_dte, folio, estado, proveedor, referencia, "
                "neto, iva, total, error, created_at, updated_at "
                "FROM dte_documentos WHERE id=?", (existe[0],)
            ).fetchone())

        ahora = now_local_str()
        cur.execute("""
            INSERT INTO dte_documentos
              (sale_id, tipo_dte, folio, estado, proveedor, referencia,
               neto, iva, total, error, created_at, updated_at)
            VALUES (?, 39, NULL, 'pendiente', NULL, NULL, ?, ?, ?, NULL, ?, ?)
        """, (sale_id, neto, iva, total, ahora, ahora))
        con.commit()
        doc_id = cur.lastrowid
        cur.execute("""
            SELECT id, sale_id, tipo_dte, folio, estado, proveedor, referencia,
                   neto, iva, total, error, created_at, updated_at
            FROM dte_documentos WHERE id=?
        """, (doc_id,))
        return _doc_to_dict(cur.fetchone())


def documento_de_venta(sale_id: int) -> Optional[Dict[str, Any]]:
    """Devuelve el dict del documento de una venta, o None si no existe."""
    with db_manager.get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            SELECT id, sale_id, tipo_dte, folio, estado, proveedor, referencia,
                   neto, iva, total, error, created_at, updated_at
            FROM dte_documentos WHERE sale_id=?
        """, (sale_id,))
        return _doc_to_dict(cur.fetchone())


class EmisorSimulado:
    """Emisor sin valor tributario: nunca asigna folio.

    emitir(documento) devuelve siempre {"folio": None,
    "referencia": f"SIM-{sale_id}"}.
    """

    def emitir(self, documento: Dict[str, Any]) -> Dict[str, Any]:
        sale_id = documento.get("sale_id")
        return {"folio": None, "referencia": f"SIM-{sale_id}"}


def procesar_documento(
    doc_id: int, emisor: Optional[Any] = None
) -> Optional[Dict[str, Any]]:
    """Procesa un documento con el emisor (por defecto EmisorSimulado).

    Si el emisor responde, el documento pasa a 'simulada' con
    proveedor='simulacion' y la referencia devuelta. Si lanza EmisorError,
    pasa a 'error' con el mensaje guardado. Nunca propaga la excepcion.
    """
    licencia.exigir_escritura()
    if emisor is None:
        emisor = EmisorSimulado()

    with db_manager.get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            SELECT id, sale_id, tipo_dte, folio, estado, proveedor, referencia,
                   neto, iva, total, error, created_at, updated_at
            FROM dte_documentos WHERE id=?
        """, (doc_id,))
        row = cur.fetchone()
        if row is None:
            return None
        doc = _doc_to_dict(row)

        try:
            resp = emisor.emitir(doc)
            folio = resp.get("folio")
            referencia = resp.get("referencia")
            ahora = now_local_str()
            cur.execute("""
                UPDATE dte_documentos
                   SET estado='simulada', proveedor='simulacion', folio=?,
                       referencia=?, updated_at=?
                 WHERE id=?
            """, (folio, referencia, ahora, doc_id))
            con.commit()
            cur.execute("""
                SELECT id, sale_id, tipo_dte, folio, estado, proveedor, referencia,
                       neto, iva, total, error, created_at, updated_at
                FROM dte_documentos WHERE id=?
            """, (doc_id,))
            return _doc_to_dict(cur.fetchone())
        except EmisorError as exc:
            ahora = now_local_str()
            cur.execute("""
                UPDATE dte_documentos
                   SET estado='error', error=?, updated_at=?
                 WHERE id=?
            """, (str(exc), ahora, doc_id))
            con.commit()
            cur.execute("""
                SELECT id, sale_id, tipo_dte, folio, estado, proveedor, referencia,
                       neto, iva, total, error, created_at, updated_at
                FROM dte_documentos WHERE id=?
            """, (doc_id,))
            return _doc_to_dict(cur.fetchone())


def procesar_pendientes(emisor: Optional[Any] = None) -> List[Dict[str, Any]]:
    """Procesa todos los documentos en 'pendiente' o 'error' (cola de reintentos)."""
    licencia.exigir_escritura()
    with db_manager.get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            SELECT id FROM dte_documentos
            WHERE estado IN ('pendiente', 'error')
            ORDER BY id ASC
        """)
        ids = [r[0] for r in cur.fetchall()]
    return [procesar_documento(doc_id, emisor) for doc_id in ids]


def tras_cobro(sale_id: int, emisor: Optional[Any] = None) -> None:
    """Gancho post-cobro (LocalBackend y ruta de cobro de la API). Nunca lanza."""
    if licencia.solo_lectura():  # no-op: el cobro ya lo bloquea sales_service
        return
    try:
        if not core_config.load_config().get("dte_enabled"):
            return
        doc = registrar_documento(sale_id)
        if doc:
            procesar_documento(doc["id"], emisor)
    except Exception:  # el DTE jamas bloquea la caja: el doc queda 'pendiente' o 'error'
        pass


def tras_anulacion(sale_id: int) -> None:
    """Gancho post-anulacion. Nunca lanza."""
    if licencia.solo_lectura():  # no-op: la anulacion ya la bloquea sales_service
        return
    try:
        anular_documento(sale_id)
    except Exception:
        pass


def anular_documento(sale_id: int) -> None:
    """Si la venta tiene documento en 'pendiente' o 'simulada', lo pasa a 'anulada'.

    Si no tiene documento, no hace nada.
    """
    licencia.exigir_escritura()
    with db_manager.get_conn() as con:
        cur = con.cursor()
        cur.execute("""
            SELECT id, estado FROM dte_documentos WHERE sale_id=?
        """, (sale_id,))
        row = cur.fetchone()
        if row is None:
            return
        doc_id, estado = row[0], row[1]
        if estado not in ("pendiente", "simulada"):
            return
        ahora = now_local_str()
        cur.execute("""
            UPDATE dte_documentos
               SET estado='anulada', updated_at=?
             WHERE id=?
        """, (ahora, doc_id))
        con.commit()
