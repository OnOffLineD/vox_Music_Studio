"""스튜디오를 임시 사본에서 실제로 켜고 화면이 쓰는 주소로 끝까지 써 본다.
Flash 자리에는 같은 API로 답하는 가짜를 세운다. 그래픽 메모리를 쓰지 않고 진짜 Flash에는 연결하지 않는다."""
import gzip
import hashlib
import json
import logging
import os
import shutil
import socket
import subprocess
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
from unittest import mock

import numpy as np

from common import LYRICS, ROOT, SR, long_score, score_of, song, temp, tools

ABC = "X:1\nT:t\nM:4/4\nL:1/8\nQ:1/4=90\nK:C\nV:1 name=\"Vocal\"\nV:2 name=\"Ins\"\n"
LONG = long_score(bpm=90)


class FakeFlash(BaseHTTPRequestHandler):
    """caption에 적은 말대로 움직인다: queue(두 번은 줄을 섬), slow(멈출 때까지 만듦. 물을 때마다 소리가 2초씩 늘어남), fail(실패), wrong(엉뚱한 계획)"""
    songs, deleted, audio, on = {}, [], b"", True
    PLANS = ["A calm lo-fi hip-hop piece with soft piano and acoustic guitar.", "An explosive big band swing track with powerful female vocals."]
    CHINESE = "A calm piece led by an expressive guzheng (Chinese zither) and a dizi flute."   # 국악을 부탁하면 진짜 Flash가 쓰는 계획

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
            plan = {"bpm": s.get("bpm") or 90, "keyscale": "B♭ major", "timesignature": "4", "duration": 20, "language": "unknown", "caption": s.get("plan_caption") or (c.CHINESE if "Korean" in cap else c.PLANS[wrong])}
            ev = [{"seq": 1, "event": "metadata", "metadata": plan}, {"seq": 2, "event": "abc_final", "text": ABC}]
            if "slow" in cap:
                more = [] if s["stop"] else [{"seq": 10 + s["n"], "event": "audio", "start": (s["n"] - 1) * 96000, "end": s["n"] * 96000}]
                return self.reply({"status": "stopped" if s["stop"] else "running", "events": (ev[:1] if "since=0" in self.path else []) + more})
            if s.get("music") is False:
                ev = ev[:1] + [{"seq": 2, "event": "abc", "text": LONG[:300]}, {"seq": 3, "event": "abc", "text": LONG}] * s["abc"]
            elif s.get("duration") and s["duration"] < 20:  # 짧은 길이에서 잘린다. 준 악보는 abc_final로 돌아오지 않는다
                ev = ev[:1 if s.get("score") else 2] + [{"seq": 3, "event": "stage_end", "stage": "music", "tokens": int(s["duration"] * 25), "reason": "length"}]
            if s.get("kept"):                              # 진짜 Flash가 이어 만들 때 보내는 순서: 남긴 소리가 길이보다 먼저 오고, 토큰은 새로 만든 것만 센다
                k = int(s["kept"] * 48000)
                rows = [{"event": "audio", "start": 0, "end": k, "retained": True}, {"event": "metadata", "metadata": plan}, {"event": "abc", "text": ABC}, {"event": "stage_end", "stage": "abc", "reason": "retained"}]
                left = (960000 - k) // 2
                rows += [{"event": "lm_progress", "stage": "music", "tokens": 0}, {"event": "lm_progress", "stage": "music", "tokens": left // 1920}, {"event": "audio", "start": k, "end": k + left, "retained": False},
                         {"event": "stage_end", "stage": "music", "tokens": left // 960}, {"event": "audio", "start": k + left, "end": 960000, "retained": False}]
                ev = [dict(e, seq=i + 1) for i, e in enumerate(rows)]
            s["done"] = True
            return self.reply({"status": "complete", "events": ev if "since=0" in self.path else []})
        if what == "pcm":                                  # 샘플마다 자기 번호를 담아 어디를 보냈는지 알 수 있게
            q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
            a, b = int(q["start"]), int(q["end"])
            if q.get("mix") != "preview" or b > s["n"] * 96000:
                return self.reply({"error": "range"}, 416)
            return self.reply(np.repeat(np.arange(a, b, dtype="<f4"), 2).tobytes(), kind="application/octet-stream")
        if what == "flac":
            return self.reply(c.audio, kind="audio/flac")
        if what == "":
            return self.reply({"status": "queued" if "queue" in cap and s["n"] <= 2 else "running"})
        self.reply({"error": what}, 404)


class Studio(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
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

        os.environ.update(STUDIO_KEEP_FLASH="1", STUDIO_PORT="1", STUDIO_NO_UPDATE="1")
        for m in ("keep", "log", "words", "library", "flash", "flash_setup", "stems", "update", "vox", "server"):   # 다른 시험이 읽어 둔 것 말고 사본을 쓴다
            sys.modules.pop(m, None)
        sys.path.insert(0, str(box / "studio"))
        import flash
        flash.PORTS = range(cls.fake.server_port, cls.fake.server_port + 1)
        import log
        import server
        import uvicorn
        assert Path(server.__file__).is_relative_to(box) and str(flash.setup.HOME).startswith(str(box))
        cls.server, cls.flash = server, flash
        cls.stems = server.stems
        assert cls.stems.HOME.is_relative_to(box) and cls.stems.STEMS.is_relative_to(box)
        cls.stems.command = lambda: [sys.executable, str(ROOT / "tests" / "fake_stems.py")]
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
        for f in ("app.js", "jobs.js", "flash.js", "live.js", "stems.js", "vox.js", "words.js", "record.js", "styles.css", "vox.css"):
            self.assertIn(f"/static/{f}", page)
            self.assertGreater(len(self.call(f"/static/{f}")), 500)
        self.assertIn('id="btn-dict-top"', page)
        self.assertIn('id="btn-dict-open-file"', page)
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
        made = [s for s in FakeFlash.songs.values() if s.get("music") is not False]
        self.assertEqual([(s["plan_caption"], s["seed"], s["bpm"], s["keyscale"], s["timesignature"], s["duration"], s["abc"]) for s in made],
                         [(FakeFlash.PLANS[k], n, 90, "B♭ major", 4, 20, True) for k, n in ((0, 11), (1, 12))])
        self.assertFalse(any("language" in s or "plan_caption_prompt" in s for s in made))  # "unknown"은 Flash가 거절한다
        tracks = j["result"]["tracks"]
        self.assertEqual([(t["title"], t["seed"], t["params"]["plan"]["caption"]) for t in tracks], [("고른 곡 #1", 11, FakeFlash.PLANS[0]), ("고른 곡 #2", 12, FakeFlash.PLANS[1])])
        self.assertEqual((tracks[0]["params"]["sent"], "plans" in tracks[0]["params"], tracks[0]["metas"]["plan"]["missing"]), ("wrong, calm lo-fi, piano", False, []))
        self.assertTrue(tracks[0]["caption"].startswith("wrong, 잔잔한"))       # 목록에는 적은 그대로 보인다

    def test_gugak_is_planned_with_korean_instruments(self):
        """Flash는 국악의 계획을 중국 악기로 쓰므로, 계획을 먼저 받아 한국 악기로 바꾼 뒤 그 계획으로 만든다"""
        want = "A Korean traditional (gugak) piece featuring a janggu (Korean hourglass drum). A calm piece led by an expressive gayageum (Korean zither) and a daegeum (Korean bamboo flute)."
        ask = {"title": "국악", "caption": "국악, 잔잔한", "instrumental": True, "seed": 5, "use_random_seed": False}
        for more, asks in (({}, [(False, False), (True, None)]), ({"duration": 7.3}, [(True, False), (True, None)]), ({"batch_size": 2}, [(False, False), (True, None)] * 2)):
            FakeFlash.songs.clear()
            j = self.wait(self.call("/api/generate", dict(ask, **more)))
            self.assertEqual(j["status"], "completed", j)
            sent = list(FakeFlash.songs.values())
            self.assertEqual([(s["abc"], s.get("music")) for s in sent], asks, more)
            self.assertEqual([(s["caption"], s["plan_caption"]) for s in sent if "music" not in s], [("Korean traditional music, calm", want)] * (len(asks) // 2))
            for t in j["result"]["tracks"]:
                self.assertEqual((t["metas"]["plan"]["caption"], t["metas"]["plan"]["missing"]), (want, []))
        FakeFlash.songs.clear()
        plans = self.wait(self.call("/api/plan", dict(ask, count=2)))["result"]["plans"]
        self.assertEqual([(p["caption"], p["korean"], p["missing"]) for p in plans], [(want, True, [])] * 2)
        self.wait(self.call("/api/generate", dict(ask, plans=plans[:1])))
        self.assertEqual([s["plan_caption"] for s in FakeFlash.songs.values() if "music" not in s], [want])

    def test_short_song_is_made_from_a_fitted_score(self):
        """Flash는 짧은 길이를 부탁해도 긴 악보를 쓰므로, 악보를 먼저 받아 줄인 뒤 그 악보로 만든다"""
        import soundfile as sf
        FakeFlash.songs.clear()
        ask = {"title": "인트로", "caption": "calm piano", "instrumental": True, "duration": 7.3, "seed": 5, "use_random_seed": False}
        j = self.wait(self.call("/api/generate", ask))
        self.assertEqual(j["status"], "completed", j)
        (first, a), (_, b) = FakeFlash.songs.items()
        self.assertEqual((a["abc"], a["music"], a["duration"], "score" in a), (True, False, 7.3, False))
        self.assertEqual((b["duration"], b["seed"], b["plan_caption"], b["bpm"], "music" in b), (7.3, 5, FakeFlash.PLANS[0], 90, False))
        t = j["result"]["tracks"][0]
        s = self.server.V.score.read(b["score"])
        self.assertEqual((s["length"], s["chords"][-1][1]), (3 * s["bar"], "G"))
        self.assertIn("앞 2마디와 끝 화음만", t["metas"]["notes"][0])
        file = Path(t["file_path"])
        self.assertEqual(file.with_suffix(".abc").read_text(encoding="utf-8"), b["score"])
        (x, rate), (raw, _) = sf.read(str(file)), sf.read(str(self.box / "t.flac"))
        self.assertEqual((x[:-rate] == raw[:-rate]).all(), True)                # 끝 1초만 줄어든다
        self.assertLess(abs(x[-rate // 50:]).max(), 0.01)
        t0 = time.time()
        while first not in FakeFlash.deleted and time.time() - t0 < 10:
            time.sleep(0.1)
        self.assertIn(first, FakeFlash.deleted)

        FakeFlash.songs.clear()                                                 # 가사가 있거나 길면 예전처럼 한 번에 만든다
        for more in ({"instrumental": False, "lyrics": "[Verse]\n가나다"}, {"duration": 100}, {"duration": None}):
            self.assertEqual(self.wait(self.call("/api/generate", dict(ask, **more)))["status"], "completed")
        self.assertEqual([("score" in s, s.get("music")) for s in FakeFlash.songs.values()], [(False, None)] * 3)

    def test_my_dictionary(self):
        """화면에서 넣은 말이 바로 쓰이고, 파일은 사본 안에만 생긴다"""
        words = self.server.words
        self.assertTrue(words.MINE.is_relative_to(self.box))
        ask = lambda: self.call("/api/describe", {"text": "몽글몽글한 피아노"})      # noqa: E731
        self.assertEqual(ask()["unknown"], ["몽글몽글한"])
        self.assertEqual(self.call("/api/words", {"ko": " 몽글몽글한 ", "en": "soft and fluffy"}), {"ko": "몽글몽글한", "en": "soft and fluffy"})
        self.assertEqual((ask()["text"], ask()["unknown"]), ("soft and fluffy piano", []))
        r = self.call("/api/words")
        self.assertEqual((r["words"], r["bad"], len(r["base"])), ([{"ko": "몽글몽글한", "en": "soft and fluffy"}], [], len(words.KO)))
        self.assertEqual(self.call("/api/words", {"ko": "abc", "en": "x"})["code"], 400)
        self.call("/api/words", {"ko": "몽글몽글한", "en": None})
        self.assertEqual((ask()["unknown"], self.call("/api/words")["words"]), (["몽글몽글한"], []))
        words.MINE.write_bytes(b"\xff\xff\x81")
        try:
            self.assertIn("읽지 못했습니다", self.call("/api/words")["bad"][0])
        finally:
            words.MINE.unlink()
        opened = []
        had = hasattr(os, "startfile")
        old_start = getattr(os, "startfile", None)
        os.startfile = opened.append
        try:
            self.assertFalse(words.MINE.exists())
            r = self.call("/api/words/open", method="POST")
            self.assertEqual((r["opened"], Path(r["file"])), (True, words.MINE))
            self.assertEqual(opened, [str(words.MINE)])
            self.assertTrue(words.MINE.is_file())
            self.assertIn("# 내 단어장", words.MINE.read_text(encoding="utf-8"))
        finally:
            if had:
                os.startfile = old_start
            else:
                delattr(os, "startfile")
            words.MINE.unlink(missing_ok=True)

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
        now = self.call(f"/api/jobs/{r['job_id']}")
        plan = now["plan"]                                 # 멈출지 정할 수 있게 만드는 중에 보인다
        self.assertEqual(now["goal"], {"duration": 20, "bpm": 90, "keyscale": "B♭ major"})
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

    def test_jobs_run_together_and_can_be_found_again(self):
        """새로고침한 화면이 하던 작업을 찾고, 곡 만들기와 스템 분리와 보컬 계산은 서로 기다리지 않는다"""
        t, _ = self.new_song("함께 할 곡", 7)
        gate, S = threading.Event(), self.stems
        parts = S.folder(Path(t["file_path"]))

        def separate(path, say, stop):
            gate.wait(30)
            parts.mkdir(parents=True)
            return {"stems": []}
        real, S.separate = S.separate, separate
        self.addCleanup(setattr, S, "separate", real)
        self.addCleanup(gate.set)
        ids = [self.call("/api/generate", {"title": "오래", "caption": "slow lofi", "instrumental": True})["job_id"], self.call("/api/stems", {"track_id": t["id"]})["job_id"]]
        for i in ids:
            self.wait({"job_id": i}, ("running",))
        up = self.box / "uploads" / "together.wav"
        up.write_bytes(Path(self.truth["file"]).read_bytes())
        self.assertEqual(self.wait(self.call("/api/vox/analyze", {"ref": up.name, "title": "함께"}))["status"], "completed")
        now = {j["id"]: j for j in self.call("/api/jobs")["jobs"]}
        self.assertEqual([(now[i]["status"], now[i]["kind"], now[i]["uses"], now[i]["track"]) for i in ids],
                         [("running", "generate", ["gpu"], None), ("running", "stems", ["stem"], t["id"])])
        self.assertNotIn("completed", [j["status"] for j in now.values()])

        self.assertTrue(self.call(f"/api/tracks/{t['id']}", method="DELETE")["deleted"])   # 나누는 동안 곡을 지우면 나눈 소리도 남기지 않는다
        gate.set()
        self.assertEqual(self.wait({"job_id": ids[1]})["status"], "completed")
        self.assertFalse(parts.exists())
        self.call(f"/api/jobs/{ids[0]}/cancel", {})
        self.wait({"job_id": ids[0]}, limit=10)
        self.assertFalse({j["id"] for j in self.call("/api/jobs")["jobs"]} & set(ids))

    def test_title_can_be_changed(self):
        t = self.wait(self.call("/api/generate", {"title": "처음 제목", "caption": "x"}))["result"]["tracks"][0]
        self.assertEqual(self.call(f"/api/tracks/{t['id']}", {"title": " 새 제목 "}, method="PATCH")["track"]["title"], "새 제목")
        self.assertEqual(self.call(f"/api/tracks/{t['id']}", {"title": "  "}, method="PATCH")["code"], 400)
        self.assertEqual([x["title"] for x in self.tracks() if x["id"] == t["id"]], ["새 제목"])

    # ---------- 만드는 중에 듣기 ----------
    def test_listen_while_making(self):
        r = self.call("/api/generate", {"caption": "slow lofi", "instrumental": True})
        t = time.time()
        while not (live := self.call(f"/api/jobs/{r['job_id']}")["live"]) and time.time() - t < 10:
            time.sleep(0.1)
        self.assertEqual((len(live), live[0]["from"]), (1, 0))
        self.assertGreaterEqual(live[0]["samples"], 96000)
        at = f"/api/jobs/{r['job_id']}/pcm"
        x = np.frombuffer(self.call(f"{at}?n=0&start=1000&end=49000"), "<f4").reshape(-1, 2)
        self.assertEqual((len(x), x[0, 0], x[0, 1], x[-1, 0]), (48000, 1000, 1000, 48999))
        for bad in ("n=1&start=0&end=10", "n=0&start=0&end=960000000", "n=0&start=10&end=10"):
            self.assertEqual(self.call(f"{at}?{bad}")["code"], 400, bad)
        self.assertEqual(self.call("/api/jobs/none/pcm?n=0&start=0&end=10")["code"], 400)
        time.sleep(1.2)
        self.assertGreater(self.call(f"/api/jobs/{r['job_id']}")["live"][0]["samples"], live[0]["samples"])
        self.call(f"/api/jobs/{r['job_id']}/cancel", {})
        self.assertEqual(self.wait(r, limit=10)["status"], "failed")

    def test_progress_counts_only_what_is_made_again(self):
        FakeFlash.songs["whole"] = dict(caption="", n=0, stop=False)
        says, heard = [], []
        self.server.flash.song(self.box / "again" / "a.flac", lambda p, t: says.append((round(p, 2), t)), source="whole", keep=8, heard=lambda *a: heard.append(a[1:]))
        self.assertEqual(says, [(0.08, "연주를 만드는 중... 8 / 20초"), (0.39, "연주를 만드는 중... 14 / 20초"), (0.52, "연주를 만드는 중... 14 / 20초"),
                                (0.83, "소리로 바꾸는 중... 14 / 20초"), (0.96, "소리로 바꾸는 중... 20 / 20초")])
        self.assertEqual(heard, [(384000, 8.0), (672000, 8.0), (960000, 8.0)])

    def test_live_rows_of_several_songs(self):
        """두 번째 곡과 이어 만든 곡도 저마다 어디까지 나왔는지 안다"""
        job = self.server._create_job("generate", "x")
        heard = self.server._heard(job["id"])
        for sid, n, new in (("a", 10, 0), ("a", 20, 0), ("b", 5, 8.0)):
            heard(sid, n, new)
        self.assertEqual(self.call(f"/api/jobs/{job['id']}")["live"], [{"id": "a", "from": 0, "samples": 20}, {"id": "b", "from": 8.0, "samples": 5}])

    # ---------- 스템 분리 ----------
    def stem_tool(self, how="ok"):
        """분리 도구를 받아 둔 것으로 하고, 가짜 프로그램이 how대로 움직이게 한다"""
        for f in (self.stems.ENGINE, self.stems.MODEL):
            f.parent.mkdir(exist_ok=True)
            f.write_bytes(b"x")
        os.environ["STEMS_AS"] = how
        self.addCleanup(os.environ.pop, "STEMS_AS", None)

    def get(self, path, **headers):
        try:
            with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", headers=headers), timeout=60) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def new_song(self, title, seed):
        """소리가 곡마다 다른 곡. 같은 소리면 전에 나눈 것을 쓴다"""
        import io

        import soundfile as sf
        b = io.BytesIO()
        x = np.random.default_rng(seed).normal(0, 0.1, (SR * 3, 2))
        sf.write(b, x, SR, format="FLAC", subtype="PCM_16")
        kept, FakeFlash.audio = FakeFlash.audio, b.getvalue()
        try:
            t = self.wait(self.call("/api/generate", {"title": title, "caption": "x"}))["result"]["tracks"][0]
        finally:
            FakeFlash.audio = kept
        return t, sf.read(t["file_path"], dtype="float32", always_2d=True)[0]

    def test_split_and_mix(self):
        import io

        import soundfile as sf
        self.stem_tool()
        t, x = self.new_song("나눌 곡", 1)
        self.assertEqual(self.call(f"/api/stems/{t['id']}")["stems"], [])
        j = self.wait(self.call("/api/stems", {"track_id": t["id"]}))
        self.assertEqual(j["status"], "completed", j)
        self.assertEqual(self.wait(self.call("/api/stems", {"track_id": t["id"]}))["result"], j["result"])   # 나눈 적이 있으면 그것을 쓴다
        s = self.call(f"/api/stems/{t['id']}")
        self.assertEqual({k["name"]: k["label"] for k in s["stems"]}, {"vocals": "목소리", "drums": "드럼", "bass": "베이스", "other": "그 밖의 악기"})
        url = f"/api/stems/{t['id']}/mix?on="
        for on, k in (("vocals,drums,bass,other", 1.0), ("drums,bass,other", 1.5), ("vocals", -0.5)):
            code, _, whole = self.get(url + on)
            y, rate = sf.read(io.BytesIO(whole), dtype="float32", always_2d=True)
            self.assertEqual((code, rate, y.shape), (200, SR, x.shape))
            self.assertLess(np.abs(y - np.clip(x * k, -1, 1)).max(), 2e-3, on)   # 다시 더하면 원곡이고 시간도 그대로다
        n = len(whole)
        for ask, a, b in (("0-", 0, n), ("10-60", 10, 61), ("45-46", 45, 47), (f"{n - 5}-", n - 5, n), ("-7", n - 7, n), (f"100001-{n * 2}", 100001, n)):
            code, h, part = self.get(url + "vocals", Range=f"bytes={ask}")
            self.assertEqual((code, h["Content-Range"], part == whole[a:b]), (206, f"bytes {a}-{b - 1}/{n}", True), ask)
        self.assertEqual(self.get(url + "vocals", Range=f"bytes={n}-")[0], 416)
        self.assertIn(urllib.parse.quote("가_나 (목소리).wav", safe="").replace(".wav", ""), self.get(url + "vocals&dl=" + urllib.parse.quote("가/나 (목소리)"))[1]["Content-Disposition"])
        for bad in ("", "guitar", "vocals,../x"):
            self.assertEqual(self.get(url + bad)[0], 404, bad)

        kept = self.stems.folder(Path(t["file_path"]))
        self.assertTrue((kept / "vocals.flac").is_file())
        self.assertFalse(list(self.stems.STEMS.glob("*.tmp")))
        self.assertFalse([x for x in self.tracks() if "stems" in x["file_path"]])      # 나눈 소리가 곡 목록에 끼지 않는다
        self.assertTrue(self.call(f"/api/tracks/{t['id']}", method="DELETE")["deleted"])
        self.assertFalse(kept.exists())

    def test_split_that_goes_wrong(self):
        self.stem_tool("refuse")
        t, _ = self.new_song("못 나눌 곡", 2)
        for how, want in (("refuse", "unsupported audio"), ("crash", "도중에 꺼졌습니다"), ("dead", "켜지지 않았습니다")):
            os.environ["STEMS_AS"] = how
            j = self.wait(self.call("/api/stems", {"track_id": t["id"]}))
            self.assertEqual(j["status"], "failed")
            self.assertIn(want, j["error"])
            self.assertFalse(list(self.stems.STEMS.glob("*.tmp")))                      # 하다 만 것을 남기지 않는다
        self.assertIn("fake log line", j["error"])
        os.environ["STEMS_AS"] = "slow"
        r = self.call("/api/stems", {"track_id": t["id"]})
        self.wait(r, ("running",))
        t0 = time.time()
        while "나누는 중" not in (j := self.call(f"/api/jobs/{r['job_id']}"))["stage"] or j["progress"] < 0.2:
            self.assertLess(time.time() - t0, 20, j)
            time.sleep(0.2)                                  # 가짜 프로그램은 넷 중 하나를 끝냈다고 알린다
        self.assertAlmostEqual(j["progress"], 0.08 + 0.84 / 4, 3)
        self.assertIn("나누는 중", j["stage"])
        self.call(f"/api/jobs/{r['job_id']}/cancel", {})
        self.assertEqual(self.wait(r, limit=10)["error"], "멈췄습니다.")
        self.assertEqual(self.call(f"/api/stems/{t['id']}")["stems"], [])
        self.stems.MODEL.unlink()
        self.assertIn("분리 도구가 없습니다", self.wait(self.call("/api/stems", {"track_id": t["id"]}))["error"])
        self.assertEqual(self.call("/api/stems", {"track_id": "none"})["code"], 404)

    def test_tool_is_kept_only_when_it_is_the_right_file(self):
        S, src = self.stems, self.box / "download"
        src.mkdir()
        (src / "a.gz").write_bytes(gzip.compress(b"program" * 9000))
        (src / "b.gguf").write_bytes(b"model" * 9000)
        sha = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731
        files, S.FILES = S.FILES, [dict(S.FILES[0], url=(src / "a.gz").as_uri(), sha256=sha(b"program" * 9000)), dict(S.FILES[1], url=(src / "b.gguf").as_uri(), sha256="0" * 64)]
        self.addCleanup(setattr, S, "FILES", files)
        for f in (S.ENGINE, S.MODEL):
            f.unlink(missing_ok=True)
        j = self.wait(self.call("/api/stems/install", {}))
        self.assertIn("원본과 다릅니다", j["error"])
        self.assertEqual((S.ENGINE.read_bytes(), S.ready()), (b"program" * 9000, False))   # 맞는 파일만 남긴다
        self.assertFalse(list(S.HOME.glob("*.part")))
        S.FILES[0]["url"], S.FILES[1]["sha256"] = "file:///none", sha(b"model" * 9000)      # 이미 받은 것은 다시 받지 않는다
        self.assertTrue(self.wait(self.call("/api/stems/install", {}))["result"]["ready"])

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

    def test_server_ends_with_the_app(self):
        """앱 창이 켠 서버는 통로가 끊기면, 하던 일이나 붙잡은 연결이 있어도 곧 끝난다"""
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        env = dict(os.environ, STUDIO_APP="1", STUDIO_PORT=str(port), STUDIO_KEEP_FLASH="1", PYTHONUTF8="1")
        p = subprocess.Popen([sys.executable, "-B", str(self.box / "studio" / "server.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
        try:
            t = time.time()
            while True:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5) as r:
                        self.assertEqual(json.loads(r.read())["service"], "AI Music Studio")
                    break
                except OSError:
                    self.assertIsNone(p.poll(), "켜지지 않음")
                    self.assertLess(time.time() - t, 60)
                    time.sleep(0.1)
            with socket.create_connection(("127.0.0.1", port)) as held:
                held.sendall(b"POST /api/words HTTP/1.1\r\nHost: x\r\nContent-Length: 9\r\n\r\n{")   # 끝나지 않는 요청
                time.sleep(0.3)
                p.stdin.close()
                self.assertEqual(p.wait(10), 0)
        finally:
            p.kill()
            p.wait()
            p.stdout.close()
        self.assertIn("앱 창이 닫혀 스튜디오를 끔", (self.box / "logs" / f"studio_{port}.log").read_text(encoding="utf-8"))

    def test_unexpected_error_is_written(self):
        self.assertEqual(self.call("/api/boom")["code"], 500)
        t = time.time()                                    # 기록은 답을 보낸 뒤에 적힌다
        while "ZeroDivisionError: 주소를 처리하다 난 오류" not in self.log():
            self.assertLess(time.time() - t, 10, self.log())
            time.sleep(0.05)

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

    def test_song_without_its_voice_becomes_the_backing(self):
        """목소리를 뺀 반주는 원곡과 시간이 같으므로 마디와 음표가 그대로다"""
        import soundfile as sf
        self.stem_tool()
        f = self.box / "uploads" / "whole.wav"
        f.write_bytes(Path(self.truth["file"]).read_bytes())
        name = self.wait(self.call("/api/vox/analyze", {"ref": f.name, "title": "목소리 뺄 곡"}))["result"]["name"]
        self.wait(self.call("/api/vox/draft", {"name": name, "lyrics": LYRICS["짧음"]}))
        p = self.wait(self.call("/api/vox/pick", {"name": name, "choice": ["A"]}))["result"]
        d = self.box / "vox_projects" / name
        wav = d / Path(urllib.parse.unquote(p["analysis"]["wav"]).split("?")[0]).name
        a = json.loads((d / f"{name}.analysis.json").read_text(encoding="utf-8"))
        j = self.wait(self.call("/api/vox/backing/unvoiced", {"name": name}))
        self.assertEqual(j["status"], "completed", j)
        q = j["result"]
        self.assertEqual([(b["label"], b["id"] == q["backing"]) for b in q["backings"]], [("원래 반주", False), ("원곡에서 목소리를 뺀 반주", True)])
        self.assertEqual(q["chosen"]["lines"], p["chosen"]["lines"])
        b, after = json.loads((d / f"{name}.analysis.json").read_text(encoding="utf-8")), sf.read(wav)[0]
        self.assertEqual({k for k in a if a[k] != b.get(k)}, set())
        again = self.wait(self.call("/api/vox/backing/unvoiced", {"name": name}))["result"]
        self.assertEqual(len(again["backings"]), 2)                                        # 두 번 눌러도 하나다
        back = self.wait(self.call("/api/vox/backing/use", {"name": name, "id": "orig"}))["result"]
        self.assertEqual((back["backing"], back["source"]["file"]), ("orig", "whole.wav"))
        before = sf.read(wav)[0]
        self.assertEqual(after.shape, before.shape)
        self.assertGreater(np.corrcoef(before[:, 0], after[:, 0])[0, 1], 0.999)            # 샘플 하나도 밀리지 않는다(가짜 프로그램은 크기만 바꾼다)

    def test_new_backing_is_asked_in_english_and_its_warning_goes_with_it(self):
        """반주 설명도 곡 설명처럼 영어로 바꿔 보낸다. 반주의 경고는 그 반주를 쓰는 동안만 보인다"""
        f = self.box / "uploads" / "back.wav"
        f.write_bytes(Path(self.truth["file"]).read_bytes())
        name = self.wait(self.call("/api/vox/analyze", {"ref": f.name, "title": "반주 바꿀 곡"}))["result"]["name"]
        self.wait(self.call("/api/vox/draft", {"name": name, "lyrics": LYRICS["짧음"]}))
        self.wait(self.call("/api/vox/pick", {"name": name, "choice": ["A"]}))
        FakeFlash.songs.clear()
        j = self.wait(self.call("/api/vox/backing", {"name": name, "caption": "신스, 잔잔한, 몽글몽글한"}))
        self.assertEqual(j["status"], "completed", j)
        (sent,), q = FakeFlash.songs.values(), j["result"]
        self.assertEqual((sent["caption"], sent["plan_caption_prompt"]), ("synth, calm, instrumental, no vocals", True))
        self.assertTrue(sent["plan_caption"].startswith("synth, calm. "), sent["plan_caption"])
        b = q["backings"][-1]
        self.assertEqual((b["id"] == q["backing"], b["label"], b["caption"]), (True, "Flash 반주 1", "신스, 잔잔한, 몽글몽글한"))
        self.assertIn("뺀 말: 몽글몽글한", q["warnings"][0])
        self.assertEqual(any("화음이" in w for w in q["warnings"]), b["match"] < 70)
        back = self.wait(self.call("/api/vox/backing/use", {"name": name, "id": "orig"}))["result"]
        self.assertEqual((back["backing"], back["warnings"]), ("orig", []))
        again = self.wait(self.call("/api/vox/backing/use", {"name": name, "id": b["id"]}))["result"]
        self.assertEqual(any("화음이" in w for w in again["warnings"]), b["match"] < 70)

    def test_voice_is_taken_out_of_the_song_of_a_score(self):
        """악보로 시작한 작업은 반주가 없다. 함께 받은 노래에서 목소리를 빼면 그 노래의 자리에 놓인다"""
        import soundfile as sf
        self.stem_tool()
        T = song(4, self.box)
        x = sf.read(T["file"])[0]
        sf.write(str(self.box / "v.flac"), x, SR)
        kept, FakeFlash.audio = FakeFlash.audio, (self.box / "v.flac").read_bytes()
        try:
            t = self.wait(self.call("/api/generate", {"title": "악보 노래", "caption": "x"}))["result"]["tracks"][0]
        finally:
            FakeFlash.audio = kept
        Path(t["file_path"]).with_suffix(".abc").write_text(score_of(tools(), T, {1: "intro", 13: "verse"}), encoding="utf-8")
        p = self.wait(self.call("/api/vox/from-score", {"ref": t["id"], "title": "악보 노래", "lyrics": ""}))["result"]
        d = self.box / "vox_projects" / p["name"]
        a = json.loads((d / f"{p['name']}.analysis.json").read_text(encoding="utf-8"))
        q = self.wait(self.call("/api/vox/backing/unvoiced", {"name": p["name"]}))
        self.assertEqual(q["status"], "completed", q)
        q = q["result"]
        self.assertEqual([x["label"] for x in q["backings"]], ["원곡에서 목소리를 뺀 반주"])
        b = json.loads((d / f"{p['name']}.analysis.json").read_text(encoding="utf-8"))
        self.assertEqual((b["grid"], b["bpm"]), (a["grid"], a["bpm"]))
        self.assertTrue((d / b["wav"]).is_file())
        self.assertAlmostEqual(b["grid"][0], T["off"], delta=0.1)                          # 노래의 1마디가 있는 곳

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

    def test_finished_jobs_are_pruned(self):
        srv = self.server
        old = srv.JOB_KEEP
        srv.JOB_KEEP = 3
        try:
            made = []
            for i in range(6):
                j = srv._create_job("test", f"job {i}", uses=("vox",))
                srv._update_job(j["id"], status="completed")
                made.append(j["id"])
            srv._create_job("test", "last", uses=("vox",))
            with srv.jobs_lock:
                done = [j for j in srv.jobs.values() if j["status"] == "completed"]
                self.assertEqual(len(done), 3)
                self.assertNotIn(made[0], srv.jobs)
                self.assertIn(made[-1], srv.jobs)
        finally:
            srv.JOB_KEEP = old
            with srv.jobs_lock:
                for jid in [k for k, v in srv.jobs.items() if v["kind"] == "test"]:
                    srv.jobs.pop(jid, None)

    def test_upload_refuses_too_large(self):
        srv = self.server
        old = srv.MAX_UPLOAD
        srv.MAX_UPLOAD = 10
        before = set((self.box / "uploads").glob("*.wav"))
        try:
            edge = uuid.uuid4().hex
            raw = f'--{edge}\r\nContent-Disposition: form-data; name="file"; filename="big.wav"\r\n\r\n'.encode() + b"0" * 50 + f"\r\n--{edge}--\r\n".encode()
            res = self.call("/api/upload", raw=raw, kind=f"multipart/form-data; boundary={edge}")
            self.assertEqual(res["code"], 413)
            self.assertEqual(set((self.box / "uploads").glob("*.wav")), before)
        finally:
            srv.MAX_UPLOAD = old

    def test_flash_orphans_clean(self):
        j = self.wait(self.call("/api/generate", {"title": "남길 곡", "caption": "x"}))
        track = j["result"]["tracks"][0]
        vers = self.server.flash_setup.SONGS / "versions"
        keep_dir = vers / track["flash_id"]
        orphan_dir = vers / ("a" * 32)
        bak_dir = vers / ("b" * 32)
        cache_dir = vers / "cache_v4"
        nosess_dir = vers / ("c" * 32)
        for d in (keep_dir, orphan_dir, bak_dir, cache_dir, nosess_dir):
            d.mkdir(parents=True, exist_ok=True)
        for d in (keep_dir, orphan_dir, bak_dir):
            (d / "session.json").write_text("{}", encoding="utf-8")
        (keep_dir / "a.bin").write_bytes(b"k" * 1024)
        (orphan_dir / "b.bin").write_bytes(b"o" * 4096)
        bak_file = self.box / "songs" / "backup" / "library_20990101.json"
        bak_file.parent.mkdir(parents=True, exist_ok=True)
        bak_file.write_text(json.dumps([{"id": "bak1", "flash_id": bak_dir.name}]), encoding="utf-8")
        try:
            self.server.library.notice = "복구됨"
            self.assertEqual(self.call("/api/flash/orphans/clean", method="POST")["code"], 409)
            self.server.library.notice = ""
            info = self.call("/api/flash/orphans")
            self.assertEqual((info["count"], info["bytes"]), (1, 4098))
            res = self.call("/api/flash/orphans/clean", method="POST")
            self.assertEqual((res["deleted"], res["failed"], res["left"]), (1, 0, 0))
            self.assertTrue(keep_dir.is_dir())
            self.assertTrue(bak_dir.is_dir())
            self.assertTrue(cache_dir.is_dir())
            self.assertTrue(nosess_dir.is_dir())
            self.assertFalse(orphan_dir.exists())
        finally:
            self.server.library.notice = ""
            bak_file.unlink(missing_ok=True)
            for d in (keep_dir, orphan_dir, bak_dir, cache_dir, nosess_dir):
                shutil.rmtree(d, ignore_errors=True)
            self.call(f"/api/tracks/{track['id']}", method="DELETE")

    def test_local_only_blocks_foreign_origin(self):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/flash/stop",
            b"",   # 본문이 있으면 서버가 읽기 전에 거절하고 끊어 답이 가끔(4000번에 6번) 사라진다
            {"Content-Type": "application/json", "Origin": "https://evil.example"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(ctx.exception.code, 403)

    def test_vox_rename_and_delete(self):
        up = self.box / "uploads" / "manage.wav"
        up.write_bytes(Path(self.truth["file"]).read_bytes())
        p = self.wait(self.call("/api/vox/analyze", {"ref": up.name, "title": "원래 제목"}))["result"]
        name = urllib.parse.quote(p["name"])
        r = self.call(f"/api/vox/projects/{name}", {"title": "바뀐 제목"}, method="PATCH")
        self.assertEqual(r["title"], "바뀐 제목")
        self.assertEqual(self.call(f"/api/vox/projects/{name}")["title"], "바뀐 제목")
        d = self.call(f"/api/vox/projects/{name}", method="DELETE")
        self.assertTrue(d["deleted"])
        self.assertFalse((self.box / "vox_projects" / p["name"]).exists())
        self.assertEqual(self.call(f"/api/vox/projects/{name}")["code"], 404)

    def test_update_waits_for_jobs_and_tells_why(self):
        srv = self.server
        self.assertEqual(self.call("/api/update"), {"new": False})   # STUDIO_NO_UPDATE=1이면 GitHub에 묻지 않는다
        with mock.patch.dict(srv.jobs, clear=True):                  # 다른 시험이 남긴 작업은 보지 않는다
            job = srv._create_job("test", "하는 중")["id"]
            with mock.patch.object(srv.update, "apply", side_effect=AssertionError):
                r = self.call("/api/update", {})
            self.assertEqual((r["code"], "끝난 뒤" in r["detail"]), (409, True))
            srv._update_job(job, status="completed")
            with mock.patch.object(srv.update, "apply", side_effect=srv.update.UpdateError("겹칩니다")):
                r = self.call("/api/update", {})
            self.assertEqual((r["code"], r["detail"]), (409, "겹칩니다"))

    def test_static_cache_busting(self):
        import re as _re
        page = self.call("/").decode()
        m = _re.search(r"/static/app\.js\?v=(\d+)", page)
        self.assertIsNotNone(m)
        self.assertGreater(int(m[1]), 1_000_000_000)


if __name__ == "__main__":
    unittest.main()
