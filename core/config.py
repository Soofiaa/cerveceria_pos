import copy
import json
import os
from datetime import datetime

# Carpeta de configuración y datos basada en el usuario
USER_DATA_DIR = os.path.join(os.path.expanduser("~"), "MiPOS")
os.makedirs(USER_DATA_DIR, exist_ok=True)

CONFIG_PATH = os.path.join(USER_DATA_DIR, "config.json")

DEFAULT_CONFIG = {
    "business_name": "Mi POS",
    "rut": "",
    "address": "",
    "phone": "",
    "logo_path": "",
    "theme": "neutro",
    # Modo mesas (restaurantes): apagado por defecto; "Mostrador" es fijo y no se lista.
    "tables_enabled": False,
    "tables": [f"Mesa {i}" for i in range(1, 7)],
    # Fiados: activado por defecto.
    "fiados_enabled": True,
    # Fase AJ: redondeo del efectivo (Ley 20.956): "legal" por defecto o "ninguno".
    "redondeo_efectivo": "legal",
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
}

MOSTRADOR = "Mostrador"


def fiados_enabled(cfg=None):
    """Fiados activados por defecto; solo un False explícito los apaga."""
    cfg = load_config() if cfg is None else cfg
    return cfg.get("fiados_enabled", True) is not False


def redondeo_legal(cfg=None):
    """Redondeo legal del efectivo activado por defecto; solo "ninguno" lo apaga."""
    cfg = load_config() if cfg is None else cfg
    return cfg.get("redondeo_efectivo", "legal") != "ninguno"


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
            return {**copy.deepcopy(DEFAULT_CONFIG), **data}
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
    
    os.makedirs(os.path.dirname(config_path), exist_ok=True)
    tmp_path = f"{config_path}.tmp"
    with open(tmp_path, 'w', encoding='utf-8') as f:
        json.dump(config, f, indent=4, ensure_ascii=False)
    os.replace(tmp_path, config_path)
