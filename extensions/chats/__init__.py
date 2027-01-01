"""Chats in Playrax: every service somebody has an account with, on one page, in console mode and over a game.

The services are extensions of their own – Matrix, XMPP, IRC – and are added
from in here. What one has to write is in :mod:`.model`.
"""

from __future__ import annotations

from dataclasses import dataclass


from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import Extension, tr
from playrax.api.ui import Card, ScrollArea, button, discard, label

from .console import Pages
from .door import Door
from .hub import Hub
from .model import Account, Ask, Call, Chat, Message, Person, Ring, View, Wrong, explain, of
from .option import Option
from .pictures import Pictures, colour_of, face, letters
from .round import Round, line_of
from .voice import Bell, Voice, silent
from .words import SIGNS, formatted, line


@dataclass(frozen=True)
class Service:
    ext_id: str
    name: str
    letter: str
    colour: str

    @property
    def about(self) -> str:
        return tr(f"chats_about_{self.ext_id}")


SERVICES = (Service("matrix", "Matrix", "M", "#0b9e74"), Service("xmpp", "XMPP", "X", "#d9752b"), Service("irc", "IRC", "#", "#5b78c7"))

_here: "Chats | None" = None


def hub() -> Hub:
    if _here is None:
        raise RuntimeError("Chats is not running")
    return _here.hub


def add(account: Account) -> None:
    """Have an account on the page. It is taken off with :func:`remove`, which an extension calls when it goes."""
    _here.add(account)


def remove(account: Account) -> None:
    if _here is not None:
        _here.hub.remove(account)


def find(account: Account, place: str = "", parent=None) -> None:
    """Show the rooms there are to join, at one of an account's places. ``parent`` is the window it opens over."""
    if _here is not None:
        _here.find(account, place, parent)


class Chats(Extension):
    def activate(self) -> None:
        global _here
        _here = self
        api = self.api
        at = ("top-left", "left", "bottom-left", "top-right", "right", "bottom-right")
        api.config.declare([
            {"key": "look", "type": "choice", "default": "", "title": tr("chats_set_look"), "hint": tr("chats_set_look_hint"), "options": [[w, tr(f"chats_set_look_{w}")] for w in ("", "bubbles", "lines", "compact")]},
            {"key": "group", "type": "choice", "default": "", "title": tr("chats_set_group"), "hint": tr("chats_set_group_hint"), "options": [[w, tr(f"chats_set_group_{w}")] for w in ("", "kind")]},
            {"key": "notices", "type": "choice", "default": "words", "title": tr("chats_set_notices"), "hint": tr("chats_set_notices_hint"), "options": [[w, tr(f"chats_set_notices_{w}")] for w in ("words", "names", "none")]},
            {"key": "over", "type": "choice", "default": "names", "title": tr("chats_set_over"), "hint": tr("chats_set_over_hint"), "options": [[w, tr(f"chats_set_notices_{w}")] for w in ("words", "names", "none")]},
            {"key": "bell", "type": "bool", "default": True, "title": tr("chats_set_bell")},
            {"key": "receipts", "type": "bool", "default": True, "title": tr("chats_set_receipts"), "hint": tr("chats_set_receipts_hint")},
            {"key": "typing", "type": "bool", "default": True, "title": tr("chats_set_typing")},
            {"key": "in_call", "type": "bool", "default": True, "title": tr("chats_set_call"), "hint": tr("chats_set_call_hint")},
            {"key": "speaking", "type": "bool", "default": False, "title": tr("chats_set_speaking")},
            {"key": "at", "type": "choice", "default": "top-left", "title": tr("chats_set_at"), "options": [[a, tr(f"chats_at_{a.replace('-', '_')}")] for a in at]},
        ])
        self.hub, self.voice, self.bell = Hub(api), Voice(), Bell(self.asset("ring.wav"))
        self.pages = Pages(self)
        self._game, self._menu, self._told, self._called = False, False, (), False
        self._noted: dict[str, bool] = {}                # the rooms there is a notice of, and whether they have been new since
        self._soon = QTimer()
        self._soon.setSingleShot(True)
        self._soon.setInterval(120)
        self._soon.timeout.connect(self._changed)
        self._hears: tuple = ()
        for signal in (self.hub.changed, self.hub.viewed, self.hub.came, self.hub.called, self.hub.rings):
            signal.connect(lambda *_: self._soon.start())
        self.hub.news.connect(self._news)
        self.hub.rings.connect(self._ringing)
        self.hub.said.connect(self.say)
        self.voice.failed.connect(lambda: self.say(tr("chats_no_sound")))

        self.sign = api.ui.glyph("assets/chats.svg")
        api.ui.sidebar_item(tr("chats_title"), self._page, icon=self.sign, id="chats", order=-10, badge=lambda: str(self.hub.unread or ""), web=True)
        api.ui.console_page(tr("chats_title"), self.pages.page, icon=self.sign, id="chats", order=-10)
        api.ui.console_page(tr("chats_call_page"), self._call_page, icon="video", id="call", order=-9)
        api.ui.home_card(self.pages.card, id="chats", order=-10)
        if hasattr(api.ui, "quick_switch"):              # under Overlays in the menus over a game, from Playrax 2.57
            api.ui.quick_switch(tr("chats_quick_call"), lambda: bool(self.config.get("in_call")), lambda on: self.config.set("in_call", on),
                                id="call", icon="phone", hint=tr("chats_quick_call_hint"), order=-8)
            api.ui.quick_switch(tr("chats_quick_messages"), lambda: self.config.get("over") != "none", lambda on: self.config.set("over", "names" if on else "none"),
                                id="messages", icon="chat", hint=tr("chats_quick_messages_hint"), order=-7)
        api.ui.settings_page(tr("chats_title"), lambda parent: Accounts(self, parent), icon=self.sign, id="accounts")
        self.layer = api.ui.screen_layer("overlay.py:InCall")
        hold = getattr(api.process, "hold_restart", None)     # not in the middle of a call, or while one rings
        if hold is not None:
            hold(lambda: self.hub.in_call is not None or bool(self.hub.ringing))
        api.ui.game_key("mute", tr("chats_key_mute"), self.hub.mute, when=lambda: self.hub.in_call is not None)
        api.ui.game_key("answer", tr("chats_key_answer"), lambda: self.hub.answer(self.hub.ringing[0]) if self.hub.ringing else None, when=lambda: bool(self.hub.ringing))
        api.events.on("game_started", lambda *_: self._in_game(True))
        api.events.on("game_stopped", lambda *_: self._in_game(bool(api.process.running())))
        api.events.on("home_menu", self._menu_is)
        api.config.on_change(lambda *_: self._changed())

    def deactivate(self) -> None:
        global _here
        self._soon.stop()
        self.pages.close()
        self.hub.close()
        self.voice.stop()
        self.bell.ring(False)
        self.layer.close()
        _here = None

    # ── accounts ──
    def add(self, account: Account) -> None:
        account.api.ui.settings_page(account.name, account.settings, icon=self.api.ui.mark(account.letter, account.colour), id=account.id)
        self.hub.add(account)

    def offers(self) -> list[Service]:
        return [s for s in SERVICES if not self.api.extensions.loaded(s.ext_id)]

    def fetch(self, service: Service) -> None:
        self.api.extensions.fetch(service.ext_id)
        self.hub.accounts_changed.emit()

    def open_settings(self, id: str) -> None:
        account = self.hub.account(id)
        self.api.ui.open_settings(f"ext:{account.api.id}:{account.id}" if account is not None else f"ext:{self.id}:accounts")

    def front(self, parent) -> QWidget:
        """What is on the page until somebody is signed in: the way in, or the choice of a service."""
        waiting = [a for a in self.hub.accounts if a.how == "none"]
        if len(self.hub.accounts) == 1 and waiting:
            made = waiting[0].front(parent)
            if made is not None:
                return made
        return Accounts(self, parent, welcome=True)

    # ── the pages ──
    def _page(self, parent):
        from .page import ChatsPage
        return ChatsPage(self, parent)

    def call_view(self, account: Account, parent=None):
        return account.call_view(parent)

    def _call_page(self, _game=None):
        """The call itself in console mode, or how to get into one."""
        account = self.hub.in_call
        made = account.call_view(None) if account is not None else None
        if made is not None:
            return made
        from playrax.api.types import ConsolePage, ConsoleRow
        return ConsolePage(tr("chats_call_page"), rows=[ConsoleRow(tr("chats_no_call"), hint=tr("chats_no_call_text"), dim=True, icon="phone")])

    def hear(self, chat: Chat, message: Message) -> None:
        """A message somebody has spoken. It may have to be fetched first."""
        account = chat.account
        file = account.file(chat, message)
        if file:
            return self.voice.toggle(message.id, file)

        def came() -> None:
            now = account.file(chat, message, wanted=False)
            if now or account.missed(message):
                account.came.disconnect(came)
                if now:
                    self.voice.toggle(message.id, now)
        account.came.connect(came)

    def say(self, words: str) -> None:
        self.api.ui.toast(words)

    def _away(self) -> bool:
        """A game runs, and they are not looking at it. Playrax before 2.51 does not say."""
        return getattr(self.api.process, "away", lambda: False)()

    # ── what is going on ──
    def _in_game(self, on: bool) -> None:
        self._game = on
        self._changed()

    def _menu_is(self, there) -> None:
        self._menu = bool(there)
        self._over()

    def read(self, room: str) -> None:
        """Somebody has it before them, so nobody has to be told of it any more."""
        if self._noted.pop(room, None) is not None:
            self.api.ui.withdraw(f"chat.{room}")

    def _read_elsewhere(self) -> None:
        """What was new and is not any more was read on another device, or in another way."""
        for room, was_new in list(self._noted.items()):
            chat = next((c for a in self.hub.accounts for c in [a.chats.get(room)] if c is not None), None)
            if chat is not None and chat.new:
                self._noted[room] = True
            elif chat is None or was_new:
                self.read(room)

    def _changed(self) -> None:
        self._read_elsewhere()
        self.api.ui.home_changed()
        hears = (self.hub.in_call is not None, bool(self.hub.ringing))
        if hears != self._hears:
            self._hears = hears
            self.api.ui.game_keys_changed()
        self.api.ui.badges_changed()
        self._over()

    def _over(self) -> None:
        """Who is in the call, over the game."""
        people = [{"name": p["name"], "speaking": p["speaking"], "picture": p["file"], "letters": letters(p["name"]), "colour": colour_of(p["name"]).name()} for p in self.hub.people_in_call()] if self.config.get("in_call") else []
        if self.config.get("speaking"):
            people = [p for p in people if p["speaking"]]
        said = (self._game and not self._menu and bool(people), self.config.get("at"), people)
        if said != self._told and (said[0] or self._told and self._told[0]):
            self._told = said
            self.layer.tell(show=said[0], stay=self._game, at=said[1], **({"people": people} if people else {}))

    def _looks(self, account: Account, room: str) -> bool:
        """Whether somebody has that chat before them."""
        return any(v.chat.account is account and v.chat.id == room for v in account.views.values()) and self.api.window is not None and self.api.window.isActiveWindow()

    def _news(self, account: Account, what: dict) -> None:
        if self._looks(account, what["room"]):
            return
        room = account.chats.get(what["room"])
        who, name = what["who"], what.get("name") or ""
        title = who if what.get("direct") or who == name else tr("chats_who_in", who=who, room=name)
        words = " ".join(filter(None, [SIGNS.get(what.get("kind") or "", ""), " ".join((what.get("text") or "").split())]))
        over = self._game and not self._away()
        how = self.config.get("over" if over else "notices")
        if how == "none":
            return
        said = words if how == "words" else tr("chats_wrote")
        if over:
            self.api.ui.screen_notice(title, said, note=account.name, icon=account.picture(what.get("picture") or "") if what.get("picture") else "")
        else:
            self._noted.setdefault(what["room"], False)
            self.api.ui.notify(title, said, key=f"chat.{what['room']}", action=(tr("chats_open"), lambda: self.show(room)) if room is not None else None)

    def _shown(self):
        """The page, brought up."""
        self.api.ui.show_page("chats")
        page = getattr(self.api.window, "extension_page", lambda _k: None)("chats:chats")
        if page is None and self.api.window is not None:
            from .page import ChatsPage
            page = next((w for w in self.api.window.findChildren(ChatsPage)), None)
        return page

    def show(self, chat: Chat) -> None:
        """Open the page at a chat."""
        if (page := self._shown()) is not None:
            page.open(chat)

    def find(self, account: Account, place: str = "", parent=None) -> None:
        def opened(service: Account, room: str) -> None:
            if (page := self._shown()) is not None:
                page.open_room(service, room)
        from .sheets import NewChat
        sheet = NewChat(self.hub, opened, parent or self.api.window, account=account)
        sheet.pick(place)
        sheet.open()

    def _ringing(self) -> None:
        some = self.hub.ringing
        self.bell.ring(bool(some) and any(r.rings for r in some) and bool(self.config.get("bell")) and self.hub.in_call is None)
        for r in some:
            if getattr(r, "told", False):
                continue
            r.told = True
            title, words = tr("chats_calls", who=r.who), r.name if r.name != r.who else ""
            if self._game and not self._away():
                self.api.ui.screen_notice(title, words, note=tr("chats_calls_note"), icon=r.account.picture(r.picture) if r.picture else "", seconds=12, highlight=True)
            elif self.api.window is None or not self.api.window.isActiveWindow():
                self.api.ui.notify(title, words, key="call", action=(tr("chats_answer"), lambda r=r: self.hub.answer(r)))


class Accounts(QWidget):
    """The accounts there are, and the services there could be."""

    def __init__(self, extension: Chats, parent=None, *, welcome: bool = False):
        super().__init__(parent)
        self.ext, self.welcome, self._open = extension, welcome, None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        area, self.inside = ScrollArea(), QWidget()
        area.setWidgetResizable(True)
        area.setFrameShape(ScrollArea.Shape.NoFrame)
        area.setWidget(self.inside)
        lay.addWidget(area)
        self.rows = QVBoxLayout(self.inside)
        self.rows.setContentsMargins(*((60, 70, 60, 40) if welcome else (20, 14, 20, 14)))
        self.rows.setSpacing(4)
        extension.hub.accounts_changed.connect(self.refresh)
        extension.hub.changed.connect(self.refresh)
        self._now: tuple = ()
        self.refresh()

    def refresh(self) -> None:
        ext = self.ext
        # Whoever is on their way in keeps the page they are on, with what they typed.
        how = {a.id: "none" if a.nobody else a.how for a in ext.hub.accounts}
        now = (tuple((a.id, how[a.id], a.me.id) for a in ext.hub.accounts), tuple(s.ext_id for s in ext.offers()), self._open)
        if now == self._now:
            return
        self._now = now
        while self.rows.count():
            one = self.rows.takeAt(0).widget()
            if one is not None:
                discard(one)
        account = ext.hub.account(self._open) if self._open else None
        if account is not None and how[account.id] == "none" and (front := account.front(self)) is not None:
            self.rows.addWidget(button(tr("chats_back"), "ghost", compact=True, icon_name="chevron_left", on_click=lambda: self._to(None)), 0, Qt.AlignmentFlag.AlignLeft)
            self.rows.addWidget(front, 1)
            return
        if self.welcome:
            self.rows.addWidget(label(tr("chats_welcome"), size=20, bold=True))
            self.rows.addWidget(label(tr("chats_welcome_text"), "muted", wrap=True, size=10.4))
            self.rows.addSpacing(14)
        for a in ext.hub.accounts:
            words = a.about if a.how == "none" else f"{a.me.id or a.name}  ·  {tr(f'chats_how_{a.how}')}"
            self.rows.addWidget(self._row(a.letter, a.colour, a.name, words, button(tr("chats_sign_in"), "primary", compact=True, on_click=lambda _=False, a=a: self._to(a.id)) if a.how == "none" else button(tr("chats_settings"), compact=True, on_click=lambda _=False, a=a: ext.open_settings(a.id))))
        for s in ext.offers():
            self.rows.addWidget(self._row(s.letter, s.colour, s.name, s.about, button(tr("chats_add"), compact=True, icon_name="plus", on_click=lambda _=False, s=s: ext.fetch(s))))
        if not self.welcome:
            card = Card()
            card.add(ext.config.form())
            self.rows.addSpacing(10)
            self.rows.addWidget(card)
        self.rows.addStretch()

    def _to(self, id: str | None) -> None:
        self._open = id
        self.refresh()

    @staticmethod
    def _row(letter: str, colour: str, name: str, about: str, way) -> QWidget:
        out = QWidget()
        row = QHBoxLayout(out)
        row.setContentsMargins(0, 10, 0, 10)
        row.setSpacing(14)
        mark = label(letter, size=13, bold=True)
        mark.setFixedSize(42, 42)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setStyleSheet(f"background: {colour}; color: #ffffff; border-radius: 21px;")
        row.addWidget(mark)
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addWidget(label(name, size=11.5, bold=True))
        words.addWidget(label(about, "muted", wrap=True, size=9.4))
        row.addLayout(words, 1)
        row.addWidget(way)
        return out


__all__ = ["Account", "Accounts", "Ask", "Call", "Chat", "Chats", "Door", "Message", "Option", "Person", "Pictures", "Ring", "Round", "View", "Wrong", "add", "explain", "face", "find", "formatted", "hub", "line", "line_of", "of", "remove", "silent"]
