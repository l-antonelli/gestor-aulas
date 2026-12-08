; Instalador de Windows del Gestor de Aulas (Inno Setup).
;
; Envuelve el mismo bundle que el ZIP portable (dist/gestor-aulas/, armado por
; scripts/build_portable_zip.sh) y lo instala POR USUARIO, sin pedir permisos
; de administrador. La base de datos del usuario NO se instala acá: vive en
; %LOCALAPPDATA%\GestorAulas\data y la crea installer/lanzador.bat la primera
; vez, así reinstalar o actualizar la app nunca la pisa.
;
; No se compila a mano: usar scripts/build_installer.sh (pasa la versión).

#ifndef AppVersion
  #error Falta la versión: compilar con ISCC /DAppVersion=X.Y.Z (ver scripts/build_installer.sh)
#endif

#define StageDir "..\dist\gestor-aulas"

[Setup]
; El AppId NO se cambia nunca: es lo que hace que instalar una versión nueva
; actualice la anterior en lugar de instalar una segunda copia.
AppId={{68C94B17-E541-4CC1-812D-1F664D08CDEE}
AppName=Gestor de Aulas
AppVersion={#AppVersion}
UninstallDisplayName=Gestor de Aulas
DefaultDirName={localappdata}\Programs\GestorAulas
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
; uv.exe del bundle es x86_64 (en Windows ARM64 corre emulado).
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
OutputDir=..\dist
OutputBaseFilename=Instalar-GestorAulas-v{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear un acceso directo en el &Escritorio"; GroupDescription: "Accesos directos:"

[Files]
; Mismo contenido que el ZIP, sin lo que no sirve en Windows ni lo que
; reemplaza el lanzador de este instalador. `.git` es un archivo (no un
; directorio) si el staging se armó desde un worktree.
Source: "{#StageDir}\*"; DestDir: "{app}"; Excludes: "\bin\uv-macos-*,\start.command,\start.bat,\LEEME.txt,\installer,\data\backups,\.git"; Flags: ignoreversion recursesubdirs createallsubdirs
; El lanzador usa %~dp0 como raíz de la app: tiene que quedar en {app}.
Source: "..\installer\lanzador.bat"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; Antes de copiar, borra las carpetas de CÓDIGO de la versión anterior para que
; una actualización no deje páginas ni módulos viejos. Nunca datos: ni data\
; (base inicial), ni .venv (entorno de uv), ni la raíz de {app}. La base del
; usuario vive afuera, en {localappdata}\GestorAulas.
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\src"
Type: filesandordirs; Name: "{app}\scripts"
Type: filesandordirs; Name: "{app}\project"
; Python que trae la app (D-074): se reemplaza entero para no mezclar versiones.
Type: filesandordirs; Name: "{app}\python"

[Icons]
Name: "{autoprograms}\Gestor de Aulas"; Filename: "{app}\lanzador.bat"; WorkingDir: "{app}"; Comment: "Sistema de Gestión de Aulas"; Flags: runminimized
Name: "{autodesktop}\Gestor de Aulas"; Filename: "{app}\lanzador.bat"; WorkingDir: "{app}"; Comment: "Sistema de Gestión de Aulas"; Tasks: desktopicon; Flags: runminimized

[Run]
Filename: "{app}\lanzador.bat"; WorkingDir: "{app}"; Description: "Abrir Gestor de Aulas ahora"; Flags: postinstall nowait skipifsilent shellexec runminimized

[UninstallDelete]
; Incluye el entorno virtual (.venv) que crea uv en la primera corrida y no
; figura en el registro de instalación. {app} es fija (DisableDirPage=yes) y
; no contiene datos del usuario.
Type: filesandordirs; Name: "{app}"

[Code]
var
  // Sólo existe si ya hay una base del usuario y la instalación no es silenciosa.
  PaginaDatos: TInputOptionWizardPage;

function RutaBase(): String;
begin
  Result := ExpandConstant('{localappdata}\GestorAulas\data\database.db');
end;

// Distingue una instalación de cero de una actualización (D-074): si ya hay una
// base del usuario, el asistente pregunta si se conserva (por defecto) o se
// empieza con la base nueva del instalador. Sin base previa no pregunta, y en
// una instalación silenciosa siempre se conserva.
procedure InitializeWizard();
begin
  if FileExists(RutaBase()) and not WizardSilent then
  begin
    PaginaDatos := CreateInputOptionPage(wpWelcome,
      'Datos existentes',
      'Ya hay datos de una instalación anterior',
      '¿Qué querés hacer con ellos?',
      True, False);
    PaginaDatos.Add('Conservar mis datos (recomendado)');
    PaginaDatos.Add('Empezar con la base nueva (la actual se guarda como copia en data\backups)');
    PaginaDatos.Values[0] := True;
  end;
end;

// ¿Hay que empezar con la base nueva? Sólo si el usuario lo eligió en la
// pregunta o pasó /BASENUEVA=1 (también sirve en silencioso, para automatizar).
// Sin ninguna de las dos, nunca: por defecto se conservan los datos.
function BaseNuevaElegida(): Boolean;
begin
  Result := (ExpandConstant('{param:BASENUEVA|0}') = '1') or
            ((PaginaDatos <> nil) and PaginaDatos.Values[1]);
end;

// "Empezar con la base nueva": antes de copiar la app se guarda una copia de la
// base actual en data\backups y recién después se borra, así el lanzador la
// vuelve a sembrar con la base del instalador. El nombre de la copia NO sigue el
// patrón database_pre-v*.db: la rotación de la app (respaldo.py) sólo toca ese
// patrón, así que esta copia no se borra sola. Si algo falla no se borra nada.
procedure CurStepChanged(CurStep: TSetupStep);
var
  Base, Carpeta, Copia: String;
  CopiaOk: Boolean;
begin
  if (CurStep = ssInstall) and BaseNuevaElegida() and FileExists(RutaBase()) then
  begin
    Base := RutaBase();
    Carpeta := ExpandConstant('{localappdata}\GestorAulas\data\backups');
    Copia := Carpeta + '\database_antes-de-reinstalar_' +
             GetDateTimeString('yyyy/mm/dd', '-', ':') + '_' +
             GetDateTimeString('hhnnss', '-', ':') + '.db';
    CopiaOk := False;
    if ForceDirectories(Carpeta) then
      CopiaOk := FileCopy(Base, Copia, True);
    if CopiaOk then
    begin
      if not DeleteFile(Base) then
        MsgBox('No pude reemplazar la base de datos (¿está abierta la aplicación?). ' +
               'Se conservan tus datos.', mbError, MB_OK);
      // Un -journal viejo junto a una base nueva podría "recuperarla" mal.
      DeleteFile(Base + '-journal');
      DeleteFile(Base + '-wal');
      DeleteFile(Base + '-shm');
    end
    else
      MsgBox('No pude guardar una copia de tu base de datos, así que no la reemplazo. ' +
             'Se conservan tus datos.', mbError, MB_OK);
  end;
end;

// Al desinstalar se CONSERVA la base de datos salvo que el usuario elija
// borrarla (botón por defecto: No). En una desinstalación silenciosa nunca se
// borra.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DatosDir: String;
  CodigoSalida: Integer;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DatosDir := ExpandConstant('{localappdata}\GestorAulas');
    if DirExists(DatosDir) and not UninstallSilent then
    begin
      if MsgBox('¿Querés borrar también la base de datos y sus copias de seguridad, con tus cursadas, aulas y horarios?' + #13#10 + #13#10 +
                'Si elegís "No", los datos quedan guardados en:' + #13#10 + DatosDir + #13#10 +
                'y se vuelven a usar si instalás la aplicación de nuevo.',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DatosDir, True, True, True);
    end;

    // Mientras corre el desinstalador, unins000.exe sigue en uso y {app} no se
    // puede borrar (error 32): queda una carpeta vacía. Se pide el borrado a un
    // proceso aparte que espera a que el desinstalador termine. `rmdir` sin /s:
    // sólo borra la carpeta si está vacía, nunca su contenido.
    Exec(ExpandConstant('{cmd}'),
         '/c ping -n 6 127.0.0.1 >nul & rmdir "' + ExpandConstant('{app}') + '"',
         ExpandConstant('{sys}'), SW_HIDE, ewNoWait, CodigoSalida);
  end;
end;
