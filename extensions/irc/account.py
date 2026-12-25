"""Every IRC network somebody is on, as one account of Chats. A network is a space there, with its channels in it."""

from __future__ import annotations

import os
import random
import secrets
import time

from PySide6.QtCore import QTimer, Signal

from playrax.api import require, tr

from .network import Channel, Network
from .wire import Connection, write

chats = require("chats")

KEPT_IN = "networks.json"
#: Networks to pick from: ``(name, host, port)``. Any other can be typed in.
KNOWN = (("Libera.Chat", "irc.libera.chat", 6697), ("OFTC", "irc.oftc.net", 6697), ("hackint", "irc.hackint.org", 6697), ("Rizon", "irc.rizon.net", 6697), ("EFnet", "irc.efnet.org", 6697), ("Twitch", "irc.chat.twitch.tv", 6697))
TWITCH = "irc.chat.twitch.tv"
#: How long to wait before trying again, in seconds, the first time, the second and so on.
AGAIN = (2, 5, 15, 30, 60, 120)


class Irc(chats.Account):
    id, name, letter, colour = "irc", "IRC", "#", "#5b78c7"
    look = "lines"                                # as it has always been there
    can = frozenset({"write", "reply", "like", "join", "leave", "chat", "members", "may", "invite", "remove_person", "change", "loud", "seen", "typing", "search", "directory", "profile", "ignore", "earlier", "later", "myself", "tag"})
    example = "nickname"

    _heard = Signal(str, object)                         # from a connection's threads
    _ended = Signal(str, object, str)

    def __init__(self, api):
        super().__init__(api)
        self.about = tr("irc_about")
        self.networks: dict[str, Network] = {}
        self.wrong = ""                                  # why the last sign-in came to nothing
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
        if net is not None:
            for key in [k for k in self.chats if k.startswith(f"{id}/")] + [id]:
                self.chats.pop(key, None)
        self._stand()
        self.changed.emit()

    def _open(self, about: dict) -> None:
        id = about["id"]
        net = self.networks.get(id)
        if net is None:
            net = self.networks[id] = Network(about, lambda line, id=id: id in self._wires and self._wires[id].send(line), lambda what, more, id=id: self._told(id, what, more))
            for one in net.channels.values():
                self._show(net, one)
            self._show_network(net)
        wire = self._wires[id] = Connection(about["host"], int(about["port"]), tls=bool(about.get("tls", True)), heard=lambda line: self._heard.emit(id, (wire, line)), ended=lambda why: self._ended.emit(id, wire, why), check=not about.get("unchecked"))
        net.begin()

    def _hear(self, id: str, what) -> None:
        wire, line = what
        if self._wires.get(id) is wire and id in self.networks:
            self.networks[id].hear(line)

    def _over(self, id: str, wire, why: str) -> None:
        """A connection has ended. Unless somebody wanted that, there is another one soon."""
        if self._wires.get(id) is not wire:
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

    # ── what a network says ──
    def _told(self, id: str, what: str, about) -> None:
        net = self.networks.get(id)
        if net is None:
            return
        if what == "state":
            self._tries.pop(id, None)
            self._stand()
            self._show_network(net)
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
            self._answer(f"{id} list", {"rooms": [{**r, "id": f"{id}/{r['id']}", "there": f"{id}/{net.key(r['id'])}" in self.chats} for r in about], "next": ""})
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
        self.take(view.name, {"changed": said, "order": [m["id"] for m in said], "more": net.remembers and not one.full, "live": True, "typing": [n for n, until in one.typing.items() if until > now], "own": view.__dict__.setdefault("had", said[-1 - one.unread]["id"] if 0 < one.unread < len(said) else "")})

    def read(self, view, at: str = "") -> None:
        self._put(view)

    # ── what somebody does ──
    def do_earlier(self, about: dict, done, _failed) -> None:
        view = self.views.get(about["view"])
        if view is not None:
            net, one = self._of(view.chat.id)
            net.earlier(one)
        QTimer.singleShot(1200, self, lambda: done(None))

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

    def do_join(self, about: dict, done, failed) -> None:
        net, name = self._net(about["room"].strip())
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
        net, name = self._net(about["who"].strip().lstrip("@"))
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
        _net, one = self._of(about["room"])
        wanted = about["words"].casefold()
        done([m for m in reversed(one.messages) if wanted in m["text"].casefold()][:60])

    def do_directory(self, about: dict, done, failed) -> None:
        words = (about.get("words") or "").strip()
        net = next((n for n in self.networks.values() if n.ready and not n.twitch), None)
        if net is None or len(words) < 2:
            return done({"rooms": [], "next": ""})
        self._asked.setdefault(f"{net.id} list", []).append(done)
        if len(self._asked[f"{net.id} list"]) == 1:
            net.look(words)
            QTimer.singleShot(12_000, self, lambda: self._answer(f"{net.id} list", {"rooms": [], "next": ""}))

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
