"""Checking torrent links, and choosing which files in a torrent are worth having."""

import base64
import os
import re
import urllib.parse

from .titles import VIDEO

SUBTITLES = {".srt", ".vtt", ".ass", ".ssa"}
ARCHIVES = {".rar", ".zip", ".7z", ".tar", ".gz", ".iso"}
MAX_VIDEOS = 60
MAX_TRACKERS = 40

# Videos that come along with a film without being the film.
EXTRAS = re.compile(
    r"(?i)(?:^|/)[^/]*\b(?:samples?|trailers?|extras?|featurettes?|bonus|special features|behind the scenes|deleted scenes|"
    r"interviews?|creditless|promos?)\b[^/]*/"                                       # in a folder of that name
    r"|\b(?:samples?|trailers?|promos?|rarbg|etrg|nc(?:op|ed)\w*|creditless)\b[^/]*$"   # or named so
    r"|(?:\bwww\.|\.(?:com|net|org|to|mx|me|tv))[^/]*$")                             # or an advert for a site
# Endings that tell apart copies of the same video: film_512kb.mp4, film-720p.mp4, film.ogv
COPY = re.compile(r"(?i)(?:[ ._-]+(?:512kb|\d{3,4}p|[48]k|ia|hd|sd|small|large|mobile|original|h\.?26[45]|x26[45]|hevc|mpeg4))+$")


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


def choose_files(files):
    """Pick what to download from [{"name": path, "length": bytes}, ...].

    Returns (videos, subtitles) as lists of indexes, or raises BadLink. Everything else in the
    torrent is never requested from peers.
    """
    def ext(i):
        return os.path.splitext(files[i]["name"])[1].lower()

    everything = range(len(files))
    videos = [i for i in everything if ext(i) in VIDEO and files[i]["length"] > 0]
    if not videos:
        if any(ext(i) in ARCHIVES for i in everything):
            raise BadLink("This torrent only holds archives, which are not unpacked here.")
        raise BadLink("There is no video file in this torrent.")
    largest = max(files[i]["length"] for i in videos)
    videos = [i for i in videos if files[i]["length"] > largest / 100
              and not (EXTRAS.search(files[i]["name"].replace("_", " ")) and files[i]["length"] < largest / 3)]
    best = {}
    for i in videos:             # of several copies, the largest is the sharpest
        same = COPY.sub("", os.path.splitext(files[i]["name"])[0]).lower()
        if same not in best or files[i]["length"] > files[best[same]]["length"]:
            best[same] = i
    videos = sorted(best.values(), key=lambda i: _natural(files[i]["name"]))
    if len(videos) > MAX_VIDEOS:
        raise BadLink(f"This torrent holds {len(videos)} videos. The limit is {MAX_VIDEOS}.")
    subtitles = [i for i in everything if ext(i) in SUBTITLES and files[i]["length"] < 8 << 20]
    return videos, subtitles[:200]


def subtitles_for(video, subtitles, videos):
    """Which subtitle paths belong to a video: same name, or all of them if it is alone."""
    if len(videos) == 1:
        return subtitles[:40]
    stem = os.path.splitext(os.path.basename(video))[0].lower()
    return [s for s in subtitles
            if os.path.basename(s).lower().startswith(stem) or f"/{stem}/" in s.lower()][:24]


def _natural(name):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", name.lower())]
