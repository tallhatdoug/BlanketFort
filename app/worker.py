"""The worker: moves each torrent from link to library.

It has no network access. It asks Transmission to download, asks the sandbox to convert, and
records progress. Transmission does the hash checking: every piece is verified against the
torrent before it counts as downloaded.
"""

import base64
import json
import os
import shutil
import socket
import stat
import sys
import threading
import time
import traceback

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import contents, disk, subtitles
from .config import CONF, RUN, STATE
from .transmission import Transmission, TransmissionError

INCOMING, WORK, LIBRARY = (os.path.join(STATE, name) for name in ("incoming", "work", "library"))
FIND_MINUTES = 60                # give up looking for a magnet's file list after this
FIELDS = ["hash_string", "name", "error", "error_string", "metadata_percent_complete", "files",
          "size_when_done", "left_until_done", "rate_download", "peers_connected"]


def log(*words):
    """Ids only. Titles and links stay out of the system log."""
    print(*words, file=sys.stderr, flush=True)


def clean(text, limit):
    """Text from a torrent, made safe to store. Its author may have put anything in it."""
    return str(text).encode("utf-8", "replace").decode().replace("\0", "")[:limit]


def original(source):
    """Where a download is. The names in it come from strangers, so nothing may lead out of its folder."""
    path = os.path.realpath(os.path.join(INCOMING, source))
    return path if path.startswith(os.path.join(os.path.realpath(INCOMING), "")) else None


def original_size(source):
    try:
        return os.path.getsize(original(source) or "")
    except OSError:
        return 0


def delete_original(source):
    """Its work is done, and the space is wanted for the next one."""
    try:
        os.unlink(original(source) or "")
    except OSError:
        pass                    # what cannot be deleted now goes together with its torrent


def connect():
    return psycopg.connect(f"dbname={CONF['DATABASE']}", autocommit=True, row_factory=dict_row)


class Downloads:
    def __init__(self):
        self.db = connect()
        self.client = Transmission(CONF.get("TORRENT_SOCKET", "/run/blanketfort-torrent/rpc.sock"))
        self.swept = 0

    def run_forever(self):
        while True:
            try:
                self.tick()
            except TransmissionError as problem:
                log("waiting for the torrent client:", problem)
                time.sleep(5)
            except psycopg.OperationalError:
                log("reconnecting to the database")
                time.sleep(5)
                self.db = connect()
            except Exception:
                traceback.print_exc()
                time.sleep(5)
            time.sleep(1)

    def update(self, torrent, **values):
        columns = ", ".join(f"{name} = %s" for name in values)
        self.db.execute(f"UPDATE torrents SET {columns} WHERE id = %s", (*values.values(), torrent["id"]))

    def fail(self, torrent, why):
        log("torrent", torrent["id"], "failed")
        self.discard(torrent)
        self.update(torrent, state="failed", error=clean(why, 500), rate=0, peers=0)

    def carefully(self, step, torrent, *args):
        """Run one step for one torrent. If it trips over that torrent, only that one fails."""
        try:
            return step(torrent, *args)
        except (TransmissionError, psycopg.OperationalError):
            raise
        except Exception:
            traceback.print_exc()
            self.fail(torrent, "Something in this torrent could not be handled.")
        return False

    def discard(self, torrent):
        """Remove the torrent and everything it wrote."""
        if torrent["hash"]:
            self.client.call("torrent_remove", ids=[torrent["hash"]], delete_local_data=True)

    def tick(self):
        rows = self.db.execute("SELECT id::text, link, file, hash, state, remove, size_bytes, need_bytes, "
                               "picked IS NOT NULL AS answered, "
                               "extract(epoch FROM now() - started_at) AS age "
                               "FROM torrents ORDER BY added_at").fetchall()
        for row in [r for r in rows if r["remove"]]:
            self.discard(row)
            self.db.execute("DELETE FROM torrents WHERE id = %s", (row["id"],))
        rows = [r for r in rows if not r["remove"]]

        active = [r for r in rows if r["state"] in ("finding", "downloading")]
        for row in [r for r in rows if r["state"] == "queued"]:
            if len(active) >= int(CONF["ACTIVE_DOWNLOADS"]):
                break
            if self.carefully(self.begin, row):
                active.append(row)
        if active:
            self.follow(active)
        for row in [r for r in rows if r["state"] == "choosing" and r["answered"]]:
            self.carefully(self.answered, row)
        self.finish([r for r in rows if r["state"] == "converting"])
        self.remove_media()
        if time.monotonic() - self.swept > 60:
            self.swept = time.monotonic()
            self.sweep({r["id"] for r in rows})

    def begin(self, torrent):
        folder = os.path.join(INCOMING, torrent["id"])
        source = ({"metainfo": base64.b64encode(torrent["file"]).decode()} if torrent["file"]
                  else {"filename": torrent["link"]})
        # A magnet link has to run to learn what is inside. A .torrent already says, so it waits
        # until the files have been chosen.
        waits = not (torrent["link"] or "").startswith("magnet:")
        try:
            reply = self.client.call("torrent_add", timeout=90, download_dir=folder, paused=waits,
                                     **source)
        except TransmissionError as problem:
            self.fail(torrent, f"The torrent could not be opened: {problem}")
            return False
        if "torrent_duplicate" in reply:
            self.fail(torrent, "This torrent is already in the list.")
            return False
        torrent["hash"] = reply["torrent_added"]["hash_string"]
        torrent["state"], torrent["age"] = "finding", 0
        self.update(torrent, hash=torrent["hash"], state="finding")
        self.db.execute("UPDATE torrents SET started_at = now() WHERE id = %s", (torrent["id"],))
        log("torrent", torrent["id"], "started")
        return True

    def follow(self, active):
        reply = self.client.call("torrent_get", ids=[t["hash"] for t in active], fields=FIELDS)
        live = {t["hash_string"]: t for t in reply["torrents"]}
        for torrent in active:
            self.carefully(self.follow_one, torrent, live.get(torrent["hash"]))

    def follow_one(self, torrent, now):
        if now is None:
            self.fail(torrent, "The torrent client lost this download. Add it again.")
        elif now["error"] == 3:
            self.fail(torrent, f"The download stopped: {now['error_string']}")
        elif torrent["state"] == "finding":
            if now["metadata_percent_complete"] >= 1 and now["files"]:
                self.choose(torrent, now)
            elif (torrent["age"] or 0) > FIND_MINUTES * 60:
                self.fail(torrent, "No one is sharing this torrent right now.")
            else:
                self.update(torrent, peers=now["peers_connected"])
        else:
            size, left = now["size_when_done"], now["left_until_done"]
            self.update(torrent, done_bytes=size - left, size_bytes=size,
                        rate=now["rate_download"], peers=now["peers_connected"])
            if size and left == 0:
                self.hand_over(torrent, now)

    def choose(self, torrent, now):
        """The file list has arrived. A film goes ahead by itself. If there is more to choose from,
        nothing is downloaded until the host has said which files to get."""
        try:
            videos, ask = contents.offer(now["name"], now["files"])
        except contents.NothingToWatch as problem:
            return self.fail(torrent, problem)
        for video in videos:
            video.update({part: clean(video[part], 200) for part in ("title", "label", "group")})
        self.update(torrent, name=clean(now["name"], 200), files=Jsonb(videos))
        if ask:
            self.client.call("torrent_stop", ids=[torrent["hash"]])
            return self.update(torrent, state="choosing", peers=0)
        problem = self.fetch(torrent, now, [v for v in videos if not v["extra"]])
        if problem:
            self.fail(torrent, problem)

    def answered(self, torrent):
        row = self.db.execute("SELECT files, picked FROM torrents WHERE id = %s", (torrent["id"],)).fetchone()
        found = self.client.call("torrent_get", ids=[torrent["hash"]], fields=FIELDS)["torrents"]
        if not found:
            return self.fail(torrent, "The torrent client lost this download. Add it again.")
        problem = self.fetch(torrent, found[0], [v for v in row["files"] if v["n"] in row["picked"]])
        if problem:                         # ask again, and say why
            self.update(torrent, picked=None, error=problem)

    def fetch(self, torrent, now, videos):
        """Download these and their subtitles, and nothing else. Returns what is in the way, if
        anything is."""
        files = now["files"]
        wanted = {n for video in videos for n in (video["n"], *video["subs"])}
        if not wanted:
            return "Choose at least one video."
        size = sum(files[n]["length"] for n in wanted)
        need = max(size, disk.need([(v["size"], v.get("kept", v["size"])) for v in videos]))
        left = disk.left(self.db.execute(disk.PROMISED).fetchone()["n"])
        if need > left:
            return (f"Not enough disk space. This needs {disk.size(need)} while it is made playable, "
                    f"and {disk.size(left)} is left.")
        unwanted = sorted(set(range(len(files))) - wanted)
        if unwanted:
            self.client.call("torrent_set", ids=[torrent["hash"]], files_unwanted=unwanted)
        self.client.call("torrent_start", ids=[torrent["hash"]])
        self.update(torrent, state="downloading", size_bytes=size, need_bytes=need, error=None,
                    picked=Jsonb([video["n"] for video in videos]))
        return None

    def hand_over(self, torrent, now):
        """Every wanted piece has passed its hash check. Stop sharing and queue conversions."""
        self.client.call("torrent_stop", ids=[torrent["hash"]])
        row = self.db.execute("SELECT files, picked FROM torrents WHERE id = %s", (torrent["id"],)).fetchone()
        videos = [v for v in row["files"] if v["n"] in row["picked"]]

        def path(n):
            return clean(f"{torrent['id']}/{now['files'][n]['name']}", 4000)

        with self.db.transaction():
            for position, video in enumerate(videos):
                self.db.execute(
                    "INSERT INTO media (torrent_id, title, source, source_subs, position) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (torrent["id"], video["title"], path(video["n"]), Jsonb([path(n) for n in video["subs"]]), position))
            self.update(torrent, state="converting", rate=0, peers=0)
        log("torrent", torrent["id"], "downloaded,", len(videos), "video(s)")

    def finish(self, converting):
        """Once every video is dealt with, delete what is left of the download."""
        for torrent in converting:
            waiting = self.db.execute("SELECT source, progress FROM media WHERE torrent_id = %s "
                                      "AND state IN ('waiting', 'converting')", (torrent["id"],)).fetchall()
            if not waiting:
                self.discard(torrent)
                self.db.execute("DELETE FROM torrents WHERE id = %s", (torrent["id"],))
                log("torrent", torrent["id"], "finished, original deleted")
                continue
            here = [(row["source"], original_size(row["source"]), row["progress"]) for row in waiting]
            need = torrent["size_bytes"] + disk.to_come([(size, disk.kept(name, size), done) for name, size, done in here])
            if need != torrent["need_bytes"]:
                self.update(torrent, need_bytes=need)

    def sweep(self, known):
        """Deleting files leaves empty folders behind."""
        for name in set(os.listdir(INCOMING)) - known:
            for folder, _, _ in os.walk(os.path.join(INCOMING, name), topdown=False):
                try:
                    os.rmdir(folder)
                except OSError:
                    pass

    def remove_media(self):
        for row in self.db.execute("SELECT id::text, source FROM media WHERE remove "
                                   "AND state <> 'converting'").fetchall():
            shutil.rmtree(os.path.join(LIBRARY, row["id"]), ignore_errors=True)
            delete_original(row["source"])
            self.db.execute("DELETE FROM media WHERE id = %s", (row["id"],))


class Conversions:
    """Makes films playable, each in a fresh sandbox.

    Two of these run side by side. Converting a picture keeps every core busy for a long time, so
    the first takes one film after another. The quick one only takes films whose picture can stay
    as it is. Those need seconds or minutes, and this way never wait behind a long conversion.
    """

    wants = {}                       # media id -> bytes it turned out to need, after the disk filled up

    def __init__(self, quick=False):
        self.quick, self.db, self.current = quick, connect(), None

    def run_forever(self):
        while True:
            try:
                if self.current:            # the database went away in the middle of this one
                    self.put_back("id = %s", self.current)
                    self.current = None
                row = self.next()
                if row:
                    self.current = row["id"]
                    went = self.convert(row)
                    self.current = None
                    if went:
                        continue
                    time.sleep(10)
            except psycopg.OperationalError:
                log("reconnecting to the database")
                time.sleep(5)
                self.db = connect()
            except Exception:
                traceback.print_exc()
                time.sleep(5)
            time.sleep(1)

    def put_back(self, which="true", *values):
        """What was interrupted goes back in line."""
        for row in self.db.execute("UPDATE media SET state = 'waiting', progress = 0 WHERE state = 'converting' "
                                   f"AND {which} RETURNING id::text", values).fetchall():
            shutil.rmtree(os.path.join(WORK, row["id"]), ignore_errors=True)

    def next(self):
        return self.db.execute(
            "UPDATE media SET state = 'converting', began_at = now(), error = NULL WHERE id = ("
            "SELECT id FROM media WHERE state = 'waiting' AND NOT remove AND NOT (slow AND %s) "
            "ORDER BY added_at, position LIMIT 1 FOR UPDATE SKIP LOCKED) "
            "RETURNING id::text, source, source_subs", (self.quick,)).fetchone()

    def convert(self, media):
        """Returns False if there is no room for it now."""
        wants = self.wants.get(media["id"]) or disk.kept(media["source"], original_size(media["source"]))
        try:
            result = self.in_sandbox(media) if disk.free() > wants + disk.SPARE // 2 else {"full": True}
        except (OSError, ValueError, KeyError, TypeError):
            traceback.print_exc()
            result = {"failed": "The converter stopped unexpectedly. Remove this and add it again."}
        if "later" in result:
            self.db.execute("UPDATE media SET state = 'waiting', slow = true WHERE id = %s", (media["id"],))
            return True
        if "full" in result:
            shutil.rmtree(os.path.join(WORK, media["id"]), ignore_errors=True)
            self.db.execute("UPDATE media SET state = 'waiting', progress = 0, error = %s WHERE id = %s",
                            ("Downloaded, and waiting for disk space. Remove something to go on", media["id"]))
            return False
        if "failed" not in result:
            try:
                self.publish(media["id"], result)
                delete_original(media["source"])
                log("media", media["id"], "ready,", result["method"])
                return True
            except (OSError, ValueError, KeyError, TypeError):
                traceback.print_exc()
                result = {"failed": "The converted file did not pass its final check."}
        shutil.rmtree(os.path.join(WORK, media["id"]), ignore_errors=True)
        self.db.execute("UPDATE media SET state = 'failed', error = %s WHERE id = %s",
                        (clean(result["failed"], 500), media["id"]))
        log("media", media["id"], "failed")
        return True

    def in_sandbox(self, media):
        pages = [subtitles.describe("", os.path.splitext(os.path.basename(path))[0])[0]
                 for path in media["source_subs"]]
        job = {"source": media["source"], "out": media["id"], "only_quick": self.quick,
               "subs": [{"path": path, "page": subtitles.CODE_PAGES.get(code, "cp1252")}
                        for path, code in zip(media["source_subs"], pages)],
               "settings": {"max_height": int(CONF["MAX_HEIGHT"]),
                            "max_copy_mbps": float(CONF["MAX_COPY_MBPS"]),
                            "always_reencode": CONF["ALWAYS_REENCODE"] == "1",
                            "audio_lang": CONF["AUDIO_LANG"]}}
        result, told = {"failed": "The converter stopped unexpectedly. Remove this and add it again."}, 0
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as box:
            box.connect(f"{RUN}/mediabox.sock")
            box.sendall(json.dumps(job).encode() + b"\n")
            for line in box.makefile("rb"):      # ends when the sandbox has exited
                message = json.loads(line)
                if "done" in message:
                    result = message["done"]
                elif "later" in message:
                    result = message
                elif "failed" in message:
                    result = {"failed": message["failed"]}
                elif time.monotonic() - told > 1:
                    told = time.monotonic()
                    row = self.db.execute(
                        "UPDATE media SET progress = %s WHERE id = %s RETURNING remove",
                        (min(1.0, max(0.0, float(message["progress"]))), media["id"])).fetchone()
                    if row["remove"]:
                        return {"failed": "Removed."}
                    if disk.free() < disk.SPARE // 4:      # the database is on this disk too
                        here = os.path.getsize(os.path.join(WORK, media["id"], "video.mp4"))
                        self.wants[media["id"]] = int(1.2 * here / max(0.01, float(message["progress"])))
                        return {"full": True}
        return result

    def publish(self, media_id, result):
        """Check the sandbox's folder as if it were hostile, then move it into the library."""
        folder = os.path.join(WORK, media_id)
        tracks = {int(s["n"]): (str(s["lang"]), str(s["label"])) for s in result["subs"][:90]}
        expected = {"video.mp4", "poster.jpg"} | {f"sub-{n}.vtt" for n in tracks}
        if set(os.listdir(folder)) != expected:
            raise ValueError("unexpected files from the converter")
        for name in expected:
            info = os.lstat(os.path.join(folder, name))
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_size:
                raise ValueError(f"{name} is not a plain file")
        method = "copied" if result["method"] == "copied" else "converted"
        size = os.lstat(os.path.join(folder, "video.mp4")).st_size
        length = float(result["duration"])
        quiet = [float(moment) for moment in result["quiet"][:100] if 0 < float(moment) < length]
        subs = self.vet_subtitles(folder, tracks, length)
        os.rename(folder, os.path.join(LIBRARY, media_id))
        self.db.execute(
            "UPDATE media SET state = 'ready', progress = 1, duration = %s, width = %s, height = %s, "
            "size_bytes = %s, subs = %s, quiet = %s, method = %s WHERE id = %s",
            (length, int(result["width"]), int(result["height"]), size,
             Jsonb(subs), Jsonb(quiet), method, media_id))

    def vet_subtitles(self, folder, tracks, length):
        """Write each subtitle file again from its bare words, or drop it. See subtitles.py."""
        kept = []
        for n, (language, words) in tracks.items():
            path = os.path.join(folder, f"sub-{n}.vtt")
            with open(path, encoding="utf-8", errors="replace") as handle:
                text = subtitles.vet(handle.read(4 << 20), length)
            os.unlink(path)
            if text:
                with open(path, "x", encoding="utf-8") as handle:
                    handle.write(text)
                os.chmod(path, 0o644)        # nginx reads it. Only nginx can enter the library
                code, label = subtitles.describe(language, words)
                kept.append({"n": n, "lang": code, "label": label})
        return list(subtitles.menu(kept))


def or_exit(function):
    """If one loop dies, stop the whole process so systemd starts a clean one."""
    try:
        function()
    except BaseException:
        traceback.print_exc()
    os._exit(1)


def main():
    downloads, lanes = Downloads(), [Conversions(), Conversions(quick=True)]
    lanes[0].put_back()
    for name in os.listdir(WORK):
        shutil.rmtree(os.path.join(WORK, name), ignore_errors=True)
    for lane in lanes:
        threading.Thread(target=or_exit, args=(lane.run_forever,), daemon=True).start()
    log("worker ready")
    or_exit(downloads.run_forever)
