"""Fast tests that need nothing but Python. Run all of them: python3 -m unittest discover tests"""

import asyncio
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import auth, contents, links, rooms, scgi, subtitles, titles


class Links(unittest.TestCase):
    def test_magnet_is_rebuilt_without_parameters_that_fetch_things(self):
        kind, link, name = links.parse_link(
            "magnet:?xt=urn:btih:" + "ab" * 20 + "&dn=A%20Film&tr=udp%3A%2F%2Ft.example%3A80"
            "&tr=file%3A%2F%2F%2Fetc%2Fpasswd&ws=http%3A%2F%2F169.254.169.254%2F&xs=http://x/&as=http://y/")
        self.assertEqual((kind, name), ("magnet", "A Film"))
        self.assertEqual(link, "magnet:?xt=urn:btih:" + "ab" * 20 +
                         "&dn=A%20Film&tr=udp%3A%2F%2Ft.example%3A80")

    def test_base32_hash(self):
        self.assertIn("urn:btih:" + "00" * 20, links.parse_link("magnet:?xt=urn:btih:" + "A" * 32)[1])

    def test_everything_else_is_refused(self):
        for bad in ("", "hello", "file:///etc/passwd", "javascript:alert(1)", "http://", "http://[::1",
                    "https://user:pass@example.org/a.torrent", "magnet:?dn=x", "magnet:?xt=urn:btih:zz",
                    "magnet:?xt=urn:btmh:1220" + "a" * 64, "https://example.org/a b.torrent",
                    "https://example.org/\nHost:x", "gopher://example.org/x", "x" * 20000):
            with self.subTest(bad[:40]), self.assertRaises(links.BadLink):
                links.parse_link(bad)

    def test_torrent_file(self):
        self.assertEqual(links.check_torrent_file(b"d4:infod4:name6:A Film6:pieces0:ee"), "A Film")
        for bad in (b"", b"<html>", b"d4:infod"):
            with self.assertRaises(links.BadLink):
                links.check_torrent_file(bad)


class Contents(unittest.TestCase):
    def offer(self, *pairs, torrent=None):
        self.videos, self.ask = contents.offer(torrent or pairs[0][0].split("/")[0],
                                               [{"name": n, "length": size} for n, size in pairs])
        self.names = [pairs[v["n"]][0] for v in self.videos]
        return [(v["label"], v["extra"]) for v in self.videos]

    def test_one_film_is_no_question(self):
        self.assertEqual(self.offer(
            ("F/film.mkv", 9_000), ("F/Sample/sample.mkv", 100), ("F/setup.exe", 5_000),
            ("F/film.eng.srt", 10), ("F/cover.jpg", 50), ("F/film.mkv.lnk", 50),
            ("F/Downloaded from www.site.com.txt", 5), ("F/www.site.com.mp4", 300), ("F/RARBG.mp4", 200),
            ("F/film-trailer.mp4", 400), ("F/intro.mp4", 20)), [("F", False), ("Film-Trailer", True)])
        self.assertFalse(self.ask)
        self.assertEqual(self.videos[0]["subs"], [3])

    def test_what_comes_with_a_film_is_offered_but_not_wanted_by_default(self):
        self.assertEqual(self.offer(
            ("The.Moth.2011.1080p-GRP/grp-moth.mkv", 9_000), ("The.Moth.2011.1080p-GRP/Featurettes/The.Road.to.Making.It.mkv", 40),
            ("The.Moth.2011.1080p-GRP/Extras/Full Documentary.mkv", 8_000), ("The.Moth.2011.1080p-GRP/Extras/Gag_Reel.mkv", 30),
            ("The.Moth.2011.1080p-GRP/Extras/Gag_Reel.srt", 1), ("The.Moth.2011.1080p-GRP/English.srt", 1)),
            [("The Moth (2011)", False), ("Full Documentary", True), ("Gag Reel", True), ("The Road to Making It", True)])
        self.assertTrue(self.ask)
        self.assertEqual([v["title"] for v in self.videos][1:3], ["The Moth: Full Documentary", "The Moth: Gag Reel"])
        self.assertEqual([v["subs"] for v in self.videos], [[5], [], [4], []])

    def test_a_season_with_everything(self):
        got = self.offer(*[(f"Show.S01/Show.S01E0{e}.{t}.720p.mkv", 900) for e, t in ((1, "Pilot"), (2, "The.Interview"))],
                         ("Show.S01/Bloopers.mkv", 5), ("Show.S01/Specials/Show.S00E01.Christmas.mkv", 800))
        self.assertEqual(got, [("S01E01 Pilot", False), ("S01E02 The Interview", False), ("S00E01 Christmas", False), ("Bloopers", True)])
        self.assertEqual([v["group"] for v in self.videos], ["Season 1", "Season 1", "Specials", "Extras"])
        self.assertEqual(self.videos[3]["title"], "Show: Bloopers")

    def test_seasons_named_only_by_their_folder(self):
        self.offer(*[(f"Ferry (Complete Series)/Season {s}/{e:02d} - Fog.mkv", 9) for s in (10, 2) for e in (1, 2)])
        self.assertEqual([v["title"] for v in self.videos], [f"Ferry S{s:02d}E{e:02d} Fog" for s in (2, 10) for e in (1, 2)])

    def test_a_film_about_a_trailer_is_still_a_film(self):
        self.assertEqual(self.offer(("Trailer Park/Trailer Park.mkv", 9_000)), [("Trailer Park", False)])
        self.assertEqual(self.offer(("Bonus/Extras/a.mkv", 9_000), ("Bonus/Extras/b.mkv", 900)), [("A", False), ("B", False)])

    def test_the_best_of_several_copies(self):
        self.offer(("n/night.mpeg", 900), ("n/night_512kb.mp4", 200), ("n/night.ogv", 300), ("n/night-720p.mp4", 700))
        self.assertEqual(self.names, ["n/night.mpeg"])
        self.assertFalse(self.ask)
        self.assertEqual(len(self.offer(("n/night.cd1.avi", 9), ("n/night.cd2.avi", 9))), 2)

    def test_order_and_limits(self):
        self.offer(("e10.mkv", 5), ("e9.mkv", 5), ("e1.mkv", 5), torrent="x")
        self.assertEqual(self.names, ["e1.mkv", "e9.mkv", "e10.mkv"])
        self.offer(("T/Boat.1995.mkv", 5), ("T/Boat.2.1999.mkv", 5))
        self.assertEqual(self.names, ["T/Boat.1995.mkv", "T/Boat.2.1999.mkv"])
        for bad in ([("a.rar", 5)], [("a.exe", 5)], [("a.mkv", 0)],
                    [(f"{i}.mkv", 5) for i in range(contents.MAX_OFFERED + 1)]):
            with self.assertRaises(contents.NothingToWatch):
                self.offer(*bad)

    def test_subtitles_go_with_their_episode(self):
        self.offer(("S/e1.mkv", 9), ("S/e2.mkv", 9), ("S/e1.en.srt", 1), ("S/e2.en.srt", 1), ("S/Subs/e2/2_English.srt", 1))
        self.assertEqual([v["subs"] for v in self.videos], [[2], [3, 4]])

    def test_a_huge_or_hostile_list_does_not_take_long(self):
        import time
        started = time.monotonic()
        self.offer(*[(f"P/Season {i % 40}/" + "S.a-" * 50 + f"{i}.trailer.mkv", 900 + i) for i in range(contents.MAX_OFFERED)])
        self.offer(*[("P/" + "(www. " * 300 + f"{i}.mkv", 900 + i) for i in range(50)])
        self.assertLess(time.monotonic() - started, 8)


class Titles(unittest.TestCase):
    def test_release_names(self):
        for name, title in {
                "x/The.Long.Day.1998.1080p.BluRay.x264-GRP.mkv": "The Long Day (1998)",
                "The Long Day (1998) [1080p] [BluRay] [5.1] [YTS.MX]": "The Long Day (1998)",
                "www.UIndex.org    -    The Long Day 1998 1080p WEB-DL DDP5 1 H 264-GRP": "The Long Day (1998)",
                "[ www.Site.com ] - The.Long.Day.1998.DVDRip.XviD-GRP": "The Long Day (1998)",
                "www.Site.com_-_The.Long.Day.1998.1080p.WEB.x265.10bit-GRP": "The Long Day (1998)",
                "www.1Site.boo - The Long Day (1998) Tamil WEB-DL - 1080p - 2.8GB - ESub.mkv": "The Long Day (1998)",
                "The.Long.Day.1998.REMASTERED.PROPER.1080p.BluRay.REMUX.AVC-GRP": "The Long Day (1998)",
                "the_long_day_512kb.mp4": "The Long Day", "The.Long.Day.1998": "The Long Day (1998)",
                "2001.A.Space.Odyssey.1968.2160p.UHD.mkv": "2001 A Space Odyssey (1968)",
                "2012.2009.1080p.BluRay": "2012 (2009)", "1917.1080p.BluRay.x264": "1917",
                "Charlottes.Web.1973.1080p.WEBRip.x264": "Charlottes Web (1973)",
                "Internal.Affairs.1990.1080p.BluRay": "Internal Affairs (1990)",
                "S.W.A.T.2003.1080p.BluRay": "S.W.A.T. (2003)", "M3GAN 2.0 (2025).mkv": "M3GAN 2.0 (2025)",
                "Dr. Strangelove (1964) Criterion Edition 1080p.mkv": "Dr. Strangelove (1964)",
                "a.mkv": "A", "": "Untitled", "../../etc/passwd": "Passwd"}.items():
            with self.subTest(name):
                self.assertEqual(titles.title_from(name), title)

    def test_episodes(self):
        for name, title in {
                "Show.Name.S01E02.The.Thing.720p.WEB-DL.mkv": "Show Name S01E02 The Thing",
                "Show.Name.S01E02.PROPER.1080p.WEB.h264-GRP[eztv.re].mkv": "Show Name S01E02",
                "Show Name - 1x02 - The Thing.avi": "Show Name S01E02 The Thing",
                "Show.Name.2019.S01E02E03.1080p": "Show Name (2019) S01E02-E03",
                "Show.Name.S02.COMPLETE.720p.WEBRip.x264-GRP[TGx]": "Show Name S02",
                "[Group] Title - 03 [1080p][AB12CD34].mkv": "Title 03",
                "[Group] Title no Anata e - 03v2 (1080p) [AB12CD34].mkv": "Title no Anata e 03"}.items():
            with self.subTest(name):
                self.assertEqual(titles.title_from(name), title)

    def test_folder_and_file_names_help_each_other(self):
        self.assertEqual(titles.titles_for("The.Long.Day.1998.1080p-GRP", ["x/grp-tld.mkv"]), ["The Long Day (1998)"])
        self.assertEqual(titles.titles_for("video", ["The.Long.Day.1998.mkv"]), ["The Long Day (1998)"])
        self.assertEqual(titles.titles_for("Show.Name.S01.720p", ["x/S01E01.mkv", "x/02 - Second.mkv", "x/Show.Name.S01E03.mkv"]),
                         ["Show Name S01E01", "Show Name 02 - Second", "Show Name S01E03"])
        self.assertEqual(titles.titles_for("The Long Day 1998", ["The.Long.Day.1998.CD1.avi", "The.Long.Day.1998.CD2.avi"]),
                         ["The Long Day (1998), part 1", "The Long Day (1998), part 2"])
        self.assertEqual(titles.titles_for("x", ["Film.Extended.Cut.1999.1080p.mkv", "Film.Theatrical.Cut.1999.1080p.mkv"]),
                         ["Film (1999), Extended", "Film (1999), Theatrical"])

    def test_no_name_takes_long(self):
        import time
        started = time.monotonic()
        for piece in ("a.", "(", "[", "www.", "s1e1", "1x", " - ", "[a]", "2001 ", "web ", "a-", "{ }", "S.", "e ", "\u0301"):
            titles.title_from(piece * 400)
        self.assertLess(time.monotonic() - started, 2)


class Subtitles(unittest.TestCase):
    def vet(self, *cues, length=7200):
        return subtitles.vet("WEBVTT\n\n" + "\n\n".join(cues), length)

    def test_only_words_survive(self):
        clean = self.vet(
            "STYLE\n::cue { background: url(https://evil.example/) }",
            "1\n00:01.000 --> 00:02.000 line:0 position:5%\n<v Bob><c.red><i>Hello</c> <script>alert(1)</script> &amp; co",
            "00:00:03.000 --> 00:00:04.000\n{\\an8}2 < 3 --> yes\x00\x1b")
        self.assertEqual(clean, "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<i>Hello alert(1) &amp; co</i>\n\n"
                                "00:00:03.000 --> 00:00:04.000\n2 &lt; 3 --&gt; yes\n")

    def test_adverts_go_and_dialogue_stays(self):
        speech = [f"00:{m:02d}:00.000 --> 00:{m:02d}:02.000\nLine {m}, said out loud" for m in range(1, 21)]
        speech[9] = "00:10:00.000 --> 00:10:02.000\nHe put the whole thing on cats.com before lunch"
        clean = self.vet("00:00:01.000 --> 00:00:03.000\nDownloaded from\nYTS.MX", *speech[:4],
                         "00:04:30.000 --> 00:04:32.000\nSync & corrections by somebody\nwww.addic7ed.com", *speech[4:],
                         "01:00:00.000 --> 01:00:05.000\nSupport us and become VIP member\nto remove all ads")
        self.assertEqual(clean.count("-->"), 20)
        self.assertIn("cats.com", clean)
        self.assertIsNone(self.vet("00:00:01.000 --> 00:00:03.000\nwww.example.com"))

    def test_nonsense_timing_goes(self):
        clean = self.vet("00:00:05.000 --> 00:00:01.000\nbackwards", "03:00:00.000 --> 03:00:01.000\ntoo late",
                         "00:00:01.000 --> 01:59:00.000\nwatermark", "00:00:02.000 --> 00:00:03.000\nm 0 0 l 100 0 100 100",
                         "01:59:59.000 --> 02:00:09.000\nlast words", "00:00:07.000 --> 00:00:08.000\ntwice",
                         "00:00:07.000 --> 00:00:08.000\ntwice")
        self.assertEqual(clean, "WEBVTT\n\n00:00:07.000 --> 00:00:08.000\ntwice\n\n"
                                "01:59:59.000 --> 02:00:00.000\nlast words\n")

    def test_names_in_the_menu(self):
        for (tag, words), expected in {
                ("eng", "SDH by www.site.com"): ("en", "English (hard of hearing)"),
                ("", "The.Long.Day.1998.1080p-GRP.pt-BR"): ("pt", "Portuguese (Brazil)"),
                ("", "2_English"): ("en", "English"), ("", "film.en.hi"): ("en", "English (hard of hearing)"),
                ("", "film.hi"): ("hi", "Hindi"), ("", "The.Italian.Job.1969"): ("", "Unknown language"),
                ("und", "<b>x</b>"): ("", "Unknown language")}.items():
            self.assertEqual(subtitles.describe(tag, words), expected)
        tracks = [{"n": 0, "label": "Unknown language"}, {"n": 1, "label": "French"}, {"n": 2, "label": "English"}, {"n": 3, "label": "English"}]
        self.assertEqual([t["label"] for t in subtitles.menu(tracks)], ["English", "English 2", "French", "Unknown language"])
        self.assertEqual([t["label"] for t in subtitles.menu(tracks[:1])], ["Subtitles"])


class Auth(unittest.TestCase):
    def test_passphrase(self):
        stored = auth.hash_passphrase("CORRECT", log_n=10)
        self.assertTrue(auth.check_passphrase("CORRECT", stored))
        self.assertFalse(auth.check_passphrase("WRONG", stored))
        self.assertFalse(auth.check_passphrase("CORRECT", "garbage"))
        self.assertNotIn("CORRECT", stored)

    def test_codes_survive_retyping(self):
        code = auth.new_code(12)
        self.assertEqual(auth.clean_code(f" {auth.grouped(code).lower()} "), code)

    def test_signed_links(self):
        key, media = "11" * 32, "aaaa"
        good = auth.sign_link(key, media, "2000")
        self.assertTrue(auth.link_is_good(key, media, "2000", good, now=1999))
        for changed in ((key, media, "2000", good, 2001), (key, "bbbb", "2000", good, 1999),
                        (key, media, "9999", good, 1999), ("22" * 32, media, "2000", good, 1999)):
            self.assertFalse(auth.link_is_good(*changed[:4], now=changed[4]))

    def test_limiter_counts_a_whole_ipv6_network_as_one(self):
        now = [0.0]
        limiter = auth.FailureLimiter(3, 60, clock=lambda: now[0])
        for i in range(3):
            self.assertFalse(limiter.blocked(auth.network_of("2001:db8::1")))
            limiter.fail(auth.network_of(f"2001:db8::{i}"))
        self.assertTrue(limiter.blocked(auth.network_of("2001:db8::ffff")))
        self.assertFalse(limiter.blocked(auth.network_of("2001:db8:0:1::1")))
        self.assertEqual(auth.network_of("::ffff:203.0.113.9"), auth.network_of("203.0.113.9"))
        now[0] = 61
        self.assertFalse(limiter.blocked(auth.network_of("2001:db8::1")))


class Playback(unittest.TestCase):
    def setUp(self):
        self.p = rooms.Playback("m", 100.0)

    def test_everyone_starts_at_the_same_future_moment(self):
        self.p.play(1000)
        self.assertEqual(self.p.at, 1000 + rooms.LEAD_MS)
        self.assertEqual(self.p.position(1000), 0)
        self.assertAlmostEqual(self.p.position(1000 + rooms.LEAD_MS + 5000), 5)

    def test_pause_seek_and_resume(self):
        self.p.play(0)
        self.p.pause(rooms.LEAD_MS + 10_000)
        self.assertAlmostEqual(self.p.pos, 10)
        self.assertAlmostEqual(self.p.position(10**9), 10)
        self.p.seek(50, 0)
        self.assertEqual((self.p.pos, self.p.playing), (50, False))
        self.p.play(0)
        self.p.seek(-5, 1000)
        self.assertEqual(self.p.position(1000), 0)
        self.p.seek(1e9, 1000)
        self.assertEqual(self.p.pos, 100)

    def test_the_end(self):
        self.p.play(0)
        self.p.settle(10**7)
        self.assertEqual((self.p.playing, self.p.pos), (False, 100))
        self.p.play(10**7)
        self.assertEqual((self.p.playing, self.p.pos), (True, 0))

    def test_nothing_plays_without_a_film(self):
        empty = rooms.Playback()
        empty.play(0)
        self.assertFalse(empty.playing)

    def test_the_browser_and_the_server_agree_on_where_the_film_is(self):       # sync.test.mjs reads the same file
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "moments.json"), encoding="utf-8") as handle:
            for case in json.load(handle):
                with self.subTest(case["why"]):
                    state = case["state"]
                    playback = rooms.Playback("m", state["duration"], state["playing"], state["pos"], state["at"], state["breaks"])
                    self.assertEqual(playback.moment(case["now"]), (case["pos"], case["left"]))
                    playback.settle(case["now"])        # and settling changes nothing about it
                    self.assertEqual(playback.moment(case["now"]), (case["pos"], case["left"]))
                    self.assertAlmostEqual(playback.position(case["now"] + 60_000), rooms.Playback(
                        "m", state["duration"], state["playing"], state["pos"], state["at"], state["breaks"]).position(case["now"] + 60_000))


class Intermissions(unittest.TestCase):
    def setUp(self):
        self.p = rooms.Playback("m", 7200.0, True, 0.0, 0.0)

    def at(self, minutes, seconds=0.0):
        """Film minutes, and seconds left of an intermission, after so many minutes on the clock."""
        pos, left = self.p.moment(minutes * 60_000 + seconds * 1000)
        return round(pos / 60, 2), round(left)

    def test_halfway_with_nobody_there(self):
        self.p.plan("half", 600, 0)
        self.assertEqual([self.at(59), self.at(60), self.at(69), self.at(70), self.at(130), self.at(500)],
                         [(59, 0), (60, 600), (60, 60), (60, 0), (120, 0), (120, 0)])

    def test_every_hour_but_not_just_before_the_end(self):
        self.p.duration = 3 * 3600 + 600
        self.p.plan("hour", 300, 0)
        self.assertEqual(self.p.breaks, [[3600, 300], [7200, 300]])
        self.assertEqual(self.at(3 * 60), (170, 0))

    def test_short_films_play_through_unless_someone_asks(self):
        self.p.duration = 1500
        self.p.plan("half", 600, 0)
        self.assertEqual(self.p.breaks, [])
        self.p.plan("half", 600, 0, asked=True)
        self.assertEqual(self.p.breaks, [[750, 600]])

    def test_it_waits_for_a_quiet_moment(self):
        self.p.quiet = [100, 3500.5, 3650, 7000]
        self.p.plan("half", 600, 0)
        self.assertEqual(self.p.breaks[0][0], 3650)
        self.p.quiet = [3000]
        self.p.plan("half", 600, 0)
        self.assertEqual(self.p.breaks[0][0], 3600)

    def test_jumping_past_it_skips_it_and_jumping_back_keeps_it(self):
        self.p.plan("half", 600, 0)
        self.p.seek(600, 0)
        self.assertEqual(len(self.p.breaks), 1)
        self.p.seek(4000, 0)
        self.p.seek(0, 0)
        self.assertEqual(self.p.breaks, [])

    def test_during_one(self):
        def begin():
            self.p = rooms.Playback("m", 7200.0, True, 0.0, 0.0)
            self.p.plan("half", 600, 0)
        begin()
        self.p.play(62 * 60_000)                                       # ends it early
        self.assertEqual((self.p.pos, self.p.playing, self.p.breaks), (3600, True, []))
        begin()
        self.p.pause(62 * 60_000)                                      # makes it last
        self.assertEqual(self.at(500), (60, 0))
        self.assertEqual((self.p.playing, self.p.breaks), (False, []))
        begin()
        self.p.seek(3570, 62 * 60_000)                                 # rewinds a little, and stays on
        self.assertEqual([self.at(63), self.at(71)], [(59.5, 420), (60.5, 0)])
        begin()
        self.assertTrue(self.p.more(300, 62 * 60_000))
        self.assertEqual([self.at(74), self.at(76)], [(60, 60), (61, 0)])
        self.assertFalse(self.p.more(300, 80 * 60_000))
        begin()
        self.p.cancel(62 * 60_000)
        self.assertEqual(self.p.position(62 * 60_000 + rooms.LEAD_MS + 1000), 3601)

    def test_one_that_somebody_asks_for(self):
        self.p.plan("hour", 600, 0)
        self.assertTrue(self.p.rest(300, 50 * 60_000, 300))            # in five minutes, instead of the one at 1:00
        self.assertEqual(self.p.breaks, [[3300, 300]])
        self.p.pause(51 * 60_000)
        self.assertTrue(self.p.rest(120, 52 * 60_000))                 # now, although the film is paused
        self.assertEqual([self.at(53), self.at(55)], [(51, 60), (52, 0)])
        self.p.seek(7199.5, 60 * 60_000)
        self.assertFalse(self.p.rest(300, 60 * 60_000))
        self.assertFalse(self.p.rest(300, 60 * 60_000, 300))

    def test_a_restart_of_the_server_in_the_middle(self):
        self.p.plan("half", 600, 0)
        self.p.settle(61 * 60_000)
        kept = json.loads(json.dumps([self.p.playing, self.p.pos, self.p.at, self.p.breaks]))
        self.p = rooms.Playback("m", 7200.0, *kept)
        self.assertEqual([self.at(62), self.at(71)], [(60, 480), (61, 0)])


class Rooms(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.room = rooms.Room("r", "Room", rooms.Playback("m", 100))

    def join(self, number, name, role="viewer"):
        return self.room.join({"id": number, "name": name, "role": role})

    async def test_roles_and_removal_reach_the_right_people(self):
        ana, ben = self.join("1", "Ana"), self.join("2", "Ben")
        self.room.set_role("1", "mod")
        self.assertEqual(ana.latest["you"]["role"], "mod")
        self.assertEqual(ben.latest["you"]["role"], "viewer")
        self.room.report("2", "buffering")
        await asyncio.sleep(0.4)
        self.assertEqual([(p["name"], p["role"], p["condition"]) for p in ana.latest["roster"]],
                         [("Ana", "mod", "ok"), ("Ben", "viewer", "buffering")])
        self.room.remove("2")
        self.assertTrue(ben.closed and not ana.closed)

    async def test_someone_removed_cannot_use_the_same_link_from_the_same_place(self):
        self.join("1", "Ana")
        self.room.came_from("1", "203.0.113.9")
        self.room.came_from("2", "198.51.100.4")
        self.room.remove("1")
        self.assertEqual(self.room.barred, {"203.0.113.9"})
        self.room.link_changed("NEWCODE")
        self.assertEqual(self.room.barred, set())

    async def test_only_people_in_charge_hear_about_a_new_link(self):
        host, viewer = self.join("host", "Kim", "host"), self.join("1", "Ana")
        self.room.link_changed("NEWCODE")
        self.assertEqual(host.latest["link"], {"code": "NEWCODE"})
        self.assertNotIn("link", viewer.latest)

    async def test_nobody_can_pass_for_someone_else(self):
        self.join("1", "Ana")
        for typed, shown in {"Ana": "Ana 2", " a n a ": " a n a  2", "ＡＮＡ": "ＡＮＡ 2", "\u0410\u043d\u0430": "\u0410\u043d\u0430", "\u0410na": "\u0410na 2", "K1m": "K1m 2",
                             "Kim": "Kim 2", "HOST": "HOST 2",
                             "Ben": "Ben", "🎬": "🎬"}.items():
            self.assertEqual(self.room.free_name(typed, "9", "Kim"), shown)
        self.assertEqual(self.room.free_name("Ana", "1", "Kim"), "Ana")

    async def test_a_slow_viewer_gets_the_latest_state_but_every_message(self):
        slow = self.join("1", "A")
        for second in range(50):
            self.room.playback.seek(second, 0)
            self.room.announce(0)
            self.room.say({"id": second, "by": "2", "name": "B", "role": "viewer", "said": f"line {second}"})
        events = slow.events()
        self.assertIn(b"retry", await anext(events))
        batch = await anext(events)
        self.assertEqual((batch.count(b"event: state"), batch.count(b"event: said")), (1, 50))
        self.assertIn(b'"pos": 49', batch)
        await events.aclose()

    async def test_a_stuck_viewer_is_made_to_start_again(self):
        stuck = self.join("1", "A")
        for n in range(rooms.FAR_BEHIND + 1):
            self.room.say({"id": n, "by": "2", "name": "B", "role": "viewer", "said": "x"})
        self.assertTrue(stuck.closed)
        self.assertEqual(len(self.room.chat), rooms.CHAT_KEPT)

    async def test_deleted_messages_do_not_come_back(self):
        for n in range(4):
            self.room.say({"id": n, "by": str(n % 2), "name": "B", "role": "viewer", "said": "x"})
        ana = self.join("5", "Ana")
        self.room.unsay(lambda line: line["by"] == "1")
        self.assertEqual(ana.queue[-1], ("unsaid", [1, 3]))
        self.assertEqual([line["id"] for line in self.join("6", "Ben").queue[0][1]], [0, 2])

    async def test_the_first_people_all_get_different_colours(self):
        self.room = rooms.Room("r", "Room", rooms.Playback(), [{"id": 1, "by": "x"}, {"id": 2, "by": "host"}, {"id": 3, "by": "x"}])
        self.assertEqual([line["tint"] for line in self.room.chat], [0, "host", 0])
        for number in range(6):
            self.join(str(number), "N")
        self.assertEqual(len({p["tint"] for p in self.room.roster()} | {0}), 7)

    async def test_a_plan_for_intermissions_goes_for_every_long_film(self):
        ana = self.join("1", "Ana")
        self.assertIsNone(self.room.intermission("half", 600, 0))
        self.room.load("a", 5000, 0)
        self.assertEqual(self.room.playback.breaks, [[2500, 600]])
        self.room.load("b", 1500, 0)
        self.assertEqual(self.room.playback.breaks, [])
        self.room.load("c", 8000, 0, quiet=[4100])
        self.room.intermission("length", 900, 0)
        self.room.announce(0)
        self.assertEqual((ana.latest["state"]["breaks"], ana.latest["state"]["plan"], ana.latest["state"]["rest"]), ([[4100, 900]], "half", 900))
        self.room.play(0)
        self.room.play(10**8)                       # long over, so this starts it again
        self.assertEqual((self.room.playback.pos, self.room.playback.breaks), (0, [[4100, 900]]))
        self.room.intermission("off", 0, 10**8)
        self.assertEqual((self.room.playback.breaks, self.room.state()["plan"]), ([], None))
        for wrong in ("more", "sometimes"):
            self.assertTrue(self.room.intermission(wrong, 300, 0))
        self.room.load(None, 0, 0)
        self.assertTrue(self.room.intermission("now", 300, 0))

    async def test_talking_too_fast(self):
        now = [0.0]
        pace = rooms.Pace(3, 2, clock=lambda: now[0])
        self.assertEqual([pace.allow() for _ in range(4)], [True, True, True, False])
        now[0] = 2
        self.assertEqual([pace.allow() for _ in range(2)], [True, False])

    async def test_voting(self):
        ana, ben = self.join("1", "Ana"), self.join("2", "Ben")
        self.assertEqual(ana.latest["vote"], {"open": False})
        self.room.open_vote()
        for who, film in (("1", "x"), ("2", "x"), ("3", "y"), ("2", "y"), ("3", None)):
            self.room.vote(who, film)
        self.assertEqual(self.room.ballot("1"), {"open": True, "counts": {"x": 1, "y": 1}, "mine": "x"})
        self.room.remove("1")
        self.room.film_gone("y")
        self.assertEqual(self.room.ballot("2"), {"open": True, "counts": {}, "mine": None})
        self.room.close_vote()
        self.assertEqual(ben.latest["vote"], {"open": False})


class Scgi(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import socket
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "s")
        sock = socket.socket(socket.AF_UNIX)
        sock.bind(self.path)
        sock.listen()

        async def handler(req):
            if req.path == "/boom":
                raise RuntimeError("private detail")
            if req.path == "/split":
                return scgi.Response(200, b"", {"X": "a\r\nSet-Cookie: b"})
            return {"/echo": lambda: scgi.Response.json({"got": req.json(), "root": req.local_root})}[req.path]()
        self.server = asyncio.create_task(scgi.serve(sock, handler))
        await asyncio.sleep(0.05)

    async def asyncTearDown(self):
        self.server.cancel()

    async def ask(self, raw):
        reader, writer = await asyncio.open_unix_connection(self.path)
        writer.write(raw)
        writer.write_eof()
        reply = await asyncio.wait_for(reader.read(), 5)
        writer.close()
        return reply

    async def test_round_trip(self):
        status, data = await asyncio.to_thread(scgi.call, self.path, "POST", "/echo", {"a": 1})
        self.assertEqual((status, data["got"]), (200, {"a": 1}))
        self.assertEqual(data["root"], os.geteuid() == 0)

    async def test_the_command_line_flag_alone_is_not_enough(self):
        # nginx never sends BLANKETFORT_CLI, and a header can only arrive as HTTP_*.
        extra = {"BLANKETFORT_CLI": "0", "HTTP_BLANKETFORT_CLI": "1"}
        _, data = await asyncio.to_thread(scgi.call, self.path, "POST", "/echo", {}, extra=extra)
        self.assertFalse(data["root"])

    async def test_broken_requests_are_dropped(self):
        for raw in (b"", b"abc", b"99999999:", b"5:hello,", b"-1:x,", b"4:a\0b,,",
                    b"24:CONTENT_LENGTH\x00-5\x00SCGI\x00,"):
            self.assertEqual(await self.ask(raw), b"")
        head = b"CONTENT_LENGTH\x0099999999\x00"
        self.assertIn(b"413", await self.ask(str(len(head)).encode() + b":" + head + b","))

    async def test_errors_do_not_leak_details(self):
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()):
            for path in ("/boom", "/split"):
                status, data = await asyncio.to_thread(scgi.call, self.path, "GET", path)
                self.assertEqual(data if status == 500 else {}, data)
                self.assertNotIn("private", str(data))

    async def test_bad_json(self):
        for body in (b"{", b"[]", b"[" * 100_000):
            status, _ = await asyncio.to_thread(scgi.call, self.path, "POST", "/echo", raw=body)
            self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
