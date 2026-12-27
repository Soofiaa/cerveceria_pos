# Publicar Mi POS con seguridad

Escrito el 25-12-2026, con la versión 0.2.18. **Proteger `main` y hacer privado el repositorio no están hechos**: son
decisiones de Sofia. Aquí queda qué cambia con cada una y en qué orden hacerlas para que el local no se quede sin
instalador.

## Cómo se publica hoy

1. Los cambios llegan a `main` con un pull request.
2. En cada pull request y en cada cambio de `main` corre **Pruebas** (`.github/workflows/pruebas.yml`), en Linux y en
   Windows.
3. A mano, en *Actions › Instalador Windows*, se construye el instalador y se publica como `vX.Y.Z`.
4. El local lo descarga sin cuenta de GitHub, porque el repositorio es público. Cada caja pregunta solo al abrir
   si hay uno más nuevo; si en ese momento no hay internet, vuelve a preguntar recién en la próxima apertura.
   «Ahora no» esconde el aviso mientras el programa siga abierto, aunque cambie el día. Desde la 0.2.25, un
   administrador toca «Actualizar ahora» en la franja del POS: Mi POS descarga el instalador, verifica su
   huella SHA256 contra la publicada en la release, pide confirmación, se cierra, instala en silencio con un
   ayudante fuera de la carpeta del programa (con
   respaldo del programa y de los datos, y vuelta a la versión anterior si algo falla) y reabre actualizado.
   Una caja adicional solo se actualiza si la Caja 1 ya tiene esa versión. Nada se descarga ni se instala sin
   clic y confirmación. El instalador sigue sin firma digital: Windows puede mostrar SmartScreen.

La versión se cambia en dos lugares, `pyproject.toml` y `core/version.py`; una prueba falla si no coinciden.

**Lo que las pruebas no cubren:** `tests/excluidas_qt.txt` lista, una por línea, las que no corren porque exigen la
pantalla Qt: 3 archivos (14 pruebas) y 7 pruebas sueltas. Tampoco se prueban la impresora, el lector ni la balanza.

## Decisión 1: proteger `main`

**Para qué:** que nadie, ni por error, suba algo a `main` sin pull request o con las pruebas en rojo.
**Hoy:** nada lo impide; una prueba en rojo se ve, pero igual se puede fusionar.

En GitHub: *Settings › Rules › Rulesets › New branch ruleset*, activo, sobre la rama por defecto, con:

- *Require a pull request before merging*. Si no siempre hay otra persona para aprobar, dejar 0 aprobaciones: GitHub no
  deja aprobar el pull request propio y quedarían trancadas.
- *Require status checks to pass*: **Pruebas (Linux)** y **Pruebas (Windows)**. Aparecen después de haber corrido una vez.
- *Block force pushes* y *Restrict deletions*.

No afecta al local ni a la descarga. Con el repositorio **público** es gratis. Con uno **privado**, GitHub lo ofrece
desde el plan Pro: si se hace privado con el plan gratis, la protección deja de estar disponible.

Aparte: el flujo *Instalador Windows* se puede correr aunque las pruebas estén en rojo. Mientras no se cambie, mirar que
estén en verde antes de publicar.

## Decisión 2: repositorio privado

**Qué se gana:** el código deja de estar a la vista. **Qué no se gana:** lo que alguien ya copió sigue copiado, y un
instalador se puede desarmar igual. Las claves privadas no están en el repositorio, ni deben estarlo nunca.

**Qué se rompe el mismo día si no se prepara antes:**

| Qué | Por qué |
| --- | --- |
| El local no puede descargar el instalador | Las descargas de un repositorio privado piden una cuenta con acceso |
| Ninguna caja se entera de versiones nuevas | La consulta sin cuenta responde 404; Mi POS lo trata como «sin internet» y no avisa nada |
| Los enlaces de descarga ya enviados | Dan 404 |

Vender, cobrar, respaldar y la licencia **no** dependen de GitHub: siguen igual.

### Cómo seguiría descargando el local

**Recomendado: un segundo repositorio público solo para instaladores**, por ejemplo `mi-pos-descargas`, sin código. El
local descarga como hoy, sin cuenta.

Otras opciones, menos convenientes: mandar el instalador por Drive o correo (se pierde el aviso de versión nueva, y hay que
cuidar que llegue el archivo correcto) o darle al local una cuenta de GitHub con acceso (vería todo el código). **Nunca**
poner una clave de GitHub dentro de Mi POS para que descargue: cualquiera con el instalador podría sacarla y entrar al
repositorio privado.

### Orden para no dejar cajas aisladas

Cada caja instalada pregunta siempre a la dirección con que se construyó. Si se hace privado antes de actualizarlas, no
se enteran de nada y hay que ir una por una. Por eso el orden importa:

1. Crear el repositorio público de descargas, con un README corto y sin código.
2. En este repositorio, cambiar `DESCARGAS` en `core/version.py` por el nuevo.
3. En `.github/workflows/instalador-windows.yml`, publicar allá: en el paso de `softprops/action-gh-release`, agregar
   `repository:` con el nuevo y `token:` con un secreto. El permiso que el flujo trae solo sirve para su propio
   repositorio, así que hace falta un token *fine-grained* con acceso **solo** al de descargas y permiso *Contents: Read
   and write*. Lo crea Sofia y lo guarda en *Settings › Secrets and variables › Actions*; no se manda por chat. Vence:
   anotar la fecha.
4. Publicar esa versión **en los dos repositorios**: las cajas de hoy miran el antiguo.
5. Instalarla en todas las cajas. Se comprueba tocando «Mi POS» y su número.
6. Publicar una versión más, solo en el nuevo, y ver que las cajas avisan.
7. Recién ahí: *Settings › General › Danger Zone › Change repository visibility › Private*.
8. Probar la descarga desde un navegador sin sesión de GitHub.

### Costos y límites del plan gratis con repositorio privado

- **Pruebas e instalador:** en un repositorio público no se cobran. En uno privado gastan el saldo mensual incluido (USD 12
  en el plan gratis, USD 18 en Pro), y Windows cuesta más que Linux (USD 0,010 contra 0,006 por minuto). Si se acaba,
  dejan de correr hasta el mes siguiente o hasta poner un medio de pago. Para gastar menos: Linux en cada pull request y
  Windows solo en `main`.
- **Protección de `main`:** pide el plan Pro.

Volver a público se puede, pero deja a la vista también todo lo escrito mientras fue privado.

Montos y planes según la documentación de GitHub al 25-12-2026
(<https://docs.github.com/billing>, <https://docs.github.com/repositories>): revisar antes de decidir.
