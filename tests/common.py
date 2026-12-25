"""시험에 함께 쓰는 것: 임시 폴더, 정답을 아는 곡 만들기. 사용자의 songs, vox_projects, Flash는 건드리지 않는다."""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
    os.environ.setdefault(k, "1")
import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
SR = 44100

VERSE = "# 절\n창문 너머 번지는 불빛\n조용히 하루를 접어 두고\n식어 버린 찻잔 옆에서\n오래된 노래를 듣는다\n"
CHORUS = "# 후렴\n멀리서 네가 불러도\n나는 여기 서 있을게\n바람이 지나간 자리에\n작은 꽃이 피어나\n"
LYRICS = {
    "보통": VERSE + "\n" + CHORUS + "\n" + VERSE.replace("창문", "골목") + "\n" + CHORUS,
    "빽빽": "# 절\n아무렇지 않은 척하며 걸어가는 이 밤거리의 끝에서\n수없이 많은 말들을 삼키고 또 삼켜 내던 나의 하루는\n\n"
          "# 후렴\n이제는 더 이상 뒤돌아보지 않고 앞만 보며 달려갈 거야\n누가 뭐라고 말해도 나는 내가 가고 싶은 길을 갈 거야",
    "짧음": "# 절\n밤이 와\n별이 져\n\n# 후렴\n기다려\n사랑해",
    "섞임": "Tonight 우리 둘이서\n24시간 내내 dancing\nOh, 멈추지 마~\n\n널 만날 거야, 좋아해!\nTonight 우리 둘이서",
}


def temp(name):
    """끝나면 지워지는 임시 폴더"""
    d = Path(tempfile.mkdtemp(prefix=f"studio_{name}_"))
    atexit.register(shutil.rmtree, d, True)
    return d


def long_score(bars=48, bpm=120, key="G", chords=("C", "D", "Em7", "Bm7")):
    """Flash가 쓴 것과 같은 꼴의 악보. 첫 마디는 쉬고 둘째 마디부터 선율이 나온다"""
    out = [f'X:1\nT:\nM:4/4\nL:1/16\nQ:1/4={bpm}\nV: Vocal clef=treble name="Vocal Melody" snm="Vocal"\nV: Ins clef=treble name="Ins Melody" snm="Inst."\nK:{key}']
    for b in range(0, bars, 4):
        out += {0: ["% intro"], bars // 2: ["% chorus"], bars - 4: ["% outro"]}.get(b, [])
        out += ["V: Vocal", "".join(f'"{c}"z16|' for c in chords), "V: Ins", ("Z1|" if not b else "g4a4b4d'4|") + "g2f2g4d'4g4|b4a4g4f4|a8-a8-|"]
    return "\n".join(out) + "\n"


def song(i, folder):
    """i번 합성곡. 빠르기, 조, 화음 진행, 전주 길이, 드럼이 번호마다 다르고 정답을 함께 돌려준다"""
    r = np.random.default_rng(1000 + i)
    bpm, per = float(r.integers(62, 172)), 3 if i % 8 == 7 else 4
    key, minor, intro = int(r.integers(12)), bool(r.integers(2)), int(r.choice([0, 2, 4, 8]))
    drums, beat = i % 4 != 3, 60 / bpm
    prog = [[0, 5, 3, 4], [0, 4, 5, 3], [5, 3, 0, 4], [0, 3, 4, 0]][int(r.integers(4))]
    off = float(r.uniform(0, .6))                          # 소리가 시작하기 전의 빈 시간(초)
    form = [f for f in (("intro", intro, .35), ("verse", 8, .6), ("chorus", 8, 1.), ("verse", 8, .6), ("chorus", 8, 1.), ("outro", 4, .35)) if f[1]]
    bars = sum(f[1] for f in form)
    x = np.zeros(int((off + bars * per * beat + 1.5) * SR))
    scale = [0, 2, 3, 5, 7, 8, 10] if minor else [0, 2, 4, 5, 7, 9, 11]
    chords, sections, bar = [], [], 0

    def span(at, dur):
        s = int(at * SR)
        return s, max(0, min(int(dur * SR), len(x) - s))

    def tone(at, dur, k, amp):
        s, m = span(at, dur)
        t = np.arange(m) / SR
        env = np.minimum(1, t / .008) * np.exp(-t * 2.2 / max(dur, .1)) * np.minimum(1, (m - np.arange(m)) / (.01 * SR))
        x[s:s + m] += amp * env * sum(h * np.sin(2 * np.pi * 440 * 2 ** ((k - 69) / 12) * (j + 1) * t) for j, h in enumerate((1, .5, .25, .12)))

    def kick(at, amp):
        s, m = span(at, .2)
        t = np.arange(m) / SR
        x[s:s + m] += amp * np.sin(2 * np.pi * (50 * t + 6 * (1 - np.exp(-t * 30)))) * np.exp(-t * 18)

    def noise(at, dur, amp, fall):
        s, m = span(at, dur)
        x[s:s + m] += amp * r.standard_normal(m) * np.exp(-np.arange(m) / SR * fall)

    for name, count, lv in form:
        sections.append((name, bar))
        for j in range(count):
            d = prog[j % 4]
            ch = [(key + scale[(d + z) % 7]) % 12 for z in (0, 2, 4)]
            chords.append(set(ch))
            t0 = off + (bar + j) * per * beat
            for q in ch:
                tone(t0, per * beat * .98, 60 + q, .10 * lv)
            for q in range(per):
                tone(t0 + q * beat, beat * .9, 36 + ch[0], (.22 if q in (0, 2) else .1) * lv)
            for q in range(per * 2):
                tone(t0 + q * beat / 2, beat * .5, 72 + ch[q % 3], .06 * lv)
            if drums and name not in ("intro", "outro"):
                for q in range(per):
                    if q % 2 == 0 if per == 4 else q == 0:
                        kick(t0 + q * beat, .5 * lv)
                    else:
                        noise(t0 + q * beat, .15, .22 * lv, 35)
                    for w in (0, .5):
                        noise(t0 + (q + w) * beat, .04, .07 * lv, 90)
        bar += count
    x += r.standard_normal(len(x)) * 1e-3
    f = Path(folder) / f"s{i}.wav"
    sf.write(str(f), (x / np.abs(x).max() * .9).astype(np.float32), SR)
    return dict(file=str(f), bpm=bpm, per=per, off=off, chords=chords, sections=sections, bars=bars, intro=intro, beat=beat, key=(key + 3 * minor) % 12)


FORMS = ["iVCVCo", "iVCVCbCo", "VCVCo", "iVCtVCo", "iVPCVPCo", "iVVCVCCo", "iVCtVCtCo", "VCVC", "iVCVCCo", "iCVCVCo"]
LINES = {"verse": VERSE, "chorus": CHORUS, "pre": "# 후렴 앞\n조금씩 가까워지는\n그날의 우리 둘\n",
         "bridge": "# 브리지\n아무도 모르게 울던 밤\n이제는 웃을 수 있어\n긴 겨울을 지나서\n다시 봄이 온다면\n"}


def varied(i, folder):
    """구성이 저마다 다른 합성곡. 전주 1~8마디, 간주와 브리지, 절과 비슷한 크기의 후렴, 마디마다 다른 세기, 앞의 빈 소리가 섞여 있다"""
    r = np.random.default_rng(77000 + i)
    bpm, per = float(r.integers(64, 168)), 4
    beat, form = 60 / bpm, FORMS[int(r.integers(len(FORMS)))]
    key, minor = int(r.integers(12)), r.random() < .5
    scale = [0, 2, 3, 5, 7, 8, 10] if minor else [0, 2, 4, 5, 7, 9, 11]
    progs = [[0, 5, 3, 4], [0, 4, 5, 3], [5, 3, 0, 4], [0, 3, 4, 0], [0, 2, 3, 4], [3, 4, 2, 5], [0, 0, 3, 4]]
    pv, pc, pb = (progs[int(q)] for q in r.integers(0, len(progs), 3))
    pc = pv if r.random() < .45 else pc
    gap = float(r.choice([.15, .3, .6, .9]))               # 후렴이 절보다 큰 정도
    intro, inter, outro = int(r.choice([1, 2, 2, 4, 4, 8])), int(r.choice([4, 4, 8, 2])), int(r.choice([2, 4, 8]))
    verse = int(r.choice([8, 8, 8, 16])) if form.count("V") <= 2 else 8
    off, silent = float(r.uniform(0, .7)), r.random() < .3
    off += int(silent) * per * beat * float(r.uniform(.3, 1.1))
    size = {"i": ("intro", intro), "V": ("verse", verse), "P": ("pre", 4), "C": ("chorus", 8), "t": ("inter", inter), "b": ("bridge", 8), "o": ("outro", outro)}
    parts = [size[c] for c in form]
    bars = sum(n for _, n in parts)
    x = np.zeros(int((off + bars * per * beat + 1.5) * SR))
    lv = {"intro": .45 + .3 * r.random(), "verse": .7, "pre": .7 + gap * .12, "chorus": .7 * (1 + gap), "inter": .5 + .4 * r.random(),
          "bridge": .55 + .3 * r.random(), "outro": .3 + .3 * r.random()}
    drum = {"intro": r.random() < .35, "verse": r.random() < .8, "pre": True, "chorus": True, "inter": r.random() < .6, "bridge": r.random() < .5, "outro": r.random() < .3}
    hat = {k: r.random() < .5 for k in lv}
    hat["chorus"] = True
    pad = {k: r.random() < .4 for k in lv}
    pad["chorus"], dry = r.random() < .8, r.random() < .2

    def span(at, dur):
        s = int(at * SR)
        return s, max(0, min(int(dur * SR), len(x) - s))

    def tone(at, dur, k, amp, harm):
        s, m = span(at, dur)
        t = np.arange(m) / SR
        env = np.minimum(1, t / .01) * np.exp(-t * 1.8 / max(dur, .1)) * np.minimum(1, (m - np.arange(m)) / (.01 * SR))
        x[s:s + m] += amp * env * sum(h * np.sin(2 * np.pi * 440 * 2 ** ((k - 69) / 12) * (j + 1) * t) for j, h in enumerate(harm))

    def noise(at, dur, amp, fall):
        s, m = span(at, dur)
        x[s:s + m] += amp * r.standard_normal(m) * np.exp(-np.arange(m) / SR * fall)

    def kick(at, amp):
        s, m = span(at, .2)
        t = np.arange(m) / SR
        x[s:s + m] += amp * np.sin(2 * np.pi * (50 * t + 6 * (1 - np.exp(-t * 30)))) * np.exp(-t * 18)

    chords, sections, bar = [], [], 0
    for name, count in parts:
        sections.append((name, bar))
        prog = pc if name == "chorus" else pb if name == "bridge" else pv
        for j in range(count):
            g = lv[name] * float(r.uniform(.88, 1.12))
            ch = [(key + scale[(prog[j % 4] + z) % 7]) % 12 for z in (0, 2, 4)]
            chords.append(set(ch))
            t0 = off + (bar + j) * per * beat
            for q in ch:
                tone(t0, per * beat * .97, 57 + (q - 9) % 12, .10 * g, (1, .5, .25, .12))
            if pad[name]:
                for q in ch:
                    tone(t0, per * beat * .99, 69 + (q - 9) % 12, .05 * g, (1, .3, .3, .2, .2, .1))
            for q in range(per):
                tone(t0 + q * beat, beat * .9, 36 + ch[0], (.2 if q % 2 == 0 else .08) * g, (1, .4, .1))
            for q in range(8):
                if r.random() < .7:
                    k = ch[int(r.integers(3))] if r.random() < .75 else (key + scale[int(r.integers(7))]) % 12
                    tone(t0 + q * beat / 2, beat * .5, 72 + k, .07 * g, (1, .4, .2))
            if drum[name] and not dry:
                for q in range(per):
                    if q % 2 == 0:
                        kick(t0 + q * beat, .4 * g)
                    else:
                        noise(t0 + q * beat, .15, .2 * g, 35)
                    if hat[name]:
                        for w in (0, .5):
                            noise(t0 + (q + w) * beat, .04, .07 * g, 90)
                if j == count - 1 and r.random() < .5:     # 다음 구간으로 넘어가는 드럼
                    for q in range(4):
                        noise(t0 + (2 + q / 2) * beat, .12, .18 * g, 40)
        bar += count
    x += r.standard_normal(len(x)) * float(r.choice([1e-4, 1e-3]))
    f = Path(folder) / f"v{i}.wav"
    sf.write(str(f), (x / np.abs(x).max() * .9).astype(np.float32), SR)
    ends = [b for _, b in sections[1:]] + [bars]
    lyrics = "\n".join(LINES[n] + (VERSE.split("\n", 1)[1] if n == "verse" and e - b == 16 else "") for (n, b), e in zip(sections, ends) if n in LINES)
    return dict(file=str(f), bpm=bpm, per=per, off=off, chords=chords, sections=sections, bars=bars, intro=intro, beat=beat, lyrics=lyrics)


def score_of(V, T, sections, name=lambda bar, chord: chord):
    """합성곡을 연주한 그대로 적은 악보(.abc). sections: {마디(1부터): 이름}. name으로 화음 이름을 바꿔 적을 수 있다"""
    names, notes, H = V.A.SHARP, [], []
    for b, ch in enumerate(T["chords"]):
        r = next(r for r in ch if {(r + 7) % 12} <= ch and ((r + 3) % 12 in ch or (r + 4) % 12 in ch))
        third = 3 if (r + 3) % 12 in ch else 4
        H += [dict(chord=name(b + 1, names[r] + ("m" if third == 3 else "")), key=T["key"])] * 2
        for q in range(T["per"] * 2):
            a = (b * T["per"] * 2 + q) * V.TPQ // 2
            notes.append([a, a + V.TPQ // 2, 72 + (r + (0, third, 7)[q % 3]) % 12, "라"])
    return V.score.write(notes, H, T["bpm"], T["per"], T["bars"], sections)


def tools():
    """voxdraft 모듈"""
    p = str(ROOT / "voxdraft" / "scripts")
    if p not in sys.path:
        sys.path.append(p)
    import voxdraft
    return voxdraft
