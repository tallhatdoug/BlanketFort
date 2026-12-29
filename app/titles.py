"""Turning release names into titles a person would write.

    The.Long.Day.1998.1080p.BluRay.x264-GRP.mkv         The Long Day (1998)
    [ www.Site.com ] - Show.Name.S01E02.720p.WEB.mkv    Show Name S01E02

Everything here works on plain text with short patterns, because the names come from strangers.
"""

import collections
import datetime
import os
import random
import re

VIDEO = {".mkv", ".mp4", ".m4v", ".mov", ".avi", ".webm", ".ts", ".m2ts", ".mts",
         ".mpg", ".mpeg", ".wmv", ".flv", ".ogv", ".3gp"}


def _words(text):
    return "(?:" + "|".join(text.split()) + ")"


# Words that only ever describe the file: size, source, codec, sound.
_FILE = re.compile(_words(
    r"\d{3,4}[pi]\d{0,3} \d{3,4}x\d{3,4} [48]k uhd fhd qhd hdr hdr10\+? sdr dovi 1[02]-?bits? 8-?bits? hi10p? "
    r"blu-?ray(?:rip)? bd-?rip br-?rip bdremux bdmux bdmv remux web-?dl web-?rip webhd hdtv(?:rip)? pdtv dsr(?:ip)? "
    r"dvd dvd-?rip dvd-?r dvd[59] dvd-?scr hd-?rip hd-?tv hd-?ts hdcam cam-?rip telesync telecine vhs-?rip tv-?rip "
    r"sat-?rip dvb-?rip vod-?rip ppv-?rip web-?cap uhd-?rip micro-?hd m-?hd hd-?light ultra-?hd hd-?dvd laserdisc "
    r"\w{0,6}mux hfr ntsc bt\.?(?:2020|709)? "
    r"amzn dsnp hmax atvp pcok pmtp "
    r"[xh]\.?26[456] hevc avc av1 vp9 xvid divx[0-9]? vc-?1 mpeg-?[24] mpeg "
    r"aac(?:\d(?:\.\d)?)? ac-?3d? e-?ac-?3 dts(?:-?(?:hd|x|es|ma))? truehd atmos ddp?a?(?:\d(?:\.\d)?)? dd\+ flac(?:\d(?:\.\d)?)? "
    r"lpcm [268]ch \d{2,3}fps \d{2,5}kb(?:ps|it)? \d+(?:\.\d+)?[mg]i?b") + r"\Z", re.I)

# Words that can also be part of a title, and only count when they sit next to the ones above or
# straight after the year.
_MAYBE = re.compile(_words(
    r"hd sd bd hq pal opus mp3 stan crav [257]\.[01] full web dv ts tc cam dual multi(?:-?subs?)? internal proper repack rerip real remastered restored extended uncut "
    r"uncensored unrated theatrical limited festival complete hybrid imax criterion open matte final directors? "
    r"director's cut edition version special collectors? ultimate anniversary read nfo readnfo subs? subbed dubbed dub "
    r"hc e-?subs? msubs? hardsubs? softsubs? vostfr vost vf[fiq2]? vo truefrench french german deutsch english eng ita "
    r"italian spanish espa[nñ]ol castellano latino dublado legendado hindi tamil telugu malayalam kannada korean japanese "
    r"chinese mandarin cantonese russian rus ukr ukrainian polish pl lektor nordic swedish swesub danish norwegian finnish "
    r"dutch nl flemish turkish greek hebrew arabic thai vietnamese hungarian hun czech romanian portuguese brazilian dl ml "
    r"swissgerman doku nfofix series miniseries v[1-4] vo\+\S+ nf hulu itunes 3d hsbs hou half sbs ou stv dc se r5 r6 retail screener scr workprint line dubbed md ld "
    r"season disc disk cd extras amzn 10bit c batch") + r"\Z", re.I)

_YEAR = re.compile(r"(?:19|20)\d\d\Z")
_EPISODE = re.compile(
    r"(?i)(?<![a-z0-9])(?:s(?P<s1>\d{1,4})[ ._x-]{0,3}e(?:p)?(?P<e1>\d{1,4})(?:[ ._-]{0,3}e(?:p)?(?P<e2>\d{1,4})|-(?P<e3>\d{1,3})(?!\d))?"
    r"|(?P<s2>\d{1,2})x(?P<e4>\d{2,3})(?:-(?:\d{1,2}x)?(?P<e5>\d{2,3}))?|[\[(](?P<s4>\d{1,2})\.(?P<e8>[0-2]\d)[\])]"
    r"|season[ ._-]{1,3}(?P<s3>\d{1,2})[ ._,-]{1,3}episode[ ._-]{1,3}(?P<e6>\d{1,3})"
    r"|(?:(?:season|series|s)[ ._-]{0,3}(?P<s5>\d{1,2})(?:of\d{1,2})?[ ._-]{1,3})?"                        # Series 2 1of6
    r"(?<!season[ ._-])(?:part[ ._-]?|episode[ ._-]?|ep?[ ._-]?)?(?P<e9>\d{1,3})[ ._]?of[ ._]?\d{1,3}"
    r"|(?P<day>(?:19|20)\d\d[ ._-](?:0[1-9]|1[0-2])[ ._-](?:0[1-9]|[12]\d|3[01]))"
    r"|(?:(?:episode|ep)[ ._-]{0,3}|e)(?P<e7>\d{2,4})(?:-(?P<l7>\d{2,3})(?!\d))?)(?:v\d)?(?![a-z0-9])")
_SEASON_WORD = re.compile(r"(?i)\b(?:staffel|saison|temporada|stagione|seizoen)(?=[ -]*\d)")
_EPISODE_WORD = re.compile(r"(?i)\b(?:folge|épisode|episodio|cap[íi]tulo|aflevering)(?=[ -]*\d)")
# These only mean an episode in the name of a file: S2 - 05, Season 2 05, and 2014 208 after a show's name.
_SEASON_NUMBER = re.compile(r"(?i)(?<![a-z0-9])(?:s|season[ ._-]{0,3})(?P<season>\d{1,2})"
                            r"(?:[ ._]{1,2}-[ ._]{1,2}(?=\d)|[ ._-]{1,3}(?=\d\d))(?P<first>\d{1,3})(?![a-z0-9])")
_YEAR_NUMBER = re.compile(r"(?<= )(?P<year>(?:19|20)\d\d) (?!720\b)(?P<season>1?\d)(?P<first>0[1-9]|[123]\d|40)(?= |\Z)")
_SEASON = re.compile(r"(?i)(?<![a-z0-9])(?:s(?P<s1>\d{1,2})(?:[ ._-]{0,3}s?(?P<s2>\d{1,2}))?|(?:the[ ._-])?(?:complete[ ._-])?"
                     r"seasons?(?:[ ._]{1,2}|-)(?P<s3>\d{1,2})(?:[ ._-]{1,3}(?:to[ ._-])?(?P<s4>\d{1,2}))?)(?![a-z0-9])")

_TLD = r"(?:com|net|org|info|biz|tv|to|me|cc|ws|io|co|in|is|se|nl|ru|mx|am|ag|lt|li|la|ms|re|eu|xyz|site|club|life|world|pro|app|fun|top|vip|wtf|ninja|rocks|live|link|online|space|cat|lol|art|pw|sx|to|bz|re|unblock\w*)"
_SITE = re.compile(
    r"(?i)[\[({【]\s*(?:https?://)?(?:www\s?[. ]\s?)?[\w-]{2,40}(?:\s?\.\s?[\w-]{2,20})?\s?\.\s?" + _TLD + r"\s*[\])}】]"   # [ site.com ]
    r"|(?:https?://)?(?<![a-z0-9])www\s?[. ]\s?[\w-]{2,40}\s?[. ]\s?[a-z]{2,12}(?![a-z0-9])"                              # www.site.anything
    r"|\A\s*[\w-]{2,40}\." + _TLD + r"\s?(?:-{1,3}|_{1,3}|–|\s-)\s?(?=\S)")                                                 # site.com - Title
_EDITION = re.compile(
    r"(?i)(?<=\w)[\s\[(,:-]+(?:the\s)?(?:(?:extended|theatrical|unrated|uncut|remastered|restored|criterion|ultimate|special|final|imax|"
    r"collector'?s|director'?s|anniversary|\d\dth)(?:\s[\w']+)?\s(?:edition|version|cut)|extended|unrated|remastered|theatrical)[\s\])]*\Z")
_SMALL = set("a an and at by for from in nor of on or the to vs with de des du el en et la las le les los un una une und der die das von".split())
_NEVER_TITLES = re.compile(r"(?i)(?:video|movie|film|feature|main|title|disc|cd|dvd|track|vts|stream|untitled|part)?[ _-]*[\d_ ]*\Z")


def title_from(name):
    """A title from one file or torrent name."""
    text = os.path.basename(str(name).replace("\\", "/"))[:400]
    stem, extension = os.path.splitext(text)
    if extension.lower() in VIDEO:
        text = stem
    text = re.sub(r"\[[0-9A-Fa-f]{8}\]", " ", _SITE.sub(" ", text))         # [4D102B7C] is a checksum
    text = re.sub(r"\A\s*(?:[\[【][^\]】]{1,40}[\]】]\s*)+(?=.*\w)", _group_tag, text)     # [Group] at the front
    if text.count(" ") < 2 or re.search(r"\w[._]\w+[._]\w", text):
        # S.W.A.T. and E.T. keep their dots. Every other dot or underscore stood for a space.
        text = re.sub(r"(?<![^\W_])((?:[A-Za-z]\.){2,})(?=[._ -]|[A-Za-z0-9]{2}|\Z)",
                      lambda m: m[1].replace(".", "\0") + " ", text)
        text = re.sub(r"(?<=[257])\.(?=[01](?:\D|\Z))", "\0", text)                       # 5.1 sound
        text = re.sub(r"[._]+", " ", text).replace("\0", ".")
    text = re.sub(r"(?<=[^\W\d_]{2})[._](?=[^\W\d_]{2})", " ", text)
    text = re.sub(r"-((?:19|20)\d\d)-", r" \1 ", text)
    text = re.sub(r"\A\s*(?:\(\d{1,2}\)(?=[^\W\d_])|(?:(?:hd |[xh]26[45]|hevc|\d{3,4}p)[\s:-]+)+)", "",
                  re.sub(r"\s+", " ", text), flags=re.I).strip()

    text = _SEASON_WORD.sub("Season", _EPISODE_WORD.sub("Episode", text))
    if extension.lower() in VIDEO:
        text = _SEASON_NUMBER.sub(r"S\g<season>E\g<first>", text)
        text = _YEAR_NUMBER.sub(r"\g<year> S\g<season>E\g<first>", text)
    episode = _EPISODE.search(text)
    if episode:
        show = _before_file_words(text[:episode.start()], year_ends_it=False)
        after = _before_file_words(text[episode.end():], year_ends_it=False, may_be_empty=True)
        return _finish(" ".join(x for x in (show, _marker(episode), _tidy(after)) if x))
    season = _SEASON.search(text)
    if season and season.start():
        first, last = season["s1"] or season["s3"], season["s2"] or season["s4"]
        marker = f"S{int(first):02d}" + (f"-S{int(last):02d}" if last else "")
        return _finish(f"{_before_file_words(text[:season.start()], year_ends_it=False)} {marker}")
    anime = re.fullmatch(r"(.*\S) - (\d{2,4})(?:v\d)?\s*(?:[\[(].*)?", text)
    if anime:
        return _finish(f"{_before_file_words(anime[1])} {anime[2]}")
    return _finish(_before_file_words(text))


def _group_tag(match):
    """Drop [Group], but keep a bracket that is all there is, or that holds the title's year."""
    return match[0] if re.search(r"\[(?:19|20)\d\d\]", match[0]) else ""


def _marker(found):
    if found["day"]:                    # a daily show
        return re.sub(r"[ ._]", "-", found["day"])
    season = next((found[s] for s in ("s1", "s2", "s3", "s4", "s5") if found[s]), None)
    first = next(found[e] for e in ("e1", "e4", "e6", "e7", "e8", "e9") if found[e])
    last = found["e2"] or found["e3"] or found["e5"] or found["l7"]
    return ((f"S{int(season):02d}" if season else "") + f"E{int(first):02d}"
            + (f"-E{int(last):02d}" if last and int(last) > int(first) else ""))


def _tokens(text):
    """Words with their positions, brackets and separators left out."""
    return [(m[0].strip(".-'"), m.start(), m.end()) for m in re.finditer(r"[^\s\[\](){},_;|]+", text)]


def _is_file_word(word):
    """x264, or x264-GRP."""
    return bool(_FILE.match(word) or any(_FILE.match(part) for part in (word.rpartition("-")[0], word.partition("-")[0]) if part))


def _before_file_words(text, year_ends_it=True, may_be_empty=False):
    """The part of a name before the technical words start, with its year set in brackets."""
    words = _tokens(text)
    first = next((i for i, (w, _, _) in enumerate(words) if _is_file_word(w) and (i or may_be_empty)), len(words))
    while first > (0 if may_be_empty else 1) and first < len(words) and _MAYBE.match(words[first - 1][0]):
        first -= 1

    this_year = datetime.date.today().year
    years = [i for i, (w, _, _) in enumerate(words) if i and _YEAR.match(w) and int(w) <= this_year + 1
             and words[i - 1][0].lower() not in ("bt", "rec")]
    in_brackets = [i for i in years if text[words[i][1] - 1:words[i][1]] in ("(", "[")]
    followed = [i for i in years if i + 1 == len(words) or i + 1 == first
                or _is_file_word(words[i + 1][0]) or _MAYBE.match(words[i + 1][0])]
    before = [i for i in years if i < first]
    year = next(iter(in_brackets or followed or before[-1:]), None)
    if year is not None and (year_ends_it or year == min(first, len(words)) - 1):
        cut = words[min(year, first)][1]
        opened = max(text.rfind("(", 0, cut), text.rfind("[", 0, cut))    # (Some Director, 1998)
        if opened > 0 and not re.search(r"[)\]]", text[opened:cut]):
            cut = opened
        title = _tidy(text[:cut])
        return f"{_EDITION.sub('', title)} ({words[year][0]})"
    return _EDITION.sub("", _tidy(text[:words[first][1]] if first < len(words) else text))


def _tidy(text):
    """Loose brackets, separators and spaces."""
    text = re.sub(r"[\[({]\s*[\])}]", " ", text)
    text = re.sub(r"\s+-+\s+", " - ", re.sub(r"\s+", " ", text))
    text = re.sub(r"[\s\[({_,;|+–-]+\Z|\A[\s\])}_,;|+.–-]+", "", text)
    if text.count("(") > text.count(")"):
        text = text.rpartition("(")[0].strip(" -") + " " + text.rpartition("(")[2]
    return text.replace("[", "").replace("]", "").strip()


def _finish(title):
    title = re.sub(r"\s+", " ", title).strip(" -")
    said = re.sub(r"\b(?:S\d+)?E\d+|\bS\d+", "", title)
    if said == said.lower() and re.search(r"[a-z]", said):
        title = re.sub(r"(?<![\w'’])[^\W\d_][\w'’]*", lambda m: m[0] if m.start() and m[0] in _SMALL else m[0][0].upper() + m[0][1:], title)
    return title[:200].strip() or "Untitled"


def name_of(torrent):
    """The film or show itself, without a year, a season or "Complete Series"."""
    title, before = title_from(torrent), None
    while title != before:
        title, before = re.sub(r"[ (-]+(?:S\d\d(?:-S\d\d)?|\d{4}|\d{1,3}-\d{1,3}|the|complete|full|series|collection)[)]?\Z", "",
                               title, flags=re.I) or title, title
    return title


def plain(title):
    return re.sub(r"\W+", " ", title).casefold().strip()


def natural(name):
    """Sorts 2 before 10."""
    return [int(p) if p.isdecimal() else p for p in re.split(r"(\d+)", name.lower())]


# How a title says that it is part of a show: S01E02, E12 or a date. A bare number is only believed
# when several titles have the same words in front of one.
_EPISODE_OF = re.compile(
    r"(?i)(?P<show>\S.*?) (?:S(?P<season>\d{1,4}(?=E\d)|\d{2,4})(?:E(?P<first>\d{1,4})(?:-E(?P<last>\d{1,4}))?)?"
    r"|E(?P<first2>\d{2,4})(?:-E(?P<last2>\d{2,4}))?|(?P<year>\d{4})-(?P<day>\d\d-\d\d))(?:[ ,:-]+(?P<name>.*))?")
_NUMBER_OF = re.compile(
    r"(?i)(?P<show>\S.*?) (?:(?:episode|ep|part|chapter) )?(?P<first>\d{1,4})"
    r"(?:(?: - (?!\d{1,4}(?: - |\Z))|(?<=\d\d) (?!\d{1,4}(?: |\Z)))(?P<name>.+)(?<!\(\d{4}\)))?")
SPECIALS, EXTRAS = "Specials", "Extras"


def _key(show):
    return plain(show) or show


class _Episode:
    def __init__(self, place, said, extra=False):
        get = said.get
        self.place, self.extra, self.show, self.name = place, extra, said["show"], get("name") or ""
        self.year, self.day = get("year"), get("day")
        self.season = int(get("season") or self.year or -1)
        self.first, self.last = (n and int(n) for n in (get("first") or get("first2"), get("last") or get("last2")))

    @property
    def number(self):
        return self.day or "-".join(str(n) for n in (self.first, self.last) if n is not None)

    @property
    def group(self):
        return EXTRAS if self.extra else self.year or {0: SPECIALS, -1: "Episodes"}.get(self.season, f"Season {self.season}")

    def order(self):
        return (self.extra, self.season == 0, self.season, not self.number, self.day or "", self.first or 0,
                natural(self.name), self.place)


def _hundreds(episodes):
    """Many old shows write season 1, episode 2 as 102. In a long one, 102 is simply the 102nd. So
    every number has to fit the first idea, and one of them has to begin a season."""
    for season in {one.season for one in episodes}:
        some = [one for one in episodes if one.season == season and one.first]
        if (some and all(101 <= one.first < 1900 and 1 <= one.first % 100 <= 40 and season in (-1, one.first // 100) for one in some)
                and any(one.first % 100 == 1 for one in some)):
            for one in some:
                one.season, one.first = divmod(one.first, 100)
                one.last = one.last and one.last % 100


def shelve(films):
    """The library as people look through it: each show in one place, its episodes in order.

    Takes dicts with a `title`, newest first, and adds to each: `show` (empty for a film), `season`
    ("Season 1", "Specials", ...), `number` ("2", or "2-3") and `name`. A show stands where the
    newest of its episodes was. All of it comes from the titles, so a new title moves things.
    """
    shows, loose = {}, []
    for place, film in enumerate(films):
        if said := _EPISODE_OF.fullmatch(film["title"]):
            shows.setdefault(_key(said["show"]), []).append(_Episode(place, said.groupdict()))
        else:
            loose.append(place)

    def without_extras(places):
        """ "Harbour: Gag Reel" came along with Harbour, or with Harbour (2005)."""
        known, others = {}, []
        for show in shows:
            known.setdefault(re.sub(r" (?:19|20)\d\d\Z", "", show), []).append(show)
        for place in places:
            title, owner = films[place]["title"], None
            for colon in re.finditer(": ", title) if not re.search(r"\(\d{4}\)\Z", title) else ():
                some = known.get(_key(title[:colon.start()]), [])
                if len(some) == 1:
                    owner, said = some[0], {"show": title[:colon.start()], "name": title[colon.end():]}
            if owner:
                shows[owner].append(_Episode(place, said, extra=True))
            else:
                others.append(place)
        return others

    numbered, others = {}, []
    for place in without_extras(loose):
        said = _NUMBER_OF.fullmatch(films[place]["title"])
        if said and _key(said["show"]) not in _SMALL:                   # The 39 Steps
            numbered.setdefault(_key(said["show"]), []).append(_Episode(place, said.groupdict()))
        else:
            others.append(place)
    for show, some in numbered.items():
        if show in shows or len({one.first for one in some}) >= 3:
            shows.setdefault(show, []).extend(some)
        else:
            others += [one.place for one in some]
    others = without_extras(others)

    entries = {place: [{**films[place], "show": "", "season": "", "number": "", "name": ""}] for place in others}
    for some in shows.values():
        _hundreds(some)
        some.sort(key=_Episode.order)
        entries[min(one.place for one in some)] = [
            {**films[one.place], "show": some[0].show.rstrip(" ,:-"), "season": one.group, "number": one.number, "name": one.name}
            for one in some]
    return [film for place in sorted(entries) for film in entries[place]]


def following(shelf, film, how="next", seen=()):
    """The episode to go on with after this one: the next, or a random one, not yet `seen` if there
    is any. None after the last episode, and after anything that is not an episode."""
    now = next((one for one in shelf if one["id"] == film), None)
    if not now or not now["show"]:
        return None

    def kind(one):
        return one["season"] if one["season"] in (SPECIALS, EXTRAS) else ""

    run = [one for one in shelf if one["show"] == now["show"] and kind(one) == kind(now)]
    if how == "next":
        run = run[run.index(now) + 1:]
    others = [one for one in run if (one["season"], one["number"]) != (now["season"], now["number"])]
    if how == "next":
        return others[0] if others else None
    return random.choice([one for one in others if one["id"] not in seen] or others or [None])


def renamed(film, show):
    """The title of an episode, or of an extra, when its show gets another name."""
    if film["season"] == EXTRAS:
        return f"{show}: {film['name']}"[:200]
    said = _EPISODE_OF.fullmatch(film["title"]) or _NUMBER_OF.fullmatch(film["title"])
    return (show + film["title"][said.end("show"):])[:200]


_NUMERALS = "zero one two three four five six seven eight nine ten".split()
_SEASON_FOLDER = re.compile(
    r"(?i)(?<![\w'’])(?:(?:season|series)[ .-]*(?P<n>\d{1,2}|" + "|".join(_NUMERALS) + r")"
    r"|s[ .-]?(?P<s>\d{1,2})|\A\W*(?P<zero>specials?)\W*\Z)(?!\w)"
    r"(?P<more>\s*(?:[-–,+&]|to\b|and\b)\s*(?:s|season\s?)?\d{1,2}(?!\w))?")


def around(path):
    """The show and the season that the folders around a file speak of."""
    folders = _SEASON_WORD.sub("Season", path.replace("_", " ")).split("/")[:-1]
    for i in reversed(range(len(folders))):
        if found := list(_SEASON_FOLDER.finditer(folders[i])):
            seasons = {0 if one["zero"] else _NUMERALS.index(one["n"].lower()) if one["n"] and one["n"].isalpha()
                       else int(one["n"] or one["s"]) for one in found}
            show = re.fullmatch(r"(.+) S\d\d", title_from(folders[i]))
            return (show[1] if show else name_of(folders[i - 1]) if i else "",
                    seasons.pop() if len(seasons) == 1 and not any(one["more"] for one in found) else None)
    return "", None


def titles_for(torrent, files):
    """Titles for the videos in one torrent, where names can help each other out.

    A lone film often has a cryptic file name in a well-named folder, and so has an episode with a
    folder of its own. Other episodes are often just a number, or a name, and their folders say
    which show and season that belongs to.
    """
    titles = [title_from(name) for name in files]
    if len(files) == 1:
        def worth(title):
            episode = re.search(r"S\d\dE\d\d", title)
            return (not _NEVER_TITLES.match(title), bool(episode or re.search(r"\(\d{4}\)", title)), " " in title,
                    len(title.split()) if episode else 0)
        (show, season), names = around(files[0]), [title_from(torrent), titles[0]]
        if season is not None or re.match(r"S\d\dE\d\d", titles[0]):
            names.append(_completed(titles[0], show or name_of(torrent), season))
        return [max(names, key=worth)]
    crowd = collections.Counter(os.path.dirname(name) for name in files)
    for i, title in enumerate(titles):
        folder = os.path.dirname(files[i])
        own = title_from(os.path.basename(folder)) if crowd[folder] == 1 else ""
        theirs, its = (re.search(r" (S\d\d+E\S+)", one) for one in (own, title))
        if theirs and (not its or its[1] == theirs[1] and len(title.split()) < len(own.split())):
            title = own
        show, season = around(files[i])
        titles[i] = _completed(title, show or name_of(torrent), season)[:200]
    titles, same = _agreed(titles), {}
    for i, title in enumerate(titles):
        same.setdefault(title, []).append(i)
    for title, group in same.items():
        if len(group) > 1:
            for i, difference in zip(group, _differences([files[i] for i in group])):
                titles[i] = f"{title}, {difference}"[:200]
    return titles


def _completed(title, show, season):
    """The title of one video among others, with what is not in its own name."""
    said = _EPISODE_OF.fullmatch(title)
    if said and (said["season"] or said["day"]) or re.search(r"\(\d{4}\)\Z", title):
        return title                    # it says all of it, or is a film
    if re.match(r"S\d\d|\d{4}-\d\d-\d\d", title):
        return f"{show} {title}"
    said = (re.fullmatch(r"(?i)(?P<show>)(?:e|ep|episode )?(?P<first>\d{1,4})(?:[ .-]+(?P<name>\D.*))?", title)
            or said or _NUMBER_OF.fullmatch(title))
    get = said.groupdict().get if said else {}.get
    if season is None:
        return f"{show} {title}" if said and not said["show"] or _NEVER_TITLES.match(title) else title
    first = int(get("first") or get("first2") or -1)
    if first // 100 == season:
        first %= 100                    # 102 in the folder of season 1 is its second episode
    if said and first < 1000:
        last = f"-E{int(get('last2')):02d}" if get("last2") else ""
        return f"{(said['show'] or show).rstrip(' ,:-')} S{season:02d}E{first:02d}{last} {get('name') or ''}".strip()
    if re.match(re.escape(show) + r"\b", title, re.I):
        title = title[len(show):].strip(" ,:-")
    return f"{show} S{season:02d} {title}".strip()


def _agreed(titles):
    """One pack, one show. When its seasons come from different places, some may be missing a "The"
    or a year. The name that most of them have goes for all."""
    packs = {}                          # the name without those -> {each name: [(which, " S01E02 ..."), ...]}
    for i, title in enumerate(titles):
        if said := _EPISODE_OF.fullmatch(title):
            short = re.sub(r"\Athe | (?:(?:19|20)\d\d|us|uk)\Z", "", _key(said["show"]))
            packs.setdefault(short, {}).setdefault(said["show"], []).append((i, title[said.end("show"):]))
    for pack in packs.values():
        episodes = [{rest.split()[0] for _, rest in some} for some in pack.values()]
        if sum(map(len, episodes)) == len(set().union(*episodes)):      # or else they are two shows
            name = max(pack, key=lambda name: len(pack[name]))
            for i, rest in (one for some in pack.values() for one in some):
                titles[i] = name + rest
    return titles


def _differences(names):
    """What tells files with the same title apart: "Extended Cut", or else "part 2"."""
    words = [re.split(r"[\s._]+", os.path.splitext(os.path.basename(str(name)))[0]) for name in names]
    while all(words) and len({w[0].lower() for w in words}) == 1:
        words = [w[1:] for w in words]
    while all(words) and len({w[-1].lower() for w in words}) == 1:
        words = [w[:-1] for w in words]
    said = [" ".join(w)[:40].strip(" -[]()") for w in words]
    if len({s.lower() for s in said}) < len(said) or not all(
            re.search(r"[^\W\d_]{3}", re.sub(r"(?i)\b(?:part|disc|disk)\b", "", s)) for s in said):
        return [f"part {number}" for number in range(1, len(names) + 1)]
    return said
