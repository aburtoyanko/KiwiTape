<#
  bootstrap.ps1 — Instalador portable automatico de KiwiTape (sin permisos de administrador)
  - Si falta Python o las librerias: descarga uv portable en .tools\, crea Python 3.12 en .venv\ e instala requirements.txt.
  - Si falta FFmpeg: descarga FFmpeg Essentials portable y extrae ffmpeg.exe + ffprobe.exe en bin\.
#>

param(
    [switch]$NeedPython,
    [switch]$NeedFFmpeg
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$RootDir = Split-Path -Parent $PSScriptRoot
$ToolsDir = Join-Path $RootDir ".tools"
$VenvDir = Join-Path $RootDir ".venv"
$BinDir = Join-Path $RootDir "bin"
$ReqFile = Join-Path $RootDir "requirements.txt"

function Ensure-Uv {
    $uvExe = Join-Path $ToolsDir "uv.exe"
    if (Test-Path -LiteralPath $uvExe) {
        return $uvExe
    }
    New-Item -ItemType Directory -Path $ToolsDir -Force | Out-Null
    $zipPath = Join-Path $ToolsDir "uv.zip"
    $uvUrl = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
    Write-Host "[KiwiTape] Descargando gestor portable uv (no requiere instalar Python)..."
    Invoke-WebRequest -Uri $uvUrl -OutFile $zipPath -UseBasicParsing
    Expand-Archive -LiteralPath $zipPath -DestinationPath $ToolsDir -Force
    Remove-Item -LiteralPath $zipPath -Force -ErrorAction SilentlyContinue
    if (-not (Test-Path -LiteralPath $uvExe)) {
        $found = Get-ChildItem -LiteralPath $ToolsDir -Filter "uv.exe" -Recurse | Select-Object -First 1
        if ($found) {
            Copy-Item -LiteralPath $found.FullName -Destination $uvExe -Force
        }
    }
    if (-not (Test-Path -LiteralPath $uvExe)) {
        throw "No se pudo extraer uv.exe."
    }
    return $uvExe
}

function Ensure-PortablePythonAndDeps {
    $uvExe = Ensure-Uv
    $venvPy = Join-Path $VenvDir "Scripts\python.exe"

    # Guardar el Python descargado por uv dentro de .tools\python para portabilidad total
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $ToolsDir "python"
    $env:UV_CACHE_DIR = Join-Path $ToolsDir "uv-cache"

    if (-not (Test-Path -LiteralPath $venvPy)) {
        Write-Host "[KiwiTape] Descargando Python 3.12 portable y creando entorno .venv..."
        & $uvExe venv --python 3.12 --python-preference managed $VenvDir
        if ($LASTEXITCODE -ne 0) {
            throw "Fallo la creacion del entorno portable con uv."
        }
    }

    Write-Host "[KiwiTape] Instalando dependencias desde requirements.txt..."
    & $uvExe pip install --python $venvPy -r $ReqFile
    if ($LASTEXITCODE -ne 0) {
        throw "Fallo la instalacion de dependencias Python."
    }
    Write-Host "[KiwiTape] Entorno Python portable listo."
}

function Ensure-PortableFFmpeg {
    $ffExe = Join-Path $BinDir "ffmpeg.exe"
    $fpExe = Join-Path $BinDir "ffprobe.exe"
    if ((Test-Path -LiteralPath $ffExe) -and (Test-Path -LiteralPath $fpExe)) {
        return
    }
    New-Item -ItemType Directory -Path $BinDir -Force | Out-Null
    $tmpDir = Join-Path $ToolsDir "ffmpeg_tmp"
    if (Test-Path -LiteralPath $tmpDir) { Remove-Item -LiteralPath $tmpDir -Recurse -Force }
    New-Item -ItemType Directory -Path $tmpDir -Force | Out-Null

    $zipPath = Join-Path $tmpDir "ffmpeg.zip"
    $ffUrl = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
    Write-Host "[KiwiTape] FFmpeg no detectado. Descargando FFmpeg portable en bin\ (solo una vez)..."
    try {
        Invoke-WebRequest -Uri $ffUrl -OutFile $zipPath -UseBasicParsing
        Write-Host "[KiwiTape] Extrayendo ffmpeg.exe y ffprobe.exe..."
        Expand-Archive -LiteralPath $zipPath -DestinationPath $tmpDir -Force
        $foundFf = Get-ChildItem -LiteralPath $tmpDir -Filter "ffmpeg.exe" -Recurse | Select-Object -First 1
        $foundFp = Get-ChildItem -LiteralPath $tmpDir -Filter "ffprobe.exe" -Recurse | Select-Object -First 1
        if ($foundFf) { Copy-Item -LiteralPath $foundFf.FullName -Destination $ffExe -Force }
        if ($foundFp) { Copy-Item -LiteralPath $foundFp.FullName -Destination $fpExe -Force }
        Write-Host "[KiwiTape] FFmpeg portable listo en bin\."
    } catch {
        Write-Warning "[KiwiTape] No se pudo descargar FFmpeg automaticamente: $_. Podras etiquetar carpetas locales o instalarlo con: winget install Gyan.FFmpeg"
    } finally {
        Remove-Item -LiteralPath $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Ensure-PortableDeno {
    $denoExe = Join-Path $BinDir "deno.exe"
    if ((Test-Path -LiteralPath $denoExe) -or (Get-Command deno -ErrorAction SilentlyContinue) -or (Get-Command node -ErrorAction SilentlyContinue)) {
        return
    }
    New-Item -ItemType Directory -Path $BinDir -Force | Out-Null
    $tmpDir = Join-Path $ToolsDir "deno_tmp"
    if (Test-Path -LiteralPath $tmpDir) { Remove-Item -LiteralPath $tmpDir -Recurse -Force }
    New-Item -ItemType Directory -Path $tmpDir -Force | Out-Null

    $zipPath = Join-Path $tmpDir "deno.zip"
    $denoUrl = "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip"
    Write-Host "[KiwiTape] Descargando runtime JS portable (Deno) en bin\ para evitar bloqueos 403 de YouTube..."
    try {
        Invoke-WebRequest -Uri $denoUrl -OutFile $zipPath -UseBasicParsing
        Expand-Archive -LiteralPath $zipPath -DestinationPath $tmpDir -Force
        $foundDeno = Get-ChildItem -LiteralPath $tmpDir -Filter "deno.exe" -Recurse | Select-Object -First 1
        if ($foundDeno) { Copy-Item -LiteralPath $foundDeno.FullName -Destination $denoExe -Force }
        Write-Host "[KiwiTape] Deno portable listo en bin\."
    } catch {
        Write-Warning "[KiwiTape] No se pudo descargar Deno automaticamente: $_"
    } finally {
        Remove-Item -LiteralPath $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

if ($NeedPython) {
    Ensure-PortablePythonAndDeps
}

if ($NeedFFmpeg) {
    Ensure-PortableFFmpeg
}

Ensure-PortableDeno
