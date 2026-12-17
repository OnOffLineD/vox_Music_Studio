"""AI Music Studio - FastAPI Web Server powered by ACE-Step 1.5."""

from __future__ import annotations

import os
import shutil
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Optional

STUDIO_DIR = Path(__file__).resolve().parent
if str(STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_DIR))

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from engine_manager import EngineManager
from flash import Flash
from library import TrackLibrary
from vox import make_router

PROJECT_ROOT = STUDIO_DIR.parent
WEB_DIR = STUDIO_DIR / "web"
OUTPUTS_DIR = PROJECT_ROOT / "outputs"
UPLOADS_DIR = PROJECT_ROOT / "uploads"

OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

# 시험판이면(engine이 바깥에 있으면) 기존 프로젝트의 곡을 읽기 전용으로 함께 보여 준다
MAIN_OUTPUTS: Optional[Path] = None
if not (PROJECT_ROOT / "engine").is_dir() and (PROJECT_ROOT.parent / "engine").is_dir():
    MAIN_OUTPUTS = PROJECT_ROOT.parent / "outputs"

app = FastAPI(title="AI Music Studio (ACE-Step 1.5)", version="1.0.0")

engine = EngineManager()
library = TrackLibrary(OUTPUTS_DIR, MAIN_OUTPUTS)

flash = Flash()


def _close_flash() -> None:
    """ACE-Step을 올리기 전에 Flash를 끈다. 그래픽 메모리에는 한 번에 하나만 둔다"""
    s = flash.status()
    if s["running"]:
        if s["busy"]:
            raise RuntimeError("Flash가 곡을 만드는 중입니다. 끝난 뒤 다시 눌러 주세요.")
        flash.stop()


engine.before_load = _close_flash


def _guard_flash() -> None:
    """서버가 어떻게 꺼지든 Flash도 함께 끄는 감시 프로그램(flash_guard.py)을 따로 띄운다.
    Flash는 서버와 별개의 프로그램이라 그냥 두면 서버를 꺼도 그래픽 메모리를 계속 쓴다.
    STUDIO_KEEP_FLASH=1 이면 띄우지 않는다(다른 스튜디오와 Flash를 같이 쓸 때)."""
    if os.environ.get("STUDIO_KEEP_FLASH") == "1":
        return
    import subprocess

    args = [sys.executable, str(STUDIO_DIR / "flash_guard.py"), str(os.getpid())]
    kw: Dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
    try:
        if os.name == "nt":  # 서버 창과 다른 (숨은) 창에서 돌아야 창을 닫을 때 같이 꺼지지 않는다
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
            try:
                subprocess.Popen(args, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **kw)
            except OSError:
                subprocess.Popen(args, creationflags=flags, **kw)
        else:
            subprocess.Popen(args, start_new_session=True, **kw)
    except OSError as exc:
        print(f"[AI Music Studio] Flash 감시를 띄우지 못했습니다. 서버를 끄기 전에 Flash를 직접 꺼 주세요: {exc}")

# Single GPU worker so generation & init tasks execute cleanly without VRAM race
gpu_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="acestep-gpu")
jobs_lock = threading.Lock()
jobs: Dict[str, Dict[str, Any]] = {}


def _create_job(kind: str, label: str) -> Dict[str, Any]:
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


def _probe_audio_duration(file_path: str) -> Optional[float]:
    try:
        import soundfile as sf

        info = sf.info(file_path)
        return round(float(info.duration), 2)
    except Exception:
        return None


def _resolve_audio_ref(ref: Optional[str]) -> Optional[str]:
    """Resolve an uploaded file name, track_id, or absolute path safely inside project."""
    if not ref:
        return None
    text = str(ref).strip()
    if not text:
        return None

    # Check if it is a track ID from library
    track = library.get_track(text)
    if track and Path(track["file_path"]).exists():
        return track["file_path"]

    # Check uploads directory
    upload_candidate = (UPLOADS_DIR / Path(text).name).resolve()
    if upload_candidate.exists() and UPLOADS_DIR.resolve() in upload_candidate.parents:
        return str(upload_candidate)

    # Check outputs directory
    output_candidate = (OUTPUTS_DIR / text.lstrip("/")).resolve()
    if output_candidate.exists() and OUTPUTS_DIR.resolve() in output_candidate.parents:
        return str(output_candidate)

    # Direct existing path inside project root
    direct = Path(text).resolve()
    if direct.exists() and PROJECT_ROOT.resolve() in direct.parents:
        return str(direct)

    return None


# ----------------------------- Pydantic Schemas -----------------------------


class InitEngineRequest(BaseModel):
    dit_model: Optional[str] = None
    lm_model: Optional[str] = None
    init_lm: bool = True
    lm_backend: Optional[str] = None
    offload_to_cpu: Optional[bool] = None
    offload_dit_to_cpu: Optional[bool] = None
    quantization: Optional[str] = None
    compile_model: Optional[bool] = None


class FlashStartRequest(BaseModel):
    mode: str = "auto"  # auto | low | staged


class GenerateRequest(BaseModel):
    engine: str = "ace-step"  # ace-step | flash
    title: str = ""
    task_type: str = "text2music"  # text2music | cover | repaint
    caption: str = ""
    lyrics: str = ""
    instrumental: bool = False
    vocal_language: str = "ko"
    bpm: Optional[int] = None
    keyscale: str = ""
    timesignature: str = ""
    duration: Optional[float] = None
    batch_size: int = Field(default=1, ge=1, le=4)
    inference_steps: Optional[int] = None
    guidance_scale: float = 7.0
    seed: int = -1
    use_random_seed: bool = True
    shift: Optional[float] = None
    infer_method: str = "ode"
    thinking: bool = True
    lm_temperature: float = 0.85
    lm_cfg_scale: float = 2.0
    use_cot_metas: bool = True
    use_cot_caption: bool = True
    use_cot_language: bool = True
    audio_format: str = "flac"
    enable_normalization: bool = True
    normalization_db: float = -1.0
    fade_in_duration: float = 0.0
    fade_out_duration: float = 0.0
    # Cover / Repaint / Reference
    src_audio: Optional[str] = None
    reference_audio: Optional[str] = None
    audio_cover_strength: float = 0.5
    cover_noise_strength: float = 0.2
    repainting_start: float = 0.0
    repainting_end: float = -1.0
    repaint_mode: str = "balanced"
    repaint_strength: float = 0.5
    repaint_wav_crossfade_sec: float = 0.0


class InspirationRequest(BaseModel):
    query: str
    instrumental: bool = False
    vocal_language: Optional[str] = "ko"
    temperature: float = 0.85


class FormatPromptRequest(BaseModel):
    caption: str = ""
    lyrics: str = ""
    bpm: Optional[int] = None
    duration: Optional[float] = None
    keyscale: str = ""
    timesignature: str = ""
    language: str = ""
    temperature: float = 0.85


class AnalyzeRequest(BaseModel):
    audio_ref: str


class TrackUpdateRequest(BaseModel):
    title: Optional[str] = None
    favorite: Optional[bool] = None


# ----------------------------- API Endpoints -----------------------------


@app.get("/api/health")
def health() -> Dict[str, Any]:
    return {"ok": True, "service": "AI Music Studio", "engine": "ACE-Step 1.5"}


@app.get("/api/status")
def get_status() -> Dict[str, Any]:
    with jobs_lock:
        active_jobs = [
            dict(j) for j in jobs.values() if j["status"] in ("queued", "running")
        ]
    return {
        "engine": engine.get_status(),
        "active_jobs": active_jobs,
    }


@app.post("/api/engine/init")
def init_engine_endpoint(req: InitEngineRequest) -> Dict[str, Any]:
    job = _create_job("init", f"엔진 초기화 ({req.dit_model or engine.current_dit_model})")

    def _run() -> None:
        _update_job(job["id"], status="running", progress=0.1, stage="모델 초기화 시작...")
        res = engine.initialize(
            dit_model=req.dit_model,
            lm_model=req.lm_model,
            init_lm=req.init_lm,
            lm_backend=req.lm_backend,
            offload_to_cpu=req.offload_to_cpu,
            offload_dit_to_cpu=req.offload_dit_to_cpu,
            quantization=req.quantization,
            compile_model=req.compile_model,
        )
        if res.get("success"):
            _update_job(
                job["id"],
                status="completed",
                progress=1.0,
                stage=res.get("message", "초기화 완료"),
                result=res.get("status"),
            )
        else:
            _update_job(
                job["id"],
                status="failed",
                stage="초기화 실패",
                error=res.get("message", "알 수 없는 오류"),
            )

    gpu_executor.submit(_run)
    return {"job_id": job["id"], "status": "queued"}


@app.post("/api/engine/unload")
def unload_engine_endpoint() -> Dict[str, Any]:
    return engine.unload()


@app.get("/api/flash/status")
def flash_status() -> Dict[str, Any]:
    return flash.status()


@app.post("/api/flash/start")
def flash_start(req: FlashStartRequest) -> Dict[str, Any]:
    job = _create_job("flash", "Flash 켜기")

    def _run() -> None:
        _update_job(job["id"], status="running", progress=0.03, stage="Flash를 켜는 중...")
        try:
            if engine.dit_initialized or engine.lm_initialized:
                _update_job(job["id"], stage="ACE-Step을 그래픽 메모리에서 내리는 중...")
                engine.unload()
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


@app.post("/api/generate")
def generate_endpoint(req: GenerateRequest) -> Dict[str, Any]:
    payload = req.model_dump()
    if req.engine == "flash":
        if req.task_type != "text2music":
            raise HTTPException(status_code=400, detail="커버와 구간 재작곡은 ACE-Step으로 만들어 주세요.")
        if not req.caption.strip():
            raise HTTPException(status_code=400, detail="어떤 곡인지 설명을 적어 주세요.")
        if not flash.status()["running"]:
            raise HTTPException(status_code=409, detail="Flash가 꺼져 있습니다. '모델 / 엔진 설정'에서 켜 주세요.")

    # Validate & resolve audio references for cover/repaint/reference
    if payload.get("src_audio"):
        resolved_src = _resolve_audio_ref(payload["src_audio"])
        if not resolved_src:
            raise HTTPException(status_code=400, detail="소스 오디오 파일을 찾을 수 없습니다.")
        payload["src_audio"] = resolved_src
    elif payload["task_type"] in ("cover", "repaint"):
        raise HTTPException(status_code=400, detail=f"{payload['task_type']} 모드에는 소스 오디오가 필요합니다.")

    if payload.get("reference_audio"):
        resolved_ref = _resolve_audio_ref(payload["reference_audio"])
        if not resolved_ref:
            raise HTTPException(status_code=400, detail="레퍼런스 오디오 파일을 찾을 수 없습니다.")
        payload["reference_audio"] = resolved_ref

    label = req.title.strip() or (req.caption[:36] + ("..." if len(req.caption) > 36 else "")) or "새 트랙 생성"
    job = _create_job("generate", label)

    def _run() -> None:
        try:
            _update_job(job["id"], status="running", progress=0.05, stage="엔진 준비 중...")
            batch_folder = OUTPUTS_DIR / f"gen_{time.strftime('%Y%m%d_%H%M%S')}_{job['id'][:6]}"

            def _on_progress(val: float, desc: str) -> None:
                _update_job(
                    job["id"],
                    progress=max(0.05, min(0.98, val)),
                    stage=desc or "오디오 생성 중...",
                )

            maker = flash if req.engine == "flash" else engine
            gen_res = maker.generate(payload, save_dir=batch_folder, progress_cb=_on_progress)

            saved_tracks = []
            lm_meta = gen_res.get("extra_outputs", {}).get("lm_metadata", {}) or {}
            base_title = req.title.strip()
            for idx, audio_item in enumerate(gen_res.get("audios", [])):
                audio_path = audio_item.get("path")
                if not audio_path or not Path(audio_path).exists():
                    continue
                item_params = audio_item.get("params") or {}
                seed_val = item_params.get("seed")
                dur_sec = _probe_audio_duration(audio_path)

                track_title = base_title or (
                    (req.caption.split(",")[0].strip()[:40]) if req.caption.strip() else "AI Track"
                )
                if len(gen_res.get("audios", [])) > 1:
                    track_title = f"{track_title} #{idx + 1}"

                metas = {
                    "bpm": lm_meta.get("bpm") or req.bpm,
                    "keyscale": lm_meta.get("keyscale") or req.keyscale,
                    "timesignature": lm_meta.get("timesignature") or req.timesignature,
                    "vocal_language": lm_meta.get("vocal_language") or req.vocal_language,
                    "elapsed": gen_res.get("elapsed"),
                }
                track = library.add_track(
                    file_path=audio_path,
                    title=track_title,
                    caption=lm_meta.get("caption") or req.caption,
                    lyrics=req.lyrics,
                    task_type=req.task_type,
                    params=payload,
                    metas=metas,
                    model_info=gen_res.get("model_info", {}),
                    duration_sec=dur_sec,
                    seed=seed_val,
                )
                saved_tracks.append(track)

            _update_job(
                job["id"],
                status="completed",
                progress=1.0,
                stage=f"완료 ({gen_res.get('elapsed')}초 소요)",
                result={"tracks": saved_tracks, "elapsed": gen_res.get("elapsed")},
            )
        except Exception as exc:
            _update_job(job["id"], status="failed", stage="생성 실패", error=str(exc))

    gpu_executor.submit(_run)
    return {"job_id": job["id"], "status": "queued"}


@app.post("/api/ai/inspire")
def inspire_endpoint(req: InspirationRequest) -> Dict[str, Any]:
    if not req.query.strip():
        raise HTTPException(status_code=400, detail="음악 아이디어를 입력해주세요.")
    job = _create_job("inspire", f"AI 작곡 기획: {req.query[:28]}")

    def _run() -> None:
        try:
            _update_job(job["id"], status="running", progress=0.2, stage="5Hz LM으로 곡 구조·가사·스타일 생성 중...")
            res = engine.create_inspiration(
                query=req.query,
                instrumental=req.instrumental,
                vocal_language=req.vocal_language,
                temperature=req.temperature,
            )
            _update_job(job["id"], status="completed", progress=1.0, stage="완료", result=res)
        except Exception as exc:
            _update_job(job["id"], status="failed", stage="실패", error=str(exc))

    gpu_executor.submit(_run)
    return {"job_id": job["id"], "status": "queued"}


@app.post("/api/ai/format")
def format_prompt_endpoint(req: FormatPromptRequest) -> Dict[str, Any]:
    job = _create_job("format", "AI 프롬프트·메타데이터 확장")

    def _run() -> None:
        try:
            _update_job(job["id"], status="running", progress=0.2, stage="5Hz LM으로 프롬프트 다듬는 중...")
            user_meta: Dict[str, Any] = {}
            if req.bpm:
                user_meta["bpm"] = req.bpm
            if req.duration:
                user_meta["duration"] = req.duration
            if req.keyscale:
                user_meta["keyscale"] = req.keyscale
            if req.timesignature:
                user_meta["timesignature"] = req.timesignature
            if req.language and req.language != "unknown":
                user_meta["language"] = req.language

            res = engine.format_prompt(
                caption=req.caption,
                lyrics=req.lyrics,
                user_metadata=user_meta or None,
                temperature=req.temperature,
            )
            _update_job(job["id"], status="completed", progress=1.0, stage="완료", result=res)
        except Exception as exc:
            _update_job(job["id"], status="failed", stage="실패", error=str(exc))

    gpu_executor.submit(_run)
    return {"job_id": job["id"], "status": "queued"}


@app.post("/api/ai/analyze")
def analyze_audio_endpoint(req: AnalyzeRequest) -> Dict[str, Any]:
    resolved = _resolve_audio_ref(req.audio_ref)
    if not resolved:
        raise HTTPException(status_code=400, detail="분석할 오디오 파일을 찾을 수 없습니다.")
    job = _create_job("analyze", f"오디오 분석: {Path(resolved).name}")

    def _run() -> None:
        try:
            _update_job(job["id"], status="running", progress=0.2, stage="오디오 코드 추출 및 AI 분석 중...")
            res = engine.analyze_audio(resolved)
            _update_job(job["id"], status="completed", progress=1.0, stage="분석 완료", result=res)
        except Exception as exc:
            _update_job(job["id"], status="failed", stage="분석 실패", error=str(exc))

    gpu_executor.submit(_run)
    return {"job_id": job["id"], "status": "queued"}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> Dict[str, Any]:
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="작업을 찾을 수 없습니다.")
        snapshot = dict(job)
    # Include latest live engine init stage while initializing
    if snapshot["kind"] == "init" and snapshot["status"] == "running":
        snapshot["stage"] = engine.init_stage
    elif snapshot["status"] == "running" and engine.initializing:
        snapshot["stage"] = f"모델 준비 중: {engine.init_stage}"
    return snapshot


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
        raise HTTPException(status_code=403, detail="기존 스튜디오의 곡은 시험판에서 바꾸거나 지울 수 없습니다.")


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
def serve_output_audio(file_path: str) -> FileResponse:
    for base in (OUTPUTS_DIR, MAIN_OUTPUTS):
        if base:
            target = (base / file_path).resolve()
            if base.resolve() in target.parents and target.is_file():
                return FileResponse(target)
    raise HTTPException(status_code=404, detail="오디오 파일을 찾을 수 없습니다.")


@app.get("/api/uploads/{filename}")
def serve_uploaded_audio(filename: str) -> FileResponse:
    target = (UPLOADS_DIR / Path(filename).name).resolve()
    if UPLOADS_DIR.resolve() not in target.parents or not target.exists():
        raise HTTPException(status_code=404, detail="업로드된 오디오 파일을 찾을 수 없습니다.")
    return FileResponse(target)


# ----------------------------- VOX Factory 보컬 초안 -----------------------------

app.include_router(make_router(PROJECT_ROOT / "vox_projects", _resolve_audio_ref, _create_job, _update_job, flash.song, gpu_executor))


# ----------------------------- Static Web Frontend -----------------------------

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
    print(f"\n[AI Music Studio] ACE-Step 1.5 server running at http://{host}:{port}\n")
    _guard_flash()
    uvicorn.run(app, host=host, port=port, log_level="info")
