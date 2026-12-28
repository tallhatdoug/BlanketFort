"""Settings from /etc/blanketfort/blanketfort.conf (KEY=value lines, no secrets)."""

import os

PATH = os.environ.get("BLANKETFORT_CONF", "/etc/blanketfort/blanketfort.conf")

DEFAULTS = {
    "MODE": "persistent",         # ephemeral or persistent
    "HOST": "localhost",          # domain name or IP address people open
    "STATE": "/srv/blanketfort",      # everything that must vanish on destroy lives here
    "RUN": "/run/blanketfort",
    "DATABASE": "blanketfort",
    "MAX_HEIGHT": "1080",         # converted video is scaled down to this
    "MAX_COPY_MBPS": "20",        # H.264 above this is converted, so viewers can keep up
    "ALWAYS_REENCODE": "0",       # 1 = never pass an original video stream through
    "AUDIO_LANG": "",             # preferred audio track, for example "eng"
    "ACTIVE_DOWNLOADS": "3",
    "ACME_DIRECTORY": "https://acme-v02.api.letsencrypt.org/directory",
}


def load():
    values = dict(DEFAULTS)
    try:
        with open(PATH, encoding="utf-8") as handle:
            for line in handle:
                name, sep, value = line.strip().partition("=")
                if sep and not name.startswith("#"):
                    values[name.strip()] = value.strip().strip('"')
    except FileNotFoundError:
        pass
    return values


CONF = load()
STATE, RUN = CONF["STATE"], CONF["RUN"]
