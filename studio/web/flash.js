/* ACE Music V1 Flash: 켜고 끄기, 곡 만들기. 켜는 것은 사용자가 눌렀을 때만 한다 */

const flash = { on: false, s: {}, plans: [], picked: new Set(), asked: "" };
const PLANS = 4; // 한 번에 받는 계획 수. 하나에 2초쯤 걸린다

const flashSays = (s) =>
  s.running ? (s.readiness === "ready" ? (s.busy ? "곡을 만드는 중" : "켜짐") : "켜는 중") : s.starting ? "켜는 중" : s.installed ? "꺼짐" : s.moved ? "다시 설치 필요" : s.program ? "설치가 덜 끝남" : "설치 안 됨";

const flashPost = (path, body) => apiFetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

async function flashRefresh() {
  try {
    flash.s = await apiFetch("/api/flash/status");
  } catch (err) {
    return;
  }
  const s = flash.s;
  flash.on = s.running && s.readiness === "ready";
  $("flash-pill").dataset.is = flash.on ? "on" : s.running || s.starting ? "wait" : "off";
  $("flash-label").textContent = `Flash ${flashSays(s)}`;
  $("flash-state").textContent = !s.installed && !s.running
    ? s.moved
      ? "설치한 뒤 폴더를 옮겨서 켤 수 없습니다. install_flash.bat을 한 번 실행하면 이 자리에 맞게 고칩니다. 옮긴 모델과 곡은 그대로 씁니다."
      : `${flashSays(s)}. install_flash.bat을 실행하면 설치됩니다. 설치는 그래픽 메모리를 쓰지 않습니다.`
    : flash.on ? "켜져 있습니다. 쓰지 않을 때 끄면 그래픽 메모리가 돌아옵니다." : `${flashSays(s)}. 켜기 전에는 그래픽 메모리를 쓰지 않습니다.`;
  $("btn-flash-start").disabled = !s.installed || flash.on || s.starting;
  $("btn-flash-stop").disabled = !s.running;
}

/** 켜져 있으면 true. 꺼져 있으면 물어보고 켠다 */
async function flashEnsure() {
  await flashRefresh();
  if (flash.on) return true;
  if (!flash.s.installed) {
    showToast(flash.s.moved ? "폴더를 옮겨서 Flash를 켤 수 없습니다. install_flash.bat을 한 번 실행해 주세요." : "Flash가 아직 설치되지 않았습니다. install_flash.bat을 먼저 실행해 주세요.", "error", 7000);
    return false;
  }
  if (!confirm("Flash를 켤까요?\n그래픽 메모리를 8GB 이상 쓰고, 켜지는 데 몇 분 걸릴 수 있습니다.\n다른 프로그램이 그래픽 메모리를 쓰고 있으면 취소해 주세요.")) return false;
  return flashStart();
}

async function flashStart() {
  if (jobBlocked(["gpu"])) return false;
  try {
    await jobStart(["gpu"], async () => {
      const job = await flashPost("/api/flash/start", { mode: $("cfg-flash-mode").value });
      flashRefresh();
      return job;
    });
    showToast("Flash를 켰습니다.", "success");
    return true;
  } catch (err) {
    showToast(err.message, "error", 12000);
    return false;
  } finally {
    await flashRefresh();
  }
}

/** 화면에 적은 설정. '가사 넣기'를 끄면 연주곡이다 */
function flashForm() {
  const instrumental = !$("sung").checked;
  const caption = $("caption-input").value.trim();
  const lyrics = instrumental ? "" : $("lyrics-input").value.trim();
  const num = (id) => (parseFloat($(id).value) > 0 ? parseFloat($(id).value) : null);
  const body = {
    title: $("track-title").value.trim(), caption, lyrics, instrumental,
    vocal_language: instrumental ? "unknown" : $("meta-lang").value, duration: num("meta-duration"), bpm: num("meta-bpm"),
    keyscale: $("meta-key").value, timesignature: $("meta-timesig").value,
    batch_size: parseInt($("meta-batch").value, 10) || 1, seed: parseInt($("adv-seed").value, 10), use_random_seed: $("adv-random-seed").checked,
  };
  if (!Number.isFinite(body.seed)) body.seed = -1;
  return body;
}

function flashReady(body) {
  if (!body.caption) showToast("어떤 곡인지 설명을 적어 주세요.", "error");
  else if (!body.instrumental && !body.lyrics) showToast("가사를 적거나 '가사 넣기'를 꺼 주세요.", "error");
  else return flashEnsure();
  return false;
}

/** 생성 단추. 고른 계획이 있으면 그 계획대로 만든다 */
async function flashGenerate() {
  const body = flashForm();
  const picked = planLive() ? flash.plans.filter((_, i) => flash.picked.has(i)) : [];
  if (!(await flashReady(body))) return;
  if (!(await flashMake("/api/generate", { ...body, plans: picked }))) return;
  picked.forEach((p) => (p.made = true));
  flash.picked.clear();
  planShow();
}

// ---------- 계획 먼저 보기 ----------

/** 계획을 바꾸는 설정만. 제목이나 곡 수를 고쳐도 받은 계획은 그대로 쓴다 */
const planKey = () => {
  const { title, batch_size, seed, use_random_seed, ...rest } = flashForm();
  return JSON.stringify(rest);
};
const planLive = () => flash.plans.length > 0 && flash.asked === planKey();

function planSet(plans, pick = false) {
  flash.plans = plans;
  flash.picked = new Set(pick ? plans.map((_, i) => i) : []);
  flash.asked = planKey();
  planShow();
}

/** 계획을 우리말 꼬리표로. 요청한 것이 먼저, 요청했는데 빠진 것은 따로 */
function planTags(p) {
  const tag = (cls, text) => `<span class="plan-tag ${cls}">${escapeHtml(text)}</span>`;
  return `<div class="plan-tags">${(p.tags || []).map((t) => tag(t.asked ? "asked" : "", t.label)).join("")}${p.voice ? tag("lost", "목소리가 들어갈 수 있음") : ""}</div>${
    p.missing?.length ? `<div class="plan-tags"><span class="hint">빠진 것</span>${p.missing.map((t) => tag("lost", t)).join("")}</div>` : ""}`;
}

function planShow() {
  const live = planLive();
  const n = live ? flash.picked.size : 0;
  $("btn-generate").textContent = n ? `고른 계획${n > 1 ? ` ${n}개로` : "으로"} 만들기` : $("sung").checked ? "노래 만들기" : "연주곡 만들기";
  $("btn-plan").textContent = flash.plans.length ? "다른 계획 보기" : "계획 먼저 보기";
  $("plan-box").classList.toggle("hidden", !flash.plans.length);
  $("plan-box").classList.toggle("stale", !live);
  $("plan-hint").textContent = live
    ? "마음에 드는 계획을 고르면 그대로 곡을 만듭니다. 여러 개 골라도 됩니다. 색이 있는 말은 요청한 것입니다." + (flash.plans.some((p) => p.korean) ? " Flash는 국악을 중국 악기로 쓰는 일이 많아, 계획의 악기를 한국 악기로 바꿔 두었습니다." : "")
    : "설명이나 설정을 바꿔서 이 계획은 쓸 수 없습니다. '다른 계획 보기'로 다시 받거나 바꾼 것을 되돌리세요.";
  const open = [...$("plan-list").querySelectorAll("details")].map((d) => d.open);
  $("plan-list").innerHTML = flash.plans.map((p, i) => {
    const facts = [p.bpm && `${p.bpm} BPM`, p.keyscale, p.timesignature && `${p.timesignature}박자`, p.duration && `약 ${fmtTime(p.duration)}`].filter(Boolean).join(" · ");
    const on = live && flash.picked.has(i);
    return `<div class="plan-card ${on ? "on" : ""}">
      <button type="button" class="plan-pick" data-plan="${i}" aria-pressed="${on}" ${live ? "" : "disabled"}>
        <span class="plan-facts"><strong>계획 ${i + 1}</strong> ${escapeHtml(facts)}${p.made ? " · 만들었음" : ""}<span class="plan-check">${on ? "고름" : "고르기"}</span></span>
        ${planTags(p)}
      </button>
      <details ${open[i] ? "open" : ""}><summary>Flash가 쓴 계획 (영어)</summary><p lang="en">${escapeHtml(p.caption)}</p></details>
    </div>`;
  }).join("");
}

function planGot(res, asked) {
  flash.plans = res.plans;
  $("plan-list").textContent = "";
  flash.picked = new Set();
  flash.asked = asked;
  planShow();
  if (state.mode === "make") $("plan-box").scrollIntoView({ behavior: "smooth", block: "nearest" });
  else showToast("계획을 받았습니다. '새로 만들기'에서 고르세요.", "success", 6000);
}

async function flashPlan() {
  const body = flashForm();
  const asked = planKey();                                   // 받는 동안 설정을 고치면 쓸 수 없는 계획이 된다
  if (!(await flashReady(body)) || jobBlocked(["gpu"])) return;
  try {
    store("asked", asked);                                   // 받는 동안 새로고침해도 어떤 설정의 계획인지 알게
    planGot(await jobStart(["gpu"], () => flashPost("/api/plan", { ...body, use_random_seed: body.use_random_seed || flash.plans.length > 0, count: PLANS })), asked); // 시드를 정해 두었어도 다시 누르면 다른 계획이 나오게
  } catch (err) {
    showToast(err.message, err.cancelled ? "info" : "error", 9000);
  } finally {
    flashRefresh();
  }
}

/** 한국어로 적은 설명이 어떤 영어로 가는지 바로 보여 준다 */
const SAID = { "caption-input": "caption-said", "vox-back-cap": "vox-back-said" };
async function said(id) {
  if (!$(id)) return;                                        // 보컬 반주의 칸은 초안을 다듬을 때만 있다
  const text = $(id).value.trim();
  const box = $(SAID[id]);
  if (!/[가-힣]/.test(text)) return box.classList.add("hidden");
  try {
    const r = await apiFetch("/api/describe", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) });
    if ($(id)?.value.trim() !== text) return;                // 그 사이 더 적었거나 다른 화면이 됐다
    box.textContent = r.changed
      ? `Flash에 보내는 글: ${r.text}`
      : "아는 말이 없어 한국어 그대로 보냅니다. Flash가 엉뚱하게 읽을 수 있으니 장르와 악기를 적어 주세요.";
    if (r.unknown.length) box.append(r.changed ? "\n모르는 말이라 뺐습니다. 누르면 영어를 정할 수 있습니다: " : "\n누르면 영어를 정할 수 있습니다: ", ...dictChips(r.unknown));
    box.classList.toggle("lost", !r.changed || r.unknown.length > 0);
    box.classList.remove("hidden");
  } catch (err) {
    box.classList.add("hidden");
  }
}

/** 재생 위치까지는 두고 그 뒤를 새로 만든다 */
async function flashRetake() {
  const track = state.activeTrack;
  if (!track?.flash_id || jobBlocked(["gpu"])) return;
  const at = Math.floor(audioEl.currentTime * 10) / 10;
  if (at < 3) return showToast("그대로 둘 부분이 끝나는 곳으로 재생 위치를 옮긴 뒤 눌러 주세요.", "info", 6000);
  audioEl.pause();
  if (!confirm(`${fmtTime(at)}까지는 그대로 두고 그 뒤를 새로 만들까요?\n멜로디와 가사는 같고 연주와 목소리가 달라집니다. 원래 곡도 그대로 남습니다.`)) return;
  if (await flashEnsure()) await flashMake("/api/retake", { track_id: track.id, seconds: at });
}

/** 다 만든 곡을 목록에 넣고 들려준다. 그 사이 다른 것을 듣거나 보컬을 다듬고 있으면 화면을 바꾸지 않는다 */
async function flashMade(res) {
  try {
    await loadTracks();
  } finally {
    stage.hold = null;
  }
  const heard = liveReset(); // 미리 듣던 곡이 있으면 그 곡을 듣던 자리부터 잇는다
  const id = res.tracks[heard?.n || 0]?.id;
  const made = state.tracks.find((t) => t.id === id); // 목록에서 다시 찾아야 악보가 있는지 안다
  const show = made && (heard || (audioEl.paused && state.mode !== "vox" && $("title-form").classList.contains("hidden")));
  if (show) selectTrack(made, { play: true, from: heard?.sec || 0, made: true });
  else stageDraw();
  showToast(`곡을 만들었습니다 (${res.elapsed}초).${show ? "" : " '내 곡'에 있습니다."}`, "success", show ? 3600 : 8000);
  (res.notes || []).forEach((n) => showToast(n, "info", 14000));
}

async function flashMake(path, body) {
  if (jobBlocked(["gpu"])) return false; // Flash를 켜는 동안 다른 작업을 시작했을 수 있다
  try {
    await flashMade(await jobStart(["gpu"], () => flashPost(path, body)));
    return true;
  } catch (err) {
    showToast(err.message, err.cancelled ? "info" : "error", 9000);
    loadTracks(); // 여러 곡 중 먼저 끝난 곡은 남아 있다
    return false;
  } finally {
    flashRefresh();
  }
}

async function flashOrphans() {
  const text = $("flash-orphans-text");
  const btn = $("btn-flash-clean");
  if (!text || !btn) return;
  try {
    const r = await apiFetch("/api/flash/orphans");
    text.textContent = r.count ? `목록에 없는 Flash 보관 파일: ${r.count}개 (${r.mb}MB)` : "정리할 Flash 보관 파일이 없습니다.";
    btn.disabled = !r.count || Boolean(r.blocked) || jobBlocks("gpu");
    btn.dataset.count = r.count;
    btn.dataset.mb = r.mb;
  } catch (err) {
    text.textContent = "보관 파일 정보를 불러오지 못했습니다.";
    btn.disabled = true;
  }
}

(function bindFlash() {
  const modal = $("flash-modal");
  const open = () => { flashRefresh(); flashOrphans(); modal.classList.remove("hidden"); };
  $("flash-pill").addEventListener("click", open);
  $("btn-close-flash").addEventListener("click", () => modal.classList.add("hidden"));
  modal.addEventListener("click", (e) => e.target === modal && modal.classList.add("hidden"));
  $("btn-plan").addEventListener("click", flashPlan);
  $("btn-plan-clear").addEventListener("click", () => planSet([]));
  $("plan-list").addEventListener("click", (e) => {
    const i = e.target.closest("[data-plan]")?.dataset.plan;
    if (i === undefined) return;
    if (!flash.picked.delete(+i)) flash.picked.add(+i);
    planShow();
    $("plan-list").querySelector(`[data-plan="${i}"]`)?.focus();
  });
  const composer = $("section-make");
  let wait = 0;
  const changed = (e) => {
    if (!e.target.closest("#plan-box")) planShow();
    if (SAID[e.target.id]) { clearTimeout(wait); wait = setTimeout(said, 350, e.target.id); }
  };
  composer.addEventListener("input", changed);
  composer.addEventListener("change", changed);
  $("btn-flash-start").addEventListener("click", () => {
    modal.classList.add("hidden");
    flashStart();
  });
  $("btn-flash-stop").addEventListener("click", async () => {
    if (jobBlocks("gpu") && !confirm("지금 하고 있는 GPU 작업이 있습니다.\nFlash를 끄면 작업이 바로 멈춥니다. 그래도 끌까요?")) return;
    $("btn-flash-stop").disabled = true;
    try {
      await apiFetch("/api/flash/stop", { method: "POST" });
      showToast("Flash를 껐습니다. 그래픽 메모리가 돌아왔습니다.", "success");
    } catch (err) {
      showToast(err.message, "error", 7000);
    }
    flashRefresh();
  });
  $("btn-flash-clean")?.addEventListener("click", async () => {
    const count = $("btn-flash-clean").dataset.count;
    const mb = $("btn-flash-clean").dataset.mb;
    if (!confirm(`목록에서 지운 곡이나 중단된 조각 ${count}개(${mb}MB)를 ace_music/songs/versions에서 지울까요?\n'내 곡'에 남아 있는 곡은 건드리지 않습니다.`)) return;
    $("btn-flash-clean").disabled = true;
    try {
      const r = await apiFetch("/api/flash/orphans/clean", { method: "POST" });
      showToast(`${r.deleted}개를 지워 ${r.freed_mb}MB를 비웠습니다.${r.failed ? ` (${r.failed}개는 사용 중이라 남김)` : ""}`, "success", 7000);
    } catch (err) {
      showToast(err.message, "error", 7000);
    }
    flashOrphans();
  });
  flashRefresh();
  setInterval(flashRefresh, 10000);
})();
