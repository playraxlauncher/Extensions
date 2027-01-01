"""All the accounts there are, seen as one: every chat, what is new, who calls, and the call somebody is in."""

from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer, Signal

from .model import Account, Ask, Chat, Ring
from .pictures import Pictures


class Hub(QObject):
    changed = Signal()                            # the chats, or how an account stands
    viewed = Signal(object)
    came = Signal()                               # a picture or a file is there
    news = Signal(object, object)                 # an account, and what is new there
    rings = Signal()                              # somebody calls, or does not any more
    called = Signal()
    said = Signal(str)                            # something to tell whoever is looking
    accounts_changed = Signal()

    def __init__(self, api, parent=None):
        super().__init__(parent)
        self.api = api
        self.accounts: list[Account] = []
        self._doors: dict = {}                           # what was said of those that one signs in to
        self.pictures = Pictures(api, self)
        self.pictures.came.connect(self.came)
        self.ringing: list[Ring] = []
        self._soon = QTimer(self)                 # an account says something of every chat it has when it begins
        self._soon.setSingleShot(True)
        self._soon.setInterval(50)
        self._soon.timeout.connect(self.changed)
        self._over = QTimer(self)
        self._over.setInterval(1000)
        self._over.timeout.connect(self._rung_out)

    # ── the accounts ──
    def add(self, account: Account) -> None:
        self.accounts.append(account)
        account.changed.connect(self._soon.start)
        account.viewed.connect(self.viewed)
        account.came.connect(self.came)
        account.news.connect(lambda what: self.news.emit(account, what))
        account.rang.connect(self._rang)
        account.hushed.connect(self.quiet)
        account.changed.connect(self._rung_out)
        account.called.connect(self._called)
        account.trouble.connect(self.said)
        if hasattr(self.api.ui, "sign_in"):                      # the first start of Playrax goes through these
            self._doors[account.id] = self.api.ui.sign_in(f"chats.{account.id}", account.name, lambda: (account.me.name or account.me.id or account.name) if account.on else "",
                                                          lambda: self._enter(account), icon=self.api.ui.mark(account.letter, account.colour), text=account.about)
        self.accounts_changed.emit()
        self._soon.start()
        account.start()

    def _enter(self, account: Account) -> None:
        from .enter import Enter
        Enter(account, self.api.window).exec()

    def remove(self, account: Account) -> None:
        if account in self.accounts:
            self.accounts.remove(account)
            door = self._doors.pop(account.id, None)
            if door is not None and hasattr(self.api.ui, "sign_in_over"):
                self.api.ui.sign_in_over(door)
            self.ringing = [r for r in self.ringing if r.account is not account]
            account.close()
            self.accounts_changed.emit()
            self._soon.start()

    def close(self) -> None:
        for account in list(self.accounts):
            self.remove(account)

    def account(self, id: str) -> Account | None:
        return next((a for a in self.accounts if a.id == id), None)

    @property
    def on(self) -> list[Account]:
        return [a for a in self.accounts if a.on]

    def refresh(self) -> None:
        """Ask every service for all of its chats again, because something seems to be missing."""
        for account in self.accounts:
            if account.how != "none":
                account.refresh()

    # ── the chats ──
    def chat(self, key: str) -> Chat | None:
        id, _, room = key.partition(":")
        account = self.account(id)
        return account.chats.get(room) if account is not None else None

    def chats(self) -> list[Chat]:
        return [c for a in self.accounts if a.on for c in a.chats.values() if c.kind != "space"]

    @property
    def services(self) -> list[Account]:
        """Those somebody has an account at, whether it stands just now or not. With more than one the page keeps them apart."""
        return [a for a in self.accounts if a.how != "none"]

    def spaces(self, account: Account | None = None) -> list[Chat]:
        return sorted((c for a in self.accounts if a.on and account in (None, a) for c in a.chats.values() if c.kind == "space" and c.there == "join"), key=lambda c: c.name.casefold())

    def new_at(self, account: Account) -> int:
        """How many of an account's chats have something new that somebody would want to know."""
        return sum((c.kind == "person" and c.new or c.mentions > 0 or c.there == "invite") and c.loud != "none" for c in account.chats.values() if c.kind != "space")

    def sorted(self, *, account: Account | None = None, space: Chat | None = None, only: str = "", words: str = "", apart: bool = False) -> list[tuple[str, list[Chat]]]:
        """The chats in their parts, what was written in last at the top: ``[(name of the part, chats)]``.

        With ``apart`` each service has a part of its own, ``service:<id>``, and favourites come first in it.
        """
        some, inside = self.chats(), self._inside(space) if space is not None else None
        wanted = words.casefold().split()
        parts: dict[str, list[Chat]] = {"invites": [], "first": [], "people": [], "rooms": [], "low": []}
        for c in some:
            if account is not None and c.account is not account:
                continue
            if inside is not None and (c.account is not space.account or c.id not in inside):
                continue
            if only == "new" and not c.new or only == "people" and c.kind != "person" or only == "rooms" and c.kind == "person":
                continue
            if wanted and not all(w in f"{c.name} {c.alias} {c.with_}".casefold() for w in wanted):
                continue
            name = "invites" if c.there != "join" else "low" if c.low else f"service:{c.account.id}" if apart else "first" if c.first else "people" if c.kind == "person" else "rooms"
            parts.setdefault(name, []).append(c)
        for some in parts.values():
            some.sort(key=lambda c: (-bool(c.calling), -(apart and c.first), -c.time))
        order = ["invites", "first", "people", "rooms", *(f"service:{a.id}" for a in self.accounts), "low"]
        return [(name, parts[name]) for name in order if parts.get(name)]

    def _inside(self, space: Chat, seen: frozenset = frozenset()) -> set[str]:
        out = set()
        for id in space.inside:
            one = space.account.chats.get(id)
            if one is not None and one.kind == "space" and id not in seen:
                out |= self._inside(one, seen | {space.id})
            out.add(id)
        return out

    @property
    def unread(self) -> int:
        """How many somebody would want to know about: every message to them alone, and what names them elsewhere."""
        return sum((c.unread or 1) if c.kind == "person" and c.new and c.loud != "none" else c.mentions for c in self.chats() if c.there == "join") + sum(c.there == "invite" for c in self.chats())

    def asks(self) -> list[Ask]:
        return [ask for a in self.accounts for ask in a.asks()]

    # ── calls ──
    @property
    def in_call(self) -> Account | None:
        return next((a for a in self.accounts if a.call.room), None)

    def people_in_call(self) -> list[dict]:
        account = self.in_call
        if account is None:
            return []
        return [{**p, "file": account.picture(p.get("picture") or ""), "speaking": p.get("name") in account.speaking} for p in account.call.people]

    def join(self, chat: Chat, *, video: bool = False) -> None:
        """Go into the call of a chat, or begin one. There is one at a time."""
        self.quiet(chat.id)
        now = self.in_call
        go = lambda *_: chat.account.do("join_call", {"room": chat.id, "video": video})  # noqa: E731
        if now is not None and now is not chat.account:
            now.do("leave_call", {}, go, go)
        else:
            go()

    def leave(self) -> None:
        account = self.in_call
        if account is not None:
            account.do("leave_call", {})

    def set(self, **what) -> None:
        account = self.in_call
        if account is not None:
            account.do("set_call", what)

    def mute(self) -> None:
        account = self.in_call
        if account is not None:
            self.set(mic=not account.call.mic)

    def _called(self) -> None:
        account = self.in_call
        if account is not None:
            self.quiet(account.call.room)
        self.called.emit()

    def _rang(self, ring: Ring) -> None:
        ring.came, ring.was_on = time.time() * 1000, False
        self.ringing = [r for r in self.ringing if r.room != ring.room] + [ring]
        self._over.start()
        self.rings.emit()

    def _rung_out(self) -> None:
        now = time.time() * 1000
        left = [r for r in self.ringing if self._still(r, now)]
        if not left:
            self._over.stop()
        if len(left) != len(self.ringing):
            self.ringing = left
            self.rings.emit()

    @staticmethod
    def _still(ring: Ring, now: float) -> bool:
        """Whether somebody still waits to be answered."""
        chat = ring.account.chats.get(ring.room)
        if chat is None or ring.until <= now:
            return False
        if ring.account.me.id in (chat.calling or []):
            return False                             # answered, on this device or another of theirs
        if chat.calling:
            ring.was_on = True
            return True
        # Nobody is in it. Once somebody has been, the call was given up; before that the news of them may still be on its way.
        return not ring.was_on and now - ring.came < 6000

    def quiet(self, room: str) -> None:
        """Nobody has to answer that any more."""
        left = [r for r in self.ringing if r.room != room]
        if len(left) != len(self.ringing):
            self.ringing = left
            self.rings.emit()

    def answer(self, ring: Ring, *, video: bool | None = None) -> None:
        chat = ring.account.chats.get(ring.room)
        if chat is not None:
            self.join(chat, video=ring.video if video is None else video)

    def decline(self, ring: Ring) -> None:
        self.quiet(ring.room)
        ring.account.do("decline_call", {"room": ring.room, "id": ring.id}, None, lambda _w: None)


__all__ = ["Hub"]
