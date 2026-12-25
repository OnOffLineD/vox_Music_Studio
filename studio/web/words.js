/* 단어장: 곡 설명의 한국어를 어떤 영어로 보낼지 보고, 더하고, 고친다. 바꾸는 일은 서버의 words.py가 한다 */

const dict = { base: [], words: [], quick: false };
const same = (a, b) => a.replace(/\s/g, "") === b.replace(/\s/g, "");

/** 적은 설명 아래의 모르는 말. 누르면 그 말을 단어장에 넣는 창이 열린다 */
function dictChips(list) {
  return list.map((w) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "word-chip";
    b.textContent = w;
    b.title = "눌러서 이 말을 어떤 영어로 보낼지 정하기";
    b.addEventListener("click", () => dictOpen(w));
    return b;
  });
}

async function dictOpen(ko = "") {
  dict.quick = !!ko;                                         // 설명에서 온 말은 넣고 나면 바로 돌아간다
  $("dict-find").value = "";
  if (!(await dictLoad())) return;
  $("dict-modal").classList.remove("hidden");
  dictFill(ko);
}

async function dictLoad() {
  try {
    const r = await apiFetch("/api/words");
    Object.assign(dict, { base: r.base, words: r.words });
    $("dict-bad").textContent = r.bad.length ? `읽지 못한 줄이 있습니다.\n${r.bad.join("\n")}` : "";
    $("dict-bad").classList.toggle("hidden", !r.bad.length);
    $("dict-file").textContent = `내가 넣은 말은 ${r.file}에 저장됩니다. 메모장으로 고쳐도 되고, 저장하면 바로 적용됩니다.`;
    dictShow();
    return true;
  } catch (err) {
    showToast(err.status === 404 || err.status === 405 ? "스튜디오를 껐다 켜면 단어장을 쓸 수 있습니다." : err.message, "error", 7000);
    return false;
  }
}

/** 고칠 말을 위 칸에 올린다. 이미 있는 말이면 지금 영어도 함께 */
function dictFill(ko) {
  const now = dict.words.find((w) => same(w.ko, ko)) || dict.base.find((w) => same(w.ko, ko));
  $("dict-ko").value = ko;
  $("dict-en").value = now?.en || "";
  $(ko ? "dict-en" : "dict-ko").focus();
}

function dictShow() {
  const find = $("dict-find").value.trim().toLowerCase();
  const hit = (w) => !find || w.ko.includes(find) || w.en.toLowerCase().includes(find);
  const row = (w, own) => `<span class="dict-word${own ? " own" : ""}"><button type="button" data-ko="${escapeHtml(w.ko)}" title="눌러서 고치기">${escapeHtml(w.ko)} <em>${escapeHtml(w.en || "(뺌)")}</em></button>${
    own ? `<button type="button" class="dict-drop" data-drop="${escapeHtml(w.ko)}" aria-label="${escapeHtml(w.ko)} 지우기" title="지우기">${ico("x")}</button>` : ""}</span>`;
  const group = (name, list, own) => (list.length ? `<h3>${escapeHtml(name)} <small>${list.length}</small></h3><div class="dict-words">${list.map((w) => row(w, own)).join("")}</div>` : "");
  const base = dict.base.filter((w) => hit(w) && !dict.words.some((m) => same(m.ko, w.ko)));
  $("dict-list").innerHTML = group("내가 넣은 말", dict.words.filter(hit), true) +
    [...new Set(base.map((w) => w.kind))].map((k) => group(k, base.filter((w) => w.kind === k))).join("") || '<p class="hint">찾는 말이 없습니다. 위에 적어 넣으면 됩니다.</p>';
}

/** en이 null이면 지운다 */
async function dictPut(ko, en) {
  try {
    await apiFetch("/api/words", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ko, en }) });
  } catch (err) {
    showToast(err.message, "error", 7000);
    return false;
  }
  await dictLoad();
  Object.keys(SAID).forEach(said);                           // 적어 둔 설명에 바로 적용된 것을 보여 준다
  return true;
}

(function bindDict() {
  const modal = $("dict-modal");
  const close = () => modal.classList.add("hidden");
  document.querySelectorAll(".open-dict").forEach((b) => b.addEventListener("click", () => dictOpen()));
  $("btn-close-dict").addEventListener("click", close);
  modal.addEventListener("click", (e) => e.target === modal && close());
  $("dict-find").addEventListener("input", dictShow);
  $("dict-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const ko = $("dict-ko").value.trim();
    const en = $("dict-en").value.trim();
    if (!(await dictPut(ko, en))) return;
    showToast(en ? `단어장에 넣었습니다: ${ko} → ${en}` : `단어장에 넣었습니다: ${ko} (알리지 않고 뺌)`, "success");
    if (dict.quick) close();
    else dictFill("");
  });
  $("dict-list").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (b?.dataset.drop) dictPut(b.dataset.drop, null);
    else if (b) { dict.quick = false; dictFill(b.dataset.ko); }
  });
  $("btn-dict-open-file")?.addEventListener("click", async () => {
    try {
      const r = await apiFetch("/api/words/open", { method: "POST" });
      showToast(r.opened ? "단어장.txt를 열었습니다. 수정 후 저장하면 바로 적용됩니다." : r.file, r.opened ? "success" : "info", 7000);
    } catch (err) {
      showToast(err.message, "error", 7000);
    }
  });
})();
