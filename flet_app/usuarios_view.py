"""Mi POS - Usuarios con rol; solo el admin usa PIN (Fase W).

- Primer arranque sin usuarios: pide crear el admin antes de vender.
- Al abrir: el cajero entra tocando su nombre, sin PIN (o con el que el mismo
  creo, si el local enciende «Pedir PIN a los cajeros», 0.2.17); el admin pone
  su PIN. La sesion (core.session) queda activa hasta "Cambiar usuario".
- Admin: gestionar usuarios (crear, desactivar/activar, cambiar PIN, rol).

Los dialogos son modales: sin sesion no se puede cerrar el login ni vender.
Los permisos los vuelven a revisar core/ y la API; aqui solo se pregunta.
"""

import flet as ft

from core import config as core_config
from core import limite_pin, session
from core import user_service as us
from core import version
from flet_app import acerca, multicaja
from flet_app.api_client import ApiError, SinConexion
from flet_app.sin_caja1 import IngresoSinConexion, motivo_ingreso
from flet_app.theme import get_theme


def _open(page, dlg):
    async def _on_dismiss(e):
        if dlg in page.overlay:
            page.overlay.remove(dlg)
        page.update()

    dlg.on_dismiss = _on_dismiss
    page.overlay.append(dlg)
    dlg.open = True
    page.update()


def _close(page, dlg):
    dlg.open = False
    page.update()


def _pin_field(label="PIN"):
    campo = ft.TextField(label=label, password=True, can_reveal_password=True, width=300,
                         keyboard_type=ft.KeyboardType.NUMBER,
                         input_filter=ft.InputFilter(allow=True, regex_string=r"[0-9]"))

    def _tope(e):
        if campo.value and len(campo.value) > 6:
            campo.value = campo.value[:6]
            campo.update()

    campo.on_change = _tope
    return campo


def open_first_admin(page, on_done):
    """Sin usuarios todavia: crear el administrador (nombre y PIN)."""
    nombre = ft.TextField(label="Nombre del administrador", width=300, autofocus=True)
    pin, pin2 = _pin_field("PIN (4 a 6 dígitos)"), _pin_field("Repite el PIN")
    error = ft.Text("", color=ft.Colors.RED_700, size=12)

    def crear(e=None):
        if (pin.value or "") != (pin2.value or ""):
            error.value = "Los PIN no coinciden."
            page.update()
            return
        try:
            uid = us.create_user(nombre.value, "admin", pin.value)
        except ValueError as exc:
            error.value = str(exc)
            page.update()
            return
        _close(page, dlg)
        admin = us.get_user(uid)
        session.iniciar(admin)
        on_done(admin)

    pin2.on_submit = crear
    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text("Crear administrador"),
        content=ft.Column([ft.Text("Antes de vender, crea el usuario administrador de esta caja.", size=13),
                           nombre, pin, pin2, error], tight=True, width=320),
        actions=[ft.FilledButton("Crear y entrar", on_click=crear)],
    )
    _open(page, dlg)


def _motivo_login(exc, backend=None):
    """401 de la Caja 1 (clave mala o caja sin cupo, Fase AQ) y 429 (demasiados
    PIN fallidos): su mensaje; si no, sin conexion."""
    if isinstance(exc, ApiError) and exc.status == 429 and str(exc):
        return str(exc)
    if isinstance(exc, ApiError) and exc.status == 401 and str(exc):
        return f"{exc} No se puede iniciar sesión."
    if isinstance(exc, IngresoSinConexion):
        return str(exc)
    falta = backend.motivo_no_vende() if hasattr(backend, "motivo_no_vende") else None
    return "Sin conexión con la Caja 1: no se puede iniciar sesión." + (f" {falta}" if falta else "")


def open_login(page, backend, on_done, on_cancel=None):
    """Elegir usuario: el cajero entra directo, sin PIN; el admin pone su
    PIN. En una caja cliente valida contra la Caja 1."""
    error = ft.Text("", color=ft.Colors.RED_700, size=12)
    try:
        users = backend.list_users()
    except (SinConexion, ApiError) as exc:
        users = []
        error.value = _motivo_login(exc, backend)
    # En caja adicional sin sesion de admin la API solo entrega nombres y
    # si piden PIN (sin id ni rol, QA 0.2.2); en la Caja 1 la lista local
    # trae el rol.
    elegido = ft.Dropdown(label="Usuario", width=300, tooltip="Usuario",
                          options=[ft.DropdownOption(
                              key=u["nombre"],
                              text=f'{u["nombre"]} ({u["rol"]})' if u.get("rol") else u["nombre"])
                              for u in users],
                          value=users[0]["nombre"] if len(users) == 1 else None)
    pin = _pin_field()
    pin2 = _pin_field("Repite el PIN")  # 0.2.17: solo cuando el cajero crea el suyo
    pin_admin = _pin_field("PIN de un administrador")  # 0.2.18: aprueba ese primer PIN
    pin_admin.helper = "Lo escribe esa persona para aprobarlo."
    # Ingreso discreto escribiendo el nombre (solo Caja 1): así entra el
    # Developer oculto, que nunca sale en la lista. En caja adicional no.
    nombre_manual = ft.TextField(label="Nombre de usuario", width=300, visible=False)
    btn_otro_nombre = ft.TextButton("Ingresar con otro nombre", visible=not backend.is_remote)

    def _requiere_pin(nombre):
        for u in users:
            if u["nombre"] == nombre:
                return bool(u.get("requiere_pin", u.get("rol") == "admin"))
        return True  # nombre escrito a mano (admin o Developer): con PIN

    def _crea_pin(nombre):
        return any(u["nombre"] == nombre and u.get("crear_pin") for u in users)

    def _sync_pin():
        nombre = (nombre_manual.value or "").strip() if nombre_manual.visible else elegido.value
        pin.visible = _requiere_pin(nombre) if nombre else True
        pin2.visible = pin_admin.visible = _crea_pin(nombre)
        pin.label = "Crea tu PIN (4 a 6 dígitos)" if pin2.visible else "PIN"
        pin2.value = pin_admin.value = ""
        if not pin.visible:
            pin.value = ""

    def _toggle_manual(e=None):
        nombre_manual.visible = not nombre_manual.visible
        elegido.visible = not nombre_manual.visible
        btn_otro_nombre.text = "Elegir de la lista" if nombre_manual.visible else "Ingresar con otro nombre"
        _sync_pin()
        page.update()

    btn_otro_nombre.on_click = _toggle_manual
    nombre_manual.on_change = lambda e: (_sync_pin(), page.update())

    def _al_elegir(e=None):
        pin.value = ""  # lo escrito era de otra persona
        _sync_pin()
        error.value = ""
        if elegido.value and not pin.visible:
            entrar()  # cajero: entra directo, sin PIN
        else:
            error.value = motivo_ingreso(backend, elegido.value) or ""  # admin sin la Caja 1: se dice al elegirlo
            page.update()

    elegido.on_select = _al_elegir
    _sync_pin()

    def entrar(e=None):
        nombre = (nombre_manual.value or "").strip() if nombre_manual.visible else elegido.value
        if (not backend.is_remote and nombre
                and nombre.casefold() == us.DEVELOPER_NOMBRE.casefold()
                and (not us.existe_developer() or us.developer_pin_pendiente())):
            error.value = "Ese acceso no está habilitado en este computador."
            page.update()
            return
        crear = pin2.visible
        if crear and (pin.value or "") != (pin2.value or ""):
            error.value = "Los PIN no coinciden."
            page.update()
            return
        aprueba, pin_admin.value = pin_admin.value, ""  # no queda escrito en la pantalla
        try:
            user = (backend.login(nombre, pin.value, crear=True, pin_admin=aprueba) if crear
                    else backend.login(nombre, pin.value))
        except (ValueError, limite_pin.PinBloqueado) as exc:
            error.value = str(exc)
            page.update()
            return
        except (SinConexion, ApiError) as exc:
            error.value = (str(exc) if crear and getattr(exc, "status", None) == 400  # el PIN elegido no sirve o falta aprobarlo
                           else _motivo_login(exc, backend))
            page.update()
            return
        if not user:
            error.value = ("PIN incorrecto o usuario desactivado." if pin.visible
                           else "Ese usuario no puede entrar: revisa que esté activo.")
            pin.value = ""
            page.update()
            return
        _close(page, dlg)
        on_done(user)

    def reintentar(e=None):
        _close(page, dlg)
        if backend.is_remote:
            backend.ping()  # si la Caja 1 ya volvio, se ingresa con ella
        open_login(page, backend, on_done, on_cancel)

    actions = [ft.TextButton("Reintentar", on_click=reintentar), ft.FilledButton("Entrar", on_click=entrar)]
    if on_cancel is not None:
        # Cambiar usuario con sesion activa: cancelar vuelve a esa sesion, no desconecta.
        def cancelar(e=None):
            _close(page, dlg)
            on_cancel()
        actions.insert(0, ft.TextButton("Cancelar", on_click=cancelar))
    if backend.is_remote:
        # Sin sesion solo se puede corregir la conexion; el resto de Configuracion es de admin.
        actions.insert(0, ft.TextButton("Conexión con la Caja 1", icon=ft.Icons.LAN,
                                        on_click=lambda e: open_connection(page, backend, dlg, reintentar)))
    def ver_acerca(e=None):
        # Sin ingresar tambien: si no se puede entrar es cuando mas se necesita el diagnostico.
        dlg.open = False
        acerca.abrir(page, get_theme(core_config.load_config().get("theme")), backend, al_cerrar=volver)

    def volver():
        if dlg not in page.overlay:
            page.overlay.append(dlg)
        dlg.open = True
        page.update()

    pin.on_submit = pin2.on_submit = pin_admin.on_submit = entrar
    btn_acerca = ft.TextButton(f"Mi POS {version.VERSION}", tooltip="Acerca de Mi POS y diagnóstico", on_click=ver_acerca)
    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text("Iniciar sesión"),
        content=ft.Column([elegido, nombre_manual, pin, pin2, pin_admin, btn_otro_nombre, error, btn_acerca], tight=True, width=320),
        actions=actions,
    )
    _open(page, dlg)


def open_connection(page, backend, login_dlg, reabrir_login):
    """Caja cliente sin sesion: corregir direccion y clave de la Caja 1. Nada mas."""
    cfg = core_config.load_config()
    url = ft.TextField(label="Dirección de la Caja 1", value=cfg.get("server_url") or "", width=320)
    clave = ft.TextField(label="Clave de la Caja 1", value=cfg.get("api_token") or "", width=320,
                         password=True, can_reveal_password=True)
    error = ft.Text("", color=ft.Colors.RED_700, size=12)

    def guardar(e=None):
        try:
            nueva_url, nueva_clave = multicaja.save_client_connection(url.value, clave.value)
        except (ValueError, OSError) as exc:
            error.value = str(exc)
            page.update()
            return
        # Se aplica al momento: el login vuelve a intentar con la Caja 1 corregida.
        backend.base_url = nueva_url
        backend._headers["X-Caja-Token"] = nueva_clave  # conserva el id de la caja (Fase AQ)
        if hasattr(backend, "cerrar_sesion_api"):
            backend.cerrar_sesion_api()  # el token anterior era de la otra conexion
        _close(page, sub)
        reabrir_login()

    def cancelar(e=None):
        _close(page, sub)
        login_dlg.open = True
        page.update()

    clave.on_submit = guardar
    sub = ft.AlertDialog(
        modal=True,
        title=ft.Text("Conexión con la Caja 1"),
        content=ft.Column([ft.Text("Si la Caja 1 cambió de dirección o de clave, corrígela aquí.", size=13),
                           url, clave, error], tight=True, width=340),
        actions=[ft.TextButton("Cancelar", on_click=cancelar), ft.FilledButton("Guardar y reintentar", on_click=guardar)],
    )
    login_dlg.open = False  # un modal a la vez; Cancelar lo vuelve a mostrar
    _open(page, sub)


def require_session(page, backend, on_done, on_cancel=None):
    """Pide crear el admin (solo base local y sin usuarios) o iniciar sesion."""
    if not backend.is_remote and not us.has_admin():
        open_first_admin(page, lambda u: (session.iniciar(u), on_done()))
    else:
        open_login(page, backend, lambda u: (session.iniciar(u), on_done()), on_cancel)


def open_users_admin(page):
    """Gestion de usuarios (solo admin, solo en la base local / Caja 1)."""
    lista = ft.Column(tight=True, spacing=4, scroll=ft.ScrollMode.AUTO,
                      height=min(260, max(120, (getattr(page, 'height', None) or 768) - 440)))
    msg = ft.Text("", size=12)
    nombre = ft.TextField(label="Nombre", width=200)
    rol = ft.Dropdown(label="Rol", width=130, value="cajero", tooltip="Rol",
                      options=[ft.DropdownOption(key="cajero", text="Cajero"),
                               ft.DropdownOption(key="admin", text="Admin")])
    pin = _pin_field()
    pin.width = 150
    pin.visible = False  # solo el administrador usa PIN; el cajero no

    def _sync_pin_nuevo(e=None):
        pin.visible = rol.value == "admin"
        if not pin.visible:
            pin.value = ""
        page.update()

    rol.on_select = _sync_pin_nuevo

    def show(text, ok):
        msg.value = text
        msg.color = ft.Colors.GREEN_700 if ok else ft.Colors.RED_700

    def run(fn, ok_text):
        try:
            fn()
            show(ok_text, True)
        except (ValueError, PermissionError) as exc:
            show(getattr(exc, "mensaje", None) or str(exc), False)
        refresh()

    def cambiar_pin(u):
        nuevo = _pin_field("PIN nuevo")

        def ok(e=None):
            _close(page, sub)
            run(lambda: us.update_user_pin(u["id"], nuevo.value), f'PIN de {u["nombre"]} cambiado.')

        nuevo.on_submit = ok
        sub = ft.AlertDialog(modal=True, title=ft.Text(f'Cambiar PIN de {u["nombre"]}'), content=nuevo,
                             actions=[ft.TextButton("Cancelar", on_click=lambda e: _close(page, sub)),
                                      ft.FilledButton("Guardar", on_click=ok)])
        _open(page, sub)

    def hacer_admin(u):
        # El cajero no tenía PIN: al pasar a administrador se le crea uno.
        nuevo, nuevo2 = _pin_field("PIN nuevo (4 a 6 dígitos)"), _pin_field("Repite el PIN")
        err = ft.Text("", color=ft.Colors.RED_700, size=12)

        def ok(e=None):
            if (nuevo.value or "") != (nuevo2.value or ""):
                err.value = "Los PIN no coinciden."
                page.update()
                return
            _close(page, sub)
            run(lambda: us.update_user_role(u["id"], "admin", nuevo.value),
                f'{u["nombre"]} ahora es administrador.')

        nuevo2.on_submit = ok
        sub = ft.AlertDialog(
            modal=True, title=ft.Text(f'Hacer administrador a {u["nombre"]}'),
            content=ft.Column([ft.Text("El administrador entra con PIN. Crea el suyo:", size=13),
                               nuevo, nuevo2, err], tight=True, width=320),
            actions=[ft.TextButton("Cancelar", on_click=lambda e: _close(page, sub)),
                     ft.FilledButton("Guardar", on_click=ok)])
        _open(page, sub)

    def refresh():
        lista.controls = []
        for u in us.list_users():
            activo = bool(u["activo"])
            lista.controls.append(ft.Row([
                ft.Text(f'{u["nombre"]} · {u["rol"]}' + ("" if activo else " · desactivado"), expand=True),
                ft.TextButton("Cambiar PIN", visible=u["rol"] == "admin",
                              on_click=lambda e, u=u: cambiar_pin(u)),
                ft.TextButton("Borrar PIN", visible=u["rol"] == "cajero" and u["requiere_pin"] and not u["crear_pin"],
                              tooltip="Creará uno nuevo la próxima vez que entre, con la aprobación de un administrador",
                              on_click=lambda e, u=u: run(
                                  lambda: us.borrar_pin_cajero(u["id"]),
                                  f'PIN de {u["nombre"]} borrado: crea uno nuevo la próxima vez que entre, y tú lo apruebas con el tuyo.')),
                ft.TextButton("Hacer cajero" if u["rol"] == "admin" else "Hacer admin",
                              on_click=lambda e, u=u: (
                                  run(lambda: us.update_user_role(u["id"], "cajero"),
                                      "Rol actualizado. " + ("Crea su PIN al entrar, con tu aprobación." if core_config.cajero_pin()
                                                             else "Entra sin PIN."))
                                  if u["rol"] == "admin" else hacer_admin(u))),
                ft.TextButton("Desactivar" if activo else "Activar",
                              on_click=lambda e, u=u, a=activo: run(
                                  lambda: us.update_user_status(u["id"], 0 if a else 1), "Estado actualizado.")),
            ]))
        page.update()

    def crear(e=None):
        run(lambda: us.create_user(nombre.value, rol.value, pin.value), "Usuario creado.")
        if msg.color == ft.Colors.GREEN_700:
            nombre.value = pin.value = ""
            page.update()

    dlg = ft.AlertDialog(
        title=ft.Text("Usuarios"),
        content=ft.Column([lista, ft.Divider(),
                           ft.Text("Nuevo usuario", weight=ft.FontWeight.BOLD),
                           ft.Row([nombre, rol, pin]),
                           ft.Text("Cajero: vende y ve productos, entra tocando su nombre, "
                                   + ("y con el PIN que crea la primera vez y un administrador aprueba. " if core_config.cajero_pin() else "sin PIN. ")
                                   + "Administrador: además configura, ve reportes y "
                                   "anula ventas, y entra con un PIN de 4 a 6 números.", size=12),
                           msg], tight=True, width=600),
        actions=[ft.FilledButton("Crear usuario", on_click=crear),
                 ft.TextButton("Cerrar", on_click=lambda e: _close(page, dlg))],
    )
    refresh()
    _open(page, dlg)
