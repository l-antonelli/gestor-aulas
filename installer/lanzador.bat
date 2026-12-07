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

set "UV_BIN=%~dp0bin\uv.exe"
set "DATOS_DIR=%LOCALAPPDATA%\GestorAulas\data"
set "DB_FILE=%DATOS_DIR%\database.db"

if not exist "%UV_BIN%" (
    echo No encuentro el binario de uv en:
    echo   %UV_BIN%
    echo.
    echo La instalacion parece incompleta. Volve a correr el instalador.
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

REM La app no depende del Python que tenga el usuario: uv usa siempre uno
REM propio (lo baja la primera vez). Si el usuario desinstala su Python,
REM la app sigue andando.
set "UV_PYTHON_PREFERENCE=only-managed"

REM Python propio de la app, en una carpeta propia: no se usa la carpeta
REM compartida de uv (%APPDATA%\uv\python), que puede tener junctions creadas
REM por otras sesiones y Windows las rechaza ("untrusted mount point", error
REM 448). Ademas se pide el parche exacto: asi el .venv apunta al directorio
REM real y no al enlace de version menor (cpython-3.12-...), que es la junction.
REM Para subir de parche: cambiar PYTHON_VERSION (tiene que cumplir el
REM requires-python de pyproject.toml).
set "UV_PYTHON_INSTALL_DIR=%LOCALAPPDATA%\GestorAulas\python"
set "PYTHON_VERSION=3.12.14"
set "UV_PYTHON=%PYTHON_VERSION%"

"%UV_BIN%" sync --frozen
if errorlevel 1 goto recuperar_entorno

:entorno_listo
echo.
echo Iniciando la aplicacion...
echo La app se va a abrir en el navegador en http://localhost:8501
echo.
echo Para cerrar la aplicacion, cerra esta ventana de terminal.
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
pause
exit /b 1

:error_migracion
echo.
echo No pude actualizar la base de datos. La aplicacion NO se abrio.
echo Si el problema es la copia de seguridad, la base quedo sin cambios.
echo Copiar el mensaje de error de arriba y contactar al soporte.
pause
exit /b 1

:recuperar_entorno
REM Un solo reintento: se borra el entorno de la app (.venv, nunca los datos) y
REM la junction de version menor de la carpeta de Pythons propia (rmdir SIN /s:
REM sobre una junction borra el enlace y no el Python), y se vuelve a armar.
echo.
echo No pude preparar el entorno. Lo vuelvo a crear desde cero (una sola vez)...
echo.
if exist "%~dp0.venv" rmdir /s /q "%~dp0.venv"
if exist "%UV_PYTHON_INSTALL_DIR%\cpython-3.12-windows-x86_64-none" rmdir "%UV_PYTHON_INSTALL_DIR%\cpython-3.12-windows-x86_64-none"
"%UV_BIN%" sync --frozen
if errorlevel 1 goto error_entorno
goto entorno_listo

:error_entorno
echo.
echo No pude preparar la aplicacion, ni siquiera recreando el entorno.
echo.
echo Si el mensaje de arriba dice "os error 448" (untrusted mount point):
echo Windows no confia en un acceso directo de carpeta de Python. Cerra esta
echo ventana, borra la carpeta
echo   %LOCALAPPDATA%\GestorAulas\python
echo (y la carpeta .venv dentro de la carpeta de la aplicacion) y volve a abrir
echo la app: se vuelven a crear solas. Si hay un cpython-3.12-windows-x86_64-none
echo suelto en otra carpeta de uv, tampoco hace falta.
echo.
echo Si es otro error, copiar el mensaje de error de arriba y contactar al soporte.
echo Tus datos no se tocaron.
pause
exit /b 1

:end
endlocal
