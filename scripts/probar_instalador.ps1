<#
Fase AP: prueba aislada del instalador (sin tocar ~/MiPOS real, sin mouse ni teclado).

  pwsh -File scripts\probar_instalador.ps1 -Setup dist\MiPOS-Setup-0.1.0.exe [-SetupNuevo <otro .exe>]

- Datos: USERPROFILE/HOME/APPDATA/LOCALAPPDATA apuntan a una carpeta temporal al abrir la app.
- Programa: se instala con /DIR en la carpeta temporal.
- La app corre con PATH sin Python y sin variables PYTHON*; MIPOS_AUTOCHEQUEO hace que el exe
  pruebe sus dependencias nativas, arme la interfaz completa y se cierre solo.
- config.json de prueba en modo "standalone": la API de la Caja 1 no escucha (sin aviso de firewall).

Efectos fuera de la carpeta temporal (los deshace la desinstalacion del final): la entrada en
"Agregar o quitar programas" (HKCU) y el acceso en el menu Inicio del usuario actual. Un ventana
de Mi POS aparece unos segundos en cada arranque.
#>
param(
    [Parameter(Mandatory)][string]$Setup,
    [string]$SetupNuevo
)
$ErrorActionPreference = "Stop"
$Setup = (Resolve-Path $Setup).Path
if ($SetupNuevo) { $SetupNuevo = (Resolve-Path $SetupNuevo).Path }
$appId = "{6F1C2B7E-4A0D-4C8E-9B5F-2D7A3E91C4B0}_is1"
$regKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$appId"
if (Test-Path $regKey) { throw "Mi POS ya esta instalado en este usuario: la prueba no lo pisa. Desinstalalo primero." }

$T = Join-Path ([IO.Path]::GetTempPath()) "mipos_prueba_$(Get-Date -Format yyyyMMdd_HHmmss)"
$casa = Join-Path $T "home"
$prog = Join-Path $T "programa"
$datos = Join-Path $casa "MiPOS"
$real = Join-Path ([Environment]::GetFolderPath("UserProfile")) "MiPOS"
if ($datos -eq $real) { throw "La carpeta de prueba no puede ser la real" }
# Flutter se queda colgado al partir si APPDATA/LOCALAPPDATA no existen.
New-Item -ItemType Directory -Force $datos, $prog, (Join-Path $casa "AppData\Roaming"), (Join-Path $casa "AppData\Local\Temp") | Out-Null
$acceso = Join-Path ([Environment]::GetFolderPath("Programs")) "Mi POS.lnk"
$resultados = [ordered]@{}

function Ok($nombre, $cond, $detalle = "") {
    if (-not $cond) { throw "FALLO: $nombre $detalle" }
    $resultados[$nombre] = "ok $detalle".Trim()
    Write-Host "ok  $nombre $detalle"
}

function Instalar($exe, $log) {
    $p = Start-Process $exe -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=`"$prog`"", "/LOG=`"$T\$log`"" -PassThru -Wait
    return $p.ExitCode
}

function Desinstalar() {
    $p = Start-Process (Join-Path $prog "unins000.exe") -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -PassThru -Wait
    # El desinstalador se copia a %TEMP% y sigue alli: esperar a que el programa desaparezca.
    for ($i = 0; $i -lt 120 -and (Test-Path (Join-Path $prog "MiPOS.exe")); $i++) { Start-Sleep -Milliseconds 500 }
    return $p.ExitCode
}

function Lanzar($tag) {
    $out = Join-Path $T "chequeo_$tag.json"
    $guardado = @{}
    foreach ($v in "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "PATH", "PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "PYTHONUTF8", "TEMP", "TMP") {
        $guardado[$v] = [Environment]::GetEnvironmentVariable($v)
    }
    try {
        $env:USERPROFILE = $casa; $env:HOME = $casa
        $env:APPDATA = Join-Path $casa "AppData\Roaming"; $env:LOCALAPPDATA = Join-Path $casa "AppData\Local"
        $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
        foreach ($v in "PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "PYTHONUTF8") { [Environment]::SetEnvironmentVariable($v, $null) }
        $env:TEMP = Join-Path $casa "AppData\Local\Temp"; $env:TMP = $env:TEMP
        $env:MIPOS_AUTOCHEQUEO = $out
        $env:MIPOS_AUTOCHEQUEO_HOME = $casa
        $p = Start-Process (Join-Path $prog "MiPOS.exe") -PassThru
    } finally {
        foreach ($v in $guardado.Keys) { [Environment]::SetEnvironmentVariable($v, $guardado[$v]) }
        $env:MIPOS_AUTOCHEQUEO = $null; $env:MIPOS_AUTOCHEQUEO_HOME = $null
    }
    if (-not $p.WaitForExit(180000)) { $p.Kill(); throw "FALLO: MiPOS.exe ($tag) no termino en 3 minutos" }
    if ($hashReal -and (Get-FileHash "$real\cerveceria.db").Hash -ne $hashReal) { throw "FALLO: la base REAL cambio tras arrancar ($tag). Restaurala desde el respaldo." }
    if (-not (Test-Path $out)) { throw "FALLO: MiPOS.exe ($tag) no escribio el autochequeo (salida $($p.ExitCode))" }
    $r = Get-Content $out -Raw | ConvertFrom-Json
    if (-not $r.ok) { throw "FALLO: dependencias ($tag):`n$($r.error)" }
    if (-not $r.ui) { throw "FALLO: interfaz ($tag):`n$($r.ui_error)" }
    Ok "arranque $tag (deps nativas + interfaz)" ($r.home -eq $casa -and $r.db -eq (Join-Path $datos "cerveceria.db") -and $r.db_existe) "python $($r.python.Split(' ')[0])"
    return $r
}

function Huellas() {
    $h = @{}
    Get-ChildItem $datos -Recurse -File -Force | ForEach-Object { $h[$_.FullName.Substring($datos.Length)] = (Get-FileHash $_.FullName).Hash }
    return $h
}

function Iguales($a, $b) {
    if ($a.Count -ne $b.Count) { return $false }
    foreach ($k in $a.Keys) { if ($b[$k] -ne $a[$k]) { return $false } }
    return $true
}

try {
    $hashReal = if (Test-Path "$real\cerveceria.db") { (Get-FileHash "$real\cerveceria.db").Hash }
    '{"mode": "standalone"}' | Set-Content -Encoding utf8 (Join-Path $datos "config.json")

    # 1. Instalacion limpia
    Ok "instalar" ((Instalar $Setup "instalar.log") -eq 0)
    Ok "acceso menu Inicio" (Test-Path $acceso)
    $reg = Get-ItemProperty $regKey
    Ok "version visible en Programas" ($reg.DisplayVersion -and $reg.DisplayName -like "Mi POS*") "$($reg.DisplayName)"
    $resultados["exe FileVersion"] = (Get-Item (Join-Path $prog "MiPOS.exe")).VersionInfo.FileVersion
    Ok "sin datos dentro del programa" (-not (Get-ChildItem $prog -Recurse -File -Include *.db, config.json, licencia.json))
    Lanzar "instalado" | Out-Null

    # 2. Datos de prueba (como los de un local): base con un producto, licencia, foto, respaldo y logs
    $py = Join-Path $env:USERPROFILE "flet-venv-pos\Scripts\python.exe"  # solo para sembrar datos; la app no lo usa
    & $py -c "import sqlite3,sys;c=sqlite3.connect(sys.argv[1]);c.execute(""INSERT INTO products (name, sale_price) VALUES ('Producto prueba AP', 1234)"");c.commit();c.execute('PRAGMA wal_checkpoint(TRUNCATE)');c.close()" (Join-Path $datos "cerveceria.db")
    '{"payload": {}, "firma": "prueba"}' | Set-Content (Join-Path $datos "licencia.json")
    New-Item -ItemType Directory -Force (Join-Path $datos "fotos"), (Join-Path $datos "respaldos\fotos") | Out-Null
    [IO.File]::WriteAllBytes((Join-Path $datos "fotos\$('a' * 64).jpg"), [byte[]](1..200))
    Copy-Item (Join-Path $datos "cerveceria.db") (Join-Path $datos "respaldos\pre-restauracion-2026-01-01_000000.db")
    "registro de prueba" | Set-Content (Join-Path $datos "restauraciones.log")
    "registro de prueba" | Set-Content (Join-Path $datos "api_seguridad.log")
    $antes = Huellas

    # 3. Mi POS abierto: instalar y desinstalar se niegan y no tocan nada
    $falso = Join-Path $T "falso\MiPOS.exe"
    New-Item -ItemType Directory -Force (Split-Path $falso) | Out-Null
    Copy-Item "$env:SystemRoot\System32\PING.EXE" $falso
    $abierto = Start-Process $falso -ArgumentList "-n", "120", "127.0.0.1" -WindowStyle Hidden -PassThru
    try {
        $exeAntes = (Get-Item (Join-Path $prog "MiPOS.exe")).LastWriteTimeUtc
        Ok "con Mi POS abierto, instalar se niega" ((Instalar $Setup "abierto.log") -ne 0) "(codigo distinto de 0)"
        Ok "con Mi POS abierto, el programa no cambia" ((Get-Item (Join-Path $prog "MiPOS.exe")).LastWriteTimeUtc -eq $exeAntes)
        $p = Start-Process (Join-Path $prog "unins000.exe") -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES" -PassThru -Wait
        Start-Sleep -Seconds 3
        Ok "con Mi POS abierto, desinstalar se niega" ((Test-Path (Join-Path $prog "MiPOS.exe")) -and (Test-Path $regKey))
    } finally {
        Stop-Process -Id $abierto.Id -Force -ErrorAction SilentlyContinue
    }
    Ok "datos intactos tras los intentos con la app abierta" (Iguales $antes (Huellas))

    # 4. Reinstalar la misma version encima
    $viejo = Join-Path $prog "app\archivo_de_version_vieja.pyc"
    "x" | Set-Content $viejo
    Ok "reinstalar encima" ((Instalar $Setup "reinstalar.log") -eq 0)
    Ok "reinstalar no deja archivos de la version anterior" (-not (Test-Path $viejo))
    Ok "reinstalar conserva ~/MiPOS (hashes iguales)" (Iguales $antes (Huellas)) "$($antes.Count) archivos"
    Lanzar "reinstalado" | Out-Null

    # 5. Actualizar a otra version (si se dio)
    if ($SetupNuevo) {
        "x" | Set-Content $viejo
        $antes = Huellas
        Ok "actualizar a la version nueva" ((Instalar $SetupNuevo "actualizar.log") -eq 0)
        $reg = Get-ItemProperty $regKey
        $resultados["version tras actualizar"] = "$($reg.DisplayVersion) / exe $((Get-Item (Join-Path $prog 'MiPOS.exe')).VersionInfo.FileVersion)"
        Ok "actualizar no deja archivos de la version anterior" (-not (Test-Path $viejo))
        Ok "actualizar conserva ~/MiPOS (hashes iguales)" (Iguales $antes (Huellas)) "$($antes.Count) archivos"
        Lanzar "actualizado" | Out-Null
    }
    $n = & $py -c "import sqlite3,sys;print(sqlite3.connect(sys.argv[1]).execute(""SELECT COUNT(*) FROM products WHERE name='Producto prueba AP'"").fetchone()[0])" (Join-Path $datos "cerveceria.db")
    Ok "el producto de prueba sigue en la base tras abrir la app" ($n -eq "1")

    # 6. Desinstalar
    $antes = Huellas
    Ok "desinstalar" ((Desinstalar) -eq 0)
    Ok "programa borrado" (-not (Test-Path (Join-Path $prog "MiPOS.exe")))
    Ok "acceso del menu Inicio borrado" (-not (Test-Path $acceso))
    Ok "entrada de Programas borrada" (-not (Test-Path $regKey))
    Ok "desinstalar conserva ~/MiPOS (hashes iguales)" (Iguales $antes (Huellas)) "$($antes.Count) archivos"
    if ($hashReal) { Ok "base real sin cambios" ((Get-FileHash "$real\cerveceria.db").Hash -eq $hashReal) }
    Write-Host "`nTODO OK. Carpeta de la prueba: $T"
} finally {
    $resultados | Format-Table -AutoSize | Out-String -Width 200 | Write-Host
}
