"""Every IRC network somebody is on, as one account of Chats. A network is a space there, with its channels in it."""

from __future__ import annotations

import os
import random
import secrets
import time

from PySide6.QtCore import QTimer, Signal

from playrax.api import require, tr

from .history import History
from .network import Channel, Network, addressed, typed
from .wire import Connection, write

chats = require("chats")

KEPT_IN = "networks.json"
#: Networks to pick from: ``(name, host, port, encrypted, what)``. ``what`` names the text that says who is there. Any other can be typed in.
KNOWN = (
    ("Libera.Chat", "irc.libera.chat", 6697, True, "libera"),
    ("OFTC", "irc.oftc.net", 6697, True, "oftc"),
    ("hackint", "irc.hackint.org", 6697, True, "hackint"),
    ("tilde.chat", "irc.tilde.chat", 6697, True, "tilde"),
    ("Rizon", "irc.rizon.net", 6697, True, "rizon"),
    ("DALnet", "irc.dal.net", 6697, True, "dalnet"),
    ("EsperNet", "irc.esper.net", 6697, True, "esper"),
    ("Snoonet", "irc.snoonet.org", 6697, True, "snoonet"),
    ("SwiftIRC", "irc.swiftirc.net", 6697, True, "swift"),
    ("SlashNET", "irc.slashnet.org", 6697, True, "slashnet"),
    ("SpeedRunsLive", "irc.speedrunslive.com", 6697, True, "speedruns"),
    ("ScoutLink", "irc.scoutlink.net", 6697, True, "scoutlink"),
    ("ChatHispano", "irc.chathispano.com", 6697, True, "hispano"),
    ("QuakeNet", "irc.quakenet.org", 6667, False, "quakenet"),
    ("Undernet", "irc.undernet.org", 6667, False, "undernet"),
    ("IRCnet", "open.ircnet.net", 6667, False, "ircnet"),
    ("EFnet", "irc.choopa.net", 6667, False, "efnet"),
    ("GameSurge", "irc.gamesurge.net", 6667, False, "gamesurge"),
    ("Twitch", "irc.chat.twitch.tv", 6697, True, "twitch"),
)
TWITCH = "irc.chat.twitch.tv"
#: How many of a chat's messages are read back when it is first shown, and how many more each time somebody reads back.
AT_FIRST, AT_A_TIME = 200, 100
#: How long a network's list of channels is good for, and how long it is waited for, in seconds.
LISTED, LIST_WAIT = 600, 40
#: How long to wait before trying again, in seconds, the first time, the second and so on.
AGAIN = (2, 5, 15, 30, 60, 120)


class Irc(chats.Account):
    id, name, letter, colour = "irc", "IRC", "#", "#5b78c7"
    look = "compact"                              # a line for each, as IRC has always been read
    faces = False                                 # nobody has a picture here
    can = frozenset({"write", "reply", "like", "join", "leave", "chat", "members", "may", "invite", "remove_person", "change", "loud", "seen", "typing", "search", "directory", "profile", "ignore", "earlier", "later", "myself", "tag", "command"})
    example = "nickname"
    #: What can be typed after a slash here besides what every service has.
    commands = {"msg": "who", "whois": "who", "away": "words", "raw": "words"}

    _heard = Signal(str, object)                         # from a connection's threads
    _ended = Signal(str, object, str)

    def __init__(self, api):
        super().__init__(api)
        self.about = tr("irc_about")
        self.networks: dict[str, Network] = {}
        self.wrong = ""                                  # why the last sign-in came to nothing
        self._marks: dict[str, object] = {}               # which connection of a network's is the one that counts
        self._wires: dict[str, Connection] = {}
        self._tries: dict[str, int] = {}
        self._asked: dict[str, list] = {}                # who waits for a list of channels, or for who somebody is
        self._typed: dict[str, float] = {}
        self._heard.connect(self._hear)
        self._ended.connect(self._over)
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(120)
        self._soon.timeout.connect(self._tell)
        self._dirty: set[tuple[str, str]] = set()
        self._lists: dict[str, tuple[float, list]] = {}  # the channels a network has said it has, and when it said so
        self.browse = ""                                 # a network just added, whose channels are shown once it is there
        self.history = History(api.storage.path("history.db"))
        self._save = QTimer(self)
        self._save.setSingleShot(True)
        self._save.setInterval(2000)
        self._save.timeout.connect(self.history.flush)
        self._tidy = QTimer(self)
        self._tidy.setInterval(600_000)
        self._tidy.timeout.connect(self.trim)
        api.config.on_change(self._set)

    def _set(self, _values: dict, changed: set) -> None:
        if {"keep_days", "keep_count", "keep_size"} & set(changed):
            self.trim()
        if "replies" in changed:
            for view in list(self.views.values()):
                self._put(view)

    # ── what was written before ──
    @property
    def keeps(self) -> bool:
        return bool(self.api.config.get("keep", True))

    def trim(self) -> None:
        """Forget what is older, more or larger than somebody wants kept."""
        def number(key: str, usual: int) -> int:
            try:
                return max(0, int(self.api.config.get(key, usual)))
            except (TypeError, ValueError):
                return usual
        self.history.trim(number("keep_days", 30), number("keep_count", 2000), number("keep_size", 50) * 1024 * 1024)

    def forget_said(self) -> None:
        """Everything that was written down, and what is on the screen with it."""
        self.history.forget()
        for net in self.networks.values():
            for one in net.channels.values():
                one.messages, one.unread, one.mentions, one.time = [], 0, 0, 0.0
                self._show(net, one)
                self._later(net, one)

    def _recall(self, id: str, name: str) -> list[dict]:
        return self.history.last(id, name.lower(), AT_FIRST) if self.keeps else []

    def _write_down(self, net: Network, one: Channel, m: dict) -> None:
        if not self.keeps or m["status"] or (m["kind"] == "event" and (m["about"] or {}).get("what") in ("joined", "left")):
            return                                          # not sent yet, or only somebody coming and going
        self.history.add(net.id, one.name.lower(), m)
        if not self._save.isActive():
            self._save.start()

    def _also(self) -> list[str]:
        return [w.strip() for w in str(self.api.config.get("words") or "").split(",") if w.strip()]

    # ── what is kept ──
    @property
    def kept(self) -> list[dict]:
        some = self.api.storage.load(KEPT_IN, [])
        return [n for n in some if isinstance(n, dict) and n.get("host")] if isinstance(some, list) else []

    def _keep(self, some: list[dict]) -> None:
        path = self.api.storage.path(KEPT_IN)
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))         # there may be passwords in it
        path.chmod(0o600)
        self.api.storage.save(KEPT_IN, some)

    def _note(self) -> None:
        """Which channels somebody is in, for the next time."""
        some = self.kept
        for about in some:
            net = self.networks.get(about["id"])
            if net is not None:
                about["channels"] = [c.name for c in net.channels.values() if not c.private]
                about["people"] = [c.name for c in net.channels.values() if c.private and c.messages][-30:]
        self._keep(some)

    # ── being there ──
    def start(self) -> None:
        self.trim()
        self._tidy.start()
        for about in self.kept:
            self._open(about)
        self._stand()

    def add(self, about: dict) -> str:
        """Another network. It is kept once it has let somebody in."""
        about = {"id": secrets.token_hex(4), "tls": True, "channels": [], "people": [], **about}
        if about["host"] == TWITCH:
            about["nick"] = about["nick"].lower() if about.get("password") else f"justinfan{random.randrange(10000, 99999)}"
        self.wrong = ""
        self._keep([*self.kept, about])
        self._open(about)
        self._stand()
        return about["id"]

    def drop(self, id: str) -> None:
        wire, net = self._wires.pop(id, None), self.networks.pop(id, None)
        if wire is not None:
            wire.close()
        self._keep([n for n in self.kept if n["id"] != id])
        self.history.forget(id)
        self._lists.pop(id, None)
        if net is not None:
            for key in [k for k in self.chats if k.startswith(f"{id}/")] + [id]:
                self.chats.pop(key, None)
        self._stand()
        self.changed.emit()

    def change(self, id: str, about: dict) -> None:
        """Other details for a network somebody is on. It is left and joined again."""
        wire = self._wires.pop(id, None)
        if wire is not None:
            wire.close()
        self.networks.pop(id, None)
        self._lists.pop(id, None)
        for key in [k for k in self.chats if k.startswith(f"{id}/")] + [id]:
            self.chats.pop(key, None)
        self.wrong = ""
        self._keep([{**n, **about, "id": id} if n["id"] == id else n for n in self.kept])
        for new in self.kept:
            if new["id"] == id:
                self._open(new)
        self._stand()

    def _open(self, about: dict) -> None:
        id = about["id"]
        net = self.networks.get(id)
        if net is None:
            net = self.networks[id] = Network(about, lambda line, id=id: id in self._wires and self._wires[id].send(line), lambda what, more, id=id: self._told(id, what, more), recall=lambda name, id=id: self._recall(id, name))
            net.comings, net.also = lambda: bool(self.api.config.get("events")), self._also
            for one in net.channels.values():
                self._show(net, one)
            self._show_network(net)
        # Without a network it can be over before there is anything to call it by, so what it says goes by a mark that is there first.
        mark = self._marks[id] = object()
        self._wires[id] = Connection(about["host"], int(about["port"]), tls=bool(about.get("tls", True)), heard=lambda line: self._heard.emit(id, (mark, line)), ended=lambda why: self._ended.emit(id, mark, why), check=not about.get("unchecked"))
        net.begin()

    def _hear(self, id: str, what) -> None:
        mark, line = what
        if id in self._wires and self._marks.get(id) is mark and id in self.networks:
            self.networks[id].hear(line)

    def _over(self, id: str, mark, why: str) -> None:
        """A connection has ended. Unless somebody wanted that, there is another one soon."""
        if id not in self._wires or self._marks.get(id) is not mark:
            return
        self._wires.pop(id)
        net = self.networks.get(id)
        if net is None:
            return
        net.ready = False
        for one in net.channels.values():
            one.there = False
        tries = self._tries[id] = self._tries.get(id, 0) + 1
        self.wrong = tr(f"irc_wrong_{why}", name=net.name) if why else ""
        self._stand()
        QTimer.singleShot(AGAIN[min(tries, len(AGAIN)) - 1] * 1000, self, lambda: self._open(net.about) if id in self.networks and id not in self._wires and self.networks[id] is net else None)

    def _stand(self) -> None:
        nets = list(self.networks.values())
        self.is_("none" if not nets else "on" if any(n.ready for n in nets) else "offline" if any(self._tries.get(n.id) for n in nets) else "starting")
        first = next((n for n in nets if n.ready), nets[0] if nets else None)
        self.me = chats.Person(first.nick, first.nick, state="online", note=", ".join(n.name for n in nets)) if first is not None else chats.Person()
        self.changed.emit()

    def close(self) -> None:
        for wire in self._wires.values():
            wire.close("Playrax")
        self._wires = {}
        self._soon.stop()
        self._save.stop()
        self._tidy.stop()
        self.history.flush()

    # ── what a network says ──
    def _told(self, id: str, what: str, about) -> None:
        net = self.networks.get(id)
        if net is None:
            return
        if what == "state":
            self._tries.pop(id, None)
            self._stand()
            self._show_network(net)
            if self.browse == id and net.ready and not net.twitch:
                self.browse = ""
                window = self.api.window
                if window is not None and window.isVisible():
                    self.find(id)
        elif what == "channel":
            self._show(net, about)
            self._later(net, about)
            if about.there:
                self._note()
        elif what == "gone":
            self.chats.pop(self._key(net, about), None)
            self._show_network(net)
            self._note()
            self.changed.emit()
        elif what == "message":
            one, m, meant = about
            if m["who"] in self.ignored:
                one.messages = [x for x in one.messages if x is not m]
                return
            self._write_down(net, one, m)
            looked = any(v.chat.id == self._key(net, one) for v in self.views.values())
            self._show(net, one)
            self._later(net, one)
            loud = self._loud(self._key(net, one))
            if m["kind"] in ("text", "emote", "notice") and not m["mine"] and loud != "none" and (meant or loud == "all") and time.time() * 1000 - m["time"] < 60_000:
                self.news.emit({"room": self._key(net, one), "name": one.name, "who": m["name"], "text": m["text"], "kind": m["kind"], "direct": one.private, "loud": meant, "looked": looked})
        elif what == "typing":
            self._later(net, about)
            QTimer.singleShot(6500, self, lambda: self._later(net, about))
        elif what == "found":
            if about:
                self._lists[id] = (time.monotonic(), about)
            self._answer(f"{id} list", about)
        elif what == "who":
            self._answer(f"{id} who", about)
        elif what == "invite":
            self.trouble.emit(tr("irc_invited", name=about[0], room=about[1]))
        elif what == "said":
            self.trouble.emit(f"{about[0]}: {about[1]}")
        elif what == "wrong":
            self.wrong = tr("irc_wrong_password", name=net.name) if about == "password" else tr("irc_wrong_nick", name=about[1]) if about[0] == "nick" else about[1]
            self.trouble.emit(self.wrong)

    def _answer(self, key: str, value) -> None:
        for done in self._asked.pop(key, []):
            done(value)

    # ── as Chats has it ──
    @staticmethod
    def _key(net: Network, one: Channel) -> str:
        return f"{net.id}/{net.key(one.name)}"

    def _of(self, room: str) -> tuple[Network, Channel]:
        id, _, name = room.partition("/")
        net = self.networks.get(id)
        if net is None or net.key(name) not in net.channels:
            raise chats.Wrong("nowhere")
        return net, net.channels[net.key(name)]

    def _loud(self, key: str) -> str:
        return (self.api.config.get("loud") or {}).get(key, "")

    @property
    def ignored(self) -> list[str]:
        return self.api.config.get("ignored") or []

    def _show_network(self, net: Network) -> None:
        self.chats[net.id] = chats.Chat(net.id, net.name, self, "space", inside=[self._key(net, c) for c in net.channels.values()], topic=net.about["host"])

    def _show(self, net: Network, one: Channel) -> None:
        key = self._key(net, one)
        last = next((m for m in reversed(one.messages) if m["kind"] not in ("event", "deleted")), None)
        some = (self.api.config.get("first") or [])
        self.chats[key] = chats.Chat(key, one.name, self, "person" if one.private else "group", one.topic, with_=one.name if one.private else "", unread=one.unread if one.private or self._loud(key) == "all" else 0, mentions=0 if one.private else one.mentions, marked=not one.private and one.unread > 0 and self._loud(key) != "none" and one.mentions == 0,
                                     loud=self._loud(key), first=key in some, people=len(one.people), alias=one.name, last={k: last[k] for k in ("time", "who", "name", "kind", "text")} if last else None, time=one.time * 1.0, writes=net.ready and (one.there or one.private) and not net.reads_only)
        self._show_network(net)
        self.changed.emit()

    def _later(self, net: Network, one: Channel) -> None:
        """Many things are said at once in a large channel. They are shown together."""
        self._dirty.add((net.id, net.key(one.name)))
        if not self._soon.isActive():
            self._soon.start()

    def _tell(self) -> None:
        dirty, self._dirty = self._dirty, set()
        for view in list(self.views.values()):
            id, _, name = view.chat.id.partition("/")
            if (id, name) in dirty:
                self._put(view)

    def _put(self, view) -> None:
        try:
            net, one = self._of(view.chat.id)
        except chats.Wrong:
            return
        now = time.monotonic()
        said = [{**m, "likes": [{**like, "who": list(like["who"])} for like in m["likes"]]} for m in one.messages]
        said = addressed(said, {net.key(n) for n in [*one.people, net.nick]}, net.key, str(self.api.config.get("replies") or "quote"))
        first = next((m for m in one.messages if m["kind"] != "event"), None)
        older = first is not None and self.keeps and self.history.older(net.id, one.name.lower(), first["time"])
        self.take(view.name, {"changed": said, "order": [m["id"] for m in said], "more": older or net.remembers and not one.full, "live": True, "typing": [n for n, until in one.typing.items() if until > now], "own": view.__dict__.setdefault("had", said[-1 - one.unread]["id"] if 0 < one.unread < len(said) else "")})

    def read(self, view, at: str = "") -> None:
        if at and self.keeps:
            try:
                net, one = self._of(view.chat.id)
            except chats.Wrong:
                return
            if not any(m["id"] == at for m in one.messages):
                self._hold(one, self.history.since(net.id, one.name.lower(), at))
        self._put(view)

    @staticmethod
    def _hold(one: Channel, older: list[dict]) -> int:
        """Put what was read back before what is there. How much of it was new."""
        here = {m["id"] for m in one.messages}
        older = [m for m in older if m["id"] not in here]
        one.messages = sorted([*older, *one.messages], key=lambda m: m["time"])
        one.kept = max(one.kept, len(one.messages) + AT_A_TIME)
        return len(older)

    # ── what somebody does ──
    def do_earlier(self, about: dict, done, _failed) -> None:
        view = self.views.get(about["view"])
        wait = 1200
        if view is not None:
            net, one = self._of(view.chat.id)
            first = next((m for m in one.messages if m["kind"] != "event"), None)
            found = self._hold(one, self.history.last(net.id, one.name.lower(), AT_A_TIME + 1, before=first["time"])) if first is not None and self.keeps else 0
            if found:                                       # this computer has it: the network is only asked for what is older than that
                self._put(view)
                wait = 0
            else:
                net.earlier(one)
        QTimer.singleShot(wait, self, lambda: done(None))

    def do_later(self, _about: dict, done, _failed) -> None:
        done(None)

    def do_write(self, about: dict, done, _failed) -> None:
        net, one = self._of(about["room"])
        if not net.ready:
            raise chats.Wrong("unreachable")
        net.say(one.name, about["text"], emote=about.get("kind") == "emote", answers=about.get("answers") or "")
        done(None)

    def do_like(self, about: dict, done, _failed) -> None:
        net, one = self._of(about["room"])
        if about.get("mine") or "message-tags" not in net.has or net.twitch:
            raise chats.Wrong("unknown")
        net.like(one.name, about["id"], about["key"])
        done(None)

    def do_typing(self, about: dict, done, _failed) -> None:
        net, one = self._of(about["room"])
        if one.private or time.monotonic() - self._typed.get(about["room"], 0) > 3:
            self._typed[about["room"]] = time.monotonic()
            net.types(one.name, bool(about.get("on")))
        done(None)

    def do_seen(self, about: dict, done, _failed) -> None:
        net, one = self._of(about["room"])
        one.unread = one.mentions = 0
        self._show(net, one)
        done(None)

    def _net(self, room: str) -> tuple[Network, str]:
        """The network a name is meant for: the one it says, or the first."""
        id, slash, name = room.partition("/")
        if slash and id in self.networks:
            return self.networks[id], name
        net = next((n for n in self.networks.values() if n.ready), None)
        if net is None:
            raise chats.Wrong("unreachable")
        return net, room

    @staticmethod
    def _on_server(about: dict, key: str, networks: dict) -> str:
        """A name with the network in front of it, where one was picked."""
        name, server = about[key].strip(), about.get("server")
        return f"{server}/{name}" if server in networks and not name.startswith(f"{server}/") else name

    def do_join(self, about: dict, done, failed) -> None:
        net, name = self._net(self._on_server(about, "room", self.networks))
        name, _, word = name.partition(" ")
        name = name if name[:1] in "#&+!" else f"#{name}"
        net.join(name, word)
        key = f"{net.id}/{net.key(name)}"

        def look(times: int = 40) -> None:
            if key in self.chats and net.channels.get(net.key(name)) and net.channels[net.key(name)].there:
                done(key)
            elif times:
                QTimer.singleShot(200, self, lambda: look(times - 1))
            else:
                failed(chats.Wrong("nowhere"))
        look()

    def do_leave(self, about: dict, done, _failed) -> None:
        if about["room"] in self.networks:
            self.drop(about["room"])
        else:
            net, one = self._of(about["room"])
            net.leave(one.name)
        done(None)

    def do_chat(self, about: dict, done, _failed) -> None:
        net, name = self._net(self._on_server({**about, "who": about["who"].strip().lstrip("@")}, "who", self.networks))
        if " " in name or not name:
            raise chats.Wrong("nowhere")
        one = net.channel(name)
        self._show(net, one)
        done(self._key(net, one))

    def do_members(self, about: dict, done, _failed) -> None:
        net, one = self._of(about["room"])
        done([{"id": f"{net.id}/{n}", "name": n, "note": net.name, "level": level, "there": "join"} for n, level in sorted(one.people.items(), key=lambda p: (-p[1], p[0].lower()))])

    def do_may(self, about: dict, done, _failed) -> None:
        net, one = self._of(about["room"])
        level = one.people.get(net.nick, 0)
        done({"level": level, "invite": not net.twitch and not one.private, "remove": level >= 40, "ban": False, "topic": True, "name": False})

    def do_invite(self, about: dict, done, _failed) -> None:
        net, one = self._of(about["room"])
        net.out(write("INVITE", about["who"].split("/")[-1], one.name))
        done(None)

    def do_remove_person(self, about: dict, done, _failed) -> None:
        net, one = self._of(about["room"])
        net.out(write("KICK", one.name, about["who"].split("/")[-1], about.get("reason") or ""))
        done(None)

    def do_change(self, about: dict, done, _failed) -> None:
        net, one = self._of(about["room"])
        if "topic" not in about:
            raise chats.Wrong("unknown")
        net.out(write("TOPIC", one.name, about["topic"]))
        done(None)

    def do_myself(self, about: dict, done, _failed) -> None:
        for net in self.networks.values():
            if "name" in about and not net.twitch:
                net.out(write("NICK", about["name"].replace(" ", "_")))
        done(None)

    def do_loud(self, about: dict, done, _failed) -> None:
        self.api.config.set("loud", {**(self.api.config.get("loud") or {}), about["room"]: about["how"]})
        net, one = self._of(about["room"])
        self._show(net, one)
        done(None)

    def do_tag(self, about: dict, done, _failed) -> None:
        some = [k for k in self.api.config.get("first") or [] if k != about["room"]]
        if "first" in about:
            self.api.config.set("first", [*some, about["room"]] if about["first"] else some)
        net, one = self._of(about["room"])
        self._show(net, one)
        done(None)

    def do_ignore(self, about: dict, done, _failed) -> None:
        nick = about["who"].split("/")[-1]
        self.api.config.set("ignored", [n for n in self.ignored if n != nick] + ([nick] if about["on"] else []))
        done(None)

    def do_search(self, about: dict, done, _failed) -> None:
        net, one = self._of(about["room"])
        wanted = about["words"].casefold()
        found = {m["id"]: m for m in one.messages if wanted in m["text"].casefold()}
        if self.keeps:
            for m in self.history.search(net.id, one.name.lower(), about["words"]):
                found.setdefault(m["id"], m)
        done(sorted(found.values(), key=lambda m: -m["time"])[:60])

    def find(self, id: str, parent=None) -> None:
        """Show the channels a network has."""
        if hasattr(chats, "find"):
            chats.find(self, id, parent)

    def places(self) -> list[tuple[str, str]]:
        """Where there is something to look for: the networks somebody is on that have channels to be found."""
        return [(n.id, n.name) for n in self.networks.values() if n.ready and not n.twitch]

    def do_directory(self, about: dict, done, _failed) -> None:
        words = (about.get("words") or "").strip()
        places = self.places()
        net = self.networks.get(about.get("server") or (places[0][0] if places else ""))
        if net is None or not net.ready or net.twitch:
            return done({"rooms": [], "next": ""})
        known = self._lists.get(net.id)
        if known is not None and time.monotonic() - known[0] < LISTED:
            return done(self._channels(net, known[1], words))
        key = f"{net.id} list"
        waiting = self._asked.setdefault(key, [])
        waiting.append(lambda found: done(self._channels(net, found, words)))
        if len(waiting) == 1:
            net.look()
            QTimer.singleShot(LIST_WAIT * 1000, self, lambda: self._asked.get(key) is waiting and self._answer(key, []))

    def _channels(self, net: Network, found: list[dict], words: str) -> dict:
        """Those of a network's channels with these words in their name or topic, the fullest first."""
        wanted = words.casefold().split()
        some = [r for r in found if all(w in f"{r['id']} {r['topic']}".casefold() for w in wanted)]
        note = tr("irc_list_nothing") if not found else tr("irc_list_exact", name=f"#{words.lstrip('#').split()[0]}") if wanted and not some else tr("irc_list_more", count=len(some)) if len(some) > 200 else ""
        return {"rooms": [{**r, "id": f"{net.id}/{r['id']}", "there": f"{net.id}/{net.key(r['id'])}" in self.chats} for r in some[:200]], "next": "", "note": note}

    def do_command(self, about: dict, done, _failed) -> None:
        net, _one = self._of(about["room"])
        if not net.ready:
            raise chats.Wrong("unreachable")
        what, rest = about["name"], (about.get("rest") or "").strip()
        if what == "msg":
            who, _, text = rest.partition(" ")
            if not who or not text:
                raise chats.Wrong("words", tr("irc_msg_how"))
            to = net.channel(who)
            net.say(to.name, text)
            self._show(net, to)
            return done(self._key(net, to))
        if what == "whois" and rest:
            nick = rest.split()[0]
            self._asked.setdefault(f"{net.id} who", []).append(lambda who: self.trouble.emit(tr("irc_whois", name=nick, about=who.get("note") or tr("irc_whois_nothing"))))
            net.ask_who(nick)
        elif what == "away":
            net.out(write("AWAY", rest) if rest else "AWAY")
        elif what == "raw" and rest:
            net.out(typed(rest))
        done(None)

    def do_profile(self, about: dict, done, _failed) -> None:
        id, _, nick = about["who"].rpartition("/")
        net = self.networks.get(id) or next((n for n in self.networks.values() if any(about["who"] in c.people or c.name == about["who"] for c in n.channels.values())), None)
        rooms = [self._key(n, c) for n in self.networks.values() if n is net for c in n.channels.values() if nick in c.people]
        plain = {"id": f"{id}/{nick}" if id else nick, "name": nick, "ignored": nick in self.ignored, "rooms": rooms}
        if net is None or not net.ready or net.twitch:
            return done(plain)
        self._asked.setdefault(f"{net.id} who", []).append(lambda who: done({**plain, **{k: v for k, v in who.items() if k in ("note", "state")}}))
        net.ask_who(nick)
        QTimer.singleShot(5000, self, lambda: self._answer(f"{net.id} who", {}))

    # ── the way in ──
    def front(self, parent):
        from .signin import SignIn
        return SignIn(self, parent)

    def front_rows(self) -> list:
        from .signin import rows
        return rows(self)

    def console_rows(self) -> list:
        from .signin import console_rows
        return console_rows(self)

    def settings(self, parent):
        from .signin import Settings
        return Settings(self, parent)


__all__ = ["Irc", "KNOWN", "TWITCH"]
