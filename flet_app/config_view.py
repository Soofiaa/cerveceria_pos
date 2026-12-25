"""Mi POS en Flet - Vista Configuracion (Fase 3).

Datos del negocio (nombre, RUT, direccion, telefono, logo_path como texto),
selector de temas e "Impresora y correo"
(lo que antes era el dialogo de Configuracion de la fase 2: impresora de
boletas y correo SMTP opcional, con la misma persistencia de flet_app.boletas).

- El tema se aplica de inmediato: se avisa a main.py con on_theme_change,
  que repinta la app sin reconstruir el ticket ni perder la busqueda.
- Guardar pide confirmacion y escribe config.json (core.config).

Flet 1.1.2: Dropdown usa on_select (no on_change).
"""

import asyncio
import base64
import os
import socket
import sqlite3
from datetime import datetime

import flet as ft

from core import cajas_service
from core import config as core_config
from core import licencia as core_licencia
from core import llave_soporte
from core import registro_errores, respaldo_externo, respaldo_service
from core import session as core_session
from core import user_service as us
from core.utils_format import fmt_fecha_hora, fmt_rut
from flet_app import boletas as bol
from flet_app import multicaja
from flet_app.api_client import ApiError, SinConexion
from flet_app.envases_view import MOSTRAR_ENVASES, EnvasesConfig
from flet_app.respaldo_view import RegistroErroresBox, RespaldoExternoBox
from flet_app.theme import THEMES

THEME_LABELS = {
    "lila": "Flor de lila",
    "rosa": "Pétalo",
    "oceano": "Brisa marina",
    "cafe": "Café con leche",
    "cerveceria": "Ámbar dorado",
    "menta": "Menta fresca",
    "noche": "Noche de lilas",
    "supermercado": "Verde almacén",
    "minimarket": "Naranjo de barrio",
    "carniceria": "Rojo mercado",
}
MODE_LABELS = {
    "standalone": "La única caja del local",
    "server": "La caja principal (las demás se conectan a esta)",
    "client": "Una caja adicional (se conecta a la principal)",
}

INVENTARIO_PUERTO = 8780


def _ip_local():
    """IP local de esta maquina sin enviar trafico (truco del socket UDP)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
    except Exception:
        ip = "127.0.0.1"
    finally:
        s.close()
    return ip


def _qr_svg(texto):
    """Codigo QR en SVG (texto). Requiere qrcode>=7."""
    import qrcode
    import qrcode.image.svg
    factory = qrcode.image.svg.SvgPathImage
    img = qrcode.make(texto, image_factory=factory, box_size=10, border=4)
    return img.to_string(encoding="unicode")


def _color(colors, *claves):
    """Primer color presente; un tema sin clave de aviso no revienta la vista
    (colors.get(k, colors["warning"]) evalua el default igual y da KeyError)."""
    for k in claves:
        if colors.get(k):
            return colors[k]
    return colors.get("text")


def _caps(text, colors):
    return ft.Text(text.upper(), size=11, weight=ft.FontWeight.W_800, color=colors["secondary"])


class ConfigView(ft.Column):
    def __init__(self, page, colors, on_theme_change, on_saved, backend=None, licencia=None,
                 on_licencia_change=None, on_restaurado=None, on_llave=lambda: None,
                 on_respaldo_externo=lambda: None):
        super().__init__(expand=True, spacing=12, scroll=ft.ScrollMode.AUTO,
                         on_scroll=self._al_desplazar)
        self._scroll = 0  # posicion, para no perderla al cambiar de tema
        self._on_restaurado = on_restaurado
        self._page = page
        self.colors = colors
        self._on_theme_change = on_theme_change
        self._on_saved = on_saved
        self.backend = backend
        self.is_remote = getattr(backend, "is_remote", False)
        self._on_licencia_change = on_licencia_change
        self.lic_info = ft.Column(spacing=2, tight=True)
        self.lic_msg = ft.Text("", size=12, visible=False)
        self.lic_picker = ft.FilePicker()  # servicio: se registra solo en la pagina
        self.btn_licencia = ft.OutlinedButton("Cargar archivo de licencia", icon=ft.Icons.UPLOAD_FILE,
                                              on_click=self._pick_licencia)
        self.btn_licencia_pegar = ft.OutlinedButton("Pegar licencia", icon=ft.Icons.CONTENT_PASTE,
                                                    on_click=self._pegar_licencia)

        cfg = core_config.load_config()
        _cfg, boleta_cfg, smtp_cfg = bol.load_settings()
        self._smtp_cfg = smtp_cfg
        server_cfg = {}
        self._server_cfg = server_cfg
        business_note = ""
        if self.is_remote:
            try:
                server_cfg = self.backend.config()
                self._server_cfg = server_cfg
                business_note = "Los datos del negocio se editan en la Caja 1."
            except (SinConexion, ApiError):
                business_note = "Sin conexión con la Caja 1."

        if self.is_remote:
            # Datos del negocio de la Caja 1 (vacios si no responde). El logo no
            # viaja por la API: se muestra vacio en vez de el logo local.
            cfg = dict(cfg, business_name=server_cfg.get("business_name", ""),
                       rut=server_cfg.get("rut", ""), comprobante_rut=server_cfg.get("comprobante_rut", True),
                       address=server_cfg.get("address", ""),
                       phone=server_cfg.get("phone", ""), logo_path="")

        self.in_name = self._field("Nombre del negocio", cfg.get("business_name", ""), disabled=self.is_remote)
        self.in_rut = self._field("RUT (opcional)", fmt_rut(cfg.get("rut")), disabled=self.is_remote)
        self.in_rut.hint_text = "76.123.456-7"
        self.in_rut.on_blur = self._formatear_rut
        self.sw_rut = ft.Switch(label="Mostrar el RUT en el comprobante",
                                value=bool(cfg.get("comprobante_rut", True)), disabled=self.is_remote)
        self.in_address = self._field("Dirección", cfg.get("address", ""), disabled=self.is_remote)
        self.in_phone = self._field("Teléfono", cfg.get("phone", ""), disabled=self.is_remote)
        self.in_logo = self._field("Logo del negocio (opcional)", cfg.get("logo_path", ""), disabled=self.is_remote)
        self.logo_picker = ft.FilePicker()  # servicio: se registra solo en la pagina
        self.btn_logo = ft.OutlinedButton("Elegir imagen", icon=ft.Icons.IMAGE_OUTLINED,
                                          disabled=self.is_remote, on_click=self._pick_logo)
        self.business_note = ft.Text(business_note, size=12, color=colors["secondary"], visible=self.is_remote)

        # Mesas (modo restaurante). En una caja adicional se configuran en la Caja 1.
        self.sw_tables = ft.Switch(label="Atender mesas (restorán)", value=bool(cfg.get("tables_enabled")),
                                   disabled=self.is_remote)
        self.in_tables = ft.TextField(
            label="Mesas (una por línea)", value="\n".join(core_config.get_tables(cfg)),
            multiline=True, min_lines=3, max_lines=8, width=400, color=colors["text"],
        )
        self.tables_note = ft.Text(
            "Las mesas se configuran en la Caja 1." if self.is_remote else
            "«Mostrador» siempre existe: no hace falta escribirlo.",
            size=12, color=colors["secondary"],
        )
        # Fase AK: pagina al abrir la app. "Mesas" se ignora si el modo mesas esta apagado.
        self.dd_pagina = ft.Dropdown(
            label="Página inicial", tooltip="Página inicial", width=320, color=colors["text"],
            value="mesas" if cfg.get("pagina_inicial") == "mesas" else "productos",
            options=[ft.DropdownOption(key="productos", text="Productos (venta)"),
                     ft.DropdownOption(key="mesas", text="Mesas (salón)")],
            disabled=self.is_remote,
        )
        self.tables_box = ft.Column(
            [_caps("Mesas", colors), self.tables_note]
            + ([] if self.is_remote else [self.sw_tables, self.in_tables, self.dd_pagina]),
            tight=True,
        )

        # Fiados (Fase Z). En una caja adicional se configuran en la Caja 1.
        self.sw_fiados = ft.Switch(label="Permitir fiados", value=bool(cfg.get("fiados_enabled", True)),
                                   disabled=self.is_remote)
        self.fiados_box = ft.Column(
            [_caps("Fiados", colors)]
            + ([ft.Text("Los fiados se configuran en la Caja 1.", size=12, color=colors["secondary"])]
               if self.is_remote else [self.sw_fiados]),
            tight=True,
        )

        # Propina opcional: apagada por defecto; no es venta ni ganancia.
        self.sw_propina = ft.Switch(label="Permitir propina",
                                    # Lo guardado, no lo que rige: en Modo local no rige y Guardar lo borraria.
                                    value=cfg.get("propina_enabled", False) is True,
                                    disabled=self.is_remote)
        self.propina_box = ft.Column(
            [_caps("Propina", colors)]
            + ([ft.Text("La propina se configura en la Caja 1.", size=12, color=colors["secondary"])]
               if self.is_remote else [
                   self.sw_propina,
                   ft.Text("Al cobrar se sugiere el 10% y se puede cambiar o dejar en $0. "
                           "La propina no cuenta como venta ni ganancia.", size=12, color=colors["secondary"])]),
            tight=True,
        )

        # Inventario (Fase AN). Solo en la Caja 1; apagar o prender pide confirmacion y se guarda con Guardar.
        self.sw_inventario = ft.Switch(label="Llevar inventario (stock)", value=core_config.inventario_enabled(cfg),
                                       disabled=self.is_remote, on_change=self._ask_inventario)
        self.inventario_box = ft.Column(
            [_caps("Inventario", colors)]
            + ([ft.Text("El inventario se configura en la Caja 1.", size=12, color=colors["secondary"])]
               if self.is_remote else [
                   self.sw_inventario,
                   ft.Text("Apagado: las ventas no descuentan stock y se esconden Compras, kardex, stock y la "
                           "lista de compras. No se borra nada.", size=12, color=colors["secondary"])]),
            tight=True,
        )

        # 0.2.15: contar el efectivo al cerrar turno. Solo admin (guardar exige admin)
        # y en la Caja 1; la caja adicional sigue a la Caja 1.
        self.sw_conteo_cierre = ft.Switch(
            label="Contar el efectivo al cerrar turno",
            value=core_config.contar_efectivo_cierre(cfg),
            disabled=self.is_remote)
        self.conteo_cierre_box = ft.Column(
            [_caps("Cierre de turno", colors)]
            + ([ft.Text("El cierre de turno se configura en la Caja 1.", size=12, color=colors["secondary"])]
               if self.is_remote else [
                   self.sw_conteo_cierre,
                   ft.Text("Apagado: al cerrar turno no se pide el efectivo contado y el cierre "
                           "queda marcado «sin conteo», sin diferencia. El esperado se sigue guardando.",
                           size=12, color=colors["secondary"])]),
            tight=True,
        )

        # 0.2.17: PIN de cajeros, apagado por defecto. Solo en la Caja 1; las demás la siguen.
        self.sw_cajero_pin = ft.Switch(label="Pedir PIN a los cajeros", value=core_config.cajero_pin(cfg),
                                       disabled=self.is_remote)
        self.cajero_pin_box = ft.Column(
            [_caps("Ingreso de cajeros", colors)]
            + ([ft.Text("El PIN de los cajeros se configura en la Caja 1.", size=12, color=colors["secondary"])]
               if self.is_remote else [
                   self.sw_cajero_pin,
                   ft.Text("Apagado: el cajero entra solo con su nombre. Encendido: cada cajero crea su PIN la próxima "
                           "vez que entre, un administrador lo aprueba ahí con el suyo, y después se lo pide. Si lo olvida, bórraselo en Usuarios. Sin conexión con "
                           "la Caja 1 se entra sin PIN para no dejar de vender, y queda en Reportes › Borrados.",
                           size=12, color=colors["secondary"])]),
            tight=True,
        )

        # 0.2.23: pitido al escanear, de esta caja (su parlante), tambien en caja adicional.
        self.sw_sonido = ft.Switch(label="Sonido al escanear",
                                   value=core_config.sonido_escaneo(cfg))
        self.sonido_box = ft.Column(
            [_caps("Sonido de caja", colors), self.sw_sonido,
             ft.Text("Un pitido corto cuando el producto entra al ticket y uno grave cuando el "
                     "código no se encuentra, para no mirar la pantalla por cada producto.",
                     size=12, color=colors["secondary"])],
            tight=True,
        )

        # Boleta electrónica: SOLO el Developer la ve/edita. Los controles
        # parten vacíos y se pueblan recién en su sesión (refresh_boleta_session):
        # para admin/cajero ni los valores ni la clave quedan en la pantalla.
        self._boleta_cargada_para = None
        self.sw_dte = ft.Switch(label="Emitir boleta electrónica", value=False,
                                on_change=self._sync_dte_warning)
        self.dte_warning = ft.Text(
            "Faltan nombre o RUT del negocio: debe completarlos el administrador en Configuración → Negocio.",
            size=12, color=_color(colors, "warning", "danger"),
        )
        # Fase AA: proveedor real (OpenFactura) o simulacion; sandbox por defecto.
        self.dd_dte_proveedor = ft.Dropdown(
            label="Proveedor", tooltip="Proveedor de boleta electrónica",
            value="simulacion",
            options=[ft.DropdownOption(key="simulacion", text="Simulación (sin valor tributario)"),
                     ft.DropdownOption(key="openfactura", text="OpenFactura (Haulmer)")],
            width=380, on_select=self._sync_dte_warning,
        )
        self.dd_dte_ambiente = ft.Dropdown(
            label="¿Pruebas o boletas de verdad?", tooltip="Ambiente de OpenFactura",
            value="sandbox",
            options=[ft.DropdownOption(key="sandbox", text="Solo pruebas (no vale ante el SII)"),
                     ft.DropdownOption(key="produccion", text="Boletas de verdad (van al SII)")],
            width=380, on_select=self._sync_dte_warning,
        )
        self.in_of_apikey = ft.TextField(
            label="Clave de OpenFactura", value="", width=380, password=True, can_reveal_password=True,
            color=colors["text"], hint_text="",
        )
        self._of_apikey = ""
        self.in_dte_giro = self._field("Giro del negocio (como en el SII)", "")
        self.in_dte_comuna = self._field("Comuna", "", width=240)
        self.in_dte_sucur = self._field("Código sucursal SII (opcional)", "", width=240)
        self.in_dte_acteco = self._field("Código de actividad (opcional)", "", width=240)
        self.dte_prod_warning = ft.Text(
            "Producción: cada venta emite una boleta real ante el SII.",
            size=12, color=colors["danger"], weight=ft.FontWeight.BOLD,
        )
        self.of_box = ft.Column(
            [self.dd_dte_ambiente, self.dte_prod_warning, self.in_of_apikey, self.in_dte_giro,
             ft.Row([self.in_dte_comuna, self.in_dte_sucur], spacing=12), self.in_dte_acteco,
             ft.Text("Esta clave se guarda solo en esta computadora. La consigues en tu cuenta de OpenFactura.",
                     size=12, color=colors["secondary"])],
            tight=True,
        )
        self.dte_sim_note = ft.Text(
            "La simulación es interna, sin valor tributario: ningún documento sale de la aplicación.",
            size=12, color=colors["secondary"],
        )
        self.btn_cambiar_pin_dev = ft.TextButton(
            "Cambiar mi PIN", icon=ft.Icons.PIN, on_click=self._cambiar_pin_developer,
            style=ft.ButtonStyle(color=colors["primary"]))
        self.dte_box = ft.Column(
            [_caps("Boleta electrónica", colors), self.sw_dte, self.dd_dte_proveedor,
             self.dte_sim_note, self.of_box, self.dte_warning, self.btn_cambiar_pin_dev],
            tight=True, visible=False,
        )
        # 0.2.10: soporte abre el candado con su archivo llave firmado (solo en la Caja 1).
        self._on_llave = on_llave
        self.llave_picker = ft.FilePicker()
        self.btn_llave = ft.OutlinedButton("Abrir con archivo llave", icon=ft.Icons.KEY, height=44,
                                           on_click=self._pick_llave, visible=not self.is_remote)
        self.llave_msg = ft.Text("", size=12, color=colors["danger"])
        self.dte_locked_box = ft.Column(
            [_caps("Boleta electrónica", colors),
             ft.Row([ft.Icon(ft.Icons.LOCK_OUTLINE, size=20, color=colors["secondary"]),
                     ft.Text("Bloqueado. Esta configuración la hace el soporte de Mi POS.",
                             size=13, color=colors["secondary"])], spacing=8),
             self.btn_llave, self.llave_msg],
            tight=True,
        )
        self._sync_dte_warning()

        theme = cfg.get("theme", "lila")
        self.theme_active = theme if theme in THEMES else "lila"
        self.theme_row = ft.Row(wrap=True, spacing=8)
        self._paint_theme_buttons()

        # Impresora y correo (fusionado desde el antiguo dialogo).
        self.dd_mode = ft.Dropdown(
            label="Cómo imprimir",
            value=boleta_cfg.get("print_mode") or "windows",
            options=[ft.DropdownOption(key=k, text=v) for k, v in bol.PRINT_MODES.items()],
            width=380, on_select=self._sync_printer_visibility,
        )
        printers = bol.list_windows_printers()
        current = boleta_cfg.get("printer") or bol.default_windows_printer()
        self.dd_printer = ft.Dropdown(
            label="Impresora de Windows",
            value=current if current in printers else None,
            options=[ft.DropdownOption(key=p, text=p) for p in printers],
            width=380,
        )
        self.dd_paper = ft.Dropdown(
            label="Ancho de papel",
            value=str(boleta_cfg.get("paper_mm") or 80),
            options=[ft.DropdownOption(key="80", text="80 mm"), ft.DropdownOption(key="58", text="58 mm")],
            width=180,
        )
        self.in_host = self._field("IP de la térmica (red)", boleta_cfg.get("host") or "", width=240)
        self.in_port = self._field("Puerto", str(boleta_cfg.get("port") or 9100), width=120)
        self.net_row = ft.Row([self.in_host, self.in_port], visible=False)
        self.no_printers = ft.Text(
            "Windows no muestra ninguna impresora. Conecta la impresora de boletas.",
            color=colors["danger"], size=12, visible=not printers,
        )

        # 0.2.19: cajon de dinero. De esta caja, como la impresora a la que va enchufado.
        self.sw_cajon = ft.Switch(label="Abrir el cajón al cobrar en efectivo", value=bool(boleta_cfg.get("abrir_cajon")))
        self.btn_cajon = ft.OutlinedButton("Probar cajón", on_click=self._probar_cajon)
        self.cajon_msg = ft.Text("", size=12, visible=False)
        self.cajon_box = ft.Column([
            _caps("Cajón de dinero", colors),
            self.sw_cajon,
            ft.Text("Solo si tienes un cajón enchufado a la impresora térmica de boletas de esta caja. Si no se abre, la "
                    "venta se cobra igual y el error queda en Registro de errores.", size=12, color=colors["secondary"]),
            ft.Row([self.btn_cajon, self.cajon_msg], wrap=True, spacing=12),
        ], tight=True, spacing=8)

        self.chk_email = ft.Checkbox(
            label="Enviar comprobantes por correo (opcional)",
            value=bol.email_enabled(smtp_cfg),
            on_change=self._sync_printer_visibility,
        )
        self.in_smtp_host = self._field("Servidor SMTP", smtp_cfg.get("host") or "", width=260)
        self.in_smtp_port = self._field("Puerto SMTP", str(smtp_cfg.get("port") or 587), width=100)
        self.dd_smtp_sec = ft.Dropdown(
            label="Seguridad",
            value=smtp_cfg.get("security") or "starttls",
            options=[ft.DropdownOption(key="starttls", text="Seguridad normal (recomendada)"),
                     ft.DropdownOption(key="ssl", text="Seguridad antigua (SSL)")],
            width=380,
        )
        self.in_smtp_user = self._field("Usuario (correo de envío)", smtp_cfg.get("user") or "", width=380)
        self.in_smtp_pass = ft.TextField(
            label="Contraseña de aplicación", value="", width=380, password=True,
            can_reveal_password=True, color=colors["text"],
            hint_text="Guardada" if smtp_cfg.get("password_dpapi") else "",
        )
        self.email_box = ft.Column(
            [
                ft.Row([self.in_smtp_host, self.in_smtp_port]),
                self.dd_smtp_sec, self.in_smtp_user, self.in_smtp_pass,
            ],
            tight=True, visible=bool(self.chk_email.value),
        )
        self._sync_printer_visibility()

        # Modo de la caja (Fase 5.1). Se aplica al reiniciar la app.
        caja = multicaja.get_caja_settings(cfg)
        self.dd_caja_mode = ft.Dropdown(
            label="¿Qué caja es esta?",
            tooltip="¿Qué caja es esta?",
            value=caja["mode"],
            options=[ft.DropdownOption(key=k, text=v) for k, v in MODE_LABELS.items()],
            width=560, on_select=self._sync_caja_visibility,
        )
        self.in_caja_name = self._field("Nombre de esta caja", cfg.get("caja_name") or "")
        self.in_caja_number = self._field("Número de caja", str(caja["caja_number"]), width=140)
        self.in_server_url = self._field("Dirección de la Caja 1", cfg.get("server_url") or "")
        # Caja adicional: pega aqui la clave que muestra la Caja 1.
        self.in_api_token = ft.TextField(
            label="Clave de la Caja 1", value=cfg.get("api_token") or "", width=400,
            password=True, can_reveal_password=True, color=self.colors["text"],
        )
        self.caja_server_box = ft.Column([self.in_server_url, self.in_api_token], tight=True)
        # Caja 1: muestra la clave enmascarada; el boton copia la completa.
        self._token_completo = str(cfg.get("api_token") or "")
        self.txt_token = ft.TextField(
            label="Clave de esta Caja 1 (cópiala en las cajas adicionales)",
            value=self._mascarar_token(self._token_completo),
            read_only=True, width=340, color=colors["text"],
            hint_text="Se genera al iniciar la Caja 1",
        )
        self.clipboard = ft.Clipboard()  # servicio: se registra solo en la pagina
        self.btn_copy_token = ft.IconButton(
            ft.Icons.CONTENT_COPY, tooltip="Copiar la clave", on_click=self._copy_token,
        )
        self.caja_token_box = ft.Column(
            [ft.Row([self.txt_token, self.btn_copy_token], spacing=4),
             ft.Text("Sin esta clave, las cajas adicionales no pueden conectarse a la Caja 1.",
                     size=12, color=colors["secondary"])],
            tight=True,
        )

        # ---------- Inventario en el telefono (solo admin, solo Caja 1 servidor) ----------
        # QA 0.2.2: la clave NO se genera al construir la vista (antes del
        # login, como cajero o en una caja adicional). La carga
        # refresh_inventario_session() recien con sesion de admin local.
        self._inventory_key_completo = ""
        self.txt_inv_key = ft.TextField(
            label="Clave de inventario del telefono",
            value="",
            read_only=True, width=340, color=colors["text"],
            hint_text="Se genera al iniciar la Caja 1",
        )
        self.btn_copy_inv_key = ft.IconButton(
            ft.Icons.CONTENT_COPY, tooltip="Copiar la clave", on_click=self._copy_inv_key,
        )
        self.inv_url = ft.TextField(
            label="Enlace para ver el inventario (cópialo o escanea el QR)",
            value="", read_only=True, width=520, color=colors["text"],
        )
        self.btn_regenerar_inv = ft.TextButton(
            "Regenerar clave",
            on_click=self._ask_regenerar_inv_key,
            style=ft.ButtonStyle(color=colors["danger"]),
        )
        self.qr_img = ft.Image(src="", width=220, height=220, visible=False)
        self.qr_no_img = ft.Text("No se pudo generar el código QR. Copia el enlace y ábrelo en el teléfono.", color=colors["text"], visible=False)
        self.inv_box = ft.Column(
            [
                _caps("Ver inventario en el teléfono", colors),
                ft.Row([self.txt_inv_key, self.btn_copy_inv_key], spacing=4),
                self.inv_url,
                ft.Text("El teléfono solo se actualiza si esta caja está encendida, con la aplicación abierta.", size=12, color=colors["secondary"]),
                ft.Row([self.btn_regenerar_inv, self.qr_img, self.qr_no_img], spacing=16, vertical_alignment=ft.CrossAxisAlignment.START),
                ft.Text("Solo lectura: el telefono solo puede ver el inventario. "
                        "Al regenerar la clave, los telefonos con el enlace anterior dejan de funcionar.",
                        size=12, color=colors["secondary"]),
            ],
            tight=True,
            visible=False,
        )
        self.inv_nota_remota = ft.Text(
            "El enlace y el QR de inventario se generan en la Caja 1 "
            "(Configuración → Cajas o Productos → Ver en el teléfono).",
            size=12.5, color=colors["secondary"], visible=False,
        )
        self._sync_caja_visibility()

        # Licencia (Fase T/U): modo de operacion (normal, solo_lectura, etc.)
        self.lic_box = ft.Column(
            [_caps("Licencia", colors), self.lic_info,
             ft.Row([self.btn_licencia, self.btn_licencia_pegar], spacing=8), self.lic_msg], tight=True,
        )
        self._show_licencia(licencia if licencia is not None else core_licencia.leer_licencia_archivo())

        # Respaldos (Fase AO): restaurar solo en la Caja 1; una caja cliente no tiene base propia.
        self.resp_list = ft.Column(spacing=4, tight=True, scroll=ft.ScrollMode.AUTO, height=240)
        self.resp_msg = ft.Text("", size=12, visible=False)
        self.resp_picker = ft.FilePicker()
        self.externo_box = RespaldoExternoBox(page, colors, on_cambio=self._cambio_respaldo_externo)
        self._on_respaldo_externo = on_respaldo_externo
        self.resp_box = ft.Column(
            [_caps("Respaldos", colors),
             ft.Text("Mi POS guarda un respaldo automático cada día. Restaurar reemplaza los datos "
                     "actuales por los del respaldo.", size=12, color=colors["secondary"]),
             self.resp_list,
             ft.OutlinedButton("Elegir otro archivo de respaldo", icon=ft.Icons.FOLDER_OPEN, height=48,
                               on_click=self._pick_respaldo),
             self.resp_msg, ft.Divider(), self.externo_box, ft.Divider()],
            tight=True, visible=not self.is_remote,
        )
        self.registro_box = RegistroErroresBox(page, colors, backend)  # cada caja tiene el suyo
        if not self.is_remote:
            self._listar_respaldos()

        # Cupos de cajas (Fase AQ): solo en la Caja 1; una caja cliente no ve ni libera cupos.
        self.cajas_info = ft.Text("", size=13, color=colors["text"])
        self.cajas_list = ft.Column(spacing=4, tight=True)
        self.cajas_msg = ft.Text("", size=12, visible=False)
        self.cajas_box = ft.Column(
            [_caps("Cajas permitidas por tu licencia", colors), self.cajas_info, self.cajas_list, self.cajas_msg,
             ft.Divider()],
            tight=True, visible=not self.is_remote,
        )
        if not self.is_remote:
            self._listar_cajas()

        # Fase AS: tipos de envase solo en la Caja 1 (Configuracion ya es solo admin).
        self.envases_box = EnvasesConfig(page, colors) if not self.is_remote else ft.Column(
            [_caps("Envases retornables", colors),
             ft.Text("Los envases se configuran en la Caja 1.", size=12, color=colors["secondary"])], tight=True)
        self.envases_box.visible = MOSTRAR_ENVASES
        # Separadores de Venta con nombre: se esconden junto a su sección,
        # para que no queden líneas huérfanas cuando el modo las oculta.
        self.divider_mesas = ft.Divider()
        self.divider_propina = ft.Divider()
        self.divider_envases = ft.Divider(visible=MOSTRAR_ENVASES)

        # Modo de trabajo: Modo local / Modo restorán, cambiable sin borrar datos.
        self.modo_btns = {}
        modo_row = ft.Row(spacing=10)
        for modo, datos in core_config.MODOS.items():
            btn = ft.OutlinedButton(
                content=ft.Column([
                    ft.Text(datos["etiqueta"], size=15, weight=ft.FontWeight.BOLD,
                            color=colors["text"]),
                    ft.Text(datos["descripcion"], size=12, color=colors["secondary"]),
                ], tight=True, spacing=2),
                height=76, expand=True, disabled=self.is_remote,
                on_click=lambda e, m=modo: self._aplicar_modo(m))
            self.modo_btns[modo] = btn
            modo_row.controls.append(btn)
        self.modo_box = ft.Column([
            _caps("Modo de trabajo", colors), modo_row,
            ft.Text("El modo se cambia en la Caja 1." if self.is_remote else
                    "Se puede cambiar cuando quieras. No borra productos ni ventas.",
                    size=12, color=colors["secondary"]),
        ], tight=True, spacing=8)
        self._paint_modo()

        self.msg = ft.Text("", color=colors["secondary"])
        self.btn_guardar = ft.FilledButton("Guardar", on_click=self._ask_save)
        # Aviso llamativo de cambios sin guardar (pedido de Sofia): banner
        # ámbar arriba y botón Guardar destacado mientras haya pendientes.
        self._pendiente = False
        self.banner_pendiente = ft.Container(
            content=ft.Row([
                ft.Icon(ft.Icons.WARNING_AMBER, size=24, color=_color(colors, "warn_text", "warning", "danger")),
                ft.Text("Tienes cambios sin guardar. Toca Guardar para aplicarlos; "
                        "si sales sin guardar, se perderán.",
                        size=15, weight=ft.FontWeight.BOLD, expand=True,
                        color=_color(colors, "warn_text", "warning", "danger")),
            ], spacing=10),
            bgcolor=_color(colors, "warn_bg", "surface2", "surface"),
            border=ft.Border.all(2, _color(colors, "warn_badge", "warning", "danger")),
            border_radius=12, padding=14, visible=False,
        )

        # Pestanas: una cosa a la vez, para que Configuracion no abrume.
        self._secciones = {
            "Negocio": ft.Column([
                _caps("Datos del negocio", colors), self.business_note, self.in_name,
                ft.Row([self.in_rut, self.in_phone], spacing=12), self.sw_rut, self.in_address,
                ft.Row([self.in_logo, self.btn_logo], spacing=12),
                self.modo_box, ft.Divider(),
                _caps("Tema visual", colors), self.theme_row,
            ], tight=True, spacing=10),
            "Venta": ft.Column([
                self.tables_box, self.divider_mesas, self.fiados_box,
                self.inventario_box, self.conteo_cierre_box, self.cajero_pin_box, self.sonido_box, self.divider_propina, self.propina_box,
                self.divider_envases, self.envases_box,
            ], tight=True, spacing=10, visible=False),
            "Cajas": ft.Column([
                _caps("Las cajas del local", colors),
                ft.Text("Si cambias esto, se aplica al reiniciar la app. Una caja adicional vende "
                        "con los productos y el stock de la caja principal.",
                        size=12, color=colors["secondary"]),
                self.dd_caja_mode, ft.Row([self.in_caja_name, self.in_caja_number], spacing=12),
                self.caja_server_box, self.caja_token_box, ft.Divider(), self.inv_box,
                self.inv_nota_remota,
            ], tight=True, spacing=10, visible=False),
            "Impresora": ft.Column([
                _caps("Impresora de boletas", colors),
                ft.Text("Si no sabes cuál es, deja «Impresora de Windows».",
                        size=12, color=colors["secondary"]),
                self.dd_mode, self.dd_printer, self.no_printers, self.net_row, self.dd_paper,
                ft.Divider(), self.cajon_box, ft.Divider(), self.chk_email, self.email_box,
            ], tight=True, spacing=10, visible=False),
            "Licencia": ft.Column([
                self.lic_box, ft.Divider(), self.cajas_box, self.resp_box, self.registro_box,
            ], tight=True, spacing=10, visible=False),
            "Boleta electrónica": ft.Column([self.dte_locked_box, self.dte_box],
                                             tight=True, spacing=10, visible=False),
        }
        self._tab_btns = {}
        tab_row = ft.Row(wrap=True, spacing=8)
        for nombre in self._secciones:
            btn = ft.FilledButton(nombre, height=44,
                                  on_click=lambda e, n=nombre: self._mostrar_seccion(n))
            self._tab_btns[nombre] = btn
            tab_row.controls.append(btn)
        self._seccion_actual = "Negocio"
        self.controls = [
            ft.Text("Configuración", size=22, weight=ft.FontWeight.BOLD),
            self.banner_pendiente,
            tab_row,
            ft.Divider(),
            *self._secciones.values(),
            ft.Divider(),
            self.btn_guardar,
            self.msg,
        ]
        self._pintar_tabs()
        self.apply_colors(colors)
        self.refresh_boleta_session()
        # Línea base guardada para detectar cambios sin guardar. Quedan
        # fuera lo que aplica al tiro: modo local/restorán, tema, licencia
        # cargada/pegada, respaldos, cupos, envases y la boleta Developer.
        self._instalar_seguimiento()
        self._base_guardada = self._valores_guardables()
        self._refrescar_aviso_pendientes()

    def _formatear_rut(self, e=None):
        """RUT con puntos y guion al salir del campo y al guardar."""
        rut = fmt_rut(self.in_rut.value)
        if rut != self.in_rut.value:
            self.in_rut.value = rut
            self._page.update()
        return rut

    # ---------- Boleta electrónica: solo Developer ----------
    def _es_developer(self):
        return core_session.es_developer() and not self.is_remote

    def refresh_boleta_session(self):
        """Puebla la boleta solo en sesión Developer; para el resto la limpia
        y muestra el candado. Developer ve solo esa pestaña."""
        dev = self._es_developer()
        uid = core_session.user_id() if dev else None
        if dev and self._boleta_cargada_para != uid:
            cfg = core_config.load_config()
            self.sw_dte.value = bool(cfg.get("dte_enabled"))
            self.dd_dte_proveedor.value = "openfactura" if cfg.get("dte_proveedor") == "openfactura" else "simulacion"
            self.dd_dte_ambiente.value = "produccion" if cfg.get("dte_ambiente") == "produccion" else "sandbox"
            self.in_of_apikey.value = ""
            self.in_of_apikey.hint_text = "Guardada" if cfg.get("openfactura_apikey") else ""
            self._of_apikey = str(cfg.get("openfactura_apikey") or "")
            self.in_dte_giro.value = cfg.get("dte_giro", "")
            self.in_dte_comuna.value = cfg.get("dte_comuna", "")
            self.in_dte_sucur.value = cfg.get("dte_cdg_sii_sucur", "")
            self.in_dte_acteco.value = cfg.get("dte_acteco", "")
            self._boleta_cargada_para = uid
        elif not dev:
            self.sw_dte.value = False
            self.dd_dte_proveedor.value = "simulacion"
            self.dd_dte_ambiente.value = "sandbox"
            self.in_of_apikey.value = ""
            self.in_of_apikey.hint_text = ""
            self._of_apikey = ""
            self.in_dte_giro.value = self.in_dte_comuna.value = ""
            self.in_dte_sucur.value = self.in_dte_acteco.value = ""
            self._boleta_cargada_para = None
        self.dte_box.visible = dev
        self.dte_locked_box.visible = not dev
        self.llave_msg.value = ""
        # Abierto con la llave no hay PIN que cambiar.
        self.btn_cambiar_pin_dev.visible = dev and not us.developer_pin_pendiente()
        for nombre, btn in self._tab_btns.items():
            btn.visible = (nombre == "Boleta electrónica") if dev else True
            if nombre == "Boleta electrónica":
                btn.icon = None if dev else ft.Icons.LOCK_OUTLINE
        if dev:
            self._seccion_actual = "Boleta electrónica"
            for n, seccion in self._secciones.items():
                seccion.visible = n == "Boleta electrónica"
        self._sync_dte_warning()
        self._pintar_tabs()

    async def _pick_llave(self, e=None):
        def error(texto):
            self.llave_msg.value = texto
            self._page.update()

        error("")
        if self.hay_cambios_pendientes():
            error("Guarda o descarta primero los cambios de Configuración.")
            return
        try:
            files = await self.llave_picker.pick_files(
                dialog_title="Elegir archivo llave", file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["llave"])
        except Exception as exc:
            error(f"No se pudo abrir el diálogo: {exc}")
            return
        if not files or not files[0].path:
            return
        try:
            llave_soporte.abrir(files[0].path)
        except (ValueError, PermissionError) as exc:
            error(getattr(exc, "mensaje", None) or str(exc))
            return
        self.refresh_boleta_session()
        self._on_llave()

    def _cambiar_pin_developer(self, e=None):
        if not self._es_developer():
            return
        def campo(label):
            return ft.TextField(label=label, password=True, can_reveal_password=True, width=300,
                                keyboard_type=ft.KeyboardType.NUMBER,
                                input_filter=ft.InputFilter(allow=True, regex_string=r"[0-9]"))
        actual, nuevo, nuevo2 = campo("PIN actual"), campo("PIN nuevo (4 a 6 dígitos)"), campo("Repite el PIN nuevo")
        error = ft.Text("", color=self.colors["danger"], size=12)
        dlg = ft.AlertDialog(modal=True, title=ft.Text("Cambiar mi PIN", color=self.colors["text"]),
                             content=ft.Column([actual, nuevo, nuevo2, error], tight=True, width=320),
                             bgcolor=self.colors["surface"])
        def guardar(e2=None):
            if (nuevo.value or "") != (nuevo2.value or ""):
                error.value = "Los PIN no coinciden."
                self._page.update()
                return
            try:
                us.cambiar_pin_developer(actual.value, nuevo.value)
            except (ValueError, PermissionError) as exc:
                error.value = getattr(exc, "mensaje", None) or str(exc)
                self._page.update()
                return
            dlg.open = False
            self.msg.value = "PIN cambiado."
            self.msg.color = self.colors["primary"]
            self._page.update()
        dlg.actions = [ft.TextButton("Cancelar", on_click=lambda e2: setattr(dlg, "open", False) or self._page.update()),
                       ft.FilledButton("Guardar", on_click=guardar)]
        self._open_message(dlg)

    def mostrar_seccion(self, nombre):
        """Muestra una pestaña de Configuración (p. ej. Licencia desde el
        diálogo de primer inicio sin licencia)."""
        self._mostrar_seccion(nombre)

    def _mostrar_seccion(self, nombre):
        if self._es_developer():
            nombre = "Boleta electrónica"  # sin permiso a nada más
        self._seccion_actual = nombre
        for n, seccion in self._secciones.items():
            seccion.visible = n == nombre
        if nombre == "Cajas":
            self.refresh_inventario_session(armar=True)
        self._pintar_tabs()
        self._page.update()

    def _pintar_tabs(self):
        c = self.colors
        for n, btn in self._tab_btns.items():
            activa = n == self._seccion_actual
            btn.style = ft.ButtonStyle(
                bgcolor=c["primary"] if activa else c["surface"],
                color=c["primary_text"] if activa else c["text"],
            )

    # ---------- Cambios sin guardar ----------
    _GUARDABLES = ("in_name", "in_rut", "sw_rut", "in_address", "in_phone", "in_logo",
                   "sw_tables", "in_tables", "dd_pagina", "sw_fiados",
                   "sw_inventario", "sw_propina", "sw_conteo_cierre", "sw_cajero_pin", "sw_sonido",
                   "dd_caja_mode", "in_caja_name", "in_caja_number",
                   "in_server_url", "in_api_token",
                   "dd_mode", "dd_printer", "dd_paper", "in_host", "in_port", "sw_cajon",
                   "chk_email", "in_smtp_host", "in_smtp_port", "dd_smtp_sec",
                   "in_smtp_user", "in_smtp_pass")

    def _valores_guardables(self):
        return {n: getattr(self, n).value for n in self._GUARDABLES}

    def hay_cambios_pendientes(self):
        if self._es_developer():
            return False  # la boleta tiene su propio guardado, sin aviso
        base = getattr(self, "_base_guardada", None)
        return base is not None and self._valores_guardables() != base

    def _instalar_seguimiento(self):
        for nombre in self._GUARDABLES:
            control = getattr(self, nombre)
            attr = "on_select" if isinstance(control, ft.Dropdown) else "on_change"
            original = getattr(control, attr, None)

            def handler(e=None, original=original):
                resultado = original(e) if original is not None else None
                self._refrescar_aviso_pendientes()
                return resultado

            setattr(control, attr, handler)

    def _refrescar_aviso_pendientes(self):
        pendiente = self.hay_cambios_pendientes()
        cambio = pendiente != getattr(self, "_pendiente", False)
        self._pendiente = pendiente
        if hasattr(self, "banner_pendiente"):
            self.banner_pendiente.visible = pendiente
        c = self.colors
        self.btn_guardar.content = "Guardar cambios" if pendiente else "Guardar"
        self.btn_guardar.icon = ft.Icons.WARNING_AMBER if pendiente else None
        self.btn_guardar.style = ft.ButtonStyle(
            bgcolor=_color(c, "warn_badge", "warning", "danger") if pendiente else c["primary"],
            color="#ffffff" if pendiente else c["primary_text"],
        )
        if cambio:
            self._page.update()

    def _marcar_base(self, nombres=None):
        """Tras guardar (o aplicar modo): lo actual pasa a ser lo guardado."""
        valores = self._valores_guardables()
        if nombres is None:
            self._base_guardada = valores
        else:
            for n in nombres:
                self._base_guardada[n] = valores[n]
        self._refrescar_aviso_pendientes()

    def descartar_cambios(self):
        for n, v in getattr(self, "_base_guardada", {}).items():
            getattr(self, n).value = v
        self._sync_printer_visibility()
        self._sync_caja_visibility()
        self._refrescar_aviso_pendientes()
        self._page.update()

    def confirmar_salida(self, al_salir):
        """Salir de Configuración con pendientes: Guardar/Descartar/Seguir."""
        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Cambios sin guardar", color=self.colors["text"]),
            content=ft.Text("Tienes cambios sin guardar en Configuración. "
                            "Si sales sin guardar, se perderán.",
                            color=self.colors["text"]),
            bgcolor=self.colors["surface"],
        )

        async def guardar(e=None):
            dlg.open = False
            self._page.update()
            if self._save():
                await al_salir()

        async def descartar(e=None):
            dlg.open = False
            self.descartar_cambios()
            await al_salir()

        def seguir(e=None):
            dlg.open = False
            self._page.update()

        dlg.actions = [
            ft.FilledButton("Guardar", on_click=guardar, height=48,
                            style=ft.ButtonStyle(bgcolor=self.colors["primary"],
                                                 color=self.colors["primary_text"])),
            ft.OutlinedButton("Descartar", on_click=descartar, height=48),
            ft.TextButton("Seguir editando", on_click=seguir, height=48,
                          style=ft.ButtonStyle(color=self.colors["primary"])),
        ]
        self._open_message(dlg)

    def _modo_actual(self):
        if self.is_remote:
            # La caja adicional no elige: muestra el modo de la Caja 1 (mesas on/off).
            if "tables_enabled" not in self._server_cfg:
                return None
            return "restoran" if self._server_cfg.get("tables_enabled") else "local"
        return core_config.modo_de_config(core_config.load_config())

    def _sync_modo_visibility(self, actual=None):
        """Cada modo ve solo su configuración: en Modo local no se ven las
        mesas (atender mesas, listado/editor, página inicial Mesas) ni la
        propina, que son de restorán. No hay ajustes solo-local en
        Configuración: fiados e inventario son comunes y se ven en ambos.
        Sin modo elegido tampoco se ven: mesas y propina solo aparecen con
        Modo restorán elegido, nunca las dos por accidente mientras el
        primer inicio está pendiente. Solo visibilidad: datos intactos."""
        if actual is None:
            actual = self._modo_actual()
        es_restoran = actual == "restoran"
        self.tables_box.visible = es_restoran
        self.divider_mesas.visible = es_restoran
        self.propina_box.visible = es_restoran
        self.divider_propina.visible = es_restoran
        self.divider_envases.visible = MOSTRAR_ENVASES
    def _paint_modo(self):
        actual = self._modo_actual()
        self._sync_modo_visibility(actual)
        c = self.colors
        for modo, btn in self.modo_btns.items():
            elegido = modo == actual
            btn.style = ft.ButtonStyle(
                bgcolor=c["surface2"] if elegido else c["surface"],
                side=ft.BorderSide(width=2 if elegido else 1,
                                   color=c["primary"] if elegido else c["border"]),
                shape=ft.RoundedRectangleBorder(radius=12),
            )

    def sincronizar_modo(self, cfg):
        """Deja los controles como el modo ya guardado en cfg.

        Lo usa el primer inicio (el diálogo aplica el modo fuera de esta
        vista, que ya existía con los valores de antes) y _aplicar_modo:
        sin esto, un Guardar posterior pisaría mesas/página/modo con los
        controles viejos. La lista de mesas y la propina no las toca
        aplicar_modo, así que no se pisan ediciones sin guardar de esos
        campos. El tema del perfil sí se sincroniza: Guardar lo escribe."""
        self.sw_tables.value = bool(cfg.get("tables_enabled"))
        self.dd_pagina.value = cfg.get("pagina_inicial") or "productos"
        self.sw_fiados.value = bool(cfg.get("fiados_enabled", True))
        self.sw_inventario.value = core_config.inventario_enabled(cfg)
        if cfg.get("theme") in THEMES:
            self.theme_active = cfg["theme"]
            self._paint_theme_buttons()
        # El modo ya se guardó al tiro: esos controles no quedan pendientes
        # (otros cambios sin guardar que hubiera siguen pendientes).
        if hasattr(self, "_base_guardada"):
            self._marcar_base(("sw_tables", "dd_pagina", "sw_fiados", "sw_inventario"))
        self._paint_modo()

    def _aplicar_modo(self, modo):
        if self.is_remote or self._es_developer():
            return
        try:
            cfg = core_config.aplicar_modo(core_config.load_config(), modo)
            core_config.save_config(cfg)
        except Exception as ex:  # solo lectura u otro rechazo: se muestra, no se aplica
            self.msg.value = str(getattr(ex, "mensaje", ex))
            self.msg.color = self.colors["danger"]
            self._page.update()
            return
        self.sincronizar_modo(cfg)
        self.msg.value = (f"{core_config.MODOS[modo]['etiqueta']} aplicado. "
                          "Revisa la pestaña Venta.")
        self.msg.color = self.colors["primary"]
        if self._on_saved:
            self._on_saved(cfg)
        self._page.update()

    def _field(self, label, value, width=400, disabled=False):
        return ft.TextField(label=label, value=value, width=width, color=self.colors["text"], disabled=disabled)

    @staticmethod
    def _mascarar_token(token):
        """Muestra la clave enmascarada: puntos y solo los ultimos 4 caracteres."""
        token = str(token or "")
        if len(token) <= 4:
            return "•" * len(token)
        return "•" * (len(token) - 4) + token[-4:]

    # ---------- Tema: se aplica al instante ----------
    def _paint_theme_buttons(self):
        c = self.colors
        self.theme_row.controls = [
            ft.FilledButton(
                THEME_LABELS[name],
                on_click=lambda e, n=name: self._select_theme(n),
                style=ft.ButtonStyle(
                    bgcolor=c["primary"] if name == self.theme_active else c["surface"],
                    color=c["primary_text"] if name == self.theme_active else c["text"],
                ),
            )
            for name in THEMES
        ]

    def _select_theme(self, name):
        if self._es_developer():
            return
        self.theme_active = name
        self._paint_theme_buttons()
        # El tema se guarda al elegirlo (el brief: se aplica y se guarda).
        cfg = dict(core_config.load_config())  # copia: load_config puede devolver DEFAULT_CONFIG
        cfg["theme"] = name
        try:
            core_config.save_config(cfg)
        except core_licencia.SoloLecturaError:
            pass  # solo lectura: el tema se ve ahora pero no se guarda
        self._page.update()
        self._on_theme_change(name)

    # ---------- Modo de la caja ----------
    def _puede_qr_inventario(self):
        """QR/clave de inventario: solo admin en la Caja 1 en modo servidor."""
        return (not self.is_remote and core_session.es_admin()
                and self.dd_caja_mode.value == "server")

    def refresh_inventario_session(self, armar=False):
        """Carga la clave/QR solo con sesion de admin en la Caja 1.

        Sin esa sesion (login pendiente, cajero, Developer) o en una caja
        adicional, limpia clave/enlace/QR y no genera nada local; en caja
        adicional deja la nota de que se genera en la Caja 1.
        """
        if not hasattr(self, "inv_box"):
            return
        if self.is_remote:
            inventario = self._server_cfg.get("inventario_enabled", True) is not False
        else:
            inventario = core_config.inventario_enabled()
        puede = self._puede_qr_inventario()
        self.inv_box.visible = bool(puede and inventario)
        self.inv_nota_remota.visible = bool(
            self.is_remote and core_session.es_admin() and inventario)
        if puede:
            self._inventory_key_completo = str(multicaja.ensure_inventory_key() or "")
            self.txt_inv_key.value = self._mascarar_token(self._inventory_key_completo)
            if armar and inventario:
                self._armar_inv_url()
        else:
            self._inventory_key_completo = ""
            self.txt_inv_key.value = ""
            self.inv_url.value = ""
            self.qr_img.src = ""
            self.qr_img.visible = False
            self.qr_no_img.visible = False

    def _sync_caja_visibility(self, e=None):
        # La direccion de la Caja 1 solo se pide en una caja adicional.
        self.caja_server_box.visible = self.dd_caja_mode.value == "client"
        # La clave generada solo se muestra en la Caja 1 (la que sirve la API).
        self.caja_token_box.visible = self.dd_caja_mode.value == "server"
        self.refresh_inventario_session(armar=e is not None)
        if e is not None:
            self._page.update()

    async def _copy_token(self, e=None):
        token = self._token_completo or ""
        if not token:
            self.msg.value = "Aún no hay clave: se genera al iniciar la Caja 1."
            self.msg.color = self.colors["danger"]
            self._page.update()
            return
        await self.clipboard.set(token)
        self.msg.value = "Clave copiada."
        self.msg.color = self.colors["primary"]
        self._page.update()

    async def _copy_inv_key(self, e=None):
        if not self._puede_qr_inventario():
            return
        key = self._inventory_key_completo or ""
        if not key:
            self.msg.value = "Aún no hay clave de inventario: se genera al iniciar la Caja 1."
            self.msg.color = self.colors["danger"]
            self._page.update()
            return
        await self.clipboard.set(key)
        self.msg.value = "Clave de inventario copiada."
        self.msg.color = self.colors["primary"]
        self._page.update()

    async def _ask_regenerar_inv_key(self, e=None):
        if not self._puede_qr_inventario():
            return
        dlg = ft.AlertDialog(
            title=ft.Text("Regenerar clave de inventario", color=self.colors["text"]),
            content=ft.Text("Los telefonos con el enlace anterior dejaran de funcionar. ¿Continuar?",
                            color=self.colors["text"]),
            bgcolor=self.colors["surface"],
        )

        def yes(e2):
            dlg.open = False
            self._page.update()
            self._regenerar_inv_key()

        def no(e2):
            dlg.open = False
            self._page.update()

        dlg.actions = [
            ft.FilledButton("Regenerar", on_click=yes,
                            style=ft.ButtonStyle(bgcolor=self.colors["danger"], color=self.colors["primary_text"])),
            ft.TextButton("Cancelar", on_click=no, style=ft.ButtonStyle(color=self.colors["primary"])),
        ]
        self._open_message(dlg)

    def _regenerar_inv_key(self):
        if not self._puede_qr_inventario():
            return
        try:
            key = multicaja.ensure_inventory_key(regenerate=True)
        except core_licencia.SoloLecturaError as exc:
            self.msg.value = exc.mensaje
            self.msg.color = self.colors["danger"]
            self._page.update()
            return
        self._inventory_key_completo = str(key or "")
        self.txt_inv_key.value = self._mascarar_token(self._inventory_key_completo)
        self._armar_inv_url()
        self._page.update()
        self.msg.value = "Clave de inventario regenerada."
        self.msg.color = self.colors["primary"]
        self._page.update()

    def _armar_inv_url(self):
        if not self._puede_qr_inventario():
            # Caja adicional/cajero/Developer: ni clave ni IP locales.
            self.inv_url.value = ""
            self.qr_img.src = ""
            self.qr_img.visible = False
            self.qr_no_img.visible = False
            return
        if not self._inventory_key_completo:
            self._inventory_key_completo = str(multicaja.ensure_inventory_key() or "")
            self.txt_inv_key.value = self._mascarar_token(self._inventory_key_completo)
        clave = self._inventory_key_completo or ""
        ip = _ip_local()
        url = f"http://{ip}:{INVENTARIO_PUERTO}/inventario?clave={clave}"
        self.inv_url.value = url
        try:
            self.qr_img.src = "data:image/svg+xml;base64," + base64.b64encode(_qr_svg(url).encode("utf-8")).decode("ascii")
            self.qr_img.visible = True
            self.qr_no_img.visible = False
        except Exception:
            self.qr_img.src = ""
            self.qr_img.visible = False
            self.qr_no_img.visible = True

    async def _pick_logo(self, e=None):
        try:
            files = await self.logo_picker.pick_files(
                dialog_title="Elegir imagen del logo",
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["png", "jpg", "jpeg", "webp", "bmp"],
            )
        except Exception as exc:
            self.msg.value = f"No se pudo abrir el diálogo: {exc}"
            self.msg.color = self.colors["danger"]
            self._page.update()
            return
        if not files or not files[0].path:
            return
        try:
            # 0.2.13: el logo se copia dentro de MiPOS; config guarda el
            # nombre interno, no la ruta de Descargas.
            self.in_logo.value = core_config.importar_logo(files[0].path)
        except ValueError as exc:
            self.msg.value = str(exc)
            self.msg.color = self.colors["danger"]
            self._page.update()
            return
        self._refrescar_aviso_pendientes()
        self._page.update()

    # ---------- Licencia ----------
    def _show_licencia(self, resultado):
        lineas, _aviso = core_licencia.describir(resultado)
        r = None if self.is_remote else core_licencia.ultima_recuperacion_reloj()
        if r:
            dia = lambda f: "-".join(reversed(str(f)[:10].split("-")))
            lineas = [*lineas, f"Fecha del equipo confirmada por {r['usuario']} el {dia(r['cuando'])}: era "
                               f"{dia(r['fecha_equipo'])} y la última registrada, {dia(r['ultima_fecha_vista'])}."]
        self.lic_info.controls = [ft.Text(t, size=13, color=self.colors["text"]) for t in lineas]

    def refrescar_licencia(self):
        self._show_licencia(core_licencia.leer_licencia_archivo())

    async def _pick_licencia(self, e=None):
        try:
            files = await self.lic_picker.pick_files(
                dialog_title="Elegir archivo de licencia",
                file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=["json", "lic", "txt"],
            )
        except Exception as exc:
            self._licencia_msg(f"No se pudo abrir el diálogo: {exc}", ok=False)
            return
        if not files or not files[0].path:
            return
        self.cargar_licencia(files[0].path)

    def _pegar_licencia(self, e=None):
        """Pegar el contenido completo de la licencia (lo que trae el .json)."""
        campo = ft.TextField(label="Contenido de la licencia", multiline=True, min_lines=6, max_lines=10,
                             width=520, autofocus=True,
                             helper_max_lines=4, helper="Pega el código MIPOS1. que te enviaron, o todo el texto de la licencia.")
        error = ft.Text("", color=self.colors["danger"], size=12)

        def verificar(ev):
            r = core_licencia.cargar_licencia_texto(campo.value)
            if not r["valida"]:
                error.value = self._rechazo(r)
                self._page.update()
                return
            dlg.open = False
            self._page.update()
            self._licencia_cargada(r)

        dlg = ft.AlertDialog(
            modal=True, title=ft.Text("Pegar licencia"),
            content=ft.Column([ft.Text("La app verifica la firma antes de guardar. Si no es válida, "
                                       "no se toca la licencia actual.", size=13), campo, error], tight=True),
            actions=[ft.TextButton("Cancelar", on_click=lambda ev: (setattr(dlg, "open", False), self._page.update())),
                     ft.FilledButton("Verificar y guardar", on_click=verificar)],
        )
        self._page.overlay.append(dlg)
        dlg.open = True
        self._page.update()

    def cargar_licencia(self, origen):
        """Verifica y guarda; si no vale, muestra el motivo y no toca licencia.json."""
        r = core_licencia.cargar_licencia(origen)
        self._licencia_resultado(r)

    @staticmethod
    def _rechazo(r):
        fin = " No se guardó"
        if r.get("vencida"):
            fin += (": sigue la licencia anterior." if core_licencia.leer_licencia_archivo()["valida"]
                    else ". Pide una licencia vigente.")
        else:
            fin += " nada."
        return f"Licencia rechazada: {r['motivo']}{fin}"

    def _licencia_resultado(self, r):
        if not r["valida"]:
            self._licencia_msg(self._rechazo(r), ok=False)
            return
        self._licencia_cargada(r)

    def _licencia_cargada(self, r):
        self._show_licencia(r)
        if not self.is_remote:
            self._listar_cajas()  # Fase AQ: los cupos siguen a la licencia nueva
        p = r.get("payload") or {}
        plan = core_licencia.PLANES.get(p.get("plan"), p.get("plan") or "")
        if core_licencia.estado_licencia(p)["estado"] == "gracia":
            self._licencia_msg("Licencia guardada, pero está vencida: funciona solo por su período de gracia. "
                               "Pide una vigente.", ok=False)
        else:
            self._licencia_msg(f"Licencia válida y guardada: {plan}, {p.get('cajas', '')} cajas"
                               f"{', no vence' if p.get('plan') == 'perpetua' else ''}.", ok=True)
        if self._on_licencia_change:
            # main() decide si la licencia nueva desbloquea (Fase U).
            self._on_licencia_change(r)

    def _licencia_msg(self, texto, ok):
        self.lic_msg.value = texto
        self.lic_msg.color = self.colors["primary"] if ok else self.colors["danger"]
        self.lic_msg.visible = True
        self._page.update()

    # ---------- Cupos de cajas (Fase AQ) ----------
    def _listar_cajas(self):
        try:
            d = cajas_service.listar()
        except sqlite3.Error as exc:
            self.cajas_info.value = f"No se pudieron leer los cupos de cajas: {exc}"
            self.cajas_list.controls = []
            return
        cajas_txt = "1 caja" if d['cajas'] == 1 else f"{d['cajas']} cajas"
        cupos_txt = "1 caja adicional" if d['cupos'] == 1 else f"{d['cupos']} cajas adicionales"
        self.cajas_info.value = (f"La licencia permite {cajas_txt}: la Caja 1 y {cupos_txt}. "
                                 f"Cupos en uso: {d['usados']} de {d['cupos']}.")
        filas = []
        for c in d["clientes"]:
            estado = " · SIN CUPO (bloqueada)" if c["bloqueada"] else ""
            filas.append(ft.Row([
                ft.Text(f"{c['nombre']} · id {c['corto']} · desde {c['primera_vez']} · "
                        f"última vez {c['ultima_vez']}{estado}",
                        size=13, color=self.colors["danger"] if c["bloqueada"] else self.colors["text"],
                        expand=True),
                ft.TextButton("Liberar cupo", height=48, style=ft.ButtonStyle(color=self.colors["primary"]),
                              on_click=lambda e, c=c: self.pedir_liberar(c)),
            ]))
        self.cajas_list.controls = filas or [
            ft.Text("Ninguna caja adicional conectada.", size=13, color=self.colors["secondary"])]

    def pedir_liberar(self, c):
        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Liberar cupo", color=self.colors["text"]),
            content=ft.Text(
                f"«{c['nombre']}» (id {c['corto']}) deja de poder conectarse. Si vuelve a conectarse, "
                "entra como caja nueva y solo si hay un cupo libre. No se borran ventas ni datos.",
                color=self.colors["text"]),
            bgcolor=self.colors["surface"],
        )

        def yes(e2):
            dlg.open = False
            self._page.update()
            self.liberar(c["caja_id"])

        def no(e2):
            dlg.open = False
            self._page.update()

        dlg.actions = [
            ft.FilledButton("Liberar", on_click=yes, height=48,
                            style=ft.ButtonStyle(bgcolor=self.colors["danger"], color=self.colors["primary_text"])),
            ft.TextButton("Cancelar", on_click=no, height=48, style=ft.ButtonStyle(color=self.colors["primary"])),
        ]
        self._open_message(dlg)

    def liberar(self, caja_id):
        try:
            cajas_service.liberar(caja_id)
        except PermissionError as exc:
            self._cajas_msg(getattr(exc, "mensaje", None) or str(exc), ok=False)
            return
        self._listar_cajas()
        self._cajas_msg("Cupo liberado.", ok=True)

    def _cajas_msg(self, texto, ok):
        self.cajas_msg.value = texto
        self.cajas_msg.color = self.colors["primary"] if ok else self.colors["danger"]
        self.cajas_msg.visible = True
        self._page.update()

    # ---------- Respaldos (Fase AO) ----------
    def _listar_respaldos(self):
        filas = []
        for r in sorted(respaldo_service.listar() + respaldo_externo.listar(), key=lambda r: r["fecha"], reverse=True):
            fecha = fmt_fecha_hora(r["fecha"])
            filas.append(ft.Row([
                ft.Text(f"{fecha} · {r['bytes'] / 1024 / 1024:.1f} MB · {r['origen']}",
                        size=13, color=self.colors["text"], expand=True),
                ft.TextButton("Restaurar", height=48, style=ft.ButtonStyle(color=self.colors["primary"]),
                              on_click=lambda e, r=r, fecha=fecha: self.pedir_restaurar(r["path"], fecha)),
            ]))
        self.resp_list.controls = filas or [
            ft.Text("Aún no hay respaldos automáticos.", size=13, color=self.colors["secondary"])]

    def _cambio_respaldo_externo(self):
        self._listar_respaldos()
        self._on_respaldo_externo()

    def respaldo_externo_listo(self):
        """Termino una copia hecha sola: estado y lista al dia (quien llama actualiza la pagina)."""
        if not self.is_remote:
            self.externo_box.al_terminar()
            self._listar_respaldos()

    async def _pick_respaldo(self, e=None):
        try:
            files = await self.resp_picker.pick_files(
                dialog_title="Elegir archivo de respaldo",
                file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=["db"],
            )
        except Exception as exc:
            self._resp_msg(f"No se pudo abrir el diálogo: {exc}", ok=False)
            return
        if not files or not files[0].path:
            return
        p = files[0].path
        try:
            fecha = datetime.fromtimestamp(os.path.getmtime(p)).strftime("%Y-%m-%d %H:%M")
        except OSError:
            fecha = "desconocida"
        self.pedir_restaurar(p, fecha)

    def pedir_restaurar(self, path, fecha):
        """Revisa que se pueda (turno, rol, solo lectura) y pide confirmar con palabras simples."""
        try:
            respaldo_service.verificar_puede()
        except (ValueError, PermissionError) as exc:
            self._resp_msg(getattr(exc, "mensaje", None) or str(exc), ok=False)
            return
        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Restaurar respaldo", color=self.colors["text"]),
            content=ft.Text(
                f"Los datos actuales (ventas, caja, fiados, productos) se reemplazan por los del "
                f"respaldo del {fmt_fecha_hora(fecha)}. Todo lo que se hizo después de esa fecha se pierde de la app.\n\n"
                "Antes se guarda una copia de los datos actuales, por si necesitas volver.",
                color=self.colors["text"]),
            bgcolor=self.colors["surface"],
        )

        def yes(e2):
            dlg.open = False
            self._page.update()
            self.restaurar(path)

        def no(e2):
            dlg.open = False
            self._page.update()

        dlg.actions = [
            ft.FilledButton("Restaurar", on_click=yes, height=48,
                            style=ft.ButtonStyle(bgcolor=self.colors["danger"], color=self.colors["primary_text"])),
            ft.TextButton("Cancelar", on_click=no, height=48, style=ft.ButtonStyle(color=self.colors["primary"])),
        ]
        self._open_message(dlg)

    def restaurar(self, path):
        try:
            r = respaldo_service.restaurar(path)
        except (ValueError, PermissionError) as exc:
            self._resp_msg(f"No se restauró: {getattr(exc, 'mensaje', None) or exc} Los datos no cambiaron.",
                           ok=False)
            return
        except Exception as exc:
            registro_errores.registrar("Restaurar un respaldo", exc)
            self._resp_msg(f"No se restauró ({exc}). Los datos no cambiaron.", ok=False)
            return
        self._resp_msg(f"{respaldo_service.MENSAJE_REINICIAR} Copia de los datos anteriores: {r['previo']}",
                       ok=True)
        self._listar_respaldos()
        if self._on_restaurado:
            self._on_restaurado()
        self._page.update()

    def _resp_msg(self, texto, ok):
        self.resp_msg.value = texto
        self.resp_msg.color = self.colors["primary"] if ok else self.colors["danger"]
        self.resp_msg.visible = True
        self._page.update()

    # ---------- Impresora / correo ----------
    def _boleta_escrita(self):
        return {
            "print_mode": self.dd_mode.value or "windows",
            "printer": self.dd_printer.value or "",
            "host": (self.in_host.value or "").strip(),
            "port": int(self.in_port.value or 9100) if (self.in_port.value or "").isdigit() else 9100,
            "paper_mm": int(self.dd_paper.value or 80),
            "abrir_cajon": bool(self.sw_cajon.value),
        }

    async def _probar_cajon(self, e=None):
        """Con lo escrito, aunque no se haya guardado. Aqui si se dice el error: nadie esta cobrando."""
        self.btn_cajon.disabled = True
        self._page.update()
        try:
            await asyncio.to_thread(bol.abrir_cajon, self._boleta_escrita())
            texto, ok = "Orden enviada. Si no se abrió, revisa el cable del cajón o si tu impresora lo permite.", True
        except Exception as exc:  # noqa: BLE001 - impresora, red o driver
            registro_errores.registrar("Probar el cajón de dinero", exc)
            texto, ok = (str(exc) if isinstance(exc, bol.BoletaError) else "No se pudo usar la impresora."), False
        self.cajon_msg.value, self.cajon_msg.visible = texto, True
        self.cajon_msg.color = self.colors["secondary"] if ok else self.colors["danger"]
        self.btn_cajon.disabled = False
        self._page.update()

    def _sync_printer_visibility(self, e=None):
        self.net_row.visible = self.dd_mode.value == "escpos_red"
        self.dd_printer.visible = self.dd_mode.value != "escpos_red"
        self.email_box.visible = bool(self.chk_email.value)
        self._page.update()

    def _sync_dte_warning(self, e=None):
        # Aviso, no bloqueo: la simulacion funciona igual sin RUT.
        self.dte_warning.visible = bool(self.sw_dte.value) and not (self.in_rut.value or "").strip()
        es_of = self.dd_dte_proveedor.value == "openfactura"
        self.of_box.visible = es_of
        self.dte_sim_note.visible = not es_of
        self.dte_prod_warning.visible = es_of and self.dd_dte_ambiente.value == "produccion"
        if e is not None:
            self._page.update()

    # ---------- Inventario (Fase AN) ----------
    AVISO_APAGAR = ("Al apagar el inventario, las ventas dejan de descontar stock y se esconden Compras, "
                    "kardex, stock y la lista de compras. Los datos quedan guardados: stock, stock mínimo, "
                    "kardex, compras e historial no se borran.")
    AVISO_PRENDER = ("El stock vuelve tal como quedó al apagar. Las ventas del período apagado no lo "
                     "descontaron: revisa y ajusta el stock antes de confiar en él. Nada se pone en cero "
                     "ni se recalcula solo.")

    def _ask_inventario(self, e=None):
        nuevo = bool(self.sw_inventario.value)
        if core_licencia.solo_lectura():
            self.sw_inventario.value = not nuevo
            self.msg.value = core_licencia.get_aviso() or core_licencia.MENSAJE_SOLO_LECTURA
            self.msg.color = self.colors["danger"]
            self._page.update()
            return
        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Reactivar inventario" if nuevo else "Apagar inventario", color=self.colors["text"]),
            content=ft.Text(self.AVISO_PRENDER if nuevo else self.AVISO_APAGAR, color=self.colors["text"]),
            bgcolor=self.colors["surface"],
        )

        def yes(e2):
            dlg.open = False
            self.msg.value = "Pulsa Guardar para aplicar el cambio del inventario."
            self.msg.color = self.colors["primary"]
            self._refrescar_aviso_pendientes()
            self._page.update()

        def no(e2):
            dlg.open = False
            self.sw_inventario.value = not nuevo  # Cancelar deja el switch como estaba
            self._refrescar_aviso_pendientes()
            self._page.update()

        dlg.actions = [
            ft.FilledButton("Reactivar" if nuevo else "Apagar", on_click=yes, height=48,
                            style=ft.ButtonStyle(bgcolor=self.colors["primary"], color=self.colors["primary_text"])),
            ft.TextButton("Cancelar", on_click=no, height=48, style=ft.ButtonStyle(color=self.colors["primary"])),
        ]
        self._open_message(dlg)

    # ---------- Guardar (con confirmacion) ----------
    def _ask_save(self, e=None):
        dlg = ft.AlertDialog(
            title=ft.Text("Guardar configuración", color=self.colors["text"]),
            content=ft.Text("¿Guardar los cambios?", color=self.colors["text"]),
            bgcolor=self.colors["surface"],
        )

        def yes(e2):
            dlg.open = False
            self._page.update()
            self._save()

        def no(e2):
            dlg.open = False
            self._page.update()

        dlg.actions = [
            ft.FilledButton("Guardar", on_click=yes, style=ft.ButtonStyle(bgcolor=self.colors["primary"], color=self.colors["primary_text"])),
            ft.TextButton("Cancelar", on_click=no, style=ft.ButtonStyle(color=self.colors["primary"])),
        ]
        self._open_message(dlg)

    def _save_boleta_developer(self):
        # Devuelve True si guardó (para salir de Configuración tras Guardar).
        """Ruta separada: solo dte_*, preserva todo el resto de config.json
        y no toca ajustes de impresora/correo."""
        if core_licencia.solo_lectura():
            self.msg.value = core_licencia.get_aviso() or core_licencia.MENSAJE_SOLO_LECTURA
            self.msg.color = self.colors["danger"]
            self._page.update()
            return False
        datos = {
            "dte_enabled": bool(self.sw_dte.value),
            "dte_proveedor": "openfactura" if self.dd_dte_proveedor.value == "openfactura" else "",
            "dte_ambiente": "produccion" if self.dd_dte_ambiente.value == "produccion" else "sandbox",
            # Campo vacío = conservar la guardada (nunca se muestra).
            "openfactura_apikey": (self.in_of_apikey.value or "").strip() or self._of_apikey,
            "dte_giro": (self.in_dte_giro.value or "").strip(),
            "dte_comuna": (self.in_dte_comuna.value or "").strip(),
            "dte_cdg_sii_sucur": (self.in_dte_sucur.value or "").strip(),
            "dte_acteco": (self.in_dte_acteco.value or "").strip(),
        }
        try:
            cfg = core_config.guardar_boleta_electronica(datos)
        except (ValueError, PermissionError) as exc:
            self.msg.value = getattr(exc, "mensaje", None) or str(exc)
            self.msg.color = self.colors["danger"]
            self._page.update()
            return False
        self._of_apikey = str(cfg.get("openfactura_apikey") or "")
        self.in_of_apikey.value = ""
        self.in_of_apikey.hint_text = "Guardada" if self._of_apikey else ""
        self.msg.value = "Boleta electrónica guardada."
        self.msg.color = self.colors["primary"]
        self._page.update()
        return True

    def _save(self):
        """Guarda; True si quedó guardado, False si se rechazó."""
        if self._es_developer():
            return self._save_boleta_developer()
        if core_licencia.solo_lectura():
            self.msg.value = core_licencia.get_aviso() or core_licencia.MENSAJE_SOLO_LECTURA
            self.msg.color = self.colors["danger"]
            self._page.update()
            return False
        mode = self.dd_caja_mode.value or multicaja.DEFAULT_MODE
        if mode == "client":
            error = multicaja.validate_client_url(self.in_server_url.value)
            if error:
                self.msg.value = error
                self.msg.color = self.colors["danger"]
                self._page.update()
                return False
        cfg = dict(core_config.load_config())  # copia: no mutar DEFAULT_CONFIG
        cfg_data = {
            "mode": mode,
            "server_url": multicaja.normalize_url(self.in_server_url.value) if mode == "client" else (cfg.get("server_url") or ""),
            "caja_number": multicaja._caja_number({"caja_number": self.in_caja_number.value}),
            "caja_name": (self.in_caja_name.value or "").strip(),
            # Caja adicional: la que se pego. Caja 1 y standalone: la que ya hay (la
            # generada al arrancar); el campo de la caja adicional esta oculto y vacio.
            "api_token": (self.in_api_token.value or "").strip() if mode == "client"
            else str(cfg.get("api_token") or "").strip(),
            # Sin selector: se conserva el que dejó el modo aplicado.
            "ticket_prefix": cfg.get("ticket_prefix") if cfg.get("ticket_prefix") in ("Ticket", "Mesa") else "Ticket",
            "theme": self.theme_active,
        }
        if not self.is_remote:
            cfg_data.update({
                "business_name": (self.in_name.value or "").strip() or "Mi POS",
                "rut": self._formatear_rut(),
                "comprobante_rut": bool(self.sw_rut.value),
                "address": (self.in_address.value or "").strip(),
                "phone": (self.in_phone.value or "").strip(),
                "logo_path": (self.in_logo.value or "").strip(),
                "tables_enabled": bool(self.sw_tables.value),
                "pagina_inicial": "mesas" if self.dd_pagina.value == "mesas" else "productos",
                # Boleta electrónica NO se toca aquí: es solo del Developer y
                # los dte_* guardados se preservan tal cual.
                "fiados_enabled": bool(self.sw_fiados.value),
                "inventario_enabled": bool(self.sw_inventario.value),
                "propina_enabled": bool(self.sw_propina.value),
                "contar_efectivo_cierre_enabled": bool(self.sw_conteo_cierre.value),
                "cajero_pin_enabled": bool(self.sw_cajero_pin.value),
                "sonido_escaneo_enabled": bool(self.sw_sonido.value),
                "tables": core_config.clean_table_names((self.in_tables.value or "").splitlines()),
            })
        cfg.update(cfg_data)
        core_config.save_config(cfg)
        self._sync_caja_visibility()

        new_boleta = self._boleta_escrita()
        new_smtp = {
            "enabled": bool(self.chk_email.value),
            "host": (self.in_smtp_host.value or "").strip(),
            "port": int(self.in_smtp_port.value or 587) if (self.in_smtp_port.value or "").isdigit() else 587,
            "security": self.dd_smtp_sec.value or "starttls",
            "user": (self.in_smtp_user.value or "").strip(),
            "sender": (self.in_smtp_user.value or "").strip(),
            "password_dpapi": self._smtp_cfg.get("password_dpapi") or "",
        }
        if self.in_smtp_pass.value:
            new_smtp["password_dpapi"] = bol.protect_password(self.in_smtp_pass.value)
        bol.save_settings(boleta=new_boleta, smtp=new_smtp)

        self._on_saved(cfg)
        self.in_smtp_pass.value = ""  # ya quedó guardada; no se muestra
        self._marcar_base()
        self.msg.value = "Configuración guardada."
        self.msg.color = self.colors["primary"]
        self._page.update()
        return True

    # ---------- Estado al reconstruir la interfaz por cambio de tema ----------
    _FIELDS = ("in_name", "in_rut", "in_address", "in_phone", "in_logo", "in_host", "in_port",
               "in_caja_name", "in_caja_number", "in_server_url", "in_api_token",
               "in_smtp_host", "in_smtp_port", "in_smtp_user", "in_smtp_pass", "in_tables")
    _DROPS = ("dd_mode", "dd_printer", "dd_paper", "dd_smtp_sec", "dd_caja_mode", "dd_pagina")
    _DTE_FIELDS = ("in_of_apikey", "in_dte_giro", "in_dte_comuna", "in_dte_sucur", "in_dte_acteco")
    _DTE_DROPS = ("dd_dte_proveedor", "dd_dte_ambiente")

    def _al_desplazar(self, e):
        self._scroll = getattr(e, "pixels", 0) or 0

    def snapshot(self):
        """Lo escrito (aun sin guardar), para no perderlo al cambiar de tema."""
        data = {n: getattr(self, n).value for n in self._FIELDS + self._DROPS}
        data["_scroll"] = self._scroll
        if self._es_developer():  # la boleta solo viaja en sesión Developer
            data.update({n: getattr(self, n).value for n in self._DTE_FIELDS + self._DTE_DROPS})
            data["sw_dte"] = self.sw_dte.value
        data["chk_email"] = self.chk_email.value
        data["sw_cajon"] = self.sw_cajon.value
        data["sw_tables"] = self.sw_tables.value
        data["sw_fiados"] = self.sw_fiados.value
        data["sw_inventario"] = self.sw_inventario.value
        data["sw_propina"] = self.sw_propina.value
        data["sw_conteo_cierre"] = self.sw_conteo_cierre.value
        data["sw_cajero_pin"] = self.sw_cajero_pin.value
        data["sw_sonido"] = self.sw_sonido.value
        data["sw_rut"] = self.sw_rut.value
        return data

    def restore(self, data):
        if not data:
            return
        for n in self._FIELDS + self._DROPS:
            if n in data:
                getattr(self, n).value = data[n]
        if self._es_developer():
            for n in self._DTE_FIELDS + self._DTE_DROPS:
                if n in data:
                    getattr(self, n).value = data[n]
            self.sw_dte.value = data.get("sw_dte", self.sw_dte.value)
        self.chk_email.value = data.get("chk_email", self.chk_email.value)
        self.sw_cajon.value = data.get("sw_cajon", self.sw_cajon.value)
        self.sw_tables.value = data.get("sw_tables", self.sw_tables.value)
        self.sw_fiados.value = data.get("sw_fiados", self.sw_fiados.value)
        self.sw_inventario.value = data.get("sw_inventario", self.sw_inventario.value)
        self.sw_propina.value = data.get("sw_propina", self.sw_propina.value)
        self.sw_conteo_cierre.value = data.get("sw_conteo_cierre", self.sw_conteo_cierre.value)
        self.sw_cajero_pin.value = data.get("sw_cajero_pin", self.sw_cajero_pin.value)
        self.sw_sonido.value = data.get("sw_sonido", self.sw_sonido.value)
        self.sw_rut.value = data.get("sw_rut", self.sw_rut.value)
        self._scroll = data.get("_scroll", 0) or 0
        self._sync_dte_warning()
        self._sync_printer_visibility()
        self._sync_caja_visibility()
        self._armar_inv_url()
        # Lo restaurado sin guardar sigue pendiente tras cambiar de tema.
        self._refrescar_aviso_pendientes()

    # ---------- Repintado al cambiar de tema ----------
    def apply_colors(self, colors):
        """Repinta los colores de la vista sin tocar los valores escritos."""
        self.colors = colors
        self._paint_theme_buttons()
        self._paint_modo()
        self.msg.color = colors["secondary"]
        for tf in (self.in_name, self.in_rut, self.in_address, self.in_phone, self.in_logo,
                   self.in_host, self.in_port, self.in_smtp_host, self.in_smtp_port,
                   self.in_smtp_user, self.in_smtp_pass, self.in_caja_name, self.in_caja_number,
                   self.in_server_url, self.in_api_token, self.txt_token, self.in_tables,
                   self.in_of_apikey, self.in_dte_giro, self.in_dte_comuna, self.in_dte_sucur,
                   self.in_dte_acteco):
            tf.color = colors["text"]
        self.no_printers.color = colors["danger"]
        if hasattr(self, "banner_pendiente"):
            self.banner_pendiente.bgcolor = _color(colors, "warn_bg", "surface2", "surface")
            self.banner_pendiente.border = ft.Border.all(
                2, _color(colors, "warn_badge", "warning", "danger"))
            fila = self.banner_pendiente.content
            fila.controls[0].color = _color(colors, "warn_text", "warning", "danger")
            fila.controls[1].color = _color(colors, "warn_text", "warning", "danger")
        self._refrescar_aviso_pendientes()

    # ---------- Avisos ----------
    def _open_message(self, dlg):
        async def on_dismiss(e):
            if dlg in self._page.overlay:
                self._page.overlay.remove(dlg)
            self._page.update()

        dlg.on_dismiss = on_dismiss
        self._page.overlay.append(dlg)
        dlg.open = True
        self._page.update()
