/* 하고 있는 작업 보기. 그래픽카드(gpu)를 쓰는 일, 스템 분리(stem), 보컬 계산(vox)은 함께 하고, 같은 것을 쓰는 일만 하나씩 한다.
   새로고침하면 서버에 남아 있는 작업을 찾아 이어 본다 */

const jobs = new Set(); // {id, uses, project, el}. aside: 다른 곡을 듣느라 무대에 올리지 않는 작업(app.js의 stageCut)
const JOB_LOST = 30000; // 스튜디오와 이만큼(밀리초) 연결되지 않으면 끊긴 것으로 본다

/** 지금 하는 일 때문에 기다려야 하는지. 오래 걸리는 반주 작업은 같은 보컬 작업만 막는다 */
const jobBlocks = (use, project = null) => [...jobs].some((j) => j.uses.includes(use) && (use !== "vox" || !j.project || j.project === project));

/** 기다려야 하면 알리고 true */
function jobBlocked(uses, project = null) {
  if (!uses.some((u) => jobBlocks(u, project))) return false;
  showToast("지금 하는 작업이 끝난 뒤에 눌러 주세요.", "info");
  return true;
}

/** 기다려야 하는 단추를 흐리게 */
function jobsShow() {
  const name = vox.p?.name;
  ["gpu", "stem", "vox"].forEach((u) => document.body.classList.toggle(`busy-${u}`, jobBlocks(u, name)));
  document.body.classList.toggle("busy-pick", jobBlocks("vox")); // 다른 보컬 작업을 여는 단추
  $("btn-generate").disabled = $("btn-plan").disabled = jobBlocks("gpu");
  $("vox-make").disabled = jobBlocks("vox", name);
  jobsTitle();
}

/** 창 제목에 진행률을 적는다. 앱 창은 이 제목을 보고 작업 표시줄에 진행률을 그리고, 끝나면 깜빡여 알린다 */
function jobsTitle() {
  const [row] = jobs; // 여럿이면 먼저 시작한 것
  document.title = row ? `${row.pct || 0}% ${row.name || "작업 중"} · AI Music Studio` : "AI Music Studio";
}

function jobAdd(row) {
  row.el = $("job-box").content.firstElementChild.cloneNode(true);
  row.part = (k) => row.el.querySelector(`[data-job="${k}"]`);
  row.aside = !audioEl.paused;
  row.part("cancel").addEventListener("click", () => {
    row.part("cancel").classList.add("hidden");
    apiFetch(`/api/jobs/${row.id}/cancel`, { method: "POST" }).catch((err) => showToast(err.message, "error"));
  });
  $("job-list").append(row.el);
  jobs.add(row);
  jobDraw(row, { stage: "대기 중...", progress: 0.05 });
  jobsShow();
  return row;
}

function jobDrop(row) {
  if (row.el.contains($("job-live"))) $("job-park").append($("job-live")); // 미리 듣기 단추는 하나를 옮겨 가며 쓴다
  row.el.remove();
  jobs.delete(row);
  jobsShow();
  stageDraw();
}

function jobDraw(row, job) {
  const pct = Math.round((job.progress || 0) * 100);
  const last = job.live?.[job.live.length - 1];
  Object.assign(row, { pct, name: job.label, kind: job.kind, goal: job.goal, made: last ? last.samples / LIVE_RATE : 0, nth: job.live?.length || 1 }); // made: 지금 만드는 곡에서 소리가 나온 길이(초)
  row.part("label").textContent = job.label || "";
  row.part("stage").textContent = job.cancel ? "멈추는 중..." : job.stage || "작업 진행 중...";
  row.part("percent").textContent = `${pct}%`;
  row.el.style.setProperty("--p", pct / 100);
  row.part("cancel").classList.toggle("hidden", !job.can_cancel || job.cancel);
  row.part("plan").classList.toggle("hidden", !job.plan);
  jobsTitle();
  const told = job.plan ? `<small>Flash의 계획입니다. 원하던 곡이 아니면 지금 멈춰도 됩니다.</small>${planTags(job.plan)}` : "";
  if (row.told !== told) row.part("plan").innerHTML = row.told = told; // 같은 것을 다시 넣으면 나타나는 움직임이 되풀이된다
  stageDraw();
}

/** 작업을 부탁하고 끝날 때까지 따라간다. ask는 {job_id}를 돌려준다 */
async function jobStart(uses, ask, project = null) {
  const row = jobAdd({ uses, project }); // 답이 오기 전에 한 번 더 눌러도 두 번 시작하지 않게 먼저 넣는다
  try {
    row.id = (await ask()).job_id;
  } catch (err) {
    jobDrop(row);
    throw err;
  }
  return jobFollow(row);
}

/** 끝나면 결과를 돌려주고, 실패하거나 멈추면 까닭을 던진다. 연결이 잠깐 끊긴 것은 기다린다 */
async function jobFollow(row) {
  let last = { stage: "대기 중..." };
  let lost = 0;
  try {
    for (let i = 0; ; i++) {
      try {
        last = await apiFetch(`/api/jobs/${row.id}`);
        lost = 0;
      } catch (err) {
        if (err.status === 404) throw new Error("스튜디오가 다시 켜져서 하던 작업을 찾을 수 없습니다. 다시 눌러 주세요.");
        lost ||= Date.now();
        if (Date.now() - lost > JOB_LOST) throw new Error("스튜디오와 연결이 끊겼습니다. 검은 창이나 앱이 켜져 있는지 보고 화면을 새로고침해 주세요.");
      }
      jobDraw(row, lost ? { ...last, stage: "스튜디오에 다시 연결하는 중..." } : last);
      if (!lost && last.status === "completed") {
        if (row.project && live.job === row.id) liveReset(); // 만드는 중에 듣던 반주
        if (stage.cut === row) stage.hold = row; // 다 만든 곡이 목록에 들어올 때까지 무대에 둔다(flashMade가 푼다)
        return last.result;
      }
      if (!lost && last.status === "failed") {
        const why = last.error || "작업이 실패했습니다.";
        throw Object.assign(new Error(jobs.size > 1 ? `${last.label}: ${why}` : why), { cancelled: last.cancel }); // 여럿이면 어느 것인지 알린다
      }
      if (!lost && last.status === "running") {
        if (last.uses.includes("gpu")) liveSet(row, last.live);
        if (row.project && last.progress > 0.91) voxLetGo(row.project); // 곧 반주 파일을 바꾼다
      }
      await new Promise((r) => setTimeout(r, [150, 300, 500][i] || 900));
    }
  } catch (err) {
    if (live.job === row.id) liveReset();
    throw err;
  } finally {
    jobDrop(row);
  }
}

/** 새로고침하기 전에 시작한 작업이 끝났을 때 할 일 */
const JOB_DONE = {
  flash: () => { showToast("Flash를 켰습니다.", "success"); flashRefresh(); },
  plan: (res) => planGot(res, stored("asked")),
  generate: (res) => flashMade(res),
  tool: (res) => { stems.tool = res; showToast("스템 분리 도구를 받았습니다. 이제 '스템 분리'를 누르면 됩니다.", "success"); },
  stems: (res, job) => stemsDone(job.track),
  vox: (res, job) => voxDone(res, job.project, `${job.label} 작업이 끝났습니다.`),
};

async function jobsResume() {
  const { jobs: list } = await apiFetch("/api/jobs");
  list.forEach(async (job) => {
    try {
      const res = await jobFollow(jobAdd({ id: job.id, uses: job.uses, project: job.project }));
      await JOB_DONE[job.kind]?.(res, job);
    } catch (err) {
      showToast(err.message, err.cancelled ? "info" : "error", 9000);
      if (job.kind === "generate") loadTracks(); // 여러 곡 중 먼저 끝난 곡은 남아 있다
    }
  });
}
