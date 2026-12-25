"""Mi POS - Boleta electronica (Fase S: preparacion; Fase AA: OpenFactura).

Cada venta puede tener una boleta (DTE 39) y, si se anula despues de emitida,
una nota de credito (DTE 61). Los documentos viven en dte_documentos y pasan
por una cola: 'pendiente' o 'error' se (re)intentan; 'emitida', 'simulada' y
'anulada' son finales. Cada documento tiene su Idempotency-Key fija: reintentar
nunca duplica el folio en el proveedor.

El DTE jamas bloquea la caja: si la red o el proveedor fallan, la venta queda
cobrada igual y el documento queda en la cola con su error.
"""

import json
import uuid
from typing import Any, Dict, List, Optional, Tuple

from core import config as core_config
from core import db_manager
from core import licencia, registro_errores
from core.time_utils import now_local_str
from core.venta_peso import line_total

OPENFACTURA_URLS = {
    "sandbox": "https://dev-api.haulmer.com",
    "produccion": "https://api.haulmer.com",
}
RUT_RECEPTOR_GENERICO = "66666666-6"  # consumidor final (66.666.666-6)
TIMEOUT = (3, 8)  # s (conexion, lectura): el cobro no puede quedar colgado

_COLS = ("id, sale_id, tipo_dte, folio, estado, proveedor, referencia, neto, iva, total, error, "
         "created_at, updated_at, idempotency_key, respuesta, ref_doc_id")


class EmisorError(Exception):
    """El emisor (simulado o real) no pudo procesar el documento."""


class SinRedError(EmisorError):
    """No se llego al proveedor: se corta la cola (los demas tambien fallarian)."""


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
    keys = [k.strip() for k in _COLS.split(",")]
    return dict(zip(keys, row))


def _get_doc(cur, doc_id):
    return _doc_to_dict(cur.execute(f"SELECT {_COLS} FROM dte_documentos WHERE id=?", (doc_id,)).fetchone())


def _nueva_clave():
    return f"mipos-{uuid.uuid4().hex}"


def registrar_documento(sale_id: int) -> Optional[Dict[str, Any]]:
    """Registra la boleta (39) de una venta en estado 'pendiente'.

    IDEMPOTENTE: si la venta ya tiene boleta, la devuelve sin duplicar.
    """
    licencia.exigir_escritura()
    with db_manager.get_conn() as con:
        cur = con.cursor()
        # Fase AJ: la boleta va por el monto de las lineas; el redondeo del efectivo es del pago,
        # no tiene campo propio en el detalle y no se inventa uno.
        # Fase AS: el deposito de envases tampoco va (queda fuera de las lineas de producto).
        # shortcut: tratamiento tributario del deposito sin confirmar; confirmarlo con OpenFactura/SII antes de produccion.
        # La propina no es venta: tampoco va en la boleta.
        r = cur.execute("SELECT total - propina - COALESCE(redondeo, 0) - COALESCE(deposito_envases, 0) "
                        "+ COALESCE(devolucion_envases, 0) FROM sales WHERE id=?", (sale_id,)).fetchone()
        if r is None:
            return None
        existe = cur.execute("SELECT id FROM dte_documentos WHERE sale_id=? AND tipo_dte=39",
                             (sale_id,)).fetchone()
        if existe:
            return _get_doc(cur, existe[0])
        neto, iva, total = calcular_desglose(r[0])
        ahora = now_local_str()
        cur.execute("""
            INSERT INTO dte_documentos
              (sale_id, tipo_dte, estado, neto, iva, total, created_at, updated_at, idempotency_key)
            VALUES (?, 39, 'pendiente', ?, ?, ?, ?, ?, ?)
        """, (sale_id, neto, iva, total, ahora, ahora, _nueva_clave()))
        con.commit()
        return _get_doc(cur, cur.lastrowid)


def documento_de_venta(sale_id: int, tipo_dte: int = 39) -> Optional[Dict[str, Any]]:
    """Documento de una venta (por defecto la boleta 39), o None."""
    with db_manager.get_conn() as con:
        return _doc_to_dict(con.execute(
            f"SELECT {_COLS} FROM dte_documentos WHERE sale_id=? AND tipo_dte=? ORDER BY id", (sale_id, tipo_dte)
        ).fetchone())


# ---------- Emisores ----------
class EmisorSimulado:
    """Emisor sin valor tributario: nunca asigna folio."""

    proveedor = "simulacion"

    def emitir(self, documento: Dict[str, Any]) -> Dict[str, Any]:
        return {"folio": None, "referencia": f"SIM-{documento.get('sale_id')}"}


def _rut(valor):
    """'76.123.456-7' -> '76123456-7' (formato que pide el SII)."""
    return str(valor or "").replace(".", "").replace(" ", "").upper()


def cantidad_kilos(gramos: int):
    """Gramos enteros -> kilos con 3 decimales para QtyItem (350 -> 0.35, 1500 -> 1.5).

    El formato DTE del SII define QtyItem como decimal (hasta 6 decimales). La
    cantidad se guarda siempre en gramos enteros; este numero solo existe en el
    JSON que se envia. gramos/1000 tiene a lo mas 3 decimales y json lo escribe
    con su representacion decimal mas corta (0.35, nunca 0.35000000000000003).
    Un kilo exacto sale como entero (2000 -> 2).
    """
    g = int(gramos)
    return g // 1000 if g % 1000 == 0 else g / 1000


def linea_detalle(n, nombre, qty, precio, monto, sale_mode="unidad", descuento=0) -> Dict[str, Any]:
    """Una linea del Detalle del DTE.

    Fase AE: una linea por peso va en kilos (QtyItem decimal, 3 decimales), con
    UnmdItem "KG" y PrcItem por kilo. MontoItem es el total ya cobrado, que
    coincide con el redondeo comercial de QtyItem * PrcItem.
    """
    linea = {"NroLinDet": n, "NmbItem": str(nombre)[:80]}
    if sale_mode == "peso":
        linea["QtyItem"] = cantidad_kilos(qty)
        linea["UnmdItem"] = "KG"
    else:
        linea["QtyItem"] = int(qty)
    linea["PrcItem"] = int(precio)
    # Fase AH: el descuento al total va prorrateado por linea; MontoItem es el neto cobrado.
    if int(descuento) > 0:
        linea["DescuentoMonto"] = int(descuento)
    linea["MontoItem"] = int(monto)
    return linea


def armar_dte(doc: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """JSON del DTE para OpenFactura desde la venta y la configuracion.

    Precios con IVA incluido en el detalle (boleta: MntBruto); totales con el
    IVA separado. Folio 0: el proveedor asigna el folio.
    """
    faltan = [n for n, k in (("RUT", "rut"), ("giro", "dte_giro"), ("comuna", "dte_comuna"),
                             ("dirección", "address")) if not str(cfg.get(k) or "").strip()]
    if faltan:
        raise EmisorError("Faltan datos del negocio para la boleta: " + ", ".join(faltan) + ".")
    with db_manager.get_conn() as con:
        fecha = con.execute("SELECT created_at FROM sales WHERE id=?", (doc["sale_id"],)).fetchone()[0]
        items = con.execute("""
            SELECT COALESCE(si.display_name, p.name), si.qty, si.unit_price,
                   si.line_total - COALESCE(si.descuento_linea, 0), si.sale_mode, COALESCE(si.descuento_linea, 0)
            FROM sale_items si JOIN products p ON p.id = si.product_id
            WHERE si.sale_id=? ORDER BY si.id
        """, (doc["sale_id"],)).fetchall()
        ref = _get_doc(con.cursor(), doc["ref_doc_id"]) if doc["ref_doc_id"] else None
        # Fase AF: una 61 ligada a una devolucion es parcial: solo las lineas y montos devueltos.
        devolucion = (con.execute("SELECT id FROM devoluciones WHERE dte_nota_61_id=?", (doc.get("id"),)).fetchone()
                      if int(doc["tipo_dte"]) == 61 else None)
        if devolucion:
            items = con.execute("""
                SELECT COALESCE(si.display_name, p.name), di.qty, si.unit_price, di.monto, si.sale_mode,
                       COALESCE(si.descuento_linea, 0)
                FROM devolucion_items di JOIN sale_items si ON si.id = di.sale_item_id
                JOIN products p ON p.id = si.product_id
                WHERE di.devolucion_id=? ORDER BY di.id
            """, (devolucion[0],)).fetchall()
            # Descuento de lo devuelto: su valor de lista menos el neto reembolsado.
            items = [(nombre, qty, precio, monto, modo,
                      max(0, line_total(qty, precio, modo) - monto) if desc else 0)
                     for nombre, qty, precio, monto, modo, desc in items]
    detalle = [linea_detalle(n, nombre, qty, precio, monto, modo, desc)
               for n, (nombre, qty, precio, monto, modo, desc) in enumerate(items, start=1)]
    totales = {"MntNeto": int(doc["neto"]), "IVA": int(doc["iva"]), "MntTotal": int(doc["total"])}
    nombre = str(cfg.get("business_name") or "").strip()
    emisor_base = {"RUTEmisor": _rut(cfg["rut"]), "DirOrigen": str(cfg["address"]).strip(),
                   "CmnaOrigen": str(cfg["dte_comuna"]).strip()}
    if str(cfg.get("dte_cdg_sii_sucur") or "").strip():
        emisor_base["CdgSIISucur"] = str(cfg["dte_cdg_sii_sucur"]).strip()

    if int(doc["tipo_dte"]) == 39:
        encabezado = {
            "IdDoc": {"TipoDTE": 39, "Folio": 0, "FchEmis": str(fecha)[:10], "IndServicio": 3},
            "Emisor": {**emisor_base, "RznSocEmisor": nombre, "GiroEmisor": str(cfg["dte_giro"]).strip()},
            "Receptor": {"RUTRecep": RUT_RECEPTOR_GENERICO},
            "Totales": totales,
        }
        return {"Encabezado": encabezado, "Detalle": detalle}

    # Nota de credito 61: anula la boleta original (CodRef 1) o corrige montos por una devolucion (CodRef 3).
    if not ref or ref.get("folio") is None:
        raise EmisorError("La boleta original aún no tiene folio.")
    emisor = {**emisor_base, "RznSoc": nombre, "GiroEmis": str(cfg["dte_giro"]).strip()}
    if str(cfg.get("dte_acteco") or "").strip():
        emisor["Acteco"] = str(cfg["dte_acteco"]).strip()
    encabezado = {
        "IdDoc": {"TipoDTE": 61, "Folio": 0, "FchEmis": now_local_str()[:10], "MntBruto": 1},
        "Emisor": emisor,
        "Receptor": {"RUTRecep": RUT_RECEPTOR_GENERICO, "RznSocRecep": "CONSUMIDOR FINAL",
                     "GiroRecep": "PARTICULAR", "DirRecep": "SIN DIRECCION",
                     "CmnaRecep": str(cfg["dte_comuna"]).strip()},
        "Totales": {**totales, "TasaIVA": "19"},
    }
    cod_ref, razon = ((3, f"Devolución parcial venta {doc['sale_id']}") if devolucion
                      else (1, f"Anula venta {doc['sale_id']}"))
    referencia = [{"NroLinRef": 1, "TpoDocRef": 39, "FolioRef": int(ref["folio"]), "FchRef": str(fecha)[:10],
                   "CodRef": cod_ref, "RazonRef": razon}]
    return {"Encabezado": encabezado, "Detalle": detalle, "Referencia": referencia}


class EmisorOpenFactura:
    """Emite en OpenFactura (Haulmer). `http` es requests (o un doble en los tests)."""

    proveedor = "openfactura"

    def __init__(self, cfg: Dict[str, Any], http=None):
        if http is None:
            import requests as http
        self.cfg, self.http = cfg, http
        self.base_url = OPENFACTURA_URLS.get(cfg.get("dte_ambiente"), OPENFACTURA_URLS["sandbox"])
        self.apikey = str(cfg.get("openfactura_apikey") or "").strip()

    def _call(self, method, path, **kw):
        try:
            r = getattr(self.http, method)(self.base_url + path, headers={**kw.pop("headers", {}),
                                                                         "apikey": self.apikey},
                                           timeout=TIMEOUT, **kw)
        except Exception as exc:  # sin red, DNS, timeout: el documento sigue en la cola
            raise SinRedError(f"Sin conexión con OpenFactura: {exc.__class__.__name__}.") from exc
        try:
            body = r.json()
        except ValueError:
            body = {}
        return r.status_code, body

    def emitir(self, documento: Dict[str, Any]) -> Dict[str, Any]:
        if not self.apikey:
            raise EmisorError("Falta la API key de OpenFactura en Configuración.")
        dte = armar_dte(documento, self.cfg)
        status, body = self._call("post", "/v2/dte/document", json={"response": ["FOLIO"], "dte": dte},
                                  headers={"Idempotency-Key": documento["idempotency_key"]})
        if status == 200 and body.get("FOLIO"):
            return {"folio": int(body["FOLIO"]), "referencia": body.get("TOKEN"), "respuesta": body}
        err = body.get("error") or {}
        if err.get("code") == "OF-06":
            # Ya emitido antes con esta clave (p. ej. se corto la red tras enviar): se recupera su folio.
            token = next((d.get("issue") for d in err.get("details") or [] if d.get("field") == "token"), None)
            if token:
                status2, doc = self._call("get", f"/v2/dte/document/{token}/json")
                folio = (((doc.get("json") or {}).get("Encabezado") or {}).get("IdDoc") or {}).get("Folio")
                if status2 == 200 and folio:
                    return {"folio": int(folio), "referencia": token, "respuesta": body}
        if status >= 500:
            raise SinRedError(f"OpenFactura no responde (error {status}).")
        raise EmisorError(f"OpenFactura rechazó el documento: {err.get('message') or body or status}")


def emisor_configurado(cfg: Optional[Dict[str, Any]] = None):
    """El emisor que eligio el local en Configuracion (por defecto, simulacion)."""
    cfg = cfg if cfg is not None else core_config.load_config()
    if cfg.get("dte_proveedor") == "openfactura":
        return EmisorOpenFactura(cfg)
    return EmisorSimulado()


# ---------- Cola ----------
def procesar_documento(doc_id: int, emisor: Optional[Any] = None) -> Optional[Dict[str, Any]]:
    """Intenta emitir un documento en cola. Nunca propaga EmisorError.

    Exito: 'emitida' (proveedor real, con folio) o 'simulada'. Falla: 'error' con
    el mensaje; queda en la cola. Un documento ya final no se vuelve a enviar.
    """
    licencia.exigir_escritura()
    if emisor is None:
        emisor = emisor_configurado()
    proveedor = getattr(emisor, "proveedor", "simulacion")
    with db_manager.get_conn() as con:
        cur = con.cursor()
        doc = _get_doc(cur, doc_id)
        if doc is None or doc["estado"] not in ("pendiente", "error"):
            return doc
        try:
            resp = emisor.emitir(doc)
        except SinRedError as exc:
            _marcar_error(cur, doc_id, exc, proveedor)
            con.commit()
            raise  # procesar_pendientes corta la cola; los ganchos lo atrapan
        except EmisorError as exc:
            _marcar_error(cur, doc_id, exc, proveedor)
            con.commit()
            return _get_doc(cur, doc_id)
        estado = "simulada" if proveedor == "simulacion" else "emitida"
        cur.execute("""
            UPDATE dte_documentos
               SET estado=?, proveedor=?, folio=?, referencia=?, respuesta=?, error=NULL, updated_at=?
             WHERE id=?
        """, (estado, proveedor, resp.get("folio"), resp.get("referencia"),
              json.dumps(resp.get("respuesta"), ensure_ascii=False) if resp.get("respuesta") else None,
              now_local_str(), doc_id))
        con.commit()
    # La venta se anulo mientras la boleta esperaba en la cola: ahora toca su nota de credito.
    if doc["tipo_dte"] == 39 and _venta_anulada(doc["sale_id"]):
        anular_documento(doc["sale_id"])
    # Devoluciones hechas mientras la boleta esperaba: ahora tocan sus notas parciales.
    if doc["tipo_dte"] == 39:
        encolar_notas_devolucion(doc["sale_id"])
    with db_manager.get_conn() as con:
        return _get_doc(con.cursor(), doc_id)


def _marcar_error(cur, doc_id, exc, proveedor):
    cur.execute("UPDATE dte_documentos SET estado='error', error=?, proveedor=COALESCE(proveedor, ?), "
                "updated_at=? WHERE id=?",
                (str(exc), None if proveedor == "simulacion" else proveedor, now_local_str(), doc_id))


def _venta_anulada(sale_id):
    with db_manager.get_conn() as con:
        r = con.execute("SELECT status FROM sales WHERE id=?", (sale_id,)).fetchone()
    return bool(r) and r[0] == "anulada"


def procesar_pendientes(emisor: Optional[Any] = None) -> List[Dict[str, Any]]:
    """Procesa la cola ('pendiente' y 'error', boletas antes que notas de credito).

    Si no hay red, corta en el primer documento: no se espera un timeout por cada uno.
    """
    licencia.exigir_escritura()
    out, vistos = [], set()
    while True:  # una boleta emitida puede encolar su nota de credito: se procesa en la misma pasada
        with db_manager.get_conn() as con:
            ids = [r[0] for r in con.execute(
                "SELECT id FROM dte_documentos WHERE estado IN ('pendiente', 'error') ORDER BY tipo_dte, id")
                if r[0] not in vistos]
        if not ids:
            return out
        if emisor is None:
            emisor = emisor_configurado()
        for doc_id in ids:
            vistos.add(doc_id)
            try:
                out.append(procesar_documento(doc_id, emisor))
            except SinRedError:
                return out


def procesar_cola() -> None:
    """Gancho al partir la app y tras cada cobro. Nunca lanza."""
    if licencia.solo_lectura():
        return
    try:
        procesar_pendientes()
    except Exception as exc:
        registro_errores.registrar("Boletas pendientes al abrir", exc)


def tras_cobro(sale_id: int, emisor: Optional[Any] = None) -> None:
    """Gancho post-cobro (LocalBackend y ruta de cobro de la API). Nunca lanza.

    Toda venta emite boleta, tambien la fiada: el producto se entrega al fiar.
    El abono de un fiado no es una venta y no emite nada.
    """
    if licencia.solo_lectura():  # no-op: el cobro ya lo bloquea sales_service
        return
    try:
        if core_config.load_config().get("dte_enabled"):
            registrar_documento(sale_id)
        procesar_pendientes(emisor)  # la venta nueva y lo que haya quedado pendiente
    except Exception as exc:  # el DTE jamas bloquea la caja: el doc queda 'pendiente' o 'error'
        registro_errores.registrar("Boleta tras el cobro", exc)


def tras_anulacion(sale_id: int, emisor: Optional[Any] = None) -> None:
    """Gancho post-anulacion: encola la nota de credito si corresponde y procesa la cola. Nunca lanza."""
    if licencia.solo_lectura():  # no-op: la anulacion ya la bloquea sales_service
        return
    try:
        anular_documento(sale_id)
        procesar_pendientes(emisor)
    except Exception as exc:
        registro_errores.registrar("Nota de crédito tras anular", exc)


def tras_devolucion(sale_id: int, emisor: Optional[Any] = None) -> None:
    """Gancho post-devolucion (LocalBackend y ruta de la API): encola las notas parciales
    que correspondan y procesa la cola. Nunca lanza."""
    if licencia.solo_lectura():  # no-op: la devolucion ya la bloquea sales_service
        return
    try:
        encolar_notas_devolucion(sale_id)
        procesar_pendientes(emisor)
    except Exception as exc:
        registro_errores.registrar("Nota de crédito tras devolver", exc)


def encolar_notas_devolucion(sale_id: int) -> List[Dict[str, Any]]:
    """Fase AF: una nota de credito 61 parcial (CodRef 3) por cada devolucion de la venta que
    aun no tiene la suya, solo si la boleta 39 esta 'emitida' (con folio).

    Boleta 'pendiente'/'error': no hace nada; procesar_documento la llama al emitirse.
    Boleta 'simulada' o sin boleta (DTE apagado): no hay nota. Idempotente: cada devolucion
    queda ligada a su nota por devoluciones.dte_nota_61_id.
    """
    licencia.exigir_escritura()
    notas = []
    with db_manager.get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")  # dos procesos no encolan dos notas para la misma devolucion
        boleta = _doc_to_dict(cur.execute(f"SELECT {_COLS} FROM dte_documentos WHERE sale_id=? AND tipo_dte=39",
                                          (sale_id,)).fetchone())
        if boleta is None or boleta["estado"] != "emitida":
            return notas
        devs = cur.execute("SELECT id, monto_total - propina - COALESCE(redondeo, 0) FROM devoluciones "
                           "WHERE sale_id=? AND dte_nota_61_id IS NULL "
                           "ORDER BY id", (sale_id,)).fetchall()
        for dev_id, monto in devs:
            neto, iva, total = calcular_desglose(monto)
            ahora = now_local_str()
            cur.execute("""
                INSERT INTO dte_documentos
                  (sale_id, tipo_dte, estado, neto, iva, total, created_at, updated_at, idempotency_key, ref_doc_id)
                VALUES (?, 61, 'pendiente', ?, ?, ?, ?, ?, ?, ?)
            """, (sale_id, neto, iva, total, ahora, ahora, _nueva_clave(), boleta["id"]))
            nota_id = cur.lastrowid
            cur.execute("UPDATE devoluciones SET dte_nota_61_id=? WHERE id=?", (nota_id, dev_id))
            notas.append(_get_doc(cur, nota_id))
        con.commit()
    return notas


def anular_documento(sale_id: int) -> Optional[Dict[str, Any]]:
    """Refleja la anulacion de una venta en su boleta.

    - 'simulada', o 'pendiente' nunca enviada: la boleta pasa a 'anulada'.
    - 'emitida': encola una nota de credito 61 que referencia su folio (una sola nota de
      anulacion; las notas parciales de devoluciones no cuentan como tal).
    - 'error', o pendiente ya enviada al proveedor: queda en la cola; al emitirse,
      procesar_documento encola su nota de credito.
    Devuelve la nota de credito si la hay.
    """
    licencia.exigir_escritura()
    with db_manager.get_conn() as con:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")  # leer si ya hay nota y crearla sin otro proceso entremedio
        row = cur.execute(f"SELECT {_COLS} FROM dte_documentos WHERE sale_id=? AND tipo_dte=39",
                          (sale_id,)).fetchone()
        if row is None:
            return None
        doc = _doc_to_dict(row)
        ahora = now_local_str()
        if doc["estado"] == "simulada" or (doc["estado"] == "pendiente" and doc["proveedor"] is None):
            cur.execute("UPDATE dte_documentos SET estado='anulada', updated_at=? WHERE id=?", (ahora, doc["id"]))
            con.commit()
            return None
        if doc["estado"] != "emitida":
            con.commit()
            return None
        # Fase AF: la tabla admite varias 61 por venta; la nota de anulacion es la que no es de una devolucion.
        previa = cur.execute(f"""
            SELECT {_COLS} FROM dte_documentos d
            WHERE d.sale_id=? AND d.tipo_dte=61 AND d.ref_doc_id=?
              AND NOT EXISTS (SELECT 1 FROM devoluciones v WHERE v.dte_nota_61_id = d.id)
            ORDER BY d.id LIMIT 1
        """, (sale_id, doc["id"])).fetchone()
        if previa:
            con.commit()
            return _doc_to_dict(previa)
        cur.execute("""
            INSERT INTO dte_documentos
              (sale_id, tipo_dte, estado, neto, iva, total, created_at, updated_at, idempotency_key, ref_doc_id)
            VALUES (?, 61, 'pendiente', ?, ?, ?, ?, ?, ?, ?)
        """, (sale_id, doc["neto"], doc["iva"], doc["total"], ahora, ahora, _nueva_clave(), doc["id"]))
        nota = _get_doc(cur, cur.lastrowid)
        con.commit()
        return nota
