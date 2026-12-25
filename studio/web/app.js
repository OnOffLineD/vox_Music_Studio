/* AI Music Studio: 무대(지금 듣는 곡), 내 곡, 새로 만들기의 칸, 적던 것 남기기.
   하고 있는 작업은 jobs.js, 생성은 flash.js, 만드는 중 듣기는 live.js, 스템은 stems.js, 단어장은 words.js, 보컬 초안은 vox.js가 맡는다.
   여기서는 모양을 모른다. 무대가 바뀌면 창에 "stage", 소리의 모양을 읽으면 "wave" 소식을 보내고, 판 그림은 record.js가 그 소식을 듣고 그린다 */

const state = {
  mode: "list", // list | make | vox
  tracks: [],
  activeTrack: null,
  favOnly: false,
  searchQuery: "",
};

/** 무대에 올린 것. 내 곡이거나 보컬 작업대에서 트는 소리다. wave는 소리의 모양, beat는 저음이 튀는 자리 */
const stage = { id: "", title: "", facts: [], tone: 0, label: [], wave: null, beat: null, cut: null, hold: null };
const WAVE = 480; // 곡 하나의 모양을 나누는 칸 수
const TONES = 6; // 곡마다 붙는 색 번호의 수. 어떤 색인지는 styles.css가 정한다

const $ = (id) => document.getElementById(id);
const audioEl = $("audio-el");
const tell = (name) => window.dispatchEvent(new Event(name));
const ico = (name) => `<svg class="ico" aria-hidden="true"><use href="#i-${name}"/></svg>`;

// ----------------------------- 자주 쓰는 것 -----------------------------

/** 앱 창(app/src/main.rs)도 부른다 */
function showToast(message, type = "info", durationMs = 3600) {
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  el.addEventListener("click", () => el.remove());
  $("toast-container").appendChild(el);
  setTimeout(() => el.remove(), durationMs);
}

function fmtTime(sec) {
  if (!Number.isFinite(sec) || sec < 0) return "0:00";
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, options);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw Object.assign(new Error(data.detail || data.error || `HTTP ${res.status}`), { status: res.status });
  }
  return data;
}

/** '인트로 #2'의 묶음 이름은 '인트로'. 같은 묶음은 같은 색을 쓴다 */
const baseOf = (title) => String(title || "").replace(/\s*#\d+$/, "").trim();
const toneOf = (title) => [...baseOf(title).toLowerCase()].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7) % TONES;

// ----------------------------- 소리의 모양 -----------------------------

/** 칸마다의 크기(wave)와 1초에 50번 잰 저음(beat). 재생은 건드리지 않고 파일을 따로 읽어 잰다 */
async function soundShape(url) {
  try {
    const raw = await (await fetch(url)).arrayBuffer();
    const x = (await new OfflineAudioContext(1, 1, 22050).decodeAudioData(raw)).getChannelData(0);
    const loud = (a, b) => {
      let sum = 0, n = 0;
      for (let i = Math.floor(a); i < b; i += 3, n++) sum += x[i] * x[i];
      return Math.sqrt(sum / Math.max(1, n));
    };
    const cell = x.length / WAVE;
    const wave = Float32Array.from({ length: WAVE }, (_, i) => loud(i * cell, Math.min(x.length, (i + 1) * cell)));
    const top = Math.max(...wave) || 1;
    const beat = new Float32Array(Math.ceil(x.length / 441));
    let low = 0, was = 0;
    for (let k = 0; k < beat.length; k++) {
      let sum = 0;
      for (let i = k * 441, end = Math.min(x.length, i + 441); i < end; i++) {
        low += (x[i] - low) * 0.035;                       // 약 120Hz 아래만 남긴다
        sum += low * low;
      }
      const now = Math.sqrt(sum / 441) / top;
      beat[k] = Math.max(0, Math.min(1, (now - was) * 6)); // 앞보다 커진 만큼
      was += (now - was) * 0.35;
    }
    return { wave: wave.map((v) => Math.pow(v / top, 0.8)), beat };
  } catch (err) {
    console.warn("소리의 모양을 읽지 못함:", err);
    return null;
  }
}

/** 지금 튼 파일의 모양을 읽어 알린다. 읽는 동안 다른 것을 틀었으면 버린다 */
async function stageWave(url) {
  const src = audioEl.src;
  const shape = await soundShape(url);
  if (!shape || audioEl.src !== src) return;
  Object.assign(stage, shape);
  tell("wave");
}

// ----------------------------- 무대 -----------------------------

/** 무대에 올릴 만드는 중인 곡. 다른 곡을 고르거나 틀면(aside) 비켜 준다. hold는 다 만들어 목록에 넣는 동안의 작업 */
const stageCut = () => stage.hold ||
  (state.mode !== "vox" && audioEl.paused && $("title-form").classList.contains("hidden") && [...jobs].find((j) => j.kind === "generate" && !j.aside)) || null;

/** 무대를 바꾼다. keep은 방금 만든 곡처럼 판을 갈지 않고 그대로 이어 보일 때 */
function stagePut(next, keep = false) {
  Object.assign(stage, { id: "", title: "", facts: [], label: [], wave: null, beat: null, keep }, next);
  stage.tone = next.tone ?? toneOf(stage.title);
  titleEdit(false);
  stageDraw(true);
}

/** 제목, 사실 줄, 단추를 지금 상태대로 */
function stageDraw(changed = false) {
  const cut = stageCut();
  const track = state.activeTrack;
  const nth = track ? kinOf(track) : null;
  const goal = cut?.goal;
  $("stage-title").textContent = $("stage-title").title = cut ? cut.name || "새 곡" : stage.title || "곡을 고르거나 새로 만들어 보세요";
  $("stage-facts").textContent = (cut
    ? ["만드는 중", goal?.duration && `약 ${fmtTime(goal.duration)}`, goal?.bpm && `${goal.bpm} BPM`, goal?.keyscale]
    : [nth?.of > 1 && `${nth.of}곡 중 ${nth.at}번째`, ...stage.facts]).filter(Boolean).join(" · ");
  $("btn-title").classList.toggle("hidden", Boolean(cut) || !track || Boolean(track.readonly));
  document.documentElement.dataset.tone = cut ? toneOf(cut.name) : stage.tone;
  document.body.classList.toggle("cutting", Boolean(cut));
  document.body.classList.toggle("playing", cut ? live.on : !audioEl.paused);
  document.querySelectorAll(".acts > :not(.level), #stage-stems, #btn-fav").forEach((el) => (el.inert = Boolean(cut))); // 만드는 곡이 아니라 고른 곡에 하는 일이다
  $("btn-play").disabled = cut ? !live.rows.length : !audioEl.getAttribute("src") && !voxReady();
  $("btn-play").setAttribute("aria-label", document.body.classList.contains("playing") ? "멈춤" : "재생");
  if (changed || stage.cut !== cut) {
    stage.cut = cut;
    tell("stage");
  }
  timeDraw();
}

let seeking = false;
function timeDraw() {
  const cut = stage.cut;
  const now = cut ? cut.made : audioEl.currentTime || 0;
  const all = (cut ? cut.goal?.duration : audioEl.duration) || 0;
  $("time-current").textContent = fmtTime(now);
  $("time-total").textContent = fmtTime(all);
  $("seek").disabled = Boolean(cut) || !all;
  if (!seeking) $("seek").value = all ? Math.min(1, now / all) : 0;
  $("seek").style.setProperty("--p", $("seek").value);
  $("seek").setAttribute("aria-valuetext", `${fmtTime(all)} 중 ${fmtTime(now)}`);
}

/** 0(처음)에서 1(끝) 사이로 옮긴다 */
function seekTo(p) {
  if (stage.cut || !audioEl.duration) return;
  audioEl.currentTime = Math.max(0, Math.min(1, p)) * audioEl.duration;
  timeDraw();
  tell("seek");
}

/** 듣던 파일을 놓아준다. Windows는 재생 중인 파일을 바꾸거나 지우지 못한다 */
function audioRelease() {
  audioEl.pause();
  audioEl.removeAttribute("src");
  audioEl.load();
  stage.wave = stage.beat = null;
  stageDraw(true);
}

/** 곡에 하는 일의 단추를 고른 곡에 맞춘다 */
function stageActs(track) {
  ["btn-stage-reuse", "btn-stage-vox"].forEach((id) => ($(id).disabled = !track));
  $("btn-stage-retake").disabled = !track?.flash_id;
  $("btn-fav").disabled = $("btn-delete").disabled = !track || Boolean(track.readonly); // 이전 곡은 읽기만 한다
  $("btn-fav").setAttribute("aria-pressed", Boolean(track?.favorite));
  const dl = $("btn-stage-download");
  dl.classList.toggle("disabled", !track);
  if (!track) return dl.removeAttribute("href");
  dl.href = track.audio_url;
  dl.download = `${track.title.replace(/[\\/:*?"<>|]/g, "_")}.${(track.rel_path || "flac").split(".").pop()}`;
}

/** 곡 정보 단추를 누르면 나오는 글 */
function stageInfo(caption, lyrics, plan) {
  $("stage-caption").textContent = caption;
  $("stage-lyrics-text").textContent = lyrics?.trim() || "가사 없음";
  $("stage-plan").classList.toggle("hidden", !plan);
  $("stage-plan").innerHTML = plan ? `<strong>Flash의 계획</strong>${planTags(plan)}<p class="hint" lang="en">${escapeHtml(plan.caption)}</p>` : "";
}

/** 고른 곡이 없는 처음 상태로 */
function stageClear() {
  state.activeTrack = null;
  stageActs(null);
  stageInfo("고른 곡이 없습니다.", "");
  stemsLoad(null);
  stagePut({});
  audioRelease();
}

const trackFacts = (t) => [t.duration && fmtTime(t.duration), t.metas?.bpm && bpmLabel(t.metas), t.metas?.keyscale].filter(Boolean);

function trackStage(track, keep) {
  stagePut({
    id: track.id, title: track.title, facts: [...trackFacts(track), track.score && "악보 있음", track.readonly && "이전 곡"],
    label: [track.metas?.bpm ? `${Math.round(track.metas.bpm)} BPM` : "", track.metas?.keyscale || ""],
  }, keep);
}

/** play: 바로 튼다. from: 만드는 중에 듣던 자리(초). made: 방금 만든 곡 */
function selectTrack(track, { play = false, from = 0, made = false } = {}) {
  jobs.forEach((j) => (j.aside = true));
  state.activeTrack = track;
  vox.playing = "";
  stemsLoad(track);
  const seed = track.seed ?? null;
  stageInfo([track.caption || "설명 없음", seed !== null && `시드 ${seed}`].filter(Boolean).join("\n"), track.lyrics, track.metas?.plan);
  stageActs(track);
  audioEl.src = track.audio_url;
  audioEl.load();
  audioEl.addEventListener("loadedmetadata", () => {
    if (audioEl.src !== new URL(track.audio_url, location).href) return;
    audioEl.playbackRate = parseFloat($("playback-rate").value) || 1; // 새 파일을 열면 1배로 돌아간다
    if (from) audioEl.currentTime = from;
  }, { once: true });
  if (play || from) audioEl.play().catch(() => {});
  trackStage(track, made);
  listDraw();
  stageWave(track.audio_url);
}

/** 내 곡에서 앞이나 뒤의 곡으로. 듣던 중이면 이어서 튼다 */
function hop(step) {
  const list = trackGroups().flatMap((g) => g.list);
  if (!list.length) return;
  const at = list.findIndex((t) => t.id === state.activeTrack?.id);
  selectTrack(list[at < 0 ? 0 : (at + step + list.length) % list.length], { play: !audioEl.paused });
}

function titleEdit(on) {
  $("title-row").classList.toggle("hidden", on);
  $("title-form").classList.toggle("hidden", !on);
  if (!on) return;
  $("title-input").value = state.activeTrack.title;
  $("title-input").select();
}

async function titleSave() {
  const track = state.activeTrack;
  const title = $("title-input").value.trim();
  if (!title) return showToast("제목을 적어 주세요.", "error");
  if (title === track.title) return titleEdit(false);
  try {
    track.title = (await trackPatch(track, { title })).track.title;
    if (state.activeTrack === track) {
      Object.assign(stage, { title: track.title, tone: toneOf(track.title) });
      titleEdit(false);
      stageDraw(true);
      stageActs(track);
      stemsShow(); // 받는 파일 이름에도 제목이 들어간다
    }
    await loadTracks();
  } catch (err) {
    showToast(err.message, "error");
  }
}

// ----------------------------- 내 곡 -----------------------------

let asking = 0;
async function loadTracks() {
  const turn = ++asking;
  const params = new URLSearchParams();
  if (state.searchQuery) params.set("search", state.searchQuery);
  if (state.favOnly) params.set("favorite", "true");
  const data = await apiFetch(`/api/tracks?${params.toString()}`);
  if (turn !== asking) return; // 빨리 적으면 먼저 부른 답이 늦게 올 수 있다
  state.tracks = data.tracks || [];
  if (data.notice && data.notice !== state.notice) {   // 깨진 목록을 되돌렸을 때
    state.notice = data.notice;
    showToast(data.notice, "error", 20000);
  }
  listDraw();
  stageDraw();
}

/** 이름이 같은 곡을 한 묶음으로. '인트로 #1'부터 '#4'까지는 재킷 하나에 번호 넷이다 */
function trackGroups() {
  const groups = new Map();
  state.tracks.forEach((t) => {
    const key = baseOf(t.title).toLowerCase();
    groups.set(key, [t, ...(groups.get(key) || [])]);      // 목록은 새 곡부터라 뒤집으면 만든 순서가 된다
  });
  return [...groups].map(([key, list]) => {
    const own = list.map((t) => t.title.match(/#(\d+)$/)?.[1]);
    const clear = own.every(Boolean) && new Set(own).size === own.length; // 제목의 번호가 겹치지 않으면 그대로 쓴다
    if (clear) list.sort((a, b) => a.title.match(/#(\d+)$/)[1] - b.title.match(/#(\d+)$/)[1]);
    return { key, list, nums: list.map((t, i) => (clear ? t.title.match(/#(\d+)$/)[1] : String(i + 1))) };
  });
}

function kinOf(track) {
  const list = trackGroups().find((g) => g.list.some((t) => t.id === track.id))?.list || [];
  return { of: list.length, at: list.findIndex((t) => t.id === track.id) + 1 };
}

/** 재킷을 그린다. 있던 것은 두고 바뀐 곳만 고쳐야 움직임이 이어진다 */
function listDraw() {
  const box = $("track-list");
  const groups = trackGroups();
  $("btn-prev").disabled = $("btn-next").disabled = !groups.length;
  const old = new Map([...box.children].filter((el) => el.dataset.key !== undefined).map((el) => [el.dataset.key, el]));
  const was = old.size && state.mode === "list" && !matchMedia("(prefers-reduced-motion: reduce)").matches ? new Map([...old].map(([k, el]) => [k, el.getBoundingClientRect()])) : null;
  const ease = { duration: 420, easing: "cubic-bezier(.2,.8,.2,1)" };
  const fresh = [];
  if (!groups.length) {
    box.innerHTML = `<p class="empty-state">${state.searchQuery || state.favOnly ? "조건에 맞는 곡이 없습니다." : "아직 만든 곡이 없습니다. '새로 만들기'에서 첫 곡을 만들어 보세요."}</p>`;
    return;
  }
  box.querySelector(".empty-state")?.remove();
  groups.forEach((g, i) => {
    const on = g.list.find((t) => t.id === state.activeTrack?.id);
    const now = on || g.list[g.list.length - 1];
    let el = old.get(g.key);
    old.delete(g.key);
    if (!el) {
      el = document.createElement("div");
      el.className = "song";
      el.innerHTML = '<button type="button" class="jacket"><span class="sleeve"><span class="name"></span><em></em></span><small></small></button><div class="nums"></div>';
      el.dataset.key = g.key;
      fresh.push(el);
    }
    const put = (q, text) => { const x = el.querySelector(q); if (x.textContent !== text) x.textContent = text; };
    el.classList.toggle("on", Boolean(on));
    el.dataset.tone = toneOf(now.title);
    el.querySelector(".jacket").dataset.id = now.id;
    el.querySelector(".jacket").title = now.caption || now.title;
    put(".name", baseOf(now.title));
    put("em", g.list.length > 1 ? `${g.list.length}곡` : "");
    put("small", [g.list.some((t) => t.favorite) && "★", ...trackFacts(now).slice(0, 2), now.readonly && "이전 곡"].filter(Boolean).join(" · "));
    const nums = on && g.list.length > 1 ? g.list : [];
    const kids = el.querySelector(".nums");
    const held = kids.contains(document.activeElement) ? document.activeElement.dataset.id : "";
    kids.innerHTML = nums.map((t, n) => `<button type="button" data-id="${t.id}" class="${t === on ? "on" : ""}" aria-pressed="${t === on}" title="${escapeHtml([t.title, ...trackFacts(t)].join(" · "))}">${g.nums[n]}${t.favorite ? "<sup>★</sup>" : ""}</button>`).join("");
    if (held) kids.querySelector(`[data-id="${held}"]`)?.focus();
    if (box.children[i] !== el) box.insertBefore(el, box.children[i] || null);
  });
  old.forEach((el) => el.remove());
  if (!was) return;
  fresh.forEach((el) => el.animate([{ opacity: 0, transform: "translateY(-10px)" }, { opacity: 1, transform: "none" }], ease));
  [...box.children].forEach((el) => {
    const a = was.get(el.dataset.key);
    const b = a && el.getBoundingClientRect();
    if (a && (Math.abs(a.top - b.top) > 1 || Math.abs(a.left - b.left) > 1)) el.animate([{ transform: `translate(${a.left - b.left}px,${a.top - b.top}px)` }, { transform: "none" }], ease);
  });
}

const trackPatch = (track, body) =>
  apiFetch(`/api/tracks/${track.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

async function toggleFavorite(track) {
  try {
    track.favorite = (await trackPatch(track, { favorite: !track.favorite })).track.favorite;
    if (state.activeTrack === track) stageActs(track);
    await loadTracks();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function deleteTrack(track) {
  if (!confirm(`'${track.title}'을(를) 지울까요?\n소리 파일도 함께 지워집니다.`)) return;
  if (state.activeTrack?.id === track.id) stageClear();
  try {
    await apiFetch(`/api/tracks/${track.id}`, { method: "DELETE" });
    await loadTracks();
    showToast("곡을 지웠습니다.");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/** 악보의 빠르기가 계획과 다르면 함께 보여 준다 */
function bpmLabel(m) {
  const other = m.score_bpm && Math.abs(m.score_bpm / m.bpm - 1) > 0.03;
  return `${m.bpm} BPM${other ? ` (악보 ${Math.round(m.score_bpm)})` : ""}`;
}

// ----------------------------- 새로 만들기의 칸 -----------------------------

/** 가사와 세부 설정을 펴고 접는다. 접어 둔 설정도 정해 두었으면 단추에 적는다 */
function formSync() {
  const sung = $("sung").checked;
  document.querySelector(".fold-sung").classList.toggle("open", sung);
  document.querySelector(".fold-more").classList.toggle("open", $("more").checked);
  const set = [
    $("meta-duration").value && `${$("meta-duration").value}초`, $("meta-bpm").value && `${$("meta-bpm").value} BPM`, $("meta-key").value, $("meta-timesig").value && `${$("meta-timesig").value}박자`,
    $("meta-batch").value !== "1" && `${$("meta-batch").value}곡`, !$("adv-random-seed").checked && "시드 고정",
  ].filter(Boolean);
  $("more-text").textContent = set.length ? `세부 설정: ${set.join(", ")}` : "세부 설정";
  $("adv-seed").disabled = $("adv-random-seed").checked;
  const have = words();
  document.querySelectorAll(".chip[data-tag]").forEach((b) => {
    const on = have.includes(b.dataset.tag.toLowerCase());
    b.classList.toggle("on", on);
    b.setAttribute("aria-pressed", on);
  });
}

const words = () => $("caption-input").value.toLowerCase().split(/[,\n]+/).map((w) => w.trim()).filter(Boolean);

function resetCustomFields(silent = false) {
  ["track-title", "caption-input", "lyrics-input", "meta-bpm", "meta-key", "meta-timesig", "meta-duration"].forEach((id) => ($(id).value = ""));
  $("adv-seed").value = "-1";
  $("adv-random-seed").checked = true;
  formSync();
  said("caption-input");
  planShow();
  if (!silent) showToast("적은 것과 설정을 모두 비웠습니다.", "info");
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
  $("sung").checked = !p.instrumental;
  $("lyrics-input").value = p.instrumental ? "" : (p.lyrics || track.lyrics || "");
  $("meta-bpm").value = (same ? p.bpm : m.bpm || p.bpm) || "";
  $("meta-duration").value = same && p.duration ? p.duration : "";
  pickOption("meta-key", same ? p.keyscale : m.keyscale || p.keyscale);
  pickOption("meta-timesig", same ? p.timesignature : m.timesignature || p.timesignature);
  if (!p.instrumental) pickOption("meta-lang", p.vocal_language);
  const fixed = same && track.seed !== null && track.seed !== undefined;
  $("adv-random-seed").checked = !fixed;
  $("adv-seed").value = fixed ? track.seed : "-1";
  $("more").checked = true;
  formSync();
  setMode("make");
  flash.plans = [];
  if (same && p.plan) planSet([{ tags: [], missing: [], ...m.plan, ...p.plan }], true);
  else planShow();
  said("caption-input");
  const raw = same && !p.sent && /[가-힣]/.test(p.caption || "");   // 한국어를 그대로 보내던 때의 곡
  showToast(!same ? "설명과 설정을 불러왔습니다. 이전 엔진의 곡이라 같은 소리가 나오지는 않습니다."
    : raw ? "설정을 불러왔습니다. 이제 한국어 설명은 영어로 바꿔 보내므로 같은 곡이 나오지는 않습니다."
    : p.plan ? "설정과 고른 계획을 불러왔습니다. 계획을 닫으면 새로 뽑습니다."
    : "설정과 시드를 불러왔습니다. 새로 뽑으려면 '시드'에서 랜덤을 켜세요.", "info", 6000);
}

// ----------------------------- 할 일 바꾸기 -----------------------------

function setMode(mode) {
  state.mode = mode;
  document.body.dataset.mode = mode;
  document.querySelectorAll(".mode-tab").forEach((b) => {
    b.classList.toggle("on", b.dataset.mode === mode);
    b.setAttribute("aria-pressed", b.dataset.mode === mode);
  });
  voxEnter(mode === "vox");
  planShow();
  jobsShow();
  stageDraw();
}

// ----------------------------- 적던 것 남기기 -----------------------------

/** 이 브라우저에만 남긴다. 저장 공간을 막아 둔 브라우저에서는 남지 않을 뿐이다 */
function store(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch (err) {
    console.warn(err);
  }
}

function stored(key) {
  try {
    return JSON.parse(localStorage.getItem(key));
  } catch (err) {
    return null;
  }
}

let drafted = {}; // 이 탭이 마지막으로 남겼거나 되살린 내용
const draftFields = () => document.querySelectorAll("#section-make :is(input, textarea, select)");
const draftNow = () => ({
  mode: state.mode,
  vox: vox.p?.name || "",
  ...Object.fromEntries([...draftFields()].map((f) => [f.id, f.type === "checkbox" ? f.checked : f.value])),
});

/** 이 탭에서 고친 칸만 남긴다. 전부 남기면 예전부터 열려 있던 탭이 새 탭에서 적은 것을 덮는다 */
function draftSave() {
  const now = draftNow();
  const changed = Object.entries(now).filter(([k, v]) => v !== drafted[k]);
  if (!changed.length) return;
  drafted = now;
  store("draft", { ...stored("draft"), ...Object.fromEntries(changed) });
}

/** 간편 연주곡과 노래 탭이 따로 있던 화면(2026-12-25 전)에서 적던 것을 지금 칸으로 옮긴다 */
function draftMove(d) {
  if (!("instrumental-toggle" in d)) return d;
  store("draft_before", d); // 두 탭에 다 적어 두었으면 보던 쪽만 옮겨 온다. 나머지는 여기 남는다
  const simple = d.mode === "simple" || (d.mode !== "custom" && !d["caption-input"]);
  const { "instrumental-toggle": inst, "simple-query": query, "simple-title": title, "simple-duration": sec, "simple-bpm": bpm, ...rest } = d;
  const now = { ...rest, mode: d.mode === "vox" ? "vox" : "make", sung: !simple && !inst };
  if (simple) Object.assign(now, { "caption-input": query || "", "track-title": title || "", "meta-duration": sec || "", "meta-bpm": bpm || "", "meta-key": "", "meta-timesig": "", "meta-batch": "1", "adv-random-seed": true });
  store("draft", now);
  return now;
}

/** 적던 설명, 가사, 설정과 보던 탭을 되살린다 */
function draftLoad() {
  const d = draftMove(stored("draft") || {});
  draftFields().forEach((f) => {
    if (!(f.id in d)) return;
    if (f.type === "checkbox") f.checked = d[f.id];
    else if (f.tagName === "SELECT") pickOption(f.id, d[f.id]);
    else f.value = d[f.id];
  });
  formSync();
  said("caption-input");
  setMode(["make", "vox"].includes(d.mode) ? d.mode : "list");
  drafted = draftNow();
  if (d.mode === "vox") voxOpen(d.vox); // 보컬 작업의 가사는 서버에 남아 있다
}

// ----------------------------- 연결 -----------------------------

function bindEvents() {
  document.querySelectorAll(".mode-tab").forEach((btn) => btn.addEventListener("click", () => setMode(btn.dataset.mode)));

  // 낱말 단추: 누르면 설명에 넣고, 다시 누르면 뺀다
  document.querySelectorAll(".chip-palette").forEach((box) => box.addEventListener("click", (e) => {
    const tag = e.target.closest(".chip")?.dataset.tag;
    if (!tag) return;
    const input = $(box.dataset.for);
    const cur = input.value.trim().replace(/,$/, "");
    input.value = words().includes(tag.toLowerCase())
      ? cur.split(/\s*[,\n]+\s*/).filter((w) => w.toLowerCase() !== tag.toLowerCase()).join(", ")
      : cur ? `${cur}, ${tag}` : tag;
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }));

  // 가사의 구조 태그
  document.querySelectorAll(".tag").forEach((btn) => btn.addEventListener("click", () => {
    const ta = $("lyrics-input");
    const at = ta.selectionStart ?? ta.value.length;
    const pre = at > 0 && ta.value[at - 1] !== "\n" ? "\n\n" : "";
    ta.setRangeText(pre + btn.dataset.insert, at, ta.selectionEnd ?? at, "end");
    ta.focus();
    draftSave();
  }));

  // 적는 대로 남기고, 단추로 바꾼 것은 화면을 떠날 때 남긴다
  ["input", "change"].forEach((e) => $("section-make").addEventListener(e, () => {
    formSync();
    draftSave();
  }));
  window.addEventListener("pagehide", draftSave);
  $("sung").addEventListener("change", () => $("sung").checked && $("lyrics-input").focus({ preventScroll: true }));

  $("btn-generate").addEventListener("click", flashGenerate);
  $("btn-reset-custom").addEventListener("click", () => resetCustomFields(false));

  // 고른 곡에 하는 일
  $("btn-stage-retake").addEventListener("click", flashRetake);
  $("btn-stage-reuse").addEventListener("click", () => state.activeTrack && applyTrackParams(state.activeTrack));
  $("btn-fav").addEventListener("click", () => state.activeTrack && toggleFavorite(state.activeTrack));
  $("btn-delete").addEventListener("click", () => state.activeTrack && deleteTrack(state.activeTrack));

  // 제목 고치기: Enter로 저장, Esc로 취소
  $("btn-title").addEventListener("click", () => titleEdit(true));
  $("title-cancel").addEventListener("click", () => titleEdit(false));
  $("title-form").addEventListener("submit", (e) => {
    e.preventDefault();
    titleSave();
  });
  $("title-input").addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !e.isComposing) titleEdit(false);
  });

  // 듣기
  const toggle = () => {
    if (live.on || stage.cut) return liveToggle(); // 만드는 중인 곡이 무대에 있으면 지금까지 나온 곳을 듣는다
    if (!audioEl.getAttribute("src")) return void (voxReady() && voxAgain());
    if (audioEl.paused) audioEl.play().catch(() => {});
    else audioEl.pause();
  };
  $("btn-play").addEventListener("click", toggle);
  $("btn-prev").addEventListener("click", () => (audioEl.currentTime > 3 && !stage.cut ? seekTo(0) : hop(-1)));
  $("btn-next").addEventListener("click", () => hop(1));
  audioEl.addEventListener("play", () => {
    jobs.forEach((j) => (j.aside = true));
    stageDraw();
  });
  audioEl.addEventListener("pause", () => stageDraw());
  audioEl.addEventListener("ended", () => (audioEl.currentTime = 0));
  ["timeupdate", "loadedmetadata", "seeked"].forEach((x) => audioEl.addEventListener(x, timeDraw));
  $("seek").addEventListener("input", (e) => {
    seeking = true;
    seekTo(parseFloat(e.target.value));
  });
  $("seek").addEventListener("change", () => (seeking = false));
  $("btn-loop").addEventListener("click", () => {
    audioEl.loop = !audioEl.loop;
    $("btn-loop").setAttribute("aria-pressed", audioEl.loop);
  });
  $("playback-rate").addEventListener("change", (e) => (audioEl.playbackRate = parseFloat(e.target.value) || 1));
  $("volume-slider").addEventListener("input", (e) => (audioEl.volume = parseFloat(e.target.value)));
  audioEl.volume = parseFloat($("volume-slider").value);

  // 단축키: Space 재생, 좌우 5초, / 찾기. 글을 적는 중이거나 키보드로 단추를 고른 때는 그쪽이 먼저다
  let tabbed = false; // 키보드로 단추를 고르는 중인지. 마우스로 누른 단추에 남은 초점은 스페이스를 가져가지 않는다
  window.addEventListener("pointerdown", () => (tabbed = false), true);
  window.addEventListener("keydown", (e) => {
    if (e.key === "Tab") tabbed = true;
    const at = document.activeElement;
    if (e.ctrlKey || e.metaKey || e.altKey || at?.matches("textarea, select, input:not([type=range], [type=checkbox])") || document.querySelector(".modal-backdrop:not(.hidden)")) return;
    if (e.code === "Space") {
      if (tabbed && at?.matches("button, a, summary, input[type=checkbox]")) return;
      e.preventDefault();
      if (!e.repeat) toggle();
    } else if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && !at?.matches("input")) seekTo((audioEl.currentTime + (e.key === "ArrowLeft" ? -5 : 5)) / audioEl.duration);
    else if (e.key === "/") {
      e.preventDefault();
      setMode("list");
      $("library-search").focus();
    }
  });

  // 내 곡: 재킷이나 번호를 누르면 틀고, 듣던 것을 다시 누르면 멈춘다
  $("track-list").addEventListener("click", (e) => {
    const id = e.target.closest("[data-id]")?.dataset.id;
    if (!id) return;
    const track = state.tracks.find((t) => t.id === id);
    if (state.activeTrack?.id === id && !stage.cut) toggle();
    else if (track) selectTrack(track, { play: true });
  });
  $("library-search").addEventListener("input", (e) => {
    state.searchQuery = e.target.value;
    if (state.mode !== "list") setMode("list");
    loadTracks();
  });
  $("btn-fav-filter").addEventListener("click", () => {
    state.favOnly = !state.favOnly;
    $("btn-fav-filter").setAttribute("aria-pressed", state.favOnly);
    loadTracks();
  });

  // 펼친 쪽지는 바깥을 누르거나 Esc로 닫는다
  const shut = (keep) => document.querySelectorAll("details.pop[open]").forEach((d) => d !== keep && (d.open = false));
  document.addEventListener("pointerdown", (e) => { // 글을 끌어 고르다 바깥에서 놓거나, 쪽지에서 연 단어장을 쓰는 동안에는 닫지 않는다
    if (!e.target.closest?.(".modal-backdrop, .toast-container")) shut(e.target.closest?.("details.pop"));
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    shut();
    document.querySelectorAll(".modal-backdrop").forEach((m) => m.classList.add("hidden"));
  });
}

// ----------------------------- 시작 -----------------------------

async function initApp() {
  bindEvents();
  stageClear();
  draftLoad();
  await loadTracks();
  if (!state.activeTrack && !vox.playing && state.tracks.length) selectTrack(state.tracks[0]); // 가장 새 곡을 올려 두기만 하고 틀지는 않는다
  if (!state.tracks.length && state.mode === "list") setMode("make");
  jobsResume().catch(console.warn);
}

window.addEventListener("DOMContentLoaded", initApp); // record.js까지 읽은 뒤에 시작한다
