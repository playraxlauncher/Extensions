"""An XMPP account, as Chats has it."""

from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

import requests
from PySide6.QtCore import QTimer, Signal
from PySide6.QtNetwork import QDnsLookup

from playrax.api import require, tr

from .client import SEARCH_AT, MUC_ADMIN, VCARD, Client, Talk, bare
from .stream import CLIENT, Stream, el

chats = require("chats")

KEPT_IN = "account.json"
#: How long to wait before trying again, in seconds, the first time, the second and so on.
AGAIN = (2, 5, 15, 30, 60, 120)
#: What is fetched without being asked for may be this large, in bytes.
SMALL = 12 << 20


class Xmpp(chats.Account):
    id, name, letter, colour = "xmpp", "XMPP", "X", "#d9752b"
    can = frozenset({"write", "reply", "edit", "like", "remove", "attach", "join", "leave", "chat", "make", "open", "members", "may", "invite", "remove_person", "ban", "change", "loud", "seen", "typing", "search", "profile", "ignore", "earlier", "later", "myself", "tag", "people", "directory"})
    example = "ann@example.org"

    _heard = Signal(object, object)
    _in = Signal(object, str)
    _ended = Signal(object, str)

    def __init__(self, api):
        super().__init__(api)
        self.about = tr("xmpp_about")
        self.client: Client | None = None
        self.wrong = ""
        self._seek: dict[str, tuple[str, list]] = {}       # rooms that are about to be looked for: by where, the words and who waits
        self._listed: dict[tuple[str, str], tuple[float, list]] = {}
        self._seeking = QTimer(self)                       # not one question for every letter somebody types
        self._seeking.setSingleShot(True)
        self._seeking.setInterval(600)
        self._seeking.timeout.connect(self._find)
        self._stream: Stream | None = None
        self._tries, self._new = 0, False
        self._heard.connect(lambda stream, one: self.client.hear(one) if stream is self._stream and self.client is not None else None)
        self._in.connect(self._is_in)
        self._ended.connect(self._over)
        self.files = api.storage.cache_dir / "files"
        self._there: dict[str, str] = {}
        self._way: set[str] = set()
        self._none: set[str] = set()
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(100)
        self._soon.timeout.connect(self._tell)
        self._dirty: set[str] = set()
        self._again = QTimer(self)
        self._again.setSingleShot(True)
        self._again.timeout.connect(lambda: self._connect(self.kept) if self.kept else None)
        api.jobs.run_async(self._tidy)

    def _tidy(self) -> None:
        self.files.mkdir(parents=True, exist_ok=True)
        self.files.chmod(0o700)
        for file in self.files.iterdir():
            if time.time() - file.stat().st_mtime > 14 * 86400:
                file.unlink(missing_ok=True)

    # ── signing in and out ──
    @property
    def kept(self) -> dict:
        kept = self.api.storage.load(KEPT_IN, {})
        return kept if isinstance(kept, dict) and kept.get("address") and kept.get("password") else {}

    def _keep(self, about: dict | None) -> None:
        path = self.api.storage.path(KEPT_IN)
        if about is None:
            path.unlink(missing_ok=True)
            return
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))         # XMPP has nothing else to sign in with again
        path.chmod(0o600)
        self.api.storage.save(KEPT_IN, about)

    def start(self) -> None:
        if self.kept:
            self._connect(self.kept)

    @property
    def entering(self) -> bool:
        return self.how == "starting" and not self.kept

    def enter(self, address: str, password: str, host: str = "") -> None:
        """Sign in. It is kept once the server has let them in."""
        address = bare(address.strip().removeprefix("xmpp:"))
        self.wrong, self._new, self._tries = "", True, 0
        self._trial = {"address": address, "password": password, "host": host.strip()}
        if "@" not in address or not password:
            self.wrong = tr("xmpp_missing")
            return self.changed.emit()
        self._connect(self._trial)

    def _connect(self, about: dict) -> None:
        """Where the server is, is asked first: it need not be at the domain itself."""
        self.is_("offline" if self._tries and not self._new else "starting")
        user, _, domain = about["address"].partition("@")
        if about.get("host"):
            host, _, port = about["host"].partition(":")
            port = int(port) if port.isdigit() else 5222
            return self._go(about, user, domain, [(host, port, port in (5223, 443))])
        self.places_of(domain, lambda domain, places: self._go(about, user, domain, places))

    def places_of(self, domain: str, then) -> None:
        """Where a server's clients connect, which it says in the DNS: ``then(domain, places)``."""
        found: dict[bool, list] = {}

        def done(tls: bool, look: QDnsLookup) -> None:
            found[tls] = sorted((r.priority(), -r.weight(), r.target().rstrip("."), r.port(), tls) for r in look.serviceRecords() if r.target().strip("."))
            look.deleteLater()
            if len(found) == 2:
                places = [(host, port, tls_) for _p, _w, host, port, tls_ in found[True] + found[False]]
                then(domain, places or [(domain, 5222, False), (domain, 5223, True)])
        for tls, name in ((True, "_xmpps-client._tcp"), (False, "_xmpp-client._tcp")):
            look = QDnsLookup(QDnsLookup.Type.SRV, f"{name}.{domain}", self)
            look.finished.connect(lambda tls=tls, look=look: done(tls, look))
            look.lookup()

    def _go(self, about: dict, user: str, domain: str, places: list) -> None:
        if self._stream is not None:
            self._stream.close()
        if self.client is None or self.client.me != about["address"]:
            self.chats = {}
            self.client = Client(about["address"], lambda one: self._stream.send(one) if self._stream is not None else None, self._told)
            self.client.shown = ("", str(self.api.config.get("note") or ""))
        self._stream = stream = Stream(user, domain, about["password"], places, ready=lambda full: self._in.emit(stream, full), heard=lambda one: self._heard.emit(stream, one), ended=lambda why: self._ended.emit(stream, why), trust=about.get("trust") or "", resource="")

    def _is_in(self, stream, full: str) -> None:
        if stream is not self._stream:
            return
        if self._new:
            self._keep(self._trial)
        self._new, self._tries = False, 0
        self.client.begin(full)
        self._me()
        self.is_("on")

    def _over(self, stream, why: str) -> None:
        if stream is not self._stream:
            return
        self._stream = None
        self.wrong = tr(f"xmpp_wrong_{why}") if why else ""
        if self.client is not None:
            self.client.ready = False
        if self._new or why == "password" or not self.kept:      # there is no use in trying that again
            self._new = False
            self.client, self.how = None, ""
            self.chats, self.views = {}, {}
            self.is_("none")
            return
        self._tries += 1
        self.is_("offline")
        self._again.start(AGAIN[min(self._tries, len(AGAIN)) - 1] * 1000)

    def sign_out(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.close()
        self._again.stop()
        self._keep(None)
        self.client = None
        self.forget()
        for name in list(self._there):
            Path(self._there.pop(name)).unlink(missing_ok=True)
        self._none.clear()
        self.is_("none")
        self.changed.emit()

    def close(self) -> None:
        self._again.stop()
        self._soon.stop()
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.close()

    def refresh(self) -> None:
        """Another connection asks for everything again. What is there already stays to be seen in the meantime."""
        if not self.kept:
            return
        self.close()
        self._new, self._tries = False, max(1, self._tries)
        self.start()

    # ── what the client says ──
    def _me(self) -> None:
        c = self.client
        self.me = chats.Person(c.me, c.name, f"face:{c.me}:{c.face}", "online")
        self.changed.emit()

    def _told(self, what: str, about) -> None:
        if what == "talk":
            self._show(about)
            self._later(about)
        elif what == "gone":
            self.chats.pop(about.id, None)
            self.changed.emit()
        elif what == "me":
            self._me()
        elif what == "message":
            talk, m, meant = about
            self._show(talk)
            self._later(talk)
            loud = self._loud(talk.id)
            if m is not None and m["kind"] != "event" and not m["mine"] and time.time() * 1000 - m["time"] < 60_000 and (meant or talk.unread and loud == "all") and loud != "none":
                self.news.emit({"room": talk.id, "name": self._name(talk), "who": m["name"], "text": m["text"], "kind": m["kind"], "direct": not talk.room, "loud": meant, "picture": f"face:{talk.id}:{talk.face}" if not talk.room else ""})
        elif what == "typing":
            self._later(about)
            QTimer.singleShot(31_000, self, lambda: self._later(about))
        elif what == "trouble":
            words, talk = about if isinstance(about, tuple) else (about, None)
            known = {"registration-required": "members", "not-authorized": "locked", "forbidden": "banned", "conflict": "nick", "item-not-found": "nowhere", "not-allowed": "make", "remote-server-not-found": "nowhere", "service-unavailable": "full"}.get(words)
            self.trouble.emit(tr(f"xmpp_room_{known}", name=talk.name if talk is not None else "") if known else words or tr("chats_wrong"))

    def _name(self, talk: Talk) -> str:
        return talk.name or talk.id

    def _loud(self, id: str) -> str:
        return (self.api.config.get("loud") or {}).get(id, "")

    def _show(self, talk: Talk) -> None:
        if not talk.room and not talk.known and not talk.asks and not talk.messages:
            return
        last = next((m for m in reversed(talk.messages) if m["kind"] not in ("event", "deleted")), None)
        loud, there = self._loud(talk.id), "join"
        if talk.asks and not talk.messages or talk.room and talk.asked_by and not talk.there:
            there = "invite"
        self.chats[talk.id] = chats.Chat(talk.id, self._name(talk), self, "group" if talk.room else "person", talk.topic if talk.room else "", f"face:{talk.id}:{talk.face}", with_="" if talk.room else talk.id, there=there, by=talk.asked_by or talk.id, byName=talk.asked_by or self._name(talk), unread=talk.unread if not talk.room or loud == "all" else 0, mentions=talk.mentions,
                                         marked=talk.room and talk.unread > 0 and not talk.mentions and loud != "none", loud=loud, first=talk.id in (self.api.config.get("first") or []), people=len(talk.people), alias=talk.id, last={k: last[k] for k in ("time", "who", "name", "kind", "text")} if last else None, time=talk.time, state="" if talk.room else talk.state if talk.known else "",
                                         note="" if talk.room else talk.note, writes=self.on and (talk.there or not talk.room))
        self.changed.emit()

    def _later(self, talk: Talk) -> None:
        self._dirty.add(talk.id)
        if not self._soon.isActive():
            self._soon.start()

    def _tell(self) -> None:
        dirty, self._dirty = self._dirty, set()
        for view in list(self.views.values()):
            if view.chat.id in dirty:
                self._put(view)

    def _put(self, view) -> None:
        talk = self.client.talks.get(view.chat.id) if self.client is not None else None
        if talk is None:
            return
        now, said = time.monotonic(), []
        for m in talk.messages:
            who = "" if talk.room else f"face:{m['who']}:{self.client.face if m['mine'] else talk.face}"
            said.append({**m, "likes": [dict(like) for like in m["likes"]], "picture": who, "file": dict(m["file"]) if m["file"] else None})
        seen: dict[str, list] = {}
        for name, id in talk.read.items():
            m = self.client._find(talk, id)
            if m is not None:
                seen.setdefault(m["id"], []).append({"id": name, "name": name, "picture": f"face:{talk.id}:{talk.face}"})
        self.take(view.name, {"changed": said, "order": [m["id"] for m in said], "more": not talk.full and (talk.room or self.client.remembers), "live": True, "typing": [n for n, until in talk.typing.items() if until > now], "seen": seen, "own": view.__dict__.setdefault("had", said[-1 - talk.unread]["id"] if 0 < talk.unread < len(said) else "")})

    def read(self, view, at: str = "") -> None:
        talk = self.client.talks.get(view.chat.id) if self.client is not None else None
        if talk is None:
            return
        self._put(view)
        if sum(m["kind"] != "event" for m in talk.messages) < 30 and not talk.full and not talk.__dict__.get("looked"):
            talk.__dict__["looked"] = True
            self.client.earlier(talk)

    # ── files ──
    def _fetch(self, name: str, get) -> str:
        """``get(file)`` puts it there, on a worker."""
        if name in self._there and Path(self._there[name]).is_file():
            return self._there[name]
        file = self.files / name
        if file.is_file():
            self._there[name] = str(file)
            return str(file)
        if name in self._way or name in self._none:
            return ""
        self._way.add(name)

        def came(_v) -> None:
            self._way.discard(name)
            self._there[name] = str(file)
            self.came.emit()

        def no(_exc) -> None:
            self._way.discard(name)
            self._none.add(name)
            self.came.emit()
        get(file, came, no)
        return ""

    def picture(self, address: str) -> str:
        kind, _, about = address.partition(":")
        who, _, face = about.rpartition(":")
        if kind != "face" or not face or self.client is None or not self.client.ready:
            return ""

        def get(file: Path, came, no) -> None:
            def put(raw: bytes) -> None:
                if len(raw) > 4 << 20:
                    return no(None)
                self.files.mkdir(parents=True, exist_ok=True)
                file.write_bytes(raw)
                came(None)
            self.client.picture(who, put, lambda: no(None))
        return self._fetch("f" + hashlib.sha1(about.encode()).hexdigest(), get)

    @staticmethod
    def _file_name(message) -> str:
        f = message.file or {}
        ending = Path(f.get("name") or "").suffix.lower()
        return "m" + hashlib.sha1((f.get("url") or "").encode()).hexdigest() + (ending if ending[1:].isalnum() and len(ending) < 9 else "")

    def file(self, chat, message, *, thumb: bool = False, wanted: bool = True) -> str:
        url = (message.file or {}).get("url") or ""
        if not url:
            return ""
        name = self._file_name(message)
        if not wanted:
            return self._there.get(name, "")
        return self._fetch(name, lambda file, came, no: self.api.jobs.run_async(self.api.net.download, url, file, on_done=came, on_error=no))

    def missed(self, message) -> bool:
        return self._file_name(message) in self._none

    # ── what somebody does ──
    def do(self, what: str, about: dict | None = None, done=None, failed=None) -> None:
        if self.client is None or not self.client.ready:
            (failed or (lambda w: self.trouble.emit(chats.explain(w))))(chats.Wrong("unreachable"))
            return
        super().do(what, about, done, failed)

    def _talk(self, about: dict) -> Talk:
        talk = self.client.talks.get(about["room"])
        if talk is None:
            raise chats.Wrong("nowhere")
        return talk

    def _message(self, about: dict) -> tuple[Talk, dict]:
        talk = self._talk(about)
        m = self.client._find(talk, about["id"])
        if m is None:
            raise chats.Wrong("nowhere")
        return talk, m

    def do_write(self, about: dict, done, _failed) -> None:
        self.client.say(self._talk(about), f"/me {about['text']}" if about.get("kind") == "emote" else about["text"], answers=about.get("answers") or "", edits=about.get("edits") or "")
        done(None)

    def do_like(self, about: dict, done, _failed) -> None:
        self.client.like(*self._message(about), about["key"])
        done(None)

    def do_remove(self, about: dict, done, _failed) -> None:
        self.client.remove(*self._message(about))
        done(None)

    def do_typing(self, about: dict, done, _failed) -> None:
        self.client.types(self._talk(about), bool(about.get("on")))
        done(None)

    def do_seen(self, about: dict, done, _failed) -> None:
        self.client.seen(self._talk(about), say=not about.get("quietly"))
        done(None)

    def do_earlier(self, about: dict, done, _failed) -> None:
        view = self.views.get(about["view"])
        if view is not None and (talk := self.client.talks.get(view.chat.id)) is not None:
            self.client.earlier(talk)
        QTimer.singleShot(900, self, lambda: done(None))

    def do_later(self, _about: dict, done, _failed) -> None:
        done(None)

    def do_attach(self, about: dict, done, failed) -> None:
        talk, path = self._talk(about), Path(about["path"])
        if not self.client.upload:
            raise chats.Wrong("noupload")
        size = path.stat().st_size
        if self.client.most and size > self.client.most:
            raise chats.Wrong("large", f"{self.client.most >> 20} MB")

        def put(url: str, headers: dict, get: str) -> None:
            if not url.startswith("https://") and not url.startswith("http://127.0.0.1:"):
                return failed(chats.Wrong("unreachable"))

            def send() -> None:
                with open(path, "rb") as data:
                    requests.put(url, data=data, headers={**headers, "Content-Type": about["type"], "Content-Length": str(size)}, timeout=(20, 600)).raise_for_status()
            self.api.jobs.run_async(send, on_done=lambda _v: (self.client.say(talk, get, file=get), self.client.say(talk, about["words"]) if about.get("words") else None, done(None)), on_error=lambda _exc: failed(chats.Wrong("unreachable")))
        self.client.place(about["name"], size, about["type"], put, lambda why: failed(chats.Wrong("", why)))

    def do_join(self, about: dict, done, failed) -> None:
        room, _, word = about["room"].strip().removeprefix("xmpp:").partition(" ")      # a password may follow
        room = bare(room.split("?")[0])
        talk = self.client.talks.get(room)
        if talk is not None and talk.asks and not talk.room:     # somebody who wants to know them
            self.client.let(talk)
            return done(room)
        if "@" not in room:
            if not self.client.rooms_at or not room:
                raise chats.Wrong("nowhere")
            room = f"{room}@{self.client.rooms_at}"
        self.client.enter(room, password=word.strip())
        self._until(lambda: room in self.client.talks and self.client.talks[room].there, lambda: done(room), failed)

    def _until(self, what, then, failed, times: int = 50) -> None:
        if self.client is None:
            return
        if what():
            then()
        elif times:
            QTimer.singleShot(200, self, lambda: self._until(what, then, failed, times - 1))
        else:
            failed(chats.Wrong("nowhere"))

    def do_leave(self, about: dict, done, _failed) -> None:
        self.client.leave(about["room"])
        done(None)

    # ── rooms there are ──
    def places(self) -> list[tuple[str, str]]:
        if self.client is None or not self.on:
            return []
        mine = [(self.client.rooms_at, tr("xmpp_place_mine", server=self.client.rooms_at))] if self.client.rooms_at else []
        return [(SEARCH_AT, tr("xmpp_place_all")), *mine]             # the one with people in it first

    def is_address(self, words: str) -> bool:
        return "@" in words

    def do_directory(self, about: dict, done, _failed) -> None:
        words = (about.get("words") or "").strip()
        server = about.get("server") or SEARCH_AT
        first = words.split(" ")[0]
        if "." in first and "@" not in first:               # another server, named first
            server, words = first.lower(), words[len(first):].strip()
        waiting = self._seek.get(server, ("", []))[1]
        self._seek[server] = (words, [*waiting, done])
        self._seeking.start()

    def _find(self) -> None:
        seek, self._seek = self._seek, {}
        for server, (words, waiting) in seek.items():
            self._look_at(server, words, waiting)

    def _found_room(self, address: str, name: str, people: int | None, marks: list, topic: str) -> dict:
        return {"id": address, "name": name or address.split("@")[0], "people": people or 0, "topic": "  ·  ".join(filter(None, [*marks, topic])), "there": address in self.chats}

    @staticmethod
    def _kinds(room: dict) -> list:
        """What is worth knowing of a room before going in."""
        kinds = room["kinds"]
        said = [tr("xmpp_room_empty") if room["people"] == 0 else ""]
        said += [tr(key) for feature, key in (("muc_temporary", "xmpp_room_temporary"), ("muc_persistent", "xmpp_room_permanent"),
                                             ("muc_membersonly", "xmpp_room_members"), ("muc_passwordprotected", "xmpp_room_password")) if feature in kinds]
        return [s for s in said if s]

    def _look_at(self, server: str, words: str, waiting: list) -> None:
        def answer(said: dict) -> None:
            for done in waiting:
                done(said)
        if self.client is None or not self.client.ready:
            return answer({"rooms": [], "next": ""})
        everywhere = server == SEARCH_AT
        key = (server, words if everywhere else "")         # a server says all of its rooms; the search is asked anew

        def show(found: list) -> None:
            self._listed[key] = (time.monotonic(), found)
            if everywhere:
                some = [self._found_room(r["address"], r["name"], r["people"], [r["address"].split("@")[-1]], r["topic"]) for r in found]
            else:
                wanted = words.casefold().split()
                there = [r for r in found if all(w in f"{r['address']} {r['name']} {r['topic']}".casefold() for w in wanted)]
                there.sort(key=lambda r: (-(r["people"] or 0), (r["name"] or r["address"]).casefold()))
                some = [self._found_room(r["address"], r["name"], r["people"], self._kinds(r), r["topic"]) for r in there]
            answer({"rooms": some[:200], "next": ""})

        def ask_each(rooms: list) -> None:
            finish = self.client.look_round(rooms, show)
            QTimer.singleShot(8000, self, finish)             # a room that never answers does not hold up the rest

        def failed(why: str) -> None:
            answer({"rooms": [], "next": "", "note": tr("xmpp_search_failed", why=why or "?")})
        known = self._listed.get(key)
        if known is not None and time.monotonic() - known[0] < 600:
            return show(known[1])
        if everywhere:
            self.client.search(words, show, failed)
        else:
            self.client.browse(server, ask_each, failed)

    def change_password(self, password: str, done, failed) -> None:
        if self.client is None or not self.client.ready:
            return failed("")

        def changed() -> None:
            if self.kept:
                self._keep({**self.kept, "password": password})
            done()
        self.client.change_password(password, changed, failed)

    def do_chat(self, about: dict, done, _failed) -> None:
        who = bare(about["who"].strip().removeprefix("xmpp:").split("?")[0])
        if "@" not in who or " " in who:
            raise chats.Wrong("nowhere")
        self._show(self.client.add(who))
        self._until(lambda: who in self.chats, lambda: done(who), _failed)

    def do_people(self, about: dict, done, _failed) -> None:
        words = about["words"].strip().lower()
        done([{"id": words, "name": words}] if "@" in words[1:-1] and " " not in words else [])

    def do_make(self, about: dict, done, _failed) -> None:
        if not self.client.rooms_at:
            raise chats.Wrong("unknown")
        self.client.make(about["name"], done, open_=bool(about.get("open")), topic=about.get("topic") or "")

    def do_members(self, about: dict, done, _failed) -> None:
        talk = self._talk(about)
        done([{"id": p["address"] or f"{talk.id}/{n}", "name": n, "level": p["level"], "there": "join", "state": p["state"]} for n, p in sorted(talk.people.items(), key=lambda p: (-p[1]["level"], p[0].lower()))] if talk.room else [{"id": talk.id, "name": self._name(talk), "picture": f"face:{talk.id}:{talk.face}", "state": talk.state, "note": talk.note}])

    def do_may(self, about: dict, done, _failed) -> None:
        talk = self._talk(about)
        level = (talk.people.get(talk.nick) or {}).get("level", 0)
        done({"level": level, "invite": talk.room, "remove": level >= 50, "ban": level >= 80, "topic": level >= 50, "name": False})

    def _nick(self, talk: Talk, who: str) -> str:
        return next((n for n, p in talk.people.items() if who in (p["address"], f"{talk.id}/{n}", n)), who)

    def do_invite(self, about: dict, done, _failed) -> None:
        talk = self._talk(about)
        who = bare(about["who"])
        self.client.ask(el("query", MUC_ADMIN, None, el("item", MUC_ADMIN, affiliation="member", jid=who)), to=talk.id, type="set")        # or a room that is only for those in it lets nobody in
        self.client.out(el("message", CLIENT, None, el("x", "jabber:x:conference", jid=talk.id, reason=about.get("reason") or None), to=who))
        done(None)

    def do_remove_person(self, about: dict, done, failed) -> None:
        talk = self._talk(about)
        self.client.ask(el("query", MUC_ADMIN, None, el("item", MUC_ADMIN, None, *([el("reason", MUC_ADMIN, about["reason"])] if about.get("reason") else []), nick=self._nick(talk, about["who"]), role="none")), to=talk.id, type="set", done=lambda _a: done(None), failed=lambda why: failed(chats.Wrong("forbidden", why)))

    def do_ban(self, about: dict, done, failed) -> None:
        talk = self._talk(about)
        self.client.ask(el("query", MUC_ADMIN, None, el("item", MUC_ADMIN, jid=bare(about["who"]), affiliation="outcast" if about.get("on") else "none")), to=talk.id, type="set", done=lambda _a: done(None), failed=lambda why: failed(chats.Wrong("forbidden", why)))

    def do_change(self, about: dict, done, _failed) -> None:
        if "topic" not in about:
            raise chats.Wrong("unknown")
        self.client.subject(self._talk(about).id, about["topic"])
        done(None)

    def do_ignore(self, about: dict, done, _failed) -> None:
        self.client.block(about["who"], bool(about["on"]))
        done(None)

    def do_loud(self, about: dict, done, _failed) -> None:
        self.api.config.set("loud", {**(self.api.config.get("loud") or {}), about["room"]: about["how"]})
        self._show(self._talk(about))
        done(None)

    def do_tag(self, about: dict, done, _failed) -> None:
        some = [k for k in self.api.config.get("first") or [] if k != about["room"]]
        if "first" in about:
            self.api.config.set("first", [*some, about["room"]] if about["first"] else some)
        self._show(self._talk(about))
        done(None)

    def do_search(self, about: dict, done, _failed) -> None:
        wanted = about["words"].casefold()
        done([{**m, "picture": ""} for m in reversed(self._talk(about).messages) if wanted in m["text"].casefold()][:60])

    def do_profile(self, about: dict, done, _failed) -> None:
        who = bare(about["who"]) if "/" not in about["who"] else about["who"]
        talk = self.client.talks.get(who)
        plain = {"id": who, "name": self._name(talk) if talk is not None else who.split("/")[-1], "picture": f"face:{who}:{talk.face}" if talk is not None else "", "state": talk.state if talk is not None else "", "note": talk.note if talk is not None else "", "ignored": who in self.client.blocked, "rooms": [t.id for t in self.client.talks.values() if t.room and any(p["address"] == who for p in t.people.values())]}
        self.client.ask(el("vCard", VCARD), to=who, done=lambda a: done({**plain, "name": (plain["name"] if talk is not None and talk.known else "") or a.findtext(f"{{{VCARD}}}vCard/{{{VCARD}}}NICKNAME") or a.findtext(f"{{{VCARD}}}vCard/{{{VCARD}}}FN") or plain["name"]}), failed=lambda _w: done(plain))

    def do_myself(self, about: dict, done, _failed) -> None:
        if "name" in about:
            self.client.call_me(about["name"])
        if "state" in about or "note" in about:
            how, note = self.client.shown
            if "state" in about:
                how = {"online": "", "unavailable": "away", "offline": "unavailable"}.get(about["state"], "")
            if "note" in about:
                note = about["note"]
                self.api.config.set("note", note)
            self.client.show(how, note)
        done(None)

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


__all__ = ["Xmpp"]
