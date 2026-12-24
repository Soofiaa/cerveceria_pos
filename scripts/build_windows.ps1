<#
Fase AP: build reproducible de Mi POS para Windows (exe + instalador).

  pwsh -File scripts\build_windows.ps1

1. Borra build\ y hace `flet build windows` desde cero con el venv del proyecto,
   PYTHONUTF8=1 y --no-rich-output. La version sale SOLO de pyproject.toml ([project].version).
2. Revisa la salida Release: dependencias nativas presentes y nada de datos, licencias,
   tokens, respaldos ni archivos de desarrollo dentro del paquete. Si algo falla, se detiene.
3. Compila installer\MiPOS.iss con Inno Setup 6 y escribe el SHA256 del instalador.

Salida: dist\MiPOS-Setup-<version>.exe y dist\MiPOS-Setup-<version>.exe.sha256
#>
param(
    [string]$Venv = "$env:USERPROFILE\flet-venv-pos",
    [string]$Iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $Venv "Scripts\python.exe"
$flet = Join-Path $Venv "Scripts\flet.exe"
foreach ($exe in $python, $flet) {
    if (-not (Test-Path $exe)) { throw "Falta $exe. Crea el venv con Python 3.12 y: pip install -r flet_app\requirements.txt flet-cli" }
}
if (-not (Test-Path $Iscc)) {
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if (-not $cmd) { throw "Falta Inno Setup 6 (ISCC.exe). Instalalo desde https://jrsoftware.org/isdl.php o pasa -Iscc <ruta>." }
    $Iscc = $cmd.Source
}

$version = & $python -c "import tomllib;print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])"
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+$') { throw "Version invalida en pyproject.toml: '$version'" }
Write-Host "Mi POS $version"

# 1. Build desde cero
if (Test-Path build) { Remove-Item build -Recurse -Force }
$env:PYTHONUTF8 = "1"
& $flet build windows --no-rich-output --yes
if ($LASTEXITCODE -ne 0) { throw "flet build windows fallo ($LASTEXITCODE)" }
$release = Join-Path $root "build\windows"

# 2. Revision del paquete
$falta = @()
foreach ($p in "flet", "flask", "requests", "fpdf", "win32", "win32com", "pywin32_system32", "cryptography", "PIL", "qrcode") {
    if (-not (Test-Path (Join-Path $release "site-packages\$p"))) { $falta += $p }
}
foreach ($p in "MiPOS.exe", "python312.dll", "app\flet_entry.pyc", "app\core\respaldo_service.pyc", "app\flet_app\main.pyc", "app\assets\icon.ico", "app\assets\manual\manual.b64", "app\assets\pagos\efectivo.png.b64", "app\assets\pagos\credito.png.b64", "app\assets\pagos\debito.png.b64", "app\assets\pagos\transferencia.png.b64", "app\assets\pagos\fiado.png.b64", "app\assets\pagos\mixto.png.b64", "app\assets\pagos\efectivo.png", "app\assets\pagos\credito.png", "app\assets\pagos\debito.png", "app\assets\pagos\transferencia.png", "app\assets\pagos\fiado.png", "app\assets\pagos\mixto.png") {
    if (-not (Test-Path (Join-Path $release $p))) { $falta += $p }
}
if ($falta) { throw "Faltan en el paquete: $($falta -join ', ')" }
$natives = @(Get-ChildItem (Join-Path $release "site-packages\cryptography") -Recurse -Filter *.pyd).Count
$natives += @(Get-ChildItem (Join-Path $release "site-packages\PIL") -Recurse -Filter *.pyd).Count
if ($natives -lt 2) { throw "cryptography o Pillow sin sus modulos nativos (.pyd)" }

# Datos y secretos: nada de esto puede ir en app\ (el codigo de la app) ni en ningun lado.
$prohibidos = Get-ChildItem $release -Recurse -File -Force | Where-Object {
    # certifi\cacert.pem: certificados publicos de las CA (los usa requests), no un secreto.
    $_.FullName -notlike "*\site-packages\certifi\cacert.pem" -and (
    $_.Extension -in ".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3", ".log", ".pem", ".key", ".lic" -or
    $_.Name -in "config.json", "licencia.json", "reloj.json", "fail_list.txt", "AGENTS.md", "settings.local.json", ".env" -or
    $_.FullName -match '\\(respaldos|fotos|fotos_cache|\.claude|\.git)\\' -or
    $_.FullName -match '\\app\\(tests|docs|scripts|installer|ui)\\')
}
$appJson = Get-ChildItem (Join-Path $release "app") -Recurse -File -Include *.json, *.txt, *.md
$prohibidos = @($prohibidos) + @($appJson | Where-Object { $_.Name -ne "requirements.txt" })
if ($prohibidos) { throw "Archivos que no deben ir en el paquete:`n$($prohibidos.FullName -join "`n")" }
# Los .pyc guardan la ruta temporal del build (serious_python_temp...): esa no es un dato personal.
$texto = Get-ChildItem (Join-Path $release "app") -Recurse -File | Select-String -Pattern "C:\\Users\\[^\\]+\\(?!AppData\\Local\\Temp\\serious_python_temp)|api_token\s*[:=]\s*['""][^'""]{8,}" -List
if ($texto) { throw "Rutas personales o tokens en el codigo empaquetado:`n$($texto -join "`n")" }
Write-Host "Paquete revisado: dependencias presentes, sin datos ni secretos."

# 3. Instalador
& $Iscc /Q "/DAppVersion=$version" "/DSourceDir=$release" "/DOutputDir=$root\dist" installer\MiPOS.iss
if ($LASTEXITCODE -ne 0) { throw "ISCC fallo ($LASTEXITCODE)" }
$setup = Join-Path $root "dist\MiPOS-Setup-$version.exe"
$hash = (Get-FileHash $setup -Algorithm SHA256).Hash
"$hash  MiPOS-Setup-$version.exe" | Set-Content -Encoding ascii "$setup.sha256"
Write-Host "Instalador: $setup"
Write-Host "Tamano: $([math]::Round((Get-Item $setup).Length / 1MB, 1)) MB"
Write-Host "SHA256: $hash"
