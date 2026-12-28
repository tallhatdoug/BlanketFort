"""Vetting subtitles.

The sandbox turns whatever subtitles a torrent had into WebVTT. That text still comes from a
stranger, so none of it is served as it is. It is read cue by cue and written out again: plain
words with at most italics, bold and underline, inside the film's own length, without adverts.
"""

import html
import re
import unicodedata

MOST_CUES = 20_000
LONGEST_CUE = 30.0          # seconds on screen
WATERMARK = 120.0           # longer than this was never speech
MOST_TEXT = 400             # characters in one cue

_TIMES = re.compile(r"\s*((?:\d{1,3}:)?\d\d:\d\d[.,]\d{3})\s*-->\s*((?:\d{1,3}:)?\d\d:\d\d[.,]\d{3})")
_TAG = re.compile(r"<(/?)([ibu])(?:\.[^>\s]*)?\s*>|</?[a-z][^>]*>|<\d\d:[\d:.]*>|\{\\[^}]*\}", re.I)
_DRAWING = re.compile(r"\s*(?:[mnlbspc](?:\s+-?[\d.]+){2,}\s*)+c?\s*\Z", re.I)       # shapes from .ass files
_LINK = re.compile(r"(?i)https?://|\bwww\s?\.|\b[\w-]{2,}\.(?:com|org|net|info|tv|to|mx|me|cc|link|site|xyz|re|io|club|am|ag|nl|pl|ru|fr)\b")
_ADVERT = re.compile(
    r"(?i)\bopen\s?subtitles|\bosdb\b|\baddic7ed\b|\bsubscene\b|\bpodnapisi\b|\byify\b|\byts\b|\brarbg\b|\bsubdl\b|\btvsubtitles\b"
    r"|\badvertise your\b|\bvip member\b|\brate this subtitle\b|\bremove all ads\b|\bdownload(?:ed)? (?:from|more|movies|free)\b"
    r"|\bsub(?:title)?s?\s?(?:by|provided by|made by|created by|downloaded|translated by|ripped by|extracted)\b"
    r"|\b(?:re-?)?sync(?:ed|hronized|hronised|ro)?\b.{0,30}\b(?:by|correct)|\b(?:corrected|corrections|encoded|ripped|transcript(?:ion)?s?) by\b"
    r"|\bcode\b.{0,20}\bat\b.{0,40}\.\w{2,4}\b|\bjoin (?:us|now) (?:at|on)\b.*\.\w{2,4}\b")

# Two-letter code, name, other codes and names found in the wild, and the code page old files use.
_LANGUAGES = """
ar|Arabic|ara|cp1256
bg|Bulgarian|bul|cp1251
bn|Bengali|ben|
bs|Bosnian|bos|cp1250
ca|Catalan|cat catala|cp1252
cs|Czech|cze ces cz cesky|cp1250
da|Danish|dan dk dansk|cp1252
de|German|ger deu deutsch|cp1252
el|Greek|gre ell gr|cp1253
en|English|eng|cp1252
es|Spanish|spa esp espanol castellano|cp1252
et|Estonian|est eesti|cp1257
eu|Basque|baq eus|cp1252
fa|Persian|per fas farsi|cp1256
fi|Finnish|fin suomi|cp1252
fil|Filipino|tgl tagalog|cp1252
fr|French|fre fra francais vff vfq|cp1252
gl|Galician|glg|cp1252
he|Hebrew|heb iw|cp1255
hi|Hindi|hin|
hr|Croatian|hrv scr hrvatski|cp1250
hu|Hungarian|hun magyar|cp1250
id|Indonesian|ind indonesia|cp1252
is|Icelandic|ice isl|cp1252
it|Italian|ita italiano|cp1252
ja|Japanese|jpn jap jp|cp932
kn|Kannada|kan|
ko|Korean|kor kr|cp949
lt|Lithuanian|lit|cp1257
lv|Latvian|lav|cp1257
mk|Macedonian|mac mkd|cp1251
ml|Malayalam|mal|
ms|Malay|may msa|cp1252
nl|Dutch|dut nld nederlands|cp1252
no|Norwegian|nor nob nb nn norsk bokmal|cp1252
pl|Polish|pol polski|cp1250
pt|Portuguese|por portugues pob ptbr|cp1252
ro|Romanian|rum ron romana|cp1250
ru|Russian|rus|cp1251
sk|Slovak|slo slk|cp1250
sl|Slovenian|slv|cp1250
sq|Albanian|alb sqi|cp1252
sr|Serbian|srp scc srpski|cp1251
sv|Swedish|swe svenska|cp1252
ta|Tamil|tam|
te|Telugu|tel|
th|Thai|tha|cp874
tr|Turkish|tur turkce|cp1254
uk|Ukrainian|ukr ua|cp1251
ur|Urdu|urd|cp1256
vi|Vietnamese|vie|cp1258
zh|Chinese|chi zho chs cht mandarin cantonese|gb18030
"""
LANGUAGES, _FIND, CODE_PAGES = {}, {}, {}
UNKNOWN = "Unknown language"
for _line in _LANGUAGES.split("\n"):
    if _line:
        _code, _name, _others, _page = _line.split("|")
        LANGUAGES[_code], CODE_PAGES[_code] = _name, _page or "cp1252"
        _FIND.update(dict.fromkeys([_code, _name.lower(), *_others.split()], _code))

# The only other words that ever make it from a torrent into the subtitle menu.
_KINDS = [(r"sdh|cc|hearing", "hard of hearing"), (r"forced|foreign", "foreign parts only"),
          (r"signs?|songs?", "signs and songs"), (r"commentary", "commentary"),
          (r"latino?|latam|419", "Latin America"), (r"brazil\w*|br|pob|ptbr", "Brazil"),
          (r"simplified|hans|chs", "simplified"), (r"traditional|hant|cht", "traditional"),
          (r"canad\w*", "Canada")]


_NEUTRAL = r"\d|full|subs?|subtitles?|srt|utf|dialogue|complete|original|track"
_ENDS = re.compile("|".join([_NEUTRAL, "hi", *(pattern for pattern, _ in _KINDS)]) + r"\Z")


def describe(tag, words):
    """(language code, menu entry) from a track's language tag and its title or file name."""
    plain = unicodedata.normalize("NFKD", str(words)[:300])
    said = re.findall(r"[A-Za-z0-9]+", "".join(c for c in plain if not unicodedata.combining(c)))
    code = _FIND.get(str(tag).lower().split("-")[0], "")
    # In a file name the language comes last, after the title: The.Long.Day.1998.pt-BR.srt
    after = [i + 1 for i, w in enumerate(said) if re.fullmatch(r"(?:19|20)\d\d|\d{3,4}p", w)]
    start = after[-1] if after else len(said)
    while not after and start and (said[start - 1].lower() in _FIND or _ENDS.fullmatch(said[start - 1].lower())):
        start -= 1
    end = [w.lower() for w in said[start:] if len(w) > 2 or w.islower() or w.isupper()]
    found = [_FIND[w] for w in end if w in _FIND]
    impaired = "hi" in end and code != "hi" and bool(code or set(found) - {"hi"})
    if not code:
        code = next((c for c in reversed(found) if not (impaired and c == "hi")), "")
    kinds = [name for pattern, name in _KINDS if any(re.fullmatch(pattern, w.lower()) for w in said[start if not tag else 0:])]
    if impaired and "hard of hearing" not in kinds:
        kinds.insert(0, "hard of hearing")
    label = LANGUAGES.get(code, UNKNOWN)
    return code, f"{label} ({', '.join(kinds)})" if kinds else label


def menu(tracks):
    """Tracks in alphabetical order, each with a name of its own."""
    if len(tracks) == 1 and tracks[0]["label"] == UNKNOWN:       # nothing to tell it apart from
        tracks = [{**tracks[0], "label": "Subtitles"}]
    counts = {}
    for track in sorted(tracks, key=lambda t: (t["label"].startswith(UNKNOWN), t["label"], t["n"])):
        counts[track["label"]] = number = counts.get(track["label"], 0) + 1
        yield {**track, "label": track["label"] + (f" {number}" if number > 1 else "")}


def _seconds(text):
    parts = [float(p.replace(",", ".")) for p in text.split(":")]
    return (parts[-3] * 3600 if len(parts) > 2 else 0) + parts[-2] * 60 + parts[-1]


def _stamp(seconds):
    whole = round(seconds * 1000)
    return f"{whole // 3600000:02d}:{whole // 60000 % 60:02d}:{whole // 1000 % 60:02d}.{whole % 1000:03d}"


def _words_only(text):
    """Text with nothing left in it but words and balanced <i>, <b> and <u>."""
    out, still_open, place = [], [], 0
    for tag in _TAG.finditer(text):
        out.append(html.escape(html.unescape(text[place:tag.start()]), quote=False))
        place = tag.end()
        name = (tag[2] or "").lower()
        if name and not tag[1] and name not in still_open:
            still_open.append(name)
            out.append(f"<{name}>")
        elif name and tag[1] and still_open and still_open[-1] == name:
            still_open.pop()
            out.append(f"</{name}>")
    out.append(html.escape(html.unescape(text[place:]), quote=False))
    out += [f"</{name}>" for name in reversed(still_open)]
    kept = "".join(c for c in "".join(out) if c == "\n" or c >= " " and not "\x7f" <= c <= "\x9f")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in kept.split("\n")]
    return "\n".join([line for line in lines if re.sub(r"</?[ibu]>", "", line).strip()][:6]).replace("-->", "→")


def read_cues(text, length):
    """[(start, end, text)] from WebVTT, dropping what makes no sense in a film this long."""
    cues, seen = [], set()
    for block in re.split(r"\n[ \t]*\n", text.replace("\r\n", "\n").replace("\r", "\n")):
        lines = block.split("\n")
        at = next((i for i, line in enumerate(lines[:3]) if "-->" in line), None)
        times = _TIMES.match(lines[at]) if at is not None else None
        if not times:
            continue
        start, end = _seconds(times[1]), _seconds(times[2])
        if end - start > WATERMARK:
            continue
        end = min(end, length)
        said = _words_only("\n".join(lines[at + 1:])[:MOST_TEXT])
        if not said or end <= start or _DRAWING.match(said) or (start, said) in seen:
            continue
        seen.add((start, said))
        cues.append((start, min(end, start + LONGEST_CUE), said))
        if len(cues) == MOST_CUES:
            break
    return sorted(cues)


def is_advert(cues, i):
    """Site names give adverts away. A bare one only counts near the ends or on its own, because
    people in films say "dot com" too."""
    said = re.sub(r"</?[ibu]>|\s+", " ", cues[i][2])
    if _ADVERT.search(said):
        return True
    link = _LINK.search(said)
    if not link:
        return False
    near_the_ends = i < 4 or i >= len(cues) - 4
    alone = len(re.findall(r"\w+", _LINK.sub(" ", said))) < 4
    return near_the_ends or alone or "://" in link[0]


def vet(text, length):
    """A clean WebVTT file, or None if nothing worth showing is left."""
    cues = read_cues(text, length)
    kept = [cue for i, cue in enumerate(cues) if not is_advert(cues, i)]
    if not kept:
        return None
    return "WEBVTT\n\n" + "\n".join(f"{_stamp(a)} --> {_stamp(b)}\n{said}\n" for a, b, said in kept)
