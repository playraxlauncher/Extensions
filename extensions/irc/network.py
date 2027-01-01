"""One network somebody is on: signing in to it, its channels and who is in them, and what is said there.

It is told what comes in and says what is to go out. Neither Qt nor Playrax
is known here, so all of it can be tried without either.
"""

from __future__ import annotations

import html
import itertools
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from .wire import LONGEST, WANTED, Line, cut, plain_proof, write

#: How much of a chat is kept, in messages. It is kept in memory: IRC has no history of its own, and what others said is not written to the disk.
KEPT = 600
#: What a sign before a name means: how much somebody may do there.
RANKS = {"~": 100, "&": 100, "@": 50, "%": 40, "+": 10}
_CODES = re.compile("\x03(?:\\d{1,2}(?:,\\d{1,2})?)?|\x04(?:[0-9a-fA-F]{6}(?:,[0-9a-fA-F]{6})?)?|[\x02\x0f\x11\x16\x1d\x1e\x1f]")
_TAGS = {"\x02": "b", "\x1d": "i", "\x1f": "u", "\x1e": "s", "\x11": "code"}
_ids = itertools.count(1)


def bare(text: str) -> str:
    return _CODES.sub("", text)


def styled(text: str) -> str:
    """Bold, italics and the like as HTML, or ``""`` where there is none. Colours are left out: they are made for one background."""
    if not any(c in text for c in _TAGS):
        return ""
    out, on, at = [], [], 0
    for m in _CODES.finditer(text):
        out.append(html.escape(text[at:m.start()]))
        at, tag = m.end(), _TAGS.get(m[0])
        if m[0] == "\x0f":
            out += [f"</{t}>" for t in reversed(on)]
            on = []
        elif tag in on:                                  # what was opened after it is closed as well, and opened again
            after = on[on.index(tag) + 1:]
            out += [f"</{t}>" for t in reversed([tag, *after])] + [f"<{t}>" for t in after]
            on = on[:on.index(tag)] + after
        elif tag:
            out.append(f"<{tag}>")
            on.append(tag)
    return "".join([*out, html.escape(text[at:]), *(f"</{t}>" for t in reversed(on))])


#: Somebody said to in the way IRC does it: "name: words", "name, words", or the name and then only an address.
_TO = re.compile(r"^([^\s:,<>]{1,32}?)(?:[:,]\s+|\s+(?=https?://))(\S.*)$", re.S)
#: How long ago what somebody said can be, for the next words to them to be taken as an answer to it, in milliseconds.
ANSWERS_WITHIN = 30 * 60_000


def addressed(messages: list[dict], names: set[str], key: Callable[[str], str], how: str = "quote") -> list[dict]:
    """IRC has no replies of its own for most: people write the name in front. What is shown is told to whom that was.

    ``how`` is "quote" (their last words above it, and the name left out), "name" (only marked as being for them) or
    "plain". The messages given are not changed: what is kept stays as it was said.
    """
    if how == "plain":
        return messages
    known = names | {key(m["who"]) for m in messages if m["kind"] != "event"}
    last: dict[str, dict] = {}
    out = []
    for m in messages:
        found = _TO.match(m["text"]) if m["kind"] in ("text", "notice") and not m["answers"] else None
        if found and key(found[1]) in known and key(found[1]) != key(m["who"]):
            before = last.get(key(found[1]))
            m = {**m, "to": found[1]}
            if how == "quote" and before is not None and m["time"] - before["time"] < ANSWERS_WITHIN:
                plain = html.escape(m["text"][:found.start(2)])
                if not m["html"] or m["html"].startswith(plain):          # with bold across the name it is left as it is
                    theirs = _TO.match(before["text"])                          # without the name it had in front itself
                    said = theirs[2] if theirs and key(theirs[1]) in known else before["text"]
                    m.update(answers={"id": before["id"], "name": before["name"], "text": said}, text=found[2], html=m["html"][len(plain):] if m["html"] else "")
        if m["kind"] in ("text", "emote", "notice"):
            last[key(m["who"])] = m
        out.append(m)
    return out


def typed(line: str) -> str:
    """What somebody typed for the network itself, as it is sent. ``msg somebody words`` is the one thing that is not sent as typed."""
    line = line.strip().removeprefix("/").replace("\r", " ").replace("\n", " ").replace("\0", "")
    word, _, rest = line.partition(" ")
    who, _, text = rest.partition(" ")
    return write("PRIVMSG", who, text) if word.lower() == "msg" and who and text else line


@dataclass
class Channel:
    name: str
    there: bool = False
    topic: str = ""
    people: dict[str, int] = field(default_factory=dict)       # who is in it, and what they may do
    messages: list[dict] = field(default_factory=list)
    unread: int = 0
    mentions: int = 0
    time: float = 0.0
    typing: dict[str, float] = field(default_factory=dict)
    coming: dict[str, int] | None = None                       # the names that are being read out
    full: bool = False                                         # there is nothing older to be had
    kept: int = KEPT                                           # how many are held: more where somebody reads back

    @property
    def private(self) -> bool:
        return self.name[:1] not in "#&+!"


class Network:
    """``out(line)`` sends one, ``told(what, about)`` hears what has changed: "state", "channel", "message", "gone" and "wrong".

    ``recall(name)`` gives what was written in a channel or with somebody before, where that was kept.
    """

    def __init__(self, about: dict, out: Callable[[str], None], told: Callable[[str, object], None], recall: Callable[[str], list] | None = None):
        self.about, self.out, self.told, self.recall = about, out, told, recall
        self.comings: Callable[[], bool] = lambda: False       # whether it is said who comes and goes
        self.also: Callable[[], list[str]] = lambda: []        # words that count as naming somebody, besides what they are called
        self.id, self.name = about["id"], about["name"]
        self.nick = about["nick"]
        self.ready = False
        self.has: set[str] = set()                             # what of IRCv3 there is here
        self.can: dict[str, str] = {}                          # what the network says of itself
        self.channels: dict[str, Channel] = {}
        self._offered: dict[str, str] = {}
        self._tries = 0
        self._found: list[dict] | None = None
        self._many = 1 << 30                                   # how many channels there are, once that was said
        self._who: dict[str, dict] = {}
        self._batches: dict[str, tuple[str, list]] = {}
        self._sent: list[tuple[str, str]] = []                 # what was said here and not heard back yet
        for name in [*about.get("channels", []), *about.get("people", [])]:
            self.channels[self.key(name)] = self._fresh(name)

    # ── names ──
    def key(self, name: str) -> str:
        """Large and small letters are the same here, and in the first networks a few signs were as well."""
        out = name.lower()
        return out if self.can.get("CASEMAPPING") == "ascii" else out.translate(str.maketrans("[]\\~", "{}|^"))

    @property
    def twitch(self) -> bool:
        return self.about["host"].endswith("twitch.tv")

    @property
    def reads_only(self) -> bool:
        return self.twitch and self.about["nick"].startswith("justinfan")

    def channel(self, name: str) -> Channel:
        key = self.key(name)
        if key not in self.channels:
            self.channels[key] = self._fresh(name)
        return self.channels[key]

    def _fresh(self, name: str) -> Channel:
        one = Channel(name)
        if self.recall is not None:
            one.messages = self.recall(name)
            one.time = max((m["time"] for m in one.messages if m["kind"] != "event"), default=0.0)
        return one

    # ── signing in ──
    def begin(self) -> None:
        """The connection is there."""
        self.ready, self.has, self._offered, self._tries, self.nick = False, set(), {}, 0, self.about["nick"]
        for one in self.channels.values():
            one.there, one.people = False, {}
        self.out(write("CAP", "LS", "302"))
        if self.about.get("password") and (self.twitch or not self.about.get("user")):
            self.out(write("PASS", self.about["password"]))
        self.out(write("NICK", self.nick))
        self.out(write("USER", self.about.get("user") or self.nick, "0", "*", self.about.get("real") or self.nick))

    def hear(self, line: Line) -> None:
        run = getattr(self, f"_on_{line.command.lower()}", None)
        if line.tags.get("batch") in self._batches and line.command != "BATCH":
            self._batches[line.tags["batch"]][1].append(line)
        elif run is not None:
            run(line)

    def _on_cap(self, line: Line) -> None:
        what, some = line[1].upper(), line[-1].split()
        if what in ("LS", "NEW"):
            self._offered.update(dict(one.partition("=")[::2] for one in some))
            if what == "LS" and line[2] == "*" and len(line.words) > 3:
                return
            ask = [w for w in WANTED if w in self._offered and w not in self.has and (w != "sasl" or self._signs())]
            for i in range(0, len(ask), 8):
                self.out(write("CAP", "REQ", " ".join(ask[i:i + 8])))
            if not ask and what == "LS":
                self.out("CAP END")
            self._waits = len(range(0, len(ask), 8)) if what == "LS" else 0
        elif what in ("ACK", "NAK"):
            if what == "ACK":
                self.has |= {s.lstrip("-") for s in some}
            self._waits = getattr(self, "_waits", 1) - 1
            if self._waits <= 0 and not self.ready:
                self.out(write("AUTHENTICATE", "PLAIN")) if "sasl" in self.has and self._signs() else self.out("CAP END")
        elif what == "DEL":
            self.has -= set(some)

    def _signs(self) -> bool:
        return bool(self.about.get("user") and self.about.get("password")) and not self.twitch and "PLAIN" in (self._offered.get("sasl") or "PLAIN").split(",")

    def _on_authenticate(self, line: Line) -> None:
        if line[0] == "+":
            for part in plain_proof(self.about["user"], self.about["password"]):
                self.out(write("AUTHENTICATE", part))

    def _on_903(self, _line: Line) -> None:
        self.out("CAP END")

    def _on_904(self, _line: Line) -> None:
        self.told("wrong", "password")
        self.out("CAP END")
    _on_902 = _on_905 = _on_904

    def _on_433(self, line: Line) -> None:                     # somebody has that name
        if not self.ready:
            self._tries += 1
            self.nick = f"{self.about['nick'][:24]}{'_' * self._tries if self._tries < 4 else self._tries}"
            self.out(write("NICK", self.nick))
        else:
            self.told("wrong", ("nick", line[1]))
    _on_432 = _on_437 = _on_433

    def _on_001(self, line: Line) -> None:
        self.nick = line[0] or self.nick
        self.ready = True
        for line in self.about.get("perform") or []:           # what somebody wants said first, as to a service that looks after names
            if line.strip():
                self.out(typed(line))
        joins = [c.name for c in self.channels.values() if not c.private]
        for i in range(0, len(joins), 10):
            self.out(write("JOIN", ",".join(joins[i:i + 10])))
        self.told("state", None)

    def _on_005(self, line: Line) -> None:
        for one in line.words[1:-1]:
            name, _, value = one.partition("=")
            self.can.pop(name[1:], None) if name.startswith("-") else self.can.__setitem__(name, value)

    # ── who is where ──
    def _me(self, nick: str) -> bool:
        return self.key(nick) == self.key(self.nick)

    def _on_join(self, line: Line) -> None:
        for name in line[0].split(","):
            if self._me(line.nick):
                one = self.channel(name)
                one.name, one.there = name, True
                if "chathistory" in self.has or "draft/chathistory" in self.has:
                    self.out(write("CHATHISTORY", "LATEST", name, "*", "50"))
                self.told("channel", one)
            elif self.key(name) in self.channels:
                one = self.channel(name)
                one.people.setdefault(line.nick, 0)
                self._came(one, line, "joined")
                self.told("channel", one)

    def _drop(self, name: str, nick: str) -> Channel | None:
        one = self.channels.get(self.key(name))
        if one is not None:
            one.people = {n: r for n, r in one.people.items() if self.key(n) != self.key(nick)}
        return one

    def _on_part(self, line: Line) -> None:
        one = self._drop(line[0], line.nick)
        if one is not None and self._me(line.nick):
            self.channels.pop(self.key(line[0]))
            self.told("gone", one)
        elif one is not None:
            self._came(one, line, "left")
            self.told("channel", one)

    def _came(self, one: Channel, line: Line, what: str) -> None:
        if self.comings():
            self._add(one, Line(line.command, source=line.source, tags={k: v for k, v in line.tags.items() if k == "time"}), kind="event", about={"what": what, "name": line.nick})

    def _on_kick(self, line: Line) -> None:
        one = self._drop(line[0], line[1])
        if one is not None:
            self._add(one, line, kind="event", about={"what": "removed", "whom": line[1], "name": line[1], "more": bare(line[2])})
            if self._me(line[1]):
                one.there = False
                self.told("channel", one)

    def _on_quit(self, line: Line) -> None:
        for one in list(self.channels.values()):
            if line.nick in one.people:
                self._drop(one.name, line.nick)
                self._came(one, line, "left")
                self.told("channel", one)

    def _on_nick(self, line: Line) -> None:
        old, new = line.nick, line[0]
        if self._me(old):
            self.nick = new
            self.told("state", None)
        for one in list(self.channels.values()):
            if old in one.people:
                one.people[new] = one.people.pop(old)
                self.told("channel", one)
            elif one.private and self.key(one.name) == self.key(old):
                self.channels.pop(self.key(old))
                self.told("gone", one)
                one.name = new
                self.channels[self.key(new)] = one
                self.told("channel", one)

    def _on_353(self, line: Line) -> None:
        one = self.channels.get(self.key(line[2]))
        if one is None:
            return
        one.coming = one.coming if one.coming is not None else {}
        signs = re.search(r"\)(.*)", self.can.get("PREFIX", "(ov)@+"))
        for name in line[-1].split():
            nick = name.lstrip((signs[1] if signs else "@+") + "~&@%+").split("!")[0]
            one.coming[nick] = max((RANKS.get(c, 0) for c in name[:len(name) - len(name.lstrip("~&@%+"))]), default=0)

    def _on_366(self, line: Line) -> None:
        one = self.channels.get(self.key(line[1]))
        if one is not None and one.coming is not None:
            one.people, one.coming = one.coming, None
            self.told("channel", one)

    def _on_mode(self, line: Line) -> None:
        one = self.channels.get(self.key(line[0]))
        if one is not None and any(c in line[1] for c in "qaohv"):       # who may do what: asked for again, whatever it was
            self.out(write("NAMES", one.name))

    def _on_332(self, line: Line) -> None:
        one = self.channel(line[1])
        one.topic = bare(line[2])
        self.told("channel", one)

    def _on_topic(self, line: Line) -> None:
        one = self.channel(line[0])
        one.topic = bare(line[1])
        self._add(one, line, kind="event", about={"what": "topic", "more": one.topic})

    def _on_invite(self, line: Line) -> None:
        if self._me(line[0]):
            self.told("invite", (line.nick, line[1]))

    # ── what is said ──
    def _on_privmsg(self, line: Line, *, old: bool = False) -> None:
        to, text = line[0], line[1]
        mine = self._me(line.nick)
        private = to[:1] not in "#&+!@%~"
        name = (to if mine else line.nick) if private else to.lstrip("@%~+" if to[:1] in "@%~" else "")
        if not name or "." in name and private and not mine:       # from the network itself, before anybody is there
            return
        kind = "notice" if line.command == "NOTICE" else "text"
        if text.startswith("\x01"):
            what, _, text = text.strip("\x01").partition(" ")
            if what.upper() != "ACTION":
                return                                             # questions from one program to another
            kind = "emote"
        if private and line.command == "NOTICE" and self.key(name) not in self.channels:
            self.told("said", (line.nick, bare(text)))
            return
        one = self.channel(name)
        one.typing.pop(line.nick, None)
        if mine and not old:
            waits = next((m for m in one.messages if m["mine"] and m["status"] == "sending" and m["raw"] == text), None)
            if waits is not None:                                  # it has come back, and with the name it has for everybody
                waits.update(status="", id=line.tags.get("msgid") or waits["id"], time=self._time(line))
                self.told("message", (one, waits, False))
                return
        reply = line.tags.get("+draft/reply") or line.tags.get("+reply") or line.tags.get("reply-parent-msg-id")
        about = {"id": reply, "name": line.tags.get("reply-parent-display-name", ""), "text": line.tags.get("reply-parent-msg-body", "")} if reply else None
        if about and not about["text"] and (known := next((m for m in one.messages if m["id"] == reply), None)):
            about.update(name=known["name"], text=known["text"])
        self._add(one, line, kind=kind, text=bare(text), html=styled(text), raw=text, mine=mine, answers=about, old=old)
    _on_notice = _on_privmsg

    def _on_tagmsg(self, line: Line) -> None:
        one = self.channels.get(self.key(line[0] if line[0][:1] in "#&" else line.nick))
        if one is None or self._me(line.nick) and not line.tags.get("+draft/react"):
            return
        if state := line.tags.get("+typing"):
            one.typing.pop(line.nick, None) if state == "done" else one.typing.__setitem__(line.nick, time.monotonic() + (6 if state == "active" else 30))
            self.told("typing", one)
        elif (sign := line.tags.get("+draft/react")) and (to := line.tags.get("+draft/reply")):
            m = next((m for m in one.messages if m["id"] == to), None)
            if m is not None:
                like = next((x for x in m["likes"] if x["key"] == sign), None) or m["likes"].append({"key": sign, "who": [], "count": 0, "mine": ""}) or m["likes"][-1]
                if line.nick not in like["who"]:
                    like["who"].append(line.nick)
                    like["count"] += 1
                    like["mine"] = "1" if self._me(line.nick) else like["mine"]
                    self.told("message", (one, m, False))

    def _on_redact(self, line: Line) -> None:
        one = self.channels.get(self.key(line[0]))
        m = next((m for m in one.messages if m["id"] == line[1]), None) if one is not None else None
        if m is not None:
            m.update(kind="deleted", text="", html="", likes=[])
            self.told("message", (one, m, False))

    def _on_clearmsg(self, line: Line) -> None:                    # Twitch's way of the same
        self._on_redact(Line("REDACT", [line[0], line.tags.get("target-msg-id", "")]))

    def _on_clearchat(self, line: Line) -> None:
        one = self.channels.get(self.key(line[0]))
        for m in one.messages if one is not None else []:
            if not line[1] or m["who"] == line[1]:
                m.update(kind="deleted", text="", html="", likes=[])
                self.told("message", (one, m, False))
        if one is not None:
            self.told("channel", one)

    def _time(self, line: Line) -> float:
        try:
            if stamp := line.tags.get("tmi-sent-ts"):
                return float(stamp)
            return datetime.fromisoformat(line.tags["time"].replace("Z", "+00:00")).timestamp() * 1000
        except (KeyError, ValueError):
            return time.time() * 1000

    def _add(self, one: Channel, line: Line, *, kind: str, text: str = "", html: str = "", raw: str = "", mine: bool = False, answers=None, about=None, old: bool = False, status: str = "") -> dict | None:
        id = line.tags.get("msgid") or line.tags.get("id") or f"n{time.time_ns()}.{next(_ids)}"       # its own for good: what is kept is read again
        if any(m["id"] == id for m in one.messages):
            return None
        nick = line.nick or self.nick
        if old and any(m["who"] == nick and m["text"] == text and abs(m["time"] - self._time(line)) < 1000 for m in one.messages):
            return None                                            # the network tells what is here already, under another name
        m = {"id": id, "who": nick, "name": line.tags.get("display-name") or nick, "time": self._time(line), "kind": kind, "text": text, "html": html, "raw": raw, "mine": mine, "answers": answers, "about": about, "likes": [], "status": status, "deletes": False,
             "meant": bool(not mine and kind in ("text", "emote", "notice") and not one.private and self.names_me(text))}
        one.messages.append(m)
        if old:
            one.messages.sort(key=lambda m: m["time"])
        del one.messages[:-one.kept]
        fresh = not old and not mine and kind in ("text", "emote", "notice")
        meant = fresh and (one.private or self.names_me(text))
        if fresh:
            one.unread += 1
            one.mentions += meant and not one.private
        if kind != "event":
            one.time = max(one.time, m["time"])
        self.told("message", (one, m, fresh and meant))
        return m

    def names_me(self, text: str) -> bool:
        return any(re.search(rf"(?<![\w\[\]\\`^{{}}|-]){re.escape(word)}(?![\w\[\]\\`^{{}}|-])", text, re.I) for word in [self.nick, *self.also()] if word)

    # ── what was written before ──
    def _on_batch(self, line: Line) -> None:
        name = line[0]
        if name.startswith("+"):
            self._batches[name[1:]] = (line[1], [])
            return
        kind, some = self._batches.pop(name[1:], ("", []))
        for one in some:
            one.tags.pop("batch", None)
            if kind == "chathistory" and one.command in ("PRIVMSG", "NOTICE") and one.nick != "HistServ":      # who came and went, told as if somebody had said it
                self._on_privmsg(one, old=True)
            elif kind != "chathistory":
                self.hear(one)
        if kind == "chathistory" and (known := self.channels.get(self.key(line[2] or (some[0][0] if some else "")))):
            known.full = not some
            self.told("channel", known)

    @property
    def remembers(self) -> bool:
        return bool({"chathistory", "draft/chathistory"} & self.has)

    def earlier(self, one: Channel) -> bool:
        """Ask for what is older. ``False`` where nobody knows."""
        if not self.remembers or one.full:
            return False
        first = next((m for m in one.messages if m["kind"] != "event"), None)
        one.kept = max(one.kept, len(one.messages) + 50)
        at = f"timestamp={datetime.fromtimestamp(first['time'] / 1000, UTC).replace(tzinfo=None).isoformat(timespec='milliseconds')}Z" if first else "*"
        self.out(write("CHATHISTORY", "BEFORE" if first else "LATEST", one.name, at, "50"))
        return True

    # ── what somebody does ──
    def say(self, name: str, text: str, *, emote: bool = False, answers: str = "") -> None:
        one = self.channel(name)
        room = LONGEST - len(f":{self.nick}!{'x' * 10}@{'x' * 63} PRIVMSG {name} :\x01ACTION \x01".encode())
        tags = {"+draft/reply": answers} if answers and "message-tags" in self.has and not self.twitch else {"reply-parent-msg-id": answers} if answers and self.twitch else None
        for piece in cut(text, room):
            raw = f"\x01ACTION {piece}\x01" if emote else piece
            self.out(write("PRIVMSG", one.name, raw, tags=tags))
            known = next((m for m in one.messages if m["id"] == answers), None)
            waits = "echo-message" in self.has
            self._add(one, Line("PRIVMSG", source=self.nick), kind="emote" if emote else "text", text=piece, raw=piece, mine=True, status="sending" if waits else "", answers={"id": answers, "name": known["name"], "text": known["text"]} if known else None)

    def like(self, name: str, id: str, sign: str) -> None:
        self.out(write("TAGMSG", name, tags={"+draft/react": sign, "+draft/reply": id}))
        if "echo-message" not in self.has:
            self._on_tagmsg(Line("TAGMSG", [name], self.nick, {"+draft/react": sign, "+draft/reply": id}))

    def types(self, name: str, on: bool) -> None:
        if "message-tags" in self.has and not self.twitch:
            self.out(write("TAGMSG", name, tags={"+typing": "active" if on else "done"}))

    def join(self, name: str, key: str = "") -> None:
        name = name if name[:1] in "#&+!" else f"#{name}"
        self.out(write("JOIN", name.lower() if self.twitch else name, *([key] if key else [])))

    def leave(self, name: str) -> None:
        one = self.channels.get(self.key(name))
        if one is None:
            return
        if one.private or not one.there:
            self.channels.pop(self.key(name))
            self.told("gone", one)
        else:
            self.out(write("PART", one.name))

    def look(self) -> None:
        """Ask the network for its channels. A large one has tens of thousands, most of them all but empty, so it is asked for those with somebody in them where it can do that."""
        self._found = []
        self.out(write("LIST", ">5") if "U" in self.can.get("ELIST", "").upper() and self._many >= 500 else "LIST")

    def _on_254(self, line: Line) -> None:
        self._many = int(line[1]) if line[1].isdigit() else self._many

    def _on_322(self, line: Line) -> None:
        if self._found is not None and len(self._found) < 30000 and line[1] != "*":
            self._found.append({"id": line[1], "name": line[1], "people": int(line[2]) if line[2].isdigit() else 0, "topic": bare(line[3])})

    def _on_323(self, _line: Line) -> None:
        found, self._found = self._found or [], None
        self.told("found", sorted(found, key=lambda r: -r["people"]))

    def _on_305(self, line: Line) -> None:                     # back again, and away
        self.told("said", (self.name, line[-1]))
    _on_306 = _on_305

    def ask_who(self, nick: str) -> None:
        self._who[self.key(nick)] = {"id": nick, "name": nick}
        self.out(write("WHOIS", nick))

    def _on_311(self, line: Line) -> None:
        self._who.setdefault(self.key(line[1]), {"id": line[1], "name": line[1]}).update(note=bare(line[5]))

    def _on_301(self, line: Line) -> None:
        self._who.setdefault(self.key(line[1]), {"id": line[1], "name": line[1]}).update(state="unavailable")

    def _on_318(self, line: Line) -> None:
        if about := self._who.pop(self.key(line[1]), None):
            self.told("who", {"state": "online", **about})

    # ── what was refused ──
    def _refused(self, line: Line) -> None:
        self.told("wrong", ("words", f"{line[1]}: {line[-1]}" if len(line.words) > 2 else line[-1]))
    _on_401 = _on_403 = _on_404 = _on_405 = _on_442 = _on_471 = _on_473 = _on_474 = _on_475 = _on_477 = _on_482 = _on_489 = _refused

    def _on_fail(self, line: Line) -> None:
        self.told("wrong", ("words", line[-1]))

    def _on_error(self, line: Line) -> None:
        self.told("wrong", ("words", line[-1]))


__all__ = ["Channel", "KEPT", "Network", "addressed", "bare", "styled", "typed"]
