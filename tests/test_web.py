"""Parts of the web app that need no database. They do need Debian's python3-psycopg."""

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from app import web
except ImportError:
    web = None

from app.scgi import Reject, Request

FILM, OTHER = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"


@unittest.skipUnless(web, "psycopg is not installed")
class FilmAddress(unittest.IsolatedAsyncioTestCase):
    """A TV has no cookie, so the address of a film says who it is for."""

    def setUp(self):
        self.app = web.App(None)
        self.app.settings = {"film_key": "ab" * 32, "link_key": "cd" * 32}
        self.guest = web.Who(b"\1" * 32, library=True)
        self.people = {self.guest.token: self.guest}

        async def session(token):
            return self.people.get(token, web.Who())

        async def no_seat(*_):
            return None
        self.app.session, self.app.one = session, no_seat

    async def get(self, path):
        """What the app answers to someone without a cookie."""
        try:
            return (await self.app.handle(Request({"REQUEST_METHOD": "GET", "DOCUMENT_URI": path}, b""))).headers
        except Reject as refusal:
            return refusal.status

    async def test_it_works_on_a_tv(self):
        answer = await self.get(self.app.film_address(self.guest, FILM))
        self.assertEqual(answer["X-Accel-Redirect"], f"/_library/{FILM}/video.mp4")
        self.assertEqual(answer["Cross-Origin-Resource-Policy"], "cross-origin")

    async def test_it_ends_with_the_right_to_watch(self):
        address = self.app.film_address(self.guest, FILM)
        self.guest.library = False
        self.assertEqual(await self.get(address), 403)
        self.guest.library = True
        self.assertIsInstance(await self.get(address), dict)
        del self.people[self.guest.token]
        self.assertEqual(await self.get(address), 403)

    async def test_open_to_everyone(self):
        address = self.app.film_address(web.Who(), FILM)
        self.assertEqual(await self.get(address), 403)
        self.app.settings["public"] = "1"
        self.assertIsInstance(await self.get(address), dict)

    async def test_nothing_in_it_can_be_changed(self):
        _, _, film, seat, expires, signature, name = self.app.film_address(self.guest, FILM).split("/")
        self.people[b"\2" * 32] = web.Who(b"\2" * 32, admin=True)
        for parts in ((OTHER, seat, expires, signature), (film, "02" * 32, expires, signature), (film, "public", expires, signature),
                      (film, seat, str(int(expires) + 1), signature), (film, seat, expires, signature[:-1] + "-"),
                      (film, seat, "1000000000", web.auth.sign_link(self.app.settings["film_key"], f"{film}/{seat}", "1000000000"))):
            self.assertEqual(await self.get("/".join(["", "film", *parts, name])), 403)
        # Links for other players are signed with another key.
        self.assertEqual(await self.get(f"/s/{film}/{expires}/{signature}/x.mp4"), 403)

    def test_it_stays_the_same_for_a_while_and_lasts_a_day(self):
        address = self.app.film_address(self.guest, FILM)
        self.assertEqual(address, self.app.film_address(self.guest, FILM))
        left = int(address.split("/")[4]) - web.time.time()
        self.assertTrue(24 * 3600 <= left <= 36 * 3600)


@unittest.skipUnless(web, "psycopg is not installed")
class Codes(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.app, self.looked_up = web.App(None), []
        self.app.settings = {"admin": web.auth.hash_code("A" * 20, log_n=4)}

        async def one(sql, *_):
            self.looked_up.append("room" if "rooms" in sql else "co-host" if "AND cohost" in sql else "library")
        self.app.one = one

    async def enter(self, code, ip="203.0.113.9"):
        request = Request({"REQUEST_METHOD": "POST", "DOCUMENT_URI": "/api/enter", "CONTENT_TYPE": "application/json",
                           "HTTP_SEC_FETCH_SITE": "same-origin", "REMOTE_ADDR": ip}, web.json.dumps({"code": code}).encode())
        try:
            return (await self.app.handle(request)).status
        except Reject as refusal:
            return refusal.status

    async def test_the_length_says_what_it_is_for(self):
        for code, kind in (("A" * 8, "room"), ("AAAA-aaaa-AAAA", "library"), ("https://x.example/#" + "A" * 16, "co-host")):
            self.looked_up.clear()
            self.assertEqual((await self.enter(code), self.looked_up), (404, [kind]))
        self.looked_up.clear()
        self.assertEqual((await self.enter("B" * 20), self.looked_up), (404, []))      # not the host's

    async def test_junk_is_refused_without_a_look(self):
        for junk in ("", "hello", "A" * 7, "A" * 9, "A" * 21, "A" * 5000, None, 5, ["A" * 8], {"code": "A" * 8}):
            self.assertEqual(await self.enter(junk), 404)
        self.assertEqual((self.looked_up, len(self.app.failures.failures)), ([], 0))

    async def test_guessing_runs_out_for_every_kind_at_once(self):
        kinds = ["A" * 8, "A" * 12, "A" * 16, "B" * 20]
        self.assertEqual([await self.enter(kinds[n % 4]) for n in range(12)], [404] * 10 + [429] * 2)
        self.assertEqual(await self.enter("A" * 20), 429)                              # even with the right one
        self.assertEqual(await self.enter("A" * 8, "198.51.100.7"), 404)               # others are not held up


@unittest.skipUnless(web, "psycopg is not installed")
class PlayingOn(unittest.IsolatedAsyncioTestCase):
    """A room where everything lasts a fraction of a second."""

    async def asyncSetUp(self):
        for name, value in (("COUNTDOWN", 0.2), ("VOTE_COUNTDOWN", 0.4), ("GATHER_MS", 0), ("LEAD_MS", 0)):
            self.addCleanup(setattr, web.rooms, name, getattr(web.rooms, name))
            setattr(web.rooms, name, value)
        self.library = ["Fog S01E01", "Fog S01E02", "Fog S01E03", "Moth (2011)"]
        self.app, self.saved = web.App(None), []

        async def films():
            return web.titles.shelve([{"id": title, "title": title} for title in self.library])

        async def one(_sql, film):
            return {"id": film, "title": film, "duration": 0.3, "quiet": []} if film in self.library else None

        async def save(room):
            self.saved.append(room.playback.media_id)
        self.app.films, self.app.one, self.app.save = films, one, save
        self.room = web.rooms.Room("r", "Room", web.rooms.Playback("Fog S01E01", 0.3))
        self.room.ring = self.app.ring
        self.ana = self.room.join({"id": "1", "name": "Ana", "role": "viewer"})
        self.addCleanup(self.room.end)

    async def start(self):
        now = web.rooms.now_ms()
        self.room.touch()
        self.room.play(now)
        await self.app.changed(self.room, now)

    @property
    def on(self):
        return self.room.playback.media_id

    async def test_one_episode_after_another_until_the_last(self):
        await self.start()
        self.assertEqual(self.room.upcoming, {"id": "Fog S01E02", "title": "Fog S01E02", "by": "next"})
        await asyncio.sleep(0.4)
        self.assertEqual(self.on, "Fog S01E01")
        self.assertTrue(self.ana.latest["state"]["starts"])
        await asyncio.sleep(0.2)
        self.assertEqual((self.on, self.room.playback.playing, self.room.starts), ("Fog S01E02", True, None))
        await asyncio.sleep(1.2)
        self.assertEqual((self.on, self.room.playback.playing, self.room.upcoming), ("Fog S01E03", False, None))
        self.assertEqual(self.saved[-1], "Fog S01E03")

    async def test_the_leader_of_the_vote_comes_first_and_the_others_after_it(self):
        await self.start()
        self.room.open_vote(0)
        self.room.vote("1", "Moth (2011)")
        self.room.vote("2", "Moth (2011)")
        self.room.vote("3", "Fog S01E03")
        await asyncio.sleep(0.9)
        self.assertEqual((self.on, dict(self.room.standing())), ("Moth (2011)", {"Fog S01E03": 1}))
        await asyncio.sleep(0.7)
        self.assertEqual((self.on, self.room.leader()), ("Fog S01E03", None))

    async def test_a_vote_that_comes_in_after_the_end(self):
        self.room.load("Moth (2011)", 0.3, 0)
        await self.start()
        await asyncio.sleep(0.5)
        self.assertEqual((self.room.upcoming, self.room.starts), (None, None))
        self.room.open_vote(0)
        self.room.vote("1", "Fog S01E03")
        await self.app.foresee(self.room)
        self.assertTrue(self.room.starts)
        await asyncio.sleep(0.5)
        self.assertEqual(self.on, "Fog S01E03")

    async def test_someone_wants_to_stay(self):
        await self.start()
        await asyncio.sleep(0.4)
        self.room.touch(stay=True)
        await self.app.changed(self.room, web.rooms.now_ms())
        await asyncio.sleep(0.4)
        self.assertEqual((self.on, self.room.starts, self.room.upcoming["id"]), ("Fog S01E01", None, "Fog S01E02"))

    async def test_nobody_is_there_any_more(self):
        await self.start()
        self.room.leave(self.ana)
        await asyncio.sleep(0.7)
        self.assertEqual(self.on, "Fog S01E01")
        self.room.join({"id": "2", "name": "Ben", "role": "viewer"})       # the next day
        await self.app.foresee(self.room)
        self.assertIsNone(self.room.starts)

    async def test_random_episodes_do_not_repeat(self):
        self.library = [f"Fog S01E0{n}" for n in range(1, 7)]
        self.room.follow = "random"                                        # the room was opened with the first
        order = []
        for _ in self.library:
            order.append(self.on)
            await self.app.foresee(self.room)
            picked = self.room.upcoming["id"]
            await self.app.foresee(self.room)                              # looking again does not draw again
            self.assertEqual(self.room.upcoming, {"id": picked, "title": picked, "by": "random"})
            await self.app.go_on(self.room)
        self.assertEqual(sorted(order), self.library)

    async def test_what_follows_is_removed_from_the_library(self):
        await self.start()
        await asyncio.sleep(0.4)
        self.library = ["Fog S01E01"]
        await asyncio.sleep(0.4)
        self.assertEqual((self.on, self.room.starts, self.room.upcoming), ("Fog S01E01", None, None))

    async def test_closing_the_room_ends_the_countdown(self):
        await self.start()
        await asyncio.sleep(0.4)
        self.room.end()
        await asyncio.sleep(0.4)
        self.assertEqual(self.on, "Fog S01E01")


if __name__ == "__main__":
    unittest.main()
