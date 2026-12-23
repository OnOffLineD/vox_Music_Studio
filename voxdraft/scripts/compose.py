"""가사 한 줄 -> 리듬(8분/16분 칸) -> 음높이. 같은 seed면 항상 같은 결과."""
import zlib
import numpy as np

TPQ = 480

# 안마다 다른 성격. center 음역 중심, arch 소절의 오르내림, same/leap 같은 음·도약의 비용, beat 센박 선호(작을수록 엇박)
STYLES = {
    "A": dict(label="기본", center=0, arch=5, same=.55, step=0, third=.35, leap=.9, beat=1.),
    "B": dict(label="잔잔", center=-2, arch=2.2, same=.12, step=0, third=.9, leap=2.6, beat=1.4),
    "C": dict(label="역동", center=1, arch=9, same=1.2, step=.1, third=.16, leap=.45, beat=.35),
}


def note_num(s):
    if isinstance(s, (int, float)):
        return int(s)
    import re
    m = re.fullmatch(r"([A-Ga-g])([#b]?)(-?\d)", s.strip())
    if not m:
        raise ValueError(s)
    return dict(C=0, D=2, E=4, F=5, G=7, A=9, B=11)[m[1].upper()] + {"#": 1, "b": -1, "": 0}[m[2]] + 12 * (int(m[3]) + 1)


def weight(s, per, div):
    """칸 s(한 박을 div로 나눔)의 약한 정도. 0이 가장 센 박"""
    bar = per * div
    s %= bar
    if s == 0:
        return 0.
    if per == 4 and s == bar // 2:
        return .5
    if s % div == 0:
        return 1.
    return 2. if s % (div // 2 or 1) == 0 and div > 2 else (2. if div == 2 else 3.)


def rhythm(syl, per, div, total, off, rng, noise, beat=1., short=1, breath=0):
    """syl: (표기, 첫, 끝, 늘임). 칸은 한 박을 div로 나눈 것이고 줄이 시작하는 마디의 첫 칸이 0.
    off 칸부터 부르고 total - breath 칸 전에 끝낸다. short: 한 음절에 주는 가장 짧은 칸 수(발음이 들릴 길이).
    반환 [(시작, 끝)] 또는 None(안 들어감)"""
    n = len(syl)
    end = total - breath
    if n == 0 or off + n * short > end:
        return None
    unit = max(short, div // 2 or 1)                          # 보통 음 길이: 8분음표, 빠른 곡이면 더 길게
    hold = [int(round(2 * unit * s[3])) for s in syl]
    hard = end - short                                        # 마지막 음이 시작할 수 있는 가장 늦은 칸
    soft = max(off, end - max(short, div))                    # 마지막 음은 한 박쯤 끌면 좋다
    room = (soft - off) / n
    J = rng.normal(0, noise, (n, total + 1)) if noise else np.zeros((n, total + 1))
    best = {off + s: (beat * weight(off + s, per, div) * .8 + 1.1 * s / unit + J[0, off + s], (off + s,)) for s in range(0, max(1, div))
            if off + s + (n - 1) * short <= hard}
    for k in range(1, n):
        nx = {}
        tgt = unit * (2 if syl[k - 1][2] and room > 1.3 * unit else 1) + hold[k - 1]
        for s, (c, p) in best.items():
            for g in range(short, max(short, 4 * unit + hold[k - 1]) + 1):
                t = s + g
                if t + (n - 1 - k) * short > hard:
                    break
                cc = c + .9 * abs(g - tgt) / unit + beat * (1. if syl[k][1] else .35) * weight(t, per, div) + J[k, t]
                if t not in nx or cc < nx[t][0]:
                    nx[t] = (cc, p + (t,))
        best = nx
        if not best:
            return None
    want = off + (soft - off) * .85
    c, p = min((c + .22 * abs(s - want) / unit + 2.5 * max(0, s - soft) / unit, p) for s, (c, p) in best.items())
    ends = [min(p[i + 1], p[i] + max(short, (2 * unit if not syl[i][2] else 4 * unit) + hold[i])) for i in range(n - 1)]
    ends.append(min(end, p[-1] + (4 * unit + hold[-1])))
    return list(zip(p, ends))


def ease(notes, least):
    """least 틱보다 짧은 음을 붙어 있는 이웃 음이나 쉼표에서 시간을 빌려 늘린다.
    notes: 시작 순으로 정렬된 [[시작, 끝, 음, 글자], ...], 그 자리에서 고친다. 반환: 그래도 짧은 음 수"""
    left = 0
    for i, x in enumerate(notes):
        need = least - (x[1] - x[0])
        if need <= 0:
            continue
        nx = notes[i + 1] if i + 1 < len(notes) else None
        pv = notes[i - 1] if i else None
        take = min(need, max(0, nx[0] - x[1]) if nx else need)   # 뒤의 쉼표
        x[1] += take
        need -= take
        if need > 0 and nx and nx[0] == x[1] and nx[1] - nx[0] - need >= least:   # 뒤 음을 조금 늦춘다
            nx[0] += need
            x[1] += need
            need = 0
        if need > 0 and pv:                                      # 앞 쉼표, 그래도 모자라면 앞 음을 조금 줄인다
            take = min(need, max(0, x[0] - pv[1]))
            x[0] -= take
            need -= take
            if need > 0 and pv[1] == x[0] and pv[1] - pv[0] - need >= least:
                pv[1] -= need
                x[0] -= need
                need = 0
        left += need > 0
    return left


def melody(ev, chord_at, lo, hi, shape, rng, noise, prev=None, close=False, per=4, div=2, style=STYLES["A"]):
    """ev: [(절대칸, 길이칸)]. chord_at(칸)->{'tones','scale'}. shape: (중심 이동, 아치 높이)"""
    P = np.arange(lo, hi + 1)
    mid = (lo + hi) / 2 - 1 + shape[0]
    n = len(ev)
    a, z = ev[0][0], ev[-1][0]
    U = np.zeros((n, len(P)))
    for i, (s, d) in enumerate(ev):
        h = chord_at(s)
        pos = (s - a) / max(1, z - a)
        tgt = np.clip(mid + shape[1] * np.sin(np.pi * min(1, pos * 1.05)), lo + 2, hi - 1)
        w = weight(s, per, div)
        strong = w < 1 or d >= 2 * div // 2 * 2 or i == n - 1
        for j, p in enumerate(P):
            pc = int(p) % 12
            u = 0 if pc in h["scale"] else 60
            if pc in h.get("more", ()):                      # 7음처럼 화음에 더 든 음(악보에서 읽은 화음에만 있다)
                u += .3
            elif pc not in h["tones"]:
                u += 3.2 if strong else .55
            elif strong and pc == h["tones"][0] and i < n - 1:
                u += .25
            if pc in h.get("avoid", ()):                     # 반주와 반음으로 부딪히는 음
                u += 1.5 if strong else .35
            if i == n - 1:
                u += 0 if (pc == h["tones"][0] if close else pc in h["tones"][1:]) else 1.2
            U[i, j] = u + .2 * abs(p - tgt)
    if noise:
        U += rng.normal(0, noise, U.shape)
    m = len(P)
    iv = P[None] - P[:, None]                                # [앞 음, 다음 음]
    ab = np.abs(iv)
    step = np.select([ab == 0, ab <= 2, ab <= 4, ab == 5, ab == 6, ab <= 7], [style["same"], style["step"], style["third"], style["leap"], 6, style["leap"] + .7], 5.)
    sg = np.sign(iv)
    # 상태 = (음, 직전 움직임 방향). 한두 음 사이를 계속 오가면 벌점, 큰 도약 뒤에는 되돌아오면 좋음
    c = np.full((3, m), 1e6)
    c[1] = U[0] + (.35 * step[np.clip(prev - lo, 0, m - 1)] if prev is not None else 0)
    back = []
    for i in range(1, n):
        nc, bk = np.full((3, m), 1e6), np.zeros((3, m, 2), int)
        for d in (-1, 0, 1):                                 # 새 움직임 방향
            T = np.stack([np.where(sg == d, c[e + 1][:, None] + step + (.55 if d * e < 0 else 0) + (.35 if d == 0 and e == 0 and i > 1 else 0), 1e6) for e in (-1, 0, 1)])
            f = T.reshape(3 * m, m)
            j = f.argmin(0)
            nc[d + 1] = f[j, np.arange(m)] + U[i]
            bk[d + 1] = np.stack([j // m, j % m], 1)
        back.append(bk)
        c = nc
    e, j = np.unravel_index(int(c.argmin()), c.shape)
    path = [int(j)]
    for bk in back[::-1]:
        e, j = bk[e, j]
        path.append(int(j))
    return [int(P[j]) for j in path[::-1]]


def rng_for(*key):
    return np.random.default_rng(zlib.crc32("|".join(map(str, key)).encode()))
