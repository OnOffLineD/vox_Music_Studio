"""오류 기록. logs/studio.log에 작업의 시작과 끝, 실패한 까닭을 남긴다. 검은 창을 닫아도 남는다."""

from __future__ import annotations

import copy
import logging
import os
from pathlib import Path
from typing import Any, Dict

LOG = logging.getLogger("studio")
LOG.addHandler(logging.NullHandler())
LIMIT = 1_000_000


class _QuietReset(logging.Filter):
    """Windows에서 브라우저가 스트림을 먼저 닫을 때 생기는 무해한 WinError 10054 기록을 숨긴다"""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.exc_info and isinstance(record.exc_info[1], ConnectionResetError):
            return False
        msg = record.getMessage()
        return "WinError 10054" not in msg and "_call_connection_lost" not in msg


def start(folder: Path, port: int) -> Path:
    """기록을 시작한다. 1MB를 넘은 기록은 '.old.log'로 한 번 넘긴다. 다른 포트로 켠 시험용 서버는 파일을 따로 쓴다"""
    f = Path(folder) / ("studio.log" if port == 7880 else f"studio_{port}.log")
    form = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    handlers = [logging.StreamHandler()]
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        if f.exists() and f.stat().st_size > LIMIT:
            os.replace(f, f.with_suffix(".old.log"))
    except OSError:                                        # 다른 프로그램이 열고 있으면 이어 적는다
        pass
    try:
        handlers.append(logging.FileHandler(f, encoding="utf-8"))
    except OSError as e:                                   # 기록을 못 해도 스튜디오는 켠다
        print(f"기록 파일을 열지 못했습니다: {e}")
    for h in list(LOG.handlers):
        LOG.removeHandler(h)
    for h in handlers:
        h.setFormatter(form)
        LOG.addHandler(h)
    LOG.setLevel(logging.INFO)
    LOG.propagate = False
    alo = logging.getLogger("asyncio")
    if not any(isinstance(fl, _QuietReset) for fl in alo.filters):
        alo.addFilter(_QuietReset())
    return f


def server_config() -> Dict[str, Any]:
    """uvicorn이 잡은 오류(주소마다 처리하다 난 것)도 같은 파일에 적게 하는 설정"""
    from uvicorn.config import LOGGING_CONFIG

    c = copy.deepcopy(LOGGING_CONFIG)
    files = [h for h in LOG.handlers if isinstance(h, logging.FileHandler)]
    if files:
        c["handlers"]["studio_file"] = {"()": lambda: files[0]}
        c["loggers"]["uvicorn"]["handlers"] = ["default", "studio_file"]
    return c
