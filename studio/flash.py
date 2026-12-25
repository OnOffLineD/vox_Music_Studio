"""ACE Music V1 Flash 연결. 설치된 서비스를 켜고 끄고, 로컬 HTTP API로 곡을 만든다.

API 설명: https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/API.md
그래픽 메모리를 쓰는 일(켜기)은 사용자가 눌렀을 때만 한다.
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

import flash_setup as setup
import words

PORTS = range(23765, 23785)
_open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open  # 프록시를 거치지 않는다
Progress = Optional[Callable[[float, str], None]]


FAILED = "Flash를 켜지 못했습니다. 그래픽 메모리를 쓰는 다른 프로그램을 끄거나 '메모리 절약'으로 바꿔 보세요.\n"


class FlashError(RuntimeError):
    pass


class Cancelled(FlashError):
    """사용자가 멈춘 것"""

    def __init__(self) -> None:
        super().__init__("만들기를 멈췄습니다.")


def _call(port: int, path: str, body: Any = None, timeout: float = 30) -> Any:
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers={"Content-Type": "application/json"} if data else {})
    try:
        with _open(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw) if "json" in (r.headers.get("Content-Type") or "") else raw
    except urllib.error.HTTPError as e:
        try:
            text = json.loads(e.read()).get("error")
        except Exception:  # noqa: BLE001
            text = None
        raise FlashError(f"Flash가 거절했습니다: {text or e}") from e
    except (OSError, ValueError) as e:
        raise FlashError("Flash와 연결이 끊어졌습니다. 설정에서 켜져 있는지 확인해 주세요.") from e


def _discard(port: int, sid: str) -> None:
    """만들다 만 조각을 Flash의 보관함에서 지운다. 완전히 멈춘 뒤에만 지워지고, 줄 선 곡은 차례가 온 뒤에야 멈춰지므로 될 때까지 다시 한다"""
    gone = 0
    for _ in range(300):
        for path, body in (("/api/library", {"action": "delete_song", "id": sid}), (f"/api/sessions/{sid}/stop", {})):
            try:
                _call(port, path, body)
                if body:
                    return
            except FlashError:
                pass
        if not _ours(port, 0.6):
            gone += 1
            if gone >= 3:
                return
        else:
            gone = 0
        time.sleep(2)


def _ours(port: int, timeout: float) -> bool:
    try:
        return _call(port, "/api/identity", timeout=timeout).get("service") == "acemusic"
    except (FlashError, AttributeError):
        return False


def _whole_flac(data: bytes) -> bool:
    """머리말에 전체 길이가 적혀 있는지"""
    return len(data) > 42 and data[:4] == b"fLaC" and (int.from_bytes(data[18:26], "big") & ((1 << 36) - 1)) > 0


def _key(name: Optional[str]) -> Optional[str]:
    """모델이 쓰는 표기로 바꾼다. 플랫은 ♭, 샵은 #이다(B♭ major, F# minor)"""
    return (name or "").replace("b ", "♭ ").replace("♯", "#") or None


def _fields(p: Dict[str, Any]) -> Dict[str, Any]:
    """화면에서 온 설정을 Flash가 받는 이름으로 바꾼다. 한국어 설명은 영어로 바꾼 sent를 보낸다"""
    sung, lang = not p.get("instrumental"), p.get("vocal_language")
    return dict(caption=p.get("sent") or p.get("caption") or "", lyrics=p.get("lyrics") if sung else None, language=lang if sung and lang != "unknown" else None,
                duration=p.get("duration") or None, bpm=p.get("bpm") or None, keyscale=_key(p.get("keyscale")), timesignature=_beats(p.get("timesignature")))


SHORT = 100.0  # 이보다 짧은 길이를 부탁하면 Flash가 악보를 길이에 맞추지 못한다(재 본 100초는 100~102초, 30초는 65~68초, 7.3초는 105~109초)


def _soften(path: Path) -> None:
    """정한 길이에서 잘린 곡의 끝을 짧게 줄여, 뚝 끊기지 않게 한다"""
    import numpy as np                                     # Flash를 끄는 도우미로 돌 때는 필요 없다
    import soundfile as sf
    kind = sf.info(str(path)).subtype
    y, rate = sf.read(str(path), always_2d=True)
    n = int(min(1.0, len(y) / rate * 0.08) * rate)
    y[len(y) - n:] *= (0.5 + 0.5 * np.cos(np.linspace(0, np.pi, n)))[:, None]
    sf.write(str(path), y, rate, subtype=kind)


def _beats(v: Any) -> Optional[int]:
    m = re.match(r"\d+", str(v or ""))
    return int(m[0]) if m else None


def _planned(plan: Dict[str, Any], base: Dict[str, Any]) -> Dict[str, Any]:
    """고른 계획대로 만들게 하는 값. 시드가 같아도 계획만 받을 때와 곡을 만들 때 Flash가 읽는 글이 달라(use_abc) 모두 적어 보낸다"""
    out = dict(base, plan_caption=plan["caption"], seed=plan.get("seed"))
    for k, v in (("bpm", plan.get("bpm")), ("keyscale", _key(plan.get("keyscale"))), ("timesignature", _beats(plan.get("timesignature"))), ("duration", plan.get("duration"))):
        out[k] = v or out[k]
    if base["lyrics"] and not base["language"] and re.fullmatch(r"[a-z]{2,3}", plan.get("language") or ""):   # 연주곡은 "unknown"이라 거절된다
        out["language"] = plan["language"]
    if words.HANGUL.search(base["caption"]):               # 영어로 바꾸지 못한 설명은 계획을 쓴 뒤로는 읽지 않게 한다
        out["plan_caption_prompt"] = True
    return out


class Flash:
    def __init__(self) -> None:
        self.port: Optional[int] = None
        self.starting = False
        self._lock = threading.Lock()
        self._seen = (0.0, {})  # type: ignore[var-annotated]

    # ---------- 상태 ----------
    def find(self, wide: bool = False) -> Optional[int]:
        """켜져 있는 서비스의 포트"""
        for p in dict.fromkeys([self.port or PORTS[0], PORTS[0]]):
            if _ours(p, 0.6):
                self.port = p
                return p
        if wide:
            with ThreadPoolExecutor(len(PORTS)) as ex:
                hit = [p for p, ok in zip(PORTS, ex.map(lambda p: _ours(p, 1.0), PORTS)) if ok]
            if hit:
                self.port = hit[0]
                return hit[0]
        return None

    def status(self) -> Dict[str, Any]:
        with self._lock:
            if time.time() - self._seen[0] < 2:
                return self._seen[1]
            exe = setup.find_exe()
            out: Dict[str, Any] = {"installed": setup.ready(), "program": bool(exe), "moved": setup.moved(), "running": False, "readiness": "off", "busy": False, "starting": self.starting}
            port = self.find()
            if port:
                try:
                    i = _call(port, "/api/info", timeout=3)
                    out.update(running=True, installed=True, readiness=i.get("readiness") or "ready", busy=bool(i.get("busy")), port=port)
                except FlashError:
                    pass
            self._seen = (time.time(), out)
            return out

    def _fresh(self) -> Dict[str, Any]:
        with self._lock:
            self._seen = (0.0, {})
        return self.status()

    # ---------- 켜고 끄기 ----------
    def start(self, mode: str = "auto", progress: Progress = None) -> Dict[str, Any]:
        s = self._fresh()
        if s["running"] and s["readiness"] == "ready":
            return s
        exe = setup.find_exe()
        if not exe:
            raise FlashError("Flash가 설치되어 있지 않습니다. install_flash.bat을 먼저 실행해 주세요.")
        if not s["running"] and setup.moved():
            raise FlashError("폴더를 옮겨서 Flash를 켤 수 없습니다. install_flash.bat을 한 번 실행하면 이 자리에 맞게 고칩니다.")
        self.starting = True
        try:
            if s["running"]:
                if s["readiness"] == "cold":
                    _call(s["port"], "/api/model/wake", {})
                return self._wait(None, progress)
            cmd = [str(exe), "service", "start", "--json"]
            if setup.has_models():
                setup.SONGS.mkdir(parents=True, exist_ok=True)
                cmd += ["--models", str(setup.MODELS), "--out", str(setup.SONGS)]
            env = setup.env()
            if mode == "low":
                env["ACEMUSIC_LOW_VRAM"] = "1"
            elif mode == "staged":
                cmd.append("--staged")
            setup.HOME.mkdir(parents=True, exist_ok=True)
            # 뒤에 남는 서비스가 출력 통로를 붙잡아도 멈추지 않도록 파일로 받는다
            with open(setup.HOME / "start.log", "wb") as log:
                p = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env, cwd=str(setup.HOME),
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return self._wait(p, progress)
        finally:
            self.starting = False
            self._seen = (0.0, {})

    def _wait(self, proc: Optional[subprocess.Popen], progress: Progress, limit: float = 1800) -> Dict[str, Any]:
        t, gone = time.time(), None
        while time.time() - t < limit:
            port = self.find(wide=proc is not None and proc.poll() is not None)
            info: Dict[str, Any] = {}
            if port:
                try:
                    info = _call(port, "/api/info", timeout=5)
                except FlashError:
                    pass
            r = info.get("readiness")
            if r == "ready":
                return self._fresh()
            if r == "failed":
                raise FlashError(FAILED + self.tail())
            # 켜는 명령은 서비스가 늦게 답하면 10초쯤 뒤 오류로 끝나지만, 서비스는 계속 모델을 읽는다. 그래서 서비스가 없을 때만 실패로 본다
            if port is None and proc is not None and proc.poll() is not None:
                gone = gone or time.time()
                if time.time() - gone > 20:
                    raise FlashError((FAILED if proc.poll() else "켜는 명령은 끝났지만 Flash가 응답하지 않습니다.\n") + self.tail())
            else:
                gone = None
            if progress:
                progress(min(0.9, (time.time() - t) / 240), f"Flash를 켜는 중... {time.time() - t:.0f}초 (모델을 그래픽 메모리에 올립니다)")
            time.sleep(1.5)
        raise FlashError("30분이 지나도 켜지지 않았습니다.\n" + self.tail())

    def tail(self) -> str:
        out = []
        for f in (setup.HOME / "start.log", Path.home() / ".config" / "acemusic" / "service.log"):
            try:
                out += f.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-4:]
            except OSError:
                pass
        return "\n".join(out)[-900:]

    def stop(self) -> Dict[str, Any]:
        port = self.find(wide=True)
        if port:
            _call(port, "/api/shutdown", {})
            for _ in range(60):
                if not _ours(port, 0.6):
                    break
                time.sleep(0.5)
            else:
                raise FlashError("Flash가 아직 꺼지지 않았습니다. 잠시 뒤 다시 눌러 주세요.")
        return self._fresh()

    # ---------- 곡 만들기 ----------
    def song(self, dest: Path, progress: Progress = None, stop: Optional[Callable[[], bool]] = None, source: Optional[str] = None, keep: float = 0,
             planned: Optional[Callable[[Dict[str, Any]], None]] = None, heard: Optional[Callable[..., None]] = None, **fields: Any) -> Dict[str, Any]:
        """한 곡을 만들어 dest(.flac)에 저장한다. 악보가 있으면 같은 이름의 .abc도 저장한다.

        Flash가 계획을 세우면(시작하고 2초쯤) planned에 알린다. 들을 수 있는 소리가 늘 때마다 heard(ID, 샘플 수, 새로 만든 곳의 초)에 알린다(pcm으로 받는다).

        source(Flash가 보관하는 곡의 ID)를 주면 그 곡의 앞 keep초를 남기고 뒤를 새로 만든다. 악보와 설정은 그 곡의 것을 쓴다.
        stop()이 참이 되면 멈추고 Cancelled를 낸다. 돌려주는 id는 Flash가 보관하는 원본의 ID다.
        """
        port = self.find()
        if not port:
            raise FlashError("Flash가 꺼져 있습니다. 화면 위의 'Flash 꺼짐'을 눌러 켜 주세요.")
        body = {k: v for k, v in fields.items() if v not in (None, "")}
        if source:
            seed = body["seed"] if body.get("seed") is not None else random.randrange(1 << 31)
            try:
                s = _call(port, f"/api/sessions/{source}/retake", {"seconds": round(float(keep), 2), "seed": seed}, timeout=120)
            except FlashError as e:
                raise FlashError(f"이 곡을 이어 만들 수 없습니다. Flash에 남아 있는 원본(ace_music/songs)이 필요합니다.\n{e}") from e
        else:
            s = _call(port, "/api/sessions", body)
        sid, since, total = s["id"], 0, float(body.get("duration") or 0)
        seed = (s.get("options") or {}).get("seed")
        meta: Dict[str, Any] = {}
        score, error, done, status = body.get("score"), None, 0.0, s.get("status")
        head = 0.08 if score or source else 0.3            # 계획과 악보가 차지하는 몫. 악보를 주면 쓰는 시간이 없다
        kept = float(keep) if source else 0.0              # 이어 만들 때 그대로 두는 앞부분(초). 진행률은 새로 만드는 곳만 센다
        played = sounded = kept                            # 연주로 정해진 길이, 소리로 바뀐 길이(초)
        stopping = cut = False
        say = lambda p, t: progress(p, t) if progress and not stopping else None  # noqa: E731
        misses = waited = 0
        while True:
            if stop and not stopping and stop():
                say(done, "멈추는 중...")
                stopping = True
                try:
                    _call(port, f"/api/sessions/{sid}/stop", {})
                except FlashError:                         # 막 끝난 곡
                    pass
            try:
                r = _call(port, f"/api/sessions/{sid}/events?since={since}", timeout=20)
                misses = 0
            except FlashError:                             # 줄을 선 곡은 아직 기록이 없어 오류가 난다
                try:
                    status = _call(port, f"/api/sessions/{sid}", timeout=20).get("status")
                except FlashError:
                    status = None
                misses = 0 if status == "queued" else misses + 1
                if misses > 5:
                    raise
                r = {"status": status}
            if r.get("status") == "queued":
                if stopping:                               # 차례가 오기 전에 멈추면 앞 곡을 기다리지 않는다
                    status = "queued"
                    break
                waited += 1
                if waited > 3:
                    say(done, "Flash가 다른 곡을 만들고 있어 차례를 기다리는 중...")
            for e in r.get("events") or []:
                since = max(since, e.get("seq") or 0)
                k = e.get("event")
                if k == "metadata":
                    meta = e.get("metadata") or {}
                    total = total or float(meta.get("duration") or 0)
                    if planned:
                        planned(meta)
                elif k == "status" and e.get("seed") is not None:
                    seed = e["seed"]
                elif k == "abc_final" or (k == "abc" and source):   # 이어 만든 곡은 원래 악보를 abc로 알려 준다
                    score = e.get("text") or score
                elif k == "error":
                    error = e.get("message")
                elif k in ("lm_progress", "audio") or (k == "stage_end" and e.get("stage") == "music"):
                    n, stage = float(e.get("tokens") or 0), e.get("stage")
                    cut = cut or k == "stage_end" and e.get("reason") == "length"
                    if k == "audio":
                        sounded = float(e.get("end") or 0) / 48000
                        if heard and not stopping:
                            heard(sid, int(e.get("end") or 0), float(keep))
                        if e.get("retained"):              # 남긴 앞부분이다. 길이를 알려 주기 전에 온다
                            continue
                    elif stage == "music":
                        played = kept + n / 25             # 새로 만든 음악 토큰은 1초에 25개. seconds는 걸린 시간이라 쓰지 않는다
                        if k == "stage_end" and n:
                            total = played                 # 예정보다 일찍 끝나는 곡도 있다
                    if stage in ("plan", "abc"):
                        done = max(done, 0.03 if stage == "plan" else 0.06 + (head - 0.06) * (1 - math.exp(-n / 400)))
                        say(done, "곡 계획을 세우는 중..." if stage == "plan" else "악보를 쓰는 중...")
                    else:
                        a, b = (min(1.0, (x - kept) / (total - kept)) if total > kept else 0.5 for x in (played, sounded))
                        done = max(done, head + (0.96 - head) * (0.7 * a + 0.3 * b))
                        now, what = (played, "연주를 만드는 중") if a < 1 else (sounded, "소리로 바꾸는 중")
                        say(done, f"{what}... {now:.0f} / {total:.0f}초" if total else f"{what}... {now:.0f}초")
            status = r.get("status") or status
            if status in ("complete", "stopped", "failed", "paused"):
                if not r.get("events"):
                    break
            else:
                time.sleep(0.8)
        if stopping and status != "complete":
            threading.Thread(target=_discard, args=(port, sid), daemon=True).start()
            raise Cancelled()
        if status != "complete":
            raise FlashError(f"곡을 끝까지 만들지 못했습니다({status}). {error or ''}".strip())
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = _call(port, f"/api/sessions/{sid}/flac", timeout=300)
        if not _whole_flac(data):                          # 길이가 안 적힌 flac은 다른 프로그램이 못 읽는다
            dest = dest.with_suffix(".wav")
            data = _call(port, f"/api/sessions/{sid}/wav", timeout=300)
        dest.write_bytes(data)
        if cut:
            _soften(dest)
        if not score and (body.get("abc") or source):
            try:
                score = _call(port, f"/api/sessions/{sid}/score", {}, timeout=60).get("abc")
            except FlashError:
                pass
        if score:
            dest.with_suffix(".abc").write_text(score, encoding="utf-8", newline="\n")
        return {"id": sid, "path": str(dest), "seed": seed, "meta": meta, "score": score}

    def pcm(self, sid: str, start: int, end: int) -> bytes:
        """만드는 중인 곡의 소리(48kHz 스테레오, 32비트 실수). 한 번에 32초까지. 다 만든 뒤에도 소리 크기가 바뀌지 않게 preview로 받는다"""
        port = self.port or self.find()
        if not port:
            raise FlashError("Flash가 꺼져 있습니다.")
        return _call(port, f"/api/sessions/{sid}/pcm?start={start}&end={end}&mix=preview", timeout=20)

    def plans(self, payload: Dict[str, Any], n: int = 4, progress: Progress = None, stop: Optional[Callable[[], bool]] = None) -> List[Dict[str, Any]]:
        """곡은 만들지 않고 계획만 n개 받는다. 하나에 2초쯤 걸린다. 돌려주는 값을 payload의 plans에 넣으면 그대로 곡이 된다"""
        port = self.find()
        if not port:
            raise FlashError("Flash가 꺼져 있습니다. 화면 위의 'Flash 꺼짐'을 눌러 켜 주세요.")
        base = {k: v for k, v in _fields(payload).items() if v not in (None, "")}
        first = -1 if payload.get("use_random_seed", True) else int(payload["seed"] if payload.get("seed") is not None else -1)
        out: List[Dict[str, Any]] = []
        for i in range(n):
            if stop and stop():
                raise Cancelled()
            if progress:
                progress(0.05 + 0.9 * i / n, f"계획을 세우는 중... ({i + 1}/{n})")
            s = _call(port, "/api/sessions", dict(base, abc=False, music=False, **({"seed": first + i} if first >= 0 else {})))
            out.append(self._plan(port, s, base, progress, stop)[0])
        return out

    def _ahead(self, f: Dict[str, Any], fit: Optional[Callable[[str, float], Dict[str, Any]]], progress: Progress, stop: Optional[Callable[[], bool]],
               planned: Optional[Callable[[Dict[str, Any]], None]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """계획을 먼저 받아 고쳐 보낸다. 국악은 악기를 바꾸고(_plan), 짧은 곡(fit)은 악보도 받아 길이에 맞게 줄인다. 돌려주는 값은 곡을 부탁할 때 보낼 것과 줄인 결과"""
        port = self.find()
        if not port:
            raise FlashError("Flash가 꺼져 있습니다. 화면 위의 'Flash 꺼짐'을 눌러 켜 주세요.")
        if progress:
            progress(0.03, "곡 계획을 세우는 중...")
        s = _call(port, "/api/sessions", dict({k: v for k, v in f.items() if v not in (None, "")}, abc=bool(fit), music=False))
        plan, abc = self._plan(port, s, f, progress, stop, planned)
        if not fit:
            return _planned(plan, f), {}
        r = fit(abc, f["duration"]) if abc else {}
        return dict(_planned(plan, f), duration=f["duration"], score=abc and r["abc"]), r

    def _plan(self, port: int, s: Dict[str, Any], base: Dict[str, Any], progress: Progress, stop: Optional[Callable[[], bool]],
              planned: Optional[Callable[[Dict[str, Any]], None]] = None) -> Tuple[Dict[str, Any], Optional[str]]:
        """소리는 부탁하지 않은 요청이 끝나기를 기다려 계획과 악보(부탁했으면)를 돌려준다. 국악이면 계획의 중국 악기를 한국 악기로 바꾼다"""
        mend = lambda m: words.korean(base["caption"], m.get("caption") or base["caption"])  # noqa: E731
        try:
            meta, abc = self._written(port, s["id"], progress, stop, planned and (lambda m: planned(dict(m, caption=mend(m)))))
        finally:                                           # 소리 없는 항목이 Flash 보관함에 남지 않게 지운다
            threading.Thread(target=_discard, args=(port, s["id"]), daemon=True).start()
        return {"caption": mend(meta), "korean": words.gugak(base["caption"]), "bpm": meta.get("bpm"), "keyscale": meta.get("keyscale") or "", "timesignature": str(meta.get("timesignature") or ""),
                "duration": meta.get("duration"), "language": str(meta.get("language") or ""), "seed": (s.get("options") or {}).get("seed")}, abc

    def _written(self, port: int, sid: str, progress: Progress, stop: Optional[Callable[[], bool]],
                 planned: Optional[Callable[[Dict[str, Any]], None]]) -> Tuple[Dict[str, Any], Optional[str]]:
        since, misses, meta, error, abc = 0, 0, {}, None, None  # type: ignore[var-annotated]
        while True:
            if stop and stop():
                raise Cancelled()
            try:
                r, misses = _call(port, f"/api/sessions/{sid}/events?since={since}", timeout=20), 0
            except FlashError:                             # 줄을 선 동안은 기록이 없다
                r = {"status": _call(port, f"/api/sessions/{sid}", timeout=20).get("status")}
                misses = 0 if r["status"] == "queued" else misses + 1
                if misses > 5:
                    raise
            if r.get("status") == "queued" and progress:
                progress(0.05, "Flash가 다른 곡을 만들고 있어 차례를 기다리는 중...")
            for e in r.get("events") or []:
                since = max(since, e.get("seq") or 0)
                if e.get("event") == "metadata":
                    meta = e.get("metadata") or {}
                    if planned:
                        planned(meta)
                elif e.get("event") in ("abc", "abc_final"):      # 쓰는 동안 그때까지의 악보 전체가 온다
                    abc = e.get("text") or abc
                elif e.get("event") == "lm_progress" and e.get("stage") == "abc" and progress:
                    progress(0.06 + 0.24 * (1 - math.exp(-float(e.get("tokens") or 0) / 400)), "악보를 쓰는 중...")
                elif e.get("event") == "error":
                    error = e.get("message")
            if r.get("status") in ("complete", "stopped", "failed", "paused") and not r.get("events"):
                if meta and r["status"] != "failed":
                    return meta, abc
                raise FlashError(f"계획을 받지 못했습니다({r['status']}). {error or ''}".strip())
            if not r.get("events"):
                time.sleep(0.25)

    def generate(self, payload: Dict[str, Any], save_dir: Path, progress_cb: Progress = None, stop: Optional[Callable[[], bool]] = None,
                 planned: Optional[Callable[[Dict[str, Any]], None]] = None, heard: Optional[Callable[..., None]] = None,
                 fit: Optional[Callable[[str, float], Dict[str, Any]]] = None) -> Iterator[Dict[str, Any]]:
        """요청한 수만큼, 고른 계획(plans)이 있으면 계획마다 하나씩 차례로 만든다. 한 곡이 끝날 때마다 돌려준다.

        fit(악보, 초)를 주면 짧은 연주곡은 악보를 먼저 받아 길이에 맞게 줄인 뒤 만들고, 그 결과를 fit으로 돌려준다.
        """
        picks = payload.get("plans") or []
        n = len(picks) or max(1, min(4, int(payload.get("batch_size") or 1)))
        seed = -1 if payload.get("use_random_seed") else int(payload["seed"] if payload.get("seed") is not None else -1)
        base = _fields(payload)
        for i in range(n):
            t = time.time()
            cb = (lambda p, s, i=i: progress_cb((i + p) / n, s + (f" ({i + 1}/{n})" if n > 1 else ""))) if progress_cb else None
            f = _planned(picks[i], base) if picks else dict(base, seed=seed + i if seed >= 0 else None)
            cut: Dict[str, Any] = {}
            short = fit if not f["lyrics"] and (f["duration"] or SHORT) < SHORT else None   # 가사가 있으면 줄일 수 없다
            if short or not picks and words.gugak(f["caption"]):
                f, cut = self._ahead(f, short, cb, stop, planned)
            part = (lambda p, s, cb=cb: cb(0.3 + 0.7 * p, s)) if cb and cut else cb
            r = self.song(save_dir / f"flash_{i + 1}.flac", part, stop, planned=None if cut else planned, heard=heard, abc=True, **f)
            yield dict(r, fit=cut, elapsed=round(time.time() - t, 1))


# ---------- 스튜디오가 닫히면 Flash도 끄기 ----------
def guard(port: int) -> Optional[subprocess.Popen]:
    """스튜디오가 끝나기를 기다렸다가 Flash를 끄는 도우미를 띄운다. STUDIO_KEEP_FLASH=1이면 띄우지 않는다.

    창을 닫거나 강제로 끝내면 서버 안의 종료 처리는 실행되지 않는다. 그래서 따로 띄운 프로그램이
    통로(stdin)를 붙잡고 있다가, 스튜디오가 어떻게 끝나든 통로가 끊기면 Flash를 끈다.
    """
    if os.environ.get("STUDIO_KEEP_FLASH") == "1":
        return None
    return subprocess.Popen([sys.executable, str(Path(__file__).resolve()), str(port)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _studio_open(port: int) -> bool:
    try:
        return _call(port, "/api/health", timeout=5).get("service") == "AI Music Studio"
    except (FlashError, AttributeError):
        return False


def _after_studio(port: int) -> str:
    """다른 스튜디오가 열려 있으면 그대로 두고, 아니면 켜져 있거나 켜지는 중인 Flash를 끈다"""
    flash, t, why = Flash(), time.time(), "켜져 있지 않음"
    try:
        starting = t - (setup.HOME / "start.log").stat().st_mtime < 300
    except OSError:
        starting = False
    while True:
        if _studio_open(port):
            return "다른 스튜디오가 열려 있어 그대로 둠"
        try:
            if flash.find(wide=True):
                flash.stop()
                return "Flash를 껐음"
        except FlashError as e:
            why = str(e)
        if time.time() - t > (60 if starting or why != "켜져 있지 않음" else 0):
            return why
        time.sleep(1)


if __name__ == "__main__":
    sys.stdin.buffer.read()                                # 스튜디오가 끝날 때까지 기다린다
    result = _after_studio(int(sys.argv[1]))
    if setup.HOME.is_dir():
        (setup.HOME / "stop.log").write_text(f"{time.strftime('%Y-%m-%d %H:%M:%S')} 스튜디오가 닫힘: {result}\n", encoding="utf-8")
