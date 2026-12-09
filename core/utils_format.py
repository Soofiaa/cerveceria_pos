# core/utils_format.py
def fmt_money(value: int | float | None) -> str:
    """Formatea enteros con separador de miles (punto) y simbolo $.

    Negativos con el signo delante del simbolo (-$1.500). None -> $0.
    """
    if value is None:
        return "$0"
    try:
        n = int(value)
    except (TypeError, ValueError):
        return "$0"
    sign = "-" if n < 0 else ""
    return sign + "$" + f"{abs(n):,}".replace(",", ".")


def parse_money(txt) -> int | None:
    """Monto escrito por la persona -> entero. Acepta 1000, 1.000 y $1.000 (también con
    espacios o coma de miles). Vacío o con letras -> None."""
    raw = str(txt if txt is not None else "").strip()
    for ch in ("$", ".", ",", " "):
        raw = raw.replace(ch, "")
    return int(raw) if raw.isdigit() else None


def _parse_fecha(valor):
    """datetime desde 'AAAA-MM-DD' o 'AAAA-MM-DD HH:MM[:SS]' (tambien con 'T'); None si no se entiende."""
    from datetime import datetime

    txt = str(valor).strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(txt, fmt)
        except ValueError:
            continue
    return None


def fmt_fecha(valor) -> str:
    """'2026-11-29' o '2026-11-29 19:47:53' -> '29-11-2026'. None/'' -> ''; lo ilegible vuelve igual."""
    if valor is None or valor == "":
        return ""
    d = _parse_fecha(valor)
    return d.strftime("%d-%m-%Y") if d else valor


def fmt_fecha_hora(valor) -> str:
    """'2026-11-29 19:47:53' -> '29-11-2026 19:47'. Una fecha sola sale con 00:00."""
    if valor is None or valor == "":
        return ""
    d = _parse_fecha(valor)
    return d.strftime("%d-%m-%Y %H:%M") if d else valor
