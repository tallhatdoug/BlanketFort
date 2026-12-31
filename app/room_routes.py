"""What can be asked about a room. rooms.py has the rules, server.py decides what follows."""

from . import auth, rooms
from .scgi import EventStream, Reject
from .server import ROOM_CODE, UNNAMED, route, text

@route("GET", "/api/rooms", "crew")
async def list_rooms(app, req, who):
    """All of them for the host. A co-host sees those they have a seat in, as they do in their own."""
    found = await app.all(
        "SELECT r.id::text, r.name, r.code, m.title FROM rooms r LEFT JOIN media m ON m.id = r.media_id "
        "WHERE %s OR EXISTS (SELECT 1 FROM members WHERE room_id = r.id AND session = %s AND NOT removed) "
        "ORDER BY r.created_at DESC", who.admin, who.token)
    for row in found:
        live = app.live.get(row["id"])
        row["people"] = len(live.roster()) if live else 0
    return {"rooms": found}


@route("POST", "/api/rooms", "crew")
async def create_room(app, req, who):
    data = req.json()
    media = data.get("media")
    film = await app.ready_media(media) if media else None
    room = await app.one(
        "INSERT INTO rooms (name, code, media_id) VALUES (%s, %s, %s) RETURNING id, name, code",
        text(data.get("name"), 80), auth.new_code(ROOM_CODE), film and film["id"])
    if who.cohost:
        await app.run("INSERT INTO members (room_id, session, name) VALUES (%s, %s, %s)", room["id"], who.token, who.cohost)
    return room


@route("GET", "/api/rooms/{room}")
async def room_info(app, req, who, room):
    member = await app.member(who, room)
    live = await app.room(room)
    info = {"id": room, "name": live.name or UNNAMED, "you": member["id"], "role": member["role"],
            "reads": who.token and app.seat_address(who, room)}
    if member["role"] != "viewer":
        info.update(await app.one("SELECT code FROM rooms WHERE id = %s", room))
    return info


@route("GET", "/api/rooms/{room}/films")
async def room_films(app, req, who, room):
    """What there is to choose from. Viewers only see it while there is a vote about it."""
    member, live = await app.member(who, room), await app.room(room)
    if member["role"] == "viewer" and live.votes is None:
        raise Reject(403, "There is no vote open.")
    shown = ("id", "title", "duration", "show", "season", "number", "name")
    return {"films": [{key: film[key] for key in shown} for film in await app.films()]}


@route("GET", "/api/rooms/{room}/film")
async def room_film(app, req, who, room):
    """Title and subtitles of whatever the room is showing now."""
    await app.member(who, room)
    media = (await app.room(room)).playback.media_id
    film = media and await app.one("SELECT id, title, duration, subs, size_bytes AS size FROM media WHERE id = %s", media)
    if not film:
        return {"film": None}
    needs = round(film.pop("size") * 8 / max(1, film["duration"]) / 1e6, 1)       # Mbit/s to keep up with it
    return {"film": {**film, "needs": needs, "src": app.film_address(who, media)}}


@route("GET", "/api/rooms/{room}/events")
async def room_events(app, req, who, room):
    member = await app.member(who, room)
    live = await app.room(room)
    stream = live.join(member, who.token)
    if stream is None:
        raise Reject(503, "This room is full.")
    live.came_from(member["id"], auth.network_of(req.ip))
    return EventStream(stream.events(), lambda: live.leave(stream))


@route("POST", "/api/rooms/{room}/control")
async def room_control(app, req, who, room):
    await app.controller(who, room)
    data, live, now = req.json(), await app.room(room), rooms.now_ms()
    action = data.get("do")
    if action == "next" or (action == "play" and live.starts):
        if data.get("media") and data["media"] != (live.upcoming and live.upcoming["id"]):
            return live.state()                 # pressed twice, or by two people. It is on already
        if not live.upcoming:
            raise Reject(409, "Nothing comes after this.")
        await app.go_on(live)
        return live.state()
    if action == "play":
        live.touch()
        live.play(now)
    elif action == "pause":
        live.touch(stay=bool(live.starts))
        live.playback.pause(now)
    elif action == "seek":
        to = data.get("to")
        if isinstance(to, bool) or not isinstance(to, (int, float)) or to != to:
            raise Reject(400, "Seek needs a time in seconds.")
        live.touch()
        live.playback.seek(min(to, 1e6), now)
    elif action == "load":
        film = await app.ready_media(data.get("media"))
        live.load(film["id"], film["duration"], now, film["quiet"])
    elif action == "stay":                  # stop the countdown
        live.touch(stay=True)
    elif action == "follow" and data.get("how") in ("next", "random", "off"):
        live.follow, live.stay = data["how"], False
        if live.upcoming and live.upcoming["by"] != "vote":
            live.upcoming = None
    else:
        raise Reject(400, "Unknown control.")
    await app.changed(live, now)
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
    await app.changed(live, now)
    return live.state()


@route("POST", "/api/rooms/{room}/condition")
async def room_condition(app, req, who, room):
    member, data = await app.member(who, room), req.json()
    if data.get("condition") not in rooms.CONDITIONS:
        raise Reject(400, "Unknown condition.")
    (await app.room(room)).report(member["id"], data["condition"], data.get("tab"))


@route("POST", "/api/rooms/{room}/poll")
async def room_poll(app, req, who, room):
    """Start or end a vote on what to watch."""
    member, live = await app.controller(who, room), await app.room(room)
    if req.json().get("open") is True:
        live.open_vote(rooms.now_ms())
    else:
        live.close_vote()
        await app.foresee(live)
    return live.ballot(member["id"])


@route("POST", "/api/rooms/{room}/vote")
async def room_vote(app, req, who, room):
    member, live = await app.member(who, room), await app.room(room)
    film = req.json().get("film")
    if film is not None:
        film = (await app.ready_media(film))["id"]
    if live.votes is None:
        raise Reject(409, "The vote is over.")
    if film and film == live.playback.media_id and not live.playback.over(rooms.now_ms()):
        raise Reject(409, "That is on right now.")
    ahead = live.leader()
    live.vote(member["id"], film)
    if live.leader() != ahead:
        await app.foresee(live)
    return live.ballot(member["id"])


@route("POST", "/api/rooms/{room}/chat")
async def room_chat(app, req, who, room):
    """A page makes up a key for each message. When it hears nothing back it sends the same one again,
    and the key tells that apart from someone who says the same thing twice."""
    await app.member(who, room)
    live, data = await app.room(room), req.json()
    said, key = text(data.get("say"), 300), text(data.get("key"), 40) or None
    if not said:
        raise Reject(400, "Type something first.")
    async with live.talking:
        member = await app.member(who, room)            # who may have been removed while waiting for their turn
        if key and any(line["by"] == member["id"] and line.get("key") == key for line in live.chat):
            return
        if not live.may_talk(member["id"]):
            raise Reject(429, "Too fast. Wait a moment, then send it again.")
        line = {"by": member["id"], "name": member["name"], "role": member["role"], "said": said, "key": key}
        line["id"] = (await app.one(
            "INSERT INTO chat (room_id, member, name, role, said, key) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            room, *line.values()))["id"]
        if len(live.chat) == rooms.CHAT_KEPT:
            await app.run("DELETE FROM chat WHERE room_id = %s AND id <= %s", room, live.chat[0]["id"])
        live.say(line)


# In a room, everyone looks after those below them: the host after co-hosts, they after moderators,
# and they after guests.

@route("POST", "/api/rooms/{room}/unsay")
async def room_unsay(app, req, who, room):
    me, live, wanted = await app.controller(who, room), await app.room(room), req.json().get("line")
    line = next((x for x in live.chat if x["id"] == wanted), None)
    if not line:
        raise Reject(404, "That message is already gone.")
    if line["by"] != me["id"] and rooms.RANK[line["role"]] >= rooms.RANK[me["role"]]:
        raise Reject(403, "You cannot delete that.")
    await app.run("DELETE FROM chat WHERE room_id = %s AND id = %s", room, line["id"])
    live.unsay(lambda x: x["id"] == line["id"])


@route("POST", "/api/rooms/{room}/members/{member}")
async def change_member(app, req, who, room, member):
    me, live, action = await app.controller(who, room), await app.room(room), req.json().get("do")
    them = await app.one("SELECT m.session, m.name, m.role, s.cohost FROM members m JOIN sessions s ON s.token = m.session "
                         "WHERE m.id = %s AND m.room_id = %s AND NOT m.removed", member, room)
    if not them:
        raise Reject(404, "That person is not in this room.")
    mine, theirs = rooms.RANK[me["role"]], rooms.RANK["cohost" if them["cohost"] else them["role"]]
    if theirs >= mine:
        raise Reject(403, "You cannot change that person.")
    if action == "remove":
        async with live.talking:
            await app.run("UPDATE members SET removed = true WHERE id = %s", member)
            await app.run("DELETE FROM chat WHERE room_id = %s AND member = %s", room, member)
            live.remove(member)
            live.unsay(lambda line: line["by"] == member)
        if them["cohost"]:                  # nobody who had to leave keeps the keys
            await app.set_cohost(them["session"], None)
        app.may_watch.clear()
        await app.foresee(live)             # their vote is gone too
    elif action in ("viewer", "mod", "cohost"):
        if me["role"] == "mod" or rooms.RANK[action] >= mine:
            raise Reject(403, "Only the host can do that." if action == "cohost" else "Only the host and co-hosts can do that.")
        if action != "cohost":
            await app.run("UPDATE members SET role = %s WHERE id = %s", action, member)
        await app.set_cohost(them["session"], them["name"] if action == "cohost" else None)
    else:
        raise Reject(400, "Unknown change.")


@route("POST", "/api/rooms/{room}/link")
async def new_link(app, req, who, room):
    """A new link. People already inside stay; the old link stops working."""
    await app.controller(who, room, "cohost")
    row = await app.one("UPDATE rooms SET code = %s WHERE id = %s RETURNING code", auth.new_code(ROOM_CODE), room)
    if not row:
        raise Reject(404, "That room has closed.")
    (await app.room(room)).link_changed(row["code"])
    return row


@route("POST", "/api/rooms/{room}/close")
async def close_room(app, req, who, room):
    await app.controller(who, room, "cohost")
    if not await app.run("DELETE FROM rooms WHERE id = %s", room):
        raise Reject(404, "That room has closed.")
    app.may_watch.clear()
    live = app.live.pop(room, None)
    if live:
        live.end()
