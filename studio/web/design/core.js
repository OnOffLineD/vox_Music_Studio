/* 시안의 뼈대(헤드리스). 상태, 할 일, 소리의 신호만 있고 화면 요소, 배치, 색은 모른다.
   화면은 hooks.js의 이름표(data-*)로 붙고, 그림은 core.paint(fn)으로 받아 그린다.

   스튜디오에서 열면 /api/tracks의 실제 곡을 읽어 재생한다. 그 밖에는 보기용 곡을 쓴다.
   만들기, 스템 분리, 즐겨찾기, Flash 켜고 끄기는 흉내만 낸다. 서버에 아무것도 쓰지 않고 Flash를 부르지 않는다. */

const LANES = [["vocals", "목소리"], ["drums", "드럼"], ["bass", "베이스"], ["other", "그 밖의 악기"]];
const WAVE = 480;   // 곡 하나의 파형 칸 수
const TONES = 6;    // 곡마다 붙는 색 번호의 수. 어떤 색인지는 시안이 정한다

const clock = (s) => (s = Math.max(0, Math.floor(s || 0)), `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`);
const hash = (s) => [...s].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7);
const dice = (seed) => () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296);
const near = (a, b, k) => a + (b - a) * k;

/** 보기용 파형. 전주, 절, 후렴의 크기가 다르고 박마다 튄다 */
function shape(seed) {
  const r = dice(seed), part = [.34, .58, .62, .96, .6, 1, .92, .3], out = new Float32Array(WAVE);
  for (let i = 0; i < WAVE; i++) {
    const at = (i / WAVE) * part.length, k = Math.floor(at), into = Math.min(1, (at - k) * 6);
    out[i] = near(part[k - 1] ?? .1, part[k], into) * (.52 + .3 * r() + (i % 4 ? 0 : .18));
  }
  return out;
}

const SAMPLES = [
  ["새벽 첫차", "잔잔한 로파이, 피아노, 비 오는 분위기", 84, "D minor", 152, ["로파이", "피아노", "잔잔함"], 3],
  ["겨울 공원 안내", "따뜻한 신스, 맑은 종소리, 짧은 인트로", 120, "C major", 7, ["신스", "밝음"], 4],
  ["한강 드라이브", "시티팝, 슬랩 베이스, 신나는", 112, "A major", 188, ["시티팝", "베이스", "신남"], 2],
  ["늦은 답장", "어쿠스틱 발라드, 여성 보컬", 72, "G major", 214, ["발라드", "어쿠스틱 기타"], 1],
  ["유리 정원", "앰비언트, 현악, 몽환적", 66, "E minor", 176, ["앰비언트", "현악", "몽환"], 4],
  ["동네 한 바퀴", "통통 튀는 피아노, 우쿨렐레", 128, "F major", 96, ["피아노", "밝음"], 2],
  ["마지막 장면", "영화음악, 오케스트라, 웅장한", 92, "C minor", 203, ["영화음악", "오케스트라"], 1],
];
const KNOWN = { 로파이: "lo-fi", 재즈: "jazz", 앰비언트: "ambient", 시티팝: "city pop", 영화음악: "cinematic", 피아노: "piano", "어쿠스틱 기타": "acoustic guitar", 현악: "strings", 신스: "synth", 드럼: "drums", 잔잔한: "calm", 따뜻한: "warm", 신나는: "upbeat", 몽환적: "dreamy" };

/** share: 만드는 곡과 듣는 곡을 한 화면에 함께 보이는 시안. 만드는 동안에도 듣던 곡의 제목과 시간을 그대로 둔다 */
function makeStudio({ share = false } = {}) {
  const subs = {}, painters = [], still = matchMedia("(prefers-reduced-motion: reduce)");
  const on = (names, fn) => names.split(" ").forEach((n) => (subs[n] ??= []).push(fn));
  const tell = (...names) => names.forEach((n) => (subs[n] || []).forEach((fn) => fn(n)));

  const s = {
    real: false, tracks: [], picked: null, open: null, playing: false, t: 0, loop: false, find: "", favOnly: false,
    mode: "make", sung: false, more: false, flash: true, job: null, plans: [], split: new Set(), mute: new Set(), note: "", said: { text: "", unknown: [] },
    form: { query: "", title: "", lyrics: "", seconds: "", bpm: "", key: "", count: "1", volume: "0.8", rate: "1" },
  };
  const track = () => s.tracks.find((t) => t.id === s.picked) || null;
  const length = () => track()?.dur || 0;
  /** 무대에 보일, 만들고 있는 곡. 다른 곡을 듣는 중이면 무대를 빼앗지 않는다 */
  const onStage = () => (!share && s.job?.kind === "song" && !s.playing ? s.job : null);

  // ---------- 소리 ----------
  const audio = new Audio();
  let ctx, meter, gain, bins;
  function wire() {
    if (ctx) return ctx.resume();
    ctx = new AudioContext();
    meter = ctx.createAnalyser();
    meter.fftSize = 2048;
    gain = ctx.createGain();
    gain.gain.value = +s.form.volume;
    ctx.createMediaElementSource(audio).connect(meter).connect(gain).connect(ctx.destination);
    bins = new Uint8Array(meter.frequencyBinCount);
  }
  audio.addEventListener("ended", () => ended());

  function ended() {
    if (s.loop) return seek(0), play();
    s.playing = false;
    s.t = 0;
    wake();
    tell("play");
  }

  async function play() {
    if (!track()) return;
    if (track().url) {
      wire();
      await audio.play().catch(() => {});
    }
    s.playing = true;
    wake();
    tell("play");
  }
  function pause() {
    audio.pause();
    s.playing = false;
    wake();
    tell("play");
  }
  function seek(f) {
    s.t = Math.max(0, Math.min(1, f)) * length();
    if (track()?.url && audio.readyState) audio.currentTime = Math.min(s.t, (audio.duration || 1e9) - .05);
    wake();
    tell("time");
  }

  // ---------- 파형 ----------
  const waves = new Map();
  async function waveOf(t) {
    if (waves.has(t.id)) return waves.get(t.id);
    let w = shape(hash(t.id));
    if (t.url) {
      try {
        const raw = await (await fetch(t.url)).arrayBuffer();
        const x = (await new OfflineAudioContext(1, 1, 22050).decodeAudioData(raw)).getChannelData(0);
        const n = x.length / WAVE, top = new Float32Array(WAVE);
        for (let i = 0; i < WAVE; i++) {
          let sum = 0, c = 0;
          for (let j = Math.floor(i * n); j < (i + 1) * n; j += 3, c++) sum += x[j] * x[j];
          top[i] = Math.sqrt(sum / Math.max(1, c));
        }
        const max = Math.max(...top) || 1;
        w = top.map((v) => Math.pow(v / max, .8));
      } catch { /* 읽지 못하면 보기용 모양 */ }
    }
    waves.set(t.id, w);
    return w;
  }
  /** 나눈 줄마다의 모양. 시안용이라 원곡의 파형에서 꼴만 만든 것이다 */
  function laneWave(name, w = sig.wave) {
    const k = LANES.findIndex((l) => l[0] === name), r = dice(hash(name + s.picked));
    let gate = 1;
    return w.map((v, i) => {
      if (!(i % 24)) gate = r() > .28 ? 1 : .06;
      return [v * gate * (.6 + .4 * r()), v * (i % 4 ? .28 : 1), v * (.5 + .16 * Math.sin(i / 5)), v * (.42 + .3 * r())][k];
    });
  }

  // ---------- 그리기 신호 ----------
  const sig = { t: 0, p: 0, dt: 0, now: 0, level: 0, beat: 0, hit: 0, bands: new Float32Array(32), wave: new Float32Array(WAVE), job: null, song: null, playing: false, still: still.matches };
  let aim = sig.wave.slice(), until = 0, last = 0, asked = 0;
  function wake(ms = 1100) {
    until = Math.max(until, performance.now() + ms);
    asked ||= requestAnimationFrame(tick);
  }
  /** 움직일 것이 없으면 멈춘다. 가만히 있을 때는 아무것도 그리지 않는다 */
  function tick(now) {
    asked = 0;
    if (last && now - last < 11.5) return void (asked = requestAnimationFrame(tick)); // 240Hz 화면에서도 1초에 80번까지만 그린다
    const dt = Math.min(.05, last ? (now - last) / 1000 : .016);
    last = now;
    const real = s.playing && track()?.url;
    if (s.playing) {
      s.t = real ? audio.currentTime : s.t + dt * s.form.rate;
      if (!real && s.t >= length()) ended();
    }
    if (real && meter) meter.getByteFrequencyData(bins);
    const amp = sig.wave[Math.min(WAVE - 1, Math.floor((s.t / (length() || 1)) * WAVE))] || 0;
    const phase = ((s.t * (track()?.bpm || 100)) / 60) % 1;
    for (let i = 0; i < 32; i++) {
      let v = 0;
      if (real && meter) {
        const a = Math.floor(2 * Math.pow(300, i / 32)), b = Math.max(a + 1, Math.floor(2 * Math.pow(300, (i + 1) / 32)));
        for (let j = a; j < b; j++) v = Math.max(v, bins[j] / 255);
        v = Math.max(0, v * 1.25 - .25);
      } else if (s.playing) v = amp * (.45 + .55 * Math.abs(Math.sin(now / (170 + i * 23) + i * 1.7))) * (1 - i / 60) * (i < 8 ? .6 + .6 * (1 - phase) : 1);
      sig.bands[i] = near(sig.bands[i], v, v > sig.bands[i] ? .5 : .16);
    }
    const loud = sig.bands.reduce((a, b) => a + b) / 32, low = (sig.bands[1] + sig.bands[2] + sig.bands[3]) / 3;
    sig.hit = Math.max(sig.hit * .88, low - sig.low > .06 ? 1 : 0);
    sig.low = near(sig.low || 0, low, .3);
    Object.assign(sig, { t: s.t, p: length() ? s.t / length() : 0, dt, now: now / 1000, level: near(sig.level, loud, .25), beat: phase, playing: s.playing, job: s.job, song: onStage(), still: still.matches });
    for (let i = 0; i < WAVE; i++) sig.wave[i] = near(sig.wave[i], aim[i], still.matches ? 1 : .14);
    if (s.job) step(dt);
    painters.forEach((fn) => fn(sig));
    if (s.playing || s.job || now < until) asked ||= requestAnimationFrame(tick); // 그리는 쪽이 wake로 이미 예약했을 수 있다
    if (!asked) last = 0;
  }

  // ---------- 만들기(흉내) ----------
  function step(dt) {
    const j = s.job;
    j.at += dt;
    if (j.kind === "split") {
      j.p = Math.min(1, j.at / 4);
      j.stage = "소리를 넷으로 나누는 중";
      if (j.p >= 1) {
        s.split.add(j.track);
        s.job = null;
        tell("job", "track");
      }
      return;
    }
    const stage = j.at < 1.8 ? "계획을 세우는 중" : j.at < 4.5 ? "악보를 쓰는 중" : "소리를 만드는 중";
    j.p = j.at < 4.5 ? (j.at / 4.5) * .2 : .2 + Math.min(.8, (j.at - 4.5) / 15);
    j.made = Math.max(0, (j.p - .2) / .8);              // 소리가 나온 만큼. 0에서 1
    if (stage !== j.stage) {
      Object.assign(j, { stage, tags: j.at < 1.8 ? [] : j.words });
      tell("job");
    }
    if (j.p >= 1) finish(j);
  }
  function finish(j) {
    const made = [...Array(j.count)].map((_, i) => ({
      id: `made-${Date.now()}-${i}`, title: j.count > 1 ? `${j.label} #${i + 1}` : j.label, caption: j.caption, bpm: j.bpm, key: j.key, dur: j.dur, tags: j.words, score: true, fresh: true, lyrics: j.lyrics,
    })).map(dress);
    made.forEach((t, i) => waves.set(t.id, i ? shape(hash(t.id)) : j.wave));
    s.tracks.unshift(...made);
    s.job = null;
    tell("job", "tracks");
    if (!s.playing) pick(made[0].id);
    note(`${j.label}: 다 만들었습니다. 시안이라 소리는 나지 않습니다.`);
  }

  // ---------- 곡 ----------
  function dress(t) {
    const base = t.title.replace(/\s*#\d+$/, "").trim();
    return Object.assign(t, { base, tone: hash(base.toLowerCase()) % TONES });
  }
  function pick(id, start = false) {
    if (id === s.picked) return start && toggle();
    pause();
    Object.assign(s, { picked: id, t: 0, open: track()?.base.toLowerCase() });
    const t = track();
    s.open = t.base.toLowerCase();
    audio.removeAttribute("src");
    if (t.url) Object.assign(audio, { src: t.url, playbackRate: +s.form.rate });
    aim = new Float32Array(WAVE).fill(.04);
    waveOf(t).then((w) => {
      if (s.picked === id) aim = w;
      wake(1600);
      tell("wave");
    });
    tell("track", "tracks");
    if (start) play();
  }
  const seen = () => s.tracks.filter((t) => (!s.favOnly || t.fav) && (!s.find || `${t.title} ${t.caption} ${t.tags.join(" ")}`.toLowerCase().includes(s.find.toLowerCase())));
  /** 이름이 같은 곡을 한 묶음으로. '인트로 #1'부터 '#4'까지는 한 줄에 번호 넷으로 보인다 */
  function groups() {
    const g = new Map();
    seen().forEach((t) => g.set(t.base.toLowerCase(), [...(g.get(t.base.toLowerCase()) || []), t]));
    return [...g].map(([key, list]) => {
      const now = list.find((t) => t.id === s.picked) || list[0];
      return { key, list, now, picked: list.includes(track()) };
    });
  }

  function note(text) {
    s.note = text;
    tell("note");
  }

  let saying = 0;
  function say() {
    clearTimeout(saying);
    const text = s.form.query.trim();
    saying = setTimeout(async () => {
      if (!/[가-힣]/.test(text)) s.said = { text: "", unknown: [] };
      else if (s.real) {
        const r = await fetch("/api/describe", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) }).then((r) => r.json()).catch(() => null);
        if (r?.text) s.said = { text: r.changed ? r.text : "", unknown: r.unknown || [] };
      } else {
        const words = text.split(/[,\n]+/).map((w) => w.trim()).filter(Boolean);
        s.said = { text: words.filter((w) => KNOWN[w]).map((w) => KNOWN[w]).join(", "), unknown: words.filter((w) => !KNOWN[w] && /[가-힣]/.test(w)) };
      }
      tell("form");
    }, 260);
  }

  const words = () => s.form.query.split(/[,\n]+/).map((w) => w.trim()).filter(Boolean);
  const KEYS = ["C major", "G major", "A minor", "D major", "E minor", "F major"];

  // ---------- 화면이 부르는 것 ----------
  const act = {
    toggle: () => (s.playing ? pause() : play()),
    pick: (id) => pick(id, true),
    show: (id) => pick(id),
    next: () => hop(1),
    prev: () => (s.t > 3 ? seek(0) : hop(-1)),
    seek, nudge: (sec) => seek((s.t + +sec) / (length() || 1)),
    loop: () => { s.loop = !s.loop; tell("play"); },
    fav: (id) => { const t = s.tracks.find((x) => x.id === (id || s.picked)); if (t) t.fav = !t.fav; tell("tracks", "track"); },
    favOnly: () => { s.favOnly = !s.favOnly; tell("tracks"); },
    mode: (m) => { s.mode = m; tell("form"); },
    sung: () => { s.sung = !s.sung; tell("form"); },
    more: () => { s.more = !s.more; tell("form"); },
    flash: () => { s.flash = !s.flash; tell("form"); note(s.flash ? "Flash를 켰습니다(흉내)." : "Flash를 껐습니다(흉내)."); },
    word: (w) => {
      const list = words();
      s.form.query = (list.includes(w) ? list.filter((x) => x !== w) : [...list, w]).join(", ");
      tell("form");
      say();
    },
    plan() {
      s.plans = [];
      const mood = words().slice(0, 3);
      const add = (i) => {
        const r = dice(hash(s.form.query + i + Date.now()));
        s.plans.push({ id: `p${i}`, bpm: +s.form.bpm || 70 + Math.floor(r() * 70), key: s.form.key || KEYS[Math.floor(r() * 6)], dur: +s.form.seconds || 90 + Math.floor(r() * 110), tags: [...mood, ["드럼", "베이스", "패드", "종소리"][i]].filter(Boolean), on: false });
        tell("form");
        if (i < 3) setTimeout(add, 420, i + 1);
      };
      add(0);
    },
    planPick: (id) => { const p = s.plans.find((x) => x.id === id); if (p) p.on = !p.on; tell("form"); },
    planClose: () => { s.plans = []; tell("form"); },
    make() {
      if (s.job) return;
      const plan = s.plans.find((p) => p.on), r = dice(Date.now() >>> 0), list = words();
      s.flash = true;
      s.job = {
        kind: "song", at: 0, p: 0, made: 0, stage: "", tags: [], words: plan?.tags || list.slice(0, 5), label: s.form.title.trim() || list.slice(0, 2).join(" ") || "새 곡", caption: s.form.query, lyrics: s.sung ? s.form.lyrics : "",
        bpm: plan?.bpm || +s.form.bpm || 80 + Math.floor(r() * 50), key: plan?.key || s.form.key || KEYS[Math.floor(r() * 6)], dur: plan?.dur || +s.form.seconds || 120 + Math.floor(r() * 80),
        count: Math.max(+s.form.count, s.plans.filter((p) => p.on).length), wave: shape(Date.now() >>> 0),
      };
      s.plans = [];
      wake();
      tell("job", "form");
    },
    cancel: () => { s.job = null; wake(); tell("job"); note("멈췄습니다. 만들던 곡은 남지 않습니다."); },
    split() {
      if (!track() || s.job || s.split.has(s.picked)) return;
      s.job = { kind: "split", at: 0, p: 0, track: s.picked, label: track().base, stage: "소리를 넷으로 나누는 중", tags: [] };
      wake();
      tell("job");
    },
    lane: (name) => { s.mute.has(name) ? s.mute.delete(name) : s.mute.size < 3 && s.mute.add(name); wake(); tell("track"); },
    reuse() {
      const t = track();
      Object.assign(s.form, { title: t.title, query: t.caption, lyrics: t.lyrics || "", bpm: String(t.bpm || ""), key: t.key || "" });
      Object.assign(s, { mode: "make", sung: Boolean(t.lyrics) });
      tell("form");
      say();
      note("이 곡의 설정을 불러왔습니다.");
    },
    retake: () => note(`${clock(s.t)}까지는 그대로 두고 뒤를 새로 만듭니다(시안이라 만들지는 않습니다).`),
    voice: () => { s.mode = "voice"; tell("form"); },
    save: () => note("시안이라 받기는 하지 않습니다."),
    set(name, value) {
      if (name === "find") s.find = value;
      else s.form[name] = value;
      if (name === "volume" && gain) gain.gain.value = +value;
      if (name === "rate") audio.playbackRate = +value;
      if (name === "query") say();
      tell(name === "find" ? "tracks" : "form");
    },
  };
  function hop(d) {
    const list = seen(), i = list.findIndex((t) => t.id === s.picked);
    if (list.length) pick(list[(i + d + list.length) % list.length].id, s.playing);
  }

  async function start() {
    try {
      const { tracks } = await fetch("/api/tracks").then((r) => (r.ok ? r.json() : Promise.reject()));
      if (!tracks.length) throw 0;
      s.real = true;
      s.tracks = tracks.map((t) => dress({
        id: t.id, title: t.title, caption: t.caption || "", bpm: Math.round(t.metas?.bpm || 0), key: (t.metas?.keyscale || "").replace("♭", "b"), dur: t.duration || 0, url: t.audio_url, lyrics: t.lyrics || "",
        fav: Boolean(t.favorite), score: Boolean(t.score), old: Boolean(t.readonly), tags: (t.metas?.plan?.tags || []).slice(0, 5).map((x) => x.label),
      }));
    } catch {
      s.tracks = SAMPLES.flatMap(([title, caption, bpm, key, dur, tags, n], g) => [...Array(n)].map((_, i) => dress({ id: `s${g}-${i}`, title: n > 1 ? `${title} #${i + 1}` : title, caption, bpm: bpm + i, key, dur: dur + i * (dur > 20 ? 5 : 0), tags, score: true, fav: g === 2 && !i, lyrics: "" })));
    }
    Object.assign(s.form, { query: "잔잔한, 피아노, 따뜻한", lyrics: "[Verse 1]\n창문 너머 번지는 불빛\n조용히 하루를 접어 두고\n\n[Chorus]\n멀리서 네가 불러도\n나는 여기 서 있을게" });
    tell("tracks", "form");
    pick((s.tracks.find((t) => t.dur > 60) || s.tracks[0]).id);
    say();
  }

  return { s, on, act, start, track, length, onStage, groups, laneWave, wake, still, paint: (fn) => painters.push(fn) };
}
