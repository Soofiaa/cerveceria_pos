"""Fase AU: etiquetas de precio y código de barras.

Base temporal y página falsa, como el resto de la suite. Nunca toca ~/MiPOS
ni imprime en papel o rollo real.
"""

import re

import pytest

from core import config as core_config
from core import envase_service as es
from core import etiquetas_service as etq
from core import licencia
from core import product_service as ps
from core import session as core_session
from flet_app.etiquetas_pdf import generar_pdf_etiquetas


@pytest.fixture(autouse=True)
def _envases_encendidos(monkeypatch):
    """Estos tests prueban la funcion envases: en produccion parten escondidos
    (envases_enabled=False) y no cobran deposito."""
    from core import config as _cfg
    monkeypatch.setattr(_cfg, "envases_enabled", lambda cfg=None: True)

ADMIN = {"id": 1, "nombre": "AdminTest", "rol": "admin", "activo": 1}
CAJERO = {"id": 2, "nombre": "CajeroTest", "rol": "cajero", "activo": 1}
API_TOKEN = "token-etiquetas-au"


def _producto(name, price, **kw):
    return ps.create_product(name, price, **kw)


def _paginas(pdf_bytes):
    return len(re.findall(rb"/Type\s*/Page[^s]", pdf_bytes))


def _mediabox(pdf_bytes):
    m = re.search(rb"/MediaBox\s*\[([\d. ]+)\]", pdf_bytes)
    return [float(x) for x in m.group(1).split()]


# ---------- datos de la etiqueta ----------

def test_precio_unidad_kilo_y_pack(temp_db):
    unidad = _producto("Cerveza", 1500, barcode="7800001")
    peso = _producto("Queso", 9990, sale_mode="peso", stock=5000)
    pack = _producto("Picada", 9000, barcode="7800002")
    ps.marcar_pack(pack, True)
    datos = {d["id"]: d for d in etq.datos_etiquetas([unidad, peso, pack])}
    assert datos[unidad]["precio"] == "$1.500"
    assert datos[peso]["precio"] == "$9.990 / kilo"
    assert datos[pack]["precio"] == "$9.000" and datos[pack]["es_pack"] is True
    assert datos[unidad]["barcode"] == "7800001"
    assert datos[peso]["barcode"] is None


def test_deposito_envase_en_etiqueta(temp_db):
    tipo = es.crear_tipo("Botella 1L", 500)
    bebida = _producto("Bebida 1L", 1200, barcode="7800003")
    es.asignar_envase_a_producto(bebida, tipo["id"], 2)
    sin_envase = _producto("Pan", 500)
    datos = {d["id"]: d for d in etq.datos_etiquetas([bebida, sin_envase])}
    assert datos[bebida]["deposito"] == "+ depósito $1.000"  # 2 envases x $500
    assert datos[sin_envase]["deposito"] is None


def test_inactivo_y_comun_excluidos(temp_db):
    inactivo = _producto("Viejo", 100)
    ps.desactivar_producto(inactivo)
    comun = ps.find_product_by_exact_code_or_name("Producto común")
    with pytest.raises(ValueError, match="inactivo"):
        etq.datos_etiquetas([inactivo])
    with pytest.raises(ValueError, match="común"):
        etq.datos_etiquetas([comun["id"]])
    with pytest.raises(ValueError):
        etq.datos_etiquetas([])
    with pytest.raises(ValueError):
        etq.datos_etiquetas([999999])


def test_cajero_no_genera_y_solo_lectura_si_ve(temp_db):
    p = _producto("Cerveza", 1500)
    core_session.iniciar(CAJERO)
    with pytest.raises(PermissionError):
        etq.datos_etiquetas([p])
    with pytest.raises(PermissionError):
        etq.asignar_codigos_internos([p])
    core_session.iniciar(ADMIN)
    licencia.set_modo(licencia.SOLO_LECTURA)
    assert etq.datos_etiquetas([p])[0]["nombre"] == "Cerveza"  # ver/generar sí
    with pytest.raises(licencia.SoloLecturaError):
        etq.asignar_codigos_internos([p])  # asignar no
    assert ps.get_product(p)["barcode"] is None


# ---------- código interno ----------

def test_codigo_interno_idempotente_y_no_pisa(temp_db):
    sin_codigo = _producto("Arroz", 1100)
    con_codigo = _producto("Fideos", 900, barcode="7801234")
    codigos = etq.asignar_codigos_internos([sin_codigo, con_codigo])
    assert codigos[sin_codigo] == f"MP{sin_codigo:06d}"
    assert codigos[con_codigo] == "7801234"  # el de fábrica no se pisa
    assert ps.get_product(sin_codigo)["barcode"] == codigos[sin_codigo]
    # De nuevo: el mismo código, sin cambios.
    assert etq.asignar_codigos_internos([sin_codigo]) == {sin_codigo: codigos[sin_codigo]}
    # Y el POS lo encuentra por ese código exacto, como al escanear.
    encontrado = ps.find_product_by_exact_code_or_name(codigos[sin_codigo])
    assert encontrado["id"] == sin_codigo


def test_codigo_interno_colision_no_asigna_nada(temp_db):
    victima = _producto("Arroz", 1100)
    otro = _producto("Otro", 100, barcode=f"MP{victima:06d}")
    tercero = _producto("Tercero", 200)
    with pytest.raises(ValueError, match="ya lo usa"):
        etq.asignar_codigos_internos([tercero, victima])
    # Nada a medias: ni siquiera el que no chocaba quedó asignado.
    assert ps.get_product(tercero)["barcode"] is None
    assert ps.get_product(victima)["barcode"] is None
    assert ps.get_product(otro)["barcode"] == f"MP{victima:06d}"


# ---------- copias ----------

def test_copias_validadas_y_expansion(temp_db):
    a = _producto("A", 100)
    b = _producto("B", 200)
    datos = etq.datos_etiquetas([a, b])
    expandidas = etq.expandir_etiquetas(datos, {a: 3, b: 1})
    assert [e["nombre"] for e in expandidas] == ["A", "A", "A", "B"]
    for malas in (0, -1, 101, "2", 1.5, True):
        with pytest.raises(ValueError):
            etq.expandir_etiquetas(datos, {a: malas})
    with pytest.raises(ValueError, match="Demasiadas etiquetas"):
        etq.expandir_etiquetas(datos * 11, {a: 100, b: 100})


# ---------- Code128 ----------

def test_code128_valores_y_checksum():
    # "MP000123": inicio B=104, datos ASCII-32, checksum mod 103, stop=106.
    valores = etq.code128_valores("MP000123")
    assert valores[0] == 104 and valores[-1] == 106
    assert valores[1:-2] == [ord(c) - 32 for c in "MP000123"]
    esperado = (104 + sum((i + 1) * v for i, v in enumerate(valores[1:-2]))) % 103
    assert valores[-2] == esperado
    anchos = etq.code128_anchos("MP000123")
    # Cada símbolo suma 11 módulos; el stop suma 13.
    assert sum(anchos) == 11 * (len(valores) - 1) + 13
    with pytest.raises(ValueError):
        etq.code128_valores("código-ñ")
    with pytest.raises(ValueError):
        etq.code128_valores("")


# ---------- PDF: plantillas ----------

def _etiquetas(n, **kw):
    base = {"id": 1, "nombre": "Cerveza", "precio": "$1.500", "deposito": None,
            "barcode": "7800001", "es_pack": False, "sale_mode": "unidad"}
    base.update(kw)
    return [dict(base, id=i + 1) for i in range(n)]


def test_pdf_a4_21_por_hoja():
    pdf = generar_pdf_etiquetas(_etiquetas(21), "a4_3x7")
    assert _paginas(pdf) == 1
    assert _mediabox(pdf) == pytest.approx([0, 0, 595.28, 841.89], abs=1)
    assert _paginas(generar_pdf_etiquetas(_etiquetas(22), "a4_3x7")) == 2


def test_pdf_rollos_una_por_pagina():
    pdf50 = generar_pdf_etiquetas(_etiquetas(3), "rollo_50x30")
    assert _paginas(pdf50) == 3
    assert _mediabox(pdf50) == pytest.approx([0, 0, 141.73, 85.04], abs=1)
    pdf58 = generar_pdf_etiquetas(_etiquetas(2), "rollo_58x40")
    assert _paginas(pdf58) == 2
    assert _mediabox(pdf58) == pytest.approx([0, 0, 164.41, 113.39], abs=1)


def test_pdf_sin_codigo_solo_nombre_y_precio():
    pdf = generar_pdf_etiquetas(_etiquetas(1, barcode=None), "rollo_50x30")
    assert _paginas(pdf) == 1  # no explota ni inventa barras


def test_pdf_nombre_largo_no_se_sale():
    nombre = "Mermelada artesanal de frambuesa con stevia edición especial del campo chileno 500 gramos"
    for plantilla in etq.PLANTILLAS:
        pdf = generar_pdf_etiquetas(_etiquetas(1, nombre=nombre), plantilla)
        assert _paginas(pdf) == 1


def test_pdf_codigo_no_imprimible_error_claro():
    with pytest.raises(ValueError, match="no se pueden imprimir"):
        generar_pdf_etiquetas(_etiquetas(1, barcode="ñ123"), "a4_3x7")


def test_plantilla_recordada_en_config(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    assert core_config.plantilla_etiquetas() == "a4_3x7"
    core_config.guardar_plantilla_etiquetas("rollo_58x40")
    assert core_config.plantilla_etiquetas() == "rollo_58x40"
    core_config.guardar_plantilla_etiquetas("inventada")
    assert core_config.plantilla_etiquetas() == "a4_3x7"


# ---------- Remote por API ----------

@pytest.fixture
def remota(temp_db, tmp_path, monkeypatch):
    from flet_app import api_server
    from flet_app.backend import RemoteBackend
    from tests.test_modo_cliente import Caja1Session
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setattr(core_config, "USER_DATA_DIR", str(tmp_path / "caja2"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=API_TOKEN))
    return RemoteBackend("http://caja1:8780", Caja1Session(api_server.create_app().test_client()), API_TOKEN)


def test_remota_datos_y_asignacion_por_api(remota, tmp_path):
    from core import db_manager
    sin_codigo = _producto("Arroz", 1100)
    con_codigo = _producto("Fideos", 900, barcode="7801234")
    codigos = remota.asignar_codigos_internos([sin_codigo, con_codigo])
    assert codigos[sin_codigo] == f"MP{sin_codigo:06d}"
    assert codigos[con_codigo] == "7801234"
    datos = remota.datos_etiquetas([sin_codigo, con_codigo])
    assert [d["barcode"] for d in datos] == [codigos[sin_codigo], "7801234"]
    # La caja cliente no creó base local propia.
    assert not (tmp_path / "caja2" / "cerveceria.db").exists()
    assert db_manager.DB_PATH != str(tmp_path / "caja2" / "cerveceria.db")


def test_remota_cajero_y_solo_lectura_bloqueados(remota):
    from flet_app.api_client import ApiError
    p = _producto("Arroz", 1100)
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(ApiError) as exc:
        remota.asignar_codigos_internos([p])
    assert exc.value.status == 403
    assert remota.datos_etiquetas([p])[0]["nombre"] == "Arroz"  # ver sí
    licencia.set_modo("normal")
    # Cajero real con sesion API valida: el bloqueo es por rol (403), no por
    # sesion invalida (QA 0.2.2).
    from core import user_service as us
    core_session.iniciar(us.get_user(us.create_user("CajeroRemoto", "cajero", "1111")))
    for llamada in (lambda: remota.datos_etiquetas([p]),
                    lambda: remota.asignar_codigos_internos([p])):
        with pytest.raises(ApiError) as exc:
            llamada()
        assert exc.value.status == 403
    assert ps.get_product(p)["barcode"] is None


# ---------- UI Productos (página falsa) ----------

def _ui():
    import flet as ft
    from flet_app.productos_view import ProductosView
    from tests.test_flet_productos import FakePage
    page = FakePage()
    return ft, page, ProductosView(page)


def _controles(raiz):
    """Todos los controles bajo una raíz, en orden."""
    out = [raiz]
    for attr in ("controls", "content", "actions"):
        hijos = getattr(raiz, attr, None)
        if isinstance(hijos, list):
            for h in hijos:
                out.extend(_controles(h))
        elif hijos is not None and hasattr(hijos, "controls"):
            out.extend(_controles(hijos))
    return out


def _dlg_etiquetas(page, ft):
    return [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open
            and c.title.value == "Etiquetas de precio"][-1]


def test_ui_seleccion_copias_y_generar(temp_db, tmp_path, monkeypatch):
    import flet_app.productos_view as pv
    monkeypatch.setattr(core_config, "USER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    abiertos = []
    monkeypatch.setattr(pv, "_abrir_pdf_etiquetas", abiertos.append)
    arroz = _producto("Arroz", 1100)
    fideos = _producto("Fideos", 900, barcode="7801234")
    ft, page, view = _ui()
    view.load_data()
    assert view.btn_etiquetas.disabled is False and view.btn_etiquetas.height == 48
    view.btn_etiquetas.on_click(None)
    dlg = _dlg_etiquetas(page, ft)
    controles = _controles(dlg.content)
    checks = [c for c in controles if isinstance(c, ft.Checkbox)]
    copias = [c for c in controles if isinstance(c, ft.TextField) and c.label == "Copias"]
    assert len(checks) == 2 and all(c.height == 48 for c in checks + copias)
    # Marcar Arroz con 3 copias: el contador y el aviso sin código se actualizan.
    checks[0].value = True
    checks[0].on_change(None)
    copias[0].value = "3"
    copias[0].on_change(None)
    textos = [c.value for c in controles if isinstance(c, ft.Text)]
    assert any("1 producto(s) elegido(s) · 3 etiqueta(s)" in t for t in textos)
    assert any("sin código de barras" in t for t in textos)
    # Asignar código interno desde el mismo diálogo y generar.
    switch = [c for c in controles if isinstance(c, ft.Switch)][0]
    switch.value = True
    generar = [c for c in dlg.actions if c.content == "Generar PDF"][0]
    generar.on_click(None)
    assert ps.get_product(arroz)["barcode"] == f"MP{arroz:06d}"
    assert len(abiertos) == 1 and abiertos[0].endswith(".pdf")
    with open(abiertos[0], "rb") as f:
        assert _paginas(f.read()) == 1  # 3 etiquetas en una hoja A4
    assert ps.get_product(fideos)["barcode"] == "7801234"


def test_ui_copias_invalidas_no_genera(temp_db, tmp_path, monkeypatch):
    import flet_app.productos_view as pv
    monkeypatch.setattr(core_config, "USER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    abiertos = []
    monkeypatch.setattr(pv, "_abrir_pdf_etiquetas", abiertos.append)
    _producto("Arroz", 1100, barcode="7800001")
    ft, page, view = _ui()
    view._open_etiquetas_dialog()
    dlg = _dlg_etiquetas(page, ft)
    controles = _controles(dlg.content)
    chk = [c for c in controles if isinstance(c, ft.Checkbox)][0]
    copias = [c for c in controles if isinstance(c, ft.TextField) and c.label == "Copias"][0]
    chk.value = True
    chk.on_change(None)
    generar = [c for c in dlg.actions if c.content == "Generar PDF"][0]
    for malas in ("0", "101", "abc"):
        copias.value = malas
        copias.on_change(None)
        generar.on_click(None)
        textos = [c.value for c in _controles(dlg.content) if isinstance(c, ft.Text)]
        assert any("copias" in t.lower() for t in textos), malas
    assert abiertos == []


def test_ui_buscar_categoria_y_marcar_todos(temp_db):
    from core import category_service as cs
    cat = cs.create_category("Abarrotes")
    _producto("Arroz", 1100, category_id=cat)
    _producto("Fideos", 900, category_id=cat)
    _producto("Cerveza", 1500)
    ft, page, view = _ui()
    view._open_etiquetas_dialog()
    dlg = _dlg_etiquetas(page, ft)

    def checks():
        return [c for c in _controles(dlg.content) if isinstance(c, ft.Checkbox)]

    assert len(checks()) == 3
    buscar = [c for c in _controles(dlg.content)
              if isinstance(c, ft.TextField) and c.label == "Buscar"][0]
    buscar.value = "arr"
    buscar.on_change(None)
    assert len(checks()) == 1
    buscar.value = ""
    buscar.on_change(None)
    in_cat = [c for c in _controles(dlg.content)
              if isinstance(c, ft.Dropdown) and c.label == "Categoría"][0]
    in_cat.value = str(cat)
    in_cat.on_select(None)
    assert len(checks()) == 2
    marcar = [c for c in _controles(dlg.content)
              if isinstance(c, ft.TextButton) and c.content == "Marcar todos"][0]
    marcar.on_click(None)
    textos = [c.value for c in _controles(dlg.content) if isinstance(c, ft.Text)]
    assert any("2 producto(s) elegido(s) · 2 etiqueta(s)" in t for t in textos)


def test_ui_cajero_no_genera(temp_db):
    _producto("Arroz", 1100)
    ft, page, view = _ui()
    core_session.iniciar(CAJERO)
    view.load_data()
    assert view.btn_etiquetas.disabled is True
    view._open_etiquetas_dialog()
    assert not [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open
                and c.title.value == "Etiquetas de precio"]
