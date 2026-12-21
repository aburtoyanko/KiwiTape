@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $desktop = [Environment]::GetFolderPath('Desktop'); $lnk = Join-Path $desktop 'KiwiTape.lnk'; $sc = $ws.CreateShortcut($lnk); $sc.TargetPath = Join-Path (Get-Location).Path 'Iniciar_KiwiTape.bat'; $sc.WorkingDirectory = (Get-Location).Path; $sc.Description = 'KiwiTape - Descarga y Metadatos MP3'; $ico = Join-Path (Get-Location).Path 'static\icons\kiwitape.ico'; $sc.IconLocation = if (Test-Path $ico) { $ico } else { 'shell32.dll,116' }; $sc.Save(); Write-Host ('Acceso directo creado en: ' + $lnk)"

if errorlevel 1 (
    echo [ERROR] No se pudo crear el acceso directo.
    pause
    exit /b 1
)
endlocal
