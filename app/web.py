"""The web app: sign-in, library, invites and rooms.

It answers SCGI from nginx and talks to Postgres, both over Unix sockets. It has no network
access of its own, and it never touches video bytes: it only tells nginx "yes, send that".
"""

import asyncio
import json
import os
import re
import socket
import sys
import time
import unicodedata

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from . import auth, disk, links, rooms, titles
from .config import CONF, RUN, STATE
from .scgi import EventStream, Reject, Response, serve

COOKIE = "__Host-blanketfort"
SESSION_DAYS = 14
UNNAMED = "Screening room"
UUID = "[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
ROUTES = []


def route(method, pattern, need="anyone"):
    regex = re.compile(re.sub(r"\{([a-z]+)\}", rf"(?P<\1>{UUID})", pattern))

    def register(function):
        ROUTES.append((method, regex, need, function))
        return function
    return register


class Who:
    """What a browser session is allowed to do outside any particular room."""

    def __init__(self, token=None, admin=False, library=False):
        self.token, self.admin, self.library = token, admin, library


class App:
    def __init__(self, pool):
        self.pool = pool
        self.settings = {}
        self.sessions = {}        # token digest -> (Who, monotonic time to look again)
        self.live = {}            # room id -> rooms.Room
        self.may_watch = {}       # (token digest, media id) -> monotonic time to look again
        self.failures = auth.FailureLimiter(limit=10, window=900)
        self.hashing = asyncio.Lock()
        self.waiting_logins = 0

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
            return Who(admin=True, library=True)
        cookie = req.cookies.get(COOKIE)
        if not cookie or len(cookie) > 100:
            return Who()
        return await self.session(auth.digest(cookie))

    async def session(self, token):
        known = self.sessions.get(token)
        if known and known[1] > time.monotonic():
            return known[0]
        row = await self.one("SELECT admin, library FROM sessions "
                             "WHERE token = %s AND expires_at > now()", token)
        if not row:
            return Who()
        who = Who(token, row["admin"], row["library"])
        self.sessions[token] = (who, time.monotonic() + 60)
        return who

    async def new_session(self, admin=False, library=False):
        cookie = auth.new_token()
        token = auth.digest(cookie)
        await self.run("INSERT INTO sessions (token, admin, library, expires_at) "
                       "VALUES (%s, %s, %s, now() + make_interval(days => %s))",
                       token, admin, library, SESSION_DAYS)
        header = (f"{COOKIE}={cookie}; Path=/; Max-Age={SESSION_DAYS * 86400}; "
                  "Secure; HttpOnly; SameSite=Strict")
        return Who(token, admin, library), {"Set-Cookie": header}

    async def may_see(self, who, media):
        """With access to the library, any film. Otherwise the one that is on in their room."""
        if who.admin or who.library or self.public:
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
        seat, expires = who.token.hex() if who.token else "public", str((int(time.time()) // 43200 + 3) * 43200)
        signature = auth.sign_link(self.settings["film_key"], f"{media}/{seat}", expires)
        return f"/film/{media}/{seat}/{expires}/{signature}/video.mp4"

    async def member(self, who, room_id):
        """This person's place in a room, or a refusal."""
        if who.admin:
            return {"id": "host", "name": self.host_name, "role": "host"}
        row = who.token and await self.one(
            "SELECT id::text, name, role FROM members "
            "WHERE room_id = %s AND session = %s AND NOT removed", room_id, who.token)
        if not row:
            raise Reject(403, "Open this room with its link first.")
        return row

    async def controller(self, who, room_id):
        member = await self.member(who, room_id)
        if member["role"] == "viewer":
            raise Reject(403, "Only the host and moderators control this room.")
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
        chat = await self.all('SELECT id, member AS "by", name, role, said FROM chat WHERE room_id = %s '
                              "ORDER BY id DESC LIMIT %s", room_id, rooms.CHAT_KEPT)
        return self.live.setdefault(room_id, rooms.Room(room_id, row["name"], playback, chat[::-1], row["plan"]))

    async def save(self, room):
        p = room.playback
        await self.run("UPDATE rooms SET media_id = %s, playing = %s, pos = %s, at_ms = %s, breaks = %s, plan = %s "
                       "WHERE id = %s", p.media_id, p.playing, p.pos, p.at, Jsonb(p.breaks),
                       room.plan and Jsonb(room.plan), room.id)

    async def ready_media(self, media_id):
        row = re.fullmatch(UUID, str(media_id)) and await self.one(
            "SELECT id::text, title, duration, quiet, subs FROM media "
            "WHERE id = %s AND state = 'ready' AND NOT remove", media_id)
        if not row:
            raise Reject(404, "That film is not in the library.")
        return row

    # Requests

    async def handle(self, req):
        method = "GET" if req.method == "HEAD" else req.method
        found = None
        for wanted, regex, need, function in ROUTES:
            match = regex.fullmatch(req.path)
            if match:
                found = found or Reject(405, "That address does not accept this request.")
                if wanted == method:
                    break
        else:
            raise found or Reject(404, "There is nothing at that address.")
        if method != "GET" and not req.local_root and not (
                req.fetch_site == "same-origin" or req.origin == f"https://{req.host}"):
            raise Reject(403, "That request came from another website.")
        who = await self.identify(req)
        if need == "root" and not req.local_root:
            raise Reject(403, "Run this on the server with sudo.")
        if need == "admin" and not who.admin:
            raise Reject(401, "Sign in as the host first.")
        if need == "library" and not (who.admin or who.library or self.public):
            raise Reject(401, "You need an invite to browse the library.")
        try:
            result = await function(self, req, who, **match.groupdict())
        except links.BadLink as problem:
            raise Reject(400, str(problem)) from None
        if isinstance(result, (Response, EventStream)):
            return result
        return Response.json({} if result is None else result)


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


def slug(title):
    return re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-")[:80] or "video"


# Signing in

@route("GET", "/api/time")
async def server_time(app, req, who):
    return {"now": rooms.now_ms()}


@route("GET", "/api/me")
async def me(app, req, who):
    joined = who.token and await app.all(
        "SELECT r.id, r.name, m.role FROM members m JOIN rooms r ON r.id = m.room_id "
        "WHERE m.session = %s AND NOT m.removed ORDER BY r.created_at DESC", who.token)
    return {"admin": who.admin, "library": who.admin or who.library or app.public,
            "rooms": joined or []}


@route("POST", "/api/login")
async def login(app, req, who):
    network = auth.network_of(req.ip)
    if app.failures.blocked(network):
        raise Reject(429, "Too many wrong tries. Wait 15 minutes, then try again.")
    passphrase = auth.clean_code(req.json().get("passphrase"))
    stored = app.settings.get("admin")
    if app.waiting_logins > 20:
        raise Reject(503, "The server is busy. Try again in a moment.")
    app.waiting_logins += 1
    try:
        async with app.hashing:  # each check uses 32 MB, so one at a time
            good = stored and await asyncio.to_thread(auth.check_passphrase, passphrase, stored)
    finally:
        app.waiting_logins -= 1
    if not good:
        app.failures.fail(network)
        raise Reject(401, "That passphrase is not right.")
    if who.token:
        await forget(app, who.token)
    _, headers = await app.new_session(admin=True, library=True)
    return Response.json({"admin": True}, headers=headers)


@route("POST", "/api/logout")
async def logout(app, req, who):
    if who.token:
        await forget(app, who.token)
    return Response.json({}, headers={
        "Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Strict"})


async def forget(app, token):
    await app.run("DELETE FROM sessions WHERE token = %s", token)
    app.sessions.pop(token, None)


@route("POST", "/api/enter")
async def enter(app, req, who):
    """Swap a code for access: a library invite, or a seat in a room.

    Without a name it only says which room the code belongs to, so the page can ask for one.
    """
    network = auth.network_of(req.ip)
    if app.failures.blocked(network):
        raise Reject(429, "Too many wrong codes. Wait 15 minutes, then try again.")
    data, headers = req.json(), {}
    code, name = auth.clean_code(data.get("code")), text(data.get("name"), 24)
    if await app.one("SELECT 1 FROM invites WHERE code = %s", code):
        if not who.token:
            who, headers = await app.new_session()
        await app.run("UPDATE sessions SET library = true WHERE token = %s", who.token)
        app.sessions.pop(who.token, None)
        return Response.json({"library": True}, headers=headers)
    found = await app.one("SELECT r.id::text, coalesce(m.title, nullif(r.name, ''), %s) AS title FROM rooms r "
                          "LEFT JOIN media m ON m.id = r.media_id WHERE r.code = %s", UNNAMED, code)
    if not found:
        app.failures.fail(network)
        raise Reject(404, "That code is not in use. Check it with whoever sent it.")
    room = await app.room(found["id"])
    seat = who.token and not who.admin and await app.one(
        "SELECT id::text, name, removed FROM members WHERE room_id = %s AND session = %s",
        room.id, who.token)
    if seat and seat["removed"]:
        raise Reject(403, "You were removed from this room.")
    if not seat and not who.admin and network in room.barred:
        raise Reject(403, "This link does not work from your connection any more. Ask the host for a new one.")
    answer = {"room": room.id, "title": found["title"], "joined": bool(name)}
    if not name:
        known = app.settings.get("host_name") if who.admin else seat and seat["name"]
        return {**answer, "you": known or ""}
    if who.admin:
        await app.set("host_name", name)
        return answer
    if not who.token:
        who, headers = await app.new_session()
    member = await app.one(
        "INSERT INTO members (room_id, session, name) VALUES (%s, %s, %s) "
        "ON CONFLICT (room_id, session) DO UPDATE SET name = excluded.name "
        "WHERE NOT members.removed RETURNING id::text",
        room.id, who.token, room.free_name(name, seat and seat["id"], app.host_name))
    if not member:
        raise Reject(403, "You were removed from this room.")
    room.came_from(member["id"], network)
    return Response.json(answer, headers=headers)


# Watching

def send_file(media, file, origin="same-origin"):
    kind = {"mp4": "video/mp4", "jpg": "image/jpeg", "vtt": "text/vtt; charset=utf-8"}
    return Response(200, b"", {"X-Accel-Redirect": f"/_library/{media}/{file}",
                               "Content-Type": kind[file.rsplit(".", 1)[1]],
                               "Cache-Control": "private, max-age=3600",
                               "Cross-Origin-Resource-Policy": origin})


@route("GET", r"/media/{media}/(?P<file>poster\.jpg|sub-\d{1,2}\.vtt)")
async def media_file(app, req, who, media, file):
    await app.may_see(who, media)
    return send_file(media, file)


# The film itself needs no cookie, only the right address. A Chromecast plays it from inside a page
# of Google's, which is another origin.

@route("GET", r"/film/{media}/(?P<seat>[0-9a-f]{64}|public)/(?P<expires>\d{10,11})/(?P<signature>[\w-]{24})/video\.mp4")
async def film_file(app, req, who, media, seat, expires, signature):
    if not auth.link_is_good(app.settings["film_key"], f"{media}/{seat}", expires, signature):
        raise Reject(403, "This address has expired.")
    await app.may_see(Who() if seat == "public" else await app.session(bytes.fromhex(seat)), media)
    return send_file(media, "video.mp4", "cross-origin")


@route("GET", r"/s/{media}/(?P<expires>\d{10,11})/(?P<signature>[\w-]{24})/[^/]{0,100}")
async def signed_file(app, req, who, media, expires, signature):
    if not auth.link_is_good(app.settings["link_key"], media, expires, signature):
        raise Reject(403, "This link has expired.")
    return send_file(media, "video.mp4", "cross-origin")


@route("GET", "/api/library", "library")
async def library(app, req, who):
    return {"films": await app.all(
        "SELECT id, title, duration, width, height, size_bytes AS size, subs, method "
        "FROM media WHERE state = 'ready' AND NOT remove ORDER BY added_at DESC, position")}


@route("GET", "/api/media/{media}", "library")
async def one_film(app, req, who, media):
    film = await app.ready_media(media)
    return {**{key: film[key] for key in ("id", "title", "duration", "subs")}, "src": app.film_address(who, media)}


@route("POST", "/api/media/{media}/link", "library")
async def stream_link(app, req, who, media):
    """A link for players without cookies: mpv, VLC, a TV. It works for anyone until it expires."""
    film = await app.ready_media(media)
    hours = req.json().get("hours", 12)
    if not isinstance(hours, int) or not 1 <= hours <= 24 * 30:
        raise Reject(400, "Choose between 1 and 720 hours.")
    expires = str(int(time.time()) + hours * 3600)
    signature = auth.sign_link(app.settings["link_key"], media, expires)
    return {"path": f"/s/{media}/{expires}/{signature}/{slug(film['title'])}.mp4", "hours": hours}


# Running the library

@route("GET", "/api/queue", "admin")
async def queue(app, req, who):
    space = os.statvfs(STATE)
    try:
        with open(f"{RUN}/vpn.json", encoding="utf-8") as handle:
            vpn = json.load(handle)
    except (OSError, ValueError):
        vpn = None
    torrents = await app.all(
        "SELECT id, name, CASE WHEN state = 'choosing' AND picked IS NOT NULL THEN 'starting' ELSE state END AS state, "
        "coalesce(jsonb_array_length(files), 0) AS videos, error, size_bytes AS size, done_bytes AS done, rate, peers, "
        "extract(epoch FROM now() - coalesce(started_at, added_at))::int AS seconds "
        "FROM torrents WHERE NOT remove ORDER BY added_at")
    for torrent in torrents:
        torrent["name"] = titles.title_from(torrent["name"])
    return {
        "torrents": torrents,
        "media": await app.all(
            "SELECT id, torrent_id AS torrent, title, state, progress, error, "
            "extract(epoch FROM now() - began_at)::int AS seconds FROM media "
            "WHERE state <> 'ready' AND NOT remove ORDER BY added_at, position"),
        "disk": {"free": space.f_bavail * space.f_frsize, "total": space.f_blocks * space.f_frsize,
                 "room": disk.room((await app.one(disk.PROMISED))["n"])},
        "vpn": vpn, "mode": CONF["MODE"]}


@route("POST", "/api/torrents", "admin")
async def add_torrent(app, req, who):
    if req.type == "application/x-bittorrent":
        name = links.check_torrent_file(req.body)
        return await app.one("INSERT INTO torrents (file, name) VALUES (%s, %s) RETURNING id, name",
                             req.body, text(name))
    _, link, name = links.parse_link(req.json().get("link", ""))
    return await app.one("INSERT INTO torrents (link, name) VALUES (%s, %s) RETURNING id, name",
                         link, text(name))


async def choices(app, torrent):
    row = await app.one("SELECT files FROM torrents WHERE id = %s AND state = 'choosing' AND NOT remove", torrent)
    if not row:
        raise Reject(404, "There is nothing to choose for that download.")
    return row["files"]


@route("GET", "/api/torrents/{torrent}/files", "admin")
async def torrent_files(app, req, who, torrent):
    """The videos in a torrent that is waiting to hear which ones to download."""
    shown = ("n", "label", "group", "size", "extra")
    return {"files": [{key: video[key] for key in shown} for video in await choices(app, torrent)]}


@route("POST", "/api/torrents/{torrent}/pick", "admin")
async def pick_files(app, req, who, torrent):
    offered, picked = {video["n"] for video in await choices(app, torrent)}, req.json().get("files")
    if not isinstance(picked, list) or not picked or not all(type(n) is int and n in offered for n in picked):
        raise Reject(400, "Choose at least one video.")
    await app.run("UPDATE torrents SET picked = %s WHERE id = %s AND state = 'choosing'",
                  Jsonb(sorted(set(picked))), torrent)


@route("POST", "/api/torrents/{torrent}/remove", "admin")
async def remove_torrent(app, req, who, torrent):
    await app.run("UPDATE media SET remove = true WHERE torrent_id = %s AND state <> 'ready'", torrent)
    if not await app.run("UPDATE torrents SET remove = true WHERE id = %s", torrent):
        raise Reject(404, "That download is not in the list.")


@route("POST", "/api/media/{media}/rename", "admin")
async def rename_media(app, req, who, media):
    title = text(req.json().get("title"))
    if not title:
        raise Reject(400, "Type a title.")
    if not await app.run("UPDATE media SET title = %s WHERE id = %s", title, media):
        raise Reject(404, "That film is not in the library.")


@route("POST", "/api/media/{media}/remove", "admin")
async def remove_media(app, req, who, media):
    if not await app.run("UPDATE media SET remove = true WHERE id = %s", media):
        raise Reject(404, "That film is not in the library.")
    for row in await app.all("SELECT id::text FROM rooms WHERE media_id = %s", media):
        room = await app.room(row["id"])
        room.load(None, 0.0, rooms.now_ms())
        room.announce()
        await app.save(room)
    for room in app.live.values():
        room.film_gone(media)


@route("GET", "/api/sharing", "admin")
async def sharing(app, req, who):
    return {"public": app.public,
            "invites": await app.all("SELECT code, label FROM invites ORDER BY created_at")}


@route("POST", "/api/public", "admin")
async def set_public(app, req, who):
    await app.set("public", "1" if req.json().get("on") is True else "0")
    if not app.public:      # while it was open, anyone could have made stream links
        await app.set("link_key", os.urandom(32).hex())
    return {"public": app.public}


@route("POST", "/api/invites", "admin")
async def add_invite(app, req, who):
    code = auth.new_code(12)
    await app.run("INSERT INTO invites (code, label) VALUES (%s, %s)",
                  code, text(req.json().get("label"), 60))
    return {"code": code}


@route("POST", "/api/invites/revoke", "admin")
async def revoke_invites(app, req, who):
    """Codes do not remember who used them, so ending one ends library access for all guests."""
    await app.run("DELETE FROM invites")
    await app.run("UPDATE sessions SET library = false WHERE NOT admin")
    await app.set("link_key", os.urandom(32).hex())
    app.sessions.clear()


@route("POST", "/api/passphrase", "root")
async def new_passphrase(app, req, who):
    passphrase = auth.new_code(20)
    await app.set("admin", await asyncio.to_thread(auth.hash_passphrase, passphrase))
    await app.run("DELETE FROM sessions WHERE admin")
    app.sessions.clear()
    return {"passphrase": auth.grouped(passphrase, 5)}


# Rooms

@route("GET", "/api/rooms", "admin")
async def list_rooms(app, req, who):
    found = await app.all(
        "SELECT r.id::text, r.name, r.code, m.title FROM rooms r "
        "LEFT JOIN media m ON m.id = r.media_id ORDER BY r.created_at DESC")
    for row in found:
        live = app.live.get(row["id"])
        row["people"] = len(live.roster()) if live else 0
    return {"rooms": found}


@route("POST", "/api/rooms", "admin")
async def create_room(app, req, who):
    data = req.json()
    media = data.get("media")
    film = await app.ready_media(media) if media else None
    return await app.one(
        "INSERT INTO rooms (name, code, media_id) VALUES (%s, %s, %s) RETURNING id, name, code",
        text(data.get("name"), 80), auth.new_code(8), film and film["id"])


@route("GET", "/api/rooms/{room}")
async def room_info(app, req, who, room):
    member = await app.member(who, room)
    live = await app.room(room)
    info = {"id": room, "name": live.name or UNNAMED, "you": member["id"], "role": member["role"]}
    if member["role"] != "viewer":
        info.update(await app.one("SELECT code FROM rooms WHERE id = %s", room))
    return info


@route("GET", "/api/rooms/{room}/films")
async def room_films(app, req, who, room):
    """What there is to choose from. Viewers only see it while there is a vote about it."""
    member, live = await app.member(who, room), await app.room(room)
    if member["role"] == "viewer" and live.votes is None:
        raise Reject(403, "There is no vote open.")
    return {"films": await app.all(
        "SELECT id::text, title, duration FROM media WHERE state = 'ready' AND NOT remove "
        "ORDER BY added_at DESC, position")}


@route("GET", "/api/rooms/{room}/film")
async def room_film(app, req, who, room):
    """Title and subtitles of whatever the room is showing now."""
    await app.member(who, room)
    media = (await app.room(room)).playback.media_id
    film = media and await app.one("SELECT id, title, duration, subs FROM media WHERE id = %s", media)
    return {"film": film and {**film, "src": app.film_address(who, media)}}


@route("GET", "/api/rooms/{room}/events")
async def room_events(app, req, who, room):
    member = await app.member(who, room)
    live = await app.room(room)
    stream = live.join(member)
    if stream is None:
        raise Reject(503, "This room is full.")
    live.came_from(member["id"], auth.network_of(req.ip))
    return EventStream(stream.events(), lambda: live.leave(stream))


@route("POST", "/api/rooms/{room}/control")
async def room_control(app, req, who, room):
    await app.controller(who, room)
    data, live, now = req.json(), await app.room(room), rooms.now_ms()
    action = data.get("do")
    if action == "play":
        live.play(now)
    elif action == "pause":
        live.playback.pause(now)
    elif action == "seek":
        to = data.get("to")
        if isinstance(to, bool) or not isinstance(to, (int, float)) or to != to:
            raise Reject(400, "Seek needs a time in seconds.")
        live.playback.seek(min(to, 1e6), now)
    elif action == "load":
        film = await app.ready_media(data.get("media"))
        live.load(film["id"], film["duration"], now, film["quiet"])
        live.close_vote()
    else:
        raise Reject(400, "Unknown control.")
    live.announce(now)
    await app.save(live)
    return live.state()


@route("POST", "/api/rooms/{room}/break")
async def room_break(app, req, who, room):
    """Intermissions: a rule for every film, a single one, or a change to one."""
    await app.controller(who, room)
    data, live, now = req.json(), await app.room(room), rooms.now_ms()
    minutes = data.get("minutes", 10)
    if type(minutes) is not int or not 1 <= minutes <= rooms.LONGEST / 60:
        raise Reject(400, "An intermission lasts between 1 and 60 minutes.")
    problem = live.intermission(data.get("when"), minutes * 60, now)
    if problem:
        raise Reject(409, problem)
    live.announce(now)
    await app.save(live)
    return live.state()


@route("POST", "/api/rooms/{room}/condition")
async def room_condition(app, req, who, room):
    member = await app.member(who, room)
    condition = req.json().get("condition")
    if condition not in ("ok", "buffering", "away"):
        raise Reject(400, "Unknown condition.")
    (await app.room(room)).report(member["id"], condition)


@route("POST", "/api/rooms/{room}/poll")
async def room_poll(app, req, who, room):
    """Start or end a vote on what to watch."""
    member, live = await app.controller(who, room), await app.room(room)
    if req.json().get("open") is True:
        live.open_vote()
    else:
        live.close_vote()
    return live.ballot(member["id"])


@route("POST", "/api/rooms/{room}/vote")
async def room_vote(app, req, who, room):
    member, live = await app.member(who, room), await app.room(room)
    film = req.json().get("film")
    if film is not None:
        film = (await app.ready_media(film))["id"]
    if live.votes is None:
        raise Reject(409, "The vote is over.")
    live.vote(member["id"], film)
    return live.ballot(member["id"])


@route("POST", "/api/rooms/{room}/chat")
async def room_chat(app, req, who, room):
    member, live = await app.member(who, room), await app.room(room)
    said = text(req.json().get("say"), 300)
    if not said:
        raise Reject(400, "Type something first.")
    if not live.may_talk(member["id"]):
        raise Reject(429, "Too fast. Wait a moment, then send it again.")
    line = {"by": member["id"], "name": member["name"], "role": member["role"], "said": said}
    line["id"] = (await app.one(
        "INSERT INTO chat (room_id, member, name, role, said) VALUES (%s, %s, %s, %s, %s) RETURNING id",
        room, *line.values()))["id"]
    if len(live.chat) == rooms.CHAT_KEPT:
        await app.run("DELETE FROM chat WHERE room_id = %s AND id <= %s", room, live.chat[0]["id"])
    live.say(line)


# In a room, moderators look after viewers. The host looks after everyone.

@route("POST", "/api/rooms/{room}/unsay")
async def room_unsay(app, req, who, room):
    me, live, wanted = await app.controller(who, room), await app.room(room), req.json().get("line")
    line = next((x for x in live.chat if x["id"] == wanted), None)
    if not line:
        raise Reject(404, "That message is already gone.")
    if me["role"] != "host" and line["role"] != "viewer" and line["by"] != me["id"]:
        raise Reject(403, "Only the host can delete that.")
    await app.run("DELETE FROM chat WHERE room_id = %s AND id = %s", room, line["id"])
    live.unsay(lambda x: x["id"] == line["id"])


@route("POST", "/api/rooms/{room}/members/{member}")
async def change_member(app, req, who, room, member):
    me, live, action = await app.controller(who, room), await app.room(room), req.json().get("do")
    host = me["role"] == "host"
    if action in ("mod", "viewer"):
        if not host:
            raise Reject(403, "Only the host chooses moderators.")
        done = await app.run("UPDATE members SET role = %s WHERE id = %s AND room_id = %s",
                             action, member, room)
        live.set_role(member, action)
    elif action == "remove":
        done = await app.run("UPDATE members SET removed = true WHERE id = %s AND room_id = %s "
                             "AND (role = 'viewer' OR %s)", member, room, host)
        if done:
            live.remove(member)
            live.unsay(lambda line: line["by"] == member)
            await app.run("DELETE FROM chat WHERE room_id = %s AND member = %s", room, member)
            app.may_watch.clear()
    else:
        raise Reject(400, "Unknown change.")
    if not done:
        raise Reject(404, "You cannot remove that person." if action == "remove" and not host
                     else "That person is not in this room.")


@route("POST", "/api/rooms/{room}/link", "admin")
async def new_link(app, req, who, room):
    """A new link. People already inside stay; the old link stops working."""
    row = await app.one("UPDATE rooms SET code = %s WHERE id = %s RETURNING code", auth.new_code(8), room)
    if not row:
        raise Reject(404, "That room has closed.")
    (await app.room(room)).link_changed(row["code"])
    return row


@route("POST", "/api/rooms/{room}/close", "admin")
async def close_room(app, req, who, room):
    if not await app.run("DELETE FROM rooms WHERE id = %s", room):
        raise Reject(404, "That room has closed.")
    app.may_watch.clear()
    live = app.live.pop(room, None)
    if live:
        live.end()


async def run():
    if os.environ.get("LISTEN_FDS") == "1":
        sock = socket.socket(fileno=3)          # handed over by systemd
    else:
        sock = socket.socket(socket.AF_UNIX)    # tests and development
        sock.bind(f"{RUN}/web.sock")
        sock.listen(128)
    sock.setblocking(False)
    async with AsyncConnectionPool(f"dbname={CONF['DATABASE']}", min_size=1, max_size=6, open=False,
                                   kwargs={"autocommit": True, "row_factory": dict_row}) as pool:
        app = App(pool)
        await app.start()
        tidying = asyncio.create_task(app.tidy_forever())
        print("web app ready", file=sys.stderr)
        try:
            await serve(sock, app.handle)
        finally:
            tidying.cancel()


def main():
    asyncio.run(run())
