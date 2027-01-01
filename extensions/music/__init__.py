"""Music in Playrax: in the window, in console mode and on the menu over a game.

What is on this computer and radio stations are in here. Everything else –
Spotify, YouTube Music, a server of one's own – is an extension of its own
that brings a source along::

    from playrax.api import require
    music = require("music")

    class Mine(music.Streamed):
        id, name = "mine", "My server"
        def home(self): return [music.Shelf("Albums", [...])]
        def address(self, thing): return "https://…"

    music.add(Mine)

:class:`~.source.Source` says what there is to fill in. A source that Playrax
plays itself is a :class:`~.source.Streamed`, and only says where a song is.
One that is played by a website is a :class:`~.web.Web`, with a script that
knows its way about there.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QTimer

from playrax.api import Extension, tr

from .console import Console
from .history import History
from .hub import Hub
from .listening import Listening
from .listening import page as listened
from .local import Local
from .model import Now, Shelf, Thing, clock, songs
from .mpris import Player, Remote
from .over import Over
from .radio import Radio
from .server import Server, ServerSettings, addresses
from .services import SERVICES
from .source import Source, Streamed, Trouble
from .trackers import Trackers
from .web import Web, WebExtension, prepare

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


def source(source_id: str) -> Source | None:
    """One that is there, by its name."""
    return _running.hub.source(source_id) if _running is not None else None

#: How long after Playrax has started the services are asked whether whoever was signed in still is, in milliseconds.
ASKS = 15_000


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
        data = getattr(api, "data", None)                # Playrax 2.60: what somebody liked goes into their backups
        if data is not None:
            data.files(tr("music_data"), ["likes.json", "stations.json"], hint=tr("music_data_hint"), then=self._read_likes)
        self._usual()
        hub.said.connect(self._say)
        hold = getattr(api.process, "hold_restart", None)     # a song of its own would stop; another program's plays on
        if hold is not None:
            hold(lambda: hub.now.playing and hub.current is not hub.others)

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
        api.ui.settings_page(tr("music_over_page"), self._over_settings, icon="gamepad", id="over")
        self.over = Over(self)
        if hasattr(api.ui, "quick_switch"):              # under Overlays in the menus over a game, from Playrax 2.57
            api.ui.quick_switch(tr("music_quick_over"), lambda: self.over.on if self.over.layer.available else None, lambda on: self.config.set("over_on", on),
                                id="over", icon="music", hint=self.over.status, order=-10)
        self.listening = Listening(self)
        self.history = History(hub)
        self.listening.began.connect(self.history.heard)
        self.trackers = Trackers(hub)
        api.ui.settings_page(tr("music_track_page"), self._track_settings, icon="chart", id="trackers")
        if hasattr(api.ui, "sign_in"):                   # the first start of Playrax offers it
            api.ui.sign_in("trackers", tr("music_track_page"), lambda: ", ".join(t.name or t.user for t in self.trackers.on), self._ask_trackers, icon="music", text=tr("music_track_none"))
        api.stats.page(tr("music_title"), listened, id="music", icon="music", order=60)
        for name, run in (("toggle", hub.toggle), ("next", hub.next), ("previous", hub.previous), ("overlay", self.over.switch)):
            api.commands.add(name, tr(f"music_command_{name}"), run)
        api.events.on("game_started", hub.game_started)
        api.events.on("game_stopped", lambda game, *_: hub.game_stopped(game))
        api.config.on_change(self._changed)
        _running = self
        for make in list(_waiting):
            hub.add(make(hub))
        hub.start()
        running = getattr(api.process, "running", None)  # switched on or updated while a game runs: that game counts
        for game_id in running() if running is not None else ():
            game = api.games.get(game_id)
            if game is not None:
                hub.already_running(game)
        self.api.events.on("app_started", self._moved_out)
        self.api.events.on("app_started", lambda: QTimer.singleShot(ASKS, hub, hub.check))

    def deactivate(self) -> None:
        global _running
        _running = None
        self._soon.stop()
        self.over.close()
        self.listening.close()
        self.trackers.close()
        self.history.close()
        self.hub.close()

    def _read_likes(self) -> None:
        """A backup has been brought back."""
        for source in (self.local, self.hub.source("radio")):
            if source is not None:
                source.read_likes()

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
        from .settings import General
        return General(self, parent)

    def _over_settings(self, parent):
        from .settings import OverSettings
        return OverSettings(self, parent)

    def _track_settings(self, parent):
        from .track_page import TrackerSettings
        return TrackerSettings(self, parent)

    def _ask_trackers(self) -> None:
        from .track_page import ask_trackers
        ask_trackers(self)

    def _show(self, what: str) -> None:
        self.api.ui.show_page("music")
        page = getattr(self, "_shown", None)
        if page is not None and what == "now":
            page.show_now()

    def open_settings(self, at: str = "music") -> None:
        """Music's page in Settings, the one about what is shown over a game (``"over"``), or that of a source by its name."""
        source = self.hub.source(at)
        if source is not None and source.has_settings:
            self.api.ui.open_settings(f"ext:{source.own.id}:{source.id}")
        else:
            self.api.ui.open_settings(f"ext:music:{'over' if at == 'over' else 'music'}")

    def show_part(self, what: str) -> None:
        """One of the parts of the page."""
        self.api.ui.show_page("music")
        page = getattr(self, "_shown", None)
        if page is not None:
            page.to(what)

    # ── services that are not here yet ──
    def offers(self) -> list:
        """The ones there is an extension for that nobody has added."""
        return [s for s in SERVICES if self.hub.source(s.id) is None]

    def fetch(self, *services) -> None:
        """Add them, because somebody has pressed a button that says so."""
        for service in services:
            if not self.api.extensions.fetch(service.ext_id):
                break
        self.hub.stocked.emit()

    def _moved_out(self) -> None:
        """Until 3.0 six of them were in here. Whoever had one switched on is asked whether they want it back."""
        had = [s for s in SERVICES if self.config.get(f"web_{s.id}")]
        gone = [s for s in had if not self.api.extensions.installed(s.ext_id)]
        for service in had:
            if service not in gone:
                self.config.set(f"web_{service.id}", None)
        if gone:
            names = ", ".join(s.name for s in gone)

            def back() -> None:
                self.api.ui.withdraw("moved")
                self.fetch(*gone)
            self.api.ui.notice("moved", tr("music_moved", names=names), tr("music_moved_text"), kind="update", action=(tr("music_get"), back), standing=True)

    def _say(self, words: str) -> None:
        self.api.ui.toast(words)

    # ── what can be done with a song or an album ──
    def like(self, thing: Thing) -> None:
        source = self.hub.source(thing.source)
        if source is None:
            return
        on = not source.liked(thing)
        source.like(thing, on)
        self.history.liked(thing, on)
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
        if "over_on" in changed:
            self._soon.start()                           # console mode and the menu over a game say whether it is on


__all__ = ["Music", "Now", "Player", "Remote", "Server", "ServerSettings", "Shelf", "Source", "Streamed", "Thing", "Trouble", "Web", "WebExtension", "add", "addresses", "clock", "remove", "songs", "source"]
