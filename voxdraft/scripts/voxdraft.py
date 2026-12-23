#!/usr/bin/env python3
"""voxdraft: 반주 + 가사 -> VOX Factory용 .ufdata 초안과 미리듣기
  voxdraft.py analyze 반주.wav
  voxdraft.py place 반주.wav --lyrics 가사.txt [--fresh]   위치가 없는 묶음을 곡 구간에 맞춰 채운 가사
  voxdraft.py draft 반주.wav --lyrics 가사.txt --variants 3
  voxdraft.py pick 곡 B            (또는 줄마다 A,B,A,C)
  voxdraft.py revise 곡 --line 3 --melody higher
  voxdraft.py import 추출한파일.mid [--to 곡]
  voxdraft.py import 악보.abc --lyrics 가사.txt        ACE Music 악보 -> VOX Factory
  voxdraft.py score 곡 [--backing]                    VOX Factory 초안 -> ACE Music 악보
"""
import argparse, hashlib, json, os, re, sys, tempfile, time
import numpy as np
from scipy.io import wavfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audio as A
import compose as M
import lyrics as L
import midi
import preview as V
import score

VERSION = "0.6.0"
TPQ = M.TPQ
DIVIDED = 2         # 구간을 나누고 악보를 읽는 방법의 판. 예전 방법으로 만든 분석은 다음에 쓸 때 구간과 악보의 화음만 다시 정한다
SAME = .68          # 악보의 화음과 소리가 이보다 덜 맞으면 다른 곡의 악보로 본다(Flash 8곡: 제 악보 0.74 이상, 서로 바꾼 악보 0.63 이하)
MIN_NOTE = .2       # 초. 한 음절의 가장 짧은 길이. 이보다 짧으면 자음만 들리고 다음 글자로 넘어간다
BREATH = .22        # 초. 바로 이어지는 줄 사이에 남기는 숨


# ---------- 공통 ----------
def _paths(b):
    b = [b] if isinstance(b, str) else list(b or [])
    if not b:
        raise A.UserError("반주 파일 경로가 필요합니다.")
    return [os.path.abspath(os.path.expanduser(p)) for p in b]


def _stem(paths, name):
    s = name or re.sub(r"_\d+bpm$", "", os.path.splitext(os.path.basename(paths[0]))[0])
    return re.sub(r"[^0-9A-Za-z가-힣._-]+", "_", s).strip("_.") or "song"


def _out(ps, out_dir):
    if out_dir:
        return os.path.abspath(os.path.expanduser(out_dir))
    for base in (os.path.dirname(ps[0]), os.getcwd(), tempfile.gettempdir()):      # 쓸 수 있는 첫 폴더
        if os.access(base, os.W_OK):
            return os.path.join(base, "voxdraft_out")


def _project(p):
    """'곡', '곡_B', '.ufdata', '.draft.json' 어느 것을 줘도 찾는다"""
    p = re.sub(r"(\.draft\.json|\.ufdata)$", "", os.path.abspath(os.path.expanduser(p)))
    return p


def _save(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        f.flush()
        os.fsync(f.fileno())                                      # 갑자기 꺼져도 빈 파일이 남지 않게
    for i in range(10):                                           # Windows: 다른 프로그램이 열고 있으면 잠깐 기다린다
        try:
            return os.replace(tmp, path)
        except PermissionError:
            time.sleep(.2)
    raise A.UserError(f"파일을 쓸 수 없습니다. 다른 프로그램에서 열려 있으면 닫아 주세요: {os.path.basename(path)}")


PATHS = ("wav", "stem", "analysis")


def _keep(path, obj):
    """폴더를 옮겨도 열리게 파일 이름만 적는다"""
    _save(path, {k: re.split(r"[\\/]", v)[-1] if k in PATHS and v else v for k, v in obj.items()})


def _near(path):
    """_keep으로 적은 파일을 읽고, 같은 폴더를 기준으로 경로를 되살린다"""
    d = _load(path)
    for k in PATHS:
        if d.get(k):
            q = os.path.join(os.path.dirname(os.path.abspath(path)), re.split(r"[\\/]", d[k])[-1])
            d[k] = q if k == "stem" or os.path.isfile(q) or not os.path.isfile(d[k]) else d[k]
    return d


def _open(stem):
    S = _near(stem + ".draft.json")
    return S, _near(S["analysis"])


def _load(path):
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        raise A.UserError(f"읽을 수 없는 파일입니다: {path}")


def note_name(k):
    return A.NAMES[k % 12] + str(k // 12 - 1)


def _range(r):
    try:
        lo, hi = (M.note_num(x) for x in re.split(r"\s*[-~]\s*(?=[A-Ga-g])", r.strip()))
    except ValueError:
        raise A.UserError(f"음역은 'C4-D5'처럼 적어 주세요: {r}")
    if not (36 <= lo and hi <= 96 and hi - lo >= 9):
        raise A.UserError("음역은 C2~C7 안에서 9반음 이상 넓어야 합니다.")
    return lo, hi


# ---------- 1. 분석 ----------
def _key(ps, bpm, per, shift):
    """같은 파일과 설정이면 다시 분석하지 않는다. 폴더를 옮겨도 같은 값"""
    q = [[os.path.basename(p), os.path.getsize(p), int(os.path.getmtime(p))] for p in ps]
    return hashlib.sha1(json.dumps(["6", q, float(bpm) if bpm else None, int(per), int(shift)]).encode()).hexdigest()[:12]


def fit_backing(d, path, abc=None):
    """악보대로 만든 반주를 초안의 마디에 맞춘 새 분석. d는 바꾸지 않는다. abc: 반주를 만든 악보 글. 반환: 분석, 화음 일치율"""
    x = A.load_mix(_paths(path))
    grid, same, rng = A.follow(x, d["bpm"], d["per"], d["bars"], d["harmony"], _beats(score.read(abc)["ins"]) if abc else ())
    grid, steady = _steady(grid, d["bpm"])
    n = dict(d, key=_key(_paths(path), d["bpm"], d["per"], 0), wav=f"{d['stem']}_{d['bpm']}bpm.wav", grid=[round(float(v), 4) for v in grid], bpm_range=rng,
             conf=1, alt_shift=0, alt_bpm=[], steady=steady)
    mono, level = np.abs(x).mean(1), []
    for i in range(d["bars"]):
        a, b = (int(max(0, grid[j * d["per"]]) * A.SR) for j in (i, i + 1))
        level.append(round(float(20 * np.log10(np.sqrt((mono[a:b] ** 2).mean()) + 1e-5)), 1) if b > a and a < len(mono) else -100.)
    n["level"] = level
    return n, same


def _beats(notes):
    return [(a / TPQ, b / TPQ, k) for a, b, k in notes]


def _harmony_of(q, bars):
    """악보에 적힌 화음을 반 마디마다의 화음으로"""
    half = q["bar"] / 2
    return [_chord_in(q, (i + .25) * half) or score.harmony(score._key_name(_key_in(q, i * half)), _key_in(q, i * half)) | {"heard": True} for i in range(bars * 2)]


def _key_in(q, tick):
    return next((k for p, k in reversed(q["keys"]) if p <= tick), q["keys"][0][1] if q["keys"] else 0)


def _chord_in(q, tick):
    """악보의 tick 자리에 적힌 화음. 아직 적힌 것이 없으면 None"""
    c = next((c for p, c in reversed(q["chords"]) if p <= tick and score.chord(c)), None)
    return c and dict(score.harmony(c, _key_in(q, tick)), heard=True)


def _from_abc(path, x, grid, per, bars):
    """Flash가 곡과 함께 쓴 악보(같은 이름의 .abc)에서 읽은 것: 구간 {마디(0부터): 이름}, 반 마디마다의 화음(모르는 곳은 None).
    악보가 없거나 다른 곡의 것이면 빈 것"""
    abc = os.path.splitext(path)[0] + ".abc"
    if not os.path.isfile(abc):
        return {}, []
    try:
        with open(abc, encoding="utf-8-sig", errors="replace") as f:
            q = score.read(f.read(2_000_000))
        notes = q["vocal"] + q["ins"]
        if not notes or q["bar"] % TPQ:
            return {}, []
        n = max(q["length"], max(b for _, b, *_ in notes)) // q["bar"] + 1
        real = A.tempo_near(x, q["bpm"])
        g, same, _ = A.follow(x, real if abs(real / q["bpm"] - 1) < .05 else q["bpm"], q["bar"] // TPQ, n, _harmony_of(q, n), _beats(sorted(notes)))
    except (score.ScoreError, ValueError, IndexError, A.UserError):
        return {}, []
    if q["chords"] and same < SAME:
        return {}, []
    grid, out, off, H = np.asarray(grid, float), {}, 0, []
    if q["chords"]:
        ed = A.along(grid, np.arange(bars * 2 + 1) * per / 2)
        at = np.interp(ed, g, np.arange(len(g)), left=np.nan, right=np.nan) * TPQ
        H = [None if np.isnan(a + b) or a > q["length"] else _chord_in(q, a + (b - a) / 4) for a, b in zip(at, at[1:])]
    for i, (p, name) in enumerate(q["sections"]):
        sec = float(A.along(np.asarray(g, float), p / TPQ))
        at = (sec - grid[0]) / (grid[1] - grid[0]) if sec < grid[0] else float(np.interp(sec, grid, np.arange(len(grid))))
        at /= per
        if i == 0 and at < 1:                                     # 곡의 처음. 소리가 악보 1마디 중간에서 시작하기도 한다
            at = 0
        off += abs(at - round(at)) > .3
        if round(at) < bars - 1:
            out[max(0, round(at))] = L.section(name) or name
    return out if off * 4 <= len(q["sections"]) and len(out) > 1 else {}, H


def _chords(H, written, C, B, t, grid, per):
    """소리로 짐작한 화음 H에서 악보에 적힌 자리를 악보대로 바꾼다. 연주가 악보와 뚜렷이 다른 반 마디는 들리는 화음을 쓴다"""
    n = min(len(H), len(written))
    if not n:
        return H
    far = A.strays(C, B, t, A.along(grid, np.arange(n + 1) * per / 2), [h["tones"] + h["more"] if h else [] for h in written[:n]])
    out = list(H)
    for i, (h, w) in enumerate(zip(H, written)):
        if w and i in far:
            r, third, _ = far[i]
            w = score.harmony((A.FLAT if w["key"] in (1, 3, 5, 8, 10) else A.SHARP)[r] + ("m" if (third - r) % 12 == 3 else ""), w["key"])
        if w:
            out[i] = dict(w, heard=h["heard"])
    return out


def _divide(level, look, marks):
    """구간과, 악보에서 알게 된 구간 이름"""
    secs = A.sections(level, *look, fixed=marks)
    names = [marks[max(k for k in marks if k <= a)] if marks and a >= min(marks) else None for a, _, _ in secs]
    return dict(sections=secs, names=names, divided=DIVIDED)


def analysis(backing, bpm=None, beats_per_bar=4, downbeat_shift=0, out_dir=None, name=None):
    ps = _paths(backing)
    for p in ps:
        if not os.path.isfile(p):
            raise A.UserError(f"파일이 없습니다: {p}")
    out = _out(ps, out_dir)
    key = _key(ps, bpm, beats_per_bar, downbeat_shift)
    st = os.path.join(out, _stem(ps, name))
    fa = st + ".analysis.json"
    if os.path.isfile(fa):
        d = _near(fa)
        if d.get("key") == key and os.path.isfile(d["wav"]):
            if d.get("divided") != DIVIDED:
                d.update(_redivide(d, ps))
                _keep(fa, d)
            return d, fa
    x = A.load_mix(ps)
    R, C, B, t = A.analyze(x, bpm, int(beats_per_bar), int(downbeat_shift))
    R["grid"], steady = _steady(R["grid"], R["bpm"])
    os.makedirs(out, exist_ok=True)
    wav = f"{st}_{R['bpm']}bpm.wav"
    straighten(dict(R, wav=wav, steady=steady), x=x)
    marks, written = _from_abc(ps[0], x, R["grid"], R["per"], R["bars"])
    d = dict(key=key, wav=wav, bpm=R["bpm"], bpm_range=R["bpm_range"], alt_bpm=R["alt_bpm"], per=R["per"], bars=R["bars"],
             conf=R["downbeat_conf"], alt_shift=(R["alt_shift"] + int(downbeat_shift)) % R["per"],
             grid=[round(float(v), 4) for v in R["grid"]], harmony=_chords(R["harmony"], written, C, B, t, R["grid"], R["per"]), level=[round(float(v), 1) for v in R["level"]],
             stem=st, steady=steady, **_divide(R["level"], R["look"], marks))
    _keep(fa, d)
    return d, fa


def _redivide(d, ps):
    """박자는 두고 구간을 다시 나눈다. 악보가 있으면 화음도 악보대로 바꾼다"""
    x, g = A.load_mix(ps), np.asarray(d["grid"], float)
    mono = A.resample_poly(x.mean(1), 1, A.SR // A.LR).astype(np.float32)
    C, B, t = A.chroma(mono)
    marks, written = _from_abc(ps[0], x, g, d["per"], d["bars"])
    return dict(_divide(d["level"], A.look(mono, C, t, g, d["per"], d["bars"]), marks), harmony=_chords(d["harmony"], written, C, B, t, g, d["per"]))


def _steady(grid, bpm):
    """박이 정수 BPM의 곧은 줄에 놓이면(기계로 만든 곡) 곧은 격자로 바꾼다. 반환: 격자, 곧은지"""
    g = np.asarray(grid, float)
    i, p = np.arange(len(g)), 60 / bpm
    r = g - i * p
    r -= np.median(r)
    if np.sqrt((r ** 2).mean()) < .02 and np.percentile(np.abs(r), 95) < .035:
        return np.median(g - i * p) + i * p, True
    return g, False


def straighten(d, paths=None, x=None):
    """박자를 일정하게 편 반주를 d['wav']에 쓴다. 빠르기가 처음부터 일정한 곡은 늘이거나 줄이지 않고
    1마디 첫 박이 0초가 되도록 앞만 비우거나 자른다(원래 소리 그대로, 끝도 자르지 않음)"""
    x = A.load_mix(_paths(paths)) if x is None else x
    g = np.asarray(d["grid"], float)
    if d.get("steady"):
        a = int(round(g[0] * A.SR))                              # 1마디 첫 박의 원곡 위치. 음수면 앞에 빈 소리를 넣는다
        src = x[max(0, a):]
        y = np.zeros((max(int(d["bars"] * d["per"] * 60 / d["bpm"] * A.SR), len(src) + max(0, -a)), 2), np.float32)
        y[max(0, -a):max(0, -a) + len(src)] = src
    else:
        y = A.warp(x, g, d["bpm"], d["bars"] * d["per"])
    pk = float(np.abs(y).max())
    tmp = d["wav"] + ".tmp"
    wavfile.write(tmp, A.SR, (y * min(1, .95 / (pk + 1e-9)) * 32767).astype(np.int16))
    for i in range(15):                                           # Windows: 재생 중이면 잠깐 기다린다
        try:
            return os.replace(tmp, d["wav"])
        except PermissionError:
            time.sleep(.2)
    os.remove(tmp)
    raise A.UserError(f"반주 파일을 바꿀 수 없습니다. 재생을 멈추고 다시 해 주세요: {os.path.basename(d['wav'])}")


def orig_at(d):
    """원래 반주 파일의 0초가 놓이는 마디와 박. 빠르기가 일정할 때만(아니면 원래 파일로는 어긋남).
    박자를 편 반주가 없는 Flash 노래는 조금 흔들려도 가장 가까운 자리와 어긋나는 정도(drift, 초)를 알려 준다"""
    g, more = d.get("grid"), {}
    if not g or d.get("steady") is None or (not d["steady"] and d.get("wav")):
        return None
    if not d["steady"]:
        i = np.arange(len(g)) * 60 / d["bpm"]
        a = float(np.median(np.asarray(g) - i))
        more["drift"] = round(float(np.percentile(np.abs(g - i - a), 95)), 2)
        if more["drift"] > .25:
            return None
        g = a + i
    i = float(np.interp(0, g, np.arange(len(g)))) if g[0] <= 0 else -g[0] * d["bpm"] / 60
    if i < 0:                                                    # 원래 파일이 1마디보다 앞에서 시작: 앞을 잘랐다
        return dict(bar=1, beat=1, cut=round(-i * 60 / d["bpm"], 2), **more)
    return dict(bar=int(i // d["per"]) + 1, beat=round(i % d["per"] + 1, 2), sec=round(i * 60 / d["bpm"], 2), **more)


def bar_sec(d, bar, beat=0):
    return ((bar - 1) * d["per"] + beat) * 60 / d["bpm"]


def key_label(d, a, b):
    ks = [h["key"] for h in d["harmony"][2 * a:2 * b]]
    k = max(set(ks), key=ks.count)
    return f"{A.NAMES[k]}/{A.NAMES[(k + 9) % 12]}m"


def tool_analyze(backing, bpm=None, beats_per_bar=4, downbeat_shift=0, out_dir=None, name=None):
    d, fa = analysis(backing, bpm, beats_per_bar, downbeat_shift, out_dir, name)
    lo, hi = d["bpm_range"]
    o = [f"{d['bpm']} BPM {d['per']}/4, {d['bars']}마디" + (f" (원곡 {lo:.0f}~{hi:.0f} BPM을 일정하게 폄)" if hi - lo > 3 else "")]
    lv = [s[2] for s in d["sections"]]
    top = max(lv)
    for a, b, l in d["sections"]:
        ch = []
        for h in d["harmony"][2 * a:2 * min(b, a + 4)]:
            if not ch or ch[-1] != h["chord"]:
                ch.append(h["chord"])
        o.append(f"{a + 1}-{b}마디 {bar_sec(d, a + 1):.0f}s {key_label(d, a, b)} {'크게' if l > top - 3 else '보통' if l > top - 12 else '작게'} {' '.join(ch)}")
    if d["conf"] < .2:
        o.append(f"주의: 첫 박이 확실하지 않음. 마디가 어긋나 들리면 downbeat_shift={d['alt_shift']}")
    if d["alt_bpm"]:
        o.append(f"BPM이 두 배/절반으로 느껴지면 bpm={'/'.join(map(str, d['alt_bpm']))}")
    o.append(f"반주: {d['wav']}")
    return "\n".join(o)


# ---------- 2. 초안 ----------
def _chord_at(d, bar, div):
    per = d["per"]

    def f(s):
        i = int((bar - 1) * 2 + s / (per * div / 2))
        return d["harmony"][min(max(i, 0), len(d["harmony"]) - 1)]
    return f


def _slots(d, div, sec):
    """sec 초를 칸(한 박을 div로 나눔) 수로 올림"""
    return max(1, int(np.ceil(sec * d["bpm"] / 60 * div - 1e-6)))


def _need(d, syl, auto=False, tight=False):
    """음절들이 들릴 만한 길이(MIN_NOTE 이상)로 들어가는 가장 짧은 마디 수: 1, 2, 4, 8.
    auto면 마디가 짧은(빠른) 곡에서 한 줄을 2마디 이상으로 잡는다. tight면 끝을 끌거나 숨 쉬는 자리를 빼고 잰다"""
    per = d["per"]
    mb = max(.5, _slots(d, 4, MIN_NOTE) / 4)                      # 한 음절의 가장 짧은 박
    beats = sum(mb * (1 + 2 * int(s[3])) for s in syl) + (not tight)   # 마지막 음을 조금 끌고 숨 쉬는 자리
    least = 2 if auto and per * 60 / d["bpm"] < 2.6 else 1
    return next((s for s in (1, 2, 4, 8) if s >= least and beats <= s * per), 8)


def _span(d, ln, syl):
    """이 줄이 차지하려는 마디 수: [9/4]처럼 적었으면 그 값"""
    return ln.get("span") or _need(d, syl)


def _room(d, ln):
    """줄이 시작하는 마디의 첫 박부터 다음 줄(없으면 곡 끝)까지의 박 수"""
    e = ln.get("nxt")
    return (d["bars"] * d["per"] if e is None else e) - (ln["bar"] - 1) * d["per"]


def build_line(d, ln, S, prev, close):
    """한 줄을 만든다. ln 을 고쳐 쓰고 주의할 점을 돌려준다.
    줄은 다음 줄이 시작하기 전까지 쓸 수 있고, 한 음절은 MIN_NOTE 초보다 짧게 만들지 않는다."""
    per = d["per"]
    if ln.get("raw"):                                             # 불러온 줄: 글자를 그대로 쓴다
        cs = [n[3] for n in ln["notes"]]
        syl, warn = [(c, i == 0, i == len(cs) - 1, 0) for i, c in enumerate(cs)], []
    else:
        syl, warn = L.syllables(ln["text"])
    n = len(syl)
    ln["notes"], ln["n"] = [], n
    if not n:
        return warn
    rv, mv = ln.get("rv", 0), ln.get("mv", 0)
    st = M.STYLES[ln.get("style", "A")]
    pat = "".join("1" if a else "0" for _, a, _, _ in syl)
    # 해 볼 순서: 알맞은 길이 -> 다음 줄 직전까지 -> 앞 줄이 일찍 끝났으면 1~2박 앞당겨 시작 -> 숨 쉬는 자리를 줄이기 -> 마지막으로 16분음표 허용
    home = ln.get("at") or [ln["bar"], ln["beat"]]                # 앞당기기 전 자리. 다시 만들 때도 여기서부터
    a0 = (home[0] - 1) * per + home[1]                            # 곡 첫 박부터 센 시작 박
    stop = (ln["bar"] - 1) * per + _room(d, ln)
    i = S["lines"].index(ln)
    free = (max((q[1] for q in S["lines"][i - 1]["notes"]), default=0) / TPQ + BREATH * d["bpm"] / 60) if i else 0
    tries = []
    for k in (0, 1, 2):
        a = a0 - k
        if a < free or a < 0:
            break
        b, bt = a // per + 1, a % per
        lim = stop - (b - 1) * per
        want = (per * ln["span"] if ln.get("span") else bt + _need(d, syl) * per) if not k else lim
        tries += [(b, bt, lim, e, div, _slots(d, div, MIN_NOTE), None) for e in dict.fromkeys([min(lim, want), lim]) for div in (2, 4)]
    end = stop - (home[0] - 1) * per
    tries += [(*home, end, end, 4, _slots(d, 4, MIN_NOTE), 1), (*home, end, end, 4, 1, None)]
    rh = None
    for b, bt, lim, e, div, short, gap in tries:
        if e <= bt:
            continue
        br = (gap or _slots(d, div, BREATH)) if lim - e < .5 and ln.get("nxt") is not None else 0
        rh = M.rhythm(syl, per, div, e * div, bt * div, M.rng_for(S["seed"], "r", pat, e - bt, rv), .9 if rv else .12, st["beat"], short, br)
        if rh:
            break
    if not rh:
        return warn + [f"{n}음절이 다음 줄 전까지 안 들어감. 줄을 나누거나 다음 줄을 뒤로 미루세요"]
    if (b - 1) * per + bt < a0:
        warn.append(f"가사가 많아 {a0 - (b - 1) * per - bt}박 앞당겨 {b}마디{f' {bt + 1}박' if bt else ''}에서 시작합니다")
        ln["at"] = list(home)
    else:
        ln.pop("at", None)
    ln["bar"], ln["beat"] = b, bt
    if any(q - p < _slots(d, div, MIN_NOTE) for p, q in rh):
        warn.append("가사가 많아 아주 짧은 음이 들어갔습니다. 발음이 묻힐 수 있으니 줄을 나누거나 다음 줄을 뒤로 미루세요")
    u = TPQ // div
    ln["used"] = (rh[-1][1] * u - 1) // (per * TPQ) + 1
    lo, hi = S["lo"], S["hi"]
    i = S["lines"].index(ln)
    lev = d["level"][ln["bar"] - 1:ln["bar"] - 1 + ln["used"]]
    loud = 1.5 if lev and np.mean(lev) > np.median(d["level"]) + 2 else 0
    shape = ([0, -1, 1.5, 0][i % 4] + loud + st["center"] + 3 * ln.get("up", 0), st["arch"])
    ks = M.melody([(s, e - s) for s, e in rh], _chord_at(d, ln["bar"], div), lo, hi, shape,
                  M.rng_for(S["seed"], "m", ln["text"], ln["bar"] if mv else 0, mv), .9 if mv else .15, prev, close, per, div, st)
    b0 = (ln["bar"] - 1) * per * TPQ
    ln["notes"] = [[b0 + s * u, b0 + e * u, _shift(d, k, b0 + s * u, ln.get("tr", 0)), y[0]] for (s, e), k, y in zip(rh, ks, syl)]
    return warn


def _shift(d, k, tick, tr):
    """tr 반음 옮기되, 옥타브가 아니면 그 자리 음계 안의 음으로 맞춘다"""
    k += tr
    if tr % 12:
        sc = d["harmony"][min(int(tick * 2 // (d["per"] * TPQ)), len(d["harmony"]) - 1)]["scale"]
        for s in (0, -1, 1) if tr < 0 else (0, 1, -1):
            if (k + s) % 12 in sc:
                return k + s
    return k


def _sig(d, ln):
    return json.dumps([ln["text"], ln["beat"], ln.get("span")], ensure_ascii=False)


def _ends_before(d, ln, notes, off):
    """앞 줄의 음표를 off 틱 옮겨 이 줄에 쓰면 다음 줄 전에 끝나는지"""
    return bool(notes) and max(b for _, b, _, _ in notes) + off <= ((ln["bar"] - 1) * d["per"] + _room(d, ln)) * TPQ


def _fits(d, notes, off):
    """앞에서 만든 멜로디를 off 틱 뒤에 다시 써도 되는지: 음계 안이고 센박의 절반 이상이 화음과 맞으면 된다"""
    half, ok, strong = d["per"] * TPQ / 2, 0, 0
    for a, _, k, _ in notes:
        h = d["harmony"][min(int((a + off) // half), len(d["harmony"]) - 1)]
        if k % 12 not in h["scale"]:
            return False
        if a % half == 0:
            strong += 1
            ok += k % 12 in h["tones"]
    return ok * 2 >= strong


def _blocks(rows):
    """줄 묶음. 빈 줄, 제목, 위치가 적힌 줄에서 나뉜다. 나뉜 곳이 하나도 없이 9줄 이상이면 4줄씩"""
    out = []
    for i, r in enumerate(rows):
        if not out or r.get("brk") or r.get("part") or r["bar"] is not None or r["sec"] is not None:
            out.append([])
        out[-1].append(i)
    if len(out) == 1 and len(out[0]) > 8 and rows[0]["bar"] is None and rows[0]["sec"] is None:
        return [out[0][j:j + 4] for j in range(0, len(out[0]), 4)]
    return out


def _flow(d, rows, b, c, beat, span):
    """묶음 b의 줄을 c마디(0부터 셈) beat박에서 시작해 차례로 놓는다. 다음 줄은 앞 줄이 알맞게 끝난 뒤 첫 마디에서.
    반환: 다음 묶음이 올 수 있는 첫 마디(0부터 셈)"""
    per = d["per"]
    q = c * per + beat
    for i in b:
        rows[i]["bar"], rows[i]["beat"] = q // per + 1, q % per
        q = (q // per + span[i]) * per if rows[i]["span"] else -(-(q + span[i] * per) // per) * per
    return q // per


# 악보에 구간 이름이 있을 때 그 구간에서 묶음을 시작하는 것이 얼마나 어색한지. 없는 이름은 .6
FIT = {"verse": {"verse": 0, "pre-chorus": .3, "bridge": .5, "interlude": .6, "chorus": .7, "outro": 1.2, "intro": 2},
       "pre-chorus": {"pre-chorus": 0, "verse": .2, "bridge": .5, "interlude": .6, "chorus": .7, "outro": 1.2, "intro": 2},
       "chorus": {"chorus": 0, "post-chorus": .2, "interlude": .7, "bridge": .8, "verse": 1, "pre-chorus": 1, "outro": 1.2, "intro": 2},
       "bridge": {"bridge": 0, "interlude": .2, "verse": .4, "pre-chorus": .4, "chorus": .7, "outro": 1, "intro": 2},
       "outro": {"outro": 0, "interlude": .5, "chorus": .5, "verse": .6, "bridge": .6, "intro": 2}}


END, FIRST, SOON, NEAR = .12, .25, .02, .7


def _auto(d, rows):
    """위치가 적힌 줄은 그대로 두고, 위치가 없는 묶음을 곡의 구간에 맞춰 놓는다. 묶음 안에서 위치가 없는 줄은 앞 줄에 이어진다.
    묶음(절, 후렴)은 구간이 시작하는 곳이나 4마디 단위에서 시작하고, 후렴(제목이 후렴이거나 같은 줄이 다른 곳에도 있는 묶음)은
    큰 구간에, 나머지는 보통 구간에 둔다. 전주에서는 시작하지 않는다. 한 줄은 음절 수에 맞춰 1·2·4마디."""
    per, bars = d["per"], d["bars"]
    syl = [L.syllables(r["text"])[0] for r in rows]
    blocks = _blocks(rows)
    # 줄마다 차지할 마디 수: 넉넉하게 잡은 것과, 구간에 맞추려고 빠듯하게 잡은 것
    wide = [r["span"] or _need(d, s, True) for r, s in zip(rows, syl)]
    spans = [wide, [max(2, _need(d, s, True, True)) if n > 2 and not r["span"] else n for n, r, s in zip(wide, rows, syl)]]
    fixed = {k: (rows[b[0]]["bar"] - 1, rows[b[0]]["beat"]) for k, b in enumerate(blocks) if rows[b[0]]["bar"] is not None}
    secs = [(int(a), int(b), float(l)) for a, b, l in d["sections"] if b > a] or [(0, bars, -20.)]
    names = d.get("names") or []
    names = names if len(names) == len(secs) else [None] * len(secs)
    starts = {a for a, _, _ in secs}
    top = max(l for *_, l in secs)
    mid = float(np.median([l for a, b, l in secs for _ in range(a, b)]))   # 마디 수로 잰 보통 크기
    room = max(1.5, top - mid)
    # 전주: 앞에서부터 악보에 전주라고 적혔거나, 보통보다 작거나, 아주 짧은 구간. 노래는 그 뒤에 시작한다
    j = 0
    while j < len(secs) - 1 and (names[j] == "intro" or (names[j] is None and (secs[j][2] < mid - 1 or (j == 0 and secs[0][1] < 4)))):
        j += 1
    intro = secs[j][0] if secs[j][0] <= bars / 2 else 0
    voice = max(intro, next((s[0] for s, n in zip(secs, names) if n in ("verse", "pre-chorus", "chorus")), 0))   # 악보에 노래가 시작한다고 적힌 곳
    count = {}
    for r in rows:
        count[r["text"].strip()] = count.get(r["text"].strip(), 0) + 1

    def chorus(b):
        p = rows[b[0]].get("part")
        return p in ("chorus", "post-chorus") if p else 2 * sum(count[rows[i]["text"].strip()] > 1 for i in b) >= len(b)

    kinds = ["chorus" if chorus(b) else rows[b[0]].get("part") or "verse" for b in blocks]

    def whole(n):
        return -(-n // 4) * 4

    def cost(k, c, tight):
        """묶음 k를 c마디에서 시작하면 얼마나 어색한지"""
        n = max(i for i, s in enumerate(secs) if s[0] <= c)
        a, b, lv = secs[n]
        x = 0 if c == a else .2 if (c - a) % 8 == 0 else .35 if (c - a) % 4 == 0 else .9
        if not names[n]:
            if c > a and c == b - whole(size[tight][k]):          # 전주나 간주가 절과 비슷해 한 구간으로 묶인 곡: 절은 구간 끝에 맞게 끝난다
                x = END
            x += FIRST if c == quiet else 0
        x += .25 * tight + (2 if c < intro else 0)
        low = min(1., max(0., top - lv - NEAR) / room)            # 0이면 가장 큰 구간
        if names[n]:
            x += FIT.get(kinds[k], FIT["verse"]).get(names[n], .6) + (.3 * low if kinds[k] == "chorus" and names[n] != "chorus" else 0)
        elif n == len(secs) - 1 and n and lv < mid - 1:           # 끝에서 잦아드는 구간
            x += 1
        else:
            x += low if kinds[k] == "chorus" else .35 * (1 - low)
        q = c
        for i in blocks[k]:                                       # 한 줄이 구간 경계에 걸치면 어색하다
            x += .4 * any(q < s < q + spans[tight][i] for s in starts)
            q += spans[tight][i]
        for i, (s, _, l1) in enumerate(secs[1:], 1):              # 묶음이 다음 구간까지 넘어가는 것
            if c < s < q:
                x += (.1 + .4 * min(1., max(0., abs(l1 - secs[i - 1][2]) - NEAR) / room)) * (.5 if names[i] and names[i] == names[i - 1] else 1)
        return x

    def joined(k):                                               # 빈 줄이나 제목 없이 위치만 적힌 줄: 앞 묶음에 바로 이어져야 한다
        r = rows[blocks[k][0]]
        return k > 0 and not (r.get("brk") or r.get("part"))

    size = [[_flow(d, rows, b, *fixed[k], sp) - fixed[k][0] if k in fixed else sum(sp[i] for i in b) for k, b in enumerate(blocks)] for sp in spans]
    quiet = secs[1][0] if len(secs) > 1 and secs[0][2] < top - 25 else 0   # 소리가 시작하는 마디. 전주 없이 바로 부르는 곡은 드물다
    even = {c for a, b, _ in secs for c in range(a, b, 2)}
    F = [{} for _ in blocks]                                      # (시작 마디, 빠듯한지) -> (어색함의 합, 앞 묶음의 자리)
    for k in range(len(blocks)):
        mine = k in fixed
        for c in ([fixed[k][0]] if mine else sorted(even | {b - whole(s[k]) for _, b, _ in secs for s in size if b >= whole(s[k])})):
            for t in (0, 1) if not mine and size[1][k] < size[0][k] else (0,):
                if not mine and c + size[t][k] > bars:
                    continue
                here = 0 if mine else cost(k, c, t)
                if k == 0:
                    F[0][c, t] = (here + (0 if mine else SOON * max(0, c - voice) + 2 * SOON * max(0, c - voice - 8)), None)   # 전주가 끝나면 곧 부른다
                    continue
                best = None
                for p, (pc, _) in F[k - 1].items():
                    g = c - p[0] - size[p[1]][k - 1]
                    if g < 0 and not (mine and k - 1 in fixed):  # 직접 적은 위치끼리는 겹쳐도 그대로 둔다
                        continue
                    g = max(g, 0)
                    v = pc + (.5 * g if mine and joined(k) else .04 * g + (.3 if g == 0 and c not in starts else 0))
                    if best is None or v < best[0]:
                        best = (v, p)
                if best:
                    F[k][c, t] = (best[0] + here, best[1])
    warn = []
    if F[-1]:
        c, pos = min(F[-1], key=lambda c: F[-1][c][0]), [0] * len(blocks)
        for k in range(len(blocks) - 1, -1, -1):
            pos[k], t, c = c[0], c[1], F[k][c][1]
            if k not in fixed:
                _flow(d, rows, blocks[k], pos[k], 0, spans[t])
    else:                                                        # 자리가 모자람: 줄을 짧게 잡고 앞 묶음에 이어 붙인다
        span = [r["span"] or _need(d, s) for r, s in zip(rows, syl)]
        need = sum(span)
        if not fixed and need > bars:
            raise A.UserError(f"가사가 곡보다 깁니다. {need}마디가 필요한데 곡은 {bars}마디입니다. 줄을 줄이거나 위치를 직접 적어 주세요.")
        pos, c = [], intro if intro + need <= bars else 0
        for k, b in enumerate(blocks):
            c, bt = fixed.get(k, (c, 0))
            pos.append(c)
            c = _flow(d, rows, b, c, bt, span)
        warn.append("위치가 없는 묶음을 둘 자리가 모자라 앞 묶음에 이어 붙였습니다" if fixed else "가사가 길어 줄 사이를 띄우지 못하고 이어 붙였습니다")
    for k, b in enumerate(blocks[1:], 1):                        # 직접 옮긴 묶음이 다음 묶음을 덮는 경우
        p, r = rows[blocks[k - 1][-1]], rows[b[0]]
        if (r["bar"], r["beat"]) <= (p["bar"], p["beat"]):
            warn.append(f"{b[0] + 1}번 줄이 {b[0]}번 줄과 같은 자리이거나 더 앞입니다({r['bar']}마디). 위치를 확인해 주세요")
    free = [k for k in range(len(blocks)) if k not in fixed]
    for k in free:
        b = blocks[k]
        if k:
            rows[b[0]]["brk"] = True                             # 가사에 다시 적을 때 묶음 사이를 비운다
        if chorus(b) and not rows[b[0]].get("part"):
            rows[b[0]]["part"] = "chorus"
    if not free:
        return warn
    head = ", ".join(f"{blocks[k][0] + 1}번 줄 {pos[k] + 1}마디{'(후렴)' if chorus(blocks[k]) else ''}" for k in free)
    return [f"{'위치가 없는 묶음을' if fixed else '가사에 위치가 없어'} 곡의 구간에 맞춰 놓았습니다: {head}"] + warn


def _place(d, rows, S=None, first=1):
    """줄마다 시작 마디를 정한다. 적힌 위치는 그대로 두고, 위치가 없는 묶음은 곡의 구간에 맞춰 놓는다."""
    per = d["per"]
    for i, r in enumerate(rows, first):
        if r["sec"] is not None:
            q = round(float(np.interp(r["sec"], d["grid"], np.arange(len(d["grid"])))))
            r["bar"], r["beat"] = q // per + 1, q % per
        elif r["bar"] is not None:
            r["beat"] = (r["beat"] or 1) - 1
        if r["bar"] is not None and (not 1 <= r["bar"] <= d["bars"] or r["beat"] >= per):
            raise A.UserError(f"{i}번 줄 위치가 곡을 벗어납니다({r['bar']}마디). 곡은 {d['bars']}마디입니다.")
    warn = _auto(d, rows) if rows else []
    for i, r in enumerate(rows, first):
        if not 1 <= r["bar"] <= d["bars"]:
            raise A.UserError(f"{i}번 줄이 곡 끝을 넘어갑니다({r['bar']}마디). 곡은 {d['bars']}마디입니다. 줄을 줄이거나 앞 줄을 당겨 주세요.")
    return warn


PART_KO = {"verse": "절", "pre-chorus": "후렴 앞", "chorus": "후렴", "post-chorus": "후렴 뒤", "bridge": "브리지", "interlude": "간주", "outro": "끝", "intro": "전주"}


def lyrics_text(d, rows):
    """줄 목록 -> 가사 글. 묶음 첫 줄과, 앞 줄에 그냥 이어지지 않는 줄에만 위치를 적는다.
    그래서 묶음 첫 줄의 위치만 고치면 묶음이 통째로 옮겨지고, 위치를 지운 묶음은 다음에 다시 자동으로 놓인다."""
    per, out, nxt = d["per"], [], None
    for r in rows:
        bar, beat = r.get("at") or (r["bar"], r["beat"])          # at: 가사가 많아 앞당기기 전의 자리
        if r.get("part"):
            out += ([""] if out else []) + [f"# {PART_KO.get(r['part'], r['part'])}"]
        elif r.get("brk") and out:
            out.append("")
        q = (bar - 1) * per + beat
        if r.get("part") or r.get("brk") or nxt is None or q != nxt or r.get("span"):
            at = f"{bar}.{beat + 1}" if beat else str(bar)
            out.append(f"[{at}/{r['span']}] {r['text']}" if r.get("span") else f"[{at}] {r['text']}")
        else:
            out.append(r["text"])
        nxt = (q // per + r["span"]) * per if r.get("span") else -(-(q + _need(d, L.syllables(r["text"])[0], True) * per) // per) * per
    return "\n".join(out)


def needs_place(lyrics):
    """위치가 없어 자동으로 놓을 묶음이 있는가"""
    rows = L.parse(_text(lyrics))
    return any(rows[b[0]]["bar"] is None and rows[b[0]]["sec"] is None for b in _blocks(rows))


def tool_place(backing, lyrics, bpm=None, beats_per_bar=4, downbeat_shift=0, out_dir=None, name=None, fresh=False):
    """가사의 빈 위치를 곡의 구간에 맞춰 채운다. fresh면 적힌 위치를 모두 지우고 처음부터. 반환: 가사 글, 놓은 결과"""
    rows = L.parse(_text(lyrics))
    if not rows:
        raise A.UserError("가사가 비어 있습니다.")
    if fresh:
        for r in rows:
            r.update(bar=None, beat=None, sec=None)
    d, _ = analysis(backing, bpm, beats_per_bar, downbeat_shift, out_dir, name)
    warns = _place(d, rows)
    return lyrics_text(d, rows), warns


def _gaps(S, per):
    """줄을 시간 순으로 놓고, 다음 줄까지의 마디 수(gap)와 다음 줄이 시작하는 박(nxt, 곡 첫 박이 0)을 적는다"""
    S["lines"].sort(key=lambda x: (x["bar"], x["beat"]))
    ls = S["lines"]
    for a, b in zip(ls, ls[1:]):
        a["gap"] = max(1, b["bar"] - a["bar"] + (1 if b["beat"] >= 2 and b["bar"] == a["bar"] else 0))
        a["nxt"] = (b["bar"] - 1) * per + b["beat"]
    if ls:
        ls[-1]["gap"] = ls[-1]["nxt"] = None


def _write(d, S, stem, mid=True):
    """.ufdata, .mid, .draft.json 저장. 반환: 음표, 겹쳐서 자른 개수"""
    notes = sorted(list(n) for ln in S["lines"] for n in ln["notes"])
    over = 0
    for a, b in zip(notes, notes[1:]):
        if a[1] > b[0]:
            over += 1
            a[1] = b[0]
    notes = [n for n in notes if n[1] > n[0]]
    if not notes:
        raise A.UserError("만들어진 음표가 없습니다. 가사 줄이 너무 길거나 위치가 겹치는지 확인하세요.")
    p = dict(name=os.path.basename(stem), tracks=[dict(name="vocal", pitch=None, notes=[dict(key=k, tickOn=a, tickOff=b, lyric=t, phoneme=None) for a, b, k, t in notes])],
             timeSignatures=[dict(measurePosition=0, numerator=d["per"], denominator=4)], tempos=[dict(tickPosition=0, bpm=d["bpm"])], measurePrefix=0)
    _save(stem + ".ufdata", dict(formatVersion=1, project=p))
    _keep(stem + ".draft.json", S)
    if mid:
        midi.write(stem + ".mid", notes, d["bpm"], d["per"], os.path.basename(stem))
    return notes, over


def _span_txt(notes):
    ks = [n[2] for n in notes]
    return f"{note_name(min(ks))}~{note_name(max(ks))}"


def _where(d, S):
    return " ".join(f"{i}:{l['bar']}마디({bar_sec(d, l['bar'], l['beat']):.1f}s)" for i, l in enumerate(S["lines"], 1))


def _warn(d, S, warns, over):
    quiet = [i for i, l in enumerate(S["lines"], 1) if l["notes"] and not any(h["heard"] for h in d["harmony"][2 * (l["bar"] - 1):2 * (l["bar"] - 1 + l.get("used", 1))])]
    if quiet:
        warns.append(f"{', '.join(map(str, quiet[:8]))}번 줄은 반주에 화음 악기가 거의 안 들려 화음을 짐작했습니다")
    if over:
        warns.append(f"겹친 음표 {over}개를 잘랐습니다(줄 간격 확인)")
    return ["주의: " + w for w in dict.fromkeys(warns)]


def _listen(d, notes, stem, tag="_preview", **kw):
    p, dur, _ = V.render(notes, d["bpm"], d["per"], d["wav"], stem + tag, **kw)
    return p, dur


def _compose(d, S):
    """모든 줄을 만든다"""
    warns, seen, prev = [], {}, None
    for i, ln in enumerate(S["lines"], 1):
        sig = _sig(d, ln)
        src = seen.get(sig)
        off = (ln["bar"] - src["bar"]) * d["per"] * TPQ if src else 0
        if src and src["notes"] and _fits(d, src["notes"], off) and _ends_before(d, ln, src["notes"], off):  # 같은 가사(후렴)는 같은 멜로디
            ln.update(notes=[[a + off, b + off, k, t] for a, b, k, t in src["notes"]], used=src["used"], n=src["n"])
        else:
            close = i == len(S["lines"]) or (ln["gap"] or 0) > 4 or i % 4 == 0
            warns += [f"{i}번 줄: {w}" for w in build_line(d, ln, S, prev, close)]
            seen[sig] = ln
        prev = ln["notes"][-1][2] if ln["notes"] else prev
    return warns


def _text(s):
    s = str(s)
    if "\n" not in s and s.lower().endswith((".txt", ".md")):
        p = os.path.expanduser(s)
        if not os.path.isfile(p):
            raise A.UserError(f"가사 파일이 없습니다: {s}")
        raw = open(p, "rb").read()
        for enc in ("utf-8-sig", "cp949"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                pass
        raise A.UserError("가사 파일을 UTF-8로 저장해 주세요.")
    return s


def tool_draft(backing, lyrics, range="C4-D5", variants=1, seed=0, bpm=None, beats_per_bar=4, downbeat_shift=0, out_dir=None, name=None, preview=True):
    lo, hi = _range(range)
    rows = L.parse(_text(lyrics))
    if not rows:
        raise A.UserError("가사가 비어 있습니다.")
    if not 1 <= int(variants) <= 3:
        raise A.UserError("안은 1~3개까지 만들 수 있습니다.")
    d, fa = analysis(backing, bpm, beats_per_bar, downbeat_shift, out_dir, name)
    base = dict(analysis=fa, stem=d["stem"], lo=lo, hi=hi, seed=int(seed), lines=[])
    warns = _place(d, rows, base)
    out, over = [], 0
    for st in list(M.STYLES)[:int(variants)]:
        S = dict(base, lines=[dict(bar=r["bar"], beat=r["beat"], span=r["span"], text=r["text"], part=r.get("part"), brk=r.get("brk"), style=st) for r in rows])
        _gaps(S, d["per"])
        warns += _compose(d, S)
        stem = d["stem"] + (f"_{st}" if variants > 1 else "")
        notes, ov = _write(d, S, stem, variants == 1)
        over = max(over, ov)
        row = [f"{st} {M.STYLES[st]['label']} {_span_txt(notes)}" if variants > 1 else f"음역 {_span_txt(notes)}"]
        if preview:
            p, dur = _listen(d, notes, stem)
            row.append(f"미리듣기 {os.path.basename(p)} ({dur:.0f}s)")
        row.append(f"노래 {os.path.basename(stem)}.ufdata")
        out.append(" | ".join(row))
    o = [f"{d['bpm']} BPM, {len(S['lines'])}줄 {len(notes)}음절", _where(d, S)] + out + [f"반주 {os.path.basename(d['wav'])}"] + _warn(d, S, warns, over)
    return "\n".join(o + [f"폴더 {os.path.dirname(d['stem'])}", f"곡 {d['stem']}"])


def tool_pick(project, choice):
    base = re.sub(r"_[ABC]$", "", _project(project))
    have = {k: _near(f"{base}_{k}.draft.json") for k in M.STYLES if os.path.isfile(f"{base}_{k}.draft.json")}
    if not have:
        raise A.UserError("고를 안이 없습니다. draft를 --variants 3 으로 먼저 실행하세요.")
    c = [x for x in re.split(r"[\s,]+", choice.upper()) if x]
    n = len(next(iter(have.values()))["lines"])
    c = c * n if len(c) == 1 else c
    if len(c) != n or any(x not in have for x in c):
        raise A.UserError(f"{n}줄이므로 B처럼 하나만 적거나 A,B,A...처럼 {n}개를 적어 주세요.")
    S = dict(have[c[0]])
    S["lines"] = [have[x]["lines"][i] for i, x in enumerate(c)]
    d = _near(S["analysis"])
    notes, over = _write(d, S, base)
    p, dur = _listen(d, notes, base)
    return "\n".join([f"{''.join(c) if len(set(c)) > 1 else c[0]} 안으로 정함, {_span_txt(notes)}", f"미리듣기 {os.path.basename(p)} ({dur:.0f}s) | 노래 {os.path.basename(base)}.ufdata | 반주 {os.path.basename(d['wav'])}",
                      *_warn(d, S, [], over), f"곡 {base}"])


# ---------- 3. 부분 수정 ----------
def _mirror(d, S, hit):
    """고친 줄과 가사가 같은 줄(후렴)에 같은 멜로디를 넣는다"""
    warns, done = [], list(hit)
    for a in list(hit):
        for i, b in enumerate(S["lines"], 1):
            if any(b is x for x in done) or b["text"] != a["text"] or b["beat"] != a["beat"] or not a["notes"]:
                continue
            off = (b["bar"] - a["bar"]) * d["per"] * TPQ
            if not _ends_before(d, b, a["notes"], off) or not _fits(d, a["notes"], off):
                warns.append(f"{i}번 줄은 가사가 같지만 그 자리 화음이나 길이에 맞지 않아 그대로 두었습니다")
                continue
            b.update({k: a[k] for k in ("mv", "up", "rv", "tr", "used", "n") if k in a}, notes=[[p + off, q + off, k, t] for p, q, k, t in a["notes"]])
            done.append(b)
            hit.append(b)
    return warns


def tool_revise(project, edits, preview=True, same=False):
    stem = _project(project)
    if not os.path.isfile(stem + ".draft.json"):
        if os.path.isfile(stem + "_A.draft.json"):
            raise A.UserError("먼저 pick으로 안을 정하거나, 고칠 안을 '곡_B'처럼 지정하세요.")
        raise A.UserError(f"초안을 찾지 못했습니다: {stem}")
    S, d = _open(stem)
    edits = [edits] if isinstance(edits, dict) else edits
    ls, warns, dirty, drop, moved = list(S["lines"]), [], [], [], False
    for e in edits:
        k = int(e.get("line", 0))
        if not 0 <= k <= len(ls):
            raise A.UserError(f"{k}번 줄은 없습니다(1~{len(ls)}).")
        for ln in (ls if k == 0 else [ls[k - 1]]):
            if e.get("delete") and k:
                drop.append(ln)
                continue
            rebuild = False
            if e.get("text") and k:
                ln["text"], rebuild = e["text"], True
                ln.pop("raw", None)
            if e.get("at") not in (None, "") and k:
                r = L.parse(f"[{str(e['at']).strip('[]')}] x")
                if not r or (r[0]["bar"] is None and r[0]["sec"] is None):
                    raise A.UserError(f"위치는 '11', '11.3', '1:20'처럼 적어 주세요: {e['at']}")
                _place(d, r, S, k or 1)
                ln.update(bar=r[0]["bar"], beat=r[0]["beat"])
                ln.pop("at", None)
                if r[0]["span"]:
                    ln["span"] = r[0]["span"]
                rebuild = moved = True
            if e.get("rhythm"):
                ln["rv"], rebuild = ln.get("rv", 0) + 1, True
            m = e.get("melody")
            if m:
                ln["mv"] = ln.get("mv", 0) + (m == "again")
                ln["up"] = ln.get("up", 0) + {"higher": 1, "lower": -1}.get(m, 0)
                rebuild = True
            tr = int(e.get("transpose") or 0)
            if tr:
                ln["tr"] = ln.get("tr", 0) + tr
                if not rebuild:
                    for n in ln["notes"]:
                        n[2] = _shift(d, n[2], n[0], tr)
            if rebuild and ln not in dirty:
                dirty.append(ln)
            elif tr and not rebuild:
                ln["_show"] = True
    S["lines"] = [x for x in ls if not any(x is y for y in drop)]
    _gaps(S, d["per"])
    for ln in dirty:
        if any(ln is x for x in S["lines"]):
            i = S["lines"].index(ln)
            p = S["lines"][i - 1]["notes"] if i else []
            warns += [f"{i + 1}번 줄: {w}" for w in build_line(d, ln, S, p[-1][2] if p else None, i == len(S["lines"]) - 1 or i % 4 == 3)]
    hit = [l for l in S["lines"] if l.pop("_show", 0) or any(l is x for x in dirty)]
    if same:
        warns += _mirror(d, S, hit)
    show = [i for i, l in enumerate(S["lines"], 1) if any(l is x for x in hit)]
    notes, over = _write(d, S, stem)
    o = [f"{len(S['lines'])}줄 {len(notes)}음절, {_span_txt(notes)}"]
    if drop or moved:
        o.append(_where(d, S))
    for i in show[:6]:
        l = S["lines"][i - 1]
        o.append(f"{i}) {l['bar']}마디 " + " ".join(f"{n[3]}{note_name(n[2])}" for n in l["notes"]))
    ls = [S["lines"][i - 1] for i in show if S["lines"][i - 1]["notes"]]
    if len(ls) == 1:                                              # 열려 있는 프로젝트에 끌어다 놓을 조각
        q = ls[0]
        midi.write(stem + "_edit.mid", sorted(q["notes"]), d["bpm"], d["per"], "edit", (q["bar"] - 1) * d["per"] * TPQ)
        o.append(f"고친 줄 MIDI {os.path.basename(stem)}_edit.mid ({q['bar']}마디에 놓기)")
    if preview:
        p, dur = _listen(d, notes, stem)
        o.append(f"미리듣기 {os.path.basename(p)} ({dur:.0f}s)")
        if ls and len(ls) < len(S["lines"]):
            q, dur = _listen(d, notes, stem, "_edit", first=ls[0]["bar"], last=max(l["bar"] + l.get("used", 1) - 1 for l in ls))
            o[-1] += f" | 고친 부분만 {os.path.basename(q)} ({dur:.0f}s)"
    return "\n".join(o + [f"노래 {os.path.basename(stem)}.ufdata"] + _warn(d, S, warns, over) + [f"곡 {stem}"])


# ---------- 4. VOX Factory에서 추출한 파일 불러오기 ----------
def _from_title(title, n):
    """추출 파일 이름에 남은 가사: '오_느_레.mid' -> ['오','느','레']. 개수가 맞을 때만"""
    t = [x for x in re.split(r"[_\s]+", re.sub(r"\.(mid|midi)$", "", os.path.basename(title or ""), flags=re.I)) if x]
    t = [re.sub(r"[^0-9A-Za-z가-힣']", "", x) for x in t]
    return t if len(t) == n and all(t) else None


def _read_score(path, track):
    """-> bpm, per, [[시작, 끝, 음, 가사 또는 None]]"""
    if path.lower().endswith(".ufdata"):
        try:
            q = _load(path)["project"]
            tr = [[[n["tickOn"], n["tickOff"], n["key"], n["lyric"]] for n in t["notes"]] for t in q["tracks"] if t["notes"]]
            bpm, per = q["tempos"][0]["bpm"], q["timeSignatures"][0]["numerator"] if q.get("timeSignatures") else 4
        except (KeyError, IndexError, TypeError):
            raise A.UserError("ufdata 내용을 읽지 못했습니다.")
    else:
        try:
            m = midi.read(path)
        except midi.MidiError as e:
            raise A.UserError(f"{e}: {os.path.basename(path)}")
        tr, bpm, per = [t["notes"] for t in m["tracks"]], m["bpm"], m["per"]
    if not tr:
        raise A.UserError("파일에 음표가 없습니다.")
    if not 1 <= track <= len(tr):
        raise A.UserError(f"트랙은 1~{len(tr)} 중에서 고르세요.")
    return bpm, per, sorted([int(a), int(b), int(k), c] for a, b, k, c in tr[track - 1]), len(tr)


def _align(old, new):
    """새 음표마다 원래 초안의 몇 번째 음표인지(-1은 새로 넣은 음)"""
    n, m, G = len(old), len(new), 1.1
    C = np.zeros((n + 1, m + 1))
    C[:, 0], C[0] = np.arange(n + 1) * G, np.arange(m + 1) * G
    f = lambda a, b: min(2.5, abs(a[0] - b[0]) / 240) + (.4 if a[2] != b[2] else 0)
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            C[i, j] = min(C[i - 1, j - 1] + f(old[i - 1], new[j - 1]), C[i - 1, j] + G, C[i, j - 1] + G)
    r, i, j = [-1] * m, n, m
    while i and j:
        if abs(C[i, j] - C[i - 1, j - 1] - f(old[i - 1], new[j - 1])) < 1e-9:
            i, j = i - 1, j - 1
            r[j] = i
        elif abs(C[i, j] - C[i - 1, j] - G) < 1e-9:
            i -= 1
        else:
            j -= 1
    return r


def _guess_harmony(notes, per, bars):
    """반주가 없을 때: 멜로디에서 조와 반 마디 화음을 짐작"""
    w = np.zeros(12)
    for a, b, k, _ in notes:
        w[k % 12] += b - a
    key = max(range(12), key=lambda r: sum(w[(r + int(s)) % 12] for s in A.MAJ) + .3 * (w[r] + w[(r + 7) % 12] + w[(r + 4) % 12]))
    h, out, last = per * TPQ / 2, [], None
    for i in range(bars * 2):
        u = np.zeros(12)
        for a, b, k, _ in notes:
            u[k % 12] += max(0, min(b, (i + 1) * h) - max(a, i * h))
        c = [((key + r) % 12, q) for r, q in A.TRIADS]
        s = [u[r] * 1.1 + u[(r + (3 if q else 4)) % 12] + u[(r + 7) % 12] + (.2 * h if (r, q) == last else 0) for r, q in c]
        r, q = last = c[int(np.argmax(s))] if u.any() or last is None else last
        out.append(dict(key=key, scale=[int((key + s) % 12) for s in A.MAJ], chord=A.NAMES[r] + q, tones=[r, (r + (3 if q else 4)) % 12, (r + 7) % 12], heard=True))
    return out



def _imported(d, S, stem, warns, head, preview):
    notes, over = _write(d, S, stem)
    o = [head] + [f"{i}) {l['bar']}마디 {''.join(n[3] for n in l['notes'])}" for i, l in enumerate(S["lines"][:40], 1)]
    if preview:
        p, dur = _listen(d, notes, stem)
        o.append(f"미리듣기 {os.path.basename(p)} ({dur:.0f}s)")
    return "\n".join(o + [f"노래 {os.path.basename(stem)}.ufdata"] + _warn(d, S, warns, over) + [f"곡 {stem}"])


def _from_score(path, lyrics, backing, name, out_dir, song=None):
    """ACE Music/YuE2 악보 -> d, S, 주의, 첫 줄.
    song: 이 악보로 Flash가 만든 소리. 악보에 적힌 BPM과 실제 빠르기가 다를 수 있어(125 -> 124) 실제 값을 쓰고,
    악보 1마디가 소리의 몇 초에 있는지 찾아 둔다(Flash는 첫 마디 일부를 빼고 시작하기도 한다)."""
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        try:
            q = score.read(f.read(2_000_000))
        except score.ScoreError as e:
            raise A.UserError(str(e))
    N, per, bar = q["vocal"], q["per"], q["bar"]
    if not N:
        raise A.UserError("악보에 노래 음표가 없습니다(연주곡 악보).")
    if bar != per * TPQ:                                          # 6/8 등은 4분음표 기준 마디로
        if bar % TPQ:
            raise A.UserError(f"{per}박 계열의 이 박자표는 아직 지원하지 않습니다.")
        per = bar // TPQ
    warns, bpm = [], int(round(q["bpm"]))
    bars = max(q["length"], N[-1][1]) // bar + 1
    H = _harmony_of(q, bars)
    stem = os.path.join(_out([path], out_dir), _stem([path], name))
    os.makedirs(os.path.dirname(stem), exist_ok=True)
    grid, steady = None, False
    if song:
        x = A.load_mix(_paths(song))
        real = A.tempo_near(x, q["bpm"])
        if abs(real / q["bpm"] - 1) < .05 and int(round(real)) != bpm:
            warns.append(f"악보에는 {bpm} BPM으로 적혀 있지만 Flash 노래는 {int(round(real))} BPM이라 노래에 맞췄습니다")
            bpm = int(round(real))
        try:
            grid, _, _ = A.follow(x, bpm, per, bars, H, _beats(N))
            grid, steady = _steady(grid, bpm)
        except Exception:                                         # 못 찾으면 악보 시간 그대로
            grid = None
    d = dict(key="score", wav=None, bpm=bpm, per=per, bars=bars, harmony=H, level=[-20.] * bars, sections=[[0, bars, -20.]], stem=stem, steady=steady,
             grid=[round(float(v), 4) for v in grid] if grid is not None else [round(i * 60 / bpm, 4) for i in range(bars * per + 9)])
    if backing:
        b, _ = analysis(backing, bpm, per, 0, os.path.dirname(stem), os.path.basename(stem) + "_반주")
        d["wav"] = b["wav"]
        if b["bpm"] != bpm:
            warns.append(f"악보는 {bpm} BPM인데 반주는 {b['bpm']} BPM으로 들립니다")
    fa = stem + ".analysis.json"
    _keep(fa, d)
    rows = L.parse(_text(lyrics)) if lyrics else []
    lines, parts = [], {}
    for p, s in q["sections"]:
        parts[p // bar + 1] = L.section(s) or s
    if rows:
        syl = [L.syllables(r["text"]) for r in rows]
        keep = [i for i, s in enumerate(syl) if s[0]]
        try:
            spans, drop = score.assign(N, [(syl[i][0], bool(rows[i]["part"])) for i in keep], q["sections"])
        except score.ScoreError as e:
            raise A.UserError(str(e))
        held = cut = 0
        for i, (a, b) in zip(keep, spans):
            ns, h, c = score.fit_line(N[a:b], syl[i][0])
            held, cut = held + h, cut + c
            if abs(b - a - len(syl[i][0])) > max(3, .4 * len(syl[i][0])):
                warns.append(f"{len(lines) + 1}번 줄: 음표 {b - a}개, 가사 {len(syl[i][0])}음절이라 확인이 필요합니다")
            lines.append((rows[i]["text"], rows[i]["part"], ns))
            warns += [f"{len(lines)}번 줄: {w}" for w in syl[i][1]]
        if held:
            warns.append(f"음표가 더 많은 곳 {held}군데는 모음을 이어 불러 채웠습니다(사랑해 -> 사랑해애)")
        if cut:
            warns.append(f"음표가 모자란 곳 {cut}군데는 긴 음을 나눴습니다")
        if drop:
            warns.append(f"가사와 짝이 없는 음표 {drop}개(애드리브 등)를 뺐습니다")
    else:
        warns.append("가사가 없어 모두 '라'로 두었습니다. --lyrics로 ACE Music에 넣은 가사를 주세요")
        g = [[]]
        for i, x in enumerate(N):
            if i and (x[0] - N[i - 1][1] >= 300 or len(g[-1]) >= 20):
                g.append([])
            g[-1].append([*x, "라"])
        lines = [("라" * len(x), None, x) for x in g]
    flat = sorted((n for _, _, ns in lines for n in ns), key=lambda n: n[0])
    before = [n[:2] for n in flat]
    left = M.ease(flat, int(np.ceil(MIN_NOTE * bpm / 60 * 8 - 1e-6)) * 60)      # 0.2초보다 짧은 음은 이웃에서 시간을 빌린다
    moved = sum(a != n[:2] for a, n in zip(before, flat))
    if moved:
        warns.append(f"너무 짧아 발음이 묻힐 음 {moved}개는 옆 음을 조금 당기거나 늦춰 늘렸습니다")
    if left:
        warns.append(f"그래도 짧은 음이 {left}개 남았습니다. VOX Factory에서 들어 보고 필요하면 늘려 주세요")
    ks = [n[2] for n in N]
    S = dict(analysis=fa, stem=stem, lo=min(min(ks), max(ks) - 10), hi=max(max(ks), min(ks) + 10), seed=0, parts=parts, lines=[])
    for t, p, ns in lines:
        b = ns[0][0] // bar
        S["lines"].append(dict(bar=b + 1, beat=(ns[0][0] - b * bar) // TPQ, span=None, text=t, part=p, style="A", notes=ns, n=len(ns), used=(ns[-1][1] - 1) // bar - b + 1))
    _gaps(S, d["per"])
    for l in S["lines"]:
        l["span"] = min(l["used"], l["gap"] or 99)
    return d, S, warns, f"악보 {bpm} BPM {per}/4 {bars - 1}마디, {len(S['lines'])}줄 {sum(len(l['notes']) for l in S['lines'])}음절"


def tool_score(project, backing=False):
    """초안 -> ABC 악보와 ACE Music용 가사"""
    stem = _project(project)
    if not os.path.isfile(stem + ".draft.json"):
        raise A.UserError(f"초안을 찾지 못했습니다: {stem}")
    S, d = _open(stem)
    notes = sorted(n for l in S["lines"] for n in l["notes"])
    parts = {int(k): v for k, v in (S.get("parts") or {}).items()}
    for l in S["lines"]:
        if l.get("part"):
            parts[l["bar"]] = l["part"]
    last = (notes[-1][1] - 1) // (d["per"] * TPQ) + 1
    bars = min(d["bars"], last + 4)
    if S["lines"][0]["bar"] > 2:
        parts.setdefault(1, "intro")
    out = stem + ("_반주용.abc" if backing else ".abc")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        abc = score.write(notes, d["harmony"], d["bpm"], d["per"], bars, parts, vocal=not backing)
        f.write(score.mute(abc) if backing else abc)
    sec = int(round(bars * d["per"] * 60 / d["bpm"]))
    o = [f"악보 {os.path.basename(out)}: {d['bpm']} BPM {d['per']}/4, {bars}마디, {sec}초" + (", 노래는 비우고 화음을 악기 음표로 적음" if backing else f", 음표 {len(notes)}개")]
    if not backing:
        t, ly = out[:-4] + "_ace_lyrics.txt", []
        for l in S["lines"]:
            if l.get("part"):
                ly.append(f"\n[{l['part'].title()}]")
            ly.append(re.sub("~", "", l["text"]))
        with open(t, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(ly).strip() + "\n")
        o.append(f"ACE Music용 가사 {os.path.basename(t)}")
    cmd = f'acemusic run "곡 설명{", instrumental" if backing else ""}" --score "{out}"' + ("" if backing else f' --lyrics-file "{t}"') + f' --duration {sec} -o "{out[:-4]}.flac"'
    return "\n".join(o + [f"실행 {cmd}", f"곡 {stem}"])


def tool_import(path, to=None, backing=None, title=None, name=None, track=1, out_dir=None, preview=True, lyrics=None, song=None):
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path):
        raise A.UserError(f"파일이 없습니다: {path}")
    if path.lower().endswith(".abc"):
        d, S, warns, head = _from_score(path, lyrics, backing, name, out_dir, song)
        return _imported(d, S, d["stem"], warns, head, preview)
    bpm, per, notes, ntr = _read_score(path, int(track))
    warns = [f"트랙이 {ntr}개라 {track}번을 읽었습니다(--track)"] if ntr > 1 else []
    words, src = _from_title(title or path, len(notes)), "파일 이름"
    if all(n[3] for n in notes):
        words, src = [n[3] for n in notes], "파일"
    if to:
        stem = _project(to)
        if not os.path.isfile(stem + ".draft.json"):
            raise A.UserError(f"초안을 찾지 못했습니다: {stem}")
        S, d = _open(stem)
        old = sorted([*n, i] for i, l in enumerate(S["lines"]) for n in l["notes"])
        beat, votes = TPQ, {}
        for n in notes:                                           # 클립 시작점 차이 보정
            for o in old:
                if o[2] == n[2] and (o[0] - n[0]) % beat == 0:
                    votes[o[0] - n[0]] = votes.get(o[0] - n[0], 0) + 1
        sh = max(votes, key=lambda k: (votes[k], -abs(k))) if votes else 0
        notes = [[a + sh, b + sh, k, c] for a, b, k, c in notes]
        al = _align(old, notes)
        new = sum(i < 0 for i in al)
        same = sum(i >= 0 and old[i][:3] == n[:3] for i, n in zip(al, notes))
        if not words:
            words, src = [old[i][3] if i >= 0 else "라" for i in al], "초안"
            warns.append("MIDI에는 가사가 없어 초안의 가사를 붙였습니다. VOX Factory에서 바꾼 가사는 빠져 있습니다" + (f". 새로 넣은 음표 {new}개는 '라'로 두었습니다" if new else ""))
        if abs(bpm - d["bpm"]) > .6:
            warns.append(f"추출한 파일은 {bpm:g} BPM, 초안은 {d['bpm']} BPM입니다")
        for l in S["lines"]:
            l["notes"] = []
        cur = 0
        for i, n, w in zip(al, notes, words):
            if i >= 0:
                cur = old[i][4]
            elif notes:
                cur = min(range(len(old)), key=lambda q: abs(old[q][0] - n[0]))
                cur = old[cur][4]
            S["lines"][cur]["notes"].append([n[0], n[1], n[2], w])
        S["lines"] = [l for l in S["lines"] if l["notes"]]
        _gaps(S, d["per"])
        head = f"{len(notes)}음절 중 {len(notes) - same}개가 초안과 다름(새 음표 {new}개, 지운 음표 {len(old) - sum(i >= 0 for i in al)}개), 가사 출처: {src}"
    else:
        if not words:
            words, src = ["라"] * len(notes), "없음"
            warns.append("가사를 알 수 없어 모두 '라'로 두었습니다. --title로 원래 파일 이름을 주거나 revise --text로 넣으세요")
        stem = os.path.join(_out([path], out_dir), _stem([path], name))
        bars = max((notes[-1][1] - 1) // (per * TPQ) + 2, 4)
        if backing:
            d, fa = analysis(backing, None, per, 0, os.path.dirname(stem), os.path.basename(stem))
            if abs(bpm - d["bpm"]) > .6:
                warns.append(f"프로젝트는 {bpm:g} BPM인데 반주는 {d['bpm']} BPM이라 서로 어긋납니다")
            elif abs(d["grid"][0]) > .05:
                warns.append("반주 시작점을 첫 박에 맞춰 옮겼습니다. 프로젝트의 반주와 마디 위치가 다를 수 있습니다")
        else:
            d = dict(key="import", wav=None, bpm=int(round(bpm)), per=per, bars=bars, grid=[round(i * 60 / bpm, 4) for i in range(bars * per + 9)],
                     harmony=_guess_harmony(notes, per, bars), level=[-20.] * bars, sections=[[0, bars, -20.]], stem=stem)
            fa = stem + ".analysis.json"
            os.makedirs(os.path.dirname(stem), exist_ok=True)
            _keep(fa, d)
            if abs(bpm - round(bpm)) > .05:
                warns.append(f"BPM {bpm:g}을 {d['bpm']}로 반올림했습니다")
        groups = [[0]]
        for i in range(1, len(notes)):                           # 반 박 넘게 쉬면 다음 줄
            if notes[i][0] - notes[i - 1][1] >= 300 or len(groups[-1]) >= 20:
                groups.append([])
            groups[-1].append(i)
        ks = [n[2] for n in notes]
        S = dict(analysis=fa, stem=stem, lo=min(min(ks), max(ks) - 10), hi=max(max(ks), min(ks) + 10), seed=0, lines=[])
        for g in groups:
            q = [[*notes[i][:3], words[i]] for i in g]
            b = q[0][0] // (per * TPQ)
            S["lines"].append(dict(bar=b + 1, beat=(q[0][0] - b * per * TPQ) // TPQ, span=None, text="".join(n[3] for n in q), raw=True, style="A", notes=q, n=len(q),
                                   used=(q[-1][1] - 1) // (per * TPQ) - b + 1))
        _gaps(S, d["per"])
        for l in S["lines"]:
            l["span"] = min(l["used"], l["gap"] or 99)
        head = f"{bpm:g} BPM {per}/4, {len(S['lines'])}줄 {len(notes)}음절, 가사 출처: {src}"
    return _imported(d, S, stem, warns, head, preview)


# ---------- 명령줄 ----------
def main():
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    for c in ("analyze", "draft", "place"):
        q = sp.add_parser(c)
        q.add_argument("backing", nargs="+", help="반주 파일. 여러 개면 합친다(보컬 트랙은 빼고)")
        if c != "analyze":
            q.add_argument("--lyrics", "-l", required=True, help="가사 파일 또는 가사 자체")
        if c == "place":
            q.add_argument("--fresh", action="store_true", help="적힌 위치를 모두 지우고 처음부터 놓기")
        if c == "draft":
            q.add_argument("--variants", "-v", type=int, default=1, help="1~3개 안")
            q.add_argument("--range", default="C4-D5", help="음역. 남자는 C3-D4 정도")
            q.add_argument("--seed", type=int, default=0, help="바꾸면 전체가 다른 멜로디")
            q.add_argument("--no-preview", dest="preview", action="store_false")
        q.add_argument("--bpm", type=float)
        q.add_argument("--beats-per-bar", type=int, default=4)
        q.add_argument("--downbeat-shift", type=int, default=0)
        q.add_argument("--out-dir")
        q.add_argument("--name", help="결과 파일 이름")
    q = sp.add_parser("pick")
    q.add_argument("project")
    q.add_argument("choice", help="B 또는 줄마다 A,B,A,C")
    q = sp.add_parser("revise")
    q.add_argument("project")
    q.add_argument("--line", required=True, help="3 또는 3,5 또는 all")
    q.add_argument("--text")
    q.add_argument("--at", help="새 시작 위치: 11, 11.3, 1:20")
    q.add_argument("--melody", choices=["again", "higher", "lower"])
    q.add_argument("--rhythm", choices=["again"])
    q.add_argument("--transpose", type=int, help="반음 수")
    q.add_argument("--delete", action="store_true")
    q.add_argument("--same", action="store_true", help="가사가 같은 줄(후렴)도 똑같이")
    q.add_argument("--no-preview", dest="preview", action="store_false")
    q = sp.add_parser("import")
    q.add_argument("path", help="VOX Factory에서 추출한 .mid/.ufdata 또는 ACE Music 악보 .abc")
    q.add_argument("--lyrics", "-l", help="악보에 붙일 가사 파일(ACE Music에 넣은 것)")
    q.add_argument("--to", help="이 도구로 만든 곡이면 그 경로. 직접 고친 내용을 합친다")
    q.add_argument("--title", help="원래 파일 이름. 업로드로 이름이 바뀌었을 때")
    q.add_argument("--backing", help="반주 파일")
    q.add_argument("--track", type=int, default=1)
    q.add_argument("--name")
    q.add_argument("--out-dir")
    q.add_argument("--no-preview", dest="preview", action="store_false")
    q = sp.add_parser("score")
    q.add_argument("project")
    q.add_argument("--backing", action="store_true", help="노래를 비운 반주용 악보")
    a = vars(ap.parse_args())
    c = a.pop("cmd")
    try:
        if c == "revise":
            ln, pv, pj, sm = a.pop("line"), a.pop("preview"), a.pop("project"), a.pop("same")
            if not re.fullmatch(r"all|\d+(,\d+)*", ln):
                raise A.UserError("--line은 3, 3,5, all 중 하나로 적어 주세요.")
            e = {k: v for k, v in a.items() if v not in (None, False)}
            if not e:
                raise A.UserError("무엇을 바꿀지 적어 주세요(--text, --at, --melody, --rhythm, --transpose, --delete).")
            t = tool_revise(pj, [dict(e, line=k) for k in ([0] if ln == "all" else map(int, ln.split(",")))], pv, sm)
        elif c == "place":
            text, warns = tool_place(**a)
            t = "\n".join([text, ""] + ["주의: " + w for w in warns])
        else:
            t = {"analyze": tool_analyze, "draft": tool_draft, "pick": tool_pick, "import": tool_import, "score": tool_score}[c](**a)
        print(t)
    except A.UserError as e:
        print(f"오류: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
