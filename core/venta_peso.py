"""Venta por peso (Fase AE): reglas unicas, solo con enteros.

Un producto se vende "por unidad" (como siempre) o "por peso":
- sale_price y purchase_price de un producto por peso son POR KILO.
- stock, min_stock y la cantidad (qty) de ticket y venta se guardan en
  GRAMOS enteros. Nunca se usa float para cantidades ni stock.
- Total de una linea por peso = redondeo comercial de precio_kilo * gramos / 1000
  (la mitad sube): (precio * gramos + 500) // 1000. 350 g a $9.990/kg = $3.497.
- La ganancia usa el costo por kilo con la misma formula.

Las lineas de ticket y de venta guardan su propio sale_mode (snapshot): cambiar
el producto despues no reescribe ventas antiguas.
"""

from core.utils_format import fmt_money

UNIDAD = "unidad"
PESO = "peso"
SALE_MODES = (UNIDAD, PESO)
PASO_GRAMOS = 50  # botones +/- de una linea por peso

MSG_MODO_INVALIDO = "El modo de venta debe ser 'unidad' o 'peso'."


def norm_sale_mode(value) -> str:
    """'unidad' o 'peso'; None/'' -> 'unidad'. Otro valor -> ValueError."""
    mode = str(value).strip().lower() if value is not None else ""
    if not mode:
        return UNIDAD
    if mode not in SALE_MODES:
        raise ValueError(MSG_MODO_INVALIDO)
    return mode


def es_peso(sale_mode) -> bool:
    return sale_mode == PESO


def total_peso(gramos: int, precio_kilo: int) -> int:
    """precio_kilo * gramos / 1000 con redondeo comercial (mitad hacia arriba)."""
    return (int(precio_kilo) * int(gramos) + 500) // 1000


def line_total(qty: int, unit_price: int, sale_mode=UNIDAD) -> int:
    """Total de una linea: unidades * precio, o gramos * precio_kilo / 1000 redondeado."""
    if sale_mode == PESO:
        return total_peso(qty, unit_price)
    return int(qty) * int(unit_price)


def total_parcial(qty: int, linea) -> int:
    """Lo que vale llevarse `qty` de una linea del ticket al dividir por consumo.

    `linea`: dict con qty, unit_price, sale_mode y monto_fijo. Con monto fijo (granel
    «por monto») se prorratea por gramos, la mitad sube, y la linea completa vale el
    monto exacto. El resto de la linea se queda con monto_fijo menos esto, nunca con
    otro redondeo: asi las partes siempre suman el original."""
    monto = linea.get("monto_fijo")
    if monto is None:
        return line_total(qty, linea["unit_price"], linea.get("sale_mode") or UNIDAD)
    en_ticket = int(linea["qty"])
    return (2 * int(monto) * int(qty) + en_ticket) // (2 * en_ticket)


def line_profit(qty: int, unit_price: int, gain_per_unit: int, sale_mode=UNIDAD, cobrado=None) -> int:
    """Ganancia de una linea vendida.

    gain_per_unit queda congelado al cobrar: por unidad es precio - costo; por
    peso es el margen POR KILO (precio_kilo - costo_kilo). En peso el costo
    congelado por kilo es unit_price - gain_per_unit, y la ganancia es el total
    de la linea menos ese costo con la misma formula de redondeo.
    cobrado: lo que se cobro por la linea; en el granel «por monto» no es gramos x precio.
    """
    if sale_mode == PESO:
        costo_kilo = int(unit_price) - int(gain_per_unit)
        total = total_peso(qty, unit_price) if cobrado is None else int(cobrado)
        return total - total_peso(qty, costo_kilo)
    return int(qty) * int(gain_per_unit)


def sql_line_total(alias: str = "") -> str:
    """Expresion SQL equivalente a line_total() (division entera de SQLite)."""
    a = f"{alias}." if alias else ""
    return (f"COALESCE({a}monto_fijo, (CASE WHEN {a}sale_mode = 'peso' "
            f"THEN ({a}qty * {a}unit_price + 500) / 1000 "
            f"ELSE {a}qty * {a}unit_price END))")


# ---------- Texto que escribe la persona ----------
def _kilos_a_gramos(entero: str, decimales: str) -> int:
    if not entero.isdigit() and entero != "":
        raise ValueError
    if decimales and not decimales.isdigit():
        raise ValueError
    if len(decimales) > 3:
        raise ValueError("Máximo 3 decimales: la balanza llega al gramo.")
    return int(entero or "0") * 1000 + int((decimales + "000")[:3])


def parse_kilos(txt):
    """Kilos escritos ('2', '2,5', '0.350') -> gramos enteros. Vacio -> None.

    Acepta coma o punto decimal, hasta 3 decimales. Texto invalido -> ValueError.
    """
    raw = str(txt if txt is not None else "").strip().lower().replace(" ", "")
    if raw.endswith("kg"):
        raw = raw[:-2]
    if not raw:
        return None
    raw = raw.replace(",", ".")
    if raw.count(".") > 1:
        raise ValueError("Escribe los kilos con una sola coma, por ejemplo 2,5.")
    entero, _, decimales = raw.partition(".")
    try:
        return _kilos_a_gramos(entero, decimales)
    except ValueError as exc:
        raise ValueError(str(exc) or "Escribe los kilos solo con números, por ejemplo 2,5.") from None


def parse_peso(txt):
    """Peso del dialogo del POS -> gramos enteros (None si esta vacio).

    - Con coma o punto son kilos: '0,350' o '0.350' -> 350 g; '1,5' -> 1500 g.
    - Un numero entero son gramos: '350' -> 350 g.
    - Con unidad explicita: '350 g', '0,35 kg', '2kg'.
    Texto invalido -> ValueError con mensaje para la cajera.
    """
    raw = str(txt if txt is not None else "").strip().lower().replace(" ", "")
    if not raw:
        return None
    if raw.endswith("kg"):
        return parse_kilos(raw)
    if raw.endswith("g"):
        raw = raw[:-1]
        if not raw.isdigit():
            raise ValueError("Escribe los gramos solo con números, por ejemplo 350.")
        return int(raw)
    if "," in raw or "." in raw:
        return parse_kilos(raw)
    if not raw.isdigit():
        raise ValueError("Escribe el peso en gramos (350) o en kilos (0,350).")
    return int(raw)


# ---------- Texto que se muestra ----------
def _miles(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def fmt_kg(gramos) -> str:
    """Gramos -> '0,350 kg', '2,500 kg', '1.250,000 kg' (siempre al gramo)."""
    g = int(gramos or 0)
    sign = "-" if g < 0 else ""
    g = abs(g)
    return f"{sign}{_miles(g // 1000)},{g % 1000:03d} kg"


def fmt_kg_input(gramos) -> str:
    """Gramos -> kilos para un campo editable, sin ceros de sobra: 2500 -> '2,5'."""
    g = int(gramos or 0)
    sign = "-" if g < 0 else ""
    g = abs(g)
    dec = f"{g % 1000:03d}".rstrip("0")
    return f"{sign}{g // 1000}" + (f",{dec}" if dec else "")


def fmt_qty(qty, sale_mode=UNIDAD) -> str:
    """Cantidad de una linea o stock: '3' por unidad, '0,350 kg' por peso."""
    return fmt_kg(qty) if sale_mode == PESO else str(int(qty or 0))


def fmt_precio(precio, sale_mode=UNIDAD) -> str:
    """'$1.190' por unidad, '$9.990/kg' por peso."""
    return fmt_money(precio) + ("/kg" if sale_mode == PESO else "")


def fmt_linea(qty, unit_price, sale_mode=UNIDAD) -> str:
    """'0,350 kg × $9.990/kg' por peso; '3 × $1.190' por unidad."""
    return f"{fmt_qty(qty, sale_mode)} × {fmt_precio(unit_price, sale_mode)}"


def resumen_cantidades(items) -> str:
    """Cantidades de un ticket sin mezclar unidades con kilos: '3', '0,500 kg', '3 + 0,500 kg'."""
    unidades = sum(int(i["qty"]) for i in items if i.get("sale_mode", UNIDAD) != PESO)
    gramos = sum(int(i["qty"]) for i in items if i.get("sale_mode") == PESO)
    if gramos and unidades:
        return f"{unidades} + {fmt_kg(gramos)}"
    if gramos:
        return fmt_kg(gramos)
    return str(unidades)
