"""Motor de portadas 600x600 JPEG, etiquetado ID3v2.3 (UTF-16), renombrado y verificación."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import datetime
import hashlib
import io
import ipaddress
import json
import os
import socket
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests
from mutagen.id3 import (
    APIC,
    ID3,
    TALB,
    TCON,
    TDRC,
    TIT2,
    TPE1,
    TPE2,
    TPOS,
    TRCK,
    Encoding,
)
from mutagen.mp3 import MP3
from PIL import Image

from core.jobs import JobState
from core.metadata import nfc, sanitize_filename
from core.paths import APP_DIR

BASE_DIR = APP_DIR
CACHE_DIR = BASE_DIR / "cache" / "covers"
LOGS_DIR = BASE_DIR / "cache" / "logs"

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "KiwiTape-Tagger/1.1"})

MAX_COVER_DOWNLOAD_BYTES = 10 * 1024 * 1024  # 10 MB máx.


def is_safe_public_url(url: str) -> bool:
    """Protección anti-SSRF: permite solo HTTP/HTTPS hacia direcciones IP públicas."""
    try:
        parsed = urlparse((url or "").strip())
        if parsed.scheme not in ("http", "https"):
            return False
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        if not host or host in ("localhost", "ip6-localhost"):
            return False
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
        if not infos:
            return False
        for info in infos:
            ip_str = info[4][0]
            ip_obj = ipaddress.ip_address(ip_str)
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_multicast
                or ip_obj.is_reserved
                or ip_obj.is_unspecified
            ):
                return False
        return True
    except Exception:
        return False


def _safe_fetch_image_bytes(url: str) -> Optional[bytes]:
    """Descarga una imagen verificando cada salto de redirección contra SSRF y límite de tamaño."""
    current = url
    for _ in range(4):
        if not is_safe_public_url(current):
            return None
        r = SESSION.get(current, timeout=15, allow_redirects=False, stream=True)
        if r.status_code in (301, 302, 303, 307, 308):
            loc = r.headers.get("Location")
            r.close()
            if not loc:
                return None
            current = requests.compat.urljoin(current, loc)
            continue
        if r.status_code != 200:
            r.close()
            return None
        chunks: List[bytes] = []
        total = 0
        try:
            for chunk in r.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_COVER_DOWNLOAD_BYTES:
                    return None
                chunks.append(chunk)
        finally:
            r.close()
        content = b"".join(chunks)
        return content if len(content) > 1500 else None
    return None


def trim_black_bars(img: Image.Image, threshold: int = 18) -> Image.Image:
    """Recorta franjas negras horizontales (letterbox) típicas de miniaturas 4:3 de YouTube."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    px = rgb.load()

    def is_dark(y: int) -> bool:
        xs = range(0, w, max(1, w // 32))
        return (sum(sum(px[x, y]) // 3 for x in xs) / len(xs)) < threshold

    top, bottom, limit = 0, h - 1, h // 4
    while top < limit and is_dark(top):
        top += 1
    while bottom > h - 1 - limit and is_dark(bottom):
        bottom -= 1
    return rgb.crop((0, top, w, bottom + 1)) if (bottom - top >= h // 2) else rgb


def process_cover_image(raw_bytes: bytes, is_yt: bool, size: int = 600) -> bytes:
    img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    if is_yt:
        img = trim_black_bars(img)

    w, h = img.size
    if w != h:
        side = min(w, h)
        img = img.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))

    if img.size[0] != size:
        img = img.resize((size, size), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88, optimize=True)
    return buf.getvalue()


def get_cover_bytes(url: str, is_yt: bool, vid: str = "", size: int = 600) -> Optional[bytes]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(f"{url}|{is_yt}|{vid}|{size}".encode("utf-8")).hexdigest()[:16]
    cf = CACHE_DIR / f"{key}.jpg"
    if cf.exists() and cf.stat().st_size > 1000:
        return cf.read_bytes()

    urls: List[str] = []
    if is_yt and vid:
        urls.extend(
            [
                f"https://i.ytimg.com/vi/{vid}/maxresdefault.jpg",
                f"https://i.ytimg.com/vi/{vid}/sddefault.jpg",
                f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
            ]
        )
    if url and url not in urls:
        urls.append(url)
    if vid:
        fb = f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
        if fb not in urls:
            urls.append(fb)

    for u in urls:
        try:
            raw = _safe_fetch_image_bytes(u)
            if raw:
                use_yt = is_yt or ("ytimg.com" in u) or ("googleusercontent.com" in u)
                data = process_cover_image(raw, is_yt=use_yt, size=size)
                cf.write_bytes(data)
                return data
        except Exception:
            continue
    return None


def _write_id3v23(mp3_path: Path, track: Dict[str, Any], cover_bytes: Optional[bytes]) -> None:
    """Escribe etiquetas ID3v2.3 UTF-16 limpias (sin USLT y sin recodificar audio)."""
    tags = ID3()
    title = nfc(track.get("title") or "")
    artist = nfc(track.get("artist") or "")
    album = nfc(track.get("album") or "")
    album_artist = nfc(track.get("album_artist") or artist)

    tags.add(TIT2(encoding=Encoding.UTF16, text=title))
    tags.add(TPE1(encoding=Encoding.UTF16, text=artist))
    tags.add(TALB(encoding=Encoding.UTF16, text=album))
    tags.add(TPE2(encoding=Encoding.UTF16, text=album_artist))

    year = str(track.get("year") or "").strip()[:4]
    if year:
        tags.add(TDRC(encoding=Encoding.UTF16, text=year))

    genre = nfc(track.get("genre") or "")
    if genre:
        tags.add(TCON(encoding=Encoding.UTF16, text=genre))

    trk = int(track.get("track_number") or 0)
    tot = int(track.get("track_total") or 0)
    if trk > 0:
        tags.add(TRCK(encoding=Encoding.UTF16, text=f"{trk}/{tot}" if tot >= trk else str(trk)))

    disc = int(track.get("disc_number") or 1)
    dtot = int(track.get("disc_total") or 1)
    if dtot > 1 or disc > 1:
        tags.add(TPOS(encoding=Encoding.UTF16, text=f"{disc}/{dtot}" if dtot >= disc else str(disc)))

    if cover_bytes:
        tags.add(
            APIC(
                encoding=Encoding.UTF16,
                mime="image/jpeg",
                type=3,  # Front Cover
                desc="Cover",
                data=cover_bytes,
            )
        )

    tags.save(mp3_path, v2_version=3)


def write_m3u8_playlist(
    folder: Path,
    playlist_name: str,
    entries: List[Dict[str, Any]],
) -> Tuple[Optional[Path], int]:
    """
    Genera un archivo .m3u8 estándar en UTF-8 sin BOM con rutas relativas planas
    (sin C:\\... ni percent-encoding %20) para máxima compatibilidad en Android/Auxio y PC.
    """
    raw_name = (playlist_name or "").strip()
    if raw_name.lower().endswith(".m3u8"):
        raw_name = raw_name[:-5].strip()
    elif raw_name.lower().endswith(".m3u"):
        raw_name = raw_name[:-4].strip()

    display_name = nfc(raw_name or folder.name or "Playlist")
    safe_stem = sanitize_filename(display_name)
    m3u8_path = folder / f"{safe_stem}.m3u8"

    lines: List[str] = ["#EXTM3U", f"#PLAYLIST:{display_name}"]
    count = 0
    seen_files = set()

    for item in entries:
        fname = Path(str(item.get("filename") or "")).name
        if not fname or fname.lower() in seen_files:
            continue
        target = folder / fname
        if not target.exists():
            continue
        seen_files.add(fname.lower())

        dur_val = float(item.get("duration") or 0)
        if dur_val <= 0:
            try:
                dur_val = float(MP3(target).info.length)
            except Exception:
                dur_val = 0.0
        dur_int = max(0, int(round(dur_val))) if dur_val > 0 else -1

        artist = nfc(str(item.get("artist") or "")).replace("\r", " ").replace("\n", " ")
        title = nfc(str(item.get("title") or Path(fname).stem)).replace("\r", " ").replace("\n", " ")
        extinf_label = f"{artist} - {title}" if artist else title

        lines.append(f"#EXTINF:{dur_int},{extinf_label}")
        lines.append(fname)
        count += 1

    if count == 0:
        return None, 0

    m3u8_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return m3u8_path, count


def apply_and_verify(
    folder_path: str,
    tracks: List[Dict[str, Any]],
    job: JobState,
    generate_m3u8: bool = False,
    playlist_name: str = "",
) -> Dict[str, Any]:
    folder = Path(folder_path).expanduser().resolve()
    if not folder.exists() or not folder.is_dir():
        raise ValueError(f"La carpeta no existe: {folder}")
    if not tracks:
        raise ValueError("No hay canciones para aplicar.")

    # 1. Validación previa de colisiones y existencia de archivos origen
    seen_targets = set()
    prepared: List[Dict[str, Any]] = []
    for t in tracks:
        item = dict(t)
        item["title"] = nfc(item.get("title") or "")
        item["artist"] = nfc(item.get("artist") or "")
        item["album"] = nfc(item.get("album") or "")
        item["album_artist"] = nfc(item.get("album_artist") or item["artist"])
        item["proposed_filename"] = f"{sanitize_filename(item['title'])}.mp3"

        key = item["proposed_filename"].lower()
        if key in seen_targets:
            raise ValueError(
                f"Colisión de nombre detectada: «{item['proposed_filename']}». "
                "Diferencia los títulos repetidos antes de aplicar."
            )
        seen_targets.add(key)

        src = folder / item["original_filename"]
        if not src.exists():
            raise ValueError(f"No se encontró el archivo original: {item['original_filename']}")
        prepared.append(item)

    total = len(prepared)
    rename_log: List[Dict[str, Any]] = []
    errors: List[str] = []
    cover_missing: List[str] = []

    # 2. Aplicar etiquetas, portadas 600x600 y renombrado limpio
    for idx, item in enumerate(prepared, 1):
        src = folder / item["original_filename"]
        dst = folder / item["proposed_filename"]

        # Leer duración exacta antes de escribir para verificación posterior
        orig_dur = float(item.get("local_duration") or 0)
        if orig_dur <= 0:
            try:
                orig_dur = round(MP3(src).info.length, 2)
                item["local_duration"] = orig_dur
            except Exception:
                pass

        pct = (idx / total) * 80.0
        job.emit(
            "apply_progress",
            {
                "progress": round(pct, 1),
                "current": idx,
                "total": total,
                "message": f"[{idx}/{total}] Etiquetando y renombrando: {item['title']}",
            },
        )

        cover_bytes = get_cover_bytes(
            url=item.get("cover_url") or "",
            is_yt=bool(item.get("cover_is_yt_thumb")),
            vid=item.get("video_id") or "",
            size=600,
        )
        if not cover_bytes:
            cover_missing.append(item["proposed_filename"])

        try:
            _write_id3v23(src, item, cover_bytes)

            if src != dst:
                if src.name.lower() == dst.name.lower():
                    tmp = folder / f"__dp3_tmp_{idx}.mp3"
                    src.rename(tmp)
                    tmp.rename(dst)
                else:
                    if dst.exists():
                        raise RuntimeError(f"Ya existe un archivo llamado {dst.name}")
                    src.rename(dst)

            rename_log.append(
                {
                    "original_filename": item["original_filename"],
                    "final_filename": dst.name,
                    "title": item["title"],
                    "artist": item["artist"],
                    "album": item["album"],
                    "album_artist": item["album_artist"],
                    "year": item.get("year", ""),
                }
            )
        except Exception as exc:
            errors.append(f"{item['original_filename']}: {exc}")

    # Guardar historial de renombrado en cache/logs/
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    log_file = LOGS_DIR / f"rename_log_{ts}.json"
    log_file.write_text(json.dumps(rename_log, ensure_ascii=False, indent=2), encoding="utf-8")

    # 3. Verificación automática sobre todos los archivos resultantes
    job.emit("apply_progress", {"progress": 85.0, "message": "Verificando integridad ID3v2.3 y portadas 600×600..."})
    verified_ok = 0
    albums_summary: Dict[str, int] = {}

    for idx, item in enumerate(prepared, 1):
        p = folder / item["proposed_filename"]
        if not p.exists():
            errors.append(f"Verificación: falta {p.name}")
            continue
        try:
            dur = round(MP3(p).info.length, 2)
            if item.get("local_duration") and abs(dur - float(item["local_duration"])) > 0.2:
                errors.append(f"Verificación: duración alterada en {p.name}")
                continue
            tags = ID3(p)
            if tags.version != (2, 3, 0):
                errors.append(f"Verificación: versión ID3 incorrecta en {p.name}")
                continue
            missing_frames = [f for f in ("TIT2", "TPE1", "TALB", "TPE2") if f not in tags or not str(tags[f]).strip()]
            if missing_frames:
                errors.append(f"Verificación: faltan frames {missing_frames} en {p.name}")
                continue
            if "USLT" in tags:
                errors.append(f"Verificación: frame USLT inesperado en {p.name}")
                continue
            apics = tags.getall("APIC")
            if not apics:
                errors.append(f"Verificación: sin portada APIC en {p.name}")
                continue
            img = Image.open(io.BytesIO(apics[0].data))
            if img.size != (600, 600) or img.format != "JPEG":
                errors.append(f"Verificación: portada no es JPEG 600×600 en {p.name}")
                continue

            alb = str(tags["TALB"])
            albums_summary[alb] = albums_summary.get(alb, 0) + 1
            verified_ok += 1
        except Exception as exc:
            errors.append(f"Verificación fallida en {p.name}: {exc}")

        if idx % 10 == 0 or idx == total:
            job.emit(
                "apply_progress",
                {
                    "progress": round(85.0 + (idx / total) * 14.0, 1),
                    "current": idx,
                    "total": total,
                    "message": f"Verificando archivos: {idx}/{total}",
                },
            )

    m3u8_file = ""
    m3u8_count = 0
    if generate_m3u8:
        m3u8_entries = [
            {
                "filename": item["proposed_filename"],
                "title": item["title"],
                "artist": item["artist"],
                "duration": item.get("local_duration") or 0,
            }
            for item in prepared
        ]
        m3u8_path, m3u8_count = write_m3u8_playlist(folder, playlist_name or folder.name, m3u8_entries)
        if m3u8_path:
            m3u8_file = m3u8_path.name

    return {
        "folder": str(folder),
        "total": total,
        "verified_ok": verified_ok,
        "errors": errors,
        "cover_missing": cover_missing,
        "albums": sorted(
            [{"album": k, "count": v} for k, v in albums_summary.items()],
            key=lambda x: (-x["count"], x["album"].lower()),
        ),
        "log_file": str(log_file),
        "m3u8_file": m3u8_file,
        "m3u8_count": m3u8_count,
    }


def _send_to_recycle_bin_win(path: Path) -> bool:
    """Envía un archivo a la Papelera de Reciclaje en Windows usando SHFileOperationW."""
    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", wintypes.WORD),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", wintypes.LPVOID),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE = 3
    FOF_SILENT = 0x0004
    FOF_NOCONFIRMATION = 0x0010
    FOF_ALLOWUNDO = 0x0040
    FOF_NOERRORUI = 0x0400

    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = str(path) + "\0\0"
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return res == 0 and not path.exists()


def delete_tracks_files(folder_path: str, filenames: List[str]) -> Dict[str, Any]:
    """Borra los .mp3 indicados (a la Papelera en Windows) verificando que pertenezcan a la carpeta."""
    folder = Path(folder_path).expanduser().resolve()
    if not folder.exists() or not folder.is_dir():
        raise ValueError(f"La carpeta no existe: {folder}")

    deleted: List[str] = []
    recycled_count = 0
    errors: List[str] = []

    for name in filenames:
        clean_name = Path(name).name
        if clean_name != name or not clean_name.lower().endswith(".mp3"):
            errors.append(f"Nombre no permitido: {name}")
            continue
        target = (folder / clean_name).resolve()
        if target.parent != folder:
            errors.append(f"Ruta fuera de carpeta: {name}")
            continue
        if not target.exists():
            # Ya no existe en disco, igualmente permitir quitarla de la UI
            deleted.append(clean_name)
            continue
        try:
            used_bin = False
            if os.name == "nt":
                used_bin = _send_to_recycle_bin_win(target)
            if used_bin:
                recycled_count += 1
            elif target.exists():
                target.unlink()
            deleted.append(clean_name)
        except Exception as exc:
            errors.append(f"{clean_name}: {exc}")

    return {
        "deleted": deleted,
        "deleted_count": len(deleted),
        "recycled_count": recycled_count,
        "errors": errors,
    }
