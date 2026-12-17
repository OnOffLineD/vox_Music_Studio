"""ACE Music V1 Flash 연결. 설치된 서비스를 켜고 끄고, 로컬 HTTP API로 곡을 만든다.

API 설명: https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/API.md
그래픽 메모리를 쓰는 일(켜기)은 사용자가 눌렀을 때만 한다.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import flash_setup as setup

PORTS = range(23765, 23785)
_open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open  # 프록시를 거치지 않는다
Progress = Optional[Callable[[float, str], None]]


class FlashError(RuntimeError):
    pass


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


def _ours(port: int, timeout: float) -> bool:
    try:
        return _call(port, "/api/identity", timeout=timeout).get("service") == "acemusic"
    except (FlashError, AttributeError):
        return False


def _whole_flac(data: bytes) -> bool:
    """머리말에 전체 길이가 적혀 있는지"""
    return len(data) > 42 and data[:4] == b"fLaC" and (int.from_bytes(data[18:26], "big") & ((1 << 36) - 1)) > 0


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
            out: Dict[str, Any] = {"installed": setup.ready(), "program": bool(exe), "running": False, "readiness": "off", "busy": False, "starting": self.starting, "home": str(setup.HOME)}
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
            if r == "failed" or (proc is not None and proc.poll() not in (None, 0)):
                raise FlashError("Flash를 켜지 못했습니다. 그래픽 메모리를 쓰는 다른 프로그램을 끄거나 '메모리 절약'으로 바꿔 보세요.\n" + self.tail())
            if port is None and proc is not None and proc.poll() == 0:   # 명령은 끝났는데 서비스가 없다
                gone = gone or time.time()
                if time.time() - gone > 20:
                    raise FlashError("켜는 명령은 끝났지만 Flash가 응답하지 않습니다.\n" + self.tail())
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
    def song(self, dest: Path, progress: Progress = None, **fields: Any) -> Dict[str, Any]:
        """한 곡을 만들어 dest(.flac)에 저장한다. 악보가 있으면 같은 이름의 .abc도 저장한다"""
        port = self.find()
        if not port:
            raise FlashError("Flash가 꺼져 있습니다. '모델 / 엔진 설정'에서 켜 주세요.")
        body = {k: v for k, v in fields.items() if v not in (None, "")}
        s = _call(port, "/api/sessions", body)
        sid, since, total = s["id"], 0, float(body.get("duration") or 0)
        seed = (s.get("options") or {}).get("seed")
        meta: Dict[str, Any] = {}
        score, error, done, status = body.get("score"), None, 0.0, s.get("status")
        say = progress or (lambda p, t: None)
        misses = 0
        while True:
            try:
                r = _call(port, f"/api/sessions/{sid}/events?since={since}", timeout=20)
                misses = 0
            except FlashError:
                misses += 1
                if misses > 5:
                    raise
                time.sleep(1)
                continue
            for e in r.get("events") or []:
                since = max(since, e.get("seq") or 0)
                k = e.get("event")
                if k == "metadata":
                    meta = e.get("metadata") or {}
                    total = total or float(meta.get("duration") or 0)
                elif k == "status" and e.get("seed") is not None:
                    seed = e["seed"]
                elif k == "abc_final":
                    score = e.get("text") or score
                elif k == "error":
                    error = e.get("message")
                elif k == "lm_progress":
                    q = min(1.0, float(e.get("seconds") or 0) / total) if total else 0.3
                    done = max(done, 0.08 + (0.5 * q if e.get("stage") == "music" else 0.04))
                    say(done, {"plan": "곡 계획을 세우는 중...", "abc": "악보를 쓰는 중..."}.get(e.get("stage"), "연주를 만드는 중..."))
                elif k == "audio":
                    q = min(1.0, float(e.get("end") or 0) / 48000 / total) if total else 0.5
                    done = max(done, 0.58 + 0.36 * q)
                    say(done, "소리로 바꾸는 중...")
            status = r.get("status") or status
            if status in ("complete", "stopped", "failed", "paused"):
                if not r.get("events"):
                    break
            else:
                time.sleep(0.8)
        if status != "complete":
            raise FlashError(f"곡을 끝까지 만들지 못했습니다({status}). {error or ''}".strip())
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = _call(port, f"/api/sessions/{sid}/flac", timeout=300)
        if not _whole_flac(data):                          # 길이가 안 적힌 flac은 다른 프로그램이 못 읽는다
            dest = dest.with_suffix(".wav")
            data = _call(port, f"/api/sessions/{sid}/wav", timeout=300)
        dest.write_bytes(data)
        if not score and body.get("abc"):
            try:
                score = _call(port, f"/api/sessions/{sid}/score", {}, timeout=60).get("abc")
            except FlashError:
                pass
        if score:
            dest.with_suffix(".abc").write_text(score, encoding="utf-8", newline="\n")
        return {"path": str(dest), "seed": seed, "meta": meta, "score": score}

    def generate(self, payload: Dict[str, Any], save_dir: Path, progress_cb: Progress = None) -> Dict[str, Any]:
        """engine_manager.generate와 같은 모양으로 돌려준다"""
        t = time.time()
        n = max(1, min(4, int(payload.get("batch_size") or 1)))
        seed = int(payload.get("seed") if payload.get("seed") is not None else -1)
        if payload.get("use_random_seed"):
            seed = -1
        audios: List[Dict[str, Any]] = []
        meta: Dict[str, Any] = {}
        for i in range(n):
            cb = (lambda p, s, i=i: progress_cb((i + p) / n, s + (f" ({i + 1}/{n})" if n > 1 else ""))) if progress_cb else None
            r = self.song(
                save_dir / f"flash_{i + 1}.flac", cb, caption=payload.get("caption") or "",
                lyrics=None if payload.get("instrumental") else payload.get("lyrics"), duration=payload.get("duration") or None,
                bpm=payload.get("bpm") or None, keyscale=(payload.get("keyscale") or "").replace("b ", "♭ ").replace("# ", "♯ ") or None,
                timesignature=int(payload["timesignature"]) if payload.get("timesignature") else None, seed=seed + i if seed >= 0 else None, abc=True,
            )
            meta = meta or r["meta"]
            audios.append({"path": r["path"], "params": {"seed": r["seed"]}})
        keep = {k: meta.get(k) for k in ("bpm", "keyscale", "timesignature") if meta.get(k)}
        return {"audios": audios, "extra_outputs": {"lm_metadata": keep}, "elapsed": round(time.time() - t, 2),
                "model_info": {"dit_model": "ACE Music V1 Flash", "lm_model": None}}
