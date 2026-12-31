"""When what is playing is shown over a game, and what of it: the side of :mod:`.overlay` that is in Playrax."""

from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer, Signal

from playrax.api import tr

from .overlay import PARTS

#: Everything there is to choose, and what it is to begin with.
USUAL = {"over_on": False, "over_when": "always", "over_seconds": 7, "over_where": "games", "over_paused": "show", "over_look": "card", "over_at": "top-right", "over_x": 24, "over_y": 24, "over_size": 100, "over_solid": 84,
         "over_glass": True, "over_round": 60, "over_colours": "cover", "over_parts": ["cover", "by", "bar", "times"], "over_screen": ""}
#: How long after a page in console mode was read the last time it counts as left, in seconds. An open one is read about once a second.
LEFT = 3.0
#: What stands in for a song where nothing plays.
SAMPLE = {"song": "one", "title": "Midnight Drive", "by": "The Night Shift", "album": "Neon Roads", "source": "Spotify", "cover_": "", "tint": "#7a4fd0", "playing": True, "loading": False, "length": 214.0, "next": "Afterglow  ·  The Night Shift"}


class Over(QObject):
    #: Whether it is shown for somebody who is choosing how it looks.
    tried = Signal(bool)

    def __init__(self, extension):
        super().__init__()
        self.ext, self.hub, self.config = extension, extension.hub, extension.config
        self.layer = extension.api.ui.screen_layer("overlay.py:NowPlaying")
        self._song, self._since = "", -1e9               # which one it is, and since when
        self.trying = False                              # it is shown for somebody who is choosing how it looks, until they have seen enough
        self._until = 0.0                                # and at the latest until then, where nobody can say that they have gone
        self._menu = False                               # the home menu lies over the game, and has the music in it
        self._last: dict = {}
        self._at = 0.0
        if self.config.get("say_songs") and self.config.get("over_on") is None:         # what there was before this
            self.config.update({"over_on": True, "over_when": "songs"})
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(50)
        self._soon.timeout.connect(self.refresh)
        self._late = QTimer(self)                        # for what is only shown for a while
        self._late.setSingleShot(True)
        self._late.timeout.connect(self.refresh)
        self.hub.changed.connect(self._soon.start)
        self.hub.covers.came.connect(self._soon.start)
        events = extension.api.events
        events.on("game_started", lambda *_: self._soon.start())
        events.on("game_stopped", lambda *_: self._soon.start())
        events.on("home_menu", self._menu_is)
        self.config.on_change(lambda _values, changed: self._soon.start() if any(key.startswith("over_") for key in changed) else None)

    def close(self) -> None:
        self._soon.stop()
        self._late.stop()
        self.layer.close()

    def get(self, key: str):
        found = self.config.get(key)
        return USUAL[key] if found is None else found

    @property
    def on(self) -> bool:
        return bool(self.get("over_on"))

    def switch(self) -> None:
        self.config.set("over_on", not self.on)

    def try_it(self, on: bool | None = None, *, lasts: float = 0.0) -> None:
        """Show it now, whatever is going on, for somebody who is choosing how it looks, and take it away again the next time.

        ``lasts`` is for a page that cannot say when it is closed: it asks again and again with :meth:`still_trying`."""
        on = not self.trying if on is None else bool(on)
        self._until = time.monotonic() + lasts if on and lasts else 0.0
        if on != self.trying:
            self.trying = on
            self.tried.emit(on)
        self.refresh()

    def still_trying(self) -> None:
        """The page it was asked for on is still open."""
        if self.trying and self._until:
            self._until = time.monotonic() + LEFT

    def _menu_is(self, there) -> None:
        self._menu = bool(there)
        self._soon.start()

    # ── what it says ──
    def look(self) -> dict:
        """How it is to look, and nothing about what is playing."""
        return {"at": self.get("over_at"), "margin": [self.get("over_x"), self.get("over_y")], "look": self.get("over_look"), "size": self.get("over_size"), "solid": self.get("over_solid"), "glass": bool(self.get("over_glass")),
                "round": self.get("over_round"), "colours_of": self.get("over_colours"), "parts": [p for p in PARTS if p in self.get("over_parts")], "next_word": tr("music_over_next")}

    def about(self) -> dict:
        """What is playing."""
        hub, now = self.hub, self.hub.now
        track = now.track
        if track is None:
            return dict(SAMPLE) if self.trying else {"song": None}
        up = hub.current.upcoming()[:1] if hub.current is not None else []
        tint = self.ext.pictures.tint(track)
        return {"song": f"{track.source} {track.id} {track.data.get('song', '')}".strip(), "title": tr("music_advert") if now.advert else track.title, "by": track.by, "album": track.album, "source": hub.current.name if hub.current is not None else "",
                "cover_": hub.covers.of(track), "tint": tint.name() if tint is not None else "", "playing": now.playing, "loading": now.loading, "length": round(now.length, 1),
                "next": "  ·  ".join(filter(None, (up[0].title, up[0].by))) if up else ""}

    def wanted(self, song: str | None) -> bool:
        now, at = self.hub.now, time.monotonic()
        if song is None:
            return False
        if self.trying:
            return True
        if not self.on or self._menu or self.get("over_where") == "games" and not self.hub.in_game:
            return False
        if not now.playing and self.get("over_paused") == "hide":
            return False
        return self.get("over_when") == "always" or at - self._since < float(self.get("over_seconds"))

    def refresh(self) -> None:
        if self.trying and self._until and time.monotonic() > self._until:
            self.trying = False
            self.tried.emit(False)
        about = self.about()
        song, now = about["song"], self.hub.now
        fresh = song is not None and song != self._song and (now.playing and not now.loading)
        if fresh:
            self._song, self._since = song, time.monotonic()
        show = self.wanted(song)
        if song is None:                                 # what was there goes as it was, and not empty
            if self._last.get("show") or self._last.get("stay") and not self.hub.in_game:
                self._last = {**self._last, "show": False}
                self.layer.tell(show=False, stay=self.hub.in_game)
            return
        said = {**about, **self.look(), "show": show, "stay": self.hub.in_game, "anywhere": self.trying or self.get("over_where") != "games"}         # a game waits whenever it comes or goes, so it only goes out of sight
        if self.get("over_screen"):
            said["screen"] = self.get("over_screen")
        at = now.position if now.track is not None else self._at
        expected = self._at + (time.monotonic() - self._when if self._last.get("playing") and not self._last.get("loading") and now.track is not None else 0.0) if self._last else -1e9
        if said != self._last or abs(at - expected) > 0.8:
            self._last, self._at, self._when = said, at, time.monotonic()
            if show or self.layer.running:
                self.layer.tell(at_=at, when=time.time(), anew=fresh, **said)
        ends = [end for end in (self._until, self._since + float(self.get("over_seconds")) if self.get("over_when") == "songs" else 0.0) if end > time.monotonic()]
        if ends:
            self._late.start(round((min(ends) - time.monotonic()) * 1000) + 30)

    _when = 0.0


__all__ = ["LEFT", "Over", "SAMPLE", "USUAL"]
