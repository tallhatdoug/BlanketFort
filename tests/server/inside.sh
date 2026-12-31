#!/bin/bash
# The part of run.sh that happens on the new server, as root.
set -euo pipefail         # no "| grep -q", see install.sh
cd "$(dirname "$0")"

say() { printf '\n== %s\n' "$*"; }
fail() { printf 'FAILED: %s\n' "$*"; exit 1; }
field() { python3 -c 'import functools, json, sys
print(functools.reduce(lambda part, key: part[key], sys.argv[1:], json.load(sys.stdin)))' "$@"; }
# The address may only work from outside. The certificate is a stand-in.
web() { curl -ks --connect-to '::127.0.0.1:' "$@"; }

tests() {
    say "The other tests, with this system's own versions"
    dpkg-query -W -f '${Package} ${Version}\n' ffmpeg nginx postgresql transmission-daemon python3 python3-psycopg python3-acme systemd
    (cd ../.. && python3 -m unittest discover tests)
}

# Someone on the internet who shares two films and a show. It is another network on the same machine.
world() {
    local films=/srv/world/films a b show=Harbour.Lights.S01.1080p.WEB.x264-GRP
    [ ! -e /run/netns/world ] || return 0
    ip netns add world
    ip link add world0 type veth peer name world1 netns world
    ip addr add 203.0.113.1/24 dev world0; ip link set world0 up
    ip -n world addr add 203.0.113.2/24 dev world1; ip -n world link set world1 up; ip -n world link set lo up
    a=$films/The.Long.Day.1998.1080p.BluRay.x264-GRP b=$films/www.Site.com_-_Small.Sky.2021.1080p.WEB.x265.10bit-GRP
    if [ ! -d $films ]; then
        mkdir -p "$a" "$b" "$films/$show" /srv/world/added
        local clip=(ffmpeg -nostdin -v error -f lavfi -i testsrc2=size=640x360:rate=24:duration=20 -f lavfi -i sine=frequency=330:duration=20)
        "${clip[@]}" -c:v libx264 -preset veryfast -pix_fmt yuv420p -c:a aac "$a/film.mkv"
        "${clip[@]}" -c:v libx265 -preset ultrafast -x265-params log-level=none -pix_fmt yuv420p10le -c:a ac3 "$b/film.mkv"
        printf '1\n00:00:01,000 --> 00:00:04,000\nGood evening.\n' >"$a/film.eng.srt"
        echo "Visit our site" >"$a/READ ME.txt"
        for n in 1 2; do cp "$a/film.mkv" "$films/$show/Harbour.Lights.S01E0$n.1080p.WEB.x264-GRP.mkv"; done
        cp "$a/film.mkv" "$films/$show/e03.mkv"
        for film in "$a" "$b" "$films/$show"; do python3 world.py make "$film" "/srv/world/added/$(basename "$film").torrent" http://203.0.113.2:6969/announce; done
        cp -r /srv/world/added /srv/world/torrents
    fi
    mkdir -p /srv/world/config
    printf '{"download_dir": "%s", "watch_dir_enabled": true, "watch_dir": "/srv/world/added", "rpc_enabled": false, "dht_enabled": false, "start_added_torrents": true}' "$films" >/srv/world/config/settings.json
    systemd-run -q --unit=world-tracker -p NetworkNamespacePath=/run/netns/world python3 "$PWD/world.py" track 203.0.113.2
    systemd-run -q --unit=world-seeder -p NetworkNamespacePath=/run/netns/world -p AppArmorProfile=unconfined \
        transmission-daemon -f --config-dir /srv/world/config
}

evening() {
    say "Is everything running?"; fort status
    world
    say "Two films and a show, from three torrents"
    for torrent in /srv/world/torrents/*; do timeout 600 fort add "$torrent" --wait | tr '\r' '\n' | tail -n 1; done
    fort list
    fort list | grep '  The Long Day (1998)' >/dev/null || fail "the first film is missing"
    fort list | grep '  Small Sky (2021)' >/dev/null || fail "the second film is missing"
    fort list | grep 'Harbour Lights' >/dev/null || fail "the show is missing"
    watch_them
}

# After an upgrade: the library, and the room that somebody was in all along.
kept() {
    say "Is everything still there?"
    fort status
    fort list
    [ "$(fort list | grep -c '  The Long Day (1998)\|  Small Sky (2021)\|Harbour Lights, 3 episodes')" = 3 ] || fail "something is gone from the library"
    fort list "harbour lights" | grep "Harbour Lights S01E03" >/dev/null || fail "the third episode kept the name that the earlier version gave it"
    web -f -b /tmp/ana "$(cat /tmp/room)/film" | field film title || fail "Ana is no longer in her room"
    watch_them
}

# Somebody puts on the first episode, and then nobody touches anything.
plays_on() {
    local site code room title reads
    say "One episode after another"
    [ "$(cat /proc/sys/net/ipv4/tcp_notsent_lowat)" = 131072 ] || fail "film can pile up in front of everything else"
    [ "$(cat /proc/sys/net/ipv4/tcp_congestion_control)" = bbr ] || fail "a lost packet slows a film down"
    site=$(fort link "long day") site=${site%%/s/*}
    ask() { web -f -b /tmp/host -c /tmp/host -H "Origin: $site" -H 'Content-Type: application/json' -d "$2" "$site/api/$1"; }
    code=$(fort room "harbour lights" | grep -o '#[A-Z0-9]*' | tr -d '#')
    ask enter "{\"code\": \"$(fort hostcode)\"}" | grep host >/dev/null || fail "the host code does not work"
    room=$(ask enter "{\"code\": \"$code\", \"name\": \"Kim\"}" | field room)
    reads=$(web -f -b /tmp/host "$site/api/rooms/$room" | field reads)
    web -N --max-time 90 "$site$reads/events" >/tmp/events 2>/dev/null &      # it needs an audience. That one shows no cookie
    sleep 1
    ask "rooms/$room/control" '{"do": "play"}' >/dev/null
    ask "rooms/$room/control" '{"do": "seek", "to": 17}' >/dev/null
    for _ in $(seq 45); do
        title=$(web -f -b /tmp/host "$site/api/rooms/$room/film" | field film title)
        [ "$title" = "Harbour Lights S01E01" ] || break
        sleep 1
    done
    [ "$title" = "Harbour Lights S01E02" ] || fail "after the first episode came \"$title\""
    grep -q '"starts": [0-9]' /tmp/events || fail "there was no countdown"
    echo "$title came by itself."
    say "The same message, sent three times"
    for _ in 1 2 3; do ask "rooms/$room/chat" '{"say": "Good evening", "key": "once-and-only-once"}'; done
    sleep 1
    [ "$(grep -c 'Good evening' /tmp/events)" = 1 ] || fail "it was said $(grep -c 'Good evening' /tmp/events) times"
}

watch_them() {
    local link site room code
    say "Watching"
    link=$(fort link "long day") site=${link%%/s/*}
    web -f -r 0-99 "$link" | grep -a ftyp >/dev/null || fail "the stream link does not play"
    code=$(fort room "small sky" | grep -o '#[A-Z0-9]*' | tr -d '#')
    room=$(web -f -c /tmp/ana -H "Origin: $site" -H 'Content-Type: application/json' -d "{\"code\": \"$code\", \"name\": \"Ana\"}" "$site/api/enter" | field room)
    echo "$site/api/rooms/$room" >/tmp/room
    film=$(web -f -b /tmp/ana "$site/api/rooms/$room/film" | field film src)
    web -f -o /tmp/film.mp4 "$site$film"
    ffprobe -v error -show_entries stream=codec_name,pix_fmt -of csv=p=0 /tmp/film.mp4
    ffprobe -v error -show_entries stream=codec_name -of csv=p=0 /tmp/film.mp4 | grep h264 >/dev/null || fail "the film in the room is not H.264"
    [ "$(web -o /dev/null -w '%{http_code}' "$site/api/library")" = 401 ] || fail "a stranger can see the library"
    web -o /dev/null -w 'plain http: %{http_code} to %{redirect_url}\n' "http${site#https}/api/library" | tee /dev/stderr | grep "301 to https" >/dev/null || fail "plain http is not sent on to https"
    echo "It plays."
}

permissions() {
    local site
    say "Who may do what"
    site=$(fort link "long day") site=${site%%/s/*}
    python3 permissions.py "$site" "$(fort hostcode)" || fail "somebody could do more or less than they may"
}

back() {
    say "Is everything back?"
    for _ in $(seq 60); do if fort status >/dev/null 2>&1; then break; fi; sleep 2; done
    fort status
    watch_them
}

empty() {
    say "Is it empty?"
    ! fort status || fail "it still runs"
    [ -z "$(ls -A /srv/blanketfort 2>/dev/null)" ] || fail "something is left"
}

gone() {
    say "What is left"
    local left
    left=$(ls -d /srv/blanketfort /opt/blanketfort /etc/blanketfort /run/blanketfort /var/lib/blanketfort.vault 2>/dev/null || true
        find / -xdev -name '*blanketfort*' -not -path '/proc/*' -not -path '/root/source/*' 2>/dev/null || true
        getent passwd | grep blanketfort || true
        nft list tables | grep blanketfort || true
        systemctl list-unit-files 'blanketfort*' --no-legend || true)
    [ -z "$left" ] || fail "$left"
    echo "Nothing."
}

"$1"
