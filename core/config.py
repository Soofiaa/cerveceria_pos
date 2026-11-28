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
    "theme": "neutro"
}

def load_config(config_path=None):
    if config_path is None:
        config_path = CONFIG_PATH
    
    if not os.path.exists(config_path):
        save_config(DEFAULT_CONFIG, config_path)
        return DEFAULT_CONFIG
    
    try:
        with open(config_path, 'r', encoding='utf-8') as f:
            return {**DEFAULT_CONFIG, **json.load(f)}
    except json.JSONDecodeError:
        # Se conserva el archivo dañado como evidencia (fuera del with: en Windows no se renombra abierto).
        stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
        os.replace(config_path, f"{config_path}.corrupt-{stamp}")
        return DEFAULT_CONFIG

def save_config(config, config_path=None):
    if config_path is None:
        config_path = CONFIG_PATH
    
    os.makedirs(os.path.dirname(config_path), exist_ok=True)
    tmp_path = f"{config_path}.tmp"
    with open(tmp_path, 'w', encoding='utf-8') as f:
        json.dump(config, f, indent=4, ensure_ascii=False)
    os.replace(tmp_path, config_path)
