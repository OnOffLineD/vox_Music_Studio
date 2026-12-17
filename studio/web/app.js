/* AI Music Studio - Client Controller (ACE-Step 1.5) */

const state = {
  mode: "simple", // simple | custom | cover | repaint
  tracks: [],
  activeTrack: null,
  favOnly: false,
  searchQuery: "",
  engineStatus: null,
  activeJobId: null,
  // Source audio for Cover / Repaint
  srcAudio: null, // { ref, name, url, duration, peaks }
  // Waveform & playback
  mainPeaks: null,
  isLoop: false,
  // Repaint drag selection
  repaintDrag: null,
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

function drawRepaintWaveform() {
  const canvas = $("repaint-canvas");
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

  const src = state.srcAudio;
  if (!src || !src.peaks) {
    ctx.fillStyle = "rgba(148, 163, 184, 0.5)";
    ctx.font = "12px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("소스 오디오를 선택하면 파형 위에서 구간을 드래그할 수 있습니다", w / 2, h / 2 + 4);
    ctx.restore();
    return;
  }

  const peaks = src.peaks;
  const barW = w / peaks.length;
  const mid = h / 2;
  for (let i = 0; i < peaks.length; i++) {
    const amp = Math.max(0.06, peaks[i]) * (h * 0.8);
    ctx.fillStyle = "rgba(148, 163, 184, 0.4)";
    ctx.fillRect(i * barW + 0.5, mid - amp / 2, Math.max(1.2, barW - 1.2), amp);
  }

  // Highlight selected region
  const dur = src.duration || 1;
  const startSec = Math.max(0, parseFloat($("repaint-start").value) || 0);
  const rawEnd = parseFloat($("repaint-end").value);
  const endSec = rawEnd < 0 || !Number.isFinite(rawEnd) ? dur : Math.min(dur, rawEnd);

  const x1 = (startSec / dur) * w;
  const x2 = (endSec / dur) * w;
  ctx.fillStyle = "rgba(124, 92, 255, 0.34)";
  ctx.fillRect(Math.min(x1, x2), 0, Math.abs(x2 - x1), h);
  ctx.strokeStyle = "#22d3ee";
  ctx.lineWidth = 2;
  ctx.strokeRect(Math.min(x1, x2), 1, Math.abs(x2 - x1), h - 2);

  $("repaint-range-badge").textContent = `${startSec.toFixed(1)}s ~ ${rawEnd < 0 ? "끝" : endSec.toFixed(1) + "s"}`;
  ctx.restore();
}

// ----------------------------- Engine Status & Modal -----------------------------

async function refreshStatus() {
  try {
    const data = await apiFetch("/api/status");
    const eng = data.engine;
    state.engineStatus = eng;

    // GPU Pill
    const gpu = eng.gpu || {};
    $("gpu-dot").className = `dot ${gpu.cuda_available ? "dot-ok" : "dot-warn"}`;
    $("gpu-label").textContent = gpu.cuda_available
      ? `${gpu.device_name} (${gpu.vram_gb}GB · ${gpu.tier})`
      : "CPU 모드";

    // Engine Pill
    const hasStep = eng.available !== false; // VOX 폴더만 옮겨 온 PC에는 ACE-Step이 없다
    $("gpu-pill").classList.toggle("hidden", !hasStep);
    document.querySelector('[data-engine="ace-step"]').disabled = !hasStep;
    if (!hasStep && flash.engine !== "flash") flashPick("flash");
    if (!hasStep) {
      $("engine-dot").className = "dot dot-idle";
      $("engine-label").textContent = "ACE-Step 없음";
    } else if (eng.initializing) {
      $("engine-dot").className = "dot dot-warn";
      $("engine-label").textContent = eng.init_stage || "초기화 중...";
    } else if (eng.dit_initialized) {
      $("engine-dot").className = "dot dot-ok";
      const lmTag = eng.lm_initialized ? ` + ${eng.current_lm_model.replace("acestep-5Hz-lm-", "LM ")}` : " (DiT 전용)";
      $("engine-label").textContent = `${eng.current_dit_model.replace("acestep-v15-", "")}${lmTag}`;
    } else {
      $("engine-dot").className = "dot dot-idle";
      $("engine-label").textContent = "엔진 미로드 (첫 생성 시 자동 로드)";
    }

    populateEngineModal(eng);
  } catch (err) {
    console.warn("Status refresh error:", err);
  }
}

let modalPopulated = false;
function populateEngineModal(eng) {
  const gpu = eng.gpu || {};
  document.body.classList.toggle("no-ace-step", eng.available === false);
  $("modal-gpu-summary").innerHTML = gpu.cuda_available
    ? `<strong>${gpu.device_name}</strong> · VRAM ${gpu.vram_gb}GB · 티어 <strong>${gpu.tier}</strong> · PyTorch ${gpu.torch_version}<br/>추천: DiT <code>${gpu.recommended_dit}</code> + LM <code>${gpu.recommended_lm}</code> (최대 ${gpu.max_duration}초, 배치 ${gpu.max_batch_size})`
    : `CUDA GPU가 감지되지 않았습니다 (CPU 모드).`;

  if (modalPopulated) return;
  modalPopulated = true;

  const ditSel = $("cfg-dit-model");
  ditSel.innerHTML = "";
  (eng.dit_models || []).forEach((m) => {
    const opt = document.createElement("option");
    opt.value = m.id;
    const dl = eng.downloaded?.[m.id] ? " [설치됨]" : "";
    opt.textContent = m.name + dl;
    if (m.id === eng.current_dit_model) opt.selected = true;
    ditSel.appendChild(opt);
  });

  const lmSel = $("cfg-lm-model");
  lmSel.innerHTML = "";
  (eng.lm_models || []).forEach((m) => {
    const opt = document.createElement("option");
    opt.value = m.id;
    const dl = eng.downloaded?.[m.id] ? " [설치됨]" : "";
    opt.textContent = m.name + dl;
    if (m.id === eng.current_lm_model) opt.selected = true;
    lmSel.appendChild(opt);
  });

  $("cfg-lm-backend").value = eng.current_lm_backend || "pt";
  $("cfg-offload-cpu").checked = Boolean(eng.offload_to_cpu);
  $("cfg-offload-dit").checked = Boolean(eng.offload_dit_to_cpu);
}

// ----------------------------- Mode Switching -----------------------------

function updateActiveParamsBar() {
  const el = $("active-params-text");
  if (!el) return;
  if (state.mode === "simple") {
    const dur = $("simple-duration").value ? `${$("simple-duration").value}초` : "길이 자동";
    const bpm = $("simple-bpm").value ? `${$("simple-bpm").value} BPM` : "BPM 자동";
    const inst = $("simple-instrumental").checked ? "연주곡" : `보컬(${$("simple-lang").value})`;
    el.textContent = `간편 작곡 · ${dur} · ${bpm} · 키 자동 · ${inst}`;
  } else {
    const dur = $("meta-duration").value ? `${$("meta-duration").value}초` : "길이 자동";
    const bpm = $("meta-bpm").value ? `${$("meta-bpm").value} BPM` : "BPM 자동";
    const key = $("meta-key").value || "키 자동";
    const inst = $("instrumental-toggle").checked ? "연주곡" : `보컬(${$("meta-lang").value})`;
    el.textContent = `적용 설정 · ${dur} · ${bpm} · ${key} · ${inst}`;
  }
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
  $("meta-duration").value = "45";
  $("adv-seed").value = "-1";
  $("adv-random-seed").checked = true;
  syncInstrumentalUI();
  updateActiveParamsBar();
  if (!silent) showToast("입력창과 BPM/키 설정을 초기화했습니다 (모두 자동).", "info");
}

function setMode(mode) {
  state.mode = mode;
  document.querySelectorAll(".mode-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === mode);
  });

  $("section-simple").classList.toggle("hidden", mode !== "simple");
  $("section-shared-fields").classList.toggle("hidden", mode === "simple" || mode === "vox");
  voxEnter(mode === "vox");
  flashDraw();
  const isAudioMode = mode === "cover" || mode === "repaint";
  $("section-source-audio").classList.toggle("hidden", !isAudioMode);
  $("cover-controls").classList.toggle("hidden", mode !== "cover");
  $("repaint-controls").classList.toggle("hidden", mode !== "repaint");

  const btnText = {
    simple: "🎵 간편 작곡 바로 생성하기",
    custom: "🎵 커스텀 음악 생성하기",
    cover: "🔁 커버 / 리믹스 생성하기",
    repaint: "✂️ 선택 구간 재작곡하기",
    vox: "🎤 세 가지 안 만들기",
  };
  $("btn-generate").textContent = btnText[mode] || "🎵 음악 생성하기";

  updateActiveParamsBar();
  if (mode === "repaint") {
    requestAnimationFrame(drawRepaintWaveform);
  }
}

// ----------------------------- Source Audio Handling -----------------------------

async function setSourceAudio({ ref, name, url, duration }) {
  state.srcAudio = { ref, name, url, duration: duration || null, peaks: null };
  $("src-active-name").textContent = duration ? `${name} (${fmtTime(duration)})` : name;
  $("src-active-bar").classList.remove("hidden");

  const decoded = await extractPeaks(url, 140);
  if (state.srcAudio && state.srcAudio.ref === ref) {
    state.srcAudio.peaks = decoded.peaks;
    if (decoded.duration) {
      state.srcAudio.duration = decoded.duration;
      $("src-active-name").textContent = `${name} (${fmtTime(decoded.duration)})`;
    }
    drawRepaintWaveform();
  }
}

function clearSourceAudio() {
  state.srcAudio = null;
  $("src-active-bar").classList.add("hidden");
  $("src-file-input").value = "";
  drawRepaintWaveform();
}

async function uploadSourceFile(file) {
  const form = new FormData();
  form.append("file", file);
  showToast("오디오 업로드 중...");
  try {
    const data = await apiFetch("/api/upload", { method: "POST", body: form });
    await setSourceAudio({
      ref: data.filename,
      name: data.original_name,
      url: data.audio_url,
      duration: data.duration,
    });
    showToast(`소스 오디오 준비 완료: ${data.original_name}`, "success");
  } catch (err) {
    showToast(`업로드 실패: ${err.message}`, "error");
  }
}

// ----------------------------- Job Polling -----------------------------

function setBusy(busy, stage = "", progress = 0) {
  document.body.classList.toggle("busy", busy);
  $("btn-generate").disabled = busy;
  $("btn-inspire-only").disabled = busy;
  $("btn-format-ai").disabled = busy;
  $("btn-analyze-src").disabled = busy;

  const box = $("job-progress-box");
  box.classList.toggle("hidden", !busy);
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
        setBusy(true, job.stage, job.progress);
        if (job.status === "completed") {
          clearInterval(timer);
          state.activeJobId = null;
          setBusy(false);
          refreshStatus();
          resolve(job.result);
        } else if (job.status === "failed") {
          clearInterval(timer);
          state.activeJobId = null;
          setBusy(false);
          refreshStatus();
          reject(new Error(job.error || "작업이 실패했습니다."));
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

// ----------------------------- Generation & AI Assistants -----------------------------

async function handleInspire(autoGenerate = false) {
  const query = $("simple-query").value.trim();
  if (!query) {
    showToast("먼저 원하는 음악에 대한 설명을 입력해주세요.", "error");
    return;
  }
  const simpleInstrumental = $("simple-instrumental").checked;
  const simpleDuration = $("simple-duration").value ? parseFloat($("simple-duration").value) : null;
  const simpleBpm = $("simple-bpm").value ? parseInt($("simple-bpm").value, 10) : null;
  const simpleTitle = $("simple-title").value.trim();
  const simpleLang = $("simple-lang").value;

  try {
    const { job_id } = await apiFetch("/api/ai/inspire", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        query,
        instrumental: simpleInstrumental,
        vocal_language: simpleInstrumental ? "unknown" : simpleLang,
        temperature: parseFloat($("adv-lm-temp").value) || 0.85,
      }),
    });
    const res = await pollJob(job_id);

    // Clear stale fields first so previous BPM/Key/Lyrics never leak into new track
    resetCustomFields(true);

    $("track-title").value = simpleTitle || query.slice(0, 32);
    $("caption-input").value = res.caption || query;
    $("instrumental-toggle").checked = simpleInstrumental || Boolean(res.instrumental);
    $("lyrics-input").value = $("instrumental-toggle").checked ? "" : (res.lyrics || "");

    // Respect user-specified simple BPM/duration first, otherwise use LM output (guarding extreme outliers)
    if (simpleBpm) {
      $("meta-bpm").value = simpleBpm;
    } else if (res.bpm && res.bpm >= 40 && res.bpm <= 220) {
      $("meta-bpm").value = res.bpm;
    }
    if (simpleDuration) {
      $("meta-duration").value = Math.round(simpleDuration);
    } else if (res.duration) {
      $("meta-duration").value = Math.round(res.duration);
    }
    if (res.keyscale) $("meta-key").value = res.keyscale;
    if (res.timesignature) $("meta-timesig").value = String(res.timesignature);
    if (res.language && !$("instrumental-toggle").checked) $("meta-lang").value = res.language;

    syncInstrumentalUI();
    showToast("AI가 스타일·메타데이터를 새로 작성했습니다!", "success");

    if (autoGenerate) {
      await handleGenerate(true);
    } else {
      setMode("custom");
    }
  } catch (err) {
    showToast(`AI 작곡 기획 실패: ${err.message}`, "error");
  }
}

async function handleFormatPrompt() {
  const caption = $("caption-input").value.trim();
  const lyrics = $("instrumental-toggle").checked ? "[Instrumental]" : $("lyrics-input").value.trim();
  if (!caption && !lyrics) {
    showToast("스타일 프롬프트나 가사를 먼저 입력해주세요.", "error");
    return;
  }
  try {
    const { job_id } = await apiFetch("/api/ai/format", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        caption,
        lyrics,
        bpm: $("meta-bpm").value ? parseInt($("meta-bpm").value, 10) : null,
        duration: $("meta-duration").value ? parseFloat($("meta-duration").value) : null,
        keyscale: $("meta-key").value,
        timesignature: $("meta-timesig").value,
        language: $("instrumental-toggle").checked ? "unknown" : $("meta-lang").value,
      }),
    });
    const res = await pollJob(job_id);
    if (res.caption) $("caption-input").value = res.caption;
    if (res.lyrics && !$("instrumental-toggle").checked) $("lyrics-input").value = res.lyrics;
    if (!$("meta-bpm").value && res.bpm && res.bpm >= 40 && res.bpm <= 220) $("meta-bpm").value = res.bpm;
    if (!$("meta-key").value && res.keyscale) $("meta-key").value = res.keyscale;
    if (!$("meta-timesig").value && res.timesignature) $("meta-timesig").value = String(res.timesignature);
    updateActiveParamsBar();
    showToast("AI가 프롬프트와 메타데이터를 다듬었습니다!", "success");
  } catch (err) {
    showToast(`프롬프트 확장 실패: ${err.message}`, "error");
  }
}

async function handleAnalyzeSource() {
  if (!state.srcAudio) return;
  try {
    const { job_id } = await apiFetch("/api/ai/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ audio_ref: state.srcAudio.ref }),
    });
    const res = await pollJob(job_id);
    if (res.caption) $("caption-input").value = res.caption;
    if (res.lyrics) $("lyrics-input").value = res.lyrics;
    if (res.bpm) $("meta-bpm").value = res.bpm;
    if (res.keyscale) $("meta-key").value = res.keyscale;
    if (res.language) $("meta-lang").value = res.language;
    showToast("오디오 분석 완료! 추출된 스타일/BPM/키가 입력창에 채워졌습니다.", "success");
  } catch (err) {
    showToast(`오디오 분석 실패: ${err.message}`, "error");
  }
}

async function handleGenerate(skipSimpleCheck = false) {
  if (state.mode === "vox") return voxDraft();
  if (flash.engine === "flash" && (state.mode === "simple" || state.mode === "custom")) return flashGenerate();

  // In simple mode, always run fresh inspiration from current simple-query so stale custom fields never interfere
  if (!skipSimpleCheck && state.mode === "simple") {
    if (!$("simple-query").value.trim()) {
      showToast("간편 작곡 설명을 입력해주세요.", "error");
      return;
    }
    await handleInspire(true);
    return;
  }

  const taskType = state.mode === "cover" ? "cover" : state.mode === "repaint" ? "repaint" : "text2music";
  const caption = $("caption-input").value.trim();
  const instrumental = $("instrumental-toggle").checked;
  const lyrics = instrumental ? "[Instrumental]" : $("lyrics-input").value.trim();

  if (taskType === "text2music" && !caption && !lyrics) {
    showToast("스타일 프롬프트 또는 가사를 입력해주세요.", "error");
    return;
  }
  if ((taskType === "cover" || taskType === "repaint") && !state.srcAudio) {
    showToast("커버/재작곡할 소스 오디오를 먼저 선택해주세요.", "error");
    return;
  }

  const payload = {
    title: $("track-title").value.trim(),
    task_type: taskType,
    caption,
    lyrics,
    instrumental,
    vocal_language: instrumental ? "unknown" : $("meta-lang").value,
    bpm: $("meta-bpm").value ? parseInt($("meta-bpm").value, 10) : null,
    keyscale: $("meta-key").value,
    timesignature: $("meta-timesig").value,
    duration: $("meta-duration").value ? parseFloat($("meta-duration").value) : null,
    batch_size: parseInt($("meta-batch").value, 10) || 1,
    inference_steps: parseInt($("adv-steps").value, 10) || 8,
    guidance_scale: parseFloat($("adv-cfg").value) || 7.0,
    seed: parseInt($("adv-seed").value, 10) || -1,
    use_random_seed: $("adv-random-seed").checked,
    shift: parseFloat($("adv-shift")?.value) || 3.0,
    infer_method: $("adv-method").value,
    thinking: $("adv-thinking").checked,
    lm_temperature: parseFloat($("adv-lm-temp").value) || 0.85,
    audio_format: $("adv-format").value,
    fade_in_duration: parseFloat($("adv-fade-in").value) || 0,
    fade_out_duration: parseFloat($("adv-fade-out").value) || 0,
    src_audio: (taskType === "cover" || taskType === "repaint") && state.srcAudio ? state.srcAudio.ref : null,
    audio_cover_strength: Number.isFinite(parseFloat($("cover-strength").value))
      ? parseFloat($("cover-strength").value)
      : 0.5,
    cover_noise_strength: Number.isFinite(parseFloat($("cover-noise").value))
      ? parseFloat($("cover-noise").value)
      : 0.2,
    repainting_start: taskType === "repaint" ? (parseFloat($("repaint-start").value) || 0.0) : 0.0,
    repainting_end: taskType === "repaint" ? parseFloat($("repaint-end").value) : -1.0,
    repaint_mode: $("repaint-mode").value,
    repaint_wav_crossfade_sec: taskType === "repaint" ? (parseFloat($("repaint-xfade").value) || 0.0) : 0.0,
  };

  try {
    const { job_id } = await apiFetch("/api/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const res = await pollJob(job_id);
    await loadTracks();
    const newTracks = res.tracks || [];
    if (newTracks.length > 0) {
      selectTrack(newTracks[0], true);
      showToast(`🎵 ${newTracks.length}곡 생성 완료! (${res.elapsed}초)`, "success");
    }
  } catch (err) {
    showToast(`생성 실패: ${err.message}`, "error");
  }
}

// ----------------------------- Track Library & Stage -----------------------------

async function loadTracks() {
  const params = new URLSearchParams();
  if (state.searchQuery) params.set("search", state.searchQuery);
  if (state.favOnly) params.set("favorite", "true");
  const data = await apiFetch(`/api/tracks?${params.toString()}`);
  state.tracks = data.tracks || [];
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

    const bpmTxt = track.metas?.bpm ? `${track.metas.bpm} BPM` : "";
    const keyTxt = track.metas?.keyscale || "";
    const durTxt = track.duration ? fmtTime(track.duration) : "";
    const metaParts = [track.task_type, durTxt, bpmTxt, keyTxt].filter(Boolean).join(" · ");

    card.innerHTML = `
      <div class="track-thumb" style="background: ${hashGradient(track.id + track.title)}">♪</div>
      <div class="track-info">
        <div class="track-title-row">
          <strong>${escapeHtml(track.title)}</strong>${track.readonly ? '<span class="track-origin">기존 곡</span>' : ""}${track.score ? '<span class="track-origin">악보 있음</span>' : ""}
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

async function selectTrack(track, autoPlay = false) {
  state.activeTrack = track;
  renderTrackList();

  $("stage-title").textContent = track.title;
  $("stage-caption").textContent = track.caption || "스타일 설명 없음";
  $("stage-cover").style.background = hashGradient(track.id + track.title);
  $("stage-lyrics-text").textContent = track.lyrics?.trim() || "(가사 없음 / 연주곡)";

  const badges = [];
  if (track.task_type) badges.push(track.task_type);
  if (track.duration) badges.push(fmtTime(track.duration));
  if (track.metas?.bpm) badges.push(`${track.metas.bpm} BPM`);
  if (track.metas?.keyscale) badges.push(track.metas.keyscale);
  if (track.seed !== null && track.seed !== undefined) badges.push(`Seed ${track.seed}`);
  $("stage-badges").innerHTML = badges.map((b) => `<span class="badge">${escapeHtml(b)}</span>`).join("");

  $("btn-stage-reuse").disabled = false;
  $("btn-stage-cover").disabled = false;
  $("btn-stage-repaint").disabled = false;
  $("btn-stage-vox").disabled = false;
  vox.playing = "";
  const dl = $("btn-stage-download");
  dl.href = track.audio_url;
  dl.download = `${track.title.replace(/[\\/:*?"<>|]/g, "_")}.${(track.rel_path || "flac").split(".").pop()}`;
  dl.classList.remove("disabled");

  audioEl.src = track.audio_url;
  audioEl.load();
  $("waveform-empty").classList.add("hidden");
  state.mainPeaks = null;
  drawMainWaveform();

  const decoded = await extractPeaks(track.audio_url, 200);
  if (state.activeTrack?.id === track.id) {
    state.mainPeaks = decoded.peaks;
    drawMainWaveform();
  }

  if (autoPlay) {
    audioEl.play().catch(() => {});
  }
}

function applyTrackParams(track) {
  const p = track.params || {};
  resetCustomFields(true);
  $("track-title").value = track.title;
  $("caption-input").value = track.caption || p.caption || "";
  $("instrumental-toggle").checked = Boolean(p.instrumental);
  $("lyrics-input").value = p.instrumental ? "" : (track.lyrics || p.lyrics || "");
  if (track.metas?.bpm || p.bpm) $("meta-bpm").value = track.metas?.bpm || p.bpm;
  if (track.metas?.keyscale || p.keyscale) $("meta-key").value = track.metas?.keyscale || p.keyscale;
  if (track.duration || p.duration) $("meta-duration").value = Math.round(track.duration || p.duration);
  if (track.seed !== null && track.seed !== undefined) {
    $("adv-seed").value = track.seed;
  }
  syncInstrumentalUI();
  setMode("custom");
  showToast("트랙의 프롬프트와 설정을 콘솔로 불러왔습니다.", "info");
}

async function sendTrackToAudioMode(track, targetMode) {
  setMode(targetMode);
  await setSourceAudio({
    ref: track.id,
    name: track.title,
    url: track.audio_url,
    duration: track.duration,
  });
  $("caption-input").value = track.caption || "";
  $("lyrics-input").value = track.lyrics || "";
  showToast(`"${track.title}"을(를) ${targetMode === "cover" ? "커버/리믹스" : "구간 재작곡"} 소스로 불러왔습니다.`, "success");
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
  try {
    await apiFetch(`/api/tracks/${track.id}`, { method: "DELETE" });
    if (state.activeTrack?.id === track.id) {
      audioEl.pause();
      state.activeTrack = null;
      state.mainPeaks = null;
      $("waveform-empty").classList.remove("hidden");
      drawMainWaveform();
    }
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
  $("style-chips").addEventListener("click", (e) => {
    const chip = e.target.closest(".chip");
    if (!chip) return;
    const tag = chip.dataset.tag;
    const input = $("caption-input");
    const cur = input.value.trim();
    if (cur.toLowerCase().includes(tag.toLowerCase())) return;
    input.value = cur ? `${cur}, ${tag}` : tag;
  });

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

  // Sliders
  $("cover-strength").addEventListener("input", (e) => {
    $("cover-strength-val").textContent = parseFloat(e.target.value).toFixed(2);
  });
  $("cover-noise").addEventListener("input", (e) => {
    $("cover-noise-val").textContent = parseFloat(e.target.value).toFixed(2);
  });

  // Dropzone
  const dz = $("src-dropzone");
  const fileInput = $("src-file-input");
  dz.addEventListener("click", () => fileInput.click());
  dz.addEventListener("dragover", (e) => {
    e.preventDefault();
    dz.classList.add("dragover");
  });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("dragover");
    if (e.dataTransfer.files?.[0]) uploadSourceFile(e.dataTransfer.files[0]);
  });
  fileInput.addEventListener("change", () => {
    if (fileInput.files?.[0]) uploadSourceFile(fileInput.files[0]);
  });
  $("btn-clear-src").addEventListener("click", clearSourceAudio);
  $("btn-analyze-src").addEventListener("click", handleAnalyzeSource);

  // Repaint canvas drag selection
  const rc = $("repaint-canvas");
  const clientXToSec = (clientX) => {
    const rect = rc.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    return ratio * (state.srcAudio?.duration || 0);
  };
  rc.addEventListener("mousedown", (e) => {
    if (!state.srcAudio?.duration) return;
    const s = clientXToSec(e.clientX);
    state.repaintDrag = { anchor: s };
    $("repaint-start").value = s.toFixed(1);
    $("repaint-end").value = Math.min(state.srcAudio.duration, s + 2).toFixed(1);
    drawRepaintWaveform();
  });
  window.addEventListener("mousemove", (e) => {
    if (!state.repaintDrag || !state.srcAudio?.duration) return;
    const cur = clientXToSec(e.clientX);
    const a = Math.min(state.repaintDrag.anchor, cur);
    const b = Math.max(state.repaintDrag.anchor, cur);
    $("repaint-start").value = a.toFixed(1);
    $("repaint-end").value = Math.max(a + 0.5, b).toFixed(1);
    drawRepaintWaveform();
  });
  window.addEventListener("mouseup", () => {
    state.repaintDrag = null;
  });
  $("repaint-start").addEventListener("input", drawRepaintWaveform);
  $("repaint-end").addEventListener("input", drawRepaintWaveform);

  // Main Actions
  $("btn-inspire-only").addEventListener("click", () => handleInspire(false));
  $("btn-format-ai").addEventListener("click", handleFormatPrompt);
  $("btn-generate").addEventListener("click", () => handleGenerate(false));
  $("btn-reset-custom").addEventListener("click", () => resetCustomFields(false));
  $("instrumental-toggle").addEventListener("change", syncInstrumentalUI);

  // Live summary bar updates
  ["simple-duration", "simple-bpm", "simple-lang", "simple-instrumental", "meta-duration", "meta-bpm", "meta-key", "meta-lang"].forEach((id) => {
    $(id)?.addEventListener("input", updateActiveParamsBar);
    $(id)?.addEventListener("change", updateActiveParamsBar);
  });

  // Stage quick actions
  $("btn-stage-reuse").addEventListener("click", () => state.activeTrack && applyTrackParams(state.activeTrack));
  $("btn-stage-cover").addEventListener("click", () => state.activeTrack && sendTrackToAudioMode(state.activeTrack, "cover"));
  $("btn-stage-repaint").addEventListener("click", () => state.activeTrack && sendTrackToAudioMode(state.activeTrack, "repaint"));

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

  // Engine Modal
  $("btn-open-engine-modal").addEventListener("click", () => {
    refreshStatus();
    $("engine-modal").classList.remove("hidden");
  });
  $("btn-close-engine-modal").addEventListener("click", () => $("engine-modal").classList.add("hidden"));
  $("engine-modal").addEventListener("click", (e) => {
    if (e.target === $("engine-modal")) $("engine-modal").classList.add("hidden");
  });

  $("btn-init-engine").addEventListener("click", async () => {
    $("engine-modal").classList.add("hidden");
    try {
      const ditModel = $("cfg-dit-model").value;
      const isTurbo = ditModel.includes("turbo");
      $("adv-steps").value = isTurbo ? "8" : "32";

      const { job_id } = await apiFetch("/api/engine/init", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dit_model: ditModel,
          lm_model: $("cfg-lm-model").value,
          init_lm: $("cfg-init-lm").checked,
          lm_backend: $("cfg-lm-backend").value,
          offload_to_cpu: $("cfg-offload-cpu").checked,
          offload_dit_to_cpu: $("cfg-offload-dit").checked,
        }),
      });
      await pollJob(job_id);
      showToast("ACE-Step 1.5 엔진이 준비되었습니다!", "success");
    } catch (err) {
      showToast(`엔진 초기화 실패: ${err.message}`, "error", 6000);
    }
  });

  $("btn-unload-engine").addEventListener("click", async () => {
    try {
      await apiFetch("/api/engine/unload", { method: "POST" });
      await refreshStatus();
      $("engine-modal").classList.add("hidden");
      showToast("VRAM이 해제되었습니다.");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  window.addEventListener("resize", () => {
    drawMainWaveform();
    drawRepaintWaveform();
  });
}

// ----------------------------- Boot -----------------------------

async function initApp() {
  bindEvents();
  setMode("simple");
  await Promise.all([refreshStatus(), loadTracks()]);
  setInterval(refreshStatus, 8000);
}

window.addEventListener("DOMContentLoaded", initApp); // vox.js까지 읽은 뒤에 시작한다
