"""Fase AL: foto opcional de cada producto (servicio, API, cache de la caja cliente, respaldo, CSV y UI)."""

import asyncio
import hashlib
import io
import os
import types

import flet as ft
import pytest
from PIL import Image

from core import config as core_config
from core import db_manager, licencia, session, turno_service
from core import foto_service as fotos
from core import product_backup_service as pbs
from core import product_service as ps
from core import user_service as us
from flet_app import api_server
from flet_app import backend as backend_mod
from flet_app import main as pos_main
from flet_app.api_client import ApiClient, ApiError
from flet_app.backend import LocalBackend, RemoteBackend
from flet_app.productos_view import ProductosView
from tests.test_flet_productos import FakePage
from tests.test_modo_cliente import Caja1Session

TOKEN = "clave-fotos-al"


def _img(w=300, h=200, fmt="PNG", color=(200, 30, 30), exif_orient=None):
    buf = io.BytesIO()
    img = Image.new("RGB", (w, h), color)
    if exif_orient:
        exif = Image.Exif()
        exif[0x0112] = exif_orient
        img.save(buf, fmt, exif=exif)
    else:
        img.save(buf, fmt)
    return buf.getvalue()


def _archivos():
    d = fotos.carpeta()
    return sorted(os.listdir(d)) if os.path.isdir(d) else []


def _cajero():
    uid = us.create_user("Caje", "cajero", "1357")  # hereda el turno de la caja
    session.iniciar(us.get_user(uid))
    return uid


@pytest.fixture
def caja1(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setattr(core_config, "USER_DATA_DIR", str(tmp_path / "caja2"))  # cache de la caja cliente
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    return Caja1Session(api_server.create_app().test_client())


@pytest.fixture
def remota(caja1):
    return RemoteBackend("http://caja1:8780", caja1, TOKEN)


# ---------- Migracion ----------
def test_migracion_idempotente(temp_db):
    db_manager.migrate_fotos_al()
    db_manager.migrate_fotos_al()
    with db_manager.get_conn() as con:
        cols = [r[1] for r in con.execute("PRAGMA table_info(products)")]
    assert cols.count("foto") == 1
    assert ps.get_product(ps.create_product("Rubia", 1500))["foto"] is None


# ---------- Procesamiento ----------
@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_acepta_jpg_png_webp_y_guarda_jpeg(temp_db, fmt):
    h = fotos.guardar(_img(fmt=fmt))
    assert fotos.es_hash(h)
    data = fotos.leer(h)
    assert hashlib.sha256(data).hexdigest() == h  # el nombre es el hash del contenido
    assert Image.open(io.BytesIO(data)).format == "JPEG"


@pytest.mark.parametrize("data, msg", [
    (b"", "vacío"),
    (b"no soy una imagen", "no es una imagen"),
    (_img(fmt="GIF"), "JPG, PNG o WebP"),
    (_img(fmt="PNG")[:60], "no es una imagen"),  # archivo cortado
])
def test_rechaza_lo_que_no_es_imagen_util(temp_db, data, msg):
    with pytest.raises(ValueError, match=msg) as exc:
        fotos.guardar(data)
    assert str(exc.value).startswith(fotos.MSG_NO_SIRVE)
    assert _archivos() == []


def test_limites_de_peso_y_dimensiones(temp_db, monkeypatch):
    with pytest.raises(ValueError, match="demasiado grande"):
        fotos.guardar(_img(w=fotos.MAX_LADO_ENTRADA + 1, h=2))
    monkeypatch.setattr(fotos, "MAX_BYTES", 100)
    with pytest.raises(ValueError, match="pesa más"):
        fotos.guardar(_img())


def test_orientacion_exif_y_achica_sin_deformar(temp_db):
    # Orientacion 6: la camara la guardo acostada; al mostrarla va de pie.
    girada = Image.open(io.BytesIO(fotos.procesar(_img(400, 200, "JPEG", exif_orient=6))))
    assert girada.size == (200, 400)
    grande = Image.open(io.BytesIO(fotos.procesar(_img(2000, 1000))))
    assert grande.size == (800, 400)
    chica = Image.open(io.BytesIO(fotos.procesar(_img(120, 90))))
    assert chica.size == (120, 90)  # no se agranda


def test_hash_estable_y_un_solo_archivo(temp_db):
    assert fotos.guardar(_img()) == fotos.guardar(_img())
    assert len(_archivos()) == 1


def test_transparencia_queda_sobre_blanco(temp_db):
    buf = io.BytesIO()
    Image.new("RGBA", (50, 50), (0, 0, 0, 0)).save(buf, "PNG")
    img = Image.open(io.BytesIO(fotos.procesar(buf.getvalue())))
    assert img.mode == "RGB" and img.getpixel((25, 25))[0] > 240


# ---------- Asignar, cambiar, quitar ----------
def test_cambiar_y_quitar(temp_db):
    pid = ps.create_product("Rubia", 1500)
    h1 = fotos.set_foto(pid, _img(color=(255, 0, 0)))
    assert ps.get_product(pid)["foto"] == h1
    h2 = fotos.set_foto(pid, _img(color=(0, 0, 255)))
    assert h2 != h1 and ps.get_product(pid)["foto"] == h2
    assert _archivos() == [h2 + ".jpg"]  # la anterior quedo sin uso
    fotos.quitar_foto(pid)
    assert ps.get_product(pid)["foto"] is None
    assert _archivos() == []


def test_foto_compartida_no_se_borra_mientras_otro_la_usa(temp_db):
    a, b = ps.create_product("Rubia", 1500), ps.create_product("Negra", 1800)
    h = fotos.set_foto(a, _img())
    assert fotos.set_foto(b, _img()) == h
    fotos.quitar_foto(a)
    assert fotos.leer(h) is not None and ps.get_product(b)["foto"] == h
    fotos.quitar_foto(b)
    assert fotos.leer(h) is None


def test_producto_comun_no_lleva_foto(temp_db):
    pid = db_manager.ensure_common_product_exists()
    with pytest.raises(ValueError, match="Producto común"):
        fotos.set_foto(pid, _img())
    assert _archivos() == []


def test_producto_inexistente(temp_db):
    with pytest.raises(ValueError, match="no existe"):
        fotos.set_foto(999, _img())
    assert _archivos() == []


# ---------- Permisos ----------
def test_cajero_no_cambia_la_foto(temp_db):
    pid = ps.create_product("Rubia", 1500)
    h = fotos.set_foto(pid, _img())
    _cajero()
    with pytest.raises(session.SinPermisoError):
        fotos.set_foto(pid, _img(color=(1, 2, 3)))
    with pytest.raises(session.SinPermisoError):
        fotos.quitar_foto(pid)
    assert ps.get_product(pid)["foto"] == h and _archivos() == [h + ".jpg"]


def test_solo_lectura_bloquea_cambios_no_la_vista(temp_db):
    pid = ps.create_product("Rubia", 1500)
    h = fotos.set_foto(pid, _img())
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(licencia.SoloLecturaError):
        fotos.set_foto(pid, _img(color=(1, 2, 3)))
    with pytest.raises(licencia.SoloLecturaError):
        fotos.quitar_foto(pid)
    assert fotos.leer(h) is not None


# ---------- Atomicidad ----------
def test_subida_interrumpida_no_deja_media_foto_ni_cambia_el_producto(temp_db, monkeypatch):
    pid = ps.create_product("Rubia", 1500)
    h = fotos.set_foto(pid, _img())

    def corte(*a):
        raise OSError("se corto la luz")

    with monkeypatch.context() as m:
        m.setattr(fotos.os, "replace", corte)
        with pytest.raises(OSError):
            fotos.set_foto(pid, _img(color=(9, 9, 9)))
    assert ps.get_product(pid)["foto"] == h
    assert _archivos() == [h + ".jpg"]  # ni la nueva ni un .tmp


def test_si_falla_la_base_no_queda_el_archivo_nuevo(temp_db, monkeypatch):
    pid = ps.create_product("Rubia", 1500)

    def falla(*a, **k):
        raise RuntimeError("base bloqueada")

    with monkeypatch.context() as m:
        m.setattr(fotos, "_cambiar", falla)
        with pytest.raises(RuntimeError):
            fotos.set_foto(pid, _img())
    assert ps.get_product(pid)["foto"] is None and _archivos() == []


# ---------- Rutas seguras ----------
@pytest.mark.parametrize("h", ["../cerveceria", "..\\x", "a" * 63, "A" * 64, "g" * 64, None, 5, ""])
def test_solo_hash_valido_lleva_a_un_archivo(temp_db, h):
    assert fotos.ruta(h) is None and fotos.leer(h) is None


# ---------- API ----------
def _h(**extra):
    return {"X-Caja-Token": TOKEN, **extra}


def test_api_subir_y_bajar_con_token(caja1):
    pid = ps.create_product("Rubia", 1500)
    api = ApiClient("http://caja1:8780", caja1, TOKEN)
    h = api.set_foto(pid, _img())
    assert ps.get_product(pid)["foto"] == h
    assert api.get_product(pid)["foto"] == h
    assert hashlib.sha256(api.descargar_foto(h)).hexdigest() == h
    sin_token = caja1._c.get(f"/api/fotos/{h}")
    assert sin_token.status_code == 401
    api.quitar_foto(pid)
    assert ps.get_product(pid)["foto"] is None


def test_api_rechaza_imagen_invalida_con_mensaje(caja1):
    pid = ps.create_product("Rubia", 1500)
    api = ApiClient("http://caja1:8780", caja1, TOKEN)
    with pytest.raises(ApiError) as exc:
        api.set_foto(pid, b"texto")
    assert exc.value.status == 400 and "no se puede usar" in str(exc.value)
    r = caja1._c.post(f"/api/products/{pid}/foto", json={"data": "%%% no base64"}, headers=_h())
    assert r.status_code == 400
    with pytest.raises(ApiError) as exc:
        api.set_foto(999, _img())
    assert exc.value.status == 404


def test_api_cajero_y_solo_lectura_reciben_403(caja1):
    pid = ps.create_product("Rubia", 1500)
    api = ApiClient("http://caja1:8780", caja1, TOKEN)
    licencia.set_modo(licencia.SOLO_LECTURA)
    with pytest.raises(ApiError) as exc:
        api.set_foto(pid, _img())
    assert exc.value.status == 403
    licencia.set_modo("normal")
    _cajero()
    for llamada in (lambda: api.set_foto(pid, _img()), lambda: api.quitar_foto(pid)):
        with pytest.raises(ApiError) as exc:
            llamada()
        assert exc.value.status == 403
    assert _archivos() == []


@pytest.mark.parametrize("ruta", ["/api/fotos/..%2Fcerveceria.db", "/api/fotos/../test.db",
                                  "/api/fotos/" + "0" * 63, "/api/fotos/" + "f" * 64])
def test_api_no_sale_de_la_carpeta_de_fotos(caja1, ruta):
    r = caja1._c.get(ruta, headers=_h())
    assert r.status_code == 404
    assert b"SQLite" not in r.data


def test_api_subida_demasiado_grande(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(tmp_path / "config.json"))
    core_config.save_config(dict(core_config.DEFAULT_CONFIG, api_token=TOKEN))
    monkeypatch.setattr(api_server, "MAX_BODY_FOTO", 2000)
    c = api_server.create_app().test_client()
    pid = ps.create_product("Rubia", 1500)
    r = c.post(f"/api/products/{pid}/foto", json={"data": "A" * 5000}, headers=_h())
    assert r.status_code == 413 and "pesa más" in r.get_json()["error"]
    assert ps.get_product(pid)["foto"] is None and _archivos() == []


# ---------- Caja cliente: cache ----------
def test_cliente_cachea_y_no_vuelve_a_bajar(remota, caja1):
    pid = ps.create_product("Rubia", 1500)
    h = fotos.set_foto(pid, _img())
    assert remota.foto(h) == fotos.leer(h)
    bajadas = [c for c in caja1.calls if c[1].startswith("/api/fotos/")]
    assert len(bajadas) == 1
    assert os.path.isfile(os.path.join(backend_mod.carpeta_cache_fotos(), h + ".jpg"))
    caja1.alive = False  # ya esta en cache: no necesita red
    assert remota.foto(h) == fotos.leer(h)
    assert len([c for c in caja1.calls if c[1].startswith("/api/fotos/")]) == 1


def test_cliente_sin_red_o_sin_archivo_queda_sin_foto(remota, caja1):
    pid = ps.create_product("Rubia", 1500)
    h = fotos.set_foto(pid, _img())
    os.remove(fotos.ruta(h))  # la Caja 1 perdio el archivo
    assert remota.foto(h) is None
    assert remota.foto(h) is None
    assert len([c for c in caja1.calls if c[1].startswith("/api/fotos/")]) == 1  # no insiste
    caja1.alive = False
    assert remota.foto("b" * 64) is None
    assert remota.foto("../x") is None


def test_cliente_admin_sube_la_foto_a_la_caja_1(remota):
    pid = ps.create_product("Rubia", 1500)
    h = remota.set_foto(pid, _img())
    assert fotos.ruta(h) is not None  # quedo en la Caja 1, no solo en la caja cliente
    assert ps.get_product(pid)["foto"] == h


def test_paridad_local_y_remota(remota):
    pid = ps.create_product("Rubia", 1500)
    ps.create_product("Negra", 1800)
    h = LocalBackend().set_foto(pid, _img())
    assert remota.list_products("") == LocalBackend().list_products("")
    assert remota.get_product(pid) == LocalBackend().get_product(pid)
    assert remota.foto(h) == LocalBackend().foto(h)
    remota.quitar_foto(pid)
    assert LocalBackend().get_product(pid)["foto"] is None


# ---------- Respaldo ----------
def test_respaldo_incluye_fotos_sin_recopiar(temp_db, monkeypatch):
    pid = ps.create_product("Rubia", 1500)
    h = fotos.set_foto(pid, _img())
    db_manager.backup_diario_if_needed()
    destino = os.path.join(os.path.dirname(db_manager.DB_PATH), "respaldos", "fotos", h + ".jpg")
    assert open(destino, "rb").read() == fotos.leer(h)
    copias = []
    real = db_manager.shutil.copyfile
    monkeypatch.setattr(db_manager.shutil, "copyfile", lambda a, b: copias.append(a) or real(a, b))
    h2 = fotos.set_foto(ps.create_product("Negra", 1800), _img(color=(0, 0, 0)))
    db_manager.backup_diario_if_needed()
    assert [os.path.basename(c) for c in copias] == [h2 + ".jpg"]  # la ya respaldada no se copia


# ---------- CSV ----------
def test_csv_no_exporta_rutas_y_uno_antiguo_no_borra_la_foto(temp_db, tmp_path):
    pid = ps.create_product("Rubia", 1500, barcode="7801")
    h = fotos.set_foto(pid, _img())
    out = tmp_path / "p.csv"
    pbs.export_products_csv(str(out))
    texto = out.read_text(encoding="utf-8-sig")
    assert h not in texto and "fotos" not in texto.lower() and ":\\" not in texto
    pbs.import_products_csv(str(out))
    viejo = tmp_path / "viejo.csv"
    viejo.write_text("Nombre;PrecioVenta;PrecioCompra\nRubia;1700;900\n", encoding="utf-8")
    pbs.import_products_csv(str(viejo))
    p = ps.get_product(pid)
    assert p["sale_price"] == 1700 and p["foto"] == h


# ---------- UI ----------
def _grid(page):
    search_col = page.controls[0].controls[2].controls[1].content.controls[0].controls[0].content
    return search_col.controls[0].controls[0], search_col.controls[1].content.controls[3]


def _imagenes(control):
    """Todos los ft.Image dentro de un control."""
    out, pend = [], [control]
    while pend:
        c = pend.pop()
        if isinstance(c, ft.Image):
            out.append(c)
        for attr in ("content", "controls"):
            v = getattr(c, attr, None)
            if isinstance(v, list):
                pend.extend(v)
            elif isinstance(v, ft.Control):
                pend.append(v)
    return out


def test_tarjetas_con_y_sin_foto(temp_db):
    con = ps.create_product("Cerveza Con", 1500)
    ps.create_product("Cerveza Sin", 1500)
    perdida = ps.create_product("Cerveza Perdida", 1500)
    fotos.set_foto(con, _img())
    hp = fotos.set_foto(perdida, _img(color=(1, 1, 1)))
    os.remove(fotos.ruta(hp))  # archivo borrado a mano: sin foto, sin error
    page = FakePage()
    pos_main.main(page)
    search, grid = _grid(page)
    search.value = "cerveza"
    search.on_change(None)
    por_nombre = {c.content.controls[-2].controls[0].value: c for c in grid.controls}
    con_img = _imagenes(por_nombre["Cerveza Con"])
    assert len(con_img) == 1 and isinstance(con_img[0].src, bytes) and con_img[0].src
    assert con_img[0].error_content is not None  # nunca el error rojo
    assert _imagenes(por_nombre["Cerveza Sin"]) == [] and _imagenes(por_nombre["Cerveza Perdida"]) == []
    # foto chica a la izquierda; nombre y precio siguen visibles en la fila
    assert [type(c) for c in por_nombre["Cerveza Con"].content.controls][0] is ft.Image
    assert por_nombre["Cerveza Con"].content.controls[1].controls[0].value == "Cerveza Con"
    assert isinstance(grid, ft.ListView)


def test_sin_fotos_la_tarjeta_queda_como_antes(temp_db):
    ps.create_product("Cerveza Sin", 1500)
    page = FakePage()
    pos_main.main(page)
    search, grid = _grid(page)
    search.value = "cerveza"
    search.on_change(None)
    assert isinstance(grid, ft.ListView)
    assert len(grid.controls[0].content.controls) == 2  # textos + precio, sin foto


def test_mantener_apretado_solo_para_admin(temp_db):
    ps.create_product("Cerveza", 1500)
    page = FakePage()
    pos_main.main(page)
    search, grid = _grid(page)
    search.value = "cerveza"
    search.on_change(None)
    assert grid.controls[0].on_long_press is not None
    _cajero()
    search.on_change(None)
    assert grid.controls[0].on_long_press is None


def _celda_foto(view, nombre):
    row = next(r for r in view.table.rows if r.cells[0].content.value == nombre)
    return row.cells[9].content


def _foto_dialog(page):
    return [c for c in page.overlay if isinstance(c, ft.AlertDialog) and c.open][-1]


def test_productos_admin_elige_cambia_y_quita(temp_db, monkeypatch, tmp_path):
    pid = ps.create_product("Rubia", 1500)
    archivo = tmp_path / "foto.webp"
    archivo.write_bytes(_img(fmt="WEBP"))

    async def fake_pick(self, **kw):
        assert set(kw["allowed_extensions"]) >= {"jpg", "png", "webp"}
        return [types.SimpleNamespace(path=str(archivo), name="foto.webp")]

    monkeypatch.setattr(ft.FilePicker, "pick_files", fake_pick)
    page = FakePage()
    view = ProductosView(page)
    view.load_data()
    boton = _celda_foto(view, "Rubia")
    assert boton.content == "Agregar foto" and boton.height >= 48
    asyncio.run(boton.on_click(None))
    dlg = _foto_dialog(page)
    elegir, quitar = dlg.actions[0], dlg.actions[1]
    assert elegir.height >= 48 and quitar.height >= 48
    asyncio.run(elegir.on_click(None))
    h = ps.get_product(pid)["foto"]
    assert fotos.es_hash(h)
    assert archivo.as_posix() not in str(ps.get_product(pid))  # se guarda el hash, no la ruta
    assert isinstance(_celda_foto(view, "Rubia").content, ft.Image)
    quitar.on_click(None)
    assert ps.get_product(pid)["foto"] is None
    assert _celda_foto(view, "Rubia").content == "Agregar foto"


def test_productos_imagen_mala_muestra_mensaje(temp_db, monkeypatch, tmp_path):
    pid = ps.create_product("Rubia", 1500)
    archivo = tmp_path / "mala.jpg"
    archivo.write_bytes(b"no es foto")

    async def fake_pick(self, **kw):
        return [types.SimpleNamespace(path=str(archivo), name="mala.jpg")]

    monkeypatch.setattr(ft.FilePicker, "pick_files", fake_pick)
    page = FakePage()
    view = ProductosView(page)
    view.load_data()
    asyncio.run(_celda_foto(view, "Rubia").on_click(None))
    dlg = _foto_dialog(page)
    asyncio.run(dlg.actions[0].on_click(None))
    assert "no se puede usar" in dlg.content.controls[2].value
    assert ps.get_product(pid)["foto"] is None


def test_productos_cajero_y_solo_lectura_solo_ven(temp_db):
    pid = ps.create_product("Rubia", 1500)
    ps.create_product("Negra", 1500)
    fotos.set_foto(pid, _img())
    page = FakePage()
    view = ProductosView(page)
    view.set_read_only(True)  # cajero o solo lectura: main() la deja asi
    view.load_data()
    celda = _celda_foto(view, "Rubia")
    assert isinstance(celda.content, ft.Image) and celda.on_click is None
    assert _imagenes(_celda_foto(view, "Negra")) == [] and not getattr(_celda_foto(view, "Negra"), "on_click", None)
