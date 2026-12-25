"""When what is playing is shown over a game, and what of it: the side of :mod:`.overlay` that is in Playrax."""

from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer

from playrax.api import tr

from .overlay import PARTS

#: Everything there is to choose, and what it is to begin with.
USUAL = {"over_on": False, "over_when": "always", "over_seconds": 7, "over_where": "games", "over_paused": "show", "over_look": "card", "over_at": "top-right", "over_x": 24, "over_y": 24, "over_size": 100, "over_solid": 84,
         "over_glass": True, "over_round": 60, "over_colours": "cover", "over_parts": ["cover", "by", "bar", "times"], "over_screen": ""}
#: How long it is shown for somebody who only wants to see it, in seconds.
TRIED = 8.0


class Over(QObject):
    def __init__(self, extension):
        super().__init__()
        self.ext, self.hub, self.config = extension, extension.hub, extension.config
        self.layer = extension.api.ui.screen_layer("overlay.py:NowPlaying")
        self._song, self._since = "", -1e9               # which one it is, and since when
        self._tried = -1e9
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

    def try_it(self) -> None:
        """Show it now, whatever is going on, for somebody who is choosing how it looks."""
        self._tried = time.monotonic()
        self.refresh()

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
            return {"song": None}
        up = hub.current.upcoming()[:1] if hub.current is not None else []
        tint = self.ext.pictures.tint(track)
        return {"song": f"{track.source} {track.id}", "title": tr("music_advert") if now.advert else track.title, "by": track.by, "album": track.album, "source": hub.current.name if hub.current is not None else "",
                "cover_": hub.covers.of(track), "tint": tint.name() if tint is not None else "", "playing": now.playing, "loading": now.loading, "length": round(now.length, 1),
                "next": "  ·  ".join(filter(None, (up[0].title, up[0].by))) if up else ""}

    def wanted(self, song: str | None) -> bool:
        now, at = self.hub.now, time.monotonic()
        if song is None:
            return False
        if at - self._tried < TRIED:
            return True
        if not self.on or self._menu or self.get("over_where") == "games" and not self.hub.in_game:
            return False
        if not now.playing and self.get("over_paused") == "hide":
            return False
        return self.get("over_when") == "always" or at - self._since < float(self.get("over_seconds"))

    def refresh(self) -> None:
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
        said = {**about, **self.look(), "show": show, "stay": self.hub.in_game}         # a game waits whenever it comes or goes, so it only goes out of sight
        if self.get("over_screen"):
            said["screen"] = self.get("over_screen")
        at = now.position
        expected = self._at + (time.monotonic() - self._when if self._last.get("playing") and not self._last.get("loading") else 0.0) if self._last else -1e9
        if said != self._last or abs(at - expected) > 0.8:
            self._last, self._at, self._when = said, at, time.monotonic()
            if show or self.layer.running:
                self.layer.tell(at_=at, when=time.time(), anew=fresh, **said)
        ends = [end for end in (self._tried + TRIED, self._since + float(self.get("over_seconds")) if self.get("over_when") == "songs" else 0.0) if end > time.monotonic()]
        if ends:
            self._late.start(round((min(ends) - time.monotonic()) * 1000) + 30)

    _when = 0.0


__all__ = ["Over", "USUAL"]
