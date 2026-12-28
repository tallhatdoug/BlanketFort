"""Group rooms: one shared clock, one conversation, many screens.

The server owns the truth about a room: which film, playing or paused, and the position at
a moment on the server's clock. Each browser works out where it should be from that and
nudges itself into line. The host's own player follows the same state as everyone else's,
so handing control to a moderator changes nothing about how playback works.
"""

import asyncio
import collections
import json
import time
import unicodedata

LEAD_MS = 350         # a start is scheduled slightly ahead so every screen hears of it first
MAX_VIEWERS = 200     # open streams per room
CHAT_KEPT = 500       # messages a room remembers, and shows to someone who comes in late
TINTS = 7             # colours for names. style.css has them
FAR_BEHIND = 500      # unsent chat news before a stuck browser is made to start afresh

_OFFSET = time.time() - time.monotonic()


def now_ms():
    """Wall-clock milliseconds that never jump if the system clock is corrected."""
    return (time.monotonic() + _OFFSET) * 1000


class Playback:
    """The shared state of one room. Pure arithmetic, no input or output."""

    def __init__(self, media_id=None, duration=0.0, playing=False, pos=0.0, at=0.0):
        self.media_id, self.duration = media_id, duration
        self.playing, self.pos, self.at = playing, pos, at

    def position(self, now):
        if not self.playing:
            return self.pos
        return min(self.pos + max(0.0, now - self.at) / 1000, self.duration)

    def settle(self, now):
        """A film that has run out is paused at its end."""
        if self.playing and self.position(now) >= self.duration:
            self.playing, self.pos = False, self.duration

    def play(self, now):
        self.settle(now)
        if not self.media_id or self.playing:
            return
        if self.pos >= self.duration - 0.5:
            self.pos = 0.0
        self.playing, self.at = True, now + LEAD_MS

    def pause(self, now):
        self.pos, self.playing, self.at = self.position(now), False, now

    def seek(self, to, now):
        self.settle(now)
        self.pos = min(max(0.0, to), self.duration)
        self.at = now + LEAD_MS if self.playing else now

    def load(self, media_id, duration, now):
        self.__init__(media_id, duration, False, 0.0, now)

    def public(self):
        return {"media": self.media_id, "duration": self.duration, "playing": self.playing,
                "pos": round(self.pos, 3), "at": round(self.at)}


class Pace:
    """Lets through a short burst, then one more every so many seconds."""

    def __init__(self, burst, every, clock=time.monotonic):
        self.burst, self.every, self.clock = burst, every, clock
        self.left, self.last = burst, clock()

    def allow(self):
        now = self.clock()
        self.left = min(self.burst, self.left + (now - self.last) / self.every)
        self.last = now
        if self.left < 1:
            return False
        self.left -= 1
        return True


class Stream:
    """One open browser tab.

    For most news only the latest matters, so a slow browser never gets a backlog of it. Chat is
    different: every message counts, in order.
    """

    def __init__(self, member):
        self.member, self.latest, self.queue, self.wake = member, {}, [], asyncio.Event()
        self.condition = "ok"
        self.closed = False

    def send(self, kind, data):
        self.latest[kind] = data
        self.wake.set()

    def add(self, kind, data):
        self.queue.append((kind, data))
        if len(self.queue) > FAR_BEHIND:     # it reconnects by itself and gets a fresh copy
            self.close()
        self.wake.set()

    def close(self):
        self.closed = True
        self.wake.set()

    async def events(self):
        yield b"retry: 1000\n\n"
        while True:
            await self.wake.wait()
            self.wake.clear()
            batch, self.latest, self.queue = [*self.latest.items(), *self.queue], {}, []
            if batch:
                yield b"".join(f"event: {kind}\ndata: {json.dumps(data)}\n\n".encode()
                               for kind, data in batch)
            if self.closed:
                return


# Cyrillic and Greek letters, and digits, that pass for Latin letters in one case or the other.
LOOKALIKES = str.maketrans("авекмнорстухіјѕһӏԁԛԝαβεζηικμνορτυχ01l", "abekmhopctyxijshidqwabezhikmnoptyxoii")


def plain(name):
    """What is left of a name once capitals, spacing and look-alike letters are set aside."""
    folded = unicodedata.normalize("NFKC", name).casefold()
    return "".join(c for c in folded if c.isalnum()).translate(LOOKALIKES) or folded


class Room:
    def __init__(self, room_id, name, playback, chat=()):
        self.id, self.name, self.playback = room_id, name, playback
        self.streams = set()
        self.tints = {}           # member id -> which colour their name has, in order of arrival
        self.chat = collections.deque((self.tinted(line) for line in chat), CHAT_KEPT)
        self.votes = None         # {member id: film id} while a vote is open
        self.seen = {}            # member id -> networks they came from. Kept in memory only
        self.barred = set()       # networks of people who were removed, until the link changes
        self.paces, self.pace = {}, Pace(30, 0.1)
        self._due = {}

    def tinted(self, line):
        return {**line, "tint": self.tint(line["by"])}

    def tint(self, member_id):
        return "host" if member_id == "host" else self.tints.setdefault(
            member_id, len(self.tints) % TINTS)

    # Playing

    def announce(self, now=None):
        now = now_ms() if now is None else now
        self.playback.settle(now)
        for stream in self.streams:
            stream.send("state", self.playback.public())

    # Coming and going

    def join(self, member):
        if len(self.streams) >= MAX_VIEWERS:
            return None
        stream = Stream(member)
        self.streams.add(stream)
        self.playback.settle(now_ms())
        stream.send("you", {"id": member["id"], "role": member["role"]})
        stream.send("state", self.playback.public())
        stream.send("vote", self.ballot(member["id"]))
        stream.add("chat", list(self.chat))
        self.soon("roster")
        return stream

    def leave(self, stream):
        self.streams.discard(stream)
        self.soon("roster")

    def came_from(self, member_id, network):
        if network != "unknown":
            self.seen.setdefault(member_id, set()).add(network)

    def free_name(self, name, member_id, host_name):
        """The name as typed, or with a number behind it if someone here already has it."""
        taken = {plain(p["name"]) for p in self.roster() if p["id"] != member_id}
        taken |= {plain(host_name), "host", "moderator", "mod", "admin"}
        tried, number = name, 1
        while plain(tried) in taken:
            number += 1
            tried = f"{name} {number}"
        return tried

    def set_role(self, member_id, role):
        for stream in self.streams:
            if stream.member["id"] == member_id:
                stream.member["role"] = role
                stream.send("you", {"id": member_id, "role": role})
        self.soon("roster")

    def remove(self, member_id):
        """Out, along with their vote. Their connection cannot come back through the same link."""
        self.barred |= self.seen.get(member_id, set())
        if self.votes and self.votes.pop(member_id, None):
            self.soon("vote")
        for stream in self.streams:
            if stream.member["id"] == member_id:
                stream.send("ended", {"reason": "removed"})
                stream.close()

    def end(self):
        for stream in self.streams:
            stream.send("ended", {"reason": "closed"})
            stream.close()

    def report(self, member_id, condition):
        changed = False
        for stream in self.streams:
            if stream.member["id"] == member_id and stream.condition != condition:
                stream.condition, changed = condition, True
        if changed:
            self.soon("roster")

    def roster(self):
        people = {}
        for stream in self.streams:
            member = stream.member
            seen = people.setdefault(member["id"], {
                "id": member["id"], "name": member["name"], "role": member["role"],
                "tint": self.tint(member["id"]), "condition": "ok"})
            if stream.condition != "ok":
                seen["condition"] = stream.condition
        order = {"host": 0, "mod": 1, "viewer": 2}
        return sorted(people.values(), key=lambda p: (order[p["role"]], p["name"].lower(), p["id"]))

    def link_changed(self, code):
        """People inside stay. Whoever was removed does not have the new link."""
        self.barred.clear()
        for stream in self.streams:
            if stream.member["role"] != "viewer":
                stream.send("link", {"code": code})

    # Chat

    def may_talk(self, member_id):
        return self.paces.setdefault(member_id, Pace(5, 1.5)).allow() and self.pace.allow()

    def say(self, line):
        line = self.tinted(line)
        self.chat.append(line)
        for stream in self.streams:
            stream.add("said", line)

    def unsay(self, unwanted):
        gone = [line["id"] for line in self.chat if unwanted(line)]
        if gone:
            self.chat = collections.deque((x for x in self.chat if not unwanted(x)), CHAT_KEPT)
            for stream in self.streams:
                stream.add("unsaid", gone)

    # Voting on what to watch

    def open_vote(self):
        if self.votes is None:
            self.votes = {}
            self.tell("vote")

    def close_vote(self):
        if self.votes is not None:
            self.votes = None
            self.tell("vote")

    def vote(self, member_id, film_id):
        if film_id:
            self.votes[member_id] = film_id
        else:
            self.votes.pop(member_id, None)
        self.soon("vote")

    def film_gone(self, film_id):
        if self.votes:
            self.votes = {who: film for who, film in self.votes.items() if film != film_id}
            self.soon("vote")

    def ballot(self, member_id):
        if self.votes is None:
            return {"open": False}
        return {"open": True, "counts": collections.Counter(self.votes.values()),
                "mine": self.votes.get(member_id)}

    # Telling everyone

    def soon(self, kind):
        """At most about three times a second, however fast things change."""
        if kind not in self._due:
            self._due[kind] = asyncio.get_running_loop().call_later(0.3, self.tell, kind)

    def tell(self, kind):
        waiting = self._due.pop(kind, None)
        if waiting:
            waiting.cancel()
        roster = self.roster() if kind == "roster" else None
        for stream in self.streams:
            stream.send(kind, roster if kind == "roster" else self.ballot(stream.member["id"]))
