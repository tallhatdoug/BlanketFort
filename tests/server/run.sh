#!/bin/bash
# From an empty server to a film: starts a new Debian or Ubuntu in a virtual machine, sets
# Blanketfort up on it with deploy.sh, lets it download two films and a show from torrents, watches
# them, puts this version over the one before it, restarts the server, and erases it all again.
#
#   tests/server/run.sh debian13          or ubuntu26.04, or debian12, which is upgraded first
#
# Needs qemu-system-x86, qemu-utils, genisoimage and 15 GB of disk space, and takes about 15 minutes with KVM.
# The torrents, their tracker and the person sharing them are all inside the virtual machine.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
case ${1:-} in
    debian12) IMAGE=https://cloud.debian.org/images/cloud/bookworm/latest/debian-12-genericcloud-amd64.qcow2; WHO=debian ;;
    debian13) IMAGE=https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2; WHO=debian ;;
    ubuntu26.04) IMAGE=https://cloud-images.ubuntu.com/releases/26.04/release/ubuntu-26.04-server-cloudimg-amd64.img; WHO=ubuntu ;;
    *) sed -n '2,10s/^# \{0,1\}//p' "$0"; exit 1 ;;
esac

WORK=$(mktemp -d)
trap 'kill $(jobs -p) 2>/dev/null; rm -rf "$WORK"' EXIT
curl -fsSL --retry 3 -o "$WORK/image" "$IMAGE"
qemu-img create -q -f qcow2 -b "$WORK/image" -F qcow2 "$WORK/disk" 25G
ssh-keygen -q -t ed25519 -N '' -f "$WORK/key"

# What a hosting provider would tell a new server
mkdir "$WORK/first"
printf 'instance-id: test\nlocal-hostname: test\n' >"$WORK/first/meta-data"
printf '#cloud-config\ndisable_root: false\nssh_authorized_keys: ["%s"]\n' "$(cat "$WORK/key.pub")" >"$WORK/first/user-data"
genisoimage -quiet -volid cidata -joliet -rock -output "$WORK/first.iso" "$WORK/first"

if [ -w /dev/kvm ]; then CPU=(-accel kvm -cpu host); else CPU=(-accel "tcg,thread=multi" -cpu max); fi
qemu-system-x86_64 "${CPU[@]}" -smp 2 -m 3072 -display none -serial "file:$WORK/console" \
    -drive "file=$WORK/disk,if=virtio,cache=unsafe" -device virtio-rng-pci \
    -drive "file=$WORK/first.iso,if=virtio,format=raw,readonly=on" \
    -netdev user,id=n,hostfwd=tcp:127.0.0.1:2209-:22 -device virtio-net-pci,netdev=n &

export SSH_OPTIONS="-i $WORK/key -p 2209 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=5"
read -r -a OPTIONS <<<"$SSH_OPTIONS"
on_server() { ssh "${OPTIONS[@]}" root@127.0.0.1 "$@" </dev/null; }
deploy() { "$HERE/../../deploy.sh" "$WHO@127.0.0.1" "$@" </dev/null; }
say() { printf '\n######## %s\n\n' "$*"; }

wait_for_it() {
    for _ in $(seq 150); do
        if on_server true 2>/dev/null; then return; fi
        sleep 2
    done
    tail -n 40 "$WORK/console"; echo "The server does not answer."; exit 1
}
restart() {          # with anything given, that is what restarts it
    local before; before=$(on_server cat /proc/sys/kernel/random/boot_id)
    if [ $# -gt 0 ]; then "$@"; else on_server 'systemctl reboot' || true; fi
    for _ in $(seq 150); do
        if [ "$(on_server cat /proc/sys/kernel/random/boot_id 2>/dev/null || echo "$before")" != "$before" ]; then return; fi
        sleep 2
    done
    tail -n 40 "$WORK/console"; echo "The server did not come back."; exit 1
}
send() {
    on_server 'rm -rf /root/source && mkdir /root/source'
    tar -C "$HERE/../.." --exclude=.git --exclude=docs -czf - . | ssh "${OPTIONS[@]}" root@127.0.0.1 'tar -xzf - -C /root/source'
}
inside() { on_server "/root/source/tests/server/inside.sh $1"; }

say "A new server"; wait_for_it; on_server 'grep PRETTY /etc/os-release; uname -r'
# Certificates come from Let's Encrypt's test service. It cannot reach this server, so the site
# keeps its stand-in.
TRY=(--acme https://acme-staging-v02.api.letsencrypt.org/directory)
if [ "$1" = debian12 ]; then
    say "An older version of Blanketfort that gave up halfway"
    if git -C "$HERE" cat-file -e b960b8a 2>/dev/null; then
        mkdir "$WORK/older"; git -C "$HERE/../.." archive b960b8a | tar -x -C "$WORK/older"
        "$WORK/older/deploy.sh" "$WHO@127.0.0.1" --yes --anyway "${TRY[@]}" </dev/null && exit 1
        on_server 'tail -n 3 /var/log/blanketfort-install.log; ls /srv/blanketfort'
    fi
    say "Debian 12 is refused, then upgraded"
    if deploy --yes --anyway "${TRY[@]}"; then echo "It should have said no."; exit 1; fi
    restart deploy --yes --upgrade-debian
    on_server 'grep PRETTY /etc/os-release; uname -r; systemctl --failed --no-legend; ls /etc/postgresql; grep -q "^VERSION_ID=\"13\"" /etc/os-release'
fi
# Two earlier versions. Whatever is on a server that has one must survive this one.
LAST=814f101; [ "$1" != debian12 ] || LAST=dd2f8f8
if git -C "$HERE" cat-file -e $LAST 2>/dev/null; then
    say "An earlier version, set up as someone who is not root, with nothing chosen"
    mkdir "$WORK/last"; git -C "$HERE/../.." archive $LAST | tar -x -C "$WORK/last"
    "$WORK/last/deploy.sh" "$WHO@127.0.0.1" --yes "${TRY[@]}" </dev/null
    send; inside evening
    say "This version over it, without a restart"; deploy --yes; inside kept
else
    say "Set up as someone who is not root, with nothing chosen"; deploy --yes "${TRY[@]}"; send; inside evening
fi
inside tests; inside plays_on; inside permissions
say "A restart, which erases everything"; restart; inside empty
say "Set up again, to keep things this time"; deploy --yes --persistent "${TRY[@]}"; send; inside evening
say "A restart"; restart; inside back
say "The same version once more"; deploy --yes; inside back
say "Erase"; deploy --destroy --yes; inside gone
say "All of it works on ${1}"
