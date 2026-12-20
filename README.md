# DownloadP3

Aplicación web local autocontenida (FastAPI + Uvicorn + interfaz moderna en HTML/CSS/JS) para descargar canciones/playlists de YouTube a MP3, resolver sus metadatos oficiales con vista previa interactiva, incrustar portadas **600×600 JPEG** en **ID3v2.3 (UTF-16)** y renombrar limpiamente a `Título.mp3` (optimizada para **Auxio en Android** y Windows).

## Inicio rápido
- Haz doble clic en **`Iniciar_DownloadP3.bat`** (o en el acceso directo **`DownloadP3`** en tu Escritorio).
- Se abrirá automáticamente tu navegador en `http://127.0.0.1:8765`.
- Puedes detener el servidor en cualquier momento con el botón **Cerrar servidor** arriba a la derecha.

## Cómo usar DownloadP3 en otro computador (Portabilidad)
1. Copia toda la carpeta `DownloadP3` al nuevo PC (puedes omitir la subcarpeta `cache\` y `.venv\` si existen).
2. Asegúrate de tener instalado:
   - **Python 3.10+** (marcando *"Add Python to PATH"*).
   - **FFmpeg** (solo necesario para descargar de YouTube): ejecuta `winget install Gyan.FFmpeg` en PowerShell, o simplemente coloca `ffmpeg.exe` y `ffprobe.exe` dentro de una subcarpeta `bin\` aquí mismo.
3. Haz doble clic en **`Iniciar_DownloadP3.bat`**: si en el nuevo PC faltan librerías de Python, el lanzador crea automáticamente un entorno `.venv` local e instala `requirements.txt`.
4. *(Opcional)* Ejecuta **`Crear_Acceso_Directo.bat`** para crear el acceso directo **DownloadP3** en el Escritorio del nuevo PC.
