"""The rest of the internet, for run.sh. `make` turns a folder into a torrent, `track ADDRESS` is
the tracker that tells people about each other."""

import hashlib
import http.server
import os
import socket
import struct
import sys
import urllib.parse


def bencode(thing):
    if isinstance(thing, int):
        return b"i%de" % thing
    if isinstance(thing, str):
        thing = thing.encode()
    if isinstance(thing, bytes):
        return b"%d:%s" % (len(thing), thing)
    if isinstance(thing, list):
        return b"l" + b"".join(map(bencode, thing)) + b"e"
    return b"d" + b"".join(bencode(key) + bencode(thing[key]) for key in sorted(thing)) + b"e"


def make(folder, target, tracker):
    files = sorted(os.path.join(where, name) for where, _, names in os.walk(folder) for name in names)
    data, size = b"", 1 << 18
    for path in files:
        with open(path, "rb") as handle:
            data += handle.read()
    info = {"name": os.path.basename(folder), "piece length": size,
            "pieces": b"".join(hashlib.sha1(data[at:at + size]).digest() for at in range(0, len(data), size)),
            "files": [{"length": os.path.getsize(path), "path": os.path.relpath(path, folder).split("/")} for path in files]}
    with open(target, "wb") as handle:
        handle.write(bencode({"announce": tracker, "info": info}))


class Tracker(http.server.BaseHTTPRequestHandler):
    peers = {}

    def log_message(self, *_):
        pass

    def do_GET(self):
        asked = urllib.parse.parse_qs(self.path.partition("?")[2], encoding="latin-1")
        me = (self.client_address[0], int(asked["port"][0]))
        known = self.peers.setdefault(asked["info_hash"][0], set())
        others = b"".join(socket.inet_aton(ip) + struct.pack(">H", port) for ip, port in known - {me})
        known.add(me)
        body = bencode({"interval": 10, "min interval": 5, "peers": others})
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    if sys.argv[1] == "make":
        make(*sys.argv[2:])
    else:
        http.server.ThreadingHTTPServer((sys.argv[2], 6969), Tracker).serve_forever()
