"""The web app: codes, watching, the library and who may see it. Rooms are in room_routes.py."""

import asyncio
import json
import os
import re
import socket
import sys
import time

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from . import auth, disk, links, rooms, titles
from . import room_routes  # noqa: F401    (its routes count once it is imported)
from .config import CONF, RUN
from .scgi import Reject, Response, serve
from .server import (COHOST_CODE, COOKIE, HOST_CODE, INVITE_CODE, ROOM_CODE, UNNAMED, UUID, App, Who, route,
                     text)

# Coming in

@route("GET", "/api/time")
async def server_time(app, req, who):
    return {"now": rooms.now_ms()}


@route("GET", "/api/me")
async def me(app, req, who):
    joined = who.token and await app.all(
        "SELECT r.id, r.name, m.role FROM members m JOIN rooms r ON r.id = m.room_id "
        "WHERE m.session = %s AND NOT m.removed ORDER BY r.created_at DESC", who.token)
    return {"role": "host" if who.admin else "cohost" if who.cohost else "viewer" if who.library or app.public else None,
            "public": app.public, "rooms": joined or []}


@route("POST", "/api/logout")
async def logout(app, req, who):
    if who.token:
        await app.forget(who.token)
    return Response.json({}, headers={
        "Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Strict"})


@route("POST", "/api/enter")
async def enter(app, req, who):
    """The one way in. Swaps a code for whatever it is for, which its length says: the host's
    place, a co-host's, the library, or a seat in a room.

    A room and a co-host need a name. Without one this only says what the code is for, so that the
    page can ask.
    """
    data, network = req.json(), auth.network_of(req.ip)
    code, name = auth.clean_code(data.get("code")), text(data.get("name"), 24)
    ways = {HOST_CODE: enter_as_host, COHOST_CODE: enter_as_cohost, INVITE_CODE: enter_library, ROOM_CODE: enter_room}
    if len(code) not in ways:
        raise Reject(404, "That is not a whole code. Copy all of it, or the whole link.")
    if app.failures.blocked(network):
        raise Reject(429, "Too many wrong codes. Wait 15 minutes, then try again.")
    answer = await ways[len(code)](app, who, code, name, network)
    if not answer:
        app.failures.fail(network)
        raise Reject(404, "That code does not work. Check it with whoever sent it." if len(code) != HOST_CODE
                     else "That code does not work. For a new one, run this on the server: sudo fort hostcode")
    data, headers = answer
    return Response.json({**data, "code": code} if "room" in data else data, headers=headers)


async def enter_as_host(app, who, code, _name, _network):
    stored = app.settings.get("admin")
    if app.waiting_logins > 20:
        raise Reject(503, "The server is busy. Try again in a moment.")
    app.waiting_logins += 1
    try:
        async with app.hashing:  # each check uses 32 MB, so one at a time
            good = stored and await asyncio.to_thread(auth.check_code, code, stored)
    finally:
        app.waiting_logins -= 1
    if not good:
        return None
    if who.token:
        await app.forget(who.token)
    _, headers = await app.new_session(admin=True)
    return {"role": "host"}, headers


async def enter_as_cohost(app, who, code, name, _network):
    """Works once, so that a link that gets around does not make more of them."""
    if not await app.one("SELECT 1 FROM invites WHERE code = %s AND cohost", code):
        return None
    if who.admin:
        raise Reject(409, "You are the host already. Send this link to someone else.")
    if not name:
        return {"role": "cohost", "joined": False}, {}
    if not await app.run("DELETE FROM invites WHERE code = %s AND cohost", code):
        return None
    headers = {}
    if not who.token:
        who, headers = await app.new_session()
    await app.set_cohost(who.token, name)
    return {"role": "cohost", "joined": True}, headers


async def enter_library(app, who, code, _name, _network):
    if not await app.one("SELECT 1 FROM invites WHERE code = %s AND NOT cohost", code):
        return None
    headers = {}
    if not who.token:
        who, headers = await app.new_session()
    await app.run("UPDATE sessions SET library = true WHERE token = %s", who.token)
    app.sessions.pop(who.token, None)
    return {"role": "viewer"}, headers


async def enter_room(app, who, code, name, network):
    found = await app.one("SELECT r.id::text, coalesce(m.title, nullif(r.name, ''), %s) AS title FROM rooms r "
                          "LEFT JOIN media m ON m.id = r.media_id WHERE r.code = %s", UNNAMED, code)
    if not found:
        return None
    room = await app.room(found["id"])
    seat = who.token and not who.admin and await app.one(
        "SELECT id::text, name, removed FROM members WHERE room_id = %s AND session = %s",
        room.id, who.token)
    if seat and seat["removed"]:
        raise Reject(403, "You were removed from this room.")
    if not seat and not who.admin and network in room.barred:
        raise Reject(403, "This link does not work from your connection any more. Ask the host for a new one.")
    answer, headers = {"room": room.id, "title": found["title"], "joined": bool(name)}, {}
    if not name:
        known = app.settings.get("host_name") if who.admin else seat["name"] if seat else who.cohost
        return {**answer, "you": known or ""}, headers
    if who.admin:
        await app.set("host_name", name)
        for live in app.live.values():
            live.rename("host", name)
        return answer, headers
    if not who.token:
        who, headers = await app.new_session()
    member = await app.one(
        "INSERT INTO members (room_id, session, name) VALUES (%s, %s, %s) "
        "ON CONFLICT (room_id, session) DO UPDATE SET name = excluded.name "
        "WHERE NOT members.removed RETURNING id::text, name",
        room.id, who.token, room.free_name(name, seat and seat["id"], app.host_name))
    if not member:
        raise Reject(403, "You were removed from this room.")
    room.came_from(member["id"], network)
    room.rename(member["id"], member["name"])           # in the tabs where they are already
    return answer, headers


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
    return {"films": await app.films()}


@route("GET", "/api/media/{media}", "library")
async def one_film(app, req, who, media):
    film = await app.ready_media(media)
    return {**{key: film[key] for key in ("id", "title", "duration", "subs")}, "src": app.film_address(who, media)}


@route("POST", "/api/media/{media}/after", "library")
async def next_episode(app, req, who, media):
    """For someone watching alone: what comes after this one, if anything does."""
    how, seen = req.json().get("how"), req.json().get("seen")
    films = await app.films()
    film = titles.following(films, media, "random" if how == "random" else "next", seen if isinstance(seen, list) else ())
    return {"film": film and {key: film[key] for key in ("id", "title")},
            "in_show": bool(titles.following(films, media, "random"))}


def slug(title):
    return re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-")[:80] or "video"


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

@route("GET", "/api/queue", "crew")
async def queue(app, req, who):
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
        "disk": {"left": disk.left((await app.one(disk.PROMISED))["n"])},
        "vpn": vpn, "mode": CONF["MODE"]}


@route("POST", "/api/torrents", "crew")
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


@route("GET", "/api/torrents/{torrent}/files", "crew")
async def torrent_files(app, req, who, torrent):
    """The videos in a torrent that is waiting to hear which ones to download."""
    shown = ("n", "label", "group", "size", "kept", "extra")
    return {"files": [{key: video.get(key, video["size"]) for key in shown} for video in await choices(app, torrent)]}


@route("POST", "/api/torrents/{torrent}/pick", "crew")
async def pick_files(app, req, who, torrent):
    offered, picked = {video["n"] for video in await choices(app, torrent)}, req.json().get("files")
    if not isinstance(picked, list) or not picked or not all(type(n) is int and n in offered for n in picked):
        raise Reject(400, "Choose at least one video.")
    await app.run("UPDATE torrents SET picked = %s WHERE id = %s AND state = 'choosing'",
                  Jsonb(sorted(set(picked))), torrent)


@route("POST", "/api/torrents/{torrent}/remove", "crew")
async def remove_torrent(app, req, who, torrent):
    await app.run("UPDATE media SET remove = true WHERE torrent_id = %s AND state <> 'ready'", torrent)
    if not await app.run("UPDATE torrents SET remove = true WHERE id = %s", torrent):
        raise Reject(404, "That download is not in the list.")


@route("POST", "/api/media/{media}/rename", "crew")
async def rename_media(app, req, who, media):
    title = text(req.json().get("title"))
    if not title:
        raise Reject(400, "Type a title.")
    if not await app.run("UPDATE media SET title = %s WHERE id = %s", title, media):
        raise Reject(404, "That is not in the library.")
    await look_again(app)


@route("POST", "/api/media/{media}/remove", "crew")
async def remove_media(app, req, who, media):
    if not await remove(app, [media]):
        raise Reject(404, "That is not in the library.")


# A whole show or season is a list of its episodes, exactly as the page showed them.

def several(req):
    ids = req.json().get("ids")
    if not isinstance(ids, list) or not 0 < len(ids) <= 1000 or not all(re.fullmatch(UUID, str(one)) for one in ids):
        raise Reject(400, "Choose what to change.")
    return ids


@route("POST", "/api/shows/rename", "crew")
async def rename_show(app, req, who):
    ids, show = several(req), text(req.json().get("name"), 120)
    if not show:
        raise Reject(400, "Type a name.")
    every = titles.shelve(await app.all(          # also those that are still on their way
        "SELECT id::text, title FROM media WHERE NOT remove ORDER BY added_at DESC, position"))
    names = {film["show"] for film in every if film["id"] in ids}
    episodes = [film for film in every if film["show"] and film["show"] in names]
    await app.run("UPDATE media SET title = new.title FROM unnest(%s::uuid[], %s::text[]) AS new (id, title) "
                  "WHERE media.id = new.id", [e["id"] for e in episodes], [titles.renamed(e, show) for e in episodes])
    await look_again(app)


@route("POST", "/api/shows/remove", "crew")
async def remove_show(app, req, who):
    return {"removed": await remove(app, several(req))}


async def remove(app, ids):
    """Off the board at once. The worker deletes the files."""
    count = await app.run("UPDATE media SET remove = true WHERE id = ANY(%s::uuid[])", ids)
    for row in await app.all("SELECT id::text FROM rooms WHERE media_id = ANY(%s::uuid[])", ids):
        room, now = await app.room(row["id"]), rooms.now_ms()
        room.load(None, 0.0, now)
        await app.changed(room, now)
    for room in app.live.values():
        for media in ids:
            room.film_gone(media)
    await look_again(app)
    return count


async def look_again(app):
    """After a change to the library. What follows in a room may be gone, or have another name."""
    app.shelf = (0, [])
    for room in list(app.live.values()):
        if room.streams:
            await app.foresee(room)


# Letting people in

@route("GET", "/api/sharing", "host")
async def sharing(app, req, who):
    return {"public": app.public,
            "cohosts": await app.all("SELECT encode(token, 'hex') AS id, cohost AS name FROM sessions "
                                     "WHERE cohost IS NOT NULL AND expires_at > now() ORDER BY cohost, token")}


@route("POST", "/api/cohosts/remove", "host")
async def remove_cohost(app, req, who):
    token = str(req.json().get("id"))
    if not re.fullmatch("[0-9a-f]{64}", token):
        raise Reject(400, "Choose a co-host.")
    await app.set_cohost(bytes.fromhex(token), None)


@route("POST", "/api/public", "host")
async def set_public(app, req, who):
    await app.set("public", "1" if req.json().get("on") is True else "0")
    if not app.public:      # while it was open, anyone could have made stream links
        await app.set("link_key", os.urandom(32).hex())
    return {"public": app.public}


@route("POST", "/api/invites", "host")
async def add_invite(app, req, who):
    data = req.json()
    cohost = data.get("cohost") is True
    code = auth.new_code(COHOST_CODE if cohost else INVITE_CODE)
    await app.run("INSERT INTO invites (code, label, cohost) VALUES (%s, %s, %s)", code, text(data.get("label"), 60), cohost)
    return {"code": code}


@route("POST", "/api/invites/revoke", "host")
async def revoke_invites(app, req, who):
    """Codes do not remember who used them, so ending one ends library access for all guests.
    Co-hosts stay. Their unused links do not."""
    await app.run("DELETE FROM invites")
    await app.run("UPDATE sessions SET library = false WHERE NOT admin")
    await app.set("link_key", os.urandom(32).hex())
    app.sessions.clear()


@route("POST", "/api/hostcode", "root")
async def new_host_code(app, req, who):
    code = auth.new_code(HOST_CODE)
    await app.set("admin", await asyncio.to_thread(auth.hash_code, code))
    await app.run("DELETE FROM sessions WHERE admin")
    app.sessions.clear()
    for room in app.live.values():
        room.hang_up(lambda stream: stream.member["id"] == "host")
    return {"code": auth.grouped(code, 5)}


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
