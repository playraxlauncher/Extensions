"""A Matrix account, as Chats has it: what the page out of sight says, and what is asked of it."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
from urllib.parse import quote

import shiboken6
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QWidget

from playrax.api import require, tr

from .engine import Engine, Wrong as Failed, browser
from .parts import PARTS, Parts

chats = require("chats")

#: What Playrax is called where somebody looks at the devices of their account.
DEVICE = "Playrax"
#: What of Chats is what of the page's.
DOES = {
    "earlier": "room.earlier", "later": "room.later", "write": "room.write", "like": "room.like", "remove": "room.remove", "again": "room.again", "drop": "room.drop", "vote": "room.vote", "poll": "room.ask", "close_poll": "room.close_poll",
    "pin": "room.pin", "pins": "room.pins", "threads": "room.threads", "typing": "room.typing", "seen": "room.seen", "search": "room.search", "source": "room.source", "forward": "room.forward",
    "chat": "people.chat", "make": "people.make", "join": "people.join", "leave": "people.leave", "ignore": "people.ignore", "tag": "people.tag", "mark": "people.mark", "loud": "people.loud", "members": "people.members", "may": "people.may", "details": "people.details",
    "invite": "people.invite", "remove_person": "people.remove", "ban": "people.ban", "level": "people.level", "people": "people.people", "directory": "people.directory", "inside": "people.inside", "profile": "people.profile",
    "trust": "trust.about", "accept_change": "trust.accept_change", "compare": "trust.compare", "leave_call": "call.leave", "set_call": "call.set", "decline_call": "call.decline",
}


class Matrix(chats.Account):
    id, name, letter, colour = "matrix", "Matrix", "M", "#0b9e74"
    can = frozenset({*DOES, "html", "reply", "edit", "thread", "attach", "voice", "link", "encrypt", "space", "open", "everybody", "change", "myself", "call", "video", "deaf"})
    example = "@name:matrix.org"

    def __init__(self, api):
        super().__init__(api)
        self.about = tr("matrix_about")
        self.parts = Parts(api.storage.path("parts", "x").parent)
        self.engine = Engine(api.data_dir, api.storage.cache_dir, self.parts, self)
        self.engine.said.connect(self._said)
        self.engine.gone.connect(self._gone)
        self.faces = api.storage.cache_dir / "faces"
        self.faces.mkdir(parents=True, exist_ok=True)
        self.trust: dict = {}                            # how it stands with this device: how, recovery, backup, device, key
        self.compare: dict = {"how": ""}                 # comparing signs with another device or somebody else
        self.backing = 0                                 # keys that are still to be put on the server
        self.why = ""                                    # why nobody is signed in any more
        self.share = 0.0                                 # how much of what it needs is there
        self.deaf = False
        self.hands: dict = {"sharing": False, "some": set()}     # whether a screen is shown to the others, and which buttons the call has
        self.calls = False                               # whether the server has what calls need
        self.manage = ""                                 # the server's own page about the account
        self._there: dict[str, str] = {}                 # the files that are there
        self._way: set[str] = set()                      # and those on their way
        self._none: set[str] = set()                     # and what there is not
        self._falls = 0
        self._tidy = QTimer(self)
        self._tidy.setInterval(60_000)
        self._tidy.timeout.connect(lambda: api.jobs.run_async(self.engine.tidy))
        api.config.on_change(self._chosen)
        api.events.on("cache_cleared", self._emptied)

    def _emptied(self) -> None:
        """Somebody has emptied the cache: every face is fetched again."""
        for name in [n for n in (*self._there, *self._none) if n.startswith("f")]:
            self._there.pop(name, None)
            self._none.discard(name)
        self.came.emit()

    # ── beginning and ending ──
    def start(self) -> None:
        session = self.engine.session
        if not browser():
            return self.is_("none")
        if session is None:
            return
        self.is_("starting")
        self.have(lambda: self._begin(session), lambda _w: self.is_("broken"))

    @property
    def entering(self) -> bool:
        return self.how in ("getting", "starting") and self.engine.session is None

    def have(self, then, failed) -> None:
        """What Matrix is made of, fetched if it is not there yet."""
        if self.parts.there:
            return then()
        before, whole = self.how, sum(p.size for p in PARTS)
        self.is_("getting")
        done = {"size": 0}

        def told(_text, now=0, total=0) -> None:         # on a worker
            done["now"] = sum(p.size for p in PARTS if p not in self.parts.missing) + (now if total else 0)

        def look() -> None:
            self.share = min(1.0, done.get("now", 0) / whole)
            self.changed.emit()
        clock = QTimer(self)
        clock.timeout.connect(look)
        clock.start(300)

        def over(run, *with_) -> None:
            clock.deleteLater()
            if shiboken6.isValid(self):
                self.is_(before)
                run(*with_)
        self.api.jobs.run_async(self.parts.fetch, self.api.net.download, told, on_done=lambda _r: over(then), on_error=lambda exc: (self.api.log.warning("what Matrix is made of could not be fetched: %s", exc), over(failed, chats.Wrong("fetch"))))

    def _begin(self, session: dict) -> None:
        self.is_("starting")
        self.engine.ask("start", {"session": session, "strict": bool(self.api.config.get("strict"))}, failed=lambda wrong: (self.api.log.warning("Matrix did not begin: %s", wrong.kind or wrong.words), self.is_("broken")))
        self._tidy.start()

    def refresh(self) -> None:
        """Have all of it told again; and where nobody answers, begin anew."""
        if self.engine.ready and self.on:
            self.engine.ask("refresh", failed=lambda _w: self.again())
        elif self.engine.session is not None:
            self.again()

    def _missing(self) -> None:
        """Signed in, in touch with the server, and not a single chat: that is asked about once, for almost nobody has none."""
        if self.how == "on" and not self.chats and self.engine.ready:
            self.api.log.info("Matrix has said nothing of any chats, so it is asked again")
            self.engine.ask("refresh", failed=lambda _w: None)

    def again(self) -> None:
        """Try once more, from the beginning."""
        self.engine.shut()
        self.how = ""
        self.start()

    def _gone(self) -> None:
        """Its page has fallen over. It is opened again, unless it goes on doing that."""
        self.views.clear()
        self.call = chats.Call()
        self.called.emit()
        self._falls += 1
        self.is_("broken")
        if self._falls <= 3:
            QTimer.singleShot(2000 * self._falls, self, self.again)

    def close(self) -> None:
        self._tidy.stop()
        self.engine.close()

    def _chosen(self, values: dict, changed: set) -> None:
        if "strict" in changed and self.on:
            self.engine.ask("trust.strict", {"on": bool(values.get("strict"))})
        if "shun" in changed and self.on:
            self.engine.ask("trust.shun", {"on": bool(values.get("shun"))})

    def sign_out(self, done=None) -> None:
        self.engine.ask("out", done=lambda _v: done() if done is not None else None, failed=lambda _w: self._out(""))

    def _out(self, why: str) -> None:
        self.forget()
        self.trust, self.compare, self.why, self.calls, self.manage = {}, {"how": ""}, why, False, ""
        self._there.clear()
        self._way.clear()
        self._none.clear()
        self._tidy.stop()
        self.is_("none")
        self.changed.emit()
        self.called.emit()
        QTimer.singleShot(0, self, self.engine.shut)

    # ── what the page says ──
    def _said(self, said: dict) -> None:
        what = said.get("what")
        if what == "how":
            if said["how"] == "none":
                return self._out(said.get("why") or "")
            self._falls = 0 if said["how"] == "on" else self._falls
            if said["how"] == "on" and self.how != "on":
                self._none.clear()                       # what could not be had while the server was away
                if self.api.config.get("shun"):
                    self.engine.ask("trust.shun", {"on": True})
                QTimer.singleShot(5000, self, self._missing)
            self.is_(said["how"])
        elif what == "rooms":
            if said.get("whole"):
                self.chats = {}
            for one in said["changed"]:
                self.chats[one["id"]] = chats.of(chats.Chat, {**one, "with_": one.get("with") or ""}, account=self)
            for id in said["gone"]:
                self.chats.pop(id, None)
            self.changed.emit()
        elif what == "view":
            self.take(said["view"], said)
        elif what == "me":
            me = said["me"]
            self.me, self.calls, self.manage = chats.Person(me["id"], me["name"], me["picture"], "online"), bool(me.get("calls")), me.get("manage") or ""
            self.changed.emit()
        elif what == "trust":
            self.trust = said["trust"]
            self.changed.emit()
        elif what == "compare":
            self.compare = {k: v for k, v in said.items() if k != "what"}
            self.changed.emit()
        elif what == "backing":
            self.backing = said["left"]
            self.changed.emit()
        elif what == "keys":
            self.api.ui.status("" if said.get("over") else tr("matrix_keys", n=said["done"], of=said["of"]))
        elif what == "news":
            self.news.emit(said)
        elif what == "ring":
            self.rang.emit(chats.of(chats.Ring, said, account=self))
        elif what == "quiet":
            self.hushed.emit(str(said.get("room") or ""))
        elif what == "full":
            self.engine.full.emit(bool(said.get("on")))
        elif what == "call":
            before, self.call = self.call, chats.of(chats.Call, said["call"])
            if not self.call.room:
                self.speaking, self.deaf, self.hands = set(), False, {"sharing": False, "some": set()}
                if before.room and self.engine.page is not None:
                    self.engine.page.setAudioMuted(False)
            self.called.emit()
        elif what == "hands":
            self.hands = {"sharing": bool(said.get("sharing")), "some": set(said.get("some") or [])}
            self.called.emit()
        elif what == "speaking":
            loud, others = set(said.get("who") or []), [p for p in self.call.people if p["id"] != self.me.id]
            self.speaking = {p["name"] for p in others if loud & set(p.get("heard") or []) or len(others) == 1 and loud - {""}}
            if "" in loud and self.call.mic:                 # themselves
                self.speaking.add(self.me.name)
            self.called.emit()

    # ── what is asked of it ──
    def ask(self, what: str, about: dict | None = None, done=None, failed=None) -> None:
        no = failed or (lambda wrong: self.trouble.emit(chats.explain(wrong)))
        self.engine.ask(what, about, done=done, failed=lambda wrong: no(chats.Wrong(wrong.kind, wrong.words) if isinstance(wrong, Failed) else wrong))

    def do(self, what: str, about: dict | None = None, done=None, failed=None) -> None:
        if what in DOES:
            self.ask(DOES[what], about, done, failed)
        else:
            super().do(what, about, done, failed)

    def read(self, view, at: str = "") -> None:
        self.ask("room.open", {"view": view.name, "room": view.chat.id, "thread": view.thread, "at": at}, None, lambda wrong: (self.take(view.name, {}), self.trouble.emit(chats.explain(wrong))))

    def shut(self, view) -> None:
        super().shut(view)
        if self.engine.ready:
            self.engine.ask("room.shut", {"view": view.name})

    def do_attach(self, about: dict, done, failed) -> None:
        path = Path(about["path"])
        if not path.is_file():
            return failed(chats.Wrong("nowhere"))
        self.ask("room.attach", {**{k: v for k, v in about.items() if k != "path"}, "address": self.engine.server.offer(path)}, done, failed)

    def _picture(self, about: dict) -> dict:
        """A new face is a file here, and has to be fetched from there."""
        if not about.get("picture"):
            return about
        return {**about, "picture": {"address": self.engine.server.offer(Path(about["picture"]["path"])), "type": about["picture"]["type"]}}

    def do_change(self, about: dict, done, failed) -> None:
        self.ask("people.change", self._picture(about), done, failed)

    def do_myself(self, about: dict, done, failed) -> None:
        self.ask("people.myself", self._picture(about), done, failed)

    # ── a call ──
    def do_join_call(self, about: dict, done, failed) -> None:
        from playrax.api import theme
        now = theme.current()
        self.call = chats.Call(room=about["room"], name=self.chats[about["room"]].name if about["room"] in self.chats else "", video=bool(about.get("video")), hidden=about["room"] in self.chats and self.chats[about["room"]].hidden)
        self.called.emit()

        def no(wrong) -> None:
            self.call = chats.Call()
            self.called.emit()
            failed(wrong)
        self.ask("call.join", {"room": about["room"], "video": bool(about.get("video")), "look": "dark" if now.dark else "light", "lang": self.api.i18n.language, "fonts": [theme.font(10).family()]}, done, no)

    def do_deaf(self, about: dict, done, _failed) -> None:
        """Hear nothing of the call. The others are to know, so the microphone goes off with it."""
        self.deaf = bool(about.get("on"))
        if self.engine.page is not None:
            self.engine.page.setAudioMuted(self.deaf)
        if self.deaf and self.call.mic:
            self.ask("call.set", {"mic": False})
        self.called.emit()
        done(None)

    def call_view(self, parent):
        from .calling import CallView
        return CallView(self, parent)

    # ── files ──
    def _fetch(self, name: str, file: Path, what: str, about: dict) -> str:
        """The file, once it is there. It is asked for once."""
        if name in self._there:
            return self._there[name]
        if name in self._none or name in self._way or not self.engine.ready:
            return ""
        self._way.add(name)

        def came(_v) -> None:
            self._way.discard(name)
            put = self.engine.room / name
            if file.parent != put.parent:                # it is nobody's secret, and may be kept
                try:
                    file.parent.mkdir(parents=True, exist_ok=True)       # the cache may have been emptied in the meantime
                    file.write_bytes(put.read_bytes())
                    put.unlink()
                except OSError:
                    self._none.add(name)
                    return
            self._there[name] = str(file)
            self.came.emit()

        def no(wrong) -> None:
            self._way.discard(name)
            self._none.add(name)
            if getattr(wrong, "kind", "") == "unreachable":        # there may be a way again later
                QTimer.singleShot(30_000, self, lambda: self._none.discard(name))
            self.came.emit()
        self.engine.ask(what, {**about, "name": name}, done=came, failed=no)
        return ""

    def picture(self, address: str) -> str:
        if not address.startswith("mxc://"):
            return ""
        name = "f" + hashlib.sha1(address.encode()).hexdigest()
        if name not in self._there and (self.faces / name).is_file():
            self._there[name] = str(self.faces / name)
        return self._fetch(name, self.faces / name, "picture", {"mxc": address, "side": 160})

    @staticmethod
    def _name(message, thumb: bool) -> str:
        """What a file is called in memory. Its ending is kept, for whatever opens it."""
        ending = Path((message.file or {}).get("name") or "").suffix.lower()
        return ("t" if thumb else "m") + hashlib.sha1(message.id.encode()).hexdigest() + ("" if thumb or not ending[1:].isalnum() or len(ending) > 8 else ending)

    def file(self, chat, message, *, thumb: bool = False, wanted: bool = True) -> str:
        name = self._name(message, thumb)
        found = self._there.get(name)
        if found and not Path(found).is_file():          # put away in the meantime
            self._there.pop(name)
            found = None
        return found or (self._fetch(name, self.engine.room / name, "file", {"room": chat.id, "id": message.id, "thumb": thumb}) if wanted else "")

    def missed(self, message) -> bool:
        return self._name(message, False) in self._none

    # ── addresses ──
    @staticmethod
    def link(who: str, message: str = "") -> str:
        return f"https://matrix.to/#/{quote(who, safe='@:!#$._=-')}{'/' + quote(message, safe='$') if message else ''}"

    @staticmethod
    def target(address: str) -> str:
        """Whom or what one of those leads to."""
        from urllib.parse import unquote
        if address.startswith("https://matrix.to/#/"):
            return unquote(address[20:].split("?")[0].split("/")[0])
        kinds = {"matrix:u/": "@", "matrix:r/": "#", "matrix:roomid/": "!"}
        return next((sign + unquote(address[len(front):].split("?")[0].split("/")[0]) for front, sign in kinds.items() if address.startswith(front)), "")

    # ── what somebody is needed for ──
    def asks(self) -> list:
        from .security import asks
        return asks(self)

    def console_rows(self) -> list:
        from .security import console_rows
        return console_rows(self)

    def front(self, parent):
        from .signin import SignIn
        return SignIn(self, parent)

    def front_rows(self) -> list:
        from .signin import rows
        return rows(self)

    def settings(self, parent) -> QWidget:
        from .security import Settings
        return Settings(self, parent)

    @property
    def device(self) -> str:
        return f"{DEVICE} ({time.strftime('%Y-%m-%d')})"


__all__ = ["DEVICE", "DOES", "Matrix"]
