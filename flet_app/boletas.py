"""Mi POS en Flet - Boletas (comprobante interno de venta).

Genera el comprobante de una venta ya cobrada y lo:
- guarda como PDF (fpdf2), para adjuntarlo o archivarlo;
- imprime en una impresora de Windows (dibujo GDI con pywin32: sirve para
  cualquier impresora con driver, incluidas termicas y "Microsoft Print to
  PDF");
- imprime en una termica ESC/POS, por su cola de Windows (RAW) o por red
  (TCP, normalmente puerto 9100);
- envia por correo: SMTP con la cuenta configurada (PDF adjunto) o abriendo
  el programa de correo con un enlace mailto (sin adjunto: mailto no lo
  permite, va el detalle en el cuerpo).

IMPORTANTE: es un comprobante INTERNO, no una boleta electronica del SII.
El documento lo dice explicitamente para que no se confunda.

No modifica core/: lee la venta con db_manager.get_conn y sales_service.
pywin32 se importa solo cuando hace falta, asi los tests corren sin el.
"""

import base64
import math
import os
import re
import smtplib
import socket
import ssl
import threading
import textwrap
from email.message import EmailMessage
from urllib.parse import quote

from core import config as core_config
from core import db_manager
from core import dte_service as dte
from core import registro_errores
from core import sales_service as ss
from core.utils_format import fmt_fecha_hora, fmt_money, fmt_rut
from core.venta_peso import fmt_qty

PAY_LABELS = {
    "efectivo": "Efectivo",
    "credito": "Tarjeta de crédito",
    "debito": "Tarjeta de débito",
    "transferencia": "Transferencia",
    "fiado": "Fiado",
    "mixto": "Mixto (efectivo + tarjeta)",
    "dividido": "Cuenta dividida",
}

DOC_TITLE = "Comprobante de venta"
DOC_DISCLAIMER = "No válido como boleta tributaria"
THANKS = "¡Gracias por su compra!"
DTE_SIMULADO = "DOCUMENTO SIMULADO — SIN VALOR TRIBUTARIO"

# Columnas de texto por ancho de papel (fuente monoespaciada estandar).
COLS_BY_PAPER = {58: 32, 80: 42}

# "windows" es lo recomendado: sirve para cualquier impresora de boletas
# con su driver instalado. Los modos ESC/POS hablan directo con la termica
# (mas rapido y con corte de papel) y son para quien sabe que la tiene asi.
PRINT_MODES = {
    "windows": "Impresora de Windows (recomendado)",
    "escpos_windows": "Térmica ESC/POS por USB (avanzado)",
    "escpos_red": "Térmica ESC/POS por red/IP (avanzado)",
}

DEFAULT_BOLETA_CFG = {
    "print_mode": "windows",
    "printer": "",
    "host": "",
    "port": 9100,
    "paper_mm": 80,
    "abrir_cajon": False,  # 0.2.19: por caja, junto a su impresora
}

# El correo es opcional y viene apagado: solo se ofrece si se activa en
# Configuracion.
DEFAULT_SMTP_CFG = {
    "enabled": False,
    "host": "smtp.gmail.com",
    "port": 587,
    "security": "starttls",  # "starttls" o "ssl"
    "user": "",
    "sender": "",
    "password_dpapi": "",
}

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class BoletaError(Exception):
    """Error con mensaje en espanol listo para mostrar a la cajera."""


# ---------- Formato ----------
def is_valid_email(address):
    return bool(EMAIL_RE.match((address or "").strip()))


# ---------- Configuracion ----------
def _load_config_copy():
    """Copia de la configuracion.

    core.config.load_config() devuelve el mismo dict DEFAULT_CONFIG cuando
    aun no existe config.json: modificarlo lo cambiaria para todo el
    programa. Por eso aqui siempre se trabaja sobre una copia.
    """
    return dict(core_config.load_config())


def load_settings():
    """(config completa, boleta, smtp) con valores por defecto aplicados."""
    cfg = _load_config_copy()
    boleta = {**DEFAULT_BOLETA_CFG, **(cfg.get("boleta") or {})}
    smtp = {**DEFAULT_SMTP_CFG, **(cfg.get("smtp") or {})}
    return cfg, boleta, smtp


def save_settings(boleta=None, smtp=None):
    cfg = _load_config_copy()
    if boleta is not None:
        cfg["boleta"] = {**DEFAULT_BOLETA_CFG, **boleta}
    if smtp is not None:
        cfg["smtp"] = {**DEFAULT_SMTP_CFG, **smtp}
    core_config.save_config(cfg)


def boletas_dir():
    path = os.path.join(core_config.USER_DATA_DIR, "boletas")
    os.makedirs(path, exist_ok=True)
    return path


# ---------- Contrasena SMTP (DPAPI de Windows) ----------
def protect_password(plain):
    """Cifra la contrasena con DPAPI (solo este usuario de Windows la lee)."""
    if not plain:
        return ""
    import win32crypt  # pywin32

    blob = win32crypt.CryptProtectData(plain.encode("utf-8"), "MiPOS SMTP", None, None, None, 0)
    return base64.b64encode(blob).decode("ascii")


def unprotect_password(stored):
    if not stored:
        return ""
    import win32crypt  # pywin32

    _desc, data = win32crypt.CryptUnprotectData(base64.b64decode(stored), None, None, None, 0)
    return data.decode("utf-8")


# ---------- Datos del comprobante ----------
def get_sale(sale_id):
    with db_manager.get_conn() as con:
        cur = con.cursor()
        cur.execute(
            "SELECT id, created_at, subtotal, total, pay_method, status, COALESCE(descuento, 0), descuento_motivo, "
            "COALESCE(redondeo, 0), COALESCE(deposito_envases, 0), COALESCE(devolucion_envases, 0), propina, "
            "monto_efectivo, monto_tarjeta "
            "FROM sales WHERE id=?",
            (int(sale_id),),
        )
        r = cur.fetchone()
    if not r:
        return None
    return {
        "id": r[0],
        "created_at": r[1],
        "subtotal": r[2],
        "total": r[3],
        "pay_method": r[4],
        "status": r[5],
        "descuento": int(r[6]),
        "descuento_motivo": r[7],
        "redondeo": int(r[8]),
        "deposito_envases": int(r[9]),
        "devolucion_envases": int(r[10]),
        "propina": int(r[11]),
        "monto_efectivo": r[12],
        "monto_tarjeta": r[13],
    }


def build_receipt(sale_id, received=None, cfg=None):
    """Datos del comprobante de una venta cobrada.

    received: monto recibido en efectivo (no se guarda en la base; solo se
    conoce al cobrar). Si se pasa, el comprobante muestra recibido y vuelto.
    """
    sale = get_sale(sale_id)
    if sale is None:
        raise BoletaError(f"No existe la venta {sale_id}.")
    if cfg is None:
        cfg = _load_config_copy()
    items = ss.items_de_venta(sale_id)
    total = int(sale["total"] or 0)
    method = sale["pay_method"] or "efectivo"
    data = {
        # str(): un telefono escrito como numero en config.json no debe romper el comprobante.
        "business_name": str(cfg.get("business_name") or "Mi POS").strip() or "Mi POS",
        "logo_b64": core_config.logo_b64(cfg),
        "rut": fmt_rut(cfg.get("rut")) if cfg.get("comprobante_rut", True) else "",  # opcional
        "address": str(cfg.get("address") or "").strip(),
        "phone": str(cfg.get("phone") or "").strip(),
        "sale_id": sale["id"],
        "created_at": sale["created_at"] or "",
        "items": [
            {
                "name": i["product_name"],
                "qty": int(i["qty"]),
                "unit_price": int(i["unit_price"]),
                "line_total": int(i["line_total"]),
                # Fase AE: en 'peso' qty son gramos y unit_price es por kilo.
                "sale_mode": i.get("sale_mode") or "unidad",
            }
            for i in items
        ],
        "subtotal": int(sale["subtotal"] or 0),
        "descuento": sale["descuento"],
        "descuento_motivo": sale["descuento_motivo"],
        "redondeo": sale["redondeo"],
        # Fase AS: depositos y devoluciones de envase, cada uno en su linea (fuera de los productos).
        "deposito_envases": sale["deposito_envases"],
        "devolucion_envases": sale["devolucion_envases"],
        "propina": sale["propina"],
        "total": total,
        "pay_method": method,
        "pay_label": PAY_LABELS.get(method, method),
        "received": None,
        "change": None,
        # Fase AM: pagadores de una venta dividida por monto ([] en las demas).
        "pagos": ss.pagos_de_venta(sale_id),
        "mixto": ([["Efectivo", int(sale["monto_efectivo"] or 0)], ["Tarjeta", int(sale["monto_tarjeta"] or 0)]]
                  if method == "mixto" else []),
    }
    doc = dte.documento_de_venta(sale["id"])
    data["dte_estado"] = doc["estado"] if doc else None
    data["dte_folio"] = doc["folio"] if doc and doc["estado"] == "emitida" else None
    if method == "efectivo" and received is not None and int(received) >= total:
        data["received"] = int(received)
        data["change"] = int(received) - total
    return data


def receipt_sin_caja1(venta, cfg, received=None):
    """build_receipt() de una venta hecha sin conexion (core/cola_ventas.py), con los datos de la copia."""
    total, method = venta["total"], venta["pay_method"]
    data = {
        "business_name": str(cfg.get("business_name") or "Mi POS").strip() or "Mi POS",
        "logo_b64": core_config.logo_b64(cfg),
        "rut": fmt_rut(cfg.get("rut")) if cfg.get("comprobante_rut", True) else "",
        "address": str(cfg.get("address") or "").strip(), "phone": str(cfg.get("phone") or "").strip(),
        "sale_id": None, "created_at": venta["fecha"],
        "items": [{k: ln[k] for k in ("name", "qty", "unit_price", "line_total", "sale_mode")} for ln in venta["lineas"]],
        "subtotal": venta["subtotal"], "descuento": 0, "descuento_motivo": None, "redondeo": venta["redondeo"],
        "deposito_envases": 0, "devolucion_envases": 0, "propina": 0, "total": total,
        "pay_method": method, "pay_label": PAY_LABELS[method], "received": None, "change": None, "pagos": [],
        "mixto": ([["Efectivo", venta["monto_efectivo"]], ["Tarjeta", venta["monto_tarjeta"]]]
                  if method == "mixto" else []),
        "dte_estado": None, "dte_folio": None,
    }
    if method == "efectivo" and received is not None and int(received) >= total:
        data.update(received=int(received), change=int(received) - total)
    return data


def _juntar(partes, cols):
    """Une los datos del negocio con « · »; si no caben, baja de linea entre dato y dato."""
    lineas = []
    for parte in partes:
        for trozo in textwrap.wrap(parte, cols):
            if lineas and trozo == parte and len(lineas[-1]) + 3 + len(trozo) <= cols:
                lineas[-1] += " · " + trozo
            else:
                lineas.append(trozo)
    return lineas


def receipt_blocks(data, cols=42):
    """Lineas del comprobante con estilo: (texto, estilo). Diseño compacto elegido por Sofia (0.2.10).

    Estilos: "big_center" (negocio), "small_center", "center", "left", "total", "rule" (punteado)
    y "thick" (grueso). Se usan igual para ESC/POS, impresora Windows, PDF y correo.
    No lleva el numero de venta en ninguna parte.
    """
    out = []

    def center(text, style="center"):
        for chunk in textwrap.wrap(text, cols):
            out.append((chunk.center(cols).rstrip(), style))

    def pair(left, right, style="left", sangria=0):
        """Texto a la izquierda y monto a la derecha. Un texto largo sigue abajo, sin entrar a la
        columna del monto y con `sangria` espacios: la continuacion del nombre de un producto
        queda bajo el nombre, no bajo la cantidad (0.2.20, foto de Sofia)."""
        primera, *resto = textwrap.wrap(left, max(1, cols - len(right) - 1),
                                        subsequent_indent=" " * sangria) or [""]
        out.append((primera + right.rjust(cols - len(primera)), style))
        out.extend((chunk, style) for chunk in resto)

    # Encabezado: solo los datos con valor. `or ""` cubre campos ausentes o null en config.json.
    def field(key):
        return str(data.get(key) or "").strip()

    center(field("business_name") or "Mi POS", "big_center")
    negocio = [f"RUT {field('rut')}" if field("rut") else "", field("address"), field("phone")]
    for linea in _juntar([x for x in negocio if x], cols):
        center(linea, "small_center")
    center(DOC_TITLE, "small_center")
    center(DOC_DISCLAIMER, "small_center")
    center(fmt_fecha_hora(data["created_at"]))
    out.append(("-" * cols, "rule"))
    for it in data["items"]:
        modo = it.get("sale_mode") or "unidad"
        cantidad = fmt_qty(it["qty"], modo)
        # En peso el nombre va primero (sangria 0); en unidad, tras el «N x ».
        pair(f"{it['name']} {cantidad}" if modo == "peso" else f"{cantidad} x {it['name']}",
             fmt_money(it["line_total"]), sangria=0 if modo == "peso" else len(cantidad) + 3)
    if any(data.get(k) for k in ("descuento", "redondeo", "deposito_envases", "devolucion_envases", "propina")):
        pair("Subtotal", fmt_money(data["subtotal"]))
    if data.get("descuento"):
        motivo = str(data.get("descuento_motivo") or "").strip()
        pair(f"Descuento ({motivo})" if motivo else "Descuento", "-" + fmt_money(data["descuento"]))
    if data.get("deposito_envases"):
        pair("Depósito envases", "+" + fmt_money(data["deposito_envases"]))
    if data.get("devolucion_envases"):
        pair("Devolución envases", "-" + fmt_money(data["devolucion_envases"]))
    if data.get("propina"):  # 0.2.9: detalle + propina = TOTAL a la vista
        pair("Propina", "+" + fmt_money(data["propina"]))
    if data.get("redondeo"):
        # Fase AJ: con signo; + delante si sube (fmt_money ya pone el - si baja).
        r = int(data["redondeo"])
        pair("Redondeo", ("+" if r > 0 else "") + fmt_money(r))
    out.append(("=" * cols, "thick"))
    pair("TOTAL", fmt_money(data["total"]), "total")
    if data["received"] is not None:
        out.append((f"{data['pay_label']} · Recibido {fmt_money(data['received'])}", "left"))
        out.append((f"Vuelto {fmt_money(data['change'])}", "left"))
    else:
        out.append((data["pay_label"], "left"))
    for nombre, monto in data.get("mixto") or []:
        pair(f"  {nombre}", fmt_money(monto))
    for p in data.get("pagos") or []:
        pair(f"  {p['orden']}. {PAY_LABELS.get(p['medio'], p['medio'])}", fmt_money(p["monto"]))
    center(THANKS)
    if data.get("dte_estado") == "simulada":
        center(DTE_SIMULADO)
    if data.get("dte_folio"):
        center(f"Boleta electrónica N° {data['dte_folio']}")
    return out


def receipt_text(data, cols=42):
    return "\n".join(text for text, _style in receipt_blocks(data, cols))


# ---------- Logo en el comprobante (0.2.13) ----------
def _logo_imagen(data, max_ancho_px, max_alto_px):
    """Logo en blanco y negro, acotado sin deformar, o None.

    Sin logo, corrupto o ilegible devuelve None y el comprobante sale como
    siempre: el logo nunca hace fallar la venta ni la impresion.
    """
    b64 = (data or {}).get("logo_b64") or ""
    if not b64:
        return None
    try:
        import io
        from PIL import Image
        img = Image.open(io.BytesIO(base64.b64decode(b64)))
        img.load()
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            fondo = Image.new("RGBA", img.size, (255, 255, 255, 255))
            img = Image.alpha_composite(fondo, img)
        img = img.convert("L")
        img.thumbnail((max_ancho_px, max_alto_px))
        return img.convert("1")  # blanco y negro para termica
    except Exception as exc:
        registro_errores.registrar("Leer el logo del comprobante", exc)
        return None


def _logo_mm(paper_mm):
    """(ancho max, alto max) en mm segun papel: acotado, sin gastar papel.

    0.2.20: un poco mas grande que en 0.2.13 (40x22 y 32x18): en el comprobante
    real el logo se veia chico y el texto dentro del logo no se leia.
    """
    return (38.0, 21.0) if int(paper_mm) <= 58 else (48.0, 26.0)


# ---------- PDF ----------
def nombre_archivo(data):
    """comprobante_24-12-2026_14-30-05.pdf: con la fecha de la venta, nunca con su numero."""
    sello = re.sub(r"[^0-9]+", "-", str(data.get("created_at") or "")).strip("-")
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})-?(.*)", sello)
    if m:
        sello = f"{m[3]}-{m[2]}-{m[1]}" + (f"_{m[4]}" if m[4] else "")
    return f"comprobante_{sello}.pdf" if sello else "comprobante.pdf"


def build_pdf(data, path=None, paper_mm=80):
    """Guarda el comprobante como PDF de ancho ticket y devuelve la ruta."""
    from fpdf import FPDF

    cols = COLS_BY_PAPER.get(int(paper_mm), 42)
    blocks = receipt_blocks(data, cols)
    line_h, margen = 4.0, 2.0
    # Logo arriba, centrado, blanco y negro, acotado por papel.
    _lw, _lh = _logo_mm(paper_mm)
    logo = _logo_imagen(data, int(_lw * 8), int(_lh * 8))
    logo_alto = 0.0
    if logo is not None:
        logo_alto = min(_lh, _lw * logo.height / max(1, logo.width)) + 2.0
    font_size = 7.6 if cols >= 42 else 7.2
    # Papel justo para el contenido: sin alto minimo ni aire arriba.
    altos = [line_h * _ESCALA.get(style, 1.0) if style in ("total", "big_center") else line_h
             for _text, style in blocks]
    pdf = FPDF(orientation="P", unit="mm", format=(float(paper_mm), sum(altos) + 2 * margen + logo_alto))
    pdf.set_auto_page_break(False)
    pdf.set_margins(3, margen, 3)
    pdf.add_page()
    pdf.set_title("Comprobante de venta")
    pdf.c_margin = 0
    # Courier: monoespaciada, asi las columnas quedan alineadas. Se deja el mismo aire a los lados.
    x0 = 4.0
    width = float(paper_mm) - 2 * x0
    font_size = math.floor(min(font_size, width / 25.4 * 72 / (cols * 0.6)) * 100) / 100
    ancho_texto = cols * 0.6 * font_size / 72 * 25.4
    x0 = (float(paper_mm) - ancho_texto) / 2  # en 80 mm quedaba cargado a la izquierda
    y = margen
    if logo is not None:
        import io
        buf = io.BytesIO()
        logo.save(buf, "PNG")
        ancho_img = min(_lw, (logo_alto - 2.0) * logo.width / max(1, logo.height))
        pdf.image(buf, x=(float(paper_mm) - ancho_img) / 2, y=y, w=ancho_img, h=logo_alto - 2.0)
        y += logo_alto
    for (text, style), alto in zip(blocks, altos):
        bold = style in _NEGRITAS
        size = font_size * _ESCALA.get(style, 1.0)
        for trozo, lado in _trozos(text, style):
            pdf.set_font("Courier", "B" if bold else "", size)
            safe = trozo.encode("latin-1", "replace").decode("latin-1")
            text_w = pdf.get_string_width(safe)
            if text_w > ancho_texto:
                # Hacia abajo a 2 decimales: el PDF guarda el tamano con 2 decimales.
                pdf.set_font_size(math.floor(size * ancho_texto / text_w * 100) / 100)
                text_w = pdf.get_string_width(safe)
            x = x0 + {"i": 0, "c": (ancho_texto - text_w) / 2, "d": ancho_texto - text_w}[lado]
            pdf.set_xy(max(0, x), y)
            pdf.cell(text_w, alto, safe)
        y += alto
    if path is None:
        path = os.path.join(boletas_dir(), nombre_archivo(data))
    pdf.output(path)
    return path


# Tamaño de letra por estilo (1 = normal). Lo chico es del encabezado; lo grande, negocio y TOTAL.
_ESCALA = {"small_center": 0.85, "big_center": 1.25, "total": 1.4}
_NEGRITAS = ("big_center", "total", "thick")


def _trozos(text, style):
    """[(texto, lado)] para dibujar una linea con letra de cualquier tamaño: "c"entro, "i"zquierda o
    "d"erecha. El TOTAL va en dos partes: agrandado de una pieza se saldria del papel."""
    if style.endswith("center"):
        return [(text.strip(), "c")]
    if style == "total" and len(text.split()) == 2:
        nombre, monto = text.split()
        return [(nombre, "i"), (monto, "d")]
    return [(text, "i")]


# ---------- ESC/POS ----------
ESC = b"\x1b"
GS = b"\x1d"


def escpos_bytes(data, cols=42):
    """Bytes ESC/POS del comprobante (pagina de codigos PC850 para tildes y ñ)."""
    buf = bytearray()
    buf += ESC + b"@"  # inicializar
    buf += ESC + b"t" + bytes([2])  # tabla PC850
    # Logo arriba centrado (raster GS v 0), acotado por papel.
    papel = 58 if cols <= 32 else 80
    _lw, _lh = _logo_mm(papel)
    logo = _logo_imagen(data, int(_lw * 8), int(_lh * 8))
    if logo is not None:
        ancho_bytes = (logo.width + 7) // 8
        buf += ESC + b"a" + bytes([1])
        buf += GS + b"v0" + bytes([0, ancho_bytes % 256, ancho_bytes // 256,
                                    logo.height % 256, logo.height // 256])
        pix = logo.load()
        for yy in range(logo.height):
            for xb in range(ancho_bytes):
                byte = 0
                for bit in range(8):
                    xx = xb * 8 + bit
                    if xx < logo.width and pix[xx, yy] == 0:
                        byte |= 0x80 >> bit
                buf.append(byte)
        buf += b"\n"
    for text, style in receipt_blocks(data, cols):
        align = 1 if style.endswith("center") else 0
        buf += ESC + b"a" + bytes([align])
        buf += ESC + b"E" + bytes([1 if style in _NEGRITAS else 0])
        # Negocio y TOTAL en doble alto (no doble ancho): se ven grandes y caben todas las columnas.
        buf += GS + b"!" + bytes([0x01 if style in ("big_center", "total") else 0x00])
        # Letra chica de la impresora (fuente B) para el encabezado.
        buf += ESC + b"M" + bytes([1 if style == "small_center" else 0])
        line = text.strip() if align == 1 else text
        buf += line.encode("cp850", "replace") + b"\n"
    buf += GS + b"!" + bytes([0]) + ESC + b"M" + bytes([0]) + ESC + b"E" + bytes([0]) + ESC + b"a" + bytes([0])
    buf += ESC + b"d" + bytes([4])  # avanzar 4 lineas
    buf += GS + b"V" + bytes([66, 0])  # corte parcial
    return bytes(buf)


# Una sola conexion a la vez: muchas termicas de red no atienden el comprobante mientras reciben el pulso.
_impresora = threading.Lock()

# ESC p m t1 t2: pulso de 50 ms, primero en la conexion 2 del cajon y luego en la 5 (segun la marca usa una u otra).
PULSO_CAJON = ESC + b"p" + bytes([0, 25, 250]) + ESC + b"p" + bytes([1, 25, 250])


def abrir_cajon(boleta_cfg):
    """Pulso al cajon enchufado a la termica (ESC/POS). Va directo, sin el driver, aunque se imprima con el driver.
    Lanza si no se pudo mandar; que el cajon exista o se abra no se puede saber: la impresora no lo contesta."""
    with _impresora:
        if boleta_cfg.get("print_mode") == "escpos_red":
            send_escpos_network(PULSO_CAJON, boleta_cfg.get("host"), boleta_cfg.get("port") or 9100, timeout=3)
        else:
            send_raw_windows(PULSO_CAJON, boleta_cfg.get("printer") or default_windows_printer(), "Abrir cajón")


def abrir_cajon_al_cobrar():
    """Tras una venta con efectivo ya guardada. Vuelve de inmediato: si falla queda en el registro de errores."""
    try:
        cfg = load_settings()[1]
        if not cfg.get("abrir_cajon"):
            return
    except Exception as exc:
        registro_errores.registrar("Abrir el cajón de dinero", exc)
        return

    def mandar():
        try:
            abrir_cajon(cfg)
        except Exception as exc:
            registro_errores.registrar("Abrir el cajón de dinero", exc)

    threading.Thread(target=mandar, name="cajon", daemon=True).start()


def send_escpos_network(payload, host, port=9100, timeout=6):
    if not (host or "").strip():
        raise BoletaError("Falta la IP de la impresora térmica. Configúrala en Configuración.")
    try:
        with socket.create_connection((host.strip(), int(port)), timeout=timeout) as sock:
            sock.sendall(payload)
    except OSError as exc:
        raise BoletaError(
            f"No se pudo conectar con la impresora en {host}:{port}. "
            "Revisa que esté encendida y en la misma red."
        ) from exc


def send_raw_windows(payload, printer_name, job_name="Comprobante"):
    if not printer_name:
        raise BoletaError("Elige la impresora en Configuración.")
    import win32print  # pywin32

    try:
        handle = win32print.OpenPrinter(printer_name)
    except Exception as exc:
        raise BoletaError(f'No se encontró la impresora "{printer_name}".') from exc
    try:
        win32print.StartDocPrinter(handle, 1, (job_name, None, "RAW"))
        try:
            win32print.StartPagePrinter(handle)
            win32print.WritePrinter(handle, payload)
            win32print.EndPagePrinter(handle)
        finally:
            win32print.EndDocPrinter(handle)
    finally:
        win32print.ClosePrinter(handle)


# ---------- Impresora de Windows (GDI) ----------
def list_windows_printers():
    """Nombres de impresoras instaladas en Windows (vacio si no hay pywin32)."""
    try:
        import win32print
    except ImportError:
        return []
    flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
    return [p[2] for p in win32print.EnumPrinters(flags)]


def default_windows_printer():
    try:
        import win32print

        return win32print.GetDefaultPrinter()
    except Exception:
        return ""


def print_windows_gdi(data, printer_name, cols=42):
    """Dibuja el comprobante en cualquier impresora de Windows."""
    import win32ui  # pywin32

    name = printer_name or default_windows_printer()
    if not name:
        raise BoletaError("No hay impresora elegida ni impresora predeterminada en Windows.")
    blocks = receipt_blocks(data, cols)
    dc = win32ui.CreateDC()
    try:
        dc.CreatePrinterDC(name)
    except Exception as exc:
        raise BoletaError(f'No se pudo abrir la impresora "{name}".') from exc
    try:
        horz = dc.GetDeviceCaps(8)  # HORZRES: ancho imprimible en px
        dpi_y = dc.GetDeviceCaps(90)  # LOGPIXELSY
        # Tamano de letra: el que hace caber `cols` columnas, maximo 10 pt.
        max_h = int(dpi_y * 10 / 72)
        fit_h = int(horz / (cols * 0.56))
        height = max(8, min(max_h, fit_h))
        fuentes = {}

        def fuente(style, factor=1.0):
            alto = max(6, int(height * _ESCALA.get(style, 1.0) * factor))
            clave = (alto, style in _NEGRITAS)
            if clave not in fuentes:
                fuentes[clave] = win32ui.CreateFont({"name": "Consolas", "height": -alto,
                                                     "weight": 700 if clave[1] else 400})
            return fuentes[clave]

        dc.StartDoc("Comprobante de venta")
        dc.StartPage()
        dc.SelectObject(fuente("left"))
        ancho = min(horz, dc.GetTextExtent("0" * cols)[0])
        # Parte en el primer punto imprimible: el blanco que quede arriba lo ponen la impresora y su driver.
        y = 0
        # Logo arriba centrado; si algo falla se imprime sin logo.
        try:
            papel = 58 if cols <= 32 else 80
            _lw, _lh = _logo_mm(papel)
            logo = _logo_imagen(data, int(_lw * 8), int(_lh * 8))
            if logo is not None:
                import tempfile
                import win32gui
                import win32ui as _wui
                escala = min(ancho / max(1, logo.width), (dpi_y * _lh / 25.4) / max(1, logo.height))
                dw, dh = max(1, int(logo.width * escala)), max(1, int(logo.height * escala))
                with tempfile.NamedTemporaryFile(suffix=".bmp", delete=False) as tmp:
                    logo.convert("RGB").save(tmp.name, "BMP")
                    bmp_path = tmp.name
                try:
                    hbmp = win32gui.LoadImage(0, bmp_path, win32gui.IMAGE_BITMAP, 0, 0,
                                              win32gui.LR_LOADFROMFILE)
                    mem = _wui.CreateDCFromHandle(dc.GetSafeHdc())
                    # Dibujo via DC compatible de pywin32.
                    src_dc = dc.CreateCompatibleDC()
                    src_dc.SelectObject(_wui.CreateBitmapFromHandle(hbmp))
                    dc.StretchBlt(((ancho - dw) // 2, y), (dw, dh), src_dc,
                                  (0, 0), (logo.width, logo.height), 0x00CC0020)
                    src_dc.DeleteDC()
                    y += dh + int(height * 0.5)
                finally:
                    try:
                        os.remove(bmp_path)
                    except OSError:
                        pass
        except Exception as exc:
            registro_errores.registrar("Imprimir el logo del comprobante", exc)
        for text, style in blocks:
            for trozo, lado in _trozos(text, style):
                dc.SelectObject(fuente(style))
                w = dc.GetTextExtent(trozo)[0]
                if w > ancho:  # un nombre de negocio largo se achica, no se corta
                    dc.SelectObject(fuente(style, ancho / w))
                    w = dc.GetTextExtent(trozo)[0]
                dc.TextOut(max(0, {"i": 0, "c": (ancho - w) // 2, "d": ancho - w}[lado]), y, trozo)
            y += int(height * 1.2 * (_ESCALA[style] if style in ("total", "big_center") else 1))
        dc.EndPage()
        dc.EndDoc()
    finally:
        dc.DeleteDC()


def print_receipt(data, boleta_cfg):
    """Imprime segun el modo configurado. Lanza BoletaError con el motivo."""
    try:
        with _impresora:
            _imprimir(data, boleta_cfg)
    except Exception as exc:
        registro_errores.registrar("Imprimir comprobante", exc)
        raise


def _imprimir(data, boleta_cfg):
    mode = boleta_cfg.get("print_mode") or "windows"
    cols = COLS_BY_PAPER.get(int(boleta_cfg.get("paper_mm") or 80), 42)
    if mode == "escpos_red":
        send_escpos_network(escpos_bytes(data, cols), boleta_cfg.get("host"), boleta_cfg.get("port") or 9100)
    elif mode == "escpos_windows":
        send_raw_windows(escpos_bytes(data, cols), boleta_cfg.get("printer"), "Comprobante de venta")
    else:
        print_windows_gdi(data, boleta_cfg.get("printer"), cols)


# ---------- Correo ----------
def email_subject(data):
    return f"Comprobante de venta {fmt_fecha_hora(data['created_at'])} - {data['business_name']}"


def email_body(data):
    return (
        "Hola,\n\nAdjuntamos el comprobante de tu compra.\n\n"
        + receipt_text(data, 42)
        + "\n\n"
        + DOC_DISCLAIMER
        + ".\n"
    )


def mailto_url(to, data):
    """Enlace mailto con asunto y detalle en el cuerpo (mailto no adjunta)."""
    body = email_body(data).replace("Adjuntamos el comprobante", "Este es el comprobante")
    return f"mailto:{quote((to or '').strip())}?subject={quote(email_subject(data))}&body={quote(body)}"


def email_enabled(smtp_cfg):
    """True si se activo "Enviar comprobantes por correo" en Configuracion."""
    return bool(smtp_cfg.get("enabled"))


def smtp_is_configured(smtp_cfg):
    return bool(smtp_cfg.get("host") and smtp_cfg.get("user") and smtp_cfg.get("password_dpapi"))


def send_email_smtp(smtp_cfg, to, data, pdf_path, password=None, smtp_factory=None):
    """Envia el comprobante con el PDF adjunto. Lanza BoletaError con el motivo.

    smtp_factory es para los tests (permite un servidor SMTP falso).
    """
    to = (to or "").strip()
    if not is_valid_email(to):
        raise BoletaError("Escribe un correo válido, por ejemplo cliente@correo.cl.")
    if not smtp_is_configured(smtp_cfg) and password is None:
        raise BoletaError("Falta configurar el correo de envío en Configuración.")
    if password is None:
        password = unprotect_password(smtp_cfg["password_dpapi"])
    sender = (smtp_cfg.get("sender") or smtp_cfg.get("user") or "").strip()

    msg = EmailMessage()
    msg["Subject"] = email_subject(data)
    msg["From"] = sender
    msg["To"] = to
    msg.set_content(email_body(data))
    with open(pdf_path, "rb") as f:
        msg.add_attachment(
            f.read(), maintype="application", subtype="pdf", filename=os.path.basename(pdf_path)
        )

    host = smtp_cfg["host"]
    port = int(smtp_cfg.get("port") or 587)
    context = ssl.create_default_context()
    try:
        if smtp_factory is not None:
            server = smtp_factory(host, port)
        elif smtp_cfg.get("security") == "ssl":
            server = smtplib.SMTP_SSL(host, port, context=context, timeout=20)
        else:
            server = smtplib.SMTP(host, port, timeout=20)
        with server:
            if smtp_factory is None and smtp_cfg.get("security") != "ssl":
                server.starttls(context=context)
            server.login(smtp_cfg["user"], password)
            server.send_message(msg)
    except smtplib.SMTPAuthenticationError as exc:
        raise BoletaError(
            "El servidor rechazó el usuario o la contraseña. En Gmail usa una "
            "contraseña de aplicación, no la contraseña normal."
        ) from exc
    except (smtplib.SMTPException, OSError) as exc:
        registro_errores.registrar("Enviar el comprobante por correo", exc)
        raise BoletaError(f"No se pudo enviar el correo: {exc}") from exc
