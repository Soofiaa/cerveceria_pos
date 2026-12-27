"""Mi POS - Actualizacion de un clic (0.2.25): descargar, verificar, instalar y reabrir.

Nada se descarga ni se instala sin que una persona administradora lo pida y lo confirme.
La descarga va a ~/MiPOS/actualizaciones como archivo .part y solo pasa a .exe cuando el
tamano y la huella SHA256 calzan con lo publicado; un parcial nunca se ejecuta. Si el
instalador ya verificado sigue ahi, reintentar no lo baja de nuevo.

La instalacion la hace un ayudante PowerShell que vive fuera de la carpeta del programa
(el instalador se niega si MiPOS.exe esta abierto): espera que Mi POS cierre, respalda la
carpeta del programa y los datos/configuracion/licencia, corre Inno en silencio, verifica
el resultado y reabre Mi POS. Si algo falla, restaura el programa anterior y lo reabre;
los datos del negocio nunca se tocan fuera de la copia de respaldo.

El instalador sigue sin firma digital: Windows puede mostrar SmartScreen al ejecutarlo.
"""
import errno
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, time, timedelta
from urllib.parse import urlparse

import requests

from core import config as core_config, registro_errores, version

_ESPERA_DESCARGA = (10, 60)  # segundos: conectar, leer entre pedazos
_PEDAZO = 256 * 1024
_HOSTS_DESCARGA = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")


class ErrorActualizacion(Exception):
    """Fallo explicado en simple para mostrar en la franja. Nunca trae datos del local."""


def carpeta():
    """~/MiPOS/actualizaciones: instalador descargado, ayudante, planes y respaldos."""
    return os.path.join(os.path.dirname(core_config.CONFIG_PATH), "actualizaciones")


# ---------- «Ahora no» guardado hasta el dia siguiente, por version ----------
def _ruta_avisos():
    return os.path.join(os.path.dirname(core_config.CONFIG_PATH), "actualizacion.json")


def _leer_avisos():
    try:
        with open(_ruta_avisos(), encoding="utf-8") as f:
            datos = json.load(f)
        return datos if isinstance(datos, dict) else {}
    except (OSError, ValueError):
        return {}


def posponer(v, ahora=None):
    """Guarda «Ahora no» de esta version hasta el dia siguiente. Devuelve hasta cuando.

    En la apertura en curso lo esconde version_auto aunque cambie el dia; esta fecha se
    evalua recien al reabrir el programa.
    """
    ahora = ahora or datetime.now()
    hasta = datetime.combine(ahora.date() + timedelta(days=1), time.min)
    datos = _leer_avisos()
    datos[v] = hasta.isoformat()
    try:
        os.makedirs(os.path.dirname(_ruta_avisos()), exist_ok=True)
        tmp = _ruta_avisos() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(datos, f)
        os.replace(tmp, _ruta_avisos())
    except OSError as exc:
        registro_errores.registrar("Posponer el aviso de version", exc)
    return hasta


def pospuesta(v, ahora=None):
    ahora = ahora or datetime.now()
    try:
        return datetime.fromisoformat(_leer_avisos().get(v, "")) > ahora
    except ValueError:
        return False


# ---------- descarga verificada ----------
def _huella_archivo(ruta):
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for pedazo in iter(lambda: f.read(_PEDAZO), b""):
            h.update(pedazo)
    return h.hexdigest()


def verificar_archivo(ruta, rel):
    """True si el archivo es exactamente el instalador publicado (tamano y huella)."""
    try:
        return os.path.getsize(ruta) == rel["tamano"] and _huella_archivo(ruta) == rel["sha256"]
    except OSError:
        return False


def _host_ok(url):
    p = urlparse(url or "")
    return p.scheme == "https" and (p.hostname or "") in _HOSTS_DESCARGA


def descargar(rel, progreso=None, get=None, carpeta=None):
    """Descarga el instalador verificado y devuelve su ruta. ErrorActualizacion en simple si no se pudo.

    progreso(hecho, total) se llama a medida que baja. Un archivo ya verificado se reusa sin bajarlo.
    """
    destino_dir = carpeta or globals()["carpeta"]()
    destino = os.path.join(destino_dir, rel["archivo"])
    if verificar_archivo(destino, rel):
        if progreso:
            progreso(rel["tamano"], rel["tamano"])
        return destino
    parcial = destino + ".part"
    try:
        os.makedirs(destino_dir, exist_ok=True)
        r = (get or requests.get)(rel["url"], stream=True, timeout=_ESPERA_DESCARGA,
                                  headers={"User-Agent": "MiPOS"})
        try:
            if r.status_code != 200 or not _host_ok(getattr(r, "url", rel["url"])):
                raise ErrorActualizacion("No se pudo descargar la actualización. Revisa la conexión e inténtalo de nuevo.")
            hecho = 0
            with open(parcial, "wb") as f:
                for pedazo in r.iter_content(chunk_size=_PEDAZO):
                    if not pedazo:
                        continue
                    hecho += len(pedazo)
                    if hecho > rel["tamano"]:
                        raise ErrorActualizacion("La descarga no calza con lo publicado y se descartó. "
                                                 "No se instaló nada.")
                    f.write(pedazo)
                    if progreso:
                        progreso(hecho, rel["tamano"])
        finally:
            cerrar = getattr(r, "close", None)
            if cerrar:
                cerrar()
    except ErrorActualizacion:
        _borrar(parcial)
        raise
    except requests.RequestException as exc:
        _borrar(parcial)
        registro_errores.registrar("Descargar la actualizacion", exc)
        raise ErrorActualizacion("Se interrumpió la descarga por la conexión. Puedes seguir vendiendo "
                                 "e intentarlo de nuevo.") from exc
    except OSError as exc:
        _borrar(parcial)
        registro_errores.registrar("Guardar la actualizacion", exc)
        if exc.errno == errno.ENOSPC:
            raise ErrorActualizacion("No queda espacio en el disco para descargar la actualización. "
                                     "Libera espacio e inténtalo de nuevo.") from exc
        raise ErrorActualizacion("No se pudo guardar la descarga en este computador. "
                                 "Inténtalo de nuevo o pide ayuda a soporte.") from exc
    if not verificar_archivo(parcial, rel):
        _borrar(parcial)
        _borrar(destino)
        registro_errores.registrar("Verificar la actualizacion", detalle="huella distinta")
        raise ErrorActualizacion("La descarga no calza con la huella publicada y se descartó. "
                                 "No se instaló nada; inténtalo de nuevo.")
    os.replace(parcial, destino)
    return destino


def _borrar(ruta):
    try:
        os.remove(ruta)
    except OSError:
        pass


# ---------- orden entre cajas: la Caja 1 primero ----------
def orden_ok(es_remota, version_caja1, destino):
    """(puede, mensaje). Una adicional solo se actualiza si la Caja 1 ya tiene esa version o una mayor."""
    if not es_remota:
        return True, ""
    n = version.numero(version_caja1)
    if n is not None and n >= version.numero(destino):
        return True, ""
    if n is None:
        return False, ("Todavía no: primero hay que actualizar la Caja 1 y después esta caja. "
                       "Cuando la Caja 1 esté lista, toca «Actualizar ahora» de nuevo.")
    return False, (f"Todavía no: la Caja 1 tiene la {version_caja1} y primero se actualiza ella. "
                   "Cuando esté lista, toca «Actualizar ahora» de nuevo en esta caja.")


def revisar_orden(backend, destino):
    """Como orden_ok, preguntando a la Caja 1 de verdad: sin conexion no se confia en la copia local."""
    if not getattr(backend, "is_remote", False):
        return True, ""
    if getattr(backend, "sin_caja1", False):
        return False, ("No se pudo verificar la Caja 1 porque no hay conexión con ella. "
                       "Primero se actualiza la Caja 1 y después esta caja.")
    try:
        cfg = backend.config()
    except Exception as exc:  # noqa: BLE001 - sin verificar no se instala, y se explica en simple
        registro_errores.registrar("Verificar la Caja 1 para actualizar", exc)
        return False, ("No se pudo verificar la versión de la Caja 1. Revisa que esté encendida "
                       "y en la misma red, e inténtalo de nuevo.")
    return orden_ok(True, (cfg or {}).get("version"), destino)


# ---------- ayudante de instalacion ----------
def programa_instalado(ejecutable=None):
    """Carpeta del programa si esta copia es la instalada (MiPOS.exe), o None en desarrollo."""
    ruta = ejecutable if ejecutable is not None else sys.executable
    if ruta and os.path.basename(ruta.replace("\\", "/")).lower() == "mipos.exe":
        return os.path.dirname(ruta.replace("\\", "/")) or ruta
    return None


_SCRIPT_AYUDANTE = r"""# Ayudante de actualizacion de Mi POS (0.2.25). Vive fuera de la carpeta del programa.
# Espera que Mi POS cierre, respalda programa y datos, instala en silencio, verifica y reabre.
# Si algo falla, restaura el programa anterior y lo reabre. Nunca toca los datos del negocio.
param([Parameter(Mandatory=$true)][string]$Plan)
$ErrorActionPreference = "Stop"
$plan = Get-Content -LiteralPath $Plan -Raw -Encoding UTF8 | ConvertFrom-Json

function Anotar($texto) {
    try { Add-Content -LiteralPath $plan.registro -Encoding UTF8 -Value ("{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $texto) } catch {}
}
function Resultado($ok, $etapa, $mensaje) {
    $datos = @{ ok = $ok; etapa = $etapa; mensaje = $mensaje; version = $plan.version; visto = $false } | ConvertTo-Json
    Set-Content -LiteralPath $plan.resultado -Encoding UTF8 -Value $datos
    Anotar $mensaje
}
function AbrirMiPos() {
    $exe = Join-Path $plan.programa "MiPOS.exe"
    if (Test-Path -LiteralPath $exe) { Start-Process -FilePath $exe -WorkingDirectory $plan.programa; return $true }
    return $false
}
function Restaurar() {
    # Vuelve el programa anterior tal cual estaba. Los datos no se tocan.
    $anterior = Join-Path $plan.respaldo "programa"
    if (-not (Test-Path -LiteralPath (Join-Path $anterior "MiPOS.exe"))) { return $false }
    $fallido = Join-Path $plan.respaldo "programa-fallido"
    if (Test-Path -LiteralPath $fallido) { Remove-Item -LiteralPath $fallido -Recurse -Force }
    if (Test-Path -LiteralPath $plan.programa) { Move-Item -LiteralPath $plan.programa -Destination $fallido }
    Move-Item -LiteralPath $anterior -Destination $plan.programa
    return $true
}

try {
    # 1. Esperar que Mi POS cierre (el instalador se niega si sigue abierto).
    $limite = (Get-Date).AddSeconds(180)
    while ((Get-Date) -lt $limite) {
        $abierto = Get-Process -Id $plan.pid -ErrorAction SilentlyContinue
        $otros = Get-Process -Name "MiPOS" -ErrorAction SilentlyContinue
        if (-not $abierto -and -not $otros) { break }
        Start-Sleep -Milliseconds 500
    }
    if (Get-Process -Name "MiPOS" -ErrorAction SilentlyContinue) {
        Resultado $false "espera" "Mi POS no se cerro y no se actualizo nada. Cierralo e intentalo de nuevo."
        exit 1
    }

    # 2. Respaldo del programa y de datos/configuracion/licencia, fuera de la carpeta del programa.
    New-Item -ItemType Directory -Force -Path $plan.respaldo | Out-Null
    Copy-Item -LiteralPath $plan.programa -Destination (Join-Path $plan.respaldo "programa") -Recurse -Force
    $datosRespaldo = Join-Path $plan.respaldo "datos"
    New-Item -ItemType Directory -Force -Path $datosRespaldo | Out-Null
    foreach ($nombre in @("cerveceria.db", "cerveceria.db-wal", "cerveceria.db-shm", "config.json", "licencia.json")) {
        $origen = Join-Path $plan.datos $nombre
        if (Test-Path -LiteralPath $origen) { Copy-Item -LiteralPath $origen -Destination $datosRespaldo -Force }
    }
    Anotar "Respaldo listo en $($plan.respaldo)"

    # 3. Instalar en silencio y verificar el resultado.
    $log = Join-Path $plan.respaldo "instalador.log"
    $proceso = Start-Process -FilePath $plan.instalador -Wait -PassThru -ArgumentList @(
        "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=`"$log`"")
    if ($proceso.ExitCode -ne 0 -or -not (Test-Path -LiteralPath (Join-Path $plan.programa "MiPOS.exe"))) {
        throw "El instalador termino con codigo $($proceso.ExitCode)"
    }

    # 4. Reabrir actualizado.
    if (-not (AbrirMiPos)) { throw "No se encontro MiPOS.exe despues de instalar" }
    Resultado $true "listo" "Mi POS se actualizo a la $($plan.version) y volvio a abrir."
    exit 0
} catch {
    Anotar ("Fallo: " + $_.Exception.Message)
    $restaurado = $false
    try { $restaurado = Restaurar } catch { Anotar ("No se pudo restaurar: " + $_.Exception.Message) }
    $reabrio = $false
    try { $reabrio = AbrirMiPos } catch {}
    if ($restaurado -and $reabrio) {
        Resultado $false "restaurado" "La actualizacion no resulto y volvio la version anterior. Tus datos estan intactos; intentalo de nuevo o pide ayuda a soporte."
    } elseif ($reabrio) {
        Resultado $false "sin-restaurar" "La actualizacion no resulto. Mi POS volvio a abrir; si algo se ve raro, pide ayuda a soporte."
    } else {
        Resultado $false "sin-reabrir" "La actualizacion no resulto y Mi POS no volvio a abrir. Abrelo desde el menu Inicio; si no abre, pide ayuda a soporte."
        try {
            Add-Type -AssemblyName System.Windows.Forms
            [System.Windows.Forms.MessageBox]::Show("Mi POS no volvio a abrir despues de actualizar. Abrelo desde el menu Inicio; si no abre, pide ayuda a soporte.", "Mi POS") | Out-Null
        } catch {}
    }
    exit 1
}
"""


def preparar_ayudante(rel, instalador, programa, pid=None):
    """Escribe el ayudante y su plan fuera del programa. Devuelve (script, plan_ruta, plan)."""
    base = carpeta()
    sello = datetime.now().strftime("%Y%m%d-%H%M%S")
    respaldo = os.path.join(base, f"respaldo-{rel['version']}-{sello}")
    plan = {
        "version": rel["version"],
        "pid": int(pid or os.getpid()),
        "instalador": os.path.abspath(instalador),
        "programa": os.path.abspath(programa),
        "datos": os.path.dirname(core_config.CONFIG_PATH),
        "respaldo": respaldo,
        "resultado": os.path.join(base, "resultado.json"),
        "registro": os.path.join(base, "actualizacion.log"),
    }
    os.makedirs(base, exist_ok=True)
    script = os.path.join(base, "ayudante.ps1")
    with open(script, "w", encoding="utf-8-sig") as f:
        f.write(_SCRIPT_AYUDANTE)
    plan_ruta = os.path.join(base, f"plan-{rel['version']}-{sello}.json")
    with open(plan_ruta, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=2)
    return script, plan_ruta, plan


def lanzar_ayudante(script, plan_ruta, popen=None):
    """Parte el ayudante despegado de Mi POS, para que siga cuando el programa se cierre."""
    comando = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
               "-WindowStyle", "Hidden", "-File", script, plan_ruta]
    kwargs = {"close_fds": True}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    return (popen or subprocess.Popen)(comando, **kwargs)


def resultado_anterior():
    """Resultado de la ultima actualizacion si aun no se mostro, o None."""
    try:
        with open(os.path.join(carpeta(), "resultado.json"), encoding="utf-8") as f:
            datos = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(datos, dict) or datos.get("visto"):
        return None
    return datos


def marcar_resultado_visto():
    ruta = os.path.join(carpeta(), "resultado.json")
    try:
        with open(ruta, encoding="utf-8") as f:
            datos = json.load(f)
        datos["visto"] = True
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False)
    except (OSError, ValueError):
        pass


def _clave_instalador(nombre):
    m = re.fullmatch(r"MiPOS-Setup-(\d{1,4}\.\d{1,4}\.\d{1,4})\.exe", nombre)
    return version.numero(m.group(1)) if m else None


def _clave_respaldo(nombre):
    m = re.fullmatch(r"respaldo-(\d{1,4}\.\d{1,4}\.\d{1,4})-(\d{8}-\d{6})", nombre)
    if not m:
        return None
    # El ultimo respaldo es el mas reciente; la version desempata sellos iguales.
    return m.group(2), version.numero(m.group(1))


def limpiar_antiguos(conservar=None):
    """Deja el ultimo respaldo, el instalador mas nuevo y el que ya esta listo para instalar.

    El orden es por version parseada, no por nombre: 0.2.100 es mas nueva que 0.2.99 aunque
    alfabeticamente quede antes. `conservar` es la ruta del instalador verificado en espera.
    """
    base = carpeta()
    try:
        nombres = os.listdir(base)
    except OSError:
        return
    import shutil

    def borrar(nombre):
        ruta = os.path.join(base, nombre)
        try:
            shutil.rmtree(ruta) if os.path.isdir(ruta) else os.remove(ruta)
        except OSError:
            pass

    respaldos = [(clave, n) for n in nombres if (clave := _clave_respaldo(n)) is not None]
    if respaldos:
        ultimo = max(respaldos)[1]
        for _clave, nombre in respaldos:
            if nombre != ultimo:
                borrar(nombre)

    instaladores = [(clave, n) for n in nombres if (clave := _clave_instalador(n)) is not None]
    if instaladores:
        quedan = {max(instaladores)[1]}
        if conservar and os.path.dirname(os.path.abspath(conservar)) == os.path.abspath(base):
            quedan.add(os.path.basename(conservar))
        for _clave, nombre in instaladores:
            if nombre not in quedan:
                borrar(nombre)
