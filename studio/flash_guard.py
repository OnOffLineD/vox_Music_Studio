"""스튜디오 서버가 꺼지면 Flash도 끈다.

Flash는 서버와 따로 도는 프로그램이라, 서버 창을 닫아도 그대로 남아 그래픽 메모리를 계속 쓴다.
서버가 켜질 때 이 파일을 따로(창 없이) 띄워 두면, 서버가 어떻게 꺼지든(Ctrl+C, 창 닫기, 강제 종료)
끝난 것을 보고 Flash에 꺼 달라고 한다. 그 뒤에는 스스로 끝난다.

  python flash_guard.py <서버 PID> [포트 ...]
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

PORTS = range(23765, 23785)  # flash.py와 같은 범위
_open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open


def _ask(port: int, path: str, body: object = None, timeout: float = 2.0) -> dict:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers={"Content-Type": "application/json"} if data else {})
    with _open(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def _ours(port: int) -> bool:
    try:
        return _ask(port, "/api/identity", timeout=0.6).get("service") == "acemusic"
    except Exception:  # noqa: BLE001
        return False


def wait(pid: int) -> None:
    """pid 프로세스가 끝날 때까지 기다린다. CPU는 쓰지 않는다"""
    if os.name == "nt":
        import ctypes

        k = ctypes.windll.kernel32  # type: ignore[attr-defined]
        k.OpenProcess.restype = ctypes.c_void_p
        k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        h = k.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not h:  # 이미 끝났다
            return
        k.WaitForSingleObject(h, 0xFFFFFFFF)
        k.CloseHandle(h)
        return
    while True:
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(2)


def stop(ports: list) -> list:
    """켜져 있는 Flash를 끈다. 반환: 끈 포트"""
    done = []
    for p in ports:
        if not _ours(p):
            continue
        try:
            _ask(p, "/api/shutdown", {}, timeout=10)
        except Exception:  # noqa: BLE001
            pass
        for _ in range(120):  # 모델을 내리는 데 시간이 걸린다
            if not _ours(p):
                done.append(p)
                break
            time.sleep(0.5)
    return done


if __name__ == "__main__":
    wait(int(sys.argv[1]))
    stop([int(x) for x in sys.argv[2:]] or list(PORTS))
