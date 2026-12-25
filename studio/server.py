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
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

STUDIO_DIR = Path(__file__).resolve().parent
if str(STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_DIR))

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import flash_setup
import keep
import log
import stems
import update
import words
from flash import Cancelled, Flash, FlashError, guard
from log import LOG
from library import TrackLibrary, seconds
from vox import V, make_router

PROJECT_ROOT = STUDIO_DIR.parent
WEB_DIR = STUDIO_DIR / "web"
SONGS_DIR = PROJECT_ROOT / "songs"
OLD_DIR = PROJECT_ROOT / "outputs"  # ACE-Step 때 만든 곡. 읽기만 한다
UPLOADS_DIR = PROJECT_ROOT / "uploads"
VOX_DIR = PROJECT_ROOT / "vox_projects"

SONGS_DIR.mkdir(parents=True, exist_ok=True)
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

PORT = int(os.environ.get("STUDIO_PORT", "7880"))
log.start(PROJECT_ROOT / "logs", PORT)  # 곡 목록을 읽다가 생긴 일도 남도록 먼저 켠다

app = FastAPI(title="AI Music Studio", version="2.0.0")
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


@app.middleware("http")
async def local_only(request: Request, call_next: Callable[[Request], Any]) -> Response:
    """바깥 웹페이지가 로컬 API(정리, 끄기, 파일 열기 등)를 대신 부르거나 DNS 리바인딩하는 것을 막는다"""
    if request.method in ("POST", "PATCH", "PUT", "DELETE"):
        host = (urlparse(f"//{request.headers.get('host') or ''}").hostname or "").lower()
        if host and host not in _LOOPBACK:
            return JSONResponse({"detail": "로컬 주소에서만 요청할 수 있습니다."}, status_code=403)
        origin = request.headers.get("origin")
        if origin:
            o = urlparse(origin)
            if o.scheme != "http" or (o.hostname or "").lower() not in _LOOPBACK:
                return JSONResponse({"detail": "다른 출처의 요청은 거절했습니다."}, status_code=403)
    return await call_next(request)

library = TrackLibrary(SONGS_DIR, OLD_DIR if OLD_DIR.is_dir() else None)
flash = Flash()

# 그래픽 메모리를 쓰는 일은 한 번에 하나씩 한다
gpu_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gpu")
stem_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="stem")  # CPU와 메모리를 많이 쓰므로 한 곡씩
jobs_lock = threading.Lock()
jobs: Dict[str, Dict[str, Any]] = {}
JOB_KEEP = 50
MAX_UPLOAD = 300 * 1024 * 1024  # 300MB


def _prune_jobs() -> None:
    """끝난 작업이 메모리에 계속 쌓이지 않게 최근 것만 남긴다 (jobs_lock 안에서 부른다)"""
    done = sorted((j for j in jobs.values() if j["status"] in ("completed", "failed")), key=lambda j: j["updated_at"])
    for j in done[:-JOB_KEEP]:
        jobs.pop(j["id"], None)


def _create_job(kind: str, label: str, can_cancel: bool = False, uses: Tuple[str, ...] = ("gpu",), track: Optional[str] = None, project: Optional[str] = None) -> Dict[str, Any]:
    """uses: 쓰는 것(gpu, stem, vox). 화면은 같은 것을 쓰는 일만 막는다. track, project: 다루는 곡과 보컬 작업"""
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
        "plan": None,  # 곡을 만드는 중에 Flash가 세운 계획
        "goal": None,  # 만드는 곡의 길이, BPM, 키. 화면의 판이 어디까지 왔는지 그릴 때 쓴다
        "live": [],  # 만드는 중에 들을 수 있는 곡과 지금까지 나온 샘플 수
        "can_cancel": can_cancel,
        "cancel": False,
        "uses": list(uses),
        "track": track,
        "project": project,
        "created_at": time.time(),
        "updated_at": time.time(),
    }
    with jobs_lock:
        jobs[job_id] = job
        _prune_jobs()
    LOG.info("작업 %s 시작: %s (%s)", job_id, label, kind)
    return job


def _update_job(job_id: str, **kwargs: Any) -> None:
    with jobs_lock:
        if job_id in jobs:
            jobs[job_id].update(kwargs)
            jobs[job_id]["updated_at"] = time.time()
    if kwargs.get("status") == "completed":
        LOG.info("작업 %s 끝: %s", job_id, kwargs.get("stage"))
    elif kwargs.get("status") == "failed":
        e = sys.exc_info()[1]                              # 실패는 모두 except 안에서 알린다
        if e is None or isinstance(e, (Cancelled, HTTPException, V.A.UserError)):
            LOG.warning("작업 %s 멈춤: %s", job_id, kwargs.get("error"))
        else:
            LOG.error("작업 %s 실패: %s", job_id, kwargs.get("error"), exc_info=e)


def _cancelled(job_id: str) -> bool:
    with jobs_lock:
        return bool(jobs.get(job_id, {}).get("cancel"))


def _heard(job_id: str) -> Callable[..., None]:
    """만드는 중인 곡에서 들을 수 있는 소리가 늘 때마다 작업에 적는다"""
    rows: List[Dict[str, Any]] = []

    def heard(sid: str, samples: int, new_from: float = 0) -> None:
        if not rows or rows[-1]["id"] != sid:
            rows.append({"id": sid, "from": new_from})
        rows[-1]["samples"] = samples
        _update_job(job_id, live=[dict(r) for r in rows])

    return heard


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
    hit = _inside(UPLOADS_DIR, Path(text).name) or _inside(SONGS_DIR, text.lstrip("/")) or _inside(OLD_DIR, text.lstrip("/")) or _inside(VOX_DIR, text.lstrip("/"))
    return str(hit) if hit else None


# ----------------------------- 요청 형식 -----------------------------

FIELDS = {"bpm": "BPM", "duration": "길이", "seed": "시드", "caption": "설명", "batch_size": "동시 생성 수", "per": "박자", "shift": "첫 박 밀기", "transpose": "반음"}


@app.exception_handler(RequestValidationError)
def bad_request(_: Request, exc: RequestValidationError) -> JSONResponse:
    """받을 수 없는 값. 화면은 detail을 그대로 보여 주므로 목록 대신 글로 바꾼다"""
    e = exc.errors()[0]
    name, say = str(e["loc"][-1]), {"greater_than_equal": "{ge:g} 이상으로 적어 주세요", "less_than_equal": "{le:g} 이하로 적어 주세요",
                                    "int_from_float": "소수점 없이 적어 주세요", "string_too_long": "{max_length}자까지만 됩니다"}
    what = say.get(e["type"], "값을 확인해 주세요").format(**(e.get("ctx") or {}))
    return JSONResponse({"detail": f"{FIELDS.get(name, name)}: {what}."}, status_code=422)


@app.exception_handler(keep.KeepError)
def not_kept(_: Request, exc: keep.KeepError) -> JSONResponse:
    """파일을 읽거나 쓰거나 지우지 못했을 때 까닭을 화면에 보여 준다"""
    LOG.warning("%s", exc)
    return JSONResponse({"detail": str(exc)}, status_code=409)


class FlashStartRequest(BaseModel):
    mode: str = "auto"  # auto | low | staged


class Plan(BaseModel):
    """Flash가 세운 계획. /api/plan이 준 것을 그대로 돌려받는다"""
    caption: str = Field(min_length=1, max_length=2048)
    bpm: Optional[float] = Field(default=None, ge=1, le=300)
    keyscale: str = ""
    timesignature: str = ""
    duration: Optional[float] = Field(default=None, ge=1, le=600)
    language: str = ""
    seed: Optional[int] = None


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
    plans: List[Plan] = Field(default=[], max_length=6)  # 고른 계획. 있으면 계획마다 한 곡씩 만든다


class PlanRequest(GenerateRequest):
    count: int = Field(default=4, ge=1, le=6)


class DescribeRequest(BaseModel):
    text: str = Field(default="", max_length=4096)


class WordRequest(BaseModel):
    ko: str = Field(max_length=200)
    en: Optional[str] = Field(default="", max_length=400)  # 비우면 뜻 없는 말, null이면 지운다


class RetakeRequest(BaseModel):
    track_id: str
    seconds: float = Field(ge=1, le=600)  # 앞에서 남길 길이


class StemsRequest(BaseModel):
    track_id: str


class TrackUpdateRequest(BaseModel):
    title: Optional[str] = None
    favorite: Optional[bool] = None


# ----------------------------- Flash -----------------------------


@app.get("/api/health")
def health() -> Dict[str, Any]:
    return {"ok": True, "service": "AI Music Studio", "engine": "ACE Music V1 Flash"}


@app.get("/api/update")
def update_look() -> Dict[str, Any]:
    """GitHub에 새 버전이 있는지"""
    return update.look()


@app.post("/api/update")
def update_apply() -> Dict[str, Any]:
    """새 버전을 받는다. 다시 켜면 적용된다"""
    with jobs_lock:
        if any(j["status"] in ("queued", "running") for j in jobs.values()):
            raise HTTPException(status_code=409, detail="하고 있는 작업이 끝난 뒤에 받아 주세요.")
    try:
        got = update.apply()
    except update.UpdateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    LOG.info("새 버전을 받음")
    return got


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


def _dir_bytes(path: Path) -> int:
    total = 0
    for f in path.rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
        except OSError:
            pass
    return total


_HEX32 = re.compile(r"[0-9a-f]{32}")


def _flash_orphans() -> Tuple[List[Tuple[Path, int]], int]:
    """library.json(전체+일일 사본)과 진행 중인 작업에서 쓰지 않는 Flash 원본 폴더 목록"""
    versions = flash_setup.SONGS / "versions"
    if not versions.is_dir():
        return [], 0
    used = library.flash_ids()
    with jobs_lock:
        for j in jobs.values():
            if j["status"] in ("queued", "running"):
                for row in j.get("live") or []:
                    if row.get("id"):
                        used.add(str(row["id"]))
    base = versions.resolve()
    items: List[Tuple[Path, int]] = []
    for d in sorted(versions.iterdir()):
        try:
            if (
                d.is_dir()
                and d.resolve().parent == base
                and _HEX32.fullmatch(d.name)
                and (d / "session.json").is_file()
                and d.name not in used
            ):
                items.append((d, _dir_bytes(d)))
        except OSError:
            pass
    return items, sum(size for _, size in items)


@app.get("/api/flash/orphans")
def flash_orphans() -> Dict[str, Any]:
    items, total = _flash_orphans()
    return {"count": len(items), "bytes": total, "mb": round(total / 1_048_576, 1), "blocked": bool(library.notice)}


@app.post("/api/flash/orphans/clean")
def flash_orphans_clean() -> Dict[str, Any]:
    if library.notice:
        raise HTTPException(status_code=409, detail="곡 목록이 복구된 상태라 Flash 보관 파일을 정리하지 않습니다. 목록을 확인한 뒤 다시 시도해 주세요.")

    def _clean() -> Dict[str, Any]:
        with jobs_lock:
            if any(j["status"] in ("queued", "running") and "gpu" in (j.get("uses") or ()) for j in jobs.values()):
                raise HTTPException(status_code=409, detail="곡이나 반주를 만드는 동안에는 정리할 수 없습니다.")
        if flash._fresh().get("busy"):
            raise HTTPException(status_code=409, detail="Flash가 작업 중입니다. 끝난 뒤에 정리해 주세요.")
        items, _ = _flash_orphans()
        deleted = failed = freed = 0
        for d, size in items:
            shutil.rmtree(d, ignore_errors=True)
            if not d.exists():
                deleted += 1
                freed += size
            else:
                failed += 1
        left_items, left_bytes = _flash_orphans()
        LOG.info("Flash 보관함 정리: %d개 삭제 (%.1fMB), 남음 %d개", deleted, freed / 1_048_576, len(left_items))
        return {"deleted": deleted, "failed": failed, "freed_mb": round(freed / 1_048_576, 1), "left": len(left_items), "left_mb": round(left_bytes / 1_048_576, 1)}

    with jobs_lock:
        if any(j["status"] in ("queued", "running") and "gpu" in (j.get("uses") or ()) for j in jobs.values()):
            raise HTTPException(status_code=409, detail="곡이나 반주를 만드는 동안에는 정리할 수 없습니다.")
    return gpu_executor.submit(_clean).result(timeout=60)


# ----------------------------- 곡 만들기 -----------------------------


def _score_facts(audio_path: str) -> Dict[str, float]:
    """곡과 함께 나온 악보의 빠르기와 길이"""
    try:
        s = V.score.read(Path(audio_path).with_suffix(".abc").read_text(encoding="utf-8"))
        return {"bpm": s["bpm"], "seconds": s["length"] / V.score.TPQ * 60 / s["bpm"]}
    except (OSError, ValueError, ZeroDivisionError):
        return {}


def _notes(req: GenerateRequest, bpm: Any, duration: Optional[float], score: Dict[str, float], fit: Dict[str, Any]) -> List[str]:
    """요청과 다르게 나온 점. 만든 뒤 화면에서 알려 준다"""
    out = []
    if score and bpm and abs(score["bpm"] / float(bpm) - 1) > 0.03:
        out.append(f"곡 설정은 BPM {bpm}인데 악보는 {score['bpm']:g}입니다. 들어 보고 빠르기가 다르면 다시 만들어 주세요.")
    if fit.get("bars"):
        out.append(f"Flash가 {fit['was']:.0f}초짜리 악보를 써서, 앞 {fit['bars']}마디와 끝 화음만 남겨 {round(duration or req.duration, 1):g}초로 끝맺었습니다.")
    elif score and req.duration and duration and score["seconds"] > duration * 1.15:
        out.append(f"악보는 약 {score['seconds']:.0f}초인데 길이를 {req.duration:g}초로 정해 중간에 끊겼습니다. "
                   + ("가사가 있는 노래는 줄이지 못합니다. 길이를 비우거나 가사를 줄여 주세요." if req.lyrics.strip() and not req.instrumental else "한 마디도 다 들어가지 않는 길이입니다. 길이나 BPM을 늘려 주세요."))
    return out


def _payload(req: GenerateRequest) -> Dict[str, Any]:
    """Flash에 보낼 설정. 한국어 설명은 영어로 바꾼 글을 sent에 함께 둔다"""
    if not req.caption.strip():
        raise HTTPException(status_code=400, detail="어떤 곡인지 설명을 적어 주세요.")
    if not flash.status()["running"]:
        raise HTTPException(status_code=409, detail="Flash가 꺼져 있습니다. 화면 위의 'Flash 꺼짐'을 눌러 켜 주세요.")
    out, en = dict(req.model_dump(), engine="flash"), words.english(req.caption)
    if en["changed"]:
        out["sent"] = en["text"]
    return out


def _told(plan: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
    """계획을 우리말 꼬리표와 요청에서 빠진 말로 풀어 준다"""
    return dict(plan, **words.compare(payload.get("sent") or payload["caption"], plan.get("caption") or "", payload["instrumental"], plan.get("bpm")))


def _goal(seconds: Optional[float], meta: Dict[str, Any]) -> Dict[str, Any]:
    return {"duration": seconds, "bpm": meta.get("bpm"), "keyscale": meta.get("keyscale")}


@app.post("/api/describe")
def describe_endpoint(req: DescribeRequest) -> Dict[str, Any]:
    """적은 설명이 Flash에 어떤 영어로 가는지"""
    return words.english(req.text)


@app.get("/api/words")
def words_list() -> Dict[str, Any]:
    """처음부터 있는 말과 내 단어장"""
    try:
        own = words.mine()
    except (OSError, ValueError) as exc:
        own = {"words": [], "bad": [str(exc)]}
    return dict(own, base=words.BASE, file=str(words.MINE))


@app.post("/api/words")
def words_put(req: WordRequest) -> Dict[str, str]:
    try:
        return words.put(req.ko, req.en)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/words/open")
def words_open() -> Dict[str, Any]:
    """단어장.txt를 없으면 만들고 기본 편집기로 연다"""
    try:
        path = words.ensure_file()
    except OSError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if hasattr(os, "startfile"):
        os.startfile(str(path))  # type: ignore[attr-defined]
        return {"opened": True, "file": str(path)}
    return {"opened": False, "file": str(path)}


@app.post("/api/plan")
def plan_endpoint(req: PlanRequest) -> Dict[str, Any]:
    """곡을 만들기 전에 계획만 여러 개 받는다"""
    payload = _payload(req)
    job = _create_job("plan", f"계획 {req.count}개 보기", can_cancel=True)

    def _run() -> None:
        try:
            if _cancelled(job["id"]):
                raise Cancelled()
            t = time.time()
            _update_job(job["id"], status="running", progress=0.02, stage="Flash에 계획을 부탁하는 중...")
            got = flash.plans(payload, req.count, lambda p, s: _update_job(job["id"], progress=p, stage=s), lambda: _cancelled(job["id"]))
            plans = sorted((_told(p, payload) for p in got), key=lambda p: (p["voice"], len(p["missing"])))  # 요청에 가까운 것부터
            _update_job(job["id"], status="completed", progress=1.0, stage="계획을 받았습니다", result={"plans": plans, "elapsed": round(time.time() - t, 1)})
        except Exception as exc:
            _update_job(job["id"], status="failed", stage="실패", error=str(exc))

    gpu_executor.submit(_run)
    return {"job_id": job["id"], "status": "queued"}


@app.post("/api/generate")
def generate_endpoint(req: GenerateRequest) -> Dict[str, Any]:
    payload = _payload(req)
    count = len(req.plans) or req.batch_size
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

            def _on_plan(meta: Dict[str, Any]) -> None:   # 엉뚱한 계획이면 소리를 만들기 전에 멈출 수 있게 바로 보여 준다
                _update_job(job["id"], plan=_told({"caption": meta.get("caption"), "bpm": meta.get("bpm")}, payload), goal=_goal(meta.get("duration") or req.duration, meta))

            for song in flash.generate(payload, folder, _on_progress, lambda: _cancelled(job["id"]), _on_plan, _heard(job["id"]), V.score.shorten):  # 한 곡이 끝날 때마다 바로 라이브러리에 넣는다
                meta, score = song["meta"], _score_facts(song["path"])
                duration, bpm = seconds(song["path"]), meta.get("bpm") or req.bpm
                lang = meta.get("language")
                found = _notes(req, bpm, duration, score, song["fit"])
                metas = {
                    "bpm": bpm,
                    "score_bpm": score.get("bpm"),
                    "keyscale": meta.get("keyscale") or req.keyscale,
                    "timesignature": meta.get("timesignature") or req.timesignature,
                    "vocal_language": "unknown" if req.instrumental else lang if lang not in (None, "", "unknown", "zxx") else req.vocal_language,
                    "elapsed": song["elapsed"],
                    "notes": found,
                    "plan": _told({"caption": meta.get("caption"), "bpm": bpm}, payload) if meta.get("caption") else None,
                }
                params = {k: v for k, v in payload.items() if k != "plans"}
                if req.plans:                              # 설정 불러오기로 같은 곡을 다시 만들 수 있게
                    params["plan"] = payload["plans"][len(made)]
                made.append(library.add_track(
                    file_path=song["path"],
                    title=f"{title} #{len(made) + 1}" if count > 1 else title,
                    caption=req.caption,
                    lyrics=req.lyrics,
                    params=params,
                    metas=metas,
                    duration_sec=duration,
                    seed=song["seed"],
                    flash_id=song["id"],
                ))
                notes += [n for n in found if n not in notes]
            elapsed = round(time.time() - t, 1)
            _update_job(job["id"], status="completed", progress=1.0, stage=f"완료 ({elapsed}초)", result={"tracks": made, "elapsed": elapsed, "notes": notes})
        except Exception as exc:
            more = f" 먼저 끝난 {len(made)}곡은 '내 곡'에 있습니다." if made else ""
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
        raise HTTPException(status_code=409, detail="Flash가 꺼져 있습니다. 화면 위의 'Flash 꺼짐'을 눌러 켜 주세요.")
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
            _update_job(job["id"], status="running", progress=0.02, stage="앞부분을 가져오는 중...", goal=_goal(track.get("duration"), track.get("metas") or {}))
            dest = SONGS_DIR / f"gen_{time.strftime('%Y%m%d_%H%M%S')}_{job['id'][:6]}" / "flash_1.flac"
            song = flash.song(dest, lambda p, s: _update_job(job["id"], progress=max(0.02, min(0.98, p)), stage=s), lambda: _cancelled(job["id"]),
                              source=track["flash_id"], keep=req.seconds, heard=_heard(job["id"]))
            elapsed = round(time.time() - t, 1)
            made = library.add_track(
                file_path=song["path"], title=title, caption=track.get("caption") or "", lyrics=track.get("lyrics") or "",
                # 설정 불러오기는 원래 곡의 설정과 시드를 쓴다. 이어 만든 곡은 시드만으로 다시 나오지 않는다
                params=dict(track.get("params") or {}, retake={"from": track["id"], "seconds": req.seconds, "seed": song["seed"]}),
                metas=dict(track.get("metas") or {}, elapsed=elapsed, notes=[]),
                duration_sec=seconds(song["path"]), seed=track.get("seed"), flash_id=song["id"],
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


@app.get("/api/jobs")
def running_jobs() -> Dict[str, Any]:
    """아직 끝나지 않은 작업. 화면을 새로고침하면 이것으로 이어 본다"""
    with jobs_lock:
        return {"jobs": [dict(j) for j in jobs.values() if j["status"] in ("queued", "running")]}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> Dict[str, Any]:
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="작업을 찾을 수 없습니다.")
        return dict(job)


@app.get("/api/jobs/{job_id}/pcm")
def job_pcm(job_id: str, n: int = Query(ge=0), start: int = Query(ge=0), end: int = Query(ge=1)) -> Response:
    """만드는 중인 곡의 소리 조각. 화면이 이어 붙여 재생한다(live.js)"""
    with jobs_lock:
        live = list((jobs.get(job_id) or {}).get("live") or [])
    if n >= len(live) or not start < end <= live[n]["samples"] or end - start > 32 * 48000:
        raise HTTPException(status_code=400, detail="아직 만들어지지 않은 부분입니다.")
    try:
        return Response(flash.pcm(live[n]["id"], start, end), media_type="application/octet-stream", headers={"Cache-Control": "no-store"})
    except FlashError as e:
        raise HTTPException(status_code=409, detail=str(e))


# ----------------------------- 파일과 라이브러리 -----------------------------


@app.post("/api/upload")
def upload_audio(file: UploadFile = File(...)) -> Dict[str, Any]:
    orig_name = Path(file.filename or "audio.wav").name
    ext = Path(orig_name).suffix.lower()
    if ext not in {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac"}:
        raise HTTPException(status_code=400, detail="지원하는 오디오 형식: wav, mp3, flac, ogg, m4a, aac")

    safe_name = f"{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}{ext}"
    dest = UPLOADS_DIR / safe_name
    size = 0
    try:
        with open(dest, "wb") as out:
            while chunk := file.file.read(1 << 20):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(status_code=413, detail="파일이 너무 큽니다(300MB 이하만 올릴 수 있습니다).")
                out.write(chunk)
    except Exception:
        dest.unlink(missing_ok=True)
        raise

    return {"filename": safe_name, "original_name": orig_name}


@app.get("/api/tracks")
def list_tracks(
    search: str = Query(default=""),
    favorite: bool = Query(default=False),
) -> Dict[str, Any]:
    return {"tracks": library.list_tracks(search=search, favorite_only=favorite), "notice": library.notice}


def _refuse_readonly(track_id: str) -> None:
    if (library.get_track(track_id) or {}).get("readonly"):
        raise HTTPException(status_code=403, detail="ACE-Step으로 만든 이전 곡은 읽기 전용입니다.")


@app.patch("/api/tracks/{track_id}")
def update_track(track_id: str, req: TrackUpdateRequest) -> Dict[str, Any]:
    _refuse_readonly(track_id)
    if req.title is not None and not req.title.strip():
        raise HTTPException(status_code=400, detail="제목을 적어 주세요.")
    updated = library.update_track(track_id, title=req.title, favorite=req.favorite)
    if not updated:
        raise HTTPException(status_code=404, detail="트랙을 찾을 수 없습니다.")
    return {"track": updated}


@app.delete("/api/tracks/{track_id}")
def delete_track(track_id: str) -> Dict[str, Any]:
    _refuse_readonly(track_id)
    path = (library.get_track(track_id) or {}).get("file_path")
    parts = stems.folder(Path(path)) if path and Path(path).is_file() else None
    if not library.delete_track(track_id):
        raise HTTPException(status_code=404, detail="트랙을 찾을 수 없습니다.")
    if parts:                                              # 나눈 소리는 곡이 있으면 다시 만들 수 있어 함께 지운다
        shutil.rmtree(parts, ignore_errors=True)
    return {"deleted": True, "id": track_id}


@app.get("/api/audio/{file_path:path}")
def serve_song(file_path: str) -> FileResponse:
    target = _inside(SONGS_DIR, file_path) or _inside(OLD_DIR, file_path)
    if not target:
        raise HTTPException(status_code=404, detail="오디오 파일을 찾을 수 없습니다.")
    return FileResponse(target)


# ----------------------------- 스템 분리 -----------------------------


def _track_file(track_id: str) -> Path:
    path = (library.get_track(track_id) or {}).get("file_path")
    if not path or not Path(path).is_file():
        raise HTTPException(status_code=404, detail="트랙을 찾을 수 없습니다.")
    return Path(path)


def _stem_job(kind: str, label: str, work: Callable[[Callable[[float, str], None], Callable[[], bool]], Any], track: Optional[str] = None) -> Dict[str, Any]:
    job = _create_job(kind, label, can_cancel=True, uses=("stem",), track=track)

    def _run() -> None:
        try:
            if _cancelled(job["id"]):
                raise Cancelled()
            _update_job(job["id"], status="running", progress=0.01, stage="준비하는 중...")
            out = work(lambda p, s: _update_job(job["id"], progress=p, stage=s), lambda: _cancelled(job["id"]))
            _update_job(job["id"], status="completed", progress=1.0, stage="완료", result=out)
        except Cancelled:
            _update_job(job["id"], status="failed", stage="멈춤", error="멈췄습니다.")
        except Exception as exc:
            _update_job(job["id"], status="failed", stage="실패", error=str(exc))

    stem_executor.submit(_run)
    return {"job_id": job["id"], "status": "queued"}


@app.post("/api/stems/install")
def install_stems() -> Dict[str, Any]:
    """분리 프로그램과 모델을 받는다. 화면에서 받을 파일을 알리고 허락받은 뒤에만 부른다"""
    if not stems.status()["can_install"]:
        raise HTTPException(status_code=400, detail="스템 분리는 Windows에서만 됩니다.")
    return _stem_job("tool", "스템 분리 도구 받기", lambda say, stop: stems.install(say, stop) or stems.status())


@app.post("/api/stems")
def separate_stems(req: StemsRequest) -> Dict[str, Any]:
    path = _track_file(req.track_id)
    folder = stems.folder(path)

    def work(say: Callable[[float, str], None], stop: Callable[[], bool]) -> Dict[str, Any]:
        done = stems.separate(path, say, stop)
        if not library.get_track(req.track_id):            # 나누는 동안 곡을 지웠다
            shutil.rmtree(folder, ignore_errors=True)
        return done

    return _stem_job("stems", f"스템 분리: {(library.get_track(req.track_id) or {}).get('title')}", work, req.track_id)


@app.get("/api/stems/status")
def stems_status() -> Dict[str, Any]:
    return stems.status()


@app.get("/api/stems/{track_id}")
def track_stems(track_id: str) -> Dict[str, Any]:
    done = stems.info(_track_file(track_id))
    return dict(stems.status(), stems=(done or {}).get("stems") or [])


@app.get("/api/stems/{track_id}/mix")
def mix_stems(track_id: str, request: Request, on: str, dl: str = "") -> Response:
    """고른 스템만 더한 소리(WAV). 플레이어가 원하는 자리부터 받아 갈 수 있다"""
    try:
        mix = stems.Mix(_track_file(track_id), on.split(","))
    except stems.StemError as e:
        raise HTTPException(status_code=404, detail=str(e))
    head = {"Accept-Ranges": "bytes", "Cache-Control": "no-store"}
    if dl:
        name = quote(re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", dl)[:120], safe="")
        head["Content-Disposition"] = f"attachment; filename*=UTF-8''{name}.wav"
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", request.headers.get("range") or "")
    if m and (m[1] or m[2]):
        a = int(m[1]) if m[1] else max(0, mix.size - int(m[2]))
        b = min(mix.size, int(m[2]) + 1 if m[1] and m[2] else mix.size)
        if a >= b:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{mix.size}"})
        head.update({"Content-Range": f"bytes {a}-{b - 1}/{mix.size}", "Content-Length": str(b - a)})
        return StreamingResponse(mix.stream(a, b), 206, head, "audio/wav")
    head["Content-Length"] = str(mix.size)
    return StreamingResponse(mix.stream(0, mix.size), 200, head, "audio/wav")


# ----------------------------- VOX Factory 보컬 초안 -----------------------------

def _vox_busy(name: str) -> bool:
    with jobs_lock:
        return any(j["status"] in ("queued", "running") and j.get("project") == name for j in jobs.values())


app.include_router(make_router(VOX_DIR, _resolve_audio_ref, _create_job, _update_job, flash.song, gpu_executor, _cancelled, _heard, stem_executor, _vox_busy))


# ----------------------------- 화면 -----------------------------

if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


def _static_version(match: "re.Match[str]") -> str:
    name = match.group(1)
    f = WEB_DIR / name
    try:
        ver = int(f.stat().st_mtime) if f.is_file() else 0
    except OSError:
        ver = 0
    return f"/static/{name}?v={ver}"


@app.get("/", response_class=HTMLResponse)
def serve_index() -> HTMLResponse:
    index_file = WEB_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="Web UI not found.")
    html = re.sub(r"/static/([\w.-]+)\?v=\d+", _static_version, index_file.read_text(encoding="utf-8"))
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


def _end_with_app(web: Any) -> None:
    """앱 창(app/)이 켠 서버는 앱이 쥔 통로(stdin)가 끊기면 끝낸다. 앱이 갑자기 꺼져도 서버와 Flash가 남지 않는다"""
    rope, nul = os.dup(0), os.open(os.devnull, os.O_RDONLY)
    os.dup2(nul, 0)                                        # 서버가 띄우는 프로그램이 이 통로를 물려받으면 켜지다 멈출 수 있다
    os.close(nul)

    def wait() -> None:
        try:
            while os.read(rope, 64):
                pass
        except OSError:
            pass
        LOG.info("앱 창이 닫혀 스튜디오를 끔")
        web.should_exit = True
        time.sleep(4)                                      # 답하던 것이 끝나지 않으면 기다리지 않는다
        os._exit(0)

    threading.Thread(target=wait, daemon=True).start()


if __name__ == "__main__":
    import uvicorn

    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    host = os.environ.get("STUDIO_HOST", "127.0.0.1")
    print(f"\n[AI Music Studio] http://{host}:{PORT}\n")
    LOG.info("스튜디오를 켬 (포트 %d)", PORT)
    watcher, in_app = guard(PORT), os.environ.get("STUDIO_APP") == "1"
    web = uvicorn.Server(uvicorn.Config(app, host=host, port=PORT, log_level="info", log_config=log.server_config(), access_log=not in_app))
    if in_app:
        _end_with_app(web)
    try:
        web.run()
    except KeyboardInterrupt:
        pass
    finally:
        if watcher:
            watcher.stdin.close()  # 만들던 곡이 있어도 기다리지 않고 바로 Flash를 끈다
    if in_app and web.started:
        os._exit(0)                # 하던 작업(곡, 스템)이 끝나기를 기다리지 않는다. 검은 창을 닫을 때와 같다
    if not web.started:
        sys.exit(3)
