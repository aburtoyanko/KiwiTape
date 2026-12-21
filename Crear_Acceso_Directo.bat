@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $desktop = [Environment]::GetFolderPath('Desktop'); $lnk = Join-Path $desktop 'KiwiTape.lnk'; $sc = $ws.CreateShortcut($lnk); $root = (Get-Location).Path; $vbs = Join-Path $root 'scripts\launch_kiwitape.vbs'; $q = [char]34; if (Test-Path $vbs) { $sc.TargetPath = Join-Path $env:WINDIR 'System32\wscript.exe'; $sc.Arguments = '//B ' + $q + $vbs + $q } else { $sc.TargetPath = Join-Path $root 'Iniciar_KiwiTape.bat' }; $sc.WorkingDirectory = $root; $sc.Description = 'KiwiTape - Descarga y Metadatos MP3'; $ico = Join-Path $root 'static\icons\kiwitape.ico'; $sc.IconLocation = if (Test-Path $ico) { $ico } else { 'shell32.dll,116' }; $sc.Save(); Write-Host ('Acceso directo creado en: ' + $lnk)"

if errorlevel 1 (
    echo [ERROR] No se pudo crear el acceso directo.
    pause
    exit /b 1
)
endlocal
