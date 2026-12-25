"""보컬 초안 계산: 정답을 아는 합성곡으로 박자, 화음, 구간, 가사 배치를 재고, 초안이 지켜야 할 것을 확인한다.

FLOOR는 2026-12-23에 잰 값이다. 고친 뒤 이보다 나빠지면 실패한다. 나아졌으면 값을 올려 적는다.
"""
import json
import os
import re
import shutil
import sys
import unittest
from multiprocessing import Pool

import numpy as np
import soundfile as sf

from common import LYRICS, long_score, score_of, song, temp, tools, varied

SONGS, VARIED = 40, 30
FLOOR = {"빠르기": 38, "첫 박": 40, "화음": 0.95, "구간을 찾은 비율": 0.99, "배치가 모두 맞은 곡": 35, "맞은 묶음": 140,
         "다양한 곡: 구간": 0.80, "다양한 곡: 배치가 모두 맞은 곡": 25, "다양한 곡: 맞은 묶음 비율": 0.93}

SAID = {  # 표준 발음과 같게 나오는 말. 띄어쓰기는 뺀다
    "꿈의 끝자락에서": "꾸믜끋짜라게서", "우리의 노래": "우리의노래", "의미 없는": "의미엄는", "같이 가자": "가치가자", "굳이": "구지", "좋아": "조아", "좋다": "조타", "않아": "아나",
    "많이": "마니", "싫어": "시러", "없어": "업써", "없는": "엄는", "값이": "갑씨", "삶을": "살믈", "읽어": "일거", "맑은": "말근", "넓은": "널븐", "밟아": "발바", "앉아": "안자",
    "핥아": "할타", "독립": "동닙", "국물": "궁물", "십년": "심년", "막내": "망내", "신라": "실라", "설날": "설랄", "연락": "열락", "못해": "모태", "축하해": "추카해", "입학": "이팍",
    "그렇게": "그러케", "어떻게": "어떠케", "놓고": "노코", "놓는": "논는", "쌓이는": "싸이는", "갈게": "갈께", "할게": "할께", "웃음": "우슴", "빛이": "비치", "꽃을": "꼬츨", "끝을": "끄틀",
    "끝이": "끄치", "밭이": "바치", "부엌에": "부어케", "무릎을": "무르플", "앞으로": "아프로", "젊은 날": "절믄날", "괜찮아": "괜차나", "옛날": "옌날", "맛있어": "마시써", "따뜻해": "따뜨태",
    "비슷하게": "비스타게", "약속해": "약쏘캐", "생각해": "생가캐", "깨끗하게": "깨끄타게", "옳은": "오른", "뚫고": "뚤코", "잃어버린": "이러버린", "잃고": "일코", "낮은": "나즌", "돌아가": "도라가",
}


def seconds(V, d, bar, beat=0):
    """마디와 박이 원래 소리의 몇 초인지. 1마디가 소리보다 앞에서 시작할 수 있다"""
    return float(V.A.along(np.asarray(d["grid"], float), (bar - 1) * d["per"] + beat))


def placed(V, d, T, out, lyrics):
    """자동으로 놓은 묶음의 마디(곡의 첫 마디가 0)"""
    text = V.tool_place(T["file"], lyrics, bpm=T["bpm"], beats_per_bar=T["per"], out_dir=out, name="x")[0]
    shift = round((seconds(V, d, 1) - T["off"]) / (T["per"] * T["beat"]))
    rows = V.L.parse(text)                                        # 줄 간격이 바뀌는 곳에도 위치가 적히므로 묶음의 첫 줄만 센다
    return [r["bar"] - 1 + shift for r in rows if r.get("part") or r.get("brk") or r is rows[0]]


def measure_varied(job):
    i, folder = job
    V = tools()
    T, out = varied(i, folder), os.path.join(folder, f"p{i}")
    d, _ = V.analysis(T["file"], T["bpm"], T["per"], out_dir=out, name="x")
    bar = T["per"] * T["beat"]
    found = [(seconds(V, d, a + 1) - T["off"]) / bar for a, _, _ in d["sections"][1:]]
    r = {"i": i, "구간": [any(abs(z - b) < .5 for z in found) for _, b in T["sections"][1:]], "놓은 곳": placed(V, d, T, out, T["lyrics"]),
         "정답": [b for n, b in T["sections"] if n in ("verse", "pre", "chorus", "bridge")]}
    text = V.tool_draft(T["file"], T["lyrics"], bpm=T["bpm"], out_dir=out, name="x", preview=False)
    L = V._open(os.path.join(out, "x"))[0]["lines"]
    r["너무 짧은 음"] = [l for l in text.splitlines() if "아주 짧은 음" in l or "안 들어감" in l]
    r["노래"] = ("".join(n[3] for l in L for n in l["notes"]), "".join(s for x in V.L.parse(T["lyrics"]) for s, *_ in V.L.syllables(x["text"])[0]))
    shutil.rmtree(out, True)
    os.remove(T["file"])
    return r


def measure(job):
    i, folder = job
    V = tools()
    T, out = song(i, folder), os.path.join(folder, f"o{i}")
    bar = T["per"] * T["beat"]
    d, _ = V.analysis(T["file"], None, T["per"], out_dir=out, name="x")
    r = {"i": i, "bpm": (T["bpm"], d["bpm"]), "빠르기": abs(d["bpm"] / T["bpm"] - 1) < .012, "drafts": {}}
    if not r["빠르기"]:                                    # 화면에서 BPM을 고쳐 넣은 것처럼 다시
        d, _ = V.analysis(T["file"], T["bpm"], T["per"], out_dir=out, name="x")
    at = (np.asarray(d["grid"])[::T["per"]][2:20] - T["off"]) / T["beat"]
    r["첫 박"] = bool(np.median(np.abs((at / T["per"] + .5) % 1 - .5)) < .06)
    half, ok = T["per"] / 2, []
    for j, h in enumerate(d["harmony"][:d["bars"] * 2]):
        b = int((seconds(V, d, j // 2 + 1, (j % 2 + .5) * half) - T["off"]) // bar)
        if 0 <= b < T["bars"]:
            ok.append(set(h["tones"]) == T["chords"][b])
    r["화음"] = float(np.mean(ok))
    found = [(seconds(V, d, a + 1) - T["off"]) / bar for a, _, _ in d["sections"][1:]]
    r["구간"] = float(np.mean([any(abs(z - b) <= 1 for z in found) for _, b in T["sections"][1:]]))
    if T["per"] == 4 and r["첫 박"]:
        r["놓은 곳"] = placed(V, d, T, out, LYRICS["보통"])
        r["정답"] = [b for n, b in T["sections"] if n in ("verse", "chorus")]
    if i < 8:
        for k, ly in LYRICS.items():
            V.tool_draft(T["file"], ly, variants=3, bpm=T["bpm"], beats_per_bar=T["per"], out_dir=out, name="x", preview=False)
            L = {v: V._open(os.path.join(out, f"x_{v}"))[0]["lines"] for v in "ABC"}
            N = {v: [n for l in L[v] for n in l["notes"]] for v in "ABC"}
            with open(os.path.join(out, "x_A.ufdata"), encoding="utf-8") as f:
                u = [[n["tickOn"], n["tickOff"], n["key"], n["lyric"]] for n in json.load(f)["project"]["tracks"][0]["notes"]]
            r["drafts"][k] = dict(
                sung="".join(n[3] for n in N["A"]), want="".join(s for x in V.L.parse(ly) for s, *_ in V.L.syllables(x["text"])[0]),
                overlap=max(sum(a[1] > b[0] for a, b in zip(X, X[1:])) for X in N.values()),
                shortest=min((n[1] - n[0]) * 60 / d["bpm"] / V.TPQ for X in N.values() for n in X),
                low=min(n[2] for X in N.values() for n in X), high=max(n[2] for X in N.values() for n in X),
                inside=max(X[-1][1] for X in N.values()) <= d["bars"] * T["per"] * V.TPQ,
                differ=min(float(np.mean([a[2] != b[2] for a, b in zip(N["A"], N[v])])) for v in "BC"), file=u == [list(n[:4]) for n in N["A"]])
    shutil.rmtree(out, True)
    os.remove(T["file"])
    return r


class Measured(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = str(temp("songs"))
        with Pool(max(1, min(10, (os.cpu_count() or 2) // 2))) as p:
            more = p.map_async(measure_varied, [(i, folder) for i in range(VARIED)], chunksize=1)
            cls.R = p.map(measure, [(i, folder) for i in range(SONGS)], chunksize=1)
            cls.more = more.get()
        cls.placed = [r for r in cls.R if "놓은 곳" in r]
        cls.got = {
            "빠르기": sum(r["빠르기"] for r in cls.R), "첫 박": sum(r["첫 박"] for r in cls.R), "화음": min(r["화음"] for r in cls.R),
            "구간을 찾은 비율": float(np.mean([r["구간"] for r in cls.R])), "배치가 모두 맞은 곡": sum(r["놓은 곳"] == r["정답"] for r in cls.placed),
            "맞은 묶음": sum(a == b for r in cls.placed for a, b in zip(r["놓은 곳"], r["정답"])),
            "다양한 곡: 구간": float(np.mean([q for r in cls.more for q in r["구간"]])),
            "다양한 곡: 배치가 모두 맞은 곡": sum(r["놓은 곳"] == r["정답"] for r in cls.more),
            "다양한 곡: 맞은 묶음 비율": sum(a == b for r in cls.more for a, b in zip(r["놓은 곳"], r["정답"])) / sum(len(r["정답"]) for r in cls.more),
        }
        print("\n잰 값: " + ", ".join(f"{k} {v:.2f}" if isinstance(v, float) else f"{k} {v}" for k, v in cls.got.items())
              + f" (합성 {SONGS}곡, 배치는 {len(cls.placed)}곡 {len(cls.placed) * 4}묶음. 다양한 곡 {VARIED}곡)", file=sys.stderr)

    def test_not_worse_than_before(self):
        for k, floor in FLOOR.items():
            with self.subTest(k):
                self.assertGreaterEqual(self.got[k], floor)

    def each(self, check):
        """모든 초안에 대해 확인한다"""
        self.assertTrue(any(r["drafts"] for r in self.R))
        for r in self.R:
            for k, x in r["drafts"].items():
                with self.subTest(song=r["i"], lyrics=k):
                    check(x)

    def test_every_syllable_is_sung_once(self):
        self.each(lambda x: self.assertEqual(x["sung"], x["want"]))

    def test_notes_do_not_overlap_or_leave_the_song(self):
        self.each(lambda x: self.assertEqual((x["overlap"], x["inside"]), (0, True)))

    def test_notes_are_long_enough(self):
        self.each(lambda x: self.assertGreaterEqual(x["shortest"], .195))

    def test_notes_stay_in_range(self):
        self.each(lambda x: self.assertTrue(60 <= x["low"] and x["high"] <= 74, (x["low"], x["high"])))

    def test_three_choices_differ(self):
        self.each(lambda x: self.assertGreater(x["differ"], 0))

    def test_ufdata_matches_draft(self):
        self.each(lambda x: self.assertTrue(x["file"]))

    def test_varied_songs_keep_every_syllable(self):
        for r in self.more:
            with self.subTest(song=r["i"]):
                self.assertEqual(*r["노래"])
                self.assertEqual(r["너무 짧은 음"], [])


class Short(unittest.TestCase):
    """Flash는 짧은 길이를 부탁해도 긴 악보를 쓴다. 앞을 남기고 으뜸화음으로 끝낸다"""
    def test_fits_any_length(self):
        S = tools().score
        for key, home in (("G", 7), ("Em", 4), ("Bbm", 10), ("F#", 6)):
            for bpm in (70, 97, 120, 160):
                t = long_score(bpm=bpm, key=key)
                for sec in (5, 7.3, 15, 30, 60):
                    with self.subTest(key=key, bpm=bpm, sec=sec):
                        r = S.shorten(t, sec)
                        s, bar = S.read(r["abc"]), 240 / bpm
                        self.assertGreaterEqual(s["length"] / S.TPQ * 60 / bpm, sec - bar / 4)
                        self.assertLess(s["length"] / S.TPQ * 60 / bpm, sec + bar)
                        end = r["bars"] * s["bar"]
                        self.assertEqual((s["ins"][-1][:2], s["ins"][-1][2] % 12), ([end, s["length"]], home))
                        self.assertEqual((s["chords"][0][0], S.chord(s["chords"][-1][1])), (0, (home, key.endswith("m"))))
                        self.assertGreater(sec - end / S.TPQ * 60 / bpm, 0.8)        # 끝 화음이 울릴 시간

    def test_leaves_what_it_cannot_shorten(self):
        S = tools().score
        t = long_score(bpm=60)
        self.assertEqual(S.shorten(t, 190), dict(abc=t, bars=0, was=192.0))          # 이미 맞는 길이
        self.assertEqual(S.shorten(t, 3)["bars"], 0)                                 # 한 마디가 4초
        odd = t.replace("% chorus", "M:3/4\n% chorus")
        self.assertEqual(S.shorten(odd, 30), dict(abc=odd, bars=0, was=S.shorten(odd, 30)["was"]))


class Score(unittest.TestCase):
    """Flash 곡은 악보에 적힌 구간과 화음을 쓴다"""
    def setUp(self):
        self.V, self.d = tools(), temp("score")
        self.T = song(4, self.d)
        self.abc = os.path.splitext(self.T["file"])[0] + ".abc"
        self.marks = {1: "intro", 13: "verse", 21: "chorus", 29: "interlude"}   # 소리와 일부러 다르게

    def read(self, name="x"):
        d, fa = self.V.analysis(self.T["file"], self.T["bpm"], out_dir=str(self.d / "o"), name=name)
        return d, fa, [(a + 1, n) for (a, _, _), n in zip(d["sections"], d["names"])]

    def write(self, sections, **kw):
        with open(self.abc, "w", encoding="utf-8") as f:
            f.write(score_of(self.V, self.T, sections, **kw))

    def chords(self, d):
        """곡의 마디(1부터)마다 앞 반 마디의 화음"""
        shift = round((self.T["off"] - seconds(self.V, d, 1)) / (4 * self.T["beat"]))
        return {b: d["harmony"][2 * (b - 1 + shift)] for b in range(1, self.T["bars"])}

    def test_sections_and_placement_follow_the_score(self):
        self.write(self.marks)
        d, _, got = self.read()
        shift = round((self.T["off"] - seconds(self.V, d, 1)) / (4 * self.T["beat"]))
        first = {n: b for b, n in reversed(got)}
        self.assertEqual({n: b - shift for n, b in first.items() if n != "intro"}, {"verse": 13, "chorus": 21, "interlude": 29})
        text = self.V.tool_place(self.T["file"], LYRICS["짧음"], bpm=self.T["bpm"], out_dir=str(self.d / "o"), name="x")[0]
        self.assertEqual([int(q) - shift for q in re.findall(r"^\[(\d+)", text, re.M)], [13, 21])

    def test_chords_follow_the_score(self):
        self.write(self.marks, name=lambda b, c: c + ("7" if c.endswith("m") else "maj7"))
        for b, h in self.chords(self.read()[0]).items():
            self.assertEqual((set(h["tones"]), len(h["more"]), h["chord"][-1]), (self.T["chords"][b - 1], 1, "7"), b)
            self.assertEqual(h["key"], self.T["key"])

    def test_sound_wins_where_it_was_played_differently(self):
        half = {n: self.V.A.SHARP[(i + 6) % 12] for i, n in enumerate(self.V.A.SHARP)}
        self.write(self.marks, name=lambda b, c: half[c.rstrip("m")] + c[len(c.rstrip("m")):] if 17 <= b <= 20 else c)
        for b, h in self.chords(self.read()[0]).items():
            self.assertEqual(set(h["tones"]), self.T["chords"][b - 1], b)

    def test_score_of_another_song_is_ignored(self):
        alone = self.read("a")[0]
        other = dict(self.T, chords=[{(p + 1) % 12 for p in c} for c in self.T["chords"]], key=(self.T["key"] + 1) % 12)
        for i, text in enumerate(("망가진 악보", score_of(self.V, other, self.marks))):
            with open(self.abc, "w", encoding="utf-8") as f:
                f.write(text)
            d, _, got = self.read(f"b{i}")
            self.assertEqual({n for _, n in got}, {None})
            self.assertEqual(d["harmony"], alone["harmony"])

    def test_melody_follows_a_chord_outside_the_key(self):
        """A단조의 E7에서는 솔 대신 솔#을 쓰고, 화음과 반음으로 붙는 음에 오래 머물지 않는다"""
        d, fa, _ = self.read()
        h = dict(self.V.score.harmony("E7", 0), heard=True)
        self.assertEqual((h["tones"], h["more"], h["avoid"]), ([4, 8, 11], [2], [0, 5, 9]))
        share = {}
        for rule in (True, False):
            self.V._keep(fa, dict(d, harmony=[h if rule else dict(h, avoid=[])] * len(d["harmony"])))
            self.V.tool_draft(self.T["file"], LYRICS["보통"], bpm=self.T["bpm"], variants=3, out_dir=str(self.d / "o"), name="x", preview=False)
            for v in "ABC":
                N = [n for l in self.V._open(str(self.d / "o" / f"x_{v}"))[0]["lines"] for n in l["notes"]]
                self.assertEqual({n[2] % 12 for n in N} - {0, 2, 4, 5, 8, 9, 11}, set())
                share[rule, v] = sum(b - a for a, b, k, _ in N if k % 12 in h["avoid"]) / sum(b - a for a, b, *_ in N)
        for v in "ABC":
            self.assertLess(share[True, v], share[False, v] * .8, share)

    def test_old_analysis_keeps_beats(self):
        d, fa, _ = self.read()
        self.assertEqual(self.V._chords(d["harmony"], [], None, None, None, None, 4), d["harmony"])   # 악보가 없으면 화음도 그대로
        old = dict(d, sections=[[0, d["bars"], -20.0]])
        for k in ("names", "divided"):
            old.pop(k)
        self.V._keep(fa, old)
        self.write(self.marks)
        new, _, got = self.read()
        self.assertIn("chorus", [n for _, n in got])
        for k in ("grid", "level", "bpm", "key", "wav"):
            self.assertEqual(new[k], d[k], k)
        for b, h in self.chords(new).items():
            self.assertEqual(set(h["tones"]), self.T["chords"][b - 1], b)


class Chords(unittest.TestCase):
    def test_names_in_flash_scores(self):
        S = tools().score
        for name, key, tones, more, changed, avoid in (
                ("C", 0, [0, 4, 7], [], {}, [5]), ("Am7", 0, [9, 0, 4], [7], {}, [5]), ("Cmaj7", 7, [0, 4, 7], [11], {}, [0]),
                ("D7/C", 7, [2, 6, 9], [0], {}, [7]), ("G/B", 0, [7, 11, 2], [], {}, [0]), ("Dm/G", 0, [2, 5, 9], [7], {}, []),
                ("D7", 10, [2, 6, 9], [0], {5: 6}, [3, 7, 10]), ("Dm", 9, [2, 5, 9], [], {6: 5}, []), ("C#7", 9, [1, 5, 8], [11], {4: 5}, [2, 6, 9]),
                ("Gsus4", 0, [7, 0, 2], [], {}, []), ("Bdim", 0, [11, 2, 5], [], {}, [0]), ("G6", 0, [7, 11, 2], [4], {}, [0, 5])):
            with self.subTest(name):
                h = S.harmony(name, key)
                home = [(key + s) % 12 for s in (0, 2, 4, 5, 7, 9, 11)]
                self.assertEqual((h["tones"], h["more"]), (tones, more))
                self.assertEqual(set(h["scale"]), {changed.get(p, p) for p in home})
                self.assertEqual(h["avoid"], [p for p in avoid if p in h["scale"]])
        self.assertIsNone(S.harmony("N.C.", 0))


class Words(unittest.TestCase):
    def test_said_as_standard(self):
        V = tools()
        for text, want in SAID.items():
            with self.subTest(text):
                self.assertEqual("".join(s for s, *_ in V.L.syllables(text)[0]), want)

    def test_too_quiet_sound_is_explained(self):
        V, d = tools(), temp("quiet")
        x, sr = sf.read(song(0, d)["file"])
        sf.write(str(d / "q.wav"), x * .0025, sr, subtype="FLOAT")
        with self.assertRaisesRegex(V.A.UserError, "소리가 너무 작아"):
            V.analysis(str(d / "q.wav"), out_dir=str(d), name="q")

    def test_too_long_lyrics_are_explained(self):
        V, d = tools(), temp("long")
        T = song(2, d)
        with self.assertRaises(V.A.UserError) as e:
            V.tool_draft(T["file"], "\n".join(["아무렇지 않은 척하며 걸어가는 이 밤거리"] * 60), out_dir=str(d / "o"), name="x", preview=False)
        self.assertIn("가사가 곡보다 깁니다", str(e.exception))


if __name__ == "__main__":
    unittest.main()
