"""곡 목록과 작업 정보를 잃지 않는지"""
import json
import os
import sys
import unittest
from unittest import mock

from common import ROOT, temp

sys.path.insert(0, str(ROOT / "studio"))
import keep
from library import DAYS, TrackLibrary


def add(lib, n):
    f = lib.songs_dir / f"gen_{n}" / "flash_1.flac"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"x")
    return lib.add_track(file_path=str(f), title=f"곡 {n}", caption="c", lyrics="가사", task_type="t", params={"bpm": 90}, metas={}, model_info={}, flash_id=f"id{n}")


def titles(lib):
    return [t["title"] for t in lib.list_tracks()]


class Library(unittest.TestCase):
    def setUp(self):
        self.d = temp("songs")
        self.lib = TrackLibrary(self.d)
        for n in range(8):
            add(self.lib, n)
        self.index, self.all = self.d / "library.json", [f"곡 {n}" for n in range(7, -1, -1)]

    def damage(self):
        text = self.index.read_bytes()
        return {"반쯤 잘림": text[:len(text) // 2], "빈 파일": b"", "0으로 채워짐": b"\0" * len(text), "다른 내용": b'{"a": 1}', "깨진 글자": b"\xff\xfe\xff" + text}

    def test_broken_index_loses_nothing(self):
        for name, raw in self.damage().items():
            with self.subTest(name):
                self.index.write_bytes(raw)
                lib = TrackLibrary(self.d)
                self.assertEqual(titles(lib), self.all)
                self.assertIn("사본으로 되돌렸습니다", lib.notice)
                self.assertEqual(lib.list_tracks()[0]["flash_id"], "id7")
                self.assertEqual(len(json.loads(self.index.read_text(encoding="utf-8"))), 8)
        self.assertTrue(list(self.d.glob("library.broken_*.json")))

    def test_broken_while_open(self):
        self.index.write_bytes(b"[{")
        add(self.lib, 8)
        self.assertEqual(titles(TrackLibrary(self.d)), ["곡 8", *self.all])

    def test_missing_index(self):
        self.index.unlink()
        self.assertEqual(titles(TrackLibrary(self.d)), self.all)

    def test_daily_copy_when_both_are_broken(self):
        day = next((self.d / "backup").glob("library_*.json"))
        day.write_text(self.index.read_text(encoding="utf-8"), encoding="utf-8")
        for f in (self.index, keep.last(self.index)):
            f.write_bytes(b"{")
        lib = TrackLibrary(self.d)
        self.assertEqual(titles(lib), self.all)
        self.assertIn(day.stem[-8:], lib.notice)

    def test_no_copy_left_finds_songs_in_folder(self):
        for f in (self.index, keep.last(self.index), *(self.d / "backup").glob("*")):
            f.write_bytes(b"")
        lib = TrackLibrary(self.d)
        self.assertEqual(len(titles(lib)), 8)
        self.assertIn("8개를 songs 폴더에서 찾아", lib.notice)

    def test_songs_without_any_list(self):
        for f in (self.index, keep.last(self.index), *(self.d / "backup").glob("*")):
            f.unlink()
        self.assertEqual(len(titles(TrackLibrary(self.d))), 8)
        for f in (self.index, keep.last(self.index)):      # 켜 둔 사이에 없어지면 기억하고 있는 목록을 쓴다
            f.unlink()
        self.assertEqual(titles(self.lib), self.all)

    def test_empty_folder_is_quiet(self):
        lib = TrackLibrary(temp("empty"))
        self.assertEqual((titles(lib), lib.notice), ([], ""))

    def test_first_song_is_not_a_lost_song(self):
        lib = TrackLibrary(temp("first"))
        add(lib, 1)
        self.assertEqual((titles(lib), lib.notice), (["곡 1"], ""))
        (lib.songs_dir / "library.json").unlink()          # 새 곡을 넣는 순간에 목록이 없어져도 예전 곡은 찾는다
        for f in [*lib.songs_dir.glob("library.last*"), *lib.songs_dir.glob("backup/*")]:
            f.unlink()
        lib = TrackLibrary(lib.songs_dir)
        add(lib, 2)
        self.assertEqual(len(titles(lib)), 2)
        self.assertIn("1개를", lib.notice)

    def test_two_studios_share_the_list(self):
        other = TrackLibrary(self.d)
        add(self.lib, 8)
        add(other, 9)
        for lib in (self.lib, other, TrackLibrary(self.d)):
            self.assertEqual(titles(lib), ["곡 9", "곡 8", *self.all])

    def test_unreadable_file_is_never_overwritten(self):
        before = self.index.read_bytes()
        with mock.patch.object(keep.Path, "read_bytes", side_effect=PermissionError), mock.patch.object(keep.time, "sleep"):
            self.assertRaises(keep.KeepError, TrackLibrary, self.d)
        self.assertEqual(self.index.read_bytes(), before)

    def test_failed_save_changes_nothing(self):
        before, one = self.index.read_bytes(), self.lib.list_tracks()[0]["id"]
        with mock.patch.object(keep.os, "fsync", side_effect=OSError(28, "No space left on device")):
            self.assertRaises(keep.KeepError, self.lib.update_track, one, title="바뀐 이름")
            self.assertRaises(keep.KeepError, self.lib.delete_track, one)
        self.assertEqual(self.index.read_bytes(), before)
        self.assertEqual(titles(self.lib), self.all)
        self.assertFalse(list(self.d.glob("*.tmp")))

    def test_edit_and_delete(self):
        one = self.lib.list_tracks()[0]
        self.lib.update_track(one["id"], title="새 이름", favorite=True)
        got = TrackLibrary(self.d).get_track(one["id"])
        self.assertEqual((got["title"], got["favorite"]), ("새 이름", True))
        self.assertTrue(self.lib.delete_track(one["id"]))
        self.assertFalse(os.path.exists(one["file_path"]))
        self.assertEqual(titles(TrackLibrary(self.d)), self.all[1:])

    def test_deleted_song_stays_deleted_after_recovery(self):
        self.lib.delete_track(self.lib.list_tracks()[0]["id"])
        self.index.write_bytes(b"")
        self.assertEqual(titles(TrackLibrary(self.d)), self.all[1:])

    def test_old_daily_copies_are_trimmed(self):
        b = self.d / "backup"
        for f in b.glob("*"):
            f.unlink()
        for n in range(1, 21):
            (b / f"library_202601{n:02d}.json").write_text("[]", encoding="utf-8")
        add(self.lib, 8)
        left = sorted(f.name for f in b.glob("*"))
        self.assertEqual((len(left), left[0]), (DAYS, "library_20260108.json"))

    def test_stale_copy_is_refreshed(self):
        """예전 버전의 스튜디오가 원본만 고친 경우"""
        rows = json.loads(self.index.read_text(encoding="utf-8"))
        self.index.write_text(json.dumps(rows[:3]), encoding="utf-8")
        os.utime(keep.last(self.index), (1, 1))
        TrackLibrary(self.d)
        self.assertEqual(len(json.loads(keep.last(self.index).read_text(encoding="utf-8"))), 3)


if __name__ == "__main__":
    unittest.main()
