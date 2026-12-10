@echo off
REM Lanzador de la version INSTALADA del Sistema de Gestion de Aulas.
REM
REM Lo usan los accesos directos que crea el instalador (Inno Setup). No
REM reemplaza a start.bat, que sigue siendo el lanzador del ZIP portable.
REM
REM Diferencia clave: la base de datos del usuario vive FUERA de la carpeta
REM de la aplicacion (en %LOCALAPPDATA%\GestorAulas\data), asi que
REM reinstalar o actualizar la app no la pisa. La app lee la ruta de la
REM variable de entorno DATABASE_URL (src/database/connection.py).

setlocal
cd /d "%~dp0"

REM La consola ES la aplicacion (Streamlit corre adentro): cerrarla cierra la app.
REM Los accesos directos la abren minimizada; el titulo avisa que no se cierre.
title Gestor de Aulas: no cerrar

set "UV_BIN=%~dp0bin\uv.exe"
set "DATOS_DIR=%LOCALAPPDATA%\GestorAulas\data"
set "DB_FILE=%DATOS_DIR%\database.db"

if not exist "%UV_BIN%" (
    echo No encuentro el binario de uv en:
    echo   %UV_BIN%
    echo.
    echo La instalacion parece incompleta. Volve a correr el instalador.
    call :avisar_error
    pause
    exit /b 1
)

if not exist "%DATOS_DIR%" mkdir "%DATOS_DIR%"

REM Primera corrida: se parte de la base inicial que trae el instalador.
REM Si la base del usuario ya existe NO se toca.
if not exist "%DB_FILE%" (
    copy /y "%~dp0data\database.db" "%DB_FILE%" >nul
    if errorlevel 1 goto error_semilla
)

REM SQLAlchemy necesita barras normales: sqlite:///C:/Users/.../database.db
set "DB_URL_PATH=%DB_FILE:\=/%"
set "DATABASE_URL=sqlite:///%DB_URL_PATH%"

echo ===================================================================
echo   Sistema de Gestion de Aulas
echo ===================================================================
echo.
echo Base de datos: %DB_FILE%
echo Preparando el entorno (la primera vez tarda ~1 minuto)...
echo.

REM La app no depende del Python que tenga el usuario: trae el suyo, dentro de
REM la carpeta de la app (python\python.exe, python-build-standalone), y uv lo
REM usa POR RUTA. Nada de `uv python install` ni descargas de Python: eso crea
REM una junction de version menor (cpython-3.12-windows-...) que Windows rechaza
REM en algunas PC ("untrusted mount point", error 448) y uv no permite omitirla.
set "PYTHON_EXE=%~dp0python\python.exe"
if not exist "%PYTHON_EXE%" (
    echo No encuentro el Python de la aplicacion en:
    echo   %PYTHON_EXE%
    echo.
    echo La instalacion parece incompleta. Volve a correr el instalador.
    call :avisar_error
    pause
    exit /b 1
)
set "UV_PYTHON=%PYTHON_EXE%"
set "UV_NO_MANAGED_PYTHON=1"
set "UV_PYTHON_DOWNLOADS=never"

"%UV_BIN%" sync --frozen
if errorlevel 1 goto recuperar_entorno

:entorno_listo
echo.
echo Iniciando la aplicacion...
echo La app se va a abrir en el navegador en http://localhost:8501
echo.
echo IMPORTANTE: esta ventana ES la aplicacion y queda minimizada en la barra de tareas.
echo No la cierres mientras uses el Gestor de Aulas: si la cerras, la aplicacion deja de funcionar.
echo Para cerrar la aplicacion, cerra esta ventana.
echo ===================================================================
echo.

set "PYTHONPATH=%~dp0;%PYTHONPATH%"

REM Migraciones y copia de seguridad ANTES de abrir la app: si init_db() corriera
REM recien con la primera sesion del navegador, la base quedaria sin migrar hasta
REM que alguien la abra. Si falla, no se abre la app y el error queda a la vista.
echo Actualizando la base de datos (si hace falta, se guarda una copia antes)...
"%UV_BIN%" run --frozen python -c "from src.database.connection import init_db; init_db()"
if errorlevel 1 goto error_migracion

"%UV_BIN%" run streamlit run app/main.py ^
    --server.headless=false ^
    --server.address=localhost ^
    --server.port=8501 ^
    --browser.gatherUsageStats=false
goto end

:error_semilla
echo.
echo No pude crear la base de datos inicial en:
echo   %DB_FILE%
echo Revisa que haya espacio en disco y permisos de escritura.
call :avisar_error
pause
exit /b 1

:error_migracion
echo.
echo No pude actualizar la base de datos. La aplicacion NO se abrio.
echo Si el problema es la copia de seguridad, la base quedo sin cambios.
echo Copiar el mensaje de error de arriba y contactar al soporte.
call :avisar_error
pause
exit /b 1

:recuperar_entorno
REM Un solo reintento: se borra el entorno de la app (.venv, nunca los datos) y
REM se vuelve a armar. Cubre un .venv viejo que apunta a un Python que ya no
REM se puede abrir (por ejemplo, el de una version anterior de la app).
echo.
echo No pude preparar el entorno. Lo vuelvo a crear desde cero, una sola vez...
echo.
if exist "%~dp0.venv" rmdir /s /q "%~dp0.venv"
"%UV_BIN%" sync --frozen
if errorlevel 1 goto error_entorno
goto entorno_listo

:error_entorno
echo.
echo No pude preparar la aplicacion, ni siquiera recreando el entorno.
echo.
echo Si el mensaje de arriba dice "os error 448" (untrusted mount point),
echo Windows no dejo a uv crear o abrir una carpeta enlazada. Puede que no
echo alcance, pero se puede probar: cerrar esta ventana, borrar la carpeta
echo   %~dp0.venv
echo y abrir la app de nuevo. Si sigue igual, esa no era la causa.
echo.
echo Copiar el mensaje de error de arriba y contactar al soporte.
echo Tus datos no se tocaron.
call :avisar_error
pause
exit /b 1

:avisar_error
REM La consola esta minimizada: un error quedaria escondido. Se cambia el titulo
REM y se abre un cartel de Windows que manda a esa ventana. Si PowerShell no
REM esta disponible falla en silencio y el detalle sigue en la consola.
title Gestor de Aulas: error
powershell -NoProfile -Command "Add-Type -AssemblyName System.Windows.Forms; [void][System.Windows.Forms.MessageBox]::Show('No se pudo abrir el Gestor de Aulas. El detalle del error esta en la ventana negra de la barra de tareas (Gestor de Aulas: error).','Gestor de Aulas')" >nul 2>&1
exit /b 0

:end
endlocal
