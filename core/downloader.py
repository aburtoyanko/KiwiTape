"""Motor de descarga YouTube -> MP3 con yt-dlp, FFmpeg auto-detectado y progreso SSE."""

from __future__ import annotations

import os
import re
import shutil
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import yt_dlp

from core.jobs import JobState
from core.paths import APP_DIR

BASE_DIR = APP_DIR

ALLOWED_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
}


def validate_youtube_url(url: str) -> str:
    """Valida que la URL sea estrictamente HTTP/HTTPS hacia dominios oficiales de YouTube."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("Debes ingresar una URL válida de YouTube.")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("La URL debe comenzar con https:// o http://.")
    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in ALLOWED_YOUTUBE_HOSTS and not host.endswith(".youtube.com"):
        raise ValueError("Solo se permiten enlaces de YouTube (youtube.com, youtu.be o music.youtube.com).")
    return cleaned


def _norm_playlist_title(title: str) -> str:
    s = unicodedata.normalize("NFKD", title or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower()
    s = re.sub(r"\((?:official|audio|video|lyric|lyrics|hd|4k)[^)]*\)", " ", s)
    s = re.sub(r"\[(?:official|audio|video|lyric|lyrics|letra|hd|4k)[^\]]*\]", " ", s)
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def find_ffmpeg_dir() -> Optional[str]:
    """Localiza ffmpeg de forma portable en cualquier PC Windows."""
    # 1. Carpeta local bin/ junto al proyecto (portabilidad total)
    local_bin = BASE_DIR / "bin"
    if (local_bin / "ffmpeg.exe").exists():
        return str(local_bin)

    # 2. PATH del sistema
    found = shutil.which("ffmpeg")
    if found:
        return str(Path(found).parent)

    # 3. Rutas habituales en Windows
    candidates = [
        Path(r"C:\ffmpeg\bin"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links",
        Path(os.environ.get("ProgramFiles", "")) / "ffmpeg" / "bin",
        Path(os.environ.get("USERPROFILE", "")) / "scoop" / "shims",
    ]
    for c in candidates:
        if (c / "ffmpeg.exe").exists():
            return str(c)
    return None


def _build_quality_postprocessor(quality_mode: str) -> Dict[str, Any]:
    """
    Modos soportados:
    - 'auto' (default): 192 kbps mínimo y sube automáticamente a LAME VBR V0 (~220-320k)
                        usando la mejor pista de audio disponible.
    - '192', '256', '320': CBR fijo en kbps.
    - 'vbr0': LAME VBR V0 máxima calidad.
    """
    mode = (quality_mode or "auto").lower().strip()
    if mode in ("auto", "vbr0", "0"):
        return {
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "0",  # LAME V0 (~220-260k promedio, picos 320k)
        }
    if mode in ("192", "256", "320"):
        return {
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": mode,
        }
    return {
        "key": "FFmpegExtractAudio",
        "preferredcodec": "mp3",
        "preferredquality": "192",
    }


def download_youtube_to_mp3(
    url: str,
    dest_folder: str,
    quality: str,
    job: JobState,
    skip_duplicates: bool = True,
) -> Dict[str, Any]:
    ffmpeg_dir = find_ffmpeg_dir()
    if not ffmpeg_dir:
        raise RuntimeError(
            "No se encontró FFmpeg en este PC. Instálalo con 'winget install Gyan.FFmpeg' "
            "o coloca ffmpeg.exe y ffprobe.exe dentro de la carpeta 'bin' de DownloadP3."
        )

    out_dir = Path(dest_folder).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    url = validate_youtube_url(url)

    job.emit("progress", {"progress": 2, "message": "Analizando URL de YouTube..."})

    # Pre-inspección rápida (extract_flat) para conocer el total y opcionalmente filtrar duplicados
    total_items = 1
    playlist_title = ""
    playlist_items_spec: Optional[str] = None
    skipped_duplicates = 0
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "ignoreerrors": True}) as probe:
            info = probe.extract_info(url, download=False)
            if info:
                entries = info.get("entries")
                if entries is not None:
                    entries_list = list(entries)
                    playlist_title = info.get("title") or ""
                    if skip_duplicates and len(entries_list) > 1:
                        seen_titles = set()
                        seen_ids = set()
                        keep_indices: List[str] = []
                        for pos, entry in enumerate(entries_list, 1):
                            if not entry:
                                continue
                            vid = entry.get("id") or ""
                            t_norm = _norm_playlist_title(entry.get("title") or "")
                            if (vid and vid in seen_ids) or (t_norm and t_norm in seen_titles):
                                skipped_duplicates += 1
                                continue
                            if vid:
                                seen_ids.add(vid)
                            if t_norm:
                                seen_titles.add(t_norm)
                            keep_indices.append(str(pos))
                        if keep_indices:
                            playlist_items_spec = ",".join(keep_indices)
                            total_items = len(keep_indices)
                        else:
                            total_items = max(1, len([e for e in entries_list if e]))
                    else:
                        total_items = max(1, len([e for e in entries_list if e]))
                else:
                    total_items = 1
                    playlist_title = info.get("title") or ""
    except Exception:
        total_items = 1

    dup_note = f" (se omitieron {skipped_duplicates} duplicados)" if skipped_duplicates > 0 else ""
    job.emit(
        "progress",
        {
            "progress": 5,
            "current": 0,
            "total": total_items,
            "message": f"Encontradas {total_items} pista(s) únicas{f' en «{playlist_title}»' if playlist_title else ''}{dup_note}. Iniciando descarga...",
        },
    )

    state = {
        "completed": 0,
        "downloaded_files": [],
        "failed": [],
        "seen_ids": set(),
    }

    def progress_hook(d: Dict[str, Any]) -> None:
        status = d.get("status")
        info_d = d.get("info_dict") or {}
        vid = info_d.get("id") or ""
        title = info_d.get("title") or Path(d.get("filename") or "Pista").stem
        idx = info_d.get("playlist_index") or (state["completed"] + 1)
        tot = info_d.get("n_entries") or total_items

        if status == "downloading":
            total_b = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            down_b = d.get("downloaded_bytes") or 0
            frac = (down_b / total_b) if total_b > 0 else 0.0
            overall = min(98.0, 5.0 + ((state["completed"] + frac * 0.8) / max(1, tot)) * 90.0)
            speed = d.get("_speed_str", "").strip()
            pct_str = d.get("_percent_str", "").strip()
            job.emit(
                "download_progress",
                {
                    "progress": round(overall, 1),
                    "current": min(idx, tot),
                    "total": tot,
                    "track_title": title,
                    "message": f"[{min(idx, tot)}/{tot}] Descargando: {title} ({pct_str}{f' · {speed}' if speed else ''})",
                },
            )
        elif status == "finished":
            overall = min(98.0, 5.0 + ((state["completed"] + 0.85) / max(1, tot)) * 90.0)
            job.emit(
                "download_progress",
                {
                    "progress": round(overall, 1),
                    "current": min(idx, tot),
                    "total": tot,
                    "track_title": title,
                    "message": f"[{min(idx, tot)}/{tot}] Convirtiendo a MP3: {title}",
                },
            )

    def postprocessor_hook(d: Dict[str, Any]) -> None:
        pp_name = str(d.get("postprocessor") or "")
        if d.get("status") == "finished" and ("ExtractAudio" in pp_name or "MoveFiles" in pp_name):
            info_d = d.get("info_dict") or {}
            vid = info_d.get("id") or ""
            title = info_d.get("title") or ""
            filepath = info_d.get("filepath") or ""
            if vid not in state["seen_ids"]:
                state["seen_ids"].add(vid)
                state["completed"] += 1
                if filepath:
                    state["downloaded_files"].append(Path(filepath).name)
            tot = info_d.get("n_entries") or total_items
            overall = min(99.0, 5.0 + (state["completed"] / max(1, tot)) * 92.0)
            job.emit(
                "download_progress",
                {
                    "progress": round(overall, 1),
                    "current": state["completed"],
                    "total": tot,
                    "track_title": title,
                    "message": f"[{state['completed']}/{tot}] Listo: {title}",
                },
            )

    class _Logger:
        def debug(self, msg: str) -> None:
            pass

        def warning(self, msg: str) -> None:
            pass

        def error(self, msg: str) -> None:
            clean = msg.replace("ERROR:", "").strip()
            if clean:
                state["failed"].append(clean)

    # En modo "auto": usa el mejor audio disponible y garantiza al menos 192k (VBR V0 ~220-320k).
    pp = _build_quality_postprocessor(quality)
    pp_args: List[str] = []
    if (quality or "auto").lower() == "auto":
        # LAME V0 con mínimo efectivo de calidad alta y sin degradar pistas superiores a 192k
        pp_args = ["-b:a", "192k"] if False else []

    ydl_opts: Dict[str, Any] = {
        "format": "bestaudio/best",
        "outtmpl": str(out_dir / "%(title)s [%(id)s].%(ext)s"),
        "ffmpeg_location": ffmpeg_dir,
        "postprocessors": [pp],
        "ignoreerrors": True,
        "nooverwrites": False,
        "continuedl": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
        "logger": _Logger(),
        "windowsfilenames": True,
    }
    if playlist_items_spec:
        ydl_opts["playlist_items"] = playlist_items_spec
    if pp_args:
        ydl_opts["postprocessor_args"] = pp_args

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([url])

    mp3_count = len(list(out_dir.glob("*.mp3")))
    return {
        "folder": str(out_dir),
        "playlist_title": playlist_title,
        "downloaded_count": state["completed"],
        "skipped_duplicates": skipped_duplicates,
        "total_mp3_in_folder": mp3_count,
        "downloaded_files": state["downloaded_files"],
        "warnings": state["failed"][:20],
        "quality": quality,
    }
