"""The address a film is fetched from. A TV has no cookie, so the address says who it is for.
Needs Debian's python3-psycopg."""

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


if __name__ == "__main__":
    unittest.main()
