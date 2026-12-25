/* 새 버전 알림. GitHub에 새 버전이 있으면 위쪽에 단추가 나오고, 눌러서 받는다. 찾고 받는 일은 서버(update.py)가 한다 */

function updateShow(s) {
  const packs = s.restart && s.packages;
  $("btn-update").classList.toggle("hidden", !s.new && !s.restart);
  $("update-label").textContent = s.restart ? "다시 켜면 적용" : "새 버전";
  $("btn-update-go").classList.toggle("hidden", !s.new || Boolean(s.stuck));
  $("update-list").replaceChildren(...[...(s.titles || []), ...(s.exe ? ["새 앱 창(AI Music Studio.exe)"] : [])].map((t) => Object.assign(document.createElement("li"), { textContent: t })));
  $("update-hint").classList.toggle("hidden", Boolean(s.restart || s.stuck));
  $("update-text").textContent = packs ? "받았습니다. 쓰는 패키지도 바뀌었으니 스튜디오를 닫고 update_studio.bat을 한 번 실행해 주세요."
    : s.restart ? "받았습니다. 스튜디오를 닫았다 다시 켜면 적용됩니다."
    : s.stuck || "GitHub에 새 버전이 있습니다.";
}

async function updateLook() {
  try {
    updateShow(await apiFetch("/api/update"));
  } catch (err) {
    console.warn(err); // 연결하지 못한 것은 알리지 않는다. 다음에 켤 때 다시 찾는다
  }
}

(function bindUpdate() {
  const modal = $("update-modal");
  const go = $("btn-update-go");
  $("btn-update").addEventListener("click", () => modal.classList.remove("hidden"));
  $("btn-close-update").addEventListener("click", () => modal.classList.add("hidden"));
  modal.addEventListener("click", (e) => e.target === modal && modal.classList.add("hidden"));
  go.addEventListener("click", async () => {
    go.disabled = true;
    go.textContent = "받는 중...";
    try {
      const s = await apiFetch("/api/update", { method: "POST" });
      updateShow(s);
      showToast($("update-text").textContent, "success", 12000);
    } catch (err) {
      showToast(err.message, "error", 9000);
    }
    go.disabled = false;
    go.textContent = "받기";
  });
  window.addEventListener("load", () => setTimeout(updateLook, 1500)); // 곡을 먼저 보여 준다
  setInterval(updateLook, 3600000);
})();
