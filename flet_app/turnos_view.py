
import flet as ft
from core import session
from core.utils_format import fmt_fecha, fmt_money, parse_money
from flet_app.intencion import Intencion, es_conflicto


def _monto(txt):
    """Monto escrito (1000, 1.000 o $1.000) -> entero; si no se entiende, ValueError claro."""
    n = parse_money(txt)
    if n is None:
        raise ValueError('Escribe el monto solo con números, por ejemplo 10.000.')
    return n

def _backend(backend):
    if backend is None:
        from flet_app.backend import LocalBackend
        return LocalBackend()
    return backend


def open_turn_dialog(page, on_done, backend=None):
    """Fase AR: la caja cliente abre su turno en la Caja 1 por la API (nunca en su base local)."""
    backend = _backend(backend)
    fondo = ft.TextField(label='Fondo Inicial', value='0', width=200, keyboard_type=ft.KeyboardType.NUMBER)
    error = ft.Text('', color=ft.Colors.RED)
    op = Intencion()

    def cancelar(e):
        dlg.open = False
        page.update()
        if op.pudo_quedar:
            on_done()  # la pantalla vuelve a preguntar si hay turno

    def abrir(e):
        try:
            val = _monto(fondo.value)
            op.ejecutar(backend.abrir_turno, val)
            dlg.open = False
            page.update()
            on_done()
        except Exception as exc:
            error.value = op.mensaje(exc, 'el turno quedó abierto', 'el turno no se abrió')
            page.update()
            
    dlg = ft.AlertDialog(modal=True, title=ft.Text('Abrir Turno'),
                         content=ft.Column([ft.Text('Ingresa el fondo inicial para abrir el turno en esta caja:', size=13),
                                            fondo, error], tight=True),
                         # Cancelar siempre: en solo lectura (licencia invalida) abrir falla
                         # y sin salida la usuaria quedaba atrapada en este dialogo.
                         actions=[ft.TextButton('Cancelar', on_click=cancelar),
                                  ft.FilledButton('Abrir Turno', on_click=abrir)])
    page.overlay.append(dlg)
    dlg.open = True
    page.update()

def _linea_movimiento(m):
    signo = '+' if m['tipo'] == 'entrada' else '-'
    txt = f'{fmt_fecha(m["fecha"])} · {m["tipo"].capitalize()} {signo}{fmt_money(m["monto"])} · {m["motivo"]}'
    if m.get('medio') and m['medio'] != 'efectivo':
        txt += f' · {m["medio"]}'
    if m.get('usuario'):
        txt += f' · {m["usuario"]}'
    if m['estado'] == 'anulado':
        txt += f' · anulado por {m.get("anulado_por") or "?"} el {fmt_fecha(m["anulado_en"])}'
    return txt


def lineas_medios(d, nota=''):
    """0.2.9: lo que el cierre informa ademas del efectivo y la tarjeta, cada medio en su linea.
    Transferencia sale siempre; lo demas solo si hubo. La propina ya va dentro de cada medio."""
    out = [f'Transferencia (aparte, no va en caja): {fmt_money(d.get("transferencia") or 0)}{nota}']
    for clave, texto in (('fiado', 'Fiado (por cobrar)'),
                         ('abonos_tarjeta', 'Abonos de fiado con tarjeta'),
                         ('abonos_transferencia', 'Abonos de fiado por transferencia')):
        if d.get(clave):
            out.append(f'{texto}: {fmt_money(d[clave])}{nota}')
    if d.get('propinas') or d.get('propinas_medios'):
        medios = ''.join(f' · {m} {fmt_money(x)}' for m, x in (d.get('propinas_medios') or {}).items())
        out.append(f'Propinas (ya incluidas arriba, no son venta): {fmt_money(d["propinas"])}{medios}{nota}')
    return out


def cuantas_ventas(p):
    return f"{p['n']} venta" if p["n"] == 1 else f"{p['n']} ventas"


def linea_por_enviar(p):
    """0.2.12: el turno se cerro antes de que llegaran todas sus ventas a la Caja 1."""
    if not p:
        return []
    faltan = p["n"] - p.get("llegaron", 0)
    estado = "ya llegaron todas" if faltan <= 0 else f"falta que llegue {faltan}" if faltan == 1 else f"falta que lleguen {faltan}"
    return [f"Se cerró con {cuantas_ventas(p)} por enviar ({fmt_money(p['total'])}), ya contadas en el esperado: {estado}."]


def _resumen_movimientos(movs):
    """Fase AG: movimientos de caja del turno en el resumen del cierre."""
    if not movs:
        return []
    return [ft.Text('Movimientos de caja', weight=ft.FontWeight.BOLD),
            *[ft.Text(_linea_movimiento(m), size=12,
                      color=ft.Colors.GREY if m['estado'] == 'anulado' else None) for m in movs]]


def movimientos_caja_dialog(page, backend, read_only=False):
    """Fase AG: entrada o salida de efectivo en el turno propio y lista del turno.

    Solo el admin ve el boton anular. No muestra el efectivo esperado (conteo ciego).
    """
    tipo = ft.RadioGroup(value='salida', content=ft.Row([ft.Radio(value='entrada', label='Entrada'),
                                                         ft.Radio(value='salida', label='Salida')]))
    monto = ft.TextField(label='Monto', width=200, keyboard_type=ft.KeyboardType.NUMBER, autofocus=True)
    motivo = ft.TextField(label='Motivo (obligatorio)', width=320)
    error = ft.Text('', color=ft.Colors.RED)
    lista = ft.Column(spacing=4, scroll=ft.ScrollMode.AUTO,
                      height=min(180, max(100, (getattr(page, 'height', None) or 768) - 460)))
    admin = session.es_admin()
    op = Intencion()  # se renueva con cada movimiento registrado
    op_anular = {}    # {mov_id: Intencion}

    def _err(exc):
        return getattr(exc, 'mensaje', None) or str(exc)

    def cargar():
        try:
            movs = backend.list_movimientos_caja()
        except Exception as exc:
            lista.controls = [ft.Text(f'No se pudieron cargar los movimientos: {_err(exc)}', color=ft.Colors.RED)]
            return
        lista.controls = [
            ft.Row([ft.Text(_linea_movimiento(m), size=12, expand=True,
                            color=ft.Colors.GREY if m['estado'] == 'anulado' else None),
                    *([ft.TextButton('Anular', disabled=read_only, on_click=lambda e, mid=m['id']: anular(mid))]
                      if admin and m['estado'] == 'vigente' else [])])
            for m in reversed(movs)] or [ft.Text('Sin movimientos en este turno.', size=12)]

    def anular(mov_id):
        op_mov = op_anular.setdefault(mov_id, Intencion())
        try:
            op_mov.ejecutar(backend.anular_movimiento_caja, mov_id)
            error.value = ''
        except Exception as exc:
            error.value = op_mov.mensaje(exc, 'el movimiento quedó anulado', 'el movimiento no se anuló')
        cargar()
        page.update()

    def guardar(e):
        try:
            op.ejecutar(backend.registrar_movimiento_caja, tipo.value, _monto(monto.value), motivo.value)
        except Exception as exc:
            error.value = op.mensaje(exc, 'el movimiento quedó registrado', 'el movimiento no se registró')
            if es_conflicto(exc):  # el anterior quedo: se muestra en la lista y lo proximo es otro movimiento
                op.renovar()
                cargar()
            page.update()
            return
        op.renovar()
        error.value, monto.value, motivo.value = '', '', ''
        cargar()
        page.update()

    cargar()
    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text('Movimientos de caja'),
        content=ft.Column([ft.Text('Solo efectivo, en tu turno abierto.', size=13), tipo, monto, motivo, error,
                           ft.Divider(), ft.Text('Este turno', weight=ft.FontWeight.BOLD), lista], tight=True),
        actions=[ft.TextButton('Cerrar', on_click=lambda e: (setattr(dlg, 'open', False), page.update())),
                 ft.FilledButton('Registrar', on_click=guardar, disabled=read_only)],
    )
    page.overlay.append(dlg)
    dlg.open = True
    page.update()


def _contar(backend):
    from flet_app.backend import contar_efectivo_cierre
    return contar_efectivo_cierre(backend)


def close_turn_dialog(page, on_done, backend=None, confirmado=False):
    """Cierre de turno con conteo ciego (no ve el esperado hasta despues).
    Fase AR: en una caja cliente el turno y su cierre viven en la Caja 1 (API).
    0.2.12: con ventas por enviar avisa cuantas y por cuanto, y pide confirmar antes de contar."""
    backend = _backend(backend)
    try:
        turn = backend.turno_actual()
        aviso = 'No hay ningún turno abierto en esta caja.'
    except Exception as exc:
        turn, aviso = None, getattr(exc, 'mensaje', None) or str(exc)
    if not turn:
        dlg_err = ft.AlertDialog(title=ft.Text('Aviso'), content=ft.Text(aviso))
        page.overlay.append(dlg_err)
        dlg_err.open = True
        page.update()
        return

    pend = backend.ventas_por_enviar_turno() if backend.is_remote else {'n': 0}
    if pend['n'] and not confirmado:
        def _salir(seguir):
            aviso_dlg.open = False
            page.update()
            if seguir:
                close_turn_dialog(page, on_done, backend, confirmado=True)

        aviso_dlg = ft.AlertDialog(
            modal=True, title=ft.Text('Hay ventas por enviar'),
            content=ft.Text(
                f'Este turno tiene {cuantas_ventas(pend)} por {fmt_money(pend["total"])} que todavía no '
                f'llega{"" if pend["n"] == 1 else "n"} a la Caja 1.\n\n'
                'Puedes cerrar igual: están guardadas en esta caja, se envían solas y quedan en este turno.'
                + (' Al contar el efectivo, incluye todo lo que hay en el cajón, también el de esas ventas.'
                   if _contar(backend) else ''), width=420),
            actions=[ft.TextButton('Volver', on_click=lambda e: _salir(False)),
                     ft.FilledButton('Cerrar igual', on_click=lambda e: _salir(True))])
        page.overlay.append(aviso_dlg)
        aviso_dlg.open = True
        page.update()
        return

    contar = _contar(backend)  # 0.2.15: apagado, no se pide monto y el cierre queda «sin conteo»
    contado = ft.TextField(label='Efectivo contado (conteo ciego)', value='0', width=220, keyboard_type=ft.KeyboardType.NUMBER, autofocus=True)
    error = ft.Text('', color=ft.Colors.RED)
    op = Intencion()

    def cancelar(e):
        dlg.open = False
        page.update()
        if op.pudo_quedar:
            on_done()

    def cerrar(e):
        try:
            val = _monto(contado.value) if contar else None
            res = op.ejecutar(backend.cerrar_turno, val)
            # Mostrar resultado con esperado, contado y diferencia
            dlg.open = False
            page.update()
            if res.get('sin_conexion'):
                p = res['por_enviar']
                if res.get('sin_conteo'):
                    lineas = [ft.Text('Cierre sin conteo', weight=ft.FontWeight.BOLD),
                              ft.Text('El efectivo esperado se calcula solo cuando vuelva la Caja 1, sin diferencia. '
                                      'El resultado aparece en el aviso de arriba y en Reportes › Turnos.')]
                else:
                    lineas = [ft.Text(f'Efectivo contado: {fmt_money(res["efectivo_contado"])}', weight=ft.FontWeight.BOLD),
                              ft.Text('El esperado y la diferencia se calculan solos cuando vuelva la Caja 1. El resultado '
                                      'aparece en el aviso de arriba y en Reportes › Turnos.')]
                if p['n']:
                    lineas.insert(1, ft.Text(f'Quedó anotado que faltan por enviar {cuantas_ventas(p)} por {fmt_money(p["total"])}.'))
            else:
                lineas = None

            res_dlg = ft.AlertDialog(
                modal=True,
                title=ft.Text('Turno cerrado en esta caja' if lineas else 'Resumen de Cierre de Turno'),
                content=ft.Column(lineas or [
                    ft.Text(f'Efectivo esperado: {fmt_money(res["efectivo_esperado"])}'),
                    ft.Text('Efectivo contado: sin conteo' if res.get('sin_conteo')
                            else f'Efectivo contado: {fmt_money(res["efectivo_contado"])}'),
                    ft.Text(f'Tarjeta (aparte, no va en caja): {fmt_money(res["tarjeta"])}'),
                    *[ft.Text(linea) for linea in lineas_medios(res)],
                    *([] if res.get('sin_conteo') else [
                        ft.Text(f'Diferencia: {fmt_money(res["diferencia"])}', weight=ft.FontWeight.BOLD,
                                color=ft.Colors.RED if res["diferencia"] != 0 else ft.Colors.GREEN)]),
                    *[ft.Text(linea) for linea in linea_por_enviar(res.get('por_enviar'))],
                    *_resumen_movimientos(res.get("movimientos") or []),
                ], width=420 if lineas else None, tight=True, scroll=None if lineas else ft.ScrollMode.AUTO),
                actions=[ft.FilledButton('Aceptar', on_click=lambda ev: (setattr(res_dlg, 'open', False), page.update(), on_done()))]
            )
            page.overlay.append(res_dlg)
            res_dlg.open = True
            page.update()
        except Exception as exc:
            error.value = op.mensaje(exc, 'el turno quedó cerrado', 'el turno no se cerró')
            page.update()

    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text('Cerrar Turno (Ciego)' if contar else 'Cerrar Turno'),
        content=ft.Column(([ft.Text('Ingresa el efectivo contado en caja sin ver el esperado:', size=13), contado]
                           if contar else
                           [ft.Text('Se cierra sin contar el efectivo: queda guardado lo que debería haber, '
                                    'sin diferencia.', size=13)]) + [error], tight=True),
        actions=[ft.TextButton('Cancelar', on_click=cancelar),
                 ft.FilledButton('Cerrar Turno', on_click=cerrar)]
    )
    page.overlay.append(dlg)
    dlg.open = True
    page.update()

