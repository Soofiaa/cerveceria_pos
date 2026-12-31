"""Productos → Etiquetas: elegir productos, hoja o rollo, y ver la hoja tal como sale antes de imprimir."""

import os
from datetime import date, datetime

import flet as ft

from core import config as core_config
from core import etiquetas_service as etq
from core import licencia as core_licencia
from core.db_manager import sin_tildes
from core.venta_peso import UNIDAD, fmt_precio
from flet_app import boletas as bol
from flet_app import etiquetas_impresora
from flet_app.api_client import ApiError, SinConexion
from flet_app.etiquetas_diseno import ASCENSO, BORDE_MM, disenar, medidas_de, paginar
from flet_app.etiquetas_pdf import abrir_pdf, generar_pdf_etiquetas

ANCHO_PREVIA = 440
ALTO_FILA_MANUAL = 36
ALTO_MANUALES_MAX = 2 * ALTO_FILA_MANUAL + 2  # 2 visibles; el resto se desplaza
MSG_100 = "Imprime al 100% (tamaño real), sin «ajustar a la página»: si no, las etiquetas salen corridas."
_NEGRO, _BLANCO = "#000000", "#ffffff"  # papel y tinta: no cambian con el tema


def _n(n, uno, varios):
    return f"{n} {uno if n == 1 else varios}"


def dibujar_hoja(etiquetas, medidas, esc):
    """La hoja a escala (`esc` = pixeles por mm), con el mismo diseño que se imprime."""
    dibujo = []
    ancho, alto = medidas["ancho"] * esc, medidas["alto"] * esc
    for i, et in enumerate(etiquetas):
        x, y = (v * esc for v in medidas["posicion"](i))
        dibujo.append(ft.Container(left=x, top=y, width=ancho, height=alto,
                                   border=ft.Border.all(max(0.6, BORDE_MM * esc), _NEGRO)))
        for ln in disenar(et, medidas["ancho"], medidas["alto"]):
            dibujo.append(ft.Container(
                ft.Text(ln["texto"], size=ln["mm"] * esc, color=_NEGRO, no_wrap=True, font_family="Arial",
                        style=ft.TextStyle(letter_spacing=0),
                        weight=ft.FontWeight.BOLD if ln["negrita"] else ft.FontWeight.NORMAL),
                left=x + (ln["x"] + ln["ancho"] / 2) * esc - ancho / 2, width=ancho, top=y + (ln["base"] - ASCENSO * ln["mm"]) * esc,
                alignment=ft.Alignment.TOP_CENTER))
    return ft.Container(
        ft.Stack(dibujo, data="hoja", width=medidas["pagina_ancho"] * esc, height=medidas["pagina_alto"] * esc),
        bgcolor=_BLANCO, border=ft.Border.all(1, "#9a9a9a"))


def abrir(vista):
    """Abre la ventana desde ProductosView."""
    from flet_app import productos_view as pv  # sus colores siguen el tema
    page, backend = vista._page, vista.backend
    try:
        # El producto común fuera de etiquetas, también sin tilde («Producto
        # comun» con precio se colaba). Sigue en la base y en el POS igual.
        productos = [p for p in backend.list_products("") if not etq.es_producto_comun(p.get("name"))]
    except (ApiError, SinConexion) as exc:
        vista._show_message(str(exc))
        return
    categorias = {str(p["category_id"]): p.get("category_name") or "Categoría"
                  for p in productos if p.get("category_id") is not None}
    orden = {p["id"]: i for i, p in enumerate(productos)}
    buscable = {p["id"]: (sin_tildes(p["name"]),
                           ((p.get("barcode") or "") + " " + (p.get("codigo_corto") or "")
                            + " #" + (p.get("codigo_corto") or "")).lower())
                for p in productos}
    elegidos = {}  # id -> copias (texto del campo)
    manuales = []  # 0.2.20: etiquetas escritas a mano [{etiqueta, copias}], sin producto
    datos = {}     # id -> lo que va en la etiqueta, tal como lo entrego la base
    est = {"papel": None, "hoja": 0, "etiquetas": [], "alto_mm": 34.0, "alto_ok": True, "tipo": None}

    gris = ft.TextStyle(color=pv.MUTED)
    caja = dict(color=pv.TEXT, bgcolor=pv.WHITE, height=48, label_style=gris)
    in_buscar = ft.TextField(label="Buscar", expand=True, **caja)
    in_categoria = ft.Dropdown(
        label="Categoría", width=200, value="all", **caja,
        options=[ft.DropdownOption(key="all", text="Todas"), ft.DropdownOption(key="", text="Sin categoría")]
        + [ft.DropdownOption(key=k, text=v) for k, v in sorted(categorias.items(), key=lambda kv: kv[1])])
    impresoras = bol.list_windows_printers()
    guardada = core_config.load_config().get("etiquetas_impresora")
    in_impresora = ft.Dropdown(
        label="Impresora", expand=True, visible=bool(impresoras), **caja,
        value=guardada if guardada in impresoras else None,
        options=[ft.DropdownOption(key=n, text=n) for n in impresoras])
    in_hoja = ft.Dropdown(
        label="Hoja o rollo", expand=True, **caja, value=core_config.plantilla_etiquetas(),
        options=[ft.DropdownOption(key=k, text=v["nombre"]) for k, v in etq.PLANTILLAS.items()])
    # 0.2.22 (Sofia): el alto se escribe libremente en cm; los atajos de
    # 0.2.21 quedan como botones. 0.2.23: tambien aplica a los rollos
    # chicos; al elegir un rollo parte en el alto de ese rollo.
    _tpl_inicial = etq.PLANTILLAS[etq.plantilla_valida(in_hoja.value)]
    _alto_inicial = (_tpl_inicial["pagina_alto"] / 10
                     if _tpl_inicial["tipo"] == "rollo" else 3.4)
    in_tamano = ft.TextField(
        label="Alto de la etiqueta (cm)", expand=True,
        value=f"{_alto_inicial:.1f}".replace(".", ","),
        keyboard_type=ft.KeyboardType.NUMBER, **caja)
    # Una sola fila con desplazamiento: muchos tamaños guardados no
    # deben sumar filas y aplastar la lista de productos.
    atajos_alto = ft.Row(spacing=6, tight=True, scroll=ft.ScrollMode.AUTO,
                         height=40, data="atajos_alto")
    in_preset_nombre = ft.TextField(label="Nombre del tamaño a guardar", expand=True,
                                    **dict(caja, height=40))
    fila_preset = ft.Row(spacing=8, tight=True)
    # Etiqueta manual: nombre y precio escritos a mano, sin crear producto.
    in_manual_nombre = ft.TextField(label="Nombre de la etiqueta manual", expand=True, **caja)
    in_manual_precio = ft.TextField(label="Precio manual", width=130,
                                    keyboard_type=ft.KeyboardType.NUMBER, **caja)
    in_manual_copias = ft.TextField(label="Copias manuales", value="1", width=120,
                                    keyboard_type=ft.KeyboardType.NUMBER, **caja)
    # Alto acotado con desplazamiento propio (Sofia, foto 2026-12-25):
    # con 4 manuales la lista de productos quedaba en un solo producto.
    lista_manuales = ft.Column(spacing=2, tight=True, scroll=ft.ScrollMode.AUTO,
                               height=0, visible=False, data="manuales")
    contador = ft.Text("", color=pv.TEXT, size=13.5, expand=True, no_wrap=True,
                       overflow=ft.TextOverflow.ELLIPSIS)
    aviso = ft.Text("", color=pv.ERROR, size=13)
    caja_aviso = ft.Column([aviso], height=36, scroll=ft.ScrollMode.AUTO, visible=False)
    lista = ft.Column(spacing=8, scroll=ft.ScrollMode.AUTO, height=168, data="productos")
    previa = ft.Container(alignment=ft.Alignment.CENTER, bgcolor=pv.SURFACE2, border_radius=10, expand=True,
                          padding=6, data="previa")
    resumen = ft.Text("", color=pv.TEXT, size=13.5, weight=ft.FontWeight.BOLD,
                      no_wrap=True, overflow=ft.TextOverflow.ELLIPSIS)
    al_100 = ft.Text(MSG_100, color=pv.TEXT, size=12.5, visible=False)
    cual = ft.Text("", color=pv.TEXT, size=13)

    def pasar(paso):
        def handler(e):
            est["hoja"] += paso
            pintar_previa()
        return handler
    anterior = ft.IconButton(ft.Icons.CHEVRON_LEFT, tooltip="Hoja anterior", on_click=pasar(-1))
    siguiente = ft.IconButton(ft.Icons.CHEVRON_RIGHT, tooltip="Hoja siguiente", on_click=pasar(1))
    navegar = ft.Row([anterior, cual, siguiente], alignment=ft.MainAxisAlignment.CENTER, spacing=4)

    alto_ventana = getattr(page, "height", None) or 740
    ancho_ventana = getattr(page, "width", None) or 1366
    alto = max(400, min(760, alto_ventana - 165))  # titulo y botones de la ventana
    alto_previa = alto - 70  # el resumen y el paso de hojas van debajo

    def calcular():
        """Etiquetas a imprimir segun lo elegido. ValueError con el motivo."""
        if not elegidos and not manuales:
            return []
        copias = {}
        for pid, texto in elegidos.items():
            if not str(texto).strip().isdigit():
                raise ValueError("Las copias deben ser un número entero.")
            copias[pid] = etq.validar_copias(int(str(texto).strip()))
        if len(copias) > etq.MAX_PRODUCTOS:
            raise ValueError(f"Demasiados productos de una vez (máximo {etq.MAX_PRODUCTOS}).")
        ids = sorted(copias, key=orden.get)
        nuevos = [i for i in ids if i not in datos]
        if nuevos:
            datos.update({d["id"]: d for d in backend.datos_etiquetas(nuevos)})
        hoy = f"{date.today():%d-%m-%Y}"  # la fecha en que se hace la etiqueta
        de_catalogo = (etq.expandir_etiquetas([dict(datos[i], fecha=hoy) for i in ids], copias)
                       if ids else [])
        de_manuales = []
        for m in manuales:  # mismo formato y tamaños; solo cambia el origen
            de_manuales.extend([dict(m["etiqueta"], fecha=hoy)] * etq.validar_copias(m["copias"]))
        todas = de_catalogo + de_manuales
        if len(todas) > etq.MAX_ETIQUETAS_TOTAL:
            raise ValueError(f"Demasiadas etiquetas de una vez (máximo {etq.MAX_ETIQUETAS_TOTAL}).")
        return todas

    def refrescar(motivo=""):
        """Todo cambio pasa por aqui: la previa queda al dia al tiro."""
        try:
            est["etiquetas"] = calcular()
        except (ValueError, ApiError, SinConexion, PermissionError) as exc:
            est["etiquetas"], motivo = [], str(getattr(exc, "mensaje", exc))
        est["alto_ok"] = True
        try:
            est["alto_mm"] = etq.parse_alto_etiqueta(in_tamano.value)
        except ValueError as exc:
            est["alto_ok"] = False
            motivo = motivo or str(exc)
        if not motivo and in_impresora.value and est["papel"]:
            motivo = etiquetas_impresora.no_calza(in_impresora.value, est["papel"], in_hoja.value) or ""
        aviso.value = motivo
        caja_aviso.visible = bool(motivo)
        pintar_previa()

    def ajustar_alto_lista():
        # Filas fijas de la columna izquierda según hoja/rollo y manuales.
        fijas = 368 + (lista_manuales.height or 0) \
            + (42 if caja_aviso.visible else 0)
        lista.height = max(168, alto - fijas)

    def pintar_previa():
        m, ets = medidas_de(in_hoja.value, est["papel"], est["alto_mm"]), est["etiquetas"]
        hojas = paginar(ets, m) or [[]]
        est["hoja"] = max(0, min(est["hoja"], len(hojas) - 1))
        esc = min((alto_previa - 14) / m["pagina_alto"], (ANCHO_PREVIA - 20) / m["pagina_ancho"], 6.5)
        previa.content = dibujar_hoja(hojas[est["hoja"]], m, esc)
        es_hoja = m["tipo"] == "hoja"
        est["tipo"] = m["tipo"]
        ajustar_alto_lista()
        in_tamano.visible = atajos_alto.visible = fila_preset.visible = True
        total = _n(len(ets), "etiqueta", "etiquetas")
        elegidos_txt = _n(len(elegidos), 'producto elegido', 'productos elegidos')
        if manuales:
            elegidos_txt += f" · {_n(len(manuales), 'manual', 'manuales')}"
        contador.value = f"{elegidos_txt} · {total}"
        nombre = etq.PLANTILLAS[in_hoja.value]["corto"]
        if es_hoja:
            resumen.value = (f"{nombre}: {m['por_hoja']} por hoja ({m['columnas']} por fila, {m['filas']} filas) · "
                             f"{_n(len(hojas) if ets else 0, 'hoja en total', 'hojas en total')}")
        else:
            resumen.value = (f"Etiqueta de {round(m['pagina_ancho'])} × {round(m['pagina_alto'])} mm · {total} "
                             "en total")
        cual.value = f"{'Hoja' if es_hoja else 'Etiqueta'} {est['hoja'] + 1} de {len(hojas)}"
        anterior.disabled, siguiente.disabled = est["hoja"] == 0, est["hoja"] == len(hojas) - 1
        al_100.visible = es_hoja
        btn_imprimir.disabled = btn_pdf.disabled = not ets or not est["alto_ok"]
        page.update()

    def visibles():
        q = (in_buscar.value or "").strip().lower()
        q_nombre, cat = sin_tildes(q), in_categoria.value
        return [p for p in productos
                if (not q or q_nombre in buscable[p["id"]][0] or q in buscable[p["id"]][1])
                and (cat in (None, "all") or (p.get("category_id") is None if cat == ""
                                              else str(p.get("category_id")) == cat))]

    def fila(p):
        pid = p["id"]
        chk = ft.Checkbox(value=pid in elegidos, height=48)
        copias = ft.TextField(label="Copias", value=str(elegidos.get(pid, 1)), width=90, disabled=pid not in elegidos,
                              keyboard_type=ft.KeyboardType.NUMBER, **caja)

        def al_marcar(e):
            if chk.value:
                elegidos[pid] = copias.value
            else:
                elegidos.pop(pid, None)
            copias.disabled = pid not in elegidos
            refrescar()

        def al_copias(e):
            if pid in elegidos:
                elegidos[pid] = copias.value
                refrescar()
        chk.on_change, copias.on_change = al_marcar, al_copias
        corto = f" · #{p['codigo_corto']}" if p.get("codigo_corto") else ""
        return ft.Row([chk, ft.Text(f"{p['name']}{corto} · {fmt_precio(p['sale_price'], p.get('sale_mode') or UNIDAD)}",
                                    color=pv.TEXT, expand=True, no_wrap=True,
                                    overflow=ft.TextOverflow.ELLIPSIS), copias], spacing=6)

    def pintar_manuales():
        def quitar(i):
            def handler(e):
                manuales.pop(i)
                pintar_manuales()
                refrescar()
            return handler
        lista_manuales.controls = [
            ft.Row([ft.Text(f"Manual: {m['etiqueta']['nombre']} · {m['etiqueta']['precio']} "
                            f"× {m['copias']}", color=pv.TEXT, size=13, expand=True,
                            no_wrap=True, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.IconButton(ft.Icons.CLOSE, icon_size=16, width=36, height=36,
                                  tooltip="Quitar etiqueta manual",
                                  on_click=quitar(i))], spacing=4, height=ALTO_FILA_MANUAL)
            for i, m in enumerate(manuales)]
        visibles = min(len(manuales), 2)
        lista_manuales.height = min(ALTO_MANUALES_MAX,
                                    visibles * ALTO_FILA_MANUAL + max(0, visibles - 1) * 2)
        lista_manuales.visible = bool(manuales)

    def agregar_manual(e=None):
        try:
            etiqueta = etq.etiqueta_manual(in_manual_nombre.value, in_manual_precio.value)
            texto_copias = str(in_manual_copias.value or "").strip()
            if not texto_copias.isdigit():
                raise ValueError("Las copias manuales deben ser un número entero.")
            copias = etq.validar_copias(int(texto_copias))
        except ValueError as exc:
            refrescar(str(exc))
            return
        manuales.append({"etiqueta": etiqueta, "copias": copias})
        in_manual_nombre.value = in_manual_precio.value = ""
        in_manual_copias.value = "1"
        pintar_manuales()
        refrescar()

    btn_manual = ft.OutlinedButton(
        "Agregar etiqueta manual", icon=ft.Icons.EDIT_NOTE, on_click=agregar_manual, height=48,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10),
                             side=ft.BorderSide(width=1.5, color=pv.PRIMARY), color=pv.PRIMARY))

    def pintar_lista(con_previa=True):
        # Tanda acotada: buscar para acotar.
        calzan = visibles()
        lista.controls = [fila(p) for p in calzan[:100]]
        if len(calzan) > 100:
            lista.controls.append(ft.Text(
                f"Mostrando 100 de {len(calzan)}: busca o elige categoría para acotar.",
                color=pv.MUTED, size=12.5))
        elif not calzan:
            lista.controls = [ft.Text(
                "Ningún producto calza con la búsqueda." if productos
                else "No hay productos para etiquetar.", color=pv.MUTED)]
        if con_previa:
            refrescar()
        else:
            page.update()

    def todos(marcar):
        def handler(e):
            calzan = visibles()
            motivo = ""
            if marcar:
                for p in calzan[:etq.MAX_PRODUCTOS]:
                    elegidos.setdefault(p["id"], "1")
                if len(calzan) > etq.MAX_PRODUCTOS:
                    motivo = (f"Se marcaron los primeros {etq.MAX_PRODUCTOS} de {len(calzan)}: "
                              "acota con el buscador o la categoría para elegir otros.")
            else:
                for p in calzan:
                    elegidos.pop(p["id"], None)
            pintar_lista()
            if motivo:
                refrescar(motivo)
        return handler

    def leer_papel():
        """Papel puesto en la impresora elegida. Devuelve el motivo si no se pudo saber."""
        est["papel"] = None
        if not in_impresora.value:
            return ""
        try:
            est["papel"] = etiquetas_impresora.papel_de(in_impresora.value)
        except ValueError as exc:
            return str(exc)
        return ""

    def _alto_segun_papel(anterior):
        """Al pasar a rollo el alto parte en el del rollo; al volver a
        hoja, en 3,4 cm. De ahi la usuaria lo cambia libre o con un
        tamaño guardado."""
        tpl = etq.PLANTILLAS[etq.plantilla_valida(in_hoja.value)]
        if tpl["tipo"] == "rollo":
            in_tamano.value = f"{tpl['pagina_alto'] / 10:.1f}".replace(".", ",")
        elif anterior == "rollo":
            in_tamano.value = "3,4"
        est["tipo"] = tpl["tipo"]

    def segun_impresora():
        """La hoja o el rollo que la impresora tiene puesto queda elegido."""
        papel = est["papel"]
        anterior = est.get("tipo")
        if papel and papel["tipo"] == "rollo":
            if etq.PLANTILLAS[in_hoja.value or etq.PLANTILLA_DEFECTO]["tipo"] != "rollo" or not in_hoja.value:
                in_hoja.value = "rollo_58x40" if papel["ancho"] >= 55 else "rollo_50x30"
        elif papel and papel["tipo"]:
            in_hoja.value = papel["tipo"]
        if papel and papel["tipo"]:
            _alto_segun_papel(anterior)

    def al_elegir_impresora(e):
        motivo = leer_papel()
        segun_impresora()
        refrescar(motivo)

    def poner_alto(texto):
        def handler(e):
            in_tamano.value = texto
            refrescar()
        return handler

    def pintar_presets():
        # Tamaños predefinidos del negocio (config.json local): tocar uno
        # pone su alto; la X lo borra. Vienen los de fábrica sin duplicar.
        def borrar(nombre):
            def handler(e):
                try:
                    core_config.borrar_tamano_etiqueta(nombre)
                except ValueError as exc:
                    refrescar(str(exc))
                    return
                pintar_presets()
                refrescar()
            return handler
        controles = [ft.Text("Tamaños guardados:", color=pv.MUTED, size=12.5)]
        for t in core_config.tamanos_etiquetas():
            # Sin redondear a un decimal: 2,85 guardado se muestra y se
            # aplica como 2,85 (28,5 mm), no como 2,9 (29 mm).
            alto_txt = f"{t['alto_cm']:.10f}".rstrip("0")
            if alto_txt.endswith("."):
                alto_txt += "0"
            alto_txt = alto_txt.replace(".", ",")
            controles.append(ft.Row([
                ft.OutlinedButton(f"{t['nombre']} · {alto_txt} cm",
                                  on_click=poner_alto(alto_txt), height=36),
                ft.IconButton(ft.Icons.CLOSE, icon_size=14,
                              tooltip=f"Borrar tamaño {t['nombre']}",
                              on_click=borrar(t["nombre"])),
            ], spacing=0, tight=True))
        atajos_alto.controls = controles

    def guardar_preset(e=None):
        try:
            core_config.guardar_tamano_etiqueta(in_preset_nombre.value, in_tamano.value)
        except ValueError as exc:
            refrescar(str(exc))
            return
        in_preset_nombre.value = ""
        pintar_presets()
        refrescar()

    fila_preset.controls = [
        in_preset_nombre,
        ft.OutlinedButton("Guardar tamaño con el alto escrito", icon=ft.Icons.BOOKMARK_ADD,
                          on_click=guardar_preset, height=40)]
    pintar_presets()

    def al_elegir_hoja(e=None):
        _alto_segun_papel(est.get("tipo"))
        refrescar()

    in_buscar.on_change = in_categoria.on_select = lambda e: pintar_lista(con_previa=False)
    in_hoja.on_select = al_elegir_hoja
    in_tamano.on_change = lambda e: refrescar()
    in_impresora.on_select = al_elegir_impresora

    def confirmar():
        """Lo que se imprime es lo que se vio: si algo cambio en la base, se muestra antes."""
        if not est["etiquetas"]:
            refrescar()
            return False
        frescos = {}
        if elegidos:  # las manuales no están en la base: nada que refrescar
            try:
                frescos = {d["id"]: d for d in backend.datos_etiquetas(sorted(elegidos, key=orden.get))}
            except (ValueError, ApiError, SinConexion, PermissionError, core_licencia.SoloLecturaError) as exc:
                refrescar(str(getattr(exc, "mensaje", exc)))
                return False
        cambiados = [frescos[i]["nombre"] for i in elegidos if frescos[i] != datos.get(i)]
        datos.update(frescos)
        if cambiados:
            refrescar(f"«{cambiados[0]}» cambió recién. La vista previa ya está al día: revísala y toca de nuevo.")
            return False
        est["etiquetas"] = calcular()  # si paso la medianoche, la fecha es la de ahora
        return True

    def terminar(mensaje):
        core_config.guardar_plantilla_etiquetas(in_hoja.value)
        if in_impresora.value:
            core_config.guardar_impresora_etiquetas(in_impresora.value)
        vista._close_dialog(dlg)
        vista._show_message(mensaje)

    def imprimir(e):
        if not in_impresora.value:
            refrescar("Elige la impresora.")
            return
        if not confirmar():
            return
        ets = est["etiquetas"]
        try:
            etiquetas_impresora.imprimir(ets, in_impresora.value, in_hoja.value, est["alto_mm"])
        except ValueError as exc:
            refrescar(str(exc))
            return
        m = medidas_de(in_hoja.value, tamano=est["alto_mm"])
        if m["tipo"] == "hoja":
            terminar(f"{_n(len(paginar(ets, m)), 'hoja enviada', 'hojas enviadas')} a «{in_impresora.value}».")
        else:
            terminar(f"{_n(len(ets), 'etiqueta enviada', 'etiquetas enviadas')} a «{in_impresora.value}».")

    def guardar_pdf(e):
        if not confirmar():
            return
        carpeta = os.path.join(core_config.USER_DATA_DIR, "etiquetas")
        os.makedirs(carpeta, exist_ok=True)
        path = os.path.join(carpeta, f"etiquetas-{datetime.now():%Y%m%d-%H%M%S}.pdf")
        try:
            generar_pdf_etiquetas(est["etiquetas"], in_hoja.value, path, est["papel"], est["alto_mm"])
        except OSError as exc:
            refrescar(f"No se pudo guardar el PDF: {exc}")
            return
        es_hoja = etq.PLANTILLAS[in_hoja.value]["tipo"] == "hoja"
        terminar(f"PDF guardado en {path}." + (f" {MSG_100}" if es_hoja else ""))
        abrir_pdf(path)

    btn_imprimir = ft.FilledButton("Imprimir", icon=ft.Icons.PRINT, on_click=imprimir, height=48, disabled=True,
                                   visible=bool(impresoras), style=pv._state_style(pv.PRIMARY, pv.PRIMARY_TEXT))
    btn_pdf = ft.FilledButton("Guardar PDF", icon=ft.Icons.PICTURE_AS_PDF, on_click=guardar_pdf, height=48,
                              disabled=True, style=pv._state_style(pv.PRIMARY, pv.PRIMARY_TEXT))
    enlace = ft.ButtonStyle(color=pv.PRIMARY)
    izquierda = max(400, min(620, ancho_ventana - ANCHO_PREVIA - 130))
    dlg = ft.AlertDialog(
        title=ft.Text("Etiquetas de precio", color=pv.TEXT, size=20),
        inset_padding=ft.Padding.symmetric(horizontal=20, vertical=12),
        title_padding=ft.Padding.only(left=24, top=14, right=24, bottom=6),
        content=ft.Row([
            ft.Column([
                ft.Row([in_impresora, in_hoja, in_tamano], spacing=10),
                atajos_alto,
                fila_preset,
                ft.Row([in_buscar, in_categoria], spacing=10),
                ft.Text("Etiqueta manual (sin crear producto)", color=pv.TEXT, size=13,
                        weight=ft.FontWeight.BOLD),
                ft.Row([in_manual_nombre, in_manual_precio, in_manual_copias, btn_manual], spacing=8),
                lista_manuales,
                ft.Row([contador,
                        ft.Row([ft.TextButton("Marcar todos", on_click=todos(True), height=32, style=enlace),
                                ft.TextButton("Desmarcar", on_click=todos(False), height=32, style=enlace)],
                               spacing=0)], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                lista,
                al_100,
                caja_aviso,
            ], width=izquierda, height=alto, spacing=6, scroll=ft.ScrollMode.AUTO, data="izquierda"),
            ft.Column([previa, resumen, navegar], width=ANCHO_PREVIA, height=alto, spacing=2,
                      horizontal_alignment=ft.CrossAxisAlignment.CENTER),
        ], spacing=20, tight=True, vertical_alignment=ft.CrossAxisAlignment.START),
        bgcolor=pv.WHITE,
        actions=[btn_imprimir, btn_pdf,
                 ft.TextButton("Cancelar", on_click=lambda e: vista._close_dialog(dlg), height=48, style=enlace)])
    motivo = leer_papel()
    if in_hoja.value is None:  # nunca se ha elegido: la que tenga la impresora, o carta
        segun_impresora()
        in_hoja.value = in_hoja.value or etq.PLANTILLA_DEFECTO
    pintar_lista()
    if motivo:
        refrescar(motivo)
    vista._display_dialog(dlg)
