"""The `fort` command. Talks to the running web app over its Unix socket, as root."""

import argparse
import os
import re
import subprocess
import sys
import time

from . import scgi, vpn
from .config import CONF, RUN, STATE
from .disk import free, size

HOME = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def site():
    host = CONF["HOST"]
    return f"https://[{host}]" if ":" in host else f"https://{host}"


def api(method, path, payload=None, **options):
    try:
        status, data = scgi.call(f"{RUN}/web.sock", method, path,
                                 payload if method == "GET" else payload or {}, **options)
    except (FileNotFoundError, ConnectionError):
        if not os.path.isdir(f"{STATE}/library"):
            sys.exit("Nothing is installed here now. If this server restarted in ephemeral mode, its "
                     "data is gone for good. Run deploy.sh to start again.")
        sys.exit("The web app is not running. See: sudo fort status")
    except OSError as error:
        sys.exit(f"Could not reach the web app: {error}")
    if status >= 400:
        sys.exit(data.get("error") or f"The web app answered {status}.")
    return data


def runtime(seconds):
    minutes = max(1, round(seconds / 60))
    return f"{minutes // 60}:{minutes % 60:02d}"


def films():
    return api("GET", "/api/library")["films"]


def matching(rows, wanted):
    """By the start of its id, or by part of its title."""
    return [r for r in rows if r["id"].startswith(wanted.lower())] or [
        r for r in rows if wanted.lower() in f"{r.get('title') or ''}\n{r.get('name') or ''}".lower()]


def pick(rows, wanted, kind="title", episodes=False):
    """What someone means. That is one row, or with `episodes` also several from the same show."""
    found = matching(rows, wanted)
    if len(found) == 1 or (episodes and found and found[0].get("show") and len({r.get("show") for r in found}) == 1):
        return found if episodes else found[0]
    if not found:
        sys.exit(f"No {kind} matches \"{wanted}\". See: sudo fort list")
    sys.exit(f"\"{wanted}\" matches {len(found)}. Use the short code from: sudo fort list '{wanted}'")


def count(n, thing):
    return f"{n} {thing}" if n == 1 else f"{n} {thing}s"


def news(queue):
    """One line for each thing still on its way."""
    lines = []
    for t in queue["torrents"]:
        percent = 100 * t["done"] // t["size"] if t["size"] else 0
        words = {"queued": "waiting for a free slot", "finding": f"looking for peers ({t['peers']} so far)",
                 "choosing": f"holds {t['videos']} videos. Choose with: sudo fort choose {t['id'][:6]}",
                 "starting": "starting", "downloading": f"{percent}%, {size(t['rate'])}/s, {t['peers']} peers",
                 "failed": f"failed: {t['error']}"}.get(t["state"])
        if words:
            lines.append((t["id"][:6], t["name"], words))
    for m in queue["media"]:
        words = {"waiting": m["error"] or "downloaded, waiting to be converted",
                 "converting": f"converting, {100 * m['progress']:.0f}%",
                 "failed": f"failed: {m['error']}"}[m["state"]]
        lines.append((m["id"][:6], m["title"], words))
    return lines


def ranges(numbers):
    """[1, 2, 3, 7] as "1-3,7"."""
    runs = []
    for number in numbers:
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return ",".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def numbers_in(text, most):
    """The other way round. "all" is everything."""
    if text.strip().lower() == "all":
        return list(range(1, most + 1))
    found = set()
    for part in text.replace(" ", "").split(","):
        first, last = (re.fullmatch(r"(\d{1,4})(?:-(\d{1,4}))?", part) or sys.exit(
            f"\"{part}\" is not a number from the list. For example: 1-3,7")).groups()
        ends = sorted((int(first), int(last or first)))
        found.update(range(ends[0], ends[1] + 1))
    if not all(1 <= n <= most for n in found):
        sys.exit(f"The list goes from 1 to {most}.")
    return sorted(found)


def choose(torrent, which=""):
    """Answer for a torrent with more than one video in it. Without anyone to ask, take the films
    or episodes and leave the extras."""
    files = api("GET", f"/api/torrents/{torrent}/files")["files"]
    usual = [n for n, file in enumerate(files, 1) if not file["extra"]]
    if not which and sys.stdin.isatty():
        group = None
        for number, file in enumerate(files, 1):
            if file["group"] != group:
                group = file["group"]
                print(f"\n{group}" if group else "")
            print(f"{number:5}  {size(file['size']):>8}  {file['label']}")
        which = input(f"\nWhich ones? For example 1-3,7 or all [{ranges(usual)}]: ")
    numbers = numbers_in(which, len(files)) if which.strip() else usual
    api("POST", f"/api/torrents/{torrent}/pick", {"files": [files[n - 1]["n"] for n in numbers]})
    print(f"Getting {len(numbers)} of {len(files)}, {size(sum(files[n - 1]['size'] for n in numbers))}.")


def do_choose(options):
    waiting = [t for t in api("GET", "/api/queue")["torrents"] if t["state"] == "choosing"]
    choose(pick(waiting, options.download, "waiting download")["id"], ",".join(options.numbers))


def do_add(options):
    if os.path.isfile(options.link):
        with open(options.link, "rb") as handle:
            added = api("POST", "/api/torrents", raw=handle.read(), content_type="application/x-bittorrent")
    else:
        added = api("POST", "/api/torrents", {"link": options.link})
    print(f"Added {added['name']} ({added['id'][:6]}).")
    if not options.wait:
        print(f"If it holds more than one video, it waits for you: sudo fort choose {added['id'][:6]}")
        return
    seen, wide = set(), 0
    while True:
        queue = api("GET", "/api/queue")
        mine = [t for t in queue["torrents"] if t["id"] == added["id"]]
        parts = [m for m in queue["media"] if m["torrent"] == added["id"]]
        seen |= {m["id"] for m in parts}
        for row in mine + parts:
            if row["state"] == "failed":
                sys.exit(f"\n{row['error']}")
        if not mine:
            break
        if mine[0]["state"] == "choosing":
            print("\r" + " ".ljust(wide) + "\r", end="")
            if mine[0]["error"]:
                print(mine[0]["error"])
                if not sys.stdin.isatty():
                    sys.exit(1)
            choose(added["id"])
            continue
        waiting = [m for m in parts if m["state"] == "waiting"]
        line = "; ".join(f"{name}: {words}" for _, name, words in news(
            {"torrents": mine, "media": [m for m in parts if m not in waiting] or waiting[:1]}))
        if len(waiting) > 1:
            line += f"; {len(waiting)} more waiting"
        print("\r" + line.ljust(wide), end="", flush=True)
        wide = len(line)
        time.sleep(1)
    print("\r" + " ".ljust(wide) + "\r", end="")
    for film in films():
        if film["id"] in seen:
            print(f"Ready: {film['title']} ({film['id'][:6]})")


def do_list(options):
    if options.title:
        for film in matching(films(), options.title):
            print(line_of(film))
        return
    waiting, ready = news(api("GET", "/api/queue")), films()
    for short, name, words in waiting:
        print(f"{short}  {name}\n        {words}")
    if waiting and ready:
        print()
    shows = {}
    for film in ready:
        shows.setdefault(film["show"] or film["id"], []).append(film)
    for some in shows.values():
        if len(some) == 1:
            print(line_of(some[0]))
        else:
            print(f"  show        {some[0]['show']}, {count(len(some), 'episode')}  ({size(sum(f['size'] for f in some))})")
    if len(shows) < len(ready):
        print("\nThe episodes of a show: sudo fort list 'part of its name'")
    if not waiting and not ready:
        print("The library is empty. Add something with: sudo fort add 'magnet:?...'")


def line_of(film):
    return f"{film['id'][:6]}  {runtime(film['duration'])}  {film['title']}  ({size(film['size'])})"


def do_rename(options):
    some = pick(films(), options.film, episodes=True)
    if len(some) == 1:
        api("POST", f"/api/media/{some[0]['id']}/rename", {"title": options.title})
    elif options.film.lower() in some[0]["show"].lower():
        api("POST", "/api/shows/rename", {"ids": [film["id"] for film in some], "name": options.title})
    else:
        sys.exit(f"\"{options.film}\" matches {len(some)}. Use the short code from: sudo fort list '{options.film}'")
    print(f"{some[0]['title'] if len(some) == 1 else some[0]['show']} is now called {options.title}.")


def do_remove(options):
    queue = api("GET", "/api/queue")
    rows = [dict(r, kind="media") for r in films() + queue["media"]]
    rows += [dict(r, kind="torrents") for r in queue["torrents"] if r["state"] != "converting"]
    some = pick(rows, options.film, episodes=True)
    if len(some) == 1:
        api("POST", f"/api/{some[0]['kind']}/{some[0]['id']}/remove")
        print(f"Removed {some[0].get('title') or some[0]['name']}.")
        return
    what = f"{len(some)} episodes of {some[0]['show']}"
    if not options.yes and not (sys.stdin.isatty() and input(f"Remove {what}? [y/N] ").lower().startswith("y")):
        sys.exit(f"Nothing was removed. To remove all {what} without a question, add --yes.")
    api("POST", "/api/shows/remove", {"ids": [film["id"] for film in some]})
    print(f"Removed {what}.")


def do_link(options):
    film = pick(films(), options.film)
    made = api("POST", f"/api/media/{film['id']}/link", {"hours": options.hours})
    print(site() + made["path"])


def do_room(options):
    film = pick(films(), options.film, episodes=True)[0] if options.film else None       # of a show, the first
    made = api("POST", "/api/rooms", {"media": film and film["id"], "name": options.name})
    print(f"{site()}/room#{made['code']}\n" + (f"It starts with {film['title']}. " if film else "") +
          "Send this link to everyone. Open it while signed in as the host to run the room.")


def room_name(room):
    return room["name"] or room["title"] or "Screening room"


def do_rooms(_options):
    rooms = api("GET", "/api/rooms")["rooms"]
    for room in rooms:
        print(f"{room['id'][:6]}  {room_name(room)}, {room['people']} here\n"
              f"        {site()}/room#{room['code']}")
    if not rooms:
        print("No rooms are open.")


def do_close(options):
    room = pick(api("GET", "/api/rooms")["rooms"], options.room, "room")
    api("POST", f"/api/rooms/{room['id']}/close")
    print(f"Closed {room_name(room)}.")


def do_invite(options):
    made = api("POST", "/api/invites", {"label": options.label, "cohost": options.cohost})
    print(f"{site()}/#{made['code']}\n" + ("Whoever opens this link first becomes a co-host: they can add and remove titles and open rooms."
          if options.cohost else "Whoever has this link can browse and watch the whole library."))


def do_public(options):
    api("POST", "/api/public", {"on": options.state == "on"})
    print("Anyone with the address can now browse and watch." if options.state == "on"
          else "A code is needed again. Stream links made before now have stopped working.")


def do_hostcode(_options):
    print(api("POST", "/api/hostcode")["code"])


def service(name):
    done = subprocess.run(["systemctl", "is-active", name], capture_output=True, text=True, check=False)
    return done.stdout.strip()


def do_status(_options):
    if not os.path.isdir(f"{STATE}/library"):
        api("GET", "/api/me")
    names = {"Website": "nginx", "Web app": "blanketfort-web", "Worker": "blanketfort-worker",
             "Torrent client": "blanketfort-torrent", "Database": CONF.get("POSTGRES_UNIT", "postgresql")}
    if vpn.load():
        names["VPN"] = "blanketfort-vpn"
    broken = {label: state for label, unit in names.items() if (state := service(unit)) != "active"}
    print(f"{site()}  ({CONF['MODE']})")
    for label, state in broken.items():
        print(f"{label} is {state}. See: journalctl -u {names[label]}")
    if not broken:
        print("Everything is running.")
    vpn.do_status(None)
    shown = subprocess.run(["openssl", "x509", "-in", f"{STATE}/tls/fullchain.pem", "-noout", "-enddate",
                            "-issuer"], capture_output=True, text=True, check=False).stdout
    if "Blanketfort stand-in" in shown:
        print("The certificate is a self-signed stand-in, so browsers show a warning. "
              "To try Let's Encrypt again: sudo systemctl start blanketfort-tls")
    elif found := re.search(r"notAfter=(.+)", shown):
        print(f"The certificate is valid until {found[1]} and renews by itself.")
    if "Web app" not in broken and "Database" not in broken:
        print(f"There is room for about {size(api('GET', '/api/queue')['disk']['left'] / 2)} more. {size(free())} of the disk "
              "is free, but a film needs twice its size until it is playable.")
    if os.path.exists("/run/reboot-required"):
        print("A system update wants a restart." + (" In ephemeral mode that erases everything."
                                                   if CONF["MODE"] == "ephemeral" else ""))
    sys.exit(1 if broken else 0)


def do_domain(options):
    if not options.name:
        sys.exit(f"The site is at {site()}. To move it: sudo fort domain cinema.example.org")
    os.execv(f"{HOME}/install.sh", ["install.sh", "--host", options.name])


def do_logs(_options):
    os.execvp("journalctl", ["journalctl", "-f", "-n", "50", "-u", "blanketfort-*", "-u", "nginx"])


def do_destroy(options):
    os.execv(f"{HOME}/system/destroy.sh", ["destroy.sh"] + (["--yes"] if options.yes else []))


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "vpn":
        need_root()
        return vpn.command(sys.argv[2:])
    parser = argparse.ArgumentParser(
        prog=os.path.basename(sys.argv[0]), description="A cinema on a server you can throw away.",
        epilog="Titles and rooms can be named by their short code or by part of their name.")
    actions = parser.add_subparsers(dest="action", metavar="COMMAND")

    def action(name, function, words, *arguments, was=()):
        sub = actions.add_parser(name, help=words, description=words, aliases=was)
        sub.set_defaults(run=function)
        for flags, details in arguments:
            sub.add_argument(*flags, **details)

    film = (["film"], {"metavar": "title", "help": "short code or part of the title"})
    show = (["film"], {"metavar": "title", "help": "short code, part of the title, or the name of a show"})
    action("status", do_status, "is everything running?")
    action("add", do_add, "add a magnet link, .torrent address or .torrent file",
           (["link"], {}), (["--wait"], {"action": "store_true", "help": "stay until it is ready to watch"}))
    action("choose", do_choose, "say which videos to get, when a torrent holds more than one",
           (["download"], {"help": "short code or part of the name"}),
           (["numbers"], {"nargs": "*", "help": "for example 1-3,7 or all. Left out, it shows the list and asks"}))
    action("list", do_list, "downloads in progress and the library",
           (["title"], {"nargs": "?", "help": "part of a title or show, to see just those"}))
    action("rename", do_rename, "change a title, or the name of a show", show, (["title"], {"metavar": "new"}))
    action("remove", do_remove, "delete a title or a show, or stop a download", show,
           (["--yes"], {"action": "store_true", "help": "do not ask"}))
    action("link", do_link, "make a raw stream link for mpv, VLC or a TV", film,
           (["--hours"], {"type": int, "default": 12, "help": "how long it works (default 12)"}))
    action("room", do_room, "open a group room and print its link",
           (["film"], {"metavar": "title", "nargs": "?", "help": "what to start with"}), (["--name"], {"default": ""}))
    action("rooms", do_rooms, "list open rooms and their links")
    action("close", do_close, "close a room", (["room"], {}))
    action("invite", do_invite, "make a link that lets someone browse the library",
           (["--cohost"], {"action": "store_true", "help": "also let them add titles and open rooms. Works once"}),
           (["--label"], {"default": "", "help": "a note to yourself"}))
    action("public", do_public, "let anyone watch without a code, or stop that",
           (["state"], {"choices": ["on", "off"]}))
    action("hostcode", do_hostcode, "make a new host code, and sign the host out everywhere", was=["passphrase"])
    action("domain", do_domain, "move the site to your own domain name",
           (["name"], {"nargs": "?", "help": "for example cinema.example.org, or none to go back to the IP address"}))
    action("vpn", None, "send downloads through Mullvad, IVPN or a WireGuard file")
    action("logs", do_logs, "follow the logs")
    action("destroy", do_destroy, "erase everything Blanketfort put on this server",
           (["--yes"], {"action": "store_true", "help": "do not ask"}))
    options = parser.parse_args()
    if not options.action:
        parser.print_help()
        return
    need_root()
    options.run(options)


def need_root():
    if os.geteuid():
        sys.exit("Run this with sudo.")
