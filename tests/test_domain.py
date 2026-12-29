"""The domain check that setup does, against name servers made up here."""

import os
import random
import socket
import struct
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import domain
from app.domain import A, AAAA, CNAME, NS

HERE = "203.0.113.7"


def encoded(name):
    return b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0"


class FakeServer:
    """Answers from a list of (owner, kind, value). A CNAME answers every question about its name."""

    def __init__(self, address, records, port=0, garbage=None):
        self.records, self.garbage, self.asked = records, garbage, []
        self.line = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.line.bind((address, port))
        self.port = self.line.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                query, whom = self.line.recvfrom(512)
            except OSError:
                return
            name, place = domain.read_name(query, 12)
            kind = struct.unpack(">H", query[place:place + 2])[0]
            self.asked.append((name, kind))
            if self.garbage:
                self.line.sendto(self.garbage(query), whom)
                continue
            answers = [r for r in self.records if r[0] == name and r[1] in (kind, CNAME)]
            for _, sort, onward in list(answers):        # a resolver adds what the other name has
                if sort == CNAME:
                    answers += [r for r in self.records if r[0] == onward and r[1] == kind]
            known = any(r[0] == name for r in self.records)
            reply = query[:2] + struct.pack(">5H", 0x8400 if known else 0x8403, 1, len(answers), 0, 0) + query[12:]
            for owner, sort, value in answers:
                data = socket.inet_pton(socket.AF_INET, value) if sort == A else \
                    socket.inet_pton(socket.AF_INET6, value) if sort == AAAA else encoded(value)
                # The usual shorthand: "the same name as in the question"
                reply += (b"\xc0\x0c" if owner == name else encoded(owner)) + struct.pack(">2HIH", sort, 1, 60, len(data)) + data
            self.line.sendto(reply, whom)


class Domain(unittest.TestCase):
    def ask(self, name, records, remembered=(), here=HERE, **options):
        """`records` is what the domain's own server says, `remembered` what everyone else still
        believes about it."""
        everyone = FakeServer("127.0.0.1", [("example.org", NS, "ns.example.org"), ("other.net", NS, "ns.example.org"), *remembered])
        owner = FakeServer("127.0.0.2", records, everyone.port, **options)
        self.addCleanup(everyone.line.close)
        self.addCleanup(owner.line.close)
        self.owner = owner
        with mock.patch.multiple(domain, PORT=everyone.port, resolvers=lambda: ["127.0.0.1"], own_addresses=lambda: {"2001:db8::7"},
                                 look_up=lambda n: ["127.0.0.2"] if n == "ns.example.org" else []):
            return domain.check(name, here)

    def test_what_people_type(self):
        for typed, meant in (("cinema.example.org", "cinema.example.org"), (" https://Cinema.Example.org/room#ABC ", "cinema.example.org"),
                             ("example.org.", "example.org"), ("example.org:8443", "example.org"), ("http://example.org:80/x", "example.org"),
                             ("kinö.example.org", "xn--kin-una.example.org"), ("203.0.113.7", "203.0.113.7"),
                             ("https://203.0.113.7:443", "203.0.113.7"), ("[2001:DB8::7]", "2001:db8::7"), ("2001:db8:0::7", "2001:db8::7"),
                             ("https://[2001:db8::7]:443/", "2001:db8::7"), ("xn--kin-una.example.org", "xn--kin-una.example.org")):
            with self.subTest(typed):
                self.assertEqual(domain.tidy(typed), meant)
        for nonsense in ("", "cinema", "localhost", "a b.org", "*.example.org", "-x.example.org", "example..org", "1.2.3", "300.1.1.1",
                         "exa_mple.org", "a" * 64 + ".org", ".".join(["abcdefgh"] * 40), "$(id).example.org", "example.org;id", "x@", "1:2"):
            with self.subTest(nonsense):
                self.assertIsNone(domain.tidy(nonsense))

    def test_a_record_that_was_only_just_added(self):
        fine, words = self.ask("cinema.example.org", [("cinema.example.org", A, HERE)])
        self.assertTrue(fine, words)
        self.assertIn("leads to this server", words)

    def test_both_kinds_of_address(self):
        self.assertTrue(self.ask("example.org", [("example.org", A, HERE), ("example.org", AAAA, "2001:db8::7")])[0])

    def test_no_record_yet(self):
        fine, words = self.ask("cinema.example.org", [])
        self.assertFalse(fine)
        for part in ("does not lead anywhere yet", "Type   A\n", "Name   cinema   (or in full: cinema.example.org)", "Value  " + HERE):
            self.assertIn(part, words)
        self.assertIn("Name   @ ", self.ask("example.org", [])[1])
        self.assertIn("Type   AAAA\n", self.ask("example.org", [], here="2001:db8::7")[1])

    def test_somewhere_else(self):
        fine, words = self.ask("cinema.example.org", [("cinema.example.org", A, "104.21.3.4")])
        self.assertFalse(fine)
        self.assertIn("leads to 104.21.3.4, which is not this server", words)
        self.assertIn("DNS only", words)

    def test_here_and_somewhere_else(self):
        fine, words = self.ask("cinema.example.org", [("cinema.example.org", A, HERE), ("cinema.example.org", AAAA, "2001:db8::bad")])
        self.assertFalse(fine)
        self.assertIn("delete the AAAA record", words)
        self.assertIn("2001:db8::bad", words)

    def test_a_name_that_stands_for_another(self):
        self.assertTrue(self.ask("cinema.example.org", [("cinema.example.org", CNAME, "home.other.net"), ("home.other.net", A, HERE)])[0])
        # Asked who is in charge of such a name, resolvers tell about the other one.
        fine, words = self.ask("cinema.example.org", [], remembered=[("cinema.example.org", CNAME, "other.net")])
        self.assertIn("Name   cinema ", words)
        # Going round in circles
        self.assertFalse(self.ask("a.example.org", [("a.example.org", CNAME, "b.example.org"), ("b.example.org", CNAME, "a.example.org")])[0])

    def test_nobody_answers(self):
        def refuse(query):
            return query[:2] + struct.pack(">5H", 0x8005, 1, 0, 0, 0) + query[12:]
        self.assertFalse(self.ask("cinema.example.org", [], garbage=refuse)[0])
        with mock.patch.multiple(domain, resolvers=lambda: [], look_up=lambda n: [HERE, "127.0.1.1"]):
            self.assertTrue(domain.check("cinema.example.org", HERE)[0])
        with mock.patch.multiple(domain, resolvers=lambda: [], look_up=lambda n: ["127.0.1.1"]):
            self.assertIn("could not be looked up", domain.check("cinema.example.org", HERE)[1])

    def test_nonsense_from_a_name_server(self):
        dice = random.Random(7)

        def noise(query):
            kind = dice.randrange(4)
            head = query[:2] + struct.pack(">5H", 0x8400, 1, dice.randrange(1, 9), 0, 0) + query[12:]
            if kind == 0:
                return dice.randbytes(dice.randrange(1, 200))
            if kind == 1:
                return head + dice.randbytes(dice.randrange(200))
            if kind == 2:                                       # a name that points at itself
                return head + struct.pack(">H", 0xC000 | len(head)) + b"\0" * 20
            return head + b"\xc0\x0c" + struct.pack(">2HIH", A, 1, 60, dice.randrange(60000)) + b"\1\2\3\4"
        for _ in range(150):
            self.assertFalse(self.ask("cinema.example.org", [], garbage=noise)[0])


if __name__ == "__main__":
    unittest.main()
