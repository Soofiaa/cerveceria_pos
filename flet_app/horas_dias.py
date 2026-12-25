"""Reportes › Horas y días (0.2.19): horas punta y días fuertes de un vistazo.

analizar() convierte report_service.horas_y_dias en frases y barras; pintar() las dibuja. Cada barra lleva su monto
al lado y la más fuerte va en negrita, así no hay que adivinar el largo ni depender del color."""

from datetime import date, timedelta

import flet as ft

from core.utils_format import fmt_fecha, fmt_money

DIAS = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")
MESES = ("Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic")
MAX_DIAS = 62  # con mas, la lista va por mes


def _marcar(filas):
    """[(texto, total)] con la mas fuerte marcada (la primera si empatan); ninguna si nada vendio."""
    mayor = max((t for _x, t in filas), default=0)
    i = next((n for n, (_x, t) in enumerate(filas) if t == mayor), None) if mayor > 0 else None
    return [{"texto": x, "total": t, "punta": n == i} for n, (x, t) in enumerate(filas)]


def _punta(filas):
    return next((n for n, f in enumerate(filas) if f["punta"]), None)


def analizar(r, desde, hasta, hoy=None):
    """{frase, horas, semana, periodos, titulo_periodos}. Con un solo dia no hay dias que comparar."""
    horas = [h["total"] for h in r["horas"]]
    usadas = [n for n, t in enumerate(horas) if t]
    filas_h = _marcar([(f"{n:02d}:00", horas[n]) for n in range(usadas[0], usadas[-1] + 1)]) if usadas else []
    d1 = date.fromisoformat(desde)
    d2 = max(d1, min(date.fromisoformat(hasta), date.fromisoformat(hoy) if hoy else date.today()))
    por_dia = {date.fromisoformat(d["date"]): d["total"] for d in r["dias"]}
    if por_dia:
        d2 = max(d2, max(por_dia))  # un reloj atrasado no esconde ventas
    n_dias = (d2 - d1).days + 1
    semana, periodos, titulo = [], [], "Por día"
    if n_dias > 7 and por_dia:
        # Promedio por dia que se vendio: un lunes que cerraron no baja el promedio de los lunes.
        semana = _marcar([(DIAS[n], round(sum(v) / len(v)) if v else 0) for n in range(7)
                          for v in [[t for d, t in por_dia.items() if d.weekday() == n]]])
    if n_dias > MAX_DIAS:
        titulo = "Por mes"
        periodos = _marcar([(f"{MESES[int(m['label'][5:]) - 1]} {m['label'][:4]}", m["total"]) for m in r["meses"]])
    elif n_dias > 1 and por_dia:
        fechas = [d1 + timedelta(days=n) for n in range(n_dias)]
        periodos = _marcar([(f"{DIAS[d.weekday()][:3]} {d:%d-%m}", por_dia.get(d, 0)) for d in fechas])

    frases, total = [], sum(horas)
    if (n := _punta(filas_h)) is not None:
        h = usadas[0] + n
        parte = f" ({round(horas[h] * 100 / total)}% de lo vendido)" if total >= horas[h] else ""
        frases.append(f"Hora punta: de {h:02d}:00 a {(h + 1) % 24:02d}:00, con {fmt_money(horas[h])}{parte}.")
    if (n := _punta(semana)) is not None:
        frases.append(f"Día más fuerte: {DIAS[n].lower()}, con {fmt_money(semana[n]['total'])} en promedio.")
    elif not semana and (n := _punta(periodos)) is not None:
        d = d1 + timedelta(days=n)
        frases.append(f"Día más fuerte: {DIAS[d.weekday()].lower()} {fmt_fecha(d.isoformat())}, "
                      f"con {fmt_money(periodos[n]['total'])}.")
    return {"frase": " ".join(frases), "horas": filas_h, "semana": semana, "periodos": periodos,
            "titulo_periodos": titulo}


def _luz(color):
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return .299 * r + .587 * g + .114 * b


def _tonos(colors):
    """(la mas fuerte, las demas): resalta la que mas se separa del fondo, que en temas oscuros es la clara."""
    fondo = _luz(colors["surface"])
    return sorted((colors["primary"], colors["accent"]), key=lambda c: abs(_luz(c) - fondo), reverse=True)


def _fila(f, mayor, colors, ancho_texto):
    negrita = ft.FontWeight.BOLD if f["punta"] else None
    parte = round(max(0, f["total"]) * 1000 / mayor) if mayor > 0 else 0
    tramo = []
    if parte:
        tramo.append(ft.Container(data="barra", expand=parte, height=14, bgcolor=_tonos(colors)[0 if f["punta"] else 1],
                                  border_radius=ft.BorderRadius.only(top_right=4, bottom_right=4)))
    if parte < 1000:
        tramo.append(ft.Container(expand=1000 - parte))
    return ft.Row([
        ft.Text(f["texto"], width=ancho_texto, size=13, weight=negrita, color=colors["text"]),
        ft.Row(tramo, spacing=0, expand=True),
        ft.Text(fmt_money(f["total"]), width=96, size=13, weight=negrita, text_align=ft.TextAlign.RIGHT,
                color=colors["danger"] if f["total"] < 0 else colors["text"]),
    ], spacing=8, height=22, vertical_alignment=ft.CrossAxisAlignment.CENTER)


def _panel(titulo, filas, colors, ancho_texto, nota=""):
    mayor = max((f["total"] for f in filas), default=0)
    return ft.Container(
        ft.Column([ft.Text(titulo, size=16, weight=ft.FontWeight.BOLD, color=colors["text"])]
                  + ([ft.Text(nota, size=12, color=colors["secondary"])] if nota else [])
                  + [_fila(f, mayor, colors, ancho_texto) for f in filas], spacing=3, tight=True),
        padding=16, border_radius=14, bgcolor=colors["surface"], border=ft.Border.all(1, colors["accent"]))


def pintar(a, colors):
    """Controles de la seccion: la frase arriba, horas a la izquierda y dias a la derecha."""
    if not a["horas"]:
        return []
    derecha = []
    if a["semana"]:
        derecha.append(_panel("Por día de la semana", a["semana"], colors, 84, "Promedio de los días con ventas."))
    if a["periodos"]:
        derecha.append(_panel(a["titulo_periodos"], a["periodos"], colors, 84))
    columnas = [ft.Column([_panel("Por hora", a["horas"], colors, 48)], expand=1)]
    if derecha:
        columnas.append(ft.Column(derecha, expand=1, spacing=14))
    return ([ft.Text(a["frase"], size=16, weight=ft.FontWeight.BOLD, color=colors["text"])] if a["frase"] else []) + [
        ft.Column([ft.Row(columnas, spacing=14, vertical_alignment=ft.CrossAxisAlignment.START)],
                  scroll=ft.ScrollMode.AUTO, expand=True)]
