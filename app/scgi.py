"""SCGI server and client, standard library only.

nginx is the only program in this system that parses HTTP from the internet. It passes
each request on as SCGI: length-prefixed variables, then exactly CONTENT_LENGTH bytes.
The app never parses HTTP, so there is no second parser for a crafted request to confuse.
"""

import asyncio
import json
import socket
import struct
import traceback

MAX_HEAD = 16 * 1024
MAX_BODY = 4 * 1024 * 1024
KEEPALIVE_SECONDS = 10

REASONS = {200: "OK", 204: "No Content", 400: "Bad Request", 401: "Unauthorized",
           403: "Forbidden", 404: "Not Found", 405: "Method Not Allowed", 409: "Conflict",
           413: "Content Too Large", 429: "Too Many Requests", 500: "Internal Server Error",
           503: "Service Unavailable"}


class Reject(Exception):
    """Ends a request with a message the person will see."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


class Request:
    def __init__(self, env, body, local_root=False):
        self.method = env.get("REQUEST_METHOD", "GET")
        self.path = env.get("DOCUMENT_URI", "/")
        self.ip = env.get("REMOTE_ADDR", "")
        self.type = env.get("CONTENT_TYPE", "").split(";")[0].strip().lower()
        self.fetch_site = env.get("HTTP_SEC_FETCH_SITE", "")
        self.origin = env.get("HTTP_ORIGIN", "")
        self.host = env.get("HTTP_HOST", "")
        self.cookies = _cookies(env.get("HTTP_COOKIE", ""))
        self.body = body
        self.local_root = local_root

    def json(self):
        if self.type != "application/json":
            raise Reject(400, "Expected JSON.")
        try:
            data = json.loads(self.body or b"{}")
        except (ValueError, RecursionError):
            raise Reject(400, "That was not valid JSON.") from None
        if not isinstance(data, dict):
            raise Reject(400, "Expected a JSON object.")
        return data


class Response:
    def __init__(self, status=200, body=b"", headers=None):
        self.status, self.body, self.headers = status, body, headers or {}

    @classmethod
    def json(cls, data, status=200, headers=None):
        merged = {"Content-Type": "application/json", "Cache-Control": "no-store"}
        merged.update(headers or {})
        return cls(status, json.dumps(data, separators=(",", ":"), default=str).encode(), merged)

    @classmethod
    def nothing(cls):
        """All is well, and there is nothing to say. That fits in the head of an answer, so it gets
        through even when a browser takes in no more data on this connection for now."""
        return cls(204, b"", {"Cache-Control": "no-store"})

    def encode(self):
        head = [f"Status: {self.status} {REASONS.get(self.status, 'Status')}"]
        for name, value in self.headers.items():
            value = str(value)
            if "\r" in value or "\n" in value:
                raise ValueError("line break in a response header")
            head.append(f"{name}: {value}")
        if self.status != 204:
            head.append(f"Content-Length: {len(self.body)}")
        return "\r\n".join(head).encode() + b"\r\n\r\n" + self.body


class EventStream:
    """A long-lived text/event-stream response fed by an async generator of bytes."""

    def __init__(self, events, on_close=lambda: None):
        self.events, self.on_close = events, on_close


def _cookies(header):
    jar = {}
    for part in header.split(";"):
        name, sep, value = part.strip().partition("=")
        if sep and name not in jar:
            jar[name] = value
    return jar


async def _read_request(reader):
    head = await reader.readuntil(b":")
    if len(head) > 6 or not head[:-1].isdigit() or int(head[:-1]) > MAX_HEAD:
        raise ValueError("bad SCGI header length")
    raw = await reader.readexactly(int(head[:-1]) + 1)
    if raw[-2:] != b"\0,":
        raise ValueError("bad SCGI header end")
    parts = raw[:-2].decode("utf-8", "replace").split("\0")
    if len(parts) % 2:
        raise ValueError("odd SCGI header count")
    env = dict(zip(parts[::2], parts[1::2]))
    length = env.get("CONTENT_LENGTH") or "0"
    if not length.isdigit():
        raise ValueError("bad CONTENT_LENGTH")
    if int(length) > MAX_BODY:
        raise Reject(413, "That is too large.")
    return env, await reader.readexactly(int(length))


def _peer_uid(writer):
    sock = writer.get_extra_info("socket")
    creds = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", creds)[1]


async def _send_stream(reader, writer, stream):
    writer.write(b"Status: 200 OK\r\nContent-Type: text/event-stream\r\n"
                 b"Cache-Control: no-store\r\nX-Accel-Buffering: no\r\n\r\n")
    gone = asyncio.ensure_future(reader.read(1))  # nginx closes when the browser leaves
    following = None
    try:
        while True:
            following = following or asyncio.ensure_future(anext(stream.events))
            done, _ = await asyncio.wait({following, gone}, timeout=KEEPALIVE_SECONDS,
                                         return_when=asyncio.FIRST_COMPLETED)
            if gone in done:
                return
            if following in done:
                try:
                    writer.write(following.result())
                except StopAsyncIteration:
                    return
                following = None
            else:
                writer.write(b":\n\n")
            await asyncio.wait_for(writer.drain(), 30)
    finally:
        gone.cancel()
        if following:
            following.cancel()
            await asyncio.gather(following, return_exceptions=True)
        await stream.events.aclose()
        stream.on_close()


async def serve(sock, handler):
    """Accept SCGI connections on an already listening Unix socket."""

    async def on_connection(reader, writer):
        try:
            try:
                async with asyncio.timeout(20):
                    env, body = await _read_request(reader)
                # Being root on the machine is the command line's login. Both halves are
                # needed: nginx never sets BLANKETFORT_CLI, and never connects as root.
                local_root = env.get("BLANKETFORT_CLI") == "1" and _peer_uid(writer) == 0
                result = await handler(Request(env, body, local_root))
            except Reject as reject:
                result = Response.json({"error": reject.message}, reject.status)
            except (ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError,
                    TimeoutError):
                return
            except Exception:
                traceback.print_exc()
                result = Response.json({"error": "Something went wrong on the server."}, 500)
            if isinstance(result, EventStream):
                await _send_stream(reader, writer, result)
            else:
                writer.write(result.encode())
                await asyncio.wait_for(writer.drain(), 30)
        except (ConnectionError, TimeoutError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_unix_server(on_connection, sock=sock)
    async with server:
        await server.serve_forever()


def call(path, method, uri, payload=None, raw=None, content_type="application/json", extra=None):
    """One request to an SCGI server. Used by the command line. Returns (status, data)."""
    body = raw if raw is not None else json.dumps(payload).encode() if payload is not None else b""
    env = {"CONTENT_LENGTH": str(len(body)), "SCGI": "1", "REQUEST_METHOD": method,
           "DOCUMENT_URI": uri, "CONTENT_TYPE": content_type, "BLANKETFORT_CLI": "1"}
    env.update(extra or {})
    head = b"".join(f"{k}\0{v}\0".encode() for k, v in env.items())
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(120)
        sock.connect(path)
        sock.sendall(str(len(head)).encode() + b":" + head + b"," + body)
        chunks = []
        while chunk := sock.recv(65536):
            chunks.append(chunk)
    reply_head, _, reply_body = b"".join(chunks).partition(b"\r\n\r\n")
    status = int(reply_head.split(b"\r\n")[0].split()[1]) if reply_head else 502
    try:
        return status, json.loads(reply_body or b"{}")
    except ValueError:
        return status, {}
