"""새 버전 받기. 진짜 GitHub 대신 이 PC의 가짜 서버와 임시 저장소를 쓴다"""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import unquote

from common import ROOT, temp

sys.path.insert(0, str(ROOT / "studio"))
import update as U

NEW = {"studio/server.py": b"new\n", "studio/web/a.js": b"js\n", "find.bat": b"@echo off\nrem x\n", "requirements.txt": b"fastapi==1.0\n", "same.txt": b"a\nb\n", "app/main.rs": b"rs\n"}
SHA = "c" * 40


class GitHub(BaseHTTPRequestHandler):
    files, broken, exe, source, down = NEW, "", b"MZ new", U._tree({"main.rs": b"rs\n"}), False

    def do_GET(self):
        c, path = type(self), unquote(self.path)
        if c.down:
            return self.reply(b"{}", 403)
        if path.startswith("/repo.git/info/refs"):
            return self.reply(f"001e# service=git-upload-pack\n0000003f{'a' * 40} refs/heads/app-exe\n003d{SHA} refs/heads/main\n0000".encode())
        if path == "/atom":
            return self.reply("<feed><title>Recent</title><entry><title>\n  새 기능 &amp; 고침\n</title></entry><entry><title>옛것</title></entry></feed>".encode())
        if path == f"/zip/{SHA}":
            f = io.BytesIO()
            with zipfile.ZipFile(f, "w") as z:
                z.writestr("repo-c1/", b"")
                for p, b in c.files.items():
                    z.writestr(f"repo-c1/{p}", b)
            return self.reply(f.getvalue().replace(b"new\n", b"bad\n", 1) if c.broken == "zip" else f.getvalue())
        if path == "/exe/app.json" and c.exe:
            return self.reply(json.dumps({"source": c.source, "sha256": hashlib.sha256(c.exe).hexdigest(), "size": 1}).encode())
        if path == f"/exe/{U.EXE}" and c.exe:
            return self.reply(c.exe + b"!" if c.broken == "exe" else c.exe)
        self.reply(b"", 404)

    def reply(self, body, code=200):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class Box(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = ThreadingHTTPServer(("127.0.0.1", 0), GitHub)
        threading.Thread(target=cls.web.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.web.shutdown()
        cls.web.server_close()

    def setUp(self):
        GitHub.files, GitHub.broken, GitHub.exe, GitHub.source, GitHub.down = dict(NEW), "", b"MZ new", U._tree({"main.rs": b"rs\n"}), False
        self.d = temp("update") / "스튜디오 (사본)"
        self.d.mkdir()
        at = f"http://127.0.0.1:{self.web.server_port}"
        for k, v in (("ROOT", self.d), ("GIT", at + "/repo.git"), ("ATOM", at + "/atom"), ("ZIP", at + "/zip"), ("APP", at + "/exe")):
            p = mock.patch.object(U, k, v)
            p.start()
            self.addCleanup(p.stop)
        U._seen.clear()
        self.addCleanup(U._seen.clear)
        self.env = mock.patch.dict(os.environ)
        self.env.start()
        self.addCleanup(self.env.stop)
        os.environ.pop("STUDIO_NO_UPDATE", None)

    def put(self, **files):
        for p, b in files.items():
            f = self.d / p.replace("__", "/")
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b)

    def all(self):
        return {f.relative_to(self.d).as_posix(): f.read_bytes() for f in self.d.rglob("*") if f.is_file() and ".git" not in f.parts}


class Copied(Box):
    """그냥 복사한 폴더(.git이 없음)"""

    def setUp(self):
        super().setUp()
        self.put(studio__x=b"mine", songs__a=b"song")
        for p, b in {"studio/server.py": b"old\n", "same.txt": b"a\r\nb\r\n", "단어장.txt": b"words", U.EXE: b"MZ old"}.items():
            (self.d / p).write_bytes(b)

    def test_takes_what_changed(self):
        s = U.look()
        self.assertEqual((s["new"], s["count"], s["titles"], s["exe"]), (True, 5, ["새 기능 & 고침"], True))
        s = U.apply()
        self.assertTrue(s["restart"] and s["kept"])
        now = self.all()
        self.assertEqual((now["studio/server.py"], now["studio/web/a.js"], now[U.EXE]), (b"new\n", b"js\n", b"MZ new"))
        self.assertEqual(now["find.bat"], b"@echo off\r\nrem x\r\n")   # cmd가 읽을 수 있는 줄바꿈
        self.assertEqual((now["same.txt"], now["studio/x"], now["songs/a"], now["단어장.txt"]), (b"a\r\nb\r\n", b"mine", b"song", b"words"))
        kept = {p.split("/", 2)[2]: b for p, b in now.items() if p.startswith(U.KEEP)}
        self.assertEqual(kept, {"studio/server.py": b"old\n", U.EXE: b"MZ old"})
        s = U.check()
        self.assertEqual((s["count"], s["exe"]), (0, None))

    def test_nothing_to_keep_leaves_no_folder(self):
        (self.d / U.EXE).unlink()
        GitHub.files = {"same.txt": b"a\nb\n", "requirements.txt": b"", "app/main.rs": b"rs\n"}
        self.assertFalse(U.apply()["kept"])
        self.assertEqual((self.d / U.EXE).read_bytes(), b"MZ new")
        self.assertFalse((self.d / U.KEEP).exists())

    def test_damaged_download_changes_nothing(self):
        before = self.all()
        GitHub.broken = "exe"
        with self.assertRaisesRegex(U.UpdateError, "앱 창이 원본과"):
            U.apply()
        GitHub.broken = "zip"
        with self.assertRaisesRegex(U.UpdateError, "깨졌습니다"):
            U.apply()
        self.assertEqual(self.all(), before)

    def test_goes_back_when_a_file_is_stuck(self):
        before, real = self.all(), os.replace

        def stuck(a, b):
            if str(b).endswith("requirements.txt"):
                raise OSError("막힘")
            real(a, b)
        with mock.patch.object(U.os, "replace", stuck), self.assertRaisesRegex(U.UpdateError, "되돌렸습니다"):
            U.apply()
        self.assertEqual({p: b for p, b in self.all().items() if not p.startswith(U.KEEP)}, before)

    def test_never_writes_outside(self):
        GitHub.files = {"../밖.txt": b"x"}
        with self.assertRaisesRegex(U.UpdateError, "받을 수 없는"):
            U.apply()
        self.assertFalse((self.d.parent / "밖.txt").exists())

    def test_app_made_from_other_code_is_not_taken(self):
        GitHub.source = "다른 app"
        self.assertIsNone(U.check()["exe"])

    def test_offline_is_quiet(self):
        GitHub.down = True
        s = U.look()
        self.assertFalse(s["new"])
        self.assertIn("조금 뒤", s["why"])
        os.environ["STUDIO_NO_UPDATE"] = "1"
        with mock.patch.object(U, "check", side_effect=AssertionError):
            self.assertEqual(U.look(), {"new": False})

    def test_packages(self):
        info = self.d / ".venv" / "Lib" / "site-packages" / "fastapi-1.0.dist-info"
        info.mkdir(parents=True)
        (info / "METADATA").write_text("Metadata-Version: 2.1\nName: FastAPI\nVersion: 1.0\n", encoding="utf-8")
        self.assertFalse(U.apply()["packages"])
        (self.d / "requirements.txt").write_text("fastapi==2.0\n", encoding="utf-8")
        self.assertTrue(U.packages())


@unittest.skipUnless(shutil.which("git"), "Git이 없다")
class Cloned(Box):
    """저장소를 복제한 폴더"""

    def git(self, *args, at=None):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false", "-C", str(at or self.d), *args],
                              check=True, capture_output=True).stdout.decode().strip()

    def commit(self, at, text, **files):
        for p, b in files.items():
            f = at / p.replace("__", "/")
            f.parent.mkdir(exist_ok=True)
            f.write_bytes(b)
        self.git("add", "-A", at=at)
        self.git("commit", "-q", "-m", text, at=at)

    def setUp(self):
        super().setUp()
        GitHub.exe = None
        self.up = self.d.parent / "up"
        self.up.mkdir()
        self.git("init", "-q", "-b", "main", at=self.up)
        self.commit(self.up, "처음", a=b"1", b=b"1", app__m=b"1")
        self.git("clone", "-q", str(self.up), str(self.d), at=self.up)
        p = mock.patch.object(U, "GIT", str(self.up))
        p.start()
        self.addCleanup(p.stop)

    def test_moves_forward(self):
        self.assertFalse(U.look()["new"])
        U._seen.clear()
        self.commit(self.up, "둘째", a=b"2")
        self.commit(self.up, "셋째", a=b"3")
        (self.d / "b").write_bytes(b"mine")                # 겹치지 않는 고친 파일은 남는다
        (self.d / "requirements.txt").write_bytes(b"")
        self.assertEqual(U.look()["titles"], ["셋째", "둘째"])
        self.assertTrue(U.apply()["restart"])
        self.assertEqual(((self.d / "a").read_bytes(), (self.d / "b").read_bytes()), (b"3", b"mine"))
        self.assertEqual(self.git("rev-parse", "HEAD"), self.git("rev-parse", "HEAD", at=self.up))

    def test_own_work_is_not_touched(self):
        self.commit(self.up, "둘째", a=b"2")
        (self.d / "a").write_bytes(b"mine")
        with self.assertRaisesRegex(U.UpdateError, "겹쳐"):
            U.apply()
        self.assertEqual((self.d / "a").read_bytes(), b"mine")
        self.commit(self.d, "내 것", a=b"mine")
        with self.assertRaisesRegex(U.UpdateError, "직접 합쳐"):
            U.apply()

    def test_names_a_folder_like_git(self):
        files = {"b.rs": b"1", "b/x.txt": b"2", "b/c/y": b"3", "a.b": b"", "b-c": b"4"}
        for p, b in files.items():
            (self.up / "app" / p).parent.mkdir(parents=True, exist_ok=True)
            (self.up / "app" / p).write_bytes(b)
        self.commit(self.up, "여러 파일")
        self.assertEqual(U._tree({"m": b"1", **files}), self.git("rev-parse", "HEAD:app", at=self.up))

    def test_app_changed_here_is_kept(self):
        GitHub.exe, GitHub.source = b"MZ new", self.git("rev-parse", "HEAD:app")
        self.assertTrue(U.check()["exe"])
        (self.d / "app" / "m").write_bytes(b"editing")
        self.assertIsNone(U.check()["exe"])


if __name__ == "__main__":
    unittest.main()
