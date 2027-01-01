"""Where all the music meets: which source plays, what was asked of each, and what happens when a game starts."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from functools import partial

import shiboken6
from PySide6.QtCore import QObject, QTimer, Signal

from .covers import Covers
from .engine import Engine
from .model import Now, Shelf, Thing
from .mpris import Bus, Others
from .source import Source, Streamed, Trouble
from .web import Web

#: How much of what was played is remembered, for going back to it.
RECENT = 24
#: What a library is sorted into, and which kinds of things are in each part.
PARTS = {"playlists": ("playlist", "show"), "albums": ("album",), "artists": ("artist",), "songs": ("track", "episode"), "stations": ("station",)}
#: How long an answer is believed, in seconds, and how long one that failed is left alone.
KEPT, FAILED = 300.0, 20.0
#: Something that was closed is back once it has been heard for this long, in seconds: one that only tries to play is not.
BACK = 3.0
#: And for how long one is that a website has to be opened for. That is a browser's worth of memory, and is not done only because somebody passes by.
FROM_WEB = {"home": 4 * 3600.0, "library": 3600.0}


@dataclass
class Found:
    """An answer, or that it is on its way."""

    shelves: list[Shelf] = field(default_factory=list)
    busy: bool = False
    trouble: str = ""
    when: float = -1e9
    asked: bool = False
    again: bool = False                           # there was news while it was on its way

    @property
    def things(self) -> list[Thing]:
        return [t for shelf in self.shelves for t in shelf.things]


class Hub(QObject):
    #: What is playing is something else, or plays or not.
    changed = Signal()
    #: There is something else to look at: an answer, an account, a cover.
    stocked = Signal()
    #: What could not be done, for whoever tried.
    said = Signal(str)
    #: The page about what is playing has come up, or gone: it has everything the bar has.
    staged = Signal()

    def __init__(self, api):
        super().__init__()
        self.api = api
        self._sources: dict[str, Source] = {}
        self._doors: dict = {}                           # what was said of those that one signs in to
        self._missed: set[str] = set()                   # those that somebody was told of that they have to sign in to them again
        self.current: Source | None = None
        self._ready: tuple[float, list[Source]] = (-1.0, [])
        self.stocked.connect(self._anew)                 # before anybody else hears of it
        self.changed.connect(self._anew)
        self._was: dict[str, bool] = {}                  # whether each source was playing when it was last heard of
        self._answers: dict[tuple, Found] = {}
        self._kept: dict[str, dict] = api.storage.load("answers.json", {}) or {}         # those of last time, by source and what was asked
        self._keep = QTimer(self)
        self._keep.setSingleShot(True)
        self._keep.setInterval(3000)
        self._keep.timeout.connect(self._keep_answers)
        self._wanted: Source | None = None               # what somebody here has just asked to play
        self._held: Source | None = None                 # what was paused for a game
        self._hushed: tuple[Source, float] | None = None
        self._games: dict[str, str] = {}                 # those that run, by what they are called
        self.on_stage = False
        #: What somebody has closed: the source, and which song that was. It stays closed, whatever it tries, until it is played again.
        self._closed: dict[str, str] = {str(k): str(v) for k, v in (api.storage.load("closed.json", {}) or {}).items()}
        self._stopped: set[str] = set(self._closed)      # those of them that have been quiet since
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.setInterval(round((BACK + 0.6) * 1000))
        self._later.timeout.connect(self._look_again)
        self._recent = [Thing.unpack(t) for t in api.storage.load("recent.json", []) or []]
        self.bus = Bus()
        self.bus.voice, self.bus.command = self._voice, self._commanded
        self.covers = Covers(self)
        self.covers.came.connect(self.stocked)
        self.engine = Engine(api, lambda key: self._sources.get(key) if isinstance(self._sources.get(key), Streamed) else None)
        self.engine.trouble.connect(lambda title: self.said.emit(api.tr("music_not_played", title=title)))
        self._at = 0.0
        self.engine.changed.connect(self._announce)
        self.others = Others(self)
        self.add(self.others)

    def start(self) -> None:
        self.bus.start()

    def close(self) -> None:
        if self._keep.isActive():
            self._keep.stop()
            self._keep_answers()
        self.engine.stop()
        for source in list(self._sources.values()):
            source.close()
        self.bus.close()

    # ── the sources ──
    def add(self, source: Source) -> None:
        self._sources[source.id] = source
        source.changed.connect(lambda s=source: self._heard(s))
        source.stocked.connect(lambda s=source: self._restocked(s))
        source.gone.connect(partial(self._gone, source))
        source.back.connect(partial(self._back, source))
        if isinstance(source, Streamed) and self.engine.restore() and self.current is None:
            self.current = source
        if source.accounts and hasattr(self.api.ui, "sign_in"):   # the first start of Playrax goes through these
            self._doors[source.id] = self.api.ui.sign_in(f"music.{source.id}", source.name, lambda: source.who_is, source.come_in, icon=source.sign, text=source.door)
        self.stocked.emit()
        self.changed.emit()

    def check(self) -> None:
        """Have those that can say so find out whether whoever was signed in still is."""
        for source in list(self._sources.values()):
            source.check()

    def _gone(self, source: Source, why: str = "") -> None:
        """One has to be signed in to again, or connected. That is said where it is seen, and not only on its own page."""
        if source.id in self._missed or self.api.config.get("tell_lost", True) is False:
            return
        self._missed.add(source.id)
        ways = source.ways()

        def go() -> None:
            now = source.ways()
            if now:
                now[0][2]()
        self.api.ui.notify(self.api.tr("music_lost", name=source.name), why or self.api.tr("music_lost_text", name=source.name), key=f"lost.{source.id}", action=(ways[0][0], go) if ways else None)
        source.stocked.emit()

    def _back(self, source: Source) -> None:
        if source.id in self._missed:
            self._missed.discard(source.id)
            self.api.ui.withdraw(f"lost.{source.id}")

    def remove(self, source_id: str) -> None:
        source = self._sources.pop(source_id, None)
        if source is None:
            return
        if (door := self._doors.pop(source_id, None)) is not None:
            self.api.ui.sign_in_over(door) if hasattr(self.api.ui, "sign_in_over") else None
        if isinstance(source, Streamed):
            self.engine.forget(source)
        if self.current is source:
            self.current = None
        self._was.pop(source_id, None)
        self._answers = {k: v for k, v in self._answers.items() if k[0] != source_id}
        source.close()
        for signal in (source.changed, source.stocked, source.gone, source.back):
            signal.disconnect()
        self._back(source)
        self.stocked.emit()
        self.changed.emit()

    def source(self, source_id: str) -> Source | None:
        return self._sources.get(source_id)

    def sources(self) -> list[Source]:
        """Those there is something to look through in."""
        return sorted((s for s in self._sources.values() if s.browsed), key=lambda s: (s.order, s.name))

    def ready(self) -> list[Source]:
        """Those that can be asked. Remembered for a moment: a page of a thousand songs wants to know it for each of them."""
        now = time.monotonic()
        if now - self._ready[0] > 0.2:
            self._ready = (now, [s for s in self.sources() if s.ready])
        return list(self._ready[1])

    def _anew(self) -> None:
        self._ready = (-1.0, [])

    # ── all of them together ──
    def recent(self) -> list[Thing]:
        """What was played last, the newest first: albums and playlists, and single songs where they were played alone."""
        return [t for t in self._recent if (s := self._sources.get(t.source)) is not None and s.ready]

    def _remember(self, first: Thing, of: Thing | None) -> None:
        one = of if of is not None and of.kind in ("album", "playlist", "artist", "show") else first
        self._recent = [one, *(t for t in self._recent if (t.source, t.id) != (one.source, one.id))][:RECENT]
        self.api.storage.save("recent.json", [t.pack() for t in self._recent])

    def library(self, part: str, only: str = "") -> tuple[list[Thing], bool]:
        """All there is of a part in every source, or in one, and whether some of it is still on its way."""
        out, busy, kinds = [], False, PARTS[part]
        for source in self.ready():
            if only and source.id != only:
                continue
            found = self.look(source, "library")
            busy = busy or found.busy and not found.asked
            seen = set()
            for thing in found.things:
                if thing.kind in kinds and thing.id not in seen:
                    seen.add(thing.id)
                    out.append(thing)
        return out, busy

    def find(self, words: str, only: str = "") -> tuple[dict[str, list[Thing]], bool, list[str]]:
        """What was found, by part, a few of each source in turn; whether more is on its way; and what went wrong."""
        out, busy, troubles = {}, False, []
        some = [(s, self.look(s, "search", words)) for s in self.ready() if s.searched and (not only or s.id == only)]
        for _source, found in some:
            busy = busy or found.busy and not found.asked
            if found.trouble:
                troubles.append(found.trouble)
        for part in ("songs", "albums", "artists", "playlists", "stations"):
            kinds = PARTS[part]
            each = [[t for t in found.things if t.kind in kinds] for _s, found in some]
            mixed = []
            while any(each):
                for one in each:
                    mixed += one[:3]
                    del one[:3]
            if mixed:
                out[part] = mixed
        return out, busy, troubles

    def tag(self, thing: Thing) -> str:
        """What is written under something, with where it is from where that is not clear."""
        source = self.marked(thing)
        return "  ·  ".join(filter(None, [thing.line, source.name if source is not None else ""]))

    def marked(self, thing: Thing) -> Source | None:
        """Where something is from, when there is more than one place it could be."""
        return self._sources.get(thing.source) if len(self.ready()) > 1 else None

    def settled(self) -> list[Source]:
        """Those with a page in Settings."""
        return [s for s in self.sources() if s.has_settings]

    # ── what is playing ──
    @property
    def now(self) -> Now:
        return self.current.now if self.current is not None else Now()

    def _heard(self, source: Source) -> None:
        playing, before = source.now.playing, self._was.get(source.id, False)
        self._was[source.id] = playing
        if source.id in self._closed:
            if self._stays_shut(source, playing):
                self._was[source.id] = False             # so that it is news once it does play
                return
            self._open_again(source)
        if playing and not before:
            old, self.current = self.current, source
            if old is not source and old is not None and old.now.playing and (self._wanted is source or old is not self.others and source is not self.others):
                old.pause()                              # one thing at a time, except for what a browser does by itself
            self._wanted = None
            if self._held is not None and source is not self._held:
                self._held = None                        # somebody has put something else on in the meantime
        elif self.current is None and source.now.track is not None and source.id not in self._closed:
            self.current = source
        elif self.current is source and source.now.track is None:
            self.current = max((s for s in self._sources.values() if s.now.track is not None and s.id not in self._closed), key=lambda s: s.now.playing, default=None)
        if source is self.current:
            self.changed.emit()
            if isinstance(source, Web):
                self._announce()

    def _stays_shut(self, source: Source, playing: bool) -> bool:
        """Whether something that was closed is still to be out of sight. It is until somebody plays it again, here or in its own program.

        One that is broken goes on trying, and says that it plays each time. So it has to have been quiet, and then to be heard."""
        if self._wanted is source:
            return False
        if not playing:
            self._stopped.add(source.id)
            return True
        if source.id in self._stopped and not source.now.loading and source.now.track is not None and source.now.position >= BACK:
            return False
        self._later.start()
        return True

    def _look_again(self) -> None:
        for source in [s for s in self._sources.values() if s.id in self._closed and s.now.playing]:
            self._heard(source)

    def stage(self, on: bool) -> None:
        if on != self.on_stage:
            self.on_stage = on
            self.staged.emit()

    def put_away(self) -> None:
        """Stop, and have it gone everywhere: the bar, the menu over a game, what is shown over one. It is back once something plays."""
        source, self._held = self.current, None
        if source is None:
            return
        hushed, self._hushed = self._hushed, None
        if hushed is not None and hushed[0] is source:
            source.set_volume(hushed[1])                 # it was only made quiet for a game
        self.current = self._wanted = None
        # The others that have something paused as well: what is closed is the player, and not one song to make room for another.
        for one in [s for s in self._sources.values() if s is source or s.now.track is not None and not s.now.playing]:
            self._closed[one.id] = one.now.track.id if one.now.track is not None else ""
            self._was[one.id] = False
            if one is not source or not one.now.playing:
                self._stopped.add(one.id)
            else:
                self._stopped.discard(one.id)
        try:
            source.dismiss()
        except Exception:                                # noqa: BLE001 – it is closed all the more when it is broken
            self.api.log.exception("%s could not be stopped", source.id)
        self._was[source.id] = False
        self.api.storage.save("closed.json", self._closed)
        self.changed.emit()

    def _open_again(self, source: Source) -> None:
        self._stopped.discard(source.id)
        if self._closed.pop(source.id, None) is not None:
            self.api.storage.save("closed.json", self._closed)

    # ── telling whoever plays ──
    def play(self, things: list[Thing], at: int = 0, of: Thing | None = None, *, shuffle: bool = False) -> None:
        first = things[min(at, len(things) - 1)] if things else of
        source = self._sources.get(first.source) if first is not None else None
        if source is None:
            return
        self._wanted = source
        self._open_again(source)
        if self.current is not None and self.current is not source and self.current.now.playing:
            self.current.pause()
        self.current = source
        self._remember(first, of)
        source.play(things, at, of, shuffle=shuffle)

    def play_all(self, thing: Thing, *, shuffle: bool = False) -> None:
        """Play what is in an album or a playlist, without anybody having opened it."""
        source = self._sources.get(thing.source)
        if source is None:
            return
        if thing.played:
            self.play([thing])
            return

        def done(shelves: list[Shelf]) -> None:
            songs = [t for shelf in shelves for t in shelf.things if t.played]
            if songs:
                self.play(songs, 0, thing, shuffle=shuffle)
            else:
                self.said.emit(self.api.tr("music_nothing_in", title=thing.title))
        source.own.jobs.run_async(source.open, thing, on_done=done, on_error=lambda exc: self.said.emit(self._words(source, exc)))

    def _do(self, what: str, *args) -> None:
        if self.current is not None:
            getattr(self.current, what)(*args)

    def toggle(self) -> None:
        self._held = None
        if self.current is not None and not self.now.playing:
            self._wanted = self.current
            self._open_again(self.current)
        self._do("toggle")

    def next(self) -> None:
        self._do("next")

    def previous(self) -> None:
        self._do("previous")

    def seek(self, seconds: float) -> None:
        self._do("seek", max(0.0, min(seconds, self.now.length or seconds)))

    def set_volume(self, loud: float) -> None:
        self._do("set_volume", max(0.0, min(1.0, loud)))

    def louder(self, way: int) -> None:
        if self.now.volume is not None:
            self.set_volume(round(self.now.volume * 20 + way) / 20)

    def shuffle(self) -> None:
        self._do("set_shuffle", not self.now.shuffle)

    def repeat(self) -> None:
        self._do("set_repeat", {"off": "all", "all": "one"}.get(self.now.repeat or "off", "off"))

    def like(self) -> None:
        now = self.now
        if now.track is not None and now.liked is not None:
            self._do("like", now.track, not now.liked)
            if self.current is not None:
                self.current.now = self.current.now.but(liked=not now.liked)
            self.changed.emit()

    def enqueue(self, thing: Thing) -> None:
        """After what is playing. Where nothing does, it is what plays."""
        source = self._sources.get(thing.source)
        if source is None:
            return
        if source is self.current and source.now.track is not None and source.enqueue(thing):
            self.said.emit(self.api.tr("music_queued", title=thing.title))
        else:
            self.play([thing])

    # ── asking them ──
    def look(self, source: Source, what: str = "home", about: Thing | str | None = None) -> Found:
        """What is there, as far as it is known. It is asked for when it is not, and ``stocked`` says when it has come."""
        key = (source.id, what, about.id if isinstance(about, Thing) else about or "")
        found = self._answers.get(key)
        if found is None:
            while len(self._answers) > 200:
                self._answers.pop(next(iter(self._answers)))
            found = self._answers[key] = self._from_last_time(source, what)
        age = time.monotonic() - found.when
        lasts = FROM_WEB.get(what, KEPT) if isinstance(source, Web) and source.page is None else KEPT
        if not found.busy and source.ready and age > (FAILED if found.trouble else lasts):
            found.busy = True
            args = () if what in ("home", "library") else (about,)
            # In the lane of the extension it is from: a website may take its time, and the covers are not to wait for it.
            source.own.jobs.run_async(getattr(source, what), *args, on_done=lambda shelves: self._answered(key, found, shelves, ""),
                                    on_error=lambda exc: self._answered(key, found, None, self._words(source, exc)))
        return found

    def _from_last_time(self, source: Source, what: str) -> Found:
        kept = self._kept.get(f"{source.id} {what}") if isinstance(source, Web) and what in FROM_WEB else None
        if not kept:
            return Found()
        try:
            shelves = [Shelf(s["title"], [Thing.unpack(t) for t in s["things"]], Thing.unpack(s["more"]) if s.get("more") else None) for s in kept["shelves"]]
            return Found(shelves, when=time.monotonic() - max(0.0, time.time() - float(kept["when"])), asked=True)
        except (KeyError, TypeError, ValueError):
            return Found()

    def _keep_answers(self) -> None:
        self.api.storage.save("answers.json", self._kept)

    def _words(self, source: Source, exc: Exception) -> str:
        if isinstance(exc, Trouble):
            self.api.log.info("%s: %s", source.id, exc)
            return str(exc)
        self.api.log.warning("%s: %r", source.id, exc)
        return self.api.tr("music_unreachable", name=source.name)

    def _answered(self, key: tuple, found: Found, shelves: list[Shelf] | None, trouble: str) -> None:
        if not shiboken6.isValid(self):
            return
        found.busy, found.when, found.trouble, found.asked, found.again = False, -1e9 if found.again else time.monotonic(), trouble, True, False
        if shelves is not None:
            found.shelves = shelves
            if key[1] in FROM_WEB and isinstance(self._sources.get(key[0]), Web):
                self._kept[f"{key[0]} {key[1]}"] = {"when": time.time(), "shelves": [{"title": s.title, "things": [t.pack() for t in s.things[:120]], "more": s.more.pack() if s.more is not None else None} for s in shelves[:14]]}
                self._keep.start()
        self.stocked.emit()

    def _restocked(self, source: Source) -> None:
        for key in [k for k in self._kept if k.partition(" ")[0] == source.id]:
            self._kept[key]["when"] = 0
        for (source_id, _what, _about), found in self._answers.items():
            if source_id == source.id:
                found.when, found.again = -1e9, found.busy
        self.stocked.emit()

    # ── the desktop's own controls ──
    def _speaker(self) -> Source | None:
        """What is played by Playrax itself, and not by a program that is there for the desktop's controls already."""
        return self.current if isinstance(self.current, Web) and self.current.now.track is not None else self.engine.source

    def _voice(self) -> Now | None:
        speaker = self._speaker()
        now = speaker.now if speaker is not None else None
        if now is not None and now.track is not None:
            # As a file, once there is one: not everything that shows it can fetch one from the web.
            art = self.covers.of(now.track) or (now.track.cover if now.track.cover.startswith("http") else "")
            now.track.data["art"] = art
        return now

    def _announce(self) -> None:
        now = self._voice()
        at = now.position if now is not None else 0.0
        self.bus.announce(jumped=abs(at - self._at) > 1.5)
        self._at = at

    def _commanded(self, what: str, value) -> None:
        source = self._speaker()
        if source is None:
            return
        now = source.now
        simple = {"Next": source.next, "Previous": source.previous, "Pause": source.pause, "Stop": source.pause, "Play": source.resume, "PlayPause": source.toggle}
        if what in simple:
            simple[what]()
        elif what == "Seek":
            source.seek(now.position + value / 1e6)
        elif what == "SetPosition":
            source.seek(value / 1e6)
        elif what == "Volume":
            source.set_volume(float(value))
        elif what == "Shuffle":
            source.set_shuffle(bool(value))
        elif what == "LoopStatus":
            source.set_repeat({"None": "off", "Playlist": "all", "Track": "one"}.get(value, "off"))

    # ── games ──
    @property
    def in_game(self) -> bool:
        return bool(self._games)

    @property
    def playing_game(self) -> str:
        """The name of the game that was started last and still runs."""
        return next(reversed(self._games.values()), "")

    def already_running(self, game) -> None:
        """A game that was running before this was. The music is left as it is."""
        self._games[game.id] = str(getattr(game, "name", "") or "")
        self.changed.emit()

    def game_started(self, game) -> None:
        first = not self._games
        self._games[game.id] = str(getattr(game, "name", "") or "")
        self.changed.emit()                              # what is shown over a game wants to know
        how = self.api.config.get("in_games")
        if not first or self.current is None or not self.now.playing:
            return
        if how == "pause":
            self._held = self.current
            self.current.pause()
        elif how == "quiet" and self.now.volume:
            self._hushed = (self.current, self.now.volume)
            self.current.set_volume(self.now.volume * 0.5)

    def game_stopped(self, game) -> None:
        self._games.pop(game.id, None)
        self.changed.emit()
        if self._games:
            return
        held, self._held = self._held, None
        if held is not None and held is self.current and not held.now.playing:
            held.resume()
        hushed, self._hushed = self._hushed, None
        if hushed is not None and hushed[0].now.volume is not None and abs(hushed[0].now.volume - hushed[1] * 0.5) < 0.02:
            hushed[0].set_volume(hushed[1])              # unless somebody has turned it since


__all__ = ["PARTS", "Found", "Hub"]
