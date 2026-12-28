"""HTTPS certificates from Let's Encrypt, for a domain or for a bare IP address.

This is a small amount of glue around python3-acme, the library certbot itself is built on.
Certbot 5.4 and later can request IP address certificates, but Debian 13 ships 4.0, which
refuses. When Debian catches up, this file can be replaced by certbot.

Run by a systemd timer twice a day. It does nothing until renewal is due.
"""

import datetime
import ipaddress
import os
import sys
import time

import josepy
import requests
from acme import challenges, client, crypto_util, errors, messages
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from .config import CONF, RUN, STATE

FOLDER = os.path.join(STATE, "tls")
CHAIN, KEY, ACCOUNT = (os.path.join(FOLDER, n) for n in ("fullchain.pem", "key.pem", "account.pem"))
WEBROOT = os.path.join(RUN, "acme")


def pem(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


def write(path, data):
    temporary = f"{path}.new"
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "wb") as out:
        out.write(data)
    os.replace(temporary, path)


def the_ip(host):
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def self_signed(host):
    """A stand-in, so the site can start before (or without) Let's Encrypt."""
    key, now = ec.generate_private_key(ec.SECP256R1()), datetime.datetime.now(datetime.timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Blanketfort stand-in")])
    address = the_ip(host)
    subject = x509.IPAddress(address) if address else x509.DNSName(host)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - datetime.timedelta(hours=1))
                   .not_valid_after(now + datetime.timedelta(days=30))
                   .add_extension(x509.SubjectAlternativeName([subject]), critical=False)
                   .sign(key, hashes.SHA256()))
    write(KEY, pem(key))
    write(CHAIN, certificate.public_bytes(serialization.Encoding.PEM))


def current(host):
    """(is from a real authority, needs renewing) for the certificate in place now."""
    try:
        with open(CHAIN, "rb") as handle:
            certificate = x509.load_pem_x509_certificate(handle.read())
        names = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        found = [str(v) for v in names.get_values_for_type(x509.IPAddress)] \
            + names.get_values_for_type(x509.DNSName)
    except (OSError, ValueError, x509.ExtensionNotFound):
        return False, True
    real = certificate.issuer != certificate.subject and host in found
    life = certificate.not_valid_after_utc - certificate.not_valid_before_utc
    left = certificate.not_valid_after_utc - datetime.datetime.now(datetime.timezone.utc)
    # Six-day certificates renew at half-life, longer ones with a third left.
    return real, not real or left < life / (2 if life < datetime.timedelta(days=10) else 3)


def account_key():
    try:
        with open(ACCOUNT, "rb") as handle:
            key = serialization.load_pem_private_key(handle.read(), None)
    except FileNotFoundError:
        key = ec.generate_private_key(ec.SECP256R1())
        write(ACCOUNT, pem(key))
    return josepy.JWKEC(key=key)


def issue(host):
    address = the_ip(host)
    network = client.ClientNetwork(account_key(), alg=josepy.ES256, user_agent="blanketfort")
    directory = client.ClientV2.get_directory(CONF["ACME_DIRECTORY"], network)
    acme = client.ClientV2(directory, network)
    try:
        network.account = acme.new_account(
            messages.NewRegistration.from_data(terms_of_service_agreed=True))
    except errors.ConflictError as known:
        network.account = acme.query_registration(
            messages.RegistrationResource(uri=known.location, body=messages.Registration()))
    key = pem(ec.generate_private_key(ec.SECP256R1()))
    request = crypto_util.make_csr(key, domains=None if address else [host],
                                   ipaddrs=[address] if address else None)
    # Let's Encrypt only issues certificates for IP addresses in its six-day profile.
    order = acme.new_order(request, profile="shortlived" if address else None)
    written = []
    try:
        for authorization in order.authorizations:
            if authorization.body.status == messages.STATUS_VALID:
                continue
            offer = next(c for c in authorization.body.challenges
                         if isinstance(c.chall, challenges.HTTP01))
            response, proof = offer.response_and_validation(network.key)
            path = os.path.join(WEBROOT, offer.chall.path.lstrip("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="ascii") as handle:
                handle.write(proof)
            written.append(path)
            acme.answer_challenge(offer, response)
        order = acme.poll_and_finalize(
            order, datetime.datetime.now() + datetime.timedelta(seconds=120))
    finally:
        for path in written:
            os.unlink(path)
    write(KEY, key)
    write(CHAIN, order.fullchain_pem.encode())


def explain(problem):
    if isinstance(problem, errors.ValidationError):
        details = [c.error.detail for a in problem.failed_authzrs for c in a.body.challenges if c.error]
        return "; ".join(details) or "the server could not prove it owns this address"
    if isinstance(problem, requests.RequestException):
        return "this server could not connect to the certificate service"
    return getattr(problem, "detail", None) or str(problem) or type(problem).__name__


def main():
    os.umask(0o022)
    host = CONF["HOST"]
    real, due = current(host)
    if "--stand-in" in sys.argv:
        if not real:
            self_signed(host)
        return
    if "--due" in sys.argv:         # systemd asks this first and skips the rest if not
        sys.exit(0 if due else 1)
    for attempt in range(3):
        try:
            issue(host)
            print("new certificate installed", file=sys.stderr)
            return
        except (errors.Error, messages.Error, OSError, ValueError) as problem:
            print("Let's Encrypt:", explain(problem), file=sys.stderr)
            if isinstance(problem, messages.Error) and "rateLimited" in (problem.typ or ""):
                break
            time.sleep(5 * (attempt + 1))
    sys.exit(1)
