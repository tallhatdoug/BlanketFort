"""Group rooms: one shared clock, one conversation, many screens.

The server owns the truth about a room: which film, playing or paused, and the position at
a moment on the server's clock. Each browser works out where it should be from that and
nudges itself into line. The host's own player follows the same state as everyone else's,
so handing control to a moderator changes nothing about how playback works.

An intermission is part of that same arithmetic: a point in the film where the position stands
still for a while. It begins and ends on every screen by itself, whoever is around to press a
button, and a restart of the server in the middle of it changes nothing.

What follows when a film has run out is settled here too: the leader of the vote, or else another
episode. It starts after a countdown, unless someone in charge would rather stay.
"""

import asyncio
import collections
import itertools
import json
import time
import unicodedata

LEAD_MS = 350         # a start is scheduled slightly ahead so every screen hears of it first
MAX_VIEWERS = 200     # open streams per room
CHAT_KEPT = 500       # messages a room remembers, and shows to someone who comes in late
TINTS = 7             # colours for names. style.css has them
FAR_BEHIND = 500      # unsent chat news before a stuck browser is made to start afresh

HOUR = 3600           # "every hour", and how long a film must be to stop halfway by itself
LAST_PART = 1200      # no hourly intermission with less than this left to watch
APART = 1200          # one that somebody asks for replaces planned ones closer than this
NEAR = 180            # how far one may move to find a quiet moment in the film
LONGEST = 3600

COUNTDOWN = 15        # seconds between the end of one and the start of the next
VOTE_COUNTDOWN = 30   # the same during a vote, so that there is time to change it
LONGEST_COUNTDOWN = 75      # late votes make it longer, but not forever
GATHER_MS = 2500      # then every screen gets this long to load the beginning

RANK = {"viewer": 0, "mod": 1, "cohost": 2, "host": 3}      # everyone looks after those below them
CONDITIONS = ("ok", "buffering", "away")                    # how it goes in a tab, best first

_OFFSET = time.time() - time.monotonic()


def now_ms():
    """Wall-clock milliseconds that never jump if the system clock is corrected."""
    return (time.monotonic() + _OFFSET) * 1000


class Playback:
    """The shared state of one room. Pure arithmetic, no input or output. sync.js does the same sums."""

    def __init__(self, media_id=None, duration=0.0, playing=False, pos=0.0, at=0.0, breaks=(), quiet=()):
        self.media_id, self.duration = media_id, duration
        self.playing, self.pos, self.at = playing, pos, at
        self.breaks = [list(b) for b in breaks]     # [[position, seconds], ...] to come, in order
        self.quiet = list(quiet)                    # moments in the film when nobody is talking

    def moment(self, now):
        """Where the film is, and how many seconds are left of the intermission that is on, if any."""
        if not self.playing:
            return self.pos, 0
        pos = self.pos + max(0.0, now - self.at) / 1000
        for start, length in self.breaks:
            if pos < start:
                break
            if pos < start + length:
                return start, start + length - pos
            pos -= length
        return min(pos, self.duration), 0

    def position(self, now):
        return self.moment(now)[0]

    def over(self, now):
        """Has the film run to its end?"""
        return bool(self.media_id) and self.position(now) >= self.duration - 0.25

    def ends(self):
        """When it will have, if nobody touches anything."""
        if not self.playing:
            return None
        return self.at + 1000 * (self.duration - self.pos + sum(length for start, length in self.breaks))

    def settle(self, now):
        """Bring the state up to this moment, and return what is left of an intermission. The one
        that is on comes first in the list. A film that has run out is paused at its end."""
        pos, left = self.moment(now)
        if self.playing:
            self.breaks = [[pos, left]] * bool(left) + [b for b in self.breaks if b[0] > pos]
            self.pos, self.at, self.playing = pos, max(now, self.at), pos < self.duration
        return left

    def play(self, now):
        """Also ends an intermission early. Returns True if a finished film starts over."""
        left, over = self.settle(now), False
        if left:
            self.breaks.pop(0)
        elif self.playing or not self.media_id:
            return False
        elif self.pos >= self.duration - 0.5:
            self.pos, over = 0.0, True
        self.playing, self.at = True, now + LEAD_MS
        return over

    def pause(self, now):
        """During an intermission, this makes it last until someone presses play."""
        if self.settle(now):
            self.breaks.pop(0)
        self.playing, self.at = False, now

    def seek(self, to, now):
        """Intermissions that are jumped over do not come. One that is on goes on, at the new place."""
        left = self.settle(now)
        self.pos = min(max(0.0, to), self.duration)
        self.breaks = [[self.pos, left]] * bool(left) + [b for b in self.breaks[bool(left):] if b[0] > self.pos]
        self.at = now + LEAD_MS if self.playing and not left else now

    def load(self, media_id, duration, now, quiet=()):
        self.__init__(media_id, duration, False, 0.0, now, (), quiet)

    # Intermissions

    def rest(self, length, now, after=0.0):
        """One intermission, so many seconds of film from now. Returns False if the film ends first."""
        left = self.settle(now)
        start = self.pos + after
        if not self.media_id or start >= self.duration - 1:
            return False
        current = self.breaks[:1] if left and after else []
        self.breaks = current + sorted([[start, length]] + [
            b for b in self.breaks[bool(left):] if abs(b[0] - start) > APART])
        if not after:
            self.playing, self.at = True, now       # so that the film goes on by itself afterwards
        return True

    def plan(self, when, length, now, asked=False):
        """Intermissions by a rule: "half" or "hour". Short films play through, unless somebody
        asked for this one."""
        left = self.settle(now)
        marks = []
        if when == "half" and (asked or self.duration >= HOUR):
            marks = [self.duration / 2]
        elif when == "hour":
            marks = range(HOUR, max(HOUR, int(self.duration - LAST_PART) + 1), HOUR)
        marks = [min((q for q in self.quiet if abs(q - mark) <= NEAR), key=lambda q: abs(q - mark), default=mark)
                 for mark in marks]
        self.breaks = self.breaks[:bool(left)] + [[mark, length] for mark in marks if mark > self.pos]

    def more(self, seconds, now):
        left = self.settle(now)
        if left:
            self.breaks[0][1] = min(left + seconds, LONGEST)
        return bool(left)

    def resize(self, length, now):
        left = self.settle(now)
        self.breaks = self.breaks[:bool(left)] + [[start, length] for start, _ in self.breaks[bool(left):]]

    def cancel(self, now):
        if self.settle(now):
            self.at = now + LEAD_MS
        self.breaks = []

    def public(self):
        return {"media": self.media_id, "duration": self.duration, "playing": self.playing,
                "pos": round(self.pos, 3), "at": round(self.at),
                "breaks": [[round(start, 3), round(length, 3)] for start, length in self.breaks]}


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
    """One open browser tab. The same person can have several.

    For most news only the latest matters, so a slow browser never gets a backlog of it. Chat is
    different: every message counts, in order.
    """
    numbers = itertools.count(1)

    def __init__(self, member, token=None):
        self.member, self.token, self.tab = member, token, next(self.numbers)
        self.latest, self.queue, self.wake = {}, [], asyncio.Event()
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
            batch, self.latest, self.queue = [*self.queue, *self.latest.items()], {}, []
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
    def __init__(self, room_id, name, playback, chat=(), plan=None, follow="next"):
        self.id, self.name, self.playback = room_id, name, playback
        self.plan = plan          # {"when": "half" or "hour", "length": seconds}, for every film
        self.follow = follow      # what comes after an episode: "next", "random" or "off"
        self.in_show = False      # whether that question makes sense for what is on now
        self.upcoming = None      # {"id", "title", "by": "vote", "next" or "random"}
        self.starts = None        # when that does, while the countdown runs
        self.counting = 0         # since when it runs
        self.stay = False         # someone stopped the countdown, or nobody was there to see it
        self.turn = 0             # goes up with everything that someone does to the film
        self.played = {playback.media_id}       # what was on here, so that random episodes do not repeat
        self.alarm, self.ring = None, None      # `ring` is called when the film or the countdown runs out
        self.streams = set()
        self.tints = {}           # member id -> which colour their name has, in order of arrival
        self.chat = collections.deque((self.tinted(line) for line in chat), CHAT_KEPT)
        self.talking = asyncio.Lock()       # one message after the other, so that everyone sees the same order
        self.votes = None         # {member id: film id} while a vote is open, oldest first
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
        self.set_alarm(now)
        for stream in self.streams:
            stream.send("state", self.state())

    def state(self):
        plan = self.plan or {}
        return {**self.playback.public(), "plan": plan.get("when"), "rest": plan.get("length"),
                "follow": self.follow if self.in_show else None, "upcoming": self.upcoming,
                "starts": self.starts and round(self.starts)}

    def touch(self, stay=False):
        """Somebody does something to the film. That ends a countdown."""
        self.turn += 1
        self.starts, self.stay = None, stay

    def load(self, media_id, duration, now, quiet=()):
        self.touch()
        self.playback.load(media_id, duration, now, quiet)
        self.follow_plan(now)
        self.upcoming, self.in_show = None, False
        if media_id:
            self.played.add(media_id)
            self.film_gone(media_id)             # those votes have done their work

    def play(self, now):
        if self.playback.play(now):
            self.follow_plan(now)

    def follow_plan(self, now):
        if self.plan:
            self.playback.plan(self.plan["when"], self.plan["length"], now)

    def intermission(self, when, length, now):
        """A rule for every film, a single one, or a change. Returns what is in the way, if anything."""
        playback = self.playback
        if when in ("half", "hour"):
            self.plan = {"when": when, "length": length}
            playback.plan(when, length, now, asked=True)
        elif when in ("soon", "now"):
            if not playback.media_id:
                return "Put a film on first."
            if not playback.rest(length, now, 300 if when == "soon" else 0):
                return "The film is over before that."
        elif when == "length":
            playback.resize(length, now)
            self.plan = self.plan and {**self.plan, "length": length}
        elif when == "more":
            if not playback.more(length, now):
                return "There is no intermission on right now."
        elif when == "off":
            self.plan = None
            playback.cancel(now)
        else:
            return "Unknown kind of intermission."
        return None

    # What follows

    def set_alarm(self, now):
        if self.alarm:
            self.alarm.cancel()
        when = self.starts or self.playback.ends()
        self.alarm = self.ring and when and asyncio.get_running_loop().call_later(
            max(0, when - now) / 1000, self.ring, self)

    def prepare(self, upcoming, in_show, now):
        """This is what follows. If the film is over already, start counting down to it."""
        before = self.upcoming, self.in_show, self.starts
        self.upcoming, self.in_show = upcoming, in_show
        if not upcoming:
            self.starts = None
        elif not self.starts and not self.stay and self.streams and self.playback.over(now):
            self.starts, self.counting = now + 1000 * (COUNTDOWN if self.votes is None else VOTE_COUNTDOWN), now
        elif self.starts and before[0] and upcoming["id"] != before[0]["id"]:      # time to see it, and to object
            self.starts = max(self.starts, min(now + 1000 * COUNTDOWN, self.counting + 1000 * LONGEST_COUNTDOWN))
        if (self.upcoming, self.in_show, self.starts) != before:
            self.announce(now)

    # Coming and going

    def join(self, member, token=None):
        if len(self.streams) >= MAX_VIEWERS:
            return None
        stream = Stream(member, token)
        self.streams.add(stream)
        self.playback.settle(now_ms())
        stream.send("you", {"id": member["id"], "role": member["role"], "tab": stream.tab})
        stream.send("state", self.state())
        stream.send("vote", self.ballot(member["id"]))
        stream.add("chat", list(self.chat))
        self.soon("roster")
        return stream

    def leave(self, stream):
        self.streams.discard(stream)
        self.soon("roster")

    def hang_up(self, whom):
        """These tabs call again by themselves, and are then treated as whoever they are by now."""
        for stream in self.streams:
            if whom(stream):
                stream.close()

    def rename(self, member_id, name):
        for stream in self.streams:
            if stream.member["id"] == member_id and stream.member["name"] != name:
                stream.member["name"] = name
                self.soon("roster")

    def came_from(self, member_id, network):
        if network != "unknown":
            self.seen.setdefault(member_id, set()).add(network)

    def free_name(self, name, member_id, host_name):
        """The name as typed, or with a number behind it if someone here already has it."""
        taken = {plain(p["name"]) for p in self.roster() if p["id"] != member_id}
        taken |= {plain(host_name), "host", "cohost", "moderator", "mod", "admin"}
        tried, number = name, 1
        while plain(tried) in taken:
            number += 1
            tried = f"{name} {number}"
        return tried

    def set_role(self, member_id, role):
        for stream in self.streams:
            if stream.member["id"] == member_id:
                stream.member["role"] = role
                stream.send("you", {"id": member_id, "role": role, "tab": stream.tab})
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
        self.ring = None
        self.set_alarm(0)
        for stream in self.streams:
            stream.send("ended", {"reason": "closed"})
            stream.close()

    def report(self, member_id, condition, tab=None):
        changed = False
        for stream in self.streams:
            if stream.member["id"] == member_id and tab in (None, stream.tab) and stream.condition != condition:
                stream.condition, changed = condition, True
        if changed:
            self.soon("roster")

    def roster(self):
        """Everyone once, however many tabs they have. If all is well in one of those, it is with them."""
        people = {}
        for stream in self.streams:
            member = stream.member
            seen = people.setdefault(member["id"], {
                "id": member["id"], "name": member["name"], "role": member["role"],
                "tint": self.tint(member["id"]), "condition": stream.condition})
            seen["condition"] = min(seen["condition"], stream.condition, key=CONDITIONS.index)
        return sorted(people.values(), key=lambda p: (-RANK[p["role"]], p["name"].lower(), p["id"]))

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

    def open_vote(self, now):
        if self.votes is None:
            self.votes = {}
            self.tell("vote")
            if self.starts:                 # something else is about to begin. First let people vote
                self.starts = now + 1000 * VOTE_COUNTDOWN
                self.announce(now)

    def close_vote(self):
        if self.votes is not None:
            self.votes = None
            self.tell("vote")

    def vote(self, member_id, film_id):
        self.votes.pop(member_id, None)
        if film_id:
            self.votes[member_id] = film_id      # a vote that changes goes to the back
        self.soon("vote")

    def standing(self):
        """[(film id, votes), ...], best first. In a tie, whichever got there first is ahead."""
        votes = list((self.votes or {}).values())
        return sorted(collections.Counter(votes).items(),
                      key=lambda one: (-one[1], [n for n, film in enumerate(votes) if film == one[0]][-1]))

    def film_gone(self, film_id):
        if self.votes:
            self.votes = {who: film for who, film in self.votes.items() if film != film_id}
            self.soon("vote")

    def leader(self):
        return next((film for film, _ in self.standing()), None)

    def ballot(self, member_id):
        if self.votes is None:
            return {"open": False}
        return {"open": True, "counts": dict(self.standing()), "mine": self.votes.get(member_id)}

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
