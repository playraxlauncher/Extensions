"""Discord in Playrax: chats, servers and calls in the window, in console mode and over a game.

Discord's own app does everything. Playrax starts it, reads what is on its
page and presses there what somebody presses here: see :mod:`.app`.
"""

from __future__ import annotations

from PySide6.QtCore import QTimer

from playrax.api import Extension, tr

from .app import App, installed
from .console import Pages
from .film import Film
from .pictures import Pictures


class Discord(Extension):
    def activate(self) -> None:
        api = self.api
        self.sign = api.ui.glyph("assets/discord.svg")
        api.config.declare([
            {"key": "app", "type": "choice", "default": "", "title": tr("discord_set_app"), "hint": tr("discord_set_app_hint"), "options": [["", tr("discord_set_app_first")], *([c, n] for c, _w, n in installed())]},
            {"key": "autostart", "type": "bool", "default": False, "title": tr("discord_set_autostart"), "hint": tr("discord_set_autostart_hint")},
            {"key": "notices", "type": "bool", "default": True, "title": tr("discord_set_notices"), "hint": tr("discord_set_notices_hint")},
            {"key": "over", "type": "bool", "default": True, "title": tr("discord_set_over"), "hint": tr("discord_set_over_hint")},
            {"key": "over_speaking", "type": "bool", "default": False, "title": tr("discord_set_speaking")},
            {"key": "over_at", "type": "choice", "default": "top-left", "title": tr("discord_set_at"), "options": [[a, tr(f"discord_at_{a.replace('-', '_')}")] for a in ("top-left", "left", "bottom-left", "top-right", "right", "bottom-right")]},
        ], icon=self.sign)
        self.app, self.pictures = App(self.config), Pictures(api)
        self.pages = Pages(self)
        self._news: dict[str, int] | None = None         # how much was unread, by who wrote it
        self._told: tuple = ()
        self._game = self._menu = False
        self._soon = QTimer()
        self._soon.setSingleShot(True)
        self._soon.setInterval(120)
        self._soon.timeout.connect(self._changed)
        self.app.changed.connect(self._soon.start)
        self.pictures.came.connect(self._soon.start)
        self.app.failed.connect(lambda what: api.ui.toast(tr(f"discord_failed_{what}", name=self.app.name), "error"))

        api.ui.sidebar_item(tr("discord_title"), self._page, icon=self.sign, id="discord", order=-9)
        api.ui.console_page(tr("discord_title"), self.pages.page, icon=self.sign, id="discord", order=-9)
        api.ui.console_page(tr("discord_film"), lambda _game: Film(self.app), icon="eye", id="film", order=-8)
        api.ui.home_card(self.pages.card, id="discord", order=-9)
        if hasattr(api.ui, "quick_switch"):              # under Overlays in the menus over a game, from Playrax 2.57
            api.ui.quick_switch(tr("discord_quick_over"), lambda: bool(self.config.get("over")), lambda on: self.config.set("over", on),
                                id="over", icon="chat", hint=tr("discord_quick_over_hint"), order=-9)
        self.layer = api.ui.screen_layer("overlay.py:InCall")
        for key, does in (("mute", "mute"), ("deaf", "deaf")):
            api.ui.game_key(key, tr(f"discord_key_{key}"), lambda does=does: self.app.do(does), when=lambda: bool(self.pages.state["voice"].get("in")))
        api.events.on("game_started", lambda *_: self._in_game(True))
        api.events.on("game_stopped", lambda *_: self._in_game(bool(api.process.running())))
        api.events.on("home_menu", self._menu_is)
        api.config.on_change(lambda *_: self._changed())
        self.app.keep_looking(True)
        if self.config.get("autostart"):
            QTimer.singleShot(3000, self.app.start)

    def deactivate(self) -> None:
        self._soon.stop()
        self.layer.close()
        self.app.close()

    def _page(self, parent):
        from .page import DiscordPage
        return DiscordPage(self, parent)

    def _in_game(self, on: bool) -> None:
        self._game = on
        self._changed()

    def _menu_is(self, there) -> None:
        """The menu over the game has the call in it, and what lies under it would only shine through."""
        self._menu = bool(there)
        self._over()

    def _changed(self) -> None:
        self.api.ui.home_changed()
        in_call = bool(self.pages.state["voice"].get("in"))
        if in_call != getattr(self, "_called", False):
            self._called = in_call
            self.api.ui.game_keys_changed()
        self._over()
        self._say_news()

    def _over(self) -> None:
        """Who is in the call, over the game."""
        people = [{"name": p["name"], "speaking": bool(p["speaking"]), "picture": self.pictures.of(p.get("picture", ""))} for p in self.pages.people()] if self.config.get("over") else []
        if self.config.get("over_speaking"):
            people = [p for p in people if p["speaking"]]
        said = (self._game and not self._menu and bool(people), self.config.get("over_at"), people)
        if said != self._told and (said[0] or self._told and self._told[0]):
            self._told = said
            self.layer.tell(show=said[0], stay=self._game, at=said[1], **({"people": people} if people else {}))

    def _say_news(self) -> None:
        """Somebody has written while a game is on. What Discord itself shows then is behind the game."""
        if not self.app.on:
            self._news = None
            return
        now, before = {d["name"]: d["unread"] for d in self.app.state["dms"]}, self._news
        faces = {d["name"]: d.get("picture", "") for d in self.app.state["dms"]}
        self._news = {**(before or {}), **now}
        if before is None or not self._game or not self.config.get("notices"):
            return
        for name, many in now.items():
            if many > before.get(name, 0):
                self.api.ui.screen_notice(name, tr("discord_wrote_you"), note="Discord", icon=self.pictures.of(faces[name]))


__all__ = ["Discord"]
