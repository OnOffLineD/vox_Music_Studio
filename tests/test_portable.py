"""폴더를 옮겨도 켜지는지. 파이썬과 패키지는 복사하지 않고 이어 붙여(정션) 쓴다"""
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from common import ROOT, np, temp

sys.path.insert(0, str(ROOT / "studio"))
import flash_setup


@unittest.skipUnless(os.name == "nt", "Windows의 실행 파일(.bat)을 시험한다")
class Moved(unittest.TestCase):
    def setUp(self):
        self.d = temp("moved") / "옮긴 폴더 (사본)"
        (self.d / ".venv" / "Lib").mkdir(parents=True)
        (self.d / ".venv" / "Scripts").mkdir()
        (self.d / "python").mkdir()
        shutil.copy(ROOT / "find_python.bat", self.d)

    def link(self, to, at):
        import _winapi
        _winapi.CreateJunction(str(to), str(at))
        self.addCleanup(os.rmdir, at)                      # 이은 자리만 지운다. 안의 것은 그대로다

    def find(self, then=""):
        """find_python.bat이 고른 파이썬. then은 그 파이썬으로 이어서 돌릴 코드"""
        go = self.d / "go.bat"
        go.write_text('@echo off\nchcp 65001 >nul\ncall "%~dp0find_python.bat"\nif not defined VENV_PY exit /b 9\n"%VENV_PY%" "%~dp0go.py"\n', encoding="utf-8")
        (self.d / "go.py").write_text("import sys\nprint(sys.executable)\n" + then, encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONNOUSERSITE", "VENV_PY")}
        r = subprocess.run(["cmd", "/d", "/c", str(go)], capture_output=True, env=dict(env, PYTHONUTF8="1"), timeout=120)
        return r.returncode, r.stdout.decode("utf-8", "replace").split("\n")

    def test_uses_the_python_inside(self):
        """.venv의 python.exe가 옛 자리를 가리켜 켜지지 않아도, 폴더 안의 파이썬과 패키지로 켠다"""
        self.link(Path(sys.base_prefix).resolve(), self.d / "python" / "cpython-3.11.99-windows-x86_64-none")
        self.link(Path(np.__file__).resolve().parent.parent, self.d / ".venv" / "Lib" / "site-packages")
        (self.d / ".venv" / "Scripts" / "python.exe").write_bytes(b"broken")
        code, out = self.find("import numpy, scipy.signal, soundfile, fastapi\nprint(sys.base_prefix)\nprint(numpy.__file__)\n")
        self.assertEqual(code, 0, out)
        for line in out[:3]:
            self.assertTrue(line.startswith(str(self.d)), out)

    def test_nothing_to_use(self):
        self.assertEqual(self.find()[0], 9)
        self.link(Path(sys.base_prefix).resolve(), self.d / "python" / "cpython-3.11.99-windows-x86_64-none")
        self.assertEqual(self.find()[0], 9, "패키지가 없는 파이썬을 골랐다")


class MovedFlash(unittest.TestCase):
    def setUp(self):
        self.home = temp("flash") / "ace_music"
        for f in ("bin/acemusic.exe", "models/lm-int8/a.safetensors", "models/dit/a.safetensors", "models/decoder/a.safetensors"):
            p = self.home / f
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"0" * 1_000_001)
        for k, v in (("HOME", self.home), ("MODELS", self.home / "models"), ("SONGS", self.home / "songs"), ("LOG", self.home / "install.log")):
            p = mock.patch.object(flash_setup, k, v)
            p.start()
            self.addCleanup(p.stop)

    def installed(self, exe):
        (self.home / "installed.json").write_text(json.dumps({"exe": str(exe), "version": "0.4.0"}), encoding="utf-8")

    def test_moved_is_not_ready(self):
        self.assertEqual((flash_setup.moved(), flash_setup.ready()), (False, False))
        self.installed(self.home / "bin" / "acemusic.exe")
        self.assertEqual((flash_setup.moved(), flash_setup.ready()), (False, True))
        self.installed(r"Q:\예전 자리\ace_music\bin\acemusic.exe")
        self.assertEqual((flash_setup.moved(), flash_setup.ready()), (True, False))

    def install(self):
        """설치 프로그램을 부르지 않고 순서만 본다. 실행 환경이 있던 채로 준비했는지 돌려준다"""
        import flash
        seen = []
        with mock.patch.object(flash_setup, "run", lambda title, cmd: seen.append((cmd[1], (self.home / "runtime").exists())) or True), \
                mock.patch.object(flash_setup, "version", lambda exe: "0.4.0"), mock.patch.object(flash_setup, "latest", lambda: "0.4.0"), \
                mock.patch.object(flash_setup, "say"), mock.patch.object(flash_setup.shutil, "which", lambda n: None), \
                mock.patch.object(flash.Flash, "find", lambda self, wide=False: None), mock.patch.object(sys, "argv", ["x", "--yes"]):
            self.assertEqual(flash_setup.main(), 0)
        return dict(seen)["setup"]

    def test_reinstall_after_moving(self):
        """옮긴 뒤에는 실행 환경만 지우고 다시 만든다. 옮기지 않았으면 지우지 않는다"""
        deep = self.home / "runtime" / "venv" / ("가" * 100) / ("나" * 100)
        os.makedirs(f"\\\\?\\{deep}" if os.name == "nt" else deep)
        (self.home / "songs").mkdir()
        (self.home / "songs" / "곡.flac").write_bytes(b"x")
        self.installed(self.home / "bin" / "acemusic.exe")
        self.assertTrue(self.install())
        self.installed(r"Q:\예전 자리\ace_music\bin\acemusic.exe")
        self.assertFalse(self.install())
        self.assertTrue(flash_setup.ready())
        self.assertTrue((self.home / "songs" / "곡.flac").exists())


if __name__ == "__main__":
    unittest.main()
