/* KiwiTape — Interfaz SPA con SSE, edición en línea y modal de alternativas */

const state = {
  step: 1,
  folder: "",
  artistHint: "",
  tracks: [],
  filter: "all",
  search: "",
  activeAltIdx: null,
  activeCoverIdx: null,
  pendingDownloadChoice: null,
  activeEventSource: null,
  busy: false,
  ffmpegReady: true,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

const SESSION_TOKEN =
  document.querySelector('meta[name="kiwitape-token"]')?.getAttribute("content") ||
  document.querySelector('meta[name="dp3-token"]')?.getAttribute("content") ||
  "";

function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers || {});
  if (SESSION_TOKEN) headers.set("X-KiwiTape-Token", SESSION_TOKEN);
  return fetch(url, { ...options, headers });
}

const COMPILATION_WORDS = [
  "greatest hits", "very best", "essential", "platinum collection", "super hits",
  "the highlights", "smash hits", "grandes exitos", "grandes éxitos", "20 exitos",
  "biggest hits", "gold - the best", "the singles", "retro songs", "karaoke",
  "tribute", "lullaby", "top hits", "best of", "anthology",
];

function sanitizeFilename(name) {
  let s = (name || "")
    .replace(/\//g, "-")
    .replace(/⧸/g, "-")
    .replace(/｜/g, "-")
    .replace(/：/g, " - ")
    .replace(/["＂？]/g, "")
    .replace(/[<>:"/\\|?*]/g, "")
    .replace(/\s+/g, " ")
    .replace(/^[ .]+|[ .]+$/g, "");
  return s || "Sin Titulo";
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

const notifyAudio = new Audio("/static/notify.mp3");
notifyAudio.preload = "auto";

function playNotifySound() {
  try {
    notifyAudio.currentTime = 0;
    const p = notifyAudio.play();
    if (p && typeof p.catch === "function") p.catch(() => {});
  } catch {
    // Ignorar si el navegador bloquea reproducción
  }
}

function toast(msg, type = "info", opts = {}) {
  const duration = Number(opts.duration || 4000);
  const el = document.createElement("div");
  el.className = `toast ${type}`;

  const textSpan = document.createElement("span");
  textSpan.className = "toast-text";
  textSpan.textContent = msg;

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "toast-close";
  closeBtn.setAttribute("aria-label", "Cerrar notificación");
  closeBtn.textContent = "✕";

  let timer = null;
  const dismiss = () => {
    if (timer) clearTimeout(timer);
    el.remove();
  };
  closeBtn.addEventListener("click", dismiss);

  el.appendChild(textSpan);
  el.appendChild(closeBtn);
  $("#toast-container").appendChild(el);

  if (opts.playSound) {
    playNotifySound();
  }

  timer = setTimeout(dismiss, duration);
}

function coverPreviewUrl(track, size = 180) {
  const params = new URLSearchParams({
    url: track.cover_url || "",
    is_yt: track.cover_is_yt_thumb ? "true" : "false",
    vid: track.video_id || "",
    size: String(size),
    token: SESSION_TOKEN,
  });
  return `/api/cover-preview?${params.toString()}`;
}

function recomputeDerived() {
  const counts = {};
  for (const t of state.tracks) {
    t.proposed_filename = `${sanitizeFilename(t.title)}.mp3`;
    const k = t.proposed_filename.toLowerCase();
    counts[k] = (counts[k] || 0) + 1;
  }

  for (const t of state.tracks) {
    const alerts = [];
    const albLow = (t.album || "").toLowerCase();
    const aaLow = (t.album_artist || "").toLowerCase();
    t.filename_collision = counts[t.proposed_filename.toLowerCase()] > 1;

    if (t.cover_is_yt_thumb || albLow === "youtube") {
      alerts.push("YOUTUBE_FALLBACK");
    } else if (
      aaLow === "various artists" ||
      aaLow === "varios artistas" ||
      COMPILATION_WORDS.some((w) => albLow.includes(w))
    ) {
      alerts.push("COMPILATION");
    }
    if (t.duration_diff && Number(t.duration_diff) > 25) {
      alerts.push("DURATION_MISMATCH");
    }
    if (t.filename_collision) {
      alerts.push("COLLISION");
    }
    t.alerts = alerts;
  }
}

function goToStep(step) {
  state.step = step;
  for (const n of [1, 2, 3]) {
    $(`#view-step-${n}`).classList.toggle("hidden", n !== step);
    const pill = $(`#step-btn-${n}`);
    pill.classList.toggle("active", n === step);
    pill.classList.toggle("done", n < step);
  }
  if (step >= 2) $("#step-btn-2").disabled = false;
  if (step >= 3) $("#step-btn-3").disabled = false;
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function setBusy(flag) {
  state.busy = flag;
  $("#btn-yt-download-resolve").disabled = flag;
  $("#btn-yt-download-only").disabled = flag;
  $("#btn-local-resolve").disabled = flag;
}

function closeEventSource() {
  if (state.activeEventSource) {
    state.activeEventSource.close();
    state.activeEventSource = null;
  }
}

function streamJob(jobId, handlers) {
  closeEventSource();
  const es = new EventSource(`/api/jobs/${jobId}/events?token=${encodeURIComponent(SESSION_TOKEN)}`);
  state.activeEventSource = es;

  es.onmessage = (e) => {
    let ev;
    try {
      ev = JSON.parse(e.data);
    } catch {
      return;
    }
    if (ev.type === "ping") return;
    if (ev.type === "complete") {
      closeEventSource();
      handlers.onComplete?.(ev.result, ev);
      return;
    }
    if (ev.type === "error") {
      closeEventSource();
      handlers.onError?.(ev.error || ev.message || "Error inesperado");
      return;
    }
    handlers.onEvent?.(ev);
  };

  es.onerror = () => {
    closeEventSource();
    handlers.onError?.("Se perdió la conexión con el servidor local.");
  };
}

/* ==================== INIT & HEALTH ==================== */
async function initHealth() {
  try {
    const res = await apiFetch("/api/config");
    const data = await res.json();
    state.ffmpegReady = !!data.ffmpeg_ready;
    const badge = $("#ffmpeg-badge");
    if (data.ffmpeg_ready) {
      badge.textContent = "FFmpeg listo";
      badge.className = "status-pill ok";
      $("#ffmpeg-warning").classList.add("hidden");
    } else {
      badge.textContent = "FFmpeg no encontrado";
      badge.className = "status-pill warn";
      $("#ffmpeg-warning").classList.remove("hidden");
    }
    if (!$("#yt-folder").value && data.default_folder) {
      $("#yt-folder").value = data.default_folder;
    }
  } catch {
    $("#ffmpeg-badge").textContent = "Sin conexión";
    $("#ffmpeg-badge").className = "status-pill warn";
  }
}

async function checkLocalFolder(path) {
  const statusEl = $("#local-folder-status");
  if (!path.trim()) {
    statusEl.textContent = "Selecciona una carpeta para ver cuántos archivos .mp3 contiene.";
    statusEl.className = "folder-status muted";
    return;
  }
  try {
    const r = await apiFetch(`/api/folder-info?path=${encodeURIComponent(path.trim())}`);
    const d = await r.json();
    if (!d.exists) {
      statusEl.textContent = "La carpeta indicada no existe.";
      statusEl.className = "folder-status err";
    } else if (d.mp3_count === 0) {
      statusEl.textContent = "Carpeta encontrada, pero no contiene archivos .mp3.";
      statusEl.className = "folder-status err";
    } else {
      statusEl.textContent = `✓ ${d.mp3_count} archivo(s) .mp3 encontrados listos para analizar.`;
      statusEl.className = "folder-status ok";
    }
  } catch {
    statusEl.textContent = "No se pudo consultar la carpeta.";
    statusEl.className = "folder-status err";
  }
}

async function pickFolderInto(inputEl, onSelected) {
  try {
    const r = await apiFetch("/api/pick-folder", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ initial_dir: inputEl.value || "" }),
    });
    const d = await r.json();
    if (!d.cancelled && d.path) {
      inputEl.value = d.path;
      onSelected?.(d.path);
    }
  } catch (err) {
    toast("No se pudo abrir el explorador nativo de carpetas.", "err");
  }
}

/* ==================== STEP 1: DOWNLOAD & RESOLVE ==================== */
const ALLOWED_YOUTUBE_HOSTS = new Set([
  "youtube.com",
  "www.youtube.com",
  "m.youtube.com",
  "music.youtube.com",
  "youtu.be",
  "www.youtu.be",
]);

function validateYouTubeUrlClient(raw) {
  const cleaned = (raw || "").trim();
  if (!cleaned) return { ok: false, error: "Ingresa una URL de YouTube." };

  let parsed;
  try {
    parsed = new URL(cleaned);
  } catch {
    return {
      ok: false,
      error: "Ingresa un enlace válido de YouTube (ej. https://www.youtube.com/watch?v=... o https://youtu.be/...).",
    };
  }

  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return { ok: false, error: "La URL debe comenzar con https:// o http://." };
  }

  const host = (parsed.hostname || "").toLowerCase().replace(/\.$/, "");
  if (!ALLOWED_YOUTUBE_HOSTS.has(host) && !host.endsWith(".youtube.com")) {
    return {
      ok: false,
      error: "Solo se permiten enlaces de YouTube (youtube.com, youtu.be o music.youtube.com).",
    };
  }

  const path = (parsed.pathname || "").replace(/^\/+|\/+$/g, "");
  const hasVideo = Boolean((parsed.searchParams.get("v") || "").trim());
  const hasList = Boolean((parsed.searchParams.get("list") || "").trim());

  if (host === "youtu.be" || host === "www.youtu.be") {
    const seg = path.split("/")[0] || "";
    if (!/^[A-Za-z0-9_-]{6,}$/.test(seg)) {
      return { ok: false, error: "El enlace de youtu.be debe incluir un ID de video válido." };
    }
    return { ok: true };
  }

  if (!path && !hasVideo && !hasList) {
    return { ok: false, error: "Ingresa el enlace directo a un video o playlist de YouTube." };
  }
  if (path === "watch" && !hasVideo && !hasList) {
    return { ok: false, error: "El enlace de YouTube no contiene un video ni una playlist válida." };
  }
  if (path === "playlist" && !hasList) {
    return { ok: false, error: "El enlace de playlist de YouTube no contiene un parámetro list= válido." };
  }
  return { ok: true };
}

function detectVideoWithList(raw) {
  try {
    const parsed = new URL((raw || "").trim());
    const host = (parsed.hostname || "").toLowerCase().replace(/\.$/, "");
    const listId = (parsed.searchParams.get("list") || "").trim();
    if (!listId) return null;

    let videoId = (parsed.searchParams.get("v") || "").trim();
    if (!videoId && (host === "youtu.be" || host === "www.youtu.be")) {
      const seg = (parsed.pathname || "").replace(/^\/+|\/+$/g, "").split("/")[0] || "";
      if (/^[A-Za-z0-9_-]{6,}$/.test(seg)) videoId = seg;
    }
    if (!videoId) return null;

    const isMix = /^(RD|UL)/i.test(listId);
    return { videoId, listId, isMix };
  } catch {
    return null;
  }
}

function openPlaylistChoiceModal(info, onSelect) {
  state.pendingDownloadChoice = onSelect;
  $("#modal-choice-title").textContent = info.isMix
    ? "Enlace de Mix detectado"
    : "Canción dentro de una playlist";
  $("#modal-choice-desc").textContent = info.isMix
    ? "Este enlace reproduce una canción específica dentro de un Mix automático de YouTube. ¿Quieres descargar solo esta canción o el Mix completo?"
    : "Este enlace reproduce una canción dentro de una playlist de YouTube. ¿Quieres descargar solo esta canción o la playlist completa?";
  $("#btn-choice-playlist").textContent = info.isMix ? "Mix completo" : "Playlist completa";
  $("#modal-playlist-choice").classList.remove("hidden");
}

function closePlaylistChoiceModal() {
  $("#modal-playlist-choice").classList.add("hidden");
  state.pendingDownloadChoice = null;
}

function hideStep1Progress() {
  $("#progress-card").classList.add("hidden");
}

function showStep1Progress(title, msg) {
  const card = $("#progress-card");
  card.classList.remove("hidden");
  $("#progress-title").textContent = title;
  $("#progress-message").textContent = msg;
  $("#progress-pct").textContent = "0%";
  $("#progress-bar-fill").style.width = "0%";
  $("#progress-log").innerHTML = "";
}

function appendLog(line) {
  const log = $("#progress-log");
  const div = document.createElement("div");
  div.textContent = line;
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
}

async function runResolve(folder, artist, filenames = null) {
  setBusy(true);
  state.folder = folder;
  state.artistHint = artist;
  state.tracks = [];

  try {
    const body = { folder, artist };
    if (Array.isArray(filenames) && filenames.length > 0) {
      body.filenames = filenames;
    }
    const r = await apiFetch("/api/resolve", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || "No se pudo iniciar la resolución.");

    showStep1Progress(
      artist ? `Buscando metadatos (Modo Discografía: ${artist})...` : "Buscando metadatos oficiales...",
      Array.isArray(filenames) && filenames.length > 0
        ? `Analizando ${filenames.length} pista(s) descargada(s) en esta sesión...`
        : "Consultando YouTube Music, iTunes y Deezer..."
    );

    streamJob(data.job_id, {
      onEvent(ev) {
        if (ev.progress !== undefined) {
          $("#progress-pct").textContent = `${Math.round(ev.progress)}%`;
          $("#progress-bar-fill").style.width = `${ev.progress}%`;
        }
        if (ev.message) {
          $("#progress-message").textContent = ev.message;
          appendLog(ev.message);
        }
      },
      onComplete(result) {
        setBusy(false);
        $("#progress-pct").textContent = "100%";
        $("#progress-bar-fill").style.width = "100%";
        state.folder = result.folder;
        state.tracks = result.tracks || [];
        state.filter = "all";
        state.search = "";
        $("#table-search").value = "";
        recomputeDerived();
        renderReviewView();
        goToStep(2);
        toast(`Metadatos listos: ${state.tracks.length} canciones listas para revisar.`, "ok", {
          duration: 15000,
          playSound: true,
        });
      },
      onError(errMsg) {
        setBusy(false);
        toast(errMsg, "err");
        $("#progress-message").textContent = `Error: ${errMsg}`;
      },
    });
  } catch (err) {
    setBusy(false);
    hideStep1Progress();
    toast(err.message, "err");
  }
}

async function runDownload(andResolve, noPlaylistOverride = null) {
  const url = $("#yt-url").value.trim();
  const folder = $("#yt-folder").value.trim();
  const quality = $("#yt-quality").value;
  const artist = $("#yt-artist").value.trim();
  const skipDuplicates = $("#yt-skip-duplicates").checked;

  const urlCheck = validateYouTubeUrlClient(url);
  if (!urlCheck.ok) {
    hideStep1Progress();
    $("#yt-url").focus();
    return toast(urlCheck.error, "err");
  }
  if (!folder) {
    hideStep1Progress();
    return toast("Elige una carpeta destino.", "err");
  }
  if (!state.ffmpegReady) {
    hideStep1Progress();
    return toast("Instala FFmpeg antes de descargar desde YouTube.", "err");
  }

  // Si la URL incluye video + Mix/playlist, preguntar antes de descargar todo
  if (noPlaylistOverride === null) {
    const mixInfo = detectVideoWithList(url);
    if (mixInfo) {
      openPlaylistChoiceModal(mixInfo, (onlySingle) => {
        runDownload(andResolve, onlySingle);
      });
      return;
    }
  }

  const noPlaylist = Boolean(noPlaylistOverride);
  setBusy(true);

  try {
    const r = await apiFetch("/api/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url,
        folder,
        quality,
        skip_duplicates: skipDuplicates,
        no_playlist: noPlaylist,
      }),
    });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || "No se pudo iniciar la descarga.");

    showStep1Progress(
      noPlaylist ? "Descargando canción de YouTube a MP3..." : "Descargando desde YouTube a MP3...",
      "Conectando con yt-dlp..."
    );

    streamJob(data.job_id, {
      onEvent(ev) {
        if (ev.progress !== undefined) {
          $("#progress-pct").textContent = `${Math.round(ev.progress)}%`;
          $("#progress-bar-fill").style.width = `${ev.progress}%`;
        }
        if (ev.message) {
          $("#progress-message").textContent = ev.message;
          if (ev.message.includes("Listo:") || ev.message.includes("Encontradas")) {
            appendLog(ev.message);
          }
        }
      },
      onComplete(result) {
        const sessionFiles = Array.isArray(result.downloaded_files) ? result.downloaded_files : [];
        const dupInfo = result.skipped_duplicates ? ` (${result.skipped_duplicates} duplicados omitidos)` : "";

        if (sessionFiles.length === 0) {
          setBusy(false);
          const firstWarn = result.warnings && result.warnings.length ? ` Detalle: ${result.warnings[0]}` : "";
          appendLog(`No se pudo descargar ningún MP3 nuevo.${firstWarn}`);
          $("#progress-message").textContent = `No se descargó ningún MP3.${firstWarn}`;
          toast(`No se descargó ninguna canción nueva.${firstWarn}`, "err", {
            duration: 15000,
            playSound: true,
          });
          return;
        }

        appendLog(`Descarga finalizada: ${sessionFiles.length} pista(s) en esta sesión${dupInfo}.`);
        if (result.warnings && result.warnings.length) {
          toast(
            `Descarga lista (${sessionFiles.length} pista(s) nueva(s)${dupInfo}) con ${result.warnings.length} aviso(s) de YouTube.`,
            "info",
            { duration: 15000, playSound: true }
          );
        } else {
          toast(
            `Descarga completada: ${sessionFiles.length} pista(s) nueva(s)${dupInfo}.`,
            "ok",
            { duration: 15000, playSound: true }
          );
        }
        if (andResolve) {
          runResolve(result.folder, artist, sessionFiles);
        } else {
          setBusy(false);
          $("#local-folder").value = result.folder;
          checkLocalFolder(result.folder);
        }
      },
      onError(errMsg) {
        setBusy(false);
        toast(errMsg, "err");
        $("#progress-message").textContent = `Error: ${errMsg}`;
      },
    });
  } catch (err) {
    setBusy(false);
    hideStep1Progress();
    toast(err.message, "err");
  }
}

/* ==================== STEP 2: REVIEW RENDERING ==================== */
function getFilteredIndices() {
  const q = state.search.trim().toLowerCase();
  const out = [];
  state.tracks.forEach((t, idx) => {
    const isYt = t.cover_is_yt_thumb || (t.album || "").toLowerCase() === "youtube";
    const hasAlerts = t.alerts && t.alerts.length > 0;
    const isCol = !!t.filename_collision;

    if (state.filter === "official" && isYt) return;
    if (state.filter === "alerts" && !hasAlerts) return;
    if (state.filter === "youtube" && !isYt) return;
    if (state.filter === "collision" && !isCol) return;

    if (q) {
      const hay = `${t.title} ${t.artist} ${t.album} ${t.album_artist} ${t.original_filename}`.toLowerCase();
      if (!hay.includes(q)) return;
    }
    out.push(idx);
  });
  return out;
}

function getExtraDuplicateIndices() {
  const groups = new Map();
  state.tracks.forEach((t, idx) => {
    const k = (t.proposed_filename || "").toLowerCase();
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push({ idx, t });
  });

  const toDelete = [];
  for (const entries of groups.values()) {
    if (entries.length <= 1) continue;
    // Conservar la mejor copia: no-compilación, no-YouTube fallback, mayor score, menor diferencia de duración
    entries.sort((a, b) => {
      const aScore =
        (a.t.cover_is_yt_thumb ? -50 : 0) +
        (a.t.alerts.includes("COMPILATION") ? -30 : 0) +
        Number(a.t.score || 0) -
        Number(a.t.duration_diff || 0) * 0.5;
      const bScore =
        (b.t.cover_is_yt_thumb ? -50 : 0) +
        (b.t.alerts.includes("COMPILATION") ? -30 : 0) +
        Number(b.t.score || 0) -
        Number(b.t.duration_diff || 0) * 0.5;
      return bScore - aScore;
    });
    for (let i = 1; i < entries.length; i++) {
      toDelete.push(entries[i].idx);
    }
  }
  return toDelete;
}

function updateCountsAndFooter() {
  let official = 0, alerts = 0, yt = 0, collisions = 0;
  for (const t of state.tracks) {
    const isYt = t.cover_is_yt_thumb || (t.album || "").toLowerCase() === "youtube";
    if (isYt) yt++; else official++;
    if (t.alerts && t.alerts.length > 0) alerts++;
    if (t.filename_collision) collisions++;
  }
  $("#cnt-all").textContent = state.tracks.length;
  $("#cnt-official").textContent = official;
  $("#cnt-alerts").textContent = alerts;
  $("#cnt-youtube").textContent = yt;
  $("#cnt-collision").textContent = collisions;
  $("#apply-count").textContent = state.tracks.length;

  const extraDups = getExtraDuplicateIndices();
  const btnDups = $("#btn-delete-duplicates");
  if (extraDups.length > 0) {
    btnDups.classList.remove("hidden");
    $("#dup-extra-count").textContent = extraDups.length;
  } else {
    btnDups.classList.add("hidden");
  }

  const btnApply = $("#btn-apply-all");
  const footerStatus = $("#footer-status");
  if (collisions > 0) {
    btnApply.disabled = true;
    footerStatus.className = "footer-status danger";
    footerStatus.textContent = `⚠ Hay ${collisions} pista(s) con nombre repetido (${extraDups.length} copia(s) extra). Usa "Eliminar duplicados" o edita los títulos antes de aplicar.`;
  } else {
    btnApply.disabled = state.tracks.length === 0;
    footerStatus.className = "footer-status";
    footerStatus.innerHTML = `Listo para escribir <strong>ID3v2.3 (UTF-16)</strong>, incrustar portadas <strong>600×600 JPEG</strong> y renombrar a <code>Título.mp3</code>.`;
  }
}

function renderBadges(t) {
  const parts = [];
  if (t.alerts.includes("COLLISION")) parts.push(`<span class="badge badge-danger">Colisión</span>`);
  if (t.alerts.includes("COMPILATION")) parts.push(`<span class="badge badge-warn">Recopilatorio</span>`);
  if (t.alerts.includes("YOUTUBE_FALLBACK")) parts.push(`<span class="badge badge-info">Álbum YouTube</span>`);
  if (t.alerts.includes("DURATION_MISMATCH")) parts.push(`<span class="badge badge-warn">Duración ±${t.duration_diff}s</span>`);
  if (t.source) parts.push(`<span class="badge badge-muted">${escapeHtml(t.source)}</span>`);
  return parts.join("");
}

function renderReviewView() {
  $("#review-folder-label").textContent = state.folder;
  $$("#filter-pills .pill").forEach((p) => p.classList.toggle("active", p.dataset.filter === state.filter));
  updateCountsAndFooter();

  const indices = getFilteredIndices();
  const tbody = $("#tracks-tbody");
  if (!indices.length) {
    tbody.innerHTML = `<tr><td colspan="6" style="text-align:center; padding:32px; color:var(--text-muted);">No hay canciones que coincidan con este filtro.</td></tr>`;
    return;
  }

  tbody.innerHTML = indices
    .map((idx) => {
      const t = state.tracks[idx];
      return `
        <tr data-idx="${idx}" class="${t.filename_collision ? "row-collision" : ""}">
          <td>
            <img class="cover-thumb" data-action="cover" src="${coverPreviewUrl(t)}" loading="lazy" alt="Portada" title="Clic para ampliar o cambiar portada" />
          </td>
          <td>
            <div class="cell-stack">
              <input class="cell-input" type="text" spellcheck="false" data-field="title" value="${escapeHtml(t.title)}" placeholder="Título" />
              <div class="final-name ${t.filename_collision ? "collision" : ""}">→ ${escapeHtml(t.proposed_filename)}</div>
              <div class="orig-name" title="Archivo original">${escapeHtml(t.original_filename)}</div>
              <div class="badges">${renderBadges(t)}</div>
            </div>
          </td>
          <td>
            <div class="cell-stack">
              <input class="cell-input" type="text" spellcheck="false" data-field="artist" value="${escapeHtml(t.artist)}" placeholder="Artista" />
              <input class="cell-input secondary" type="text" spellcheck="false" data-field="album_artist" value="${escapeHtml(t.album_artist)}" placeholder="Artista del álbum (TPE2)" title="Artista del álbum (Auxio agrupa por este campo)" />
            </div>
          </td>
          <td>
            <div class="cell-stack">
              <input class="cell-input" type="text" spellcheck="false" data-field="album" value="${escapeHtml(t.album)}" placeholder="Álbum" />
              <input class="cell-input secondary" type="text" spellcheck="false" data-field="genre" value="${escapeHtml(t.genre)}" placeholder="Género" />
            </div>
          </td>
          <td>
            <div class="cell-stack">
              <input class="cell-input" type="text" spellcheck="false" data-field="year" value="${escapeHtml(t.year)}" placeholder="Año" maxlength="4" />
              <div class="inline-pair">
                <input class="cell-input secondary" type="number" min="0" data-field="track_number" value="${t.track_number || ""}" placeholder="#" title="Número de pista" />
                <input class="cell-input secondary" type="number" min="0" data-field="track_total" value="${t.track_total || ""}" placeholder="Tot" title="Total de pistas del álbum" />
              </div>
            </div>
          </td>
          <td>
            <div class="row-actions">
              <button class="btn btn-secondary btn-sm" data-action="alts" type="button">Ver alternativas</button>
              <button class="btn btn-ghost btn-sm" data-action="youtube" type="button">Enviar a YouTube</button>
              <button class="btn btn-danger-ghost btn-sm" data-action="delete" type="button" title="Envía el archivo MP3 a la Papelera y lo quita de la lista">Eliminar</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

function sendTrackToYoutube(idx) {
  const t = state.tracks[idx];
  t.album = "YouTube";
  t.album_artist = "Various Artists";
  t.track_number = 0;
  t.track_total = 0;
  t.cover_is_yt_thumb = true;
  t.cover_url = t.video_id ? `https://i.ytimg.com/vi/${t.video_id}/hqdefault.jpg` : t.cover_url;
  t.source = "YouTube";
  if (!t.genre) t.genre = "Other";
  recomputeDerived();
  renderReviewView();
}

async function deleteTracksByIndices(indices, confirmMsg) {
  if (!indices.length) return;
  if (confirmMsg && !window.confirm(confirmMsg)) return;

  const filenames = indices.map((i) => state.tracks[i].original_filename);
  try {
    const r = await apiFetch("/api/delete-tracks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ folder: state.folder, filenames }),
    });
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || "No se pudo eliminar el archivo.");

    const deletedSet = new Set(d.deleted || []);
    state.tracks = state.tracks.filter((t) => !deletedSet.has(t.original_filename));
    recomputeDerived();
    renderReviewView();

    const destino = d.recycled_count > 0 ? "a la Papelera" : "del disco";
    toast(`Se eliminaron ${d.deleted_count} archivo(s) ${destino}.`, "ok");
    if (d.errors && d.errors.length) {
      toast(`Avisos al borrar: ${d.errors[0]}`, "err");
    }
  } catch (err) {
    toast(err.message, "err");
  }
}

/* ==================== MODAL: ALTERNATIVES ==================== */
function openAlternativesModal(idx) {
  state.activeAltIdx = idx;
  const t = state.tracks[idx];
  $("#modal-alts-title").textContent = `Alternativas para «${t.title}»`;
  $("#modal-alts-sub").textContent = t.original_filename;
  $("#modal-search-input").value = `${t.artist} ${t.title}`.trim();
  renderAlternativesList(t.alternatives || []);
  $("#modal-alts").classList.remove("hidden");
}

function renderAlternativesList(list) {
  const box = $("#modal-alts-list");
  if (!list.length) {
    box.innerHTML = `<p class="muted" style="text-align:center; padding:24px;">No hay alternativas guardadas. Usa el buscador arriba para consultar iTunes y Deezer en vivo.</p>`;
    return;
  }
  box.innerHTML = list
    .map((alt, i) => {
      const preview = `/api/cover-preview?url=${encodeURIComponent(alt.cover_url || "")}&is_yt=false&size=140&token=${encodeURIComponent(SESSION_TOKEN)}`;
      const compBadge = alt.is_compilation ? `<span class="badge badge-warn">Recopilatorio</span>` : "";
      const trk = alt.track_number ? ` · Pista ${alt.track_number}${alt.track_total ? "/" + alt.track_total : ""}` : "";
      return `
        <div class="alt-item" data-alt-index="${i}">
          <img src="${preview}" loading="lazy" alt="Portada" />
          <div class="alt-info">
            <div class="alt-title">${escapeHtml(alt.title)}</div>
            <div class="alt-meta">${escapeHtml(alt.artist)} — <strong>${escapeHtml(alt.album)}</strong> ${alt.year ? `(${escapeHtml(alt.year)})` : ""}${trk}</div>
            <div class="badges" style="margin-top:4px;">
              <span class="badge badge-muted">${escapeHtml(alt.source || "")}</span>
              ${alt.genre ? `<span class="badge badge-muted">${escapeHtml(alt.genre)}</span>` : ""}
              ${compBadge}
            </div>
          </div>
          <button class="btn btn-primary btn-sm" type="button">Elegir</button>
        </div>
      `;
    })
    .join("");

  box.querySelectorAll(".alt-item").forEach((el) => {
    el.addEventListener("click", () => {
      const alt = list[Number(el.dataset.altIndex)];
      applyAlternativeToTrack(state.activeAltIdx, alt);
      closeAlternativesModal();
    });
  });
}

function applyAlternativeToTrack(idx, alt) {
  const t = state.tracks[idx];
  t.title = alt.title || t.title;
  t.artist = alt.artist || t.artist;
  t.album = alt.album || t.album;
  t.album_artist = alt.album_artist || alt.artist || t.album_artist;
  if (alt.year) t.year = alt.year;
  if (alt.genre) t.genre = alt.genre;
  t.track_number = alt.track_number || 0;
  t.track_total = alt.track_total || 0;
  t.disc_number = alt.disc_number || 1;
  t.disc_total = alt.disc_total || 1;
  if (alt.cover_url) {
    t.cover_url = alt.cover_url;
    t.cover_is_yt_thumb = false;
  }
  t.source = alt.source || t.source;
  t.duration_diff = alt.duration && t.local_duration ? Math.round(Math.abs(alt.duration - t.local_duration) * 10) / 10 : 0;
  recomputeDerived();
  renderReviewView();
  toast(`Actualizado: ${t.artist} — ${t.title} (${t.album})`, "ok");
}

function closeAlternativesModal() {
  $("#modal-alts").classList.add("hidden");
  state.activeAltIdx = null;
}

async function runModalSearch() {
  const q = $("#modal-search-input").value.trim();
  if (!q) return;
  const box = $("#modal-alts-list");
  box.innerHTML = `<p class="muted" style="text-align:center; padding:24px;">Buscando en iTunes y Deezer...</p>`;
  try {
    const r = await apiFetch(`/api/search?q=${encodeURIComponent(q)}`);
    const d = await r.json();
    const list = d.results || [];
    if (state.activeAltIdx !== null) {
      state.tracks[state.activeAltIdx].alternatives = list;
    }
    renderAlternativesList(list);
  } catch {
    box.innerHTML = `<p class="muted" style="text-align:center; padding:24px;">Error al buscar alternativas.</p>`;
  }
}

/* ==================== MODAL: COVER PREVIEW ==================== */
function openCoverModal(idx) {
  state.activeCoverIdx = idx;
  const t = state.tracks[idx];
  $("#modal-cover-title").textContent = `${t.title}`;
  $("#modal-cover-img").src = coverPreviewUrl(t, 400);
  $("#modal-cover-url").value = t.cover_is_yt_thumb ? "" : (t.cover_url || "");
  $("#modal-cover").classList.remove("hidden");
}

function closeCoverModal() {
  $("#modal-cover").classList.add("hidden");
  state.activeCoverIdx = null;
}

/* ==================== STEP 3: APPLY & VERIFY ==================== */
async function runApply() {
  recomputeDerived();
  if (state.tracks.some((t) => t.filename_collision)) {
    renderReviewView();
    return toast("Resuelve las colisiones de nombre antes de aplicar.", "err");
  }

  goToStep(3);
  $("#apply-progress-card").classList.remove("hidden");
  $("#result-card").classList.add("hidden");
  $("#apply-progress-pct").textContent = "0%";
  $("#apply-progress-fill").style.width = "0%";
  $("#apply-progress-msg").textContent = "Preparando etiquetado ID3v2.3 y portadas 600×600...";

  try {
    const payload = state.tracks.map(({ alternatives, ...rest }) => rest);
    const r = await apiFetch("/api/apply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ folder: state.folder, tracks: payload }),
    });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || "No se pudo iniciar la aplicación.");

    streamJob(data.job_id, {
      onEvent(ev) {
        if (ev.progress !== undefined) {
          $("#apply-progress-pct").textContent = `${Math.round(ev.progress)}%`;
          $("#apply-progress-fill").style.width = `${ev.progress}%`;
        }
        if (ev.message) {
          $("#apply-progress-msg").textContent = ev.message;
        }
      },
      onComplete(res) {
        if (res.folder) state.folder = res.folder;
        $("#apply-progress-card").classList.add("hidden");
        $("#result-card").classList.remove("hidden");

        const allOk = res.verified_ok === res.total && (!res.errors || res.errors.length === 0);
        const icon = $("#result-icon");
        icon.textContent = allOk ? "✓" : "!";
        icon.className = `result-icon ${allOk ? "ok" : "warn"}`;

        $("#result-headline").textContent = `${res.verified_ok} / ${res.total} archivos verificados OK`;
        $("#result-subtitle").textContent = `Carpeta: ${res.folder} · ID3v2.3 (UTF-16) · Portadas 600×600 JPEG · 0% pérdida de audio`;

        const errBox = $("#result-errors-box");
        if (res.errors && res.errors.length) {
          errBox.classList.remove("hidden");
          $("#result-errors-list").innerHTML = res.errors.map((e) => `<li>${escapeHtml(e)}</li>`).join("");
        } else {
          errBox.classList.add("hidden");
        }

        $("#result-albums-chips").innerHTML = (res.albums || [])
          .map((a) => `<span class="album-chip">${escapeHtml(a.album)} <strong>${a.count}</strong></span>`)
          .join("");

        toast(
          allOk
            ? `¡Proceso completado! ${res.verified_ok} / ${res.total} canciones etiquetadas y verificadas.`
            : `Proceso finalizado (${res.verified_ok} / ${res.total} OK) con advertencias.`,
          allOk ? "ok" : "info",
          { duration: 15000, playSound: true }
        );
      },
      onError(errMsg) {
        $("#apply-progress-msg").textContent = `Error: ${errMsg}`;
        toast(errMsg, "err");
      },
    });
  } catch (err) {
    toast(err.message, "err");
    goToStep(2);
  }
}

/* ==================== EVENT LISTENERS ==================== */
function bindEvents() {
  // Tabs Paso 1
  $$(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tab = btn.dataset.tab;
      $$(".tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
      $("#panel-youtube").classList.toggle("hidden", tab !== "youtube");
      $("#panel-local").classList.toggle("hidden", tab !== "local");
    });
  });

  // Stepper navigation
  $("#step-btn-1").addEventListener("click", () => !state.busy && goToStep(1));
  $("#step-btn-2").addEventListener("click", () => !state.busy && state.tracks.length && goToStep(2));

  // Folder pickers
  $("#btn-pick-yt-folder").addEventListener("click", () => pickFolderInto($("#yt-folder")));
  $("#btn-pick-local-folder").addEventListener("click", () =>
    pickFolderInto($("#local-folder"), (p) => checkLocalFolder(p))
  );

  let folderTimer = null;
  $("#local-folder").addEventListener("input", (e) => {
    clearTimeout(folderTimer);
    folderTimer = setTimeout(() => checkLocalFolder(e.target.value), 350);
  });

  // Step 1 Actions
  $("#btn-yt-download-resolve").addEventListener("click", () => runDownload(true));
  $("#btn-yt-download-only").addEventListener("click", () => runDownload(false));
  $("#btn-local-resolve").addEventListener("click", () => {
    const folder = $("#local-folder").value.trim();
    if (!folder) return toast("Selecciona o pega la ruta de la carpeta local.", "err");
    runResolve(folder, $("#local-artist").value.trim());
  });

  // Step 2 Filters & Search
  $$("#filter-pills .pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      state.filter = pill.dataset.filter;
      renderReviewView();
    });
  });

  $("#table-search").addEventListener("input", (e) => {
    state.search = e.target.value;
    renderReviewView();
  });

  $("#btn-back-step-1").addEventListener("click", () => goToStep(1));

  $("#btn-delete-duplicates").addEventListener("click", () => {
    const idxs = getExtraDuplicateIndices();
    if (!idxs.length) return;
    deleteTracksByIndices(
      idxs,
      `¿Enviar ${idxs.length} copia(s) duplicada(s) a la Papelera de Reciclaje?\n\nSe conservará automáticamente la mejor copia de cada canción repetida.`
    );
  });

  $("#btn-bulk-youtube").addEventListener("click", () => {
    const idxs = getFilteredIndices();
    if (!idxs.length) return;
    idxs.forEach((idx) => {
      const t = state.tracks[idx];
      t.album = "YouTube";
      t.album_artist = "Various Artists";
      t.track_number = 0;
      t.track_total = 0;
      t.cover_is_yt_thumb = true;
      t.cover_url = t.video_id ? `https://i.ytimg.com/vi/${t.video_id}/hqdefault.jpg` : t.cover_url;
      t.source = "YouTube";
    });
    recomputeDerived();
    renderReviewView();
    toast(`${idxs.length} pista(s) enviadas al álbum YouTube.`, "info");
  });

  // Delegated inline editing & row buttons
  $("#tracks-tbody").addEventListener("input", (e) => {
    const inp = e.target;
    const field = inp.dataset.field;
    if (!field) return;
    const tr = inp.closest("tr");
    const idx = Number(tr.dataset.idx);
    const t = state.tracks[idx];
    if (field === "track_number" || field === "track_total") {
      t[field] = Number(inp.value) || 0;
    } else {
      t[field] = inp.value;
    }

    if (field === "title" || field === "album" || field === "album_artist") {
      recomputeDerived();
      // Actualiza vista final y estado de colisión sin perder el foco del input
      $$("#tracks-tbody tr").forEach((rowEl) => {
        const rIdx = Number(rowEl.dataset.idx);
        const rt = state.tracks[rIdx];
        rowEl.classList.toggle("row-collision", !!rt.filename_collision);
        const fn = rowEl.querySelector(".final-name");
        if (fn) {
          fn.textContent = `→ ${rt.proposed_filename}`;
          fn.classList.toggle("collision", !!rt.filename_collision);
        }
        const b = rowEl.querySelector(".badges");
        if (b) b.innerHTML = renderBadges(rt);
      });
      updateCountsAndFooter();
    }
  });

  $("#tracks-tbody").addEventListener("click", (e) => {
    const actEl = e.target.closest("[data-action]");
    if (!actEl) return;
    const tr = actEl.closest("tr");
    const idx = Number(tr.dataset.idx);
    const action = actEl.dataset.action;
    if (action === "alts") openAlternativesModal(idx);
    else if (action === "youtube") {
      sendTrackToYoutube(idx);
      toast(`«${state.tracks[idx].title}» enviada al álbum YouTube.`, "info");
    } else if (action === "delete") {
      const t = state.tracks[idx];
      deleteTracksByIndices([idx], `¿Eliminar «${t.original_filename}» (se enviará a la Papelera de Reciclaje)?`);
    } else if (action === "cover") openCoverModal(idx);
  });

  $("#btn-apply-all").addEventListener("click", runApply);

  // Step 3 actions
  $("#btn-open-folder").addEventListener("click", async () => {
    if (!state.folder) {
      return toast("No hay una carpeta activa para abrir.", "err");
    }
    try {
      const r = await apiFetch("/api/open-folder", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: state.folder }),
      });
      if (!r.ok) {
        let detail = "No se pudo abrir la carpeta en el Explorador.";
        try {
          const d = await r.json();
          if (typeof d.detail === "string" && d.detail) detail = d.detail;
        } catch {}
        toast(detail, "err");
      }
    } catch {
      toast("No se pudo conectar con el servidor para abrir la carpeta.", "err");
    }
  });

  $("#btn-new-session").addEventListener("click", () => {
    state.tracks = [];
    $("#progress-card").classList.add("hidden");
    $("#step-btn-2").disabled = true;
    $("#step-btn-3").disabled = true;
    goToStep(1);
  });

  // Modals
  $("#btn-close-alts").addEventListener("click", closeAlternativesModal);
  $("#btn-modal-cancel").addEventListener("click", closeAlternativesModal);
  $("#btn-modal-search").addEventListener("click", runModalSearch);
  $("#modal-search-input").addEventListener("keydown", (e) => e.key === "Enter" && runModalSearch());
  $("#btn-modal-to-youtube").addEventListener("click", () => {
    if (state.activeAltIdx !== null) {
      sendTrackToYoutube(state.activeAltIdx);
      closeAlternativesModal();
    }
  });

  $("#btn-close-cover").addEventListener("click", closeCoverModal);
  $("#btn-save-cover-url").addEventListener("click", () => {
    const url = $("#modal-cover-url").value.trim();
    if (!url || state.activeCoverIdx === null) return;
    if (!/^https?:\/\//i.test(url)) {
      return toast("La URL de portada debe empezar con https:// o http://.", "err");
    }
    const t = state.tracks[state.activeCoverIdx];
    t.cover_url = url;
    t.cover_is_yt_thumb = false;
    recomputeDerived();
    renderReviewView();
    closeCoverModal();
    toast("Portada personalizada aplicada.", "ok");
  });

  // Modal elección Mix / Playlist
  $("#btn-close-choice").addEventListener("click", closePlaylistChoiceModal);
  $("#btn-choice-cancel").addEventListener("click", closePlaylistChoiceModal);
  $("#btn-choice-single").addEventListener("click", () => {
    const cb = state.pendingDownloadChoice;
    closePlaylistChoiceModal();
    cb?.(true);
  });
  $("#btn-choice-playlist").addEventListener("click", () => {
    const cb = state.pendingDownloadChoice;
    closePlaylistChoiceModal();
    cb?.(false);
  });

  // Cerrar modales al hacer clic fuera
  $("#modal-alts").addEventListener("click", (e) => e.target === $("#modal-alts") && closeAlternativesModal());
  $("#modal-cover").addEventListener("click", (e) => e.target === $("#modal-cover") && closeCoverModal());
  $("#modal-playlist-choice").addEventListener(
    "click",
    (e) => e.target === $("#modal-playlist-choice") && closePlaylistChoiceModal()
  );

  // Atajos de teclado discretos (Esc cierra modales, / enfoca buscador en Paso 2)
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (!$("#modal-alts").classList.contains("hidden")) closeAlternativesModal();
      if (!$("#modal-cover").classList.contains("hidden")) closeCoverModal();
      if (!$("#modal-playlist-choice").classList.contains("hidden")) closePlaylistChoiceModal();
      return;
    }
    if (
      e.key === "/" &&
      state.step === 2 &&
      $("#modal-alts").classList.contains("hidden") &&
      $("#modal-cover").classList.contains("hidden") &&
      $("#modal-playlist-choice").classList.contains("hidden") &&
      !/^(INPUT|TEXTAREA|SELECT)$/i.test(document.activeElement?.tagName || "")
    ) {
      e.preventDefault();
      $("#table-search")?.focus();
    }
  });

  // Toggle de tema (Oscuro: Consola Analógica / Claro: Catálogo Discográfico)
  const themeBtn = $("#btn-theme-toggle");
  const syncThemeBtn = () => {
    if (!themeBtn) return;
    const isLight = document.documentElement.getAttribute("data-theme") === "light";
    themeBtn.title = isLight
      ? "Cambiar a modo oscuro (Consola Analógica)"
      : "Cambiar a modo claro (Catálogo Discográfico)";
    themeBtn.setAttribute("aria-pressed", String(isLight));
  };
  syncThemeBtn();
  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      const nextIsLight = document.documentElement.getAttribute("data-theme") !== "light";
      if (nextIsLight) {
        document.documentElement.setAttribute("data-theme", "light");
      } else {
        document.documentElement.removeAttribute("data-theme");
      }
      try {
        localStorage.setItem("kiwitape-theme", nextIsLight ? "light" : "dark");
      } catch {}
      syncThemeBtn();
    });
  }

  // Copy winget command
  $("#btn-copy-winget").addEventListener("click", async () => {
    await navigator.clipboard.writeText("winget install Gyan.FFmpeg");
    toast("Comando copiado al portapapeles.", "ok");
  });

  // Shutdown server
  $("#btn-shutdown").addEventListener("click", async () => {
    try {
      await apiFetch("/api/shutdown", { method: "POST" });
      document.body.innerHTML = `
        <div style="display:grid;place-items:center;min-height:100vh;text-align:center;padding:24px;">
          <div>
            <h2>KiwiTape detenido correctamente</h2>
            <p style="color:var(--text-muted);">Ya puedes cerrar esta pestaña del navegador.</p>
          </div>
        </div>`;
    } catch {
      toast("No se pudo detener el servidor.", "err");
    }
  });
}

bindEvents();
initHealth();
