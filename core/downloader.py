"""Motor de descarga YouTube -> MP3 con yt-dlp, FFmpeg auto-detectado y progreso SSE."""

from __future__ import annotations

import os
import re
import shutil
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import yt_dlp

from core.jobs import JobCancelledError, JobState
from core.metadata import sanitize_filename
from core.paths import APP_DIR
from core.tagger import write_m3u8_playlist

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
    """Valida que la URL sea estrictamente HTTP/HTTPS hacia un video o playlist válido de YouTube."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("Debes ingresar una URL válida de YouTube.")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("La URL debe comenzar con https:// o http://.")
    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in ALLOWED_YOUTUBE_HOSTS and not host.endswith(".youtube.com"):
        raise ValueError("Solo se permiten enlaces de YouTube (youtube.com, youtu.be o music.youtube.com).")

    path = (parsed.path or "").strip("/")
    qs = parse_qs(parsed.query or "")
    has_video = bool(qs.get("v") and qs["v"][0].strip())
    has_list = bool(qs.get("list") and qs["list"][0].strip())

    if host in ("youtu.be", "www.youtu.be"):
        seg = path.split("/", 1)[0] if path else ""
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,}", seg):
            raise ValueError("El enlace de youtu.be debe incluir un ID de video válido.")
        return cleaned

    if not path and not (has_video or has_list):
        raise ValueError("Ingresa el enlace directo a un video o playlist de YouTube.")
    if path == "watch" and not (has_video or has_list):
        raise ValueError("El enlace de YouTube no contiene un video ni una playlist válida.")
    if path == "playlist" and not has_list:
        raise ValueError("El enlace de playlist de YouTube no contiene un parámetro list= válido.")
    return cleaned


def _norm_playlist_title(title: str) -> str:
    s = unicodedata.normalize("NFKD", title or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower()
    s = re.sub(r"\((?:official|audio|video|lyric|lyrics|hd|4k)[^)]*\)", " ", s)
    s = re.sub(r"\[(?:official|audio|video|lyric|lyrics|letra|hd|4k)[^\]]*\]", " ", s)
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def find_js_runtimes() -> Dict[str, Dict[str, str]]:
    """Detecta runtimes JS (deno/node/bun/quickjs) para resolver retos EJS de YouTube y evitar HTTP 403."""
    runtimes: Dict[str, Dict[str, str]] = {}
    local_bin = BASE_DIR / "bin"

    # 1. Deno (preferido por yt-dlp): bin\deno.exe portable -> PATH -> rutas comunes Windows
    deno_candidates: List[Path] = [local_bin / "deno.exe"]
    found_deno = shutil.which("deno")
    if found_deno:
        deno_candidates.append(Path(found_deno))
    deno_candidates.extend(
        [
            Path(os.environ.get("USERPROFILE", "")) / ".deno" / "bin" / "deno.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "deno.exe",
            Path(os.environ.get("USERPROFILE", "")) / "scoop" / "shims" / "deno.exe",
        ]
    )
    for c in deno_candidates:
        if c.exists():
            runtimes["deno"] = {"path": str(c)}
            break

    # 2. Node.js (respaldo muy común en Windows)
    node_candidates: List[Path] = [local_bin / "node.exe"]
    found_node = shutil.which("node")
    if found_node:
        node_candidates.append(Path(found_node))
    node_candidates.append(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs" / "node.exe")
    for c in node_candidates:
        if c.exists():
            runtimes["node"] = {"path": str(c)}
            break

    # 3. Otros runtimes soportados por yt-dlp si existen en PATH o bin\
    for name, exe in (("bun", "bun.exe"), ("quickjs", "qjs.exe")):
        local_exe = local_bin / exe
        if local_exe.exists():
            runtimes[name] = {"path": str(local_exe)}
        else:
            found = shutil.which(exe.replace(".exe", ""))
            if found:
                runtimes[name] = {"path": found}

    return runtimes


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


def strip_playlist_from_url(url: str) -> str:
    """Devuelve la URL apuntando únicamente al video individual (sin list/index)."""
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower().rstrip(".")
    qs = parse_qs(parsed.query or "", keep_blank_values=False)
    if host in ("youtu.be", "www.youtu.be"):
        return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", ""))
    vid = (qs.get("v") or [""])[0].strip()
    if vid:
        new_query = urlencode({"v": vid})
        return urlunparse((parsed.scheme, parsed.netloc, "/watch", "", new_query, ""))
    return url.strip()


def resolve_playlist_output_dir(
    dest_folder: str,
    playlist_title: str,
    create_subfolder: bool,
    is_playlist: bool,
) -> tuple[Path, bool]:
    """Calcula la carpeta de salida final; si es playlist y create_subfolder=True, crea una subcarpeta limpia."""
    base_dir = Path(dest_folder).expanduser().resolve()
    created_sub = False
    if is_playlist and create_subfolder and (playlist_title or "").strip():
        sub_name = sanitize_filename(playlist_title)
        if sub_name and base_dir.name.lower() != sub_name.lower():
            base_dir = base_dir / sub_name
            created_sub = True
    base_dir.mkdir(parents=True, exist_ok=True)
    return base_dir, created_sub


def download_youtube_to_mp3(
    url: str,
    dest_folder: str,
    quality: str,
    job: JobState,
    skip_duplicates: bool = True,
    no_playlist: bool = False,
    create_playlist_subfolder: bool = False,
    generate_m3u8_now: bool = False,
) -> Dict[str, Any]:
    ffmpeg_dir = find_ffmpeg_dir()
    if not ffmpeg_dir:
        raise RuntimeError(
            "No se encontró FFmpeg en este PC. Instálalo con 'winget install Gyan.FFmpeg' "
            "o coloca ffmpeg.exe y ffprobe.exe dentro de la carpeta 'bin' de KiwiTape."
        )

    url = validate_youtube_url(url)
    if no_playlist:
        url = strip_playlist_from_url(url)

    job.emit("progress", {"progress": 2, "message": "Analizando URL de YouTube..."})

    js_runtimes = find_js_runtimes()

    # Pre-inspección rápida (extract_flat) para conocer el total, detectar playlist y filtrar duplicados
    total_items = 1
    playlist_title = ""
    is_playlist = False
    playlist_items_spec: Optional[str] = None
    skipped_duplicates = 0
    try:
        probe_opts: Dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": "in_playlist",
            "ignoreerrors": True,
            "noplaylist": bool(no_playlist),
            "js_runtimes": js_runtimes,
            "remote_components": {"ejs:github"},
        }
        with yt_dlp.YoutubeDL(probe_opts) as probe:
            info = probe.extract_info(url, download=False)
            if info:
                entries = info.get("entries")
                if entries is not None and not no_playlist:
                    entries_list = list(entries)
                    is_playlist = True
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

    out_dir, created_subfolder = resolve_playlist_output_dir(
        dest_folder,
        playlist_title,
        create_subfolder=create_playlist_subfolder,
        is_playlist=is_playlist,
    )

    before_mp3s: Dict[str, int] = {}
    for existing in out_dir.glob("*.mp3"):
        try:
            before_mp3s[existing.name] = existing.stat().st_mtime_ns
        except OSError:
            pass

    dup_note = f" (se omitieron {skipped_duplicates} duplicados)" if skipped_duplicates > 0 else ""
    sub_note = f" → subcarpeta «{out_dir.name}»" if created_subfolder else ""
    job.emit(
        "progress",
        {
            "progress": 5,
            "current": 0,
            "total": total_items,
            "message": f"Encontradas {total_items} pista(s) únicas{f' en «{playlist_title}»' if playlist_title else ''}{dup_note}{sub_note}. Iniciando descarga...",
        },
    )

    state = {
        "completed": 0,
        "downloaded_files": [],
        "failed": [],
        "seen_ids": set(),
    }

    def progress_hook(d: Dict[str, Any]) -> None:
        job.check_cancelled()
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
        job.check_cancelled()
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
        "noplaylist": bool(no_playlist),
        "nooverwrites": False,
        "continuedl": True,
        "retries": 3,
        "fragment_retries": 3,
        "js_runtimes": js_runtimes,
        "remote_components": {"ejs:github"},
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
        "logger": _Logger(),
        "windowsfilenames": True,
    }
    if playlist_items_spec and not no_playlist:
        ydl_opts["playlist_items"] = playlist_items_spec
    if pp_args:
        ydl_opts["postprocessor_args"] = pp_args

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([url])

    # Consolidar exactamente los MP3 creados o actualizados en esta sesión
    session_files: List[str] = []
    seen_names = set()
    for name in state["downloaded_files"]:
        cand = out_dir / name
        if cand.exists() and cand.suffix.lower() == ".mp3" and name not in seen_names:
            seen_names.add(name)
            session_files.append(name)

    for mp3 in sorted(out_dir.glob("*.mp3"), key=lambda p: p.name.lower()):
        if mp3.name in seen_names:
            continue
        try:
            mtime_ns = mp3.stat().st_mtime_ns
        except OSError:
            continue
        is_new_or_updated = (mp3.name not in before_mp3s) or (mtime_ns > before_mp3s[mp3.name])
        matches_seen_id = any(f"[{vid}]" in mp3.stem for vid in state["seen_ids"] if vid)
        if is_new_or_updated or matches_seen_id:
            seen_names.add(mp3.name)
            session_files.append(mp3.name)

    m3u8_file = ""
    m3u8_count = 0
    if generate_m3u8_now and is_playlist and session_files:
        m3u8_entries = [{"filename": name, "title": Path(name).stem} for name in session_files]
        m3u8_path, m3u8_count = write_m3u8_playlist(out_dir, playlist_title or out_dir.name, m3u8_entries)
        if m3u8_path:
            m3u8_file = m3u8_path.name

    mp3_count = len(list(out_dir.glob("*.mp3")))
    return {
        "folder": str(out_dir),
        "playlist_title": playlist_title,
        "is_playlist": is_playlist,
        "created_subfolder": created_subfolder,
        "downloaded_count": len(session_files),
        "skipped_duplicates": skipped_duplicates,
        "total_mp3_in_folder": mp3_count,
        "downloaded_files": session_files,
        "m3u8_file": m3u8_file,
        "m3u8_count": m3u8_count,
        "warnings": state["failed"][:20],
        "quality": quality,
    }


YT_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")


def download_youtube_batch(
    items: List[Dict[str, Any]],
    dest_folder: str,
    quality: str,
    job: JobState,
    playlist_title: str = "",
    is_playlist: bool = True,
    create_playlist_subfolder: bool = True,
    generate_m3u8_now: bool = False,
) -> Dict[str, Any]:
    """Descarga una lista concreta de videos de YouTube (p. ej. emparejados desde Spotify) en orden exacto."""
    ffmpeg_dir = find_ffmpeg_dir()
    if not ffmpeg_dir:
        raise RuntimeError(
            "No se encontró FFmpeg en este PC. Instálalo con 'winget install Gyan.FFmpeg' "
            "o coloca ffmpeg.exe y ffprobe.exe dentro de la carpeta 'bin' de KiwiTape."
        )

    valid_items: List[Dict[str, Any]] = []
    seen_vids = set()
    for raw in items:
        vid = str(raw.get("video_id") or "").strip()
        if not vid or not YT_VIDEO_ID_RE.match(vid) or vid in seen_vids:
            continue
        seen_vids.add(vid)
        valid_items.append(
            {
                "video_id": vid,
                "url": f"https://www.youtube.com/watch?v={vid}",
                "title": str(raw.get("title") or "").strip(),
                "artist": str(raw.get("artist") or "").strip(),
                "album": str(raw.get("album") or "").strip(),
                "duration": float(raw.get("duration") or 0),
            }
        )

    if not valid_items:
        raise ValueError("No se seleccionó ningún video válido de YouTube para descargar.")

    out_dir, created_subfolder = resolve_playlist_output_dir(
        dest_folder,
        playlist_title,
        create_subfolder=create_playlist_subfolder,
        is_playlist=is_playlist,
    )

    js_runtimes = find_js_runtimes()
    pp = _build_quality_postprocessor(quality)
    total_items = len(valid_items)

    sub_note = f" → subcarpeta «{out_dir.name}»" if created_subfolder else ""
    job.emit(
        "progress",
        {
            "progress": 3,
            "current": 0,
            "total": total_items,
            "message": f"Iniciando descarga de {total_items} pista(s){f' de «{playlist_title}»' if playlist_title else ''}{sub_note}...",
        },
    )

    session_files: List[str] = []
    track_hints: Dict[str, Dict[str, Any]] = {}
    warnings: List[str] = []

    for idx, item in enumerate(valid_items, 1):
        job.check_cancelled()
        vid = item["video_id"]
        label = f"{item['artist']} — {item['title']}" if (item["artist"] and item["title"]) else (item["title"] or vid)
        item_state = {"filepath": "", "errors": []}

        def progress_hook(d: Dict[str, Any], _idx=idx, _label=label) -> None:
            job.check_cancelled()
            st = d.get("status")
            if st == "downloading":
                total_b = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                down_b = d.get("downloaded_bytes") or 0
                frac = (down_b / total_b) if total_b > 0 else 0.0
                overall = min(98.0, 3.0 + (((_idx - 1) + frac * 0.8) / max(1, total_items)) * 92.0)
                pct_str = d.get("_percent_str", "").strip()
                speed = d.get("_speed_str", "").strip()
                job.emit(
                    "download_progress",
                    {
                        "progress": round(overall, 1),
                        "current": _idx,
                        "total": total_items,
                        "track_title": _label,
                        "message": f"[{_idx}/{total_items}] Descargando: {_label} ({pct_str}{f' · {speed}' if speed else ''})",
                    },
                )
            elif st == "finished":
                overall = min(98.0, 3.0 + (((_idx - 1) + 0.85) / max(1, total_items)) * 92.0)
                job.emit(
                    "download_progress",
                    {
                        "progress": round(overall, 1),
                        "current": _idx,
                        "total": total_items,
                        "track_title": _label,
                        "message": f"[{_idx}/{total_items}] Convirtiendo a MP3: {_label}",
                    },
                )

        def postprocessor_hook(d: Dict[str, Any], _idx=idx, _label=label) -> None:
            pp_name = str(d.get("postprocessor") or "")
            if d.get("status") == "finished" and ("ExtractAudio" in pp_name or "MoveFiles" in pp_name):
                info_d = d.get("info_dict") or {}
                fp = info_d.get("filepath") or ""
                if fp:
                    item_state["filepath"] = fp

        class _BatchLogger:
            def debug(self, msg: str) -> None:
                pass

            def warning(self, msg: str) -> None:
                pass

            def error(self, msg: str) -> None:
                clean = msg.replace("ERROR:", "").strip()
                if clean:
                    item_state["errors"].append(clean)

        ydl_opts: Dict[str, Any] = {
            "format": "bestaudio/best",
            "outtmpl": str(out_dir / "%(title)s [%(id)s].%(ext)s"),
            "ffmpeg_location": ffmpeg_dir,
            "postprocessors": [pp],
            "ignoreerrors": True,
            "noplaylist": True,
            "nooverwrites": False,
            "continuedl": True,
            "retries": 3,
            "fragment_retries": 3,
            "js_runtimes": js_runtimes,
            "remote_components": {"ejs:github"},
            "quiet": True,
            "no_warnings": True,
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [postprocessor_hook],
            "logger": _BatchLogger(),
            "windowsfilenames": True,
        }

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([item["url"]])
        except JobCancelledError:
            raise
        except Exception as exc:
            item_state["errors"].append(str(exc))

        # Ubicar el MP3 descargado de esta pista
        found_name = ""
        if item_state["filepath"]:
            cand = Path(item_state["filepath"])
            if cand.exists() and cand.suffix.lower() == ".mp3":
                found_name = cand.name
        if not found_name:
            matches = sorted(out_dir.glob(f"*[{vid}].mp3"))
            if matches:
                found_name = matches[0].name

        if found_name:
            if found_name not in session_files:
                session_files.append(found_name)
            if item["title"] or item["artist"]:
                hint_payload = {
                    "title": item["title"],
                    "artist": item["artist"],
                    "album": item["album"],
                    "duration": item["duration"],
                }
                track_hints[vid] = hint_payload
                track_hints[found_name.lower()] = hint_payload
            overall = min(99.0, 3.0 + (idx / max(1, total_items)) * 93.0)
            job.emit(
                "download_progress",
                {
                    "progress": round(overall, 1),
                    "current": idx,
                    "total": total_items,
                    "track_title": label,
                    "message": f"[{idx}/{total_items}] Listo: {label}",
                },
            )
        else:
            err_detail = item_state["errors"][0] if item_state["errors"] else "No se pudo descargar esta pista."
            warnings.append(f"{label}: {err_detail}")

    m3u8_file = ""
    m3u8_count = 0
    if generate_m3u8_now and is_playlist and session_files:
        m3u8_entries = []
        for fname in session_files:
            h = track_hints.get(fname.lower()) or {}
            m3u8_entries.append(
                {
                    "filename": fname,
                    "title": h.get("title") or Path(fname).stem,
                    "artist": h.get("artist") or "",
                    "duration": h.get("duration") or 0,
                }
            )
        m3u8_path, m3u8_count = write_m3u8_playlist(out_dir, playlist_title or out_dir.name, m3u8_entries)
        if m3u8_path:
            m3u8_file = m3u8_path.name

    mp3_count = len(list(out_dir.glob("*.mp3")))
    return {
        "folder": str(out_dir),
        "playlist_title": playlist_title,
        "is_playlist": is_playlist,
        "created_subfolder": created_subfolder,
        "downloaded_count": len(session_files),
        "skipped_duplicates": 0,
        "total_mp3_in_folder": mp3_count,
        "downloaded_files": session_files,
        "track_hints": track_hints,
        "m3u8_file": m3u8_file,
        "m3u8_count": m3u8_count,
        "warnings": warnings[:25],
        "quality": quality,
    }
