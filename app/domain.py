"""A domain name for this server: tidying up what was typed, and seeing whether it leads here.

install.sh runs this before anything has been installed, so it uses the standard library only.

It asks the domain's own name servers. Others remember their last answer, and that includes "there
is no such name", often for an hour. Someone who has just added the record should not have to wait
for that. Let's Encrypt asks the same servers.
"""

import ipaddress
import re
import secrets
import socket
import struct
import subprocess
import sys

A, NS, CNAME, AAAA = 1, 2, 5, 28
PORT = 53
NO_ANSWER = (OSError, ValueError, IndexError, struct.error)


def tidy(typed):
    """The name or address in whatever was typed or pasted, or None. A whole link is fine."""
    host = re.sub(r"^\w+://", "", typed.strip().lower())
    host = re.split(r"[/?#]", host)[0]
    if host.count(":") < 2 or "]" in host:
        host = re.sub(r":\d*$", "", host).strip("[]")
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    try:
        host = host.rstrip(".").encode("idna").decode()
    except UnicodeError:
        return None
    part = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
    return host if len(host) < 254 and re.fullmatch(rf"(?:{part}\.)+(?=.*[a-z]){part}", host) else None


# Just enough DNS to put one question to one server

def read_name(reply, place):
    """A name in a reply, and where it ends. It can continue at an earlier place."""
    parts, end = [], None
    for _ in range(130):
        size = reply[place]
        if size >= 192:
            end = end or place + 2
            place = (size & 63) << 8 | reply[place + 1]
        elif size:
            parts.append(reply[place + 1:place + 1 + size].decode("ascii"))
            place += 1 + size
        else:
            return ".".join(parts).lower(), end or place + 1
    raise ValueError("a name that never ends")


def ask(server, name, kind):
    """The records a server answers with, as (name, kind, value)."""
    number = secrets.token_bytes(2)
    question = b"".join(bytes([len(part)]) + part.encode("ascii") for part in name.split(".")) \
        + b"\0" + struct.pack(">2H", kind, 1)
    with socket.socket(socket.AF_INET6 if ":" in server else socket.AF_INET, socket.SOCK_DGRAM) as line:
        line.settimeout(2)
        line.connect((server, PORT))
        line.send(number + struct.pack(">5H", 0x0100, 1, 0, 0, 0) + question)
        reply = line.recv(4096)
    flags, _, answers = struct.unpack(">3H", reply[2:8])
    if reply[:2] != number or flags & 15 not in (0, 3):         # 3: there is no such name
        raise ValueError("not an answer to this question")
    place, found = 12 + len(question), []
    for _ in range(answers):
        owner, place = read_name(reply, place)
        sort, _, _, size = struct.unpack(">2HIH", reply[place:place + 10])
        place += 10
        if sort in (NS, CNAME):
            found.append((owner, sort, read_name(reply, place)[0]))
        elif sort in (A, AAAA):
            found.append((owner, sort, str(ipaddress.ip_address(reply[place:place + size]))))
        place += size
    return found


def resolvers():
    with open("/etc/resolv.conf", encoding="utf-8", errors="replace") as handle:
        return re.findall(r"^nameserver\s+([0-9a-fA-F.:]+)\s*$", handle.read(), re.M)


def in_charge(name):
    """The domain that a name belongs to, and the addresses of the servers in charge of it."""
    parts = name.split(".")
    for start in range(len(parts) - 1):          # cinema.example.org, then example.org
        zone = ".".join(parts[start:])
        for resolver in resolvers():
            try:
                servers = [value for owner, sort, value in ask(resolver, zone, NS) if sort == NS and owner == zone]
            except NO_ANSWER:
                continue
            if servers:
                return zone, [where for server in sorted(servers)[:3] for where in look_up(server)]
            break
    return "", []


def look_up(name):
    """What this server's own settings make of a name."""
    try:
        return sorted({found[4][0] for found in socket.getaddrinfo(name, PORT, type=socket.SOCK_DGRAM)})
    except (OSError, UnicodeError):
        return []


def leads_to(name, hops=0):
    """The domain a name belongs to, and every address it leads to. None: could not find out."""
    zone, servers = in_charge(name)
    for server in servers:
        try:
            found = ask(server, name, A) + ask(server, name, AAAA)
        except NO_ANSWER:
            continue
        addresses = {value for _, sort, value in found if sort in (A, AAAA)}
        onward = [value for _, sort, value in found if sort == CNAME]
        if onward and not addresses and hops < 5:
            addresses = leads_to(onward[-1], hops + 1)[1]
        return zone, addresses
    # Leaves out what this server calls itself in its own list of names.
    return zone, {a for a in look_up(name) if not ipaddress.ip_address(a).is_loopback} or None


def own_addresses():
    shown = subprocess.run(["ip", "-o", "addr", "show", "scope", "global"],
                           capture_output=True, text=True, check=False).stdout
    found = (ipaddress.ip_address(a) for a in re.findall(r" inet6? ([0-9a-f.:]+)", shown))
    return {str(address) for address in found if address.is_global}


def check(name, here):
    """(all is well, what to tell the person). `here` is this server's address."""
    zone, found = leads_to(name)
    if found is None and not zone:
        return False, f"{name} could not be looked up. If it is new, give it a few minutes."
    found, mine = found or set(), own_addresses() | {here}
    right, wrong = found & mine, sorted(found - mine)
    if right and not wrong:
        return True, f"{name} leads to this server."
    if right:
        kind = "AAAA" if ":" in wrong[0] else "A"
        return False, (f"{name} leads to this server, but also to {wrong[0]}, which is another one.\n"
                       f"Where you manage the domain, delete the {kind} record with that address.")
    short = "@" if name == zone else name[:-len(zone) - 1] if zone else name
    record = (f"\n\n    Type   {'AAAA' if ':' in here else 'A'}\n    Name   {short}"
              + (f"   (or in full: {name})" if short != name else "") + f"\n    Value  {here}\n")
    if not wrong:
        return False, f"{name} does not lead anywhere yet. Where you manage the domain, add this record:{record}"
    return False, (f"{name} leads to {wrong[0]}, which is not this server. Where you manage the domain,\n"
                   f"change its record to this:{record}\n"
                   "If Cloudflare or a similar service stands in between, set this name to \"DNS only\".")


if __name__ == "__main__":
    if sys.argv[1] == "tidy":
        print(tidy(sys.argv[2]) or "")
    else:
        fine, words = check(sys.argv[2], sys.argv[3])
        print(words)
        sys.exit(0 if fine else 1)
