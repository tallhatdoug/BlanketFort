#!/bin/bash
# Turns Debian 12 into Debian 13, the way Debian's release notes describe. install.sh runs it,
# after asking, detached from the terminal so that a lost connection cannot stop it halfway.
# It can be run again if it was interrupted.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a LC_ALL=C.UTF-8
OLD=/etc/apt/debian12-sources
NEW=/etc/apt/sources.list.d/debian13.sources
APT=(apt-get -y -q -o DPkg::Lock::Timeout=600 -o APT::Update::Error-Mode=any
    -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold)

dpkg --configure -a
"${APT[@]}" -f install

if [ ! -f "$NEW" ]; then
    # Everything Debian 12 has to offer first, which includes the signing keys of Debian 13.
    "${APT[@]}" update
    "${APT[@]}" full-upgrade

    # Only Debian's own archive from here on. The old list is kept, and put back if this fails.
    mkdir -p "$OLD"
    find /etc/apt/sources.list /etc/apt/sources.list.d -type f \( -name '*.list' -o -name '*.sources' \) -exec mv -t "$OLD" {} +
    cat >"$NEW" <<'SOURCES'
Types: deb
URIs: http://deb.debian.org/debian
Suites: trixie trixie-updates
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg

Types: deb
URIs: http://security.debian.org/debian-security
Suites: trixie-security
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
SOURCES
    if ! "${APT[@]}" update; then
        rm "$NEW"
        for file in "$OLD"/*; do
            case $file in */sources.list) mv "$file" /etc/apt/ ;; *) mv "$file" /etc/apt/sources.list.d/ ;; esac
        done
        exit 1
    fi
fi
"${APT[@]}" update

# Copied disk images often remember the disk they were made on. The boot loader refuses to be
# updated then, so point it at the disk that is really here.
if [ "$(dpkg-query -W -f '${db:Status-Status}' grub-pc 2>/dev/null)" = installed ]; then
    known=$(debconf-show grub-pc 2>/dev/null | sed -n 's/^[* ]*grub-pc\/install_devices: *//p' | tr -d ',')
    fine=${known:+1}
    for disk in $known; do [ -b "$disk" ] || fine=''; done
    disk=$(lsblk -nspo NAME,TYPE -r "$(findmnt -no SOURCE /)" | awk '$2 == "disk" && !n++ {print $1}')
    if [ -z "$fine" ] && [ -n "$disk" ]; then
        echo "grub-pc grub-pc/install_devices multiselect $disk" | debconf-set-selections
    fi
fi
# No database of its own when a new Postgres arrives
if [ -f /etc/postgresql-common/createcluster.conf ]; then
    sed -ri 's/^#?\s*create_main_cluster.*/create_main_cluster = false/' /etc/postgresql-common/createcluster.conf
fi

"${APT[@]}" upgrade --without-new-pkgs
"${APT[@]}" full-upgrade
"${APT[@]}" clean
grep -q '^VERSION_ID="13"' /etc/os-release
