#!/bin/bash
# Erases everything Blanketfort put on this server. Run it as: sudo fort destroy
set -u
STATE=/srv/blanketfort
CONF=/etc/blanketfort/blanketfort.conf

main() {
    [ "$(id -u)" = 0 ] || { echo "Run this with sudo." >&2; exit 1; }
    local mode unit version
    mode=$(sed -n 's/^MODE=//p' "$CONF" 2>/dev/null)
    unit=$(sed -n 's/^POSTGRES_UNIT=//p' "$CONF" 2>/dev/null)
    version=${unit#postgresql@}; version=${version%-blanketfort}
    if [ "${1:-}" != --yes ]; then
        echo "This erases every film, room, invite and setting. It cannot be undone."
        read -r -p "Type destroy to go ahead: " answer
        [ "$answer" = destroy ] || { echo "Nothing was changed."; exit 1; }
    fi

    # Everything stops first, downloads included. Then the VPN device slot is given back, while
    # the tunnel's details still exist.
    systemctl stop blanketfort.target 'blanketfort-*' >/dev/null 2>&1
    if [ -f "$STATE/vpn/tunnel.json" ]; then
        if [ "${1:-}" = --yes ]; then blanketfort vpn off </dev/null; else blanketfort vpn off; fi | grep -v '^VPN off'
    fi
    systemctl disable --now blanketfort.target blanketfort-firewall.service 'blanketfort-*' >/dev/null 2>&1
    systemctl stop 'blanketfort-*' >/dev/null 2>&1
    systemctl stop nginx.service >/dev/null 2>&1
    if [ -n "$version" ]; then
        rm -f "/etc/postgresql/$version/blanketfort/conf.d/blanketfort.conf"     # pg_dropcluster only removes its own files
        pg_dropcluster --stop "$version" blanketfort >/dev/null 2>&1
    fi

    if [ "$mode" = ephemeral ]; then
        # Closing the disk throws away the only copy of its key. That alone makes it unreadable.
        umount "$STATE" 2>/dev/null || umount -l "$STATE" 2>/dev/null
        if cryptsetup status blanketfort-vault >/dev/null 2>&1; then
            cryptsetup close blanketfort-vault || cryptsetup close --deferred blanketfort-vault
        fi
        losetup -j /var/lib/blanketfort.vault -O NAME -n | xargs -r -n 1 losetup -d
        rm -f /var/lib/blanketfort.vault
    fi
    if [ -f /etc/systemd/journald.conf.d/blanketfort.conf ]; then
        rm /etc/systemd/journald.conf.d/blanketfort.conf
        systemctl restart systemd-journald
    fi
    if [ -f /etc/sysctl.d/60-blanketfort.conf ]; then
        echo 4294967295 >/proc/sys/net/ipv4/tcp_notsent_lowat
        [ ! -f /etc/modules-load.d/blanketfort.conf ] || echo cubic >/proc/sys/net/ipv4/tcp_congestion_control
    fi
    rm -rf "$STATE" /run/blanketfort /etc/blanketfort /opt/blanketfort /usr/local/bin/blanketfort /usr/local/bin/fort \
        /etc/systemd/system/blanketfort* /etc/systemd/system/nginx.service.d/blanketfort.conf \
        "/etc/systemd/system/postgresql@$version-blanketfort.service.d" \
        /etc/nginx/sites-available/blanketfort /etc/nginx/sites-enabled/blanketfort /etc/nginx/blanketfort-app.conf \
        /etc/tmpfiles.d/blanketfort.conf /etc/sysctl.d/60-blanketfort.conf /etc/modules-load.d/blanketfort.conf /etc/apt/preferences.d/blanketfort \
        /etc/apt/sources.list.d/blanketfort-backports.sources /etc/apt/apt.conf.d/52blanketfort-upgrades \
        /etc/apt/apt.conf.d/53blanketfort-refresh /var/lib/systemd/timers/stamp-blanketfort-tls.timer \
        /var/log/blanketfort-install.log
    sed -i 's/^create_main_cluster = false/#create_main_cluster = true/' /etc/postgresql-common/createcluster.conf
    nft delete table inet blanketfort 2>/dev/null
    for user in web worker media torrent tls; do userdel "blanketfort-$user" 2>/dev/null; done
    systemctl unmask transmission-daemon.service >/dev/null 2>&1
    systemctl disable transmission-daemon.service nginx.service >/dev/null 2>&1
    systemctl daemon-reload
    systemctl reset-failed 'blanketfort-*' >/dev/null 2>&1

    if [ -e "$STATE" ] || [ -e /dev/mapper/blanketfort-vault ]; then
        echo "Something is still in use, so part of $STATE is left. Restart the server and run this again." >&2
        exit 1
    fi
    if [ "$mode" = ephemeral ]; then
        echo "Erased. The disk was encrypted with a key that no longer exists, so nothing can be recovered."
    else
        echo "Erased. The files were deleted, not overwritten. If that matters, delete the server too."
    fi
    echo "Installed packages were left in place."
}

main "$@"
exit
