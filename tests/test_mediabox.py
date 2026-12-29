"""Feeds real and hostile files through the converter. Needs ffmpeg. Takes about a minute."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JOB = "11111111-2222-3333-4444-555555555555"
SRT = "1\n00:00:01,000 --> 00:00:03,000\n{}\n\n"
PICTURE = ["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=8"]
SOUND = ["-f", "lavfi", "-i", "sine=frequency=440:duration=8"]
H264 = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not installed")
class Mediabox(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.top)
        self.incoming, self.work = os.path.join(self.top, "in"), os.path.join(self.top, "work")
        os.mkdir(self.incoming)
        os.mkdir(self.work)

    def path(self, name):
        return os.path.join(self.incoming, name)

    def make(self, name, *args):
        subprocess.run(["ffmpeg", "-v", "error", "-y", *args, self.path(name)], check=True)

    def write(self, name, data):
        with open(self.path(name), "wb") as handle:
            handle.write(data if isinstance(data, bytes) else data.encode())

    def run_box(self, source, subs=(), only_quick=False, **settings):
        job = {"source": source, "subs": [{"path": path, "page": page} for path, page in subs], "out": JOB,
               "only_quick": only_quick,
               "settings": {"max_height": 1080, "max_copy_mbps": 20, "always_reencode": False,
                            "audio_lang": "", **settings}}
        done = subprocess.run(
            [sys.executable, "-I", os.path.join(ROOT, "app", "mediabox.py")],
            input=json.dumps(job) + "\n", capture_output=True, text=True, timeout=300, check=False,
            env={**os.environ, "BLANKETFORT_INCOMING": self.incoming, "BLANKETFORT_WORK": self.work})
        self.log = done.stderr
        last = json.loads(done.stdout.strip().splitlines()[-1])
        return last.get("done") or last.get("failed") or last

    def streams(self):
        shown = subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json",
             os.path.join(self.work, JOB, "video.mp4")], capture_output=True, check=True)
        return json.loads(shown.stdout)

    def test_web_ready_video_is_copied(self):
        self.write("s.srt", SRT.format("Hello"))
        self.make("a.mkv", *PICTURE, *SOUND, "-i", self.path("s.srt"), *H264, "-c:a", "aac",
                  "-c:s", "srt", "-metadata:s:s:0", "language=eng", "-metadata", "title=SECRET")
        result = self.run_box("a.mkv")
        self.assertEqual(result["method"], "copied", self.log)
        self.assertEqual(result["subs"], [{"n": 0, "lang": "eng", "label": ""}])
        self.assertEqual(sorted(os.listdir(os.path.join(self.work, JOB))),
                         ["poster.jpg", "sub-0.vtt", "video.mp4"])
        with open(os.path.join(self.work, JOB, "video.mp4"), "rb") as handle:
            data = handle.read()
        self.assertNotIn(b"SECRET", data)
        self.assertLess(data.index(b"moov"), data.index(b"mdat"), "must start before fully loaded")

    def test_ten_bit_hdr_with_surround_is_converted(self):
        self.make("b.mkv", *PICTURE, "-f", "lavfi", "-i", "anoisesrc=d=8:a=0.1", "-c:v", "libx265",
                  "-preset", "ultrafast", "-pix_fmt", "yuv420p10le", "-x265-params",
                  "log-level=none:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc",
                  "-c:a", "ac3", "-ac", "6")
        self.assertEqual(self.run_box("b.mkv")["method"], "converted", self.log)
        video, audio = self.streams()["streams"]
        self.assertEqual((video["codec_name"], video["pix_fmt"], video["color_transfer"]),
                         ("h264", "yuv420p", "bt709"))
        self.assertEqual((audio["codec_name"], audio["channels"]), ("aac", 2))

    def test_hdr_with_missing_colour_details(self):
        self.make("b2.mkv", *PICTURE, "-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt",
                  "yuv420p10le", "-x265-params", "log-level=none:transfer=arib-std-b67")
        self.assertEqual(self.run_box("b2.mkv")["method"], "converted", self.log)
        self.assertEqual(self.streams()["streams"][0]["color_transfer"], "bt709")

    def test_only_the_sound_is_converted_when_the_picture_is_fine(self):
        self.make("c.mkv", *PICTURE, *SOUND, *H264, "-c:a", "ac3")
        self.assertEqual(self.run_box("c.mkv")["method"], "copied", self.log)
        self.assertEqual(self.streams()["streams"][1]["codec_name"], "aac")

    def test_interlaced_broadcast_recording(self):
        self.make("d.ts", *PICTURE, *SOUND, "-c:v", "mpeg2video", "-flags", "+ilme+ildct",
                  "-vf", "setfield=tff", "-c:a", "mp2")
        self.assertEqual(self.run_box("d.ts")["method"], "converted", self.log)

    def test_other_codecs_and_no_sound(self):
        self.make("e.webm", *PICTURE, "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8")
        self.assertEqual(self.run_box("e.webm")["method"], "converted", self.log)
        self.assertEqual(len(self.streams()["streams"]), 1)

    def test_strict_mode_and_height_limit(self):
        self.make("f.mp4", *PICTURE, *SOUND, *H264, "-c:a", "aac")
        result = self.run_box("f.mp4", always_reencode=True, max_height=240)
        self.assertEqual((result["method"], result["height"]), ("converted", 240), self.log)

    def test_the_picture_fits_the_frame_and_is_never_enlarged(self):
        for size, limit, expected in (("1280x536", 360, (640, 268)), ("640x480", 360, (480, 360)),
                                      ("360x640", 360, (202, 360)), ("852x480", 1080, (852, 480))):
            for name, curve in (("sdr", []), ("hdr", ["-x265-params", "log-level=none:transfer=smpte2084", "-pix_fmt", "yuv420p10le"])):
                with self.subTest(size=size, kind=name):
                    self.make("s.mkv", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=24:duration=2", "-c:v", "libx265",
                              "-preset", "ultrafast", *(curve or ["-x265-params", "log-level=none"]))
                    result = self.run_box("s.mkv", max_height=limit)
                    self.assertEqual((result["width"], result["height"]), expected, self.log)
                    wide, high = (int(n) for n in size.split("x"))
                    shown = self.streams()["streams"][0].get("display_aspect_ratio", "0:1").split(":")
                    self.assertAlmostEqual(int(shown[0]) / int(shown[1]), wide / high, 2)

    def test_the_quick_lane_leaves_long_work_for_later(self):
        self.make("q.mkv", *PICTURE, "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=none")
        self.assertEqual(self.run_box("q.mkv", only_quick=True), {"later": True}, self.log)
        self.assertEqual(os.listdir(self.work), [])
        self.make("p.mkv", *PICTURE, *SOUND, *H264, "-c:a", "ac3")
        self.assertEqual(self.run_box("p.mkv", only_quick=True)["method"], "copied", self.log)

    def test_sound_that_goes_on_for_longer(self):
        self.make("k.mkv", *PICTURE, "-itsoffset", "3", *SOUND, *H264, "-c:a", "ac3")
        self.assertEqual(self.run_box("k.mkv")["method"], "copied", self.log)
        self.make("k2.mkv", *PICTURE, "-f", "lavfi", "-i", "anullsrc=d=60", *H264, "-c:a", "ac3")
        self.assertIn("stops long before", self.run_box("k2.mkv"))

    def test_a_recording_that_does_not_know_its_length(self):
        with open(self.path("l.mkv"), "wb") as handle:
            subprocess.run(["ffmpeg", "-v", "error", *PICTURE, *SOUND, *H264, "-c:a", "aac", "-f", "matroska", "-live", "1", "pipe:1"],
                           stdout=handle, check=True)
        self.assertAlmostEqual(self.run_box("l.mkv")["duration"], 8, delta=0.3)

    def test_a_real_format_that_is_left_out_is_named(self):
        self.make("m.mov", *PICTURE, "-c:v", "prores_ks")
        self.assertIn("stored as prores", self.run_box("m.mov"))

    def test_dolby_vision_that_nothing_else_understands(self):
        sys.path.insert(0, os.path.join(ROOT, "app"))
        import mediabox
        video = {"index": 0, "codec_type": "video", "codec_name": "hevc", "width": 3840, "height": 2160, "pix_fmt": "yuv420p10le"}
        for profile, compatible, fine in ((5, 0, False), (8, 1, True), (7, 6, True), (8, 4, True)):
            info = {"format": {"duration": "60"}, "streams": [{**video, "side_data_list": [
                {"side_data_type": "DOVI configuration record", "dv_profile": profile, "dv_bl_signal_compatibility_id": compatible}]}]}
            if fine:
                mediabox.make_plan(info, {})
            else:
                with self.assertRaises(mediabox.Problem):
                    mediabox.make_plan(info, {})

    def test_quiet_moments_for_an_intermission(self):
        self.make("i.mkv", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=12:duration=60", "-f", "lavfi", "-i",
                  "sine=frequency=440:duration=60", "-af", "volume=0:enable='between(t,26,27)+between(t,31,34)+between(t,50,59)'",
                  *H264, "-c:a", "aac")
        quiet = self.run_box("i.mkv")["quiet"]
        self.assertEqual(len(quiet), 1, self.log)
        self.assertAlmostEqual(quiet[0], 32.5, delta=0.2)
        self.make("j.mkv", *PICTURE, *H264)
        self.assertEqual(self.run_box("j.mkv")["quiet"], [], self.log)

    def test_language_choice_skips_commentary(self):
        self.make("g.mkv", *PICTURE, *SOUND, "-f", "lavfi", "-i", "anullsrc=d=8", *SOUND,
                  "-map", "0", "-map", "1", "-map", "2", "-map", "3", *H264, "-c:a", "aac",
                  "-metadata:s:a:0", "title=Director commentary", "-metadata:s:a:0", "language=jpn",
                  "-metadata:s:a:1", "language=eng", "-metadata:s:a:2", "language=jpn",
                  "-disposition:a:0", "default")
        sys.path.insert(0, os.path.join(ROOT, "app"))
        import mediabox
        info = mediabox.probe(self.path("g.mkv"))
        self.assertEqual(mediabox.make_plan(info, {"audio_lang": "jpn"})["audio"], 3)
        self.assertEqual(mediabox.make_plan(info, {})["audio"], 2)

    def test_separate_subtitles_in_old_encodings(self):
        self.make("h.mp4", *PICTURE, *H264)
        self.write("h.fr.srt", SRT.format("Déjà vu").encode("cp1252"))
        self.write("h.ru.srt", SRT.format("Привет").encode("cp1251"))
        self.write("h.ja.srt", SRT.format("映画").encode("utf-16"))
        self.write("empty.srt", "")
        result = self.run_box("h.mp4", [("h.fr.srt", "cp1252"), ("h.ru.srt", "cp1251"), ("h.ja.srt", "cp932"), ("empty.srt", "cp1252")])
        self.assertEqual([(s["n"], s["label"]) for s in result["subs"]], [(0, "h.fr"), (1, "h.ru"), (2, "h.ja")], self.log)
        for n, words in enumerate(("Déjà vu", "Привет", "映画")):
            with open(os.path.join(self.work, JOB, f"sub-{n}.vtt"), encoding="utf-8") as handle:
                self.assertIn(words, handle.read())

    def test_hostile_files_are_refused(self):
        self.write("secret.txt", "do not read me")
        cases = {
            "program.mkv": b"\x7fELF\x02\x01\x01" + os.urandom(50_000),
            "noise.mp4": os.urandom(200_000),
            "playlist.ts": "#EXTM3U\n#EXT-X-TARGETDURATION:9\n#EXTINF:9,\nfile:/etc/passwd\n#EXT-X-ENDLIST\n",
            "concat.mkv": f"ffconcat version 1.0\nfile {self.path('secret.txt')}\n",
            "script.mp4": "<script>alert(1)</script>",
            "empty.mkv": b"",
        }
        for name, data in cases.items():
            with self.subTest(name):
                self.write(name, data)
                self.assertIsInstance(self.run_box(name), str)
                self.assertNotIn("Traceback", self.log)

    def test_a_link_out_of_the_folder_is_refused(self):
        os.symlink("/etc/passwd", self.path("link.mkv"))
        for name in ("link.mkv", "../../../etc/passwd", "/etc/passwd"):
            self.assertEqual(self.run_box(name), "A downloaded file is missing.")

    def test_unlisted_decoder_is_refused(self):
        self.make("old.avi", *PICTURE, "-c:v", "cinepak", "-t", "2")
        self.assertIsInstance(self.run_box("old.avi"), str)

    def test_half_a_file_is_reported_as_damaged(self):
        self.make("full.mkv", *PICTURE, *SOUND, *H264, "-c:a", "aac")
        with open(self.path("full.mkv"), "rb") as handle:
            data = handle.read()
        self.write("half.mkv", data[:len(data) // 2])
        self.assertIn("damaged", self.run_box("half.mkv"))


if __name__ == "__main__":
    unittest.main()
