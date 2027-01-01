"""What a chat is, whatever service it is on: the rooms, what was written in them, and the account they belong to.

A service is an extension of its own. It subclasses :class:`Account`, says
what can be done there in ``can``, and writes a ``do_…`` for each of those::

    from playrax.api import Extension, require
    chats = require("chats")

    class Mine(chats.Account):
        id, name, letter, colour = "mine", "My chat", "M", "#3366cc"
        can = frozenset({"write", "seen"})

        def do_write(self, about, done, failed): ...

    class MyExtension(Extension):
        def activate(self):
            chats.add(Mine(self.api))

The page in the window, the pages in console mode, the card over a game and
the notices are the same for all of them.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field, fields
from typing import Any

from PySide6.QtCore import QObject, Signal

from playrax.api import tr

log = logging.getLogger("playrax.ext.chats")


class Wrong(Exception):
    """Something could not be done. ``kind`` is a word there is a text for, ``words`` what the service said about it."""

    def __init__(self, kind: str = "", words: str = ""):
        super().__init__(words or kind)
        self.kind, self.words = kind, words


def explain(wrong: Exception) -> str:
    """The same for somebody to read."""
    kind, words = getattr(wrong, "kind", ""), getattr(wrong, "words", "")
    said = tr(f"chats_wrong_{kind}", words=words) if kind else ""
    return said if said and not said.startswith("chats_wrong_") else words or tr("chats_wrong")


def of(kind, said: dict, **more):
    """One of the below from what a service says about it. What there is no place for is left out."""
    known = {f.name for f in fields(kind)}
    return kind(**{k: v for k, v in said.items() if k in known}, **more)


@dataclass
class Person:
    id: str = ""
    name: str = ""
    picture: str = ""                             # its address there: Account.picture has the file
    state: str = ""                               # "online", "unavailable" (away) or "offline", where that is known
    note: str = ""                                # what they say they are doing
    level: int = 0                                # what they may do in a room: 100 is everything, 50 is keeping order
    there: str = "join"                           # or "invite", "knock", "ban"


@dataclass
class Chat:
    """A room, a chat with one person, or a space, which has others in it."""

    id: str
    name: str = ""
    account: Any = field(default=None, repr=False, compare=False)
    kind: str = "group"                           # or "person" or "space"
    topic: str = ""
    picture: str = ""
    with_: str = ""                               # whom it is with, if that is one person
    there: str = "join"                           # or "invite" for one that somebody is asked into, or "knock"
    by: str = ""                                  # who has asked them
    byName: str = ""                              # noqa: N815 – as it is said
    unread: int = 0
    mentions: int = 0
    marked: bool = False                          # somebody wants to come back to it
    loud: str = ""                                # "all", "mentions", "none", or what is usual
    first: bool = False
    low: bool = False
    hidden: bool = False                          # encrypted from end to end
    people: int = 0
    alias: str = ""                               # the address it can be found by
    last: dict | None = None                      # what was written last: time, who, name, kind, text
    time: float = 0                               # when that was, in milliseconds
    calling: list[str] = field(default_factory=list)       # who is in a call there
    state: str = ""
    note: str = ""
    inside: list[str] = field(default_factory=list)        # of a space: what is in it
    writes: bool = True                           # somebody may write there
    next: str = ""                                # it goes on in another room

    @property
    def key(self) -> str:
        return f"{self.account.id}:{self.id}"

    @property
    def new(self) -> bool:
        return self.marked or self.unread > 0 or self.mentions > 0


@dataclass
class Message:
    id: str
    who: str = ""
    name: str = ""
    picture: str = ""
    time: float = 0
    mine: bool = False
    kind: str = "text"                            # emote, notice, image, video, audio, file, sticker, poll, place, event, call, locked, deleted
    text: str = ""
    html: str = ""                                # the same with bold and links, already safe
    status: str = ""                              # "sending" or "failed"
    edited: bool = False
    pinned: bool = False
    deletes: bool = False                         # somebody may take it away
    answers: dict | None = None                   # what it answers: id, name, text
    to: str = ""                                  # whom it was said to, where a service only has that in the words
    meant: bool = False                           # it names whoever is reading
    likes: list[dict] = field(default_factory=list)        # key, count, who, mine
    thread: dict | None = None                    # what was answered beside the room: count, name, text, unread
    shield: str = ""                              # what is not right with how it was sent
    why: str = ""                                 # of one that cannot be read: what is missing
    about: dict | None = None                     # of something that happened: what, whom, name, more
    poll: dict | None = None
    file: dict | None = None                      # name, size, type, wide, tall, long, thumb, voice, wave, and away for one that is only fetched when somebody asks for it
    place: str = ""
    by: str = ""


@dataclass
class Call:
    room: str = ""
    name: str = ""
    there: bool = False                           # in it, and not only on the way
    mic: bool = True
    camera: bool = False
    video: bool = False
    hidden: bool = False
    people: list[dict] = field(default_factory=list)
    screen: bool = False


@dataclass
class Ring:
    """Somebody calls."""

    account: Any
    room: str
    id: str
    who: str
    name: str = ""
    picture: str = ""
    until: float = 0
    rings: bool = True
    video: bool = False


@dataclass
class Ask:
    """Something an account needs of somebody: ``ways`` are ``(words, run)``, the best of them first."""

    title: str
    text: str = ""
    ways: list[tuple[str, Callable[[], None]]] = field(default_factory=list)
    icon: str = "shield"
    id: str = ""


class View:
    """What is open: a chat, a thread in it, or a chat around something older. It is kept up to date for as long as it is open."""

    def __init__(self, name: str, chat: Chat, thread: str = ""):
        self.name, self.chat, self.thread = name, chat, thread
        self.known: dict[str, Message] = {}
        self.order: list[str] = []
        self.there = False                        # it has been read for the first time
        self.more, self.live = False, True        # there is something older; nothing newer is missing
        self.busy = False
        self.typing: list[str] = []
        self.seen: dict[str, list[dict]] = {}     # up to where others have read, by what that is
        self.own = ""                             # and up to where somebody has themselves, when it was opened
        self.pinned: list[str] = []
        self.turn = 0                             # counts whenever something has changed

    @property
    def messages(self) -> list[Message]:
        return [self.known[i] for i in self.order if i in self.known]

    def take(self, said: dict) -> None:
        for one in said.get("changed") or []:
            self.known[one["id"]] = of(Message, one)
        self.order = list(said.get("order") or [])
        wanted = set(self.order)
        self.known = {i: m for i, m in self.known.items() if i in wanted}
        self.more, self.live = bool(said.get("more")), bool(said.get("live", True))
        self.typing, self.seen, self.pinned = said.get("typing") or [], said.get("seen") or {}, said.get("pinned") or []
        if not self.there:
            self.own = said.get("own") or ""
        self.there, self.turn = True, self.turn + 1


class Account(QObject):
    """Somebody's account with one service. All of it is on the interface thread."""

    changed = Signal()                            # the chats, or how it stands
    viewed = Signal(object)                       # a View has something else in it
    came = Signal()                               # a picture or a file that was asked for is there
    news = Signal(object)                         # a dict: room, name, who, text, kind, picture, loud, direct
    rang = Signal(object)                         # a Ring
    hushed = Signal(str)                          # a room: answered elsewhere, or whoever called has given up
    called = Signal()                             # the call is another, or something about it is
    trouble = Signal(str)                         # something went wrong that nobody was waiting for

    id = name = letter = colour = ""
    #: What can be done with it, by the names of the ``do_…`` methods, and "call" and "video" for calls.
    can: frozenset[str] = frozenset()
    #: How what is written looks where nobody has chosen: in "bubbles", as "lines" under each other, or "compact", one line for each.
    look = "bubbles"
    #: Whether people and rooms have pictures here at all. Where they have none, none are made up for them.
    faces = True
    #: One line about it, for whoever does not have an account yet.
    about = ""
    #: What can be typed after a slash here besides what every service has, by name: "who" or "words" is what follows it.
    #: ``do_command`` gets ``name``, ``rest`` and ``room``, and answers with a room to open or ``None``. ``chats_command_<name>`` says what each does.
    commands: dict[str, str] = {}

    def __init__(self, api, parent=None):
        super().__init__(parent)
        self.api = api                            # of the extension it is from
        self.how = "none"                         # "none" (signed out), "getting" (what it needs is fetched), "starting", "on", "offline" or "broken"
        self.me = Person()
        self.chats: dict[str, Chat] = {}
        self.call = Call()
        self.speaking: set[str] = set()           # who is to be heard in it now, by name
        self.views: dict[str, View] = {}
        self._views = 0

    # ── what a service writes ──
    def start(self) -> None:
        """Be there again for somebody who is signed in. Called once."""

    def close(self) -> None:
        """Let go of everything."""

    def refresh(self) -> None:
        """Somebody thinks that something is missing: ask the service for all of it again."""
        self.close()
        self.start()

    def front(self, parent):
        """A widget to sign in with, while nobody is."""
        return None

    def front_rows(self) -> list:
        """The same in console mode, as rows."""
        return []

    def settings(self, parent):
        """A widget with what can be set about it."""
        return None

    def asks(self) -> list[Ask]:
        """What it needs somebody for right now."""
        return []

    def picture(self, address: str) -> str:
        """The file with a face or a room's picture, or ``""`` until it is there: :attr:`came` says so."""
        return ""

    def file(self, chat: Chat, message: Message, *, thumb: bool = False, wanted: bool = True) -> str:
        """The file with what was sent, or ``""``. ``wanted`` is whether it is to be fetched."""
        return ""

    def missed(self, message: Message) -> bool:
        """Whether a file was asked for and is not to be had."""
        return False

    def call_view(self, parent):
        """A widget that shows the call."""
        return None

    def read(self, view: View, at: str = "") -> None:
        """Read what is written there, and keep telling :meth:`take`."""

    def places(self) -> list[tuple[str, str]]:
        """Where rooms and people can be looked for, as ``(id, name)``, where an account has more than one such place. The one picked comes as ``server``."""
        return []

    def is_address(self, words: str) -> bool:
        """Whether what is in the search box for rooms is one to go to when Enter is pressed, and not only words to look for."""
        return True

    # ── what is the same for all of them ──
    @property
    def on(self) -> bool:
        return self.how in ("on", "offline")

    @property
    def entering(self) -> bool:
        """Whether somebody is signing in just now, and was nobody here before. A service says so while it is "getting" or "starting" for that."""
        return False

    @property
    def nobody(self) -> bool:
        """Whether nobody is signed in here. Whoever is only on their way in has no chats yet, and is not to see a page without any."""
        return self.how == "none" or self.entering

    def do(self, what: str, about: dict | None = None, done: Callable[[Any], None] | None = None, failed: Callable[[Exception], None] | None = None) -> None:
        """Do one of the things in :attr:`can`. Somebody who does not listen for what went wrong hears it all the same."""
        run = getattr(self, f"do_{what}", None)
        no = failed or (lambda wrong: self.trouble.emit(explain(wrong)))
        if run is None:
            return no(Wrong("unknown"))
        try:
            run(about or {}, done or (lambda _v: None), no)
        except Wrong as wrong:
            no(wrong)

    def open(self, chat: Chat, thread: str = "", at: str = "") -> View:
        self._views += 1
        view = self.views[f"v{self._views}"] = View(f"v{self._views}", chat, thread)
        self.read(view, at)
        return view

    def shut(self, view: View) -> None:
        self.views.pop(view.name, None)

    def take(self, name: str, said: dict) -> None:
        """What is written somewhere has changed."""
        view = self.views.get(name)
        if view is not None:
            view.take(said)
            self.viewed.emit(view)

    def is_(self, how: str) -> None:
        if how != self.how:
            self.how = how
            self.changed.emit()

    def forget(self) -> None:
        """Nobody is signed in any more."""
        self.chats, self.views, self.me, self.call = {}, {}, Person(), Call()
        self.speaking = set()


__all__ = ["Account", "Ask", "Call", "Chat", "Message", "Person", "Ring", "View", "Wrong", "explain", "of"]
