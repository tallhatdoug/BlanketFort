"""Codes, tokens and signed links. Standard library only."""

import base64
import collections
import hashlib
import hmac
import ipaddress
import secrets
import time

# No 0/O, 1/I/L or U, so a code can be read aloud or typed with a TV remote.
ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_token():
    return secrets.token_urlsafe(32)


def digest(token):
    """What is stored for a cookie. A leaked database does not contain usable cookies."""
    return hashlib.sha256(token.encode()).digest()


def new_code(length):
    return "".join(secrets.choice(ALPHABET) for _ in range(length))


def grouped(code, size=4):
    return "-".join(code[i:i + size] for i in range(0, len(code), size))


def clean_code(text):
    """What was typed or pasted, down to its letters. From a whole link, the code at its end."""
    return "".join(c for c in text.rpartition("#")[2].upper() if c in ALPHABET)[:64] if isinstance(text, str) else ""


def hash_code(code, log_n=15):
    """The host's code opens everything, so only this is kept of it."""
    salt = secrets.token_bytes(16)
    key = _scrypt(code, salt, log_n)
    return f"scrypt${log_n}${salt.hex()}${key.hex()}"


def check_code(code, stored):
    try:
        _, log_n, salt, key = stored.split("$")
        return hmac.compare_digest(_scrypt(code, bytes.fromhex(salt), int(log_n)),
                                   bytes.fromhex(key))
    except ValueError:
        return False


def _scrypt(code, salt, log_n):
    return hashlib.scrypt(code.encode(), salt=salt, n=1 << log_n, r=8, p=1,
                          maxmem=128 << 20, dklen=32)


def sign_link(key, media_id, expires):
    mac = hmac.new(bytes.fromhex(key), f"{media_id}/{expires}".encode(), hashlib.sha256)
    return base64.urlsafe_b64encode(mac.digest()[:18]).decode()


def link_is_good(key, media_id, expires, signature, now=None):
    now = time.time() if now is None else now
    return (expires.isdigit() and int(expires) > now
            and hmac.compare_digest(sign_link(key, media_id, expires), signature))


def network_of(ip):
    """One home or attacker counts once: a whole IPv6 /64, or a single IPv4 address."""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return "unknown"
    if address.version == 6:
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network((address, 64), strict=False))
    return str(address)


class FailureLimiter:
    """Refuses a network that has failed too often recently. Successes cost nothing."""

    def __init__(self, limit, window, clock=time.monotonic, capacity=20000):
        self.limit, self.window, self.clock, self.capacity = limit, window, clock, capacity
        self.failures = collections.OrderedDict()

    def _recent(self, key):
        cutoff = self.clock() - self.window
        return [t for t in self.failures.get(key, ()) if t > cutoff]

    def blocked(self, key):
        return len(self._recent(key)) >= self.limit

    def fail(self, key):
        self.failures[key] = self._recent(key)[-self.limit:] + [self.clock()]
        self.failures.move_to_end(key)
        while len(self.failures) > self.capacity:
            self.failures.popitem(last=False)
