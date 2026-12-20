@echo off
chcp 65001 >nul
setlocal EnableExtensions
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

cd /d "%~dp0"
title DownloadP3 - Servidor Local

set "PY_CMD="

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

if not defined PY_CMD (
    echo [ERROR] No se encontro Python 3 en este computador.
    echo Descargalo desde https://www.python.org/downloads/ marcando "Add Python to PATH".
    pause
    exit /b 1
)

rem Verificar si las dependencias ya estan disponibles; si faltan (PC nuevo), instalar en .venv local
"%PY_CMD%" -c "import fastapi, uvicorn, yt_dlp, mutagen, PIL, rapidfuzz, ytmusicapi, requests" >nul 2>&1
if errorlevel 1 (
    echo [DownloadP3] Primer inicio en este equipo: preparando entorno virtual .venv...
    if not exist "%~dp0.venv\Scripts\python.exe" (
        "%PY_CMD%" -m venv "%~dp0.venv"
        if errorlevel 1 (
            echo [ERROR] No se pudo crear el entorno virtual .venv.
            pause
            exit /b 1
        )
    )
    set "PY_CMD=%~dp0.venv\Scripts\python.exe"
    echo [DownloadP3] Instalando dependencias desde requirements.txt...
    "%PY_CMD%" -m pip install --upgrade pip >nul 2>&1
    "%PY_CMD%" -m pip install -r "%~dp0requirements.txt"
    if errorlevel 1 (
        echo [ERROR] Fallo la instalacion de dependencias. Revisa tu conexion a internet.
        pause
        exit /b 1
    )
)

"%PY_CMD%" "%~dp0main.py" --open-browser %*
if errorlevel 1 (
    echo.
    echo [DownloadP3] El servidor finalizo con un error.
    pause
)
endlocal
