"""설명 단어장: 한국어를 영어로 바꾸는 것과, Flash의 계획이 요청대로인지 견주는 것"""
import sys
import unittest

from common import ROOT

sys.path.insert(0, str(ROOT / "studio"))
import words as W  # noqa: E402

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


if __name__ == "__main__":
    unittest.main()
