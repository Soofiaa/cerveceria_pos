# core/respaldo_service.py
"""Fase AO: restaurar un respaldo de la base desde la app (solo admin, solo en la Caja 1).

Piezas reutilizables (una fase futura de actualizacion puede usarlas igual):
- respaldo_previo(etiqueta): copia tal cual de la base activa (y su -wal) a respaldos/.
  Si falla, lanza: quien la llama no debe seguir.
- preparar_copia(origen): copia el archivo a un temporal, lo valida (SQLite, integrity_check,
  tablas, version) y le corre las migraciones. La base activa no se toca.
- reemplazar_base(copia): pasa la copia a la base activa con la API backup de SQLite, en UNA
  transaccion de escritura: un corte a mitad deja la base anterior (SQLite la revierte con su
  journal), nunca una mezcla. No se usa os.replace: el -wal de la base vieja quedaria junto
  al archivo nuevo y lo corromperia.
"""
import gc
import hashlib
import os
import shutil
import sqlite3
import tempfile
from datetime import datetime

from core import config as core_config
from core import db_manager, foto_service, licencia, registro_errores, session

MENSAJE_REINICIAR = ("Se restauró un respaldo. Cierra y vuelve a abrir Mi POS para seguir; "
                     "mientras tanto no se puede vender.")
MSG_NO_MIPOS = "El archivo no es un respaldo de Mi POS."
MSG_DANADO = "El respaldo está dañado o incompleto."
MSG_NUEVO = ("El respaldo viene de una versión más nueva de Mi POS. "
             "Actualiza la app antes de restaurarlo.")
MSG_TURNO = "Hay un turno abierto. Cierra el turno antes de restaurar un respaldo."
MSG_CLIENTE = "Los respaldos se restauran en la Caja 1."

_PAGINAS_POR_PASO = 16
_progreso = None  # tests: simula un corte a mitad del reemplazo


class RestaurarError(ValueError):
    """No se puede restaurar; el mensaje es para la persona."""


def carpeta():
    return os.path.join(os.path.dirname(db_manager.DB_PATH), "respaldos")


def listar():
    """Respaldos disponibles, el mas nuevo primero: [{"path", "fecha", "bytes", "origen"}]."""
    d = carpeta()
    if not os.path.isdir(d):
        return []
    out = []
    for f in os.listdir(d):
        if not f.endswith(".db"):
            continue
        if f.startswith("cerveceria-"):
            origen = "Automático"
        elif f.startswith("pre-restauracion-"):
            origen = "Antes de restaurar"
        elif f.startswith("pre-importacion-"):
            origen = "Antes de importar productos"
        else:
            continue
        p = os.path.join(d, f)
        st = os.stat(p)
        out.append({"path": p, "fecha": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                    "bytes": st.st_size, "origen": origen})
    return sorted(out, key=lambda r: r["fecha"], reverse=True)


def verificar_puede(user_id=None):
    """Lanza si no se puede restaurar ahora: solo lectura, no admin, caja cliente o turno abierto."""
    licencia.exigir_escritura()
    if core_config.load_config().get("mode") == "client":
        raise RestaurarError(MSG_CLIENTE)
    quien = session.exigir_admin_de(user_id)
    with db_manager.get_conn() as con:
        if con.execute("SELECT 1 FROM turnos WHERE cerrado_en IS NULL LIMIT 1").fetchone():
            raise RestaurarError(MSG_TURNO)
    return quien


def respaldo_previo(etiqueta="pre-restauracion"):
    """Copia tal cual (aunque este dañada) de la base activa a respaldos/<etiqueta>-<fecha>.db.
    El -wal va al lado con el mismo nombre: SQLite lo lee al abrir la copia. Devuelve la ruta."""
    os.makedirs(carpeta(), exist_ok=True)
    destino = os.path.join(carpeta(), f"{etiqueta}-{datetime.now().strftime('%Y-%m-%d_%H%M%S')}.db")
    try:
        for suf in ("", "-wal"):
            if os.path.exists(db_manager.DB_PATH + suf):
                shutil.copyfile(db_manager.DB_PATH + suf, destino + suf)
                if os.path.getsize(destino + suf) != os.path.getsize(db_manager.DB_PATH + suf):
                    raise OSError("la copia quedó incompleta")
    except BaseException:
        for suf in ("", "-wal"):
            if os.path.exists(destino + suf):
                os.remove(destino + suf)
        raise
    return destino


def _validar(path):
    with open(path, "rb") as f:
        if f.read(16) != b"SQLite format 3\x00":
            raise RestaurarError(MSG_NO_MIPOS)
    con = sqlite3.connect(path)
    try:
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RestaurarError(MSG_DANADO)
        tablas = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not set(db_manager.TABLAS_ESENCIALES) <= tablas:
            raise RestaurarError(MSG_NO_MIPOS)
        if con.execute("PRAGMA user_version").fetchone()[0] > db_manager.SCHEMA_VERSION:
            raise RestaurarError(MSG_NUEVO)
    except sqlite3.DatabaseError:
        raise RestaurarError(MSG_DANADO) from None
    finally:
        con.close()


def _pagina_activa():
    """Tamaño de pagina de la base activa (el backup a una base en WAL exige el mismo)."""
    try:
        con = sqlite3.connect(db_manager.DB_PATH)
        try:
            return int(con.execute("PRAGMA page_size").fetchone()[0])
        finally:
            con.close()
    except sqlite3.DatabaseError:
        return 4096  # base activa dañada: el valor por defecto de SQLite


def preparar_copia(origen, carpeta_tmp):
    """Copia `origen` a carpeta_tmp, la valida y la migra. Devuelve la ruta de la copia lista."""
    copia = os.path.join(carpeta_tmp, "restaurar.db")
    try:
        shutil.copyfile(origen, copia)
        if os.path.exists(origen + "-wal"):
            shutil.copyfile(origen + "-wal", copia + "-wal")
    except OSError:
        raise RestaurarError("No se pudo leer el archivo del respaldo.") from None
    _validar(copia)
    try:
        with db_manager.usar_base(copia):
            db_manager.migrar()
        gc.collect()  # `with get_conn()` no cierra: suelta las conexiones de la migracion
        con = sqlite3.connect(copia)
        try:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RestaurarError(MSG_DANADO)
            # El backup a una base en WAL exige el mismo tamaño de pagina.
            con.execute("PRAGMA journal_mode=DELETE")
            con.execute(f"PRAGMA page_size={_pagina_activa()}")
            con.execute("VACUUM")
        finally:
            con.close()
    except sqlite3.DatabaseError:
        raise RestaurarError(MSG_DANADO) from None
    return copia


def reemplazar_base(copia):
    """Pasa `copia` (ya validada y migrada) a la base activa en una sola transaccion."""
    src = sqlite3.connect(copia)
    dst = sqlite3.connect(db_manager.DB_PATH)
    try:
        src.backup(dst, pages=_PAGINAS_POR_PASO, progress=_progreso)
    finally:
        dst.close()
        src.close()


def _traer_fotos(origen):
    """Agrega las fotos que usa la base restaurada y faltan en fotos/. No borra ni recopia.
    Busca en respaldos/fotos, en fotos/ junto al archivo elegido y, por los respaldos externos, un nivel mas
    arriba. Falta o dañada: se salta."""
    with db_manager.get_conn() as con:
        hashes = {r[0] for r in con.execute("SELECT foto FROM products WHERE foto IS NOT NULL")}
    junto = os.path.dirname(origen)
    fuentes = [os.path.join(d, "fotos") for d in (carpeta(), junto, os.path.dirname(junto))]
    traidas = 0
    for h in hashes:
        if not foto_service.es_hash(h) or foto_service.ruta(h):
            continue
        for d in fuentes:
            p = foto_service.ruta(h, d)
            if not p:
                continue
            try:
                with open(p, "rb") as f:
                    data = f.read()
            except OSError:
                continue
            if hashlib.sha256(data).hexdigest() == h:
                foto_service.escribir_atomico(os.path.join(foto_service.carpeta(), h + ".jpg"), data)
                traidas += 1
                break
    return traidas


def _registrar(texto):
    try:
        with open(os.path.join(os.path.dirname(db_manager.DB_PATH), "restauraciones.log"), "a",
                  encoding="utf-8") as f:
            f.write(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {texto}\n")
    except OSError:
        pass  # el registro nunca deshace una restauracion ya hecha


def restaurar(origen, user_id=None):
    """Restaura el respaldo `origen`. Devuelve {"previo", "fotos"}. Tras esto la app queda en
    solo lectura hasta reiniciar. RestaurarError (o de permisos) si no se puede: la base queda igual."""
    quien = verificar_puede(user_id)
    tmp = tempfile.mkdtemp(prefix="restaurar_", dir=os.path.dirname(db_manager.DB_PATH))
    try:
        copia = preparar_copia(origen, tmp)
        previo = respaldo_previo()
        reemplazar_base(copia)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    licencia.bloquear_hasta_reiniciar(MENSAJE_REINICIAR)
    try:
        fotos = _traer_fotos(origen)
    except Exception as exc:
        registro_errores.registrar("Traer las fotos al restaurar", exc)
        fotos = 0  # las fotos que falten se ven como producto sin foto
    _registrar(f"restaurado por {quien.get('nombre')} (id {quien.get('id')}) desde {origen}; "
               f"respaldo previo {previo}; fotos agregadas {fotos}")
    return {"previo": previo, "fotos": fotos}
