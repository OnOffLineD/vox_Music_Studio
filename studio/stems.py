"""곡을 목소리, 드럼, 베이스, 그 밖의 악기로 나눈다(스템 분리).

ACE Music이 배포하는 audio.cpp와 HTDemucs 모델을 CPU로 돌린다. Flash와 따로 움직이므로 Flash가 꺼져 있어도 되고
그래픽 메모리를 쓰지 않는다. 프로그램과 모델은 사용자가 화면에서 허락했을 때만 stem_tool 폴더에 받는다.
부르는 방법은 ACE Music의 acemusic/backend/audiocpp.py를 따른다(v0.3.4).

나눈 소리는 stems/<파일 내용의 해시>/에 둔다. 같은 소리면 라이브러리의 곡이든 보컬 작업의 사본이든 한 번만 나눈다.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import http.client
import io
import json
import math
import os
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

import numpy as np
import soundfile as sf

from flash import Cancelled

ROOT = Path(__file__).resolve().parent.parent
HOME, STEMS = ROOT / "stem_tool", ROOT / "stems"
ENGINE, MODEL = HOME / "audiocpp_server.exe", HOME / "htdemucs-q8_0.gguf"
# 받는 파일은 주소와 검증값(SHA-256)을 못 박아 둔다. 검증값이 다르면 쓰지 않는다
FILES = [
    {"to": ENGINE, "name": "분리 프로그램 audio.cpp", "size": 20626557, "sha256": "56e2f94236f63a8ccdafbaf0f8b96fd4e0fb584039defb627c692fcc1f00bc55",
     "url": "https://github.com/ACE-Music/ACE-Music-V1-Flash/releases/download/v0.3.4/audio-cpu-windows-x64-56e2f94236f63a8ccdafbaf0f8b96fd4e0fb584039defb627c692fcc1f00bc55.gz"},
    {"to": MODEL, "name": "분리 모델 HTDemucs", "size": 61940768, "sha256": "b0f532ac6e5f373aeb11fa0df73253251e133832d9c8b9942dc58f50bc5b4388",
     "url": "https://huggingface.co/audio-cpp/audio.cpp-gguf/resolve/6cfb9fb92f11caa4c99665eff95f9ed44daad818/HTDemucs-GGUF/htdemucs-q8_0.gguf"},
]
NAMES = {"vocals": "목소리", "drums": "드럼", "bass": "베이스", "other": "그 밖의 악기"}
RATE = 44100        # HTDemucs가 읽는 소리
LONGEST = 600       # 초
Progress = Optional[Callable[[float, str], None]]
Stop = Optional[Callable[[], bool]]

_local = urllib.request.build_opener(urllib.request.ProxyHandler({})).open  # 프록시를 거치지 않는다
_seen: Dict[Tuple[str, int, int], str] = {}


class StemError(RuntimeError):
    pass


# ---------- 프로그램과 모델 받기 ----------
def ready() -> bool:
    return ENGINE.is_file() and MODEL.is_file()


def status() -> Dict[str, Any]:
    return {"ready": ready(), "can_install": os.name == "nt", "mb": round(sum(f["size"] for f in FILES if not f["to"].is_file()) / 1e6)}


def install(progress: Progress = None, stop: Stop = None) -> None:
    """빠진 파일만 받는다. 검증값이 맞을 때만 제자리에 놓는다"""
    HOME.mkdir(parents=True, exist_ok=True)
    todo = [f for f in FILES if not f["to"].is_file()]
    total, done = sum(f["size"] for f in todo) or 1, 0
    for f in todo:
        part, packed = f["to"].with_name(f["to"].name + ".part"), f["url"].endswith(".gz")
        try:
            with urllib.request.urlopen(f["url"], timeout=60) as r, open(part, "wb") as out:
                while True:
                    if stop and stop():
                        raise Cancelled()
                    b = r.read(1 << 18)
                    if not b:
                        break
                    out.write(b)
                    done += len(b)
                    if progress:
                        progress(min(0.98, done / total), f"{f['name']} 받는 중... {done / 1e6:.0f} / {total / 1e6:.0f}MB")
            if packed:
                raw = gzip.decompress(part.read_bytes())
                part.write_bytes(raw)
            if _sha(part) != f["sha256"]:
                raise StemError(f"받은 파일이 원본과 다릅니다({f['name']}). 쓰지 않고 지웠습니다. 잠시 뒤 다시 해 주세요.")
            os.replace(part, f["to"])
        except (OSError, EOFError) as e:
            raise StemError(f"{f['name']}을(를) 받지 못했습니다. 인터넷 연결을 확인해 주세요. ({e})") from e
        finally:
            part.unlink(missing_ok=True)


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
    return h.hexdigest()


# ---------- 나누기 ----------
def folder(src: Path) -> Path:
    """이 소리를 나눈 것이 놓이는 폴더"""
    s = Path(src).stat()
    k = (str(src), s.st_size, s.st_mtime_ns)
    if k not in _seen:
        _seen[k] = _sha(Path(src))[:20]
    return STEMS / _seen[k]


def info(src: Path) -> Optional[Dict[str, Any]]:
    """이미 나눈 곡이면 스템의 목록"""
    try:
        return json.loads((folder(src) / "stems.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def command() -> List[str]:
    return [str(ENGINE)]


def separate(src: Path, progress: Progress = None, stop: Stop = None) -> Dict[str, Any]:
    """곡을 나눠 저장하고 목록을 돌려준다. 나눈 적이 있으면 그것을 쓴다"""
    old = info(src)
    if old:
        return old
    if not ready():
        raise StemError("분리 도구가 없습니다. '스템 분리'를 눌러 먼저 받아 주세요.")
    say = progress or (lambda p, s: None)
    say(0.02, "소리를 읽는 중...")
    try:
        x, rate = sf.read(str(src), dtype="float32", always_2d=True)
    except (sf.LibsndfileError, OSError) as e:
        raise StemError(f"소리 파일을 읽지 못했습니다: {Path(src).name}") from e
    if len(x) < rate or len(x) > LONGEST * rate:
        raise StemError("1초보다 길고 10분보다 짧은 곡만 나눌 수 있습니다.")
    x = np.repeat(x, 2, axis=1) if x.shape[1] == 1 else x[:, :2]
    out = folder(src)
    tmp = out.with_name(out.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        sf.write(str(tmp / "mix.wav"), np.clip(_resample(x, rate, RATE), -1, 1), RATE, subtype="PCM_24")
        reply = _run(tmp, {"audio": str(tmp / "mix.wav")}, len(x) / rate, say, stop)
        say(0.93, "나눈 소리를 저장하는 중...")
        parts = {}
        for item in reply.pop("named_audio_outputs", None) or []:
            name = str(item.get("id", "")).strip().lower()
            if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", name) or name in parts:
                raise StemError(f"분리 프로그램이 알 수 없는 답을 보냈습니다: {name[:40]!r}")
            y, r = sf.read(io.BytesIO(base64.b64decode(item.pop("audio"))), dtype="float32", always_2d=True)
            y = _resample(np.repeat(y, 2, axis=1) if y.shape[1] == 1 else y, r, rate)[:len(x)]
            parts[name] = np.pad(y, ((0, len(x) - len(y)), (0, 0)))
        if len(parts) < 2:
            raise StemError("분리 프로그램이 나눈 소리를 보내지 않았습니다.")
        # 스템 하나는 원곡보다 클 수 있다. 모두 같은 비율로 줄여 두면 다시 더했을 때 원곡이 된다
        scale = min(1.0, 0.999 / max(float(np.abs(y).max()) for y in parts.values() if len(y)) if any(y.any() for y in parts.values()) else 1.0)
        whole, rows = float(np.sqrt((x ** 2).mean())) + 1e-9, []
        for name, y in parts.items():
            sf.write(str(tmp / f"{name}.flac"), y * scale, rate, subtype="PCM_16")
            rows.append({"name": name, "label": NAMES.get(name, name), "level": round(20 * math.log10(float(np.sqrt((y ** 2).mean())) / whole + 1e-6), 1)})
        (tmp / "mix.wav").unlink()
        done = {"rate": rate, "frames": len(x), "scale": scale, "stems": rows}
        (tmp / "stems.json").write_text(json.dumps(done, ensure_ascii=False), encoding="utf-8")
        shutil.rmtree(out, ignore_errors=True)
        os.replace(tmp, out)
        return done
    finally:
        _drop(tmp)


def _drop(d: Path) -> None:
    """막 끈 분리 프로그램이 폴더를 잠깐 더 붙잡고 있을 수 있어, 지워질 때까지 3초쯤 다시 한다"""
    for _ in range(15):
        shutil.rmtree(d, ignore_errors=True)
        if not d.exists():
            return
        time.sleep(0.2)


def _resample(x: np.ndarray, rate: int, to: int) -> np.ndarray:
    if rate == to:
        return x
    from scipy.signal import resample_poly
    g = math.gcd(rate, to)
    return resample_poly(x, to // g, rate // g, axis=0).astype("float32")


def _run(tmp: Path, request: Dict[str, Any], length: float, say: Callable[[float, str], None], stop: Stop) -> Dict[str, Any]:
    """분리 프로그램을 이 일에만 쓰고 끈다"""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    conf = tmp / "server.json"
    conf.write_text(json.dumps({"host": "127.0.0.1", "port": port, "backend": "cpu", "threads": max(2, min(8, (os.cpu_count() or 4) // 2)), "lazy_load": False,
                                "models": [{"id": "output", "family": "htdemucs", "mode": "offline", "path": str(MODEL), "task": "sep"}]}), encoding="utf-8")
    url, ended, killed = f"http://127.0.0.1:{port}", threading.Event(), threading.Event()
    HOME.mkdir(parents=True, exist_ok=True)
    with open(HOME / "last.log", "wb") as log:
        p = subprocess.Popen(command() + ["--config", str(conf), "--no-ui"], cwd=str(tmp), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    job = _tie(p)

    def watch() -> None:
        """멈추기를 누르면 프로그램을 끄고, 아니면 얼마나 했는지 알린다"""
        t, part, told, end = time.time(), 0.0, False, 0.0
        while not ended.wait(0.4):
            if stop and stop():
                killed.set()
                p.kill()
                return
            try:
                with _local(url + "/v1/tasks/progress", timeout=3) as r:
                    row = (json.loads(r.read(4096)).get("data") or [{}])[0]
                if row.get("total"):                       # 다 나누고 답을 적는 동안에는 알리지 않으므로 마지막 값을 둔다
                    now, told = min(1.0, row["done"] / row["total"]), True
                    if now > part:                         # 한 토막이 끝날 때만 늘어난다. 끝날 때를 그때 짐작해 두고 줄여 간다
                        part, end = now, t + (time.time() - t) / now
            except (OSError, ValueError, AttributeError, TypeError, KeyError):   # 아직 켜지는 중
                pass
            took = time.time() - t
            if not told and took > 20:                     # 진행률을 알리지 않는 판
                part = min(0.9, 1 - math.exp(-took / max(20, length)))
            left = f", 약 {end - time.time():.0f}초 남음" if part >= 0.1 and end - time.time() >= 1 else ""
            say(0.08 + 0.84 * part, f"목소리와 악기를 나누는 중... {took:.0f}초 지남{left}")

    threading.Thread(target=watch, daemon=True).start()
    try:
        until = time.time() + 300
        while True:
            if p.poll() is not None or time.time() > until:
                raise StemError("분리 프로그램이 켜지지 않았습니다.\n" + _tail())
            try:
                with _local(url + "/v1/models", timeout=5):
                    break
            except urllib.error.HTTPError as e:
                raise StemError(f"분리 프로그램이 답하지 않습니다({e.code}).\n" + _tail()) from e
            except OSError:
                time.sleep(0.2)
        body = json.dumps({"model": "output", "request": request}).encode("utf-8")
        with _local(urllib.request.Request(url + "/v1/tasks/run", data=body, headers={"Content-Type": "application/json"}), timeout=3600) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise StemError(f"곡을 나누지 못했습니다: {e.read(600).decode('utf-8', 'replace')}") from e
    except (OSError, ValueError, http.client.HTTPException, StemError) as e:
        if killed.is_set():
            raise Cancelled() from e
        if isinstance(e, StemError):
            raise
        raise StemError("분리 프로그램이 도중에 꺼졌습니다. 메모리가 모자랐을 수 있습니다.\n" + _tail()) from e
    finally:
        ended.set()
        if p.poll() is None:
            p.kill()
        p.wait()
        if job:
            _kernel().CloseHandle(job)


def _tail() -> str:
    try:
        return (HOME / "last.log").read_text(encoding="utf-8", errors="replace").strip()[-500:]
    except OSError:
        return ""


def _kernel() -> Any:
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = k.OpenProcess.restype = ctypes.c_void_p
    k.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    return k


def _tie(p: subprocess.Popen) -> Any:
    """스튜디오가 어떻게 끝나든 분리 프로그램도 함께 꺼지게 묶는다. 묶지 못해도 나누기는 한다"""
    if os.name != "nt":
        return None
    try:
        k, job = _kernel(), None
        job = k.CreateJobObjectW(None, None)
        limits = bytearray(144)                            # JOBOBJECT_EXTENDED_LIMIT_INFORMATION(64비트)
        struct.pack_into("<I", limits, 16, 0x2000)         # LimitFlags = KILL_ON_JOB_CLOSE
        import ctypes
        buf = (ctypes.c_char * len(limits)).from_buffer(limits)
        if job and k.SetInformationJobObject(job, 9, buf, len(limits)) and k.AssignProcessToJobObject(job, int(p._handle)):  # type: ignore[attr-defined]
            return job
        if job:
            k.CloseHandle(job)
    except (OSError, AttributeError):
        pass
    return None


# ---------- 골라서 섞기 ----------
class Mix:
    """고른 스템만 더한 소리. 파일로 만들지 않고 달라는 만큼만 그때 더하므로 바로 들을 수 있다(16비트 스테레오 WAV)"""

    def __init__(self, src: Path, names: List[str]) -> None:
        self.dir, self.meta = folder(src), info(src)
        have = [s["name"] for s in (self.meta or {}).get("stems", [])]
        if not names or any(n not in have for n in names):
            raise StemError("고른 스템을 찾을 수 없습니다. 다시 나눠 주세요.")
        self.names, self.frames, self.rate = names, self.meta["frames"], self.meta["rate"]  # type: ignore[index]
        n = self.frames * 4
        self.head = b"RIFF" + struct.pack("<I", 36 + n) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 2, self.rate, self.rate * 4, 4, 16) + b"data" + struct.pack("<I", n)
        self.size = len(self.head) + n

    def bytes(self, start: int, end: int) -> bytes:
        """파일의 start부터 end 앞까지"""
        h = len(self.head)
        out = self.head[start:min(end, h)] if start < h else b""
        a, b = max(start, h) - h, end - h
        if b > a:
            i = a // 4
            out += self.pcm(i, -(-b // 4)).tobytes()[a - i * 4:b - i * 4]
        return out

    def add(self, a: int, b: int) -> np.ndarray:
        y = np.zeros((b - a, 2), np.float32)
        for n in self.names:
            x, _ = sf.read(str(self.dir / f"{n}.flac"), start=a, stop=b, dtype="float32", always_2d=True)
            y[:len(x)] += x
        return y / self.meta["scale"]  # type: ignore[index]

    def pcm(self, a: int, b: int, gain: float = 1.0) -> np.ndarray:
        return (np.clip(self.add(a, b) * gain, -1, 1) * 32767).round().astype("<i2")

    def stream(self, start: int, end: int, step: int = 1 << 20) -> Iterator[bytes]:
        for a in range(start, end, step):
            yield self.bytes(a, min(end, a + step))

    def save(self, dest: Path) -> Path:
        """파일로 남긴다. 하나를 빼면 원곡보다 커지는 곳이 있어, 넘치면 전체를 같은 비율로 줄인다"""
        cuts = [(a, min(self.frames, a + self.rate * 20)) for a in range(0, self.frames, self.rate * 20)]
        gain = min(1.0, 0.99 / max(1e-9, *(float(np.abs(self.add(a, b)).max()) for a, b in cuts)))
        with sf.SoundFile(str(dest), "w", self.rate, 2, subtype="PCM_16") as f:
            for a, b in cuts:
                f.write(self.pcm(a, b, gain))
        return dest
