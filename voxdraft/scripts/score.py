"""ABC 악보(ACE Music V1 Flash, YuE2 형식): 노래(Vocal)·악기(Ins) 두 성부, 화음 이름은 노래 쪽. 가사는 없다."""
import re
import numpy as np
import lyrics as L

TPQ = 480
SHARPS = {"C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5, "F#": 6, "C#": 7, "F": -1, "Bb": -2, "Eb": -3, "Ab": -4, "Db": -5, "Gb": -6, "Cb": -7, "G#": 8, "D#": 9, "A#": 10}
BASE = dict(C=0, D=2, E=4, F=5, G=7, A=9, B=11)
TOK = re.compile(r'"([^"]*)"|(Z)(\d*)|(\^\^|__|[\^_=])?([A-Ga-gzx])([,\']*)(\d*/*\d*)(-?)|(\|)|\[([A-Za-z]):([^\]]*)\]')


class ScoreError(ValueError):
    pass


def _sig(k):
    m = re.match(r"\s*([A-G][#b]?)\s*(m(?!aj|ix)|min|aeo)?", k)
    if not m:
        return {}, 0
    f = SHARPS[m[1]] - (3 if m[2] else 0)
    d = {("FCGDAEB" if f > 0 else "BEADGCF")[i % 7]: (1 if f > 0 else -1) for i in range(min(abs(f), 7))}
    return d, (f * 7) % 12                                        # 장조 으뜸음


def read(text):
    if not re.search(r"^K:", text, re.M):
        raise ScoreError("ABC 악보가 아닙니다")
    bar, per, unit, bpm, K, key = 4 * TPQ, 4, 1 / 8, 120., {}, 0
    v, pos, out, ch, secs, tie, keys = None, {}, {}, [], [], {}, []

    def field(a, b):
        nonlocal bar, per, unit, bpm, K, key, v
        try:
            if a == "L":
                n, d = b.split("/")
                unit = int(n) / int(d)
            elif a == "M" and "/" in b:
                n, d = b.split("/")
                per, bar = int(n), int(4 * TPQ * int(n) / int(d))
            elif a == "Q":
                bpm = float(b.split("=")[-1])
            elif a == "K":
                K, key = _sig(b)
                keys.append((pos.get("Vocal", 0), key))
            elif a == "V":
                v = b.split()[0]
                pos.setdefault(v, 0)
                out.setdefault(v, [])
        except (ValueError, IndexError):
            raise ScoreError(f"악보의 {a}: 줄을 읽지 못했습니다: {b[:40]}")
    for ln in text.splitlines():
        ln = ln.strip()
        if ln.startswith("%"):
            if not ln.startswith("%%"):
                secs.append((max(pos.values(), default=0), ln[1:].strip().lower()))
            continue
        m = re.match(r"([A-Za-z]):\s*(.*)", ln)
        if m:
            field(*m.groups())
            continue
        if not ln:
            continue
        if v is None:
            field("V", "Vocal")
        acc = {}
        for q, z, zn, ac, nt, oc, du, td, br, fa, fb in TOK.findall(ln):
            if q:
                if v == "Vocal" and q[0] not in "^_<>@":
                    ch.append((pos[v], q))
            elif br:
                acc = {}
            elif fa:
                field(fa, fb)
            elif z:
                pos[v] += bar * int(zn or 1)
                tie[v] = None
            elif nt:
                a, _, b = du.partition("/")
                f = (int(a) if a else 1) / ((int(b.strip("/")) if b.strip("/") else 2 ** du.count("/")) if "/" in du else 1)
                d = int(round(unit * f * 4 * TPQ))
                if nt in "zx":
                    tie[v] = None
                else:
                    o = nt.upper()
                    if ac:
                        acc[o, oc, nt] = {"^": 1, "_": -1, "=": 0, "^^": 2, "__": -2}[ac]
                    k = 60 + BASE[o] + 12 * nt.islower() + 12 * (oc.count("'") - oc.count(",")) + acc.get((o, oc, nt), K.get(o, 0))
                    if tie.get(v) == k and out[v]:
                        out[v][-1][1] += d
                    elif 0 <= k <= 127:
                        out[v].append([pos[v], pos[v] + d, k])
                    tie[v] = k if td else None
                pos[v] += d
    if not out:
        raise ScoreError("악보에 성부가 없습니다")
    return dict(bpm=bpm, per=per, bar=bar, vocal=out.get("Vocal") or [], ins=next((n for s, n in out.items() if s != "Vocal"), []), chords=ch, sections=secs, keys=keys, length=max(pos.values()))


def chord(name):
    """'Am7/G' -> (근음, 단조?)"""
    m = re.match(r"([A-G])([#b♯♭]?)(m(?!aj)|min|dim)?", name)
    return ((BASE[m[1]] + {"#": 1, "♯": 1, "b": -1, "♭": -1, "": 0}[m[2]]) % 12, bool(m[3])) if m else None


# ---------- 쓰기 ----------
def write(notes, harmony, bpm, per, bars, sections, vocal=True):
    """notes [시작, 끝, 음, ..], harmony 반 마디마다 dict(chord, key), sections {마디: 이름}"""
    ks = [h["key"] for h in harmony[:2 * bars]]
    key = max(set(ks), key=ks.count)
    flat = key in (1, 3, 5, 8, 10)
    nm = ("C Db D Eb E F Gb G Ab A Bb B" if flat else "C C# D Eb E F F# G Ab A Bb B").split()[key]
    K, _ = _sig(nm)
    bt, half = per * TPQ, per * TPQ // 2
    U = 60 if per % 2 == 0 else 30
    N = sorted(n[:3] for n in notes) if vocal else []

    def spell(k):
        for s, p in BASE.items():
            if (p + K.get(s, 0)) % 12 == k % 12:
                a, base = "", p + K.get(s, 0)
                break
        else:
            s = next((s for s, p in BASE.items() if p == k % 12), None)
            a, base = ("=", BASE[s]) if s else (None, 0)
            if not s:
                s = next(s for s, p in BASE.items() if (p - 1) % 12 == k % 12) if flat else next(s for s, p in BASE.items() if (p + 1) % 12 == k % 12)
                a, base = ("_", BASE[s] - 1) if flat else ("^", BASE[s] + 1)
        o = (k - 60 - base) // 12
        return a + (s if o <= 0 else s.lower()) + ("," * -o if o < 0 else "'" * (o - 1))
    o = [f'X:1\nT:\nM:{per}/4\nL:1/{1920 // U}\nQ:1/4={bpm}\nV: Vocal clef=treble name="Vocal Melody" snm="Vocal"\nV: Ins clef=treble name="Ins Melody" snm="Inst."\nK:{nm}']
    b = 0
    while b < bars:
        n = 1
        while n < 4 and b + n < bars and b + n + 1 not in sections:
            n += 1
        if b + 1 in sections:
            o.append("% " + sections[b + 1])
        line, i = "", 0
        for m in range(b, b + n):
            p, e, last = m * bt, (m + 1) * bt, None
            cut = sorted({p, e, p + half} | {x for s, t, _ in N for x in (s, t) if p < x < e})
            for s, t in zip(cut, cut[1:]):
                if s in (p, p + half):
                    c = harmony[min(s // half, len(harmony) - 1)]["chord"]
                    if c != last:
                        line += f'"{c}"'
                        last = c
                x = next((x for x in N if x[0] <= s < x[1]), None)
                line += (spell(x[2]) if x else "z") + str((t - s) // U) + ("-" if x and x[1] > t else "")
            line += "|"
        o += ["V: Vocal", line, "V: Ins", f"Z{n}|"]
        b += n
    return "\n".join(o) + "\n"


# ---------- 가사를 음표에 ----------
def mute(text):
    """노래 성부의 음표를 쉼표로 바꾼 반주용 악보. 악기 성부와 화음 이름은 그대로 둔다"""
    out, v = [], "Vocal"
    for l in text.splitlines():
        m = re.match(r"\s*V:\s*(\w+)", l)
        if m:
            v = m[1]
        elif not re.match(r"\s*(%|[A-Za-z]:)", l) and v.lower().startswith("voc"):
            q = l.split('"')                                       # 홀수 번째는 화음 이름
            q[::2] = [re.sub(r"(\^\^|__|[\^_=])?[A-Ga-g][,']*(\d*/*\d*)-?", r"z\2", re.sub(r"[()]", "", s)) for s in q[::2]]
            l = '"'.join(q)
        out.append(l)
    return "\n".join(out) + "\n"


def _vowel(c):
    """'랑' -> '아': 한 글자를 여러 음으로 끌 때 이어지는 음에 넣는다. 받침은 마지막 음으로 보낸다"""
    if not L.HAN.match(c):
        return c, c
    a, b, e = L.dec(c)
    last = {"ㅑ": "ㅏ", "ㅕ": "ㅓ", "ㅛ": "ㅗ", "ㅠ": "ㅜ", "ㅘ": "ㅏ", "ㅝ": "ㅓ", "ㅙ": "ㅐ", "ㅞ": "ㅔ", "ㅒ": "ㅐ", "ㅖ": "ㅔ", "ㅟ": "ㅣ", "ㅢ": "ㅣ"}.get(b, b)
    return L.enc([a, b, ""]), L.enc(["ㅇ", last, e])


def fit_line(N, syl):
    """한 줄의 음표 N에 음절을 붙인다 -> [[시작, 끝, 음, 글자]], 끈 음 수, 쪼갠 수"""
    N = [list(x[:3]) for x in N]
    split = 0
    while len(N) < len(syl):                                      # 음표가 모자라면 가장 긴 음을 나눈다
        i = max(range(len(N)), key=lambda j: N[j][1] - N[j][0])
        a, b, k = N[i]
        h = a + max(60, (b - a) // 2 // 120 * 120)
        if h >= b:
            break
        N[i:i + 1] = [[a, h, k], [h, b, k]]
        split += 1
    m, n = len(N), min(len(syl), len(N))
    INF = 1e9
    C = np.full((m + 1, n + 1), INF)
    C[0, 0] = 0
    B = np.zeros((m + 1, n + 1), bool)
    for i in range(m):
        a, b, k = N[i]
        gap = a - N[i - 1][1] if i else 99
        weak = 0 if a % TPQ == 0 else .3 if a % 240 == 0 else .5
        for j in range(n + 1):
            if C[i, j] >= INF:
                continue
            if j < n and C[i, j] + (weak if m > n else 0) < C[i + 1, j + 1]:      # 새 음절
                C[i + 1, j + 1] = C[i, j] + (weak if m > n else 0)
                B[i + 1, j + 1] = True
            if j and i:                                           # 앞 음절을 이어서
                c = (3 if gap > 30 else 0) + (.4 if not weak else 0) + (.5 if b - a > 360 else 0) - (.35 if syl[j - 1][2] else 0) + (.6 if k == N[i - 1][2] else 0)
                if C[i, j] + c < C[i + 1, j]:
                    C[i + 1, j] = C[i, j] + c
                    B[i + 1, j] = False
    new, j = [], n
    for i in range(m, 0, -1):
        new.append(bool(B[i, j]))
        j -= new[-1]
    new = new[::-1]
    out, j = [], -1
    for x, s in zip(N, new):
        if s:
            j += 1
            out.append(x + [syl[j][0]])
        elif out[-1][2] == x[2] and out[-1][1] == x[0]:         # 같은 높이로 끄는 음은 하나로 합친다(짧게 끊기지 않게)
            out[-1][1] = x[1]
        else:
            head, tail = _vowel(out[-1][3])
            if L.HAN.match(tail):
                out[-1][3] = head
            out.append(x + [tail])
    return out, m - n, split


def assign(notes, rows, sections=()):
    """가사 줄마다 음표 묶음을 정한다. rows: [(음절들, 구간 첫 줄?)]. 반환: 줄마다 (시작 번호, 끝 번호), 버린 음표 수"""
    m, n = len(notes), len(rows)
    st = [s for s, _ in sections]
    gap = [4 * TPQ] + [notes[i][0] - notes[i - 1][1] for i in range(1, m)] + [4 * TPQ]
    br = [0 if g >= TPQ else .5 if g >= 240 else 1.6 if g >= 120 else 2.6 for g in gap]
    edge = lambda i: any((notes[i - 1][0] if i else -1) < s <= notes[i][0] + 240 for s in st)
    C = np.full((n + 1, m + 1), 1e9)
    B = {}
    C[0] = [.8 * i for i in range(m + 1)]
    for r in range(1, n + 1):
        c, first = len(rows[r - 1][0]), rows[r - 1][1]
        lo, hi = max(1, int(c * .5)), int(c * 2.2) + 3
        skip = C[r - 1].copy()                                    # 줄 사이에서 버리는 음표
        frm = list(range(m + 1))
        for i in range(1, m + 1):
            if skip[i - 1] + .8 < skip[i]:
                skip[i], frm[i] = skip[i - 1] + .8, frm[i - 1]
        for a in range(m):
            if skip[a] >= 1e9:
                continue
            s = skip[a] + br[a] + (1.5 if first and st and not edge(a) else 0)
            for b in range(a + lo, min(m, a + hi) + 1):
                inner = sum(x >= TPQ for x in gap[a + 1:b]) * .7
                q = s + inner + .55 * max(0, b - a - c) + 1.1 * max(0, c - b + a)
                if q < C[r, b]:
                    C[r, b] = q
                    B[r, b] = (a, frm[a])
    end = int(np.argmin(C[n] + .8 * (m - np.arange(m + 1))))
    if C[n, end] >= 1e9:
        raise ScoreError(f"악보의 노래 음표({m}개)가 가사({sum(len(r[0]) for r in rows)}음절)보다 너무 적습니다")
    out, b = [], end
    for r in range(n, 0, -1):
        a, p = B[r, b]
        out.append((a, b))
        b = p
    out = out[::-1]
    return out, m - sum(b - a for a, b in out)
