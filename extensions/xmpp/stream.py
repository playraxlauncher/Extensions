"""An XMPP stream: XML that never ends, over a connection that is encrypted before anything is said on it.

Nothing here knows about Playrax. The connection is a thread of its own, and
what it hears is handed on, one element after the other.
"""

from __future__ import annotations

import base64
import collections
import hashlib
import hmac
import logging
import secrets
import select
import socket
import ssl
import threading
import time
from collections.abc import Callable
from xml.etree.ElementTree import Element
from xml.parsers import expat
from xml.sax.saxutils import escape, quoteattr

log = logging.getLogger("playrax.ext.xmpp")

CLIENT, STREAMS = "jabber:client", "http://etherx.jabber.org/streams"
TLS, SASL, BIND = "urn:ietf:params:xml:ns:xmpp-tls", "urn:ietf:params:xml:ns:xmpp-sasl", "urn:ietf:params:xml:ns:xmpp-bind"
#: The largest one element may be, in bytes, how deep it may go, and how often a password may be hashed because a server says so.
MOST, DEEPEST, ROUNDS = 8 << 20, 80, 1_000_000
REGISTER = "jabber:iq:register"


class Refused(Exception):
    """``str`` is a word there is a text for."""


def el(name: str, ns: str = CLIENT, text: str | None = None, /, *inside, **attributes) -> Element:
    """One element. An attribute that is a word of Python's is written with ``_`` after it."""
    out = Element(f"{{{ns}}}{name}", {k.rstrip("_"): str(v) for k, v in attributes.items() if v is not None})
    out.text = text
    out.extend([i for i in inside if i is not None])
    return out


_NEVER = dict.fromkeys(c for c in range(32) if c not in (9, 10, 13))


def words_of(one: Element, around: str = CLIENT) -> str:
    """An element as text. Every namespace is said where it begins and never given a short name: not every server knows those."""
    ns, _, name = one.tag[1:].partition("}")
    out = [f"<{name}", f" xmlns={quoteattr(ns)}" if ns != around else "", *(f" {k}={quoteattr(v.translate(_NEVER))}" for k, v in one.attrib.items() if v is not None and not k.startswith("{"))]
    inside = [escape((one.text or "").translate(_NEVER)), *(words_of(c, ns) + escape((c.tail or "").translate(_NEVER)) for c in one)]
    return "".join([*out, ">", *inside, f"</{name}>"] if any(inside) else [*out, "/>"])


class Reader:
    """Makes elements of what comes in, those directly under the first. What a stream has no use for is not put up with."""

    def __init__(self, begun: Callable[[dict], None], heard: Callable[[Element], None]):
        self._begun, self._heard, self._open = begun, heard, []
        self._size = 0
        self._parser = p = expat.ParserCreate(namespace_separator="}")
        p.buffer_text = True
        p.StartElementHandler, p.EndElementHandler, p.CharacterDataHandler = self._start, self._end, self._text
        p.StartDoctypeDeclHandler = p.ProcessingInstructionHandler = p.EntityDeclHandler = self._never

    @staticmethod
    def _never(*_):
        raise Refused("nonsense")

    def feed(self, data: bytes) -> None:
        self._size += len(data)
        if self._size > MOST:
            raise Refused("nonsense")
        try:
            self._parser.Parse(data, False)
        except expat.ExpatError:
            raise Refused("nonsense") from None

    @staticmethod
    def _named(name: str) -> str:
        return f"{{{name}" if "}" in name else name

    def _start(self, name: str, attributes: dict) -> None:
        one = Element(self._named(name), {self._named(k): v for k, v in attributes.items()})
        if not self._open:
            self._begun(attributes)
        elif len(self._open) > 1:
            self._open[-1].append(one)
        if len(self._open) > DEEPEST:
            raise Refused("nonsense")
        self._open.append(one)

    def _end(self, _name: str) -> None:
        one = self._open.pop()
        if len(self._open) == 1:
            self._size = 0
            self._heard(one)
        elif not self._open:
            raise Refused("dropped")

    def _text(self, data: str) -> None:
        if len(self._open) > 1:
            at = self._open[-1]
            if len(at):
                at[-1].tail = (at[-1].tail or "") + data
            else:
                at.text = (at.text or "") + data


class Scram:
    """Proves that somebody knows the password without saying it, and has the server prove that it does as well."""

    def __init__(self, user: str, password: str, name: str = "SHA-256"):
        self._hash = {"SHA-1": "sha1", "SHA-256": "sha256", "SHA-512": "sha512"}[name]
        self._password = password.encode()
        self._nonce = secrets.token_urlsafe(24)
        self._bare = f"n={user.replace('=', '=3D').replace(',', '=2C')},r={self._nonce}"
        self._proves = b""

    def first(self) -> bytes:
        return f"n,,{self._bare}".encode()

    def second(self, said: bytes) -> bytes:
        parts = dict(p.split("=", 1) for p in said.decode().split(",") if "=" in p)
        rounds = int(parts.get("i") or 0)
        if not parts.get("r", "").startswith(self._nonce) or not 1000 <= rounds <= ROUNDS:
            raise Refused("nonsense")
        mac = lambda key, data: hmac.new(key, data, self._hash).digest()                     # noqa: E731
        salted = hashlib.pbkdf2_hmac(self._hash, self._password, base64.b64decode(parts["s"]), rounds)
        plain = f"c=biws,r={parts['r']}"
        about = f"{self._bare},{said.decode()},{plain}".encode()
        key = mac(salted, b"Client Key")
        proof = bytes(a ^ b for a, b in zip(key, mac(hashlib.new(self._hash, key).digest(), about), strict=True))
        self._proves = mac(mac(salted, b"Server Key"), about)
        return f"{plain},p={base64.b64encode(proof).decode()}".encode()

    def last(self, said: bytes) -> bool:
        parts = dict(p.split("=", 1) for p in said.decode().split(",") if "=" in p)
        return bool(self._proves) and hmac.compare_digest(base64.b64decode(parts.get("v") or ""), self._proves)


class Stream:
    """``places`` are ``(host, port, encrypted from the start)``, tried one after the other.

    ``ready(address)`` is called once somebody is signed in, ``heard`` with
    every element after that, and ``ended`` with a word for why it is over.
    All on this connection's own thread, which does all of it.

    With ``signs_up`` nobody signs in: an account is made instead (XEP-0077). It is
    told ``("form", query)`` with what the server wants to know, ``("made", None)``,
    or ``("wrong", condition)``; :meth:`answer` sends what somebody filled in.
    """

    def __init__(self, user: str, domain: str, password: str, places: list[tuple[str, int, bool]], *, ready: Callable[[str], None], heard: Callable[[Element], None], ended: Callable[[str], None], trust: str = "", resource: str = "",
                 signs_up: Callable[[str, object], None] | None = None):
        self.user, self.domain, self._password, self.places, self.trust, self.resource = user, domain, password, places, trust, resource
        self._signs_up, self._asked_form = signs_up, False
        self._ready, self._heard, self._ended = ready, heard, ended
        self._out: collections.deque[bytes] = collections.deque()
        self._bell, self._ear = socket.socketpair()
        self._bell.setblocking(False)
        self._ear.setblocking(False)
        self._over = self._in = self._safe = False
        self._reader: Reader | None = None
        self._scram: Scram | None = None
        self._again = False                                      # a new stream begins in this one
        threading.Thread(target=self._run, name=f"xmpp-{domain}", daemon=True).start()

    # ── from outside ──
    def send(self, one: Element) -> None:
        self._put(words_of(one).encode())

    def ask_form(self) -> None:
        self.send(el("iq", CLIENT, None, el("query", REGISTER), type="get", id="reg"))

    def answer(self, query: Element) -> None:
        self.send(el("iq", CLIENT, None, query, type="set", id="reg-set"))

    def close(self) -> None:
        if not self._over:
            self._over = True
            self._put(b"</stream:stream>")

    def _put(self, data: bytes) -> None:
        self._out.append(data)
        try:
            self._bell.send(b"!")
        except OSError:
            pass

    # ── the connection ──
    def _run(self) -> None:
        why, wire = "unreachable", None
        for host, port, tls in self.places:
            try:
                wire = socket.create_connection((host, port), timeout=12)
                self._wire = self._lock(wire) if tls else wire
                self._safe = tls
                self._go()
                why = "dropped"
            except ssl.SSLCertVerificationError:
                why = "certificate"
            except Refused as exc:
                why = str(exc)
            except (OSError, ValueError, KeyError) as exc:
                log.info("%s: %s", self.domain, type(exc).__name__)
                why = "dropped" if self._in else "unreachable"
            finally:
                if wire is not None:
                    getattr(self, "_wire", wire).close()
            if self._in or self._over or self._asked_form or why in ("password", "open"):
                break
        self._bell.close()
        self._ear.close()
        self._ended("" if self._over else why)

    def _lock(self, wire: socket.socket) -> ssl.SSLSocket:
        """The certificate has to be for the domain somebody has an account at, whatever machine that is on."""
        wire.setblocking(True)
        wire.settimeout(12)
        about = ssl.create_default_context(cafile=self.trust or None)
        about.minimum_version = ssl.TLSVersion.TLSv1_2
        return about.wrap_socket(wire, server_hostname=self.domain)

    def _begin(self) -> None:
        self._reader = Reader(lambda _a: None, self._hear)
        self._out.appendleft(f"<?xml version='1.0'?><stream:stream to='{self.domain}' version='1.0' xml:lang='en' xmlns='{CLIENT}' xmlns:stream='{STREAMS}'>".encode())

    def _go(self) -> None:
        self._out.clear()
        self._begin()
        self._wire.setblocking(False)
        waiting, heard, asked = b"", time.monotonic(), False
        while True:
            while self._out:
                waiting += self._out.popleft()
            if waiting:
                try:
                    waiting = waiting[self._wire.send(waiting):]
                except (ssl.SSLWantReadError, ssl.SSLWantWriteError, BlockingIOError):
                    pass
            if self._over and not self._out and not waiting:
                return
            if not (self._safe and self._wire.pending()):
                select.select([self._wire, self._ear], [self._wire] if waiting else [], [], 20.0)
            try:
                self._ear.recv(4096)
            except BlockingIOError:
                pass
            while True:
                try:
                    some = self._wire.recv(65536)
                except (ssl.SSLWantReadError, ssl.SSLWantWriteError, BlockingIOError):
                    break
                if not some:
                    return
                heard, asked = time.monotonic(), False
                self._reader.feed(some)
                if self._again:                                  # what comes now belongs to the new one
                    self._again = False
                    self._begin()
                    break
            quiet = time.monotonic() - heard
            if quiet > (90 if asked else 60 if self._in else 600 if self._asked_form else 25):  # nobody has said anything: is it still there? While a form is filled in, that is us.
                if asked or not self._in:
                    return
                asked = True
                self.send(el("iq", CLIENT, None, el("ping", "urn:xmpp:ping"), type="get", id=f"ping{secrets.token_hex(4)}", to=self.domain))

    # ── getting in ──
    def _hear(self, one: Element) -> None:
        if self._in:
            return self._heard(one)
        name = one.tag
        if name == f"{{{STREAMS}}}features":
            self._features(one)
        elif name == f"{{{TLS}}}proceed":
            self._wire = self._lock(self._wire)
            self._wire.setblocking(False)
            self._safe = self._again = True
        elif name == f"{{{SASL}}}challenge":
            said = base64.b64decode(one.text or "")
            self.send(el("response", SASL, base64.b64encode(self._scram.second(said)).decode() if b"r=" in said else None))
        elif name == f"{{{SASL}}}success":
            if self._scram is not None and not self._scram.last(base64.b64decode(one.text or "")):
                raise Refused("nonsense")                        # it does not know the password, and is not who it says
            self._again = True
        elif name == f"{{{SASL}}}failure":
            raise Refused("password")
        elif name == f"{{{CLIENT}}}iq" and one.get("id") == "bind":
            address = one.findtext(f"{{{BIND}}}bind/{{{BIND}}}jid")
            if one.get("type") != "result" or not address:
                raise Refused("dropped")
            self._in = True
            self._ready(address)
        elif name == f"{{{STREAMS}}}error":
            raise Refused("dropped")
        elif name == f"{{{CLIENT}}}iq" and (one.get("id") or "").startswith("reg") and self._signs_up is not None:
            if one.get("type") == "result":
                query = one.find(f"{{{REGISTER}}}query")
                self._signs_up(*(("made", None) if one.get("id") == "reg-set" else ("form", query)))
            else:
                error = one.find(f"{{{CLIENT}}}error")
                self._signs_up("wrong", next((c.tag.split("}")[1] for c in error if not c.tag.endswith("}text")), "") if error is not None else "")

    def _features(self, one: Element) -> None:
        if not self._safe:
            if one.find(f"{{{TLS}}}starttls") is None:
                raise Refused("open")                            # a password is not said where everybody can hear it
            return self.send(el("starttls", TLS))
        if self._signs_up is not None:
            self._asked_form = True
            return self.ask_form()
        ways = [m.text for m in one.iterfind(f"{{{SASL}}}mechanisms/{{{SASL}}}mechanism")]
        if ways:
            way = next((w for w in ("SCRAM-SHA-512", "SCRAM-SHA-256", "SCRAM-SHA-1", "PLAIN") if w in ways), "")
            if not way:
                raise Refused("password")
            self._scram = Scram(self.user, self._password, way[6:]) if way != "PLAIN" else None
            first = self._scram.first() if self._scram is not None else f"\0{self.user}\0{self._password}".encode()
            return self.send(el("auth", SASL, base64.b64encode(first).decode(), mechanism=way))
        self.send(el("iq", CLIENT, None, el("bind", BIND, None, el("resource", BIND, self.resource) if self.resource else None), type="set", id="bind"))


__all__ = ["BIND", "CLIENT", "Reader", "Refused", "Scram", "Stream", "el", "words_of"]
