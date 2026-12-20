# DownloadP3

Aplicación web local autocontenida (**FastAPI + Uvicorn + HTML/CSS/JS**) para descargar canciones o playlists de YouTube a MP3, resolver sus **metadatos oficiales** con revisión visual, incrustar **portadas cuadradas 600×600 JPEG** en **ID3v2.3 (UTF-16)** y renombrar limpiamente cada pista a `Título.mp3`, optimizada para **Auxio (Android)** y el **Explorador de Windows**.

**No necesitas instalar Python manualmente para usarla en Windows.**

---

## Cómo usar DownloadP3 (sin instalar Python)

### Opción 1 — Ejecutable listo (`DownloadP3.exe`, recomendado para usuarios finales)
1. Ve a la pestaña **Releases** de este repositorio y descarga **`DownloadP3-Windows.zip`**.
2. Descomprime el ZIP y haz doble clic en **`DownloadP3.exe`**.
   - Ya incluye Python 3.12, todas las librerías y **FFmpeg** integrados.
   - Se abrirá automáticamente en tu navegador (`http://127.0.0.1:8765`).
   - *(Si Windows SmartScreen muestra un aviso porque el `.exe` no tiene firma comercial, pulsa **Más información → Ejecutar de todas formas**).*

### Opción 2 — Desde el código fuente con auto-instalación portable (`.bat`)
1. Descarga el ZIP del repositorio (**Code → Download ZIP**) o clónalo.
2. Haz doble clic en **`Iniciar_DownloadP3.bat`**.
   - **Si tu PC no tiene Python:** el lanzador descarga automáticamente `uv` portable en `.tools\`, configura **Python 3.12 portable** en `.venv\` e instala las librerías sin permisos de administrador ni modificar tu sistema.
   - **Si tu PC no tiene FFmpeg:** descarga automáticamente `ffmpeg.exe` y `ffprobe.exe` de forma portable en `bin\`.
   - *(Solo la primera vez tarda ~30–60 s con conexión a internet; los siguientes inicios son instantáneos).*
3. *(Opcional)* Ejecuta **`Crear_Acceso_Directo.bat`** para crear el acceso directo **`DownloadP3`** en tu Escritorio.

---

## Dependencias necesarias (detalle completo)

Todas las dependencias siguientes se instalan **automáticamente** en la Opción 1 (ya vienen dentro del `.exe`) y en la Opción 2 (al abrir `Iniciar_DownloadP3.bat`). Esta tabla documenta exactamente qué necesita el programa para quienes deseen auditarlo o ejecutarlo manualmente:

### 1. Dependencias externas del sistema
| Dependencia | Obligatoria para | Cómo se obtiene |
| :--- | :--- | :--- |
| **Windows 10 / 11 (64-bit)** | Entorno de ejecución | Sistema operativo. |
| **FFmpeg** (`ffmpeg.exe` + `ffprobe.exe`) | **Solo descargar desde YouTube** (convierte el audio descargado a MP3). No se necesita si solo vas a etiquetar carpetas locales. | Automático en `bin\` con `Iniciar_DownloadP3.bat` o incluido en `DownloadP3-Windows.zip`. Manual: `winget install Gyan.FFmpeg`. |
| **Python 3.10+** *(solo modo desarrollador)* | Ejecutar `main.py` manualmente sin usar `.bat` ni `.exe`. | Automático (Python 3.12 portable vía `uv`) al usar `Iniciar_DownloadP3.bat`. |

### 2. Dependencias de Python (`requirements.txt`)
| Paquete | Versión mínima | Para qué lo usa DownloadP3 |
| :--- | :---: | :--- |
| **`fastapi`** | `>=0.115.0` | Servidor local HTTP, endpoints REST y streaming de progreso en tiempo real (SSE). |
| **`uvicorn`** | `>=0.23.0` | Motor ASGI ligero que ejecuta el servidor local en `127.0.0.1:8765`. |
| **`yt-dlp`** | `>=2025.1.1` | Descarga de canciones/playlists de YouTube y filtrado previo de duplicados. |
| **`mutagen`** | `>=1.47.0` | Lectura de duración exacta y escritura de etiquetas **ID3v2.3 (UTF-16)** sin recodificar el audio. |
| **`pillow`** | `>=10.0.0` | Recorte automático de barras negras en miniaturas de YouTube y normalización de portadas a **600×600 JPEG**. |
| **`requests`** | `>=2.31.0` | Consultas HTTP a **iTunes Search/Lookup API**, **Deezer API** y descarga de portadas (sin API keys). |
| **`rapidfuzz`** | `>=3.9.0` | Comparación difusa de títulos, artistas y detección tolerante a errores tipográficos en Modo Discografía. |
| **`ytmusicapi`** | `>=1.8.0` | Identificación oficial de pistas a partir del ID `[XXXXXXXXXXX]` de YouTube. |

### 3. Módulos estándar incluidos con Python (sin instalación adicional)
- **`tkinter`**: diálogo nativo de Windows para seleccionar carpetas (*Explorar...*).
- **`ctypes`**: envío seguro de canciones borradas a la **Papelera de Reciclaje de Windows** (`SHFileOperationW`).

---

## Características principales

- **Descarga desde YouTube (`yt-dlp` + `FFmpeg`):**
  - Playlists completas o canciones individuales con progreso en tiempo real.
  - Calidad por defecto **Auto (≥192k · Mejor VBR V0 disponible)** + presets `192 / 256 / 320 kbps`.
  - **Filtro anti-duplicados** integrado para omitir canciones repetidas (Single + Álbum con distinto ID) antes de descargar.
- **Resolución inteligente de metadatos oficiales (sin API keys):**
  - Cascada **YouTube Music → iTunes Search/Lookup → Deezer**, penalizando *Greatest Hits* y recopilatorios.
  - **Modo Discografía oficial** opcional por Artista / OST (con tolerancia a errores tipográficos).
- **Revisión visual previa (*Dry-Run*):**
  - Vista previa de portadas, edición en línea y alertas (`Recopilatorio`, `Álbum YouTube`, `Colisión`, `Duración`).
  - Modal **Ver alternativas** con búsqueda manual en vivo en iTunes y Deezer.
  - Botón **Enviar a YouTube** (`Álbum: YouTube` + `Artista del álbum: Various Artists` + miniatura recortada).
  - Botón **Eliminar** por canción y **Eliminar duplicados** en un clic (envía los archivos a la Papelera de Reciclaje).
- **Etiquetado sin pérdida de calidad y verificación automática:**
  - **ID3v2.3 (UTF-16)** sin letras (`USLT`) ni recodificación, portadas **600×600 JPEG**, renombrado limpio a `Título.mp3`, verificación automática `N / N OK` y aviso sonoro al finalizar cada etapa.

> **Tip para Auxio (Android):** al copiar la carpeta al celular, abre Auxio y ejecuta **Actualizar / Reindexar biblioteca** para ver todas las portadas y álbumes agrupados correctamente por `Album Artist (TPE2)`.

---

## Seguridad local

- **Solo escucha en `127.0.0.1`** (inaccesible desde tu red Wi-Fi o internet).
- **Token aleatorio por sesión (`X-DP3-Token`) + validación estricta de `Host` y `Origin`:** protege todos los endpoints locales contra CSRF y ataques de *DNS Rebinding* desde otras pestañas del navegador.
- **Lista blanca de YouTube** en `/api/download` (solo `youtube.com`, `youtu.be` y `music.youtube.com`) y **protección anti-SSRF** en `/api/cover-preview` (solo IPs públicas HTTPS/HTTP y límite de 10 MB).
- **Sin credenciales ni cookies:** las consultas se hacen de forma anónima y los archivos eliminados en revisión se envían a la **Papelera de Reciclaje de Windows**.

---

## Uso para desarrolladores y generación de Releases (`.exe`)

### Ejecución manual (si ya tienes Python y FFmpeg)
```powershell
py -m pip install -r requirements.txt
py main.py --open-browser
```

### Publicar una nueva versión con `DownloadP3.exe` automáticamente (GitHub Actions)
El repositorio incluye `DownloadP3.spec` y el workflow `.github/workflows/build-release.yml`. Para generar y publicar automáticamente **`DownloadP3-Windows.zip`** (con `DownloadP3.exe` + `ffmpeg.exe` + `ffprobe.exe` probados en Windows):
- Crea un tag con formato `v*` (por ejemplo `v1.0.0`) desde GitHub (**Releases → Draft a new release → Choose a tag: `v1.0.0` → Publish**) o ejecuta manualmente **Actions → Build Windows Release → Run workflow**.

---

## Estructura del proyecto

```text
DownloadP3/
├── Iniciar_DownloadP3.bat             # Lanzador doble clic (auto-descarga Python portable + FFmpeg si faltan)
├── Crear_Acceso_Directo.bat           # Crea acceso directo en el Escritorio de cualquier PC Windows
├── DownloadP3.spec                    # Configuración PyInstaller para compilar DownloadP3.exe
├── main.py                            # Servidor FastAPI + Uvicorn + SSE + selector nativo de carpetas
├── requirements.txt                   # Dependencias Python documentadas
├── scripts/
│   └── bootstrap.ps1                  # Bootstrap portable (uv + Python 3.12 + FFmpeg sin permisos admin)
├── .github/workflows/
│   └── build-release.yml              # Compilación automática de DownloadP3-Windows.zip en GitHub Releases
├── core/
│   ├── paths.py                       # Resolución de rutas compatible con script .py y ejecutable .exe
│   ├── downloader.py                  # Descarga YouTube -> MP3 (yt-dlp + FFmpeg + anti-duplicados)
│   ├── metadata.py                    # Resolución YTMusic + iTunes + Deezer + alternativas + alertas
│   ├── tagger.py                      # Portadas 600x600, ID3v2.3 UTF-16, borrado a Papelera y verificación
│   └── jobs.py                        # Cola de tareas asíncronas con streaming SSE
└── static/
    ├── index.html                     # Interfaz SPA de 3 pasos
    ├── styles.css                     # Estilos oscuros modernos
    ├── app.js                         # Lógica frontend, SSE y edición interactiva
    └── notify.mp3                     # Sonido de notificación al finalizar etapas
```
