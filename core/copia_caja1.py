"""Mi POS - Copia local de la Caja 1 para vender sin conexion (0.2.12).

La Caja 1 arma una foto de un solo momento (foto) y la caja adicional la guarda en su propio
archivo (guardar). Es una copia descartable: si se pierde o se daña, se vuelve a bajar. Las ventas
por enviar viven aparte, en core/cola_ventas.py, justamente para que eso nunca las toque.

El reemplazo es una sola transaccion: o queda la copia nueva completa, o sigue la anterior.
No se guardan costos (cualquiera con acceso a este equipo podria leerlos), la clave de la Caja 1 ni los PIN, ni
siquiera cifrados: con 4 a 6 digitos, quien copie el archivo prueba todas las combinaciones en poco rato.
Las tablas llevan los nombres y columnas de la base real para buscar con el mismo codigo.
"""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime

from core import category_service, db_manager, product_service
from core import config as core_config
from core.venta_peso import SALE_MODES

FORMATO = 2  # 2: personas que pueden ingresar
HORAS_ANTIGUA = 24
_FECHA = "%Y-%m-%d %H:%M:%S"
_CON_HUELLA = ("productos", "categorias", "packs", "config", "usuarios")

MSG_SIN_COPIA = ("Esta caja todavía no tiene su copia de productos. Se guarda sola la primera vez que se conecta "
                 "a la Caja 1 y alguien ingresa.")
MSG_OTRA_CAJA = ("La copia de productos de esta caja es de otra Caja 1. Se guarda una nueva sola al conectarse "
                 "a la Caja 1 actual.")

_TABLAS = """
CREATE TABLE IF NOT EXISTS meta (clave TEXT PRIMARY KEY, valor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS categories (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS envase_tipos (id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, deposito INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS pack_componentes (pack_id INTEGER NOT NULL, componente_id INTEGER NOT NULL,
  cantidad INTEGER NOT NULL, UNIQUE (pack_id, componente_id));
CREATE TABLE IF NOT EXISTS products (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, sale_price INTEGER NOT NULL CHECK (sale_price >= 0),
  purchase_price INTEGER NOT NULL DEFAULT 0, barcode TEXT, stock INTEGER NOT NULL, min_stock INTEGER NOT NULL,
  is_active INTEGER NOT NULL DEFAULT 1, category_id INTEGER, sale_mode TEXT NOT NULL, foto TEXT,
  envase_tipo_id INTEGER, envase_cantidad INTEGER, es_pack INTEGER NOT NULL, lleva_inventario INTEGER NOT NULL,
  codigo_corto TEXT);
CREATE INDEX IF NOT EXISTS idx_copia_barcode ON products(barcode);
CREATE INDEX IF NOT EXISTS idx_copia_categoria ON products(category_id);
"""


class CopiaInvalida(ValueError):
    """Lo recibido no esta completo o no calza: se conserva la copia anterior."""


def _ahora():
    return datetime.now()


def carpeta():
    return os.path.join(os.path.dirname(core_config.CONFIG_PATH), "sin_caja1")


def ruta():
    return os.path.join(carpeta(), "copia_productos.db")


def huella(datos):
    texto = json.dumps({k: datos.get(k) for k in _CON_HUELLA}, sort_keys=True, ensure_ascii=False,
                       separators=(",", ":"))
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


# ---------- En la Caja 1 ----------
def _filas_productos(con):
    return con.execute(f"{product_service._SQL_PRODUCTO} WHERE p.is_active=1 ORDER BY p.id").fetchall()


def foto(config, huella_conocida=""):
    """Todo lo que necesita una caja adicional, leido en UNA transaccion. Si ya tiene lo mismo, solo lo dice."""
    with closing(db_manager.get_conn()) as con:
        con.execute("BEGIN")
        productos = [product_service._producto(r) for r in _filas_productos(con)]
        for p in productos:
            del p["purchase_price"], p["category_name"], p["is_active"]
        datos = {
            "productos": productos,
            "categorias": [{"id": r[0], "name": r[1]} for r in con.execute("SELECT id, name FROM categories ORDER BY id")],
            "packs": [list(r) for r in con.execute(
                "SELECT pack_id, componente_id, cantidad FROM pack_componentes ORDER BY pack_id, componente_id")],
            "config": config,
            "usuarios": [{"id": r[0] if r[2] == "cajero" else None, "nombre": r[1], "rol": r[2]} for r in con.execute(
                "SELECT id, nombre, rol FROM users WHERE activo=1 AND rol IN ('admin', 'cajero') ORDER BY nombre")],
        }
        con.rollback()
    h = huella(datos)
    res = {"huella": h, "hora_caja1": _ahora().strftime(_FECHA)}
    if h == huella_conocida:
        return dict(res, sin_cambios=True)
    return dict(res, **datos, frecuentes=[p["id"] for p in product_service.productos_frecuentes()])


# ---------- En la caja adicional ----------
def _conectar():
    os.makedirs(carpeta(), exist_ok=True)
    con = sqlite3.connect(ruta(), timeout=10)
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(_TABLAS)
        columnas = {r[1] for r in con.execute("PRAGMA table_info(products)")}
        if "codigo_corto" not in columnas:
            con.execute("ALTER TABLE products ADD COLUMN codigo_corto TEXT")
        # Después de migrar: una copia anterior a 0.2.25 no trae la columna
        # y crear este índice en _TABLAS hacía fallar toda la apertura.
        con.execute("CREATE INDEX IF NOT EXISTS idx_copia_codigo_corto ON products(codigo_corto)")
    except BaseException:
        con.close()
        raise
    return con


def _abrir_o_rehacer():
    """La copia se puede volver a bajar: si el archivo esta dañado, parte de cero."""
    try:
        return _conectar()
    except sqlite3.OperationalError:
        raise  # disco lleno, sin permiso u ocupado: el archivo puede estar bueno
    except sqlite3.DatabaseError:
        for sufijo in ("", "-wal", "-shm"):
            if os.path.exists(ruta() + sufijo):
                os.remove(ruta() + sufijo)
        return _conectar()


def _revisar(datos):
    if not isinstance(datos, dict) or any(k not in datos for k in _CON_HUELLA) or huella(datos) != datos.get("huella"):
        raise CopiaInvalida("La copia llegó incompleta.")
    if not isinstance(datos["config"], dict) or "business_name" not in datos["config"]:
        raise CopiaInvalida("La copia llegó sin los datos del negocio.")
    for p in datos["productos"]:
        p.setdefault("codigo_corto", None)  # Caja 1 anterior a 0.2.25 con código corto
        if type(p.get("id")) is not int or type(p.get("sale_price")) is not int or p.get("sale_mode") not in SALE_MODES:
            raise CopiaInvalida("La copia trae un producto con datos inválidos.")


def _guardar_meta(con, **valores):
    con.executemany("INSERT OR REPLACE INTO meta (clave, valor) VALUES (?, ?)",
                    [(k, str(v)) for k, v in valores.items()])


def _desfase(hora_caja1):
    """Segundos que el reloj de la Caja 1 va adelantado respecto de este equipo."""
    try:
        return round((datetime.strptime(hora_caja1, _FECHA) - _ahora()).total_seconds())
    except (TypeError, ValueError):
        return 0


def guardar(datos, origen):
    """Reemplaza la copia completa por `datos` (respuesta de la Caja 1), todo o nada."""
    _revisar(datos)
    ahora = _ahora().strftime(_FECHA)
    envases = {p["envase_tipo_id"]: (p["envase_tipo_id"], p["envase_nombre"] or "", p["envase_deposito"])
               for p in datos["productos"] if p.get("envase_tipo_id")}
    with closing(_abrir_o_rehacer()) as con:
        try:
            with con:
                con.execute("BEGIN IMMEDIATE")
                for tabla in ("products", "categories", "envase_tipos", "pack_componentes", "meta"):
                    con.execute(f"DELETE FROM {tabla}")
                con.executemany("INSERT INTO categories (id, name) VALUES (:id, :name)", datos["categorias"])
                con.executemany("INSERT INTO envase_tipos VALUES (?, ?, ?)", envases.values())
                con.executemany("INSERT INTO pack_componentes VALUES (?, ?, ?)", datos["packs"])
                con.executemany(
                    "INSERT INTO products (id, name, sale_price, barcode, stock, min_stock, category_id, sale_mode, "
                    "foto, envase_tipo_id, envase_cantidad, es_pack, lleva_inventario, codigo_corto) VALUES (:id, :name, "
                    ":sale_price, :barcode, :stock, :min_stock, :category_id, :sale_mode, :foto, :envase_tipo_id, "
                    ":envase_cantidad, :es_pack, :lleva_inventario, :codigo_corto)", datos["productos"])
                _guardar_meta(con, formato=FORMATO, origen=origen, huella=datos["huella"], actualizada_en=ahora,
                              comprobada_en=ahora, desfase_s=_desfase(datos.get("hora_caja1")),
                              frecuentes=json.dumps(datos.get("frecuentes") or []),
                              config=json.dumps(datos["config"], ensure_ascii=False),
                              usuarios=json.dumps(datos["usuarios"], ensure_ascii=False))
        except (sqlite3.IntegrityError, sqlite3.ProgrammingError) as exc:
            raise CopiaInvalida(f"La copia trae datos que no calzan ({exc}).") from exc


def marcar_comprobada(hora_caja1):
    """La Caja 1 confirmo que no hay cambios: la copia esta al dia a esta hora."""
    with closing(_conectar()) as con, con:
        _guardar_meta(con, comprobada_en=_ahora().strftime(_FECHA), desfase_s=_desfase(hora_caja1))


def _meta():
    """{} si no hay copia que se pueda usar. Nunca lanza."""
    if not os.path.exists(ruta()):
        return {}
    try:
        with closing(_conectar()) as con:
            meta = dict(con.execute("SELECT clave, valor FROM meta"))
    except sqlite3.Error:
        return {}
    return meta if meta.get("formato") == str(FORMATO) else {}


def huella_guardada(origen):
    m = _meta()
    return m.get("huella", "") if m.get("origen") == origen else ""


def estado(origen):
    """Si hay copia de ESTA Caja 1 y de cuando es. `motivo` es el texto para la persona cuando no se puede usar."""
    m = _meta()
    if not m or m.get("origen") != origen:
        return {"disponible": False, "motivo": MSG_OTRA_CAJA if m else MSG_SIN_COPIA}
    comprobada = datetime.strptime(m["comprobada_en"], _FECHA)
    return {"disponible": True, "motivo": "", "comprobada_en": comprobada, "desfase_s": int(m["desfase_s"]),
            "antigua": (_ahora() - comprobada).total_seconds() > HORAS_ANTIGUA * 3600}


def config():
    return json.loads(_meta().get("config") or "{}")


def usuarios():
    """[{"id", "nombre", "rol"}] de quienes pueden ingresar. Del admin solo el nombre: sin la Caja 1 no entra."""
    return json.loads(_meta().get("usuarios") or "[]")


def _leer(fn, *args, **kwargs):
    if not os.path.exists(ruta()):
        raise CopiaInvalida(MSG_SIN_COPIA)
    with db_manager.usar_base(ruta()):
        return fn(*args, **kwargs)


# Mismas busquedas que en la Caja 1, sobre la copia.
def list_products(*args, **kwargs):
    return _leer(product_service.list_products, *args, **kwargs)


def count_products(*args, **kwargs):
    return _leer(product_service.count_products, *args, **kwargs)


def get_product(product_id):
    return _leer(product_service.get_product, product_id)


def get_products(ids):
    return _leer(product_service.get_products, ids)


def find_product_by_exact_code_or_name(q):
    return _leer(product_service.find_product_by_exact_code_or_name, q)


def buscar_productos(q="", limit=12, excluir_comun=True):
    frecuentes = json.loads(_meta().get("frecuentes") or "[]")
    return _leer(product_service.buscar_productos, q, limit=limit,
                 excluir_comun=excluir_comun, ids_frecuentes=frecuentes)


def list_categories():
    return _leer(category_service.list_categories)


def productos_frecuentes(limit=12):
    return get_products(json.loads(_meta().get("frecuentes") or "[]")[:int(limit)])


def receta_de_pack(pack_id):
    """[(componente_id, cantidad)]: para estimar el stock al vender un pack sin conexion."""
    with closing(_conectar()) as con:
        return con.execute("SELECT componente_id, cantidad FROM pack_componentes WHERE pack_id=? "
                           "ORDER BY componente_id", (int(pack_id),)).fetchall()
