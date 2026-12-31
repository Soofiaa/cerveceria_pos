# core/db_manager.py
import functools
import sqlite3
import os
import threading
import unicodedata
from contextlib import contextmanager
from datetime import datetime

from core import registro_errores

# === Carpeta del usuario donde se guardarán los datos ===
# MIGRACIÓN: De CerveceriaPOS a MiPOS
import shutil
OLD_USER_DATA_DIR = os.path.join(os.path.expanduser("~"), "CerveceriaPOS")
USER_DATA_DIR = os.path.join(os.path.expanduser("~"), "MiPOS")

def _migrate_db_if_needed(old_dir=None, new_dir=None):
    if old_dir is None:
        old_dir = OLD_USER_DATA_DIR
    if new_dir is None:
        new_dir = USER_DATA_DIR

    if not os.path.exists(new_dir):
        try:
            os.makedirs(new_dir, exist_ok=True)
        except Exception as e:
            registro_errores.registrar("Crear la carpeta de datos", e)
            return
    
    old_db = os.path.join(old_dir, "cerveceria.db")
    new_db = os.path.join(new_dir, "cerveceria.db")
    
    if os.path.exists(old_db) and not os.path.exists(new_db):
        try:
            shutil.copy2(old_db, new_db)
            
            # Verify integrity and table consistency
            with sqlite3.connect(old_db) as con_old:
                cur_old = con_old.cursor()
                cur_old.execute("SELECT name FROM sqlite_master WHERE type='table';")
                tables_old = sorted([r[0] for r in cur_old.fetchall()])
                
            with sqlite3.connect(new_db) as con_new:
                cur_new = con_new.cursor()
                res = cur_new.execute("PRAGMA integrity_check;").fetchone()
                if not res or res[0] != "ok":
                    raise ValueError(f"Integrity check failed: {res}")
                cur_new.execute("SELECT name FROM sqlite_master WHERE type='table';")
                tables_new = sorted([r[0] for r in cur_new.fetchall()])
                
            if tables_old != tables_new:
                raise ValueError("Table lists do not match between old and new DB.")
                
        except (PermissionError, sqlite3.OperationalError, ValueError, Exception) as e:
            registro_errores.registrar("Traer la base de la carpeta antigua", e)  # la antigua queda intacta
            if os.path.exists(new_db):
                try:
                    os.remove(new_db)
                except Exception:
                    pass

# Ejecutar migración antes de definir DB_PATH
_migrate_db_if_needed()

# Ruta absoluta a la base de datos:
DB_PATH = os.path.join(USER_DATA_DIR, "cerveceria.db")

DDL = """
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS categories (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_categories_name_nocase ON categories (name COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS products (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  sale_price INTEGER NOT NULL,
  purchase_price INTEGER NOT NULL DEFAULT 0,
  barcode TEXT,
  stock INTEGER NOT NULL DEFAULT 0,
  min_stock INTEGER NOT NULL DEFAULT 0,
  is_active INTEGER NOT NULL DEFAULT 1,
  lleva_inventario INTEGER NOT NULL DEFAULT 1,
  codigo_corto TEXT
);

CREATE TABLE IF NOT EXISTS open_tickets (
  id INTEGER PRIMARY KEY,
  name TEXT,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  pay_method TEXT,
  pending_total INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS open_ticket_items (
  id INTEGER PRIMARY KEY,
  ticket_id INTEGER NOT NULL,
  product_id INTEGER NOT NULL,
  qty INTEGER NOT NULL,
  unit_price INTEGER NOT NULL,
  display_name TEXT,
  FOREIGN KEY(ticket_id) REFERENCES open_tickets(id) ON DELETE CASCADE,
  FOREIGN KEY(product_id) REFERENCES products(id)
);

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  nombre TEXT NOT NULL UNIQUE,
  rol TEXT NOT NULL CHECK (rol IN ('admin', 'cajero', 'developer')),
  pin_hash TEXT NOT NULL,
  activo INTEGER NOT NULL DEFAULT 1,
  pin_pendiente INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_users_nombre ON users (nombre);

-- Boletas electronicas (Fase S: preparacion; Fase AA: OpenFactura).
-- Una boleta (39) y a lo mas una nota de credito (61) por venta.
CREATE TABLE IF NOT EXISTS dte_documentos (
  id INTEGER PRIMARY KEY,
  sale_id INTEGER NOT NULL,
  tipo_dte INTEGER NOT NULL DEFAULT 39,
  folio INTEGER,
  estado TEXT NOT NULL DEFAULT 'pendiente',
  proveedor TEXT,
  referencia TEXT,
  neto INTEGER,
  iva INTEGER,
  total INTEGER,
  error TEXT,
  created_at TEXT,
  updated_at TEXT,
  idempotency_key TEXT,
  respuesta TEXT,
  ref_doc_id INTEGER REFERENCES dte_documentos(id),
  UNIQUE (sale_id, tipo_dte)
);

-- Fase AF: devoluciones parciales de venta.
CREATE TABLE IF NOT EXISTS devoluciones (
  id INTEGER PRIMARY KEY,
  sale_id INTEGER NOT NULL REFERENCES sales(id),
  user_id INTEGER NOT NULL REFERENCES users(id),
  turno_id INTEGER NOT NULL REFERENCES turnos(id),
  creado_en TEXT NOT NULL,
  medio TEXT NOT NULL CHECK (medio IN ('efectivo', 'tarjeta')),
  monto_total INTEGER NOT NULL,
  monto_deuda INTEGER NOT NULL DEFAULT 0,
  motivo TEXT,
  dte_nota_61_id INTEGER REFERENCES dte_documentos(id)
);

CREATE TABLE IF NOT EXISTS devolucion_items (
  id INTEGER PRIMARY KEY,
  devolucion_id INTEGER NOT NULL REFERENCES devoluciones(id) ON DELETE CASCADE,
  sale_item_id INTEGER NOT NULL REFERENCES sale_items(id),
  qty INTEGER NOT NULL,
  monto INTEGER NOT NULL,
  ganancia INTEGER NOT NULL,
  vuelve_stock INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_devoluciones_sale ON devoluciones(sale_id);
CREATE INDEX IF NOT EXISTS idx_devoluciones_turno ON devoluciones(turno_id);
CREATE INDEX IF NOT EXISTS idx_devolucion_items_devolucion ON devolucion_items(devolucion_id);
CREATE INDEX IF NOT EXISTS idx_devolucion_items_sale_item ON devolucion_items(sale_item_id);

-- Nota: el esquema histórico tenía 'datetime'. Lo conservamos para compatibilidad,
-- y añadimos 'created_at' vía migración.
CREATE TABLE IF NOT EXISTS sales (
  id INTEGER PRIMARY KEY,
  datetime DATETIME DEFAULT CURRENT_TIMESTAMP,
  subtotal INTEGER NOT NULL,
  total INTEGER NOT NULL,
  pay_method TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pagada'
);

CREATE TABLE IF NOT EXISTS sale_items (
  id INTEGER PRIMARY KEY,
  sale_id INTEGER NOT NULL,
  product_id INTEGER NOT NULL,
  qty INTEGER NOT NULL,
  unit_price INTEGER NOT NULL,
  line_total INTEGER NOT NULL,
  FOREIGN KEY(sale_id) REFERENCES sales(id) ON DELETE CASCADE,
  FOREIGN KEY(product_id) REFERENCES products(id)
);

CREATE INDEX IF NOT EXISTS idx_sales_datetime ON sales(datetime);
CREATE INDEX IF NOT EXISTS idx_sale_items_sale ON sale_items(sale_id);
CREATE INDEX IF NOT EXISTS idx_open_ticket_items_ticket ON open_ticket_items(ticket_id);
"""

# Fase AO: version del esquema en PRAGMA user_version. Subirla en cada fase que cambie el esquema:
# un respaldo con una version mayor viene de una app mas nueva y no se restaura.
SCHEMA_VERSION = 18  # 18: products.codigo_corto; 17: turnos abiertos o cerrados sin conexion; 16: sales.op_id (venta registrada una sola vez, sin plazo); 15: propina por pagador, propina devuelta y medios del cierre; 14: operaciones_api (identificador por operacion); 13: monto fijo por peso; 12: inventario por producto; 2: AQ; 3: AR; 4: AS; 5: AT; 6: propina; 7: proveedores; 8: cliente con notas; 9: rol developer; 10: developer creado solo, PIN pendiente; 11: reembolsos de anulacion en movimientos_caja
TABLAS_ESENCIALES = ("products", "sales", "sale_items", "open_tickets")

_hilo = threading.local()


@contextmanager
def usar_base(path):
    """Fase AO: get_conn() de ESTE hilo abre `path` en vez de DB_PATH (migrar una copia).
    Los demas hilos (la API de la Caja 1) siguen en la base activa."""
    anterior = getattr(_hilo, "path", None)
    _hilo.path = path
    try:
        yield
    finally:
        _hilo.path = anterior


class _CursorCompartido(sqlite3.Cursor):
    def execute(self, sql, *args):
        if sql.lstrip()[:5].upper() == "BEGIN":
            return self  # la transaccion ya esta tomada
        return super().execute(sql, *args)


class _ConexionCompartida(sqlite3.Connection):
    """Conexion de transaccion_compartida(): los servicios la usan como siempre, pero su
    commit() no confirma todavia y su `with` deshace solo lo suyo (SAVEPOINT) si falla."""

    def cursor(self, factory=_CursorCompartido):
        return super().cursor(factory)

    def commit(self):
        pass

    def rollback(self):
        super().execute("ROLLBACK TO servicio")

    def __enter__(self):
        super().execute("SAVEPOINT servicio")
        return self

    def __exit__(self, tipo, *_):
        if tipo is not None:
            super().execute("ROLLBACK TO servicio")
        super().execute("RELEASE servicio")
        return False

    def deshacer(self):
        super().rollback()


@contextmanager
def transaccion_compartida():
    """QA fase 2: todo get_conn() de ESTE hilo comparte una sola transaccion de escritura.

    Lo que hagan los servicios dentro se confirma junto al salir, o se deshace completo si algo
    falla. Los demas hilos (otras cajas) no la ven hasta que se confirma.

    Al salir ya esta escrita de verdad en el disco (ver _abrir): quien borra su propia copia al recibir
    el «ok» (0.2.12) necesita que un corte de luz no la deshaga.
    """
    con = _abrir(getattr(_hilo, "path", None) or DB_PATH, isolation_level=None, factory=_ConexionCompartida)
    try:
        sqlite3.Cursor.execute(con.cursor(), "BEGIN IMMEDIATE")
        _hilo.compartida = con
        try:
            yield con
        except BaseException:
            con.deshacer()
            raise
        finally:
            _hilo.compartida = None
        sqlite3.Connection.commit(con)
    finally:
        con.close()


def get_conn():
    compartida = getattr(_hilo, "compartida", None)
    if compartida is not None:
        return compartida
    return _abrir(getattr(_hilo, "path", None) or DB_PATH)


def _abrir(path, **opciones):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path, **opciones)
    con.execute("PRAGMA journal_mode=WAL;")
    # 0.2.16: cada confirmacion se fuerza al disco. Con WAL y NORMAL un corte de luz podia borrar las ultimas ventas
    # cobradas. Va aqui, para toda conexion, y no operacion por operacion: asi ninguna queda sin la garantia.
    con.execute("PRAGMA synchronous=FULL;")
    con.execute("PRAGMA foreign_keys=ON;")
    con.create_function("sin_tildes", 1, sin_tildes, deterministic=True)
    return con


@functools.lru_cache(maxsize=16384)
def sin_tildes(texto):
    """«PIÑA» y «piña» -> «pina», para buscar por nombre. NFD y no NFKD: «5²» no pasa a ser «52»."""
    if texto is None:
        return None
    return "".join(c for c in unicodedata.normalize("NFD", str(texto)) if not unicodedata.combining(c)).lower()


def _table_has_column(con, table, column) -> bool:
    cur = con.execute(f"PRAGMA table_info({table})")
    return any(row[1] == column for row in cur.fetchall())

def migrate_products_strip_format_active():
    """Elimina columnas antiguas 'format' y 'active' de products si existieran."""
    with get_conn() as con:
        has_format = _table_has_column(con, "products", "format")
        has_active = _table_has_column(con, "products", "active")
        if not (has_format or has_active):
            return
        con.execute("PRAGMA foreign_keys=OFF;")
        con.executescript("""
        BEGIN TRANSACTION;
        CREATE TABLE IF NOT EXISTS products_new (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          sale_price INTEGER NOT NULL,
          purchase_price INTEGER NOT NULL DEFAULT 0,
          barcode TEXT UNIQUE
        );
        INSERT INTO products_new (id, name, sale_price, purchase_price, barcode)
          SELECT id, name,
                 COALESCE(sale_price,0),
                 COALESCE(purchase_price,0),
                 barcode
          FROM products;
        DROP TABLE products;
        ALTER TABLE products_new RENAME TO products;
        COMMIT;
        """)
        con.execute("PRAGMA foreign_keys=ON;")
        con.commit()

def _column_exists(con, table: str, col: str) -> bool:
    cur = con.cursor()
    cur.execute(f"PRAGMA table_info({table})")
    return any(r[1].lower() == col.lower() for r in cur.fetchall())

def migrate_sales_add_created_at_if_missing():
    """
    Añade 'created_at' a 'sales' sin default no-constante, rellena datos existentes
    desde 'datetime' (si existe) o datetime('now'), crea trigger para futuras inserciones
    y un índice para mejorar filtros por fecha.
    """
    with get_conn() as con:
        if _column_exists(con, "sales", "created_at"):
            # Asegura índice y trigger aunque la columna ya exista.
            _ensure_sales_created_at_trigger_and_index(con)
            con.commit()
            return

        con.executescript("""
        BEGIN IMMEDIATE;

        -- 1) Agregar columna sin default no-constante
        ALTER TABLE sales ADD COLUMN created_at TEXT;

        -- 2) Rellenar existentes desde 'datetime' si existe; si no, now()
        UPDATE sales
        SET created_at = COALESCE(created_at,
                                   (CASE
                                      WHEN (SELECT COUNT(*) FROM pragma_table_info('sales') WHERE name='datetime') > 0
                                      THEN datetime
                                      ELSE datetime('now')
                                    END))
        WHERE created_at IS NULL;

        COMMIT;
        """)
        # 3) Trigger e índice
        _ensure_sales_created_at_trigger_and_index(con)
        con.commit()
        
        
def ensure_common_product_exists() -> int:
    """
    Crea un producto 'Producto común' si no existe y devuelve su ID.
    Se usa para los ítems de producto común en los tickets.
    """
    with get_conn() as con:
        cur = con.cursor()
        cur.execute("SELECT id FROM products WHERE name='Producto común' LIMIT 1;")
        row = cur.fetchone()
        if row:
            return row[0]
        
        # Si no existe, lo creamos con precios 0 (el unit_price real se guarda en el ticket)
        cur.execute("""
            INSERT INTO products (name, sale_price, purchase_price, barcode)
            VALUES ('Producto común', 0, 0, NULL)
        """)
        con.commit()
        return cur.lastrowid

def migrate_open_ticket_items_add_display_name_if_missing():
    """
    Añade la columna display_name a open_ticket_items si no existe.
    No toca nada más (ni constraints ni datos).
    """
    with get_conn() as con:
        if _column_exists(con, "open_ticket_items", "display_name"):
            return

        con.execute("ALTER TABLE open_ticket_items ADD COLUMN display_name TEXT;")
        con.commit()


def _ensure_sales_created_at_trigger_and_index(con):
    cur = con.cursor()
    # Trigger: si INSERT no provee created_at, lo completa con datetime('now')
    cur.executescript("""
    CREATE TRIGGER IF NOT EXISTS trg_sales_created_at
    AFTER INSERT ON sales
    FOR EACH ROW
    WHEN NEW.created_at IS NULL
    BEGIN
        UPDATE sales SET created_at = datetime('now') WHERE id = NEW.id;
    END;
    """)
    # Índice para consultas por created_at
    cur.execute("CREATE INDEX IF NOT EXISTS idx_sales_created_at ON sales(created_at);")


def migrate_open_ticket_items_add_gain_per_unit_if_missing():
    """Añade gain_per_unit a open_ticket_items si no existe."""
    with get_conn() as con:
        if _column_exists(con, "open_ticket_items", "gain_per_unit"):
            return
        con.execute("ALTER TABLE open_ticket_items ADD COLUMN gain_per_unit INTEGER NOT NULL DEFAULT 0;")
        con.commit()


def migrate_sale_items_add_gain_per_unit_if_missing():
    """Añade gain_per_unit a sale_items si no existe."""
    with get_conn() as con:
        if _column_exists(con, "sale_items", "gain_per_unit"):
            return
        con.execute("ALTER TABLE sale_items ADD COLUMN gain_per_unit INTEGER NOT NULL DEFAULT 0;")
        con.commit()


def migrate_sale_items_add_gain_frozen_if_missing():
    """Añade gain_frozen a sale_items y congela el legado una sola vez.

    Solo corre cuando la columna no existe (después queda idempotente). Todo en una transacción:
    (a) ítems del producto común: solo se marcan (su gain_per_unit ya vino del ticket);
    (b) el resto con gain_per_unit = 0: gain_per_unit = unit_price - purchase_price ACTUAL;
    (c) cualquier otro ítem: solo se marca.
    """
    with get_conn() as con:
        if _column_exists(con, "sale_items", "gain_frozen"):
            return
        con.execute("ALTER TABLE sale_items ADD COLUMN gain_frozen INTEGER NOT NULL DEFAULT 0;")
        # (b) antes de marcar: aún se distingue el legado por gain_frozen = 0
        con.execute("""
            UPDATE sale_items
               SET gain_per_unit = unit_price - COALESCE(
                       (SELECT purchase_price FROM products WHERE id = sale_items.product_id), 0)
             WHERE gain_per_unit = 0
               AND product_id NOT IN (SELECT id FROM products WHERE name = 'Producto común')
        """)
        # (a) y (c)
        con.execute("UPDATE sale_items SET gain_frozen = 1")
        con.commit()


def migrate_sales_add_annulled_at_if_missing():
    """Añade annulled_at a sales si no existe (anulación de venta)."""
    with get_conn() as con:
        if _column_exists(con, "sales", "annulled_at"):
            return
        con.execute("ALTER TABLE sales ADD COLUMN annulled_at TEXT;")
        con.commit()


def migrate_sale_items_add_display_name_if_missing():
    """Añade display_name a sale_items si no existe (nombre propio del producto común)."""
    with get_conn() as con:
        if _column_exists(con, "sale_items", "display_name"):
            return
        con.execute("ALTER TABLE sale_items ADD COLUMN display_name TEXT;")
        con.commit()


def migrate_tables_columns_if_missing():
    """Modo mesas: table_name en open_tickets y en sales (nullable)."""
    with get_conn() as con:
        if not _column_exists(con, "open_tickets", "table_name"):
            con.execute("ALTER TABLE open_tickets ADD COLUMN table_name TEXT;")
        if not _column_exists(con, "sales", "table_name"):
            con.execute("ALTER TABLE sales ADD COLUMN table_name TEXT;")
        con.commit()


def migrate_products_add_stock_columns_if_missing():
    """Añade 'stock' y 'min_stock' a products si no existen."""
    with get_conn() as con:
        if not _column_exists(con, "products", "stock"):
            con.execute("ALTER TABLE products ADD COLUMN stock INTEGER NOT NULL DEFAULT 0;")
        if not _column_exists(con, "products", "min_stock"):
            con.execute("ALTER TABLE products ADD COLUMN min_stock INTEGER NOT NULL DEFAULT 0;")
        con.commit()


def migrate_products_add_is_active_if_missing():
    """
    Añade 'is_active' a products si no existe.
    Se usa para dar de baja lógicamente un producto (desactivar_producto en
    product_service.py) en vez de borrarlo físicamente, así se conserva la
    trazabilidad de ventas históricas que lo referencian.
    """
    with get_conn() as con:
        if _column_exists(con, "products", "is_active"):
            return
        con.execute("ALTER TABLE products ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1;")
        con.commit()


def migrate_products_add_category_id_if_missing():
    """Añade 'category_id' a products si no existe."""
    with get_conn() as con:
        if _column_exists(con, "products", "category_id"):
            return
        con.execute("ALTER TABLE products ADD COLUMN category_id INTEGER;")
        con.commit()


def migrate_products_barcode_unico_entre_activos():
    """Fase AB: el código de barras es único solo entre productos ACTIVOS.

    Las bases antiguas tienen 'barcode TEXT UNIQUE' (también bloquea el código de un
    producto dado de baja). SQLite no puede quitar esa restricción: se reconstruye la
    tabla conservando ids y datos, y se crea un índice único parcial. Idempotente.
    """
    with get_conn() as con:
        con.execute("UPDATE products SET barcode = NULL WHERE TRIM(barcode) = ''")
        con.commit()
        unique_en_columna = any(
            idx[3] == "u" and any(c[2] == "barcode" for c in con.execute(f"PRAGMA index_info('{idx[1]}')"))
            for idx in con.execute("PRAGMA index_list(products)").fetchall()
        )
        if unique_en_columna:
            # Fase AE: si la base ya tiene sale_mode, la reconstruccion lo conserva.
            con_modo = _column_exists(con, "products", "sale_mode")
            col_modo = (",\n              sale_mode TEXT NOT NULL DEFAULT 'unidad' "
                        "CHECK (sale_mode IN ('unidad','peso'))") if con_modo else ""
            sel_modo = ", sale_mode" if con_modo else ""
            con.execute("PRAGMA foreign_keys=OFF;")
            con.executescript(f"""
            BEGIN IMMEDIATE;
            CREATE TABLE products_new (
              id INTEGER PRIMARY KEY,
              name TEXT NOT NULL,
              sale_price INTEGER NOT NULL,
              purchase_price INTEGER NOT NULL DEFAULT 0,
              barcode TEXT,
              stock INTEGER NOT NULL DEFAULT 0,
              min_stock INTEGER NOT NULL DEFAULT 0,
              is_active INTEGER NOT NULL DEFAULT 1,
              category_id INTEGER{col_modo}
            );
            INSERT INTO products_new (id, name, sale_price, purchase_price, barcode, stock, min_stock, is_active,
                                      category_id{sel_modo})
              SELECT id, name, sale_price, purchase_price, barcode, stock, min_stock, is_active, category_id{sel_modo}
              FROM products;
            DROP TABLE products;
            ALTER TABLE products_new RENAME TO products;
            COMMIT;
            """)
            con.execute("PRAGMA foreign_keys=ON;")
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_products_barcode_activos "
                    "ON products(barcode) WHERE is_active = 1 AND barcode IS NOT NULL")
        con.commit()


def migrate_sales_add_mixto_columns_if_missing():
    """Fase AC: desglose del pago mixto. 'monto_efectivo' y 'monto_tarjeta' son
    nullables: en ventas no mixtas quedan NULL y se interpreta con pay_method.
    Idempotente."""
    with get_conn() as con:
        if not _column_exists(con, "sales", "monto_efectivo"):
            con.execute("ALTER TABLE sales ADD COLUMN monto_efectivo INTEGER;")
        if not _column_exists(con, "sales", "monto_tarjeta"):
            con.execute("ALTER TABLE sales ADD COLUMN monto_tarjeta INTEGER;")
        con.commit()


SQL_SALE_MODE_COL = ("sale_mode TEXT NOT NULL DEFAULT 'unidad' "
                     "CHECK (sale_mode IN ('unidad','peso'))")


def migrate_sale_mode_ae():
    """Fase AE: venta por peso.

    products gana sale_mode ('unidad' o 'peso'); open_ticket_items y sale_items
    lo guardan como snapshot de la linea. Todo lo existente queda 'unidad' por
    el DEFAULT, asi que las bases antiguas siguen vendiendo exactamente igual.
    Idempotente: solo agrega la columna donde falta.
    """
    with get_conn() as con:
        for table in ("products", "open_ticket_items", "sale_items"):
            if not _column_exists(con, table, "sale_mode"):
                con.execute(f"ALTER TABLE {table} ADD COLUMN {SQL_SALE_MODE_COL};")
        con.commit()


def migrate_dte_documentos_aa():
    """Fase AA: la tabla de Fase S tenia sale_id UNIQUE (sin lugar para la nota de
    credito). Se reconstruye con UNIQUE(sale_id, tipo_dte) y las columnas nuevas,
    conservando los datos. Luego da Idempotency-Key a los documentos que no la tengan."""
    with get_conn() as con:
        if not _column_exists(con, "dte_documentos", "idempotency_key"):
            con.execute("PRAGMA foreign_keys=OFF;")
            con.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE dte_documentos_new (
              id INTEGER PRIMARY KEY,
              sale_id INTEGER NOT NULL,
              tipo_dte INTEGER NOT NULL DEFAULT 39,
              folio INTEGER,
              estado TEXT NOT NULL DEFAULT 'pendiente',
              proveedor TEXT,
              referencia TEXT,
              neto INTEGER,
              iva INTEGER,
              total INTEGER,
              error TEXT,
              created_at TEXT,
              updated_at TEXT,
              idempotency_key TEXT,
              respuesta TEXT,
              ref_doc_id INTEGER REFERENCES dte_documentos(id),
              UNIQUE (sale_id, tipo_dte)
            );
            INSERT INTO dte_documentos_new
              (id, sale_id, tipo_dte, folio, estado, proveedor, referencia, neto, iva, total, error,
               created_at, updated_at)
              SELECT id, sale_id, tipo_dte, folio, estado, proveedor, referencia, neto, iva, total, error,
                     created_at, updated_at
              FROM dte_documentos;
            DROP TABLE dte_documentos;
            ALTER TABLE dte_documentos_new RENAME TO dte_documentos;
            COMMIT;
            """)
            con.execute("PRAGMA foreign_keys=ON;")
        con.execute("UPDATE dte_documentos SET idempotency_key = 'mipos-' || lower(hex(randomblob(16))) "
                    "WHERE idempotency_key IS NULL")
        con.commit()


def migrate_dte_documentos_af_una_nota_por_venta():
    """Fase AF: permitir varias notas de credito 61 por venta, seguir con una sola
    boleta 39 por venta y conservar los documentos existentes.

    La reconstruccion de Fase AA puso UNIQUE(sale_id, tipo_dte) como constraint de
    tabla, que bloquea una segunda 61 de la misma venta. SQLite no permite quitar
    esa constraint sin reconstruir la tabla, y tampoco permite UNIQUE parcial como
    constraint de tabla: se reconstruye sin el UNIQUE de tabla y se crea un indice
    unico parcial solo para tipo_dte=39. Idempotente: si ya esta asi, no hace nada.
    """
    with get_conn() as con:
        # Ya tiene el indice parcial (esta version): nada que hacer.
        tiene_indice_39 = any(
            idx[1] == "idx_dte_documentos_venta_unica_39"
            for idx in con.execute("PRAGMA index_list(dte_documentos)").fetchall()
        )
        if tiene_indice_39:
            con.execute("UPDATE dte_documentos SET idempotency_key = 'mipos-' || lower(hex(randomblob(16))) "
                        "WHERE idempotency_key IS NULL")
            con.commit()
            return

        con.execute("PRAGMA foreign_keys=OFF;")
        con.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE dte_documentos_new (
          id INTEGER PRIMARY KEY,
          sale_id INTEGER NOT NULL,
          tipo_dte INTEGER NOT NULL DEFAULT 39,
          folio INTEGER,
          estado TEXT NOT NULL DEFAULT 'pendiente',
          proveedor TEXT,
          referencia TEXT,
          neto INTEGER,
          iva INTEGER,
          total INTEGER,
          error TEXT,
          created_at TEXT,
          updated_at TEXT,
          idempotency_key TEXT,
          respuesta TEXT,
          ref_doc_id INTEGER REFERENCES dte_documentos(id)
        );
        INSERT INTO dte_documentos_new
          (id, sale_id, tipo_dte, folio, estado, proveedor, referencia, neto, iva, total, error,
           created_at, updated_at, idempotency_key, respuesta, ref_doc_id)
          SELECT id, sale_id, tipo_dte, folio, estado, proveedor, referencia, neto, iva, total, error,
                 created_at, updated_at, idempotency_key, respuesta, ref_doc_id
          FROM dte_documentos;
        DROP TABLE dte_documentos;
        ALTER TABLE dte_documentos_new RENAME TO dte_documentos;
        COMMIT;
        """)
        con.execute("PRAGMA foreign_keys=ON;")
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_dte_documentos_venta_unica_39 "
                    "ON dte_documentos(sale_id) WHERE tipo_dte = 39")
        con.execute("UPDATE dte_documentos SET idempotency_key = 'mipos-' || lower(hex(randomblob(16))) "
                    "WHERE idempotency_key IS NULL")
        con.commit()


def migrate_devoluciones_af():
    """Fase AF: crea las tablas de devoluciones parciales si no existen.
    Datos existentes intactos; idempotente."""
    with get_conn() as con:
        if not _table_has_column(con, "devoluciones", "id"):
            con.executescript("""
            CREATE TABLE IF NOT EXISTS devoluciones (
              id INTEGER PRIMARY KEY,
              sale_id INTEGER NOT NULL REFERENCES sales(id),
              user_id INTEGER NOT NULL REFERENCES users(id),
              turno_id INTEGER NOT NULL REFERENCES turnos(id),
              creado_en TEXT NOT NULL,
              medio TEXT NOT NULL CHECK (medio IN ('efectivo', 'tarjeta')),
              monto_total INTEGER NOT NULL,
              monto_deuda INTEGER NOT NULL DEFAULT 0,
              motivo TEXT,
              dte_nota_61_id INTEGER REFERENCES dte_documentos(id)
            );
            CREATE TABLE IF NOT EXISTS devolucion_items (
              id INTEGER PRIMARY KEY,
              devolucion_id INTEGER NOT NULL REFERENCES devoluciones(id) ON DELETE CASCADE,
              sale_item_id INTEGER NOT NULL REFERENCES sale_items(id),
              qty INTEGER NOT NULL,
              monto INTEGER NOT NULL,
              ganancia INTEGER NOT NULL,
              vuelve_stock INTEGER NOT NULL DEFAULT 1
            );
            CREATE INDEX IF NOT EXISTS idx_devoluciones_sale ON devoluciones(sale_id);
            CREATE INDEX IF NOT EXISTS idx_devoluciones_turno ON devoluciones(turno_id);
            CREATE INDEX IF NOT EXISTS idx_devolucion_items_devolucion ON devolucion_items(devolucion_id);
            CREATE INDEX IF NOT EXISTS idx_devolucion_items_sale_item ON devolucion_items(sale_item_id);
            """)
            con.commit()


def migrate_compras_ad():
    """Fase AD: proveedores, compras y kardex (movimientos_stock). Idempotente.

    El saldo inicial de cada producto con stock distinto de 0 se registra una sola vez,
    en la misma transaccion que crea movimientos_stock: desde ahi todo cambio de stock deja
    su movimiento y la suma del kardex da el stock.
    """
    with get_conn() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS proveedores (
              id INTEGER PRIMARY KEY,
              nombre TEXT NOT NULL UNIQUE COLLATE NOCASE,
              rut TEXT,
              telefono TEXT,
              contacto TEXT,
              correo TEXT,
              sitio_web TEXT,
              direccion TEXT,
              notas TEXT,
              activo INTEGER NOT NULL DEFAULT 1
            )""")
        con.execute("""
            CREATE TABLE IF NOT EXISTS compras (
              id INTEGER PRIMARY KEY,
              proveedor_id INTEGER REFERENCES proveedores(id),
              user_id INTEGER NOT NULL REFERENCES users(id),
              creado_en TEXT NOT NULL,
              documento TEXT,
              total INTEGER NOT NULL,
              estado TEXT NOT NULL DEFAULT 'vigente' CHECK (estado IN ('vigente', 'anulada')),
              anulada_en TEXT
            )""")
        con.execute("""
            CREATE TABLE IF NOT EXISTS compra_items (
              id INTEGER PRIMARY KEY,
              compra_id INTEGER NOT NULL REFERENCES compras(id),
              product_id INTEGER NOT NULL REFERENCES products(id),
              qty INTEGER NOT NULL CHECK (qty > 0),
              costo_unitario INTEGER NOT NULL CHECK (costo_unitario >= 0),
              line_total INTEGER NOT NULL,
              sale_mode TEXT NOT NULL DEFAULT 'unidad',
              UNIQUE (compra_id, product_id)
            )""")
        con.execute("CREATE INDEX IF NOT EXISTS idx_compra_items_compra ON compra_items(compra_id)")
        con.commit()
        if _table_has_column(con, "movimientos_stock", "id"):
            return
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        cur.execute("""
            CREATE TABLE movimientos_stock (
              id INTEGER PRIMARY KEY,
              product_id INTEGER NOT NULL REFERENCES products(id),
              creado_en TEXT NOT NULL,
              user_id INTEGER REFERENCES users(id),
              tipo TEXT NOT NULL CHECK (tipo IN ('saldo_inicial', 'compra', 'anulacion_compra', 'venta',
                                                 'anulacion_venta', 'devolucion', 'ajuste', 'merma')),
              qty INTEGER NOT NULL,
              saldo INTEGER NOT NULL,
              costo_unitario INTEGER,
              motivo TEXT,
              ref_tipo TEXT,
              ref_id INTEGER
            )""")
        cur.execute("CREATE INDEX idx_movimientos_stock_producto ON movimientos_stock(product_id, id)")
        cur.execute("""
            INSERT INTO movimientos_stock (product_id, creado_en, tipo, qty, saldo, costo_unitario, motivo)
            SELECT id, ?, 'saldo_inicial', stock, stock, purchase_price, 'Stock al activar el kardex'
            FROM products WHERE stock <> 0 AND name <> 'Producto común' ORDER BY id
        """, (datetime.now().strftime("%Y-%m-%d %H:%M:%S"),))
        con.commit()


def migrate_cajas_cliente_aq():
    """Fase AQ: cajas cliente registradas (cupos de la licencia). El orden de id es el de registro."""
    with get_conn() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS cajas_cliente (
              id INTEGER PRIMARY KEY,
              caja_id TEXT NOT NULL UNIQUE,
              nombre TEXT NOT NULL DEFAULT '',
              primera_vez TEXT NOT NULL,
              ultima_vez TEXT NOT NULL
            )""")
        con.commit()


def migrate_turnos_caja_id_ar():
    """Fase AR: identidad estable de la caja cliente del turno (su caja_id de la Fase AQ).
    NULL = Caja 1 local; los turnos historicos quedan NULL (no se reescriben ni se adivinan)."""
    with get_conn() as con:
        if not _column_exists(con, "turnos", "caja_id"):
            con.execute("ALTER TABLE turnos ADD COLUMN caja_id TEXT")
        con.execute("CREATE INDEX IF NOT EXISTS idx_turnos_abiertos ON turnos (user_id, caja_id) "
                    "WHERE cerrado_en IS NULL")
        con.commit()


def migrate_inventario_por_producto():
    """Inventario por producto: interruptor «Llevar inventario» en la ficha.
    Existentes quedan encendidos (DEFAULT 1). Índices para buscar en
    catálogos grandes sin recorrer toda la tabla. Idempotente."""
    with get_conn() as con:
        if not _column_exists(con, "products", "lleva_inventario"):
            con.execute("ALTER TABLE products ADD COLUMN lleva_inventario INTEGER NOT NULL DEFAULT 1")
        con.execute("CREATE INDEX IF NOT EXISTS idx_products_name ON products(name COLLATE NOCASE)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_products_barcode ON products(barcode)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_products_category ON products(category_id)")
        con.commit()


def migrate_codigo_corto_producto():
    """Código corto opcional, separado del código de barras.

    Los productos existentes quedan sin código corto. El índice único parcial
    protege la unicidad entre activos sin impedir reutilizar el código de un
    producto dado de baja. Las colisiones cruzadas con barcode las valida
    product_service dentro de la misma transacción de escritura.
    """
    with get_conn() as con:
        if not _column_exists(con, "products", "codigo_corto"):
            con.execute("ALTER TABLE products ADD COLUMN codigo_corto TEXT")
        con.execute(
            "UPDATE products SET codigo_corto = NULL "
            "WHERE codigo_corto IS NOT NULL AND TRIM(codigo_corto) = ''")
        con.execute(
            "UPDATE products SET codigo_corto = UPPER(TRIM(codigo_corto)) "
            "WHERE codigo_corto IS NOT NULL")
        con.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_products_codigo_corto_activos "
            "ON products(codigo_corto COLLATE NOCASE) "
            "WHERE is_active = 1 AND codigo_corto IS NOT NULL")
        con.commit()


def migrate_monto_fijo_peso():
    """Venta por monto («$1.000 de pan»): la línea guarda el monto exacto y
    los gramos calculados descuentan stock. Idempotente."""
    with get_conn() as con:
        for tabla in ("open_ticket_items", "sale_items"):
            if not _column_exists(con, tabla, "monto_fijo"):
                con.execute(f"ALTER TABLE {tabla} ADD COLUMN monto_fijo INTEGER")
        con.commit()


def migrate_operaciones_api():
    """QA fase 2: identificadores de operaciones ya aplicadas por la API, con su resultado. Idempotente.
    AUTOINCREMENT: el orden de llegada decide que se poda, y un id no se reutiliza."""
    with get_conn() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS operaciones_api (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              op_id TEXT NOT NULL UNIQUE,
              huella TEXT NOT NULL,
              user_id INTEGER NOT NULL,
              caja_id TEXT NOT NULL,
              status INTEGER NOT NULL,
              resultado TEXT NOT NULL,
              creado_en INTEGER NOT NULL
            )
        """)
        con.commit()


def migrate_ventas_op_id():
    """0.2.12: identificador de la operacion que creo cada venta. operaciones_api se poda a los 30 dias; aqui
    queda para siempre, porque una venta sin conexion puede llegar mucho despues. Idempotente."""
    with get_conn() as con:
        if not _column_exists(con, "sales", "op_id"):
            con.execute("ALTER TABLE sales ADD COLUMN op_id TEXT")
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sales_op_id ON sales(op_id) WHERE op_id IS NOT NULL")
        con.commit()


def migrate_turnos_sin_caja1():
    """0.2.12: turnos.op_id y op_cierre identifican la apertura y el cierre, para que un reintento o uno hecho sin
    conexion valga una sola vez. por_enviar_cierre (JSON): ventas que faltaban por llegar al cerrar. Idempotente."""
    with get_conn() as con:
        for col in ("op_id", "op_cierre", "por_enviar_cierre"):
            if not _column_exists(con, "turnos", col):
                con.execute(f"ALTER TABLE turnos ADD COLUMN {col} TEXT")
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_turnos_op_id ON turnos(op_id) WHERE op_id IS NOT NULL")
        con.commit()


def migrate_borrados():
    """0.2.17: lo que se borra de los tickets (core/borrados_service.py). Sin claves foraneas a proposito: el registro
    sobrevive a lo que nombra y nunca impide borrar. Idempotente."""
    with get_conn() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS borrados (
              id INTEGER PRIMARY KEY,
              grupo TEXT NOT NULL,
              tipo TEXT NOT NULL,
              fecha TEXT NOT NULL,
              user_id INTEGER,
              user_nombre TEXT,
              caja TEXT NOT NULL,
              caja_id TEXT,
              ticket TEXT,
              product_id INTEGER,
              producto TEXT,
              qty INTEGER NOT NULL DEFAULT 0,
              sale_mode TEXT,
              monto INTEGER NOT NULL DEFAULT 0,
              sin_conexion INTEGER NOT NULL DEFAULT 0
            )""")
        con.execute("CREATE INDEX IF NOT EXISTS idx_borrados_fecha ON borrados(fecha)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_borrados_grupo ON borrados(grupo)")
        con.commit()


def migrate_users_pin_propio():
    """0.2.17: pin_propio=1 cuando el cajero creo su PIN. El pin_hash solo no lo dice: las bases anteriores a la
    0.2.3 guardan PIN de cajeros que nadie recuerda. Idempotente."""
    with get_conn() as con:
        if not _column_exists(con, "users", "pin_propio"):
            con.execute("ALTER TABLE users ADD COLUMN pin_propio INTEGER NOT NULL DEFAULT 0")
            con.commit()


def migrate_propina():
    """Propina opcional: sales.propina aparte del total de productos. Idempotente."""
    with get_conn() as con:
        if not _column_exists(con, "sales", "propina"):
            con.execute("ALTER TABLE sales ADD COLUMN propina INTEGER NOT NULL DEFAULT 0")
        con.commit()


def migrate_propina_por_medio():
    """0.2.9: propina de cada pagador (venta_pagos) y propina devuelta (devoluciones, y movimientos_caja
    al anular desde otro turno). turnos.medios_cierre guarda en JSON lo informado al cerrar, para que
    el historial no cambie despues; NULL en los turnos anteriores. Idempotente."""
    with get_conn() as con:
        for tabla in ("venta_pagos", "devoluciones", "movimientos_caja"):
            if not _column_exists(con, tabla, "propina"):
                con.execute(f"ALTER TABLE {tabla} ADD COLUMN propina INTEGER NOT NULL DEFAULT 0")
        if not _column_exists(con, "turnos", "medios_cierre"):
            con.execute("ALTER TABLE turnos ADD COLUMN medios_cierre TEXT")
        con.commit()


def migrate_proveedores_ficha():
    """Ficha de proveedores: contacto, correo, sitio, dirección y notas. Idempotente."""
    with get_conn() as con:
        for columna in ("contacto", "correo", "sitio_web", "direccion", "notas"):
            if not _column_exists(con, "proveedores", columna):
                con.execute(f"ALTER TABLE proveedores ADD COLUMN {columna} TEXT")
        con.commit()


def migrate_clientes_notas_ticket():
    """Cliente opcional del ticket: notas en clientes_fiado y cliente en
    open_tickets (cada ticket/mesa lleva el suyo). Idempotente."""
    with get_conn() as con:
        if not _column_exists(con, "clientes_fiado", "notas"):
            con.execute("ALTER TABLE clientes_fiado ADD COLUMN notas TEXT")
        if not _column_exists(con, "open_tickets", "cliente_fiado_id"):
            con.execute("ALTER TABLE open_tickets ADD COLUMN cliente_fiado_id "
                        "INTEGER REFERENCES clientes_fiado(id)")
        con.commit()


def migrate_users_rol_developer():
    """Rol developer (solo Boleta electrónica): las bases anteriores tienen el
    CHECK de roles sin él; se reconstruye users conservando ids y datos."""
    with get_conn() as con:
        fila = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone()
        if fila and "'developer'" not in (fila[0] or ""):
            con.execute("PRAGMA foreign_keys=OFF;")
            con.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE users_new (
              id INTEGER PRIMARY KEY,
              nombre TEXT NOT NULL UNIQUE,
              rol TEXT NOT NULL CHECK (rol IN ('admin', 'cajero', 'developer')),
              pin_hash TEXT NOT NULL,
              activo INTEGER NOT NULL DEFAULT 1
            );
            INSERT INTO users_new (id, nombre, rol, pin_hash, activo)
              SELECT id, nombre, rol, pin_hash, activo FROM users;
            DROP TABLE users;
            ALTER TABLE users_new RENAME TO users;
            COMMIT;
            """)
            con.execute("PRAGMA foreign_keys=ON;")
        con.execute("CREATE INDEX IF NOT EXISTS idx_users_nombre ON users (nombre)")
        con.commit()


def migrate_developer_oculto():
    """El código crea solo el Developer oculto (solo Boleta electrónica),
    sin PIN utilizable: fila inactiva con pin_pendiente=1 y hash aleatorio
    que no calza con ningún PIN. Sofia define el PIN al instalar (o después
    entrando como Developer) y recién ahí se activa. Nada de PIN en el
    código. Idempotente: no duplica ni pisa un Developer ya activado.
    Solo se crea cuando ya existe admin (en instalación nueva, al crearlo),
    para no impedir crear el primer administrador."""
    with get_conn() as con:
        if not _column_exists(con, "users", "pin_pendiente"):
            con.execute("ALTER TABLE users ADD COLUMN pin_pendiente INTEGER NOT NULL DEFAULT 0")
        hay_admin = con.execute(
            "SELECT 1 FROM users WHERE rol = 'admin' AND activo = 1").fetchone()
        hay_developer = con.execute(
            "SELECT 1 FROM users WHERE rol = 'developer'").fetchone()
        nombre_ocupado = con.execute(
            "SELECT 1 FROM users WHERE nombre = 'Developer' COLLATE NOCASE").fetchone()
        if hay_admin and not hay_developer and not nombre_ocupado:
            con.execute(
                "INSERT INTO users (nombre, rol, pin_hash, activo, pin_pendiente) "
                "VALUES ('Developer', 'developer', ?, 0, 1)",
                (f"sin-pin${os.urandom(32).hex()}",))
        con.commit()


def migrate_envases_as():
    """Fase AS: envases retornables (tipos, deposito en tickets/ventas y devoluciones). Idempotente."""
    with get_conn() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS envase_tipos (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              nombre TEXT NOT NULL UNIQUE COLLATE NOCASE,
              deposito INTEGER NOT NULL CHECK (deposito > 0),
              activo INTEGER NOT NULL DEFAULT 1,
              creado_en TEXT NOT NULL
            )
        """)
        if not _column_exists(con, "products", "envase_tipo_id"):
            con.execute("ALTER TABLE products ADD COLUMN envase_tipo_id INTEGER REFERENCES envase_tipos(id)")
        if not _column_exists(con, "products", "envase_cantidad"):
            con.execute("ALTER TABLE products ADD COLUMN envase_cantidad INTEGER NOT NULL DEFAULT 1")
        if not _column_exists(con, "open_ticket_items", "envases_traidos"):
            con.execute("ALTER TABLE open_ticket_items ADD COLUMN envases_traidos INTEGER NOT NULL DEFAULT 0")
        con.execute("""
            CREATE TABLE IF NOT EXISTS open_ticket_devoluciones_envase (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              ticket_id INTEGER NOT NULL REFERENCES open_tickets(id) ON DELETE CASCADE,
              envase_tipo_id INTEGER NOT NULL REFERENCES envase_tipos(id),
              cantidad INTEGER NOT NULL CHECK (cantidad > 0),
              deposito_unitario INTEGER NOT NULL
            )
        """)
        if not _column_exists(con, "sales", "deposito_envases"):
            con.execute("ALTER TABLE sales ADD COLUMN deposito_envases INTEGER NOT NULL DEFAULT 0")
        if not _column_exists(con, "sales", "devolucion_envases"):
            con.execute("ALTER TABLE sales ADD COLUMN devolucion_envases INTEGER NOT NULL DEFAULT 0")
        if not _column_exists(con, "sale_items", "envase_tipo_id"):
            con.execute("ALTER TABLE sale_items ADD COLUMN envase_tipo_id INTEGER REFERENCES envase_tipos(id)")
        if not _column_exists(con, "sale_items", "envase_cantidad"):
            con.execute("ALTER TABLE sale_items ADD COLUMN envase_cantidad INTEGER NOT NULL DEFAULT 0")
        if not _column_exists(con, "sale_items", "envases_cobrados"):
            con.execute("ALTER TABLE sale_items ADD COLUMN envases_cobrados INTEGER NOT NULL DEFAULT 0")
        if not _column_exists(con, "sale_items", "envase_deposito"):
            con.execute("ALTER TABLE sale_items ADD COLUMN envase_deposito INTEGER NOT NULL DEFAULT 0")
        con.execute("""
            CREATE TABLE IF NOT EXISTS movimientos_envase (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              sale_id INTEGER REFERENCES sales(id),
              turno_id INTEGER NOT NULL REFERENCES turnos(id),
              user_id INTEGER NOT NULL REFERENCES users(id),
              caja TEXT NOT NULL,
              caja_id TEXT,
              fecha TEXT NOT NULL,
              envase_tipo_id INTEGER NOT NULL REFERENCES envase_tipos(id),
              operacion TEXT NOT NULL CHECK (operacion IN ('cobro', 'devolucion_ticket', 'devolucion_sola', 'anulacion')),
              cantidad INTEGER NOT NULL,
              deposito_unitario INTEGER NOT NULL,
              monto_total INTEGER NOT NULL
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_mov_envase_turno ON movimientos_envase(turno_id)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_mov_envase_sale ON movimientos_envase(sale_id)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_mov_envase_tipo ON movimientos_envase(envase_tipo_id)")
        con.commit()


def migrate_packs_at():
    """Fase AT: packs y productos compuestos. Idempotente.

    products gana 'es_pack'. La receta vive en pack_componentes
    (pack_id, componente_id, cantidad: unidades o gramos). pack_venta_componentes
    guarda el snapshot de cada venta de pack (sale_item_id, componente_id, qty,
    costo_unitario, line_total) para reversar exactamente lo vendido.
    Idempotente: no reconstruye tablas, solo añade donde falte.
    """
    with get_conn() as con:
        if not _column_exists(con, "products", "es_pack"):
            con.execute("ALTER TABLE products ADD COLUMN es_pack INTEGER NOT NULL DEFAULT 0")
        con.execute("""
            CREATE TABLE IF NOT EXISTS pack_componentes (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              pack_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
              componente_id INTEGER NOT NULL REFERENCES products(id),
              cantidad INTEGER NOT NULL CHECK (cantidad > 0),
              UNIQUE (pack_id, componente_id)
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_pack_componentes_pack ON pack_componentes(pack_id)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_pack_componentes_componente ON pack_componentes(componente_id)")
        con.execute("""
            CREATE TABLE IF NOT EXISTS pack_venta_componentes (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              sale_item_id INTEGER NOT NULL REFERENCES sale_items(id) ON DELETE CASCADE,
              componente_id INTEGER NOT NULL REFERENCES products(id),
              qty INTEGER NOT NULL,
              costo_unitario INTEGER NOT NULL,
              line_total INTEGER NOT NULL,
              sale_mode TEXT NOT NULL DEFAULT 'unidad'
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_pack_venta_componentes_item ON pack_venta_componentes(sale_item_id)")
        con.commit()


def migrate_movimientos_caja_ag():
    """Fase AG: entradas y salidas de efectivo del turno. Idempotente."""
    with get_conn() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS movimientos_caja (
              id INTEGER PRIMARY KEY,
              turno_id INTEGER NOT NULL REFERENCES turnos(id),
              user_id INTEGER NOT NULL REFERENCES users(id),
              creado_en TEXT NOT NULL,
              tipo TEXT NOT NULL CHECK (tipo IN ('entrada', 'salida')),
              monto INTEGER NOT NULL CHECK (monto > 0),
              motivo TEXT NOT NULL CHECK (length(trim(motivo)) > 0),
              estado TEXT NOT NULL DEFAULT 'vigente' CHECK (estado IN ('vigente', 'anulado')),
              anulado_por INTEGER REFERENCES users(id),
              anulado_en TEXT
            )""")
        con.execute("CREATE INDEX IF NOT EXISTS idx_movimientos_caja_turno ON movimientos_caja(turno_id)")
        # QA 0.2.2: un reembolso por anulacion es una salida con su medio
        # (efectivo/tarjeta/transferencia) y, si era fiado con abonos, el
        # cliente al que se le devolvio. Los movimientos de siempre quedan
        # en efectivo y sin venta ni cliente.
        for col, ddl in (("medio", "TEXT NOT NULL DEFAULT 'efectivo'"),
                         ("sale_id", "INTEGER REFERENCES sales(id)"),
                         ("cliente_fiado_id", "INTEGER REFERENCES clientes_fiado(id)")):
            if not _column_exists(con, "movimientos_caja", col):
                con.execute(f"ALTER TABLE movimientos_caja ADD COLUMN {col} {ddl}")
        con.commit()


def migrate_descuentos_ah():
    """Fase AH: descuento al total de la venta, prorrateado por linea. Idempotente;
    las ventas anteriores quedan con descuento 0."""
    with get_conn() as con:
        for tabla, col, ddl in (
            ("sales", "descuento", "INTEGER NOT NULL DEFAULT 0"),
            ("sales", "descuento_motivo", "TEXT"),
            ("sales", "descuento_autorizado_por", "INTEGER REFERENCES users(id)"),
            ("sale_items", "descuento_linea", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if not _column_exists(con, tabla, col):
                con.execute(f"ALTER TABLE {tabla} ADD COLUMN {col} {ddl}")
        con.commit()


def migrate_historial_ai():
    """Fase AI: lo cobrado con tarjeta queda guardado al cerrar el turno. Idempotente;
    los turnos anteriores quedan en NULL (el historial lo calcula y lo marca)."""
    with get_conn() as con:
        if not _column_exists(con, "turnos", "tarjeta_total"):
            con.execute("ALTER TABLE turnos ADD COLUMN tarjeta_total INTEGER")
        con.commit()


def migrate_redondeo_aj():
    """Fase AJ: redondeo legal del efectivo, con signo. Idempotente; lo anterior queda en 0.
    devoluciones.redondeo es la parte del redondeo de la venta que se devuelve: asi el detalle
    por linea (y su nota de credito) sigue sin redondeo y la suma de devoluciones cierra exacta."""
    with get_conn() as con:
        for tabla in ("sales", "devoluciones"):
            if not _column_exists(con, tabla, "redondeo"):
                con.execute(f"ALTER TABLE {tabla} ADD COLUMN redondeo INTEGER NOT NULL DEFAULT 0")
        con.commit()


def migrate_fotos_al():
    """Fase AL: products.foto guarda solo el hash de la foto (NULL = sin foto). Idempotente."""
    with get_conn() as con:
        if not _column_exists(con, "products", "foto"):
            con.execute("ALTER TABLE products ADD COLUMN foto TEXT")
        con.commit()


def migrate_dividir_am():
    """Fase AM: pagos de una venta dividida por monto (un pagador por fila). Idempotente; las
    ventas sin filas aqui se suman desde sus campos de siempre (pay_method, monto_efectivo...)."""
    with get_conn() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS venta_pagos (
              id INTEGER PRIMARY KEY,
              sale_id INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
              orden INTEGER NOT NULL,
              medio TEXT NOT NULL,
              monto INTEGER NOT NULL
            )""")
        con.execute("CREATE INDEX IF NOT EXISTS idx_venta_pagos_sale ON venta_pagos(sale_id)")
        con.commit()


def _backup_fotos(db_path):
    """Fase AL: copia las fotos nuevas a respaldos/fotos/<hash>.jpg. El nombre es el hash del
    contenido: una foto ya respaldada no se vuelve a copiar, y no se podan (pesan poco)."""
    try:
        src = os.path.join(os.path.dirname(db_path), "fotos")
        if not os.path.isdir(src):
            return
        dst = os.path.join(os.path.dirname(db_path), "respaldos", "fotos")
        os.makedirs(dst, exist_ok=True)
        ya = set(os.listdir(dst))
        for f in os.listdir(src):
            if f.endswith(".jpg") and f not in ya:
                shutil.copyfile(os.path.join(src, f), os.path.join(dst, f + ".tmp"))
                os.replace(os.path.join(dst, f + ".tmp"), os.path.join(dst, f))
    except Exception as e:
        registro_errores.registrar("Respaldo diario de las fotos", e)


def _backup_db_if_exists(db_path):
    """Crea un respaldo diario de la base existente antes de tocarla.

    - Carpeta respaldos/ junto a la base (~/MiPOS/respaldos/).
    - Copia con Connection.backup a respaldos/cerveceria-<AAAA-MM-DD>.db.
    - No duplica si el respaldo de hoy ya existe.
    - Podar: conserva solo los 14 más recientes, borra los demás.
    - Un fallo del respaldo nunca impide el arranque (captura y sigue).
    """
    if not os.path.exists(db_path):
        return
    _backup_fotos(db_path)
    backup_path = None
    try:
        backup_dir = os.path.join(os.path.dirname(db_path), "respaldos")
        os.makedirs(backup_dir, exist_ok=True)
        today = datetime.now().strftime("%Y-%m-%d")
        backup_path = os.path.join(backup_dir, f"cerveceria-{today}.db")
        if os.path.exists(backup_path):
            return  # el respaldo de hoy ya existe, no se repite
        src = sqlite3.connect(db_path)
        try:
            dst = sqlite3.connect(backup_path)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        backup_path = None  # respaldo completo: un fallo de la poda no debe borrarlo
        # Conservar solo los 14 respaldos más recientes (el nombre ordena por fecha)
        respaldos = sorted(
            f for f in os.listdir(backup_dir)
            if f.startswith("cerveceria-") and f.endswith(".db")
        )
        for viejo in respaldos[:-14]:
            os.remove(os.path.join(backup_dir, viejo))
    except Exception as e:
        registro_errores.registrar("Respaldo diario de la base", e)  # la app sigue arrancando
        if backup_path and os.path.exists(backup_path):
            try:
                os.remove(backup_path)  # no dejar un respaldo a medias
            except OSError:
                pass


def backup_diario_if_needed():
    """Crea un respaldo diario de la base existente si no existe el de hoy.
    Mismo comportamiento que el respaldo automático del arranque."""
    _backup_db_if_exists(DB_PATH)


def bootstrap():
    # Respaldo automático de la base existente ANTES de crear tablas/migrar
    _backup_db_if_exists(DB_PATH)
    migrar()


def migrar():
    """Crea tablas y corre las migraciones idempotentes sobre la base de get_conn().
    Fase AO: separada de bootstrap para migrar la copia de un respaldo antes de usarla."""
    # Crear estructura base
    with get_conn() as con:
        con.executescript(DDL)
        con.commit()
    # Migraciones idempotentes
    migrate_products_strip_format_active()
    migrate_sales_add_created_at_if_missing()
    migrate_open_ticket_items_add_display_name_if_missing()
    migrate_open_ticket_items_add_gain_per_unit_if_missing()
    migrate_sale_items_add_display_name_if_missing()
    migrate_sale_items_add_gain_per_unit_if_missing()
    migrate_sale_items_add_gain_frozen_if_missing()
    migrate_sales_add_annulled_at_if_missing()
    migrate_tables_columns_if_missing()
    migrate_products_add_stock_columns_if_missing()
    migrate_products_add_is_active_if_missing()
    migrate_products_add_category_id_if_missing()
    migrate_products_barcode_unico_entre_activos()
    migrate_sales_add_mixto_columns_if_missing()
    # Despues de la reconstruccion de products de la Fase AB.
    migrate_sale_mode_ae()
    migrate_dte_documentos_aa()
    migrate_dte_documentos_af_una_nota_por_venta()
    migrate_devoluciones_af()
    migrate_compras_ad()
    migrate_fotos_al()
    migrate_dividir_am()
    
    # Migración sales.user_id y tabla users
    with get_conn() as con:
        if not _column_exists(con, "sales", "user_id"):
            con.execute("ALTER TABLE sales ADD COLUMN user_id INTEGER REFERENCES users(id);")
        con.execute("""
            CREATE TABLE IF NOT EXISTS users (
              id INTEGER PRIMARY KEY,
              nombre TEXT NOT NULL UNIQUE,
              rol TEXT NOT NULL CHECK (rol IN ('admin', 'cajero', 'developer')),
              pin_hash TEXT NOT NULL,
              activo INTEGER NOT NULL DEFAULT 1,
              pin_pendiente INTEGER NOT NULL DEFAULT 0
            );
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_users_nombre ON users (nombre);")
        con.execute("""
            CREATE TABLE IF NOT EXISTS turnos (
              id INTEGER PRIMARY KEY,
              user_id INTEGER NOT NULL REFERENCES users(id),
              caja TEXT NOT NULL DEFAULT 'Caja 1',
              fondo_inicial INTEGER NOT NULL DEFAULT 0,
              abierto_en TEXT NOT NULL,
              cerrado_en TEXT,
              efectivo_contado INTEGER,
              efectivo_esperado INTEGER,
              diferencia INTEGER,
              cerrado_por INTEGER REFERENCES users(id)
            );
        """)
        if not _column_exists(con, "sales", "turno_id"):
            con.execute("ALTER TABLE sales ADD COLUMN turno_id INTEGER REFERENCES turnos(id);")
        # Fase Z: fiados. El saldo se calcula (ventas fiadas no anuladas - abonos), no se guarda.
        con.execute("""
            CREATE TABLE IF NOT EXISTS clientes_fiado (
              id INTEGER PRIMARY KEY,
              nombre TEXT NOT NULL UNIQUE COLLATE NOCASE,
              telefono TEXT,
              notas TEXT,
              activo INTEGER NOT NULL DEFAULT 1
            );
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS abonos (
              id INTEGER PRIMARY KEY,
              cliente_fiado_id INTEGER NOT NULL REFERENCES clientes_fiado(id),
              monto INTEGER NOT NULL CHECK (monto > 0),
              medio TEXT NOT NULL CHECK (medio IN ('efectivo', 'tarjeta')),
              user_id INTEGER NOT NULL REFERENCES users(id),
              turno_id INTEGER REFERENCES turnos(id),
              creado_en TEXT NOT NULL
            );
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_abonos_cliente ON abonos (cliente_fiado_id);")
        if not _column_exists(con, "sales", "cliente_fiado_id"):
            con.execute("ALTER TABLE sales ADD COLUMN cliente_fiado_id INTEGER REFERENCES clientes_fiado(id);")
        con.commit()
    migrate_movimientos_caja_ag()  # despues de turnos y users
    migrate_descuentos_ah()
    migrate_historial_ai()
    migrate_redondeo_aj()
    migrate_cajas_cliente_aq()
    migrate_turnos_caja_id_ar()
    migrate_envases_as()
    migrate_packs_at()
    migrate_propina()
    migrate_proveedores_ficha()
    migrate_clientes_notas_ticket()
    migrate_users_rol_developer()
    migrate_developer_oculto()
    migrate_inventario_por_producto()
    migrate_codigo_corto_producto()
    migrate_monto_fijo_peso()
    migrate_operaciones_api()
    migrate_propina_por_medio()
    migrate_ventas_op_id()
    migrate_turnos_sin_caja1()
    migrate_borrados()
    migrate_users_pin_propio()

    ensure_common_product_exists()
    with get_conn() as con:
        con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

