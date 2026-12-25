"""IRC as it is on the wire: one line after the other, over a connection that is encrypted as far as the network.

Nothing here knows about Playrax. The connection is a thread of its own, and
what it hears is handed on as :class:`Line`.
"""

from __future__ import annotations

import base64
import collections
import logging
import select
import socket
import ssl
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

log = logging.getLogger("playrax.ext.irc")

#: What of IRCv3 is asked for, where a network has it.
WANTED = ("message-tags", "server-time", "echo-message", "batch", "labeled-response", "multi-prefix", "userhost-in-names", "away-notify", "account-notify", "extended-join", "chghost", "setname", "invite-notify", "account-tag",
          "draft/chathistory", "chathistory", "draft/read-marker", "sasl", "twitch.tv/tags", "twitch.tv/commands", "twitch.tv/membership")
#: A line may be this long with everything there is to it, in bytes, and lines are not sent faster than this, in seconds, after the first few.
LONGEST, APART, AT_ONCE = 510, 0.6, 5
_OUT = {"\\": "\\\\", ";": "\\:", " ": "\\s", "\r": "\\r", "\n": "\\n"}
_IN = {"\\": "\\", ":": ";", "s": " ", "r": "\r", "n": "\n"}


@dataclass
class Line:
    command: str
    words: list[str] = field(default_factory=list)
    source: str = ""
    tags: dict[str, str] = field(default_factory=dict)

    @property
    def nick(self) -> str:
        return self.source.split("!")[0]

    def __getitem__(self, i: int) -> str:
        """The ``i``-th word, or nothing: what a server leaves out is no reason to stumble."""
        try:
            return self.words[i]
        except IndexError:
            return ""


def read(raw: str) -> Line | None:
    tags, source, rest = {}, "", raw.strip("\r\n")
    if rest.startswith("@"):
        some, _, rest = rest[1:].partition(" ")
        for one in some.split(";"):
            name, _, value = one.partition("=")
            out, chars = [], iter(value)
            for c in chars:
                out.append(_IN.get(follow, follow) if c == "\\" and (follow := next(chars, "")) else "" if c == "\\" else c)
            tags[name] = "".join(out)
    rest = rest.lstrip(" ")
    if rest.startswith(":"):
        source, _, rest = rest[1:].partition(" ")
    front, colon, last = rest.partition(" :")
    words = front.split()
    if not words:
        return None
    return Line(words[0].upper(), words[1:] + ([last] if colon else []), source, tags)


def write(command: str, *words: str, tags: dict[str, str] | None = None) -> str:
    """One line. A line's end in what somebody has typed would begin another command, so there is none."""
    some = [w.replace("\r", " ").replace("\n", " ").replace("\0", "") for w in words]
    if some and (not some[-1] or " " in some[-1] or some[-1].startswith(":")):
        some[-1] = f":{some[-1]}"
    if any(" " in w or not w or w.startswith(":") for w in some[:-1]):
        raise ValueError("only the last word may have spaces in it")
    front = "@" + ";".join(f"{k}={''.join(_OUT.get(c, c) for c in v)}" for k, v in tags.items()) + " " if tags else ""
    return front + " ".join([command, *some])


def cut(text: str, room: int) -> list[str]:
    """Words in pieces that fit, between words where that is possible."""
    out = []
    for line in text.split("\n"):
        left = line.rstrip()
        while len(left.encode()) > room:
            piece = left.encode()[:room].decode(errors="ignore")
            at = len(piece) if left[len(piece):len(piece) + 1] == " " else piece.rfind(" ")
            piece = piece[:at] if at > room // 3 else piece
            out.append(piece)
            left = left[len(piece):].lstrip(" ")
        if left:
            out.append(left)
    return out


class Connection:
    """``heard`` has every line, ``ended`` the reason why there will be none any more. Both on this connection's own thread, which does all of it."""

    def __init__(self, host: str, port: int, *, tls: bool, heard: Callable[[Line], None], ended: Callable[[str], None], check: bool = True):
        self.host, self.port, self.tls, self.heard, self.ended, self.check = host, port, tls, heard, ended, check
        self._out: collections.deque[str] = collections.deque()
        self._bell, self._ear = socket.socketpair()              # wakes the thread when there is something to send
        self._bell.setblocking(False)
        self._ear.setblocking(False)
        self._over = False
        threading.Thread(target=self._run, name=f"irc-{host}", daemon=True).start()

    def _wake(self) -> None:
        try:
            self._bell.send(b"!")
        except OSError:                                          # it is awake, or gone
            pass

    def send(self, line: str) -> None:
        self._out.append(line)
        self._wake()

    def close(self, words: str = "") -> None:
        if not self._over:
            self._out.append(write("QUIT", words) if words else "QUIT")
            self._over = True
            self._wake()

    def _run(self) -> None:
        why, wire = "", None
        try:
            wire = socket.create_connection((self.host, self.port), timeout=20)
            if self.tls:
                about = ssl.create_default_context()
                if not self.check:
                    about.check_hostname, about.verify_mode = False, ssl.CERT_NONE
                wire = about.wrap_socket(wire, server_hostname=self.host)
            wire.setblocking(False)
            self._go(wire)
        except ssl.SSLCertVerificationError:
            why = "certificate"
        except (OSError, ValueError) as exc:
            why = "unreachable"
            log.info("%s: %s", self.host, type(exc).__name__)
        over, self._over = self._over, True
        for one in (wire, self._bell, self._ear):
            if one is not None:
                one.close()
        self.ended("" if over else why or "dropped")

    def _go(self, wire: socket.socket) -> None:
        """Hear and send until one side has had enough. Not faster than a server puts up with: it would hang up."""
        left, waiting, share, last, heard, asked = b"", b"", float(AT_ONCE), time.monotonic(), time.monotonic(), False
        while True:
            now = time.monotonic()
            share, last = min(float(AT_ONCE), share + (now - last) / APART), now
            if self._over and self._out:                         # what is last is that somebody goes
                self._out = collections.deque([self._out[-1]])
                share = max(share, 1.0)
            while self._out and share >= 1:
                waiting += self._out.popleft().encode()[:8190] + b"\r\n"
                share -= 1
            if waiting:
                try:
                    waiting = waiting[wire.send(waiting):]
                except (ssl.SSLWantReadError, ssl.SSLWantWriteError, BlockingIOError):
                    pass
            if self._over and not self._out and not waiting:
                return
            pause = (1 - share) * APART if self._out else 30.0
            if not (self.tls and wire.pending()):
                select.select([wire, self._ear], [wire] if waiting else [], [], max(0.01, pause))
            try:
                self._ear.recv(4096)
            except BlockingIOError:
                pass
            while True:
                try:
                    some = wire.recv(65536)
                except (ssl.SSLWantReadError, ssl.SSLWantWriteError, BlockingIOError):
                    break
                if not some:
                    return
                heard, asked, left = time.monotonic(), False, left + some
            if time.monotonic() - heard > (60 if asked else 45):  # nobody has said anything: is it still there?
                if asked:
                    return
                asked = True
                self.send("PING :playrax")
            *lines, left = left.split(b"\n")
            if len(left) > 1 << 20:
                return
            for raw in lines:
                self._read(raw)

    def _read(self, raw: bytes) -> None:
        try:
            text = raw.decode()
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
        one = read(text)
        if one is not None and one.command == "PING":
            self.send(write("PONG", one[-1]))
        elif one is not None:
            self.heard(one)


def plain_proof(user: str, password: str) -> list[str]:
    """What says who somebody is, in pieces as long as they may be."""
    whole = base64.b64encode(f"{user}\0{user}\0{password}".encode()).decode()
    some = [whole[i:i + 400] for i in range(0, len(whole), 400)]
    return some + ["+"] if len(some[-1]) == 400 else some


__all__ = ["Connection", "Line", "WANTED", "cut", "plain_proof", "read", "write"]
