"""Motor autocontenido de resolución de metadatos oficiales (YTMusic + iTunes + Deezer)."""

from __future__ import annotations

import re
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from mutagen.mp3 import MP3
from rapidfuzz import fuzz
from ytmusicapi import YTMusic

from core.jobs import JobState

YT_ID_RE = re.compile(r"\s*\[([A-Za-z0-9_-]{11})\]$")

NOISE_PATTERNS = [
    r"\(Official\s+Music\s+Video\)",
    r"\(Official\s+HD\s+Video\)",
    r"\(Official\s+Video\)",
    r"\(Official\s+Audio\)",
    r"\(Official\s+Visualiser\)",
    r"\[Official\s+(?:Audio|Video)\]",
    r"\(Video\s+Oficial\)",
    r"\[video\s+oficial\]",
    r"\(Videoclip\)",
    r"\(Lyric\s+Video\)",
    r"\(Lyrics\)|\[Lyrics\]|\(with\s+lyrics\)",
    r"\[(?:Con\s+)?Letra\]|\(Letra\)",
    r"\(Sub\.?\s*Español\)|\(Subtitulada[^)]*\)",
    r"\[4K\]|\(HD\s+Remastered\)|\bHQ\b|\.3gp\b",
]

COMPILATION_KEYWORDS = [
    "greatest hits",
    "very best",
    "essential",
    "platinum collection",
    "super hits",
    "the highlights",
    "smash hits",
    "grandes exitos",
    "grandes éxitos",
    "20 exitos",
    "biggest hits",
    "gold - the best",
    "the singles",
    "retro songs",
    "karaoke",
    "tribute",
    "lullaby",
    "in the style of",
    "now that's what i call",
    "top hits",
    "simplemente acustico",
    "driving",
    "best of",
    "anthology",
]

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "KiwiTape/1.1"})


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s or "").strip()


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.replace("⧸", "/").replace("？", "?").replace("：", ":").replace("＂", '"').replace("｜", "|")
    s = re.sub(r"[^\w\s]", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def sanitize_filename(name: str) -> str:
    name = (
        (name or "")
        .replace("/", "-")
        .replace("⧸", "-")
        .replace("｜", "-")
        .replace("：", " - ")
        .replace('"', "")
        .replace("＂", "")
        .replace("？", "")
    )
    name = re.sub(r'[<>:"/\\|?*]', "", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name or "Sin Titulo"


def clean_stem(stem: str) -> str:
    s = YT_ID_RE.sub("", stem).strip()
    s = (
        s.replace("？", "?")
        .replace("＂", '"')
        .replace("：", ":")
        .replace("｜", " - ")
        .replace("⧸⧸", " - ")
        .replace("⧸", "/")
    )
    for pat in NOISE_PATTERNS:
        s = re.sub(pat, " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\blyrics\b", " ", s, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", s).strip(" -")


def is_compilation_album(album: str, album_artist: str) -> bool:
    alb_n = norm(album)
    aa_n = norm(album_artist)
    if aa_n in ("various artists", "varios artistas") and alb_n != "youtube":
        return True
    return any(kw in alb_n for kw in COMPILATION_KEYWORDS)


def fetch_yt_info(ytm: YTMusic, vid: str) -> Dict[str, Any]:
    if not vid:
        return {}
    try:
        d = ytm.get_song(vid)
        vd = d.get("videoDetails") or {}
        mf = (d.get("microformat") or {}).get("microformatDataRenderer") or {}
        pub = mf.get("publishDate") or ""
        author = re.sub(r"\s*-\s*Topic$", "", (vd.get("author") or "").strip(), flags=re.IGNORECASE)
        return {
            "yt_title": (vd.get("title") or "").strip(),
            "yt_author": author,
            "yt_type": vd.get("musicVideoType") or "",
            "yt_year": pub[:4] if len(pub) >= 4 and pub[:4].isdigit() else "",
        }
    except Exception:
        return {}


def search_itunes(query: str, country: str = "US", limit: int = 12, delay: float = 0.85) -> List[Dict[str, Any]]:
    if delay > 0:
        time.sleep(delay)
    try:
        r = SESSION.get(
            "https://itunes.apple.com/search",
            params={"term": query, "entity": "song", "country": country, "limit": limit},
            timeout=12,
        )
        if r.status_code != 200:
            return []
        out = []
        for it in r.json().get("results", []):
            art = re.sub(r"\d+x\d+bb\.", "600x600bb.", it.get("artworkUrl100", ""))
            rel = it.get("releaseDate") or ""
            out.append(
                {
                    "source": f"iTunes ({country})",
                    "title": nfc(it.get("trackName") or ""),
                    "artist": nfc(it.get("artistName") or ""),
                    "album": nfc(it.get("collectionName") or ""),
                    "album_artist": nfc(it.get("collectionArtistName") or it.get("artistName") or ""),
                    "year": rel[:4] if len(rel) >= 4 and rel[:4].isdigit() else "",
                    "genre": nfc(it.get("primaryGenreName") or ""),
                    "track_number": int(it.get("trackNumber") or 0),
                    "track_total": int(it.get("trackCount") or 0),
                    "disc_number": int(it.get("discNumber") or 1),
                    "disc_total": int(it.get("discCount") or 1),
                    "duration": round((it.get("trackTimeMillis") or 0) / 1000.0, 2),
                    "cover_url": art,
                    "cover_is_yt_thumb": False,
                }
            )
        return out
    except Exception:
        return []


def search_deezer(query: str, limit: int = 10, delay: float = 0.2) -> List[Dict[str, Any]]:
    if delay > 0:
        time.sleep(delay)
    try:
        r = SESSION.get("https://api.deezer.com/search", params={"q": query, "limit": limit}, timeout=10)
        if r.status_code != 200:
            return []
        out = []
        for it in r.json().get("data", []):
            alb = it.get("album") or {}
            art = it.get("artist") or {}
            out.append(
                {
                    "source": "Deezer",
                    "dz_tid": it.get("id"),
                    "dz_aid": alb.get("id"),
                    "title": nfc(it.get("title") or ""),
                    "artist": nfc(art.get("name") or ""),
                    "album": nfc(alb.get("title") or ""),
                    "album_artist": nfc(art.get("name") or ""),
                    "year": "",
                    "genre": "",
                    "track_number": 0,
                    "track_total": 0,
                    "disc_number": 1,
                    "disc_total": 1,
                    "duration": float(it.get("duration") or 0),
                    "cover_url": alb.get("cover_xl") or alb.get("cover_big") or "",
                    "cover_is_yt_thumb": False,
                }
            )
        return out
    except Exception:
        return []


def enrich_deezer(cand: Dict[str, Any]) -> Dict[str, Any]:
    c = dict(cand)
    if c.get("dz_tid"):
        try:
            td = SESSION.get(f"https://api.deezer.com/track/{c['dz_tid']}", timeout=8).json()
            c["track_number"] = int(td.get("track_position") or 0)
            c["disc_number"] = int(td.get("disk_number") or 1)
            rel = td.get("release_date") or ""
            if len(rel) >= 4 and rel[:4].isdigit():
                c["year"] = rel[:4]
        except Exception:
            pass
    if c.get("dz_aid"):
        try:
            ad = SESSION.get(f"https://api.deezer.com/album/{c['dz_aid']}", timeout=8).json()
            c["track_total"] = int(ad.get("nb_tracks") or 0)
            if not c["year"]:
                rel = ad.get("release_date") or ""
                if len(rel) >= 4 and rel[:4].isdigit():
                    c["year"] = rel[:4]
            gs = (ad.get("genres") or {}).get("data") or []
            if gs:
                c["genre"] = nfc(gs[0].get("name") or "")
            aa = nfc((ad.get("artist") or {}).get("name") or "")
            if aa:
                c["album_artist"] = aa
        except Exception:
            pass
    c.pop("dz_tid", None)
    c.pop("dz_aid", None)
    return c


def fetch_artist_discography(artist_name: str, job: Optional[JobState] = None) -> List[Dict[str, Any]]:
    """Descarga todos los álbumes oficiales del artista/OST en iTunes."""
    if job:
        job.emit("progress", {"progress": 3, "message": f"Descargando discografía oficial de «{artist_name}» en iTunes..."})
    try:
        r = SESSION.get(
            "https://itunes.apple.com/search",
            params={"term": artist_name, "entity": "album", "limit": 30},
            timeout=12,
        ).json()
    except Exception:
        return []

    tracks: List[Dict[str, Any]] = []
    seen_cids = set()
    n_artist = norm(artist_name)

    for it in r.get("results", []):
        cand_artist = norm(it.get("artistName", ""))
        if n_artist not in cand_artist and fuzz.ratio(n_artist, cand_artist) < 78:
            continue
        cid = it.get("collectionId")
        if not cid or cid in seen_cids:
            continue
        seen_cids.add(cid)
        time.sleep(0.4)
        try:
            lk = SESSION.get("https://itunes.apple.com/lookup", params={"id": cid, "entity": "song"}, timeout=12).json()
        except Exception:
            continue
        alb_info: Dict[str, Any] = {}
        for row in lk.get("results", []):
            if row.get("wrapperType") == "collection":
                alb_info = {
                    "album": nfc(row.get("collectionName") or ""),
                    "album_artist": nfc(row.get("artistName") or ""),
                    "year": (row.get("releaseDate") or "")[:4],
                    "genre": nfc(row.get("primaryGenreName") or ""),
                    "track_total": int(row.get("trackCount") or 0),
                    "cover_url": re.sub(r"\d+x\d+bb\.", "600x600bb.", row.get("artworkUrl100", "")),
                }
            elif row.get("wrapperType") == "track" and alb_info:
                tracks.append(
                    {
                        "source": "iTunes Discografía",
                        "title": nfc(row.get("trackName") or ""),
                        "artist": nfc(row.get("artistName") or alb_info["album_artist"]),
                        "album": alb_info["album"],
                        "album_artist": alb_info["album_artist"],
                        "year": alb_info["year"],
                        "genre": alb_info["genre"],
                        "track_number": int(row.get("trackNumber") or 0),
                        "track_total": int(row.get("trackCount") or alb_info["track_total"]),
                        "disc_number": int(row.get("discNumber") or 1),
                        "disc_total": int(row.get("discCount") or 1),
                        "duration": round((row.get("trackTimeMillis") or 0) / 1000.0, 2),
                        "cover_url": alb_info["cover_url"],
                        "cover_is_yt_thumb": False,
                    }
                )
    if job:
        job.emit(
            "progress",
            {
                "progress": 8,
                "message": f"Discografía cargada: {len(tracks)} pistas oficiales en {len(seen_cids)} álbumes.",
            },
        )
    return tracks


def score_candidate(c: Dict[str, Any], cleaned: str, yt: Dict[str, Any], local_dur: float) -> float:
    n_clean = norm(cleaned)
    c_title, c_art, c_alb = norm(c["title"]), norm(c["artist"]), norm(c["album"])
    score = float(fuzz.token_set_ratio(n_clean, f"{c_art} {c_title}"))

    if " - " in cleaned:
        a, b = [norm(x) for x in cleaned.split(" - ", 1)]
        s1 = 0.55 * fuzz.token_set_ratio(b, c_title) + 0.45 * fuzz.token_set_ratio(a, c_art)
        s2 = 0.55 * fuzz.token_set_ratio(a, c_title) + 0.45 * fuzz.token_set_ratio(b, c_art)
        score = 0.4 * score + 0.6 * max(s1, s2)
    else:
        # Cuando el archivo solo tiene el título (ej. OST / discografía)
        t_only = fuzz.ratio(n_clean, c_title)
        score = max(score, 0.75 * t_only + 0.25 * score)

    if yt.get("yt_type") in ("MUSIC_VIDEO_TYPE_ATV", "MUSIC_VIDEO_TYPE_OMV") and yt.get("yt_title"):
        s_yt = 0.55 * fuzz.token_set_ratio(norm(yt["yt_title"]), c_title) + 0.45 * fuzz.token_set_ratio(
            norm(yt.get("yt_author", "")), c_art
        )
        score = max(score, 0.7 * s_yt + 0.3 * score)

    if is_compilation_album(c["album"], c.get("album_artist", "")):
        score -= 35.0

    for extra in ("live", "remix", "acoustic", "unplugged", "a capella", "instrumental", "demo", "clean version"):
        if extra in c_title and extra not in n_clean:
            score -= 18.0

    if c.get("duration") and local_dur:
        diff = abs(float(c["duration"]) - local_dur)
        if diff <= 6:
            score += 8.0
        elif diff <= 15:
            score += 4.0
        elif diff > 45:
            score -= 15.0

    if c["source"].startswith("iTunes"):
        score += 2.0

    return round(score, 2)


def _dedup_alternatives(scored: List[Tuple[float, Dict[str, Any]]], limit: int = 6) -> List[Dict[str, Any]]:
    seen = set()
    alts: List[Dict[str, Any]] = []
    for sc, cand in scored:
        key = (norm(cand["title"]), norm(cand["artist"]), norm(cand["album"]))
        if key in seen:
            continue
        seen.add(key)
        item = dict(cand)
        item["score"] = sc
        item["is_compilation"] = is_compilation_album(item["album"], item.get("album_artist", ""))
        item.pop("dz_tid", None)
        item.pop("dz_aid", None)
        alts.append(item)
        if len(alts) >= limit:
            break
    return alts


def manual_search(query: str, artist_hint: str = "") -> List[Dict[str, Any]]:
    """Búsqueda en vivo para el modal 'Ver alternativas'."""
    q = f"{artist_hint} {query}".strip() if artist_hint and norm(artist_hint) not in norm(query) else query.strip()
    if not q:
        return []
    raw = search_itunes(q, country="US", limit=10, delay=0.0) + search_deezer(q, limit=8, delay=0.0)
    scored: List[Tuple[float, Dict[str, Any]]] = []
    for c in raw:
        sc = score_candidate(c, q, {}, 0.0)
        scored.append((sc, c))
    scored.sort(key=lambda x: x[0], reverse=True)
    top = _dedup_alternatives(scored, limit=12)
    # Enriquecer los primeros resultados de Deezer sin año
    out: List[Dict[str, Any]] = []
    for idx, c in enumerate(top):
        if c["source"] == "Deezer" and not c.get("year") and idx < 4:
            # Recuperar año/pista solo si hace falta (búsqueda rápida)
            pass
        out.append(c)
    return out


def compute_alerts(row: Dict[str, Any]) -> List[str]:
    alerts: List[str] = []
    if row.get("cover_is_yt_thumb") or row.get("album") == "YouTube":
        alerts.append("YOUTUBE_FALLBACK")
    elif is_compilation_album(row.get("album", ""), row.get("album_artist", "")):
        alerts.append("COMPILATION")
    if row.get("duration_diff", 0) and float(row["duration_diff"]) > 25.0:
        alerts.append("DURATION_MISMATCH")
    if row.get("filename_collision"):
        alerts.append("COLLISION")
    return alerts


def resolve_folder(
    folder_path: str,
    artist_hint: str,
    job: JobState,
    filenames: Optional[List[str]] = None,
    track_hints: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    folder = Path(folder_path).expanduser().resolve()
    if not folder.exists() or not folder.is_dir():
        raise ValueError(f"La carpeta no existe: {folder}")

    if filenames is not None:
        # Preservar el orden exacto de la playlist / sesión de descarga
        by_lower = {p.name.lower(): p for p in folder.glob("*.mp3")}
        mp3s: List[Path] = []
        seen_lower = set()
        for name in filenames:
            clean_key = Path(name).name.lower() if (name or "").strip() else ""
            if clean_key and clean_key not in seen_lower and clean_key in by_lower:
                seen_lower.add(clean_key)
                mp3s.append(by_lower[clean_key])
        if not mp3s:
            raise ValueError("No se encontraron en la carpeta los archivos .mp3 descargados en esta sesión.")
    else:
        mp3s = sorted(folder.glob("*.mp3"), key=lambda p: p.name.lower())
        if not mp3s:
            raise ValueError("No se encontraron archivos .mp3 en la carpeta seleccionada.")

    artist_hint = (artist_hint or "").strip()
    hints_map = track_hints or {}
    discog = fetch_artist_discography(artist_hint, job=job) if artist_hint else []
    ytm = YTMusic()

    tracks: List[Dict[str, Any]] = []
    total = len(mp3s)
    base_pct = 10.0 if discog else 2.0

    for idx, mp3 in enumerate(mp3s, 1):
        job.check_cancelled()
        m = YT_ID_RE.search(mp3.stem)
        vid = m.group(1) if m else ""
        try:
            local_dur = round(MP3(mp3).info.length, 2)
        except Exception:
            local_dur = 0.0

        cleaned = clean_stem(mp3.stem)
        hint = hints_map.get(vid) or hints_map.get(mp3.name.lower()) or {}
        hint_title = nfc(str(hint.get("title") or ""))
        hint_artist = nfc(str(hint.get("artist") or ""))
        hint_album = nfc(str(hint.get("album") or ""))
        if hint_title and hint_artist:
            cleaned = f"{hint_artist} - {hint_title}"
        elif hint_title:
            cleaned = hint_title

        yt = fetch_yt_info(ytm, vid)

        all_cands: List[Dict[str, Any]] = []
        if discog:
            all_cands.extend(discog)

        scored_discog = sorted(
            [(score_candidate(c, cleaned, yt, local_dur), c) for c in all_cands],
            key=lambda x: x[0],
            reverse=True,
        )
        best_s = scored_discog[0][0] if scored_discog else -999.0

        # Si no hay match excelente en discografía, busca en iTunes + Deezer
        if best_s < 88.0:
            if hint_title and hint_artist:
                q = f"{hint_artist} {hint_title}"
            else:
                q = f"{artist_hint} {cleaned}" if (artist_hint and norm(artist_hint) not in norm(cleaned)) else cleaned
                if yt.get("yt_type") in ("MUSIC_VIDEO_TYPE_ATV", "MUSIC_VIDEO_TYPE_OMV") and yt.get("yt_author"):
                    q = f"{yt['yt_author']} {clean_stem(yt['yt_title'])}"

            api_cands = search_itunes(q, country="US", limit=10, delay=0.75) + search_deezer(q, limit=8, delay=0.15)
            all_cands.extend(api_cands)

        scored_all = []
        for c in all_cands:
            sc = score_candidate(c, cleaned, yt, local_dur)
            if hint_album and norm(hint_album) == norm(c.get("album", "")):
                sc = round(sc + 6.0, 2)
            scored_all.append((sc, c))
        scored_all.sort(key=lambda x: x[0], reverse=True)

        alternatives = _dedup_alternatives(scored_all, limit=6)
        best_s = scored_all[0][0] if scored_all else 0.0
        best_c = scored_all[0][1] if scored_all else None

        if best_c and best_s >= 72.0:
            chosen = enrich_deezer(best_c) if best_c.get("source") == "Deezer" else dict(best_c)
            chosen.pop("dz_tid", None)
            chosen.pop("dz_aid", None)
            dur_diff = round(abs(float(chosen.get("duration") or 0) - local_dur), 1) if chosen.get("duration") else 0.0
            row = {
                "id": idx,
                "original_filename": mp3.name,
                "video_id": vid,
                "local_duration": local_dur,
                "duration_diff": dur_diff,
                "score": best_s,
                "source": chosen["source"],
                "title": chosen["title"],
                "artist": chosen["artist"],
                "album": chosen["album"],
                "album_artist": chosen["album_artist"] or chosen["artist"],
                "year": chosen["year"] or yt.get("yt_year", ""),
                "genre": chosen["genre"],
                "track_number": int(chosen.get("track_number") or 0),
                "track_total": int(chosen.get("track_total") or 0),
                "disc_number": int(chosen.get("disc_number") or 1),
                "disc_total": int(chosen.get("disc_total") or 1),
                "cover_url": chosen["cover_url"] or (f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg" if vid else ""),
                "cover_is_yt_thumb": not bool(chosen["cover_url"]),
                "yt_title": yt.get("yt_title", ""),
                "yt_author": yt.get("yt_author", ""),
                "yt_year": yt.get("yt_year", ""),
                "alternatives": alternatives,
            }
        else:
            title = cleaned.split(" - ", 1)[1] if " - " in cleaned else cleaned
            artist = (
                cleaned.split(" - ", 1)[0]
                if " - " in cleaned
                else (yt.get("yt_author") or artist_hint or "Artista Desconocido")
            )
            row = {
                "id": idx,
                "original_filename": mp3.name,
                "video_id": vid,
                "local_duration": local_dur,
                "duration_diff": 0.0,
                "score": best_s,
                "source": "YouTube",
                "title": nfc(title),
                "artist": nfc(artist),
                "album": "YouTube",
                "album_artist": "Various Artists",
                "year": yt.get("yt_year", ""),
                "genre": "Other",
                "track_number": 0,
                "track_total": 0,
                "disc_number": 1,
                "disc_total": 1,
                "cover_url": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg" if vid else "",
                "cover_is_yt_thumb": True,
                "yt_title": yt.get("yt_title", ""),
                "yt_author": yt.get("yt_author", ""),
                "yt_year": yt.get("yt_year", ""),
                "alternatives": alternatives,
            }

        row["proposed_filename"] = f"{sanitize_filename(row['title'])}.mp3"
        row["filename_collision"] = False
        row["alerts"] = compute_alerts(row)
        tracks.append(row)

        pct = base_pct + (idx / total) * (98.0 - base_pct)
        job.emit(
            "track_resolved",
            {
                "progress": round(pct, 1),
                "current": idx,
                "total": total,
                "message": f"[{idx}/{total}] {row['artist']} — {row['title']}",
                "track": row,
            },
        )

    # Recalcular colisiones de nombre en el lote completo
    counts: Dict[str, int] = {}
    for r in tracks:
        k = r["proposed_filename"].lower()
        counts[k] = counts.get(k, 0) + 1
    for r in tracks:
        r["filename_collision"] = counts[r["proposed_filename"].lower()] > 1
        r["alerts"] = compute_alerts(r)

    return {
        "folder": str(folder),
        "artist_hint": artist_hint,
        "total": len(tracks),
        "tracks": tracks,
    }
