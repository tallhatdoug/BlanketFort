"""A small client for Transmission's JSON-RPC interface over its Unix socket."""

import http.client
import json
import socket


class TransmissionError(Exception):
    pass


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


class Transmission:
    def __init__(self, path):
        self.path, self.session = path, ""

    def call(self, method, timeout=30, **params):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        for _ in range(2):
            connection = _UnixConnection(self.path, timeout)
            try:
                connection.request("POST", "/transmission/rpc", body, {
                    "Content-Type": "application/json", "X-Transmission-Session-Id": self.session})
                response = connection.getresponse()
                data = response.read()
            except (OSError, http.client.HTTPException) as problem:
                raise TransmissionError(f"the torrent client did not answer ({problem})") from None
            finally:
                connection.close()
            if response.status == 409:
                self.session = response.getheader("X-Transmission-Session-Id", "")
                continue
            if response.status != 200:
                raise TransmissionError(f"the torrent client answered HTTP {response.status}")
            reply = json.loads(data)
            if "error" in reply:
                error = reply["error"]
                detail = (error.get("data") or {}).get("error_string") or error.get("message")
                raise TransmissionError(str(detail))
            return reply.get("result") or {}
        raise TransmissionError("the torrent client refused the session")
