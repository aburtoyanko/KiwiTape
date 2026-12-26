@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $desktop = [Environment]::GetFolderPath('Desktop'); $lnk = Join-Path $desktop 'KiwiTape.lnk'; $sc = $ws.CreateShortcut($lnk); $root = (Get-Location).Path; $exe = Join-Path $root 'KiwiTape.exe'; $mainPy = Join-Path $root 'main.py'; $vbs = Join-Path $root 'scripts\launch_kiwitape.vbs'; $q = [char]34; $pyw = ''; $venvPyw = Join-Path $root '.venv\Scripts\pythonw.exe'; if (Test-Path $venvPyw) { $pyw = $venvPyw } else { foreach ($cmd in @('py','python')) { try { $pyExe = (& $cmd -c 'import sys; print(sys.executable)' 2>$null | Select-Object -First 1); if ($pyExe) { $cand = Join-Path (Split-Path $pyExe.Trim()) 'pythonw.exe'; if (Test-Path $cand) { $pyw = $cand; break } } } catch {} } }; if (Test-Path $exe) { $sc.TargetPath = $exe; $sc.Arguments = '' } elseif ($pyw) { $sc.TargetPath = $pyw; $sc.Arguments = $q + $mainPy + $q } elseif (Test-Path $vbs) { $sc.TargetPath = Join-Path $env:WINDIR 'System32\wscript.exe'; $sc.Arguments = '//B ' + $q + $vbs + $q } else { $sc.TargetPath = Join-Path $root 'Iniciar_KiwiTape.bat'; $sc.Arguments = '' }; $sc.WorkingDirectory = $root; $sc.WindowStyle = 1; $sc.Description = 'KiwiTape - Descarga y Metadatos MP3'; $ico = Join-Path $root 'static\icons\kiwitape.ico'; $sc.IconLocation = if (Test-Path $ico) { $ico } else { 'shell32.dll,116' }; $sc.Save(); Write-Host ('Acceso directo actualizado en: ' + $lnk); Write-Host ('Destino: ' + $sc.TargetPath + ' ' + $sc.Arguments)"

if errorlevel 1 (
    echo [ERROR] No se pudo crear el acceso directo.
    pause
    exit /b 1
)
endlocal
