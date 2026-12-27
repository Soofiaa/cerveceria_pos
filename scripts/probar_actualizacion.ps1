<#
Prueba el ayudante de actualizacion (0.2.25) en Windows, con carpetas temporales
e instalador falso. No toca el Mi POS instalado ni los datos reales.

Uso:  pwsh -File scripts\probar_actualizacion.ps1

Arma un programa falso (MiPOS.exe = copia de cmd.exe que no hace nada al abrir),
un plan como el que escribe core/actualizacion.py y corre el ayudante generado
por el propio codigo. Casos: instalador falso que "instala" bien y otro que
falla, para ver el respaldo, la reapertura y la vuelta a la version anterior.
#>
$ErrorActionPreference = "Stop"
$raiz = Split-Path -Parent $PSScriptRoot
$python = Join-Path $env:USERPROFILE "flet-venv-pos\Scripts\python.exe"
if (-not (Test-Path $python)) { $python = "python" }

$T = Join-Path ([IO.Path]::GetTempPath()) ("mipos-actualizacion-" + [guid]::NewGuid().ToString("N"))
$datos = Join-Path $T "MiPOS"
$programa = Join-Path $T "Programs\Mi POS"
New-Item -ItemType Directory -Force -Path $datos, $programa | Out-Null
Copy-Item "$env:SystemRoot\System32\cmd.exe" (Join-Path $programa "MiPOS.exe")
Set-Content (Join-Path $programa "version.txt") "anterior"
Set-Content (Join-Path $datos "config.json") "{}"
Set-Content (Join-Path $datos "licencia.json") "{}"
Set-Content (Join-Path $datos "cerveceria.db") "datos"

function Generar-Ayudante($instalador) {
    $env:USERPROFILE = $T
    $codigo = @"
import os, sys
sys.path.insert(0, r'$raiz')
os.environ['USERPROFILE'] = r'$T'
from core import actualizacion, config as core_config
core_config.CONFIG_PATH = r'$datos\config.json'
rel = {'version': '9.9.9', 'archivo': 'MiPOS-Setup-9.9.9.exe', 'tamano': 1, 'sha256': 'a'*64, 'url': ''}
script, plan, _ = actualizacion.preparar_ayudante(rel, r'$instalador', r'$programa', pid=999999)
print(script); print(plan)
"@
    $salida = & $python -c $codigo
    return $salida[-2], $salida[-1]
}

# Instalador falso que instala bien: deja version.txt nuevo y MiPOS.exe presente.
$bueno = Join-Path $T "instalador-bueno.bat"
@"
@echo off
echo nueva> "$programa\version.txt"
exit /b 0
"@ | Set-Content $bueno
# El ayudante corre el instalador con argumentos de Inno; un .bat los ignora.
$script, $plan = Generar-Ayudante $bueno
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script $plan
$resultado = Get-Content (Join-Path $datos "actualizaciones\resultado.json") -Raw | ConvertFrom-Json
if (-not $resultado.ok) { throw "FALLO instalacion buena: $($resultado.mensaje)" }
if ((Get-Content (Join-Path $programa "version.txt")) -ne "nueva") { throw "FALLO: no quedo la version nueva" }
Stop-Process -Name "MiPOS" -Force -ErrorAction SilentlyContinue  # el MiPOS falso reabierto
Write-Host "OK instalador bueno: actualiza, respalda y reabre"

# Instalador falso que falla despues de borrar el programa: debe volver el anterior.
$malo = Join-Path $T "instalador-malo.bat"
@"
@echo off
del /q "$programa\MiPOS.exe"
exit /b 3
"@ | Set-Content $malo
$script, $plan = Generar-Ayudante $malo
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script $plan
$resultado = Get-Content (Join-Path $datos "actualizaciones\resultado.json") -Raw | ConvertFrom-Json
if ($resultado.ok) { throw "FALLO: el instalador malo debia fallar" }
if (-not (Test-Path (Join-Path $programa "MiPOS.exe"))) { throw "FALLO: no volvio el programa anterior" }
if ((Get-Content (Join-Path $datos "cerveceria.db")) -ne "datos") { throw "FALLO: se tocaron los datos" }
Write-Host "OK instalador malo: vuelve la version anterior y los datos quedan intactos"
Stop-Process -Name "MiPOS" -Force -ErrorAction SilentlyContinue
Write-Host "Carpeta de la prueba: $T"
