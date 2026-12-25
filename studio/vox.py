"""VOX Factory 보컬 초안: 반주와 가사로 .ufdata와 미리듣기를 만든다.

계산은 모두 ../voxdraft/scripts 가 하고, 이 파일은 화면과 이어 준다.
곡마다 vox_projects/<곡 이름>/ 폴더 하나를 쓴다.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

import keep
import stems
import words

SCRIPTS = Path(__file__).resolve().parent.parent / "voxdraft" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import voxdraft as V  # noqa: E402

# voxdraft의 모듈 이름(audio, score 등)이 다른 패키지를 가리지 않게 경로는 다시 뺀다
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != SCRIPTS]

ORIG, OLD, LISTEN, HISTORY, BACK = "가져온 파일", "이전", "listen", "history", "backings"
NO_VOICE = "원곡에서 목소리를 뺀 반주"


class AnalyzeRequest(BaseModel):
    ref: str
    title: str = ""
    name: Optional[str] = None          # 이미 있는 작업을 다시 분석할 때
    bpm: Optional[float] = Field(default=None, ge=40, le=240)
    bpm_hint: Optional[float] = None    # 생성할 때 넣은 BPM. 두 배/절반으로 잘못 들었을 때만 쓴다
    per: int = Field(default=4, ge=2, le=7)
    shift: int = Field(default=0, ge=0, le=6)


class DraftRequest(BaseModel):
    name: str
    lyrics: str
    range: str = "C4-D5"
    seed: int = 0


class PlaceRequest(BaseModel):
    name: str
    lyrics: str
    fresh: bool = False                 # 적힌 위치를 모두 지우고 처음부터


class NotesRequest(BaseModel):
    name: str
    lyrics: Optional[str] = None
    range: Optional[str] = None


class PickRequest(BaseModel):
    name: str
    choice: List[str]


class ReviseRequest(BaseModel):
    name: str
    line: int = Field(ge=1)
    melody: Optional[str] = None
    rhythm: bool = False
    transpose: int = Field(default=0, ge=-24, le=24)
    text: Optional[str] = None
    at: Optional[str] = None
    delete: bool = False
    same: bool = False


class ListenRequest(BaseModel):
    name: str
    line: int = Field(ge=1)
    which: str = ""                     # A, B, C 또는 정한 안("")


class NameRequest(BaseModel):
    name: str


class RenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=100)


class FromScoreRequest(BaseModel):
    ref: str
    title: str = ""
    lyrics: str = ""
    caption: str = ""


class BackingRequest(BaseModel):
    name: str
    caption: str
    seed: Optional[int] = None


class UseBackingRequest(BaseModel):
    name: str
    id: str


class ScoreRequest(BaseModel):
    name: str
    backing: bool = True


# Flash가 스스로 쓰는 계획에는 솔로와 리드 선율이 자주 들어가 노래와 겹친다. 그 자리에 이 글을 넣는다
UNDER_VOCAL = (
    "An instrumental accompaniment arranged to sit under a singer. The chord instruments comp soft sustained chords and gentle broken-chord patterns, "
    "the bass holds the root movement and the rhythm keeps a light steady groove. The middle register stays open for the vocal, "
    "and the texture remains restrained and supportive from the first bar to the last."
)


def make_router(
    root: Path,
    resolve_audio: Callable[[Optional[str]], Optional[str]],
    create_job: Callable[..., Dict[str, Any]],
    update_job: Callable[..., None],
    make_song: Optional[Callable[..., Dict[str, Any]]] = None,
    gpu: Optional[ThreadPoolExecutor] = None,
    cancelled: Callable[[str], bool] = lambda job_id: False,
    heard: Callable[[str], Optional[Callable[..., None]]] = lambda job_id: None,
    cpu: Optional[ThreadPoolExecutor] = None,
    is_busy: Callable[[str], bool] = lambda name: False,
) -> APIRouter:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    api = APIRouter(prefix="/api/vox")
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vox")

    # ---------- 폴더와 파일 ----------
    def patient(fn: Callable[[], Any]) -> None:
        """Windows에서는 재생 중인 파일을 옮기거나 지울 수 없어 잠깐 기다렸다 다시 한다"""
        for i in range(15):
            try:
                fn()
                return
            except FileNotFoundError:
                return
            except PermissionError:
                time.sleep(0.2)
        raise V.A.UserError("재생 중인 파일이라 바꾸지 못했습니다. 재생을 멈추고 다시 눌러 주세요.")

    def folder(name: str, must: bool = True) -> Path:
        p = root / name
        if not name or Path(name).name != name or name.startswith(".") or p.resolve().parent != root.resolve():
            raise HTTPException(status_code=400, detail="작업 이름이 올바르지 않습니다.")
        if must and not p.is_dir():
            raise HTTPException(status_code=404, detail="작업을 찾을 수 없습니다.")
        return p

    def meta(d: Path) -> Dict[str, Any]:
        """작업 정보. 파일이 깨졌으면 사본으로 되돌려 읽는다"""
        m, note = keep.load(d / "project.json", dict) if d.is_dir() else (None, "")
        if note and m is None:
            m = {"warnings": [f"{note} 제목, 가사, 원래 반주 정보를 다시 넣어 주세요. 초안은 그대로 있습니다"]}
            keep.save(d / "project.json", m)
        return m or {}

    def put_meta(d: Path, **kw: Any) -> None:
        with keep.LOCK:
            keep.save(d / "project.json", {**meta(d), **kw, "updated": time.time()})

    def url(d: Path, f: Path) -> str:
        from urllib.parse import quote

        return f"/api/vox/files/{quote(d.name)}/{quote(f.relative_to(d).as_posix())}?v={int(f.stat().st_mtime * 1000)}"

    def has_draft(d: Path) -> bool:
        return any(d.glob("*.draft.json"))

    def shelve(d: Path) -> None:
        """분석이 바뀌면 예전 초안은 마디가 맞지 않으므로 '이전' 폴더로 옮긴다"""
        if not has_draft(d):
            return
        dest = d / OLD / time.strftime("%Y%m%d_%H%M%S")
        dest.mkdir(parents=True, exist_ok=True)
        for f in list(d.iterdir()):
            if f.name not in (OLD, ORIG, LISTEN, ".tmp", "project.json", "project.last.json"):
                patient(lambda f=f: os.replace(f, dest / f.name))

    def remember(d: Path) -> Optional[Path]:
        """되돌리기용으로 지금 초안을 남긴다"""
        f = d / f"{d.name}.draft.json"
        if not f.exists():
            return None
        h = d / HISTORY
        h.mkdir(exist_ok=True)
        old = sorted(h.glob("*.json"))
        new = h / f"{int(old[-1].stem) + 1 if old else 1:05d}.json"
        shutil.copyfile(f, new)
        for x in old[:-39]:
            x.unlink(missing_ok=True)
        return new

    def change(d: Path, fn: Callable[[], str]) -> str:
        """초안을 바꾸는 일. 성공했을 때만 되돌리기에 남는다"""
        kept = remember(d)
        try:
            return fn()
        except Exception:
            if kept:
                kept.unlink(missing_ok=True)
            raise

    def drop_chosen(d: Path) -> None:
        for s in (".draft.json", ".ufdata", ".mid", "_preview.mp3", "_preview.wav", "_edit.mid"):
            f = d / f"{d.name}{s}"
            if f.exists():
                patient(f.unlink)

    def ready(d: Path) -> None:
        """박자를 편 반주(wav)를 지웠거나 옮기면서 빠졌으면 원래 반주로 다시 만든다"""
        fa, src = d / f"{d.name}.analysis.json", (meta(d).get("source") or {}).get("file")
        if fa.exists() and src and (d / ORIG / src).exists():
            a = V._near(str(fa))
            if a.get("wav") and not os.path.isfile(a["wav"]):
                V.straighten(a, [str(d / ORIG / src)])

    def with_score(f: Path, path: Optional[str]) -> None:
        """Flash가 곡과 함께 쓴 악보(.abc)를 반주 사본 옆에 둔다. 전주, 절, 후렴의 자리가 적혀 있어 가사를 놓을 때 쓴다"""
        if not path or not os.path.isfile(path):              # 라이브러리에서 지운 곡
            return
        abc, mine = Path(path).with_suffix(".abc"), f.with_suffix(".abc")
        if abc.is_file() and not mine.exists() and Path(path).stat().st_size == f.stat().st_size:
            shutil.copyfile(abc, mine)

    def old_score(d: Path, src: Dict[str, Any]) -> None:
        """악보를 함께 두기 전에 만든 작업: 라이브러리에 곡이 남아 있으면 이제 가져온다"""
        f = d / ORIG / src["file"]
        if src.get("ref") and f.is_file() and not f.with_suffix(".abc").exists():
            with_score(f, resolve_audio(src["ref"]))
            a = d / f"{d.name}.analysis.json"
            if f.with_suffix(".abc").exists() and a.exists():
                V._save(str(a), {**V._load(str(a)), "divided": 0})   # 구간을 악보대로 다시 나눈다

    # ---------- 화면에 보낼 내용 ----------
    def preview(d: Path, stem: str) -> Optional[str]:
        fs = [f for f in (d / f"{stem}_preview.mp3", d / f"{stem}_preview.wav") if f.exists()]
        return url(d, max(fs, key=lambda f: f.stat().st_mtime)) if fs else None

    def lines(a: Dict[str, Any], S: Dict[str, Any]) -> List[Dict[str, Any]]:
        tb = a["per"] * V.TPQ
        out = []
        for i, l in enumerate(S["lines"], 1):
            b0 = (l["bar"] - 1) * tb
            out.append({
                "n": i, "bar": l["bar"], "beat": l["beat"] + 1, "text": l["text"], "part": l.get("part"), "style": l.get("style"),
                "sec": round(V.bar_sec(a, l["bar"], l["beat"]), 2), "bars": l.get("used") or 1,
                "notes": [[x[0] - b0, x[1] - b0, x[2], x[3]] for x in l["notes"]],
            })
        return out

    def draft(d: Path, stem: str) -> Optional[Dict[str, Any]]:
        if not (d / f"{stem}.draft.json").exists():
            return None
        S, a = V._open(str(d / stem))
        ks = [n[2] for l in S["lines"] for n in l["notes"]]
        mid = d / f"{stem}.mid"
        return {
            "lines": lines(a, S), "count": len(ks), "range": f"{V.note_name(min(ks))}~{V.note_name(max(ks))}" if ks else "",
            "preview": preview(d, stem), "ufdata": url(d, d / f"{stem}.ufdata"), "mid": url(d, mid) if mid.exists() else None,
        }

    def describe(name: str) -> Dict[str, Any]:
        d = folder(name)
        m = meta(d)
        out: Dict[str, Any] = {
            "name": name, "title": m.get("title") or name, "source": m.get("source"), "lyrics": m.get("lyrics", ""),
            "range": m.get("range", "C4-D5"), "seed": m.get("seed", 0), "opts": m.get("opts", {}), "warnings": m.get("warnings", []),
            "caption": m.get("caption", ""), "backings": m.get("backings") or [], "backing": m.get("backing"), "analysis": None, "variants": {}, "chosen": None, "can_undo": any((d / HISTORY).glob("*.json")),
        }
        src = out["source"] or {}
        if src.get("file") and (d / ORIG / src["file"]).exists():
            out["source_url"] = url(d, d / ORIG / src["file"])
        if src.get("song") and (d / ORIG / src["song"]).exists():
            out["guide_url"] = url(d, d / ORIG / src["song"])
        fa = d / f"{name}.analysis.json"
        if not fa.exists():
            return out
        a = V._near(str(fa))
        top = max(s[2] for s in a["sections"])
        out["analysis"] = {
            "bpm": a["bpm"], "bpm_range": a.get("bpm_range"), "per": a["per"], "bars": a["bars"], "grid": a["grid"],
            "key": V.key_label(a, 0, a["bars"]), "unsure": a.get("conf", 1) < 0.2, "alt_shift": a.get("alt_shift", 0),
            "wav": url(d, Path(a["wav"])) if a.get("wav") and os.path.isfile(a["wav"]) else None,
            "orig": V.orig_at(a),           # 원래 반주(또는 Flash 노래) 파일을 그대로 놓을 자리
            "sections": [{"from": s + 1, "to": e, "sec": round(a["grid"][min(s * a["per"], len(a["grid"]) - 1)], 2), "key": V.key_label(a, s, e),
                          "level": "크게" if l > top - 3 else "보통" if l > top - 12 else "작게", "part": V.PART_KO.get(p or "", p)}
                         for (s, e, l), p in zip(a["sections"], a.get("names") or [None] * len(a["sections"]))],
        }
        for k, st in V.M.STYLES.items():
            v = draft(d, f"{name}_{k}")
            if v:
                out["variants"][k] = {"label": st["label"], **v}
        out["chosen"] = draft(d, name)
        return out

    def script(d: Path) -> List[str]:
        return [r["text"] for r in V.L.parse(meta(d).get("lyrics") or "")]

    def sync_lyrics(d: Path, stem: str = "") -> None:
        """줄을 고치거나 자동으로 놓으면 왼쪽 가사에도 위치를 옮겨 적는다. 다음에 안을 새로 만들 때 바뀐 내용이 사라지지 않게.
        위치는 묶음 첫 줄과 앞 줄에 그냥 이어지지 않는 줄에만 적힌다(voxdraft.lyrics_text)"""
        S, a = V._open(str(d / (stem or d.name)))
        put_meta(d, lyrics=V.lyrics_text(a, S["lines"]))

    def follow(d: Path, fn: Callable[[], str]) -> str:
        """초안을 바꾸고, 왼쪽 가사가 초안과 같은 상태였으면 가사도 맞춘다"""
        S = V._load(str(d / f"{d.name}.draft.json")) if (d / f"{d.name}.draft.json").exists() else {"lines": []}
        same = script(d) == [l["text"] for l in S["lines"]]
        text = fn()
        if same:
            sync_lyrics(d)
        return text

    # ---------- 반주 바꾸기 ----------
    def poor(b: Dict[str, Any]) -> List[str]:
        return [f"반주의 화음이 악보와 {b['match']}%만 비슷합니다. 들어 보고 어긋나면 다시 만들어 주세요"] if b.get("match", 100) < 70 else []

    def use_backing(d: Path, bid: str) -> None:
        """고른 반주로 바꾸고 미리듣기를 다시 만든다. 음표는 그대로 둔다"""
        m = meta(d)
        b = next((x for x in m.get("backings") or [] if x["id"] == bid), None)
        if not b or not (d / BACK / f"{bid}.json").exists():
            raise V.A.UserError("반주를 찾을 수 없습니다.")
        fa = d / f"{d.name}.analysis.json"
        a = V._load(str(d / BACK / f"{bid}.json"))
        a.update(stem=str(d / d.name), wav=str(d / f"{d.name}_{a['bpm']}bpm.wav"))
        patient(lambda: V.straighten(a, [str(d / ORIG / b["file"])]))
        V._keep(str(fa), a)
        rest = [w for w in m.get("warnings") or [] if not w.startswith(("반주의 화음이", "반주 설명에서"))]   # 앞에 쓰던 반주의 이야기는 지운다
        put_meta(d, backing=bid, opts=b["opts"], source={**(m.get("source") or {}), "file": b["file"]}, warnings=rest + poor(b))
        for f in sorted(d.glob("*.draft.json")):
            stem = str(f)[: -len(".draft.json")]
            S, _ = V._open(stem)
            notes, _ = V._write(a, S, stem, (d / f"{Path(stem).name}.mid").exists())
            V._listen(a, notes, stem)

    def add_backing(d: Path, f: Path, label: str, abc: str, **info: Any) -> str:
        """악보(abc)대로 만든 반주를 마디에 맞춰 더한다"""
        m, fa = meta(d), d / f"{d.name}.analysis.json"
        a = V._near(str(fa))
        rows = list(m.get("backings") or [])
        (d / BACK).mkdir(exist_ok=True)
        src = (m.get("source") or {}).get("file")
        if not rows and src:
            V._keep(str(d / BACK / "orig.json"), a)
            rows.append({"id": "orig", "label": "원래 반주", "file": src, "opts": m.get("opts") or {}})
        n, same = V.fit_backing(a, str(f), abc)
        bid = f"f{1 + max([int(x['id'][1:]) for x in rows if x['id'] != 'orig'] or [0])}"
        V._keep(str(d / BACK / f"{bid}.json"), n)
        rows.append({"id": bid, "label": label, "file": f.name, "opts": {"bpm": a["bpm"], "per": a["per"], "shift": 0}, "match": round(same * 100), **info})
        put_meta(d, backings=rows)
        return bid

    def add_unvoiced(d: Path, f: Path) -> str:
        """원곡에서 목소리만 뺀 반주를 더한다. 원곡과 시간이 똑같아 마디를 다시 맞추지 않고 원곡의 자리를 그대로 쓴다"""
        m, fa = meta(d), d / f"{d.name}.analysis.json"
        rows, src = list(m.get("backings") or []), m.get("source") or {}
        old = next((x["id"] for x in rows if x["file"] == f.name), None)
        if old:
            return old
        base = d / BACK / ("song.json" if src.get("song") else "orig.json") if rows else fa
        if not base.exists():                              # 원곡의 자리를 적어 두기 전에 만든 작업: 화음을 듣고 다시 맞춘다
            abc = d / ORIG / (src.get("score") or "-")
            return add_backing(d, f, NO_VOICE, abc.read_text(encoding="utf-8-sig", errors="replace") if abc.is_file() else "")
        a = V._near(str(base)) if base == fa else V._load(str(base))
        (d / BACK).mkdir(exist_ok=True)
        opts = next((x["opts"] for x in rows if x["id"] == "orig"), m.get("opts") or {"bpm": a["bpm"], "per": a["per"], "shift": 0})
        if not rows and src.get("file"):
            V._keep(str(d / BACK / "orig.json"), a)
            rows.append({"id": "orig", "label": "원래 반주", "file": src["file"], "opts": opts})
        bid = f"f{1 + max([int(x['id'][1:]) for x in rows if x['id'] != 'orig'] or [0])}"
        V._keep(str(d / BACK / f"{bid}.json"), a)
        put_meta(d, backings=[*rows, {"id": bid, "label": NO_VOICE, "file": f.name, "opts": opts}])
        return bid

    # ---------- 작업 실행 ----------
    def run(kind: str, label: str, stage: str, fn: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
        job = create_job(kind, label, uses=("vox",))

        def _run() -> None:
            update_job(job["id"], status="running", progress=0.3, stage=stage)
            try:
                update_job(job["id"], status="completed", progress=1.0, stage="완료", result=fn())
            except V.A.UserError as e:
                update_job(job["id"], status="failed", stage="실패", error=str(e))
            except HTTPException as e:
                update_job(job["id"], status="failed", stage="실패", error=str(e.detail))
            except Exception as e:  # noqa: BLE001
                update_job(job["id"], status="failed", stage="실패", error=f"예상하지 못한 오류: {e}")

        worker.submit(_run)
        return {"job_id": job["id"]}

    def warned(text: str) -> List[str]:
        """도구의 '주의' 줄에서 명령줄 설명을 화면에 맞는 말로 바꾼다"""
        out = [x[4:].strip() for x in text.split("\n") if x.startswith("주의: ")]
        for a, b in (("--lyrics로 ACE Music에 넣은 가사를 주세요", "왼쪽에 ACE Music에 넣은 가사를 적고 '악보에 가사 붙이기'를 누르세요"),
                     ("--title로 원래 파일 이름을 주거나 revise --text로 넣으세요", "줄마다 '고치기'로 가사를 넣을 수 있습니다"), ("(--track)", "")):
            out = [x.replace(a, b) for x in out]
        return out

    def free_name(title: str, same: Callable[[Path], bool]) -> str:
        base = V._stem(["x"], title)[:60].strip("_.") or "song"
        if re.fullmatch(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", base, re.I):   # Windows가 못 쓰게 하는 이름
            base = f"song_{base}"
        for i in range(1, 1000):
            n = base if i == 1 else f"{base}_{i}"
            if not (root / n).exists() or same(root / n):
                return n
        raise HTTPException(status_code=400, detail="이름을 바꿔 주세요.")

    @api.get("/projects")
    def projects() -> Dict[str, Any]:
        out = []
        for d in root.iterdir():
            if d.is_dir() and not d.name.startswith("."):
                m = meta(d)
                out.append({"name": d.name, "title": m.get("title") or d.name, "updated": m.get("updated") or d.stat().st_mtime,
                            "state": "chosen" if (d / f"{d.name}.draft.json").exists() else "draft" if has_draft(d) else "ready"})
        return {"projects": sorted(out, key=lambda x: -x["updated"])}

    @api.get("/projects/{name}")
    def project(name: str) -> Dict[str, Any]:
        d = folder(name)
        try:
            worker.submit(ready, d).result(timeout=180)
        except V.A.UserError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return describe(name)

    @api.patch("/projects/{name}")
    def rename_project(name: str, req: RenameRequest) -> Dict[str, Any]:
        d = folder(name)
        title = req.title.strip()
        if not title:
            raise HTTPException(status_code=400, detail="제목을 적어 주세요.")
        put_meta(d, title=title)
        return {"name": name, "title": title}

    @api.delete("/projects/{name}")
    def delete_project(name: str) -> Dict[str, Any]:
        d = folder(name)
        if is_busy(name):
            raise HTTPException(status_code=409, detail="이 작업이 진행 중이라 지울 수 없습니다. 끝난 뒤에 다시 눌러 주세요.")
        trash = root / f".trash_{uuid.uuid4().hex[:8]}"
        try:
            patient(lambda: os.replace(d, trash))
        except V.A.UserError as e:
            raise HTTPException(status_code=409, detail=str(e))
        shutil.rmtree(trash, ignore_errors=True)
        return {"deleted": True, "name": name}

    @api.post("/analyze")
    def analyze(req: AnalyzeRequest) -> Dict[str, Any]:
        if req.name:
            d = folder(req.name)
            src = meta(d).get("source") or {}
            path = str(d / ORIG / src["file"]) if src.get("file") else None
            name = req.name
        else:
            path = resolve_audio(req.ref)
            name = free_name(req.title or Path(req.ref).stem, lambda p: (meta(p).get("source") or {}).get("ref") == req.ref)
            if (root / name / f"{name}.analysis.json").exists():      # 전에 하던 작업이면 그대로 연다
                return run("vox", f"작업 열기: {name}", "작업을 여는 중...", lambda: (ready(root / name), describe(name))[1])
        if not path or not os.path.isfile(path):
            raise HTTPException(status_code=400, detail="반주 파일을 찾을 수 없습니다.")

        def work() -> Dict[str, Any]:
            d = folder(name, must=False)
            new = not d.exists()
            o = d / ORIG
            o.mkdir(parents=True, exist_ok=True)
            f = o / Path(path).name
            if not (f.exists() and f.samefile(path)):     # 라이브러리에서 지워도 작업은 남도록 사본을 둔다
                shutil.copy2(path, f)
            with_score(f, path)
            fa = d / f"{name}.analysis.json"
            before = V._load(str(fa)).get("key") if fa.exists() else None
            args = dict(beats_per_bar=req.per, downbeat_shift=req.shift, name=name)
            bpm = req.bpm
            # 새 분석은 임시 폴더에서 해 보고 성공했을 때만 바꾼다
            tmp = d / ".tmp"
            shutil.rmtree(tmp, ignore_errors=True)
            try:
                a, _ = V.analysis(str(f), bpm, out_dir=str(tmp), **args)
                h = req.bpm_hint
                if not bpm and h and any(abs(a["bpm"] / h / r - 1) < 0.06 for r in (2, 0.5)):
                    bpm = h
                    shutil.rmtree(tmp, ignore_errors=True)
                    a, _ = V.analysis(str(f), bpm, out_dir=str(tmp), **args)
                if a["key"] != before:
                    shelve(d)
                    for x in [fa, *d.glob(f"{name}_*bpm.wav")]:
                        patient(x.unlink)
                    for x in list(tmp.iterdir()):
                        patient(lambda x=x: os.replace(x, d / x.name))
            except Exception:
                if new:                                   # 처음부터 실패한 작업은 목록에 남기지 않는다. 전부터 있던 작업은 지우지 않는다
                    shutil.rmtree(d, ignore_errors=True)
                raise
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            warns = []
            if req.bpm_hint and not req.bpm and abs(a["bpm"] / req.bpm_hint - 1) > 0.06:
                warns.append(f"생성할 때 넣은 {req.bpm_hint:g} BPM과 다르게 {a['bpm']} BPM으로 들립니다")
            kw: Dict[str, Any] = {} if a["key"] == before else {"backings": [], "backing": None}
            kw.update({"opts": {"bpm": bpm, "per": req.per, "shift": req.shift}, "warnings": warns})
            if not req.name:
                kw.update(title=req.title or name, source={"ref": req.ref, "file": f.name})
            put_meta(d, **kw)
            return describe(name)

        return run("vox", f"반주 분석: {req.title or name}", "반주에서 박자와 화음을 찾는 중...", work)

    @api.post("/save")
    def save(req: NotesRequest) -> Dict[str, Any]:
        d = folder(req.name)
        put_meta(d, **{k: v for k, v in (("lyrics", req.lyrics), ("range", req.range)) if v is not None})
        return {"ok": True}

    @api.post("/place")
    def place(req: PlaceRequest) -> Dict[str, Any]:
        """초안을 만들기 전에 가사의 빈 위치를 곡의 구간에 맞춰 채워 보여 준다. 적힌 위치는 그대로 둔다(fresh면 처음부터)"""
        d = folder(req.name)
        src = meta(d).get("source") or {}
        if not src.get("file"):
            raise HTTPException(status_code=400, detail="반주가 있는 작업에서만 위치를 자동으로 놓을 수 있습니다.")

        def work() -> Dict[str, Any]:
            o = meta(d).get("opts") or {}
            filled = req.fresh or V.needs_place(req.lyrics)
            text, warns = req.lyrics, []
            if filled:
                old_score(d, src)
                text, warns = V.tool_place(str(d / ORIG / src["file"]), req.lyrics, bpm=o.get("bpm"), beats_per_bar=o.get("per", 4),
                                           downbeat_shift=o.get("shift", 0), out_dir=str(d), name=req.name, fresh=req.fresh)
            put_meta(d, lyrics=text)                    # 놓을 것이 없어도 화면의 가사를 저장해 둔다
            return dict(describe(req.name), filled=filled, placed=warns)

        return run("vox", f"가사 위치: {req.name}", "곡의 구간에 맞춰 가사를 놓는 중...", work)

    @api.post("/draft")
    def make_draft(req: DraftRequest) -> Dict[str, Any]:
        d = folder(req.name)
        src = meta(d).get("source") or {}
        if src.get("score") and (d / ORIG / src["score"]).exists():
            def fit() -> Dict[str, Any]:
                text = change(d, lambda: V.tool_import(str(d / ORIG / src["score"]), name=req.name, out_dir=str(d), lyrics=req.lyrics))
                put_meta(d, lyrics=req.lyrics, warnings=warned(text))
                if meta(d).get("backing"):
                    use_backing(d, meta(d)["backing"])
                return describe(req.name)

            return run("vox", f"가사 붙이기: {req.name}", "악보의 음표에 가사를 붙이는 중...", fit)
        if not src.get("file"):
            raise HTTPException(status_code=400, detail="반주 없이 불러온 작업이라 새 안은 만들 수 없습니다. 줄마다 고쳐 주세요.")

        def work() -> Dict[str, Any]:
            o = meta(d).get("opts") or {}
            # 성공한 뒤에만 예전 안을 바꾸도록, 먼저 가사와 음역을 확인한다
            if not V.L.parse(req.lyrics):
                raise V.A.UserError("가사가 비어 있습니다.")
            V._range(req.range)
            put_meta(d, lyrics=req.lyrics, range=req.range, seed=req.seed)
            old_score(d, src)
            text = V.tool_draft(str(d / ORIG / src["file"]), req.lyrics, range=req.range, variants=3, seed=req.seed, bpm=o.get("bpm"),
                                beats_per_bar=o.get("per", 4), downbeat_shift=o.get("shift", 0), out_dir=str(d), name=req.name)
            remember(d)
            drop_chosen(d)
            if V.needs_place(req.lyrics):
                sync_lyrics(d, f"{req.name}_A")         # 자동으로 놓은 위치를 가사에 적어 두어 고칠 수 있게
            put_meta(d, warnings=warned(text))
            return describe(req.name)

        return run("vox", f"세 가지 안: {req.name}", "가사를 박자에 얹고 멜로디 세 가지를 만드는 중...", work)

    @api.post("/pick")
    def pick(req: PickRequest) -> Dict[str, Any]:
        d = folder(req.name)

        def work() -> Dict[str, Any]:
            text = change(d, lambda: V.tool_pick(str(d / req.name), ",".join(req.choice)))
            put_meta(d, warnings=warned(text))
            return describe(req.name)

        return run("vox", f"안 정하기: {req.name}", "고른 줄을 합치는 중...", work)

    @api.post("/revise")
    def revise(req: ReviseRequest) -> Dict[str, Any]:
        d = folder(req.name)
        e: Dict[str, Any] = {"line": req.line}
        if req.melody in ("again", "higher", "lower"):
            e["melody"] = req.melody
        for k in ("rhythm", "transpose", "delete"):
            if getattr(req, k):
                e[k] = getattr(req, k)
        for k in ("text", "at"):
            if getattr(req, k) and getattr(req, k).strip():
                e[k] = getattr(req, k).strip()
        if len(e) == 1:
            raise HTTPException(status_code=400, detail="무엇을 바꿀지 골라 주세요.")

        def work() -> Dict[str, Any]:
            do = lambda: change(d, lambda: V.tool_revise(str(d / req.name), e, same=req.same))  # noqa: E731
            text = follow(d, do) if {"text", "at", "delete"} & set(e) else do()
            put_meta(d, warnings=warned(text))
            return describe(req.name)

        return run("vox", f"{req.line}번 줄 수정", f"{req.line}번 줄을 고치는 중...", work)

    @api.post("/undo")
    def undo(req: NameRequest) -> Dict[str, Any]:
        d = folder(req.name)

        def work() -> Dict[str, Any]:
            old = sorted((d / HISTORY).glob("*.json"))
            if not old:
                raise V.A.UserError("되돌릴 내용이 없습니다.")
            stem = str(d / req.name)

            def back() -> str:
                shutil.copyfile(old[-1], stem + ".draft.json")
                return ""

            if (d / f"{req.name}.draft.json").exists():
                follow(d, back)
            else:
                back()
                sync_lyrics(d)
            S, a = V._open(stem)
            notes, over = V._write(a, S, stem)
            V._listen(a, notes, stem)
            old[-1].unlink()
            put_meta(d, warnings=[w[4:] for w in V._warn(a, S, [], over)])
            return describe(req.name)

        return run("vox", "되돌리기", "바로 전 상태로 되돌리는 중...", work)

    @api.post("/listen")
    def listen(req: ListenRequest) -> Dict[str, Any]:
        """한 줄만 앞뒤 한 마디를 붙여 들려준다"""
        d = folder(req.name)
        stem = d / (f"{req.name}_{req.which}" if req.which else req.name)
        if req.which not in ("", *V.M.STYLES) or not Path(f"{stem}.draft.json").exists():
            raise HTTPException(status_code=404, detail="초안을 찾을 수 없습니다.")

        def work() -> str:
            S, a = V._open(str(stem))
            if req.line > len(S["lines"]) or not S["lines"][req.line - 1]["notes"]:
                raise V.A.UserError("이 줄에는 음표가 없습니다.")
            l = S["lines"][req.line - 1]
            h = hashlib.sha1(json.dumps([V.V.REV, a["bpm"], a.get("key"), l["notes"]]).encode()).hexdigest()[:12]
            q = d / LISTEN
            q.mkdir(exist_ok=True)
            hit = [f for f in q.glob(f"{h}.*")]
            if not hit:
                for f in sorted(q.iterdir(), key=lambda f: f.stat().st_mtime)[:-60]:
                    try:
                        f.unlink()
                    except OSError:
                        pass
                p, _, _ = V.V.render(sorted(l["notes"]), a["bpm"], a["per"], a["wav"], str(q / h), first=l["bar"], last=l["bar"] + (l.get("used") or 1) - 1)
                hit = [Path(p)]
            return url(d, hit[0])

        try:
            return {"url": worker.submit(work).result(timeout=120)}
        except V.A.UserError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @api.post("/import")
    async def import_file(file: UploadFile = File(...), name: str = Form(default="")) -> Dict[str, Any]:
        """VOX Factory에서 추출한 .mid/.ufdata, ACE Music 악보 .abc"""
        title = Path((file.filename or "").replace("\\", "/")).name
        ext = Path(title).suffix.lower()
        if ext not in (".mid", ".midi", ".ufdata", ".abc"):
            raise HTTPException(status_code=400, detail="mid, midi, ufdata, abc 파일만 불러올 수 있습니다.")
        if name and ext == ".abc":
            raise HTTPException(status_code=400, detail="악보는 새 작업으로만 불러올 수 있습니다.")
        data = await file.read()
        if len(data) > 20_000_000:
            raise HTTPException(status_code=400, detail="파일이 너무 큽니다.")
        target = name or free_name(Path(title).stem, lambda p: False)
        d = folder(target, must=bool(name))
        if name and not (d / f"{name}.draft.json").exists():
            raise HTTPException(status_code=400, detail="먼저 안을 정한 뒤에 불러와 주세요.")

        def work() -> Dict[str, Any]:
            o = d / ORIG
            o.mkdir(parents=True, exist_ok=True)
            f = o / f"{time.strftime('%Y%m%d_%H%M%S')}{ext}"
            f.write_bytes(data)
            try:
                if name:
                    text = change(d, lambda: V.tool_import(str(f), to=str(d / name), title=title))
                else:
                    text = V.tool_import(str(f), title=title, name=target, out_dir=str(d))
                    put_meta(d, title=Path(title).stem, source={"score": f.name} if ext == ".abc" else None)
            except Exception:
                if not name:
                    shutil.rmtree(d, ignore_errors=True)
                raise
            put_meta(d, warnings=[text.split("\n")[0], *warned(text)] if name else warned(text))
            return describe(target)

        return run("vox", f"불러오기: {title}", "파일을 읽는 중...", work)

    @api.post("/from-score")
    def from_score(req: FromScoreRequest) -> Dict[str, Any]:
        """Flash가 악보와 함께 만든 노래를 초안으로 바꾼다"""
        path = resolve_audio(req.ref)
        abc = Path(path).with_suffix(".abc") if path else None
        if not abc or not abc.is_file():
            raise HTTPException(status_code=400, detail="이 곡에는 악보가 없습니다.")
        name = free_name(req.title or abc.stem, lambda p: (meta(p).get("source") or {}).get("ref") == req.ref)
        if (root / name / f"{name}.analysis.json").exists():
            return run("vox", f"작업 열기: {name}", "작업을 여는 중...", lambda: (ready(root / name), describe(name))[1])

        def work() -> Dict[str, Any]:
            d = folder(name, must=False)
            new = not d.exists()
            (d / ORIG).mkdir(parents=True, exist_ok=True)
            f, g = d / ORIG / f"{name}.abc", d / ORIG / f"{name}_노래{Path(path).suffix}"
            try:
                shutil.copy2(abc, f)
                shutil.copy2(path, g)
                text = V.tool_import(str(f), name=name, out_dir=str(d), lyrics=req.lyrics if V.L.parse(req.lyrics) else None, song=str(g))
                (d / BACK).mkdir(exist_ok=True)
                V._keep(str(d / BACK / "song.json"), V._near(str(d / f"{name}.analysis.json")))   # 반주를 바꾼 뒤에도 노래의 마디 자리를 알 수 있게
            except Exception:
                if new:
                    shutil.rmtree(d, ignore_errors=True)
                raise
            put_meta(d, title=req.title or name, lyrics=req.lyrics, caption=req.caption, source={"ref": req.ref, "score": f.name, "song": g.name}, warnings=warned(text))
            return describe(name)

        return run("vox", f"악보로 시작: {req.title or name}", "Flash 악보를 초안으로 바꾸는 중...", work)

    @api.post("/backing")
    def make_backing(req: BackingRequest) -> Dict[str, Any]:
        """초안의 화음과 마디를 따르는 반주를 Flash로 만든다"""
        d = folder(req.name)
        if not make_song or not gpu:
            raise HTTPException(status_code=400, detail="Flash를 쓸 수 없습니다.")
        if not (d / f"{req.name}.draft.json").exists():
            raise HTTPException(status_code=400, detail="먼저 안을 정해 주세요.")
        cap = req.caption.strip().rstrip(",.")
        if not cap:
            raise HTTPException(status_code=400, detail="어떤 반주인지 설명을 적어 주세요.")
        en = words.english(cap)                             # 한국어 설명은 Flash가 엉뚱하게 읽는다
        lost = [f"반주 설명에서 영어로 바꾸지 못해 뺀 말: {', '.join(en['unknown'])}. 영어로 적으면 들어갑니다"] if en["changed"] and en["unknown"] else []
        job = create_job("vox", f"반주 만들기: {req.name}", can_cancel=True, uses=("gpu", "vox"), project=req.name)

        def write() -> tuple:
            src = (meta(d).get("source") or {}).get("score")
            text = V.tool_score(str(d / req.name), True)
            sec = int(re.search(r"(\d+)초", text)[1])  # type: ignore[index]
            abc = (d / f"{req.name}_반주용.abc").read_text(encoding="utf-8")
            if src and (d / ORIG / src).exists():           # Flash가 쓴 악보면 악기 성부도 살린다
                t = (d / ORIG / src).read_text(encoding="utf-8-sig", errors="replace")
                if V.score.read(t)["chords"] and re.search(r"^V:\s*Ins", t, re.M):
                    abc = V.score.mute(t)
                    bpm = V._load(str(d / f"{req.name}.analysis.json")).get("bpm")
                    if bpm:                                  # 악보에 적힌 BPM 대신 초안(실제 노래)의 BPM
                        abc = re.sub(r"^Q:.*$", f"Q:1/4={bpm}", abc, count=1, flags=re.M)
            return abc, sec

        def _run() -> None:
            try:
                update_job(job["id"], status="running", progress=0.02, stage="반주용 악보를 쓰는 중...")
                abc, sec = worker.submit(write).result(timeout=120)
                f = d / ORIG / f"flash_{time.strftime('%Y%m%d_%H%M%S')}.flac"
                r = make_song(f, lambda p, s: update_job(job["id"], progress=p * 0.92, stage=s), lambda: cancelled(job["id"]), caption=f"{en['text']}, instrumental, no vocals",
                              plan_caption=f"{words.korean(en['text'], en['text'][:1500], lead=False)}. {UNDER_VOCAL}", plan_caption_prompt=True,
                              score=abc, duration=sec, heard=heard(job["id"]), seed=req.seed if req.seed is not None and req.seed >= 0 else None)
                f = Path(r["path"])                         # 형식이 바뀌어 저장될 수 있다
                f.with_suffix(".abc").unlink(missing_ok=True)
                update_job(job["id"], progress=0.94, stage="마디를 맞추는 중...")

                def finish() -> Dict[str, Any]:
                    n = sum(x["id"] != "orig" for x in meta(d).get("backings") or []) + 1
                    bid = add_backing(d, f, f"Flash 반주 {n}", abc, caption=cap, seed=r.get("seed"))
                    use_backing(d, bid)
                    put_meta(d, caption=cap, warnings=lost + poor(next(x for x in meta(d)["backings"] if x["id"] == bid)))
                    return describe(req.name)

                update_job(job["id"], status="completed", progress=1.0, stage="완료", result=worker.submit(finish).result(timeout=600))
            except Exception as e:  # noqa: BLE001
                update_job(job["id"], status="failed", stage="실패", error=str(e) or "알 수 없는 오류")

        gpu.submit(_run)
        return {"job_id": job["id"]}

    @api.post("/backing/unvoiced")
    def unvoiced_backing(req: NameRequest) -> Dict[str, Any]:
        """이 작업의 원곡에서 목소리만 빼서 반주로 쓴다. CPU로 하며 Flash는 쓰지 않는다"""
        d = folder(req.name)
        m = meta(d)
        src = m.get("source") or {}
        orig = src.get("song") or next((x["file"] for x in m.get("backings") or [] if x["id"] == "orig"), src.get("file"))
        path = d / ORIG / (orig or "-")
        if not cpu or not path.is_file() or not (d / f"{req.name}.analysis.json").exists():
            raise HTTPException(status_code=400, detail="이 작업에는 목소리를 뺄 원곡이 없습니다.")
        job = create_job("vox", f"목소리 빼기: {req.name}", can_cancel=True, uses=("stem", "vox"), project=req.name)

        def _run() -> None:
            try:
                if cancelled(job["id"]):
                    raise stems.Cancelled()
                update_job(job["id"], status="running", progress=0.01, stage="준비하는 중...")
                got = stems.separate(path, lambda p, s: update_job(job["id"], progress=p * 0.9, stage=s), lambda: cancelled(job["id"]))
                update_job(job["id"], progress=0.92, stage="반주를 바꾸는 중...")

                def finish() -> Dict[str, Any]:
                    f = d / ORIG / f"{Path(orig).stem}_목소리뺌.flac"  # type: ignore[arg-type]
                    if not f.exists():
                        stems.Mix(path, [s["name"] for s in got["stems"] if s["name"] != "vocals"]).save(f)
                    use_backing(d, add_unvoiced(d, f))
                    return describe(req.name)

                update_job(job["id"], status="completed", progress=1.0, stage="완료", result=worker.submit(finish).result(timeout=600))
            except Exception as e:  # noqa: BLE001
                update_job(job["id"], status="failed", stage="실패", error="멈췄습니다." if isinstance(e, stems.Cancelled) else str(e) or "알 수 없는 오류")

        cpu.submit(_run)
        return {"job_id": job["id"]}

    @api.post("/backing/use")
    def choose_backing(req: UseBackingRequest) -> Dict[str, Any]:
        d = folder(req.name)
        return run("vox", "반주 바꾸기", "반주를 바꾸고 미리듣기를 다시 만드는 중...", lambda: (use_backing(d, req.id), describe(req.name))[1])

    @api.post("/score")
    def score(req: ScoreRequest) -> Dict[str, Any]:
        """ACE Music V1 Flash에 줄 ABC 악보"""
        d = folder(req.name)
        try:
            text = worker.submit(V.tool_score, str(d / req.name), req.backing).result(timeout=60)
        except V.A.UserError as e:
            raise HTTPException(status_code=400, detail=str(e))
        fs = [d / f"{req.name}_반주용.abc"] if req.backing else [d / f"{req.name}.abc", d / f"{req.name}_ace_lyrics.txt"]
        return {"text": text, "files": [{"name": f.name, "url": url(d, f)} for f in fs if f.exists()]}

    @api.post("/open")
    def open_folder(req: NameRequest) -> Dict[str, Any]:
        d = folder(req.name)
        if hasattr(os, "startfile"):
            os.startfile(str(d))  # type: ignore[attr-defined]
            return {"opened": True, "folder": str(d)}
        return {"opened": False, "folder": str(d)}

    @api.get("/files/{name}/{path:path}")
    def files(name: str, path: str, dl: bool = False) -> FileResponse:
        d = folder(name).resolve()
        f = (d / path).resolve()
        if d not in f.parents or not f.is_file() or f.suffix.lower() == ".json":
            raise HTTPException(status_code=404, detail="파일을 찾을 수 없습니다.")
        return FileResponse(f, filename=f.name, content_disposition_type="attachment" if dl else "inline")

    return api
