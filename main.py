"""KiwiTape — Servidor local FastAPI + Uvicorn + SSE."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from core.jobs import JobManager
from core.paths import APP_DIR, RESOURCE_DIR, find_ffmpeg_dir, is_frozen

try:
    import uvicorn
    from fastapi import FastAPI, HTTPException, Query, Request
    from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
    from fastapi.staticfiles import StaticFiles
    from pydantic import BaseModel, Field
except ImportError:
    if not is_frozen() and os.name == "nt":
        _bat = APP_DIR / "Iniciar_KiwiTape.bat"
        if _bat.exists():
            subprocess.Popen(
                ["cmd.exe", "/c", str(_bat)],
                cwd=str(APP_DIR),
                creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010),
            )
            sys.exit(0)
    raise

BASE_DIR = APP_DIR
STATIC_DIR = RESOURCE_DIR / "static"

SESSION_TOKEN = secrets.token_urlsafe(24)
ALLOWED_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
ALLOWED_EXTERNAL_URLS = {
    "https://ko-fi.com/kiwiaburto",
    "https://github.com/aburtoyanko/KiwiTape",
}

app = FastAPI(title="KiwiTape", version="1.3.1")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

jobs = JobManager(max_workers=3)
_lan_sync: Any = None
_lan_sync_lock = threading.Lock()
_uvicorn_server: Optional[uvicorn.Server] = None
_desktop_window: Any = None
_shutdown_requested = False
_subprocess_patched = False
_single_instance_mutex: Any = None


def _get_lan_sync() -> Any:
    global _lan_sync
    if _lan_sync is None:
        with _lan_sync_lock:
            if _lan_sync is None:
                from core.lan_sync import LanSyncManager

                _lan_sync = LanSyncManager()
    return _lan_sync


def _stop_lan_sync_if_running() -> None:
    if _lan_sync is not None:
        try:
            _lan_sync.stop()
        except Exception:
            pass


def _extract_hostname(host_header: str) -> str:
    h = (host_header or "").strip().lower()
    if h.startswith("["):
        return h[1:].split("]", 1)[0]
    return h.split(":", 1)[0]


@app.middleware("http")
async def local_security_middleware(request: Request, call_next):
    # 1. Bloquear DNS Rebinding validando estrictamente la cabecera Host
    host_name = _extract_hostname(request.headers.get("host", ""))
    if host_name not in ALLOWED_LOCAL_HOSTS:
        return JSONResponse(status_code=403, content={"detail": "Host no permitido."})

    # 2. Bloquear solicitudes cross-origin (CSRF) si el navegador envía Origin
    origin = request.headers.get("origin")
    if origin:
        parsed_origin = urlparse(origin)
        if parsed_origin.scheme != "http" or (parsed_origin.hostname or "").lower() not in ALLOWED_LOCAL_HOSTS:
            return JSONResponse(status_code=403, content={"detail": "Origen no permitido."})

    # 3. Exigir token aleatorio de sesión en todos los endpoints /api/* (salvo /api/health)
    path = request.url.path
    if path.startswith("/api/") and path != "/api/health":
        provided = (
            request.headers.get("x-kiwitape-token")
            or request.query_params.get("token")
            or ""
        )
        if not secrets.compare_digest(provided, SESSION_TOKEN):
            return JSONResponse(status_code=401, content={"detail": "Token de sesión inválido o ausente."})

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if path in ("/static/app.js", "/static/styles.css"):
        response.headers["Cache-Control"] = "no-store"
    return response


class DownloadRequest(BaseModel):
    url: str = Field(..., min_length=4)
    folder: str = Field(..., min_length=1)
    quality: str = Field(default="auto")
    skip_duplicates: bool = Field(default=True)
    no_playlist: bool = Field(default=False)
    create_playlist_subfolder: bool = Field(default=True)
    generate_m3u8_now: bool = Field(default=False)


class DeleteTracksRequest(BaseModel):
    folder: str = Field(..., min_length=1)
    filenames: List[str] = Field(..., min_length=1)


class ResolveRequest(BaseModel):
    folder: str = Field(..., min_length=1)
    artist: str = Field(default="")
    filenames: Optional[List[str]] = Field(default=None)
    track_hints: Optional[Dict[str, Dict[str, Any]]] = Field(default=None)


class ApplyRequest(BaseModel):
    folder: str = Field(..., min_length=1)
    tracks: List[Dict[str, Any]]
    generate_m3u8: bool = Field(default=False)
    playlist_name: str = Field(default="")


class FolderRequest(BaseModel):
    path: str = Field(..., min_length=1)


class PickFolderRequest(BaseModel):
    initial_dir: str = Field(default="")


class ExternalUrlRequest(BaseModel):
    url: str = Field(..., min_length=8)


class SpotifyMatchRequest(BaseModel):
    url: str = Field(..., min_length=8)


class BatchDownloadItem(BaseModel):
    video_id: str = Field(..., min_length=6, max_length=20)
    title: str = Field(default="")
    artist: str = Field(default="")
    album: str = Field(default="")
    duration: float = Field(default=0.0)


class BatchDownloadRequest(BaseModel):
    items: List[BatchDownloadItem] = Field(..., min_length=1)
    folder: str = Field(..., min_length=1)
    quality: str = Field(default="auto")
    playlist_title: str = Field(default="")
    is_playlist: bool = Field(default=True)
    create_playlist_subfolder: bool = Field(default=True)
    generate_m3u8_now: bool = Field(default=False)


class LanSyncStartRequest(BaseModel):
    folder: str = Field(..., min_length=1)
    preferred_ip: str = Field(default="")


class LanSyncSelectIpRequest(BaseModel):
    ip: str = Field(..., min_length=7)


def _default_music_dir() -> str:
    home = Path.home()
    for cand in (home / "Music", home / "Desktop", home):
        if cand.exists():
            return str(cand)
    return str(home)


def _static_asset_ver(filename: str) -> str:
    try:
        return str((STATIC_DIR / filename).stat().st_mtime_ns)
    except OSError:
        return SESSION_TOKEN[:8]


@app.get("/")
def index() -> HTMLResponse:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    meta_tag = f'<meta name="kiwitape-token" content="{SESSION_TOKEN}" />'
    html = html.replace("</head>", f"  {meta_tag}\n</head>", 1)
    html = html.replace('href="/static/styles.css"', f'href="/static/styles.css?v={_static_asset_ver("styles.css")}"', 1)
    html = html.replace('src="/static/app.js"', f'src="/static/app.js?v={_static_asset_ver("app.js")}"', 1)
    return HTMLResponse(content=html, headers={"Cache-Control": "no-store"})


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    ico = STATIC_DIR / "icons" / "kiwitape-favicon.ico"
    if ico.exists():
        return Response(
            content=ico.read_bytes(),
            media_type="image/x-icon",
            headers={"Cache-Control": "public, max-age=86400"},
        )
    return Response(status_code=204)


@app.get("/api/health")
def health() -> Dict[str, Any]:
    """Comprobación pública mínima (sin exponer rutas locales)."""
    ff = find_ffmpeg_dir()
    return {
        "ok": True,
        "app": "KiwiTape",
        "version": "1.3.1",
        "ffmpeg_ready": bool(ff),
    }


@app.get("/api/config")
def app_config() -> Dict[str, Any]:
    """Configuración protegida con token de sesión."""
    ff = find_ffmpeg_dir()
    return {
        "ok": True,
        "ffmpeg_ready": bool(ff),
        "default_folder": _default_music_dir(),
    }


@app.get("/api/folder-info")
def folder_info(path: str = Query(..., min_length=1)) -> Dict[str, Any]:
    p = Path(path).expanduser()
    exists = p.exists() and p.is_dir()
    mp3s = sorted(p.glob("*.mp3"), key=lambda x: x.name.lower()) if exists else []
    return {
        "path": str(p.resolve()) if exists else str(p),
        "exists": exists,
        "mp3_count": len(mp3s),
        "sample": [x.name for x in mp3s[:5]],
    }


def _run_native_folder_dialog(initial_dir: str) -> str:
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    selected = filedialog.askdirectory(
        title="Seleccionar carpeta de música",
        initialdir=initial_dir,
    )
    root.destroy()
    return selected or ""


@app.post("/api/pick-folder")
def pick_folder(req: PickFolderRequest) -> Dict[str, Any]:
    """Abre el diálogo nativo de Windows (vía pywebview si hay ventana activa, o subproceso limpio)."""
    init = req.initial_dir.strip() if req.initial_dir else _default_music_dir()
    if not Path(init).exists():
        init = _default_music_dir()

    # 1. En modo ventana nativa pywebview, usar el diálogo nativo sin abrir subprocesos
    if _desktop_window is not None:
        try:
            import webview  # type: ignore

            dialog_type = getattr(getattr(webview, "FileDialog", None), "FOLDER", getattr(webview, "FOLDER_DIALOG", 20))
            res = _desktop_window.create_file_dialog(dialog_type, directory=init)
            if not res:
                return {"cancelled": True, "path": "", "mp3_count": 0}
            selected = res[0] if isinstance(res, (list, tuple)) else str(res)
            selected = (selected or "").strip()
            if not selected:
                return {"cancelled": True, "path": "", "mp3_count": 0}
            p = Path(selected)
            mp3_count = len(list(p.glob("*.mp3"))) if p.exists() and p.is_dir() else 0
            return {"cancelled": False, "path": str(p), "mp3_count": mp3_count}
        except Exception:
            pass

    # 2. Fallback: subproceso limpio (compatible con .py y .exe, sin consola negra en Windows)
    cmd = [sys.executable, "--pick-folder", init] if is_frozen() else [sys.executable, str(Path(__file__).resolve()), "--pick-folder", init]
    popen_kwargs: Dict[str, Any] = {
        "text": True,
        "encoding": "utf-8",
        "timeout": 180,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    try:
        out = subprocess.check_output(cmd, **popen_kwargs).strip()
    except subprocess.TimeoutExpired:
        return {"cancelled": True, "path": "", "mp3_count": 0}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"No se pudo abrir el selector de carpetas: {exc}")

    if not out:
        return {"cancelled": True, "path": "", "mp3_count": 0}

    p = Path(out)
    mp3_count = len(list(p.glob("*.mp3"))) if p.exists() and p.is_dir() else 0
    return {"cancelled": False, "path": str(p), "mp3_count": mp3_count}


@app.post("/api/open-external")
def open_external_url(req: ExternalUrlRequest) -> Dict[str, Any]:
    """Abre un enlace externo verificado en el navegador del sistema (útil en modo ventana WebView2)."""
    target = (req.url or "").strip().rstrip("/")
    allowed = {u.rstrip("/") for u in ALLOWED_EXTERNAL_URLS}
    if target not in allowed:
        raise HTTPException(status_code=400, detail="URL externa no permitida.")
    try:
        webbrowser.open(target)
        return {"ok": True}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/open-folder")
def open_folder(req: FolderRequest) -> Dict[str, Any]:
    p = Path(req.path).expanduser().resolve()
    if not p.exists() or not p.is_dir():
        raise HTTPException(status_code=404, detail="La carpeta no existe.")
    try:
        if os.name == "nt":
            norm_path = os.path.normpath(str(p))
            explorer = Path(os.environ.get("WINDIR", r"C:\Windows")) / "explorer.exe"
            if explorer.exists():
                subprocess.Popen([str(explorer), norm_path])
            else:
                os.startfile(norm_path)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(p)])
        return {"ok": True}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/download")
def start_download(req: DownloadRequest) -> Dict[str, Any]:
    from core.downloader import download_youtube_to_mp3, validate_youtube_url

    try:
        safe_url = validate_youtube_url(req.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    job = jobs.create_and_run(
        "download",
        lambda j: download_youtube_to_mp3(
            safe_url,
            req.folder,
            req.quality,
            j,
            skip_duplicates=req.skip_duplicates,
            no_playlist=req.no_playlist,
            create_playlist_subfolder=req.create_playlist_subfolder,
            generate_m3u8_now=req.generate_m3u8_now,
        ),
    )
    return {"job_id": job.job_id}


@app.post("/api/spotify/match")
def start_spotify_match(req: SpotifyMatchRequest) -> Dict[str, Any]:
    from core.spotify import match_spotify_to_youtube, parse_spotify_url

    try:
        parse_spotify_url(req.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    job = jobs.create_and_run("spotify_match", lambda j: match_spotify_to_youtube(req.url, j))
    return {"job_id": job.job_id}


@app.post("/api/download-batch")
def start_download_batch(req: BatchDownloadRequest) -> Dict[str, Any]:
    from core.downloader import download_youtube_batch

    raw_items = [item.model_dump() for item in req.items]
    job = jobs.create_and_run(
        "download_batch",
        lambda j: download_youtube_batch(
            raw_items,
            req.folder,
            req.quality,
            j,
            playlist_title=req.playlist_title,
            is_playlist=req.is_playlist,
            create_playlist_subfolder=req.create_playlist_subfolder,
            generate_m3u8_now=req.generate_m3u8_now,
        ),
    )
    return {"job_id": job.job_id}


@app.post("/api/delete-tracks")
def delete_tracks(req: DeleteTracksRequest) -> Dict[str, Any]:
    from core.tagger import delete_tracks_files

    try:
        return delete_tracks_files(req.folder, req.filenames)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/resolve")
def start_resolve(req: ResolveRequest) -> Dict[str, Any]:
    from core.metadata import resolve_folder

    p = Path(req.folder).expanduser()
    if not p.exists() or not p.is_dir():
        raise HTTPException(status_code=400, detail=f"La carpeta no existe: {req.folder}")
    if req.filenames is not None:
        wanted = {Path(name).name.lower() for name in req.filenames if (name or "").strip()}
        matched = [f for f in p.glob("*.mp3") if f.name.lower() in wanted]
        if not matched:
            raise HTTPException(status_code=400, detail="No se encontraron los archivos .mp3 descargados en esta sesión.")
    elif not list(p.glob("*.mp3")):
        raise HTTPException(status_code=400, detail="No se encontraron archivos .mp3 en esa carpeta.")
    job = jobs.create_and_run(
        "resolve",
        lambda j: resolve_folder(str(p), req.artist, j, filenames=req.filenames, track_hints=req.track_hints),
    )
    return {"job_id": job.job_id}


@app.post("/api/apply")
def start_apply(req: ApplyRequest) -> Dict[str, Any]:
    from core.tagger import apply_and_verify

    if not req.tracks:
        raise HTTPException(status_code=400, detail="No se recibieron canciones para aplicar.")
    job = jobs.create_and_run(
        "apply",
        lambda j: apply_and_verify(
            req.folder,
            req.tracks,
            j,
            generate_m3u8=req.generate_m3u8,
            playlist_name=req.playlist_name,
        ),
    )
    return {"job_id": job.job_id}


@app.post("/api/jobs/reset")
def reset_jobs() -> Dict[str, Any]:
    """Cancela cualquier tarea activa en curso y limpia la cola/estado de trabajos en memoria."""
    cancelled = jobs.reset_all()
    return {"ok": True, "cancelled": cancelled}


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> Dict[str, Any]:
    cancelled = jobs.cancel_job(job_id)
    return {"ok": True, "cancelled": cancelled}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> Dict[str, Any]:
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Trabajo no encontrado.")
    return job.snapshot()


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str) -> StreamingResponse:
    if not jobs.get(job_id):
        raise HTTPException(status_code=404, detail="Trabajo no encontrado.")

    async def event_generator():
        async for ev in jobs.stream_events(job_id):
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/search")
def search_alternatives(q: str = Query(..., min_length=1), artist: str = Query(default="")) -> Dict[str, Any]:
    from core.metadata import manual_search

    results = manual_search(q, artist_hint=artist)
    return {"query": q, "results": results}


@app.get("/api/cover-preview")
def cover_preview(
    url: str = Query(default=""),
    is_yt: bool = Query(default=False),
    vid: str = Query(default=""),
    size: int = Query(default=240, ge=64, le=600),
) -> Response:
    from core.tagger import get_cover_bytes, is_safe_public_url

    if url and not is_safe_public_url(url):
        raise HTTPException(status_code=400, detail="URL de portada no permitida.")
    data = get_cover_bytes(url=url, is_yt=is_yt, vid=vid, size=size)
    if not data:
        raise HTTPException(status_code=404, detail="Portada no disponible")
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.post("/api/lan-sync/start")
def start_lan_sync(req: LanSyncStartRequest) -> Dict[str, Any]:
    """Inicia un micro-servidor HTTPS temporal de solo lectura para envío local por Wi-Fi."""
    try:
        return _get_lan_sync().start(req.folder, preferred_ip=req.preferred_ip)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"No se pudo iniciar el envío por Wi-Fi: {exc}")


@app.post("/api/lan-sync/select-ip")
def select_lan_sync_ip(req: LanSyncSelectIpRequest) -> Dict[str, Any]:
    try:
        return _get_lan_sync().select_ip(req.ip)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/lan-sync/status")
def get_lan_sync_status() -> Dict[str, Any]:
    if _lan_sync is None:
        return {"active": False, "state": "stopped"}
    return _lan_sync.status()


@app.post("/api/lan-sync/stop")
def stop_lan_sync() -> Dict[str, Any]:
    if _lan_sync is None:
        return {"ok": True, "active": False, "state": "stopped"}
    return _lan_sync.stop()


@app.post("/api/shutdown")
def shutdown_server() -> Dict[str, Any]:
    global _shutdown_requested
    _shutdown_requested = True
    _stop_lan_sync_if_running()

    def _stop() -> None:
        time.sleep(0.35)
        if _uvicorn_server is not None:
            _uvicorn_server.should_exit = True
        else:
            os._exit(0)

    threading.Thread(target=_stop, daemon=True).start()
    return {"ok": True, "message": "Servidor detenido."}


def _is_port_free(host: str, port: int) -> bool:
    """Comprueba en ~0.2 ms si un puerto local está libre usando bind() (evita el retardo de 1s de connect() en Windows)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def _is_kiwitape_running(host: str, port: int) -> bool:
    if _is_port_free(host, port):
        return False
    try:
        import urllib.request

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://{host}:{port}/api/health", timeout=0.6) as r:
            data = json.loads(r.read().decode("utf-8"))
            return data.get("app") == "KiwiTape"
    except Exception:
        return False


def _pick_free_port(host: str, preferred: int) -> int:
    for port in range(preferred, preferred + 20):
        if _is_port_free(host, port):
            return port
    return preferred


def _acquire_single_instance_mutex(name: str = "Local\\KiwiTapeDesktopAppMutex") -> bool:
    """Adquiere un mutex de instancia única en Windows. Devuelve False si otra instancia ya está activa o arrancando."""
    global _single_instance_mutex
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        handle = kernel32.CreateMutexW(None, False, name)
        last_err = ctypes.get_last_error()
        if handle:
            _single_instance_mutex = handle
            if last_err == 183:  # ERROR_ALREADY_EXISTS
                return False
    except Exception:
        pass
    return True


def _warmup_heavy_modules() -> None:
    """Precarga módulos pesados en segundo plano una vez mostrada la ventana para que el primer clic responda al instante."""
    try:
        import core.downloader  # noqa: F401
        import core.metadata  # noqa: F401
        import core.tagger  # noqa: F401
    except Exception:
        pass


def _is_windowless() -> bool:
    return sys.stdout is None or sys.stderr is None


def _setup_windowless_logging() -> Path:
    """Redirige stdout/stderr a archivo cuando no hay consola (PyInstaller console=False / pythonw)."""
    logs_dir = APP_DIR / "cache" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / "kiwitape.log"
    if sys.stdout is None or sys.stderr is None:
        stream = open(log_path, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = stream
        if sys.stderr is None:
            sys.stderr = stream
    return log_path


def _patch_windows_subprocesses() -> None:
    """Evita que ffmpeg.exe / deno.exe abran ventanas CMD fugaces en Windows sin consola."""
    global _subprocess_patched
    if _subprocess_patched or os.name != "nt":
        return
    create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    create_new_console = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
    detached = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    orig_init = subprocess.Popen.__init__

    def _silent_popen_init(self, args, *p_args, **kwargs):
        exe_name = ""
        if isinstance(args, (list, tuple)) and args:
            exe_name = str(args[0]).lower()
        elif isinstance(args, str):
            exe_name = args.lower()

        if "explorer.exe" not in exe_name:
            flags = int(kwargs.get("creationflags", 0) or 0)
            if not (flags & (create_new_console | detached)):
                kwargs["creationflags"] = flags | create_no_window
        return orig_init(self, args, *p_args, **kwargs)

    subprocess.Popen.__init__ = _silent_popen_init  # type: ignore[method-assign]
    _subprocess_patched = True


def _set_windows_app_id(app_id: str = "KiwiTape.Desktop.App") -> None:
    """Asigna un AppUserModelID propio para que la barra de tareas muestre el ícono de KiwiTape y no el de Python."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def _apply_window_icon_win(icon_path: Path, title: str = "KiwiTape") -> None:
    """Aplica ICON_BIG y ICON_SMALL vía Win32 WM_SETICON para la barra de tareas, Alt+Tab y barra de título."""
    if os.name != "nt" or not icon_path.exists():
        return
    try:
        user32 = ctypes.windll.user32
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x00000010
        WM_SETICON = 0x0080
        ICON_SMALL = 0
        ICON_BIG = 1

        user32.LoadImageW.restype = ctypes.c_void_p
        user32.FindWindowW.restype = ctypes.c_void_p
        user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]

        hicon_big = user32.LoadImageW(None, str(icon_path), IMAGE_ICON, 256, 256, LR_LOADFROMFILE)
        if not hicon_big:
            hicon_big = user32.LoadImageW(None, str(icon_path), IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
        hicon_small = user32.LoadImageW(None, str(icon_path), IMAGE_ICON, 32, 32, LR_LOADFROMFILE)

        for _ in range(40):
            hwnd = user32.FindWindowW(None, title)
            if hwnd:
                if hicon_big:
                    user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hicon_big)
                if hicon_small:
                    user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon_small)
                return
            time.sleep(0.1)
    except Exception:
        pass


def _find_window_win(title: str = "KiwiTape") -> Optional[int]:
    """Busca el HWND (64-bit safe) de una ventana por título exacto en Windows."""
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.windll.user32
        user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        user32.FindWindowW.restype = ctypes.c_void_p
        hwnd = user32.FindWindowW(None, title)
        return int(hwnd) if hwnd else None
    except Exception:
        return None


def _bring_window_to_front_win(title: str = "KiwiTape", wait_attempts: int = 1) -> bool:
    """Asegura que la ventana de KiwiTape quede visible y en primer plano en Windows (64-bit safe)."""
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.ShowWindow.restype = ctypes.c_bool
        user32.IsIconic.argtypes = [ctypes.c_void_p]
        user32.IsIconic.restype = ctypes.c_bool
        user32.BringWindowToTop.argtypes = [ctypes.c_void_p]
        user32.BringWindowToTop.restype = ctypes.c_bool
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.SetForegroundWindow.restype = ctypes.c_bool

        for _ in range(max(1, wait_attempts)):
            hwnd = _find_window_win(title)
            if hwnd:
                # SW_RESTORE (9) si está minimizada; SW_SHOWNORMAL (1) si nació oculta o detrás
                user32.ShowWindow(hwnd, 9 if user32.IsIconic(hwnd) else 1)
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
                return True
            if wait_attempts > 1:
                time.sleep(0.08)
    except Exception:
        pass
    return False


def _focus_existing_window_win(title: str = "KiwiTape") -> bool:
    """Trae al frente una ventana de KiwiTape ya abierta en Windows."""
    return _bring_window_to_front_win(title, wait_attempts=1)


def _show_fatal_error_dialog(message: str, log_path: Optional[Path] = None) -> None:
    """Muestra un aviso nativo en Windows si ocurre un error fatal sin consola visible."""
    if os.name == "nt" and (_is_windowless() or is_frozen()):
        try:
            detail = message
            if log_path:
                detail = f"{message}\n\nDetalle registrado en:\n{log_path}"
            ctypes.windll.user32.MessageBoxW(0, detail, "KiwiTape — Error al iniciar", 0x10)
        except Exception:
            pass


def _wait_until_server_ready(
    host: str,
    port: int,
    timeout_sec: float = 8.0,
    server: Optional[uvicorn.Server] = None,
    server_thread: Optional[threading.Thread] = None,
) -> bool:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if server is not None and getattr(server, "started", False):
            return True
        if server_thread is not None and not server_thread.is_alive():
            return False
        if server is None and _is_kiwitape_running(host, port):
            return True
        time.sleep(0.025)
    return _is_kiwitape_running(host, port)


def main() -> None:
    global _uvicorn_server, _desktop_window
    log_path = _setup_windowless_logging()

    parser = argparse.ArgumentParser(description="KiwiTape — Aplicación de escritorio y servidor local")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--headless", action="store_true", help="Ejecuta solo el servidor HTTP sin interfaz (CI/scripts)")
    parser.add_argument("--browser", action="store_true", help="Abre KiwiTape en el navegador web en lugar de ventana nativa")
    parser.add_argument("--open-browser", action="store_true", help="Alias retrocompatible de --browser")
    parser.add_argument("--no-browser", action="store_true", help="Alias retrocompatible de --headless")
    parser.add_argument("--pick-folder", dest="pick_folder_dir", default=None)
    args = parser.parse_args()

    # Subproceso limpio para diálogo nativo de carpetas (funciona en .py y en .exe)
    if args.pick_folder_dir is not None:
        print(_run_native_folder_dialog(args.pick_folder_dir))
        return

    headless_mode = bool(args.headless or args.no_browser)
    browser_mode = bool(args.browser or args.open_browser) and not headless_mode
    desktop_mode = not headless_mode and not browser_mode

    if desktop_mode or _is_windowless() or is_frozen():
        _patch_windows_subprocesses()

    # En modo escritorio, garantizar instancia única para evitar colisiones de arranque ([WinError 10048])
    if desktop_mode and not _acquire_single_instance_mutex():
        # Otra instancia ya está abierta o terminando de abrirse: esperar brevemente y traerla al frente
        for _ in range(35):
            if _focus_existing_window_win("KiwiTape"):
                return
            time.sleep(0.15)
        if _is_kiwitape_running(args.host, args.port):
            webbrowser.open(f"http://{args.host}:{args.port}")
            return

    # Si KiwiTape ya está ejecutándose en el puerto preferido, enfocar ventana o abrir pestaña
    if _is_kiwitape_running(args.host, args.port):
        url = f"http://{args.host}:{args.port}"
        if desktop_mode and _focus_existing_window_win("KiwiTape"):
            return
        print(f"KiwiTape ya está ejecutándose en {url}")
        if not headless_mode:
            webbrowser.open(url)
        return

    port = _pick_free_port(args.host, args.port)
    url = f"http://{args.host}:{port}"

    # Usar log_config=None cuando no hay consola para evitar crashes de Uvicorn con stdout=None
    uvicorn_kwargs: Dict[str, Any] = {
        "host": args.host,
        "port": port,
        "log_level": "warning",
    }
    if _is_windowless() or is_frozen() or desktop_mode:
        uvicorn_kwargs["log_config"] = None

    config = uvicorn.Config(app, **uvicorn_kwargs)
    _uvicorn_server = uvicorn.Server(config)

    # Modo headless (CI / smoke test / scripts)
    if headless_mode:
        print(f"KiwiTape iniciado en modo headless: {url}", flush=True)
        _uvicorn_server.run()
        return

    # Modo ventana de escritorio nativa (pywebview / WebView2, sin ventana de CMD)
    if desktop_mode:
        server_thread = threading.Thread(target=_uvicorn_server.run, daemon=True, name="kiwitape-uvicorn")
        server_thread.start()

        if not _wait_until_server_ready(
            args.host,
            port,
            timeout_sec=8.0,
            server=_uvicorn_server,
            server_thread=server_thread,
        ):
            _show_fatal_error_dialog("El servidor local de KiwiTape tardó demasiado en responder.", log_path)
            _uvicorn_server.should_exit = True
            return

        try:
            _set_windows_app_id("KiwiTape.Desktop.App")
            import webview  # type: ignore

            storage_dir = APP_DIR / "cache" / "webview"
            storage_dir.mkdir(parents=True, exist_ok=True)
            icon_path = STATIC_DIR / "icons" / "kiwitape.ico"

            _desktop_window = webview.create_window(
                "KiwiTape",
                f"{url}/?mode=desktop",
                width=1240,
                height=840,
                min_size=(920, 620),
                background_color="#11100f",
                text_select=True,
            )
            if _desktop_window is not None:
                def _on_shown() -> None:
                    threading.Thread(
                        target=_bring_window_to_front_win,
                        args=("KiwiTape", 15),
                        daemon=True,
                    ).start()
                    if icon_path.exists():
                        threading.Thread(
                            target=_apply_window_icon_win,
                            args=(icon_path, "KiwiTape"),
                            daemon=True,
                        ).start()
                    threading.Thread(target=_warmup_heavy_modules, daemon=True).start()

                try:
                    _desktop_window.events.shown += _on_shown
                except Exception:
                    pass

            start_kwargs: Dict[str, Any] = {
                "private_mode": False,
                "storage_path": str(storage_dir),
            }
            if os.name == "nt":
                start_kwargs["gui"] = "edgechromium"
            if icon_path.exists():
                start_kwargs["icon"] = str(icon_path)

            webview.start(**start_kwargs)
            _desktop_window = None
            _stop_lan_sync_if_running()
            jobs.reset_all()
            _uvicorn_server.should_exit = True
            if _single_instance_mutex and os.name == "nt":
                try:
                    ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(_single_instance_mutex))
                except Exception:
                    pass
            server_thread.join(timeout=0.4)
            os._exit(0)
        except Exception as exc:
            _desktop_window = None
            print(f"[KiwiTape] No se pudo abrir ventana WebView2 ({exc}). Usando navegador como respaldo.", flush=True)
            webbrowser.open(url)
            try:
                while server_thread.is_alive():
                    server_thread.join(timeout=0.5)
            except KeyboardInterrupt:
                _uvicorn_server.should_exit = True
            return

    # Modo navegador web clásico (--browser)
    print(f"\n  KiwiTape iniciado en: {url}")
    print("  Cierra esta ventana o usa el botón 'Cerrar servidor' en la web para salir.\n")

    def _open_when_ready() -> None:
        _wait_until_server_ready(args.host, port, timeout_sec=6.0)
        webbrowser.open(url)

    threading.Thread(target=_open_when_ready, daemon=True).start()
    _uvicorn_server.run()

    if _shutdown_requested and not _is_windowless():
        print("\n  Servidor cerrado: Puedes cerrar esta ventana (Cierre automático en 15 segundos)\n", flush=True)
        try:
            time.sleep(15)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log_f = _setup_windowless_logging()
        traceback.print_exc()
        _show_fatal_error_dialog(f"Ocurrió un error inesperado: {exc}", log_f)
        raise
