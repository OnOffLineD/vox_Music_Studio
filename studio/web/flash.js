/* ACE Music V1 Flash: 켜고 끄기, 곡 만들기. 켜는 것은 사용자가 눌렀을 때만 한다 */

const flash = { on: false, s: {} };

const flashSays = (s) =>
  s.running ? (s.readiness === "ready" ? (s.busy ? "곡을 만드는 중" : "켜짐") : "켜는 중") : s.starting ? "켜는 중" : s.installed ? "꺼짐" : s.program ? "설치가 덜 끝남" : "설치 안 됨";

async function flashRefresh() {
  try {
    flash.s = await apiFetch("/api/flash/status");
  } catch (err) {
    return;
  }
  const s = flash.s;
  flash.on = s.running && s.readiness === "ready";
  $("flash-dot").className = `dot ${flash.on ? "dot-ok" : s.running || s.starting ? "dot-warn" : "dot-idle"}`;
  $("flash-label").textContent = `Flash ${flashSays(s)}`;
  $("flash-state").textContent = !s.installed && !s.running
    ? `${flashSays(s)}. install_flash.bat을 실행하면 설치됩니다. 설치는 그래픽 메모리를 쓰지 않습니다.`
    : flash.on ? "켜져 있습니다. 쓰지 않을 때 끄면 그래픽 메모리가 돌아옵니다." : `${flashSays(s)}. 켜기 전에는 그래픽 메모리를 쓰지 않습니다.`;
  $("btn-flash-start").disabled = !s.installed || flash.on || s.starting;
  $("btn-flash-stop").disabled = !s.running;
}

/** 켜져 있으면 true. 꺼져 있으면 물어보고 켠다 */
async function flashEnsure() {
  await flashRefresh();
  if (flash.on) return true;
  if (!flash.s.installed) {
    showToast("Flash가 아직 설치되지 않았습니다. install_flash.bat을 먼저 실행해 주세요.", "error", 7000);
    return false;
  }
  if (!confirm("Flash를 켤까요?\n그래픽 메모리를 8GB 이상 쓰고, 켜지는 데 몇 분 걸릴 수 있습니다.\n다른 프로그램이 그래픽 메모리를 쓰고 있으면 취소해 주세요.")) return false;
  return flashStart();
}

async function flashStart() {
  if (document.body.classList.contains("busy")) return false;
  try {
    const { job_id } = await apiFetch("/api/flash/start", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode: $("cfg-flash-mode").value }),
    });
    flashRefresh();
    await pollJob(job_id);
    showToast("Flash를 켰습니다.", "success");
    return true;
  } catch (err) {
    showToast(err.message, "error", 12000);
    return false;
  } finally {
    await flashRefresh();
  }
}

/** 생성 단추. 간편 탭은 연주곡만 만든다 */
async function flashGenerate() {
  const simple = state.mode === "simple";
  const instrumental = simple || $("instrumental-toggle").checked;
  const caption = $(simple ? "simple-query" : "caption-input").value.trim();
  const lyrics = instrumental ? "" : $("lyrics-input").value.trim();
  if (!caption) return showToast("어떤 곡인지 설명을 적어 주세요.", "error");
  if (!instrumental && !lyrics) return showToast("가사를 적거나 연주곡 모드를 켜 주세요.", "error");
  if (!(await flashEnsure())) return;
  const num = (id) => (parseFloat($(id).value) > 0 ? parseFloat($(id).value) : null);
  const body = {
    title: $(simple ? "simple-title" : "track-title").value.trim(), caption, lyrics, instrumental,
    vocal_language: instrumental ? "unknown" : $("meta-lang").value, duration: num(simple ? "simple-duration" : "meta-duration"), bpm: num(simple ? "simple-bpm" : "meta-bpm"),
    keyscale: simple ? "" : $("meta-key").value, timesignature: simple ? "" : $("meta-timesig").value,
    batch_size: simple ? 1 : parseInt($("meta-batch").value, 10) || 1, seed: simple ? -1 : parseInt($("adv-seed").value, 10), use_random_seed: simple || $("adv-random-seed").checked,
  };
  if (!Number.isFinite(body.seed)) body.seed = -1;
  await flashMake("/api/generate", body);
}

/** 재생 위치까지는 두고 그 뒤를 새로 만든다 */
async function flashRetake() {
  const track = state.activeTrack;
  if (!track?.flash_id || document.body.classList.contains("busy")) return;
  const at = Math.floor(audioEl.currentTime * 10) / 10;
  if (at < 3) return showToast("그대로 둘 부분이 끝나는 곳으로 재생 위치를 옮긴 뒤 눌러 주세요.", "info", 6000);
  audioEl.pause();
  if (!confirm(`${fmtTime(at)}까지는 그대로 두고 그 뒤를 새로 만들까요?\n멜로디와 가사는 같고 연주와 목소리가 달라집니다. 원래 곡도 그대로 남습니다.`)) return;
  if (await flashEnsure()) await flashMake("/api/retake", { track_id: track.id, seconds: at });
}

async function flashMake(path, body) {
  try {
    const { job_id } = await apiFetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const res = await pollJob(job_id);
    const id = res?.tracks?.[0]?.id;
    await loadTracks();
    const made = state.tracks.find((t) => t.id === id); // 목록에서 다시 찾아야 악보가 있는지 안다
    if (made) selectTrack(made, true);
    showToast(`곡을 만들었습니다 (${res.elapsed}초).`, "success");
    (res.notes || []).forEach((n) => showToast(n, "info", 14000));
  } catch (err) {
    showToast(err.message, err.cancelled ? "info" : "error", 9000);
    loadTracks(); // 여러 곡 중 먼저 끝난 곡은 남아 있다
  } finally {
    flashRefresh();
  }
}

(function bindFlash() {
  const modal = $("flash-modal");
  const open = () => { flashRefresh(); modal.classList.remove("hidden"); };
  $("flash-pill").addEventListener("click", open);
  $("btn-open-flash").addEventListener("click", open);
  $("btn-close-flash").addEventListener("click", () => modal.classList.add("hidden"));
  modal.addEventListener("click", (e) => e.target === modal && modal.classList.add("hidden"));
  $("btn-flash-start").addEventListener("click", () => {
    modal.classList.add("hidden");
    flashStart();
  });
  $("btn-flash-stop").addEventListener("click", async () => {
    $("btn-flash-stop").disabled = true;
    try {
      await apiFetch("/api/flash/stop", { method: "POST" });
      showToast("Flash를 껐습니다. 그래픽 메모리가 돌아왔습니다.", "success");
    } catch (err) {
      showToast(err.message, "error", 7000);
    }
    flashRefresh();
  });
  flashRefresh();
  setInterval(flashRefresh, 10000);
})();
