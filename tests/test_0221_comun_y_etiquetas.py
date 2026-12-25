"""0.2.21: hallazgo Codex PR #89 y etiquetas de hoja más chicas.

Sofia (2026-12-25): «Producto comun» sin tilde no debe aparecer al consultar
precio (en etiquetas ya se filtró), y las etiquetas de hoja oficio salieron
muy grandes; las de rollo 80 mm salieron bien y no se tocan.
"""
from core import product_service as ps
from flet_app.etiquetas_diseno import disenar, medidas_de
from flet_app.main import consultar_precio_buscar, find_product, is_common_product


def test_comun_sin_tilde_no_se_consulta(temp_db):
    ps.create_product("Producto comun", 10000, barcode="COMUN1")
    ps.create_product("Producto común", 10000, barcode="COMUN2")
    ps.create_product("Coca Cola 3 L", 3300, barcode="7801001")
    for q in ("Producto comun", "producto común", "PRODUCTO COMUN", "comun", "#COMUN1", "COMUN1"):
        mostrados, total = consultar_precio_buscar(q)
        assert all("comun" not in p["name"].lower().replace("ú", "u") for p in mostrados), q
        assert total == len(mostrados), q
    assert find_product("Producto comun")[0] == "none"
    assert find_product("COMUN1")[0] == "none"
    # El común sigue en la base para vender; solo no se consulta.
    assert ps.list_products("comun")
    mostrados, total = consultar_precio_buscar("coca")
    assert total == 1 and mostrados[0]["name"] == "Coca Cola 3 L"


def test_etiquetas_de_hoja_mas_chicas_y_legibles():
    for clave in ("carta", "oficio", "a4"):
        m = medidas_de(clave)
        assert (m["ancho"], m["alto"]) == (58.0, 34.0)  # 5,8 x 3,4 cm: 1 cm menos de ancho, alto máximo 3,4, (clave, m["ancho"], m["alto"])
        lineas = disenar({"nombre": "Vino Gato Navegado Botellon 1500ml",
                          "precio": "$5.500", "fecha": "25-12-2026"},
                         m["ancho"], m["alto"])
        precio = next(ln for ln in lineas if ln["parte"] == "precio")
        nombre = [ln for ln in lineas if ln["parte"] == "nombre"]
        assert precio["mm"] >= 6.5
        assert nombre and min(ln["mm"] for ln in nombre) >= 4.5
        for ln in lineas:
            assert 0 <= ln["x"] and ln["x"] + ln["ancho"] <= m["ancho"] + .01
    assert medidas_de("oficio")["por_hoja"] == 27


def test_altos_de_etiqueta_en_hoja():
    # Oficio: etiquetas por hoja según el alto elegido.
    for tamano, alto_mm, por_hoja in (("alto_23", 23.0, 39), ("alto_25", 25.0, 36),
                                      ("alto_30", 30.0, 30), ("alto_34", 34.0, 27)):
        m = medidas_de("oficio", tamano=tamano)
        assert (m["ancho"], m["alto"]) == (58.0, alto_mm)
        assert m["por_hoja"] == por_hoja
    for clave in ("carta", "a4"):
        m = medidas_de(clave, tamano="alto_23")
        assert (m["ancho"], m["alto"]) == (58.0, 23.0)
        lineas = disenar({"nombre": "Coca Cola 3 L", "precio": "$3.300",
                          "fecha": "25-12-2026"}, m["ancho"], m["alto"])
        assert next(ln["mm"] for ln in lineas if ln["parte"] == "precio") >= 5
        assert min(ln["mm"] for ln in lineas if ln["parte"] == "nombre") >= 4
    assert medidas_de("oficio")["alto"] == 34.0  # por defecto, el máximo pedido
    assert medidas_de("rollo_58x40", tamano="alto_23")["alto"] == 21.4  # 0.2.23: el alto tambien aplica en rollo


def test_rollo_no_se_toca():
    m = medidas_de("rollo_58x40")
    assert (m["columnas"], m["filas"], m["por_hoja"]) == (1, 1, 1)
    assert abs(m["ancho"] - 56.4) < .01 and abs(m["alto"] - 38.4) < .01
