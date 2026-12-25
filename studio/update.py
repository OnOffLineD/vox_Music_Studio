"""GitHub의 main에 올라온 새 버전을 받는다. update_studio.bat과 화면의 '새 버전'이 부른다.

저장소를 복제한 폴더(.git)면 Git으로 앞으로만 옮기고, 그냥 복사한 폴더면 달라진 파일만 받아 바꾼다.
바꾸기 전 파일은 '보관_업데이트'에 남긴다. 곡, 보컬 작업, 단어장, Flash는 저장소에 없으므로 건드리지 않는다.
패키지가 없거나 깨져도 돌아야 하므로 기본 파이썬만 쓴다.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
REPO = "OnOffLineD/vox_Music_Studio"
GIT = f"https://github.com/{REPO}.git"
API = f"https://api.github.com/repos/{REPO}"
ZIP = f"https://codeload.github.com/{REPO}/zip"
APP = f"https://raw.githubusercontent.com/{REPO}/app-exe"   # 앱 창만 두는 브랜치. app/publish.py가 올린다
EXE = "AI Music Studio.exe"
KEEP = "보관_업데이트"
REST = 3600  # 화면이 물어도 GitHub에는 한 시간에 한 번만 묻는다(로그인 없이 부를 수 있는 수가 한 시간에 60번이다)

_lock = threading.Lock()
_seen: Dict[str, Any] = {}


class UpdateError(RuntimeError):
    pass


def _get(url: str) -> bytes:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "ai-music-studio"}), timeout=20) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        raise UpdateError("GitHub가 잠시 답하지 않습니다. 한 시간 뒤에 다시 해 주세요." if e.code in (403, 429) else f"GitHub에서 받지 못했습니다({e.code}).") from e
    except (OSError, ValueError) as e:
        raise UpdateError("GitHub에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요.") from e


def _json(url: str) -> Dict[str, Any]:
    try:
        return json.loads(_get(url))
    except ValueError as e:
        raise UpdateError("GitHub의 답을 읽지 못했습니다.") from e


# ---------- 복제한 폴더 ----------
def _git(*args: str) -> str:
    """폴더를 다른 PC에서 옮겨 왔으면 주인이 달라 Git이 거절하므로 이 폴더를 믿게 한다. 로그인 창은 띄우지 않는다"""
    try:
        r = subprocess.run(["git", "-c", "safe.directory=*", "-C", str(ROOT), *args], capture_output=True, stdin=subprocess.DEVNULL, timeout=180,
                           env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", LC_ALL="C"), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise UpdateError(f"Git을 돌리지 못했습니다: {e}") from e
    if r.returncode:
        raise UpdateError(r.stderr.decode("utf-8", "replace").strip() or "Git이 실패했습니다.")
    return r.stdout.decode("utf-8", "replace").strip()


def _cloned() -> bool:
    return (ROOT / ".git").exists() and shutil.which("git") is not None


def _by_git() -> Dict[str, Any]:
    try:
        _git("fetch", "-q", GIT, "main")
    except UpdateError as e:
        raise UpdateError(f"GitHub에서 새 버전을 확인하지 못했습니다. 인터넷 연결을 확인해 주세요.\n{e}") from e
    new = _git("rev-parse", "FETCH_HEAD")
    titles = _git("log", "--format=%s", f"HEAD..{new}").splitlines()
    ours = int(_git("rev-list", "--count", f"{new}..HEAD"))
    stuck = "이 폴더에 따로 커밋한 것이 있어 저절로 합칠 수 없습니다. Git으로 직접 합쳐 주세요." if titles and ours else ""
    app = "" if _git("status", "--porcelain", "--", "app") else _git("rev-parse", f"{new if titles else 'HEAD'}:app")
    return {"git": True, "sha": new, "count": len(titles), "titles": titles, "stuck": stuck, "app": app}


# ---------- 복사한 폴더 ----------
def _is(raw: bytes, sha: str) -> bool:
    """Git이 매긴 이름(SHA-1)과 같은 내용인지. 줄바꿈만 다른 것(CRLF)은 같은 것으로 본다"""
    return any(hashlib.sha1(b"blob %d\0" % len(b) + b).hexdigest() == sha for b in (raw, raw.replace(b"\r\n", b"\n")))


def _same(path: Path, sha: str) -> bool:
    try:
        return _is(path.read_bytes(), sha)
    except OSError:
        return False


def _by_files() -> Dict[str, Any]:
    top = _json(f"{API}/commits/main")
    tree = _json(f"{API}/git/trees/{top['sha']}?recursive=1")
    if tree.get("truncated"):
        raise UpdateError("GitHub가 파일 목록을 다 보내지 않았습니다.")
    change = {r["path"]: r["sha"] for r in tree["tree"] if r["type"] == "blob" and not _same(ROOT / r["path"], r["sha"])}
    for p in change:                                       # 폴더 밖에는 쓰지 않는다
        if ROOT not in (ROOT / p).resolve().parents:
            raise UpdateError(f"받을 수 없는 파일 이름입니다: {p}")
    app = next((r["sha"] for r in tree["tree"] if r["path"] == "app"), "")
    return {"git": False, "sha": top["sha"], "count": len(change), "titles": [top["commit"]["message"].split("\n")[0]] if change else [], "stuck": "", "app": app, "change": change}


def _patient(fn: Any) -> None:
    """Windows에서는 다른 프로그램이 열고 있는 파일을 바꿀 수 없어 잠깐 기다렸다 다시 한다"""
    for i in range(15):
        try:
            fn()
            return
        except PermissionError:
            if i == 14:
                raise
            time.sleep(0.2)


def _swap(new: Dict[str, bytes], keep: Path) -> None:
    """새 파일로 바꾸고 앞의 것은 keep에 남긴다. 도중에 하나라도 안 되면 모두 되돌린다"""
    fresh, done = keep.with_name(keep.name + ".tmp"), []
    try:
        for p, raw in new.items():                         # 디스크가 모자라면 여기서 멈추고, 쓰던 파일은 그대로다
            (fresh / p).parent.mkdir(parents=True, exist_ok=True)
            (fresh / p).write_bytes(raw)
        for p in new:
            at, old = ROOT / p, keep / p
            at.parent.mkdir(parents=True, exist_ok=True)
            if at.exists():                                # 켜져 있는 앱도 지울 수는 없지만 옮길 수는 있다
                old.parent.mkdir(parents=True, exist_ok=True)
                _patient(lambda: os.replace(at, old))
            done.append(p)
            _patient(lambda: os.replace(fresh / p, at))
    except OSError as e:
        for p in reversed(done):
            if (keep / p).exists():
                _patient(lambda: os.replace(keep / p, ROOT / p))
            else:
                (ROOT / p).unlink(missing_ok=True)
        raise UpdateError(f"파일을 바꾸지 못해 되돌렸습니다. 스튜디오와 편집기를 닫고 다시 해 주세요.\n{e}") from e
    finally:
        shutil.rmtree(fresh, ignore_errors=True)


def _download(s: Dict[str, Any]) -> Dict[str, bytes]:
    out = {}
    try:
        with zipfile.ZipFile(io.BytesIO(_get(f"{ZIP}/{s['sha']}"))) as z:
            top = z.namelist()[0].split("/")[0]
            for p, sha in s["change"].items():
                raw = z.read(f"{top}/{p}")
                if not _is(raw, sha):
                    raise UpdateError(f"받은 파일이 원본과 다릅니다({p}). 아무것도 바꾸지 않았습니다. 잠시 뒤 다시 해 주세요.")
                out[p] = raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n") if p.endswith(".bat") else raw   # 줄바꿈이 LF면 cmd가 잘못 읽는다
    except (zipfile.BadZipFile, KeyError, IndexError) as e:
        raise UpdateError("받은 파일을 풀지 못했습니다. 아무것도 바꾸지 않았습니다.") from e
    return out


# ---------- 앱 창 ----------
def _app(s: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """새 앱 창이 있으면 그 정보. 받을 코드의 app/으로 만든 것일 때만 쓴다(이 PC에서 고쳐 만든 앱을 옛것으로 덮지 않게)"""
    try:
        info = _json(f"{APP}/app.json")
    except UpdateError:                                    # 아직 올린 적이 없거나 잠깐 받지 못한 것. 코드는 받을 수 있다
        return None
    try:
        mine = hashlib.sha256((ROOT / EXE).read_bytes()).hexdigest()
    except OSError:
        mine = ""
    return info if s["app"] and info.get("source") == s["app"] and info.get("sha256") != mine else None


def packages() -> bool:
    """requirements.txt에 적힌 것과 깔린 패키지가 다른지"""
    from importlib.metadata import distributions
    have = {re.sub(r"[-_.]+", "-", d.metadata["Name"]).lower(): d.version for d in distributions(path=[str(ROOT / ".venv" / "Lib" / "site-packages")]) if d.metadata["Name"]}
    want = re.findall(r"^([\w.-]+)==(\S+)", (ROOT / "requirements.txt").read_text(encoding="utf-8"), re.M)
    return any(have.get(re.sub(r"[-_.]+", "-", n).lower()) != v for n, v in want)


# ---------- 찾기와 받기 ----------
def check() -> Dict[str, Any]:
    s = _by_git() if _cloned() else _by_files()
    s["exe"] = _app(s)
    return s


def apply() -> Dict[str, Any]:
    """새 버전으로 바꾼다. 켜져 있는 스튜디오에는 다시 켠 뒤에 적용된다"""
    with _lock:
        s = check()
        if s["stuck"]:
            raise UpdateError(s["stuck"])
        keep, new = ROOT / KEEP / time.strftime("%Y%m%d_%H%M%S"), {}
        if s["exe"]:                                       # 코드를 바꾸기 전에 다 받아 둔다
            raw = _get(f"{APP}/{quote(EXE)}")
            if hashlib.sha256(raw).hexdigest() != s["exe"]["sha256"]:
                raise UpdateError("받은 앱 창이 원본과 다릅니다. 아무것도 바꾸지 않았습니다. 몇 분 뒤 다시 해 주세요.")
            new[EXE] = raw
        if s["git"] and s["count"]:
            try:
                _git("merge", "--ff-only", "-q", s["sha"])
            except UpdateError as e:
                raise UpdateError(f"이 폴더에서 고친 파일과 겹쳐 받지 못했습니다. 아무것도 바꾸지 않았습니다.\n{e}") from e
        elif s["count"]:
            new.update(_download(s))
        if new:
            _swap(new, keep)
            for old in sorted((d for d in (ROOT / KEEP).iterdir() if re.fullmatch(r"\d{8}_\d{6}", d.name)), reverse=True)[5:]:
                shutil.rmtree(old, ignore_errors=True)
            if not any((ROOT / KEEP).iterdir()):           # 새로 생긴 파일뿐이라 남길 것이 없었다
                (ROOT / KEEP).rmdir()
        _seen.clear()
        _seen.update(at=time.time(), new=False, restart=bool(s["count"] or s["exe"]), packages=packages(), kept=keep.is_dir())
        return _shown()


def _shown() -> Dict[str, Any]:
    return {k: v for k, v in _seen.items() if k != "at"}


def look() -> Dict[str, Any]:
    """화면에 보일 것. 연결하지 못해도 오류를 내지 않고 why에 적는다. STUDIO_NO_UPDATE=1이면 묻지 않는다"""
    if os.environ.get("STUDIO_NO_UPDATE") == "1":
        return {"new": False}
    if not _seen.get("restart") and time.time() - _seen.get("at", 0) > REST:
        try:
            s = check()
            _seen.update(at=time.time(), new=bool(s["count"] or s["exe"]), titles=s["titles"][:12], count=s["count"], git=s["git"], exe=bool(s["exe"]), stuck=s["stuck"], why="")
        except UpdateError as e:
            _seen.update(at=time.time() - REST + 300, new=False, why=str(e))   # 5분 뒤에 다시 묻는다
    return _shown()


def told(s: Dict[str, Any]) -> List[str]:
    out = [f"· {t}" for t in s["titles"][:12]] + ([f"· 그 밖에 {len(s['titles']) - 12}가지"] if len(s["titles"]) > 12 else [])
    if s["count"] and not s["git"]:
        out.append(f"  (바뀐 파일 {s['count']}개)")
    return out + (["· 새 앱 창(AI Music Studio.exe)"] if s["exe"] else [])


def _studio_open() -> bool:
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{os.environ.get('STUDIO_PORT', '7880')}/api/health", timeout=3) as r:
            return json.loads(r.read()).get("service") == "AI Music Studio"
    except (OSError, ValueError, AttributeError):
        return False


def main() -> int:
    """update_studio.bat이 부른다. 10이면 패키지도 다시 준비해야 한다"""
    for f in (sys.stdout, sys.stderr):
        f.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    print("GitHub에서 새 버전을 찾는 중...")
    try:
        s = check()
        if not s["count"] and not s["exe"]:
            print("이미 최신 버전입니다.")
        else:
            print("\n새 버전이 있습니다.\n" + "\n".join(told(s)))
            if s["stuck"]:
                raise UpdateError(s["stuck"])
            if _studio_open():
                raise UpdateError("스튜디오가 켜져 있습니다. 닫은 뒤 다시 해 주세요.")
            if "--yes" not in sys.argv and input("\n받을까요? 곡과 작업은 그대로 둡니다. (y 입력 후 Enter) ").strip().lower() not in ("y", "yes", "ㅛ"):
                print("받지 않았습니다.")
                return 0
            kept = apply()["kept"]
            print("\n받았습니다. 이제 스튜디오를 켜면 됩니다." + (f"\n바꾸기 전 파일은 '{KEEP}' 폴더에 있습니다." if kept else ""))
    except EOFError:
        return 0
    except UpdateError as e:
        print(f"\n[멈춤] {e}")
        return 1
    if packages():
        print("\n쓰는 패키지가 바뀌었습니다. 이어서 다시 준비합니다.")
        return 10
    return 0


if __name__ == "__main__":
    sys.exit(main())
