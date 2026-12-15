# core/foto_service.py
"""Fase AL: foto opcional de cada producto.

La Caja 1 (o la caja standalone) guarda las fotos en <carpeta de la base>/fotos/<hash>.jpg.
El hash es el sha256 del archivo ya procesado y es lo unico que se guarda en products.foto:
nunca una ruta del PC. Las cajas cliente las piden por hash a la API y las guardan en cache.
"""
import hashlib
import io
import os
import re
import tempfile

from PIL import Image, ImageOps, UnidentifiedImageError

from core import db_manager, session
from core.licencia import exigir_escritura

MAX_BYTES = 10 * 1024 * 1024      # archivo subido
MAX_LADO_ENTRADA = 12000          # px por lado de la imagen original
MAX_PIXELES_ENTRADA = 50_000_000
LADO_FINAL = 800                  # px por lado de la foto guardada
FORMATOS = {"JPEG", "PNG", "WEBP"}
_HASH = re.compile(r"^[0-9a-f]{64}$")
MSG_NO_SIRVE = "La imagen no se puede usar"


def carpeta():
    return os.path.join(os.path.dirname(db_manager.DB_PATH), "fotos")


def es_hash(h):
    return isinstance(h, str) and bool(_HASH.match(h))


def ruta(h, base=None):
    """Ruta del archivo de la foto `h` si existe; None si el hash es invalido o no esta."""
    if not es_hash(h):
        return None
    p = os.path.join(base or carpeta(), h + ".jpg")
    return p if os.path.isfile(p) else None


def leer(h):
    """Bytes de la foto `h`, o None si no hay (sin foto, hash invalido o archivo borrado)."""
    p = ruta(h)
    if not p:
        return None
    try:
        with open(p, "rb") as f:
            return f.read()
    except OSError:
        return None


def procesar(data):
    """Bytes de JPG/PNG/WebP -> JPEG optimizado de max 800 px por lado, con la orientacion EXIF aplicada.
    ValueError con un mensaje entendible si no sirve."""
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValueError(f"{MSG_NO_SIRVE}: el archivo está vacío.")
    if len(data) > MAX_BYTES:
        raise ValueError(f"{MSG_NO_SIRVE}: pesa más de {MAX_BYTES // (1024 * 1024)} MB.")
    try:
        img = Image.open(io.BytesIO(data))
        if img.format not in FORMATOS:
            raise ValueError(f"{MSG_NO_SIRVE}: solo se aceptan JPG, PNG o WebP.")
        w, h = img.size
        if max(w, h) > MAX_LADO_ENTRADA or w * h > MAX_PIXELES_ENTRADA:
            raise ValueError(f"{MSG_NO_SIRVE}: es demasiado grande ({w}×{h} px).")
        img.load()
        img = ImageOps.exif_transpose(img)
        img.thumbnail((LADO_FINAL, LADO_FINAL), Image.LANCZOS)
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            fondo = Image.new("RGB", img.size, "white")  # la transparencia queda sobre blanco
            fondo.paste(img, mask=img.getchannel("A"))
            img = fondo
        elif img.mode != "RGB":
            img = img.convert("RGB")
        out = io.BytesIO()
        img.save(out, "JPEG", quality=85, optimize=True)
        return out.getvalue()
    except ValueError:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError):
        raise ValueError(f"{MSG_NO_SIRVE}: el archivo no es una imagen válida o está dañado.") from None


def escribir_atomico(path, data):
    """Escribe a un temporal en la misma carpeta y lo renombra: nunca queda un archivo a medias."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def guardar(data):
    """Procesa y guarda la foto; devuelve su hash. Si ya existe, no la reescribe."""
    final = procesar(data)
    h = hashlib.sha256(final).hexdigest()
    if not ruta(h):
        escribir_atomico(os.path.join(carpeta(), h + ".jpg"), final)
    return h


def _borrar_si_huerfana(con, h):
    """Borra el archivo si ningun producto lo usa (otra foto igual puede ser de otro producto)."""
    if h and not con.execute("SELECT 1 FROM products WHERE foto=? LIMIT 1", (h,)).fetchone():
        p = ruta(h)
        if p:
            try:
                os.remove(p)
            except OSError:
                pass  # queda un archivo de sobra; no afecta a nadie


def _cambiar(product_id, nuevo, user_id):
    exigir_escritura()
    session.exigir_admin_de(user_id)
    with db_manager.get_conn() as con:
        row = con.execute("SELECT name, foto FROM products WHERE id=?", (int(product_id),)).fetchone()
        if row is None:
            raise ValueError("El producto no existe.")
        if row[0].strip().lower() == "producto común":
            raise ValueError("Producto común no lleva foto.")
        con.execute("UPDATE products SET foto=? WHERE id=?", (nuevo, int(product_id)))
        con.commit()
        if row[1] != nuevo:
            _borrar_si_huerfana(con, row[1])


def set_foto(product_id, data, user_id=None):
    """Solo admin. Guarda la foto (validada y procesada) y la asigna al producto. Devuelve el hash."""
    exigir_escritura()
    session.exigir_admin_de(user_id)
    h = guardar(data)
    try:
        _cambiar(product_id, h, user_id)
    except BaseException:
        with db_manager.get_conn() as con:
            _borrar_si_huerfana(con, h)  # el producto no cambio: no dejar el archivo nuevo suelto
        raise
    return h


def quitar_foto(product_id, user_id=None):
    """Solo admin. El producto queda sin foto."""
    _cambiar(product_id, None, user_id)
