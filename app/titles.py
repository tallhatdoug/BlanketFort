"""Turning release names into titles a person would write.

    The.Long.Day.1998.1080p.BluRay.x264-GRP.mkv         The Long Day (1998)
    [ www.Site.com ] - Show.Name.S01E02.720p.WEB.mkv    Show Name S01E02

Everything here works on plain text with short patterns, because the names come from strangers.
"""

import datetime
import os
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
    r"(?i)(?<![a-z0-9])(?:s(?P<s1>\d{1,4})[ ._-]{0,3}e(?:p)?(?P<e1>\d{1,4})(?:[ ._-]{0,3}e(?:p)?(?P<e2>\d{1,4})|-(?P<e3>\d{1,3})(?!\d))?"
    r"|(?P<s2>\d{1,2})x(?P<e4>\d{2,3})(?:-(?:\d{1,2}x)?(?P<e5>\d{2,3}))?"
    r"|season[ ._-]{1,3}(?P<s3>\d{1,2})[ ._,-]{1,3}episode[ ._-]{1,3}(?P<e6>\d{1,3})"
    r"|(?:(?:episode|ep)[ ._-]{0,3}|e)(?P<e7>\d{2,4}))(?:v\d)?(?![a-z0-9])")
_SEASON = re.compile(r"(?i)(?<![a-z0-9])(?:s(?P<s1>\d{1,2})(?:[ ._-]{0,3}s?(?P<s2>\d{1,2}))?|(?:the[ ._-])?(?:complete[ ._-])?"
                     r"seasons?(?:[ ._]{1,2}|-)(?P<s3>\d{1,2})(?:[ ._-]{1,3}(?:to[ ._-])?(?P<s4>\d{1,2}))?)(?![a-z0-9])")

_TLD = r"(?:com|net|org|info|biz|tv|to|me|cc|ws|io|co|in|is|se|nl|ru|mx|am|ag|lt|li|la|ms|re|eu|xyz|site|club|life|world|pro|app|fun|top|vip|wtf|ninja|rocks|live|link|online|space|cat|lol|art|pw|sx|to|bz|re|unblock\w*)"
_SITE = re.compile(
    r"(?i)[\[({【]\s*(?:https?://)?(?:www\s?[. ]\s?)?[\w-]{2,40}(?:\s?\.\s?[\w-]{2,20})?\s?\.\s?" + _TLD + r"\s*[\])}】]"   # [ site.com ]
    r"|(?:https?://)?\bwww\s?[. ]\s?[\w-]{2,40}\s?[. ]\s?[a-z]{2,12}\b"                                                     # www.site.anything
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
    season = found["s1"] or found["s2"] or found["s3"]
    first = found["e1"] or found["e4"] or found["e6"] or found["e7"]
    last = found["e2"] or found["e3"] or found["e5"]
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
    if title and title == title.lower() and re.search(r"[a-z]", title):
        title = re.sub(r"(?<![\w'’])[^\W\d_][\w'’]*", lambda m: m[0] if m.start() and m[0] in _SMALL else m[0][0].upper() + m[0][1:], title)
    return title[:200].strip() or "Untitled"


def name_of(torrent):
    """The film or show itself, without a year, a season or "Complete Series"."""
    title, before = title_from(torrent), None
    while title != before:
        title, before = re.sub(r"[ (]+(?:S\d\d(?:-S\d\d)?|\d{4}|\d{1,3}-\d{1,3}|the|complete|full|series|collection)[)]?\Z", "",
                               title, flags=re.I) or title, title
    return title


def plain(title):
    return re.sub(r"\W+", " ", title).casefold().strip()


def titles_for(torrent, files):
    """Titles for the videos in one torrent, where names can help each other out.

    A lone film often has a cryptic file name in a well-named folder. An episode file is often
    just a number, with the show's name on the folder, and the season on the one inside it.
    """
    folder = title_from(torrent)
    titles = [title_from(name) for name in files]
    if len(files) == 1:
        def worth(title):
            return (not _NEVER_TITLES.match(title), bool(re.search(r"\(\d{4}\)|S\d\dE\d\d", title)), " " in title)
        return [max(folder, titles[0], key=worth)]
    show = name_of(torrent)
    for i, title in enumerate(titles):
        number = re.match(r"(?:E|Episode )?(\d{1,3})(?:[ .-]+(?=\D)|\Z)(?!.*\(\d{4}\))", title)
        season = re.search(r"(?i)/(?:[^/]*\W)?(?:season|series|s)[ ._-]*(\d{1,2})\b[^/]*/[^/]*\Z", str(files[i]).replace("_", " "))
        if number and season:
            title = f"S{int(season[1]):02d}E{int(number[1]):02d} {title[number.end():]}".strip()
        if re.match(r"(?:S\d\d)?E?\d{1,3}\b(?!.*\(\d{4}\))", title) or _NEVER_TITLES.match(title):
            titles[i] = f"{show} {title}"[:200]
    same = {}
    for i, title in enumerate(titles):
        same.setdefault(title, []).append(i)
    for title, group in same.items():
        if len(group) > 1:
            for i, difference in zip(group, _differences([files[i] for i in group])):
                titles[i] = f"{title}, {difference}"[:200]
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
