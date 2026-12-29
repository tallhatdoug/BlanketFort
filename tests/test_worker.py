"""The worker's last look at what came out of the sandbox, and what it does with the disk. Needs
Debian's python3-psycopg."""

import os
import shutil
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from app import names, worker
except ImportError:
    names = worker = None

SAID = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n{}\n"


class Nothing:
    """Stands in for the database."""

    def execute(self, sql, values=()):
        self.sql, self.values = sql, values


@unittest.skipUnless(worker, "psycopg is not installed")
class Publishing(unittest.TestCase):
    def setUp(self):
        top = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, top)
        self.addCleanup(os.umask, os.umask(0o027))              # as blanketfort-worker.service sets it
        self.addCleanup(setattr, worker, "WORK", worker.WORK)
        self.addCleanup(setattr, worker, "LIBRARY", worker.LIBRARY)
        worker.WORK, worker.LIBRARY = os.path.join(top, "work"), os.path.join(top, "library")
        os.makedirs(os.path.join(worker.WORK, "film"))
        os.mkdir(worker.LIBRARY)
        self.maker = worker.Conversions.__new__(worker.Conversions)
        self.maker.db = Nothing()
        self.result = {"subs": [], "quiet": [], "method": "copied", "duration": 60.0, "width": 1920, "height": 1080}

    def put(self, name, text="x"):
        with open(os.path.join(worker.WORK, "film", name), "w", encoding="utf-8") as handle:
            handle.write(text)

    def add_track(self, n, text, lang="", label=""):
        self.put(f"sub-{n}.vtt", text)
        self.result["subs"].append({"n": n, "lang": lang, "label": label})

    def test_subtitles_are_vetted_and_readable_by_nginx(self):
        self.put("video.mp4")
        self.put("poster.jpg")
        self.add_track(0, SAID.format("Hello <script>there"), "eng", "English www.site.com")
        self.add_track(1, SAID.format("www.example.com"), "fre")
        self.maker.publish("film", self.result)
        folder = os.path.join(worker.LIBRARY, "film")
        self.assertEqual(sorted(os.listdir(folder)), ["poster.jpg", "sub-0.vtt", "video.mp4"])
        with open(os.path.join(folder, "sub-0.vtt"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), SAID.format("Hello there"))
        self.assertTrue(os.stat(os.path.join(folder, "sub-0.vtt")).st_mode & stat.S_IROTH)
        self.assertEqual(self.maker.db.values[4].obj, [{"n": 0, "lang": "en", "label": "English"}])

    def test_anything_unexpected_is_refused(self):
        self.put("video.mp4")
        self.put("poster.jpg")
        self.put("extra.html")
        with self.assertRaises(ValueError):
            self.maker.publish("film", self.result)
        os.unlink(os.path.join(worker.WORK, "film", "extra.html"))
        os.unlink(os.path.join(worker.WORK, "film", "poster.jpg"))
        os.symlink("/etc/passwd", os.path.join(worker.WORK, "film", "poster.jpg"))
        with self.assertRaises(ValueError):
            self.maker.publish("film", self.result)
        self.assertEqual(os.listdir(worker.LIBRARY), [])


@unittest.skipUnless(worker, "psycopg is not installed")
class Space(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.top)
        for name in ("INCOMING", "WORK"):
            self.addCleanup(setattr, worker, name, getattr(worker, name))
            setattr(worker, name, os.path.join(self.top, name.lower()))
        self.film, self.other = (os.path.join(self.top, *path) for path in (("incoming", "t", "Fog", "a.mkv"), ("secret",)))
        for path in (self.film, self.other):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("x" * 10)
        os.symlink(self.other, os.path.join(self.top, "incoming", "t", "link.mkv"))

    def test_only_downloads_are_ever_deleted(self):
        for source in ("../secret", "t/../../secret", "t/link.mkv", self.other, "", ".", "t/gone.mkv"):
            worker.delete_original(source)
            self.assertTrue(os.path.exists(self.other) and os.path.exists(self.film), source)
        self.assertEqual([worker.original_size(source) for source in ("t/Fog/a.mkv", "../secret", "t/gone.mkv")], [10, 0, 0])
        worker.delete_original("t/Fog/a.mkv")
        self.assertFalse(os.path.exists(self.film))

    def test_a_film_waits_when_there_is_no_room(self):
        maker = worker.Conversions.__new__(worker.Conversions)
        maker.db, maker.in_sandbox = Nothing(), lambda media: {"failed": "It should not have begun."}
        self.addCleanup(setattr, worker.disk, "free", worker.disk.free)
        worker.disk.free = lambda: worker.disk.SPARE // 2
        self.assertFalse(maker.convert({"id": "film", "source": "t/Fog/a.mkv"}))
        self.assertIn("state = 'waiting'", maker.db.sql)
        self.assertIn("waiting for disk space", maker.db.values[0])
        self.assertTrue(os.path.exists(self.film))
        worker.disk.free = lambda: 1 << 40
        self.assertTrue(maker.convert({"id": "film", "source": "t/Fog/a.mkv"}))
        self.assertIn("state = 'failed'", maker.db.sql)


@unittest.skipUnless(names, "psycopg is not installed")
class Names(unittest.TestCase):
    def test_an_update_only_renames_what_nobody_has_renamed(self):
        rows = [{"id": n, "title": title, "source": f"some-id/Fog Season 2/{file}"}
                for n, (title, file) in enumerate((("Fog 10", "10.avi"), ("The one with the boat", "9.avi"), ("Fog S02E01", "Fog.S02E01.avi")))]

        def before(torrent, files):
            self.assertEqual((torrent, files), ("Fog Season 2", [f"Fog Season 2/{n}.avi" for n in (9, 10)] + ["Fog Season 2/Fog.S02E01.avi"]))
            return ["Fog 9", "Fog 10", "Fog S02E01"]

        self.assertEqual(names.better(before, rows), [("Fog S02E10", 0)])


if __name__ == "__main__":
    unittest.main()
