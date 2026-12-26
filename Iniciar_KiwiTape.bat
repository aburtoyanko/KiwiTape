@echo off
chcp 65001 >nul
setlocal EnableExtensions
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

cd /d "%~dp0"
title KiwiTape - Servidor Local

set "PY_CMD="
set "NEED_PYTHON=0"
set "NEED_FFMPEG=0"

rem 1. Buscar entorno local .venv primero, luego Python del sistema
if exist "%~dp0.venv\Scripts\python.exe" (
    set "PY_CMD=%~dp0.venv\Scripts\python.exe"
)

if not defined PY_CMD (
    for /f "delims=" %%P in ('where py 2^>nul') do (
        if not defined PY_CMD set "PY_CMD=%%P"
    )
)

if not defined PY_CMD (
    for /f "delims=" %%P in ('where python 2^>nul') do (
        if not defined PY_CMD set "PY_CMD=%%P"
    )
)

if not defined PY_CMD (
    if exist "%LOCALAPPDATA%\Python\bin\python.exe" set "PY_CMD=%LOCALAPPDATA%\Python\bin\python.exe"
)

if not defined PY_CMD (
    if exist "%LOCALAPPDATA%\Microsoft\WindowsApps\py.exe" set "PY_CMD=%LOCALAPPDATA%\Microsoft\WindowsApps\py.exe"
)

rem 2. Verificar rapidamente (sin importar librerias pesadas) si Python tiene los modulos instalados
if not defined PY_CMD (
    set "NEED_PYTHON=1"
) else (
    "%PY_CMD%" -c "import importlib.util, sys; mods=('fastapi','uvicorn','yt_dlp','mutagen','PIL','rapidfuzz','ytmusicapi','requests','webview','cryptography','segno'); sys.exit(0 if all(importlib.util.find_spec(m) for m in mods) else 1)" >nul 2>&1
    if errorlevel 1 set "NEED_PYTHON=1"
)

rem 3. Verificar si FFmpeg esta disponible (bin\, PATH o rutas comunes)
set "HAS_FFMPEG=0"
if exist "%~dp0bin\ffmpeg.exe" set "HAS_FFMPEG=1"
if "%HAS_FFMPEG%"=="0" (
    where ffmpeg >nul 2>&1
    if not errorlevel 1 set "HAS_FFMPEG=1"
)
if "%HAS_FFMPEG%"=="0" (
    if exist "C:\ffmpeg\bin\ffmpeg.exe" set "HAS_FFMPEG=1"
)
if "%HAS_FFMPEG%"=="0" set "NEED_FFMPEG=1"

rem 4. Si falta Python/librerias o FFmpeg, ejecutar bootstrap portable automatico
if "%NEED_PYTHON%"=="1" goto :do_bootstrap
if "%NEED_FFMPEG%"=="1" goto :do_bootstrap
goto :launch

:do_bootstrap
set "BS_ARGS="
if "%NEED_PYTHON%"=="1" set "BS_ARGS=%BS_ARGS% -NeedPython"
if "%NEED_FFMPEG%"=="1" set "BS_ARGS=%BS_ARGS% -NeedFFmpeg"
echo [KiwiTape] Configurando entorno portable automaticamente (solo la primera vez)...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\bootstrap.ps1" %BS_ARGS%
if errorlevel 1 (
    echo.
    echo [ERROR] No se pudo completar la configuracion automatica. Revisa tu conexion a internet.
    pause
    exit /b 1
)
if exist "%~dp0.venv\Scripts\python.exe" (
    set "PY_CMD=%~dp0.venv\Scripts\python.exe"
)

:launch
if not defined PY_CMD (
    echo [ERROR] No se encontro el interprete de Python tras la configuracion.
    pause
    exit /b 1
)

rem Si se pasa --browser o --headless, mantener consola visible; si no, lanzar pythonw sin ventana CMD
set "USE_CONSOLE=0"
for %%A in (%*) do (
    if /I "%%~A"=="--browser" set "USE_CONSOLE=1"
    if /I "%%~A"=="--headless" set "USE_CONSOLE=1"
    if /I "%%~A"=="--no-browser" set "USE_CONSOLE=1"
)

set "PYW_CMD="
for %%F in ("%PY_CMD%") do (
    if exist "%%~dpFpythonw.exe" set "PYW_CMD=%%~dpFpythonw.exe"
    if not defined PYW_CMD if exist "%%~dpFpyw.exe" set "PYW_CMD=%%~dpFpyw.exe"
)

if "%USE_CONSOLE%"=="0" if defined PYW_CMD (
    start "" "%PYW_CMD%" "%~dp0main.py" %*
    exit /b 0
)

"%PY_CMD%" "%~dp0main.py" %*
if errorlevel 1 (
    echo.
    echo [KiwiTape] El servidor finalizo con un error.
    pause
)
endlocal
