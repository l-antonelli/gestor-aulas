<#
Prueba de instalación desde cero en un Windows limpio (D-075).

Instala y DESINSTALA la app de verdad, así que sólo corre en GitHub Actions
(ver .github/workflows/prueba-instalacion-windows.yml) y se niega a correr
si ya hay una instalación o datos: nunca en la máquina de un usuario.

Recorrido:
  1. instalación silenciosa desde cero y primer arranque (health ok);
  2. el Python de la app es el que trae el instalador (sin junctions);
  3. migración: la base queda en la versión de la app;
  4. se simula venir de una versión vieja y se reinstala en silencio:
     los datos se conservan y al abrir la app se guarda la copia previa a migrar;
  5. /BASENUEVA=1: guarda la base anterior como copia y arranca con la nueva;
  6. desinstalación silenciosa: los datos siguen.
#>
param(
    [Parameter(Mandatory = $true)][string]$Instalador,
    [int]$EsperaArranqueSeg = 1200
)

$ErrorActionPreference = 'Stop'

# Guarda: nunca fuera de CI ni sobre una instalación o datos existentes.
if (-not $env:GITHUB_ACTIONS) {
    throw 'Este script sólo corre en GitHub Actions: instala y desinstala la app de verdad.'
}
$datos = Join-Path $env:LOCALAPPDATA 'GestorAulas'
$app = Join-Path $env:LOCALAPPDATA 'Programs\GestorAulas'
if ((Test-Path $datos) -or (Test-Path $app)) {
    throw "Ya hay una instalación o datos ($datos, $app): la prueba necesita un Windows limpio."
}

$logs = Join-Path $env:RUNNER_TEMP 'prueba-instalacion'
New-Item -ItemType Directory -Force -Path $logs | Out-Null
$db = Join-Path $datos 'data\database.db'
$respaldos = Join-Path $datos 'data\backups'
$py = Join-Path $app 'python\python.exe'
$puerto = 8501
$health = "http://localhost:$puerto/_stcore/health"
$versionVieja = 1301   # 0.13.1: una versión anterior a la que se instala
$script:procApp = $null

function Verificar([bool]$Condicion, [string]$Mensaje) {
    if (-not $Condicion) { throw "FALLO: $Mensaje" }
    Write-Host "OK: $Mensaje"
}

# Streamlit pregunta el mail la primera vez si no hay credenciales.
$st = Join-Path $env:USERPROFILE '.streamlit'
New-Item -ItemType Directory -Force -Path $st | Out-Null
Set-Content -Path (Join-Path $st 'credentials.toml') -Value "[general]`nemail = ''" -Encoding ascii

# Ayudante de SQLite (usa el Python que trae la app: sólo biblioteca estándar).
$sqlPy = Join-Path $logs 'sql.py'
@'
import json, sqlite3, sys
accion, ruta = sys.argv[1], sys.argv[2]
con = sqlite3.connect(ruta)
if accion == 'version':
    print(con.execute('PRAGMA user_version').fetchone()[0])
elif accion == 'poner_version':
    con.execute('PRAGMA user_version = %d' % int(sys.argv[3]))
    con.commit()
elif accion == 'marcar':
    con.execute('CREATE TABLE IF NOT EXISTS ci_marca (valor TEXT)')
    con.execute('INSERT INTO ci_marca VALUES (?)', (sys.argv[3],))
    con.commit()
elif accion == 'marca':
    try:
        filas = con.execute('SELECT valor FROM ci_marca').fetchall()
        print(filas[0][0] if filas else '')
    except sqlite3.OperationalError:
        print('')
elif accion == 'huella':
    tablas = [t for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name != 'ci_marca' ORDER BY name")]
    print(json.dumps({t: con.execute('SELECT count(*) FROM "%s"' % t).fetchone()[0] for t in tablas}, sort_keys=True))
'@ | Set-Content -Path $sqlPy -Encoding ascii

function Sql([string]$Accion, [string]$Ruta, [string]$Extra = '') {
    $salida = & $py $sqlPy $Accion $Ruta $Extra
    if ($LASTEXITCODE -ne 0) { throw "FALLO: sql.py $Accion terminó con código $LASTEXITCODE" }
    return ($salida | Out-String).Trim()
}

function Instalar([string]$Nombre, [string[]]$Extra = @()) {
    $argumentos = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/LOG=$logs\instalar-$Nombre.log") + $Extra
    $p = Start-Process -FilePath $Instalador -ArgumentList $argumentos -Wait -PassThru
    Verificar ($p.ExitCode -eq 0) "el instalador '$Nombre' terminó con código 0 (fue $($p.ExitCode))"
}

function IniciarApp([string]$Nombre) {
    $log = Join-Path $logs "lanzador-$Nombre.log"
    $envoltorio = Join-Path $logs "abrir-$Nombre.cmd"
    # stdin desde nul: el lanzador termina en `pause` si algo falla y no puede quedar esperando.
    Set-Content -Path $envoltorio -Encoding ascii -Value "@echo off`r`ncall `"$app\lanzador.bat`" > `"$log`" 2>&1 < nul"
    $script:procApp = Start-Process -FilePath 'cmd.exe' -ArgumentList @('/c', $envoltorio) -PassThru -WindowStyle Hidden
    $limite = (Get-Date).AddSeconds($EsperaArranqueSeg)
    while ((Get-Date) -lt $limite) {
        if ($script:procApp.HasExited) {
            if (Test-Path $log) { Get-Content $log -Tail 80 | Write-Host }
            throw "FALLO: el lanzador terminó antes de abrir la app (código $($script:procApp.ExitCode))"
        }
        try {
            $r = Invoke-WebRequest -Uri $health -UseBasicParsing -TimeoutSec 5
            if ($r.Content.Trim() -eq 'ok') {
                Write-Host "OK: la app responde health ok ('$Nombre')"
                return
            }
        } catch { }
        Start-Sleep -Seconds 5
    }
    if (Test-Path $log) { Get-Content $log -Tail 80 | Write-Host }
    throw "FALLO: la app no respondió health ok en $EsperaArranqueSeg s ('$Nombre')"
}

function DetenerApp {
    if ($script:procApp -and -not $script:procApp.HasExited) {
        & taskkill.exe /PID $script:procApp.Id /T /F | Out-Null
    }
    Get-Process -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -and ($_.Path -like "$app\*") } |
        Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 3
    $escuchando = Get-NetTCPConnection -LocalPort $puerto -State Listen -ErrorAction SilentlyContinue
    Verificar ($null -eq $escuchando) "la app se cerró y el puerto $puerto quedó libre"
}

function CopiasDe([string]$Patron) {
    if (-not (Test-Path $respaldos)) { return @() }
    return @(Get-ChildItem -Path $respaldos -Filter $Patron -File)
}

# ---------------------------------------------------------------- 1. desde cero
Instalar 'primera'
Verificar (Test-Path $py) 'el instalador trae el Python de la app (python\python.exe)'
Verificar (Test-Path (Join-Path $app 'bin\uv.exe')) 'el instalador trae uv.exe'
Verificar (Test-Path (Join-Path $app 'lanzador.bat')) 'el instalador deja el lanzador'

# D-080: el acceso directo abre la consola minimizada (WindowStyle 7).
$lnk = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Gestor de Aulas.lnk'
Verificar (Test-Path $lnk) 'el instalador crea el acceso directo en el menú Inicio'
$acceso = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
Verificar ($acceso.TargetPath -like '*\lanzador.bat') 'el acceso directo apunta al lanzador'
Verificar ($acceso.WindowStyle -eq 7) 'el acceso directo abre la consola minimizada (WindowStyle 7)'

IniciarApp 'primera'
Verificar (Test-Path $db) 'el primer arranque crea la base del usuario a partir de la semilla'

# ------------------------------------------------- 2. Python de la app, sin junctions
$cfg = Get-Content (Join-Path $app '.venv\pyvenv.cfg') -Raw
Verificar ($cfg -like "*$app\python*") 'el .venv usa el Python que trae la app'
Verificar ($cfg -notlike '*cpython-3.12-windows*') 'el .venv no apunta al enlace de versión menor de uv (cpython-3.12-windows)'
Verificar (-not (Test-Path (Join-Path $datos 'python'))) 'no se instaló ningún Python de uv'

# --------------------------------------------------------------- 3. migración
Push-Location $app
try {
    $env:PYTHONPATH = $app
    $esperado = (& (Join-Path $app '.venv\Scripts\python.exe') -c 'from src.database.respaldo import codigo_de_version, version_de_la_app; print(codigo_de_version(version_de_la_app()))' | Out-String).Trim()
} finally {
    Remove-Item Env:\PYTHONPATH -ErrorAction SilentlyContinue
    Pop-Location
}
Verificar ($esperado -match '^\d+$') "la versión de la app es el código $esperado"

DetenerApp
Verificar ((Sql 'version' $db) -eq $esperado) "la base quedó migrada a la versión de la app ($esperado)"

# -------------------------------- 4. reinstalar en silencio conserva los datos
$marca = [guid]::NewGuid().ToString()
$huella1 = Sql 'huella' $db
Sql 'marcar' $db $marca | Out-Null
# La copia previa a migrar de este primer arranque no sirve para la prueba: se
# parte de cero y de una base "de una versión vieja".
CopiasDe 'database_pre-v*.db' | Remove-Item -Force
Sql 'poner_version' $db "$versionVieja" | Out-Null

Instalar 'reinstalar-conserva'
Verificar (Test-Path $db) 'tras reinstalar en silencio la base sigue ahí'
Verificar ((Sql 'marca' $db) -eq $marca) 'tras reinstalar en silencio los datos se conservaron (marca intacta)'
Verificar ((Sql 'huella' $db) -eq $huella1) 'tras reinstalar en silencio las tablas y sus filas son las mismas'
Verificar ((Sql 'version' $db) -eq "$versionVieja") 'el instalador no migra ni toca la base'
Verificar ((CopiasDe 'database_antes-de-reinstalar_*.db').Count -eq 0) 'sin /BASENUEVA=1 no se reemplaza nada'

IniciarApp 'tras-reinstalar'
DetenerApp
Verificar ((Sql 'version' $db) -eq $esperado) 'al abrir la versión nueva la base se migra'
$copias = @(CopiasDe 'database_pre-v*.db')
Verificar ($copias.Count -ge 1) 'al migrar se guardó la copia automática previa (database_pre-v*.db)'
Verificar ((Sql 'marca' $copias[0].FullName) -eq $marca) 'la copia previa contiene los datos de antes de migrar'
Verificar ((Sql 'version' $copias[0].FullName) -eq "$versionVieja") 'la copia previa está en la versión anterior'
Verificar ((Sql 'marca' $db) -eq $marca) 'después de migrar los datos siguen (marca intacta)'
$huella2 = Sql 'huella' $db
$h1 = $huella1 | ConvertFrom-Json
$h2 = $huella2 | ConvertFrom-Json
foreach ($t in $h1.PSObject.Properties.Name) {
    Verificar ($h2.$t -ge $h1.$t) "tras migrar la tabla $t no perdió filas ($($h1.$t) -> $($h2.$t))"
}

# ------------------------------------------------------------ 5. /BASENUEVA=1
Instalar 'base-nueva' @('/BASENUEVA=1')
$antes = @(CopiasDe 'database_antes-de-reinstalar_*.db')
Verificar ($antes.Count -eq 1) 'con /BASENUEVA=1 se guardó la base anterior como database_antes-de-reinstalar_*.db'
Verificar ((Sql 'marca' $antes[0].FullName) -eq $marca) 'esa copia tiene los datos de la base reemplazada'
Verificar ((Sql 'huella' $antes[0].FullName) -eq $huella2) 'esa copia es idéntica a la base reemplazada (tablas y filas)'
Verificar (-not (Test-Path $db)) 'la base reemplazada ya no está (el lanzador la vuelve a sembrar)'

IniciarApp 'base-nueva'
DetenerApp
Verificar (Test-Path $db) 'la base nueva se creó al abrir la app'
Verificar ((Sql 'marca' $db) -eq '') 'la base nueva no tiene los datos de la anterior'
Verificar ((Sql 'marca' $antes[0].FullName) -eq $marca) 'la copia database_antes-de-reinstalar sigue intacta'

# ------------------------------------------------ 6. desinstalar conserva los datos
$desinstalador = Join-Path $app 'unins000.exe'
Verificar (Test-Path $desinstalador) 'existe el desinstalador (unins000.exe)'
Start-Process -FilePath $desinstalador -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/LOG=$logs\desinstalar.log") -Wait | Out-Null
# unins000.exe se relanza desde una copia temporal y el original vuelve enseguida.
$limite = (Get-Date).AddSeconds(180)
while ((Test-Path (Join-Path $app 'lanzador.bat')) -and ((Get-Date) -lt $limite)) { Start-Sleep -Seconds 3 }
Verificar (-not (Test-Path (Join-Path $app 'lanzador.bat'))) 'la desinstalación silenciosa sacó la aplicación'
Verificar (Test-Path $db) 'desinstalar en silencio no borra la base del usuario (los datos se conservan)'
Verificar ((CopiasDe 'database_antes-de-reinstalar_*.db').Count -eq 1) 'desinstalar en silencio no borra las copias de seguridad'

Write-Host ''
Write-Host 'TODO OK: instalación desde cero, migración, copia automática, reinstalación que conserva los datos, /BASENUEVA=1 y desinstalación.'
