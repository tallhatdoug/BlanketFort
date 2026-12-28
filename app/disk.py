"""Sizes, and how much more fits on the disk."""

import os

from .config import STATE

SPARE = 1 << 30          # always left free
PROMISED = ("SELECT coalesce(sum(2 * size_bytes - done_bytes), 0)::bigint AS n FROM torrents "
            "WHERE state IN ('downloading', 'converting')")


def size(n):
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def room(promised):
    """Bytes that a new download may have. The original and the playable copy exist side by side
    for a while, so that is half of what is free."""
    disk = os.statvfs(STATE)
    return max(0, (disk.f_bavail * disk.f_frsize - SPARE - promised) // 2)
