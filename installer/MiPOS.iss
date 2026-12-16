; Fase AP: instalador de Mi POS (Inno Setup 6). No se compila a mano: usa scripts\build_windows.ps1,
; que pasa la version (de pyproject.toml), la carpeta Release de `flet build` y la carpeta de salida.
;
; - Por usuario, sin pedir administrador: se instala en %LOCALAPPDATA%\Programs\Mi POS.
; - Los datos viven en %USERPROFILE%\MiPOS y este instalador NUNCA los toca: ni al instalar,
;   ni al actualizar, ni al desinstalar. Tampoco abre puertos ni crea reglas de firewall.
; - Si Mi POS esta abierto, instalar y desinstalar se detienen con un mensaje (nunca una mezcla
;   de versiones). Al actualizar se borran las carpetas del programa anterior antes de copiar.

#ifndef AppVersion
  #error Falta /DAppVersion (usa scripts\build_windows.ps1)
#endif
#ifndef SourceDir
  #error Falta /DSourceDir con la salida de flet build windows
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

[Setup]
AppId={{6F1C2B7E-4A0D-4C8E-9B5F-2D7A3E91C4B0}
AppName=Mi POS
AppVersion={#AppVersion}
AppVerName=Mi POS {#AppVersion}
AppPublisher=MiPOS
VersionInfoVersion={#AppVersion}
VersionInfoProductName=Mi POS
DefaultDirName={localappdata}\Programs\Mi POS
DisableDirPage=yes
DefaultGroupName=Mi POS
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=MiPOS-Setup-{#AppVersion}
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\MiPOS.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; El cierre de Mi POS lo revisa [Code]; el Restart Manager no se usa para no cerrarlo a mitad de una venta.
CloseApplications=no

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear un acceso directo en el escritorio"; Flags: unchecked

[InstallDelete]
; Actualizar: fuera el programa anterior completo (solo carpetas del programa, nunca ~/MiPOS).
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\data"
Type: filesandordirs; Name: "{app}\DLLs"
Type: filesandordirs; Name: "{app}\Lib"
Type: filesandordirs; Name: "{app}\site-packages"
Type: files; Name: "{app}\*.dll"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[UninstallDelete]
; Lo que Python pudiera dejar dentro del programa (cache). Solo carpetas del programa.
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\site-packages"
Type: filesandordirs; Name: "{app}\Lib"

[Icons]
Name: "{autoprograms}\Mi POS"; Filename: "{app}\MiPOS.exe"
Name: "{autodesktop}\Mi POS"; Filename: "{app}\MiPOS.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\MiPOS.exe"; Description: "Abrir Mi POS"; Flags: nowait postinstall skipifsilent

[Code]
const
  MSG_ABIERTO = 'Mi POS está abierto. Ciérralo (y espera que termine cualquier venta) y vuelve a intentarlo.';

function MiPosAbierto(): Boolean;
var
  Locator, Wmi, Procesos: Variant;
begin
  Result := False;
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Wmi := Locator.ConnectServer('.', 'root\CIMV2');
    Procesos := Wmi.ExecQuery('SELECT ProcessId FROM Win32_Process WHERE Name = ''MiPOS.exe''');
    Result := Procesos.Count > 0;
  except
    Result := False;  { sin WMI no se puede saber: sigue y Windows avisara si un archivo esta en uso }
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  if MiPosAbierto() then
    Result := MSG_ABIERTO
  else
    Result := '';
end;

function InitializeUninstall(): Boolean;
begin
  Result := not MiPosAbierto();
  if not Result then
    SuppressibleMsgBox(MSG_ABIERTO, mbError, MB_OK, IDOK);
end;
