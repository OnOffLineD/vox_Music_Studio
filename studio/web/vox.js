/* VOX 보컬 탭: 반주 + 가사 -> VOX Factory 초안. app.js의 $, state, apiFetch, pollJob, showToast를 같이 쓴다 */

const vox = {
  p: null, // 서버가 준 작업 내용
  choice: [], // 줄마다 고른 안
  edit: 0, // 고치고 있는 줄
  tap: null, // 위치 찍기
  playing: "", // 지금 듣는 것
  saveTimer: 0,
};

const voxPost = (path, body) =>
  apiFetch(`/api/vox/${path}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

const PART_KO = { intro: "전주", verse: "절", "pre-chorus": "후렴 앞", chorus: "후렴", "post-chorus": "후렴 뒤", bridge: "브리지", interlude: "간주", outro: "끝" };
const VOX_MARK = /^\s*[[(]\s*\d[^\])]*[\])]\s*/;
const isHeading = (l) => /^\s*(#|\[\s*(?!\d)[^\]]+\]\s*$)/.test(l);

// ----------------------------- 작업 실행 -----------------------------

async function voxRun(path, body, done) {
  if (document.body.classList.contains("busy")) return false;
  if (path !== "analyze" || body.name) voxStop();
  try {
    const { job_id } = body instanceof FormData ? await apiFetch(`/api/vox/${path}`, { method: "POST", body }) : await voxPost(path, body);
    const res = await pollJob(job_id);
    voxShow(res);
    if (done) showToast(done, "success");
    return res || true;
  } catch (err) {
    showToast(err.message, err.cancelled ? "info" : "error", 7000);
    return false;
  }
}

/** 듣던 파일을 놓아준다. Windows는 재생 중인 파일을 바꾸지 못한다 */
function voxStop() {
  if (!audioEl.src) return;
  audioEl.pause();
  if (audioEl.src.includes("/api/vox/")) {
    audioEl.removeAttribute("src");
    audioEl.load();
    state.mainPeaks = null;
    drawMainWaveform();
    $("btn-play").textContent = "▶";
    $("time-current").textContent = $("time-total").textContent = "0:00";
  }
  voxMark("");
}

function voxMark(key) {
  vox.playing = key;
  document.querySelectorAll("#vox-panel [data-play]").forEach((b) => (b.textContent = b.dataset.play === key && !audioEl.paused ? "⏸" : "▶"));
  const line = key.split(":")[1];
  document.querySelectorAll(".vox-line").forEach((r) => r.classList.toggle("playing", Boolean(line) && r.dataset.line === line));
}

/** 위쪽 플레이어로 듣기 */
async function voxPlay(key, url, title, sub, from = 0, auto = true) {
  if (key && vox.playing === key && audioEl.src) {
    if (audioEl.paused) audioEl.play().catch(() => {});
    else audioEl.pause();
    return;
  }
  state.activeTrack = null;
  ["btn-stage-reuse", "btn-stage-retake", "btn-stage-vox"].forEach((id) => ($(id).disabled = true));
  $("btn-stage-download").classList.add("disabled");
  $("stage-title").textContent = title;
  $("stage-caption").textContent = sub;
  $("stage-cover").style.background = hashGradient(title);
  $("stage-badges").innerHTML = "";
  $("stage-lyrics-text").textContent = vox.p?.lyrics || "";
  $("waveform-empty").classList.add("hidden");
  state.mainPeaks = null;
  drawMainWaveform();
  audioEl.src = url;
  audioEl.load();
  audioEl.playbackRate = parseFloat($("playback-rate").value) || 1;
  if (from) audioEl.addEventListener("loadedmetadata", () => (audioEl.currentTime = from), { once: true });
  vox.playing = key;
  if (auto) audioEl.play().catch(() => {});
  const { peaks } = await extractPeaks(url, 200);
  if (audioEl.src.endsWith(url)) {
    state.mainPeaks = peaks;
    drawMainWaveform();
  }
}

function voxPlayBacking(from = 0, auto = true) {
  const p = vox.p;
  if (!p?.source_url) return showToast("이 작업에는 원래 반주 파일이 없습니다.", "error");
  if (vox.playing === "backing" && audioEl.src) {
    audioEl.currentTime = from;
    if (auto) audioEl.play().catch(() => {});
    return;
  }
  voxPlay("backing", p.source_url, p.title, "반주 · 여기서 가사 위치를 찍을 수 있습니다", from, auto);
}

async function voxListen(which, line) {
  const key = `${which}:${line}`;
  if (vox.playing === key && audioEl.src) return voxPlay(key);
  try {
    const l = (which ? vox.p.variants[which] : vox.p.chosen).lines[line - 1];
    const { url } = await voxPost("listen", { name: vox.p.name, line, which });
    voxPlay(key, url, `${line}번 줄${which ? ` · ${which} ${vox.p.variants[which].label}` : ""}`, l.text);
  } catch (err) {
    showToast(err.message, "error");
  }
}

// ----------------------------- 위치 계산 -----------------------------

/** 반주의 초 -> 마디와 박 */
function voxAt(sec) {
  const a = vox.p?.analysis;
  if (!a) return null;
  let lo = 0;
  let hi = a.grid.length - 1;
  while (hi - lo > 1) {
    const m = (lo + hi) >> 1;
    if (a.grid[m] <= sec) lo = m;
    else hi = m;
  }
  const i = Math.min(sec - a.grid[lo] <= a.grid[hi] - sec ? lo : hi, a.bars * a.per - 1);
  return { bar: Math.floor(i / a.per) + 1, beat: (i % a.per) + 1 };
}
const voxStamp = (q) => `[${q.bar}${q.beat > 1 ? `.${q.beat}` : ""}]`;

function voxInsertNow() {
  if (vox.playing !== "backing") return showToast("먼저 위의 구간을 눌러 반주를 재생해 주세요.", "info");
  const ta = $("vox-lyrics");
  const s = ta.value.lastIndexOf("\n", ta.selectionStart - 1) + 1;
  const e = ta.value.indexOf("\n", s) < 0 ? ta.value.length : ta.value.indexOf("\n", s);
  const old = ta.value.slice(s, e);
  if (!old.trim() || isHeading(old)) return showToast("위치를 넣을 가사 줄을 눌러 주세요.", "info");
  const line = `${voxStamp(voxAt(audioEl.currentTime))} ${old.replace(VOX_MARK, "")}`;
  ta.setRangeText(line, s, e, "end");
  voxSave();
}

// ----------------------------- 들으면서 찍기 -----------------------------

function voxTapStart() {
  if (!vox.p?.source_url) return showToast("먼저 반주를 골라 주세요.", "error");
  const rows = $("vox-lyrics").value.split("\n");
  const idx = rows.map((l, i) => i).filter((i) => rows[i].trim() && !isHeading(rows[i]));
  if (!idx.length) return showToast("먼저 가사를 적어 주세요.", "error");
  vox.tap = { rows: [...rows], idx, at: [], was: $("vox-lyrics").value };
  $("vox-tap-box").classList.remove("hidden");
  $("vox-lyrics").disabled = true;
  voxPlayBacking(0);
  voxTapDraw();
  $("vox-tap-hit").focus();
  $("vox-tap-box").scrollIntoView({ block: "nearest" });
}

function voxTapDraw() {
  const t = vox.tap;
  if (!t) return;
  const clean = (k) => (t.idx[k] === undefined ? "" : t.rows[t.idx[k]].replace(VOX_MARK, ""));
  const k = t.at.length;
  $("vox-tap-line").textContent = clean(k) || "모두 찍었습니다";
  $("vox-tap-next").textContent = clean(k + 1) ? `다음: ${clean(k + 1)}` : "";
  $("vox-tap-count").textContent = `${k} / ${t.idx.length}줄`;
  $("vox-tap-undo").disabled = !k;
  const out = [...t.rows];
  t.idx.forEach((i, n) => (out[i] = n < k ? `${voxStamp(t.at[n])} ${out[i].replace(VOX_MARK, "")}` : out[i]));
  $("vox-lyrics").value = out.join("\n");
}

function voxTapHit() {
  const t = vox.tap;
  if (!t || t.at.length >= t.idx.length || vox.playing !== "backing") return;
  if (audioEl.paused) return audioEl.play().catch(() => {});
  const q = voxAt(audioEl.currentTime);
  const last = t.at[t.at.length - 1];
  if (last && (q.bar < last.bar || (q.bar === last.bar && q.beat <= last.beat))) {
    return showToast("앞 줄보다 뒤에서 눌러 주세요. 되감았다면 '하나 취소'를 누르세요.", "info");
  }
  t.at.push(q);
  voxTapDraw();
  if (t.at.length === t.idx.length) voxTapEnd(true);
}

function voxTapEnd(keep) {
  if (!vox.tap) return;
  if (!keep) $("vox-lyrics").value = vox.tap.was;
  vox.tap = null;
  $("vox-tap-box").classList.add("hidden");
  $("vox-lyrics").disabled = false;
  audioEl.pause();
  voxSave();
  if (keep) showToast("가사 위치를 넣었습니다. '세 가지 안 만들기'를 누르세요.", "success");
}

// ----------------------------- 반주 고르기 -----------------------------

async function voxUse(ref, title, metas = {}) {
  setMode("vox");
  const per = { 3: 3, 6: 3 }[parseInt(metas.timesignature, 10)] || 4;
  await voxRun("analyze", { ref, title, bpm_hint: metas.score_bpm || metas.bpm || null, per });
}

async function voxUpload(file) {
  if (!file) return;
  const ext = file.name.split(".").pop().toLowerCase();
  const form = new FormData();
  form.append("file", file);
  if (["mid", "midi", "ufdata", "abc"].includes(ext)) {
    await voxRun("import", form, "불러왔습니다.");
    return;
  }
  try {
    showToast("반주를 올리는 중...");
    const d = await apiFetch("/api/upload", { method: "POST", body: form });
    await voxUse(d.filename, d.original_name.replace(/\.[^.]+$/, ""));
  } catch (err) {
    showToast(`올리지 못했습니다: ${err.message}`, "error", 7000);
  }
}

async function voxOpen(name) {
  if (!name) return;
  voxStop();
  try {
    voxShow(await apiFetch(`/api/vox/projects/${encodeURIComponent(name)}`));
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function voxProjects() {
  try {
    const { projects } = await apiFetch("/api/vox/projects");
    const label = { chosen: "정함", draft: "안 고르는 중", ready: "가사 전" };
    $("vox-recent").innerHTML = `<option value="">이어서 할 작업 고르기 (${projects.length})</option>` +
      projects.map((p) => `<option value="${escapeHtml(p.name)}">${escapeHtml(p.title)} · ${label[p.state]}</option>`).join("");
    $("vox-recent").value = vox.p?.name || "";
  } catch (err) {
    console.warn(err);
  }
}

function voxSave() {
  clearTimeout(vox.saveTimer);
  if (!vox.p) return;
  const body = { name: vox.p.name, lyrics: $("vox-lyrics").value, range: voxRange() };
  vox.p.lyrics = body.lyrics;
  vox.saveTimer = setTimeout(() => voxPost("save", body).catch(() => {}), 600);
}

const voxRange = () => ($("vox-range").value === "custom" ? $("vox-range-custom").value.trim() : $("vox-range").value);

/** 위치가 없는 묶음을 곡의 구간에 맞춰 놓는다. 놓을 것이 없으면 처음부터 다시 놓을지 묻는다 */
async function voxPlace() {
  if (vox.tap) voxTapEnd(true);
  if (!vox.p) return showToast("먼저 반주를 골라 주세요.", "error");
  const lyrics = $("vox-lyrics").value;
  if (!lyrics.trim()) return showToast("가사를 먼저 적어 주세요.", "error");
  clearTimeout(vox.saveTimer); // 늦게 도는 자동 저장이 놓은 위치를 덮지 않게(서버가 대신 저장한다)
  let res = await voxRun("place", { name: vox.p.name, lyrics, fresh: false });
  if (res && !res.filled) {
    if (!confirm("모든 묶음에 위치가 있습니다.\n적힌 위치를 모두 지우고 곡의 구간에 맞춰 처음부터 다시 놓을까요?")) return;
    res = await voxRun("place", { name: vox.p.name, lyrics, fresh: true });
  }
  if (res?.filled) showToast([...(res.placed || []), "위치를 바꾸려면 묶음 첫 줄의 [마디]만 고치세요. 지우면 다시 자동으로 놓입니다."].join(" · "), "success", 12000);
}

async function voxDraft() {
  if (vox.tap) voxTapEnd(true);
  if (!vox.p) return showToast("먼저 반주를 골라 주세요.", "error");
  const lyrics = $("vox-lyrics").value.trim();
  if (!lyrics) return showToast("가사를 적어 주세요.", "error");
  if (vox.p.chosen && !vox.p.source?.score && !confirm("세 가지 안을 새로 만들면 지금 고치던 초안 대신 다시 고르게 됩니다. 계속할까요?\n(되돌리기로 지금 초안을 다시 불러올 수 있습니다)")) return;
  await voxRun("draft", { name: vox.p.name, lyrics, range: voxRange(), seed: parseInt($("vox-seed").value, 10) || 0 }, vox.p.source?.score ? "악보에 가사를 붙였습니다." : "세 가지 안을 만들었습니다. 들어보고 골라 주세요.");
}

function voxReanalyze() {
  if (!vox.p) return;
  const has = vox.p.chosen || Object.keys(vox.p.variants).length;
  if (has && !confirm("박자를 다시 잡으면 마디가 달라져 지금 초안은 '이전' 폴더로 옮겨집니다. 계속할까요?")) return;
  voxRun("analyze", {
    ref: vox.p.source?.ref || "", name: vox.p.name, bpm: parseFloat($("vox-bpm").value) || null,
    per: parseInt($("vox-per").value, 10), shift: parseInt($("vox-shift").value, 10),
  }, "박자를 다시 잡았습니다.");
}

// ----------------------------- 화면 그리기 -----------------------------

function voxShow(p) {
  const same = vox.p?.name === p.name;
  vox.p = p;
  if (!same) Object.assign(vox, { edit: 0, repick: false, cap: undefined });
  const vs = Object.keys(p.variants);
  const n = vs.length ? p.variants[vs[0]].lines.length : 0;
  if (!same || vox.choice.length !== n) vox.choice = Array(n).fill("A");
  document.body.classList.remove("vox-show-library");
  voxSwitch();
  voxLeft();
  voxPanel();
  voxProjects();
}

function voxSwitch() {
  const lib = document.body.classList.contains("vox-show-library");
  $("vox-tab-work").classList.toggle("active", !lib);
  $("vox-tab-lib").classList.toggle("active", lib);
}

function voxLeft() {
  const p = vox.p;
  const a = p?.analysis;
  $("vox-source").classList.toggle("hidden", !p);
  $("vox-after").classList.toggle("hidden", !p);
  if (!p) return;
  $("vox-source-name").textContent = p.title;
  const ta = $("vox-lyrics");
  if (!vox.tap && ta.value !== (p.lyrics || "")) {
    ta.value = p.lyrics || "";
    ta.setSelectionRange(0, 0);
    ta.scrollTop = 0;
  }
  const known = [...$("vox-range").options].some((o) => o.value === p.range);
  $("vox-range").value = known ? p.range : "custom";
  $("vox-range-custom").value = p.range;
  $("vox-range-custom").classList.toggle("hidden", known);
  $("vox-seed").value = p.seed || 0;
  $("vox-bpm").value = p.opts?.bpm || "";
  $("vox-per").value = p.opts?.per || a?.per || 4;
  $("vox-shift").value = p.opts?.shift || 0;
  const can = Boolean(p.source_url);
  if (state.mode === "vox") $("btn-generate").textContent = p.source?.score ? "🎤 악보에 가사 붙이기" : "🎤 세 가지 안 만들기";
  ["vox-tap-start", "vox-insert", "vox-reanalyze"].forEach((id) => ($(id).disabled = !can));
  $("vox-auto").disabled = !can || Boolean(p.source?.score); // 악보에서 온 노래는 위치가 악보에 있다
  if (!a) return;
  const drift = a.bpm_range && a.bpm_range[1] - a.bpm_range[0] > 3 ? ` <span>(원래 ${Math.round(a.bpm_range[0])}~${Math.round(a.bpm_range[1])}, 일정하게 폈습니다)</span>` : "";
  $("vox-facts").innerHTML = `${a.bpm} BPM${drift} · ${a.per}/4 · ${escapeHtml(a.key)} · ${a.bars}마디`;
  $("vox-unsure").classList.toggle("hidden", !a.unsure);
  $("vox-unsure").textContent = `첫 박이 확실하지 않습니다. 마디가 어긋나게 들리면 아래 '박자 고치기'에서 첫 박 밀기를 ${a.alt_shift}로 바꿔 보세요.`;
  $("vox-sections").innerHTML = can ? a.sections.map((s, i) =>
    `<button type="button" class="vox-section" data-i="${i}" title="여기부터 듣기">${s.from}–${s.to}마디 · ${s.part ? `${escapeHtml(s.part)} · ` : ""}${s.level}<small>${fmtTime(s.sec)} · ${escapeHtml(s.key)}</small></button>`).join("") : "";
}

/** 한 줄의 음을 작은 그림으로. words가 있으면 글자도 적는다 */
function voxRoll(line, lo, hi, words) {
  const per = vox.p.analysis.per * 480;
  const W = words ? 400 : 180;
  const H = words ? 44 : 30;
  const len = Math.max(line.bars * per, ...line.notes.map((n) => n[1]));
  const top = words ? 14 : 3;
  const x = (t) => (t / len) * W;
  const y = (k) => top + ((hi - k) / Math.max(1, hi - lo)) * (H - top - 6);
  let s = "";
  for (let t = per; t < len; t += per) s += `<line x1="${x(t)}" x2="${x(t)}" y1="0" y2="${H}" stroke="rgba(255,255,255,.12)"/>`;
  for (const [a, b, k, w] of line.notes) {
    s += `<rect x="${x(a).toFixed(1)}" y="${y(k).toFixed(1)}" width="${Math.max(2, x(b) - x(a) - 1.5).toFixed(1)}" height="4" rx="2" fill="#22d3ee"/>`;
    if (words) s += `<text x="${x(a).toFixed(1)}" y="10" font-size="10.5" fill="#cbd5e1">${escapeHtml(w)}</text>`;
  }
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" ${words ? 'style="height:44px"' : ""} aria-hidden="true">${s}</svg>`;
}

function voxKeys(...sets) {
  const ks = sets.flatMap((v) => v.lines.flatMap((l) => l.notes.map((n) => n[2])));
  return [Math.min(...ks), Math.max(...ks)];
}

const voxPos = (l) => `<button type="button" class="vox-pos" data-go="${l.n}" title="반주에서 이 위치 듣기">${l.n}. ${l.bar}마디${l.beat > 1 ? ` ${l.beat}박` : ""}<small>${fmtTime(l.sec)}</small></button>`;
const voxPart = (l) => (l.part ? `<div class="vox-part">${PART_KO[l.part] || escapeHtml(l.part)}</div>` : "");

function voxPanel() {
  const p = vox.p;
  const vs = p ? Object.keys(p.variants) : [];
  $("vox-title").textContent = p ? p.title : "VOX 보컬 초안";
  $("vox-warn").innerHTML = (p?.warnings || []).map((w) => `<li>${escapeHtml(w)}</li>`).join("");
  $("vox-undo").classList.toggle("hidden", !p?.can_undo);
  $("vox-folder").classList.toggle("hidden", !p);
  if (!p || (!p.chosen && !vs.length)) return voxEmpty();
  if (p.chosen && !vox.repick) return voxEditor();
  voxPicker(vs);
}

function voxEmpty() {
  const p = vox.p;
  $("vox-sub").textContent = p?.analysis ? `${p.analysis.bpm} BPM · ${p.analysis.bars}마디` : "";
  $("vox-downloads").innerHTML = "";
  $("vox-foot").classList.add("hidden");
  $("vox-body").innerHTML = `<div class="vox-empty"><strong>${p ? "이제 가사를 넣을 차례입니다" : "반주와 가사로 VOX Factory 초안을 만듭니다"}</strong><ol>
    <li>${p ? "반주를 분석했습니다." : "왼쪽에서 반주를 고릅니다. 라이브러리의 연주곡이나 내 파일을 쓸 수 있습니다."}</li>
    <li>가사를 한 줄에 한 소절씩 적고, 절과 후렴 사이는 빈 줄로 나눕니다. 위치는 비워 두면 곡의 구간에 맞춰 자동으로 놓습니다. <strong>자동으로 놓기</strong>로 미리 보고 고칠 수 있고, 직접 정하려면 <strong>들으면서 위치 찍기</strong>를 씁니다.</li>
    <li><strong>세 가지 안 만들기</strong>를 누르고 줄마다 마음에 드는 멜로디를 고릅니다.</li>
    <li>완성된 파일을 VOX Factory에 올려 목소리를 입힙니다.</li></ol></div>`;
}

function voxPicker(vs) {
  const p = vox.p;
  const [lo, hi] = voxKeys(...vs.map((k) => p.variants[k]));
  $("vox-sub").textContent = `${p.variants[vs[0]].lines.length}줄 · 음 높이를 그림으로 보여줍니다`;
  $("vox-downloads").innerHTML = "";
  const head = `<div class="vox-grid pick head"><span></span><span class="hint">▶ 듣기, 그림을 누르면 고르기</span>${vs.map((k) => {
    const v = p.variants[k];
    return `<div class="vox-variant"><strong>${k} ${v.label}</strong><small>${v.range.replace("~", "–")}</small><div class="vox-row">
      <button type="button" class="vox-play" data-play="${k}:" data-url="${v.preview || ""}" title="${k}안 전체 듣기">▶</button>
      <button type="button" class="btn btn-xs btn-secondary" data-all="${k}">전부 이걸로</button></div></div>`;
  }).join("")}</div>`;
  const rows = p.variants[vs[0]].lines.map((l, i) => `${voxPart(l)}<div class="vox-grid pick vox-line" data-line="${l.n}">${voxPos(l)}<span class="vox-text">${escapeHtml(l.text)}</span>${vs.map((k) => {
    const q = p.variants[k].lines[i];
    const on = vox.choice[i] === k;
    return `<div class="vox-cell ${on ? "on" : ""}"><button type="button" class="vox-play" data-play="${k}:${l.n}" title="${l.n}번 줄 ${k}안 듣기">▶</button>
      <button type="button" class="roll" data-pick="${k}" data-i="${i}" aria-pressed="${on}" title="${l.n}번 줄은 ${k}안으로">${q.notes.length ? voxRoll(q, lo, hi) : "음표 없음"}</button><span class="mark">${on ? "✓" : ""}</span></div>`;
  }).join("")}</div>`).join("");
  $("vox-body").innerHTML = head + rows;
  const cnt = vs.map((k) => [k, vox.choice.filter((c) => c === k).length]).filter((x) => x[1]).map(([k, n]) => `${k} ${n}줄`).join(", ");
  $("vox-foot").classList.remove("hidden");
  $("vox-foot").innerHTML = `<p>고른 안: ${cnt}</p><div class="vox-row">${p.chosen ? '<button type="button" class="btn btn-ghost btn-sm" id="vox-back">그만두기</button>' : ""}
    <button type="button" class="btn btn-primary btn-sm vox-act" id="vox-decide">고른 대로 정하기</button></div>`;
}

/** 곡 설명에서 목소리 이야기는 뺀다. 반주에 노래가 섞이지 않게 */
const voxNoVoice = (s) => (s || "").split(",").filter((x) => !/vocal|voice|sing|rap|보컬|목소리|노래/i.test(x)).join(",").trim();

function voxEditor() {
  const p = vox.p;
  const c = p.chosen;
  const [lo, hi] = voxKeys(c);
  const dup = {};
  c.lines.forEach((l) => (dup[l.text] = (dup[l.text] || 0) + 1));
  $("vox-sub").textContent = `${c.lines.length}줄 ${c.count}음절 · ${c.range.replace("~", "–")}`;
  const dl = (u, t, k) => (u ? `<a class="btn btn-sm ${k || "btn-secondary"}" href="${u}&dl=1" download>${t}</a>` : "");
  $("vox-downloads").innerHTML = `${c.preview ? `<button type="button" class="btn btn-sm btn-secondary" data-play-all="1">▶ 전체 듣기</button>` : ""}${p.guide_url ? '<button type="button" class="btn btn-sm btn-ghost" data-guide="1">Flash 노래 듣기</button>' : ""}
    ${dl(c.ufdata, "노래 파일 (.ufdata)", "btn-primary")}${dl(p.analysis.wav, `반주 (${p.analysis.bpm}bpm.wav)`)}${dl(c.mid, "MIDI")}
    ${Object.keys(p.variants).length ? '<button type="button" class="btn btn-sm btn-ghost" id="vox-repick">안 다시 고르기</button>' : ""}`;
  const rows = c.lines.map((l) => `${voxPart(l)}<div class="vox-grid edit vox-line" data-line="${l.n}">${voxPos(l)}
    <span class="vox-text">${escapeHtml(l.text)}</span>
    <div class="vox-cell"><button type="button" class="vox-play" data-play=":${l.n}" title="${l.n}번 줄 듣기">▶</button><span class="roll">${l.notes.length ? voxRoll(l, lo, hi, true) : "음표 없음"}</span></div>
    <div class="vox-tools">${[["again", "다른 멜로디"], ["higher", "높게"], ["lower", "낮게"], ["rhythm", "리듬"]].map(([k, t]) => `<button type="button" class="btn btn-xs btn-ghost vox-act" data-do="${k}" data-n="${l.n}">${t}</button>`).join("")}
    <button type="button" class="btn btn-xs btn-ghost vox-act" data-do="edit" data-n="${l.n}">고치기</button></div></div>${vox.edit === l.n ? voxLineForm(l) : ""}`).join("");
  $("vox-body").innerHTML = `<div class="vox-grid edit head hint"><span>위치</span><span>가사</span><span>멜로디</span><span>이 줄만 바꾸기</span></div>${rows}`;
  $("vox-foot").classList.remove("hidden");
  const multi = Object.values(dup).some((n) => n > 1);
  $("vox-foot").innerHTML = `${multi ? `<label class="toggle-chip"><input type="checkbox" id="vox-same" ${vox.same === false ? "" : "checked"}><span>가사가 같은 줄(후렴)도 같이 바꾸기</span></label>` : "<span></span>"}
    <div class="vox-row" style="gap:18px"><details class="vox-help" name="vox-help"><summary>VOX Factory에서 할 일</summary><div class="vox-pop"><ol>
      <li><strong>노래 파일</strong>을 업로드로 엽니다.</li>
      <li>${p.analysis.wav ? `<strong>반주 (${p.analysis.bpm}bpm.wav)</strong>를 끌어다 놓고 1마디에 맞춥니다. ` : ""}${voxOrigHint(p)}</li>
      <li>MIDI로 넣을 때는 VOX Factory의 BPM을 먼저 <strong>${p.analysis.bpm}</strong>에 맞춥니다. 노래 파일(.ufdata)에는 BPM이 들어 있습니다.</li>
      <li>보컬을 고르고 억양을 한국어로 바꾼 뒤 <strong>불러줘</strong>를 누릅니다.</li>
      <li>거기서 고친 내용을 여기서 이어 고치려면 MIDI로 추출해 <button type="button" class="btn btn-xs btn-secondary vox-act" id="vox-merge">이 초안에 합치기</button></li></ol></div></details>
    <details class="vox-help" name="vox-help"><summary>Flash로 반주 만들기</summary><div class="vox-pop">이 초안의 화음과 마디를 그대로 따르는 새 반주를 만듭니다. 멜로디는 바뀌지 않습니다.
      <textarea id="vox-back-cap" rows="2" placeholder="예: city pop, warm electric piano, clean guitar, 112 BPM">${escapeHtml(vox.cap ?? voxNoVoice(p.caption))}</textarea>
      <div class="vox-row" style="margin-top:8px"><button type="button" class="btn btn-sm btn-primary vox-act" id="vox-back-make">반주 만들기</button>
      <button type="button" class="btn btn-xs btn-ghost" data-score="1">반주용 악보 받기</button><button type="button" class="btn btn-xs btn-ghost" data-score="0">노래 악보 받기</button></div><div id="vox-score"></div>
      ${p.backings.length ? `<div class="vox-backings">${p.backings.map((b) => `<div class="vox-backing ${b.id === (p.backing || "orig") ? "on" : ""}"><span>${escapeHtml(b.label)}<small>${b.match === undefined ? "" : `화음 ${b.match}% 일치`}</small></span>${b.id === (p.backing || "orig") ? "쓰는 중" : `<button type="button" class="btn btn-xs btn-secondary vox-act" data-backing="${b.id}">이걸로</button>`}</div>`).join("")}</div>` : ""}</div></details></div>`;
}

/** 원래 반주(또는 Flash 노래) 파일을 그대로 쓸 때 놓을 자리 */
function voxOrigHint(p) {
  const o = p.analysis?.orig;
  const what = p.source?.song ? "Flash 노래(또는 거기서 뽑은 반주)" : "원래 반주 파일";
  const [eun, eul] = p.source?.song ? ["는", "를"] : ["은", "을"];
  if (!o) return p.analysis?.wav ? "박자를 일정하게 편 파일이라 원래 반주로는 어긋납니다." : "";
  if (o.cut) return `${what}${eun} 앞 ${o.cut}초를 잘라야 맞으니 위 파일을 쓰세요.`;
  const beat = Math.round(o.beat * 4) / 4;
  const drift = o.drift ? ` 빠르기가 조금 흔들리는 곡이라 최대 ${o.drift}초쯤 어긋나는 곳이 있습니다.` : "";
  if (o.bar === 1 && beat === 1) return `${what}도 그대로 1마디에 놓으면 맞습니다.${drift}`;
  return `${what}${eul} 그대로 쓰려면 <strong>${o.bar}마디 ${beat}박</strong>(${o.sec}초)에 놓아야 맞습니다. 곡이 마디 중간에서 시작하기 때문입니다.${drift}`;
}

const voxLineForm = (l) => `<form class="vox-editor" data-n="${l.n}"><label>가사<input type="text" name="text" value="${escapeHtml(l.text)}"></label>
  <label>시작 (마디.박)<input type="text" name="at" value="${l.bar}${l.beat > 1 ? `.${l.beat}` : ""}"></label>
  <label>반음<select name="tr">${[0, 12, 5, 2, 1, -1, -2, -5, -12].map((x) => `<option value="${x}">${x ? (x > 0 ? `+${x}` : x) : "그대로"}</option>`).join("")}</select></label>
  <button type="submit" class="btn btn-sm btn-primary vox-act">바꾸기</button>
  <button type="button" class="btn btn-sm btn-ghost vox-act" data-do="delete" data-n="${l.n}">줄 삭제</button></form>`;

function voxRevise(body, done) {
  return voxRun("revise", { name: vox.p.name, ...body }, done);
}

// ----------------------------- 연결 -----------------------------

function voxEnter(on) {
  document.body.classList.toggle("vox-mode", on);
  $("section-vox").classList.toggle("hidden", !on);
  if (on) {
    voxProjects();
    voxPanel();
    voxSwitch();
  } else if (vox.tap) voxTapEnd(false);
  requestAnimationFrame(drawMainWaveform);
}

(function bindVox() {
  $("vox-tab-work").addEventListener("click", () => { document.body.classList.remove("vox-show-library"); voxSwitch(); });
  const lib = () => { document.body.classList.add("vox-show-library"); voxSwitch(); };
  $("vox-tab-lib").addEventListener("click", lib);
  $("vox-from-lib").addEventListener("click", () => { lib(); showToast("곡을 누르고 위쪽의 '이 곡에 보컬'을 누르세요."); });
  $("vox-file").addEventListener("change", (e) => { voxUpload(e.target.files?.[0]); e.target.value = ""; });
  $("vox-upload").addEventListener("click", () => $("vox-file").click());
  $("vox-recent").addEventListener("change", (e) => voxOpen(e.target.value));
  $("btn-stage-vox").addEventListener("click", () => {
    const t = state.activeTrack;
    if (!t) return;
    const sung = t.score && !t.params?.instrumental && t.lyrics?.trim(); // Flash가 부른 노래: 악보의 멜로디로 시작한다
    if (!sung) return voxUse(t.id, t.title, t.metas || {});
    setMode("vox");
    voxRun("from-score", { ref: t.id, title: t.title, lyrics: t.lyrics, caption: t.params?.caption || t.caption || "" }, "악보의 멜로디로 초안을 만들었습니다.");
  });
  $("vox-lyrics").addEventListener("input", voxSave);
  $("vox-range").addEventListener("change", () => {
    const c = $("vox-range").value === "custom";
    $("vox-range-custom").classList.toggle("hidden", !c);
    if (!c) $("vox-range-custom").value = $("vox-range").value;
    voxSave();
  });
  $("vox-range-custom").addEventListener("change", voxSave);
  $("vox-insert").addEventListener("click", voxInsertNow);
  $("vox-reanalyze").addEventListener("click", voxReanalyze);
  $("vox-sections").addEventListener("click", (e) => {
    const b = e.target.closest("[data-i]");
    if (b) voxPlayBacking(vox.p.analysis.sections[b.dataset.i].sec);
  });
  document.querySelectorAll("[data-vox-head]").forEach((b) => b.addEventListener("click", () => {
    const ta = $("vox-lyrics");
    const at = ta.selectionStart;
    const pre = at && ta.value[at - 1] !== "\n" ? "\n\n" : "";
    ta.setRangeText(`${pre}# ${b.dataset.voxHead}\n`, at, ta.selectionEnd, "end");
    ta.focus();
    voxSave();
  }));

  // 찍기: 누르는 순간을 잡는다
  $("vox-tap-start").addEventListener("click", voxTapStart);
  $("vox-auto").addEventListener("click", voxPlace);
  const hit = $("vox-tap-hit");
  hit.addEventListener("pointerdown", (e) => { e.preventDefault(); hit.focus(); voxTapHit(); });
  hit.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); if (!e.repeat) voxTapHit(); } });
  $("vox-tap-undo").addEventListener("click", () => {
    const t = vox.tap;
    t.at.pop();
    const i = t.at.length ? (t.at[t.at.length - 1].bar - 1) * vox.p.analysis.per : 0;
    audioEl.currentTime = Math.max(0, vox.p.analysis.grid[i]);
    audioEl.play().catch(() => {});
    voxTapDraw();
    hit.focus();
  });
  $("vox-tap-done").addEventListener("click", () => voxTapEnd(true));
  $("vox-tap-cancel").addEventListener("click", () => voxTapEnd(false));

  $("vox-undo").addEventListener("click", () => { vox.repick = false; voxRun("undo", { name: vox.p.name }, "바로 전 상태로 되돌렸습니다."); });
  $("vox-folder").addEventListener("click", async () => {
    try {
      const r = await voxPost("open", { name: vox.p.name });
      if (!r.opened) showToast(r.folder, "info", 8000);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  const merge = document.createElement("input");
  merge.type = "file";
  merge.accept = ".mid,.midi,.ufdata";
  merge.addEventListener("change", () => {
    const f = merge.files?.[0];
    merge.value = "";
    if (!f) return;
    const form = new FormData();
    form.append("file", f);
    form.append("name", vox.p.name);
    voxRun("import", form, "손본 내용을 합쳤습니다.");
  });

  $("vox-panel").addEventListener("click", async (e) => {
    const q = (s) => e.target.closest(s);
    let b;
    if ((b = q("[data-play]"))) {
      const [which, line] = b.dataset.play.split(":");
      if (line) voxListen(which, parseInt(line, 10));
      else voxPlay(b.dataset.play, b.dataset.url, `${vox.p.title} · ${which}안`, "미리듣기 · 노래 없는 긴 구간은 건너뜁니다");
    } else if (q("[data-play-all]")) voxPlay("all:", vox.p.chosen.preview, vox.p.title, "미리듣기 · 노래 없는 긴 구간은 건너뜁니다");
    else if ((b = q("[data-go]"))) {
      const l = (vox.p.chosen && !vox.repick ? vox.p.chosen : Object.values(vox.p.variants)[0]).lines[b.dataset.go - 1];
      voxPlayBacking(Math.max(0, vox.p.analysis.grid[(l.bar - 1) * vox.p.analysis.per + l.beat - 1]));
    } else if ((b = q("[data-pick]"))) {
      vox.choice[b.dataset.i] = b.dataset.pick;
      voxKeep(() => voxPanel());
    } else if ((b = q("[data-all]"))) {
      vox.choice = vox.choice.map(() => b.dataset.all);
      voxKeep(() => voxPanel());
    } else if (q("#vox-decide")) {
      const was = vox.repick;
      vox.repick = false;
      if (!(await voxRun("pick", { name: vox.p.name, choice: vox.choice }, "초안을 정했습니다. 줄마다 더 고칠 수 있습니다."))) vox.repick = was;
    } else if (q("#vox-repick")) { vox.repick = true; voxPanel(); }
    else if (q("#vox-back")) { vox.repick = false; voxPanel(); }
    else if (q("#vox-merge")) merge.click();
    else if (q("[data-guide]")) voxPlay("guide", vox.p.guide_url, vox.p.title, "Flash가 부른 원래 노래");
    else if ((b = q("[data-backing]"))) voxRun("backing/use", { name: vox.p.name, id: b.dataset.backing }, "반주를 바꿨습니다.");
    else if (q("#vox-back-make")) {
      const caption = $("vox-back-cap").value.trim();
      if (!caption) showToast("어떤 반주인지 설명을 적어 주세요.", "error");
      else if (await flashEnsure()) await voxRun("backing", { name: vox.p.name, caption }, "반주를 만들어 마디를 맞췄습니다. 전체 듣기로 확인해 주세요.");
      flashRefresh();
    }
    else if ((b = q("[data-score]"))) {
      try {
        const r = await voxPost("score", { name: vox.p.name, backing: b.dataset.score === "1" });
        const cmd = r.text.split("\n").find((x) => x.startsWith("실행 "))?.slice(3) || "";
        $("vox-score").innerHTML = `<div class="vox-row" style="margin-top:8px">${r.files.map((f) => `<a class="btn btn-xs btn-secondary" href="${f.url}&dl=1" download>${escapeHtml(f.name)}</a>`).join("")}</div><code>${escapeHtml(cmd)}</code>`;
      } catch (err) {
        showToast(err.message, "error");
      }
    } else if ((b = q("[data-do]"))) {
      const line = parseInt(b.dataset.n, 10);
      const k = b.dataset.do;
      const same = $("vox-same") ? $("vox-same").checked : false;
      vox.same = same;
      if (k === "edit") { vox.edit = vox.edit === line ? 0 : line; voxKeep(() => voxPanel()); }
      else if (k === "delete") {
        if (confirm(`${line}번 줄을 지울까요? (되돌리기로 살릴 수 있습니다)`)) { vox.edit = 0; voxKeep(() => voxRevise({ line, delete: true })); }
      } else await voxKeep(async () => { if (await voxRevise({ line, same, ...(k === "rhythm" ? { rhythm: true } : { melody: k }) })) voxListen("", line); });
    }
  });
  $("vox-panel").addEventListener("input", (e) => { if (e.target.id === "vox-back-cap") vox.cap = e.target.value; });
  $("vox-panel").addEventListener("change", (e) => { if (e.target.id === "vox-same") vox.same = e.target.checked; });
  $("vox-panel").addEventListener("submit", (e) => {
    e.preventDefault();
    const f = e.target;
    const line = parseInt(f.dataset.n, 10);
    const l = vox.p.chosen.lines[line - 1];
    const at = `${l.bar}${l.beat > 1 ? `.${l.beat}` : ""}`;
    const body = { line, same: $("vox-same")?.checked || false };
    if (f.text.value.trim() && f.text.value.trim() !== l.text) body.text = f.text.value.trim();
    if (f.at.value.trim() && f.at.value.trim() !== at) body.at = f.at.value.trim();
    if (f.tr.value !== "0") body.transpose = parseInt(f.tr.value, 10);
    if (!body.text && !body.at && !body.transpose) return showToast("바뀐 내용이 없습니다.", "info");
    if (body.text || body.at) body.same = false;
    voxKeep(async () => { if (await voxRevise(body, "바꿨습니다.")) { vox.edit = 0; voxPanel(); } });
  });

  const tick = () => {
    const on = state.mode === "vox" && vox.playing === "backing" && vox.p?.analysis;
    const q = on ? voxAt(audioEl.currentTime) : null;
    $("vox-now").textContent = q ? `지금 ${q.bar}마디 ${q.beat}박` : "";
    document.querySelectorAll(".vox-section").forEach((b) => {
      const s = vox.p.analysis.sections[b.dataset.i];
      b.classList.toggle("now", Boolean(q) && q.bar >= s.from && q.bar <= s.to);
    });
  };
  audioEl.addEventListener("timeupdate", tick);
  ["play", "pause", "ended"].forEach((x) => audioEl.addEventListener(x, () => voxMark(vox.playing)));
})();

/** 다시 그려도 보던 줄이 그대로 있게 */
async function voxKeep(fn) {
  const y = $("vox-body").scrollTop;
  await fn();
  $("vox-body").scrollTop = y;
}
