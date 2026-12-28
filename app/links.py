"""Checking torrent links before anything else sees them."""

import base64
import os
import re
import urllib.parse

MAX_TRACKERS = 40


class BadLink(ValueError):
    pass


def parse_link(text):
    """Return ("magnet", rebuilt link, name) or ("url", link, name), or raise BadLink.

    A magnet link is rebuilt from the parts we need. Parameters that would make the torrent
    client fetch other addresses (ws, xs, as) are dropped.
    """
    text = str(text).strip()
    if len(text) > 16384 or any(ord(c) < 33 for c in text):
        raise BadLink("That does not look like a torrent link.")
    try:
        parts = urllib.parse.urlsplit(text)
        host = parts.hostname
    except ValueError:
        raise BadLink("That does not look like a torrent link.") from None
    if parts.scheme.lower() == "magnet":
        return _parse_magnet(parts.query)
    if parts.scheme.lower() in ("http", "https") and host:
        if parts.username or parts.password:
            raise BadLink("Links with a user name or password in them are not supported.")
        name = urllib.parse.unquote(os.path.basename(parts.path)).removesuffix(".torrent")
        return "url", text, name[:200] or host
    raise BadLink("Paste a magnet link, or a web address that ends in a .torrent file.")


def _parse_magnet(query):
    values = urllib.parse.parse_qs(query, max_num_fields=500)
    info_hash = None
    for topic in values.get("xt", []):
        match = re.fullmatch(r"urn:btih:([0-9a-fA-F]{40}|[A-Za-z2-7]{32})", topic)
        if match:
            info_hash = match[1].lower()
            if len(info_hash) == 32:
                info_hash = base64.b32decode(info_hash.upper()).hex()
            break
    if not info_hash:
        if any(topic.startswith("urn:btmh:") for topic in values.get("xt", [])):
            raise BadLink("That is a BitTorrent v2-only magnet link, which Transmission cannot "
                          "download yet. Use a v1 or hybrid link.")
        raise BadLink("That magnet link has no BitTorrent hash in it.")
    name = (values.get("dn") or [""])[0][:200]
    rebuilt = [("xt", f"urn:btih:{info_hash}")]
    if name:
        rebuilt.append(("dn", name))
    for tracker in values.get("tr", [])[:MAX_TRACKERS]:
        if re.match(r"(?i)(https?|udp)://[^\s]+$", tracker) and len(tracker) < 500:
            rebuilt.append(("tr", tracker))
    link = "magnet:?" + "&".join(f"{k}={urllib.parse.quote(v, safe=':' if k == 'xt' else '')}"
                                 for k, v in rebuilt)
    return "magnet", link, name or info_hash


def check_torrent_file(data):
    """Return the name inside a .torrent file. Transmission does the full parsing later."""
    if not (data[:1] == b"d" and data.rstrip()[-1:] == b"e" and b"4:infod" in data):
        raise BadLink("That file is not a torrent.")
    found = re.search(rb"4:name(\d{1,4}):", data)
    name = data[found.end():found.end() + int(found[1])] if found else b""
    return name.decode("utf-8", "replace") or "Torrent file"
