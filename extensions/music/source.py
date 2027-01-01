"""Where music comes from. Every kind of it answers the same few questions, and is told the same few things.

Asking (:meth:`Source.home`, :meth:`Source.open`, :meth:`Source.search`) is
done on a worker and may take its time. Telling (:meth:`Source.play` and what
follows it) is done on the interface thread and returns at once.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from playrax.api import tr

from .model import Now, Shelf, Thing


class Trouble(Exception):
    """Something could not be had, in words for whoever asked for it."""


class Source(QObject):
    #: What is playing has changed, or whether it plays.
    changed = Signal()
    #: What there is has changed: an account, a folder, a like.
    stocked = Signal()
    #: Somebody was signed in, or connected, and has to do that again; and that they have. See :meth:`lost`.
    gone = Signal(str)
    back = Signal()

    id = ""
    name = ""
    icon = "music"
    #: What it is, in a line, for whoever does not have it yet.
    about = ""
    #: Whether there is anything to look through. One that only shows what is playing has nothing.
    browsed = True
    searched = True
    order = 0
    #: What it is told apart by wherever things of several sources are beside each other: a letter or two on its colour.
    letter = ""
    colour = ""

    def __init__(self, hub):
        super().__init__()
        self.hub, self.api = hub, hub.api
        self.own = hub.api                        # the extension it is of
        self.now = Now()

    # ── how it stands ──
    @property
    def ready(self) -> bool:
        """Whether it can be asked for anything."""
        return True

    @property
    def waiting(self) -> str:
        """What it is waiting for while it is not ready, as a sentence."""
        return ""

    @property
    def state(self) -> tuple[str, bool]:
        """How it stands in a word or two, and whether that is all there is to want."""
        return (tr("music_service_on"), True) if self.ready else ("", False)

    def ways(self) -> list[tuple[str, str, object]]:
        """``(what it says, icon, what it does)`` for whatever can be done to get it going, or about it."""
        return []

    def lost(self, why: str = "") -> None:
        """Somebody was signed in, or connected, and is not any more without having wanted that. They are told, once,
        with the first of :meth:`ways` as what can be done about it. From any thread. ``why`` is a sentence, where more is known than that."""
        self.gone.emit(why)

    def found(self) -> None:
        """It is there again, or nobody wants it any more: what :meth:`lost` has said is taken back."""
        self.back.emit()

    def check(self) -> None:
        """Playrax has started: find out, without anybody waiting for it, whether whoever was signed in still is. Only where one small question is enough for it."""

    @property
    def mark(self) -> str:
        return self.letter or self.name[:1].upper()

    @property
    def sign(self) -> str:
        """The same as an icon."""
        return self.api.ui.mark(self.mark, self.colour) if self.letter and self.colour else self.icon

    def settings(self, parent=None):
        """Its page in Settings, as a widget. Left out where there is nothing to set."""
        return None

    @property
    def has_settings(self) -> bool:
        return type(self).settings is not Source.settings

    # ── whose it is ──
    #: Whether there is anything to sign in to, or to connect. Those are offered in the first start of Playrax, and have a button among the services.
    accounts = False

    @property
    def door(self) -> str:
        """What signing in is good for, in a line."""
        return self.about

    @property
    def who_is(self) -> str:
        """Who is signed in, or "" for nobody."""
        return ""

    def come_in(self) -> None:
        """Have somebody sign in. Its page in Settings, as a window that closes once that is done; a service may have another way."""
        from .enter import Enter
        Enter(self, self.api.window).exec()

    def looked_at(self) -> None:
        """Somebody has opened its page."""

    # ── asking, on a worker ──
    def home(self) -> list[Shelf]:
        return []

    def library(self) -> list[Shelf]:
        """What is somebody's own: playlists, albums, artists, songs and stations, all of them. What it is goes by the kind of the things."""
        return self.home()

    def open(self, thing: Thing) -> list[Shelf]:
        """What is in it. One shelf without a title for a list of songs."""
        return []

    def search(self, words: str) -> list[Shelf]:
        return []

    def cover(self, ref: str) -> bytes | None:
        """A picture that has no address of its own: ``ref`` is what follows ``own:<id>:`` in a thing's ``cover``."""
        return None

    # ── telling ──
    def play(self, things: list[Thing], at: int = 0, of: Thing | None = None, *, shuffle: bool = False) -> None:
        """Play ``things`` from the one at ``at``. ``of`` is what they are from, and may be all there is to go by."""

    def toggle(self) -> None:
        (self.pause if self.now.playing else self.resume)()

    def pause(self) -> None: ...

    def resume(self) -> None: ...

    def dismiss(self) -> None:
        """Somebody has had enough: stop, and have nothing on any more, as far as that is up to Playrax."""
        self.pause()

    def next(self) -> None: ...

    def previous(self) -> None: ...

    def seek(self, seconds: float) -> None: ...

    def set_volume(self, loud: float) -> None: ...

    def set_shuffle(self, on: bool) -> None: ...

    def set_repeat(self, how: str) -> None: ...

    def like(self, thing: Thing, on: bool) -> None: ...

    def can_like(self, thing: Thing) -> bool:
        return False

    def liked(self, thing: Thing) -> bool | None:
        """Whether it is, as far as that is known without asking."""
        return None

    def enqueue(self, thing: Thing) -> bool:
        """Play it after what is playing. ``False`` when that is not possible."""
        return False

    def upcoming(self) -> list[Thing]:
        """What is played next, as far as it is known."""
        return []

    def jump(self, i: int) -> None:
        """Go to one of :meth:`upcoming`."""

    #: Whether one of those can be taken away again.
    drops = False

    def drop(self, i: int) -> None:
        """Do not play one of :meth:`upcoming`."""

    def close(self) -> None:
        """Playrax is closing, or the extension is being switched off."""


class Streamed(Source):
    """A source that has files or addresses, which Playrax plays itself. It only has to say where: :meth:`address`."""

    #: How many seconds a station sends at once when it is joined. What is heard is behind by as much from then on.
    ahead = 0.0

    @property
    def late(self) -> float:
        """How far what is heard of a station of this is behind what is on there now, in seconds."""
        return self.engine.late if self.mine else 0.0

    def address(self, thing: Thing) -> str:
        """The file or the address to play a song from."""
        return ""

    def live(self, thing: Thing) -> Thing:
        """What is on at a station now, for one that says so: a thing with the station's ``id``, and the song's name, cover and whoever it is by.

        ``data`` has ``song`` then, which is another one for every song, and ``began`` and ``lasts`` in seconds where they are known. After
        something has changed :meth:`~.engine.Engine.renew` has it asked again."""
        return thing

    def heard(self, thing: Thing, seconds: float, *, ended: bool) -> None:
        """A song has begun (0 seconds), or is over. For servers that count."""

    @property
    def engine(self):
        return self.hub.engine

    @property
    def mine(self) -> bool:
        return self.engine.source is self

    def play(self, things, at=0, of=None, *, shuffle=False) -> None:
        self.engine.play(self, [t for t in things if t.played], at, of.title if of is not None else "", shuffle=shuffle)

    def pause(self) -> None:
        self.engine.pause() if self.mine else None

    def resume(self) -> None:
        self.engine.resume() if self.mine else None

    def dismiss(self) -> None:
        self.engine.clear() if self.mine else None

    def next(self) -> None:
        self.engine.next() if self.mine else None

    def previous(self) -> None:
        self.engine.previous() if self.mine else None

    def seek(self, seconds) -> None:
        self.engine.seek(seconds) if self.mine else None

    def set_volume(self, loud) -> None:
        self.engine.set_volume(loud)

    def set_shuffle(self, on) -> None:
        self.engine.set_shuffle(on)

    def set_repeat(self, how) -> None:
        self.engine.set_repeat(how)

    def enqueue(self, thing) -> bool:
        return self.engine.enqueue(self, thing)

    def upcoming(self) -> list[Thing]:
        return self.engine.upcoming() if self.mine else []

    def jump(self, i) -> None:
        self.engine.jump(i) if self.mine else None

    drops = True

    def drop(self, i) -> None:
        self.engine.drop(i) if self.mine else None


__all__ = ["Source", "Streamed", "Trouble"]
