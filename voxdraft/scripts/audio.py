"""반주 분석: BPM, 박, 첫 박, 조성, 화음, 구간. numpy/scipy 만 사용."""
import os, shutil, subprocess
import numpy as np
from scipy.io import wavfile
from scipy.ndimage import median_filter
from scipy.signal import stft, savgol_filter, resample_poly

SR = 44100          # 작업 샘플레이트
LR = 22050          # 분석 샘플레이트
HOP = 220           # 약 10ms
NAMES = "C C# D Eb E F F# G Ab A Bb B".split()
FLAT = "C Db D Eb E F Gb G Ab A Bb B".split()
SHARP = "C C# D D# E F F# G G# A A# B".split()


class UserError(Exception):
    """사용자가 고칠 수 있는 문제. 메시지만 그대로 보여준다."""


# ---------- 읽기 ----------
def load(path):
    if not os.path.isfile(path):
        raise UserError(f"파일이 없습니다: {path}")
    x = None
    if path.lower().endswith((".wav", ".flac", ".mp3", ".ogg")):  # soundfile이 있으면 ffmpeg 없이 읽는다
        try:
            import soundfile
            x, sr = soundfile.read(path, dtype="float32", always_2d=True)
        except Exception:                                         # 없거나 못 읽는 파일이면 아래 방법으로
            x = None
    ff = shutil.which("ffmpeg")
    if x is None and ff:
        r = subprocess.run([ff, "-v", "error", "-nostdin", "-i", path, "-vn", "-ac", "2", "-ar", str(SR), "-f", "f32le", "-"],
                           capture_output=True, stdin=subprocess.DEVNULL)
        if r.returncode or not r.stdout:
            raise UserError(f"오디오를 읽지 못했습니다: {os.path.basename(path)}")
        return np.frombuffer(r.stdout, np.float32).reshape(-1, 2).copy()
    if x is None:
        if not path.lower().endswith(".wav"):
            raise UserError("이 파일을 읽으려면 ffmpeg가 필요합니다. 설치하거나 wav로 바꿔 주세요.")
        sr, x = wavfile.read(path)
        x = x.astype(np.float32) / (np.iinfo(x.dtype).max if np.issubdtype(x.dtype, np.integer) else 1)
    x = np.column_stack([x, x]) if x.ndim == 1 else x[:, :2]
    if sr != SR:
        g = np.gcd(sr, SR)
        x = resample_poly(x, SR // g, sr // g, axis=0).astype(np.float32)
    return x


def load_mix(paths):
    out = None
    for p in paths:
        x = load(p)
        if out is None:
            out = x
        else:
            n = max(len(out), len(x))
            out = np.pad(out, ((0, n - len(out)), (0, 0))) + np.pad(x, ((0, n - len(x)), (0, 0)))
    if len(out) < 8 * SR:
        raise UserError("반주가 너무 짧습니다(8초 이상 필요).")
    return out


# ---------- 박 ----------
def _norm(e, win):
    k = np.ones(win) / win
    return e / (np.sqrt(np.convolve(e ** 2, k, "same")) + .15 * e.std() + 1e-9)


def onset_env(mono):
    f, t, Z = stft(mono, LR, nperseg=1024, noverlap=1024 - HOP, boundary=None, padded=False)
    P = np.abs(Z)
    fps = LR / HOP
    total = 0
    for lo, hi in ((0, 160), (160, 900), (900, 4000), (4000, 11025)):
        M = np.log1p(300 * P[(f >= lo) & (f < hi)])
        d = np.concatenate([[0], np.maximum(0, np.diff(M, axis=1)).mean(0)])
        d = np.maximum(0, d - np.convolve(d, np.ones(41) / 41, "same"))
        if d.std() > 1e-5:
            total = total + _norm(d, int(6 * fps)) * (1.3 if lo == 0 else 1)
    if np.isscalar(total):
        raise UserError("소리가 거의 없어 박자를 찾지 못했습니다.")
    return total, t[0] + np.arange(len(total)) / fps, fps


def tempo(e, fps, lo=60, hi=185):
    """짧은 창마다 자기상관을 구해 합친다(조금씩 빨라지는 곡에도 견디게)."""
    W = int(12 * fps)
    L = int(60 * fps / lo * 4) + 4
    acc = np.zeros(L)
    for s in range(0, max(1, len(e) - W), W // 2):
        x = e[s:s + W] - e[s:s + W].mean()
        F = np.fft.rfft(x, 2 * W)
        a = np.fft.irfft(np.abs(F) ** 2)[:L]
        acc += a / (a[0] + 1e-9)
    bpms = np.arange(lo, hi, .25)
    lag = 60 * fps / bpms
    q = np.arange(L)
    s = sum(w * np.interp(lag * m, q, acc) for m, w in ((1, 1), (2, .8), (4, .7)))
    s = s * np.exp(-.5 * (np.log2(bpms / 112) / .62) ** 2)
    best = bpms[s.argmax()]
    alt = [b for b in (best / 2, best * 2) if 45 <= b <= 220]
    return float(best), [round(float(a)) for a in alt]


def track(e, fps, bpm, tight=350):
    P = 60 * fps / bpm
    n = len(e)
    g = np.exp(-.5 * (np.arange(-6, 7) / 2) ** 2)
    s = np.convolve(e, g / g.sum(), "same")
    lags = np.arange(int(P * .8), int(P * 1.25) + 2)
    pen = -tight * np.log(lags / P) ** 2
    C, B = np.zeros(n), np.full(n, -1)
    for i in range(n):
        C[i] = s[i]
        if i >= lags[-1]:
            c = C[i - lags] + pen
            j = c.argmax()
            C[i] += c[j]
            B[i] = i - lags[j]
    i = n - int(P) + int(C[-int(P):].argmax())
    o = []
    while i >= 0:
        o.append(i)
        i = B[i]
    return np.array(o[::-1])


# ---------- 화성 ----------
def chroma(mono):
    f, t, Z = stft(mono, LR, nperseg=4096, noverlap=4096 - 1102, boundary=None, padded=False)
    P = np.abs(Z)
    k = (f > 60) & (f < 1800)
    P, f = P[k], f[k]
    floor = np.stack([np.roll(P, s, 0) for s in (-6, -4, 4, 6)]).mean(0)   # 타악기처럼 넓게 퍼진 소리 제거
    T = np.maximum(0, P - 1.6 * floor)
    m = 12 * np.log2(f / 440) + 69
    pc = np.round(m).astype(int) % 12
    w = np.exp(-((m - np.round(m)) / .25) ** 2)[:, None]
    C = np.array([(T * w)[pc == c].sum(0) for c in range(12)])
    bass = np.array([(T * w)[(pc == c) & (f < 220)].sum(0) for c in range(12)])
    return C, bass, t


MAJ = np.array([0, 2, 4, 5, 7, 9, 11])
TRIADS = [(0, ""), (2, "m"), (4, "m"), (5, ""), (7, ""), (9, "m")]


def _viterbi(U, stay, move):
    n, k = U.shape
    c, back = U[0].copy(), []
    for i in range(1, n):
        T = c[:, None] - np.where(np.eye(k, dtype=bool), stay, move)
        back.append(T.argmax(0))
        c = T.max(0) + U[i]
    j = int(c.argmax())
    p = [j]
    for b in back[::-1]:
        j = int(b[j])
        p.append(j)
    return p[::-1]


def harmony(C, B, t, edges):
    """edges: 반 마디 경계(초). 반환: 반 마디마다 (조 이름표, 음계, 화음 이름, 화음 구성음), 화음 정보가 있는지"""
    n = len(edges) - 1
    X, Y = np.zeros((n, 12)), np.zeros((n, 12))
    for i in range(n):
        z = (t >= edges[i]) & (t < edges[i + 1])
        if z.any():
            X[i], Y[i] = C[:, z].mean(1), B[:, z].mean(1)
    lev = X.sum(1)
    ok = lev > .08 * np.percentile(lev, 80) if lev.max() > 0 else np.zeros(n, bool)
    unit = lambda M: np.sqrt(M) / (np.linalg.norm(np.sqrt(M), axis=1, keepdims=True) + 1e-9)
    X, Y = unit(X) * ok[:, None], unit(Y) * ok[:, None]
    # 조: 8마디 창 + 잘 바뀌지 않게
    S = np.array([[1. if (p - k) % 12 in MAJ else 0 for p in range(12)] for k in range(12)])
    TON = np.array([[.35 if (p - k) % 12 in (0, 7, 9, 4) else 0 for p in range(12)] for k in range(12)])
    K = X @ (S + TON).T
    key = _viterbi(K - K.mean(1, keepdims=True), 0, 2.2)
    cand = [((k + r) % 12, q) for k in range(12) for r, q in TRIADS]
    cand = sorted(set(cand))
    V = np.zeros((len(cand), 12))
    for i, (r, q) in enumerate(cand):
        V[i, [r, (r + (3 if q else 4)) % 12, (r + 7) % 12]] = (1.1, .9, 1.)
    V /= np.linalg.norm(V, axis=1, keepdims=True)
    root = np.array([[Y[i, r] for r, _ in cand] for i in range(n)])
    U = X @ V.T + .35 * root
    for i in range(n):
        dia = {((key[i] + r) % 12, q) for r, q in TRIADS}
        U[i] += [0 if c in dia else -.6 for c in cand]
    path = _viterbi(U * 4, 0, .5)
    out = []
    for i in range(n):
        r, q = cand[path[i]]
        out.append(dict(key=int(key[i]), scale=[int((key[i] + s) % 12) for s in MAJ], chord=(FLAT if key[i] in (1, 3, 5, 8, 10) else SHARP)[r] + q,
                        tones=[int(r), int((r + (3 if q else 4)) % 12), int((r + 7) % 12)], heard=bool(ok[i])))
    return out


# ---------- 첫 박 ----------
def _triads(C, B, t, edges):
    """삼화음 24개의 음 이름표, 구간마다 소리에 가까운 정도 [구간, 24], 소리가 있는지"""
    T = [(r, (r + q) % 12, (r + 7) % 12) for r in range(12) for q in (3, 4)]
    M = np.zeros((24, 12))
    for i, x in enumerate(T):
        M[i, list(x)] = .577
    X, Y = np.zeros((2, len(edges) - 1, 12))
    for i, (a, b) in enumerate(zip(edges, edges[1:])):
        z = (t >= a) & (t < b)
        if z.any():
            X[i], Y[i] = C[:, z].mean(1), B[:, z].mean(1)
    lev = X.sum(1)
    ok = lev > .08 * np.percentile(lev, 80) if lev.max() > 0 else np.zeros(len(X), bool)
    unit = lambda v: np.sqrt(v) / (np.linalg.norm(np.sqrt(v)) + 1e-9)
    return T, np.array([M @ unit(x) + .35 * unit(y)[[c[0] for c in T]] for x, y in zip(X, Y)]).reshape(-1, 24), ok


def triads(C, B, t, edges):
    """구간마다 소리에 가장 가까운 삼화음의 음 이름표. 소리가 없으면 None.
    harmony()는 추정한 조 밖의 화음에 감점을 주므로, 악보대로 연주했는지 잴 때는 이쪽을 쓴다"""
    T, U, ok = _triads(C, B, t, edges)
    return [T[int(u.argmax())] if o else None for u, o in zip(U, ok)]


def strays(C, B, t, edges, chords, gap=.15):
    """악보의 화음과 뚜렷이 다르게 연주한 구간: {구간: 들리는 삼화음}. chords 구간마다 화음의 음들(모르면 빈 것)"""
    T, U, ok = _triads(C, B, t, edges)
    out = {}
    for i, (u, o, c) in enumerate(zip(U, ok, chords)):
        if o and c and u.max() - max([u[j] for j, x in enumerate(T) if set(x) <= set(c)] or [0]) > gap:
            out[i] = [int(p) for p in T[int(u.argmax())]]
    return out


def band_flux(mono):
    """저음(킥·베이스)과 중음(스네어·현) 타격 세기"""
    f, t, Z = stft(mono, LR, nperseg=1024, noverlap=1024 - HOP, boundary=None, padded=False)
    P = np.abs(Z)
    o = []
    for lo, hi in ((0, 150), (180, 3500)):
        d = np.diff(np.sqrt(P[(f >= lo) & (f < hi)]), axis=1, prepend=0)
        o.append(np.maximum(0, d).mean(0))
    return o, t


def at(env, t, xs, r=.06):
    i = np.searchsorted(t, np.asarray(xs) - r), np.searchsorted(t, np.asarray(xs) + r)
    return np.array([env[p:q].max(initial=0) for p, q in zip(*i)])


def octave_fix(bpm, beats, flux, t):
    """스네어·킥이 놓인 자리로 두 배/절반 BPM 혼동을 바로잡는다"""
    low, mid = (v / (np.percentile(v, 99) + 1e-9) for v in flux)
    m = (beats[1:] + beats[:-1]) / 2
    md = np.median
    lb, mb, lm, mm = at(low, t, beats, .04), at(mid, t, beats, .04), at(low, t, m, .04), at(mid, t, m, .04)
    weak, strong = sorted((md(lb[::2]), md(lb[1::2])))
    if bpm >= 108 and weak < .12 * strong and md(lm) < .15 and md(mm) < .15:   # 한 박 걸러 킥이 없고 사이도 비어 있음 -> 절반
        return bpm / 2
    if bpm <= 97 and md(mm) > 1.1 * md(mb) and md(lm) < .6 * md(lb):           # 박 사이마다 스네어 -> 두 배
        return bpm * 2
    return bpm


def downbeat(beats, flux, ft, C, B, t, per):
    edge = np.append(beats, beats[-1] + np.diff(beats[-9:]).mean())
    n = len(beats)
    X = np.zeros((n, 24))
    for i in range(n):
        z = (t >= edge[i]) & (t < edge[i + 1])
        if z.any():
            X[i, :12], X[i, 12:] = C[:, z].mean(1), .8 * B[:, z].mean(1)
    lev = X.sum(1)
    ok = lev > .05 * np.percentile(lev, 80) if lev.max() > 0 else lev > 1
    X = np.sqrt(X)
    u = lambda v: v / (np.linalg.norm(v) + 1e-9)
    ch = np.zeros(n)                                        # 한 마디 길이 창으로 본 화음 변화
    for i in range(per, n - per + 1):
        if ok[i - per:i].any() and ok[i:i + per].any():
            ch[i] = 1 - u(X[i - per:i].sum(0)) @ u(X[i:i + per].sum(0))
    low, mid = (at(v, ft, beats) for v in flux)
    z = lambda v: np.array([v[k::per].mean() for k in range(per)]) / (v.mean() + 1e-9)
    sc = 1.6 * z(ch) + .5 * z(low) - .25 * z(mid)
    o = np.argsort(sc)[::-1]
    return int(o[0]), int(o[1]), float((sc[o[0]] - sc[o[1]]) / (np.ptp(sc) + 1e-9)) * float(np.clip(np.ptp(sc), 0, 1))


# ---------- 일정한 BPM 으로 펴기 (WSOLA) ----------
def warp(x, src, bpm, total_beats):
    """src: 마디 격자에 놓일 박들의 원곡 시간. 첫 박이 0초가 된다."""
    tg = np.arange(len(src)) * 60 / bpm
    N, Hs, S = 2048, 1024, 600
    win = np.hanning(N + 1)[:N, None].astype(np.float32)
    L = int(total_beats * 60 / bpm * SR)
    pad = int(max(0, -src[0]) * SR) + 4 * N
    x = np.pad(x, ((pad, 4 * N), (0, 0)))
    mono = x.mean(1)
    y = np.zeros((L + 3 * N, 2), np.float32)
    prev = None
    for o in range(0, L + N, Hs):
        c = int(np.interp((o - Hs) / SR, tg, src) * SR) + pad - (Hs - o if o < Hs else 0)
        if c - S < 0 or c + S + N >= len(x):
            if c + S + N >= len(x):
                break
            continue
        if prev is not None and prev + Hs + N < len(x):
            ref = mono[prev + Hs:prev + Hs + N:4]
            M = np.lib.stride_tricks.sliding_window_view(mono[c - S:c + S + N:4], len(ref))
            E = np.linalg.norm(M, axis=1)
            if E.max() > 1e-4:
                c += int((M @ ref / (E + 1e-6)).argmax()) * 4 - S
        y[o:o + N] += x[c:c + N] * win
        prev = c
    return y[Hs:Hs + L]


# ---------- 전체 ----------
def analyze(x, bpm=None, per=4, shift=0):
    mono = resample_poly(x.mean(1), 1, SR // LR).astype(np.float32)
    e, T, fps = onset_env(mono)
    auto, alt = tempo(e, fps)
    b0 = float(bpm) if bpm else auto
    beats = T[track(e, fps, b0)]
    flux, ft = band_flux(mono)
    if not bpm and len(beats) > 16:
        b1 = octave_fix(b0, beats, flux, ft)
        if b1 != b0:
            b0 = b1
            alt = [a for a in (round(b1 / 2), round(b1 * 2)) if 45 <= a <= 220]
            beats = T[track(e, fps, b0)]
    if len(beats) < 4 * per:
        raise UserError("박자를 찾지 못했습니다. bpm 값을 직접 넣어 보세요.")
    # 처음·끝의 조용한 부분은 이웃 속도로 메운다
    beats = savgol_filter(beats, 9, 2)
    loud = np.flatnonzero(np.abs(mono) > .003)
    if not len(loud):
        raise UserError("소리가 너무 작아 분석하지 못했습니다. 음량을 키운 파일로 다시 해 주세요.")
    s0, s1 = loud[0] / LR, loud[-1] / LR
    C, B, t = chroma(mono)
    k, k2, conf = downbeat(beats, flux, ft, C, B, t, per)
    k = (k + shift) % per
    p0, p1 = np.diff(beats[:13]).mean(), np.diff(beats[-13:]).mean()
    front = []
    while (beats[k] - p0 * per * len(front)) > s0 + .06:
        front.append(1)
    nf = per * len(front)
    grid = np.concatenate([beats[k] - p0 * np.arange(nf, 0, -1), beats[k:]])
    bars = int(np.ceil((np.interp(s1, grid, np.arange(len(grid))) if s1 < grid[-1] else len(grid) - 1 + (s1 - grid[-1]) / p1) / per))
    need = bars * per + 8
    if need > len(grid):
        grid = np.concatenate([grid, grid[-1] + p1 * np.arange(1, need - len(grid) + 1)])
    loc = 60 / np.array([np.diff(beats)[max(0, i - 8):i + 8].mean() for i in range(8, len(beats) - 8, 4)] or [p0])
    target = int(round(60 / np.median(np.diff(beats))))
    half = grid[:bars * per + 1][::per // 2] if per % 2 == 0 else np.interp(np.arange(0, bars * per + .1, per / 2), np.arange(len(grid)), grid)
    H = harmony(C, B, t, half)
    # 마디별 크기와 구간 경계
    E = []
    for i in range(bars):
        a, c = max(0, int(grid[i * per] * LR)), max(1, int(grid[(i + 1) * per] * LR))
        seg = mono[a:c]
        E.append(20 * np.log10(np.sqrt((seg ** 2).mean()) + 1e-5) if len(seg) else -100)
    return dict(bpm=target, bpm_range=[round(float(np.percentile(loc, 3)), 1), round(float(np.percentile(loc, 97)), 1)],
                alt_bpm=alt, per=per, bars=bars, downbeat_conf=round(conf, 2), alt_shift=int((k2 - k) % per),
                grid=grid, harmony=H, level=np.array(E), look=look(mono, C, t, grid, per, bars)), C, B, t


def tempo_near(x, near, width=.06):
    """near BPM 가까이에서 실제 빠르기(소수). 박 위치에 곧은 줄을 맞춰 구한다"""
    mono = resample_poly(x.mean(1), 1, SR // LR).astype(np.float32)
    e, T, fps = onset_env(mono)
    b, _ = tempo(e, fps, near * (1 - width), near * (1 + width))
    beats = T[track(e, fps, b)]
    if len(beats) < 16:
        return b
    k = slice(len(beats) // 10, len(beats) - len(beats) // 10)      # 처음과 끝은 조용해서 흔들리기 쉽다
    return float(60 / np.polyfit(np.arange(len(beats))[k], beats[k], 1)[0])


def follow(x, bpm, per, bars, H, notes=()):
    """악보(bpm, 반 마디 화음 H)대로 만든 소리에서 악보의 각 박이 몇 초인지 찾는다. notes(악보의 음표, 박 단위)를 주면 시작점을 그 음들로 확인한다.
    반환: grid(첫 값이 1마디 첫 박), 화음이 악보와 두 음 이상 겹치는 비율, 빠르기 범위"""
    mono = resample_poly(x.mean(1), 1, SR // LR).astype(np.float32)
    e, T, fps = onset_env(mono)
    beats = T[track(e, fps, float(bpm))]
    if len(beats) < 4 * per:
        raise UserError("반주에서 박자를 찾지 못했습니다.")
    beats = savgol_filter(beats, 9, 2)
    p = 60 / bpm
    p0, p1 = np.diff(beats[:13]).mean(), np.diff(beats[-13:]).mean()
    nf = int(max(0, beats[0] + 1.2 * per * p) / p0) + 1
    need = bars * per + 8 + 4 * per
    g = np.concatenate([beats[0] - p0 * np.arange(nf, 0, -1), beats])
    g = np.concatenate([g, g[-1] + p1 * np.arange(1, max(1, need - len(g) + nf) + 1)])
    C, B, t = chroma(mono)
    n = len(g) - 1
    X = np.zeros((n, 12))
    for i in range(n):
        z = (t >= g[i]) & (t < g[i + 1])
        if z.any():
            X[i] = C[:, z].mean(1)
    lev = X.sum(1)
    X = np.sqrt(X)
    X = X / (np.linalg.norm(X, axis=1, keepdims=True) + 1e-9) * (lev > .05 * np.percentile(lev, 80))[:, None]
    V = np.zeros((bars * per, 12))
    for i in range(len(V)):
        V[i, H[min(int(i * 2 // per), len(H) - 1)]["tones"]] = .577
    flux, ft = band_flux(mono)
    low = at(flux[0], ft, g)
    low = low / (low.mean() + 1e-9)
    best = None
    for k in range(len(g) - bars * per - 1):
        if abs(g[k]) > 1.15 * per * p:                             # 악보 첫 박은 파일 시작 가까이에 있다
            continue
        m = min(len(V), n - k)
        s = float((X[k:k + m] * V[:m]).sum() / max(1, (X[k:k + m].any(1)).sum())) + .03 * float(low[k:k + m:per].mean()) - .03 * abs(g[k]) / p
        if best is None or s > best[0]:
            best = (s, k)
    grid = g[best[1]:best[1] + bars * per + 8]
    s = heard_shift(x, notes, grid, per)
    if s:
        grid = along(g, np.arange(bars * per + 8) + best[1] + s)
    ed = np.interp(np.arange(0, bars * per + .1, per / 2), np.arange(len(grid)), grid)
    end = len(mono) / LR
    hit = [len(set(a) & set(b["tones"])) > 1 for a, b, s in zip(triads(C, B, t, ed), H, ed) if a and s < end]
    v = 60 / np.array([d.mean() for d in np.array_split(np.diff(beats), max(1, len(beats) // 16))])
    return grid, float(np.mean(hit)) if hit else 0., [round(float(v.min()), 1), round(float(v.max()), 1)]


def along(grid, beats):
    """박 번호(소수, 음수도 됨) -> 초. 격자 밖은 양 끝의 빠르기로 잇는다"""
    g, b = np.asarray(grid, float), np.asarray(beats, float)
    n = len(g) - 1
    k = min(16, n)
    y = np.interp(b, np.arange(n + 1), g)
    y = np.where(b < 0, g[0] + b * (g[k] - g[0]) / k, y)
    return np.where(b > n, g[-1] + (b - n) * (g[-1] - g[-1 - k]) / k, y)


def heard_shift(x, notes, grid, per):
    """악보의 음표 [(시작 박, 끝 박, 음)]가 실제로 들리는 자리가 격자에서 몇 박 밀려 있는지. 뚜렷하지 않으면 0.
    화음은 마디 안에서 잘 안 바뀌어 follow()가 반 마디를 헷갈릴 때가 있다. 음이 시작될 때 그 높이의 세기가 커지는 자리를 찾는다"""
    if len(notes) < 12:
        return 0
    mono = resample_poly(x.mean(1), 1, SR // LR).astype(np.float32)
    f, t, Z = stft(mono, LR, nperseg=2048, noverlap=2048 - 220, boundary=None, padded=False)
    M = np.log1p(200 * np.abs(Z))
    M -= np.median(M, 0)

    def row(k):
        return M[[int(round(440 * 2 ** ((k - 69) / 12) * h / f[1])) for h in (1, 2, 3, 4)]].mean(0)
    R = {}
    for k in {n[2] for n in notes}:
        R[k] = np.concatenate([[0], np.cumsum(row(k) - (row(k - 2) + row(k + 2)) / 2)])   # 옆 음보다 센 만큼. 누적합

    def score(s):
        v = []
        for a, _, k in notes:
            q = float(along(grid, a + s))
            if .2 < q < t[-1] - .2:
                i = np.searchsorted(t, [q - .14, q - .02, q + .02, q + .14])
                c = R[k][i]
                v.append((c[3] - c[2]) / (i[3] - i[2]) - (c[1] - c[0]) / (i[1] - i[0]))
        return float(np.mean(v)) if len(v) > .6 * len(notes) else -9.
    S = {s: max(score(s + d) for d in (-.06, 0, .06)) for s in range(-2 * per, 2 * per + 1)}
    b = max(S, key=S.get)
    rest = np.array([v for s, v in S.items() if s != b and v > -9])
    return b if b and S[b] > rest.mean() + 3 * rest.std() and S[b] > 1.3 * max(rest.max(), 0) else 0


def look(mono, C, t, grid, per, n):
    """마디마다 화음 모양(12)과 다섯 대역의 크기(dB). 구간을 나눌 때 쓴다"""
    f, u, Z = stft(mono, LR, nperseg=1024, noverlap=512, boundary=None, padded=False)
    P = np.abs(Z) ** 2
    P = np.array([P[(f >= lo) & (f < hi)].sum(0) for lo, hi in ((30, 150), (150, 500), (500, 1500), (1500, 4000), (4000, LR / 2))])
    F, E = np.zeros((n, 12)), np.full((n, 5), -100.)
    for i in range(n):
        a, b = grid[i * per], grid[(i + 1) * per]
        z, w = (t >= a) & (t < b), (u >= a) & (u < b)
        if z.any():
            c = C[:, z].mean(1)
            F[i] = np.sqrt(c / (c.sum() + 1e-9))
        if w.any():
            E[i] = 10 * np.log10(P[:, w].mean(1) + 1e-10)
    return F, E


def sections(level, F, E, fixed=(), cut=1.3, cap=2., chord=2.2, same=.33, odd=.85, four=.4, least=1.):
    """마디마다의 크기와 화음으로 곡을 구간으로 나눈다. 반환: [시작 마디, 끝 마디, 크기]

    구간 안에서는 악기 구성(대역별 크기)이 고르고 화음이 4마디마다 되풀이된다고 보고, 가장 잘 맞는 나눔을 찾는다.
    길이는 4마디의 배수일 때가 많다. 짧은 전주(2마디)도 찾고, 소리가 나기 전의 빈 마디는 따로 둔다.
    fixed: 악보에 적혀 있어 반드시 나눌 마디. 이때 16마디가 넘는 구간만 더 나눈다"""
    L, n = np.asarray(level, float), len(level)
    ref, lead = np.percentile(L, 60), 0
    while lead < min(4, n - 8) and L[lead] < ref - 25:
        lead += 1
    m = n - lead
    fixed = sorted({k - lead for k in fixed if 0 < k - lead < m})
    X = np.column_stack([L, E])[lead:]
    noise = np.maximum(1.05 * np.median(np.abs(np.diff(X, axis=0)), 0), least) if m > 1 else least
    Y = np.maximum(X, np.concatenate([[ref - 30], E.max(0) - 45]))
    Y = median_filter(Y, (3, 1), mode="nearest") / noise          # 한 마디만 튀는 것(드럼 채우기)은 무시한다
    s1, s2 = (np.vstack([np.zeros(6), np.cumsum(Q, 0)]) for Q in (Y, Y * Y))
    G = F[lead:]
    away = np.zeros(m)                                            # 4마디 뒤와 화음이 다르면 +, 같으면 -
    if m > 4:
        gap = np.linalg.norm(G[:-4] - G[4:], axis=1)
        usual = max(same, float(np.median(gap)))                  # 화음이 4마디마다 되풀이되지 않는 곡은 그 곡의 보통 차이와 견준다
        away[:m - 4] = np.minimum(gap, 2 * usual) - usual
    away = np.concatenate([[0], np.cumsum(away)])
    walls = [0, *fixed, m]
    best, prev = np.full(m + 1, np.inf), np.zeros(m + 1, int)
    best[0] = 0
    for b in range(1, m + 1):
        a = np.arange(b)
        size = b - a
        v = np.minimum(s2[b] - s2[a] - (s1[b] - s1[a]) ** 2 / size[:, None], cap * cap * size[:, None]).sum(1) / 12
        v += chord * (away[np.maximum(b - 4, a)] - away[a])
        edge = (a == 0) | (b == m)
        v += np.where(size % 4 == 0, four * (size == 4), np.where(size % 2 == 0, odd, 2 * odd)) * np.where(edge, .5, 1)
        v[(size < 2) | ((size < 4) & ~edge)] += 50
        for lo, hi in zip(walls, walls[1:]) if fixed else ():
            if lo < b <= hi:
                v[a < lo] = np.inf                                # 악보에 적힌 경계는 건너뛰지 않는다
                if hi - lo <= 16 and b < hi:
                    v[:] = np.inf
                elif a[0] <= lo:
                    v[lo] = min(v[lo], 40)
        v += best[a] + cut
        prev[b] = np.argmin(v)
        best[b] = v[prev[b]]
    cuts = [m]
    while cuts[-1]:
        cuts.append(int(prev[cuts[-1]]))
    cuts = ([0] if lead else []) + [c + lead for c in cuts[::-1]]
    return [(a, b, float(np.median(L[a:b]))) for a, b in zip(cuts, cuts[1:])]
