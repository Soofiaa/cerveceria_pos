import copy

import pytest

from core import config


def test_perfil_almacen():
    cfg = config.aplicar_perfil_negocio(copy.deepcopy(config.DEFAULT_CONFIG), "almacen")
    assert cfg["tipo_negocio"] == "almacen"
    assert cfg["tables_enabled"] is False
    assert config.pagina_inicial(cfg) == "productos"
    assert cfg["fiados_enabled"] is True and cfg["inventario_enabled"] is True


def test_perfil_restoran():
    cfg = config.aplicar_perfil_negocio(copy.deepcopy(config.DEFAULT_CONFIG), "restoran")
    assert cfg["tipo_negocio"] == "restoran"
    assert cfg["tables_enabled"] is True
    assert config.pagina_inicial(cfg) == "mesas"


def test_perfil_otro_no_toca_ajustes():
    base = copy.deepcopy(config.DEFAULT_CONFIG)
    base["tables_enabled"] = True
    cfg = config.aplicar_perfil_negocio(base, "otro")
    assert cfg["tipo_negocio"] == "otro" and cfg["tables_enabled"] is True


def test_perfil_desconocido_rechaza():
    with pytest.raises(ValueError):
        config.aplicar_perfil_negocio({}, "casino")


def test_perfil_no_muta_original():
    base = copy.deepcopy(config.DEFAULT_CONFIG)
    config.aplicar_perfil_negocio(base, "restoran")
    assert base["tables_enabled"] is False and base["tipo_negocio"] == ""


def test_tema_segun_tipo():
    base = copy.deepcopy(config.DEFAULT_CONFIG)
    assert config.aplicar_perfil_negocio(base, "almacen")["theme"] == "supermercado"
    assert config.aplicar_perfil_negocio(base, "cerveceria")["theme"] == "cerveceria"
    assert config.aplicar_perfil_negocio(base, "restoran")["theme"] == "cafe"
    assert config.aplicar_perfil_negocio(base, "otro")["theme"] == base["theme"]
