/* 레코드 그림: 곡의 파형이 판의 홈이 된다. 바늘이 바깥에서 안으로 들어가고, 곡을 만드는 동안에는 빈 판에 홈을 판다.
   여기서는 그리기만 한다. app.js의 stage와 "stage", "wave", "seek" 소식을 보고, 판을 누르면 seekTo를 부른다. 이 파일을 빼도 기능은 그대로 돈다 */

(function record() {
  const TAU = Math.PI * 2;
  const TURNS = 40; // 바늘이 도는 바퀴 수
  const IN = 0.36, OUT = 0.965; // 홈의 안쪽 끝과 바깥쪽 끝(판의 반지름을 1로)
  const FLAT = 0.04; // 아직 모르는 소리의 크기
  const FONT = '"Noto Sans KR", "Malgun Gothic", sans-serif';
  const box = $("table"), el = $("record"), c = el.getContext("2d");
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  const lerp = (a, b, k) => a + (b - a) * k;
  const ease = (x) => 1 - (1 - x) ** 4;

  let w = 0, h = 0, tone = "#c8451f";
  let shown = null; // 지금 판에 올린 것. 곡의 id 이거나 만드는 작업
  let disc = null, old = null, swap = 1; // 판, 나가는 판, 바뀐 정도(0~1)
  let wave = new Float32Array(WAVE).fill(FLAT), aim = wave;
  let turn = 0, spin = 0, arm = OUT + 0.12, lift = 1, cutAt = 0, hit = 0;
  let asked = 0, last = 0, until = 0;

  function wake(ms = 900) {
    until = Math.max(until, performance.now() + ms);
    asked ||= requestAnimationFrame(tick);
  }

  /** 움직일 것이 없으면 멈춘다. 그리는 중에 wake를 불러도 한 번만 예약한다 */
  function tick(now) {
    asked = 0;
    if (last && now - last < 11.5) return void (asked = requestAnimationFrame(tick)); // 240Hz 화면에서도 1초에 80번까지만 그린다
    const dt = Math.min(0.05, last ? (now - last) / 1000 : 0.016);
    last = now;
    paint(dt, now / 1000);
    if (!audioEl.paused || (stage.cut && !calm.matches) || now < until) asked ||= requestAnimationFrame(tick);
    if (!asked) last = 0;
  }

  /** 판 한 장의 홈. 파형 한 칸이 홈 한 토막이고, 소리가 클수록 굵고 밝고 많이 흔들린다 */
  function press(color) {
    const n = 900, e = document.createElement("canvas"), x = e.getContext("2d"), gap = (OUT - IN) / TURNS;
    e.width = e.height = n;
    x.translate(n / 2, n / 2);
    x.strokeStyle = color;
    for (let i = 0; i < WAVE; i++) {
      const v = wave[i];
      x.beginPath();
      for (let j = 0; j <= 14; j++) {
        const u = (i + j / 14) / WAVE, a = -u * TURNS * TAU, r = ((OUT - u * (OUT - IN) + Math.sin(u * TURNS * 71) * v * gap * 0.3) * n) / 2;
        x[j ? "lineTo" : "moveTo"](Math.cos(a) * r, Math.sin(a) * r);
      }
      x.globalAlpha = 0.28 + 0.72 * v;
      x.lineWidth = 0.7 + 2.1 * v;
      x.stroke();
    }
    return e;
  }

  /** 만드는 중인 곡의 모양. 미리 듣느라 받은 소리만 알고, 나머지는 고른 홈으로 둔다 */
  function cutWave(cut) {
    const loud = live.job === cut.id ? live.loud[cut.nth - 1] : null;
    const long = cut.goal?.duration || 120;
    const top = loud?.reduce((a, b) => Math.max(a, b), 0) || 1;
    return Float32Array.from({ length: WAVE }, (_, i) => {
      const v = loud?.[Math.floor((i / WAVE) * long * 10)];
      return v === undefined ? 0.3 : Math.pow(v / top, 0.8);
    });
  }

  function dot(x, y, r, color) {
    c.fillStyle = color;
    c.beginPath();
    c.arc(x, y, r, 0, TAU);
    c.fill();
  }

  /** angle만큼 돌린 판. u까지는 들은(또는 새긴) 홈이라 희다 */
  function plate(d, x, y, R, angle, u, color, texts) {
    c.save();
    c.translate(x, y);
    dot(R * 0.035, R * 0.05, R, "rgb(0 0 0 / .28)");
    dot(0, 0, R, "#151311");
    const ring = (img, from, to) => {
      if (!img || from <= to) return;
      c.save();
      c.beginPath();
      c.arc(0, 0, from * R, 0, TAU);
      c.arc(0, 0, to * R, 0, TAU, true);
      c.clip();
      c.rotate(angle);
      c.drawImage(img, -R, -R, R * 2, R * 2);
      c.restore();
    };
    const r = lerp(OUT, IN, u);
    ring(d?.heard, 1, r);
    if (!d?.cutting) ring(d?.plain, r, IN - 0.02);
    const shine = c.createConicGradient(-0.5, 0, 0);
    [[0, 0], [0.07, 0.2], [0.14, 0], [0.5, 0], [0.57, 0.14], [0.64, 0], [1, 0]].forEach(([p, a]) => shine.addColorStop(p, `rgb(255 255 255 / ${a})`));
    c.fillStyle = shine;
    c.beginPath();
    c.arc(0, 0, R * 0.99, 0, TAU);
    c.arc(0, 0, R * 0.32, 0, TAU, true);
    c.fill();
    c.rotate(angle);
    dot(0, 0, R * 0.31, "#f6f3ee");
    c.fillStyle = color;
    c.beginPath();
    c.arc(0, 0, R * 0.31, Math.PI, TAU);
    c.fill();
    c.textAlign = "center";
    c.fillStyle = "#fff";
    c.font = `900 ${R * 0.066}px ${FONT}`;
    c.fillText(texts[0].length > 9 ? `${texts[0].slice(0, 8)}…` : texts[0], 0, -R * 0.09);
    c.fillStyle = "#171412";
    c.font = `500 ${R * 0.042}px ${FONT}`;
    c.fillText(texts[1] || "", 0, R * 0.1);
    c.fillText(texts[2] || "", 0, R * 0.16);
    dot(0, 0, R * 0.018, color);
    c.restore();
  }

  const place = () => ({ x: w * (h < 360 && w > h * 1.2 ? 0.6 : 0.45), // 낮고 넓은 칸에서는 시간과 겹치지 않게 비켜 놓는다
     y: h * 0.5, R: Math.min(w * 0.42, h * 0.45, 560) });

  function paint(dt, now) {
    if (!w) return;
    const { x, y, R } = place();
    const cut = stage.cut;
    const quiet = calm.matches;
    const playing = !audioEl.paused;
    const at = audioEl.duration ? audioEl.currentTime / audioEl.duration : 0;

    // 파형이 자리 잡는 동안에만 판을 다시 찍는다
    if (cut) aim = cutWave(cut);
    let moved = 0;
    for (let i = 0; i < WAVE; i++) {
      const v = quiet ? aim[i] : lerp(wave[i], aim[i], 0.14);
      moved += Math.abs(v - wave[i]);
      wave[i] = v;
    }
    const off = disc ? wave.reduce((a, v, i) => a + Math.abs(v - disc.wave[i]), 0) : 1e9;
    if (!disc || disc.cutting !== Boolean(cut) || (off > 0.4 && now - disc.at > (cut ? 0.25 : 0.07)) || (off > 0.01 && moved < 0.01)) {
      disc = { plain: press("#6a645f"), heard: press("#fff"), wave: wave.slice(), cutting: Boolean(cut), at: now };
    }
    if (moved > 0.01) wake(200);

    cutAt = cut ? lerp(cutAt, Math.min(1, cut.made / (cut.goal?.duration || 1e9)), quiet ? 1 : 0.06) : 0;
    const level = wave[Math.min(WAVE - 1, Math.floor(at * WAVE))];
    hit = Math.max(hit * 0.88, playing && !quiet ? stage.beat?.[Math.floor(audioEl.currentTime * 50)] || 0 : 0);
    spin = lerp(spin, playing || live.on ? 1 : cut?.made ? 1.6 : 0, 0.05);
    turn += quiet ? 0 : dt * spin * Math.PI * (cut ? 1 : audioEl.playbackRate);
    swap = quiet ? 1 : Math.min(1, swap + dt / 0.75);
    if (swap < 1 || spin > 0.01) wake(200);

    c.clearRect(0, 0, w, h);
    const k = ease(swap);
    const u = cut ? cutAt : at;
    if (old && swap < 1) plate(old, x - (w + R) * k, y, R, turn - k * 3, 1, tone, ["", "", ""]);
    else old = null;
    const label = cut ? [cut.name || "새 곡", "만드는 중", cut.goal?.bpm ? `${cut.goal.bpm} BPM` : ""] : [baseOf(stage.title), ...stage.label];
    plate(disc, x + (w * 0.62 + R) * (1 - k), y, R * (1 + hit * 0.006), turn + (1 - k) * 3, u, tone, label);

    // 바늘
    const want = cut ? lerp(OUT, IN, cutAt) : playing || at > 0 ? lerp(OUT, IN, at) : OUT + 0.1;
    arm = quiet ? want : lerp(arm, swap < 1 ? OUT + 0.16 : want, 0.12);
    lift = quiet ? 0 : lerp(lift, (playing || cut) && swap === 1 ? 0 : 1, 0.12);
    if (Math.abs(arm - want) > 0.002 || (lift > 0.01 && lift < 0.99)) wake(200);
    const px = Math.min(w - R * 0.1, x + R * 1.02), py = Math.max(R * 0.12, y - R * 0.86);
    const a = 0.06 + Math.sin(now * 40) * 0.0012 * (playing && !quiet ? level : 0);
    const nx = x + Math.cos(a) * arm * R, ny = y + Math.sin(a) * arm * R;
    const dx = nx - px, dy = ny - py, L = Math.hypot(dx, dy) || 1;
    const ex = nx - (dx / L) * R * 0.15 - (dy / L) * R * 0.05, ey = ny - (dy / L) * R * 0.15 + (dx / L) * R * 0.05;
    const draw = (ox, oy, tube, head) => {
      c.save();
      c.translate(ox, oy);
      c.lineCap = c.lineJoin = "round";
      c.strokeStyle = tube;
      c.lineWidth = Math.max(4, R * 0.024);
      c.beginPath();
      c.moveTo(px - (dx / L) * R * 0.13, py - (dy / L) * R * 0.13);
      c.lineTo(px, py);
      c.lineTo(ex, ey);
      c.stroke();
      c.strokeStyle = head;
      c.lineWidth = Math.max(8, R * 0.055);
      c.beginPath();
      c.moveTo(ex, ey);
      c.lineTo(nx, ny);
      c.stroke();
      dot(px, py, R * 0.062, head);
      c.restore();
    };
    draw(5 + lift * 9, 8 + lift * 14, "rgb(0 0 0 / .3)", "rgb(0 0 0 / .3)");
    draw(0, -lift * 5, "#f3efe9", "#2a2623");
    dot(px, py - lift * 5, R * 0.026, "#f3efe9");
    if (cut?.made && !quiet) {
      for (let i = 0; i < 7; i++) {                        // 홈을 파며 나오는 부스러기
        const q = (now * 1.7 + i / 7) % 1;
        dot(nx + Math.sin(i * 9 + 1) * q * 46, ny + q * 70 - 26 * Math.sin(q * 3), 2.4 * (1 - q) + 0.6, `rgb(255 255 255 / ${1 - q})`);
      }
    }
  }

  window.addEventListener("stage", () => {
    tone = getComputedStyle(document.documentElement).getPropertyValue("--t").trim();
    const next = stage.cut || stage.id;
    if (next !== shown) {
      const same = stage.keep && typeof shown === "object" && !stage.cut; // 방금 새긴 판이면 그대로 두고 그 자리에서 듣는다
      if (disc && !same) {
        old = disc;
        swap = 0;
        disc = null;
        wave.fill(FLAT);
        aim = new Float32Array(WAVE).fill(FLAT);
      }
      cutAt = 0;
      shown = next;
    }
    wake(1600);
  });
  window.addEventListener("wave", () => {
    aim = stage.wave;
    wake(1600);
  });
  window.addEventListener("seek", () => wake());
  ["play", "pause", "seeked", "loadedmetadata"].forEach((x) => audioEl.addEventListener(x, () => wake()));
  calm.addEventListener("change", () => wake());

  // 판을 누르거나 끌면 그 자리의 홈으로 바늘을 옮긴다
  const drop = (e) => {
    const b = box.getBoundingClientRect(), { x, y, R } = place();
    const d = Math.hypot(e.clientX - b.left - x, e.clientY - b.top - y) / R;
    if (d > 0.3 && d < 1.12) seekTo((OUT - d) / (OUT - IN));
  };
  box.addEventListener("pointerdown", (e) => {
    box.setPointerCapture(e.pointerId);
    drop(e);
  });
  box.addEventListener("pointermove", (e) => box.hasPointerCapture(e.pointerId) && drop(e));

  new ResizeObserver(() => {
    const d = Math.min(2, devicePixelRatio || 1);
    w = el.clientWidth;
    h = el.clientHeight;
    el.width = w * d;
    el.height = h * d;
    c.setTransform(d, 0, 0, d, 0, 0);
    wake(200);
  }).observe(el);
})();
