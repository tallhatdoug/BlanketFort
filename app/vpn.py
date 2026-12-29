"""Downloads over a VPN, with nowhere to leak.

The torrent client runs in its own network namespace. The only way out of that namespace is
the WireGuard tunnel: there is no other interface and no other route, so if the tunnel stops,
traffic stops. No firewall rule has to catch anything.

`fort vpn setup` registers a key with Mullvad or IVPN, or reads any WireGuard file.
`blanketfort _vpn` is the service: it builds the tunnel, watches it, and moves to another server
if the current one goes quiet.
"""

import argparse
import concurrent.futures
import configparser
import getpass
import json
import os
import random
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

from .config import RUN, STATE

CONFIG = os.path.join(STATE, "vpn", "tunnel.json")
STATUS = os.path.join(RUN, "vpn.json")
RESOLVER = os.path.join(RUN, "vpn-resolv.conf")
DROPIN = "/etc/systemd/system/blanketfort-torrent.service.d/vpn.conf"
NAMESPACE, DEVICE = "blanketfort", "blanketfort-wg"
MULLVAD = os.environ.get("BLANKETFORT_MULLVAD_API", "https://api.mullvad.net")
IVPN = os.environ.get("BLANKETFORT_IVPN_API", "https://api.ivpn.net")
QUIET_SECONDS = 180        # WireGuard renews its handshake every two minutes or so
KEEP_SERVERS = 8
NOT_YET = 3                # what `fort vpn setup` exits with when the tunnel is slow to connect


class Problem(Exception):
    pass


def sh(*command, stdin=None, check=True):
    done = subprocess.run(command, input=stdin, capture_output=True, text=True, check=False)
    if check and done.returncode:
        raise Problem(f"{' '.join(command[:4])}: {done.stderr.strip() or 'failed'}")
    return done.stdout.strip()


def fetch(url, payload=None, token=None, method=None):
    request = urllib.request.Request(url, method=method, headers={
        "Accept": "application/json", "User-Agent": "blanketfort"})
    if payload is not None:
        request.data = json.dumps(payload).encode()
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=30) as reply:
            return json.loads(reply.read() or b"{}")
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read())
        except ValueError:
            detail = {}
        said = detail.get("detail") or detail.get("message") or detail.get("code") or error.reason
        raise Problem(f"the VPN provider said: {str(said).rstrip('.')}") from None
    except (OSError, ValueError) as error:
        raise Problem(f"the VPN provider could not be reached ({error})") from None


def new_key():
    private = sh("wg", "genkey")
    return private, sh("wg", "pubkey", stdin=private)


# Providers

def mullvad_token(account):
    return fetch(f"{MULLVAD}/auth/v1/token", {"account_number": account})["access_token"]


def mullvad_servers():
    """Mullvad's own setup script uses the first list. The second is a fallback."""
    try:
        listing = fetch(f"{MULLVAD}/public/relays/wireguard/v1/")
        return [{"name": relay["hostname"], "country": country["code"], "city": city["name"],
                 "place": f"{city['name']}, {country['name']}", "host": relay["ipv4_addr_in"],
                 "port": 51820, "key": relay["public_key"], "dns": "10.64.0.1"}
                for country in listing["countries"] for city in country["cities"]
                for relay in city["relays"]]
    except (Problem, KeyError, TypeError):
        return [{"name": relay["hostname"], "country": relay["country_code"], "city": relay["city_name"],
                 "place": f"{relay['city_name']}, {relay['country_name']}",
                 "host": relay["ipv4_addr_in"], "port": 51820, "key": relay["pubkey"],
                 "dns": "10.64.0.1"}
                for relay in fetch(f"{MULLVAD}/www/relays/wireguard/") if relay.get("active")]


def setup_mullvad(account):
    account = re.sub(r"\D", "", account)
    if len(account) != 16:
        raise Problem("a Mullvad account number has 16 digits")
    private, public = new_key()
    device = fetch(f"{MULLVAD}/accounts/v1/devices", {"pubkey": public, "hijack_dns": False},
                   mullvad_token(account))
    return {"provider": "mullvad", "private": private, "servers": mullvad_servers(),
            "addresses": [device["ipv4_address"], device["ipv6_address"]],
            "device": {"id": device["id"], "name": device["name"]}}


def setup_ivpn(account):
    account = account.strip()
    private, public = new_key()
    request = {"username": account, "force": False, "wg_public_key": public}
    session = fetch(f"{IVPN}/v5/session/new", request)
    if session.get("status") == 70011:
        try:
            request["confirmation"] = input("IVPN two-factor code: ").strip()
        except EOFError:
            raise Problem("IVPN wants a two-factor code, and there is nobody here to type it") from None
        session = fetch(f"{IVPN}/v5/session/new", request)
    if session.get("status") != 200 or not session.get("wireguard", {}).get("ip_address"):
        raise Problem(f"IVPN said: {session.get('message') or session.get('status')}. You can also "
                      "download a WireGuard file from your IVPN account page and use that")
    listing = fetch(f"{IVPN}/v5/servers.json")
    servers = [{"name": host["hostname"], "country": place["country_code"].lower(), "city": place["city"],
                "place": f"{place['city']}, {place['country']}", "host": host["host"], "port": 2049,
                "key": host["public_key"], "dns": host["local_ip"].split("/")[0]}
               for place in listing["wireguard"] for host in place["hosts"]]
    # Only the session token is kept. It can end this session and nothing else.
    return {"provider": "ivpn", "private": private, "servers": servers,
            "addresses": [session["wireguard"]["ip_address"].split("/")[0] + "/32"],
            "session": session["token"]}


def setup_file(path):
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    try:
        with open(path, encoding="utf-8") as handle:
            parser.read_string(handle.read())
        interface, peer = parser["Interface"], parser["Peer"]
        host, port = peer["Endpoint"].rsplit(":", 1)
        address = socket.getaddrinfo(host.strip("[]"), int(port), type=socket.SOCK_DGRAM)[0][4][0]
        resolver = [d.strip() for d in interface.get("DNS", "").split(",") if d.strip()]
        if not resolver:
            raise Problem("that file has no DNS line. Add one, so that name lookups use the tunnel too")
        return {"provider": "file", "private": interface["PrivateKey"],
                "addresses": [a.strip() for a in interface["Address"].split(",")],
                "servers": [{"name": host, "country": "", "city": host, "place": host, "host": address,
                             "port": int(port), "key": peer["PublicKey"], "dns": resolver[0],
                             "shared": peer.get("PresharedKey", "")}]}
    except (OSError, ValueError) as error:
        raise Problem(f"that WireGuard file could not be used ({error})") from None
    except (KeyError, configparser.Error):
        raise Problem("that is not a complete WireGuard file. It needs PrivateKey, Address and DNS "
                      "under [Interface], and PublicKey and Endpoint under [Peer]") from None


def nearest(servers, country):
    """Keep the few closest servers, measured with one ping to each city."""
    if country:
        servers = [s for s in servers if s["country"].lower() == country.lower()]
        if not servers:
            raise Problem(f"there is no server in \"{country}\". Use a two-letter code such as se")
    cities = {}
    for server in servers:
        cities.setdefault((server["country"], server["city"]), []).append(server)
    for group in cities.values():
        random.shuffle(group)

    def distance(group):
        reply = sh("ping", "-n", "-q", "-c", "2", "-i", "0.3", "-W", "1", group[0]["host"], check=False)
        found = re.search(r"= [\d.]+/([\d.]+)/", reply)
        return float(found[1]) if found else 1e6 + random.random()

    groups = list(cities.values())
    if len(groups) > 1:
        with concurrent.futures.ThreadPoolExecutor(32) as pool:
            groups = [g for _, g in sorted(zip(pool.map(distance, groups), groups), key=lambda p: p[0])]
    chosen = []
    for group in groups:
        chosen += group[:4]
        if len(chosen) >= KEEP_SERVERS:
            break
    return chosen[:KEEP_SERVERS]


# The service

def in_namespace(*command, **options):
    return sh("ip", "netns", "exec", NAMESPACE, *command, **options)


def build(tunnel):
    tear_down()
    sh("ip", "netns", "add", NAMESPACE)
    sh("ip", "-n", NAMESPACE, "link", "set", "lo", "up")
    # Created here and then moved: the encrypted packets keep using the server's own network,
    # while everything inside the namespace can only see the tunnel.
    sh("ip", "link", "add", DEVICE, "type", "wireguard")
    sh("ip", "link", "set", DEVICE, "netns", NAMESPACE)
    in_namespace("wg", "set", DEVICE, "private-key", "/dev/stdin", stdin=tunnel["private"])
    for address in tunnel["addresses"]:
        sh("ip", "-n", NAMESPACE, "addr", "add", address, "dev", DEVICE)
    sh("ip", "-n", NAMESPACE, "link", "set", DEVICE, "mtu", "1380", "up")
    sh("ip", "-n", NAMESPACE, "route", "add", "default", "dev", DEVICE)
    if any(":" in address for address in tunnel["addresses"]):
        sh("ip", "-n", NAMESPACE, "-6", "route", "add", "default", "dev", DEVICE)


def tear_down():
    sh("ip", "netns", "del", NAMESPACE, check=False)
    sh("ip", "link", "del", DEVICE, check=False)


def connect(server):
    for old in in_namespace("wg", "show", DEVICE, "peers").split():
        in_namespace("wg", "set", DEVICE, "peer", old, "remove")
    host = f"[{server['host']}]" if ":" in server["host"] else server["host"]
    command = ["wg", "set", DEVICE, "peer", server["key"], "endpoint", f"{host}:{server['port']}",
               "allowed-ips", "0.0.0.0/0,::/0", "persistent-keepalive", "25"]
    if server.get("shared"):
        in_namespace(*command, "preshared-key", "/dev/stdin", stdin=server["shared"])
    else:
        in_namespace(*command)
    write(RESOLVER, f"nameserver {server['dns']}\noptions timeout:3\n")


def write(path, text):
    # Rewritten in place: the torrent client has this very file mounted as its resolv.conf.
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(path, 0o644)


def handshake_age():
    line = in_namespace("wg", "show", DEVICE, "latest-handshakes", check=False).split()
    return time.time() - int(line[1]) if len(line) == 2 and int(line[1]) else None


def tell_systemd(message):
    address = os.environ.get("NOTIFY_SOCKET")
    if address:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.sendto(message.encode(), address.replace("@", "\0", 1))


def main():
    with open(CONFIG, encoding="utf-8") as handle:
        tunnel = json.load(handle)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    servers, current = tunnel["servers"], 0
    try:
        build(tunnel)
        connect(servers[0])
        tell_systemd("READY=1")
        since, was_up = time.monotonic(), None
        while True:
            age = handshake_age()
            up = age is not None and age < QUIET_SECONDS
            server = servers[current]
            write(STATUS, json.dumps({"up": up, "provider": tunnel["provider"], "server": server["name"],
                                      "place": server["place"], "checked": int(time.time())}))
            if up != was_up:
                print("tunnel is", "up" if up else "down", file=sys.stderr, flush=True)
                was_up = up
            waited = time.monotonic() - since
            if not up and waited > (30 if age is None else 5) and len(servers) > 1:
                current = (current + 1) % len(servers)
                print("trying the next server", file=sys.stderr, flush=True)
                connect(servers[current])
                since = time.monotonic()
            time.sleep(10 if up else 2)
    finally:
        tear_down()
        if os.path.exists(STATUS):
            os.unlink(STATUS)


# The command line

DROPIN_TEXT = """# Written by `fort vpn setup`. Puts the torrent client inside the tunnel.
[Unit]
BindsTo=blanketfort-vpn.service
After=blanketfort-vpn.service

[Service]
NetworkNamespacePath=/run/netns/blanketfort
# Name lookups must use the tunnel too. These stop the C library from asking the server's own
# resolver through a socket, which would step around the namespace.
BindReadOnlyPaths=/run/blanketfort/vpn-resolv.conf:/etc/resolv.conf
BindReadOnlyPaths=/opt/blanketfort/system/nsswitch.conf:/etc/nsswitch.conf
InaccessiblePaths=-/run/systemd/resolve/io.systemd.Resolve -/run/nscd -/run/avahi-daemon
"""


def save(tunnel):
    os.makedirs(os.path.dirname(CONFIG), mode=0o700, exist_ok=True)
    handle = os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        json.dump(tunnel, out)


def load():
    try:
        with open(CONFIG, encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return None


def release(tunnel, account=None):
    """Hand the device slot back. Mullvad allows five devices per account."""
    if not tunnel:
        return
    try:
        if tunnel["provider"] == "ivpn":
            fetch(f"{IVPN}/v4/session/delete", {"session_token": tunnel["session"]})
            print("Ended the IVPN session.")
        elif tunnel["provider"] == "mullvad" and account:
            token = mullvad_token(re.sub(r"\D", "", account))
            fetch(f"{MULLVAD}/accounts/v1/devices/{tunnel['device']['id']}", token=token, method="DELETE")
            print(f"Removed \"{tunnel['device']['name']}\" from the Mullvad account.")
        elif tunnel["provider"] == "mullvad":
            print(f"Mullvad still lists this server as \"{tunnel['device']['name']}\". Remove it at "
                  "https://mullvad.net/account/devices to free the slot.")
    except Problem as problem:
        print(f"Could not tell the VPN provider: {problem}")


def secret(prompt):
    """The account number is a password. It is read here, used once, and never stored."""
    given = os.environ.pop("BLANKETFORT_VPN_ACCOUNT", "")
    if given:
        return given
    if not sys.stdin.isatty():
        return sys.stdin.readline().strip()
    return getpass.getpass(prompt)


def command(arguments):
    parser = argparse.ArgumentParser(prog="fort vpn", description="Send downloads through a VPN.")
    actions = parser.add_subparsers(dest="action", metavar="ACTION", required=True)
    setup = actions.add_parser("setup", help="mullvad, ivpn, or a WireGuard .conf file")
    setup.add_argument("provider", help="mullvad, ivpn, or a path to a WireGuard file")
    setup.add_argument("--country", default="", help="two-letter code; the default is whatever is closest")
    actions.add_parser("status", help="is the tunnel up, and which address do other people see?")
    actions.add_parser("switch", help="move to a different server")
    actions.add_parser("off", help="stop using a VPN")
    options = parser.parse_args(arguments)
    try:
        {"setup": do_setup, "status": do_status, "switch": do_switch, "off": do_off}[options.action](options)
    except Problem as problem:
        sys.exit(f"VPN: {problem}.")


def do_setup(options):
    if options.provider == "mullvad":
        tunnel = setup_mullvad(secret("Mullvad account number: "))
    elif options.provider == "ivpn":
        tunnel = setup_ivpn(secret("IVPN account ID: "))
    else:
        tunnel = setup_file(options.provider)
    if tunnel["provider"] == "ivpn" and not options.country:
        # https://www.ivpn.net/knowledgebase/general/do-you-allow-p2p-or-bittorrent-or-torrents-downloading/
        print("Leaving out IVPN's servers in the USA. IVPN asks people not to use those for torrents.")
        tunnel["servers"] = [server for server in tunnel["servers"] if server["country"] != "us"]
    if tunnel["provider"] != "file":
        print("Finding the closest servers...")
        tunnel["servers"] = nearest(tunnel["servers"], options.country)
    old = load()
    save(tunnel)
    release(old)
    os.makedirs(os.path.dirname(DROPIN), exist_ok=True)
    write(DROPIN, DROPIN_TEXT)
    sh("systemctl", "daemon-reload")
    sh("systemctl", "enable", "blanketfort-vpn.service")
    sh("systemctl", "restart", "blanketfort-vpn.service")
    sh("systemctl", "restart", "blanketfort-torrent.service")
    if not wait_until_up(45):
        print("The VPN is set up but has not connected yet. Downloads wait until it does. "
              "Check again with: sudo fort vpn status")
        sys.exit(NOT_YET)
    do_status(options)


def wait_until_up(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            with open(STATUS, encoding="utf-8") as handle:
                if json.load(handle)["up"]:
                    return True
        except (OSError, ValueError):
            pass
        time.sleep(1)
    return False


def same_network(pid):
    try:
        return os.stat(f"/proc/{pid}/ns/net").st_ino == os.stat(f"/run/netns/{NAMESPACE}").st_ino
    except FileNotFoundError:
        return False


def seen_as(*inside):
    """The address that the rest of the internet sees. This asks a server by number, because the
    tunnel has its own name lookups."""
    ask = "import urllib.request as u; print(u.urlopen('https://1.1.1.1/cdn-cgi/trace', timeout=8).read(4000).decode())"
    found = re.search(r"^ip=([0-9a-fA-F.:]+)$", sh(*inside, "python3", "-c", ask, check=False), re.M)
    return found and found[1]


def do_status(options):
    if not load():
        print("No VPN. Downloads use this server's own address.")
        return
    try:
        with open(STATUS, encoding="utf-8") as handle:
            status = json.load(handle)
    except (OSError, ValueError):
        status = {"up": False, "place": "", "server": ""}
    if not status["up"]:
        print("The VPN is down. Downloads are paused until it is back.")
        return
    print(f"The VPN is up: {status['place']} ({status['server']}).")
    # Look at the running process rather than trusting the configuration.
    for _ in range(5):              # it may be in the middle of restarting
        pid = sh("systemctl", "show", "-P", "MainPID", "blanketfort-torrent.service", check=False)
        inside = pid not in ("", "0") and same_network(pid)
        if inside:
            break
        time.sleep(1)
    if pid in ("", "0"):
        print("The torrent client is not running.")
    elif not inside:
        sys.exit("WARNING: the torrent client is NOT inside the VPN. Stop it now with: "
                 "sudo systemctl stop blanketfort-torrent")
    else:
        links = [link["ifname"] for link in json.loads(sh("ip", "-n", NAMESPACE, "-j", "link"))]
        print(f"The torrent client is inside it and can see no other network ({', '.join(links)}).")
        if options:                 # `fort status` is quick and asks nobody
            through, direct = seen_as("ip", "netns", "exec", NAMESPACE), seen_as()
            if through and through == direct:
                sys.exit(f"WARNING: other people still see this server's own address, {direct}.")
            if through:
                print(f"Other people in a torrent see {through}" + (f", not this server's {direct}." if direct else "."))


def do_switch(_options):
    tunnel = load()
    if not tunnel or len(tunnel["servers"]) < 2:
        raise Problem("there is no other server to switch to")
    tunnel["servers"] = tunnel["servers"][1:] + tunnel["servers"][:1]
    save(tunnel)
    sh("systemctl", "restart", "blanketfort-vpn.service")
    sh("systemctl", "restart", "blanketfort-torrent.service")
    wait_until_up(45)
    do_status(_options)


def do_off(_options):
    tunnel = load()
    running = sh("systemctl", "is-active", "blanketfort-torrent.service", check=False) == "active"
    sh("systemctl", "disable", "--now", "blanketfort-vpn.service", check=False)
    shutil.rmtree(os.path.dirname(CONFIG), ignore_errors=True)
    if os.path.exists(DROPIN):
        os.unlink(DROPIN)
    sh("systemctl", "daemon-reload")
    if running:                 # but not while everything is being taken down
        sh("systemctl", "restart", "blanketfort-torrent.service")
    account = None
    if tunnel and tunnel["provider"] == "mullvad" and sys.stdin.isatty():
        account = getpass.getpass("Mullvad account number, to free the device slot (Enter to skip): ")
    release(tunnel, account)
    print("VPN off. Downloads now use this server's own address.")
