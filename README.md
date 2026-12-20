# DownloadP3

Aplicación web local autocontenida (**FastAPI + Uvicorn + HTML/CSS/JS**) para descargar canciones o playlists de YouTube a MP3, resolver sus **metadatos oficiales** con revisión visual, incrustar **portadas cuadradas 600×600 JPEG** en **ID3v2.3 (UTF-16)** y renombrar limpiamente cada pista a `Título.mp3`, optimizada para **Auxio (Android)** y el **Explorador de Windows**.

---

## Características principales

- **Descarga desde YouTube (`yt-dlp` + `FFmpeg`):**
  - Soporta playlists completas y canciones individuales con progreso en vivo (SSE).
  - Calidad por defecto **Auto (≥192k · Mejor VBR V0 disponible)** más presets `192 / 256 / 320 kbps`.
  - **Filtro anti-duplicados** integrado para omitir canciones repetidas (Single + Álbum con distinto ID) antes de descargar.
- **Resolución inteligente de metadatos oficiales (sin API keys):**
  - Consulta en cascada **YouTube Music (`ytmusicapi`)**, **iTunes Search/Lookup API** y **Deezer API**.
  - **Modo Discografía oficial** opcional por Artista / OST (con tolerancia a pequeños errores tipográficos).
  - Penaliza recopilatorios (*Greatest Hits*, *Very Best*, *Varios Artistas*) para priorizar siempre el álbum original de estudio.
- **Revisión visual previa (*Dry-Run*):**
  - Vista previa de cada portada, edición en línea y detección automática de alertas (`Recopilatorio`, `Álbum YouTube`, `Colisión`, `Duración`).
  - Modal **Ver alternativas** con búsqueda manual en vivo en iTunes y Deezer.
  - Botón **Enviar a YouTube** (agrupa pistas exclusivas de YouTube bajo `Álbum: YouTube` + `Artista del álbum: Various Artists` y recorta barras negras de la miniatura).
  - Botón **Eliminar** por canción y **Eliminar duplicados** en un clic (envía los archivos a la Papelera de Reciclaje de Windows).
- **Etiquetado sin pérdida de calidad y verificación automática:**
  - Escribe etiquetas **ID3v2.3 (UTF-16)** mediante `mutagen` sin recodificar el audio y sin letras (`USLT`).
  - Normaliza portadas a **600×600 JPEG** con recorte automático de barras negras en miniaturas de YouTube.
  - Renombra a `Título.mp3`, valida el 100% de los archivos al terminar y reproduce un aviso sonoro al completar cada etapa.

---

## Requisitos

- **Windows 10 / 11**
- **Python 3.10+** (con *"Add Python to PATH"* marcado al instalar)
- **FFmpeg** *(solo necesario para descargar desde YouTube)*:
  ```powershell
  winget install Gyan.FFmpeg
  ```
  *(También puedes colocar `ffmpeg.exe` y `ffprobe.exe` dentro de una subcarpeta `bin\` en la raíz del proyecto).*

---

## Inicio rápido

1. Clona o descarga este repositorio.
2. Haz doble clic en **`Iniciar_DownloadP3.bat`**:
   - Si faltan dependencias de Python en el equipo, crea automáticamente un entorno `.venv` e instala `requirements.txt`.
   - Inicia el servidor local en `http://127.0.0.1:8765` y abre la interfaz en tu navegador.
3. *(Opcional)* Ejecuta **`Crear_Acceso_Directo.bat`** para crear un acceso directo **`DownloadP3`** en tu Escritorio.
4. Para detener la app, pulsa **Cerrar servidor** arriba a la derecha en la interfaz web.

---

## Flujo de uso (3 pasos)

1. **Origen:** pega una URL de YouTube (playlist o canción) o selecciona una carpeta local con archivos `.mp3` mediante el explorador nativo de Windows. Opcionalmente indica el **Artista / OST** para activar el modo discografía oficial.
2. **Revisión:** verifica portadas, corrige cualquier dato en línea, explora alternativas oficiales, envía pistas especiales al álbum `YouTube` o elimina duplicados en un clic.
3. **Resultado:** aplica etiquetas ID3v2.3, incrusta portadas 600×600, renombra los archivos a `Título.mp3` y revisa el reporte final de verificación (`N / N OK`).

> **Tip para Auxio (Android):** al copiar la carpeta al celular, abre Auxio y ejecuta **Actualizar / Reindexar biblioteca** para que cargue todas las portadas y muestre los álbumes agrupados correctamente por `Album Artist (TPE2)`.

---

## Estructura del proyecto

```text
DownloadP3/
├── Iniciar_DownloadP3.bat      # Lanzador doble clic (UTF-8, portátil, auto-instala .venv si hace falta)
├── Crear_Acceso_Directo.bat    # Crea acceso directo en el Escritorio de cualquier PC Windows
├── main.py                     # Servidor FastAPI + Uvicorn + SSE + selector nativo de carpetas
├── requirements.txt            # Dependencias Python
├── core/
│   ├── downloader.py           # Descarga YouTube -> MP3 (yt-dlp + FFmpeg + anti-duplicados)
│   ├── metadata.py             # Resolución YTMusic + iTunes + Deezer + alternativas + alertas
│   ├── tagger.py               # Portadas 600x600, ID3v2.3 UTF-16, borrado a Papelera y verificación
│   └── jobs.py                 # Cola de tareas asíncronas con streaming SSE
└── static/
    ├── index.html              # Interfaz SPA de 3 pasos
    ├── styles.css              # Estilos oscuros modernos
    ├── app.js                  # Lógica frontend, SSE y edición interactiva
    └── notify.mp3              # Sonido de notificación al finalizar etapas
```
