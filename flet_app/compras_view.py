"""Mi POS - Pestaña Compras (Fase AD). Solo admin.

Lista de compras, nueva compra buscando o escaneando productos, detalle con
anulacion, y el kardex de un producto (con ajuste y merma). Los datos vienen
del backend: base local en la Caja 1, API en una caja cliente.
"""

import webbrowser

import flet as ft

from core import licencia as core_licencia
from core.compras_service import TIPOS, aviso_costo, url_sitio
from core.utils_format import fmt_fecha, fmt_money, parse_money
from core.venta_peso import PESO, fmt_precio, fmt_qty, line_total, parse_peso
from flet_app.api_client import ApiError, RespuestaPerdida, SinConexion
from flet_app.intencion import Intencion

_ERRORES = (ValueError, ApiError, SinConexion, core_licencia.SoloLecturaError, PermissionError)


def _msg(exc):
    if isinstance(exc, RespuestaPerdida):  # editar una ficha: repetirlo deja lo mismo
        return ("No se supo si el cambio quedó guardado: la Caja 1 no alcanzó a responder. "
                "Puedes guardar de nuevo sin riesgo.")
    if isinstance(exc, SinConexion):
        return "Sin conexión con la Caja 1: no se guardó nada."
    return getattr(exc, "mensaje", None) or str(exc)


def _leer_cantidad(txt, sale_mode):
    """Cantidad escrita -> unidades o gramos enteros (None si no sirve)."""
    if sale_mode == PESO:
        return parse_peso(txt)
    raw = str(txt or "").strip()
    return int(raw) if raw.isdigit() else None


class ComprasView(ft.Column):
    def __init__(self, page, colors, backend, on_stock_changed=None):
        super().__init__(expand=True, spacing=12)
        self._page, self.c, self.backend = page, colors, backend
        self.on_stock_changed = on_stock_changed
        self.read_only = False
        self._op_anular = {}  # {compra_id: Intencion}: una compra se anula una sola vez
        self.lineas = []  # [(producto, campo_qty, campo_costo)] de la compra nueva

        self.msg = ft.Text("", color=colors["danger"])
        self.lista = ft.ListView(expand=True, spacing=4)
        self.detalle = ft.Column(expand=True, spacing=8, scroll=ft.ScrollMode.AUTO)
        self.btn_nueva = ft.FilledButton("Nueva compra", icon=ft.Icons.ADD_SHOPPING_CART,
                                         on_click=lambda e: self.show_nueva())
        self.btn_proveedores = ft.OutlinedButton("Proveedores", icon=ft.Icons.STOREFRONT,
                                                 on_click=lambda e: self.show_proveedores())
        self.buscar_kardex = ft.TextField(label="Kardex: código o nombre", dense=True, width=260,
                                          prefix_icon=ft.Icons.SEARCH, on_submit=lambda e: self.show_kardex_buscar())
        self.controls = [
            ft.Row([ft.Text("Compras", size=22, weight=ft.FontWeight.BOLD, color=colors["text"]),
                    ft.Row([self.buscar_kardex, self.btn_proveedores, self.btn_nueva], spacing=8)],
                   alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            self.msg,
            ft.Row([ft.Container(self.lista, width=360), ft.VerticalDivider(width=1), self.detalle],
                   expand=True, vertical_alignment=ft.CrossAxisAlignment.START),
        ]

    def set_read_only(self, value):
        self.read_only = bool(value)
        self.btn_nueva.disabled = self.read_only

    def _update(self):
        try:
            self._page.update()
        except Exception:
            pass  # vista aun no montada

    def _t(self, txt, **kw):
        kw.setdefault("color", self.c["text"])
        return ft.Text(txt, **kw)

    # ---------- lista ----------
    def load_data(self, e=None):
        self.msg.value = ""
        try:
            compras = self.backend.list_compras()
        except _ERRORES as exc:
            self.msg.value = f"No se pudieron cargar las compras: {_msg(exc)}"
            compras = []
        self.lista.controls = [self._fila(c) for c in compras] or [
            self._t("Aún no hay compras.", color=self.c["secondary"])]
        self._update()

    def _fila(self, c):
        anulada = c["estado"] == "anulada"
        return ft.ListTile(
            title=self._t(f'#{c["id"]} · {fmt_fecha(c["fecha"])} · {c.get("proveedor") or "Sin proveedor"}',
                          weight=ft.FontWeight.W_600),
            subtitle=self._t((c.get("documento") or "") + (" · anulada" if anulada else ""),
                             color=self.c["secondary"]),
            trailing=self._t(fmt_money(c["total"]), weight=ft.FontWeight.BOLD,
                             color=self.c["secondary"] if anulada else self.c["text"]),
            data=c["id"],
            on_click=lambda e, cid=c["id"]: self.show_detalle(cid),
        )

    # ---------- detalle ----------
    def show_detalle(self, compra_id):
        try:
            d = self.backend.detalle_compra(compra_id)
        except _ERRORES as exc:
            self.detalle.controls = [self._t(_msg(exc), color=self.c["danger"])]
            self._update()
            return
        anulada = d["estado"] == "anulada"
        items = [self._t(f'{i["product_name"]}: {fmt_qty(i["qty"], i["sale_mode"])} × '
                         f'{fmt_precio(i["costo_unitario"], i["sale_mode"])} = {fmt_money(i["line_total"])}')
                 for i in d["items"]]
        self.detalle.controls = [
            self._t(f'Compra #{d["id"]}', size=18, weight=ft.FontWeight.BOLD),
            self._t(f'{fmt_fecha(d["fecha"])} · {d.get("proveedor") or "Sin proveedor"}'
                    + (f' · Doc. {d["documento"]}' if d.get("documento") else "")
                    + (f' · {d["usuario"]}' if d.get("usuario") else ""), color=self.c["secondary"]),
            *items,
            self._t(f'Total: {fmt_money(d["total"])}', size=16, weight=ft.FontWeight.BOLD),
            *([self._t(f'Anulada el {fmt_fecha(d["anulada_en"])}', color=self.c["danger"])] if anulada else [
                ft.OutlinedButton("Anular compra", icon=ft.Icons.UNDO, disabled=self.read_only,
                                  on_click=lambda e: self._confirmar_anular(d["id"]))]),
        ]
        self._update()

    def _confirmar_anular(self, compra_id):
        def anular(e):
            dlg.open = False
            op = self._op_anular.setdefault(compra_id, Intencion())
            try:
                op.ejecutar(self.backend.anular_compra, compra_id)
            except _ERRORES as exc:
                self.msg.value = op.mensaje(exc, "la compra quedó anulada", "la compra no se anuló")
                self._update()
                return
            self.load_data()
            self.show_detalle(compra_id)
            if self.on_stock_changed:
                self.on_stock_changed()

        dlg = ft.AlertDialog(
            modal=True, title=self._t(f"¿Anular la compra #{compra_id}?"),
            content=self._t("Se descuenta del stock lo que ingresó y se recalcula el costo promedio."),
            actions=[ft.TextButton("Cancelar", on_click=lambda e: (setattr(dlg, "open", False), self._update())),
                     ft.FilledButton("Anular", on_click=anular)],
        )
        self._page.overlay.append(dlg)
        dlg.open = True
        self._update()

    # ---------- proveedores ----------
    def _abrir(self, url):
        try:
            webbrowser.open(url)
        except Exception:
            self.msg.value = f"No pude abrir {url}."
            self._update()

    def show_proveedores(self, q=""):
        self.msg.value = ""
        try:
            proveedores = self.backend.list_proveedores(q, incluir_inactivos=True)
        except _ERRORES as exc:
            self.detalle.controls = [self._t(_msg(exc), color=self.c["danger"])]
            self._update()
            return
        self.buscar_prov = ft.TextField(label="Buscar proveedor", value=q, dense=True, width=280,
                                        prefix_icon=ft.Icons.SEARCH,
                                        on_submit=lambda e: self.show_proveedores(self.buscar_prov.value or ""))
        filas = []
        for prov in proveedores:
            subtitulo = " · ".join(x for x in (prov.get("contacto"), prov.get("telefono"),
                                               prov.get("correo")) if x)
            filas.append(ft.ListTile(
                title=self._t(prov["nombre"] + ("" if prov["activo"] else " (desactivado)"),
                              weight=ft.FontWeight.W_600),
                subtitle=self._t(subtitulo or "Sin datos de contacto", color=self.c["secondary"]),
                data=prov["id"], on_click=lambda e, pid=prov["id"]: self.show_proveedor(pid)))
        self.detalle.controls = [
            self._t("Proveedores", size=18, weight=ft.FontWeight.BOLD),
            ft.Row([self.buscar_prov,
                    ft.FilledButton("Nuevo proveedor", icon=ft.Icons.ADD, disabled=self.read_only,
                                    on_click=lambda e: self.show_proveedor())], wrap=True),
            *(filas or [self._t("Aún no hay proveedores. Crea el primero con «Nuevo proveedor».",
                                color=self.c["secondary"])]),
        ]
        self._update()

    def show_proveedor(self, proveedor_id=None):
        prov = None
        if proveedor_id is not None:
            try:
                prov = self.backend.get_proveedor(proveedor_id)
            except _ERRORES as exc:
                self.detalle.controls = [self._t(_msg(exc), color=self.c["danger"])]
                self._update()
                return
        prov = prov or {}
        self._op_ficha = Intencion()
        def campo(clave, etiqueta, **kw):
            return ft.TextField(label=etiqueta, value=prov.get(clave) or "", dense=True,
                                width=kw.pop("width", 320), disabled=self.read_only, **kw)
        self.prov_campos = {
            "nombre": campo("nombre", "Nombre *"),
            "rut": campo("rut", "RUT"),
            "telefono": campo("telefono", "Teléfono / WhatsApp"),
            "contacto": campo("contacto", "Persona de contacto"),
            "correo": campo("correo", "Correo"),
            "sitio_web": campo("sitio_web", "Sitio web (ej.: distribuidora.cl)"),
            "direccion": campo("direccion", "Dirección", width=520),
            "notas": campo("notas", "Notas (reparto, pedido mínimo, plazo…)", width=520,
                           multiline=True, min_lines=2, max_lines=4),
        }
        self.prov_activo = ft.Switch(label="Proveedor activo", value=prov.get("activo", True),
                                     disabled=self.read_only)
        self.prov_error = ft.Text("", color=self.c["danger"])
        acciones = []
        if prov.get("telefono"):
            acciones.append(ft.OutlinedButton("Llamar", icon=ft.Icons.CALL,
                                              on_click=lambda e: self._abrir(f"tel:{prov['telefono']}")))
        if prov.get("correo"):
            acciones.append(ft.OutlinedButton("Correo", icon=ft.Icons.EMAIL,
                                              on_click=lambda e: self._abrir(f"mailto:{prov['correo']}")))
        if prov.get("sitio_web"):
            acciones.append(ft.OutlinedButton("Sitio web", icon=ft.Icons.LANGUAGE,
                                              on_click=lambda e: self._abrir(url_sitio(prov["sitio_web"]))))
        if proveedor_id is not None:
            acciones.append(ft.FilledButton("Nueva compra", icon=ft.Icons.ADD_SHOPPING_CART,
                                            disabled=self.read_only or not prov.get("activo", True),
                                            on_click=lambda e: self.show_nueva(proveedor_id)))
        controles = [
            self._t("Nuevo proveedor" if proveedor_id is None else f'Proveedor · {prov["nombre"]}',
                    size=18, weight=ft.FontWeight.BOLD),
            ft.Row([self.prov_campos["nombre"], self.prov_campos["rut"]], wrap=True),
            ft.Row([self.prov_campos["contacto"], self.prov_campos["telefono"]], wrap=True),
            ft.Row([self.prov_campos["correo"], self.prov_campos["sitio_web"]], wrap=True),
            self.prov_campos["direccion"], self.prov_campos["notas"], self.prov_activo,
            self.prov_error,
            ft.Row([ft.FilledButton("Guardar proveedor", icon=ft.Icons.SAVE, disabled=self.read_only,
                                    on_click=lambda e: self._guardar_proveedor(proveedor_id)),
                    ft.TextButton("Volver", on_click=lambda e: self.show_proveedores())], wrap=True),
        ]
        if acciones:
            controles.append(ft.Row(acciones, wrap=True))
        if proveedor_id is not None:
            controles.append(self._t("Qué le compramos y a qué precio", size=16, weight=ft.FontWeight.BOLD))
            productos = prov.get("productos") or []
            if not productos:
                controles.append(self._t("Todavía no hay compras registradas a este proveedor.",
                                         color=self.c["secondary"]))
            for item in productos:
                anterior = (f' · antes {fmt_precio(item["costo_anterior"], item["sale_mode"])}'
                            f' ({fmt_fecha(item["fecha_anterior"])})' if item.get("costo_anterior") is not None else "")
                controles.append(self._t(
                    f'{item["product_name"]}: último {fmt_precio(item["ultimo_costo"], item["sale_mode"])}'
                    f' ({fmt_fecha(item["ultima_fecha"])}){anterior} · '
                    f'{item["veces"]} {"vez" if item["veces"] == 1 else "veces"} · '
                    f'total {fmt_qty(item["cantidad_total"], item["sale_mode"])}'))
        self.detalle.controls = controles
        self._update()

    def _guardar_proveedor(self, proveedor_id):
        datos = {k: (campo.value or "").strip() or None for k, campo in self.prov_campos.items()}
        try:
            if proveedor_id is None:
                proveedor_id = self._op_ficha.ejecutar(self.backend.create_proveedor, **datos)
            else:
                self.backend.update_proveedor(proveedor_id, activo=bool(self.prov_activo.value), **datos)
        except _ERRORES as exc:
            self.prov_error.value = _msg(exc) if proveedor_id is not None else self._op_ficha.mensaje(
                exc, "el proveedor quedó guardado", "el proveedor no se guardó")
            self._update()
            return
        self.show_proveedor(proveedor_id)

    # ---------- compra nueva ----------
    def show_nueva(self, proveedor_id=None):
        self.lineas = []
        self._op_compra = Intencion()
        self._op_prov = {}  # {nombre: Intencion}: el proveedor nuevo es otra operacion que la compra
        self.msg.value = ""
        try:
            proveedores = self.backend.list_proveedores()
        except _ERRORES as exc:
            self.msg.value = _msg(exc)
            proveedores = []
        self.in_prov = ft.Dropdown(label="Proveedor (opcional)", width=260,
                                   value=str(proveedor_id) if proveedor_id else "", options=[
            ft.DropdownOption(key="", text="Sin proveedor"),
            *[ft.DropdownOption(key=str(p["id"]), text=p["nombre"]) for p in proveedores]])
        self.in_nuevo_prov = ft.TextField(label="o proveedor nuevo", width=200, dense=True)
        self.in_doc = ft.TextField(label="Documento (opcional)", width=200, dense=True)
        self.in_buscar = ft.TextField(label="Agregar producto: escanea o escribe código o nombre", autofocus=True,
                                      prefix_icon=ft.Icons.QR_CODE_SCANNER, on_submit=lambda e: self._agregar())
        self.filas = ft.Column(spacing=6)
        self.total_lbl = self._t("Total: $0", size=16, weight=ft.FontWeight.BOLD)
        self.error = ft.Text("", color=self.c["danger"])
        self.detalle.controls = [
            self._t("Nueva compra", size=18, weight=ft.FontWeight.BOLD),
            ft.Row([self.in_prov, self.in_nuevo_prov, self.in_doc], wrap=True),
            self.in_buscar, self.filas, self.total_lbl, self.error,
            ft.Row([ft.FilledButton("Guardar compra", icon=ft.Icons.SAVE, disabled=self.read_only,
                                    on_click=lambda e: self.guardar()),
                    ft.TextButton("Cancelar", on_click=lambda e: self._cancelar())]),
        ]
        self._update()

    def _cancelar(self):
        self.lineas = []
        self.detalle.controls = []
        self._update()

    def _buscar_producto(self, q):
        p = self.backend.find_product_by_exact_code_or_name(q)
        if p:
            return p
        candidatos = self.backend.list_products(q, limit=20, excluir_comun=True)
        return candidatos[0] if len(candidatos) == 1 else None

    def _agregar(self):
        q = (self.in_buscar.value or "").strip()
        if not q:
            return
        try:
            p = self._buscar_producto(q)
        except _ERRORES as exc:
            self.error.value = _msg(exc)
            self._update()
            return
        if p is None or p["name"] == "Producto común":
            self.error.value = f"No encontré un único producto para «{q}». Escribe el código o el nombre exacto."
        elif any(lp["id"] == p["id"] for lp, *_ in self.lineas):
            self.error.value = f"«{p['name']}» ya está en la compra: cambia la cantidad de esa línea."
        else:
            self.error.value = ""
            peso = p.get("sale_mode") == PESO
            qty = ft.TextField(label="Peso (0,350 o 350 g)" if peso else "Cantidad", width=150, dense=True,
                               on_change=lambda e: self._recalcular())
            costo = ft.TextField(label="Costo por kilo" if peso else "Costo unitario", width=150, dense=True,
                                 value=fmt_money(p.get("purchase_price") or 0), on_change=lambda e: self._recalcular())
            aviso = ft.Text("", color=self.c["warning"], size=12)
            self.lineas.append((p, qty, costo, aviso))
            self.filas.controls.append(ft.Column([
                self._t(f'{p["name"]} · venta {fmt_precio(p["sale_price"], p.get("sale_mode"))} · '
                        f'stock {fmt_qty(p["stock"], p.get("sale_mode"))}'),
                ft.Row([qty, costo], spacing=8), aviso], spacing=2))
        self.in_buscar.value = ""
        self._recalcular()

    def _recalcular(self):
        total = 0
        for p, qty, costo, aviso in self.lineas:
            modo = p.get("sale_mode")
            try:
                q = _leer_cantidad(qty.value, modo) or 0
            except ValueError:
                q = 0
            c = parse_money(costo.value) or 0
            total += line_total(q, c, modo)
            aviso.value = aviso_costo(p["name"], c, p["sale_price"], modo) or ""
        self.total_lbl.value = f"Total: {fmt_money(total)}"
        self._update()

    def guardar(self):
        lineas = []
        for p, qty, costo, _ in self.lineas:
            try:
                q = _leer_cantidad(qty.value, p.get("sale_mode"))
            except ValueError as exc:
                q, self.error.value = None, f'{p["name"]}: {exc}'
            c = parse_money(costo.value)
            if not q or c is None:
                self.error.value = self.error.value or f'Revisa la cantidad y el costo de «{p["name"]}».'
                self._update()
                return
            lineas.append({"product_id": p["id"], "qty": q, "costo_unitario": c})
        op, hecho, no_hecho = self._op_compra, "la compra quedó guardada", "la compra no se guardó"
        try:
            prov = int(self.in_prov.value) if self.in_prov.value else None
            nuevo = (self.in_nuevo_prov.value or "").strip()
            if nuevo:
                op_prov = self._op_prov.setdefault(nuevo, Intencion())
                op, hecho = op_prov, f"el proveedor «{nuevo}» quedó guardado (la compra todavía no se envía)"
                prov = op_prov.ejecutar(self.backend.create_proveedor, nuevo)
                op, hecho = self._op_compra, "la compra quedó guardada"
            res = op.ejecutar(self.backend.registrar_compra, lineas, prov, self.in_doc.value or None)
        except _ERRORES as exc:
            self.error.value = op.mensaje(exc, hecho, no_hecho)
            self._update()
            return
        self.lineas = []
        if self.on_stock_changed:
            self.on_stock_changed()
        self.load_data()
        self.show_detalle(res["id"])
        if res.get("avisos"):
            self.msg.value = "Compra guardada. Ojo: " + " ".join(res["avisos"])
            self.msg.color = self.c["warning"]
            self._update()

    # ---------- kardex ----------
    def show_kardex_buscar(self):
        q = (self.buscar_kardex.value or "").strip()
        try:
            p = self._buscar_producto(q) if q else None
        except _ERRORES as exc:
            self.msg.value = _msg(exc)
            self._update()
            return
        if p is None:
            self.msg.value = f"No encontré un único producto para «{q}»."
            self._update()
            return
        self.show_kardex(p["id"])

    def show_kardex(self, product_id):
        try:
            k = self.backend.kardex(product_id)
        except _ERRORES as exc:
            self.detalle.controls = [self._t(_msg(exc), color=self.c["danger"])]
            self._update()
            return
        p, modo = k["producto"], k["producto"]["sale_mode"]
        filas = [ft.DataRow(cells=[
            ft.DataCell(self._t(fmt_fecha(m["fecha"]))),
            ft.DataCell(self._t(TIPOS.get(m["tipo"], m["tipo"]))),
            ft.DataCell(self._t(("+" if m["qty"] > 0 else "") + fmt_qty(m["qty"], modo))),
            ft.DataCell(self._t(fmt_qty(m["saldo"], modo))),
            ft.DataCell(self._t(m.get("usuario") or "")),
            ft.DataCell(self._t(m.get("motivo") or "")),
        ]) for m in list(reversed(k["movimientos"]))[:200]]  # tope: miles de filas congelan
        tabla = ft.DataTable(columns=[ft.DataColumn(self._t(t)) for t in
                                      ("Fecha", "Tipo", "Cantidad", "Saldo", "Usuario", "Motivo")], rows=filas)
        self.detalle.controls = [
            self._t(f'Kardex · {p["name"]}', size=18, weight=ft.FontWeight.BOLD),
            self._t(f'Stock actual: {fmt_qty(p["stock"], modo)}'),
            ft.Row([ft.OutlinedButton("Ajuste", icon=ft.Icons.TUNE, disabled=self.read_only,
                                      on_click=lambda e: self._dialogo_ajuste(p, merma=False)),
                    ft.OutlinedButton("Merma", icon=ft.Icons.DELETE_SWEEP, disabled=self.read_only,
                                      on_click=lambda e: self._dialogo_ajuste(p, merma=True))]),
            *([self._t(f"Se muestran los 200 movimientos más nuevos de {len(k['movimientos'])}.",
                        color=self.c["secondary"], size=12)]
              if len(k["movimientos"]) > 200 else []),
            ft.Row([tabla], scroll=ft.ScrollMode.AUTO) if filas
            else self._t("Sin movimientos.", color=self.c["secondary"]),
        ]
        self._update()

    def _dialogo_ajuste(self, p, merma):
        peso = p["sale_mode"] == PESO
        qty = ft.TextField(label=("Peso" if peso else "Cantidad") + ("" if merma else " (negativa para restar)"), helper_max_lines=3,
                           autofocus=True)
        hay = fmt_qty(p["stock"], p["sale_mode"])
        motivo = ft.TextField(label="Motivo (obligatorio)")
        error = ft.Text("", color=self.c["danger"])
        op = Intencion()
        que = "la merma" if merma else "el ajuste"

        def leer():
            """Cantidad con signo (en unidades o gramos), None si aun no hay; ValueError si no se entiende."""
            txt = (qty.value or "").strip()
            n = _leer_cantidad(txt.lstrip("-"), p["sale_mode"])
            return -n if n and (merma or txt.startswith("-")) else n

        def ver_resultado(e=None):
            """0.2.9: como quedara el stock segun lo escrito, y el aviso si queda bajo cero."""
            try:
                n = leer()
            except ValueError:
                n = None
            queda = int(p["stock"]) + (n or 0)
            if not n:
                qty.helper = f"Ahora hay: {hay}"
            elif queda < 0 and merma:
                qty.helper = f"No alcanza: hay {hay}."
            else:
                qty.helper = (f"Quedará en: {fmt_qty(queda, p['sale_mode'])}"
                              + (". Ojo: el stock queda negativo." if queda < 0 else ""))
            qty.helper_style = ft.TextStyle(color=self.c["danger"] if n and queda < 0 else self.c["text"],
                                            weight=ft.FontWeight.BOLD if n else None)
            if e is not None:
                self._update()

        qty.on_change = ver_resultado
        ver_resultado()

        def cancelar(e):
            dlg.open = False
            if op.pudo_quedar:
                self.show_kardex(p["id"])
            else:
                self._update()

        def guardar(e):
            try:
                n = leer()
                if not n:
                    raise ValueError("Escribe la cantidad.")
                if merma:
                    op.ejecutar(self.backend.registrar_merma, p["id"], -n, motivo.value)
                else:
                    op.ejecutar(self.backend.ajustar_stock, p["id"], n, motivo.value)
            except _ERRORES as exc:
                error.value = op.mensaje(exc, f"{que} quedó registrad{'a' if merma else 'o'}", f"{que} no se registró")
                self._update()
                return
            dlg.open = False
            if self.on_stock_changed:
                self.on_stock_changed()
            self.show_kardex(p["id"])

        dlg = ft.AlertDialog(
            modal=True, title=self._t(f'{"Merma" if merma else "Ajuste"} de {p["name"]}'),
            content=ft.Column([qty, motivo, error], tight=True),
            actions=[ft.TextButton("Cancelar", on_click=cancelar),
                     ft.FilledButton("Guardar", on_click=guardar)],
        )
        self._page.overlay.append(dlg)
        dlg.open = True
        self._update()
