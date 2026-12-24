"""Mi POS - Operaciones por API que se aplican una sola vez (QA fase 2, B2).

Una caja adicional identifica cada intencion de la persona con un id unico. Si la respuesta de
la Caja 1 se pierde, el reintento llega con el mismo id y aqui se devuelve el resultado original
sin volver a aplicar nada.

La clave es que el registro y la operacion se confirman JUNTOS: `aplicar_una_vez` abre una sola
transaccion (BEGIN IMMEDIATE) y, mientras dura, get_conn() de este hilo entrega esa misma
conexion a los servicios. Si algo falla no queda ni la operacion ni el registro; dos envios a la
vez hacen fila en el BEGIN y el segundo ya encuentra el registro. Vive en la base, asi que
sobrevive a un reinicio de la Caja 1.
"""

import hashlib
import json
import re
import threading
import time
import uuid

from core import db_manager

ID_RE = re.compile(r"[A-Za-z0-9-]{16,64}")
# Un reintento ocurre con el dialogo abierto: segundos o minutos, a lo mas una jornada (la sesion
# de la caja adicional dura 12 h). 30 dias deja margen para un local que cierra por vacaciones.
DIAS_CONSERVACION = 30
# Y pase lo que pase con el reloj de la Caja 1, las ultimas operaciones nunca se podan.
MINIMO_CONSERVADO = 500
MSG_CONFLICTO = ("Esta operación ya quedó registrada en la Caja 1 con otros datos. No se aplicó nada de nuevo: "
                 "revisa lo registrado y, si necesitas otra, cierra esta ventana y empieza de nuevo.")

# Una caja adicional con version anterior no manda identificador: no se puede saber si repite o es
# otra. Si llega lo mismo, de la misma persona y caja, dentro de este rato, se avisa y no se aplica.
VENTANA_SIN_ID_S = 10 * 60
_SIN_ID = "sin-id-"
MSG_POSIBLE_REPETICION = (
    "No se aplicó: hace pocos minutos esta caja ya registró exactamente lo mismo y puede ser un reintento. "
    "Revisa en la Caja 1 si ya quedó. Esta caja tiene una versión anterior de Mi POS: actualízala. "
    "Si de verdad es otra operación igual, regístrala en la Caja 1 o espera 10 minutos.")

_hilo = threading.local()


class OperacionEnConflicto(ValueError):
    """El id ya se uso con otros datos, por otra persona o en otra caja."""

    codigo = "operacion_conflicto"

    def __init__(self):
        super().__init__(MSG_CONFLICTO)


class PosibleRepeticion(ValueError):
    """Sin identificador y calcada a otra recien aplicada (caja adicional con version anterior)."""

    codigo = "posible_repeticion"

    def __init__(self):
        super().__init__(MSG_POSIBLE_REPETICION)


def huella(metodo, ruta, cuerpo):
    """Resumen de lo pedido: el mismo id con otra huella es un conflicto. El PIN de admin no entra:
    con el resto de los datos a la vista, el resumen guardado permitiria adivinarlo."""
    if isinstance(cuerpo, dict):
        cuerpo = {k: v for k, v in cuerpo.items() if k != "pin_admin"}
    canon = json.dumps([metodo, ruta, cuerpo], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def _guardar(con, op_id, huella_, user_id, caja_id, status, resultado):
    ahora = int(time.time())
    con.execute("INSERT INTO operaciones_api (op_id, huella, user_id, caja_id, status, resultado, creado_en) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (op_id, huella_, user_id, caja_id, status, json.dumps(resultado, ensure_ascii=False), ahora))
    con.execute("DELETE FROM operaciones_api WHERE creado_en < ? AND id <= (SELECT MAX(id) FROM operaciones_api) - ?",
                (ahora - DIAS_CONSERVACION * 86400, MINIMO_CONSERVADO))


def aplicar_una_vez(op_id, huella_, user_id, caja_id, hacer):
    """Corre hacer() -> (status, resultado) una sola vez por op_id; devuelve (status, resultado).

    Quien llama ya valido la sesion y el permiso. Un status >= 400 es un rechazo: se deshace todo
    y el id queda libre, porque no se registro nada. Sin op_id (caja con version anterior) se
    aplica igual, salvo que sea calcada a otra reciente tambien sin id: PosibleRepeticion.
    """
    sin_id = op_id is None
    if sin_id:
        op_id = _SIN_ID + uuid.uuid4().hex
    pendientes = []
    with db_manager.transaccion_compartida() as con:
        previa = con.execute("SELECT huella, user_id, caja_id, status, resultado FROM operaciones_api WHERE op_id=?",
                             (op_id,)).fetchone()
        if previa is not None:
            if tuple(previa[:3]) != (huella_, user_id, caja_id):
                raise OperacionEnConflicto()
            return previa[3], json.loads(previa[4])
        if sin_id and con.execute(
                "SELECT 1 FROM operaciones_api WHERE huella=? AND user_id=? AND caja_id=? AND creado_en >= ? "
                "AND op_id LIKE ?", (huella_, user_id, caja_id, int(time.time()) - VENTANA_SIN_ID_S,
                                     _SIN_ID + "%")).fetchone():
            raise PosibleRepeticion()
        _hilo.pendientes = pendientes
        try:
            status, resultado = hacer()
        finally:
            _hilo.pendientes = None
        if status >= 400:
            con.deshacer()
            return status, resultado
        _guardar(con, op_id, huella_, user_id, caja_id, status, resultado)
    for fn, args in pendientes:
        fn(*args)
    return status, resultado


def tras_confirmar(fn, *args):
    """Corre fn cuando la operacion ya esta confirmada: la boleta electronica sale por la red y
    no puede esperar con la base tomada ni salir por algo que despues se deshizo."""
    pendientes = getattr(_hilo, "pendientes", None)
    if pendientes is None:
        fn(*args)
    else:
        pendientes.append((fn, args))
