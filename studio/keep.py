"""곡 목록(library.json)과 작업 정보(project.json)를 잃지 않게 저장하고 읽는다.

저장할 때마다 같은 내용을 '<이름>.last.json'에도 적는다. 원본이 깨지거나 없어지면 그 사본으로 되돌리고,
깨진 파일은 '<이름>.broken_<시각>.json'으로 남긴다. 읽지 못한 것을 빈 내용으로 여기고 덮어쓰지 않는다.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Iterable, Optional, Tuple

from log import LOG

LOCK = threading.RLock()


class KeepError(RuntimeError):
    pass


def last(path: Path) -> Path:
    return path.with_name(f"{path.stem}.last.json")


def stamp(path: Path) -> Optional[Tuple[int, int]]:
    try:
        s = path.stat()
        return s.st_mtime_ns, s.st_size
    except OSError:
        return None


def _parse(path: Path, kind: type) -> Any:
    """내용. 파일이 없으면 None, 깨졌으면 ValueError, 다른 프로그램이 붙잡고 있으면 KeepError"""
    for _ in range(10):
        try:
            raw = path.read_bytes()
            break
        except FileNotFoundError:
            return None
        except OSError:
            time.sleep(0.2)
    else:
        raise KeepError(f"파일을 읽을 수 없습니다. 다른 프로그램에서 열려 있으면 닫고 다시 해 주세요: {path}")
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, kind):
        raise ValueError("내용의 형식이 다름")
    return data


def _write(path: Path, data: Any) -> None:
    """임시 파일에 끝까지 적은 뒤 바꾼다. 도중에 꺼지거나 디스크가 가득 차도 원래 파일은 그대로다"""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        for i in range(10):                                # Windows: 다른 프로그램이 열고 있으면 잠깐 기다린다
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if i == 9:
                    raise
                time.sleep(0.2)
    except OSError as e:
        tmp.unlink(missing_ok=True)
        raise KeepError(f"저장하지 못했습니다({e.strerror or e}). 디스크에 빈 공간이 있는지 확인해 주세요: {path}") from e


def free(path: Path) -> None:
    """지울 수 있는 파일인지 제자리로 옮겨 본다. Windows에서는 재생 중이면 안 되므로 잠깐 기다렸다 다시 한다"""
    for _ in range(15):
        try:
            os.replace(path, path)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            time.sleep(0.2)
    raise KeepError("재생 중인 파일이라 지우지 못했습니다. 재생을 멈추고 다시 눌러 주세요.")


def copy(path: Path, data: Any) -> None:
    """사본을 못 적어도 원본 저장은 끝난 것이므로 기록만 남긴다"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write(path, data)
    except (OSError, KeepError) as e:
        LOG.warning("사본을 적지 못했습니다: %s", e)


def save(path: Path, data: Any) -> None:
    with LOCK:
        _write(path, data)
        copy(last(path), data)


def load(path: Path, kind: type, older: Iterable[Path] = ()) -> Tuple[Any, str]:
    """내용과, 되돌렸으면 그 설명. 처음이라 아무것도 없으면 (None, "").

    older: '.last.json'도 못 쓸 때 차례로 볼 더 오래된 사본
    """
    with LOCK:
        try:
            data, broken = _parse(path, kind), False
        except ValueError as e:
            data, broken = None, True
            LOG.error("파일이 깨졌습니다: %s (%s)", path, e)
        mirror = last(path)
        if data is not None:
            a, b = stamp(path), stamp(mirror)
            if a and (not b or b[0] < a[0]):               # 사본이 없거나 원본보다 오래됨
                copy(mirror, data)
            return data, ""
        used = None
        for f in (mirror, *older):
            try:
                data = _parse(f, kind)
            except (ValueError, KeepError):
                continue
            if data is not None:
                used = f
                break
        if not broken and used is None:
            return None, ""
        note = f"{path.name} 파일이 {'깨져' if broken else '없어져'} "
        if broken:
            aside = path.with_name(f"{path.stem}.broken_{time.strftime('%Y%m%d_%H%M%S')}.json")
            try:
                os.replace(path, aside)
            except OSError as e:                           # 옮기지 못하면 덮어쓰지도 않는다
                raise KeepError(f"깨진 파일을 옮기지 못했습니다: {path}") from e
            LOG.error("깨진 파일을 남겨 두었습니다: %s", aside)
        if used is None:
            note += "읽을 수 없었고 사본도 없습니다."
        else:
            _write(path, data)
            copy(mirror, data)
            note += "사본으로 되돌렸습니다." if used == mirror else f"{used.stem[-8:]}에 저장한 사본으로 되돌렸습니다."
        LOG.error("%s (%s)", note, path)
        return data, note
