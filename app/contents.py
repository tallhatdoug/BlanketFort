"""What is inside a torrent: the videos worth having, what to call them, and their subtitles.

Everything that is not picked from this list is never requested from anyone.
"""

import os
import re

from . import disk, titles

SUBTITLES = {".srt", ".vtt", ".ass", ".ssa"}
ARCHIVES = {".rar", ".zip", ".7z", ".tar", ".gz", ".iso"}
MAX_OFFERED = 1000

# A few seconds of the film, or an advert for a site. Never offered.
_JUNK = re.compile(r"(?i)(?:^|/)[^/]*\bsamples?\b[^/]*/|\b(?:samples?|rarbg|etrg)\b[^/]*$"
                   r"|\bwww\.[^/]*$|\.(?:com|net|org|info|site|to|mx|me|tv)\W*\.\w{2,4}$")
# What comes along with a film or a series. Offered, but only fetched if someone wants it.
_EXTRA = re.compile(
    r"(?i)\b(?:extras?|featurettes?|bonus|special[ .-]features|behind[ .-]the[ .-]scenes|deleted[ .-]scenes?|"
    r"interviews?|bloopers?|gag[ .-]?reels?|outtakes?|making[ .-]of|trailers?|teasers?|promos?|creditless|nc(?:op|ed)\w*)\b")
_MINOR = re.compile(r"(?i)\b(?:trailers?|teasers?|promos?|creditless|nc(?:op|ed)\w*)\b")     # not worth a question
# Endings that tell apart copies of the same video: film_512kb.mp4, film-720p.mp4, film.ogv
_COPY = re.compile(r"(?i)(?:[ ._-]+(?:512kb|\d{3,4}p|[48]k|ia|hd|sd|small|large|mobile|original|h\.?26[45]|x26[45]|hevc|mpeg4))+$")
_SEASON_FOLDER = re.compile(r"(?i)\b(?:season|series|s)[ ._-]*(\d{1,2})\b")


class NothingToWatch(ValueError):
    pass


def offer(torrent, files):
    """List the videos in a torrent, given its name and [{"name": path, "length": bytes}, ...].

    Returns (videos, ask). Each video is a dict:
        n       which file it is            title   what it will be called in the library
        size    bytes                       label   the same, shorter, for a list of just this torrent
        kept    bytes, once it is playable  group   "Season 1", "Specials", "Extras" or ""
        subs    its subtitle files
        extra   comes along with the film, so nobody gets it without asking
    `ask` says whether there is a real choice to make.
    """
    def ending(n):
        return os.path.splitext(files[n]["name"])[1].lower()

    size = {n: files[n]["length"] for n in range(len(files))}
    path = {n: files[n]["name"].replace("_", " ") for n in size}
    videos = [n for n in size if ending(n) in titles.VIDEO and size[n] > 0]
    if not videos:
        if any(ending(n) in ARCHIVES for n in size):
            raise NothingToWatch("This torrent only holds archives, which are not unpacked here.")
        raise NothingToWatch("There is no video file in this torrent.")

    def extra_folder(n):                  # the outermost folder is the torrent's own name
        return _EXTRA.search("/".join(path[n].split("/")[1:-1]))

    largest = max(size[n] for n in [n for n in videos if not extra_folder(n)] or videos)

    def is_extra(n):
        stem = os.path.splitext(os.path.basename(path[n]))[0]
        return bool(extra_folder(n) or (_EXTRA.search(stem) and size[n] < largest / 3
                                        and not re.search(r"S\d\dE\d\d", titles.title_from(stem))))

    videos = [n for n in videos if not (_JUNK.search(path[n]) and size[n] < largest / 3)]
    extras = {n for n in videos if is_extra(n)}
    videos = [n for n in videos if n in extras or size[n] > largest / 100]
    if extras.issuperset(videos):
        extras = set()

    best = {}
    for n in videos:                      # of several copies, the largest is the sharpest
        same = _COPY.sub("", os.path.splitext(files[n]["name"])[0]).lower()
        if same not in best or size[n] > size[best[same]]:
            best[same] = n
    videos = sorted(best.values(), key=lambda n: titles.natural(files[n]["name"]))
    if len(videos) > MAX_OFFERED:
        raise NothingToWatch(f"This torrent holds {len(videos)} videos. The limit is {MAX_OFFERED}.")

    films, extras = [n for n in videos if n not in extras], [n for n in videos if n in extras]
    subs = _subtitles(files, films, extras, [n for n in size if ending(n) in SUBTITLES and size[n] < 8 << 20][:2000])
    listed = []
    for n, title in zip(films, titles.titles_for(torrent, [files[n]["name"] for n in films])):
        episode = re.search(r"\bS(\d\d+)E\d.*", title)
        season = episode or _SEASON_FOLDER.search("/".join(path[n].split("/")[1:-1]))
        group = "" if not season else "Specials" if int(season[1]) == 0 else f"Season {int(season[1])}"
        listed.append({"n": n, "title": title, "label": episode[0] if episode else title, "group": group,
                       "size": size[n], "extra": False, "subs": subs[n]})
    years = {v["n"]: re.search(r"\((\d{4})\)", v["title"]) for v in listed}
    listed.sort(key=lambda v: (v["group"] == "Specials", titles.natural(v["group"]),
                               int(years[v["n"]][1]) if all(years.values()) else 0))
    about = titles.name_of(listed[0]["title"] if len(films) == 1 else torrent)
    labels = {n: titles.title_from(files[n]["name"]) for n in extras}
    for n, label in sorted(labels.items(), key=lambda item: titles.natural(item[1])):
        title = label if titles.plain(about) in titles.plain(label) else f"{about}: {label}"
        listed.append({"n": n, "title": title[:200], "label": label, "group": "Extras",
                       "size": size[n], "extra": True, "subs": subs[n]})
    for video in listed:
        video["kept"] = disk.kept(f"{torrent}/{files[video['n']]['name']}", video["size"])
    return listed, len(films) > 1 or any(not _MINOR.search(path[n].partition("/")[2]) for n in extras)


def _subtitles(files, films, extras, subtitles):
    """Which subtitle files go with which video: the ones with its name. A lone film also gets
    every one that nobody else claims."""
    found, claimed = {}, set()
    for n in films + extras:
        stem = os.path.splitext(os.path.basename(files[n]["name"]))[0].lower()
        found[n] = [s for s in subtitles if os.path.basename(files[s]["name"]).lower().startswith(stem)
                    or f"/{stem}/" in files[s]["name"].lower()][:24]
        if n in extras:
            claimed.update(found[n])
    if len(films) == 1:
        found[films[0]] = [s for s in subtitles if s not in claimed][:40]
    return found
