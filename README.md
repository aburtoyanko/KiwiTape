<p align="center">
  <img src="static/icons/kiwitape-app-512.png" alt="KiwiTape" width="112" height="112" />
</p>

<h1 align="center">KiwiTape</h1>

<p align="center">
  Aplicación de escritorio local y autocontenida para Windows para descargar y organizar música en MP3 (YouTube, Spotify y carpetas locales) con <strong>metadatos oficiales</strong>, <strong>playlists <code>.m3u8</code></strong>, <strong>portadas cuadradas 600×600 JPEG</strong> y etiquetas <strong>ID3v2.3 (UTF-16)</strong> optimizadas para <strong>Auxio (Android)</strong> y el Explorador de Windows.
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/Licencia-GPLv3-3ea86d?style=flat-square" alt="Licencia GPLv3" /></a>
  <a href="https://ko-fi.com/kiwiaburto"><img src="https://img.shields.io/badge/Apoyar_en-Ko--fi-e09132?style=flat-square&logo=ko-fi&logoColor=white" alt="Apoyar en Ko-fi" /></a>
</p>

> *Anteriormente conocida como `DownloadP3`.* **No necesitas instalar Python manualmente para usarla en Windows.**

## Capturas

<p align="center">
  <img src="docs/screenshot-origin-dark.png" alt="KiwiTape — Paso 1: Origen (tema oscuro Consola Analógica)" width="900" />
</p>

<p align="center">
  <img src="docs/screenshot-review-light.png" alt="KiwiTape — Paso 2: Revisión previa con portadas 600×600 (tema claro Catálogo Discográfico)" width="900" />
</p>

---

## Cómo usar KiwiTape (sin instalar Python)

### Opción 1 — Ejecutable listo (`KiwiTape.exe`, recomendado para usuarios finales)
1. Ve a la pestaña **Releases** de este repositorio y descarga **`KiwiTape-Windows.zip`**.
2. Descomprime el ZIP y haz doble clic en **`KiwiTape.exe`**.
   - Ya incluye Python 3.12, todas las librerías, **FFmpeg** y **Deno** integrados.
   - Se abre directamente en su **propia ventana de escritorio nativa** (sin ventana negra de CMD) y al cerrarla el servidor local se detiene automáticamente.
   - *(Si prefieres abrirlo en tu navegador habitual, puedes ejecutar `KiwiTape.exe --browser`).*
   - *(Si Windows SmartScreen muestra un aviso porque el `.exe` no tiene firma comercial, pulsa **Más información → Ejecutar de todas formas**).*

### Opción 2 — Desde el código fuente con auto-instalación portable (`.bat`)
1. Descarga el ZIP del repositorio (**Code → Download ZIP**) o clónalo.
2. Haz doble clic en **`Iniciar_KiwiTape.bat`**.
   - **Si tu PC no tiene Python:** el lanzador descarga automáticamente `uv` portable en `.tools\`, configura **Python 3.12 portable** en `.venv\` e instala las librerías sin permisos de administrador ni modificar tu sistema.
   - **Si tu PC no tiene FFmpeg:** descarga automáticamente `ffmpeg.exe` y `ffprobe.exe` de forma portable en `bin\`.
   - *(Solo la primera vez tarda ~30–60 s con conexión a internet; los siguientes inicios son instantáneos).*
3. *(Opcional)* Ejecuta **`Crear_Acceso_Directo.bat`** para crear el acceso directo **`KiwiTape`** (con el ícono oficial) en tu Escritorio.

---

## Dependencias necesarias (detalle completo)

Todas las dependencias siguientes se instalan **automáticamente** en la Opción 1 (ya vienen dentro del `.exe`) y en la Opción 2 (al abrir `Iniciar_KiwiTape.bat`). Esta tabla documenta exactamente qué necesita el programa para quienes deseen auditarlo o ejecutarlo manualmente:

### 1. Dependencias externas del sistema
| Dependencia | Obligatoria para | Cómo se obtiene |
| :--- | :--- | :--- |
| **Windows 10 / 11 (64-bit)** | Entorno de ejecución | Sistema operativo. |
| **FFmpeg** (`ffmpeg.exe` + `ffprobe.exe`) | **Solo descargar desde YouTube** (convierte el audio descargado a MP3). No se necesita si solo vas a etiquetar carpetas locales. | Automático en `bin\` con `Iniciar_KiwiTape.bat` o incluido en `KiwiTape-Windows.zip`. Manual: `winget install Gyan.FFmpeg`. |
| **Python 3.10+** *(solo modo desarrollador)* | Ejecutar `main.py` manualmente sin usar `.bat` ni `.exe`. | Automático (Python 3.12 portable vía `uv`) al usar `Iniciar_KiwiTape.bat`. |

### 2. Dependencias de Python (`requirements.txt`)
| Paquete | Versión mínima | Para qué lo usa KiwiTape |
| :--- | :---: | :--- |
| **`fastapi`** | `>=0.115.0` | Servidor local HTTP, endpoints REST y streaming de progreso en tiempo real (SSE). |
| **`uvicorn`** | `>=0.23.0` | Motor ASGI ligero que ejecuta el servidor local en `127.0.0.1:8765`. |
| **`yt-dlp[default]`** | `>=2026.12.12` | Descarga de canciones/playlists de YouTube (incluye `yt-dlp-ejs` para retos JS) y filtrado previo de duplicados. |
| **`mutagen`** | `>=1.47.0` | Lectura de duración exacta y escritura de etiquetas **ID3v2.3 (UTF-16)** sin recodificar el audio. |
| **`pillow`** | `>=10.0.0` | Recorte automático de barras negras en miniaturas de YouTube y normalización de portadas a **600×600 JPEG**. |
| **`requests`** | `>=2.31.0` | Consultas HTTP a **iTunes Search/Lookup API**, **Deezer API**, vista pública de **Spotify** y descarga de portadas (sin API keys). |
| **`rapidfuzz`** | `>=3.9.0` | Comparación difusa de títulos, artistas, emparejamiento Spotify → YouTube y Modo Discografía. |
| **`ytmusicapi`** | `>=1.8.0` | Identificación oficial de pistas y búsqueda de equivalentes en YouTube Music para listas de Spotify. |
| **`pywebview`** | `>=5.3` | Ventana de escritorio nativa en Windows (Microsoft Edge WebView2) sin abrir ventana de CMD. |

### 3. Módulos estándar incluidos con Python (sin instalación adicional)
- **`tkinter`**: diálogo nativo de Windows para seleccionar carpetas (*Explorar...*).
- **`ctypes`**: envío seguro de canciones borradas a la **Papelera de Reciclaje de Windows** (`SHFileOperationW`).

---

## Características principales

- **Interfaz de escritorio nativa en Windows (sin ventana de CMD):**
  - Se ejecuta en su propia ventana (Microsoft Edge WebView2) con ícono KiwiTape y cierre automático del servidor al salir. Incluye fallback automático al navegador y flags `--browser` / `--headless`.
- **Descarga desde YouTube (`yt-dlp` + `FFmpeg` + `Deno`):**
  - Playlists completas, Mixes o canciones individuales con progreso en tiempo real.
  - **Selector inteligente de Mix / Playlist:** si pegas un enlace de una canción dentro de un Mix o lista, pregunta si quieres descargar solo esa canción o la lista completa.
  - Calidad por defecto **Auto (≥192k · Mejor VBR V0 disponible)** + presets `192 / 256 / 320 kbps`.
  - **Filtro anti-duplicados** integrado para omitir canciones repetidas (Single + Álbum con distinto ID) antes de descargar.
- **Compatibilidad con Spotify (sin API keys ni login):**
  - Pega enlaces públicos de **playlists** (hasta **100 canciones** por límite público de Spotify), **álbumes** o **canciones**.
  - **Emparejamiento previo en YouTube Music:** busca automáticamente el equivalente de cada pista validando título, artista y duración, y te permite revisar, elegir alternativas o pegar un enlace manual de YouTube *antes* de iniciar la descarga.
- **Organización de playlists con subcarpeta y archivo `.m3u8`:**
  - Opción configurable para crear una subcarpeta con el nombre de la playlist y generar un archivo `.m3u8` (UTF-8 sin BOM, rutas relativas limpias) junto a los MP3 ya renombrados en el orden original de la lista.
- **Resolución inteligente de metadatos oficiales (sin API keys):**
  - Cascada **YouTube Music → iTunes Search/Lookup → Deezer**, penalizando *Greatest Hits* y recopilatorios.
  - **Resolución acotada a la sesión:** al descargar, solo procesa las pistas recién descargadas sin mezclar archivos antiguos de tu carpeta de música.
  - **Modo Discografía oficial** opcional por Artista / OST (con tolerancia a errores tipográficos).
- **Revisión visual previa (*Dry-Run*) con tema oscuro y claro:**
  - Interfaz 100% offline (fuentes `IBM Plex Sans` y `IBM Plex Mono` incluidas) con modo oscuro (*Consola Analógica*) y modo claro (*Catálogo Discográfico*).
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
- **Token aleatorio por sesión (`X-KiwiTape-Token`) + validación estricta de `Host` y `Origin`:** protege todos los endpoints locales contra CSRF y ataques de *DNS Rebinding* desde otras pestañas del navegador.
- **Lista blanca estricta de YouTube y Spotify** en `/api/download` y `/api/spotify/match`, validación de IDs de video en `/api/download-batch`, lista blanca de enlaces externos en `/api/open-external`, y **protección anti-SSRF** en `/api/cover-preview` (solo IPs públicas HTTPS/HTTP y límite de 10 MB).
- **Sin credenciales ni cookies:** las consultas se hacen de forma anónima y los archivos eliminados en revisión se envían a la **Papelera de Reciclaje de Windows**.

---

## Apoya el proyecto

KiwiTape es software libre y gratuito. Si te ahorra horas organizando tu biblioteca de música offline, puedes invitarme un café en Ko-fi:

[![Apoyar en Ko-fi](https://img.shields.io/badge/Invitar_un_café_en-Ko--fi-e09132?style=for-the-badge&logo=ko-fi&logoColor=white)](https://ko-fi.com/kiwiaburto)

---

## Uso para desarrolladores y generación de Releases (`.exe`)

### Ejecución manual (si ya tienes Python y FFmpeg)
```powershell
py -m pip install -r requirements.txt
py main.py
```
*(Usa `py main.py --browser` para abrirlo en tu navegador o `py main.py --headless` para modo servidor puro).*

### Publicar una nueva versión con `KiwiTape.exe` automáticamente (GitHub Actions)
El repositorio incluye `KiwiTape.spec` y el workflow `.github/workflows/build-release.yml`. Para generar y publicar automáticamente **`KiwiTape-Windows.zip`** (con `KiwiTape.exe` + `ffmpeg.exe` + `ffprobe.exe` probados en Windows):
- Crea un tag con formato `v*` (por ejemplo `v1.1.0`) desde GitHub (**Releases → Draft a new release → Choose a tag: `v1.1.0` → Publish**) o ejecuta manualmente **Actions → Build Windows Release → Run workflow**.

---

## Licencia

Distribuido bajo la licencia **GNU General Public License v3.0 (GPLv3)**. Consulta el archivo [LICENSE](LICENSE) para más detalles.

---

## Estructura del proyecto

```text
KiwiTape/
├── Iniciar_KiwiTape.bat               # Lanzador doble clic (auto-descarga Python portable + FFmpeg si faltan)
├── Crear_Acceso_Directo.bat           # Crea acceso directo con ícono KiwiTape en el Escritorio de Windows
├── KiwiTape.spec                      # Configuración PyInstaller para compilar KiwiTape.exe
├── main.py                            # Servidor FastAPI + Uvicorn + SSE + selector nativo de carpetas
├── requirements.txt                   # Dependencias Python documentadas
├── scripts/
│   └── bootstrap.ps1                  # Bootstrap portable (uv + Python 3.12 + FFmpeg sin permisos admin)
├── .github/workflows/
│   └── build-release.yml              # Compilación automática de KiwiTape-Windows.zip en GitHub Releases
├── core/
│   ├── paths.py                       # Resolución de rutas compatible con script .py y ejecutable .exe
│   ├── downloader.py                  # Descarga YouTube -> MP3, lotes Spotify, subcarpetas y anti-duplicados
│   ├── spotify.py                     # Extractor público de Spotify (hasta 100 pistas) y match en YouTube Music
│   ├── metadata.py                    # Resolución YTMusic + iTunes + Deezer + alternativas + alertas
│   ├── tagger.py                      # Portadas 600x600, ID3v2.3 UTF-16, playlists .m3u8, Papelera y verificación
│   └── jobs.py                        # Cola de tareas asíncronas con streaming SSE
└── static/
    ├── index.html                     # Interfaz SPA de 3 pasos
    ├── styles.css                     # Sistema de diseño (Consola Analógica / Catálogo Discográfico)
    ├── app.js                         # Lógica frontend, SSE y edición interactiva
    ├── fonts/                         # Fuentes locales IBM Plex Sans y IBM Plex Mono (.woff2)
    ├── icons/                         # Íconos oficiales de KiwiTape (.ico y .png)
    └── notify.mp3                     # Sonido de notificación al finalizar etapas
```
