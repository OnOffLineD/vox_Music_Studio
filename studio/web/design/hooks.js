/* 뼈대(core.js)와 화면을 잇는 이름표. 시안은 HTML에 이름표만 붙이고 기능 코드를 쓰지 않는다.

   data-do="할일" 또는 "할일:값"   누르면 core.act의 그 일을 한다. 목록 안에서는 그 줄의 id가 값이 된다
   data-text="이름"                글자를 넣는다            data-field="이름"    적는 칸
   data-if="상태" "!상태"           그 상태일 때만 보인다      data-on="상태"       켜진 단추(aria-pressed)
   data-list="이름" + <template>   목록. 안쪽은 data-item, data-item-on, data-kids(번호 목록)
   data-seek                       누르거나 끌면 재생 위치가 바뀐다
   data-icon="이름"                 아이콘                  <html>의 data-tone, data-is   곡의 색 번호와 지금 상태 */

const ICONS = {
  play: '<path d="M8 5.2v13.6L19 12z" fill="currentColor" stroke="none"/>', pause: '<path d="M8.5 5.5v13M15.5 5.5v13" stroke-width="3"/>',
  prev: '<path d="M18 6 9.5 12 18 18zM6.5 6v12"/>', next: '<path d="m6 6 8.5 6L6 18zM17.5 6v12"/>', loop: '<path d="M4 11V9a3 3 0 0 1 3-3h12m0 0-3-3m3 3-3 3M20 13v2a3 3 0 0 1-3 3H5m0 0 3 3m-3-3 3-3"/>',
  star: '<path d="m12 4 2.4 5.2 5.6.7-4.1 3.9 1.1 5.6-5-2.8-5 2.8 1.1-5.6L4 9.9l5.6-.7z"/>', find: '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4 4"/>', plus: '<path d="M12 5v14M5 12h14"/>', x: '<path d="m6 6 12 12M18 6 6 18"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/>', split: '<path d="M4 12h5c4 0 3-6 7-6h4M9 12c4 0 3 6 7 6h4M9 12h11"/>', save: '<path d="M12 4v11m0 0-4-4m4 4 4-4M5 20h14"/>',
  reuse: '<path d="M4 12a8 8 0 1 0 2.6-5.9M4 4v4h4"/>', cut: '<circle cx="6" cy="6.5" r="2.5"/><circle cx="6" cy="17.5" r="2.5"/><path d="m8 8 12 9M8 16 20 7"/>', more: '<path d="M4 8h9M17 8h3M4 16h3M11 16h9"/><circle cx="15" cy="8" r="2"/><circle cx="9" cy="16" r="2"/>',
  sound: '<path d="M4 10v4h3l5 4V6L7 10zM16 9a4 4 0 0 1 0 6"/>', stop: '<rect x="6.5" y="6.5" width="11" height="11" rx="1.5" fill="currentColor" stroke="none"/>', list: '<path d="M4 7h16M4 12h16M4 17h10"/>', down: '<path d="m6 9 6 6 6-6"/>',
};
const icon = (n) => `<svg viewBox="0 0 24 24" width="1em" height="1em" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[n]}</svg>`;

function hook(core) {
  const { s, act } = core, root = document.documentElement;
  const all = (q, el = document) => el.querySelectorAll(q);
  const setText = (el, v) => { if (el.textContent !== v) el.textContent = v; };
  all("[data-icon]").forEach((el) => (el.innerHTML = icon(el.dataset.icon)));
  all("template").forEach((t) => all("[data-icon]", t.content).forEach((el) => (el.innerHTML = icon(el.dataset.icon))));

  const facts = (t) => [clock(t.dur), t.bpm && `${t.bpm} BPM`, t.key].filter(Boolean).join(" · ");
  const texts = () => {
    const t = core.track(), j = s.job, kin = core.groups().find((g) => g.picked)?.list || [], picked = s.plans.filter((p) => p.on).length;
    const making = core.onStage();
    return {
      title: making ? making.label : t?.base || "곡을 골라 주세요", nth: making ? "만드는 중 · " : kin.length > 1 ? `${kin.length}곡 중 ${kin.indexOf(t) + 1}번째 · ` : "", caption: t?.caption || "", facts: making ? facts(making) : t ? facts(t) : "", now: clock(making ? making.made * making.dur : s.t), total: clock((making || t)?.dur), left: `-${clock((t?.dur || 0) - s.t)}`, bpm: String(t?.bpm || ""), key: t?.key || "",
      count: String(s.tracks.length), stage: j ? j.stage : "", label: j ? j.label : "", pct: j ? `${Math.round(j.p * 100)}%` : "", heard: j?.made ? `· ${clock(j.made * j.dur)}까지 나옴` : "",
      said: s.said.text ? `Flash에 보내는 글: ${s.said.text}` : "", flash: s.flash ? "Flash 켜짐" : "Flash 꺼짐", make: picked ? `고른 계획${picked > 1 ? ` ${picked}개` : ""}로 만들기` : s.sung ? "노래 만들기" : "연주곡 만들기",
      note: s.note, source: s.real ? "내 곡으로 보는 시안" : "보기용 곡으로 보는 시안",
    };
  };
  const flags = () => ({
    playing: s.playing, making: s.job?.kind === "song", splitting: s.job?.kind === "split", busy: Boolean(s.job), split: s.split.has(s.picked), loop: s.loop, favOnly: s.favOnly, fav: Boolean(core.track()?.fav), flash: s.flash, sung: s.sung, more: s.more,
    said: Boolean(s.said.text), unknown: s.said.unknown.length > 0, plans: s.plans.length > 0, list: s.mode === "list", make: s.mode === "make", voice: s.mode === "voice", tags: Boolean(core.track()?.tags.length), none: !core.groups().length, heard: Boolean(s.job?.made),
  });
  const lists = {
    tracks: () => core.groups().map((g) => ({
      id: g.now.id, key: g.key, on: g.picked, title: g.now.base, facts: facts(g.now), brief: facts({ ...g.now, key: "" }), caption: g.now.caption, len: clock(g.now.dur), bpm: g.now.bpm || "", tune: g.now.key, tone: g.now.tone, fav: g.now.fav, many: g.list.length > 1, n: `${g.list.length}곡`, fresh: g.now.fresh,
      kids: g.list.length > 1 && s.open === g.key ? g.list.map((t, i) => ({ id: t.id, key: t.id, title: String(i + 1), on: t.id === s.picked, fav: t.fav, facts: facts(t) })) : [],
    })),
    tags: () => (core.track()?.tags || []).map((t) => ({ key: t, title: t })),
    unknown: () => s.said.unknown.map((t) => ({ key: t, title: t })),
    jobtags: () => (s.job?.tags || []).map((t) => ({ key: t, title: t })),
    plans: () => s.plans.map((p, i) => ({ id: p.id, key: p.id, title: `계획 ${i + 1}`, on: p.on, facts: facts(p), caption: p.tags.join(", ") })),
    lanes: () => LANES.map(([id, title]) => ({ id, key: id, title, on: !s.mute.has(id) })),
  };

  /** 있던 줄은 그대로 두고 자리만 옮긴다. 그래야 움직임이 이어진다 */
  function fill(box, items) {
    const tpl = box.querySelector(":scope > template"), old = new Map([...box.children].filter((c) => c.dataset.key !== undefined).map((c) => [c.dataset.key, c]));
    const was = box.dataset.flip !== undefined && old.size && !core.still.matches ? new Map([...old].map(([k, c]) => [k, c.getBoundingClientRect()])) : null;
    items.forEach((it, i) => {
      let el = old.get(String(it.key));
      const fresh = !el;
      if (fresh) el = tpl.content.firstElementChild.cloneNode(true);
      old.delete(String(it.key));
      Object.assign(el.dataset, { key: it.key, id: it.id ?? "", tone: it.tone ?? "" });
      el.style.setProperty("--i", i);
      el.classList.toggle("on", Boolean(it.on));
      if (el.matches("[data-press]")) el.setAttribute("aria-pressed", Boolean(it.on));
      const own = (q) => [el, ...all(q, el)].filter((x) => x.matches(q) && (x === el || !el.contains(x.closest("[data-kids]")))); // 안쪽 번호 목록의 것은 빼고
      own("[data-item]").forEach((x) => setText(x, String(it[x.dataset.item] ?? "")));
      own("[data-item-if]").forEach((x) => (x.hidden = !it[x.dataset.itemIf]));
      own("[data-item-on]").forEach((x) => { x.classList.toggle("on", Boolean(it[x.dataset.itemOn])); x.setAttribute("aria-pressed", Boolean(it[x.dataset.itemOn])); });
      const at = box.children[i + (tpl === box.firstElementChild ? 1 : 0)];
      if (at !== el) box.insertBefore(el, at || null);
      const kids = el.querySelector("[data-kids]");
      if (kids) { kids.hidden = !it.kids?.length; fill(kids, it.kids || []); }
      if (was && fresh) el.animate([{ opacity: 0, transform: "translateY(-10px)" }, { opacity: 1, transform: "none" }], { duration: 380, easing: "cubic-bezier(.2,.8,.2,1)" });
    });
    old.forEach((el) => el.remove());
    if (was) [...box.children].forEach((c) => {
      const a = was.get(c.dataset.key), b = a && c.getBoundingClientRect();
      if (a && (Math.abs(a.top - b.top) > 1 || Math.abs(a.left - b.left) > 1)) c.animate([{ transform: `translate(${a.left - b.left}px,${a.top - b.top}px)` }, { transform: "none" }], { duration: 420, easing: "cubic-bezier(.2,.8,.2,1)" });
    });
  }

  let due = false;
  function draw() {
    due = false;
    const t = texts(), f = flags(), yes = (q) => (q[0] === "!" ? !f[q.slice(1)] : f[q]);
    all("[data-list]").forEach((el) => fill(el, lists[el.dataset.list]()));
    all("[data-text]").forEach((el) => setText(el, t[el.dataset.text]));
    all("[data-if]").forEach((el) => { const show = el.dataset.if.split(" ").every(yes); if (el.hidden === show) el.hidden = !show; });
    all("[data-on]").forEach((el) => { el.classList.toggle("on", Boolean(yes(el.dataset.on))); el.setAttribute("aria-pressed", Boolean(yes(el.dataset.on))); });
    all("[data-field]").forEach((el) => { const v = el.dataset.field === "find" ? s.find : s.form[el.dataset.field]; if (el !== document.activeElement && el.value !== v) el.value = v; });
    all("[data-word]").forEach((el) => { const on = s.form.query.split(/[,\n]+/).some((w) => w.trim() === el.dataset.word); el.classList.toggle("on", on); el.setAttribute("aria-pressed", on); });
    root.dataset.tone = core.onStage() ? hash(s.job.label.toLowerCase()) % TONES : core.track()?.tone ?? 0;
    root.dataset.is = Object.keys(f).filter((k) => f[k]).join(" ");
  }
  const soon = () => { if (!due) { due = true; queueMicrotask(draw); } };
  core.on("tracks track play job form time wave", soon);

  let hide = 0;
  core.on("note", () => {
    soon();
    all("[data-note]").forEach((el) => { setText(el, s.note); el.classList.add("on"); });
    clearTimeout(hide);
    hide = setTimeout(() => all("[data-note]").forEach((el) => el.classList.remove("on")), 3600);
  });

  let shown = "";
  core.paint((g) => {
    root.style.setProperty("--p", g.p.toFixed(5));
    root.style.setProperty("--job", (g.job?.p || 0).toFixed(4));
    root.style.setProperty("--level", g.level.toFixed(3));
    const k = `${Math.floor(g.t)} ${Math.round((g.job?.p || 0) * 100)}`;
    if (k === shown) return;
    shown = k;
    const t = texts();
    all("[data-text=now],[data-text=left],[data-text=pct],[data-text=heard],[data-text=stage]").forEach((el) => setText(el, t[el.dataset.text]));
    if (g.job?.made && !root.dataset.is.includes("heard")) soon();
  });

  document.addEventListener("click", (e) => {
    const w = e.target.closest("[data-word]");
    if (w) return act.word(w.dataset.word);
    const el = e.target.closest("[data-do]");
    if (!el) return;
    const [name, value] = el.dataset.do.split(":");
    act[name](value ?? el.closest("[data-id]")?.dataset.id);
  });
  document.addEventListener("input", (e) => { const n = e.target.dataset?.field; if (n) act.set(n, e.target.value); });
  all("[data-seek]").forEach((el) => {
    const go = (e) => { const r = el.getBoundingClientRect(); act.seek((e.clientX - r.left) / r.width); };
    el.addEventListener("pointerdown", (e) => { el.setPointerCapture(e.pointerId); go(e); });
    el.addEventListener("pointermove", (e) => {
      if (el.hasPointerCapture(e.pointerId)) go(e);
      const r = el.getBoundingClientRect(), f = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
      el.style.setProperty("--at", f);              // 가리킨 곳의 시간. 모양은 시안의 CSS가 정한다
      el.dataset.at = clock(f * core.length());
    });
  });
  document.addEventListener("keydown", (e) => {
    if (e.target.matches("input:not([type=range]), textarea, select")) return e.key === "Escape" && e.target.blur();
    if (e.code === "Space" && !e.target.matches("button, a, summary")) { e.preventDefault(); act.toggle(); }
    else if (e.key === "ArrowRight" && !e.target.matches("input")) act.nudge(5);
    else if (e.key === "ArrowLeft" && !e.target.matches("input")) act.nudge(-5);
    else if (e.key === "/") { e.preventDefault(); document.querySelector("[data-field=find]")?.focus(); }
  });
}

/** 화면 배율에 맞는 캔버스. 크기가 바뀌면 다시 그린다 */
function canvas(el, core) {
  const c = el.getContext("2d"), size = { w: 0, h: 0 };
  new ResizeObserver(() => {
    const d = Math.min(2, devicePixelRatio || 1);
    Object.assign(size, { w: el.clientWidth, h: el.clientHeight });
    el.width = size.w * d;
    el.height = size.h * d;
    c.setTransform(d, 0, 0, d, 0, 0);
    core.wake(200);
  }).observe(el);
  return [c, size];
}
