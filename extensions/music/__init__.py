"""Music in Playrax: in the window, in console mode and on the menu over a game.

What is on this computer and radio stations are in here. Spotify, Navidrome
and Jellyfin are extensions of their own, and bring a source each::

    from playrax.api import require
    music = require("music")

    class Mine(music.Streamed):
        id, name = "mine", "My server"
        def home(self): return [music.Shelf("Albums", [...])]
        def address(self, thing): return "https://…"

    music.add(Mine)

:class:`~.source.Source` says what there is to fill in. A source that Playrax
plays itself is a :class:`~.source.Streamed`, and only says where a song is.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QTimer

from playrax.api import Extension, tr

from .console import Console
from .hub import Hub
from .local import Local
from .model import Now, Shelf, Thing, clock, songs
from .mpris import Player, Remote
from .radio import Radio
from .server import Server, ServerSettings, addresses
from .source import Source, Streamed, Trouble
from .web import SERVICES, Web, prepare

_running: "Music | None" = None
_waiting: list[Callable[[Hub], Source]] = []


def add(make: Callable[[Hub], Source]) -> None:
    """Bring a source along. ``make`` is given the hub, now or as soon as there is one."""
    _waiting.append(make)
    if _running is not None:
        _running.hub.add(make(_running.hub))


def remove(source_id: str, make: Callable[[Hub], Source]) -> None:
    if make in _waiting:
        _waiting.remove(make)
    if _running is not None:
        _running.hub.remove(source_id)


class Music(Extension):
    def activate(self) -> None:
        global _running
        api = self.api
        prepare()
        self.hub = hub = Hub(api)
        self._pictures = None
        self.console = Console(self)
        self.local = Local(hub)
        hub.add(self.local)
        for service in SERVICES:
            hub.add(service(hub))
        self._usual()
        hub.said.connect(self._say)

        self._soon = QTimer()                            # a song changes three things at once, and the console is told once
        self._soon.setSingleShot(True)
        self._soon.setInterval(60)
        self._soon.timeout.connect(api.ui.home_changed)
        hub.changed.connect(self._soon.start)
        hub.stocked.connect(self._soon.start)

        api.ui.sidebar_item(tr("music_title"), self._page, icon="music", id="music", order=-10)
        api.ui.region("window.bottom", self._bar, id="playing")
        api.ui.console_page(tr("music_title"), self.console.page, icon="music", id="music", order=-10)
        api.ui.home_card(self.console.card, id="music", order=-10)
        api.ui.settings_page(tr("music_title"), self._settings, icon="music", id="music")
        for name, run in (("toggle", hub.toggle), ("next", hub.next), ("previous", hub.previous)):
            api.commands.add(name, tr(f"music_command_{name}"), run)
        api.events.on("game_started", hub.game_started)
        api.events.on("game_stopped", lambda game, *_: hub.game_stopped(game))
        api.config.on_change(self._changed)
        _running = self
        for make in list(_waiting):
            hub.add(make(hub))
        hub.start()

    def deactivate(self) -> None:
        global _running
        _running = None
        self._soon.stop()
        self.hub.close()

    @property
    def pictures(self):
        if self._pictures is None:
            from .widgets import Pictures
            self._pictures = Pictures(self.hub)
        return self._pictures

    # ── what is in the window ──
    def _page(self, parent):
        from .page import MusicPage
        self._shown = MusicPage(self, parent)
        return self._shown

    def _bar(self, parent):
        from .bar import Bar
        return Bar(self.hub, self.pictures, self._show, parent)

    def _settings(self, parent):
        from .settings import MusicSettings
        return MusicSettings(self, parent)

    def _show(self, what: str) -> None:
        self.api.ui.show_page("music")
        page = getattr(self, "_shown", None)
        if page is not None and what == "now":
            page.show_now()

    def open_settings(self) -> None:
        self.api.ui.open_settings("ext:music:music")

    def _say(self, words: str) -> None:
        self.api.ui.toast(words)

    # ── what can be done with a song or an album ──
    def like(self, thing: Thing) -> None:
        source = self.hub.source(thing.source)
        if source is None:
            return
        on = not source.liked(thing)
        source.like(thing, on)
        now = self.hub.now
        if now.track is not None and (now.track.source, now.track.id) == (thing.source, thing.id):
            source.now = now.but(liked=on)
            self.hub.changed.emit()

    def can_do(self, thing: Thing) -> list[tuple[str, str, Callable[[], None]]]:
        """``(what it says, icon, what it does)``, for a menu."""
        source, hub = self.hub.source(thing.source), self.hub
        out = []
        if source is None:
            return out
        if thing.kind != "folder":
            out.append((tr("music_play"), "play", lambda: hub.play_all(thing)))
        if not thing.played and thing.kind != "folder":
            out.append((tr("music_shuffle"), "shuffle", lambda: hub.play_all(thing, shuffle=True)))
        if thing.kind in ("track", "episode"):
            out.append((tr("music_play_next"), "queue", lambda: hub.enqueue(thing)))
        if source.can_like(thing):
            liked = source.liked(thing)
            out.append((tr("music_unlike" if liked else "music_like"), "heart_filled" if liked else "heart", lambda: self.like(thing)))
        return out

    # ── settings ──
    def _usual(self) -> None:
        """The parts that can be switched off."""
        if self.config.get("radio", True) and self.hub.source("radio") is None:
            self.hub.add(Radio(self.hub))
        elif not self.config.get("radio", True):
            self.hub.remove("radio")
        if self.config.get("others", True) and self.hub.source("others") is None:
            self.hub.add(self.hub.others)
        elif not self.config.get("others", True):
            self.hub.remove("others")

    def _changed(self, _values: dict, changed: set) -> None:
        if changed & {"radio", "others"}:
            self._usual()
        if "bar" in changed:
            self.hub.changed.emit()


__all__ = ["Music", "Now", "Player", "Remote", "Server", "ServerSettings", "Shelf", "Source", "Streamed", "Thing", "Trouble", "Web", "add", "addresses", "clock", "remove", "songs"]
