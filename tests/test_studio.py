"""스튜디오를 임시 사본에서 실제로 켜고 화면이 쓰는 주소로 끝까지 써 본다.
Flash 자리에는 같은 API로 답하는 가짜를 세운다. 그래픽 메모리를 쓰지 않고 진짜 Flash에는 연결하지 않는다."""
import json
import logging
import shutil
import sys
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from common import LYRICS, ROOT, SR, score_of, song, temp, tools

ABC = "X:1\nT:t\nM:4/4\nL:1/8\nQ:1/4=90\nK:C\nV:1 name=\"Vocal\"\nV:2 name=\"Ins\"\n"


class FakeFlash(BaseHTTPRequestHandler):
    """caption에 적은 말대로 움직인다: queue(두 번은 줄을 섬), slow(멈출 때까지 만듦), fail(실패), wrong(엉뚱한 계획)"""
    songs, deleted, audio, on = {}, [], b"", True
    PLANS = ["A calm lo-fi hip-hop piece with soft piano and acoustic guitar.", "An explosive big band swing track with powerful female vocals."]

    def log_message(self, *a):
        pass

    def reply(self, body, code=200, kind="application/json"):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self.go({})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.go(json.loads(self.rfile.read(n) or b"{}"))

    def go(self, body):
        c, path = type(self), urllib.parse.urlparse(self.path).path
        if path == "/api/identity":
            return self.reply({"service": "acemusic" if c.on else "off"})
        if path == "/api/info":
            return self.reply({"readiness": "ready", "busy": False})
        if path == "/api/sessions":
            sid = uuid.uuid4().hex
            c.songs[sid] = dict(body, n=0, stop=False)
            return self.reply({"id": sid, "status": "queued", "options": {"seed": body.get("seed") or 7}})
        if path == "/api/library":
            s = c.songs.get(body["id"])
            if s and (s["stop"] or s.get("done")):
                c.deleted.append(body["id"])
                return self.reply({"ok": True})
            return self.reply({"error": "still running"}, 409)
        sid, _, what = path.removeprefix("/api/sessions/").partition("/")
        s = c.songs.get(sid)
        if not s:
            return self.reply({"error": "no such session"}, 404)
        cap = s.get("caption") or ""
        if what == "retake":
            new = uuid.uuid4().hex
            c.songs[new] = dict(caption="", n=0, stop=False, kept=body["seconds"])
            return self.reply({"id": new, "status": "queued", "options": {"seed": body["seed"]}})
        if what == "stop":
            s["stop"] = True
            return self.reply({"ok": True})
        if what == "events":
            s["n"] += 1
            if "queue" in cap and s["n"] <= 2:
                return self.reply({"error": "os error 2"}, 500)
            if "fail" in cap:
                return self.reply({"status": "failed", "events": [{"seq": 1, "event": "error", "message": "out of memory"}] if "since=0" in self.path else []})
            wrong = "wrong" in cap and not (s.get("seed") or 0) % 2
            plan = {"bpm": s.get("bpm") or 90, "keyscale": "B♭ major", "timesignature": "4", "duration": 20, "language": "unknown", "caption": s.get("plan_caption") or c.PLANS[wrong]}
            ev = [{"seq": 1, "event": "metadata", "metadata": plan}, {"seq": 2, "event": "abc_final", "text": ABC}]
            if "slow" in cap:
                return self.reply({"status": "stopped" if s["stop"] else "running", "events": ev[:1] if "since=0" in self.path else []})
            if s.get("music") is False:
                ev = ev[:1]
            s["done"] = True
            return self.reply({"status": "complete", "events": ev if "since=0" in self.path else []})
        if what == "flac":
            return self.reply(c.audio, kind="audio/flac")
        if what == "":
            return self.reply({"status": "queued" if "queue" in cap and s["n"] <= 2 else "running"})
        self.reply({"error": what}, 404)


class Studio(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import os

        import soundfile as sf
        box = cls.box = temp("box")
        for d in ("studio", "voxdraft"):
            shutil.copytree(ROOT / d, box / d, ignore=shutil.ignore_patterns("__pycache__"))
        cls.truth = song(0, box)
        x, _ = sf.read(cls.truth["file"])
        sf.write(str(box / "t.flac"), x[:SR * 20], SR)
        FakeFlash.audio = (box / "t.flac").read_bytes()
        cls.fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeFlash)
        threading.Thread(target=cls.fake.serve_forever, daemon=True).start()

        os.environ.update(STUDIO_KEEP_FLASH="1", STUDIO_PORT="1")
        for m in ("keep", "log", "library", "flash", "flash_setup", "vox", "server"):   # 다른 시험이 읽어 둔 것 말고 사본을 쓴다
            sys.modules.pop(m, None)
        sys.path.insert(0, str(box / "studio"))
        import flash
        flash.PORTS = range(cls.fake.server_port, cls.fake.server_port + 1)
        import log
        import server
        import uvicorn
        assert Path(server.__file__).is_relative_to(box) and str(flash.setup.HOME).startswith(str(box))
        cls.server, cls.flash = server, flash
        conf = log.server_config()
        conf["handlers"]["default"] = conf["handlers"]["access"] = {"class": "logging.NullHandler"}
        for h in list(log.LOG.handlers):                   # 화면에는 시험 결과만 나오게
            if type(h) is logging.StreamHandler:
                log.LOG.removeHandler(h)

        @server.app.get("/api/boom")
        def boom():
            raise ZeroDivisionError("주소를 처리하다 난 오류")
        cls.web = uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=0, log_config=conf))
        cls.runner = threading.Thread(target=cls.web.run, daemon=True)
        cls.runner.start()
        while not cls.web.started:
            time.sleep(0.05)
        cls.port = cls.web.servers[0].sockets[0].getsockname()[1]

    @classmethod
    def tearDownClass(cls):
        cls.web.should_exit = True
        cls.runner.join(20)                                # 끄면서 적는 기록까지 끝난 뒤에 파일을 놓는다
        cls.fake.shutdown()
        cls.fake.server_close()
        for h in list(logging.getLogger("studio").handlers):
            h.close()

    def call(self, path, body=None, method=None, raw=None, kind="application/json"):
        data = raw if raw is not None else None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data, {"Content-Type": kind} if data else {}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                out = r.read()
                return json.loads(out) if "json" in r.headers["Content-Type"] else out
        except urllib.error.HTTPError as e:
            return {"code": e.code, **(json.loads(e.read() or b"{}") if "json" in e.headers.get("Content-Type", "") else {})}

    def wait(self, res, until=("completed", "failed"), limit=60):
        self.assertIn("job_id", res, res)
        t = time.time()
        while time.time() - t < limit:
            j = self.call(f"/api/jobs/{res['job_id']}")
            if j["status"] in until:
                return j
            time.sleep(0.1)
        self.fail(f"끝나지 않음: {j}")

    def tracks(self):
        return self.call("/api/tracks")["tracks"]

    def log(self):
        return (self.box / "logs" / "studio_1.log").read_text(encoding="utf-8")

    # ---------- 화면과 곡 만들기 ----------
    def test_pages(self):
        page = self.call("/").decode()
        for f in ("app.js", "flash.js", "vox.js", "styles.css", "vox.css"):
            self.assertIn(f"/static/{f}", page)
            self.assertGreater(len(self.call(f"/static/{f}")), 500)
        self.assertTrue(self.call("/api/flash/status")["running"])

    def test_make_a_song(self):
        j = self.wait(self.call("/api/generate", {"title": "곡", "caption": "queue calm", "seed": 5, "use_random_seed": False}))
        self.assertEqual(j["status"], "completed", j)
        t = next(t for t in self.tracks() if t["id"] == j["result"]["tracks"][0]["id"])
        self.assertEqual((t["title"], t["seed"], t["metas"]["bpm"], t["score"], round(t["duration"])), ("곡", 5, 90, True, 20))
        self.assertEqual(len(self.call(t["audio_url"])), len(FakeFlash.audio))
        self.assertIn(f"작업 {j['id']} 시작: 곡", self.log())
        self.assertIn(f"작업 {j['id']} 끝", self.log())
        r = self.wait(self.call("/api/retake", {"track_id": t["id"], "seconds": 8}))
        self.assertEqual(r["result"]["tracks"][0]["title"], "곡 (0:08부터 새로)")
        self.assertEqual(self.call(f"/api/tracks/{t['id']}", method="DELETE")["deleted"], True)
        self.assertNotIn(t["id"], [x["id"] for x in self.tracks()])

    def test_plans_first_then_songs(self):
        """계획만 받아 고르고, 고른 것만 그대로 곡이 된다. 한국어 설명은 영어로 간다"""
        FakeFlash.songs.clear()
        ask = {"caption": "wrong, 잔잔한 로우파이, 피아노, 뚱땅거리는", "instrumental": True, "vocal_language": "unknown", "seed": 10, "use_random_seed": False}
        j = self.wait(self.call("/api/plan", dict(ask, count=3)))
        self.assertEqual(j["status"], "completed", j)
        sent = list(FakeFlash.songs.items())
        self.assertEqual([(s["caption"], s["seed"], s["abc"], s["music"]) for _, s in sent], [("wrong, calm lo-fi, piano", n, False, False) for n in (10, 11, 12)])
        t = time.time()
        while not {k for k, _ in sent} <= set(FakeFlash.deleted) and time.time() - t < 10:
            time.sleep(0.1)
        self.assertLessEqual({k for k, _ in sent}, set(FakeFlash.deleted))     # 소리 없는 항목을 남기지 않는다
        plans = j["result"]["plans"]
        self.assertEqual([p["seed"] for p in plans], [11, 10, 12])             # 요청에 가까운 것부터
        self.assertEqual((plans[0]["missing"], plans[0]["voice"]), ([], False))
        self.assertEqual((plans[1]["missing"], plans[1]["voice"]), (["로파이", "피아노", "잔잔함"], True))

        FakeFlash.songs.clear()
        j = self.wait(self.call("/api/generate", dict(ask, title="고른 곡", batch_size=4, plans=[plans[0], plans[2]])))
        made = list(FakeFlash.songs.values())
        self.assertEqual([(s["plan_caption"], s["seed"], s["bpm"], s["keyscale"], s["timesignature"], s["duration"], s["abc"]) for s in made],
                         [(FakeFlash.PLANS[k], n, 90, "B♭ major", 4, 20, True) for k, n in ((0, 11), (1, 12))])
        self.assertFalse(any("language" in s or "plan_caption_prompt" in s or s.get("music") is False for s in made))  # "unknown"은 Flash가 거절한다
        tracks = j["result"]["tracks"]
        self.assertEqual([(t["title"], t["seed"], t["params"]["plan"]["caption"]) for t in tracks], [("고른 곡 #1", 11, FakeFlash.PLANS[0]), ("고른 곡 #2", 12, FakeFlash.PLANS[1])])
        self.assertEqual((tracks[0]["params"]["sent"], "plans" in tracks[0]["params"], tracks[0]["metas"]["plan"]["missing"]), ("wrong, calm lo-fi, piano", False, []))
        self.assertTrue(tracks[0]["caption"].startswith("wrong, 잔잔한"))       # 목록에는 적은 그대로 보인다

    def test_plan_of_a_sung_song_keeps_the_language(self):
        FakeFlash.songs.clear()
        plan = {"caption": "A ballad.", "language": "en", "seed": 3}
        for lang, want in (("ko", "ko"), ("unknown", "en")):
            self.wait(self.call("/api/generate", {"caption": "외계인", "lyrics": "[Verse]\n가나다", "vocal_language": lang, "plans": [plan]}))
            s = list(FakeFlash.songs.values())[-1]
            self.assertEqual((s["language"], s["lyrics"], s["caption"], s["plan_caption_prompt"]), (want, "[Verse]\n가나다", "외계인", True))

    def test_plan_can_wait_stop_and_fail(self):
        j = self.wait(self.call("/api/plan", {"caption": "queue", "count": 1}))
        self.assertEqual(len(j["result"]["plans"]), 1)
        self.assertIn("out of memory", self.wait(self.call("/api/plan", {"caption": "fail"}))["error"])
        self.assertEqual(self.call("/api/plan", {"caption": " "})["code"], 400)
        r = self.call("/api/plan", {"caption": "slow"})
        self.wait(r, ("running",))
        self.call(f"/api/jobs/{r['job_id']}/cancel", {})
        self.assertIn("멈췄습니다", self.wait(r, limit=10)["error"])

    def test_failure_is_written_with_reason(self):
        j = self.wait(self.call("/api/generate", {"caption": "fail"}))
        self.assertEqual(j["status"], "failed")
        self.assertIn("out of memory", j["error"])
        text = self.log().split(f"작업 {j['id']} 실패")[1]
        self.assertIn("Traceback", text)
        self.assertIn("flash.py", text)

    def test_stop_while_making(self):
        before = len(self.tracks())
        r = self.call("/api/generate", {"caption": "slow lofi", "instrumental": True})
        self.wait(r, ("running",))
        time.sleep(1)
        plan = self.call(f"/api/jobs/{r['job_id']}")["plan"]   # 멈출지 정할 수 있게 만드는 중에 보인다
        self.assertIn({"label": "로파이", "asked": True}, plan["tags"])
        self.call(f"/api/jobs/{r['job_id']}/cancel", {})
        j = self.wait(r, limit=10)
        self.assertIn("멈췄습니다", j["error"])
        self.assertEqual(len(self.tracks()), before)
        t = time.time()
        while not FakeFlash.deleted and time.time() - t < 10:
            time.sleep(0.2)
        self.assertTrue(FakeFlash.deleted)                 # 만들다 만 조각도 지운다
        self.assertNotIn("Traceback", self.log().split(f"작업 {j['id']} 멈춤")[1].split("작업 ")[0])

    def test_bad_values_are_told_in_words(self):
        """화면은 detail을 그대로 보여 주므로 목록이면 [object Object]로 보인다"""
        for body, want in (({"bpm": 20}, "BPM: 30 이상으로"), ({"bpm": 92.5}, "BPM: 소수점 없이"), ({"duration": 700}, "길이: 600 이하로"), ({"batch_size": "x"}, "동시 생성 수: 값을 확인")):
            r = self.call("/api/generate", dict(body, caption="x"))
            self.assertEqual(r["code"], 422)
            self.assertIn(want, r["detail"])

    def test_search_looks_only_at_what_is_shown(self):
        j = self.wait(self.call("/api/generate", {"title": "찾을 곡", "caption": "calm piano"}))
        self.assertEqual(self.call("/api/tracks?search=text2")["tracks"], [])
        self.assertIn(j["result"]["tracks"][0]["id"], [t["id"] for t in self.call("/api/tracks?search=PIANO")["tracks"]])

    @unittest.skipUnless(sys.platform == "win32", "재생 중인 파일을 못 지우는 것은 Windows뿐이다")
    def test_song_being_played_is_not_half_deleted(self):
        t = self.wait(self.call("/api/generate", {"title": "듣는 곡", "caption": "x"}))["result"]["tracks"][0]
        f = Path(t["file_path"])
        with open(f, "rb"):
            r = self.call(f"/api/tracks/{t['id']}", method="DELETE")
            self.assertEqual(r["code"], 409)
            self.assertIn("재생을 멈추고", r["detail"])
            self.assertIn(t["id"], [x["id"] for x in self.tracks()])
        self.assertTrue(self.call(f"/api/tracks/{t['id']}", method="DELETE")["deleted"])
        self.assertFalse(f.parent.exists())                # 빈 폴더도 남기지 않는다

    def test_refuses_when_flash_is_off(self):
        FakeFlash.on = False
        self.server.flash._seen = (0.0, {})
        try:
            self.assertEqual(self.call("/api/generate", {"caption": "x"})["code"], 409)
        finally:
            FakeFlash.on = True
            self.server.flash._seen = (0.0, {})

    def test_unexpected_error_is_written(self):
        self.assertEqual(self.call("/api/boom")["code"], 500)
        time.sleep(0.2)
        self.assertIn("ZeroDivisionError: 주소를 처리하다 난 오류", self.log())

    def test_broken_list_is_announced(self):
        j = self.wait(self.call("/api/generate", {"title": "남을 곡", "caption": "x"}))
        with self.server.library._lock:
            (self.box / "songs" / "library.json").write_bytes(b"\0" * 300)
        res = self.call("/api/tracks")
        self.assertIn(j["result"]["tracks"][0]["id"], [t["id"] for t in res["tracks"]])
        self.assertIn("되돌렸습니다", res["notice"])
        self.assertIn("파일이 깨졌습니다", self.log())

    # ---------- 보컬 초안 ----------
    def test_vocal_draft_to_files(self):
        edge = uuid.uuid4().hex
        raw = f'--{edge}\r\nContent-Disposition: form-data; name="file"; filename="b.wav"\r\n\r\n'.encode() + Path(self.truth["file"]).read_bytes() + f"\r\n--{edge}--\r\n".encode()
        up = self.call("/api/upload", raw=raw, kind=f"multipart/form-data; boundary={edge}")
        p = self.wait(self.call("/api/vox/analyze", {"ref": up["filename"], "title": "시험"}))["result"]
        self.assertEqual(p["analysis"]["bpm"], self.truth["bpm"])
        name = p["name"]
        p = self.wait(self.call("/api/vox/draft", {"name": name, "lyrics": LYRICS["짧음"]}))["result"]
        self.assertEqual(sorted(p["variants"]), ["A", "B", "C"])
        p = self.wait(self.call("/api/vox/pick", {"name": name, "choice": ["B"]}))["result"]
        self.assertEqual("".join(n[3] for l in p["chosen"]["lines"] for n in l["notes"]), "바미와벼리져기다려사랑해")
        old = p["chosen"]["lines"][0]["notes"]
        p = self.wait(self.call("/api/vox/revise", {"name": name, "line": 1, "transpose": 2}))["result"]
        self.assertEqual([n[2] for n in p["chosen"]["lines"][0]["notes"]], [n[2] + 2 for n in old])
        for u in (p["chosen"]["ufdata"], p["chosen"]["mid"], p["chosen"]["preview"], p["analysis"]["wav"]):
            self.assertGreater(len(self.call(u)) if u != p["chosen"]["ufdata"] else 100, 99, u)

        self.assertEqual({s["part"] for s in p["analysis"]["sections"]}, {None})      # 악보가 없는 곡

        d = self.box / "vox_projects" / name               # 작업 정보가 깨져도 가사와 제목이 남는다
        lyrics = p["lyrics"]
        (d / "project.json").write_bytes(b"{")
        p = self.call(f"/api/vox/projects/{urllib.parse.quote(name)}")
        self.assertEqual((p["title"], p["lyrics"], p["source"]["file"]), ("시험", lyrics, up["filename"]))
        for f in ("project.json", "project.last.json"):
            (d / f).write_bytes(b"{")
        p = self.call(f"/api/vox/projects/{urllib.parse.quote(name)}")
        self.assertIn("사본도 없습니다", p["warnings"][0])
        self.assertTrue(p["chosen"]["lines"])
        self.assertIn(name, [x["name"] for x in self.call("/api/vox/projects")["projects"]])

    def test_failed_analysis_keeps_work_that_was_there(self):
        up = self.box / "uploads" / "again.wav"
        ask = {"ref": up.name, "title": "있던 작업"}
        up.write_bytes(b"broken")
        self.assertEqual(self.wait(self.call("/api/vox/analyze", ask))["status"], "failed")
        d = self.box / "vox_projects" / "있던_작업"
        self.assertFalse(d.exists())                       # 처음부터 실패한 작업은 목록에 남지 않는다
        up.write_bytes(Path(self.truth["file"]).read_bytes())
        self.assertEqual(self.wait(self.call("/api/vox/analyze", ask))["result"]["name"], d.name)
        self.call("/api/vox/save", {"name": d.name, "lyrics": "적어 둔 가사"})
        (d / f"{d.name}.analysis.json").unlink()
        up.write_bytes(b"broken")
        self.assertEqual(self.wait(self.call("/api/vox/analyze", ask))["status"], "failed")
        self.assertEqual(self.call(f"/api/vox/projects/{urllib.parse.quote(d.name)}")["lyrics"], "적어 둔 가사")

    def test_score_of_a_flash_song_guides_the_lyrics(self):
        """라이브러리 곡의 악보에 적힌 구간이 화면과 가사 배치까지 이어진다. 악보를 함께 두기 전에 만든 작업과 지운 곡도 된다"""
        import soundfile as sf
        T = song(4, self.box)
        sf.write(str(self.box / "s.flac"), sf.read(T["file"])[0], SR)
        FakeFlash.audio, kept = (self.box / "s.flac").read_bytes(), FakeFlash.audio
        try:
            j = self.wait(self.call("/api/generate", {"title": "악보 곡", "caption": "x"}))
        finally:
            FakeFlash.audio = kept
        track = j["result"]["tracks"][0]["id"]
        f = Path(self.server.library.get_track(track)["file_path"])
        f.with_suffix(".abc").write_text(score_of(tools(), T, {1: "intro", 13: "verse", 21: "chorus", 29: "interlude"}), encoding="utf-8")
        p = self.wait(self.call("/api/vox/analyze", {"ref": track, "title": "악보 곡", "bpm": T["bpm"]}))["result"]
        at = {}
        for s in p["analysis"]["sections"]:
            at.setdefault(s["part"], s["from"])
        self.assertEqual((at["후렴"] - at["절"], at["간주"] - at["후렴"]), (8, 8))
        name, d = p["name"], self.box / "vox_projects" / p["name"]

        copy = next((d / "가져온 파일").glob("*.abc"))     # 예전에 만든 작업: 악보 사본도 구간 이름도 없다
        copy.unlink()
        a = json.loads((d / f"{name}.analysis.json").read_text(encoding="utf-8"))
        for k in ("names", "divided"):
            a.pop(k)
        (d / f"{name}.analysis.json").write_text(json.dumps(dict(a, sections=[[0, a["bars"], -20.0]]), ensure_ascii=False), encoding="utf-8")
        p = self.wait(self.call("/api/vox/draft", {"name": name, "lyrics": LYRICS["짧음"]}))["result"]
        self.assertTrue(copy.exists())
        self.assertIn("후렴", [s["part"] for s in p["analysis"]["sections"]])
        bars = [l["bar"] for l in p["variants"]["A"]["lines"]] if isinstance(p["variants"], dict) else []
        self.assertEqual((bars[0], bars[2]), (at["절"], at["후렴"]))

        copy.unlink()
        self.call(f"/api/tracks/{track}", method="DELETE")
        j = self.wait(self.call("/api/vox/draft", {"name": name, "lyrics": LYRICS["짧음"]}))
        self.assertEqual(j["status"], "completed", j)


if __name__ == "__main__":
    unittest.main()
