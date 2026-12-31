"""Who may do what, asked of a running server: everyone tries everything, and whoever is not
allowed to has to be refused. inside.sh runs it: permissions.py SITE HOST_CODE"""

import http.client
import json
import socket
import ssl
import sys
import time
import urllib.parse

SITE, HOST_CODE = sys.argv[1:]
WHERE = urllib.parse.urlsplit(SITE)
RANK = ["stranger", "guest", "mod", "cohost", "host", "nobody"]       # each may do what those before them may
NONE = "00000000-0000-0000-0000-000000000000"


class Person:
    def __init__(self, name):
        self.name, self.cookie = name, None

    def ask(self, method, path, body=None, origin=SITE):
        time.sleep(1.1 if path == "/api/enter" else 0.07)             # nginx slows down anything faster
        server = http.client.HTTPSConnection(WHERE.hostname)             # the address may only work from outside
        server.sock = ssl._create_unverified_context().wrap_socket(
            socket.create_connection(("127.0.0.1", WHERE.port or 443), 30), server_hostname=WHERE.hostname)
        server.request(method, path, json.dumps(body or {}) if method == "POST" else None, {
            "Host": WHERE.netloc, "Origin": origin, "Content-Type": "application/json",
            **({"Cookie": self.cookie} if self.cookie else {})})
        answer = server.getresponse()
        if answer.getheader("Set-Cookie"):
            self.cookie = answer.getheader("Set-Cookie").split(";")[0]
        try:
            return answer.status, json.loads(answer.read() or b"{}")
        except ValueError:
            return answer.status, {}

    def get(self, method, path, body=None):
        status, data = self.ask(method, path, body)
        assert status in (200, 204), f"{self.name} {method} {path}: {status} {data}"
        return data


# Everybody comes in, the way they would. Later they try things in this order, so that whoever may
# not goes first. Things are done to `extra`.
stranger, reader, guest, mod, cohost, host = everyone = [
    Person(name) for name in ("stranger", "reader", "guest", "mod", "cohost", "host")]
extra = Person("extra")
assert host.get("POST", "/api/enter", {"code": HOST_CODE})["role"] == "host"
film = host.get("GET", "/api/library")["films"][0]["id"]
room, other = (host.get("POST", "/api/rooms", {"media": film}) for _ in range(2))
ROOM, OTHER = f"/api/rooms/{room['id']}", f"/api/rooms/{other['id']}"
seat = {}
for person in (cohost, mod, guest, extra):
    person.get("POST", "/api/enter", {"code": room["code"], "name": person.name})
    seat[person] = f"{ROOM}/members/{person.get('GET', ROOM)['you']}"
host.get("POST", seat[mod], {"do": "mod"})
host.get("POST", seat[cohost], {"do": "cohost"})
reader.get("POST", "/api/enter", {"code": host.get("POST", "/api/invites")["code"]})

ASKED = [("GET", ROOM, None, "guest"), ("GET", f"{ROOM}/film", None, "guest"), ("POST", f"{ROOM}/chat", {"say": "hello"}, "guest"),
         ("POST", f"{ROOM}/control", {"do": "pause"}, "mod"), ("POST", f"{ROOM}/control", {"do": "stay"}, "mod"),
         ("POST", f"{ROOM}/control", {"do": "follow", "how": "next"}, "mod"), ("POST", f"{ROOM}/break", {"when": "off"}, "mod"),
         ("POST", f"{ROOM}/poll", {"open": False}, "mod"), ("POST", seat[extra], {"do": "mod"}, "cohost"),
         ("POST", seat[extra], {"do": "viewer"}, "cohost"), ("POST", seat[extra], {"do": "cohost"}, "host"),
         ("POST", seat[extra], {"do": "mod"}, "host"), ("POST", seat[extra], {"do": "remove"}, "cohost"),     # nobody changes their equals
         ("POST", seat[cohost], {"do": "viewer"}, "host"), ("POST", seat[cohost], {"do": "cohost"}, "host"),
         ("POST", f"{ROOM}/link", None, "cohost"), ("GET", OTHER, None, "host"), ("GET", f"{OTHER}/film", None, "host"),
         ("POST", f"{OTHER}/control", {"do": "pause"}, "host"), ("POST", f"{OTHER}/link", None, "host"),
         ("GET", "/api/library", None, "cohost"), ("GET", f"/api/media/{film}", None, "cohost"),
         ("POST", f"/api/media/{film}/link", None, "cohost"), ("POST", f"/api/media/{film}/after", None, "cohost"),
         ("GET", "/api/queue", None, "cohost"), ("POST", "/api/torrents", {"link": "nonsense"}, "cohost"),
         ("GET", f"/api/torrents/{NONE}/files", None, "cohost"), ("POST", f"/api/torrents/{NONE}/pick", None, "cohost"),
         ("POST", f"/api/torrents/{NONE}/remove", None, "cohost"), ("POST", f"/api/media/{film}/rename", None, "cohost"),
         ("POST", f"/api/media/{NONE}/remove", None, "cohost"), ("POST", "/api/shows/rename", None, "cohost"),
         ("POST", "/api/shows/remove", None, "cohost"), ("GET", "/api/rooms", None, "cohost"), ("POST", "/api/rooms", None, "cohost"),
         ("GET", "/api/sharing", None, "host"), ("POST", "/api/invites", None, "host"), ("POST", "/api/invites", {"cohost": True}, "host"),
         ("POST", "/api/cohosts/remove", None, "host"), ("POST", "/api/public", {"on": False}, "host"),
         ("POST", "/api/hostcode", None, "nobody"), ("POST", "/api/invites/revoke", None, "host"), ("POST", f"{OTHER}/close", None, "host")]
LIBRARY = {"/api/library", f"/api/media/{film}", f"/api/media/{film}/link", f"/api/media/{film}/after"}     # for a reader

wrong = 0
for method, path, body, least in ASKED:
    for person in everyone:
        rank = RANK.index("stranger" if person is reader else person.name)
        may = rank >= RANK.index(least) or (person is reader and path in LIBRARY)
        status = person.ask(method, path, body)[0]
        if (status not in (401, 403)) != may:
            wrong += 1
            print(f"WRONG: {person.name} {method} {path} {body}: {status}")
# Not even the host, from another website. The address that a page reads a room from says who is
# asking, so it needs no cookie. It is no good for anything else. Whoever is thrown out keeps nothing.
wrong += host.ask("POST", "/api/public", {"on": True}, "https://elsewhere.example")[0] != 403
reads = cohost.get("GET", ROOM)["reads"]
wrong += [stranger.ask("GET", reads + what)[0] for what in ("", "/film", "/films", "/link")] != [200, 200, 200, 404]
wrong += stranger.ask("POST", reads + "/control", {"do": "pause"})[0] != 404
wrong += not 0 < stranger.get("GET", reads + "/film")["film"]["needs"] < 100           # Mbit/s to keep up with it
host.get("POST", seat[cohost], {"do": "remove"})
wrong += any(cohost.ask("GET", path)[0] not in (401, 403) for path in (ROOM, "/api/queue", "/api/library", reads + "/film"))
for one in host.get("GET", "/api/rooms")["rooms"]:
    host.get("POST", f"/api/rooms/{one['id']}/close")
print(f"{len(ASKED) * len(everyone)} requests, {wrong} answered wrongly")
sys.exit(wrong > 0)
