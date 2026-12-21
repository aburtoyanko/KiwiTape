"""KiwiTape — Servidor local FastAPI + Uvicorn + SSE."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from core.downloader import download_youtube_to_mp3, find_ffmpeg_dir, validate_youtube_url
from core.jobs import JobManager
from core.metadata import manual_search, resolve_folder
from core.paths import APP_DIR, RESOURCE_DIR, is_frozen
from core.tagger import apply_and_verify, delete_tracks_files, get_cover_bytes, is_safe_public_url

BASE_DIR = APP_DIR
STATIC_DIR = RESOURCE_DIR / "static"

SESSION_TOKEN = secrets.token_urlsafe(24)
ALLOWED_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}

app = FastAPI(title="KiwiTape", version="1.1.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

jobs = JobManager(max_workers=3)
_uvicorn_server: Optional[uvicorn.Server] = None
_shutdown_requested = False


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
            or request.headers.get("x-dp3-token")
            or request.query_params.get("token")
            or ""
        )
        if not secrets.compare_digest(provided, SESSION_TOKEN):
            return JSONResponse(status_code=401, content={"detail": "Token de sesión inválido o ausente."})

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


class DownloadRequest(BaseModel):
    url: str = Field(..., min_length=4)
    folder: str = Field(..., min_length=1)
    quality: str = Field(default="auto")
    skip_duplicates: bool = Field(default=True)
    no_playlist: bool = Field(default=False)


class DeleteTracksRequest(BaseModel):
    folder: str = Field(..., min_length=1)
    filenames: List[str] = Field(..., min_length=1)


class ResolveRequest(BaseModel):
    folder: str = Field(..., min_length=1)
    artist: str = Field(default="")
    filenames: Optional[List[str]] = Field(default=None)


class ApplyRequest(BaseModel):
    folder: str = Field(..., min_length=1)
    tracks: List[Dict[str, Any]]


class FolderRequest(BaseModel):
    path: str = Field(..., min_length=1)


class PickFolderRequest(BaseModel):
    initial_dir: str = Field(default="")


def _default_music_dir() -> str:
    home = Path.home()
    for cand in (home / "Music", home / "Desktop", home):
        if cand.exists():
            return str(cand)
    return str(home)


@app.get("/")
def index() -> HTMLResponse:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    meta_tag = f'<meta name="kiwitape-token" content="{SESSION_TOKEN}" />'
    html = html.replace("</head>", f"  {meta_tag}\n</head>", 1)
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
        "version": "1.1.0",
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
    """Abre el diálogo nativo de Windows en un subproceso limpio (compatible con .py y .exe)."""
    init = req.initial_dir.strip() if req.initial_dir else _default_music_dir()
    if not Path(init).exists():
        init = _default_music_dir()

    cmd = [sys.executable, "--pick-folder", init] if is_frozen() else [sys.executable, str(Path(__file__).resolve()), "--pick-folder", init]
    try:
        out = subprocess.check_output(
            cmd,
            text=True,
            encoding="utf-8",
            timeout=180,
        ).strip()
    except subprocess.TimeoutExpired:
        return {"cancelled": True, "path": "", "mp3_count": 0}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"No se pudo abrir el selector de carpetas: {exc}")

    if not out:
        return {"cancelled": True, "path": "", "mp3_count": 0}

    p = Path(out)
    mp3_count = len(list(p.glob("*.mp3"))) if p.exists() and p.is_dir() else 0
    return {"cancelled": False, "path": str(p), "mp3_count": mp3_count}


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
        ),
    )
    return {"job_id": job.job_id}


@app.post("/api/delete-tracks")
def delete_tracks(req: DeleteTracksRequest) -> Dict[str, Any]:
    try:
        return delete_tracks_files(req.folder, req.filenames)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/resolve")
def start_resolve(req: ResolveRequest) -> Dict[str, Any]:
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
        lambda j: resolve_folder(str(p), req.artist, j, filenames=req.filenames),
    )
    return {"job_id": job.job_id}


@app.post("/api/apply")
def start_apply(req: ApplyRequest) -> Dict[str, Any]:
    if not req.tracks:
        raise HTTPException(status_code=400, detail="No se recibieron canciones para aplicar.")
    job = jobs.create_and_run(
        "apply",
        lambda j: apply_and_verify(req.folder, req.tracks, j),
    )
    return {"job_id": job.job_id}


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
    results = manual_search(q, artist_hint=artist)
    return {"query": q, "results": results}


@app.get("/api/cover-preview")
def cover_preview(
    url: str = Query(default=""),
    is_yt: bool = Query(default=False),
    vid: str = Query(default=""),
    size: int = Query(default=240, ge=64, le=600),
) -> Response:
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


@app.post("/api/shutdown")
def shutdown_server() -> Dict[str, Any]:
    global _shutdown_requested
    _shutdown_requested = True

    def _stop() -> None:
        time.sleep(0.35)
        if _uvicorn_server is not None:
            _uvicorn_server.should_exit = True
        else:
            os._exit(0)

    threading.Thread(target=_stop, daemon=True).start()
    return {"ok": True, "message": "Servidor detenido."}


def _is_kiwitape_running(host: str, port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/api/health", timeout=1.0) as r:
            data = json.loads(r.read().decode("utf-8"))
            return data.get("app") == "KiwiTape"
    except Exception:
        return False


def _pick_free_port(host: str, preferred: int) -> int:
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            if s.connect_ex((host, port)) != 0:
                return port
    return preferred


def main() -> None:
    global _uvicorn_server
    parser = argparse.ArgumentParser(description="KiwiTape Local Web App")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open-browser", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--pick-folder", dest="pick_folder_dir", default=None)
    args = parser.parse_args()

    # Subproceso limpio para diálogo nativo de carpetas (funciona en .py y en .exe)
    if args.pick_folder_dir is not None:
        print(_run_native_folder_dialog(args.pick_folder_dir))
        return

    # En modo ejecutable (.exe), abrir el navegador por defecto salvo que se pase --no-browser
    should_open = (args.open_browser or is_frozen()) and not args.no_browser

    # Si KiwiTape ya está abierto en el puerto preferido, solo abrir la pestaña
    if _is_kiwitape_running(args.host, args.port):
        url = f"http://{args.host}:{args.port}"
        print(f"KiwiTape ya está ejecutándose en {url}")
        if should_open:
            webbrowser.open(url)
        return

    port = _pick_free_port(args.host, args.port)
    url = f"http://{args.host}:{port}"
    print(f"\n  KiwiTape iniciado en: {url}")
    print("  Cierra esta ventana o usa el botón 'Cerrar servidor' en la web para salir.\n")

    if should_open:
        def _open_when_ready() -> None:
            for _ in range(40):
                if _is_kiwitape_running(args.host, port):
                    webbrowser.open(url)
                    return
                time.sleep(0.15)
            webbrowser.open(url)

        threading.Thread(target=_open_when_ready, daemon=True).start()

    config = uvicorn.Config(app, host=args.host, port=port, log_level="warning")
    _uvicorn_server = uvicorn.Server(config)
    _uvicorn_server.run()

    if _shutdown_requested:
        print("\n  Servidor cerrado: Puedes cerrar esta ventana (Cierre automático en 15 segundos)\n", flush=True)
        try:
            time.sleep(15)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
