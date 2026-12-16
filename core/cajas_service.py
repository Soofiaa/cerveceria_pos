# core/cajas_service.py
"""Fase AQ: cupos de cajas cliente segun la licencia (solo en la Caja 1).

- Una licencia para N cajas admite N-1 cajas cliente (la Caja 1 local no ocupa cupo ni se bloquea).
  Sin licencia valida: 1 caja (cero clientes). Firmada pero vencida o en solo lectura: se respeta
  su numero de cajas.
- Cada caja cliente manda su id (X-Caja-Id) en cada llamada autenticada. El orden de registro
  decide quien entra si sobran: con la licencia rebajada, las registradas primero conservan el
  cupo y las demas quedan bloqueadas sin borrar nada.
- Registrar una caja nueva va en BEGIN IMMEDIATE: dos cajas nuevas peleando el ultimo cupo se
  serializan y solo una entra.
- ultima_vez se escribe como mucho cada ULTIMA_VEZ_CADA segundos por caja (no en cada llamada).
"""
import re
from datetime import datetime, timedelta

from core import config as core_config
from core import db_manager, licencia, session

ID_RE = re.compile(r"[0-9a-f]{32}")  # uuid4().hex; usar fullmatch ($ acepta un \n final)
ULTIMA_VEZ_CADA = 300
MAX_NOMBRE = 60

MSG_ID = ("Esta caja no envió una identificación válida. Actualiza Mi POS en esta caja "
          "a la misma versión de la Caja 1.")
MSG_CLIENTE = "Los cupos de cajas se administran en la Caja 1."


class CajaRechazada(PermissionError):
    """La caja cliente no puede usar la API; el mensaje es para la persona."""

    def __init__(self, mensaje):
        self.mensaje = mensaje
        super().__init__(mensaje)


def _ahora():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def cajas_licencia(resultado=None):
    """Cajas que permite la licencia (Caja 1 incluida). Sin licencia con firma valida: 1."""
    r = resultado if resultado is not None else licencia.leer_licencia_archivo()
    if not isinstance(r, dict) or not r.get("valida"):
        return 1
    n = (r.get("payload") or {}).get("cajas")
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        return 1
    return n


def mensaje_sin_cupo(n):
    cajas = "1 caja (solo la Caja 1)" if n == 1 else f"{n} cajas (la Caja 1 y {n - 1} más)"
    return (f"Esta caja no tiene cupo: la licencia es para {cajas} y ya están en uso. "
            "En la Caja 1, libera un cupo en Configuración o amplía la licencia.")


def _limpiar_nombre(nombre):
    return " ".join(str(nombre or "").split())[:MAX_NOMBRE]


def admitir(caja_id, nombre=""):
    """Deja pasar a la caja cliente o lanza CajaRechazada. Registra la caja si es nueva y hay cupo."""
    if not isinstance(caja_id, str) or not ID_RE.fullmatch(caja_id):
        raise CajaRechazada(MSG_ID)
    nombre = _limpiar_nombre(nombre)
    n = cajas_licencia()
    cupos = n - 1
    with db_manager.get_conn() as con:
        fila = con.execute("SELECT id, nombre, ultima_vez FROM cajas_cliente WHERE caja_id = ?",
                           (caja_id,)).fetchone()
        if fila is None:
            con.isolation_level = None
            con.execute("BEGIN IMMEDIATE")  # serializa el ultimo cupo entre cajas nuevas
            try:
                if con.execute("SELECT 1 FROM cajas_cliente WHERE caja_id = ?", (caja_id,)).fetchone():
                    con.execute("COMMIT")
                    return admitir(caja_id, nombre)  # otra peticion de la misma caja la registro
                usados = con.execute("SELECT COUNT(*) FROM cajas_cliente").fetchone()[0]
                if usados >= cupos:
                    con.execute("ROLLBACK")
                    raise CajaRechazada(mensaje_sin_cupo(n))
                ahora = _ahora()
                con.execute("INSERT INTO cajas_cliente (caja_id, nombre, primera_vez, ultima_vez) "
                            "VALUES (?, ?, ?, ?)", (caja_id, nombre, ahora, ahora))
                con.execute("COMMIT")
            except BaseException:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise
            return
        rid, nombre_guardado, ultima = fila
        antes = con.execute("SELECT COUNT(*) FROM cajas_cliente WHERE id < ?", (rid,)).fetchone()[0]
        if antes >= cupos:
            raise CajaRechazada(mensaje_sin_cupo(n))
        vieja = ultima < (datetime.now() - timedelta(seconds=ULTIMA_VEZ_CADA)).strftime("%Y-%m-%d %H:%M:%S")
        if vieja or (nombre and nombre != nombre_guardado):
            con.execute("UPDATE cajas_cliente SET ultima_vez = ?, nombre = ? WHERE id = ?",
                        (_ahora(), nombre or nombre_guardado, rid))
            con.commit()


def nombre_de(caja_id):
    """Fase AR: nombre registrado de la caja cliente (solo para mostrar en el turno)."""
    with db_manager.get_conn() as con:
        fila = con.execute("SELECT nombre FROM cajas_cliente WHERE caja_id = ?", (caja_id,)).fetchone()
    return (fila[0] if fila else "") or f"Caja cliente {caja_id[:8]}"


def listar():
    """Para Configuracion de la Caja 1: {"cajas", "cupos", "usados", "clientes": [...]}.
    Cada cliente: caja_id, corto, nombre, primera_vez, ultima_vez, bloqueada (sobra con esta licencia)."""
    n = cajas_licencia()
    with db_manager.get_conn() as con:
        filas = con.execute("SELECT caja_id, nombre, primera_vez, ultima_vez FROM cajas_cliente "
                            "ORDER BY id").fetchall()
    clientes = [{"caja_id": c, "corto": c[:8], "nombre": nom or "(sin nombre)", "primera_vez": p,
                 "ultima_vez": u, "bloqueada": i >= n - 1} for i, (c, nom, p, u) in enumerate(filas)]
    return {"cajas": n, "cupos": n - 1, "usados": min(len(filas), n - 1), "clientes": clientes}


def liberar(caja_id, user_id=None):
    """Borra el registro de una caja cliente (solo admin, solo en la Caja 1). Esa caja, si vuelve,
    entra como nueva y necesita un cupo libre. Devuelve True si existia.
    No pide escritura de licencia: con la licencia vencida igual se ordenan los cupos."""
    if core_config.load_config().get("mode") == "client":
        raise CajaRechazada(MSG_CLIENTE)
    session.exigir_admin_de(user_id)
    with db_manager.get_conn() as con:
        cur = con.execute("DELETE FROM cajas_cliente WHERE caja_id = ?", (caja_id,))
        con.commit()
    return cur.rowcount > 0
