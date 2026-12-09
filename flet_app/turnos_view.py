
import flet as ft
from core import turno_service, session
from core.utils_format import fmt_money, parse_money


def _monto(txt):
    """Monto escrito (1000, 1.000 o $1.000) -> entero; si no se entiende, ValueError claro."""
    n = parse_money(txt)
    if n is None:
        raise ValueError('Escribe el monto solo con números, por ejemplo 10.000.')
    return n

def open_turn_dialog(page, on_done):
    fondo = ft.TextField(label='Fondo Inicial', value='0', width=200, keyboard_type=ft.KeyboardType.NUMBER)
    error = ft.Text('', color=ft.Colors.RED)
    
    def abrir(e):
        try:
            val = _monto(fondo.value)
            turno_service.open_turn(session.user_id(), 'Caja 1', val)
            dlg.open = False
            page.update()
            on_done()
        except Exception as exc:
            error.value = str(exc)
            page.update()
            
    dlg = ft.AlertDialog(modal=True, title=ft.Text('Abrir Turno'),
                         content=ft.Column([ft.Text('Ingresa el fondo inicial para abrir el turno en esta caja:', size=13),
                                            fondo, error], tight=True),
                         actions=[ft.FilledButton('Abrir Turno', on_click=abrir)])
    page.overlay.append(dlg)
    dlg.open = True
    page.update()

def close_turn_dialog(page, on_done):
    """Cierre de turno con conteo ciego (no ve el esperado hasta despues)."""
    uid = session.user_id()
    turn = turno_service.get_open_turn(uid, 'Caja 1')
    if not turn:
        dlg_err = ft.AlertDialog(title=ft.Text('Aviso'), content=ft.Text('No hay ningún turno abierto en esta caja.'))
        page.overlay.append(dlg_err)
        dlg_err.open = True
        page.update()
        return

    contado = ft.TextField(label='Efectivo contado (conteo ciego)', value='0', width=220, keyboard_type=ft.KeyboardType.NUMBER, autofocus=True)
    error = ft.Text('', color=ft.Colors.RED)

    def cerrar(e):
        try:
            val = _monto(contado.value)
            res = turno_service.close_turn(turn['id'], val, uid)
            # Mostrar resultado con esperado, contado y diferencia
            dlg.open = False
            page.update()
            
            res_dlg = ft.AlertDialog(
                modal=True,
                title=ft.Text('Resumen de Cierre de Turno'),
                content=ft.Column([
                    ft.Text(f'Efectivo esperado: {fmt_money(res["efectivo_esperado"])}'),
                    ft.Text(f'Efectivo contado: {fmt_money(res["efectivo_contado"])}'),
                    ft.Text(f'Tarjeta (aparte, no va en caja): {fmt_money(res["tarjeta"])}'),
                    ft.Text(f'Diferencia: {fmt_money(res["diferencia"])}', weight=ft.FontWeight.BOLD, 
                            color=ft.Colors.RED if res["diferencia"] != 0 else ft.Colors.GREEN)
                ], tight=True),
                actions=[ft.FilledButton('Aceptar', on_click=lambda ev: (setattr(res_dlg, 'open', False), page.update(), on_done()))]
            )
            page.overlay.append(res_dlg)
            res_dlg.open = True
            page.update()
        except Exception as exc:
            error.value = str(exc)
            page.update()

    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text('Cerrar Turno (Ciego)'),
        content=ft.Column([ft.Text('Ingresa el efectivo contado en caja sin ver el esperado:', size=13), contado, error], tight=True),
        actions=[ft.TextButton('Cancelar', on_click=lambda e: (setattr(dlg, 'open', False), page.update())),
                 ft.FilledButton('Cerrar Turno', on_click=cerrar)]
    )
    page.overlay.append(dlg)
    dlg.open = True
    page.update()

