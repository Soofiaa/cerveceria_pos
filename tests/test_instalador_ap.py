"""Fase AP: garantias del instalador revisadas sin compilarlo (el build real lo prueba scripts/probar_instalador.ps1)."""

import os
import re
import tomllib

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _leer(*partes):
    with open(os.path.join(RAIZ, *partes), encoding="utf-8") as f:
        return f.read()


def test_instalador_por_usuario_sin_admin_ni_firewall():
    iss = _leer("installer", "MiPOS.iss")
    assert "PrivilegesRequired=lowest" in iss
    assert "DefaultDirName={localappdata}\\Programs\\Mi POS" in iss
    assert not re.search(r"netsh|firewall\s+add|New-NetFirewallRule", iss, re.I)


def test_instalador_nunca_borra_los_datos_del_usuario():
    iss = _leer("installer", "MiPOS.iss")
    borrados = re.findall(r"^Type:\s*\w+;\s*Name:\s*\"([^\"]+)\"", iss, re.M)
    assert borrados
    assert all(b.startswith("{app}\\") for b in borrados), borrados
    assert "MiPOS\\" not in "".join(borrados) and "{%USERPROFILE" not in iss


def test_instalador_se_niega_si_mi_pos_esta_abierto():
    iss = _leer("installer", "MiPOS.iss")
    assert "function PrepareToInstall" in iss and "function InitializeUninstall" in iss
    assert "Name = ''MiPOS.exe''" in iss


def test_version_una_sola_fuente_y_paquete_sin_desarrollo():
    py = tomllib.loads(_leer("pyproject.toml"))
    assert re.fullmatch(r"\d+\.\d+\.\d+", py["project"]["version"])
    assert "AppVersion=" not in _leer("installer", "MiPOS.iss").replace("AppVersion={#AppVersion}", "")
    excl = py["tool"]["flet"]["app"]["exclude"]
    for x in ("tests", "ui", "docs", "scripts", "installer", "fail_list.txt", "AGENTS.md"):
        assert x in excl, x


def test_autochequeo_no_abre_la_base_fuera_de_la_carpeta_aislada():
    entry = _leer("flet_entry.py")
    assert "MIPOS_AUTOCHEQUEO_HOME" in entry
    guard = entry.index("MIPOS_AUTOCHEQUEO_HOME")
    assert guard < entry.index("main(page)")
