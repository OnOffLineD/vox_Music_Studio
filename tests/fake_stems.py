"""audio.cpp 분리 프로그램인 척한다. 받은 WAV를 정해진 비율로 나눠 돌려준다(더하면 원래 소리).
STEMS_AS: ok(기본), slow(끝나지 않음), refuse(거절), crash(나누다 꺼짐), dead(켜지지 않음)"""
import base64
import io
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import soundfile as sf

SHARE = {"drums": 0.5, "bass": 0.3, "other": 0.7, "vocals": -0.5}
HOW = os.environ.get("STEMS_AS", "ok")
conf = json.load(open(sys.argv[sys.argv.index("--config") + 1], encoding="utf-8"))
print("fake log line", flush=True)
if HOW == "dead" or conf["backend"] != "cpu" or [(m["family"], m["task"]) for m in conf["models"]] != [("htdemucs", "sep")]:
    sys.exit(3)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, body, code=200):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path.startswith("/v1/models"):
            return self.reply({"data": [{"id": "output", "family": "htdemucs"}]})
        self.reply({"data": [{"model": "output", "stage": "separate", "done": 1, "total": 4, "elapsed_ms": 5}]})

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["request"]
        if HOW == "slow":
            time.sleep(60)
        if HOW == "crash":
            os._exit(9)
        if HOW == "refuse":
            return self.reply({"error": "unsupported audio"}, 400)
        x, rate = sf.read(req["audio"], dtype="float32", always_2d=True)
        out = []
        for name, k in SHARE.items():
            b = io.BytesIO()
            sf.write(b, x * k, rate, format="WAV", subtype="FLOAT")
            out.append({"id": name, "audio": base64.b64encode(b.getvalue()).decode()})
        self.reply({"named_audio_outputs": out})


ThreadingHTTPServer(("127.0.0.1", conf["port"]), Handler).serve_forever()
