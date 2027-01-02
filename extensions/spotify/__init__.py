"""Spotify in Playrax, one of two ways.

In Playrax itself (:class:`SpotifyWeb`)
    Spotify's own web player plays, out of sight, signed in to by whoever has
    an account. Nothing has to be installed. It is what there is for Premium,
    and it plays for a free account as well, with adverts and with Spotify's
    own limits on what can be picked.

Through Spotify's program (:class:`Spotify`)
    The Spotify that is installed goes on playing, with whatever the account
    has, and Playrax shows what is in it and tells it what to play. An add-on
    that Spicetify loads is the connection.

Both have the same things in them: :file:`core.js` is the same in both.
"""

from __future__ import annotations

import time
from collections import Counter
from pathlib import Path

from PySide6.QtCore import QTimer

from playrax.api import Extension, on_gui, require, tr
from playrax.api.run import Progress, Step

from .bridge import Bridge, Refused
from .setup import Setup, end, find_spotify, launching, running

music = require("music")

LIKED = "spotify:collection:tracks"
WINDOW = "spotify"
STARTED = "started.json"
#: How long Spotify may take to be there and connected after it was started, in seconds.
PATIENCE = 45.0
#: When it is looked again whether it is there, after it was to start with Playrax, in seconds. It may have been closed by whatever closes the last one.
AGAIN = (10, 25, 50)
HERE = Path(__file__).parent
#: Which way it plays.
WEB, PROGRAM = "web", "program"


class Catalogue:
    """What both ways have in common: what is asked of Spotify, and what is made of the answers. ``_ask(what, **args)`` is how each asks."""

    _likes: dict[str, bool]

    def _some(self, said: list, names: dict[str, str] | None = None) -> list:
        return [music.Shelf((names or {}).get(s["title"], s["title"]), [self._thing(t) for t in s["things"]]) for s in said or []]

    def home(self):
        return [s for s in self._some(self._ask("home")) if s.things]

    def library(self):
        library = self._ask("library")
        self._count(library)
        mine = [self._thing(t) for t in library["things"]]
        liked = music.Thing(LIKED, "playlist", tr("music_liked"), note=music.songs(library["liked"]), source=self.id)
        out = [music.Shelf(tr("music_playlists"), [*([liked] if library["liked"] else []), *(t for t in mine if t.kind == "playlist")])]
        out += [music.Shelf(tr(title), [t for t in mine if t.kind == kind]) for title, kind in (("music_albums", "album"), ("music_artists", "artist"), ("spotify_shows", "show"))]
        return [s for s in out if s.things]

    #: An empty library is asked for again after so many seconds, one after the other: Spotify may only not have it yet.
    EMPTY = (15, 30, 60, 120)
    _empty = 0

    def _count(self, library: dict) -> None:
        """Write down how much came and which way, never what it is. And where nothing came, ask once more in a while."""
        kinds = Counter(str(t.get("kind")) for t in library["things"])
        self.own.log.info("Spotify's library: %s; from %s%s", ", ".join(f"{n} {k}" for k, n in sorted(kinds.items())) or "nothing",
                          library.get("from") or {}, f"; not from {library['wrong']}" if library.get("wrong") else "")
        if kinds:
            self._empty = 0
        elif self._empty < len(self.EMPTY):
            wait, self._empty = self.EMPTY[self._empty], self._empty + 1
            on_gui(lambda: QTimer.singleShot(wait * 1000, self, lambda: self.stocked.emit() if self.ready else None))

    def open(self, thing):
        names = {"top": tr("spotify_top"), "albums": tr("music_albums"), "singles": tr("spotify_singles")}
        found = self._some(self._ask("open", uri=thing.id), names)
        self._ask_likes([t.id for s in found for t in s.things if t.kind == "track"])
        return found

    def search(self, words: str):
        names = {"track": tr("music_all_songs"), "album": tr("music_albums"), "artist": tr("music_artists"), "playlist": tr("music_playlists"), "show": tr("spotify_shows")}
        found = self._some(self._ask("search", words=words), names)
        self._ask_likes([t.id for s in found for t in s.things if t.kind == "track"])
        return found

    def _ask_likes(self, uris: list[str]) -> None:
        wanted = [u for u in dict.fromkeys(uris) if u not in self._likes][:500]
        if not wanted or not self.known:
            return
        try:
            self._likes.update(zip(wanted, map(bool, self._ask("liked", uris=wanted)), strict=False))
        except (music.Trouble, TypeError) as exc:
            self.own.log.info("what is liked is not known: %s", exc)

    @staticmethod
    def _order(things, at: int, of, shuffle: bool) -> dict:
        """What Spotify is told to play something with."""
        track = things[at] if things and at < len(things) else None
        args = {"uri": track.id if track is not None else of.id}
        if of is not None and of.id.startswith("spotify:") and track is not None:
            args.update(of=of.id, uid=track.data.get("uid") or "")
        if shuffle:
            args["shuffle"] = True
        return args

    def can_like(self, thing) -> bool:
        return self.known and thing.kind == "track" and thing.id.startswith("spotify:track:")


class SpotifyWeb(Catalogue, music.Web):
    """Spotify's web player, out of sight."""

    id, name, icon, order, letter, colour = "spotify", "Spotify", "music", 10, "S", "#1a9e4b"
    site = "https://open.spotify.com/"
    login = "https://accounts.spotify.com/login?continue=https%3A%2F%2Fopen.spotify.com%2F"
    needs, protected = "free", True
    plays_alone = False

    def __init__(self, hub, ext):
        super().__init__(hub, ext.api)
        self.ext = ext
        self.plan = str((ext.api.storage.load("plan.json", {}) or {}).get("plan") or "")         # "premium", "free" or what else Spotify calls it
        hub.others.claimed.add("spotify")

    @property
    def about(self) -> str:
        return tr("spotify_web_free" if self.signed_in and self.plan and self.plan != "premium" else "spotify_web_premium" if self.signed_in and self.plan else "spotify_web_about")

    @property
    def known(self) -> bool:
        return self.signed_in

    @property
    def ready(self) -> bool:
        """Without an account there is only what anybody can look at, and none of it plays."""
        return self.signed_in

    def words(self) -> str:
        return (HERE / "web.js").read_text(encoding="utf-8").replace("/*CORE*/", (HERE / "core.js").read_text(encoding="utf-8"))

    def settings(self, parent=None):
        from .page import SpotifySettings
        return SpotifySettings(self.ext, parent)

    def ways(self):
        return super().ways() if self.signed_in else [(tr("spotify_choose"), "user", self.ext.choose)]

    def come_in(self) -> None:
        self.ext.choose()

    def _said(self, said: dict) -> None:
        if "plan" in said:
            self.plan = str(said["plan"] or "")
            self.own.storage.save("plan.json", {"plan": self.plan})
            self.stocked.emit()
        elif said.get("stocked"):
            self.stocked.emit()
        else:
            super()._said(said)

    def _ask(self, what: str, **args):
        return self.ask(what, **args)

    def _send_play(self, things, at, of, shuffle) -> None:
        self.tell("play", **self._order(things, at, of, shuffle))

    def like(self, thing, on) -> None:
        self._likes[thing.id] = on
        self.tell("like", uri=thing.id, on=on)

    def enqueue(self, thing) -> bool:
        if self.now.track is None:
            return False
        self.tell("enqueue", uri=thing.id)
        return True

    def close(self) -> None:
        self.hub.others.claimed.discard("spotify")
        super().close()



class Spotify(Catalogue, music.Remote):
    """The Spotify that is installed."""

    id, name, icon, order, letter, colour = "spotify", "Spotify", "music", 10, "S", "#1a9e4b"

    def __init__(self, hub, ext):
        super().__init__(hub)
        self.own = ext.api
        self.ext, self.bridge, self.setup = ext, ext.bridge, ext.setup
        self.about = tr("spotify_about")
        self._up: list = []
        self._likes: dict[str, bool] = {}
        self._starting = -1e9
        self._program = find_spotify()
        hub.others.claimed.add("spotify")
        hub.bus.changed.connect(self._seen)
        hub.bus.gone.connect(self._seen)
        self.bridge.joined.connect(self._joined)
        self.bridge.left.connect(self._left)
        self.bridge.now.connect(self._playing)
        self.bridge.stocked.connect(self.stocked)
        self.bridge.failed.connect(self._failed)

    # ── how it stands ──
    @property
    def player(self):
        return next((p for p in self.bus.players.values() if p.key == "spotify"), None)

    @property
    def ready(self) -> bool:
        return self.bridge.connected

    known = ready
    accounts = True

    @property
    def who_is(self) -> str:
        return tr("spotify_connected") if self.ready or self.ext.put else ""

    def come_in(self) -> None:
        self.ext.choose()

    @property
    def running(self) -> bool:
        return self.player is not None or self.bridge.connected

    def settings(self, parent=None):
        from .page import SpotifySettings
        return SpotifySettings(self.ext, parent)

    @property
    def starting(self) -> bool:
        return time.monotonic() - self._starting < PATIENCE and not self.ready

    @property
    def waiting(self) -> str:
        if self._program is None:
            return tr("spotify_none")
        if self._program.fixed:
            return tr(f"spotify_need_{self._program.kind}")
        if self.ext.working:
            return tr("spotify_working")
        if self.starting:
            return tr("spotify_starting")
        if self.ext.put:
            return tr("spotify_off") if not self.running else tr("spotify_other")
        return tr("spotify_again_text") if self.setup.was_put else tr("spotify_connect_text")

    def ways(self):
        ext = self.ext
        if self._program is None or self._program.fixed:
            return [(tr("spotify_choose"), "user", ext.choose), (tr("spotify_get"), "external", lambda: self.api.ui.open_url("https://www.spotify.com/download/linux/"))]
        if ext.working or self.starting:
            return []
        if not ext.put:
            return [(tr("spotify_again"), "link", ext.connect)] if self.setup.was_put else [(tr("spotify_choose"), "user", ext.choose)]
        if self.running:
            return [(tr("spotify_restart"), "refresh", ext.restart)]
        return [(tr("spotify_start"), "play", self.start)]

    def looked_at(self) -> None:
        if not self.ready and not self.starting:
            self._program = find_spotify()
            self.ext.look()

    def start(self) -> None:
        """Start Spotify, out of the way where the desktop can do that."""
        self._program = find_spotify()
        if self._program is None:
            return
        self._starting = time.monotonic()
        if not self.api.process.run_aside(list(self._program.cmd), WINDOW, seconds=PATIENCE):
            self._starting = -1e9
        else:
            self.ext.mine(True)
        QTimer.singleShot(round(PATIENCE * 1000) + 200, self._late)
        self.stocked.emit()

    def _late(self) -> None:
        if not self.ready:
            self.ext.look()
            self.stocked.emit()

    # ── what Spotify says ──
    def _joined(self) -> None:
        self._starting = -1e9
        self.ext.note()
        self.found()
        if self.bridge.version != self.api.version:
            self.ext.renew()
        self.stocked.emit()

    def _left(self) -> None:
        self._up = []
        self._take()                                     # what the desktop still knows of it, or nothing
        self.stocked.emit()

    def _seen(self, bus: str) -> None:
        player = self.bus.players.get(bus)
        if self.bridge.connected or player is not None and player.key != "spotify":
            return
        self._take()
        self.stocked.emit()
        if player is not None:
            QTimer.singleShot(20000, self._lost_it)

    def _lost_it(self) -> None:
        """Spotify runs, was connected once, and does not come: an update has put its files back."""
        if self.player is not None and not self.ready and self.setup.was_put:
            self.ext.look(then=lambda put: None if put or self.ext.working else self.lost(tr("spotify_again_text")))

    def check(self) -> None:
        """An update of Spotify takes the connection out again, and nobody would know before they want to hear something."""
        if self._program is not None and self.setup.was_put:
            self.ext.look(then=lambda put: None if put or self.ready or self.ext.working else self.lost(tr("spotify_again_text")))

    def _thing(self, said: dict):
        return music.Thing.unpack({**said, "source": self.id})

    def _playing(self, said: dict) -> None:
        track = self._thing(said["track"]) if said.get("track") else None
        if track is not None and said.get("liked") is not None:
            self._likes[track.id] = bool(said["liked"])
        self._up = [self._thing(t) for t in said.get("up") or []]
        volume = said.get("volume")
        self.now = music.Now(track, bool(said.get("playing")), float(said.get("at") or 0), length=float(said.get("length") or 0), shuffle=said.get("shuffle"), repeat=said.get("repeat"),
                             volume=float(volume) if volume is not None else None, liked=said.get("liked"), of=str(said.get("of") or ""), seeks=bool(said.get("seeks", True)),
                             skips=bool(said.get("next", True)), returns=bool(said.get("previous", True)), advert=bool(said.get("advert")), loading=bool(said.get("loading")))
        self.changed.emit()

    def _failed(self, what: str, said: str) -> None:
        self.api.log.warning("Spotify could not %s: %s", what, said)
        self.hub.said.emit(tr("spotify_failed"))

    # ── asking ──
    def _ask(self, what: str, **args):
        try:
            return self.bridge.ask(what, **args)
        except Refused as exc:
            self.api.log.warning("Spotify did not answer %s: %s", what, exc)
            raise music.Trouble(tr("spotify_no_answer")) from exc

    # ── telling. Without the connection what the desktop knows has to do ──
    def play(self, things, at=0, of=None, *, shuffle=False) -> None:
        self.bridge.tell("play", **self._order(things, at, of, shuffle))

    def pause(self) -> None:
        self.bridge.tell("pause") if self.ready else super().pause()

    def resume(self) -> None:
        self.bridge.tell("resume") if self.ready else super().resume()

    def next(self) -> None:
        self.bridge.tell("next") if self.ready else super().next()

    def previous(self) -> None:
        self.bridge.tell("previous") if self.ready else super().previous()

    def seek(self, seconds) -> None:
        if not self.ready:
            super().seek(seconds)
            return
        self.bridge.tell("seek", to=seconds)
        self._at_once(at=seconds)

    def set_volume(self, loud) -> None:
        if not self.ready:
            super().set_volume(loud)
            return
        self.bridge.tell("volume", to=loud)
        self._at_once(volume=loud)

    def set_shuffle(self, on) -> None:
        self.bridge.tell("shuffle", on=on) if self.ready else super().set_shuffle(on)

    def set_repeat(self, how) -> None:
        self.bridge.tell("repeat", how=how) if self.ready else super().set_repeat(how)

    def _at_once(self, **changes) -> None:
        """Shown before Spotify has said that it is so."""
        self.now = self.now.but(**changes)
        self.changed.emit()

    def liked(self, thing):
        return self._likes.get(thing.id)

    def like(self, thing, on) -> None:
        self._likes[thing.id] = on
        self.bridge.tell("like", uri=thing.id, on=on)

    def enqueue(self, thing) -> bool:
        if not self.ready:
            return False
        self.bridge.tell("enqueue", uri=thing.id)
        return True

    def upcoming(self):
        return list(self._up)

    def jump(self, i) -> None:
        self.bridge.tell("jump", i=i)


class SpotifyExtension(Extension):
    def activate(self) -> None:
        self.setup = Setup(self.api)
        self.bridge = Bridge(self.setup.mine, self.setup.theirs, self.log)
        self.put = False                                 # whether Spotify has what is needed, as far as was looked
        self.working = False
        # Whether it was Playrax that started the Spotify that runs, also when that was a Playrax before this one.
        kept = self.api.storage.load(STARTED, {}) or {}
        self.began_it = bool(kept) and running().get(kept.get("pid")) == kept.get("since")
        self.source: Spotify | SpotifyWeb | None = None
        self._listens = False
        self._left_alone = False                         # somebody has closed it, or asked for its window

        def make(hub):
            self.source = Spotify(hub, self) if self.through == PROGRAM else SpotifyWeb(hub, self)
            return self.source
        self._make = make
        if self.through == PROGRAM:
            self._listen()
        music.add(make)
        self.api.ui.settings_page("Spotify", lambda parent: self.source.settings(parent), icon=self.api.ui.mark(Spotify.letter, Spotify.colour), id="spotify")
        self.api.events.on("app_started", self._began)
        if self.through == PROGRAM:
            self.look()

    def deactivate(self) -> None:
        self._let_go()
        self.bridge.close()
        music.remove("spotify", self._make)

    # ── which way it plays ──
    @property
    def through(self) -> str:
        """In Playrax itself, unless somebody chose otherwise, or had the program connected before there was a choice."""
        chosen = self.config.get("through")
        return chosen if chosen in (WEB, PROGRAM) else PROGRAM if self.setup.was_put else WEB

    def go_through(self, way: str) -> None:
        self.api.ui.withdraw("ways")
        if way == self.through and self.config.get("through") == way:
            return
        same = way == self.through
        self.config.set("through", way)
        if same:
            return
        self._let_go()
        music.remove("spotify", self._make)
        if way == PROGRAM:
            self._listen()
        music.add(self._make)
        if way == PROGRAM:
            self.look()
        self._changed()

    def choose(self) -> None:
        """Ask which way, with what each is good for."""
        from .choose import Choose
        Choose(self, self.api.window).exec()

    def _listen(self) -> None:
        if not self._listens:
            self._listens = self.bridge.listen()

    def _let_go(self) -> None:
        """Of Spotify's program: nobody would find its window, and it would go on playing."""
        source = self.source
        if isinstance(source, Spotify):
            for signal, slot in ((source.bus.changed, source._seen), (source.bus.gone, source._seen)):
                signal.disconnect(slot)
            for signal in (self.bridge.joined, self.bridge.left, self.bridge.now, self.bridge.stocked, self.bridge.failed):
                signal.disconnect()
            source.hub.others.claimed.discard("spotify")
        if self.began_it:
            end(running())
            self.mine(False)
        if source is not None:
            source.found()

    def _began(self) -> None:
        if self.through == PROGRAM and self.config.get("through") is None:
            self.api.ui.notice("ways", tr("spotify_ways_new"), tr("spotify_ways_new_text"), action=(tr("spotify_ways_look"), self._look_at_ways), standing=True)
        if self.config.get("with_playrax") and self.through == PROGRAM:
            self._start_with_playrax()

    def _start_with_playrax(self, turn: int = 0) -> None:
        """Start Spotify, unless it runs. Whether it does is looked up first: this early the desktop has not said yet who plays anything.

        And it is looked again a few times. Right after Playrax was restarted the Spotify of before may only just be closing, and
        at the start of the desktop there may be no network yet, without which its launcher gives up."""
        def look() -> tuple[bool, bool, bool]:
            put = self.setup.loaded()
            runs = bool(running()) or launching()
            if not put and not runs and self.setup.was_put and not self.working:
                try:                                     # an update of Spotify has taken the connection out. It was wanted, so it is put back
                    self.setup.put_in(Progress())
                    put = True
                except Exception as exc:                 # noqa: BLE001 – it starts all the same, and says itself what is missing
                    self.log.info("the connection was not put back: %s", exc)
            return put, runs, bool(running()) or launching()

        def found(said: tuple[bool, bool, bool]) -> None:
            self.put, _was, runs = said
            self._changed()
            source = self.source
            if not isinstance(source, Spotify) or not self.config.get("with_playrax") or self._left_alone:
                return
            if not runs and not source.running:
                if turn:
                    self.log.info("Spotify is not there, starting it again")
                source.start()
            if turn < len(AGAIN):
                QTimer.singleShot(AGAIN[turn] * 1000, source, lambda: self._start_with_playrax(turn + 1))
        self.api.jobs.run_async(look, on_done=found)

    def _look_at_ways(self) -> None:
        self.api.ui.withdraw("ways")
        self.api.ui.open_settings("ext:spotify:spotify")

    def mine(self, yes: bool) -> None:
        """Whether the Spotify that runs is Playrax's to close."""
        self.began_it = yes
        if not yes and self.api.storage.load(STARTED, {}):
            self.api.storage.save(STARTED, {})

    def note(self) -> None:
        """Write down which one it is, for the Playrax after one that did not get to close it."""
        pid, since = next(iter(running().items()), (0, ""))
        if self.began_it and pid:
            self.api.storage.save(STARTED, {"pid": pid, "since": since})

    def look(self, then=None) -> None:
        """Find out whether Spotify has the add-on. It is on the disk, so not here."""
        def done(put: bool) -> None:
            if put != self.put:
                self.put = put
                self._changed()
            if then is not None:
                then(put)
        self.api.jobs.run_async(self.setup.loaded, on_done=done)

    def _changed(self) -> None:
        if self.source is not None:
            self.source.stocked.emit()

    # ── connecting ──
    def connect(self) -> None:
        """Say what is going to happen, and then have it done."""
        have = bool(self.setup.spicetify())
        words = tr("spotify_warning" if have else "spotify_warning_fetch")
        if not self.setup.was_put and not self.api.ui.confirm(tr("spotify_warning_title"), words, ok_text=tr("spotify_connect")):
            return
        steps = [] if have else [Step(tr("spotify_step_fetch"), self.setup.fetch)]
        steps.append(Step(tr("spotify_step_put"), self.setup.put_in))
        self._work(steps, self._connected)

    def renew(self) -> None:
        """This extension was updated, and Spotify has the add-on of the one before. It gets the new one as it starts the next time."""
        if self.setup.was_put and not self.working:
            self.api.jobs.run_async(self.setup.put_in, Progress(), on_done=lambda _n: self.look(), on_error=lambda exc: self.log.info("the add-on was not renewed: %s", exc))

    def disconnect(self) -> None:
        self._work([Step(tr("spotify_step_out"), self.setup.take_out)], lambda: self.restart(only_if_running=True))

    def _work(self, steps: list[Step], then) -> None:
        if self.working:
            return
        self.working = True
        self._changed()

        def ended(message: str = "") -> None:
            self.working = False
            self.look(then=lambda _put: self._changed())
            if message:
                self.api.ui.alert("Spotify", message, kind="error")

        def good(*_) -> None:
            ended()
            then()
        if not self.api.jobs.start_task("spotify:setup", "Spotify", steps, on_success=good, on_error=lambda exc: ended(str(exc))):
            ended()

    def _connected(self) -> None:
        self.put = True
        self.restart()

    # ── Spotify's program ──
    def quit(self) -> None:
        """Close Spotify, for somebody who cannot see its window."""
        self._left_alone = True
        self.mine(False)
        self.api.jobs.run_async(lambda: end(running()), on_done=lambda _n: self._changed())

    def restart(self, only_if_running: bool = False) -> None:
        """What Spotify has loaded it only loads as it starts."""
        source = self.source
        if source is None or only_if_running and not source.running:
            return
        self.api.jobs.run_async(lambda: end(running(), 8), on_done=lambda _n: source.start())

    def show(self) -> None:
        """Bring Spotify's own window up."""
        source = self.source
        self._left_alone = True
        self.mine(False)                                 # it can be seen now, and is closed by whoever sees it
        if not self.api.process.show_window(WINDOW) and source is not None and source.player is not None:
            source.bus.bring_up(source.player)


__all__ = ["PROGRAM", "WEB", "Spotify", "SpotifyExtension", "SpotifyWeb"]
