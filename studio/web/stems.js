/* 스템 분리: 고른 곡을 목소리와 악기로 나누고, 골라 듣고, 받는다. 섞는 일은 서버(stems.py)가 한다 */

const stems = { id: null, list: [], on: new Set(), tool: {} };

const stemAll = () => stems.on.size === stems.list.length;
const stemUrl = (names, title = "") => `/api/stems/${stems.id}/mix?on=${names.join(",")}${title ? `&dl=${encodeURIComponent(title)}` : ""}`;
const stemOn = () => stems.list.filter((s) => stems.on.has(s.name)).map((s) => s.name);

/** 곡을 고를 때마다 부른다. 나눈 적이 있으면 바로 보여 준다 */
async function stemsLoad(track) {
  Object.assign(stems, { id: track?.id || null, list: [], on: new Set() });
  $("btn-stage-stems").disabled = !track;
  stemsShow();
  if (!track) return;
  try {
    const r = await apiFetch(`/api/stems/${track.id}`);
    if (stems.id !== track.id) return;
    stems.tool = r;
    stems.list = r.stems;
    stems.on = new Set(r.stems.map((s) => s.name));
    stemsShow();
  } catch (err) {
    console.warn(err);
  }
}

function stemsShow() {
  const box = $("stage-stems");
  box.classList.toggle("hidden", !stems.list.length);
  $("btn-stage-stems").classList.toggle("hidden", stems.list.length > 0);
  if (!stems.list.length) return void (box.innerHTML = "");
  const title = state.activeTrack?.title || "곡";
  const label = (names) => stems.list.filter((s) => names.includes(s.name)).map((s) => s.label).join("+");
  const picked = stemOn();
  const allNames = stems.list.map((s) => s.name);
  const hasVocal = allNames.includes("vocals");
  const quick = [["원곡", allNames], ...(hasVocal ? [["목소리 뺀 반주", allNames.filter((n) => n !== "vocals")], ["목소리만", ["vocals"]]] : [])];
  box.innerHTML = `<div class="stem-row"><span class="hint">골라 듣기</span>${quick.map(([t, names]) => `<button type="button" class="chip ${names.join() === picked.join() ? "on" : ""}" data-stems="${names.join()}" aria-pressed="${names.join() === picked.join()}">${t}</button>`).join("")}
    <a class="act" href="${stemUrl(picked, stemAll() ? `${title} (원곡)` : `${title} (${label(picked)})`)}" download>${ico("save")}지금 들리는 대로 받기 (WAV)</a></div>
    <div class="stem-row">${stems.list.map((s) => `<label class="chip ${s.level < -30 ? "faint" : ""}" title="${s.level < -30 ? "이 곡에는 거의 없는 소리입니다" : "켜고 끄기"}"><input type="checkbox" data-stem="${escapeHtml(s.name)}" ${stems.on.has(s.name) ? "checked" : ""}><span>${escapeHtml(s.label)}${s.level < -30 ? " (거의 없음)" : ""}</span></label>`).join("")}</div>`;
}

/** 듣던 자리에서 고른 소리로 바꾼다 */
function stemsPlay(names) {
  if (!names.length) {
    showToast("하나는 켜 두어야 합니다.", "info");
    return stemsShow();
  }
  stems.on = new Set(names);
  stemsShow();
  const track = state.activeTrack;
  if (!track || track.id !== stems.id) return;
  const at = audioEl.currentTime || 0;
  const playing = !audioEl.paused;
  const url = new URL(stemAll() ? track.audio_url : stemUrl(stemOn()), location).href;
  audioEl.src = url;
  audioEl.addEventListener("loadedmetadata", () => {
    if (audioEl.src !== url) return; // 그 사이 다른 것을 틀었다
    audioEl.playbackRate = parseFloat($("playback-rate").value) || 1;
    audioEl.currentTime = at;
    if (playing) audioEl.play().catch(() => {});
  }, { once: true });
  audioEl.load();
  stageWave(url);
}

/** 분리 도구가 있으면 true. 없으면 무엇을 어디서 받는지 알리고 물어본다 */
async function stemsEnsure() {
  if (!stems.tool.mb && !stems.tool.ready) stems.tool = await apiFetch("/api/stems/status");
  if (stems.tool.ready) return true;
  if (!stems.tool.can_install) {
    showToast("스템 분리는 Windows에서만 됩니다.", "error");
    return false;
  }
  if (!confirm(`스템 분리에 필요한 파일을 받을까요? 처음 한 번만 받습니다(${stems.tool.mb}MB).\n\n· 분리 프로그램 audio.cpp (GitHub의 ACE-Music 배포 파일, Apache-2.0)\n· 분리 모델 HTDemucs (Hugging Face의 audio-cpp, MIT)\n\nstem_tool 폴더에 두고, 그래픽 메모리는 쓰지 않습니다.`)) return false;
  if (jobBlocked(["stem"])) return false;
  stems.tool = await jobStart(["stem"], () => apiFetch("/api/stems/install", { method: "POST" }));
  return stems.tool.ready;
}

/** 다 나눴을 때. 그 사이 다른 곡을 골랐으면 알리기만 한다 */
async function stemsDone(id) {
  if (state.activeTrack?.id === id) {
    await stemsLoad(state.activeTrack);
    return showToast("곡을 나눴습니다. 제목 아래에서 골라 들어 보세요.", "success", 6000);
  }
  const title = state.tracks.find((t) => t.id === id)?.title;
  showToast(`${title ? `'${title}'` : "곡"}을(를) 나눴습니다. '내 곡'에서 그 곡을 고르면 골라 들을 수 있습니다.`, "success", 8000);
}

async function stemsSplit() {
  const track = state.activeTrack;
  if (!track || jobBlocked(["stem"])) return;
  try {
    if (!(await stemsEnsure()) || jobBlocked(["stem"])) return;
    await jobStart(["stem"], () => apiFetch("/api/stems", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ track_id: track.id }) }));
    await stemsDone(track.id);
  } catch (err) {
    showToast(err.message, err.cancelled ? "info" : "error", 9000);
  }
}

$("btn-stage-stems").addEventListener("click", stemsSplit);
$("stage-stems").addEventListener("click", (e) => {
  const names = e.target.closest("[data-stems]")?.dataset.stems;
  if (names) stemsPlay(names.split(","));
});
$("stage-stems").addEventListener("change", (e) => {
  const name = e.target.dataset.stem;
  if (!name) return;
  const on = new Set(stems.on);
  if (!on.delete(name)) on.add(name);
  stemsPlay([...on]);
});
