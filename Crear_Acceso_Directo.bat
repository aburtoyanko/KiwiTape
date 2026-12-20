@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $desktop = [Environment]::GetFolderPath('Desktop'); $lnk = Join-Path $desktop 'DownloadP3.lnk'; $sc = $ws.CreateShortcut($lnk); $sc.TargetPath = Join-Path (Get-Location).Path 'Iniciar_DownloadP3.bat'; $sc.WorkingDirectory = (Get-Location).Path; $sc.Description = 'DownloadP3 - Descarga y Metadatos MP3'; $sc.IconLocation = 'shell32.dll,116'; $sc.Save(); Write-Host ('Acceso directo creado en: ' + $lnk)"

if errorlevel 1 (
    echo [ERROR] No se pudo crear el acceso directo.
    pause
    exit /b 1
)
endlocal
