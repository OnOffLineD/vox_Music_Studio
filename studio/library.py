"""Persistent track library manager for AI Music Studio."""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import keep
from log import LOG

AUDIO = {".flac", ".wav", ".mp3", ".ogg", ".m4a"}
DAYS = 14  # 날마다 남기는 목록 사본의 수


def seconds(f: Path) -> Optional[float]:
    """소리 파일의 길이(초). 읽지 못하면 None"""
    try:
        import soundfile as sf

        return round(float(sf.info(str(f)).duration), 2)
    except Exception:  # noqa: BLE001
        return None


class TrackLibrary:
    """Thread-safe JSON-backed library for generated audio tracks."""

    def __init__(self, songs_dir: Path, old_dir: Optional[Path] = None) -> None:
        self.songs_dir = Path(songs_dir)
        self.songs_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.songs_dir / "library.json"
        self._lock = threading.Lock()
        self.notice = ""  # 목록을 되돌렸을 때 화면에 보여 줄 말
        self._stamp: Any = None
        self._tracks: List[Dict[str, Any]] = []
        self._sync()
        self.old_dir = old_dir  # ACE-Step 때 만든 곡. 읽기만 한다
        self._old_cache: tuple = (None, [])

    def _dailies(self) -> List[Path]:
        """날마다 하나씩 남긴 목록 사본. 새것부터"""
        return sorted((self.songs_dir / "backup").glob("library_*.json"), reverse=True)

    def _sync(self, new: str = "") -> None:
        """목록 파일이 바뀌었거나 없어졌으면 다시 읽는다. 스튜디오를 두 개 켜도 서로의 곡을 지우지 않는다.
        new는 지금 넣으려는 곡이라 잃어버린 곡으로 세지 않는다"""
        now = keep.stamp(self.index_path)
        if now and now == self._stamp:
            return
        data, note = keep.load(self.index_path, list, self._dailies())
        if data is None and self._tracks:                  # 켜 둔 사이에 목록과 사본이 모두 없어짐
            data, note = self._tracks, "library.json 파일이 없어져 다시 적었습니다."
            keep.save(self.index_path, data)
        rows = [t for t in data or [] if isinstance(t, dict) and t.get("id")]
        # 폴더를 옮겨도 열리도록 실제 위치는 읽을 때 정한다
        rows = [dict(t, file_path=str(self.songs_dir / t["rel_path"])) if t.get("rel_path") else t for t in rows]
        if note or data is None:
            found = [t for t in self._unlisted(rows) if t["rel_path"] != new]
            if found:
                note = note or "library.json 파일이 없습니다."
                rows = sorted(found + rows, key=lambda t: -(t.get("created_at") or 0))
                keep.save(self.index_path, rows)
                note += f" 목록에 없던 곡 {len(found)}개를 songs 폴더에서 찾아 넣었습니다."
            if note:
                self.notice = f"곡 목록: {note}"
                LOG.warning("%s 지금 %d곡", self.notice, len(rows))
        self._tracks, self._stamp = rows, keep.stamp(self.index_path)

    def _refresh(self) -> None:
        """보여 주기만 할 때. 파일을 잠깐 못 읽으면 가지고 있는 목록을 쓴다"""
        try:
            self._sync()
        except keep.KeepError as e:
            LOG.warning("%s", e)

    def _unlisted(self, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """songs 폴더에는 있는데 목록에 없는 곡. 목록을 되돌릴 때만 쓴다"""
        known, out = {t.get("rel_path") for t in rows}, []
        for f in sorted(self.songs_dir.glob("gen_*/*")):
            rel = f.relative_to(self.songs_dir).as_posix()
            if f.suffix.lower() not in AUDIO or rel in known:
                continue
            at = f.stat().st_mtime
            out.append(self._item(rel, f"되찾은 곡 ({time.strftime('%m-%d %H:%M', time.localtime(at))})", duration=seconds(f), created_at=at))
        return out

    def _old_tracks(self) -> List[Dict[str, Any]]:
        """이전 곡. 파일을 고치지 않고 바뀌었을 때만 다시 읽는다"""
        if not self.old_dir:
            return []
        index = self.old_dir / "library.json"
        try:
            stamp = index.stat().st_mtime
            if stamp != self._old_cache[0]:
                data = json.loads(index.read_text(encoding="utf-8"))
                rows = [dict(t, file_path=str(self.old_dir / t["rel_path"]), readonly=True) for t in data if t.get("rel_path")]
                self._old_cache = (stamp, rows)
        except (OSError, ValueError, TypeError):
            pass
        return list(self._old_cache[1])

    def _save(self, rows: List[Dict[str, Any]]) -> None:
        """저장에 성공했을 때만 목록을 바꾼다"""
        day = self.songs_dir / "backup" / f"library_{time.strftime('%Y%m%d')}.json"
        if self._tracks and not day.exists():              # 그날 처음 바꾸기 전의 목록
            keep.copy(day, self._tracks)
            for f in self._dailies()[DAYS:]:
                f.unlink(missing_ok=True)
        keep.save(self.index_path, rows)
        self._tracks, self._stamp = rows, keep.stamp(self.index_path)

    def _item(self, rel_path: str, title: str, **more: Any) -> Dict[str, Any]:
        track_id = uuid.uuid4().hex[:12]
        return {
            "id": track_id,
            "title": title.strip() or f"Track {track_id[:6]}",
            "file_path": str(self.songs_dir.resolve() / rel_path),
            "rel_path": rel_path,
            "audio_url": f"/api/audio/{rel_path}",
            "caption": "",
            "lyrics": "",
            "params": {},
            "metas": {},
            "duration": None,
            "seed": None,
            "flash_id": None,  # Flash에 저장된 원본(ace_music/songs/versions)의 ID
            "favorite": False,
            "created_at": time.time(),
            **more,
        }

    def add_track(
        self,
        *,
        file_path: str,
        title: str,
        caption: str,
        lyrics: str,
        params: Dict[str, Any],
        metas: Dict[str, Any],
        duration_sec: Optional[float] = None,
        seed: Optional[int] = None,
        flash_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        rel_path = Path(file_path).resolve().relative_to(self.songs_dir.resolve()).as_posix()
        item = self._item(rel_path, title, caption=caption, lyrics=lyrics, params=params, metas=metas,
                          duration=duration_sec, seed=seed, flash_id=flash_id)
        with self._lock:
            self._sync(rel_path)
            self._save([item, *(t for t in self._tracks if t.get("rel_path") != rel_path)])
        return item

    def list_tracks(self, search: str = "", favorite_only: bool = False) -> List[Dict[str, Any]]:
        with self._lock:
            self._refresh()
            items = list(self._tracks)
        items = sorted(items + self._old_tracks(), key=lambda t: -(t.get("created_at") or 0))
        result = []
        q = search.strip().lower()
        for item in items:
            if not Path(item.get("file_path", "")).exists():
                continue
            if favorite_only and not item.get("favorite", False):
                continue
            if q:
                haystack = " ".join(
                    [
                        str(item.get("title", "")),
                        str(item.get("caption", "")),
                        str(item.get("lyrics", "")),
                    ]
                ).lower()
                if q not in haystack:
                    continue
            result.append(dict(item, score=Path(item["file_path"]).with_suffix(".abc").exists()))
        return result

    def flash_ids(self) -> set[str]:
        """목록 전체(파일이 잠깐 안 보이는 곡 포함)와 날마다 남긴 사본에 적힌 flash_id 모음"""
        with self._lock:
            self._refresh()
            ids = {str(t["flash_id"]) for t in self._tracks if t.get("flash_id")}
        for f in self._dailies():
            try:
                rows = json.loads(f.read_text(encoding="utf-8-sig"))
                if isinstance(rows, list):
                    ids.update(str(t["flash_id"]) for t in rows if isinstance(t, dict) and t.get("flash_id"))
            except (OSError, ValueError):
                continue
        return ids

    def get_track(self, track_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            self._refresh()
            for item in self._tracks:
                if item["id"] == track_id:
                    return dict(item)
        return next((dict(t) for t in self._old_tracks() if t["id"] == track_id), None)

    def update_track(
        self, track_id: str, *, title: Optional[str] = None, favorite: Optional[bool] = None
    ) -> Optional[Dict[str, Any]]:
        with self._lock:
            self._sync()
            for idx, item in enumerate(self._tracks):
                if item["id"] == track_id:
                    item = dict(item)
                    if title is not None and title.strip():
                        item["title"] = title.strip()
                    if favorite is not None:
                        item["favorite"] = bool(favorite)
                    self._save([*self._tracks[:idx], item, *self._tracks[idx + 1:]])
                    return dict(item)
        return None

    def delete_track(self, track_id: str) -> bool:
        """목록에서 빼고 파일을 지운다. 재생 중이라 지울 수 없거나 목록을 저장하지 못하면 KeepError를 내고 아무것도 바꾸지 않는다"""
        with self._lock:
            self._sync()
            item = next((t for t in self._tracks if t["id"] == track_id), None)
        if not item:
            return False
        f = Path(item["file_path"]) if item.get("file_path") else None
        if f:
            keep.free(f)
        with self._lock:
            self._sync()
            self._save([t for t in self._tracks if t["id"] != track_id])
        if f:
            try:
                for x in (f, f.with_suffix(".json"), f.with_suffix(".abc")):
                    x.unlink(missing_ok=True)
                if f.parent.resolve() != self.songs_dir.resolve() and not any(f.parent.iterdir()):            # 함께 만든 곡이 없으면 빈 폴더도 지운다
                    f.parent.rmdir()
            except OSError as e:
                LOG.warning("목록에서 뺀 곡의 파일이 남았습니다: %s", e)
        return True
