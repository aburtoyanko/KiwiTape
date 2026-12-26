/* KiwiTape — Interfaz SPA con SSE, edición en línea y modal de alternativas */

const state = {
  step: 1,
  folder: "",
  artistHint: "",
  playlistTitle: "",
  isPlaylist: false,
  generateM3u8: false,
  trackHints: null,
  tracks: [],
  filter: "all",
  search: "",
  activeAltIdx: null,
  activeCoverIdx: null,
  pendingDownloadChoice: null,
  spotifyMatch: null,
  spotifyFilter: "",
  lanSync: {
    active: false,
    pollTimer: null,
    adminCmd: "",
    totalFiles: 0,
    totalBytes: 0,
  },
  activeEventSource: null,
  busy: false,
  ffmpegReady: true,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

const SESSION_TOKEN =
  document.querySelector('meta[name="kiwitape-token"]')?.getAttribute("content") || "";

const IS_DESKTOP_MODE =
  new URLSearchParams(window.location.search).get("mode") === "desktop" ||
  Boolean(window.pywebview);

if (IS_DESKTOP_MODE) {
  document.documentElement.classList.add("desktop-mode");
}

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
  if ($("#btn-sp-match")) $("#btn-sp-match").disabled = flag;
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
    if (ev.type === "cancelled") {
      closeEventSource();
      handlers.onCancelled?.(ev.message || "Operación cancelada.");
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
    if ($("#sp-folder") && !$("#sp-folder").value && data.default_folder) {
      $("#sp-folder").value = data.default_folder;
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
  const resetBtn = $("#btn-reset-progress");
  if (resetBtn) {
    resetBtn.textContent = "Cancelar / Limpiar";
    resetBtn.className = "btn btn-ghost btn-sm";
  }
}

function markProgressResetNeeded() {
  const resetBtn = $("#btn-reset-progress");
  if (resetBtn) {
    resetBtn.textContent = "Limpiar e intentar otro enlace";
    resetBtn.className = "btn btn-secondary btn-sm";
  }
}

function resetToFreshOrigin() {
  if (state.lanSync.active) {
    stopAndCloseLanSyncModal();
  }
  closeEventSource();
  closeAlternativesModal();
  closeCoverModal();
  closePlaylistChoiceModal();
  closeSpotifyMatchModal();

  // Reset de estado en memoria
  state.folder = "";
  state.artistHint = "";
  state.playlistTitle = "";
  state.isPlaylist = false;
  state.generateM3u8 = false;
  state.trackHints = null;
  state.tracks = [];
  state.filter = "all";
  state.search = "";
  state.spotifyMatch = null;
  state.spotifyFilter = "";
  state.pendingDownloadChoice = null;

  // Limpiar Paso 1 (Origen)
  ["#yt-url", "#yt-artist", "#sp-url", "#sp-artist", "#local-folder", "#local-artist"].forEach((sel) => {
    const el = $(sel);
    if (el) el.value = "";
  });
  const localStatus = $("#local-folder-status");
  if (localStatus) {
    localStatus.textContent = "Selecciona una carpeta para ver cuántos archivos .mp3 contiene.";
    localStatus.className = "folder-status muted";
  }
  hideStep1Progress();
  if ($("#progress-log")) $("#progress-log").innerHTML = "";
  if ($("#progress-pct")) $("#progress-pct").textContent = "0%";
  if ($("#progress-bar-fill")) $("#progress-bar-fill").style.width = "0%";

  // Limpiar Paso 2 (Revisión) y panel de edición global
  if ($("#tracks-tbody")) $("#tracks-tbody").innerHTML = "";
  if ($("#review-folder-label")) $("#review-folder-label").textContent = "";
  if ($("#table-search")) $("#table-search").value = "";
  if ($("#review-playlist-name")) $("#review-playlist-name").value = "";
  if ($("#review-gen-m3u8")) $("#review-gen-m3u8").checked = false;
  $("#review-m3u8-name-wrap")?.classList.add("hidden");
  $("#bulk-edit-bar")?.classList.add("hidden");
  const bulkBtn = $("#btn-toggle-bulk-edit");
  if (bulkBtn) {
    bulkBtn.classList.remove("active");
    bulkBtn.setAttribute("aria-expanded", "false");
  }
  ["#bulk-artist", "#bulk-album-artist", "#bulk-album", "#bulk-genre"].forEach((sel) => {
    const el = $(sel);
    if (el) el.value = "";
  });
  if ($("#bulk-sync-album-artist")) $("#bulk-sync-album-artist").checked = true;
  ["#cnt-all", "#cnt-official", "#cnt-alerts", "#cnt-youtube", "#cnt-collision", "#apply-count", "#bulk-edit-count", "#bulk-apply-count"].forEach((sel) => {
    const el = $(sel);
    if (el) el.textContent = "0";
  });
  $("#btn-delete-duplicates")?.classList.add("hidden");

  // Limpiar Paso 3 (Resultado)
  $("#result-card")?.classList.add("hidden");
  $("#apply-progress-card")?.classList.add("hidden");
  if ($("#apply-progress-pct")) $("#apply-progress-pct").textContent = "0%";
  if ($("#apply-progress-fill")) $("#apply-progress-fill").style.width = "0%";
  if ($("#result-headline")) $("#result-headline").textContent = "0 / 0 archivos verificados OK";
  if ($("#result-subtitle")) $("#result-subtitle").textContent = "";
  if ($("#result-albums-chips")) $("#result-albums-chips").innerHTML = "";
  if ($("#result-errors-list")) $("#result-errors-list").innerHTML = "";
  $("#result-errors-box")?.classList.add("hidden");
  $("#result-m3u8-box")?.classList.add("hidden");

  // Deshabilitar pasos 2 y 3 y volver limpio a Origen (1)
  const step2Btn = $("#step-btn-2");
  const step3Btn = $("#step-btn-3");
  if (step2Btn) {
    step2Btn.disabled = true;
    step2Btn.classList.remove("done", "active");
  }
  if (step3Btn) {
    step3Btn.disabled = true;
    step3Btn.classList.remove("done", "active");
  }
  goToStep(1);
}

async function resetStep1Session() {
  closeEventSource();
  try {
    await apiFetch("/api/jobs/reset", { method: "POST" });
  } catch {
    // Continuar con la limpieza local aunque el backend no responda
  }
  state.busy = false;
  setBusy(false);
  state.spotifyMatch = null;
  state.spotifyFilter = "";
  state.pendingDownloadChoice = null;
  state.trackHints = null;
  state.playlistTitle = "";
  state.isPlaylist = false;
  closePlaylistChoiceModal();
  closeSpotifyMatchModal();
  hideStep1Progress();
  $("#progress-log").innerHTML = "";
  $("#progress-pct").textContent = "0%";
  $("#progress-bar-fill").style.width = "0%";

  // Enfocar el campo de URL activo para pegar otro enlace de inmediato
  const activeTab = $(".tab-btn.active")?.dataset?.tab;
  if (activeTab === "spotify") {
    $("#sp-url")?.focus();
    $("#sp-url")?.select();
  } else if (activeTab === "youtube") {
    $("#yt-url")?.focus();
    $("#yt-url")?.select();
  }
  toast("Estado reiniciado y tarea cancelada. Ya puedes ingresar otro enlace.", "info");
}

function appendLog(line) {
  const log = $("#progress-log");
  const div = document.createElement("div");
  div.textContent = line;
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
}

function syncReviewM3u8Controls() {
  const cb = $("#review-gen-m3u8");
  const wrap = $("#review-m3u8-name-wrap");
  const inp = $("#review-playlist-name");
  if (!cb || !wrap || !inp) return;
  cb.checked = Boolean(state.generateM3u8);
  const folderBase = (state.folder || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop() || "Playlist";
  if (!inp.value.trim() || state.playlistTitle) {
    inp.value = state.playlistTitle || folderBase;
  }
  wrap.classList.toggle("hidden", !cb.checked);
}

async function runResolve(folder, artist, filenames = null, opts = {}) {
  setBusy(true);
  state.folder = folder;
  state.artistHint = artist;
  state.tracks = [];
  if (opts.playlistTitle !== undefined) state.playlistTitle = opts.playlistTitle || "";
  if (opts.isPlaylist !== undefined) state.isPlaylist = Boolean(opts.isPlaylist);
  if (opts.generateM3u8 !== undefined) state.generateM3u8 = Boolean(opts.generateM3u8);
  if (opts.trackHints !== undefined) state.trackHints = opts.trackHints || null;

  try {
    const body = { folder, artist };
    if (Array.isArray(filenames) && filenames.length > 0) {
      body.filenames = filenames;
    }
    if (state.trackHints && Object.keys(state.trackHints).length > 0) {
      body.track_hints = state.trackHints;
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
        syncReviewM3u8Controls();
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
        markProgressResetNeeded();
        toast(errMsg, "err");
        $("#progress-message").textContent = `Error: ${errMsg}`;
      },
      onCancelled() {
        setBusy(false);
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
  const createSubfolder = $("#yt-create-subfolder").checked;
  const wantM3u8 = $("#yt-generate-m3u8").checked;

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
        create_playlist_subfolder: createSubfolder && !noPlaylist,
        generate_m3u8_now: !andResolve && wantM3u8 && !noPlaylist,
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
        const m3uInfo = result.m3u8_file ? ` · Playlist: ${result.m3u8_file}` : "";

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

        appendLog(`Descarga finalizada: ${sessionFiles.length} pista(s) en esta sesión${dupInfo}${m3uInfo}.`);
        if (result.warnings && result.warnings.length) {
          toast(
            `Descarga lista (${sessionFiles.length} pista(s) nueva(s)${dupInfo}${m3uInfo}) con ${result.warnings.length} aviso(s) de YouTube.`,
            "info",
            { duration: 15000, playSound: true }
          );
        } else {
          toast(
            `Descarga completada: ${sessionFiles.length} pista(s) nueva(s)${dupInfo}${m3uInfo}.`,
            "ok",
            { duration: 15000, playSound: true }
          );
        }
        if (andResolve) {
          const isPl = Boolean(result.is_playlist);
          runResolve(result.folder, artist, sessionFiles, {
            playlistTitle: result.playlist_title || "",
            isPlaylist: isPl,
            generateM3u8: isPl && wantM3u8,
            trackHints: null,
          });
        } else {
          setBusy(false);
          $("#local-folder").value = result.folder;
          checkLocalFolder(result.folder);
        }
      },
      onError(errMsg) {
        setBusy(false);
        markProgressResetNeeded();
        toast(errMsg, "err");
        $("#progress-message").textContent = `Error: ${errMsg}`;
      },
      onCancelled() {
        setBusy(false);
      },
    });
  } catch (err) {
    setBusy(false);
    hideStep1Progress();
    toast(err.message, "err");
  }
}

/* ==================== SPOTIFY MATCH & BATCH DOWNLOAD ==================== */
function formatDurSec(sec) {
  const s = Math.round(Number(sec) || 0);
  if (s <= 0) return "--:--";
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}:${String(rem).padStart(2, "0")}`;
}

function validateSpotifyUrlClient(raw) {
  const cleaned = (raw || "").trim();
  if (!cleaned) return { ok: false, error: "Ingresa una URL de Spotify." };
  if (/^spotify:(playlist|album|track):[A-Za-z0-9]{22}$/i.test(cleaned)) {
    return { ok: true };
  }
  let parsed;
  try {
    parsed = new URL(cleaned);
  } catch {
    return { ok: false, error: "Ingresa un enlace válido de Spotify (ej. https://open.spotify.com/playlist/...)." };
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return { ok: false, error: "La URL de Spotify debe comenzar con https://." };
  }
  const host = (parsed.hostname || "").toLowerCase().replace(/\.$/, "");
  if (host !== "open.spotify.com" && host !== "play.spotify.com") {
    return { ok: false, error: "Solo se permiten enlaces de Spotify (open.spotify.com/playlist/..., /album/... o /track/...)." };
  }
  const parts = (parsed.pathname || "").split("/").filter(Boolean);
  while (parts.length && (/^intl-/i.test(parts[0]) || parts[0].toLowerCase() === "embed")) {
    parts.shift();
  }
  if (parts.length < 2 || !["playlist", "album", "track"].includes(parts[0].toLowerCase())) {
    return { ok: false, error: "El enlace de Spotify debe apuntar a una playlist, álbum o canción." };
  }
  if (!/^[A-Za-z0-9]{22}$/.test(parts[1])) {
    return { ok: false, error: "El identificador de Spotify en la URL no es válido." };
  }
  return { ok: true };
}

function extractYouTubeVideoId(raw) {
  const cleaned = (raw || "").trim();
  if (/^[A-Za-z0-9_-]{11}$/.test(cleaned)) return cleaned;
  try {
    const u = new URL(cleaned);
    const host = (u.hostname || "").toLowerCase().replace(/\.$/, "");
    if (!ALLOWED_YOUTUBE_HOSTS.has(host) && !host.endsWith(".youtube.com")) return "";
    if (host === "youtu.be" || host === "www.youtu.be") {
      const seg = (u.pathname || "").replace(/^\/+|\/+$/g, "").split("/")[0] || "";
      return /^[A-Za-z0-9_-]{6,20}$/.test(seg) ? seg : "";
    }
    const v = (u.searchParams.get("v") || "").trim();
    return /^[A-Za-z0-9_-]{6,20}$/.test(v) ? v : "";
  } catch {
    return "";
  }
}

function updateSpotifySelectionCounts() {
  const data = state.spotifyMatch;
  if (!data) return;
  const selCount = data.tracks.filter((t) => t.checked && t.selected && t.selected.video_id).length;
  $("#sp-sel-count").textContent = selCount;
  $("#sp-sel-count-only").textContent = selCount;
  $("#sp-footer-info").textContent = `${selCount} de ${data.tracks.length} canción(es) seleccionada(s) para descargar`;
  $("#btn-sp-download-resolve").disabled = selCount === 0 || state.busy;
  $("#btn-sp-download-only").disabled = selCount === 0 || state.busy;
}

function renderSpotifyMatchModal() {
  const data = state.spotifyMatch;
  if (!data) return;

  $("#modal-sp-title").textContent = `Equivalentes en YouTube — ${data.playlist_name}`;
  $("#modal-sp-sub").textContent =
    `${data.matched_count} / ${data.total} encontradas · ${data.high_count} exactas · ${data.review_count} para revisar · ${data.unmatched_count} sin match`;
  $("#sp-limit-banner").classList.toggle("hidden", !data.truncated_at_100);

  const q = (state.spotifyFilter || "").trim().toLowerCase();
  const listEl = $("#sp-match-list");
  const rows = [];

  data.tracks.forEach((t, idx) => {
    if (q) {
      const hay = `${t.title} ${t.artists} ${t.selected?.title || ""} ${t.selected?.channel || ""}`.toLowerCase();
      if (!hay.includes(q)) return;
    }

    const conf = t.isManual ? "manual" : (t.confidence || "none");
    let badgeHtml = `<span class="badge badge-danger">Sin match</span>`;
    if (conf === "high") badgeHtml = `<span class="badge badge-ok">Exacto</span>`;
    else if (conf === "medium") badgeHtml = `<span class="badge badge-warn">Revisar</span>`;
    else if (conf === "low") badgeHtml = `<span class="badge badge-warn">Dudoso</span>`;
    else if (conf === "manual") badgeHtml = `<span class="badge badge-info">Manual</span>`;

    const alts = Array.isArray(t.alternatives) ? t.alternatives : [];
    const currentVid = t.selected?.video_id || "";
    const showManual = Boolean(t.manualMode) || (!currentVid && alts.length === 0);

    const optParts = [];
    alts.forEach((alt, aIdx) => {
      const diffTxt = alt.duration_diff != null ? ` · Δ${Math.round(alt.duration_diff)}s` : "";
      const tag = alt.result_type === "song" ? "[YT Music] " : "";
      const selAttr = !t.manualMode && currentVid === alt.video_id ? "selected" : "";
      optParts.push(
        `<option value="alt:${aIdx}" ${selAttr}>${escapeHtml(tag + alt.title)} — ${escapeHtml(alt.channel || "YouTube")} (${formatDurSec(alt.duration_sec)}${diffTxt})</option>`
      );
    });
    if (!alts.length && !t.isManual) {
      optParts.push(`<option value="none" ${!t.manualMode ? "selected" : ""}>Sin coincidencia automática</option>`);
    }
    optParts.push(`<option value="manual" ${t.manualMode || t.isManual ? "selected" : ""}>Pegar enlace de YouTube manual...</option>`);

    const canCheck = Boolean(currentVid);
    rows.push(`
      <div class="sp-match-row conf-${conf} ${!t.checked ? "is-unchecked" : ""}" data-sp-idx="${idx}">
        <input class="sp-row-check" type="checkbox" ${t.checked && canCheck ? "checked" : ""} ${!canCheck ? "disabled" : ""} />
        <div class="sp-row-num">${t.index}</div>
        <div class="sp-track-col">
          <div class="sp-track-title">${escapeHtml(t.title)}</div>
          <div class="sp-track-meta">
            <span>${escapeHtml(t.artists || "Artista desconocido")}</span>
            <span class="sp-dur">${formatDurSec(t.duration_sec)}</span>
          </div>
        </div>
        <div class="sp-yt-col">
          <div class="sp-yt-head">
            ${badgeHtml}
            ${t.selected?.duration_sec ? `<span class="sp-dur">YT ${formatDurSec(t.selected.duration_sec)}</span>` : ""}
            ${t.selected?.url ? `<span class="sp-dur">${escapeHtml(t.selected.video_id)}</span>` : ""}
          </div>
          <select class="sp-yt-select" data-sp-select="${idx}">${optParts.join("")}</select>
          <div class="sp-manual-wrap ${showManual ? "" : "hidden"}">
            <input class="sp-manual-input" type="url" data-sp-manual="${idx}" value="${escapeHtml(t.manualUrl || "")}" placeholder="https://youtube.com/watch?v=... o youtu.be/..." />
          </div>
        </div>
      </div>
    `);
  });

  listEl.innerHTML = rows.length
    ? rows.join("")
    : `<p class="muted" style="text-align:center; padding:24px;">No hay canciones que coincidan con el filtro.</p>`;

  updateSpotifySelectionCounts();
}

function openSpotifyMatchModal(matchResult) {
  state.spotifyMatch = matchResult;
  state.spotifyFilter = "";
  if ($("#sp-match-search")) $("#sp-match-search").value = "";
  renderSpotifyMatchModal();
  $("#modal-spotify-match").classList.remove("hidden");
}

function closeSpotifyMatchModal() {
  $("#modal-spotify-match").classList.add("hidden");
}

async function runSpotifyMatch() {
  const url = $("#sp-url").value.trim();
  const folder = $("#sp-folder").value.trim();

  const check = validateSpotifyUrlClient(url);
  if (!check.ok) {
    hideStep1Progress();
    $("#sp-url").focus();
    return toast(check.error, "err");
  }
  if (!folder) {
    hideStep1Progress();
    return toast("Elige una carpeta destino.", "err");
  }
  if (!state.ffmpegReady) {
    hideStep1Progress();
    return toast("Instala FFmpeg antes de descargar canciones.", "err");
  }

  setBusy(true);
  try {
    const r = await apiFetch("/api/spotify/match", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || "No se pudo leer la lista de Spotify.");

    showStep1Progress("Leyendo Spotify y buscando equivalentes en YouTube...", "Conectando con Spotify...");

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
        openSpotifyMatchModal(result);
        toast(
          `Spotify listo: ${result.matched_count}/${result.total} canciones emparejadas en YouTube. Revisa y confirma para descargar.`,
          "ok",
          { duration: 15000, playSound: true }
        );
      },
      onError(errMsg) {
        setBusy(false);
        markProgressResetNeeded();
        toast(errMsg, "err");
        $("#progress-message").textContent = `Error: ${errMsg}`;
      },
      onCancelled() {
        setBusy(false);
      },
    });
  } catch (err) {
    setBusy(false);
    hideStep1Progress();
    toast(err.message, "err");
  }
}

async function runSpotifyBatchDownload(andResolve) {
  const matchData = state.spotifyMatch;
  if (!matchData) return;

  const selectedItems = matchData.tracks
    .filter((t) => t.checked && t.selected && t.selected.video_id)
    .map((t) => ({
      video_id: t.selected.video_id,
      title: t.title || "",
      artist: t.primary_artist || t.artists || "",
      album: t.album || "",
      duration: Number(t.duration_sec || 0),
    }));

  if (!selectedItems.length) {
    return toast("Selecciona al menos una canción con equivalente válido en YouTube.", "err");
  }

  const folder = $("#sp-folder").value.trim();
  const quality = $("#sp-quality").value;
  const artist = $("#sp-artist").value.trim();
  const createSubfolder = $("#sp-create-subfolder").checked;
  const wantM3u8 = $("#sp-generate-m3u8").checked;
  const isPlaylist = Boolean(matchData.is_playlist);

  closeSpotifyMatchModal();
  setBusy(true);

  try {
    const r = await apiFetch("/api/download-batch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        items: selectedItems,
        folder,
        quality,
        playlist_title: matchData.playlist_name || "",
        is_playlist: isPlaylist,
        create_playlist_subfolder: createSubfolder && isPlaylist,
        generate_m3u8_now: !andResolve && wantM3u8 && isPlaylist,
      }),
    });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || "No se pudo iniciar la descarga por lotes.");

    showStep1Progress(
      `Descargando «${matchData.playlist_name}» desde YouTube (${selectedItems.length} pistas)...`,
      "Preparando descarga con yt-dlp..."
    );

    streamJob(data.job_id, {
      onEvent(ev) {
        if (ev.progress !== undefined) {
          $("#progress-pct").textContent = `${Math.round(ev.progress)}%`;
          $("#progress-bar-fill").style.width = `${ev.progress}%`;
        }
        if (ev.message) {
          $("#progress-message").textContent = ev.message;
          if (ev.message.includes("Listo:") || ev.message.includes("Iniciando")) {
            appendLog(ev.message);
          }
        }
      },
      onComplete(result) {
        const sessionFiles = Array.isArray(result.downloaded_files) ? result.downloaded_files : [];
        const m3uInfo = result.m3u8_file ? ` · Playlist: ${result.m3u8_file}` : "";
        if (sessionFiles.length === 0) {
          setBusy(false);
          const firstWarn = result.warnings && result.warnings.length ? ` Detalle: ${result.warnings[0]}` : "";
          appendLog(`No se pudo descargar ningún MP3.${firstWarn}`);
          $("#progress-message").textContent = `No se descargó ningún MP3.${firstWarn}`;
          toast(`No se descargó ninguna canción.${firstWarn}`, "err", { duration: 15000, playSound: true });
          return;
        }

        appendLog(`Descarga finalizada: ${sessionFiles.length} pista(s) descargadas${m3uInfo}.`);
        toast(
          `Descarga completada: ${sessionFiles.length} pista(s)${m3uInfo}.`,
          result.warnings && result.warnings.length ? "info" : "ok",
          { duration: 15000, playSound: true }
        );

        if (andResolve) {
          runResolve(result.folder, artist, sessionFiles, {
            playlistTitle: result.playlist_title || matchData.playlist_name || "",
            isPlaylist: Boolean(result.is_playlist),
            generateM3u8: Boolean(result.is_playlist) && wantM3u8,
            trackHints: result.track_hints || null,
          });
        } else {
          setBusy(false);
          $("#local-folder").value = result.folder;
          checkLocalFolder(result.folder);
        }
      },
      onError(errMsg) {
        setBusy(false);
        markProgressResetNeeded();
        toast(errMsg, "err");
        $("#progress-message").textContent = `Error: ${errMsg}`;
      },
      onCancelled() {
        setBusy(false);
      },
    });
  } catch (err) {
    setBusy(false);
    hideStep1Progress();
    toast(err.message, "err");
  }
}

/* ==================== ENVÍO WI-FI LOCAL (QR) ==================== */
function formatBytesMB(bytes) {
  const b = Number(bytes) || 0;
  if (b >= 1024 * 1024 * 1024) return `${(b / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  if (b >= 1024 * 1024) return `${(b / (1024 * 1024)).toFixed(1)} MB`;
  if (b >= 1024) return `${Math.round(b / 1024)} KB`;
  return `${b} B`;
}

function formatCountdown(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(m).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

function stopLanSyncPolling() {
  if (state.lanSync.pollTimer) {
    clearInterval(state.lanSync.pollTimer);
    state.lanSync.pollTimer = null;
  }
}

function updateLanSyncStatusUI(st) {
  const led = $("#lan-status-led");
  const txt = $("#lan-status-text");
  const det = $("#lan-status-detail");
  const progWrap = $("#lan-progress-wrap");
  const progFill = $("#lan-progress-fill");
  const progMeta = $("#lan-progress-meta");
  const countdown = $("#lan-countdown");

  if (!led || !txt || !det) return;
  const s = st.state || "stopped";
  led.className = `lan-led ${s}`;
  if (countdown) countdown.textContent = formatCountdown(st.remaining_sec);

  const totalFiles = Number(st.total_files || state.lanSync.totalFiles || 0);
  const sentFiles = Number(st.files_sent_count || 0);
  const totalBytes = Number(st.total_bytes || state.lanSync.totalBytes || 0);
  const sentBytes = Number(st.bytes_sent || 0);

  if (s === "waiting") {
    txt.textContent = "Esperando escaneo desde el teléfono...";
    det.textContent = "Escanea el código QR desde tu reproductor móvil en la misma red Wi-Fi.";
    progWrap?.classList.add("hidden");
  } else if (s === "connected") {
    txt.textContent = "Dispositivo conectado";
    det.textContent = `Cliente ${st.client_ip || "en LAN"} leyó el manifiesto. Comprobando canciones nuevas...`;
    progWrap?.classList.remove("hidden");
  } else if (s === "transferring") {
    const doneAll = totalFiles > 0 && sentFiles >= totalFiles;
    txt.textContent = doneAll ? "Transferencia completada" : "Transfiriendo música por Wi-Fi...";
    det.textContent = doneAll
      ? `Se enviaron ${sentFiles} de ${totalFiles} archivo(s) a ${st.client_ip || "tu celular"}.`
      : `Enviando: ${st.current_file || "archivo..."} (${st.client_ip || "LAN"})`;
    progWrap?.classList.remove("hidden");
    const pct = totalFiles > 0 ? Math.min(100, Math.round((sentFiles / totalFiles) * 100)) : 0;
    if (progFill) progFill.style.width = `${pct}%`;
    if (progMeta) {
      progMeta.textContent = `${sentFiles} / ${totalFiles} archivos · ${formatBytesMB(sentBytes)} / ${formatBytesMB(totalBytes)}`;
    }
  } else if (s === "expired") {
    txt.textContent = "Sesión expirada";
    det.textContent = st.stop_reason || "Se cerró automáticamente tras 10 minutos de inactividad.";
    stopLanSyncPolling();
    state.lanSync.active = false;
  } else if (s === "revoked") {
    txt.textContent = "Sesión revocada por seguridad";
    det.textContent = st.stop_reason || "Demasiados intentos con token inválido.";
    stopLanSyncPolling();
    state.lanSync.active = false;
  } else {
    txt.textContent = "Sesión detenida";
    det.textContent = "El puerto local ha sido liberado.";
    stopLanSyncPolling();
    state.lanSync.active = false;
  }
}

async function pollLanSyncStatus() {
  if (!state.lanSync.active) return;
  try {
    const r = await apiFetch("/api/lan-sync/status");
    if (!r.ok) return;
    const st = await r.json();
    updateLanSyncStatusUI(st);
  } catch {
    // Ignorar fallo transitorio de polling
  }
}

async function openLanSyncModal(folderPath) {
  const folder = (folderPath || "").trim();
  if (!folder) {
    return toast("Selecciona primero una carpeta con archivos .mp3.", "err");
  }

  const modal = $("#modal-lan-sync");
  modal.classList.remove("hidden");
  const techDetails = modal.querySelector(".lan-tech-details");
  if (techDetails) techDetails.open = false;
  $("#modal-lan-sub").textContent = "Calculando hashes SHA-256 y generando certificado TLS efímero...";
  $("#lan-qr-box").innerHTML = `<span class="muted" style="color:#535049;font-size:12.5px;">Generando QR...</span>`;
  $("#lan-ip-wrap").classList.add("hidden");
  $("#lan-progress-wrap").classList.add("hidden");
  $("#lan-status-led").className = "lan-led waiting";
  $("#lan-status-text").textContent = "Iniciando micro-servidor HTTPS...";
  $("#lan-status-detail").textContent = "Preparando sesión de solo lectura en tu red Wi-Fi.";
  $("#lan-countdown").textContent = "10:00";

  try {
    const r = await apiFetch("/api/lan-sync/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ folder }),
    });
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || "No se pudo iniciar el envío por Wi-Fi.");

    state.lanSync.active = true;
    state.lanSync.totalFiles = d.total_files || 0;
    state.lanSync.totalBytes = d.total_bytes || 0;
    state.lanSync.adminCmd = d.firewall?.admin_cmd || "";

    const plPart = d.playlist_count ? ` · ${d.playlist_count} .m3u8` : "";
    $("#modal-lan-sub").textContent = `${d.folder_name} — ${d.audio_count} MP3${plPart} · ${formatBytesMB(d.total_bytes)}`;
    $("#lan-qr-box").innerHTML = d.qr_svg;

    // Selector de IP LAN (solo visible si hay más de una interfaz, ej. VPN o WSL)
    const ips = Array.isArray(d.available_ips) ? d.available_ips : [];
    const ipWrap = $("#lan-ip-wrap");
    const ipSel = $("#lan-ip-select");
    if (ips.length > 1 && ipWrap && ipSel) {
      ipSel.innerHTML = ips
        .map(
          (item) =>
            `<option value="${escapeHtml(item.ip)}" ${item.ip === d.ip ? "selected" : ""}>${escapeHtml(item.label)}</option>`
        )
        .join("");
      ipWrap.classList.remove("hidden");
    } else {
      ipWrap?.classList.add("hidden");
    }

    // Diagnóstico de Firewall de Windows
    const fw = d.firewall || {};
    const fwBox = $("#lan-firewall-box");
    const fwCat = $("#lan-fw-cat");
    const fwMsg = $("#lan-fw-msg");
    if (fw.is_public) {
      fwBox.classList.add("is-warn");
      fwCat.className = "badge badge-warn";
      fwCat.textContent = fw.network_name ? `${fw.network_name} · Pública` : "Red Pública";
      fwMsg.textContent = fw.warning;
    } else {
      fwBox.classList.remove("is-warn");
      fwCat.className = "badge badge-ok";
      fwCat.textContent = fw.network_name
        ? `${fw.network_name} · ${fw.network_category || "Privada"}`
        : `Red ${fw.network_category || "local"}`;
      fwMsg.textContent =
        "Asegúrate de que el celular esté en el mismo Wi-Fi. Si Windows pide permiso de Firewall, elige «Permitir en redes privadas».";
    }

    // Detalles técnicos
    $("#lan-tech-addr").textContent = `https://${d.ip}:${d.port}`;
    $("#lan-tech-session").textContent = d.session_id;
    const fp = d.cert_sha256 || "";
    $("#lan-tech-cert").textContent = fp.length > 16 ? `${fp.slice(0, 16)}…${fp.slice(-12)}` : fp;

    updateLanSyncStatusUI({
      active: true,
      state: "waiting",
      remaining_sec: d.remaining_sec || 600,
      total_files: d.total_files,
      total_bytes: d.total_bytes,
      files_sent_count: 0,
      bytes_sent: 0,
    });

    stopLanSyncPolling();
    state.lanSync.pollTimer = setInterval(pollLanSyncStatus, 1200);
  } catch (err) {
    modal.classList.add("hidden");
    state.lanSync.active = false;
    toast(err.message, "err");
  }
}

async function stopAndCloseLanSyncModal() {
  stopLanSyncPolling();
  const wasActive = state.lanSync.active;
  state.lanSync.active = false;
  $("#modal-lan-sync")?.classList.add("hidden");
  if (wasActive) {
    try {
      await apiFetch("/api/lan-sync/stop", { method: "POST" });
    } catch {
      // Ignorar si el servidor ya está cerrando
    }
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

  const visibleCount = getFilteredIndices().length;
  const bulkCountEl = $("#bulk-edit-count");
  const bulkApplyCountEl = $("#bulk-apply-count");
  const bulkApplyBtn = $("#btn-apply-bulk-edit");
  if (bulkCountEl) bulkCountEl.textContent = visibleCount;
  if (bulkApplyCountEl) bulkApplyCountEl.textContent = visibleCount;
  if (bulkApplyBtn) bulkApplyBtn.disabled = visibleCount === 0;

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
    const generateM3u8 = Boolean($("#review-gen-m3u8")?.checked);
    const playlistName = ($("#review-playlist-name")?.value || state.playlistTitle || "").trim();
    const r = await apiFetch("/api/apply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        folder: state.folder,
        tracks: payload,
        generate_m3u8: generateM3u8,
        playlist_name: playlistName,
      }),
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

        const m3uBox = $("#result-m3u8-box");
        const tipBox = $("#result-tip");
        if (res.m3u8_file && m3uBox) {
          m3uBox.classList.remove("hidden");
          $("#result-m3u8-filename").textContent = res.m3u8_file;
          $("#result-m3u8-count").textContent = `(${res.m3u8_count || res.verified_ok} pistas en orden)`;
          if (tipBox) {
            tipBox.innerHTML =
              `<strong>Tip para Auxio y reproductores móviles:</strong> copia la carpeta completa al celular (con los MP3 y <code>${escapeHtml(res.m3u8_file)}</code> juntos). ` +
              `Reproductores como Musicolet, Poweramp o VLC detectan la playlist automáticamente; en <strong>Auxio</strong>, pulsa <em>Actualizar biblioteca</em> y luego <em>Playlists → Importar</em>.`;
          }
        } else if (m3uBox) {
          m3uBox.classList.add("hidden");
          if (tipBox) {
            tipBox.innerHTML =
              `<strong>Tip para Auxio (Android):</strong> al copiar la carpeta al celular, abre Auxio y pulsa <em>Actualizar / Reindexar biblioteca</em> para ver todas las portadas y álbumes agrupados correctamente.`;
          }
        }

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
      $("#panel-spotify")?.classList.toggle("hidden", tab !== "spotify");
      $("#panel-local").classList.toggle("hidden", tab !== "local");
    });
  });

  // Stepper navigation: volver a "1 Origen" limpia toda la sesión (igual que "Procesar otra playlist")
  $("#step-btn-1").addEventListener("click", () => {
    if (state.busy) return;
    resetToFreshOrigin();
  });
  $("#step-btn-2").addEventListener("click", () => !state.busy && state.tracks.length && goToStep(2));

  // Folder pickers
  $("#btn-pick-yt-folder").addEventListener("click", () => pickFolderInto($("#yt-folder")));
  $("#btn-pick-sp-folder")?.addEventListener("click", () => pickFolderInto($("#sp-folder")));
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
  $("#btn-sp-match")?.addEventListener("click", () => runSpotifyMatch());
  $("#sp-url")?.addEventListener("keydown", (e) => e.key === "Enter" && !state.busy && runSpotifyMatch());
  $("#btn-local-resolve").addEventListener("click", () => {
    const folder = $("#local-folder").value.trim();
    if (!folder) return toast("Selecciona o pega la ruta de la carpeta local.", "err");
    runResolve(folder, $("#local-artist").value.trim(), null, {
      playlistTitle: "",
      isPlaylist: false,
      generateM3u8: false,
      trackHints: null,
    });
  });

  // Botones Enviar por Wi-Fi (QR) en Carpeta local y en Paso 3
  $("#btn-wifi-send-local")?.addEventListener("click", () => {
    openLanSyncModal($("#local-folder").value.trim());
  });
  $("#btn-wifi-send-result")?.addEventListener("click", () => {
    openLanSyncModal(state.folder);
  });

  // Controles del modal de envío Wi-Fi (QR)
  $("#btn-close-lan-modal")?.addEventListener("click", stopAndCloseLanSyncModal);
  $("#btn-lan-stop")?.addEventListener("click", stopAndCloseLanSyncModal);
  $("#modal-lan-sync")?.addEventListener("click", (e) => {
    if (e.target === $("#modal-lan-sync")) stopAndCloseLanSyncModal();
  });
  $("#lan-ip-select")?.addEventListener("change", async (e) => {
    const nextIp = e.target.value;
    try {
      const r = await apiFetch("/api/lan-sync/select-ip", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ip: nextIp }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "No se pudo cambiar la IP.");
      $("#lan-qr-box").innerHTML = d.qr_svg;
      $("#lan-tech-addr").textContent = `https://${d.ip}:${d.port}`;
      toast(`Código QR actualizado a ${d.ip}.`, "info");
    } catch (err) {
      toast(err.message, "err");
    }
  });
  $("#btn-lan-copy-fw")?.addEventListener("click", async () => {
    if (!state.lanSync.adminCmd) return;
    try {
      await navigator.clipboard.writeText(state.lanSync.adminCmd);
      toast("Comando de Firewall copiado (ejecutar en PowerShell/CMD como Administrador si hace falta).", "ok");
    } catch {
      toast("No se pudo copiar al portapapeles.", "err");
    }
  });

  // Apagar micro-servidor LAN si el usuario cierra la pestaña/ventana con el modal abierto
  window.addEventListener("beforeunload", () => {
    if (state.lanSync.active && SESSION_TOKEN) {
      try {
        navigator.sendBeacon(`/api/lan-sync/stop?token=${encodeURIComponent(SESSION_TOKEN)}`);
      } catch {}
    }
  });

  // Control .m3u8 en Paso 2
  $("#review-gen-m3u8")?.addEventListener("change", (e) => {
    state.generateM3u8 = Boolean(e.target.checked);
    $("#review-m3u8-name-wrap")?.classList.toggle("hidden", !state.generateM3u8);
    if (state.generateM3u8) {
      const inp = $("#review-playlist-name");
      if (inp && !inp.value.trim()) {
        const folderBase = (state.folder || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop() || "Playlist";
        inp.value = state.playlistTitle || folderBase;
      }
      inp?.focus();
    }
  });

  // Botón Cancelar / Limpiar barra de progreso (evita tener que reiniciar KiwiTape ante errores)
  $("#btn-reset-progress")?.addEventListener("click", resetStep1Session);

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

  $("#btn-back-step-1").addEventListener("click", () => {
    if (state.busy) return;
    resetToFreshOrigin();
  });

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

  // Edición global (Artista, Artista del álbum, Álbum, Género) sobre pistas visibles
  const setBulkEditOpen = (open) => {
    const bar = $("#bulk-edit-bar");
    const btn = $("#btn-toggle-bulk-edit");
    if (!bar || !btn) return;
    bar.classList.toggle("hidden", !open);
    btn.classList.toggle("active", open);
    btn.setAttribute("aria-expanded", String(open));
    if (open) {
      updateCountsAndFooter();
      $("#bulk-album")?.focus();
    }
  };

  const applyBulkEdit = () => {
    const idxs = getFilteredIndices();
    if (!idxs.length) {
      return toast("No hay pistas visibles para modificar.", "err");
    }
    const artistVal = ($("#bulk-artist")?.value || "").trim();
    const albumArtistVal = ($("#bulk-album-artist")?.value || "").trim();
    const albumVal = ($("#bulk-album")?.value || "").trim();
    const genreVal = ($("#bulk-genre")?.value || "").trim();
    const syncAlbumArtist = Boolean($("#bulk-sync-album-artist")?.checked);

    if (!artistVal && !albumArtistVal && !albumVal && !genreVal) {
      return toast("Escribe al menos un campo (Artista, Artista del álbum, Álbum o Género).", "err");
    }

    idxs.forEach((idx) => {
      const t = state.tracks[idx];
      if (artistVal) {
        t.artist = artistVal;
        if (syncAlbumArtist && !albumArtistVal) {
          t.album_artist = artistVal;
        }
      }
      if (albumArtistVal) {
        t.album_artist = albumArtistVal;
      }
      if (albumVal) {
        t.album = albumVal;
      }
      if (genreVal) {
        t.genre = genreVal;
      }
    });

    recomputeDerived();
    renderReviewView();

    const changed = [];
    if (artistVal) changed.push("Artista");
    if (albumArtistVal || (artistVal && syncAlbumArtist)) changed.push("Artista del álbum");
    if (albumVal) changed.push("Álbum");
    if (genreVal) changed.push("Género");
    toast(`Edición global aplicada (${changed.join(", ")}) en ${idxs.length} pista(s).`, "ok");
  };

  $("#btn-toggle-bulk-edit")?.addEventListener("click", () => {
    const bar = $("#bulk-edit-bar");
    setBulkEditOpen(bar ? bar.classList.contains("hidden") : false);
  });
  $("#btn-close-bulk-edit")?.addEventListener("click", () => setBulkEditOpen(false));
  $("#btn-clear-bulk-edit")?.addEventListener("click", () => {
    ["#bulk-artist", "#bulk-album-artist", "#bulk-album", "#bulk-genre"].forEach((sel) => {
      const el = $(sel);
      if (el) el.value = "";
    });
    $("#bulk-artist")?.focus();
  });
  $("#btn-apply-bulk-edit")?.addEventListener("click", applyBulkEdit);
  ["#bulk-artist", "#bulk-album-artist", "#bulk-album", "#bulk-genre"].forEach((sel) => {
    $(sel)?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        applyBulkEdit();
      }
    });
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
    if (state.busy) return;
    resetToFreshOrigin();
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

  // Modal Spotify -> YouTube match
  $("#btn-close-sp-modal")?.addEventListener("click", closeSpotifyMatchModal);
  $("#btn-sp-cancel")?.addEventListener("click", closeSpotifyMatchModal);
  $("#btn-sp-download-resolve")?.addEventListener("click", () => runSpotifyBatchDownload(true));
  $("#btn-sp-download-only")?.addEventListener("click", () => runSpotifyBatchDownload(false));
  $("#sp-match-search")?.addEventListener("input", (e) => {
    state.spotifyFilter = e.target.value;
    renderSpotifyMatchModal();
  });
  $("#btn-sp-sel-all")?.addEventListener("click", () => {
    if (!state.spotifyMatch) return;
    state.spotifyMatch.tracks.forEach((t) => {
      t.checked = Boolean(t.selected && t.selected.video_id);
    });
    renderSpotifyMatchModal();
  });
  $("#btn-sp-sel-high")?.addEventListener("click", () => {
    if (!state.spotifyMatch) return;
    state.spotifyMatch.tracks.forEach((t) => {
      t.checked = Boolean(t.selected && t.selected.video_id && (t.confidence === "high" || t.isManual));
    });
    renderSpotifyMatchModal();
  });
  $("#btn-sp-sel-none")?.addEventListener("click", () => {
    if (!state.spotifyMatch) return;
    state.spotifyMatch.tracks.forEach((t) => {
      t.checked = false;
    });
    renderSpotifyMatchModal();
  });
  $("#sp-match-list")?.addEventListener("change", (e) => {
    const row = e.target.closest(".sp-match-row");
    if (!row || !state.spotifyMatch) return;
    const idx = Number(row.dataset.spIdx);
    const t = state.spotifyMatch.tracks[idx];
    if (!t) return;

    if (e.target.classList.contains("sp-row-check")) {
      t.checked = Boolean(e.target.checked);
      row.classList.toggle("is-unchecked", !t.checked);
      updateSpotifySelectionCounts();
      return;
    }

    if (e.target.classList.contains("sp-yt-select")) {
      const val = e.target.value;
      if (val === "manual") {
        t.manualMode = true;
        renderSpotifyMatchModal();
        const inp = $(`input[data-sp-manual="${idx}"]`);
        inp?.focus();
      } else if (val.startsWith("alt:")) {
        const aIdx = Number(val.slice(4));
        const cand = (t.alternatives || [])[aIdx] || null;
        t.manualMode = false;
        t.isManual = false;
        t.selected = cand;
        if (cand) {
          t.checked = true;
          t.confidence =
            cand.score >= 78 && (cand.duration_diff == null || cand.duration_diff <= 15)
              ? "high"
              : cand.score >= 58
                ? "medium"
                : "low";
        }
        renderSpotifyMatchModal();
      }
    }
  });
  $("#sp-match-list")?.addEventListener("input", (e) => {
    if (!e.target.classList.contains("sp-manual-input") || !state.spotifyMatch) return;
    const idx = Number(e.target.dataset.spManual);
    const t = state.spotifyMatch.tracks[idx];
    if (!t) return;
    const raw = e.target.value;
    t.manualUrl = raw;
    const vid = extractYouTubeVideoId(raw);
    const row = e.target.closest(".sp-match-row");
    const cb = row?.querySelector(".sp-row-check");
    if (vid) {
      t.isManual = true;
      t.selected = {
        video_id: vid,
        url: `https://www.youtube.com/watch?v=${vid}`,
        title: "Enlace manual de YouTube",
        channel: "Manual",
        duration_sec: 0,
        duration_diff: null,
        score: 100,
      };
      t.checked = true;
      if (cb) {
        cb.disabled = false;
        cb.checked = true;
      }
      row?.classList.remove("is-unchecked", "conf-none", "conf-medium", "conf-low");
      row?.classList.add("conf-manual");
      const badge = row?.querySelector(".sp-yt-head .badge");
      if (badge) {
        badge.className = "badge badge-info";
        badge.textContent = "Manual";
      }
    } else if (t.isManual) {
      t.selected = null;
      t.checked = false;
      if (cb) {
        cb.checked = false;
        cb.disabled = true;
      }
    }
    updateSpotifySelectionCounts();
  });

  // Cerrar modales al hacer clic fuera
  $("#modal-alts").addEventListener("click", (e) => e.target === $("#modal-alts") && closeAlternativesModal());
  $("#modal-cover").addEventListener("click", (e) => e.target === $("#modal-cover") && closeCoverModal());
  $("#modal-playlist-choice").addEventListener(
    "click",
    (e) => e.target === $("#modal-playlist-choice") && closePlaylistChoiceModal()
  );
  $("#modal-spotify-match")?.addEventListener(
    "click",
    (e) => e.target === $("#modal-spotify-match") && closeSpotifyMatchModal()
  );

  // Popovers informativos reutilizables (ⓘ)
  function closeAllInfoTips(exceptTip = null, blurActive = false) {
    $$(".info-tip.open").forEach((tip) => {
      if (tip === exceptTip) return;
      tip.classList.remove("open");
      tip.querySelector(".info-tip-btn")?.setAttribute("aria-expanded", "false");
      if (blurActive && tip.contains(document.activeElement)) {
        document.activeElement.blur();
      }
    });
    if (blurActive && document.activeElement?.classList?.contains("info-tip-btn")) {
      document.activeElement.blur();
    }
  }

  document.addEventListener("click", (e) => {
    const btn = e.target.closest(".info-tip-btn");
    if (btn) {
      e.preventDefault();
      e.stopPropagation();
      const tip = btn.closest(".info-tip");
      if (!tip) return;
      const willOpen = !tip.classList.contains("open");
      closeAllInfoTips(tip);
      tip.classList.toggle("open", willOpen);
      btn.setAttribute("aria-expanded", String(willOpen));
      return;
    }
    if (!e.target.closest(".info-tip")) {
      closeAllInfoTips();
    }
  });

  // Atajos de teclado discretos (Esc cierra modales y popovers, / enfoca buscador en Paso 2)
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeAllInfoTips(null, true);
      if (!$("#modal-alts").classList.contains("hidden")) closeAlternativesModal();
      if (!$("#modal-cover").classList.contains("hidden")) closeCoverModal();
      if (!$("#modal-playlist-choice").classList.contains("hidden")) closePlaylistChoiceModal();
      if ($("#modal-spotify-match") && !$("#modal-spotify-match").classList.contains("hidden")) closeSpotifyMatchModal();
      if ($("#modal-lan-sync") && !$("#modal-lan-sync").classList.contains("hidden")) stopAndCloseLanSyncModal();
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

  // En modo ventana nativa (pywebview), cerrar la ventana detiene el servidor automáticamente
  if (IS_DESKTOP_MODE) {
    $("#btn-shutdown")?.classList.add("hidden");
  }

  // Enlaces externos (Ko-fi) abren el navegador del sistema en modo ventana nativa
  document.addEventListener("click", async (e) => {
    const extLink = e.target.closest('a[data-external="true"]');
    if (!extLink || !IS_DESKTOP_MODE) return;
    e.preventDefault();
    try {
      await apiFetch("/api/open-external", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: extLink.href }),
      });
    } catch {
      window.open(extLink.href, "_blank", "noopener,noreferrer");
    }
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
