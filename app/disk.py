"""Sizes, and how much more fits on the disk.

While a film is made playable, the original and the new copy are both on the disk. Each original
is deleted as soon as its copy is ready, and at most two are being copied at any time. So a season
of small episodes needs little more than its own size, and a single film twice its size.
"""

import os
import re

from .config import STATE

SPARE = 1 << 30          # always left free
# What everything under way will still take. `need_bytes` is its whole need, `done_bytes` what is here.
PROMISED = ("SELECT coalesce(sum(greatest(coalesce(nullif(need_bytes, 0), 2 * size_bytes) - done_bytes, 0)), 0)::bigint "
            "AS n FROM torrents WHERE state IN ('downloading', 'converting')")

# These store the same picture in about half the space that H.264 takes. From 4K the copy still
# gets smaller, because it is scaled down.
_TIGHT = re.compile(r"(?i)(?<![a-z0-9])(?:[xh][. ]?265|hevc|av1)(?![a-z0-9])")
_LARGE = re.compile(r"(?i)(?<![a-z0-9])(?:2160p|4k|uhd)(?![a-z0-9])")


def size(n):
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def kept(name, original):
    """How large the playable copy of a file may get, going by its name."""
    return original * 2 if _TIGHT.search(name) and not _LARGE.search(name) else original


def to_come(files):
    """Bytes still to be written for files that are here, as [(original, copy, how far along), ...],
    if everything goes as badly as it can."""
    files = sorted(files, reverse=True)
    beside = sum(copy for _, copy, _ in files[:2])
    grown = sum(copy - original for original, copy, _ in files[2:])
    return max(0, int(beside + grown - sum(copy * done for _, copy, done in files)))


def need(files):
    """The same for a download that has yet to begin, as [(original, copy), ...]. picker.js does
    the same sum."""
    return sum(original for original, _ in files) + to_come([(*file, 0) for file in files])


def free():
    disk = os.statvfs(STATE)
    return disk.f_bavail * disk.f_frsize


def left(promised):
    """What is left for something new, once everything under way is done with."""
    return max(0, free() - SPARE - promised)
