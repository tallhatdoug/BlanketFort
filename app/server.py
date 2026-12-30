"""The core of the web app: who is asking, what they may do, and what follows in a room.

It answers SCGI from nginx and talks to Postgres, both over Unix sockets. It has no network
access of its own, and it never touches video bytes: it only tells nginx "yes, send that". What
can be asked is in web.py and room_routes.py.
"""

import asyncio
import os
import re
import time
import traceback
import unicodedata

from psycopg.types.json import Jsonb

from . import auth, links, rooms, titles
from .scgi import EventStream, Reject, Response

COOKIE = "__Host-blanketfort"
SESSION_DAYS = 14
UNNAMED = "Screening room"
ROOM_CODE, INVITE_CODE, COHOST_CODE, HOST_CODE = 8, 12, 16, 20     # the length says what a code is for
UUID = "[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
SEATED = re.compile(rf"/as/(?P<seat>[0-9a-f]{{64}})/(?P<expires>\d{{10,11}})/(?P<signature>[\w-]{{24}})"
                    rf"(?P<path>/api/rooms/(?P<room>{UUID})(?:/(?:events|films?))?)")
ROUTES = []


def route(method, pattern, need="anyone"):
    regex = re.compile(re.sub(r"\{([a-z]+)\}", rf"(?P<\1>{UUID})", pattern))

    def register(function):
        ROUTES.append((method, regex, need, function))
        return function
    return register


class Who:
    """What a browser session is allowed to do outside any particular room."""

    def __init__(self, token=None, admin=False, library=False, cohost=None):
        self.token, self.admin, self.cohost = token, admin, cohost       # a co-host's name, or None
        self.crew = bool(admin or cohost)
        self.library = bool(library or self.crew)


class App:
    def __init__(self, pool):
        self.pool = pool
        self.settings = {}
        self.sessions = {}        # token digest -> (Who, monotonic time to look again)
        self.live = {}            # room id -> rooms.Room
        self.may_watch = {}       # (token digest, media id) -> monotonic time to look again
        self.shelf = (0, [])      # the library, and until when that is recent enough
        self.failures = auth.FailureLimiter(limit=10, window=900)
        self.hashing = asyncio.Lock()
        self.waiting_logins = 0
        self.tasks = set()

    # Database helpers

    async def run(self, sql, *args):
        async with self.pool.connection() as conn:
            return (await conn.execute(sql, args)).rowcount

    async def all(self, sql, *args):
        async with self.pool.connection() as conn:
            return await (await conn.execute(sql, args)).fetchall()

    async def one(self, sql, *args):
        async with self.pool.connection() as conn:
            return await (await conn.execute(sql, args)).fetchone()

    async def set(self, key, value):
        await self.run("INSERT INTO settings (key, value) VALUES (%s, %s) "
                       "ON CONFLICT (key) DO UPDATE SET value = excluded.value", key, value)
        self.settings[key] = value

    async def start(self):
        self.settings = {r["key"]: r["value"] for r in await self.all("SELECT * FROM settings")}
        for key in ("link_key", "film_key"):
            if key not in self.settings:
                await self.set(key, os.urandom(32).hex())

    async def tidy_forever(self):
        while True:
            await self.run("DELETE FROM sessions WHERE expires_at < now()")
            now = time.monotonic()
            self.may_watch = {k: t for k, t in self.may_watch.items() if t > now}
            self.sessions = {k: v for k, v in self.sessions.items() if v[1] > now}
            await asyncio.sleep(3600)

    # Who is asking

    @property
    def public(self):
        return self.settings.get("public") == "1"

    @property
    def host_name(self):
        return self.settings.get("host_name") or "Host"

    async def identify(self, req):
        if req.local_root:
            return Who(admin=True)
        cookie = req.cookies.get(COOKIE)
        if not cookie or len(cookie) > 100:
            return Who()
        return await self.session(auth.digest(cookie))

    async def session(self, token):
        known = self.sessions.get(token)
        if known and known[1] > time.monotonic():
            return known[0]
        row = await self.one("SELECT admin, library, cohost FROM sessions "
                             "WHERE token = %s AND expires_at > now()", token)
        if not row:
            return Who()
        who = Who(token, row["admin"], row["library"], row["cohost"])
        self.sessions[token] = (who, time.monotonic() + 60)
        return who

    async def new_session(self, admin=False):
        cookie = auth.new_token()
        token = auth.digest(cookie)
        await self.run("INSERT INTO sessions (token, admin, expires_at) "
                       "VALUES (%s, %s, now() + make_interval(days => %s))", token, admin, SESSION_DAYS)
        header = (f"{COOKIE}={cookie}; Path=/; Max-Age={SESSION_DAYS * 86400}; "
                  "Secure; HttpOnly; SameSite=Strict")
        return Who(token, admin), {"Set-Cookie": header}

    async def forget(self, token):
        """Signed out, or signed in as someone else."""
        await self.run("DELETE FROM sessions WHERE token = %s", token)
        self.sessions.pop(token, None)
        for room in self.live.values():
            room.hang_up(lambda stream: stream.token == token)

    async def set_cohost(self, token, name):
        """Make someone a co-host under this name, or with no name, take that back."""
        await self.run("UPDATE sessions SET cohost = %s WHERE token = %s", name, token)
        self.sessions.pop(token, None)
        for seat in await self.all("SELECT id::text, room_id::text, role FROM members WHERE session = %s", token):
            if seat["room_id"] in self.live:
                self.live[seat["room_id"]].set_role(seat["id"], "cohost" if name else seat["role"])

    async def may_see(self, who, media):
        """With access to the library, any film. Otherwise the one that is on in their room."""
        if who.library or self.public:
            return
        key = (who.token, media)
        if self.may_watch.get(key, 0) < time.monotonic():
            seat = who.token and await self.one(
                "SELECT 1 FROM members m JOIN rooms r ON r.id = m.room_id "
                "WHERE m.session = %s AND NOT m.removed AND r.media_id = %s", who.token, media)
            if not seat:
                raise Reject(403, "Join a room or use an invite to watch this.")
            self.may_watch[key] = time.monotonic() + 10

    def film_address(self, who, media):
        """Where one person gets a film. An Apple TV or a Chromecast fetches it by itself and has
        no cookie to show, so who it is for is in the address. It works only as long as that
        person may watch, and stays the same for half a day, so that browsers reuse what they
        have loaded."""
        return f"/film/{media}/{self.signed(media, who.token.hex() if who.token else 'public')}/video.mp4"

    def signed(self, thing, seat):
        expires = str((int(time.time()) // 43200 + 3) * 43200)
        return f"{seat}/{expires}/{auth.sign_link(self.settings['film_key'], f'{thing}/{seat}', expires)}"

    def seat_address(self, who, room_id):
        """Where someone's page reads what goes on in a room. It does that without the cookie,
        because a browser puts everything that has one on the same connection as the film, and there
        it can get stuck behind a film that is paused. So this address says who is asking, too."""
        return f"/as/{self.signed('room ' + room_id, who.token.hex())}/api/rooms/{room_id}"

    async def seated(self, address):
        if not auth.link_is_good(self.settings["film_key"], f"room {address['room']}/{address['seat']}",
                                 address["expires"], address["signature"]):
            raise Reject(403, "This address has expired.")
        return await self.session(bytes.fromhex(address["seat"]))

    async def member(self, who, room_id):
        """This person's place in a room, or a refusal."""
        if who.admin:
            return {"id": "host", "name": self.host_name, "role": "host"}
        row = who.token and await self.one(
            "SELECT id::text, name, role FROM members "
            "WHERE room_id = %s AND session = %s AND NOT removed", room_id, who.token)
        if not row:
            raise Reject(403, "Open this room with its link first.")
        return {**row, "role": "cohost"} if who.cohost else row

    async def controller(self, who, room_id, least="mod"):
        member = await self.member(who, room_id)
        if rooms.RANK[member["role"]] < rooms.RANK[least]:
            raise Reject(403, "Only the host, co-hosts and moderators run this room." if least == "mod"
                         else "Only the host and co-hosts can do that.")
        return member

    async def room(self, room_id):
        if room_id in self.live:
            return self.live[room_id]
        row = await self.one(
            "SELECT r.*, coalesce(m.duration, 0) AS duration, coalesce(m.quiet, '[]') AS quiet FROM rooms r "
            "LEFT JOIN media m ON m.id = r.media_id WHERE r.id = %s", room_id)
        if not row:
            raise Reject(404, "That room has closed.")
        playback = rooms.Playback(row["media_id"] and str(row["media_id"]), row["duration"],
                                  row["playing"], row["pos"], row["at_ms"], row["breaks"], row["quiet"])
        chat = await self.all('SELECT id, member AS "by", name, role, said, key FROM chat WHERE room_id = %s '
                              "ORDER BY id DESC LIMIT %s", room_id, rooms.CHAT_KEPT)
        room = self.live.get(room_id)
        if not room:
            room = self.live[room_id] = rooms.Room(room_id, row["name"], playback, chat[::-1], row["plan"], row["follow"])
            room.ring, now, ends = self.ring, rooms.now_ms(), playback.ends()
            if not playback.over(now):
                room.set_alarm(now)
            elif ends and ends > now - 60000:    # it ended while the app restarted, so people are on their way back
                asyncio.get_running_loop().call_later(3, self.ring, room)
            else:
                room.stay = True
            await self.foresee(room)
        return room

    async def save(self, room):
        p = room.playback
        await self.run("UPDATE rooms SET media_id = %s, playing = %s, pos = %s, at_ms = %s, breaks = %s, plan = %s, "
                       "follow = %s WHERE id = %s", p.media_id, p.playing, p.pos, p.at, Jsonb(p.breaks),
                       room.plan and Jsonb(room.plan), room.follow, room.id)

    async def ready_media(self, media_id):
        row = re.fullmatch(UUID, str(media_id)) and await self.one(
            "SELECT id::text, title, duration, quiet, subs FROM media "
            "WHERE id = %s AND state = 'ready' AND NOT remove", media_id)
        if not row:
            raise Reject(404, "That is not in the library.")
        return row

    async def films(self):
        """What can be watched, in the order to show it. Everyone who looks in the same moment gets
        the same list."""
        until, films = self.shelf
        if until < time.monotonic():
            films = titles.shelve(await self.all(
                "SELECT id::text, title, duration, width, height, size_bytes AS size, subs "
                "FROM media WHERE state = 'ready' AND NOT remove ORDER BY added_at DESC, position"))
            self.shelf = time.monotonic() + 1.5, films
        return films

    # What follows in a room

    async def foresee(self, room):
        """Settle what comes after the film that is on: the leader of the vote, or else another
        episode. If the film is over already, the countdown to it starts."""
        asked = _, leader, follow = room.turn, room.leader(), room.follow
        found, by, in_show = None, "vote", False
        if leader:
            found = await self.one("SELECT id::text, title FROM media WHERE id = %s AND state = 'ready' AND NOT remove", leader)
        if not found and room.playback.media_id:
            films, on, by = await self.films(), room.playback.media_id, follow
            in_show = bool(titles.following(films, on, "random"))
            if follow == "random" and room.upcoming and room.upcoming["by"] == "random":     # drawn already
                found = next((film for film in films if film["id"] == room.upcoming["id"]), None)
            if follow != "off":
                found = found or titles.following(films, on, follow, room.played)
        if asked == (room.turn, room.leader(), room.follow):      # or else whoever changed that asks again
            room.prepare(found and {"id": found["id"], "title": found["title"], "by": by}, in_show, rooms.now_ms())

    def ring(self, room):
        """The film has run out, or the countdown after it has."""
        async def answer():
            try:
                if not room.starts:
                    if room.playback.over(rooms.now_ms()) and not room.streams:
                        room.stay = True                                # nobody is here to see it
                    await self.foresee(room)
                    room.announce()
                    await self.save(room)
                elif room.streams:
                    await self.go_on(room)
                else:
                    room.touch(stay=True)
            except Exception:
                traceback.print_exc()
        task = asyncio.ensure_future(answer())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def go_on(self, room):
        """Put on what follows, and start it."""
        turn, upcoming = room.turn, room.upcoming
        film = upcoming and await self.one(
            "SELECT id::text, duration, quiet FROM media WHERE id = %s AND state = 'ready' AND NOT remove", upcoming["id"])
        if room.turn != turn:
            return
        now = rooms.now_ms()
        if film:
            room.load(film["id"], film["duration"], now, film["quiet"])
            room.play(now + rooms.GATHER_MS)
        else:
            room.touch(stay=True)
        await self.changed(room, now)

    async def changed(self, room, now):
        """After any change to what is on."""
        room.announce(now)
        await self.save(room)
        await self.foresee(room)

    # Requests

    async def handle(self, req):
        method = "GET" if req.method == "HEAD" else req.method
        found, seated = None, method == "GET" and SEATED.fullmatch(req.path)
        for wanted, regex, need, function in ROUTES:
            match = regex.fullmatch(seated["path"] if seated else req.path)
            if match:
                found = found or Reject(405, "That address does not accept this request.")
                if wanted == method:
                    break
        else:
            raise found or Reject(404, "There is nothing at that address.")
        if method != "GET" and not req.local_root and not (
                req.fetch_site == "same-origin" or req.origin == f"https://{req.host}"):
            raise Reject(403, "That request came from another website.")
        who = await (self.seated(seated) if seated else self.identify(req))
        if need == "root" and not req.local_root:
            raise Reject(403, "Run this on the server with sudo.")
        if need == "host" and not who.admin:
            raise Reject(401, "Only the host can do that.")
        if need == "crew" and not who.crew:
            raise Reject(401, "Only the host and co-hosts can do that.")
        if need == "library" and not (who.library or self.public):
            raise Reject(401, "You need an invite to browse the library.")
        try:
            result = await function(self, req, who, **match.groupdict())
        except links.BadLink as problem:
            raise Reject(400, str(problem)) from None
        if isinstance(result, (Response, EventStream)):
            return result
        return Response.nothing() if result is None else Response.json(result)


JOINERS = "\u200c\u200d"      # invisible, but some scripts and many emoji fall apart without them


def text(value, limit=200):
    """Something a person typed: one bounded line, with no control characters and no tower of
    accents that would climb over its neighbours."""
    kept, accents = [], 0
    for c in (value if isinstance(value, str) else "")[:4096]:
        accents = accents + 1 if unicodedata.combining(c) else 0
        if accents < 4 and (c.isprintable() or c.isspace() or c in JOINERS):
            kept.append(c)
    return re.sub(r"\s+", " ", "".join(kept)).strip()[:limit]
