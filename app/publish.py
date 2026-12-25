"""앱 창(AI Music Studio.exe)을 GitHub의 app-exe 브랜치에 올린다. publish_app.bat이 만든 뒤 부른다.

이 브랜치에는 최신 앱과 app.json만 있고 기록을 쌓지 않는다(올릴 때마다 커밋 하나로 바꾼다). 다른 PC는 studio/update.py가 받는다.
"""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXE = "AI Music Studio.exe"


def git(*args: str, data: bytes = b"") -> str:
    r = subprocess.run(["git", "-C", str(ROOT), *args], input=data, capture_output=True)
    if r.returncode:
        sys.exit(f"[멈춤] {r.stderr.decode('utf-8', 'replace').strip()}")
    return r.stdout.decode("utf-8", "replace").strip()


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    if git("status", "--porcelain", "--", "app"):
        sys.exit("[멈춤] app 폴더에 커밋하지 않은 것이 있습니다. 먼저 커밋해 주세요.")
    exe = (ROOT / EXE).read_bytes()
    if any(Path.home().name.encode(code) in exe for code in ("utf-8", "utf-16-le")):
        sys.exit("[멈춤] 앱 안에 이 PC의 사용자 이름이 들어 있습니다. build_app.bat으로 다시 만들어 주세요.")
    info = {"source": git("rev-parse", "HEAD:app"), "sha256": hashlib.sha256(exe).hexdigest(), "size": len(exe)}
    rows = {EXE: exe, "app.json": json.dumps(info, indent=1).encode()}
    tree = git("mktree", data="".join(f"100644 blob {git('hash-object', '-w', '--stdin', data=raw)}\t{name}\n" for name, raw in rows.items()).encode())
    commit = git("commit-tree", tree, "-m", f"앱 창 (app {info['source'][:7]})")
    git("push", "--force", "origin", f"{commit}:refs/heads/app-exe")
    print(f"올렸습니다: {EXE} ({len(exe) / 1e6:.1f}MB, app {info['source'][:7]})")


if __name__ == "__main__":
    main()
