#!/bin/bash
# Installs Blanketfort on this server. deploy.sh runs it, here or over SSH.
# Running it again upgrades or repairs an existing install and keeps its library and settings.
set -euo pipefail         # so no "| grep -q" here: it stops reading early, and that can count as a failure
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
STATE=/srv/blanketfort
CONF=/etc/blanketfort/blanketfort.conf
VAULT=/var/lib/blanketfort.vault
LOG=/var/log/blanketfort-install.log
ACME=https://acme-v02.api.letsencrypt.org/directory

usage() {
    cat <<'TEXT'
Options

  --host NAME          your domain name, or another address for this server
                       (default: this server's IP address)
  --ephemeral          keep everything on an encrypted disk that a restart or
                       `sudo fort destroy` erases for good (default)
  --persistent         keep films and settings across restarts
  --vpn WHAT           none, mullvad, ivpn, or a path to a WireGuard file (default: none)
  --vpn-country CC     two-letter country for the VPN server (default: whatever is closest)
  --yes                ask nothing; use defaults for anything not given
  --acme URL           another certificate service, for example Let's Encrypt's test server
  --no-firewall        do not block other incoming ports on this server
  --upgrade-debian     turn Debian 12 into Debian 13 first, without asking
  --anyway             go ahead on another system, or on what looks like someone's own computer

A Mullvad or IVPN account number is asked for when needed. With --yes, pass it in the
BLANKETFORT_VPN_ACCOUNT environment variable instead.

Certificates come from Let's Encrypt. Installing accepts its terms:
https://letsencrypt.org/repository/
TEXT
}

die() { printf '\nStopped: %s\n' "$*" >&2; exit 1; }
step() { printf '%s\n' "$*"; printf '\n=== %s\n' "$*" >>"$LOG"; }
quietly() {
    "$@" >>"$LOG" 2>&1 && return
    printf '\nThe last lines of %s:\n' "$LOG" >&2; tail -n 12 "$LOG" | sed 's/^/    /' >&2
    if journalctl -k --since -10min --no-pager 2>/dev/null | grep 'Out of memory: Killed' >/dev/null; then
        die "this server ran out of memory. Blanketfort needs 2 GB"
    fi
    die "\"$1\" failed. The lines above say why. All of it is in $LOG"
}
ask() { local reply; read -r -p "$1" reply </dev/tty; printf '%s' "${reply:-$2}"; }

# Options

HOST='' MODE='' VPN='' COUNTRY='' YES='' FIREWALL=1 ANYWAY='' UPGRADE=''
while [ $# -gt 0 ]; do
    case $1 in
        --host) HOST=${2:?--host needs a value}; shift ;;
        --ephemeral) MODE=ephemeral ;;
        --persistent) MODE=persistent ;;
        --vpn) VPN=${2:?--vpn needs a value}; shift ;;
        --vpn-country) COUNTRY=${2:?--vpn-country needs a value}; shift ;;
        --acme) ACME=${2:?--acme needs a value}; shift ;;
        --yes) YES=1 ;;
        --no-firewall) FIREWALL='' ;;
        --anyway) ANYWAY=1 ;;
        --upgrade-debian) UPGRADE=1 ;;
        -h | --help) usage; exit ;;
        *) usage >&2; die "there is no option \"$1\"" ;;
    esac
    shift
done

# Can this server run it?

[ "$(id -u)" = 0 ] || die "run this as root: sudo ./deploy.sh"
[ -d /run/systemd/system ] || die "this server does not use systemd"
# shellcheck disable=SC1091
. /etc/os-release
ASKING=''
if [ -z "$YES" ] && { : </dev/tty; } 2>/dev/null; then ASKING=1; fi

# Debian 12's Transmission, nginx and certificate library are too old, and --anyway cannot change
# that. Many providers offer nothing newer, but Debian can be upgraded in place.
UPGRADING=/var/lib/blanketfort-upgrading
if [ "${ID:-}${VERSION_ID:-}" = debian12 ] || [ -e "$UPGRADING" ]; then
    if [ -z "$UPGRADE" ] && [ -n "$ASKING" ]; then
        echo "This server runs Debian 12, which is too old for Blanketfort. It can be upgraded to Debian 13 now."
        echo "That takes 5 to 15 minutes and ends with a restart. Only do this on a server with nothing on it that"
        echo "you would miss. An unfinished Blanketfort is erased first."
        case $(ask "Upgrade to Debian 13? [y/N]: " n) in [Yy]*) UPGRADE=1 ;; esac
    fi
    [ -n "$UPGRADE" ] || die "Blanketfort needs Debian 13 or Ubuntu 26.04. Nothing was changed. To upgrade this server first, add --upgrade-debian"
    [ "$(df --output=avail -B1 / | tail -n 1)" -gt $((2 * 1024 ** 3)) ] || [ -e /etc/blanketfort ] || die "upgrading Debian needs at least 2 GB of free disk space"
    if [ -e /etc/blanketfort ] || [ -e /opt/blanketfort ]; then
        "$HERE/system/destroy.sh" --yes || die "the unfinished Blanketfort could not be erased. Restart the server and run this again"
    fi
    : >"$LOG"; chmod 600 "$LOG"
    touch "$UPGRADING"
    step "Upgrading to Debian 13 (5 to 15 minutes). It goes on even if you lose the connection"
    setsid "$HERE/system/debian13.sh" >>"$LOG" 2>&1 </dev/null &
    wait $! || die "the upgrade did not finish. Run this again to carry on. The details are at the end of $LOG"
    rm "$UPGRADING"
    echo "This server now runs Debian 13 and restarts in a few seconds. Give it a minute, then run the same command again."
    systemd-run --quiet --on-active=5 systemctl reboot
    exit
fi
if [ -z "$ANYWAY" ]; then
    case ${ID:-}${VERSION_ID:-} in
        debian13 | ubuntu26.04) ;;
        *) die "this server runs ${PRETTY_NAME:-an unknown system}. Pick Debian 13 or Ubuntu 26.04 when you create it. Debian 12 also works, because it can be upgraded. To try here regardless, add --anyway" ;;
    esac
    # Blanketfort takes over the web ports and the firewall, and downloads files from strangers.
    if compgen -G '/sys/class/power_supply/BAT*' >/dev/null || systemctl is-active -q display-manager.service; then
        die "this looks like someone's own computer, not a spare server. To set up a server from here: ./deploy.sh root@its-address"
    fi
fi
[ ! -d /etc/marquee ] || die "this server still has Marquee, which is what Blanketfort used to be called. Erase it first: sudo marquee destroy"
: >"$LOG"; chmod 600 "$LOG"
for port in 80 443; do
    owner=$(ss -Hltnp "sport = :$port" | grep -o '"[^"]*"' | sort -u | tr -d '"' | grep -v '^nginx$' || true)
    [ -z "$owner" ] || die "port $port is already used by $owner. Blanketfort needs a server of its own"
done

AGAIN='' WAS=''
if [ -f "$CONF" ] && [ -d "$STATE/library" ]; then
    AGAIN=1
    old() { sed -n "s/^$1=//p" "$CONF"; }
    WAS=$(old HOST); HOST=${HOST:-$WAS}; ACME=$(old ACME_DIRECTORY)
    [ -z "$MODE" ] || [ "$MODE" = "$(old MODE)" ] || die "this server is already set up as $(old MODE). Run \`sudo fort destroy\` first to change that"
    MODE=$(old MODE)
    echo "Blanketfort is already here. This puts the new version in its place. The library, rooms and settings stay."
fi

# Questions

APT=(apt-get -y -q -o DPkg::Lock::Timeout=600 -o Dpkg::Options::=--force-confold)
if ! command -v python3 >/dev/null; then       # nearly every server image has it
    quietly "${APT[@]}" update
    quietly "${APT[@]}" install --no-install-recommends python3
fi

vpn_account() {          # it is as good as a password, so it does not show
    local what
    case $VPN in mullvad) what="Mullvad account number" ;; ivpn) what="IVPN account ID" ;; *) return 0 ;; esac
    read -r -s -p "$what (hidden while you type, used once, not stored): " BLANKETFORT_VPN_ACCOUNT </dev/tty; echo
}

my_ip() {
    local ip outside
    ip=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')
    if [ -z "$ip" ]; then
        ip=$(ip -6 route get 2606:4700::1111 2>/dev/null | sed -n 's/.* src \([0-9a-f:]*\).*/\1/p')
    elif [[ $ip =~ ^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.) ]]; then
        # Behind the provider's address translation. Ask the outside world what we look like.
        outside=$(python3 -c 'import urllib.request as u; print(u.urlopen("https://ipv4.icanhazip.com", timeout=8).read().decode().strip())' 2>/dev/null || true)
        ip=${outside:-$ip}
    fi
    printf '%s' "$ip"
}

domain() { python3 -I "$HERE/app/domain.py" "$@"; }

if [ -z "$WAS" ] || [ "$HOST" != "$WAS" ]; then
    guess=$(my_ip)
    question="Do you have a domain name for this server? Type it, or press Enter to use $guess: "
    [ -n "$guess" ] || question="Which domain name or IP address will people open? "
    while [ -z "$HOST" ] && [ -n "$ASKING" ]; do
        typed=$(ask "$question" none)
        case ${typed,,} in
            none | no | n) HOST=$guess ;;
            yes | y) question="Type it, for example cinema.example.org: " ;;
            *) HOST=$(domain tidy "$typed"); [ -n "$HOST" ] || echo "\"$typed\" is not a complete domain name, such as cinema.example.org." ;;
        esac
    done
    case ${HOST,,} in '' | none) HOST=$guess ;; esac
    typed=$HOST; HOST=$(domain tidy "$typed")
    [ -n "$HOST" ] || die "\"$typed\" is not a domain name or IP address"
    if [[ $HOST =~ [a-z] && $HOST != *:* && -n $guess ]]; then
        until domain check "$HOST" "$guess"; do
            if [ -n "$ASKING" ]; then
                [[ $(ask "Press Enter to check again, or type skip to go on without it: " again) == [Ss]* ]] || continue
            fi
            echo "Until the name leads here, the site has no proper certificate and browsers warn before opening it."
            break
        done
    fi
fi
if [ -z "$AGAIN" ]; then
    if [ -n "$ASKING" ]; then
        if [ -z "$MODE" ]; then
            answer=$(ask "Erase everything for good when this server restarts? [Y/n]: " y)
            case $answer in [Nn]*) MODE=persistent ;; *) MODE=ephemeral ;; esac
        fi
        while [ -z "$VPN" ]; do
            typed=$(ask "VPN for downloads? Type ivpn, mullvad or the path of a WireGuard file, or press Enter for none: " none)
            case ${typed,,} in
                none | no | n) VPN=none ;;
                ivpn | mullvad) VPN=${typed,,} ;;
                *)  # The account number itself is just as clear an answer.
                    number=${typed//[[:space:]]/}
                    if [[ $number =~ ^([iI]-[A-Za-z0-9]{4}(-[A-Za-z0-9]{4}){2}|ivpn[A-Za-z0-9]{8})$ ]]; then VPN=ivpn BLANKETFORT_VPN_ACCOUNT=$number
                    elif [[ $number =~ ^[0-9]{16}$ ]]; then VPN=mullvad BLANKETFORT_VPN_ACCOUNT=$number
                    elif [ -f "$typed" ]; then VPN=$typed
                    else echo "That is not ivpn, mullvad or a file on this server."; fi ;;
            esac
        done
        [ -n "${BLANKETFORT_VPN_ACCOUNT:-}" ] || vpn_account
    fi
    MODE=${MODE:-ephemeral}
fi
VPN=${VPN:-none}
case $VPN in
    none) ;;
    mullvad | ivpn) [ -n "${BLANKETFORT_VPN_ACCOUNT:-}" ] || die "$VPN needs an account number" ;;
    *) VPN=$(readlink -f "$VPN"); [ -f "$VPN" ] || die "there is no WireGuard file at $VPN" ;;
esac
if [[ $HOST == *:* ]]; then URL_HOST="[$HOST]"; else URL_HOST=$HOST; fi
if [[ $HOST == *:* || $HOST =~ ^[0-9.]+$ ]]; then IS_IP=1; else IS_IP=''; fi
if [ "$(awk '/^MemTotal/ {print int($2 / 1024)}' /proc/meminfo)" -lt 1400 ]; then
    echo "Note: this server has less than 2 GB of memory. H.264 films are fine, but converting other formats may fail."
fi

# Packages: all from the system's own archive, so ordinary security updates cover them

step "1/6 Installing packages (a few minutes)"
# A server that was created a minute ago is often still setting itself up.
if command -v cloud-init >/dev/null; then timeout 300 cloud-init status --wait >>"$LOG" 2>&1 || true; fi
if [ "$ID$VERSION_ID" = debian13 ]; then
    # Debian 13's own Transmission has an open hole that lets any peer crash it
    # (CVE-2026-149681). The fixed version is in Debian's backports. Only Transmission comes
    # from there.
    ring=/usr/share/keyrings/debian-archive-keyring.pgp
    [ -f "$ring" ] || ring=${ring%.pgp}.gpg
    cat >/etc/apt/sources.list.d/blanketfort-backports.sources <<EOF
Types: deb
URIs: http://deb.debian.org/debian
Suites: trixie-backports
Components: main
Signed-By: $ring
EOF
    cat >/etc/apt/preferences.d/blanketfort <<'EOF'
Package: transmission-daemon transmission-common
Pin: release n=trixie-backports
Pin-Priority: 990
EOF
    cat >/etc/apt/apt.conf.d/52blanketfort-upgrades <<'EOF'
// Keep the backported Transmission patched along with everything else.
Unattended-Upgrade::Origins-Pattern:: "origin=Debian Backports,codename=trixie-backports";
EOF
fi
dpkg --configure -a >>"$LOG" 2>&1 || true        # finishes an installation that was cut off
for wait in 5 10 20 40 0; do        # strict at first, so that a hiccup is tried again
    ! "${APT[@]}" -o APT::Update::Error-Mode=any update >>"$LOG" 2>&1 || break
    [ "$wait" = 0 ] && quietly "${APT[@]}" update
    sleep "$wait"
done
systemctl mask transmission-daemon.service >>"$LOG" 2>&1     # ours is blanketfort-torrent.service
quietly "${APT[@]}" install --no-install-recommends postgresql-common
if [ -z "$AGAIN" ]; then
    sed -ri 's/^#?\s*create_main_cluster.*/create_main_cluster = false/' /etc/postgresql-common/createcluster.conf
fi
quietly "${APT[@]}" install --no-install-recommends \
    nginx postgresql ffmpeg transmission-daemon wireguard-tools nftables cryptsetup-bin dmsetup openssl \
    python3 python3-psycopg python3-psycopg-pool python3-acme python3-josepy python3-cryptography \
    iproute2 iputils-ping ca-certificates unattended-upgrades
at_least() { dpkg --compare-versions "$(dpkg-query -W -f '${Version}' "$1")" ge "$2" || die "this system's $1 is too old. Blanketfort needs $2 or newer"; }
at_least nginx 1.25.1
at_least transmission-daemon 4.1.0~
at_least python3-acme 4.0
version=$(dpkg-query -W -f '${Version}' transmission-daemon)
if dpkg --compare-versions "$version" lt 4.1.5 && ! zcat -f /usr/share/doc/transmission-daemon/changelog.Debian.gz | grep CVE-2026-149681 >/dev/null; then
    echo "    Note: this system has not patched Transmission against CVE-2026-149681 yet. A hostile"
    echo "    peer could crash the download program. It restarts by itself and holds nothing private."
fi
cat >/etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF
cat >/etc/apt/apt.conf.d/53blanketfort-refresh <<'EOF'
// After an update, restart whatever is still running the old version.
DPkg::Post-Invoke { "[ ! -x /opt/blanketfort/blanketfort ] || /opt/blanketfort/blanketfort _refresh || true"; };
EOF

# Users and storage

step "2/6 Preparing storage"
if [ -z "$AGAIN" ]; then
    # Clear away what is left of an ephemeral install after a restart has erased its data.
    systemctl disable --now blanketfort.target 'blanketfort-*' >>"$LOG" 2>&1 || true
    rm -rf /etc/systemd/system/blanketfort-torrent.service.d /etc/systemd/system/postgresql@*-blanketfort.service.d
    systemctl daemon-reload
    mountpoint -q "$STATE" || rm -f "$VAULT"
fi
for user in web worker media torrent tls; do
    id "blanketfort-$user" >/dev/null 2>&1 ||
        quietly useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "blanketfort-$user"
done
usermod -aG blanketfort-media,blanketfort-torrent blanketfort-worker

open_vault() {
    local free size loop
    rm -f "$VAULT"
    free=$(df --output=avail -B1 /var/lib | tail -n 1)
    size=$(((free - 3 * 1024 ** 3) / 1048576 * 1048576))        # 3 GB stays free for the system
    [ "$size" -gt $((4 * 1024 ** 3)) ] || die "this server needs at least 8 GB of free disk space"
    modprobe dm-crypt 2>/dev/null || true
    fallocate -l "$size" "$VAULT"; chmod 600 "$VAULT"
    loop=$(losetup --find --show --direct-io=on "$VAULT" 2>>"$LOG" || losetup --find --show "$VAULT")
    # The key is random and only ever exists in this machine's memory. No copy means that
    # after a restart, nobody can read the disk, including you.
    if ! cryptsetup open --type plain --cipher aes-xts-plain64 --key-size 512 --sector-size 4096 \
        --key-file /dev/urandom "$loop" blanketfort-vault >>"$LOG" 2>&1; then
        losetup -d "$loop"; rm -f "$VAULT"
        die "this server cannot use disk encryption, which --ephemeral needs. Container-based servers often cannot. Use --persistent"
    fi
    quietly mkfs.ext4 -q -m 0 /dev/mapper/blanketfort-vault
    mkdir -p "$STATE"
    mount -o nodev,nosuid,noexec,noatime /dev/mapper/blanketfort-vault "$STATE"
}
LOGS=/etc/systemd/journald.conf.d/blanketfort.conf
if [ "$MODE" = ephemeral ]; then
    mountpoint -q "$STATE" || open_vault
    # Logs only name films by random id, but in this mode they stay off the disk as well.
    mkdir -p "$(dirname "$LOGS")"
    printf '[Journal]\nStorage=volatile\n' >"$LOGS"
    systemctl restart systemd-journald
    [ -z "$(swapon --noheadings)" ] || echo "    Note: this server has swap, which can hold traces of memory. \`swapoff -a\` turns it off."
elif [ -f "$LOGS" ]; then                                    # it was ephemeral before a restart
    rm "$LOGS"
    systemctl restart systemd-journald
fi
[ -n "$AGAIN" ] || [ "$MODE" = ephemeral ] || [ "$(df --output=avail -B1 "$(dirname "$STATE")" | tail -n 1)" -gt $((3 * 1024 ** 3)) ] || die "this server needs at least 3 GB of free disk space, and room for twice your largest film"
install -d -m 755 "$STATE"
install -d -o blanketfort-torrent -g blanketfort-media -m 2770 "$STATE/incoming"
install -d -o blanketfort-torrent -g blanketfort-torrent -m 700 "$STATE/torrent"
install -d -o blanketfort-media -g blanketfort-media -m 2770 "$STATE/work"
install -d -o blanketfort-tls -g blanketfort-tls -m 700 "$STATE/tls"

# Program files, readable by all and writable only by root

BEFORE=$(mktemp)
if [ -n "$AGAIN" ]; then
    systemctl stop blanketfort-web.service blanketfort-worker.service 2>>"$LOG" || true
    cat /opt/blanketfort/app/titles.py >"$BEFORE" 2>/dev/null || true
fi
if [ "$HERE" != /opt/blanketfort ]; then
    rm -rf /opt/blanketfort
    install -d -m 755 /opt/blanketfort
    cp -r "$HERE"/{app,static,system,blanketfort,deploy.sh,install.sh,README.md,DESIGN.md,LICENSE.md} /opt/blanketfort/
fi
rm -rf /opt/blanketfort/app/__pycache__
chown -R root:root /opt/blanketfort
chmod -R u=rwX,go=rX /opt/blanketfort
chmod 755 /opt/blanketfort/blanketfort /opt/blanketfort/deploy.sh /opt/blanketfort/install.sh /opt/blanketfort/system/destroy.sh
python3 -m compileall -q /opt/blanketfort/app
ln -sf /opt/blanketfort/blanketfort /usr/local/bin/blanketfort
ln -sf blanketfort /usr/local/bin/fort                       # the same, with less typing

PG=$(find /usr/lib/postgresql -mindepth 1 -maxdepth 1 -printf '%f\n' | sort -V | tail -n 1)
if [ -n "$AGAIN" ]; then PG=$(sed -n 's/^POSTGRES_UNIT=postgresql@\(.*\)-blanketfort$/\1/p' "$CONF"); fi
mkdir -p /etc/blanketfort
touch "$CONF"
keep=$(grep -Ev '^(#|MODE=|HOST=|ACME_DIRECTORY=|POSTGRES_UNIT=|$)' "$CONF" || true)
cat >"$CONF" <<EOF
# Blanketfort settings. After a change: sudo systemctl restart blanketfort-worker
MODE=$MODE
HOST=$HOST
ACME_DIRECTORY=$ACME
POSTGRES_UNIT=postgresql@$PG-blanketfort
${keep:-MAX_HEIGHT=1080
MAX_COPY_MBPS=20
ALWAYS_REENCODE=0
AUDIO_LANG=
ACTIVE_DOWNLOADS=3}
EOF

printf 'd /run/blanketfort 0755 root root -\nd /run/blanketfort/acme 0755 blanketfort-tls root -\n' >/etc/tmpfiles.d/blanketfort.conf
quietly systemd-tmpfiles --create /etc/tmpfiles.d/blanketfort.conf

# Database: no TCP port and no passwords. Each program logs in as its own system user.

step "3/6 Setting up the database"
if [ ! -d "$STATE/pg" ]; then
    pg_lsclusters -h | grep "^$PG *blanketfort " >/dev/null && quietly pg_dropcluster --stop "$PG" blanketfort
    install -d -o postgres -g postgres -m 700 "$STATE/pg"
    quietly pg_createcluster "$PG" blanketfort -d "$STATE/pg" --locale C.UTF-8 --start-conf auto
fi
cat >"/etc/postgresql/$PG/blanketfort/conf.d/blanketfort.conf" <<'EOF'
listen_addresses = ''
shared_buffers = 64MB
max_connections = 20
jit = off
log_destination = 'syslog'
log_min_error_statement = panic
EOF
cat >"/etc/postgresql/$PG/blanketfort/pg_hba.conf" <<'EOF'
local  all      postgres                            peer
local  blanketfort  "blanketfort-web","blanketfort-worker"      peer
EOF
quietly systemctl daemon-reload
quietly systemctl restart "postgresql@$PG-blanketfort.service"
sql() { runuser -u postgres -- psql -X -q -v ON_ERROR_STOP=1 "$@" >>"$LOG" 2>&1 || die "the database could not be set up. See $LOG"; }
has() { [ -n "$(runuser -u postgres -- psql -X -tAc "$1")" ]; }
has "SELECT 1 FROM pg_database WHERE datname = 'blanketfort'" || sql -c 'CREATE DATABASE blanketfort'
for role in blanketfort-web blanketfort-worker; do
    has "SELECT 1 FROM pg_roles WHERE rolname = '$role'" || sql -c "CREATE ROLE \"$role\" LOGIN"
done
sql -d blanketfort <"$HERE/app/schema.sql"
if [ -s "$BEFORE" ]; then              # better names for what is there, except where somebody chose one
    chmod 644 "$BEFORE"
    runuser -u blanketfort-web -- /opt/blanketfort/blanketfort _names "$BEFORE" >>"$LOG" 2>&1 || true
fi
rm -f "$BEFORE"

# Services

step "4/6 Setting up services"
for unit in "$HERE"/system/units/*; do
    sed "s/@POSTGRES@/postgresql@$PG-blanketfort.service/" "$unit" >"/etc/systemd/system/$(basename "$unit")"
done
mkdir -p /etc/systemd/system/nginx.service.d
cp "$HERE/system/nginx-hardening.conf" /etc/systemd/system/nginx.service.d/blanketfort.conf
mkdir -p "/etc/systemd/system/postgresql@$PG-blanketfort.service.d"
cp "$HERE/system/postgres-hardening.conf" "/etc/systemd/system/postgresql@$PG-blanketfort.service.d/blanketfort.conf"
if [ -n "$FIREWALL" ]; then
    # Every way of finding out which port SSH is on, because getting it wrong locks you out.
    mkdir -p /run/sshd
    ports=$({
        echo 22
        sshd -T 2>/dev/null | sed -n 's/^port //p'
        echo "${SSH_CONNECTION:-}" | cut -s -d' ' -f4
        ss -Htnp | grep '"sshd' | awk '{print $4}' | sed 's/.*://'
        systemctl show ssh.socket -p Listen 2>/dev/null | grep -o ':[0-9]* ' | tr -d ': '
    } | grep -x '[0-9]\+' | sort -un | paste -sd,)
    sed "s/@SSH@/$ports/" "$HERE/system/firewall.nft" >/etc/blanketfort/firewall.nft
else
    sed '/# Nothing gets in/,/^    }$/d' "$HERE/system/firewall.nft" >/etc/blanketfort/firewall.nft
fi
quietly nft -c -f /etc/blanketfort/firewall.nft
quietly systemctl daemon-reload
quietly systemctl enable blanketfort-firewall.service blanketfort.target blanketfort-web.socket blanketfort-web.service \
    blanketfort-worker.service blanketfort-mediabox.socket blanketfort-torrent.service blanketfort-tls.timer
quietly systemctl restart blanketfort-firewall.service

# On an ordinary home line, seconds of film pile up here on their way to a browser, and everything
# else for it waits behind them. With less of that in the kernel, a page takes one second, not ten.
mkdir -p /etc/sysctl.d /etc/modules-load.d
echo 'net.ipv4.tcp_notsent_lowat = 131072' >/etc/sysctl.d/60-blanketfort.conf
{ echo 131072 >/proc/sys/net/ipv4/tcp_notsent_lowat; } 2>>"$LOG" || true
# A phone on the move loses a packet now and then. Linux takes every one as a sign that the line is
# full and slows down: with one in a thousand lost, a film gets 5 Mbit/s of a line that has 44. BBR
# goes by what really arrives, and keeps the queues short while it is at it.
if modprobe tcp_bbr 2>>"$LOG" && { echo bbr >/proc/sys/net/ipv4/tcp_congestion_control; } 2>>"$LOG"; then
    echo tcp_bbr >/etc/modules-load.d/blanketfort.conf
    echo 'net.ipv4.tcp_congestion_control = bbr' >>/etc/sysctl.d/60-blanketfort.conf
fi

edit=(-e "s/@HOST@/$URL_HOST/g")
if [ -n "$IS_IP" ]; then edit+=(-e '/^#DOMAIN#/d' -e 's/@DEFAULT@/ default_server/'); else edit+=(-e 's/^#DOMAIN# \?//' -e 's/@DEFAULT@//'); fi
[ -e /proc/net/if_inet6 ] || edit+=(-e '/listen \[::\]/d')
sed "${edit[@]}" "$HERE/system/nginx-site.conf" >/etc/nginx/sites-available/blanketfort
sed "${edit[@]}" "$HERE/system/nginx-app.conf" >/etc/nginx/blanketfort-app.conf
ln -sf ../sites-available/blanketfort /etc/nginx/sites-enabled/blanketfort
rm -f /etc/nginx/sites-enabled/default

# The marker that everything is in place. Services refuse to start without it, so a server that
# restarted in ephemeral mode stays quiet instead of starting up half-empty.
install -d -o blanketfort-worker -g www-data -m 750 "$STATE/library"

# Whoever asked for a VPN must never end up without one by accident. If this stops here, the next
# run starts over and asks again.
[ -n "$AGAIN" ] || trap 'rmdir "$STATE/library" 2>/dev/null || true' EXIT
while [ "$VPN" != none ]; do
    code=0
    export BLANKETFORT_VPN_ACCOUNT=${BLANKETFORT_VPN_ACCOUNT:-}
    blanketfort vpn setup "$VPN" ${COUNTRY:+--country "$COUNTRY"} <"$([ -n "$ASKING" ] && echo /dev/tty || echo /dev/null)" || code=$?
    case $code in 0 | 3) break ;; esac          # 3: it is set up, and downloads wait until it connects
    [ -n "$ASKING" ] || die "the VPN was not set up, so nothing was started. Run this again to retry, or choose --vpn none"
    case $(ask "Press Enter to try again, or type none to go on without a VPN: " again) in
        [Nn]*) VPN=none ;;
        *) vpn_account ;;
    esac
done
trap - EXIT
quietly systemctl restart "postgresql@$PG-blanketfort.service"
quietly systemctl start blanketfort.target
quietly systemctl restart blanketfort-torrent.service blanketfort-web.service blanketfort-worker.service

# Certificate

step "5/6 Getting a certificate from Let's Encrypt (terms: letsencrypt.org/repository)"
quietly runuser -u blanketfort-tls -- /opt/blanketfort/blanketfort _tls --stand-in
quietly nginx -t
quietly systemctl enable nginx.service
quietly systemctl restart nginx.service
CERT=1
systemctl start blanketfort-tls.service >>"$LOG" 2>&1 || CERT=''

step "6/6 Checking that it works"
for _ in $(seq 30); do
    curl_ok=$(python3 - "$URL_HOST" <<'EOF' 2>>"$LOG" || true
import http.client, ssl, sys
context = ssl._create_unverified_context()
connection = http.client.HTTPSConnection("127.0.0.1", 443, timeout=5, context=context)
name = sys.argv[1]
if not name[0].isdigit() and name[0] != "[":        # reach the right server block by name
    import socket
    connection.sock = context.wrap_socket(socket.create_connection(("127.0.0.1", 443), 5), server_hostname=name)
connection.request("GET", "/api/me", headers={"Host": name})
print(connection.getresponse().status)
EOF
)
    [ "$curl_ok" = 200 ] && break
    sleep 1
done
[ "$curl_ok" = 200 ] || die "the site did not answer. See: sudo fort status"
blanketfort status >>"$LOG" 2>&1 || { blanketfort status || true; die "something did not start"; }

AS_ROOT=''; [ -z "${SUDO_USER:-}" ] || AS_ROOT='sudo '         # some servers only have root, and no sudo
printf '\nBlanketfort is ready.\n\n  Open        https://%s\n' "$URL_HOST"
if [ -z "$AGAIN" ]; then printf '  Host code   %s\n' "$(blanketfort hostcode)"
elif [ "$HOST" = "$WAS" ]; then printf '\nReload any page that is still open.\n'
else printf '\nEveryone signs in again at the new address. For a new host code: %sfort hostcode\n' "$AS_ROOT"; fi
if [ -z "$CERT" ]; then
    echo
    echo "Let's Encrypt did not issue a certificate, so browsers will warn before opening the site:"
    journalctl -u blanketfort-tls -o cat -n 20 --no-pager | grep "^Let's Encrypt" | tail -n 1 | sed 's/^/  /'
    echo "  Check that ports 80 and 443 are open in your provider's firewall. It tries again every"
    echo "  hour, or now with: ${AS_ROOT}systemctl start blanketfort-tls"
fi
echo
[ "$MODE" = persistent ] || echo "A restart erases everything. So does: ${AS_ROOT}fort destroy"
echo "Everything else: ${AS_ROOT}fort --help"
