<p align="center">
  <img src="assets/icon_256.png" width="128" alt="Logo de Mi POS">
</p>

# Mi POS

Punto de venta (POS) genérico de escritorio para locales en Chile, desarrollado con Python, Flet y SQLite. Soporta multi-caja por red local.

## Qué hace

- **Ventas y tickets:** tickets abiertos, búsqueda de productos por nombre o código de barras, escaneo directo y pago mixto (efectivo + tarjeta) o único (efectivo, tarjeta, transferencia, fiado). El stock se descuenta al cobrar.
- **Productos y categorías:** alta, edición, código de barras único entre activos y baja lógica. Importación y exportación por CSV con compatibilidad para respaldos antiguos.
- **Fiados:** registro de clientes de fiado, ventas fiadas, abonos con detalle de medio (efectivo o tarjeta) y consulta de saldos.
- **Cierre de caja por turno:** apertura con fondo inicial y cierre de turno mediante conteo ciego, separando efectivo y tarjeta.
- **Usuarios y roles:** control de acceso con roles de administrador y cajero, autenticación por PIN e historial de operaciones.
- **Licencia:** verificación offline de licencia firmada con Ed25519 y control de reloj atrasado.
- **Boleta electrónica:** emisión de boletas (y notas de crédito) electrónicas mediante integración con OpenFactura.
- **Reportes:** resumen de ingresos, ganancia, margen, ventas por rango y productos más vendidos, desglosados por medio de pago, y horas punta y días más fuertes.
- **Inventario en el teléfono:** visualización del inventario desde el celular mediante un código QR servido por la Caja 1.
- **Respaldo automático:** respaldo diario de la base de datos en `~/MiPOS/respaldos/` con retención de los 14 más recientes.
- **Fotos de productos (opcional):** solo el admin las pone o quita. Se guardan en `~/MiPOS/fotos/<hash>.jpg` (máx. 800 px), y la base guarda solo el hash en `products.foto`. El respaldo automático las copia a `~/MiPOS/respaldos/fotos/<hash>.jpg` sin repetir las ya copiadas y sin podarlas. Al restaurar un respaldo desde la app se agregan las fotos que falten.
- **Restaurar un respaldo (Fase AO):** Configuración → Respaldos, solo admin y solo en la Caja 1, con todos los turnos cerrados y fuera de solo lectura. El archivo se valida (SQLite, `integrity_check`, tablas, versión del esquema en `PRAGMA user_version`) y se migra sobre una copia. Antes se guarda `respaldos/pre-restauracion-<fecha>.db` tal cual, y el reemplazo es una sola transacción: si se corta, queda la base anterior. Después la app queda en solo lectura hasta reiniciar, y cada restauración se anota en `~/MiPOS/restauraciones.log`. Ver `core/respaldo_service.py`. Las cajas cliente guardan una copia en `~/MiPOS/fotos_cache/`. El CSV de productos no lleva fotos.

Los datos del usuario viven en `~/MiPOS/` (`cerveceria.db`, `config.json`, `licencia.json`).

## Estructura

```
flet_app/   app actual (Flet): interfaz, API de la Caja 1, multi-caja
core/       lógica de negocio y acceso a datos (SQLite, migraciones idempotentes)
tests/      suite completa de pytest (ver [docs/TESTS.md](docs/TESTS.md))
```

## Ejecutar

Requiere Python 3.12.

```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python flet_entry.py
```

## Instalador Windows

Requisitos: el venv `%USERPROFILE%\flet-venv-pos` (Python 3.12 con `flet_app/requirements.txt` y `flet-cli`), Flutter para `flet build`, e [Inno Setup 6](https://jrsoftware.org/isdl.php).

```powershell
pwsh -File scripts\build_windows.ps1
```

El script borra `build\`, ejecuta `flet build windows` con `PYTHONUTF8=1` y `--no-rich-output`, revisa el paquete y compila `installer\MiPOS.iss`. La revisión confirma que están las dependencias nativas y que no hay bases, configuraciones, licencias, tokens, respaldos ni archivos de desarrollo. La versión se toma solo de `[project].version` en `pyproject.toml`. La salida queda en `dist\MiPOS-Setup-<versión>.exe` y `.sha256`.

- Se instala para el usuario, sin pedir administrador, en `%LOCALAPPDATA%\Programs\Mi POS`. Crea un acceso en el menú Inicio; el del escritorio es opcional.
- Instalar, actualizar y desinstalar **nunca** tocan `~/MiPOS`. Si Mi POS está abierto, el instalador y el desinstalador se detienen y piden cerrarlo.
- **Sin firma digital:** Windows SmartScreen puede mostrar "Windows protegió su PC". Para seguir, haz clic en "Más información" y luego en "Ejecutar de todas formas". Revisa antes que el SHA256 coincida con el del archivo `.sha256`.
- **Caja 1 en red:** el instalador no abre puertos ni crea reglas de firewall. La primera vez que la Caja 1 abre su API (puerto 8780), Windows pregunta si se permite el acceso. Marca solo **Redes privadas** y confirma que la red del local esté como "Privada" en Configuración > Red e Internet.
- Prueba aislada (con otro perfil temporal, sin tocar `~/MiPOS`): `pwsh -File scripts\probar_instalador.ps1 -Setup dist\MiPOS-Setup-<versión>.exe [-SetupNuevo <otra versión>]`.

## Tests

```bash
python -m pytest -q "@tests/excluidas_qt.txt"
```

Los tests se ejecutan con bases temporales aisladas sin tocar `~/MiPOS`. Cuántas pruebas hay y qué revisa cada archivo está en [docs/TESTS.md](docs/TESTS.md) (para regenerarlo, ejecuta `python scripts/gen_tests_doc.py`).

## Autora

**Sofía Menzel** - Ingeniera en Ejecución Informática (PUCV, 2025)  
[LinkedIn](https://www.linkedin.com/in/sofia-menzel-madrid/) · [Portafolio](https://portafolio-web-theta-coral.vercel.app) · [GitHub](https://github.com/Soofiaa)

## Licencia

Mi POS es software propietario de Sofia Menzel: todos los derechos reservados. Su uso solo está permitido con autorización de la autora o bajo una licencia comercial otorgada por ella; sin permiso no se puede copiar, distribuir ni modificar. Ver [LICENSE](LICENSE). Las versiones anteriores publicadas bajo AGPL-3.0 conservan esa licencia para quienes las recibieron.
