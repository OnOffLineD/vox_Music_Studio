"""Persistent track library manager for AI Music Studio."""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional


class TrackLibrary:
    """Thread-safe JSON-backed library for generated audio tracks."""

    def __init__(self, outputs_dir: Path, main_dir: Optional[Path] = None) -> None:
        self.outputs_dir = Path(outputs_dir)
        self.outputs_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.outputs_dir / "library.json"
        self._lock = threading.Lock()
        self._tracks: List[Dict[str, Any]] = self._load()
        self.main_dir = main_dir  # 시험판: 기존 라이브러리는 읽기만 한다
        self._main_cache: tuple = (None, [])

    def _load(self) -> List[Dict[str, Any]]:
        if not self.index_path.exists():
            return []
        try:
            with open(self.index_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return data
        except Exception:
            pass
        return []

    def _main_tracks(self) -> List[Dict[str, Any]]:
        """기존 프로젝트의 곡. 파일을 고치지 않고 바뀌었을 때만 다시 읽는다"""
        if not self.main_dir:
            return []
        index = self.main_dir / "library.json"
        try:
            stamp = index.stat().st_mtime
            if stamp != self._main_cache[0]:
                data = json.loads(index.read_text(encoding="utf-8"))
                rows = [dict(t, file_path=str(self.main_dir / t["rel_path"]), readonly=True) for t in data if t.get("rel_path")]
                self._main_cache = (stamp, rows)
        except (OSError, ValueError, TypeError):
            pass
        return list(self._main_cache[1])

    def _save(self) -> None:
        tmp_path = self.index_path.with_suffix(".tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(self._tracks, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, self.index_path)

    def add_track(
        self,
        *,
        file_path: str,
        title: str,
        caption: str,
        lyrics: str,
        task_type: str,
        params: Dict[str, Any],
        metas: Dict[str, Any],
        model_info: Dict[str, Any],
        duration_sec: Optional[float] = None,
        seed: Optional[int] = None,
    ) -> Dict[str, Any]:
        rel_path = Path(file_path).resolve().relative_to(self.outputs_dir.resolve()).as_posix()
        track_id = uuid.uuid4().hex[:12]
        item = {
            "id": track_id,
            "title": title.strip() or f"Track {track_id[:6]}",
            "file_path": str(Path(file_path).resolve()),
            "rel_path": rel_path,
            "audio_url": f"/api/audio/{rel_path}",
            "caption": caption,
            "lyrics": lyrics,
            "task_type": task_type,
            "params": params,
            "metas": metas,
            "model_info": model_info,
            "duration": duration_sec,
            "seed": seed,
            "favorite": False,
            "created_at": time.time(),
        }
        with self._lock:
            self._tracks.insert(0, item)
            self._save()
        return item

    def list_tracks(self, search: str = "", favorite_only: bool = False) -> List[Dict[str, Any]]:
        with self._lock:
            items = list(self._tracks)
        items = sorted(items + self._main_tracks(), key=lambda t: -(t.get("created_at") or 0))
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
                        str(item.get("task_type", "")),
                    ]
                ).lower()
                if q not in haystack:
                    continue
            result.append(dict(item, score=Path(item["file_path"]).with_suffix(".abc").exists()))
        return result

    def get_track(self, track_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for item in self._tracks:
                if item["id"] == track_id:
                    return dict(item)
        return next((dict(t) for t in self._main_tracks() if t["id"] == track_id), None)

    def update_track(
        self, track_id: str, *, title: Optional[str] = None, favorite: Optional[bool] = None
    ) -> Optional[Dict[str, Any]]:
        with self._lock:
            for item in self._tracks:
                if item["id"] == track_id:
                    if title is not None and title.strip():
                        item["title"] = title.strip()
                    if favorite is not None:
                        item["favorite"] = bool(favorite)
                    self._save()
                    return dict(item)
        return None

    def delete_track(self, track_id: str) -> bool:
        target_file: Optional[Path] = None
        with self._lock:
            for idx, item in enumerate(self._tracks):
                if item["id"] == track_id:
                    target_file = Path(item.get("file_path", ""))
                    self._tracks.pop(idx)
                    self._save()
                    break
            else:
                return False
        if target_file and target_file.exists():
            try:
                target_file.unlink()
                for ext in (".json", ".abc"):
                    target_file.with_suffix(ext).unlink(missing_ok=True)
            except OSError:
                pass
        return True
