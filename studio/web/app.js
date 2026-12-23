/* AI Music Studio: 작곡 화면, 플레이어, 라이브러리. 생성은 flash.js, 보컬 초안은 vox.js가 맡는다 */

const state = {
  mode: "simple", // simple | custom | vox
  tracks: [],
  activeTrack: null,
  favOnly: false,
  searchQuery: "",
  activeJobId: null,
  // Waveform & playback
  mainPeaks: null,
  isLoop: false,
};

const $ = (id) => document.getElementById(id);
const audioEl = $("audio-el");

// ----------------------------- Utilities -----------------------------

function showToast(message, type = "info", durationMs = 3600) {
  const container = $("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.remove(), durationMs);
}

function fmtTime(sec) {
  if (!Number.isFinite(sec) || sec < 0) return "0:00";
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}

function hashGradient(str) {
  let h = 0;
  for (let i = 0; i < str.length; i++) h = (h * 31 + str.charCodeAt(i)) % 360;
  const h2 = (h + 52) % 360;
  return `linear-gradient(135deg, hsl(${h}, 72%, 52%), hsl(${h2}, 78%, 46%))`;
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, options);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || data.error || `HTTP ${res.status}`);
  }
  return data;
}

// ----------------------------- Waveform Decoding -----------------------------

let audioCtx = null;
function getAudioContext() {
  if (!audioCtx) {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    audioCtx = new Ctx();
  }
  return audioCtx;
}

async function extractPeaks(audioUrl, barCount = 180) {
  try {
    const res = await fetch(audioUrl);
    const buf = await res.arrayBuffer();
    const ctx = getAudioContext();
    const decoded = await ctx.decodeAudioData(buf.slice(0));
    const ch = decoded.getChannelData(0);
    const blockSize = Math.max(1, Math.floor(ch.length / barCount));
    const peaks = new Float32Array(barCount);
    let maxVal = 0.001;
    for (let i = 0; i < barCount; i++) {
      let sum = 0;
      const start = i * blockSize;
      const end = Math.min(ch.length, start + blockSize);
      for (let j = start; j < end; j++) {
        const v = Math.abs(ch[j]);
        if (v > sum) sum = v;
      }
      peaks[i] = sum;
      if (sum > maxVal) maxVal = sum;
    }
    for (let i = 0; i < barCount; i++) peaks[i] /= maxVal;
    return { peaks, duration: decoded.duration };
  } catch (err) {
    console.warn("Waveform decode fallback:", err);
    return { peaks: null, duration: null };
  }
}

function drawMainWaveform() {
  const canvas = $("main-waveform");
  const ctx = canvas.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  if (rect.width === 0) return;

  if (canvas.width !== Math.round(rect.width * dpr) || canvas.height !== Math.round(rect.height * dpr)) {
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
  }
  ctx.save();
  ctx.scale(dpr, dpr);
  const w = rect.width;
  const h = rect.height;
  ctx.clearRect(0, 0, w, h);

  const peaks = state.mainPeaks;
  if (!peaks) {
    ctx.restore();
    return;
  }

  const progress = audioEl.duration > 0 ? audioEl.currentTime / audioEl.duration : 0;
  const barW = w / peaks.length;
  const mid = h / 2;

  const grad = ctx.createLinearGradient(0, 0, w, 0);
  grad.addColorStop(0, "#7c5cff");
  grad.addColorStop(1, "#22d3ee");

  for (let i = 0; i < peaks.length; i++) {
    const x = i * barW;
    const amp = Math.max(0.06, peaks[i]) * (h * 0.82);
    const played = i / peaks.length <= progress;
    ctx.fillStyle = played ? grad : "rgba(148, 163, 184, 0.28)";
    ctx.fillRect(x + 1, mid - amp / 2, Math.max(1.5, barW - 2), amp);
  }

  // Playhead
  if (audioEl.duration > 0) {
    const px = progress * w;
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(px - 1, 0, 2, h);
  }
  ctx.restore();
}

// ----------------------------- Mode Switching -----------------------------

function updateActiveParamsBar() {
  const simple = state.mode === "simple";
  const dur = $(simple ? "simple-duration" : "meta-duration").value;
  const bpm = $(simple ? "simple-bpm" : "meta-bpm").value;
  const key = simple ? "" : $("meta-key").value;
  const inst = simple || $("instrumental-toggle").checked;
  $("active-params-text").textContent = [
    dur ? `길이 ${dur}초` : "길이 자동", bpm ? `${bpm} BPM` : "BPM 자동", key || "키 자동", inst ? "연주곡" : `보컬(${$("meta-lang").value})`,
  ].join(" · ");
}

function syncInstrumentalUI() {
  const inst = $("instrumental-toggle").checked;
  const lyricsEl = $("lyrics-input");
  lyricsEl.disabled = inst;
  lyricsEl.placeholder = inst
    ? "연주곡 모드가 켜져 있어 가사는 무시되고 [Instrumental]로 생성됩니다."
    : "[Verse 1]\n네온 불빛 아래 번지는 밤공기\n천천히 걸어가며 흥얼거린 멜로디\n\n[Chorus]\n오늘 밤이 지나도 잊지 않을게...";
  updateActiveParamsBar();
}

function resetCustomFields(silent = false) {
  $("track-title").value = "";
  $("caption-input").value = "";
  $("lyrics-input").value = "";
  $("meta-bpm").value = "";
  $("meta-key").value = "";
  $("meta-timesig").value = "";
  $("meta-duration").value = "";
  $("adv-seed").value = "-1";
  $("adv-random-seed").checked = true;
  syncInstrumentalUI();
  updateActiveParamsBar();
  said("caption-input");
  planShow();
  if (!silent) showToast("입력창과 BPM/키 설정을 초기화했습니다 (모두 자동).", "info");
}

function setMode(mode) {
  state.mode = mode;
  document.querySelectorAll(".mode-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === mode);
  });

  $("section-simple").classList.toggle("hidden", mode !== "simple");
  $("section-custom").classList.toggle("hidden", mode !== "custom");
  voxEnter(mode === "vox");

  $("btn-plan").classList.toggle("hidden", mode === "vox");
  planShow();
  updateActiveParamsBar();
}

// ----------------------------- Job Polling -----------------------------

function setBusy(busy, stage = "", progress = 0) {
  document.body.classList.toggle("busy", busy);
  $("btn-generate").disabled = busy;

  const box = $("job-progress-box");
  box.classList.toggle("hidden", !busy);
  $("btn-plan").disabled = busy;
  if (!busy) {
    $("btn-job-cancel").classList.add("hidden");
    $("job-plan").classList.add("hidden");
  }
  if (busy) {
    $("job-stage-text").textContent = stage || "작업 진행 중...";
    const pct = Math.round((progress || 0) * 100);
    $("job-percent-text").textContent = `${pct}%`;
    $("job-progress-bar").style.width = `${Math.max(4, pct)}%`;
  }
}

async function pollJob(jobId) {
  state.activeJobId = jobId;
  setBusy(true, "대기 중...", 0.05);

  return new Promise((resolve, reject) => {
    const timer = setInterval(async () => {
      try {
        const job = await apiFetch(`/api/jobs/${jobId}`);
        setBusy(true, job.cancel ? "멈추는 중..." : job.stage, job.progress);
        $("btn-job-cancel").classList.toggle("hidden", !job.can_cancel || job.cancel);
        $("job-plan").classList.toggle("hidden", !job.plan);
        if (job.plan) $("job-plan").innerHTML = `<span class="hint">Flash의 계획${job.can_cancel ? ". 원하던 곡이 아니면 지금 멈춰도 됩니다" : ""}</span>${planTags(job.plan)}`;
        if (job.status === "completed") {
          clearInterval(timer);
          state.activeJobId = null;
          setBusy(false);
          resolve(job.result);
        } else if (job.status === "failed") {
          clearInterval(timer);
          state.activeJobId = null;
          setBusy(false);
          reject(Object.assign(new Error(job.error || "작업이 실패했습니다."), { cancelled: job.cancel }));
        }
      } catch (err) {
        clearInterval(timer);
        state.activeJobId = null;
        setBusy(false);
        reject(err);
      }
    }, 900);
  });
}

// ----------------------------- Track Library & Stage -----------------------------

async function loadTracks() {
  const params = new URLSearchParams();
  if (state.searchQuery) params.set("search", state.searchQuery);
  if (state.favOnly) params.set("favorite", "true");
  const data = await apiFetch(`/api/tracks?${params.toString()}`);
  state.tracks = data.tracks || [];
  if (data.notice && data.notice !== state.notice) {   // 깨진 목록을 되돌렸을 때
    state.notice = data.notice;
    showToast(data.notice, "error", 20000);
  }
  renderTrackList();
}

function renderTrackList() {
  const list = $("track-list");
  $("track-count").textContent = String(state.tracks.length);

  if (state.tracks.length === 0) {
    list.innerHTML = `
      <div class="empty-state">
        <p>${state.searchQuery || state.favOnly ? "조건에 맞는 트랙이 없습니다." : "아직 생성된 음악이 없습니다."}</p>
        <span>왼쪽 콘솔에서 아이디어를 입력하고 <strong>음악 생성하기</strong>를 눌러보세요!</span>
      </div>`;
    return;
  }

  list.innerHTML = "";
  state.tracks.forEach((track) => {
    const card = document.createElement("div");
    card.className = `track-card ${state.activeTrack?.id === track.id ? "active" : ""}`;

    const bpmTxt = track.metas?.bpm ? bpmLabel(track.metas) : "";
    const keyTxt = track.metas?.keyscale || "";
    const durTxt = track.duration ? fmtTime(track.duration) : "";
    const metaParts = [durTxt, bpmTxt, keyTxt].filter(Boolean).join(" · ");

    card.innerHTML = `
      <div class="track-thumb" style="background: ${hashGradient(track.id + track.title)}">♪</div>
      <div class="track-info">
        <div class="track-title-row">
          <strong>${escapeHtml(track.title)}</strong>${track.readonly ? '<span class="track-origin">이전 곡</span>' : ""}${track.score ? '<span class="track-origin">악보 있음</span>' : ""}
        </div>
        <div class="track-caption">${escapeHtml(track.caption || "(스타일 설명 없음)")}</div>
        <div class="track-meta">${escapeHtml(metaParts)}</div>
      </div>
      <div class="track-actions">
        ${track.readonly ? "" : `<button class="btn btn-xs btn-ghost ${track.favorite ? "fav-active" : ""}" data-act="fav" title="즐겨찾기">
          ${track.favorite ? "★" : "☆"}
        </button>`}
        <button class="btn btn-xs btn-ghost" data-act="reuse" title="설정 불러오기">↻</button>
        ${track.readonly ? "" : '<button class="btn btn-xs btn-ghost" data-act="del" title="삭제">🗑</button>'}
      </div>
    `;

    card.addEventListener("click", (e) => {
      const act = e.target.closest("[data-act]")?.dataset.act;
      if (act === "fav") {
        e.stopPropagation();
        toggleFavorite(track);
      } else if (act === "reuse") {
        e.stopPropagation();
        applyTrackParams(track);
      } else if (act === "del") {
        e.stopPropagation();
        deleteTrack(track);
      } else {
        selectTrack(track, true);
      }
    });

    list.appendChild(card);
  });
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/** 듣던 파일을 놓아준다. Windows는 재생 중인 파일을 바꾸거나 지우지 못한다 */
function audioRelease() {
  audioEl.pause();
  audioEl.removeAttribute("src");
  audioEl.load();
  state.mainPeaks = null;
  drawMainWaveform();
  $("btn-play").textContent = "▶";
  $("time-current").textContent = $("time-total").textContent = "0:00";
}

/** 고른 곡이 없는 처음 상태로 */
function stageClear() {
  audioRelease();
  state.activeTrack = null;
  $("stage-title").textContent = "트랙을 선택하거나 새 음악을 생성하세요";
  $("stage-caption").textContent = $("stage-badges").innerHTML = "";
  $("stage-cover").style.background = "";
  $("stage-lyrics-text").textContent = "가사 없음";
  $("stage-plan").classList.add("hidden");
  ["btn-stage-reuse", "btn-stage-retake", "btn-stage-vox"].forEach((id) => ($(id).disabled = true));
  $("btn-stage-download").classList.add("disabled");
  $("waveform-empty").classList.remove("hidden");
}

async function selectTrack(track, autoPlay = false) {
  state.activeTrack = track;
  renderTrackList();

  $("stage-title").textContent = track.title;
  $("stage-caption").textContent = track.caption || "스타일 설명 없음";
  $("stage-cover").style.background = hashGradient(track.id + track.title);
  $("stage-lyrics-text").textContent = track.lyrics?.trim() || "(가사 없음 / 연주곡)";
  const plan = track.metas?.plan;
  $("stage-plan").classList.toggle("hidden", !plan);
  $("stage-plan").innerHTML = plan ? `<strong>Flash의 계획</strong>${planTags(plan)}<p class="hint" lang="en">${escapeHtml(plan.caption)}</p>` : "";

  const badges = [];
  if (track.duration) badges.push(fmtTime(track.duration));
  if (track.metas?.bpm) badges.push(bpmLabel(track.metas));
  if (track.metas?.keyscale) badges.push(track.metas.keyscale);
  if (track.seed !== null && track.seed !== undefined) badges.push(`Seed ${track.seed}`);
  $("stage-badges").innerHTML = badges.map((b) => `<span class="badge">${escapeHtml(b)}</span>`).join("");

  $("btn-stage-reuse").disabled = false;
  $("btn-stage-vox").disabled = false;
  $("btn-stage-retake").disabled = !track.flash_id;
  vox.playing = "";
  const dl = $("btn-stage-download");
  dl.href = track.audio_url;
  dl.download = `${track.title.replace(/[\\/:*?"<>|]/g, "_")}.${(track.rel_path || "flac").split(".").pop()}`;
  dl.classList.remove("disabled");

  audioEl.src = track.audio_url;
  audioEl.load();
  audioEl.playbackRate = parseFloat($("playback-rate").value) || 1; // 새 파일을 열면 1배로 돌아간다
  $("waveform-empty").classList.add("hidden");
  state.mainPeaks = null;
  drawMainWaveform();

  const decoded = await extractPeaks(track.audio_url, 200);
  if (state.activeTrack?.id !== track.id) return;   // 그 사이 다른 것을 골랐거나 지웠다
  state.mainPeaks = decoded.peaks;
  drawMainWaveform();
  if (autoPlay) audioEl.play().catch(() => {});
}

/** 악보의 빠르기가 계획과 다르면 함께 보여 준다 */
function bpmLabel(m) {
  const other = m.score_bpm && Math.abs(m.score_bpm / m.bpm - 1) > 0.03;
  return `${m.bpm} BPM${other ? ` (악보 ${Math.round(m.score_bpm)})` : ""}`;
}

/** 목록에 있는 값만 고른다. 모델은 플랫을 ♭로 적는다 */
function pickOption(id, value) {
  const v = String(value ?? "").replace("♭", "b").replace("♯", "#");
  $(id).value = [...$(id).options].some((o) => o.value === v) ? v : $(id).options[0].value;
}

function applyTrackParams(track) {
  const p = track.params || {};
  const m = track.metas || {};
  const same = p.engine === "flash"; // Flash 곡은 요청한 값과 시드를 그대로 넣어야 같은 곡이 나온다
  resetCustomFields(true);
  $("track-title").value = track.title;
  $("caption-input").value = p.sent || p.caption || track.caption || ""; // 실제로 보낸 글이라야 같은 곡이 나온다
  $("instrumental-toggle").checked = Boolean(p.instrumental);
  $("lyrics-input").value = p.instrumental ? "" : (p.lyrics || track.lyrics || "");
  $("meta-bpm").value = (same ? p.bpm : m.bpm || p.bpm) || "";
  $("meta-duration").value = same && p.duration ? p.duration : "";
  pickOption("meta-key", same ? p.keyscale : m.keyscale || p.keyscale);
  pickOption("meta-timesig", same ? p.timesignature : m.timesignature || p.timesignature);
  if (!p.instrumental) pickOption("meta-lang", p.vocal_language);
  const fixed = same && track.seed !== null && track.seed !== undefined;
  $("adv-random-seed").checked = !fixed;
  $("adv-seed").value = fixed ? track.seed : "-1";
  syncInstrumentalUI();
  setMode("custom");
  flash.plans = [];
  if (same && p.plan) planSet([{ tags: [], missing: [], ...m.plan, ...p.plan }], true);
  else planShow();
  said("caption-input");
  const raw = same && !p.sent && /[가-힣]/.test(p.caption || "");   // 한국어를 그대로 보내던 때의 곡
  showToast(!same ? "설명과 설정을 불러왔습니다. 이전 엔진의 곡이라 같은 소리가 나오지는 않습니다."
    : raw ? "설정을 불러왔습니다. 이제 한국어 설명은 영어로 바꿔 보내므로 같은 곡이 나오지는 않습니다."
    : p.plan ? "설정과 고른 계획을 불러왔습니다. 계획을 끄면 새로 뽑습니다."
    : "설정과 시드를 불러왔습니다. 새로 뽑으려면 '시드'에서 랜덤을 켜세요.", "info", 6000);
}

async function toggleFavorite(track) {
  try {
    await apiFetch(`/api/tracks/${track.id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ favorite: !track.favorite }),
    });
    await loadTracks();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function deleteTrack(track) {
  if (!confirm(`"${track.title}" 트랙을 삭제할까요? (오디오 파일도 함께 삭제됩니다)`)) return;
  if (state.activeTrack?.id === track.id) stageClear();
  try {
    await apiFetch(`/api/tracks/${track.id}`, { method: "DELETE" });
    await loadTracks();
    showToast("트랙이 삭제되었습니다.");
  } catch (err) {
    showToast(err.message, "error");
  }
}

// ----------------------------- Event Wiring -----------------------------

function bindEvents() {
  // Mode tabs
  document.querySelectorAll(".mode-tab").forEach((btn) => {
    btn.addEventListener("click", () => setMode(btn.dataset.mode));
  });

  // Style chips
  document.querySelectorAll(".chip-palette").forEach((box) => box.addEventListener("click", (e) => {
    const tag = e.target.closest(".chip")?.dataset.tag;
    if (!tag) return;
    const input = $(box.dataset.for);
    const cur = input.value.trim().replace(/,$/, "");
    if (cur.toLowerCase().split(/\s*,\s*/).includes(tag.toLowerCase())) return;
    input.value = cur ? `${cur}, ${tag}` : tag;
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }));

  // Lyric structure tag buttons
  document.querySelectorAll(".tag-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const ta = $("lyrics-input");
      const insert = btn.dataset.insert;
      const start = ta.selectionStart ?? ta.value.length;
      const end = ta.selectionEnd ?? ta.value.length;
      const prefix = start > 0 && ta.value[start - 1] !== "\n" ? "\n\n" : "";
      ta.value = ta.value.slice(0, start) + prefix + insert + ta.value.slice(end);
      ta.focus();
      const pos = start + prefix.length + insert.length;
      ta.setSelectionRange(pos, pos);
    });
  });

  // Main Actions
  $("btn-generate").addEventListener("click", () => (state.mode === "vox" ? voxDraft() : flashGenerate()));
  $("btn-reset-custom").addEventListener("click", () => resetCustomFields(false));
  $("instrumental-toggle").addEventListener("change", syncInstrumentalUI);

  // Live summary bar updates
  ["simple-duration", "simple-bpm", "meta-duration", "meta-bpm", "meta-key", "meta-lang"].forEach((id) => {
    $(id)?.addEventListener("input", updateActiveParamsBar);
    $(id)?.addEventListener("change", updateActiveParamsBar);
  });

  // Stage quick actions
  $("btn-stage-retake").addEventListener("click", flashRetake);
  $("btn-job-cancel").addEventListener("click", () => {
    $("btn-job-cancel").classList.add("hidden");
    apiFetch(`/api/jobs/${state.activeJobId}/cancel`, { method: "POST" }).catch((err) => showToast(err.message, "error"));
  });
  $("btn-stage-reuse").addEventListener("click", () => state.activeTrack && applyTrackParams(state.activeTrack));

  // Audio player controls
  $("btn-play").addEventListener("click", () => {
    if (!audioEl.src) return;
    if (audioEl.paused) audioEl.play().catch(() => {});
    else audioEl.pause();
  });
  audioEl.addEventListener("play", () => ($("btn-play").textContent = "⏸"));
  audioEl.addEventListener("pause", () => ($("btn-play").textContent = "▶"));
  audioEl.addEventListener("timeupdate", () => {
    $("time-current").textContent = fmtTime(audioEl.currentTime);
    $("time-total").textContent = fmtTime(audioEl.duration);
    drawMainWaveform();
  });
  audioEl.addEventListener("loadedmetadata", () => {
    $("time-total").textContent = fmtTime(audioEl.duration);
    drawMainWaveform();
  });

  $("main-waveform").addEventListener("click", (e) => {
    if (!audioEl.duration) return;
    const rect = e.target.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    audioEl.currentTime = ratio * audioEl.duration;
    drawMainWaveform();
  });

  $("btn-loop").addEventListener("click", () => {
    state.isLoop = !state.isLoop;
    audioEl.loop = state.isLoop;
    $("btn-loop").textContent = state.isLoop ? "🔁 반복 ON" : "🔁 반복 OFF";
  });
  $("playback-rate").addEventListener("change", (e) => {
    audioEl.playbackRate = parseFloat(e.target.value) || 1;
  });
  $("volume-slider").addEventListener("input", (e) => {
    audioEl.volume = parseFloat(e.target.value);
  });
  audioEl.volume = 0.9;

  // Spacebar play/pause when not typing
  window.addEventListener("keydown", (e) => {
    if (e.code === "Space" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) {
      e.preventDefault();
      $("btn-play").click();
    }
  });

  // Library search & filter
  $("library-search").addEventListener("input", (e) => {
    state.searchQuery = e.target.value;
    loadTracks();
  });
  $("btn-fav-filter").addEventListener("click", () => {
    state.favOnly = !state.favOnly;
    $("btn-fav-filter").classList.toggle("fav-active", state.favOnly);
    loadTracks();
  });

  window.addEventListener("resize", () => {
    drawMainWaveform();
  });
}

// ----------------------------- Boot -----------------------------

async function initApp() {
  bindEvents();
  setMode("simple");
  await loadTracks();
}

window.addEventListener("DOMContentLoaded", initApp); // vox.js까지 읽은 뒤에 시작한다

