"""설명 단어장: 한국어를 영어로 바꾸는 것과, Flash의 계획이 요청대로인지 견주는 것"""
import sys
import unittest

from common import ROOT, temp

sys.path.insert(0, str(ROOT / "studio"))
import words as W  # noqa: E402

W.MINE = temp("words") / "단어장.txt"  # 사용자의 단어장은 읽지도 고치지도 않는다

# 2026-12-22~23에 진짜 Flash가 쓴 계획의 앞부분. 한국어 설명을 그대로 보낸 네 곡과 영어로 보낸 네 곡
WRONG = [
    ("어쿠스틱 기타, 잔잔함, 아름다운 선율, 통통 튀는 매력, 로우파이", "An explosive instrumental funk-rock track driven by a powerful horn section playing tight, staccato melodies over a high-energy groove."),
    ("어쿠스틱 기타, 잔잔함, 아름다운 선율, 통통 튀는 매력, 로우파이", "An explosive big band swing track driven by a powerful horn section featuring saxophones and trumpets over a relentless walking bassline."),
    ("어쿠스틱 기타, 잔잔함, 아름다운 선율, 통통 튀는 매력, 로우파이", "An upbeat and groovy instrumental funk track featuring a clean electric guitar playing rhythmic chords. A lively saxophone takes center stage with energetic solos."),
    ("로우파이, 잔잔한 분위기, 아름다운 선율, 신비함", "An explosive fusion of traditional Chinese folk music and modern rock energy, introducing powerful female vocalizations that soar with expressive vibrato."),
]
RIGHT = [
    ("lofi, healing, beautiful, soft piano, bass drum", "An emotional lo-fi hip-hop instrumental opens with gentle piano arpeggios floating over atmospheric synth pads. A soft, relaxed beat enters featuring a light kick drum."),
    ("lofi, bass drum, cleam, healing, Synth", "A dreamy lo-fi hip-hop instrumental opens with gentle piano chords over subtle vinyl crackle before settling into a relaxed groove driven by a soft drum machine beat and a smooth synth bassline."),
    ("guitar, piano, drum", "An instrumental blues-rock piece driven by an expressive lead electric guitar. The track opens with melodic piano arpeggios. A solid rhythm section of bass and drums provides a steady foundation."),
    ("Warm acoustic pop backing track, acoustic guitar strumming, soft piano, gentle drums and bass", "An uplifting instrumental piece with an acoustic pop-rock feel. It opens with gentle fingerpicked acoustic guitar arpeggios before blossoming into a full-band arrangement featuring bright piano melodies, steady drums, warm bass."),
]


class Words(unittest.TestCase):
    def test_korean_becomes_english(self):
        for ko, en in {
            "어쿠스틱 기타, 잔잔함, 아름다운 선율, 통통 튀는 매력, 로우파이": "acoustic guitar, calm, beautiful melody, bouncy and playful, lo-fi",
            "어쿠스틱기타와 잔잔한 재즈피아노": "acoustic guitar calm jazz piano",
            "락 발라드. 웅장한 오케스트라": "rock ballad, epic and majestic orchestra",
            "80년대 시티팝 느낌의 신나는 곡, 드럼 없이, 128 BPM": "80s city pop upbeat, no drums, 128 BPM",
            "lofi, 잔잔한 piano, R&B": "lofi, calm piano, R&B",
            "밤에 듣는 자연스러운 K팝": "night natural K-pop",
        }.items():
            r = W.english(ko)
            self.assertEqual((r["text"], r["unknown"], r["changed"]), (en, [], True), ko)

    def test_unknown_words_are_told(self):
        self.assertEqual(W.english("비 오는 날 창가에서 듣는 펑크 피아노"), {"text": "rainy day piano", "unknown": ["창가에서", "펑크"], "changed": True})
        self.assertEqual(W.english("외계인의 노래"), {"text": "외계인의 노래", "unknown": ["외계인의"], "changed": False})
        for same in ("Warm lo-fi, 92 BPM", "", "  "):
            self.assertEqual(W.english(same), {"text": same.strip(), "unknown": [], "changed": False})

    def test_single_letters_do_not_match_inside_words(self):
        for t in ("밤송이", "봄바람둥이", "록히드"):
            self.assertNotRegex(W.english(t)["text"], "night|rock")

    def test_every_word_comes_back_as_its_own_tag(self):
        """바꾼 영어를 다시 읽었을 때 같은 꼬리표가 나와야 계획과 견줄 수 있다"""
        bad = []
        for line in W.TABLE.strip().splitlines():
            kind, label, _, ko = (x.strip() for x in line.split(" | "))
            for w in ko.split(", "):
                k, en = w.split("=")
                self.assertFalse(W.HANGUL.search(en), w)
                if kind[0] != "~" and label not in {t["label"] for t in W.tags(en)}:
                    bad.append(f"{label}: {w}")
        self.assertEqual(bad, [])

    def test_tells_wrong_plans_from_right_ones(self):
        for ask, plan in WRONG:
            self.assertGreaterEqual(len(W.compare(W.english(ask)["text"], plan, True)["missing"]), 3, plan)
        for ask, plan in RIGHT:
            r = W.compare(ask, plan, True)
            self.assertEqual((r["missing"], r["voice"]), ([], False), plan)
        self.assertTrue(W.compare("lofi", WRONG[3][1], True)["voice"])
        self.assertFalse(W.compare("lofi", WRONG[3][1], False)["voice"])

    def test_same_meaning_is_not_called_missing(self):
        """2026-12-23에 진짜 Flash의 계획 48개를 견주다 잘못 '빠졌다'고 한 것들"""
        lost = lambda ask, plan, bpm=None: W.compare(W.english(ask)["text"], plan, True, bpm)["missing"]  # noqa: E731
        self.assertEqual(lost("신스팝, 패드, 느린 템포", "A synthwave track with shimmering arpeggiated synths and lush atmospheric pads.", 70), [])
        self.assertEqual(lost("신스팝, 느린 템포", "A synthwave track with shimmering synths.", 128), ["느림"])
        self.assertEqual(lost("록, 일렉기타, 빠른", "An instrumental shred metal track driven by heavily distorted electric guitars.", 188), [])

    def test_words_that_are_denied_do_not_count(self):
        have = lambda t: {x["label"] for x in W.tags(t)}  # noqa: E731
        self.assertNotIn("일렉 기타", have("lyrical phrasing rather than aggressive distortion"))
        self.assertNotIn("드럼", have("solo piano without any drums"))
        self.assertIn("드럼", have("solo piano without strings. Drums enter later"))
        self.assertEqual(have("a bass drum"), {"드럼"})


class Gugak(unittest.TestCase):
    """국악을 부탁했는데 Flash가 중국 악기로 쓴 계획(2026-12-25, 진짜 계획의 앞부분)"""
    ZITHER = "An expressive solo guzheng opens with delicate arpeggios, establishing a traditional East Asian atmosphere. A breathy dizi flute enters, soaring above the guzheng's plucking and taiko drums."
    FIDDLE = "An emotive piece led by an expressive erhu (Chinese violin) that carries the main melody. The erhu fades out."
    LUTE = "A virtuosic solo performance on an Oud or similar Middle Eastern lute, reminiscent of wuxia film scores."
    PIANO = "A delicate solo piano intro establishes an introspective mood before being joined by lush string pads."
    PLUCKED = "A serene piece led by an expressive guzheng (Chinese zither). A gentle piano provides soft chords, and a mournful cello enters."   # 이대로 만든 곡은 오르골처럼 들렸다
    LEAD = "in which a daegeum (Korean bamboo flute) and a haegeum (Korean two-string fiddle) carry the main melody in long, bending notes"

    def test_chinese_instruments_become_korean(self):
        ask = W.english("국악, 잔잔한")["text"]
        self.assertEqual(W.korean(ask, self.ZITHER), "An expressive solo gayageum (Korean zither) opens with delicate arpeggios, establishing a traditional Korean atmosphere. "
                         "A breathy daegeum (Korean bamboo flute) enters, soaring above the gayageum's plucking and buk (Korean barrel drum).")
        ends = lambda p, e: self.assertTrue(W.korean(ask, p).endswith(e), W.korean(ask, p))  # noqa: E731
        ends(self.FIDDLE, "An emotive piece led by an expressive haegeum (Korean two-string fiddle) that carries the main melody. The haegeum fades out.")
        ends(self.LUTE, "A virtuosic solo performance on a gayageum, reminiscent of Korean historical drama film scores.".replace("gayageum", "gayageum (Korean zither)"))
        ends("Rhythmic chords from a guzheng-like instrument. A dizi bamboo flute and the guzheng enter.",
             "Rhythmic chords from a gayageum-like instrument. A daegeum (Korean bamboo flute) and the gayageum (Korean zither) enter.")
        for p in (self.PLUCKED, self.ZITHER, self.FIDDLE, self.LUTE, self.PIANO):
            new = W.korean(ask, p)
            self.assertEqual((W.korean(ask, new), W.compare("Korean traditional music", new)["missing"]), (new, []))  # 두 번 바꿔도 같다
            self.assertFalse({"중국 악기", "중국 전통음악"} & {t["label"] for t in W.tags(new)})

    def test_melody_is_carried_by_long_notes(self):
        """가야금과 피아노만 있는 계획으로 만든 곡은 오르골처럼 들렸고, 대금과 해금과 장구가 있는 계획으로 만든 곡은 국악처럼 들렸다(2026-12-25, 사용자)"""
        led = lambda ask, plan, **k: W.korean(W.english(ask)["text"], plan, **k)  # noqa: E731
        self.assertEqual(led("국악", self.PLUCKED.split(", and")[0] + "."), f"A Korean traditional (gugak) piece {self.LEAD}, with a janggu (Korean hourglass drum). "
                         "A serene piece accompanied by an expressive gayageum (Korean zither). A gentle geomungo (Korean six-string zither) provides soft chords.")
        self.assertEqual(led("국악", self.PLUCKED), "A Korean traditional (gugak) piece featuring a janggu (Korean hourglass drum). A serene piece led by an expressive gayageum (Korean zither). "
                         "A gentle geomungo (Korean six-string zither) provides soft chords, and a mournful ajaeng (Korean bowed zither) enters.")
        self.assertTrue(led("국악", "A janggu and a haegeum over bass guitar, electric guitar and nylon-string guitar.").endswith("over bass guitar, electric guitar and geomungo (Korean six-string zither)."))
        for ask in ("국악, 피아노", "국악 힙합", "퓨전 국악"):                          # 서양 악기나 다른 장르를 함께 부탁했으면 서양 악기는 둔다
            self.assertRegex(led(ask, self.PLUCKED), "in which a daegeum .* piano provides soft chords, and a mournful cello")
        solo = led("가야금, 잔잔한", self.PLUCKED.split(". A gentle")[0] + ".")         # 악기를 적었으면 더하지 않는다
        self.assertEqual(solo, "A serene piece led by an expressive gayageum (Korean zither).")
        self.assertNotRegex(led("국악", self.PLUCKED, lead=False), "daegeum|haegeum|ajaeng|geomungo")

    def test_asked_instruments_are_put_in(self):
        led = lambda ask, plan, **k: W.korean(W.english(ask)["text"], plan, **k)  # noqa: E731
        self.assertTrue(led("국악, 피아노", self.PIANO).startswith(f"A Korean traditional (gugak) piece {self.LEAD}, with a gayageum (Korean zither) and a janggu (Korean hourglass drum). A delicate solo piano"))
        self.assertNotIn("daegeum", led("국악, 피아노", self.PIANO, lead=False))      # 노래와 겹치는 가락 악기는 뺀다
        self.assertIn("solo geomungo (Korean six-string zither) opens", led("거문고, 잔잔한", self.ZITHER))
        both = led("해금, 장구", self.ZITHER)                                          # 장구는 계획의 타이코 자리에 들어가므로 해금만 앞에 적는다
        self.assertTrue(both.startswith("A Korean traditional (gugak) piece in which a haegeum (Korean two-string fiddle) carries the main melody in long, bending notes. An expressive solo gayageum"), both)
        self.assertTrue(both.endswith("plucking and janggu (Korean hourglass drum)."), both)
        self.assertIn("a janggu (Korean hourglass drum), a buk", led("사물놀이, 신나는", self.PIANO))
        self.assertLessEqual(len(led("국악", self.ZITHER * 20)), 2048)                # Flash가 받는 길이

    def test_explained_names_are_not_read_as_other_instruments(self):
        """'janggu (Korean hourglass drum)'을 드럼으로, 'daegeum (Korean bamboo flute)'을 플루트로 읽으면 빠진 것을 놓친다"""
        r = W.compare(W.english("국악, 장구, 플루트")["text"], W.korean("gayageum, janggu, daegeum", self.PIANO))
        self.assertEqual(r["missing"], ["플루트"])
        self.assertFalse({"드럼", "플루트"} & {t["label"] for t in r["tags"]})

    def test_other_requests_are_left_alone(self):
        for ask in ("고쟁, 잔잔한", "피아노", "국악 없이 피아노", "중국풍"):
            self.assertEqual(W.korean(W.english(ask)["text"], self.ZITHER), self.ZITHER, ask)
        both = W.korean(W.english("해금, 고쟁")["text"], self.ZITHER)                  # 함께 부탁한 중국 악기는 남긴다
        self.assertIn("solo guzheng opens", both)
        self.assertIn("a haegeum (Korean two-string fiddle)", both)


class Mine(unittest.TestCase):
    """사용자가 직접 더하고 고치는 단어장.txt"""
    def setUp(self):
        W.MINE = temp("words") / "단어장.txt"

    def say(self, text):
        r = W.english(text)
        return r["text"], r["unknown"]

    def test_added_words_are_used_at_once(self):
        self.assertEqual(self.say("몽글몽글한 피아노, 뚱땅거리는"), ("piano", ["몽글몽글한", "뚱땅거리는"]))
        W.put("몽글몽글한", "soft and fluffy")
        W.put("뚱땅거리는", "")                                                     # 뜻 없는 말로 보고 조용히 뺀다
        self.assertEqual(self.say("몽글몽글하고 따뜻한 피아노, 뚱땅거리는"), ("soft and fluffy warm piano", []))
        self.assertIn("한국어 = 영어", W.MINE.read_text(encoding="utf-8"))         # 메모장으로 열었을 때 쓰는 법이 보인다

    def test_my_word_wins_and_can_be_taken_back(self):
        W.put("나른한", "drowsy")
        W.put("도시적인", "metropolitan")                                           # '도시'는 그대로 둔다
        W.put("겨울", "")
        self.assertEqual(self.say("나른하고 도시적인 밤, 도시, 겨울"), ("drowsy metropolitan night, urban", []))
        W.put("나른한", "sleepy")
        self.assertEqual([w["en"] for w in W.mine()["words"]], ["sleepy", "metropolitan", ""])
        for k in ("나른한", "도시적인", "겨울"):
            W.put(k, None)
        self.assertEqual((self.say("나른한 겨울"), W.mine()), (("mellow winter", []), {"words": [], "bad": []}))

    def test_file_written_by_hand(self):
        W.MINE.write_bytes("# 내 말\r\n\r\n으스스=eerie\r\n엉망\r\n한글 = 한글\r\n".encode("cp949"))   # 메모장의 ANSI 저장
        self.assertEqual(self.say("으스스한 피아노"), ("eerie piano", []))
        self.assertEqual([b.split(" ")[0] for b in W.mine()["bad"]], ["4번째", "5번째"])
        W.put("으스스", "spooky")
        self.assertEqual(W.MINE.read_text(encoding="utf-8").splitlines(), ["# 내 말", "", "으스스 = spooky", "엉망", "한글 = 한글"])

    def test_unreadable_file_is_not_overwritten(self):
        W.MINE.write_bytes(b"\xff\xff\x81")
        self.assertEqual(self.say("잔잔한 피아노"), ("calm piano", []))
        with self.assertRaises(ValueError):
            W.put("안녕", "hello")
        self.assertEqual(W.MINE.read_bytes(), b"\xff\xff\x81")
        W.MINE.unlink()
        for bad in (("abc", "x"), ("가", "나"), ("가=나", "x"), ("", "x")):
            with self.assertRaises(ValueError):
                W.put(*bad)
        self.assertFalse(W.MINE.exists())


if __name__ == "__main__":
    unittest.main()
