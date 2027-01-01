"""What goes on in an XMPP account: who somebody knows, the rooms they are in, and what was written.

It is told what comes in and says what is to go out. Neither Qt nor Playrax
is known here, so all of it can be tried without either.
"""

from __future__ import annotations

import base64
import hashlib
import itertools
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import unquote, urlsplit
from xml.etree.ElementTree import Element

from .stream import CLIENT, el

ROSTER, DISCO_ITEMS, DISCO_INFO, MAM, RSM, FORM = "jabber:iq:roster", "http://jabber.org/protocol/disco#items", "http://jabber.org/protocol/disco#info", "urn:xmpp:mam:2", "http://jabber.org/protocol/rsm", "jabber:x:data"
CARBONS, FORWARD, DELAY, SID, STATES = "urn:xmpp:carbons:2", "urn:xmpp:forward:0", "urn:xmpp:delay", "urn:xmpp:sid:0", "http://jabber.org/protocol/chatstates"
MUC, MUC_USER, MUC_ADMIN, MUC_OWNER, DIRECT = "http://jabber.org/protocol/muc", "http://jabber.org/protocol/muc#user", "http://jabber.org/protocol/muc#admin", "http://jabber.org/protocol/muc#owner", "jabber:x:conference"
CORRECT, RETRACT, REACT, REPLY, FALLBACK, MARKS, RECEIPT, HINTS, OOB = "urn:xmpp:message-correct:0", "urn:xmpp:message-retract:1", "urn:xmpp:reactions:0", "urn:xmpp:reply:0", "urn:xmpp:fallback:0", "urn:xmpp:chat-markers:0", "urn:xmpp:receipts", "urn:xmpp:hints", "jabber:x:oob"
PUBSUB, EVENTS, BOOKMARKS, AVATAR, AVATAR_DATA, VCARD, VCARD_UPDATE, UPLOAD, BLOCK, NICK = "http://jabber.org/protocol/pubsub", "http://jabber.org/protocol/pubsub#event", "urn:xmpp:bookmarks:1", "urn:xmpp:avatar:metadata", "urn:xmpp:avatar:data", "vcard-temp", "vcard-temp:x:update", "urn:xmpp:http:upload:0", "urn:xmpp:blocking", "http://jabber.org/protocol/nick"
#: Ways of encrypting from end to end that others may use. Playrax knows none of them, and says so in place of what was written.
SECRET = ("eu.siacs.conversations.axolotl", "urn:xmpp:omemo:2", "jabber:x:encrypted", "urn:xmpp:openpgp:0", "urn:xmpp:otr:0")
FEATURES = (DISCO_INFO, CARBONS, STATES, CORRECT, RETRACT, REACT, REPLY, MARKS, RECEIPT, OOB, MUC, DIRECT, f"{BOOKMARKS}+notify", f"{AVATAR}+notify", f"{NICK}+notify", "urn:xmpp:ping")
KEPT = 800
KINDS = {"image": ("png", "jpg", "jpeg", "gif", "webp", "avif"), "video": ("mp4", "webm", "mov", "mkv"), "audio": ("ogg", "opus", "mp3", "m4a", "oga", "flac", "wav")}
_ids = itertools.count(1)


def bare(address: str) -> str:
    return address.split("/", 1)[0].lower()


def rest(address: str) -> str:
    return address.split("/", 1)[1] if "/" in address else ""


def stamp(text: str | None) -> float:
    try:
        return datetime.fromisoformat((text or "").replace("Z", "+00:00")).timestamp() * 1000
    except ValueError:
        return time.time() * 1000


def linked(address: str) -> dict | None:
    """What a link to a file is about, by its name. ``None`` for one that is no file somebody has sent."""
    url = urlsplit(address.strip())
    if url.scheme not in ("https", "http") or " " in address.strip() or not url.hostname:
        return None
    name = unquote(url.path.rsplit("/", 1)[-1])
    ending = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    kind = next((k for k, some in KINDS.items() if ending in some), "file")
    return {"name": name or url.hostname, "size": 0, "type": f"{kind}/{ending}" if kind != "file" else "", "wide": 0, "tall": 0, "long": 0, "thumb": False, "voice": False, "wave": [], "url": address.strip(), "kind": kind}


SEARCH, SEARCH_AT = "urn:xmpp:channel-search:0:search", "api@search.jabber.network"
REGISTER = "jabber:iq:register"


@dataclass
class Talk:
    """A chat with somebody, or a room."""

    id: str
    room: bool = False
    name: str = ""
    topic: str = ""
    nick: str = ""                                # in a room: what somebody is called there themselves
    there: bool = False
    known: bool = False                           # among somebody's contacts
    asks: bool = False                            # they want to see when somebody is there
    asked_by: str = ""                            # who has invited to it
    subscribed: str = "none"
    people: dict[str, dict] = field(default_factory=dict)       # of a room, by nick: level, address
    shows: dict[str, tuple[str, str]] = field(default_factory=dict)      # of somebody, by device: how they are, and what they say about it
    face: str = ""
    messages: list[dict] = field(default_factory=list)
    unread: int = 0
    mentions: int = 0
    time: float = 0.0
    typing: dict[str, float] = field(default_factory=dict)
    full: bool = False                            # there is nothing older
    read: dict[str, str] = field(default_factory=dict)          # up to where the others have

    @property
    def state(self) -> str:
        some = [s for s, _w in self.shows.values()]
        return "online" if "online" in some else "unavailable" if some else "offline"

    @property
    def note(self) -> str:
        return next((w for _s, w in self.shows.values() if w), "")


class Client:
    """``out(element)`` sends one, ``told(what, about)`` hears what has changed: "state", "talk", "message", "gone", "face", "me", "trouble"."""

    def __init__(self, address: str, out: Callable[[Element], None], told: Callable[[str, object], None]):
        self.me, self.out, self.told = bare(address), out, told
        self.domain = self.me.split("@", 1)[-1]
        self.name, self.face = self.me.split("@")[0], ""
        self.full = ""
        self.ready = False
        self.shown = ("", "")                                  # how somebody has said they are, and what with it
        self.talks: dict[str, Talk] = {}
        self.upload = ""                                       # where files can be put, and how large they may be
        self.most = 0
        self.rooms_at = ""                                     # where the server has its rooms
        self.remembers = False
        self.blocked: set[str] = set()
        self._waits: dict[str, tuple[Callable, Callable | None, str]] = {}
        self._pages: dict[str, tuple[Talk | None, list]] = {}

    # ── asking ──
    def ask(self, inside: Element | None, *, to: str | None = None, type: str = "get", done: Callable[[Element], None] | None = None, failed: Callable[[str], None] | None = None) -> None:      # noqa: A002
        id = f"q{next(_ids)}-{secrets.token_hex(3)}"
        self._waits[id] = (done or (lambda _e: None), failed, to or "")
        self.out(el("iq", CLIENT, None, inside, type=type, id=id, to=to))

    def _on_iq(self, one: Element) -> None:
        kind, id, who = one.get("type"), one.get("id") or "", one.get("from") or ""
        if kind in ("result", "error"):
            done, failed, to = self._waits.get(id, (None, None, ""))
            if done is None or bare(who or self.me) not in (bare(to or self.me), self.domain) or to and bare(who) != bare(to):      # an answer from somebody who was not asked
                return
            self._waits.pop(id)
            if kind == "result":
                done(one)
            elif failed is not None:
                error = one.find(f"{{{CLIENT}}}error")
                failed(error.findtext("{urn:ietf:params:xml:ns:xmpp-stanzas}text") or next((c.tag.split("}")[1] for c in error), "") if error is not None else "")
            return
        inside = next(iter(one), None)
        if kind == "set" and inside is not None and inside.tag == f"{{{ROSTER}}}query" and bare(who or self.me) == self.me:
            for item in inside:
                self._item(item)
            self.out(el("iq", CLIENT, None, type="result", id=id))
        elif kind == "get" and inside is not None and inside.tag == f"{{{DISCO_INFO}}}query":
            self.out(el("iq", CLIENT, None, el("query", DISCO_INFO, None, el("identity", DISCO_INFO, category="client", type="pc", name="Playrax"), *(el("feature", DISCO_INFO, var=f) for f in FEATURES), node=inside.get("node")), type="result", id=id, to=who))
        elif kind == "get" and inside is not None and inside.tag == "{urn:xmpp:ping}ping":
            self.out(el("iq", CLIENT, None, type="result", id=id, to=who or None))
        elif kind in ("get", "set"):
            self.out(el("iq", CLIENT, None, el("error", CLIENT, None, el("service-unavailable", "urn:ietf:params:xml:ns:xmpp-stanzas"), type="cancel"), type="error", id=id, to=who or None))

    def hear(self, one: Element) -> None:
        run = {f"{{{CLIENT}}}iq": self._on_iq, f"{{{CLIENT}}}message": self._on_message, f"{{{CLIENT}}}presence": self._on_presence}.get(one.tag)
        if run is not None:
            run(one)

    # ── being there ──
    def begin(self, full: str) -> None:
        """Somebody is signed in, by this address."""
        self.full, self.ready, self._waits, self._pages = full, True, {}, {}
        for talk in self.talks.values():
            talk.there, talk.people, talk.shows, talk.typing = False, {}, {}, {}
        self.ask(el("query", ROSTER), done=self._roster)
        self.ask(el("query", DISCO_ITEMS), to=self.domain, done=self._services)
        self.ask(el("query", DISCO_INFO), to=self.me, done=self._about_me)
        self.ask(el("enable", CARBONS), type="set")
        self.ask(el("blocklist", BLOCK), done=lambda a: self.blocked.update(i.get("jid", "") for i in a.iter(f"{{{BLOCK}}}item")))
        self.ask(el("pubsub", PUBSUB, None, el("items", PUBSUB, node=BOOKMARKS)), done=lambda a: [self._bookmark(i) for i in a.iter(f"{{{PUBSUB}}}item")])
        self.ask(el("vCard", VCARD), done=self._my_card)

    def _roster(self, answer: Element) -> None:
        for item in answer.iter(f"{{{ROSTER}}}item"):
            self._item(item)
        self.show(*self.shown)
        self.told("state", None)

    def show(self, how: str = "", note: str = "") -> None:
        """Say that somebody is there, or how: "away", "dnd", or "unavailable" for nobody to see it."""
        self.shown = (how, note)
        self.out(el("presence", CLIENT, None, *([el("show", CLIENT, how)] if how in ("away", "dnd", "xa", "chat") else []), *([el("status", CLIENT, note)] if note else []), *([el("x", VCARD_UPDATE, None, el("photo", VCARD_UPDATE, self.face))] if self.face else []), type="unavailable" if how == "unavailable" else None))

    def talk(self, id: str, *, room: bool = False) -> Talk:
        id = bare(id)
        if id not in self.talks:
            self.talks[id] = Talk(id, room, name=id.split("@")[0] if room or "@" in id else id)
        return self.talks[id]

    def _item(self, item: Element) -> None:
        id, sub = bare(item.get("jid", "")), item.get("subscription") or "none"
        if sub == "remove":
            if id in self.talks and not self.talks[id].messages:
                self.told("gone", self.talks.pop(id))
            elif id in self.talks:
                self.talks[id].known = False
            return
        talk = self.talk(id)
        talk.known, talk.subscribed, talk.name = True, sub, item.get("name") or talk.name
        self.told("talk", talk)

    def _services(self, answer: Element) -> None:
        def about(info: Element, at: str) -> None:
            has = {f.get("var") for f in info.iter(f"{{{DISCO_INFO}}}feature")}
            if UPLOAD in has:
                self.upload = at
                self.most = next((int(v) for f in info.iter(f"{{{FORM}}}field") if f.get("var") == "max-file-size" and (v := f.findtext(f"{{{FORM}}}value") or "").isdigit()), 0)
                self.told("state", None)
            if MUC in has and not self.rooms_at and any(i.get("category") == "conference" and i.get("type") == "text" for i in info.iter(f"{{{DISCO_INFO}}}identity")):
                self.rooms_at = at
        for item in answer.iter(f"{{{DISCO_ITEMS}}}item"):
            if (at := item.get("jid")) and not item.get("node"):
                self.ask(el("query", DISCO_INFO), to=at, done=lambda info, at=at: about(info, at))

    def _about_me(self, answer: Element) -> None:
        self.remembers = MAM in {f.get("var") for f in answer.iter(f"{{{DISCO_INFO}}}feature")}
        if self.remembers:                                     # what was written last, whoever it was with
            self._page(None, before="", most=100)

    # ── rooms there are ──
    def browse(self, at: str, done: Callable[[list], None], failed: Callable[[str], None]) -> None:
        """The public rooms of a server, or of the part of it that has them: ``done`` gets ``(address, name)`` for each."""
        def items(to: str, then: Callable[[list], None]) -> None:
            self.ask(el("query", DISCO_ITEMS), to=to, done=lambda a: then([(i.get("jid") or "", i.get("name") or "") for i in a.iter(f"{{{DISCO_ITEMS}}}item")]), failed=failed)

        def rooms(found: list) -> None:
            done([(jid, name) for jid, name in found if "@" in jid])

        def among(parts: list) -> None:
            """Which of a server's parts has the rooms."""
            if not parts:
                return done([])
            at_, rest = parts[0], parts[1:]

            def about(info: Element) -> None:
                if any(i.get("category") == "conference" and i.get("type") == "text" for i in info.iter(f"{{{DISCO_INFO}}}identity")):
                    items(at_, rooms)
                else:
                    among(rest)
            self.ask(el("query", DISCO_INFO), to=at_, done=about, failed=lambda _why: among(rest))

        def first(found: list) -> None:
            if any("@" in jid for jid, _name in found):
                rooms(found)
            else:
                among([jid for jid, _name in found if jid][:12])
        items(at, first)

    def look_round(self, rooms: list[tuple[str, str]], done: Callable[[list], None], most: int = 300, at_once: int = 25) -> Callable[[], None]:
        """Ask each room about itself: how many are in it and what kind it is (XEP-0045, 6.4).

        ``done`` gets a dict for each room once all have answered. What is given back ends the waiting
        sooner, for a room that never answers: those that have not are then said with no count.
        """
        found = [{"address": jid, "name": name, "people": None, "kinds": set(), "topic": ""} for jid, name in rooms]
        waiting = list(found[:most])
        left, over = [len(waiting)], []

        def finish() -> None:
            if not over:
                over.append(True)
                done(found)

        def next_one() -> None:
            if over or not waiting:
                return
            room = waiting.pop(0)

            def got(info: Element | None = None) -> None:
                if info is not None:
                    room["kinds"] = {str(f.get("var")) for f in info.iter(f"{{{DISCO_INFO}}}feature") if str(f.get("var")).startswith("muc_")}
                    said = {f.get("var"): f.findtext(f"{{{FORM}}}value") or "" for f in info.iter(f"{{{FORM}}}field")}
                    n = said.get("muc#roominfo_occupants", "")
                    room["people"] = int(n) if n.isdigit() else None
                    room["topic"] = said.get("muc#roominfo_description") or said.get("muc#roominfo_subject") or ""
                    room["name"] = room["name"] or said.get("muc#roomconfig_roomname", "")
                left[0] -= 1
                if left[0]:
                    next_one()
                else:
                    finish()
            self.ask(el("query", DISCO_INFO), to=room["address"], done=got, failed=lambda _why: got())
        if not waiting:
            finish()
        for _ in range(min(at_once, len(waiting))):
            next_one()
        return finish

    def search(self, words: str, done: Callable[[list], None], failed: Callable[[str], None]) -> None:
        """Ask search.jabber.network for public rooms on any server (XEP-0433): ``done`` gets a dict for each."""
        def field(var: str, value: str, **more) -> Element:
            return el("field", FORM, None, el("value", FORM, value), var=var, **more)
        fields = [field("FORM_TYPE", "urn:xmpp:channel-search:0:search-params", type="hidden"), field("key", "{urn:xmpp:channel-search:0:order}nusers")]
        fields += [field("q", words), field("sinname", "true"), field("sindescription", "true")] if words else [field("all", "true")]

        def answered(answer: Element) -> None:
            def text(item: Element, name: str) -> str:
                return item.findtext(f"{{{SEARCH}}}{name}") or ""
            done([{"address": item.get("address"), "name": text(item, "name"), "people": int(n) if (n := text(item, "nusers")).isdigit() else 0, "topic": text(item, "description")}
                  for item in answer.iter(f"{{{SEARCH}}}item") if item.get("address")])
        self.ask(el("search", SEARCH, None, el("set", RSM, None, el("max", RSM, "100")), el("x", FORM, None, *fields, type="submit")), to=SEARCH_AT, done=answered, failed=failed)

    def change_password(self, password: str, done: Callable[[], None], failed: Callable[[str], None]) -> None:
        self.ask(el("query", REGISTER, None, el("username", REGISTER, self.me.split("@")[0]), el("password", REGISTER, password)), to=self.domain, type="set", done=lambda _a: done(), failed=failed)

    # ── rooms ──
    def _bookmark(self, item: Element) -> None:
        about = item.find(f"{{{BOOKMARKS}}}conference")
        if about is not None and "@" in (item.get("id") or ""):
            talk = self.talk(item.get("id"), room=True)
            talk.room, talk.name = True, about.get("name") or talk.name
            if about.get("autojoin") in ("true", "1") and not talk.there:
                self.enter(talk.id, about.findtext(f"{{{BOOKMARKS}}}nick") or "", about.findtext(f"{{{BOOKMARKS}}}password") or "", keep=False)
            self.told("talk", talk)

    def enter(self, id: str, nick: str = "", password: str = "", *, keep: bool = True) -> Talk:
        talk = self.talk(id, room=True)
        talk.room, talk.asked_by, talk.nick = True, "", nick or talk.nick or re.sub(r"[\s/@]", "", self.name) or "player"
        known = any(m["kind"] != "event" for m in talk.messages)
        self.out(el("presence", CLIENT, None, el("x", MUC, None, el("history", MUC, maxstanzas="0" if known else "50"), *([el("password", MUC, password)] if password else [])), to=f"{talk.id}/{talk.nick}"))
        if keep:
            self.ask(el("pubsub", PUBSUB, None, el("publish", PUBSUB, None, el("item", PUBSUB, None, el("conference", BOOKMARKS, None, el("nick", BOOKMARKS, talk.nick), *([el("password", BOOKMARKS, password)] if password else []), autojoin="true", name=talk.name), id=talk.id), node=BOOKMARKS), _options(access="whitelist")), type="set")
        return talk

    def leave(self, id: str) -> None:
        talk = self.talks.pop(bare(id), None)
        if talk is None:
            return
        if talk.room:
            self.out(el("presence", CLIENT, type="unavailable", to=f"{talk.id}/{talk.nick}"))
            self.ask(el("pubsub", PUBSUB, None, el("retract", PUBSUB, None, el("item", PUBSUB, id=talk.id), node=BOOKMARKS, notify="true")), type="set")
        elif talk.known:
            self.ask(el("query", ROSTER, None, el("item", ROSTER, jid=talk.id, subscription="remove")), type="set")
        elif talk.asks:
            self.out(el("presence", CLIENT, type="unsubscribed", to=talk.id))
        self.told("gone", talk)

    def make(self, name: str, done: Callable[[str], None], *, open_: bool = False, topic: str = "") -> None:
        """A new room, which stays when nobody is in it."""
        id = f"{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-') or 'room'}-{secrets.token_hex(3)}@{self.rooms_at}"
        talk = self.talk(id, room=True)
        talk.name = name

        def there() -> None:
            wants = {"muc#roomconfig_roomname": name, "muc#roomconfig_persistentroom": "1", "muc#roomconfig_membersonly": "0" if open_ else "1", "muc#roomconfig_publicroom": "1" if open_ else "0", "muc#roomconfig_whois": "moderators" if open_ else "anyone", "muc#roomconfig_allowinvites": "1", "mam": "1", "muc#roomconfig_enablearchiving": "1"}

            def fill(form: Element) -> None:
                has = {f.get("var") for f in form.iter(f"{{{FORM}}}field")}
                fields = [el("field", FORM, None, el("value", FORM, v), var=k) for k, v in {"FORM_TYPE": "http://jabber.org/protocol/muc#roomconfig", **{k: v for k, v in wants.items() if k in has}}.items()]
                self.ask(el("query", MUC_OWNER, None, el("x", FORM, None, *fields, type="submit")), to=id, type="set", done=lambda _a: (self.subject(id, topic) if topic else None, done(id)), failed=lambda why: self.told("trouble", why))
            self.ask(el("query", MUC_OWNER), to=id, done=fill, failed=lambda why: self.told("trouble", why))
        talk.__dict__["then"] = there
        self.enter(id)

    def subject(self, id: str, words: str) -> None:
        self.out(el("message", CLIENT, None, el("subject", CLIENT, words), to=bare(id), type="groupchat", id=f"s{next(_ids)}"))

    def _on_presence(self, one: Element) -> None:
        who, kind = one.get("from") or "", one.get("type") or ""
        id, name = bare(who), rest(who)
        talk = self.talks.get(id)
        if talk is not None and talk.room or one.find(f"{{{MUC_USER}}}x") is not None:
            return self._occupant(self.talk(id, room=True), name, kind, one)
        if kind == "subscribe":
            if id in self.blocked:
                return
            talk = self.talk(id)
            if talk.known and talk.subscribed in ("to", "both"):        # they were asked first, and this is their half of it
                self.out(el("presence", CLIENT, type="subscribed", to=id))
            else:
                talk.asks = True
                talk.name = one.findtext(f"{{{NICK}}}nick") or talk.name
                self.told("talk", talk)
        elif talk is not None and kind in ("", "unavailable"):
            if kind:
                talk.shows.pop(name, None)
            else:
                show = one.findtext(f"{{{CLIENT}}}show") or ""
                talk.shows[name] = ("unavailable" if show in ("away", "xa", "dnd") else "online", one.findtext(f"{{{CLIENT}}}status") or "")
                talk.face = one.findtext(f"{{{VCARD_UPDATE}}}x/{{{VCARD_UPDATE}}}photo") or talk.face
            self.told("talk", talk)

    def _occupant(self, talk: Talk, nick: str, kind: str, one: Element) -> None:
        if not nick and kind != "error":                         # the room itself, which has a picture as well
            talk.face = one.findtext(f"{{{VCARD_UPDATE}}}x/{{{VCARD_UPDATE}}}photo") or ""
            return self.told("talk", talk)
        about = one.find(f"{{{MUC_USER}}}x")
        codes = {s.get("code") for s in one.iter(f"{{{MUC_USER}}}status")}
        item = about.find(f"{{{MUC_USER}}}item") if about is not None else None
        if kind == "error":
            error = one.find(f"{{{CLIENT}}}error")
            what = next((c.tag.split("}")[1] for c in error), "") if error is not None else ""
            if what == "conflict" and not talk.there:            # somebody has that name in there
                return void(self.enter(talk.id, f"{talk.nick}_", keep=False))
            self.told("trouble", (what, talk))
            return
        mine = "110" in codes or nick == talk.nick
        if kind == "unavailable":
            talk.people.pop(nick, None)
            if "303" in codes and item is not None and item.get("nick"):
                talk.nick = item.get("nick") if mine else talk.nick
            elif mine:
                talk.there, talk.people = False, {}
                if codes & {"301", "307", "321"}:
                    self._event(talk, nick, "banned" if "301" in codes else "removed", nick, item.findtext(f"{{{MUC_USER}}}reason") or "" if item is not None else "")
            self.told("talk", talk)
            return
        role, tie = (item.get("role") or "", item.get("affiliation") or "") if item is not None else ("", "")
        show = one.findtext(f"{{{CLIENT}}}show") or ""
        talk.people[nick] = {"level": 100 if tie == "owner" else 80 if tie == "admin" else 50 if role == "moderator" else 0, "address": bare(item.get("jid") or "") if item is not None else "", "state": "unavailable" if show in ("away", "xa", "dnd") else "online"}
        if mine:
            talk.there, talk.nick = True, nick
            then = talk.__dict__.pop("then", None)
            if then is not None:
                then()
            elif "201" in codes:                                 # there was none, and now it is as rooms usually are
                self.ask(el("query", MUC_OWNER, None, el("x", FORM, type="submit")), to=talk.id, type="set")
        self.told("talk", talk)

    # ── what is written ──
    def _on_message(self, one: Element) -> None:
        who, inner, archive, when, sent = one.get("from") or self.me, one, "", None, False
        for tag, ns in (("result", MAM), ("received", CARBONS), ("sent", CARBONS)):
            around = one.find(f"{{{ns}}}{tag}")
            if around is None:
                continue
            forwarded = around.find(f"{{{FORWARD}}}forwarded")
            inner = forwarded.find(f"{{{CLIENT}}}message") if forwarded is not None else None
            page = self._pages.get(around.get("queryid") or "")
            # Only one's own server says what another device has sent, and only a room what was written in it.
            if inner is None or ns == CARBONS and bare(who) != self.me or ns == MAM and (page is None or bare(who) != (page[0].id if page[0] is not None and page[0].room else self.me)):
                return
            if ns == MAM:
                archive, delay = around.get("id") or "", forwarded.find(f"{{{DELAY}}}delay")
                when = stamp(delay.get("stamp")) if delay is not None else None
                page[1].append(archive)
            sent = tag == "sent"
            break
        self._message(inner, archive, when, sent)

    def _message(self, one: Element, archive: str, when: float | None, sent: bool) -> None:
        kind, who, to = one.get("type") or "normal", one.get("from") or self.me, one.get("to") or self.me
        if (events := one.find(f"{{{EVENTS}}}event")) is not None:
            return self._happened(bare(who), events)
        if kind == "error":
            return self._bounced(one)
        room = kind == "groupchat"
        mine = not room and bare(who) == self.me
        id = bare(to if mine else who)
        if id in self.blocked or id in (self.me, self.domain) and not mine:
            return
        if (invite := one.find(f"{{{DIRECT}}}x")) is not None and invite.get("jid") or one.find(f"{{{MUC_USER}}}x/{{{MUC_USER}}}invite") is not None:
            return self._invited(one, invite, id)
        known = self.talks.get(id)
        if room and known is None or known is not None and known.room and not room:       # what somebody whispers in a room is left out
            return
        talk = known or self.talk(id)
        name = rest(who) if room else self.name if mine else talk.name
        mine = mine or room and rest(who) == talk.nick
        delay = one.find(f"{{{DELAY}}}delay")
        old = when is not None or delay is not None
        when = when if when is not None else stamp(delay.get("stamp")) if delay is not None else time.time() * 1000
        if (subject := one.find(f"{{{CLIENT}}}subject")) is not None and room and one.find(f"{{{CLIENT}}}body") is None:
            changed, talk.topic = talk.topic != (subject.text or ""), subject.text or ""
            if changed and not old and name:
                self._event(talk, name, "topic", "", talk.topic)
            return self.told("talk", talk)
        for state in ("composing", "paused", "active", "inactive", "gone"):
            if one.find(f"{{{STATES}}}{state}") is not None and not old and not mine:
                talk.typing.pop(name, None) if state != "composing" else talk.typing.__setitem__(name, time.monotonic() + 30)
                self.told("typing", talk)
        if (seen := one.find(f"{{{MARKS}}}displayed")) is not None:
            if mine and not room:                                # read on another device of theirs
                talk.unread = talk.mentions = 0
            elif name:
                talk.read[name] = seen.get("id") or ""
            return self.told("talk", talk)
        sid = next((s.get("id") or "" for s in one.iterfind(f"{{{SID}}}stanza-id") if bare(s.get("by") or "") == (talk.id if room else self.me)), "") or archive
        own = one.findtext(f"{{{SID}}}origin-id") or (one.find(f"{{{SID}}}origin-id").get("id") if one.find(f"{{{SID}}}origin-id") is not None else "") or one.get("id") or ""
        if (likes := one.find(f"{{{REACT}}}reactions")) is not None:
            return self._liked(talk, likes, name if room else bare(who), name, mine)
        if (gone := one.find(f"{{{RETRACT}}}retract")) is not None:
            m = self._find(talk, gone.get("id") or "")
            if m is not None and (m["who"] == (name if room else bare(who)) or room and not rest(who)):          # only one's own, or by the room itself
                m.update(kind="deleted", text="", html="", file=None, likes=[])
                self.told("message", (talk, m, False))
            return
        body = one.findtext(f"{{{CLIENT}}}body") or ""
        secret = next((ns for ns in SECRET if any(c.tag.startswith(f"{{{ns}}}") for c in one)), "")
        if not body and not secret:
            return
        if (change := one.find(f"{{{CORRECT}}}replace")) is not None:
            m = self._find(talk, change.get("id") or "")
            if m is not None and m["who"] == (name if room else bare(who)):
                m.update(text=body, edited=True, **self._as(body, one, talk, who))
                self.told("message", (talk, m, False))
                return
        twin = next((m for m in talk.messages if sid and m["sid"] == sid or own and m["own"] == own and m["mine"] == mine and (not room or m["who"] == name)), None)
        if twin is not None:                                     # it has come back, or is heard a second time
            twin.update(sid=sid or twin["sid"], status="", time=when if old or room else twin["time"])
            twin["id"] = twin["sid"] if room and twin["sid"] else twin["id"]
            return self.told("message", (talk, twin, False))
        answers = self._answers(talk, one)
        text = self._without(one, body) if answers else body
        m = {"id": (sid if room else own) or sid or f"x{next(_ids)}", "sid": sid, "own": own, "who": name if room else bare(who), "name": name or talk.name, "time": when, "mine": mine, "status": "", "kind": "text", "text": text, "html": "", "answers": answers, "likes": [], "by": {}, "file": None, "deletes": mine, "edited": False}
        m.update(self._as(text, one, talk, who) if not secret else {"kind": "locked", "why": "omemo", "text": ""})
        self._put(talk, m, old, mine)
        if not mine and not old and not room and one.find(f"{{{RECEIPT}}}request") is not None and talk.known:
            self.out(el("message", CLIENT, None, el("received", RECEIPT, id=one.get("id")), to=who, type=kind))

    def _put(self, talk: Talk, m: dict, old: bool, mine: bool) -> None:
        talk.messages.append(m)
        if old:
            talk.messages.sort(key=lambda x: x["time"])
        del talk.messages[:-KEPT]
        talk.typing.pop(m["name"], None)
        talk.time = max(talk.time, m["time"])
        fresh = not old and not mine
        meant = fresh and (not talk.room or bool(re.search(rf"(?<!\w){re.escape(talk.nick)}(?!\w)", m["text"], re.I)))
        if fresh:
            talk.unread += 1
            talk.mentions += meant and talk.room
        self.told("message", (talk, m, meant))

    def _event(self, talk: Talk, who: str, what: str, whom: str, more: str) -> None:
        m = {"id": f"e{next(_ids)}", "sid": "", "own": "", "who": who, "name": who, "time": time.time() * 1000, "mine": False, "status": "", "kind": "event", "text": "", "html": "", "about": {"what": what, "whom": whom, "name": whom, "more": more}, "likes": [], "by": {}, "file": None, "deletes": False}
        talk.messages.append(m)
        self.told("message", (talk, m, False))

    @staticmethod
    def _find(talk: Talk, id: str) -> dict | None:
        return next((m for m in reversed(talk.messages) if id and id in (m["id"], m["sid"], m["own"])), None)

    def _as(self, text: str, one: Element, talk: Talk, who: str) -> dict:
        """What kind of thing was written: words, what somebody does, or a file."""
        if text.startswith("/me "):
            return {"kind": "emote", "text": text[4:], "file": None}
        address = one.findtext(f"{{{OOB}}}x/{{{OOB}}}url") or ""
        file = linked(address) if address and address.strip() == text.strip() else None
        if file is None:
            return {"kind": "text", "file": None}
        host = urlsplit(address).hostname or ""
        domain = bare(who).split("@")[-1] if not talk.room else ""
        ours = [d for d in (self.domain, domain, talk.id.split("@")[-1].split(".", 1)[-1] if talk.room else "") if d]
        file["away"] = not any(host == d or host.endswith(f".{d}") for d in ours) and host not in ("127.0.0.1", self.upload)       # whoever has that host would see who looks at it
        return {"kind": file.pop("kind"), "text": "", "file": file}

    def _answers(self, talk: Talk, one: Element) -> dict | None:
        reply = one.find(f"{{{REPLY}}}reply")
        if reply is None or not reply.get("id"):
            return None
        m = self._find(talk, reply.get("id"))
        return {"id": m["id"] if m else reply.get("id"), "name": m["name"] if m else rest(reply.get("to") or "") or bare(reply.get("to") or ""), "text": m["text"] if m else ""}

    @staticmethod
    def _without(one: Element, body: str) -> str:
        """What was written, without what it answers, which is said again in front of it for programs that know no answers."""
        for back in one.iterfind(f"{{{FALLBACK}}}fallback"):
            at = back.find(f"{{{FALLBACK}}}body")
            if back.get("for") == REPLY and at is not None and (at.get("start") or "0").isdigit() and (at.get("end") or "").isdigit():
                return body[:int(at.get("start") or 0)] + body[int(at.get("end")):]
        return body

    def _liked(self, talk: Talk, likes: Element, who: str, name: str, mine: bool) -> None:
        m = self._find(talk, likes.get("id") or "")
        if m is None:
            return
        m["by"][who] = (name, mine, [e.text for e in likes.iterfind(f"{{{REACT}}}reaction") if e.text and len(e.text) < 20][:20])
        found: dict[str, dict] = {}
        for person, own, signs in m["by"].values():
            for sign in signs:
                like = found.setdefault(sign, {"key": sign, "count": 0, "who": [], "mine": ""})
                like["count"] += 1
                like["who"].append(person)
                like["mine"] = "1" if own else like["mine"]
        m["likes"] = list(found.values())
        self.told("message", (talk, m, False))

    def _bounced(self, one: Element) -> None:
        for talk in self.talks.values():
            m = self._find(talk, one.get("id") or "") if talk.id == bare(one.get("from") or "") else None
            if m is not None and m["mine"]:
                m["status"] = "failed"
                self.told("message", (talk, m, False))

    def _invited(self, one: Element, invite: Element | None, id: str) -> None:
        room = bare(invite.get("jid")) if invite is not None and invite.get("jid") else id
        inviter = one.find(f"{{{MUC_USER}}}x/{{{MUC_USER}}}invite")
        by = bare(inviter.get("from") or "") if inviter is not None else id
        if by in self.blocked or room in self.talks and self.talks[room].there:
            return
        talk = self.talk(room, room=True)
        talk.asked_by = by
        self.told("talk", talk)

    def _happened(self, who: str, events: Element) -> None:
        """Somebody has another picture or another name, or one's own rooms have changed on another device."""
        for items in events.iterfind(f"{{{EVENTS}}}items"):
            node = items.get("node")
            for item in items.iterfind(f"{{{EVENTS}}}item"):
                if node == AVATAR and (info := item.find(f"{{{AVATAR}}}metadata/{{{AVATAR}}}info")) is not None:
                    if who == self.me:
                        self.face = info.get("id") or ""
                        self.told("me", None)
                    elif who in self.talks:
                        self.talks[who].face = info.get("id") or ""
                        self.told("talk", self.talks[who])
                elif node == BOOKMARKS and who == self.me:
                    self._bookmark(item)
                elif node == NICK and who in self.talks and (name := item.findtext(f"{{{NICK}}}nick")):
                    self.talks[who].name = name
                    self.told("talk", self.talks[who])

    # ── what was written before ──
    def _page(self, talk: Talk | None, *, before: str, most: int = 50) -> None:
        id = f"m{next(_ids)}"
        self._pages[id] = (talk, [])
        with_ = [el("field", FORM, None, el("value", FORM, talk.id), var="with")] if talk is not None and not talk.room else []
        form = el("x", FORM, None, el("field", FORM, None, el("value", FORM, MAM), var="FORM_TYPE", type="hidden"), *with_, type="submit")

        def over(answer: Element) -> None:
            self._pages.pop(id, None)
            fin = answer.find(f"{{{MAM}}}fin")
            if talk is not None:
                talk.full = fin is not None and fin.get("complete") == "true"
                self.told("message", (talk, None, False))
        self.ask(el("query", MAM, None, form, el("set", RSM, None, el("max", RSM, str(most)), el("before", RSM, before or None)), queryid=id), to=talk.id if talk is not None and talk.room else None, type="set", done=over, failed=lambda _w: (self._pages.pop(id, None), setattr(talk, "full", True) if talk is not None else None))

    def earlier(self, talk: Talk) -> bool:
        if talk.full or not talk.room and not self.remembers:
            return False
        first = next((m["sid"] for m in talk.messages if m["sid"]), "")
        self._page(talk, before=first)
        return True

    # ── what somebody does ──
    def say(self, talk: Talk, text: str, *, answers: str = "", edits: str = "", file: str = "") -> None:
        id = f"p{secrets.token_hex(8)}"
        kind = "groupchat" if talk.room else "chat"
        inside, body = [], text
        known = self._find(talk, answers) if answers else None
        if known is not None:
            front = "".join(f"> {line}\n" for line in (known["text"] or "…").split("\n")[:4])
            body = front + text
            inside += [el("reply", REPLY, id=known["sid"] if talk.room else known["own"], to=f"{talk.id}/{known['name']}" if talk.room else known["who"]), el("fallback", FALLBACK, None, el("body", FALLBACK, start="0", end=str(len(front))), for_=REPLY)]
        old = self._find(talk, edits) if edits else None
        if old is not None:
            inside.append(el("replace", CORRECT, id=old["own"]))
        if file:
            inside.append(el("x", OOB, None, el("url", OOB, file)))
        self.out(el("message", CLIENT, None, el("body", CLIENT, body), *inside, el("active", STATES), el("origin-id", SID, id=id), *([] if talk.room else [el("markable", MARKS)]), to=talk.id, type=kind, id=id))
        if old is not None:
            if not talk.room:
                old.update(edited=True, **{"text": text, **self._as(text, Element("x"), talk, self.me)})
                self.told("message", (talk, old, False))
            return
        m = {"id": id, "sid": "", "own": id, "who": talk.nick if talk.room else self.me, "name": talk.nick if talk.room else self.name, "time": time.time() * 1000, "mine": True, "status": "sending" if talk.room else "", "kind": "text", "text": text, "html": "", "answers": {"id": known["id"], "name": known["name"], "text": known["text"]} if known else None, "likes": [], "by": {}, "file": None, "deletes": True, "edited": False}
        m.update(self._as(text, el("message", CLIENT, None, el("x", OOB, None, el("url", OOB, file))) if file else Element("x"), talk, self.me))
        self._put(talk, m, False, True)

    def like(self, talk: Talk, m: dict, sign: str) -> None:
        me = talk.nick if talk.room else self.me
        _n, _o, had = m["by"].get(me, ("", True, []))
        now = [s for s in had if s != sign] if sign in had else [*had, sign]
        likes = el("reactions", REACT, None, *(el("reaction", REACT, s) for s in now), id=m["sid"] if talk.room else m["own"])
        self.out(el("message", CLIENT, None, likes, el("store", HINTS), to=talk.id, type="groupchat" if talk.room else "chat", id=f"l{next(_ids)}"))
        if not talk.room:
            self._liked(talk, likes, me, self.name, True)

    def remove(self, talk: Talk, m: dict) -> None:
        self.out(el("message", CLIENT, None, el("retract", RETRACT, id=m["sid"] if talk.room else m["own"]), el("store", HINTS), to=talk.id, type="groupchat" if talk.room else "chat", id=f"r{next(_ids)}"))
        if not talk.room:
            m.update(kind="deleted", text="", file=None, likes=[])
            self.told("message", (talk, m, False))

    def types(self, talk: Talk, on: bool) -> None:
        self.out(el("message", CLIENT, None, el("composing" if on else "paused", STATES), el("no-store", HINTS), to=talk.id, type="groupchat" if talk.room else "chat"))

    def seen(self, talk: Talk, *, say: bool) -> None:
        last = next((m for m in reversed(talk.messages) if not m["mine"] and m["kind"] != "event"), None)
        talk.unread = talk.mentions = 0
        if say and last is not None and not talk.room and talk.known and talk.__dict__.get("told") != last["id"]:
            talk.__dict__["told"] = last["id"]
            self.out(el("message", CLIENT, None, el("displayed", MARKS, id=last["own"]), el("store", HINTS), to=talk.id, type="chat"))
        self.told("talk", talk)

    def add(self, id: str, name: str = "") -> Talk:
        """Get to know somebody. They are asked whether both may see when the other is there."""
        talk = self.talk(id)
        if not talk.known:
            self.ask(el("query", ROSTER, None, el("item", ROSTER, jid=talk.id, name=name or None)), type="set")
        if talk.subscribed not in ("to", "both"):
            self.out(el("presence", CLIENT, None, el("nick", NICK, self.name), type="subscribe", to=talk.id))
        return talk

    def let(self, talk: Talk) -> None:
        """Yes to somebody who wants to know them."""
        talk.asks = False
        self.out(el("presence", CLIENT, type="subscribed", to=talk.id))
        self.add(talk.id, talk.name)
        self.told("talk", talk)

    def block(self, id: str, on: bool) -> None:
        self.ask(el("block" if on else "unblock", BLOCK, None, el("item", BLOCK, jid=bare(id))), type="set")
        self.blocked = self.blocked | {bare(id)} if on else self.blocked - {bare(id)}

    def place(self, name: str, size: int, type: str, done: Callable[[str, dict, str], None], failed: Callable[[str], None]) -> None:      # noqa: A002
        """Where a file can be put: ``done(put, headers, get)``."""
        def found(answer: Element) -> None:
            put, get = answer.find(f"{{{UPLOAD}}}slot/{{{UPLOAD}}}put"), answer.find(f"{{{UPLOAD}}}slot/{{{UPLOAD}}}get")
            if put is None or get is None:
                return failed("")
            done(put.get("url") or "", {h.get("name"): h.text or "" for h in put if h.get("name") in ("Authorization", "Cookie", "Expires")}, get.get("url") or "")
        self.ask(el("request", UPLOAD, filename=name, size=size, **{"content-type": type}), to=self.upload, done=found, failed=failed)

    # ── faces and names ──
    def picture(self, id: str, done: Callable[[bytes], None], failed: Callable[[], None]) -> None:
        """Somebody's picture: the new way first, and then the old one."""
        def old(_why: str = "") -> None:
            def card(answer: Element) -> None:
                data = answer.findtext(f"{{{VCARD}}}vCard/{{{VCARD}}}PHOTO/{{{VCARD}}}BINVAL") or ""
                self._picture(data, done, failed)
            self.ask(el("vCard", VCARD), to=None if id == self.me else id, done=card, failed=lambda _w: failed())

        def new(answer: Element) -> None:
            data = next((d.text or "" for d in answer.iter(f"{{{AVATAR_DATA}}}data")), "")
            self._picture(data, done, old) if data else old()
        face = self.face if id == self.me else self.talks[id].face if id in self.talks else ""
        self.ask(el("pubsub", PUBSUB, None, el("items", PUBSUB, None, el("item", PUBSUB, id=face), node=AVATAR_DATA)), to=id, done=new, failed=old) if face else old()

    @staticmethod
    def _picture(data: str, done, failed) -> None:
        try:
            raw = base64.b64decode("".join(data.split()), validate=True)
        except ValueError:
            raw = b""
        done(raw) if raw else failed()

    def _my_card(self, answer: Element) -> None:
        card = answer.find(f"{{{VCARD}}}vCard")
        if card is not None:
            self.name = card.findtext(f"{{{VCARD}}}NICKNAME") or card.findtext(f"{{{VCARD}}}FN") or self.name
            if photo := card.findtext(f"{{{VCARD}}}PHOTO/{{{VCARD}}}BINVAL"):
                try:
                    self.face = self.face or hashlib.sha1(base64.b64decode("".join(photo.split()))).hexdigest()
                except ValueError:
                    pass
        self.told("me", None)

    def call_me(self, name: str) -> None:
        def put(answer: Element | None) -> None:
            card = answer.find(f"{{{VCARD}}}vCard") if answer is not None else None
            card = card if card is not None else el("vCard", VCARD)
            for tag in ("NICKNAME", "FN"):
                one = card.find(f"{{{VCARD}}}{tag}")
                if one is None:
                    card.append(el(tag, VCARD, name))
                else:
                    one.text = name
            self.ask(card, type="set")
        self.name = name
        self.ask(el("vCard", VCARD), done=put, failed=lambda _w: put(None))
        self.ask(el("pubsub", PUBSUB, None, el("publish", PUBSUB, None, el("item", PUBSUB, None, el("nick", NICK, name), id="current"), node=NICK)), type="set")
        self.told("me", None)


def _options(*, access: str) -> Element:
    fields = {"FORM_TYPE": f"{PUBSUB}#publish-options", "pubsub#persist_items": "true", "pubsub#max_items": "max", "pubsub#send_last_published_item": "never", "pubsub#access_model": access}
    return el("publish-options", PUBSUB, None, el("x", FORM, None, *(el("field", FORM, None, el("value", FORM, v), var=k) for k, v in fields.items()), type="submit"))


def void(_value) -> None:
    return None


__all__ = ["Client", "KEPT", "Talk", "bare", "linked", "rest"]
