"""Extractor público de Spotify (embed __NEXT_DATA__, hasta 100 pistas) y emparejador en YouTube Music."""

from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests
from rapidfuzz import fuzz
from ytmusicapi import YTMusic

from core.jobs import JobState
from core.metadata import nfc, norm

MAX_PUBLIC_SPOTIFY_TRACKS = 100

ALLOWED_SPOTIFY_HOSTS = {
    "open.spotify.com",
    "play.spotify.com",
}

SPOTIFY_ID_RE = re.compile(r"^[A-Za-z0-9]{22}$")
SPOTIFY_URI_RE = re.compile(r"^spotify:(playlist|album|track):([A-Za-z0-9]{22})$", re.IGNORECASE)
NEXT_DATA_RE = re.compile(r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', re.DOTALL | re.IGNORECASE)

UNWANTED_VARIANTS = (
    "live",
    "en vivo",
    "remix",
    "cover",
    "karaoke",
    "8d",
    "slowed",
    "sped up",
    "nightcore",
    "instrumental",
    "acoustic",
    "acustico",
    "tutorial",
    "reaction",
    "podcast",
    "1 hour",
    "1 hora",
    "loop",
    "mashup",
    "tribute",
    "ringtone",
)

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
}

_thread_local = threading.local()


def _get_ytm() -> YTMusic:
    inst = getattr(_thread_local, "ytm", None)
    if inst is None:
        inst = YTMusic()
        _thread_local.ytm = inst
    return inst


def _clean_text(text: str) -> str:
    return nfc((text or "").replace("\u00a0", " "))


def parse_spotify_url(raw_url: str) -> Tuple[str, str]:
    """Valida una URL o URI de Spotify y retorna (kind, spotify_id) para playlist, album o track."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        raise ValueError("Debes ingresar una URL válida de Spotify.")

    uri_match = SPOTIFY_URI_RE.match(cleaned)
    if uri_match:
        return uri_match.group(1).lower(), uri_match.group(2)

    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("La URL de Spotify debe comenzar con https://.")

    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in ALLOWED_SPOTIFY_HOSTS:
        raise ValueError(
            "Solo se permiten enlaces de Spotify (open.spotify.com/playlist/..., /album/... o /track/...)."
        )

    parts = [seg for seg in (parsed.path or "").split("/") if seg]
    # Quitar prefijos regionales (/intl-es/, /intl-en/, etc.) o /embed/
    while parts and (parts[0].lower().startswith("intl-") or parts[0].lower() == "embed"):
        parts.pop(0)

    if len(parts) < 2:
        raise ValueError("El enlace de Spotify debe apuntar a una playlist, álbum o canción específica.")

    kind = parts[0].lower()
    spotify_id = parts[1].strip()
    if kind not in ("playlist", "album", "track"):
        raise ValueError("Tipo de enlace de Spotify no soportado. Usa enlaces de playlist, álbum o canción.")
    if not SPOTIFY_ID_RE.match(spotify_id):
        raise ValueError("El identificador de Spotify en la URL no es válido.")

    return kind, spotify_id


def _parse_duration_str(dur_str: str) -> float:
    parts = [p.strip() for p in (dur_str or "").split(":") if p.strip().isdigit()]
    if len(parts) == 2:
        return float(int(parts[0]) * 60 + int(parts[1]))
    if len(parts) == 3:
        return float(int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2]))
    return 0.0


def fetch_spotify_collection(raw_url: str) -> Dict[str, Any]:
    """Obtiene los metadatos de una playlist pública, álbum o canción de Spotify sin API Key."""
    kind, spotify_id = parse_spotify_url(raw_url)
    embed_url = f"https://open.spotify.com/embed/{kind}/{spotify_id}"

    try:
        resp = requests.get(embed_url, headers=BROWSER_HEADERS, timeout=15)
    except Exception as exc:
        raise RuntimeError(f"No se pudo conectar con Spotify: {exc}")

    if resp.status_code == 404:
        raise ValueError(
            "No se encontró esta lista o canción en Spotify. Verifica que la playlist sea pública "
            "(las playlists privadas o «Tus me gusta» no son accesibles)."
        )
    if resp.status_code != 200:
        raise RuntimeError(f"Spotify devolvió HTTP {resp.status_code}. Intenta nuevamente en unos momentos.")

    match = NEXT_DATA_RE.search(resp.text)
    if not match:
        raise RuntimeError(
            "No se pudo leer la estructura pública de Spotify (__NEXT_DATA__). "
            "Asegúrate de que el enlace sea público y válido."
        )

    try:
        data = json.loads(match.group(1))
    except Exception as exc:
        raise RuntimeError(f"Error al interpretar los datos públicos de Spotify: {exc}")

    entity = (
        data.get("props", {})
        .get("pageProps", {})
        .get("state", {})
        .get("data", {})
        .get("entity", {})
    )
    if not isinstance(entity, dict) or not entity:
        raise ValueError(
            "No se encontraron datos públicos para este enlace de Spotify. Verifica que la playlist sea pública."
        )

    collection_name = _clean_text(entity.get("name") or entity.get("title") or "Playlist de Spotify")
    tracks: List[Dict[str, Any]] = []

    if kind == "track" or entity.get("type") == "track":
        artists_raw = entity.get("artists") or []
        artist_names = [_clean_text(a.get("name") or "") for a in artists_raw if isinstance(a, dict) and a.get("name")]
        artists_str = ", ".join(artist_names) or _clean_text(entity.get("subtitle") or "")
        primary_artist = artist_names[0] if artist_names else (artists_str.split(",")[0].strip() if artists_str else "")
        dur_ms = int(entity.get("duration") or 0)
        tracks.append(
            {
                "index": 1,
                "spotify_uri": entity.get("uri") or f"spotify:track:{spotify_id}",
                "title": _clean_text(entity.get("title") or entity.get("name") or ""),
                "artists": artists_str,
                "primary_artist": primary_artist,
                "album": "",
                "duration_sec": round(dur_ms / 1000.0, 1) if dur_ms > 0 else 0.0,
            }
        )
    else:
        raw_list = entity.get("trackList") or []
        album_name = collection_name if kind == "album" else ""
        for idx, item in enumerate(raw_list[:MAX_PUBLIC_SPOTIFY_TRACKS], 1):
            if not isinstance(item, dict):
                continue
            title = _clean_text(item.get("title") or item.get("name") or "")
            if not title:
                continue
            artists_str = _clean_text(item.get("subtitle") or "")
            primary_artist = artists_str.split(",")[0].strip() if artists_str else ""
            dur_ms = int(item.get("duration") or 0)
            tracks.append(
                {
                    "index": idx,
                    "spotify_uri": item.get("uri") or "",
                    "title": title,
                    "artists": artists_str,
                    "primary_artist": primary_artist,
                    "album": album_name,
                    "duration_sec": round(dur_ms / 1000.0, 1) if dur_ms > 0 else 0.0,
                }
            )

    if not tracks:
        raise ValueError(
            "La playlist de Spotify está vacía o es privada. Hazla pública e inténtalo nuevamente."
        )

    is_playlist = kind in ("playlist", "album")
    truncated_at_100 = kind == "playlist" and len(tracks) >= MAX_PUBLIC_SPOTIFY_TRACKS
    return {
        "kind": kind,
        "spotify_id": spotify_id,
        "name": collection_name,
        "is_playlist": is_playlist,
        "total_tracks": len(tracks),
        "truncated_at_100": truncated_at_100,
        "limit_max": MAX_PUBLIC_SPOTIFY_TRACKS,
        "tracks": tracks,
    }


def _score_yt_candidate(sp_track: Dict[str, Any], item: Dict[str, Any]) -> Tuple[float, Dict[str, Any]]:
    vid = (item.get("videoId") or "").strip()
    yt_title = _clean_text(item.get("title") or "")
    yt_artists_list = [
        _clean_text(a.get("name") or "")
        for a in (item.get("artists") or [])
        if isinstance(a, dict) and a.get("name")
    ]
    yt_channel = ", ".join(yt_artists_list) or _clean_text((item.get("author") or ""))
    yt_dur = float(item.get("duration_seconds") or 0)
    if yt_dur <= 0 and item.get("duration"):
        yt_dur = _parse_duration_str(str(item.get("duration")))
    result_type = (item.get("resultType") or "video").lower()

    sp_title = sp_track.get("title") or ""
    sp_artists = sp_track.get("artists") or ""
    sp_primary = sp_track.get("primary_artist") or sp_artists
    sp_dur = float(sp_track.get("duration_sec") or 0)

    n_sp_title = norm(sp_title)
    n_sp_art = norm(sp_artists)
    n_sp_prim = norm(sp_primary)
    n_yt_title = norm(yt_title)
    n_yt_chan = norm(yt_channel)

    t_set = float(fuzz.token_set_ratio(n_sp_title, n_yt_title))
    t_exact = float(fuzz.ratio(n_sp_title, n_yt_title))
    a_sim = max(
        float(fuzz.token_set_ratio(n_sp_art, n_yt_chan)) if n_sp_art and n_yt_chan else 0.0,
        float(fuzz.token_set_ratio(n_sp_prim, n_yt_chan)) if n_sp_prim and n_yt_chan else 0.0,
    )

    score = 0.48 * t_set + 0.17 * t_exact + 0.35 * a_sim

    # Si es un video de YouTube cuyo título contiene "Artista - Canción"
    combined_sp = norm(f"{sp_primary} {sp_title}")
    combined_yt = norm(f"{yt_channel} {yt_title}")
    combo_sim = float(fuzz.token_set_ratio(combined_sp, combined_yt))
    if result_type != "song":
        score = max(score, 0.72 * combo_sim + 0.28 * t_set)

    # Preferir Art Tracks oficiales de YouTube Music (audio de estudio limpio)
    if result_type == "song":
        score += 6.0

    # Comparación de duración contra la duración real reportada por Spotify
    dur_diff: Optional[float] = None
    if sp_dur > 0 and yt_dur > 0:
        dur_diff = round(abs(yt_dur - sp_dur), 1)
        if dur_diff <= 4.0:
            score += 14.0
        elif dur_diff <= 10.0:
            score += 8.0
        elif dur_diff <= 20.0:
            score += 2.0
        elif dur_diff > 75.0:
            score -= 40.0
        elif dur_diff > 35.0:
            score -= 22.0

    # Penalizar versiones no pedidas (live, remix, cover, karaoke, sped up, etc.)
    for kw in UNWANTED_VARIANTS:
        if kw in n_yt_title and kw not in n_sp_title:
            score -= 28.0

    cand = {
        "video_id": vid,
        "url": f"https://www.youtube.com/watch?v={vid}",
        "title": yt_title,
        "channel": yt_channel,
        "duration_sec": round(yt_dur, 1),
        "duration_diff": dur_diff,
        "result_type": result_type,
        "score": round(score, 1),
    }
    return score, cand


def _match_single_track(sp_track: Dict[str, Any]) -> Dict[str, Any]:
    ytm = _get_ytm()
    primary = sp_track.get("primary_artist") or ""
    title = sp_track.get("title") or ""
    query = f"{primary} {title}".strip() if primary else title

    raw_items: List[Dict[str, Any]] = []
    try:
        time.sleep(0.12)
        songs = ytm.search(query, filter="songs", limit=6) or []
        raw_items.extend(songs)
    except Exception:
        pass

    scored_songs: List[Tuple[float, Dict[str, Any]]] = []
    for it in raw_items:
        if isinstance(it, dict) and it.get("videoId"):
            scored_songs.append(_score_yt_candidate(sp_track, it))
    scored_songs.sort(key=lambda x: x[0], reverse=True)

    best_song_score = scored_songs[0][0] if scored_songs else -999.0

    # Fallback a videos si no hubo buena coincidencia en Art Tracks
    if best_song_score < 68.0:
        try:
            time.sleep(0.12)
            videos = ytm.search(query, filter="videos", limit=5) or []
            for it in videos:
                if isinstance(it, dict) and it.get("videoId"):
                    scored_songs.append(_score_yt_candidate(sp_track, it))
        except Exception:
            pass
        scored_songs.sort(key=lambda x: x[0], reverse=True)

    # Deduplicar por video_id conservando top 4 alternativas
    seen_vids = set()
    alternatives: List[Dict[str, Any]] = []
    for _, cand in scored_songs:
        vid = cand["video_id"]
        if not vid or vid in seen_vids:
            continue
        seen_vids.add(vid)
        alternatives.append(cand)
        if len(alternatives) >= 4:
            break

    best = alternatives[0] if alternatives else None
    selected = best if (best and best["score"] >= 45.0) else None

    if selected is None:
        confidence = "none"
    elif selected["score"] >= 78.0 and (selected["duration_diff"] is None or selected["duration_diff"] <= 15.0):
        confidence = "high"
    elif selected["score"] >= 58.0:
        confidence = "medium"
    else:
        confidence = "low"

    return {
        **sp_track,
        "selected": selected,
        "alternatives": alternatives,
        "confidence": confidence,
        "checked": selected is not None,
    }


def match_spotify_to_youtube(raw_url: str, job: JobState) -> Dict[str, Any]:
    """Lee una playlist/álbum/canción de Spotify y busca el equivalente en YouTube Music antes de descargar."""
    job.emit("progress", {"progress": 3, "message": "Leyendo lista pública desde Spotify..."})
    collection = fetch_spotify_collection(raw_url)
    sp_tracks = collection["tracks"]
    total = len(sp_tracks)

    limit_note = " (máximo 100 por límite público de Spotify)" if collection["truncated_at_100"] else ""
    job.emit(
        "progress",
        {
            "progress": 8,
            "current": 0,
            "total": total,
            "message": f"Encontradas {total} pista(s) en «{collection['name']}»{limit_note}. Buscando equivalentes en YouTube Music...",
        },
    )

    results_by_idx: Dict[int, Dict[str, Any]] = {}
    completed = 0

    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="kt-sp-match") as pool:
        future_map = {pool.submit(_match_single_track, t): t for t in sp_tracks}
        for fut in as_completed(future_map):
            if job.is_cancelled():
                for pending in future_map:
                    pending.cancel()
                job.check_cancelled()
            sp_t = future_map[fut]
            try:
                matched = fut.result()
            except Exception:
                matched = {
                    **sp_t,
                    "selected": None,
                    "alternatives": [],
                    "confidence": "none",
                    "checked": False,
                }
            results_by_idx[int(sp_t["index"])] = matched
            completed += 1
            pct = 8.0 + (completed / max(1, total)) * 90.0
            status_lbl = "OK" if matched["selected"] else "Sin match"
            job.emit(
                "spotify_match_progress",
                {
                    "progress": round(pct, 1),
                    "current": completed,
                    "total": total,
                    "message": f"[{completed}/{total}] {sp_t['primary_artist']} — {sp_t['title']} ({status_lbl})",
                },
            )

    ordered_tracks = [results_by_idx[int(t["index"])] for t in sp_tracks if int(t["index"]) in results_by_idx]
    matched_count = sum(1 for t in ordered_tracks if t.get("selected"))
    high_count = sum(1 for t in ordered_tracks if t.get("confidence") == "high")
    review_count = sum(1 for t in ordered_tracks if t.get("confidence") in ("medium", "low"))
    unmatched_count = sum(1 for t in ordered_tracks if not t.get("selected"))

    return {
        "kind": collection["kind"],
        "spotify_id": collection["spotify_id"],
        "playlist_name": collection["name"],
        "is_playlist": collection["is_playlist"],
        "truncated_at_100": collection["truncated_at_100"],
        "limit_max": collection["limit_max"],
        "total": len(ordered_tracks),
        "matched_count": matched_count,
        "high_count": high_count,
        "review_count": review_count,
        "unmatched_count": unmatched_count,
        "tracks": ordered_tracks,
    }
