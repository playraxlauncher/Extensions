"""Spotify in Playrax, through the Spotify that is installed.

No Premium and no key are needed for it: Spotify's own program goes on
playing, with whatever the account has – adverts and all – and Playrax shows
what is in it and tells it what to play. Without the connection it can still
be seen and paused, over MPRIS, like any other player.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QTimer

from playrax.api import Extension, require, tr
from playrax.api.run import Progress, Step

from .bridge import Bridge, Refused
from .setup import Setup, end, find_spotify, running

music = require("music")

LIKED = "spotify:collection:tracks"
WINDOW = "spotify"
STARTED = "started.json"
#: How long Spotify may take to be there and connected after it was started, in seconds.
PATIENCE = 45.0


class Spotify(music.Remote):
    id, name, icon, order = "spotify", "Spotify", "music", 10

    def __init__(self, hub, ext):
        super().__init__(hub)
        self.ext, self.bridge, self.setup = ext, ext.bridge, ext.setup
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

    @property
    def running(self) -> bool:
        return self.player is not None or self.bridge.connected

    @property
    def starting(self) -> bool:
        return time.monotonic() - self._starting < PATIENCE and not self.ready

    @property
    def waiting(self) -> str:
        if self._program is None:
            return tr("spotify_none")
        if self.ext.working:
            return tr("spotify_working")
        if self.starting:
            return tr("spotify_starting")
        if self.ext.put:
            return tr("spotify_off") if not self.running else tr("spotify_other")
        return tr("spotify_again_text") if self.setup.was_put else tr("spotify_connect_text")

    def ways(self):
        ext = self.ext
        if self._program is None:
            return [(tr("spotify_get"), "external", lambda: self.api.ui.open_url("https://www.spotify.com/download/linux/"))]
        if ext.working or self.starting:
            return []
        if not ext.put:
            return [(tr("spotify_again") if self.setup.was_put else tr("spotify_connect"), "link", ext.connect)]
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
        self.api.ui.withdraw("lost")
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
            self.ext.look(then=lambda put: None if put else self.api.ui.notice("lost", tr("spotify_lost"), tr("spotify_again_text"), action=(tr("spotify_again"), self.ext.connect), standing=True))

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
                             skips=bool(said.get("next", True)), returns=bool(said.get("previous", True)), advert=bool(said.get("advert")))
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

    def _shelves(self, said: list, names: dict[str, str] | None = None) -> list:
        return [music.Shelf((names or {}).get(s["title"], s["title"]), [self._thing(t) for t in s["things"]]) for s in said]

    def home(self):
        library = self._ask("library")
        mine = [self._thing(t) for t in library["things"]]
        liked = music.Thing(LIKED, "playlist", tr("music_liked"), note=music.songs(library["liked"]), source=self.id)
        out = [music.Shelf(tr("music_playlists"), [*([liked] if library["liked"] else []), *(t for t in mine if t.kind == "playlist")])]
        out += [music.Shelf(tr(title), [t for t in mine if t.kind == kind]) for title, kind in (("music_albums", "album"), ("music_artists", "artist"), ("spotify_shows", "show"))]
        try:
            out += self._shelves(self._ask("home"))
        except music.Trouble:                            # what is somebody's own is shown all the same
            pass
        return [s for s in out if s.things]

    def open(self, thing):
        names = {"top": tr("spotify_top"), "albums": tr("music_albums"), "singles": tr("spotify_singles")}
        found = self._shelves(self._ask("open", uri=thing.id), names)
        self._ask_likes([t.id for s in found for t in s.things if t.kind == "track"])
        return found

    def search(self, words: str):
        names = {"track": tr("music_all_songs"), "album": tr("music_albums"), "artist": tr("music_artists"), "playlist": tr("music_playlists"), "show": tr("spotify_shows")}
        found = self._shelves(self._ask("search", words=words), names)
        self._ask_likes([t.id for s in found for t in s.things if t.kind == "track"])
        return found

    def _ask_likes(self, uris: list[str]) -> None:
        wanted = [u for u in dict.fromkeys(uris) if u not in self._likes][:500]
        if wanted:
            try:
                self._likes.update(zip(wanted, map(bool, self.bridge.ask("liked", uris=wanted, patience=8)), strict=False))
            except (Refused, TypeError) as exc:
                self.api.log.info("what is liked is not known: %s", exc)

    # ── telling. Without the connection what the desktop knows has to do ──
    def play(self, things, at=0, of=None, *, shuffle=False) -> None:
        track = things[at] if things and at < len(things) else None
        whole = of is not None and of.id.startswith("spotify:")
        args = {"uri": track.id if track is not None else of.id}
        if whole and track is not None:
            args.update(of=of.id, uid=track.data.get("uid") or "")
        if shuffle:
            args["shuffle"] = True
        self.bridge.tell("play", **args)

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

    def can_like(self, thing) -> bool:
        return self.ready and thing.kind == "track" and thing.id.startswith("spotify:track:")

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
        self.bridge.listen()
        self.put = False                                 # whether Spotify has what is needed, as far as was looked
        self.working = False
        # Whether it was Playrax that started the Spotify that runs, also when that was a Playrax before this one.
        kept = self.api.storage.load(STARTED, {}) or {}
        self.began_it = bool(kept) and running().get(kept.get("pid")) == kept.get("since")
        self.source: Spotify | None = None

        def make(hub):
            self.source = Spotify(hub, self)
            return self.source
        self._make = make
        music.add(make)
        self.api.ui.settings_page("Spotify", self._settings, icon="music", id="spotify")
        self.look()
        if self.config.get("with_playrax"):
            self.api.events.on("app_started", lambda: self.source.start() if self.source is not None and self.put and not self.source.running else None)

    def deactivate(self) -> None:
        source = self.source
        if source is not None:
            for signal, slot in ((source.bus.changed, source._seen), (source.bus.gone, source._seen)):
                signal.disconnect(slot)
            source.hub.others.claimed.discard("spotify")
        if self.began_it:                                # nobody would find its window, and it would go on playing
            end(running())
            self.mine(False)
        self.bridge.close()
        music.remove("spotify", self._make)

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
        self.mine(False)                                 # it can be seen now, and is closed by whoever sees it
        if not self.api.process.show_window(WINDOW) and source is not None and source.player is not None:
            source.bus.bring_up(source.player)

    def _settings(self, parent):
        from .page import SpotifySettings
        return SpotifySettings(self, parent)


__all__ = ["Spotify", "SpotifyExtension"]
