"""The worker's last look at what came out of the sandbox. Needs Debian's python3-psycopg."""

import os
import shutil
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from app import worker
except ImportError:
    worker = None

SAID = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n{}\n"


class Nothing:
    """Stands in for the database."""

    def execute(self, sql, values=()):
        self.values = values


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


if __name__ == "__main__":
    unittest.main()
