<p align="center">
  <img src="assets/icon_256.png" width="128" alt="Logo de Mi POS">
</p>

# Mi POS

Punto de venta (POS) de escritorio para negocios pequeños, con Python, Flet y SQLite. Nació para una cervecería artesanal y hoy sirve para cualquier negocio.

## Qué hace

- **Ventas:** tickets abiertos con varios ítems, búsqueda de productos y cobro. El stock se descuenta en la misma transacción que registra la venta.
- **Productos y categorías:** alta, edición y baja lógica (un producto con ventas no se borra, se desactiva). Los productos se organizan por categorías.
- **Reportes:** ventas por rango de fechas (ingresos, ganancia, tickets, ticket promedio).
- **Comprobante de venta:** PDF que se puede guardar o imprimir. Envío por correo, solo si se activa en la configuración. No hay boletas electrónicas automáticas.
- **Multi-caja:** la **Caja 1** guarda la base y sirve una API (Flask, puerto 8780). Las demás cajas se conectan a ella como clientes. Cada caja tiene su modo en `config.json` (`server`, `client` o `standalone`).
- **Inventario en el teléfono:** la Caja 1 sirve una página de inventario que se abre desde el teléfono con un enlace (también como código QR), protegida con una clave.
- **Respaldo automático:** al arrancar, si la base ya existe, se copia a `~/MiPOS/respaldos/cerveceria-AAAA-MM-DD.db` (una vez al día; se conservan los 14 más recientes). Si el respaldo falla, la app arranca igual.
- **Configuración segura:** `config.json` se escribe de forma atómica. Si está corrupto, se guarda como `config.json.corrupt-<fecha>` y se usan los valores por defecto.

Los datos viven en `~/MiPOS/` (`cerveceria.db`, `config.json`).

## Estructura

```
flet_app/   app actual (Flet): interfaz, API de la Caja 1, multi-caja, boletas
core/       lógica de negocio y acceso a datos (SQLite, migraciones idempotentes)
ui/, main.py   versión antigua en Qt (PySide6); queda como legado, no es la app actual
tests/      suite de pytest
```

## Ejecutar

Requiere Python 3.12 (`pywin32==308` no tiene ruedas para versiones más nuevas).

```bash
python -m venv venv
venv\Scripts\activate
pip install -r flet_app/requirements.txt qrcode==7.4.2 pytest==9.1.1
python flet_entry.py
```

Empaquetado para Windows: `flet build windows` (usa `flet_entry.py`).

## Tests

```bash
python -m pytest -W error
```

Ejecutar dentro del entorno virtual del proyecto (Python 3.12). Los tests usan una base temporal y un directorio de usuario falso: nunca tocan `~/MiPOS`.

## Autora

**Sofía Menzel** - Ingeniera en Ejecución Informática (PUCV, 2025)
[LinkedIn](https://www.linkedin.com/in/sofia-menzel-madrid/) · [Portafolio](https://portafolio-web-theta-coral.vercel.app) · [GitHub](https://github.com/Soofiaa)
