/* 만드는 중인 곡 미리 듣기. Flash가 소리를 만들어 내는 대로 조각을 받아 빈틈없이 이어 재생한다 */

const LIVE_RATE = 48000;
const LIVE_STEP = 5; // 한 번에 받는 길이(초)
const LIVE_AHEAD = 20; // 미리 받아 두는 길이(초)
const LIVE_LEVEL = 0.84; // 만드는 중의 소리는 완성된 곡보다 평균 1.6dB 크다(17곡, -1.3~4.3dB)

const live = { job: null, rows: [], n: 0, on: false, ctx: null, gain: null, at: 0, next: 0, marks: [], nodes: new Set(), loading: false, turn: 0, loud: [] }; // loud: 받은 소리의 크기. 곡마다 0.1초 한 칸

const liveRow = () => live.rows[live.n];

/** 작업 상태를 받을 때마다 jobs.js가 부른다. 단추는 하나라 그 작업의 칸으로 옮겨 온다 */
function liveSet(row, rows) {
  if (live.job !== row.id) {
    liveReset();
    live.job = row.id;
    row.part("live").append($("job-live"));
  }
  live.rows = rows || [];
  if (!live.on && !live.marks.length && live.rows.length) liveGo(live.rows.length - 1); // 듣고 있지 않으면 지금 만드는 곡
  livePump();
  liveShow();
}

/** n번째 곡의 처음으로. 이어 만드는 곡은 새로 만든 곳 바로 앞부터 */
function liveGo(n) {
  live.n = n;
  live.at = Math.max(0, Math.round(((live.rows[n].from || 0) - 3) * LIVE_RATE));
  live.next = 0;
  live.marks = [];
}

/** 지금 들리는 자리(초) */
function liveTime() {
  const now = live.ctx?.currentTime || 0;
  let sec = live.at / LIVE_RATE;
  for (const m of live.marks) {
    if (m.t > now) return m === live.marks[0] ? m.s : sec;
    sec = m.s + Math.min(now - m.t, m.len);
  }
  return sec;
}

function liveShow() {
  const r = liveRow();
  $("job-live").classList.toggle("hidden", !r);
  if (!r) return;
  const made = r.samples / LIVE_RATE;
  const wait = live.on && live.ctx.currentTime > live.next && live.at >= r.samples;
  $("btn-live").textContent = live.on ? "듣기 멈춤" : "미리 듣기";
  $("live-text").textContent = `${live.rows.length > 1 ? `${live.n + 1}번째 곡 · ` : ""}${fmtTime(liveTime())} / ${fmtTime(made)}까지 나옴${wait ? " · 다음 소리를 기다리는 중" : ""}`;
}

async function liveToggle() {
  if (live.on) {
    live.on = false;
    await live.ctx.suspend();
    stageDraw();
    return liveShow();
  }
  if (!liveRow()) return;
  if (!live.ctx) {
    live.ctx = new AudioContext({ sampleRate: LIVE_RATE }); // 소리와 같은 빠르기라야 조각 사이가 튀지 않는다
    live.gain = live.ctx.createGain();
    live.gain.connect(live.ctx.destination);
  }
  audioEl.pause();
  live.gain.gain.value = audioEl.volume * LIVE_LEVEL;
  live.on = true;
  stageDraw();
  await live.ctx.resume();
  livePump();
  liveShow();
}

/** 받은 소리의 크기를 적어 둔다. 판에 홈을 그릴 때 쓴다 */
function liveLoud(n, start, pcm) {
  const loud = (live.loud[n] ||= []);
  const cell = LIVE_RATE / 5;                              // 두 채널이 번갈아 있어 0.1초가 이만큼이다
  for (let i = 0; i < pcm.length; i += cell) {
    let sum = 0, c = 0;
    for (let j = i; j < Math.min(pcm.length, i + cell); j += 7, c++) sum += pcm[j] * pcm[j];
    loud[Math.round((start * 2 + i) / cell)] = Math.sqrt(sum / Math.max(1, c));
  }
}

/** 나와 있는 소리를 미리 받아 차례로 건다 */
async function livePump() {
  if (!live.on || live.loading) return;
  const turn = live.turn;
  live.loading = true;
  try {
    while (live.on && turn === live.turn) {
      const r = liveRow();
      const now = live.ctx.currentTime;
      if (live.at >= r.samples) {
        if (live.n + 1 < live.rows.length && now >= live.next) { liveGo(live.n + 1); continue; } // 다 들었고 다음 곡이 나오고 있다
        break;
      }
      if (live.next - now > LIVE_AHEAD) break;
      const start = live.at;
      const end = Math.min(r.samples, start + LIVE_STEP * LIVE_RATE);
      const res = await fetch(`/api/jobs/${live.job}/pcm?n=${live.n}&start=${start}&end=${end}`);
      if (!res.ok) break; // 멈춘 곡이거나 Flash가 꺼졌다. 다음 차례에 다시 해 본다
      const pcm = new Float32Array(await res.arrayBuffer());
      if (turn !== live.turn || !live.ctx) return;
      const len = pcm.length >> 1;
      if (!len) break;
      const buf = live.ctx.createBuffer(2, len, LIVE_RATE);
      for (let c = 0; c < 2; c++) {
        const d = buf.getChannelData(c);
        for (let i = 0; i < len; i++) d[i] = pcm[i * 2 + c];
      }
      liveLoud(live.n, start, pcm);
      const t = Math.max(live.next, live.ctx.currentTime + 0.12); // 소리가 늦게 나왔으면 거기서부터 잇는다
      const node = live.ctx.createBufferSource();
      node.buffer = buf;
      node.connect(live.gain);
      node.onended = () => live.nodes.delete(node);
      node.start(t);
      live.nodes.add(node);
      live.marks.push({ t, s: start / LIVE_RATE, len: len / LIVE_RATE });
      if (live.marks.length > 12) live.marks.shift();
      live.next = t + len / LIVE_RATE;
      live.at = start + len;
    }
  } catch (err) {
    console.warn("미리 듣기:", err);
  } finally {
    live.loading = false;
  }
}

/** 끝내고 듣던 자리를 돌려준다. 듣고 있지 않았으면 null */
function liveReset() {
  const was = live.on ? { n: live.n, sec: liveTime() } : null;
  live.turn++;
  live.nodes.forEach((x) => { x.onended = null; try { x.stop(); } catch (err) { /* 아직 시작하지 않은 조각 */ } });
  live.nodes.clear();
  live.ctx?.close();
  Object.assign(live, { job: null, rows: [], n: 0, on: false, ctx: null, gain: null, at: 0, next: 0, marks: [], loud: [] });
  liveShow();
  return was;
}

$("btn-live").addEventListener("click", liveToggle);
$("volume-slider").addEventListener("input", (e) => live.gain && (live.gain.gain.value = parseFloat(e.target.value) * LIVE_LEVEL));
audioEl.addEventListener("play", () => live.on && liveToggle()); // 다른 곡을 틀면 미리 듣기를 멈춘다
setInterval(() => { if (live.on) { livePump(); liveShow(); } }, 250);
