#!/bin/bash
# Sets up Blanketfort on a server.
#
#   ./deploy.sh                        run on the server itself
#   ./deploy.sh root@203.0.113.7       run on your own computer, works over SSH
#   ./deploy.sh [server] --destroy     erase it again
#
# It asks three questions, and pressing Enter three times is fine. With --yes it asks nothing.
# Running it again upgrades. All options: ./deploy.sh --help
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)

if [ $# -eq 0 ] || [[ $1 == -* ]]; then          # no server named, so this is it
    case ${1:-} in -h | --help) sed -n '2,9s/^# \{0,1\}//p' "$0"; "$HERE/install.sh" --help | tail -n +2; exit ;; esac
    if [ "$(uname -s)" != Linux ]; then
        echo "Name the server to set up, for example: ./deploy.sh root@203.0.113.7" >&2; exit 1
    fi
    AS_ROOT=(); [ "$(id -u)" = 0 ] || AS_ROOT=(sudo --preserve-env=BLANKETFORT_VPN_ACCOUNT)
    if [ "${1:-}" = --destroy ]; then
        shift
        [ -x /opt/blanketfort/blanketfort ] || { echo "Blanketfort is not installed here." >&2; exit 1; }
        exec "${AS_ROOT[@]+"${AS_ROOT[@]}"}" /opt/blanketfort/blanketfort destroy "$@"
    fi
    exec "${AS_ROOT[@]+"${AS_ROOT[@]}"}" "$HERE/install.sh" "$@"
fi
SERVER=$1; shift

# One connection for everything, so a password or key passphrase is only asked for once.
CONTROL=$(mktemp -d /tmp/blanketfort.XXXXXX)
SSH=(ssh -o ControlMaster=auto -o "ControlPath=$CONTROL/s" -o ControlPersist=120)
[ -z "${SSH_OPTIONS:-}" ] || read -r -a extra <<<"$SSH_OPTIONS"
SSH+=("${extra[@]+"${extra[@]}"}")
trap '"${SSH[@]}" -O exit "$SERVER" 2>/dev/null; rm -rf "$CONTROL"' EXIT

quoted() { [ $# -eq 0 ] || printf '%q ' "$@"; }       # arguments, safe to pass through a remote shell

TTY=(-T); [ ! -t 0 ] || TTY=(-t)
SUDO=$("${SSH[@]}" "$SERVER" '[ "$(id -u)" = 0 ] || echo sudo')

if [ "${1:-}" = --destroy ]; then
    shift
    "${SSH[@]}" "${TTY[@]}" "$SERVER" "$SUDO blanketfort destroy $(quoted "$@")"
    exit
fi

# A WireGuard file named here is on this computer, so take it along.
OPTIONS='' VPN_FILE=''
while [ $# -gt 0 ]; do
    if [ "$1" = --vpn ] && [ -f "${2:-}" ]; then
        VPN_FILE=$2; OPTIONS+="--vpn tunnel.conf "; shift 2
    else
        OPTIONS+=$(quoted "$1")' '; shift
    fi
done

FOLDER=$("${SSH[@]}" "$SERVER" 'umask 077; mktemp -d')
tar -C "$HERE" --exclude=.git --exclude=__pycache__ --exclude=./docs -czf - . | "${SSH[@]}" "$SERVER" "tar -xzf - -C $FOLDER"
[ -z "$VPN_FILE" ] || "${SSH[@]}" "$SERVER" "umask 077; cat > $FOLDER/tunnel.conf" <"$VPN_FILE"

CODE=0
if [ -n "${BLANKETFORT_VPN_ACCOUNT:-}" ]; then
    # Sent through the connection, not on the command line, where other users could see it.
    printf '%s\n' "$BLANKETFORT_VPN_ACCOUNT" | "${SSH[@]}" "$SERVER" \
        "cd $FOLDER && read -r BLANKETFORT_VPN_ACCOUNT && export BLANKETFORT_VPN_ACCOUNT && $SUDO ${SUDO:+--preserve-env=BLANKETFORT_VPN_ACCOUNT} ./install.sh $OPTIONS" || CODE=$?
else
    "${SSH[@]}" "${TTY[@]}" "$SERVER" "cd $FOLDER && $SUDO ./install.sh $OPTIONS" || CODE=$?
fi
"${SSH[@]}" "$SERVER" "rm -rf $FOLDER"
exit "$CODE"
