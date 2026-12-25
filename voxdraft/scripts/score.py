"""ABC 악보(ACE Music V1 Flash, YuE2 형식): 노래(Vocal)·악기(Ins) 두 성부, 화음 이름은 노래 쪽. 가사는 없다."""
import re
from fractions import Fraction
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
def _key_name(key):
    return ("C Db D Eb E F Gb G Ab A Bb B" if key in (1, 3, 5, 8, 10) else "C C# D Eb E F F# G Ab A Bb B").split()[key]


def write(notes, harmony, bpm, per, bars, sections, vocal=True):
    """notes [시작, 끝, 음, ..], harmony 반 마디마다 dict(chord, key), sections {마디: 이름}"""
    ks = [h["key"] for h in harmony[:2 * bars]]
    key = max(set(ks), key=ks.count)
    flat = key in (1, 3, 5, 8, 10)
    nm = _key_name(key)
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
        line = ""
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


# ---------- 반주용 악보 ----------
def shorten(text, seconds):
    """악보를 정한 길이에 맞게 줄인다. 앞에서부터 마디째로 남기고 으뜸화음을 길게 눌러 끝낸다.

    Flash는 100초보다 짧은 길이를 부탁해도 악보는 1분 넘게 쓰고 소리만 자른다(30초 -> 65~68초, 7.3초 -> 105~109초).
    돌려주는 값: abc, bars(앞에서 남긴 마디 수. 0이면 줄이지 않고 그대로), was(원래 길이, 초).
    """
    r = read(text)
    sec = lambda t: t / TPQ * 60 / r["bpm"]                       # noqa: E731
    same = dict(abc=text, bars=0, was=round(sec(r["length"]), 1))
    if same["was"] <= seconds * 1.03 + 0.5:                       # 이 정도는 Flash가 알아서 맞춘다
        return same
    head, body = re.match(r"(.*?^K:[^\n]*\n)(.*)", text, re.S | re.M).groups()
    rows, secs, v = {}, {}, None
    for l in map(str.strip, body.splitlines()):
        m = re.match(r"([A-Za-z]):\s*(\S+)", l)
        if m and m[1] == "V":
            v = rows.setdefault(m[2], [])
        elif m or re.search(r"\[[A-Za-z]:", l) or l and v is None and l[0] != "%":
            return same                                           # 도중에 조나 박자가 바뀌는 악보는 건드리지 않는다
        elif l.startswith("%"):
            secs[max(map(len, rows.values()), default=0)] = l
        elif l:
            for b in l.rstrip("|").split("|"):
                z = re.fullmatch(r"\s*Z(\d*)\s*", b)
                v += ["Z1"] * int(z[1] or 1) if z else [b]
    if "Vocal" not in rows or len(rows) != 2 or len({len(x) for x in rows.values()}) != 1:
        return same
    ins = next(k for k in rows if k != "Vocal")
    bar, unit, total = r["bar"], int(4 * TPQ * Fraction(re.search(r"^L:\s*(\S+)", head, re.M)[1])), len(rows[ins])
    heard = [sum(min(e, (i + 1) * bar) - max(s, i * bar) for s, e, _ in r["ins"] + r["vocal"] if s < (i + 1) * bar and e > i * bar) for i in range(total)]
    named = {s // bar for s, _ in r["chords"]}                    # 화음 이름이 적힌 마디
    skip = next((i for i, h in enumerate(heard) if (h >= bar / 2 if seconds < 20 else h or i in named)), 0)   # 빈 마디는 건너뛴다. 아주 짧은 곡은 선율이 나오는 마디부터
    at = lambda t: next((c for s, c in reversed(r["chords"]) if s <= t), None)               # noqa: E731
    K, _ = _sig(re.search(r"^K:(.*)$", head, re.M)[1])
    letter, acc, minor = re.match(r"^K:\s*([A-G])([#b]?)\s*(m(?!aj|ix)|min)?", head[head.rindex("K:"):]).groups()
    home = BASE[letter] + K.get(letter, 0)

    def worth(n):                                                 # 끝 화음 앞에서 끊기 좋은 자리인지
        c = chord(at((skip + n) * bar - 1) or "")
        pull = {7: 1.5, 5: .8, 2: .8}.get((c[0] - home) % 12, 0) if c else 0
        return pull + (1.5 if n % 4 == 0 else .7 if n % 2 == 0 else 0) - .6 * abs(seconds - sec(n * bar) - 2.2)
    most = min(total - skip, int((seconds - min(1.2, seconds / 4)) / sec(bar)))
    if most < 1:                                                  # 한 마디도 들어가지 않는다
        return same
    n = max((n for n in range(max(1, most - 3), most + 1) if n == most or seconds - sec(n * bar) <= 4.5), key=worth)
    end = skip + n
    held = max(1, -int(-((seconds - sec(n * bar)) / sec(bar) - .2) // 1))
    last = next((k for s, _, k in reversed(r["ins"]) if skip * bar <= s < end * bar), 72)
    k = home % 12 + 12 * round((last - home % 12) / 12)
    o = (k - 60 - home) // 12
    note = (letter if o <= 0 else letter.lower()) + ("," * -o if o < 0 else "'" * (o - 1)) + str(bar // unit)
    tonic = f'"{letter}{acc}{"m" if minor else ""}"'
    V, I = rows["Vocal"][skip:end], rows[ins][skip:end]
    if not V[0].lstrip().startswith('"'):                         # 첫 화음이 없으면 Flash가 그 마디를 건너뛴다
        c = at(skip * bar) or next((c for _, c in r["chords"]), None)
        V[0] = (f'"{c}"' if c else "") + (f"z{bar // unit}" if V[0] == "Z1" else V[0])
    I[-1] = re.sub(r"-\s*$", "", I[-1])                           # 다음 마디로 이어지던 음을 끊는다
    V += [f"{tonic}z{bar // unit}"] * held
    I += [note + "-"] * (held - 1) + [note]
    names = {max(0, b - skip): s for b, s in sorted(secs.items()) if b < end}
    names[n] = "% outro"
    out, b = [], 0
    while b < len(I):
        e = min([b + 4, len(I)] + [x for x in names if x > b])
        out += ([names[b]] if b in names else []) + ["V: Vocal", "|".join(V[b:e]) + "|", f"V: {ins}", "|".join(I[b:e]) + "|"]
        b = e
    return dict(same, abc=head + "\n".join(out) + "\n", bars=n)


def tones(name):
    """'Dm/F' -> 화음의 음 이름표(베이스부터) [2.., ...]. 읽지 못하는 이름이면 []"""
    c = chord(name)
    if not c:
        return []
    r, mi = c
    q, _, low = re.sub(r"^[A-G][#b♯♭]?", "", name).partition("/")
    third = 2 if "sus2" in q else 5 if "sus" in q else 3 if mi else 4
    fifth = 6 if re.match(r"dim|°|ø|o\d?$|m7?b5|m7?\(b5\)", q) else 8 if re.match(r"aug|\+", q) else 7
    L3 = [((r + s) % 12, (("CDEFGAB".index(name[0]) + n) % 7)) for s, n in ((0, 0), (third, 1 if third == 2 else 3 if third == 5 else 2), (fifth, 4))]
    m = re.match(r"([A-G])([#b♯♭]?)", low)
    if m:                                                         # 분수 화음은 베이스부터 쌓는다
        b = (BASE[m[1]] + {"": 0, "#": 1, "♯": 1}.get(m[2], -1)) % 12
        L3 = [(b, "CDEFGAB".index(m[1]))] + sorted((x for x in L3 if x[0] != b), key=lambda x: (x[0] - b) % 12)
    return L3


def harmony(name, key):
    """화음 이름과 조(장조 으뜸음) -> 멜로디를 만들 때 쓸 것. 읽지 못하는 이름이면 None
    tones 근음부터 세 음, more 화음에 더 든 음(7음, 6음, 베이스), scale 그 자리의 음계(조 밖의 화음이면 화음에 맞춰 바꾼다),
    avoid 화음의 음과 반음으로 붙어 부딪히는 음. 단, 화음에 든 음이라도 maj7의 근음은 7음과 부딪힌다"""
    top, _, low = name.partition("/")
    T = tones(top)
    if not T:
        return None
    r, l = T[0]
    if re.search(r"7|9|11|13", top):
        T.append(((r + (11 if re.search(r"maj|M|△", top) else 9 if "dim" in top else 10)) % 12, (l + 6) % 7))
    elif "6" in top:
        T.append(((r + 9) % 12, (l + 5) % 7))
    m = re.match(r"([A-G])([#b♯♭]?)", low)
    b = (BASE[m[1]] + {"": 0, "#": 1, "♯": 1}.get(m[2], -1)) % 12 if m else r
    if b not in [p for p, _ in T]:
        T.append((b, "CDEFGAB".index(m[1])))
    K, _ = _sig(_key_name(key))
    sc = {i: (BASE[c] + K.get(c, 0)) % 12 for i, c in enumerate("CDEFGAB")}
    for p, i in T:
        if p not in sc.values():
            sc[i] = p
    pc = [p for p, _ in T]
    scale = sorted(set(sc.values()))
    return dict(key=key, scale=scale, chord=name, tones=pc[:3], more=pc[3:], avoid=[p for p in scale if (p - 1) % 12 in pc])


def _arp(name, n):
    """화음을 n개 음으로 펼친다 -> [(음, 글자 번호)]. 노래와 겹치지 않게 C3 근처에서 시작한다"""
    T = tones(name)
    if not T:
        return []
    b = 48 + T[0][0]
    up = [(b + (p - T[0][0]) % 12, l) for p, l in T]
    pat = [0, 1, 2, 1] if len(up) == 3 else [0, 1, 2, 3]
    return [up[pat[i % 4]] for i in range(n)]


def mute(text):
    """반주용 악보: 노래는 쉼표로 비우고, 악기 성부의 빈 마디에는 화음을 펼친 음표를 넣는다.
    화음 이름만 두면 Flash가 조 밖의 화음을 다르게 연주한다. 이미 있는 악기 음표는 그대로 둔다"""
    ch = sorted(read(text)["chords"], key=lambda c: c[0])
    lead = ch[0][1] if ch and ch[0][0] else None                  # 첫 마디가 비면 Flash가 건너뛰므로 첫 화음으로 채운다
    if lead:
        ch.insert(0, (0, lead))
    out, v, ins, K, bar, unit, at = [], "Vocal", None, {}, 4 * TPQ, 240, 0

    def dur(t):
        f = Fraction(t, unit)
        return "" if f == 1 else str(f.numerator) if f.denominator == 1 else f"{f.numerator}/{f.denominator}"

    def ticks(s):
        a, _, b = s.partition("/")
        return int(unit * Fraction(int(a or 1), (int(b.strip("/")) if b.strip("/") else 2 ** s.count("/")) if "/" in s else 1))

    def spell(k, l):
        s = "CDEFGAB"[l]
        alt = (k - BASE[s] + 6) % 12 - 6
        o = (k - 60 - BASE[s] - alt) // 12
        a = "" if alt == K.get(s, 0) else {0: "=", 1: "^", -1: "_", 2: "^^", -2: "__"}[alt]
        return a + (s if o <= 0 else s.lower()) + ("," * -o if o < 0 else "'" * (o - 1))

    def fill(a, n):                                               # 악보의 a부터 n만큼(쉼표 마디 하나)
        line, acc = "", {}
        cut = sorted({a, a + n} | {t for t, _ in ch if a < t < a + n})
        for s, e in zip(cut, cut[1:]):
            c = next((c for t, c in reversed(ch) if t <= s), None)
            N = _arp(c, -(-(e - s) // 240)) if c else []
            if not N:
                line += "z" + dur(e - s)
            for i, (k, l) in enumerate(N):
                p = spell(k, l)
                body = p.lstrip("^_=")
                if acc.get(body, "") != p[:-len(body)]:           # 같은 마디 안의 앞선 임시표를 되돌린다
                    if p == body:
                        p = {0: "=", 1: "^", -1: "_"}[K.get("CDEFGAB"[l], 0)] + body
                    acc[body] = p[:-len(body)]
                line += p + dur(min(240, e - s - 240 * i))
        return line
    for l in text.splitlines():
        m = re.match(r"\s*([A-Za-z]):\s*(.*)", l)
        if m:
            a, b = m.groups()
            if a == "V":
                v = b.split()[0]
                if ins is None and not v.lower().startswith("voc"):
                    ins = v
            elif a == "L":
                unit = int(4 * TPQ * Fraction(b.strip()))
            elif a == "M" and "/" in b:
                bar = int(4 * TPQ * Fraction(b.strip()))
            elif a == "K":
                K = _sig(b)[0]
        elif l.strip() and not re.match(r"\s*%", l):
            if v.lower().startswith("voc"):
                q = l.split('"')                                  # 홀수 번째는 화음 이름
                for i in range(0, len(q), 2):
                    s = re.sub(r"(\^\^|__|[\^_=])?[A-Ga-g][,']*(\d*/*\d*)-?", r"z\2", re.sub(r"[()]", "", q[i])) if "[" not in q[i] else q[i]
                    q[i] = re.sub(r"(?:z\d*/*\d*\s*){2,}", lambda m: "z" + dur(sum(ticks(x) for x in re.findall(r"z(\d*/*\d*)", m[0]))), s)
                l = (f'"{lead}"' if lead else "") + '"'.join(q)
                lead = None
            elif v == ins:
                new = []
                for b in l.strip().rstrip("|").split("|"):
                    z = re.fullmatch(r"\s*Z(\d*)\s*", b)
                    D = [bar] * int(z[1] or 1) if z else [sum(ticks(x) for x in re.findall(r"(?:[\^_=]*[A-Ga-g][,']*|[zx])(\d*/*\d*)", b))]
                    for n in D:
                        new.append(fill(at, n) if z or re.fullmatch(r"(?:\s*[zx]\d*/*\d*)+\s*", b) else b)
                        at += n
                l = "|".join(new) + "|"
        out.append(l)
    return "\n".join(out) + "\n"


# ---------- 가사를 음표에 ----------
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
