"""ACE Music V1 Flash 설치와 업데이트. install_flash.bat이 부른다.

프로그램, 실행 환경, 모델을 모두 ace_music 폴더에 받는다. 모델을 켜지 않으므로 그래픽 메모리를 쓰지 않는다.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional

HOME = Path(__file__).resolve().parent.parent / "ace_music"
MODELS, SONGS, LOG = HOME / "models", HOME / "songs", HOME / "install.log"
RELEASE = "https://github.com/ACE-Music/ACE-Music-V1-Flash/releases/latest"
INSTALLER = RELEASE + "/download/install.ps1"
NEED_GB = 35  # 모델 약 13GB + 실행 환경(공식 문서에 크기가 없어 넉넉히)


def env() -> Dict[str, str]:
    """설치와 실행이 같은 폴더를 쓰게 하는 설정. C 드라이브에 쌓이지 않도록 모두 ace_music 안으로 모은다"""
    e = dict(os.environ)
    e.update(
        ACEMUSIC_INSTALL_DIR=str(HOME / "bin"),
        ACEMUSIC_RUNTIME_DIR=str(HOME / "runtime"),
        UV_CACHE_DIR=str(HOME / "cache" / "uv"),
        UV_PYTHON_INSTALL_DIR=str(HOME / "python"),
        HF_HOME=str(HOME / "cache" / "huggingface"),
        PYTHONUTF8="1",
    )
    # 이 스크립트를 돌리는 가상환경이 새 환경에 섞이지 않게 한다
    for k in ("VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME", "ACEMUSIC_PYTHON"):
        e.pop(k, None)
    return e


def find_exe() -> Optional[Path]:
    names = ("acemusic.exe", "acemusic")
    for d in (HOME / "bin", HOME / "bin" / "bin", Path.home() / ".local" / "bin"):
        for n in names:
            if (d / n).is_file():
                return d / n
    w = shutil.which("acemusic")
    return Path(w) if w else None


def _number(text: str) -> Optional[str]:
    m = re.search(r"\d+\.\d+\.\d+", text or "")
    return m[0] if m else None


def version(exe: Optional[Path]) -> Optional[str]:
    """설치된 프로그램의 버전. 모델은 켜지 않는다"""
    try:
        return _number(subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=30, env=env()).stdout) if exe else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def latest() -> Optional[str]:
    """공식 저장소의 최신 버전. releases/latest가 태그 주소로 넘어가는 것을 읽는다"""
    try:
        with urllib.request.urlopen(urllib.request.Request(RELEASE, method="HEAD"), timeout=15) as r:
            return _number(r.geturl())
    except (OSError, ValueError):
        return None


def newer(a: Optional[str], b: Optional[str]) -> bool:
    """a가 b보다 새 버전인지"""
    return bool(a and b) and [int(x) for x in a.split(".")] > [int(x) for x in b.split(".")]  # type: ignore[union-attr]


def has_models() -> bool:
    """언어 모델 폴더 이름은 그래픽카드에 맞춘 정밀도에 따라 lm, lm-int8처럼 다르다. 무게 파일까지 있어야 받은 것으로 본다"""
    return all(any(p.stat().st_size > 1_000_000 for p in MODELS.glob(d + "/*.safetensors")) for d in ("lm*", "dit*", "decoder*"))


def moved() -> bool:
    """설치한 뒤 폴더를 옮겼는지. 실행 환경(runtime)에 설치한 자리의 경로가 들어 있어 옮기면 켜지지 않는다"""
    try:
        was = json.loads((HOME / "installed.json").read_text(encoding="utf-8")).get("exe")
    except (OSError, ValueError, AttributeError):
        return False
    return bool(was) and find_exe() not in (None, Path(was))


def ready() -> bool:
    """설치가 끝까지 되었고 지금 자리에서 쓸 수 있는지. 끝났을 때만 installed.json을 쓴다"""
    return find_exe() is not None and (HOME / "installed.json").is_file() and has_models() and not moved()


def say(text: str = "") -> None:
    print(text, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(text + "\n")


def run(title: str, cmd: List[str]) -> bool:
    say(f"\n=== {title} ===")
    say("> " + " ".join(cmd))
    t = time.time()
    try:
        code = subprocess.call(cmd, env=env(), cwd=str(HOME))
    except OSError as e:
        say(f"실행하지 못했습니다: {e}")
        return False
    say(f"({'완료' if code == 0 else f'실패, 코드 {code}'}, {time.time() - t:.0f}초)")
    return code == 0


def stop(text: str) -> int:
    say(f"\n[멈춤] {text}")
    say(f"고친 뒤 install_flash.bat을 다시 누르면 이어서 진행합니다. 기록: {LOG}")
    return 1


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    HOME.mkdir(parents=True, exist_ok=True)
    say(f"\n########## {time.strftime('%Y-%m-%d %H:%M:%S')}")
    free = shutil.disk_usage(HOME).free / 1e9
    exe = find_exe()
    have, last = version(exe), latest()
    update = newer(last, have)
    say(f"ACE Music V1 Flash를 {'업데이트' if update else '설치'}합니다.")
    if exe:
        say(f"  버전         설치됨 {have or '확인 못 함'}, 최신 {last or '확인 못 함'}")
    say(f"  받는 곳      {HOME}")
    say(f"  크기         모델 9~13GB(그래픽카드에 따라 다름)와 실행 환경 (남은 공간 {free:.0f}GB)")
    say("  그래픽 메모리  쓰지 않습니다. 모델을 켜지 않고 파일만 받습니다.")
    say("  사용 조건     https://github.com/ACE-Music/ACE-Music-V1-Flash 의 모델 라이선스를 따릅니다.")
    say("               연 매출 50만 달러까지 상업적으로 쓸 수 있고, 결과물로 다른 AI를 학습시킬 수 없습니다.")
    if update:
        say(f"\n{have}을(를) {last}(으)로 바꿉니다. 받아 둔 모델과 곡은 그대로 두고, 실행 환경은 바뀐 것만 다시 받습니다.")
        say("이전 프로그램은 acemusic.previous.exe로 남습니다.")
    elif ready():
        say("\n이미 설치되어 있습니다. 다시 확인하며 빠진 것만 받습니다.")
    if moved():
        say("\n설치한 뒤 폴더를 옮겼습니다. 옮긴 모델과 곡은 그대로 쓰고, 실행 환경만 지우고 이 자리에 맞게 다시 만듭니다.")
    elif free < NEED_GB:
        say(f"\n주의: 남은 공간이 {NEED_GB}GB보다 적습니다. 중간에 멈출 수 있습니다.")
    if "--yes" not in sys.argv:
        try:
            if input("\n계속할까요? (y 입력 후 Enter) ").strip().lower() not in ("y", "yes", "ㅛ"):
                say("취소했습니다. 받은 것은 없습니다.")
                return 0
        except EOFError:
            return 0

    from flash import Flash  # flash.py가 이 파일을 쓰므로 여기서 부른다
    if Flash().find(wide=True):
        return stop("Flash가 켜져 있습니다. 스튜디오 화면 위의 'Flash 켜짐'을 눌러 끈 뒤 다시 해 주세요.")

    smi = shutil.which("nvidia-smi")
    if smi:
        r = subprocess.run([smi, "--query-gpu=name,memory.total,memory.used,driver_version", "--format=csv,noheader"], capture_output=True, text=True)
        say(f"\n그래픽카드: {r.stdout.strip() or '확인 못 함'}")
    else:
        say("\n주의: NVIDIA 그래픽카드를 확인하지 못했습니다.")

    if not exe or update:
        ps = shutil.which("powershell") or shutil.which("pwsh")
        if not ps:
            return stop("PowerShell을 찾지 못했습니다.")
        if not run(f"1/3 프로그램 {'업데이트' if update else '설치'} (공식 설치 스크립트)", [ps, "-NoProfile", "-Command", f"$ErrorActionPreference='Stop'; irm {INSTALLER} | iex"]):
            return stop("프로그램을 설치하지 못했습니다. 인터넷 연결과 백신 알림을 확인해 주세요.")
        exe = find_exe()
        if update and newer(last, version(exe)):           # iex로 돌린 스크립트는 실패해도 코드 0으로 끝날 수 있다
            return stop(f"업데이트했는데 아직 {version(exe)}입니다. 위의 오류를 확인해 주세요. 이전 버전은 그대로 쓸 수 있습니다.")
        if not exe:
            return stop("설치는 끝났는데 acemusic 프로그램을 찾지 못했습니다. 이 창의 글을 Claude에게 보내 주세요.")
    say(f"프로그램: {exe}")

    old = HOME / "runtime"
    if moved() and old.is_dir():                           # 남겨 두면 다 된 것으로 보고 건너뛸 수 있다
        say("\n옮기기 전의 실행 환경을 지우는 중...")
        shutil.rmtree(f"\\\\?\\{old}" if os.name == "nt" else old, ignore_errors=True)   # 260자가 넘는 경로가 들어 있다
        if old.exists():
            return stop(f"옮기기 전의 실행 환경을 지우지 못했습니다. 이 폴더를 직접 지운 뒤 다시 해 주세요: {old}")

    run("이 PC에 맞는 설정 확인", [str(exe), "hardware"])
    if not run("2/3 실행 환경 준비", [str(exe), "setup", "--models", str(MODELS)]):
        extra = "" if shutil.which("uv") else " uv가 없어서일 수 있습니다. 명령 프롬프트에서 'winget install astral-sh.uv'를 실행한 뒤 다시 해 보세요."
        return stop("실행 환경을 준비하지 못했습니다." + extra)
    run("받을 모델 확인", [str(exe), "download", "--models", str(MODELS), "--dry-run"])
    if not run("3/3 모델 받기 (오래 걸립니다)", [str(exe), "download", "--models", str(MODELS)]):
        return stop("모델을 다 받지 못했습니다.")
    if not has_models():
        return stop(f"모델 폴더가 예상과 다릅니다: {[p.name for p in MODELS.iterdir()] if MODELS.is_dir() else '없음'}")
    SONGS.mkdir(exist_ok=True)
    (HOME / "installed.json").write_text(json.dumps({"exe": str(exe), "version": version(exe), "at": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False), encoding="utf-8")
    dup = Path.home() / ".local" / "share" / "acemusic" / "models"
    if dup.is_dir() and dup.resolve() != MODELS.resolve():
        say(f"\n참고: 공식 설치 스크립트가 같은 모델을 {dup} 에도 받아 두었습니다.")
        say("스튜디오는 ace_music 폴더의 모델을 씁니다. Flash로 곡이 잘 만들어지는 것을 확인한 뒤 지워도 됩니다.")
    say("\n설치가 끝났습니다. 아직 켜지 않았으므로 그래픽 메모리는 그대로입니다.")
    say("곡을 만들 때 스튜디오 화면 위의 'Flash 꺼짐'을 눌러 켜세요.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
