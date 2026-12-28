"""Run by apt after every update. Restarts the exposed programs if they still run old code.

Replacing a program's file does not change the copy that is already running. Debian restarts
nginx and Postgres itself, and ffmpeg starts fresh for every film. That leaves these two.
"""

import re
import subprocess
import sys


def main():
    for unit in ("blanketfort-torrent.service", "blanketfort-web.service"):
        shown = subprocess.run(["systemctl", "show", "-P", "MainPID", unit], capture_output=True,
                               text=True, check=False).stdout.strip()
        try:
            with open(f"/proc/{int(shown)}/maps", encoding="utf-8", errors="replace") as handle:
                outdated = re.search(r" /usr/\S+ \(deleted\)$", handle.read(), re.MULTILINE)
        except (OSError, ValueError):
            continue
        if outdated:
            print(f"Restarting {unit}, which was running a replaced file.", file=sys.stderr)
            subprocess.run(["systemctl", "restart", unit], check=False)
