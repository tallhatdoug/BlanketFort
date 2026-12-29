"""After an update: titles that nobody has changed get the names that this version gives them."""

import runpy
import sys

import psycopg
from psycopg.rows import dict_row

from . import titles
from .config import CONF


def better(before, rows):
    """[(new title, id), ...] where a title is still what the version before made of the file's name."""
    packs = {}
    for row in sorted(rows, key=lambda row: titles.natural(row["source"])):
        torrent, _, path = row["source"].partition("/")
        packs.setdefault(torrent, []).append((row, path))
    found = []
    for pack in packs.values():
        files = [path for _, path in pack]
        name = files[0].partition("/")[0]
        for (row, _), old, new in zip(pack, before(name, files), titles.titles_for(name, files)):
            if row["title"] == old != new:
                found.append((new, row["id"]))
    return found


def main():
    before = runpy.run_path(sys.argv[2])["titles_for"]
    with psycopg.connect(f"dbname={CONF['DATABASE']}", row_factory=dict_row) as db:
        found = better(before, db.execute("SELECT id, title, source FROM media").fetchall())
        db.cursor().executemany("UPDATE media SET title = %s WHERE id = %s", found)
    for title, _ in found:
        print("now called", title)
