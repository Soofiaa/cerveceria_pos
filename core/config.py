import base64
import copy
import json
import os
import shutil
from datetime import datetime

# Carpeta de configuración y datos basada en el usuario
USER_DATA_DIR = os.path.join(os.path.expanduser("~"), "MiPOS")
os.makedirs(USER_DATA_DIR, exist_ok=True)

CONFIG_PATH = os.path.join(USER_DATA_DIR, "config.json")

DEFAULT_CONFIG = {
    "business_name": "Mi POS",
    # Primer inicio: tipo de negocio elegido ("almacen", "restoran", "otro").
    # "" = todavia no se pregunta (solo en instalacion nueva).
    "tipo_negocio": "",
    "rut": "",
    "address": "",
    "phone": "",
    "logo_path": "",
    "theme": "lila",
    # Modo mesas (restaurantes): apagado por defecto; "Mostrador" es fijo y no se lista.
    "tables_enabled": False,
    "tables": [f"Mesa {i}" for i in range(1, 7)],
    # Fase AK: pagina al abrir ("productos" = venta, "mesas" = salon) y diagrama del local.
    "pagina_inicial": "productos",
    "mesas_layout": {},
    # Fiados: activado por defecto.
    "fiados_enabled": True,
    # Fase AN: inventario activado por defecto; apagarlo no borra stock, kardex ni compras.
    "inventario_enabled": True,
    # Propina opcional (restoran): apagada por defecto; no es venta ni ganancia.
    "propina_enabled": False,
    # 0.2.15: contar el efectivo al cerrar turno (conteo ciego). Encendido por
    # defecto; apagado, el cierre no pide monto y queda «sin conteo», sin diferencia.
    "contar_efectivo_cierre_enabled": True,
    # 0.2.17: cada cajero entra con su propio PIN. Apagado: solo con su nombre (decision de Sofia, 2026-12-23).
    "cajero_pin_enabled": False,
    # Envases retornables: escondidos por decision de Sofia (2026-12-22).
    # Apagado no cobra deposito ni muestra la columna, aunque un producto
    # conserve una asignacion vieja; los datos quedan guardados. Solo un
    # True explicito en config.json los vuelve a mostrar y cobrar.
    "envases_enabled": False,
    # El redondeo legal del efectivo (Ley 20.956) va siempre: no es configurable.
    # Boletas electronicas (Fase S): preparacion interna, sin proveedor real.
    # dte_enabled=False por defecto: la app se comporta exactamente como hoy.
    "dte_enabled": False,
    "dte_proveedor": "",
    # Fase AA: OpenFactura (Haulmer). Sandbox por defecto; la API key vive solo en este config.json local.
    "dte_ambiente": "sandbox",
    "openfactura_apikey": "",
    "dte_giro": "",
    "dte_acteco": "",
    "dte_comuna": "",
    "dte_cdg_sii_sucur": "",
    # Ultima hoja o rollo de etiquetas elegido en esta maquina (preferencia local). None: nunca se eligio.
    "etiquetas_plantilla": None,
    # 0.2.23: pitido al escanear (ok/error), de esta caja. Encendido por defecto.
    "sonido_escaneo_enabled": True,
    # 0.2.22: tamaños de etiqueta predefinidos por el negocio [{nombre, alto_cm}].
    # None = nunca se guardaron: se ofrecen los de fábrica sin duplicar.
    "etiquetas_tamanos": None,
}

MOSTRADOR = "Mostrador"

# Perfiles de primer inicio: ajustes que se aplican al elegir tipo de negocio.
# No borran productos ni ventas; solo prenden/apagan funciones y pagina inicial.
PERFILES_NEGOCIO = {
    "almacen": {"tables_enabled": False, "pagina_inicial": "productos",
                "fiados_enabled": True, "inventario_enabled": True,
                "theme": "supermercado"},
    "cerveceria": {"tables_enabled": False, "pagina_inicial": "productos",
                   "fiados_enabled": True, "inventario_enabled": True,
                   "theme": "cerveceria"},
    "restoran": {"tables_enabled": True, "pagina_inicial": "mesas",
                 "fiados_enabled": True, "inventario_enabled": True,
                 "theme": "cafe"},
    "otro": {},
}


def aplicar_perfil_negocio(cfg, tipo):
    """Devuelve una copia de cfg con el perfil del tipo aplicado y registrado."""
    if tipo not in PERFILES_NEGOCIO:
        raise ValueError(f"Tipo de negocio desconocido: {tipo}")
    nueva = copy.deepcopy(cfg)
    nueva.update(PERFILES_NEGOCIO[tipo])
    nueva["tipo_negocio"] = tipo
    return nueva


# Modo de trabajo visible: solo dos, aunque por dentro se reutilizan los
# perfiles de tipo_negocio de siempre (configs viejas no se rompen).
MODOS = {
    "local": {"etiqueta": "Modo local",
              "descripcion": "Almacén, supermercado, cervecería. Sin mesas, parte vendiendo."},
    "restoran": {"etiqueta": "Modo restorán",
                 "descripcion": "Con mesas, parte en Mesas, dividir cuenta."},
}
_MODO_POR_TIPO = {"almacen": "local", "cerveceria": "local", "restoran": "restoran"}


def modo_de_config(cfg):
    """Modo visible según el tipo guardado; "otro" o sin elegir = ninguno marcado."""
    return _MODO_POR_TIPO.get((cfg or {}).get("tipo_negocio"))


def modo_pendiente(cfg=None):
    """True si nunca se eligió modo (instalación nueva o elección saltada).

    Se pregunta en cada ingreso del admin hasta que quede elegido, también
    si la primera vez no había licencia y quedó en solo lectura. Un tipo
    viejo explícito ("otro") no es pendiente: ese local ya eligió."""
    cfg = load_config() if cfg is None else cfg
    return not (cfg or {}).get("tipo_negocio")


def aplicar_modo(cfg, modo):
    """Copia de cfg en Modo local o Modo restorán. No borra productos ni ventas:
    solo mesas, página inicial, fiados e inventario. El tema elegido se conserva;
    en instalación nueva (sin tipo) parte con el tema del perfil."""
    if modo not in MODOS:
        raise ValueError(f"Modo desconocido: {modo}")
    tipo_actual = (cfg or {}).get("tipo_negocio")
    if modo == "local":
        # Cervecería ya es local: conserva su tipo (y su tema) en vez de pasar a almacén.
        tipo = tipo_actual if tipo_actual in ("almacen", "cerveceria") else "almacen"
    else:
        tipo = "restoran"
    nueva = aplicar_perfil_negocio(cfg, tipo)
    # Sin selector en Configuración: el nombre de las cuentas sigue al modo.
    nueva["ticket_prefix"] = "Mesa" if modo == "restoran" else "Ticket"
    if tipo_actual:
        nueva["theme"] = cfg.get("theme", nueva.get("theme"))
    return nueva


def fiados_enabled(cfg=None):
    """Fiados activados por defecto; solo un False explícito los apaga."""
    cfg = load_config() if cfg is None else cfg
    return cfg.get("fiados_enabled", True) is not False


MSG_INVENTARIO_APAGADO = ("El inventario está desactivado en este local: actívalo en Configuración "
                          "para usar compras, ajustes y kardex.")


class InventarioApagadoError(ValueError):
    """Fase AN: operacion de inventario con el inventario apagado (la API responde 409)."""


def envases_enabled(cfg=None):
    """Envases retornables: solo un True explicito los muestra y cobra."""
    cfg = load_config() if cfg is None else cfg
    return cfg.get("envases_enabled", False) is True


def propina_enabled(cfg=None):
    """Propina opcional: solo un True explicito la prende. En Modo local no rige aunque el
    interruptor haya quedado encendido: el dato se conserva y vuelve a regir en Modo restorán."""
    cfg = load_config() if cfg is None else cfg
    return cfg.get("propina_enabled", False) is True and modo_de_config(cfg) != "local"


def contar_efectivo_cierre(cfg=None):
    """0.2.15: conteo ciego al cerrar turno; solo un False explícito lo apaga."""
    cfg = load_config() if cfg is None else cfg
    return cfg.get("contar_efectivo_cierre_enabled", True) is not False


def sonido_escaneo(cfg=None):
    """0.2.23: pitido al escanear; solo un False explícito lo apaga."""
    cfg = load_config() if cfg is None else cfg
    return cfg.get("sonido_escaneo_enabled", True) is not False


def cajero_pin(cfg=None):
    """0.2.17: los cajeros entran con PIN; solo un True explícito lo prende."""
    cfg = load_config() if cfg is None else cfg
    return cfg.get("cajero_pin_enabled", False) is True


def inventario_enabled(cfg=None):
    """Fase AN: inventario activado por defecto; solo un False explícito lo apaga."""
    cfg = load_config() if cfg is None else cfg
    return cfg.get("inventario_enabled", True) is not False


def exigir_inventario():
    if not inventario_enabled():
        raise InventarioApagadoError(MSG_INVENTARIO_APAGADO)


def clean_table_names(names):
    """Lista limpia de mesas: recorta espacios, ignora vacias y repetidas (conserva el orden)
    y no admite "Mostrador" (siempre existe)."""
    out = []
    for n in names or []:
        n = str(n).strip()
        if n and n != MOSTRADOR and n not in out:
            out.append(n)
    return out


def get_tables(cfg):
    """Mesas configuradas (limpias). Una clave ausente o rota vuelve a las de fabrica."""
    tables = cfg.get("tables")
    if not isinstance(tables, list):
        tables = DEFAULT_CONFIG["tables"]
    return clean_table_names(tables)


def pagina_inicial(cfg):
    """"mesas" solo si esta elegida y el modo mesas esta activo; si no, "productos" (la venta)."""
    return "mesas" if cfg.get("pagina_inicial") == "mesas" and cfg.get("tables_enabled") else "productos"


# Diagrama de mesas (Fase AK): posicion relativa 0..1000 por eje (no pixeles).
FORMAS = ("cuadrada", "redonda")
TAMANOS = ("chico", "grande")
PASO_GRILLA = 50     # el arrastre se ajusta a esta grilla
_PASO_DEFECTO = 200  # grilla por defecto: 6 x 6 lugares


def _libre(x, y, ocupados):
    return all(abs(x - ox) >= _PASO_DEFECTO or abs(y - oy) >= _PASO_DEFECTO for ox, oy in ocupados)


def _primer_lugar_libre(ocupados):
    lugares = [(x, y) for y in range(0, 1001, _PASO_DEFECTO) for x in range(0, 1001, _PASO_DEFECTO)]
    for x, y in lugares:
        if _libre(x, y, ocupados):
            return x, y
    # shortcut: con mas de 36 mesas se apilan en la grilla fina; pedir un salon mas grande si pasa.
    fina = [(x, y) for y in range(0, 1001, PASO_GRILLA) for x in range(0, 1001, PASO_GRILLA)]
    return next((p for p in fina if p not in ocupados), (0, 0))


def _posicion_valida(p):
    return (isinstance(p, dict)
            and all(isinstance(p.get(k), int) and not isinstance(p.get(k), bool) and 0 <= p[k] <= 1000
                    for k in ("x", "y"))
            and p.get("forma") in FORMAS and p.get("tam") in TAMANOS)


def get_mesas_layout(cfg):
    """Posicion de cada mesa configurada (en su orden). Sin posicion guardada (o rota),
    la mesa va al primer lugar libre de la grilla por defecto; las mesas borradas no salen."""
    guardado = cfg.get("mesas_layout")
    guardado = guardado if isinstance(guardado, dict) else {}
    out, ocupados = {}, []
    for n in get_tables(cfg):
        p = guardado.get(n)
        if _posicion_valida(p):
            out[n] = {k: p[k] for k in ("x", "y", "forma", "tam")}
            ocupados.append((p["x"], p["y"]))
    for n in get_tables(cfg):
        if n not in out:
            x, y = _primer_lugar_libre(ocupados)
            out[n] = {"x": x, "y": y, "forma": "cuadrada", "tam": "chico"}
            ocupados.append((x, y))
    return {n: out[n] for n in get_tables(cfg)}


def guardar_mesas_layout(layout):
    """Guarda el diagrama (solo admin, nunca en solo lectura). Valida rango 0..1000,
    forma y tamano de la lista cerrada y que cada mesa exista; las borradas se descartan."""
    from core.licencia import exigir_escritura
    from core import session
    exigir_escritura()
    session.exigir_admin()
    if not isinstance(layout, dict):
        raise TypeError("El diagrama debe ser un diccionario.")
    cfg = load_config()
    mesas = get_tables(cfg)
    for n, p in layout.items():
        if n not in mesas:
            raise ValueError(f"La mesa «{n}» no existe.")
        if not _posicion_valida(p):
            raise ValueError(f"Posición, forma o tamaño inválido para «{n}».")
    cfg["mesas_layout"] = {n: {k: layout[n][k] for k in ("x", "y", "forma", "tam")}
                           for n in mesas if n in layout}
    save_config(cfg)


def plantilla_etiquetas(cfg=None):
    """Ultima hoja o rollo elegido en esta maquina, o None. La A4 que guardaba sola la version
    anterior («a4_3x7») no cuenta como elegida."""
    from core.etiquetas_service import PLANTILLAS
    cfg = load_config() if cfg is None else cfg
    clave = cfg.get("etiquetas_plantilla")
    return clave if clave in PLANTILLAS else None


def guardar_plantilla_etiquetas(clave):
    """Recuerda la plantilla elegida. Es preferencia local de esta caja:
    se guarda como interno para que generar en solo lectura no falle por
    esto (lo que la solo lectura bloquea es asignar códigos, no imprimir)."""
    from core.etiquetas_service import plantilla_valida
    cfg = load_config()
    cfg["etiquetas_plantilla"] = plantilla_valida(clave)
    save_config(cfg, interno=True)


TAMANOS_ETIQUETA_FABRICA = [
    {"nombre": "Congelador", "alto_cm": 2.3},
    {"nombre": "2,5 cm", "alto_cm": 2.5},
    {"nombre": "3,0 cm", "alto_cm": 3.0},
    {"nombre": "3,4 cm", "alto_cm": 3.4},
]
MAX_TAMANOS_ETIQUETA = 20


def tamanos_etiquetas(cfg=None):
    """Tamaños predefinidos guardados en config.json de esta caja.

    Sin guardar nunca (None): los de fábrica. Una vez guardada una lista,
    manda esa lista tal cual, así un tamaño de fábrica borrado no vuelve.
    Entradas corruptas se descartan sin romper la ventana."""
    from core.etiquetas_service import parse_alto_etiqueta
    cfg = load_config() if cfg is None else cfg
    guardados = cfg.get("etiquetas_tamanos")
    if not isinstance(guardados, list):
        return [dict(t) for t in TAMANOS_ETIQUETA_FABRICA]
    out, vistos = [], set()
    for t in guardados:
        if not isinstance(t, dict):
            continue
        nombre = " ".join(str(t.get("nombre") or "").split())[:40]
        try:
            alto_mm = parse_alto_etiqueta(t.get("alto_cm"))
        except ValueError:
            continue
        if nombre and nombre.lower() not in vistos:
            vistos.add(nombre.lower())
            out.append({"nombre": nombre, "alto_cm": alto_mm / 10})
    return out


def guardar_tamano_etiqueta(nombre, alto):
    """Crea un tamaño predefinido con el alto escrito (cm, coma o punto)."""
    from core.etiquetas_service import parse_alto_etiqueta
    nombre = " ".join(str(nombre or "").split())
    if not nombre:
        raise ValueError("Escribe un nombre para el tamaño, por ejemplo «Repisa licores».")
    if len(nombre) > 40:
        raise ValueError("El nombre del tamaño es muy largo (máximo 40 letras).")
    alto_cm = parse_alto_etiqueta(alto) / 10
    cfg = load_config()
    actuales = tamanos_etiquetas(cfg)
    if any(t["nombre"].lower() == nombre.lower() for t in actuales):
        raise ValueError(f"Ya existe un tamaño llamado «{nombre}».")
    if len(actuales) >= MAX_TAMANOS_ETIQUETA:
        raise ValueError(f"Demasiados tamaños guardados (máximo {MAX_TAMANOS_ETIQUETA}).")
    cfg["etiquetas_tamanos"] = actuales + [{"nombre": nombre, "alto_cm": alto_cm}]
    save_config(cfg, interno=True)
    return cfg["etiquetas_tamanos"]


def borrar_tamano_etiqueta(nombre):
    cfg = load_config()
    actuales = tamanos_etiquetas(cfg)
    quedan = [t for t in actuales if t["nombre"].lower() != str(nombre or "").strip().lower()]
    if len(quedan) == len(actuales):
        raise ValueError(f"No existe un tamaño llamado «{nombre}».")
    cfg["etiquetas_tamanos"] = quedan
    save_config(cfg, interno=True)
    return quedan


def guardar_impresora_etiquetas(nombre):
    """0.2.10: ultima impresora de etiquetas de esta maquina (preferencia local, como la plantilla)."""
    cfg = load_config()
    cfg["etiquetas_impresora"] = str(nombre or "")
    save_config(cfg, interno=True)


def costo_oculto(cfg=None):
    """0.2.10: ¿Productos tapa el precio de compra en esta maquina? (el ojo)."""
    cfg = load_config() if cfg is None else cfg
    return cfg.get("ocultar_precio_compra") is True


def guardar_costo_oculto(valor):
    """Preferencia local de pantalla, como la plantilla de etiquetas: no es un permiso, asi que
    funciona para cualquier usuario y en solo lectura."""
    cfg = load_config()
    cfg["ocultar_precio_compra"] = bool(valor)
    save_config(cfg, interno=True)


# ---------- Logo del negocio (0.2.13) ----------
# El logo vive DENTRO de la carpeta de datos MiPOS (logo.<ext>), no como ruta
# externa en Descargas: asi viaja con la carpeta (respaldos, migracion de caja
# temporal) y config.json guarda solo el nombre interno.
LOGO_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")


def _dir_datos(config_path=None):
    return os.path.dirname(config_path or CONFIG_PATH)


def _es_interno(nombre):
    return os.path.basename(str(nombre or "")) == str(nombre or "") and \
        os.path.splitext(str(nombre or ""))[0] == "logo"


def importar_logo(ruta, config_path=None):
    """Copia la imagen elegida dentro de MiPOS y devuelve el nombre interno
    («logo.png»). Valida que sea imagen de verdad; si no, ValueError."""
    from PIL import Image
    ruta = str(ruta or "").strip()
    ext = os.path.splitext(ruta)[1].lower()
    if ext not in LOGO_EXTS or not os.path.isfile(ruta):
        raise ValueError("Elige una imagen PNG, JPG, WebP, GIF o BMP.")
    try:
        with Image.open(ruta) as img:
            img.verify()
    except Exception as exc:
        raise ValueError("Ese archivo no es una imagen válida.") from exc
    destino_dir = _dir_datos(config_path)
    os.makedirs(destino_dir, exist_ok=True)
    nombre = f"logo{ext}"
    destino = os.path.join(destino_dir, nombre)
    if os.path.abspath(ruta) != os.path.abspath(destino):
        tmp = destino + ".tmp"
        shutil.copyfile(ruta, tmp)
        os.replace(tmp, destino)
    for otra in LOGO_EXTS:  # un solo logo: fuera el de otra extension
        viejo = os.path.join(destino_dir, f"logo{otra}")
        if otra != ext and os.path.isfile(viejo):
            try:
                os.remove(viejo)
            except OSError:
                pass
    return nombre


def ruta_logo(cfg=None, config_path=None):
    """Ruta absoluta del logo interno si existe y es imagen; si no, None.
    Nunca lanza: logo ausente o corrupto = sin logo, la app sigue."""
    cfg = load_config(config_path) if cfg is None else cfg
    nombre = str((cfg or {}).get("logo_path") or "").strip()
    if not nombre:
        return None
    ruta = os.path.join(_dir_datos(config_path), nombre) if _es_interno(nombre) else nombre
    if not os.path.isfile(ruta):
        return None
    try:
        from PIL import Image
        with Image.open(ruta) as img:
            img.verify()
    except Exception:
        return None
    return ruta


def logo_b64(cfg=None, config_path=None):
    """Logo como base64 para viajar a caja adicional / copia sin conexion.
    Acotado: se achica a maximo 512 px para no inflar la API ni la copia."""
    cfg = cfg or {}
    if cfg.get("logo_b64"):
        return cfg["logo_b64"]
    ruta = ruta_logo(cfg, config_path)
    if not ruta:
        return ""
    try:
        import io
        from PIL import Image
        with Image.open(ruta) as img:
            img = img.convert("RGBA")
            img.thumbnail((512, 512))
            buf = io.BytesIO()
            img.save(buf, "PNG")
        return base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return ""


def _migrar_logo(cfg, config_path):
    """Ruta externa vieja (Descargas): se copia adentro la primera vez.
    Si ya no existe, se sigue sin logo sin fallar."""
    nombre = str(cfg.get("logo_path") or "").strip()
    if not nombre or _es_interno(nombre):
        return cfg
    if os.path.isfile(nombre):
        try:
            cfg = dict(cfg)
            cfg["logo_path"] = importar_logo(nombre, config_path)
            save_config(cfg, config_path, interno=True)
            return cfg
        except Exception:
            pass
    cfg = dict(cfg)
    cfg["logo_path"] = ""
    return cfg


def load_config(config_path=None):
    """Carga config.json. Siempre devuelve una copia profunda para evitar mutar
    el objeto compartido DEFAULT_CONFIG."""
    if config_path is None:
        config_path = CONFIG_PATH
    
    if not os.path.exists(config_path):
        save_config(copy.deepcopy(DEFAULT_CONFIG), config_path, interno=True)
        return copy.deepcopy(DEFAULT_CONFIG)
    
    try:
        with open(config_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("JSON no es un diccionario.")
        cfg = {**copy.deepcopy(DEFAULT_CONFIG), **data}
        cfg.pop("redondeo_efectivo", None)  # clave vieja: el redondeo legal ya no se apaga
        return _migrar_logo(cfg, config_path)  # fuera del with: en Windows no se reemplaza un archivo abierto
    except (json.JSONDecodeError, ValueError, UnicodeDecodeError):
        # Se conserva el archivo dañado como evidencia (fuera del with: en Windows no se renombra abierto).
        stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
        try:
            os.replace(config_path, f"{config_path}.corrupt-{stamp}")
        except OSError:
            pass
        return copy.deepcopy(DEFAULT_CONFIG)

def save_config(config, config_path=None, interno=False):
    """Guarda config.json. En solo lectura (Fase U) rechaza los cambios de la
    persona con SoloLecturaError; los guardados internos del arranque
    (config por defecto, claves generadas) pasan interno=True y nunca
    bloquean la apertura de la app.
    
    Solo admin puede guardar configuración (Fase W)."""
    if not interno:
        from core.licencia import exigir_escritura
        from core import session
        exigir_escritura()
        session.exigir_admin()
    if config_path is None:
        config_path = CONFIG_PATH
    
    config = {k: v for k, v in config.items() if k != "redondeo_efectivo"}  # clave vieja, fuera
    # Logo: nunca guardar una ruta externa; se copia adentro o queda sin logo.
    _logo = str(config.get("logo_path") or "").strip()
    if _logo and not _es_interno(_logo):
        try:
            config["logo_path"] = importar_logo(_logo, config_path) if os.path.isfile(_logo) else ""
        except Exception:
            config["logo_path"] = ""
    os.makedirs(os.path.dirname(config_path), exist_ok=True)
    tmp_path = f"{config_path}.tmp"
    with open(tmp_path, 'w', encoding='utf-8') as f:
        json.dump(config, f, indent=4, ensure_ascii=False)
    os.replace(tmp_path, config_path)


CLAVES_BOLETA_ELECTRONICA = (
    "dte_enabled", "dte_proveedor", "dte_ambiente", "openfactura_apikey",
    "dte_giro", "dte_comuna", "dte_cdg_sii_sucur", "dte_acteco",
)


def guardar_boleta_electronica(datos):
    """Único guardado del Developer: solo boleta electrónica, nada más.

    Preserva todo el resto de config.json. Admin no puede usar esta ruta y
    el Developer no puede usar save_config (que exige admin). En solo
    lectura tampoco escribe."""
    from core.licencia import exigir_escritura
    from core import session
    session.exigir_developer()
    exigir_escritura()
    datos = datos or {}
    desconocidas = set(datos) - set(CLAVES_BOLETA_ELECTRONICA)
    if desconocidas:
        raise ValueError("Solo se puede guardar la configuración de boleta electrónica.")
    cfg = load_config()
    if "dte_enabled" in datos:
        cfg["dte_enabled"] = bool(datos["dte_enabled"])
    if "dte_proveedor" in datos:
        cfg["dte_proveedor"] = "openfactura" if datos["dte_proveedor"] == "openfactura" else ""
    if "dte_ambiente" in datos:
        cfg["dte_ambiente"] = "produccion" if datos["dte_ambiente"] == "produccion" else "sandbox"
    for clave in ("openfactura_apikey", "dte_giro", "dte_comuna",
                  "dte_cdg_sii_sucur", "dte_acteco"):
        if clave in datos:
            cfg[clave] = str(datos[clave] or "").strip()
    save_config(cfg, interno=True)  # ya se exigió developer + escritura arriba
    return cfg
