"""AI Music Studio 서버. 곡은 ACE Music V1 Flash가, 보컬 초안은 voxdraft가 만든다."""

from __future__ import annotations

import os
import re
import shutil
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

STUDIO_DIR = Path(__file__).resolve().parent
if str(STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_DIR))

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from flash import Cancelled, Flash, guard
from library import TrackLibrary
from vox import V, make_router

PROJECT_ROOT = STUDIO_DIR.parent
WEB_DIR = STUDIO_DIR / "web"
SONGS_DIR = PROJECT_ROOT / "songs"
OLD_DIR = PROJECT_ROOT / "outputs"  # ACE-Step 때 만든 곡. 읽기만 한다
UPLOADS_DIR = PROJECT_ROOT / "uploads"

SONGS_DIR.mkdir(parents=True, exist_ok=True)
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="AI Music Studio", version="2.0.0")

library = TrackLibrary(SONGS_DIR, OLD_DIR if OLD_DIR.is_dir() else None)
flash = Flash()

# 그래픽 메모리를 쓰는 일은 한 번에 하나씩 한다
gpu_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gpu")
jobs_lock = threading.Lock()
jobs: Dict[str, Dict[str, Any]] = {}


def _create_job(kind: str, label: str, can_cancel: bool = False) -> Dict[str, Any]:
    job_id = uuid.uuid4().hex[:10]
    job = {
        "id": job_id,
        "kind": kind,
        "label": label,
        "status": "queued",  # queued | running | completed | failed
        "progress": 0.0,
        "stage": "대기 중...",
        "result": None,
        "error": None,
        "can_cancel": can_cancel,
        "cancel": False,
        "created_at": time.time(),
        "updated_at": time.time(),
    }
    with jobs_lock:
        jobs[job_id] = job
    return job


def _update_job(job_id: str, **kwargs: Any) -> None:
    with jobs_lock:
        if job_id in jobs:
            jobs[job_id].update(kwargs)
            jobs[job_id]["updated_at"] = time.time()


def _cancelled(job_id: str) -> bool:
    with jobs_lock:
        return bool(jobs.get(job_id, {}).get("cancel"))


def _probe_audio_duration(file_path: str) -> Optional[float]:
    try:
        import soundfile as sf

        info = sf.info(file_path)
        return round(float(info.duration), 2)
    except Exception:
        return None


def _inside(base: Path, name: str) -> Optional[Path]:
    """base 안에 있는 파일이면 그 경로"""
    target = (base / name).resolve()
    return target if base.resolve() in target.parents and target.is_file() else None


def _resolve_audio_ref(ref: Optional[str]) -> Optional[str]:
    """곡 ID, 올린 파일 이름, 프로젝트 안의 경로를 실제 파일로 바꾼다"""
    text = str(ref or "").strip()
    if not text:
        return None
    track = library.get_track(text)
    if track and Path(track["file_path"]).exists():
        return track["file_path"]
    hit = _inside(UPLOADS_DIR, Path(text).name) or _inside(SONGS_DIR, text.lstrip("/")) or _inside(OLD_DIR, text.lstrip("/")) or _inside(PROJECT_ROOT, text)
    return str(hit) if hit else None


# ----------------------------- 요청 형식 -----------------------------


class FlashStartRequest(BaseModel):
    mode: str = "auto"  # auto | low | staged


class GenerateRequest(BaseModel):
    title: str = ""
    caption: str = ""
    lyrics: str = ""
    instrumental: bool = False
    vocal_language: str = "ko"
    bpm: Optional[int] = Field(default=None, ge=30, le=300)
    keyscale: str = ""
    timesignature: str = ""
    duration: Optional[float] = Field(default=None, ge=1, le=600)  # 비우면 곡에 맞게 자동
    batch_size: int = Field(default=1, ge=1, le=4)
    seed: int = -1
    use_random_seed: bool = True


class RetakeRequest(BaseModel):
    track_id: str
    seconds: float = Field(ge=1, le=600)  # 앞에서 남길 길이


class TrackUpdateRequest(BaseModel):
    title: Optional[str] = None
    favorite: Optional[bool] = None


# ----------------------------- Flash -----------------------------


@app.get("/api/health")
def health() -> Dict[str, Any]:
    return {"ok": True, "service": "AI Music Studio", "engine": "ACE Music V1 Flash"}


@app.get("/api/flash/status")
def flash_status() -> Dict[str, Any]:
    return flash.status()


@app.post("/api/flash/start")
def flash_start(req: FlashStartRequest) -> Dict[str, Any]:
    job = _create_job("flash", "Flash 켜기")

    def _run() -> None:
        _update_job(job["id"], status="running", progress=0.03, stage="Flash를 켜는 중...")
        try:
            res = flash.start(req.mode, lambda p, s: _update_job(job["id"], progress=p, stage=s))
            _update_job(job["id"], status="completed", progress=1.0, stage="Flash 준비 완료", result=res)
        except Exception as exc:
            _update_job(job["id"], status="failed", stage="실패", error=str(exc))

    gpu_executor.submit(_run)
    return {"job_id": job["id"], "status": "queued"}


@app.post("/api/flash/stop")
def flash_stop() -> Dict[str, Any]:
    try:
        return flash.stop()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ----------------------------- 곡 만들기 -----------------------------


def _score_facts(audio_path: str) -> Dict[str, float]:
    """곡과 함께 나온 악보의 빠르기와 길이"""
    try:
        s = V.score.read(Path(audio_path).with_suffix(".abc").read_text(encoding="utf-8"))
        return {"bpm": s["bpm"], "seconds": s["length"] / V.score.TPQ * 60 / s["bpm"]}
    except (OSError, ValueError, ZeroDivisionError):
        return {}


def _notes(req: GenerateRequest, bpm: Any, duration: Optional[float], score: Dict[str, float]) -> List[str]:
    """요청과 다르게 나온 점. 만든 뒤 화면에서 알려 준다"""
    out = []
    if score and bpm and abs(score["bpm"] / float(bpm) - 1) > 0.03:
        out.append(f"곡 설정은 BPM {bpm}인데 악보는 {score['bpm']:g}입니다. 들어 보고 빠르기가 다르면 다시 만들어 주세요.")
    if score and req.duration and duration and score["seconds"] > duration * 1.15:
        out.append(f"악보는 약 {score['seconds']:.0f}초인데 길이를 {req.duration:g}초로 정해 중간에 끊겼습니다. 길이를 비우면 끝까지 만듭니다.")
    return out


@app.post("/api/generate")
def generate_endpoint(req: GenerateRequest) -> Dict[str, Any]:
    if not req.caption.strip():
        raise HTTPException(status_code=400, detail="어떤 곡인지 설명을 적어 주세요.")
    if not flash.status()["running"]:
        raise HTTPException(status_code=409, detail="Flash가 꺼져 있습니다. 화면 위 'Flash 설정'에서 켜 주세요.")

    payload = dict(req.model_dump(), engine="flash")
    label = req.title.strip() or (req.caption[:36] + ("..." if len(req.caption) > 36 else ""))
    job = _create_job("generate", label, can_cancel=True)

    def _run() -> None:
        made, notes = [], []
        try:
            if _cancelled(job["id"]):  # 차례를 기다리는 동안 멈춘 것
                raise Cancelled()
            t = time.time()
            _update_job(job["id"], status="running", progress=0.02, stage="Flash에 요청하는 중...")
            folder = SONGS_DIR / f"gen_{time.strftime('%Y%m%d_%H%M%S')}_{job['id'][:6]}"
            title = req.title.strip() or req.caption.split(",")[0].strip()[:40]

            def _on_progress(val: float, desc: str) -> None:
                _update_job(job["id"], progress=max(0.02, min(0.98, val)), stage=desc)

            for song in flash.generate(payload, folder, _on_progress, lambda: _cancelled(job["id"])):  # 한 곡이 끝날 때마다 바로 라이브러리에 넣는다
                meta, score = song["meta"], _score_facts(song["path"])
                duration, bpm = _probe_audio_duration(song["path"]), meta.get("bpm") or req.bpm
                lang = meta.get("language")
                found = _notes(req, bpm, duration, score)
                metas = {
                    "bpm": bpm,
                    "score_bpm": score.get("bpm"),
                    "keyscale": meta.get("keyscale") or req.keyscale,
                    "timesignature": meta.get("timesignature") or req.timesignature,
                    "vocal_language": "unknown" if req.instrumental else lang if lang not in (None, "", "unknown", "zxx") else req.vocal_language,
                    "elapsed": song["elapsed"],
                    "notes": found,
                }
                made.append(library.add_track(
                    file_path=song["path"],
                    title=f"{title} #{len(made) + 1}" if req.batch_size > 1 else title,
                    caption=req.caption,
                    lyrics=req.lyrics,
                    task_type="text2music",
                    params=payload,
                    metas=metas,
                    model_info={"dit_model": "ACE Music V1 Flash", "lm_model": None},
                    duration_sec=duration,
                    seed=song["seed"],
                    flash_id=song["id"],
                ))
                notes += [n for n in found if n not in notes]
            elapsed = round(time.time() - t, 1)
            _update_job(job["id"], status="completed", progress=1.0, stage=f"완료 ({elapsed}초)", result={"tracks": made, "elapsed": elapsed, "notes": notes})
        except Exception as exc:
            more = f" 먼저 끝난 {len(made)}곡은 라이브러리에 있습니다." if made else ""
            _update_job(job["id"], status="failed", stage="생성 실패", error=str(exc) + more)

    gpu_executor.submit(_run)
    return {"job_id": job["id"], "status": "queued"}


@app.post("/api/retake")
def retake_endpoint(req: RetakeRequest) -> Dict[str, Any]:
    """곡의 앞부분은 두고 뒤를 새로 만든다. 원래 곡은 그대로 남는다"""
    track = library.get_track(req.track_id)
    if not track or not track.get("flash_id"):
        raise HTTPException(status_code=400, detail="Flash로 만든 곡만 이어 만들 수 있습니다.")
    if not flash.status()["running"]:
        raise HTTPException(status_code=409, detail="Flash가 꺼져 있습니다. 화면 위 'Flash 설정'에서 켜 주세요.")
    if track.get("duration") and req.seconds > track["duration"] - 2:
        raise HTTPException(status_code=400, detail="곡이 거의 끝난 자리입니다. 더 앞을 골라 주세요.")
    at = f"{int(req.seconds) // 60}:{int(req.seconds) % 60:02d}"
    title = re.sub(r" \(\d+:\d\d부터 새로\)$", "", track["title"]) + f" ({at}부터 새로)"
    job = _create_job("generate", title, can_cancel=True)

    def _run() -> None:
        try:
            if _cancelled(job["id"]):
                raise Cancelled()
            t = time.time()
            _update_job(job["id"], status="running", progress=0.02, stage="앞부분을 가져오는 중...")
            dest = SONGS_DIR / f"gen_{time.strftime('%Y%m%d_%H%M%S')}_{job['id'][:6]}" / "flash_1.flac"
            song = flash.song(dest, lambda p, s: _update_job(job["id"], progress=max(0.02, min(0.98, p)), stage=s), lambda: _cancelled(job["id"]),
                              source=track["flash_id"], keep=req.seconds)
            elapsed = round(time.time() - t, 1)
            made = library.add_track(
                file_path=song["path"], title=title, caption=track.get("caption") or "", lyrics=track.get("lyrics") or "", task_type="retake",
                # 설정 불러오기는 원래 곡의 설정과 시드를 쓴다. 이어 만든 곡은 시드만으로 다시 나오지 않는다
                params=dict(track.get("params") or {}, retake={"from": track["id"], "seconds": req.seconds, "seed": song["seed"]}),
                metas=dict(track.get("metas") or {}, elapsed=elapsed, notes=[]), model_info=track.get("model_info") or {},
                duration_sec=_probe_audio_duration(song["path"]), seed=track.get("seed"), flash_id=song["id"],
            )
            _update_job(job["id"], status="completed", progress=1.0, stage=f"완료 ({elapsed}초)", result={"tracks": [made], "elapsed": elapsed, "notes": []})
        except Exception as exc:
            _update_job(job["id"], status="failed", stage="생성 실패", error=str(exc))

    gpu_executor.submit(_run)
    return {"job_id": job["id"], "status": "queued"}


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> Dict[str, Any]:
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="작업을 찾을 수 없습니다.")
        if job["can_cancel"] and job["status"] in ("queued", "running"):
            job["cancel"] = True
        return dict(job)


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> Dict[str, Any]:
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="작업을 찾을 수 없습니다.")
        return dict(job)


# ----------------------------- 파일과 라이브러리 -----------------------------


@app.post("/api/upload")
async def upload_audio(file: UploadFile = File(...)) -> Dict[str, Any]:
    orig_name = Path(file.filename or "audio.wav").name
    ext = Path(orig_name).suffix.lower()
    if ext not in {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac"}:
        raise HTTPException(status_code=400, detail="지원하는 오디오 형식: wav, mp3, flac, ogg, m4a, aac")

    safe_name = f"{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}{ext}"
    dest = UPLOADS_DIR / safe_name
    with open(dest, "wb") as out:
        shutil.copyfileobj(file.file, out)

    duration = _probe_audio_duration(str(dest))
    return {
        "filename": safe_name,
        "original_name": orig_name,
        "audio_url": f"/api/uploads/{safe_name}",
        "duration": duration,
    }


@app.get("/api/tracks")
def list_tracks(
    search: str = Query(default=""),
    favorite: bool = Query(default=False),
) -> Dict[str, Any]:
    return {"tracks": library.list_tracks(search=search, favorite_only=favorite)}


def _refuse_readonly(track_id: str) -> None:
    if (library.get_track(track_id) or {}).get("readonly"):
        raise HTTPException(status_code=403, detail="ACE-Step으로 만든 이전 곡은 읽기 전용입니다.")


@app.patch("/api/tracks/{track_id}")
def update_track(track_id: str, req: TrackUpdateRequest) -> Dict[str, Any]:
    _refuse_readonly(track_id)
    updated = library.update_track(track_id, title=req.title, favorite=req.favorite)
    if not updated:
        raise HTTPException(status_code=404, detail="트랙을 찾을 수 없습니다.")
    return {"track": updated}


@app.delete("/api/tracks/{track_id}")
def delete_track(track_id: str) -> Dict[str, Any]:
    _refuse_readonly(track_id)
    if not library.delete_track(track_id):
        raise HTTPException(status_code=404, detail="트랙을 찾을 수 없습니다.")
    return {"deleted": True, "id": track_id}


@app.get("/api/audio/{file_path:path}")
def serve_song(file_path: str) -> FileResponse:
    target = _inside(SONGS_DIR, file_path) or _inside(OLD_DIR, file_path)
    if not target:
        raise HTTPException(status_code=404, detail="오디오 파일을 찾을 수 없습니다.")
    return FileResponse(target)


@app.get("/api/uploads/{filename}")
def serve_uploaded_audio(filename: str) -> FileResponse:
    target = _inside(UPLOADS_DIR, Path(filename).name)
    if not target:
        raise HTTPException(status_code=404, detail="업로드된 오디오 파일을 찾을 수 없습니다.")
    return FileResponse(target)


# ----------------------------- VOX Factory 보컬 초안 -----------------------------

app.include_router(make_router(PROJECT_ROOT / "vox_projects", _resolve_audio_ref, _create_job, _update_job, flash.song, gpu_executor, _cancelled))


# ----------------------------- 화면 -----------------------------

if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
def serve_index() -> FileResponse:
    index_file = WEB_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="Web UI not found.")
    return FileResponse(index_file)


if __name__ == "__main__":
    import uvicorn

    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    port = int(os.environ.get("STUDIO_PORT", "7880"))
    host = os.environ.get("STUDIO_HOST", "127.0.0.1")
    print(f"\n[AI Music Studio] http://{host}:{port}\n")
    watcher = guard(port)
    try:
        uvicorn.run(app, host=host, port=port, log_level="info")
    finally:
        if watcher:
            watcher.stdin.close()  # 만들던 곡이 있어도 기다리지 않고 바로 Flash를 끈다
