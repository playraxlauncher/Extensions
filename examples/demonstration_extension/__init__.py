"""A tour of the Playrax extension API – every extension point, once, commented.

Copy this folder to ``<data root>/extensions/my_extension``, change the id in
``manifest.json``, delete what you do not need and start.

Everything goes through the ``api`` object. An extension never imports the
launcher's own modules – no ``playrax.ui.main_window``, no
``playrax.core.games`` – because those are rearranged whenever they need to
be. ``playrax.api`` is the part that is kept.

    api.games       put games in the library
    api.library     read the library, look games up
    api.ui          buttons, menus, tabs, pages, whole screens, dialogs
    api.events      what Playrax says, and what you can say back
    api.jobs        work in the background, progress on the game's page
    api.process     start and stop things as if they were games
    api.storage     files of your own
    api.config      your settings, with a page built for them
    api.settings    Playrax's settings
    api.net         downloads and JSON
    api.themes      a whole look
    api.metadata    descriptions and genres from somewhere new
    api.artwork     pictures from somewhere new
    api.runners     new ways to run a game
    api.commands    named actions, with shortcuts
    api.protocol    handle playrax:// links
    api.i18n        translations
    api.extensions  the other extensions

**Why a class.** ``setup(api)`` still works and always will. A class is
better for anything that remembers something, because what it remembers
lives on ``self`` and goes when the extension does. A module-level
``_state = {}`` outlives being switched off, and the next load finds the last
one's leavings.

**Sharing code.** An extension with ``"kind": "library"`` exists for other
extensions: it adds no games and no UI, and needs no entry point at all.
Anything that wants one names it in ``requires`` and reaches it with
``require("its_id")``. ``migoto_mods`` is a real one – the 3dmigoto mod
loader and its Mods tab, shared by five game extensions.
"""

from __future__ import annotations

import sys
import time

from PySide6.QtWidgets import QVBoxLayout, QWidget

from playrax.api import Extension, LibraryFilter, ThemeDef, tr
from playrax.api.run import Step
from playrax.api.ui import Card, EmptyState, ToggleRow, button, label, section_label

SETTINGS = [
    {"key": "show_demo_game", "type": "bool", "default": False,
     "title": tr("demo_game"),
     "hint": tr("demo_game_hint")},
    {"key": "greeting", "type": "text", "default": tr("demo_hello"),
     "title": tr("demo_star"), "placeholder": tr("demo_hello")},
    {"key": "shout_after", "type": "int", "default": 5, "min": 1, "max": 100,
     "title": tr("demo_every"), "hint": tr("demo_every_hint")},
]


class Demonstration(Extension):
    """Everything an extension can do, in one file, with the reasons."""

    def activate(self) -> None:
        self.launches = int(self.api.storage.load("launches.json", 0) or 0)
        self.config.declare(SETTINGS)

        # ── 1. games ────────────────────────────────────────────────────
        # A provider is asked on every library refresh, so keep it cheap and
        # call api.games.changed() when the answer changes.
        self.api.games.provide(self.games, id="demo")

        # ── 2. the toolbar and the menus ────────────────────────────────
        self.api.ui.toolbar_button("star", tr("demo_extension"), self.hello, id="hello")
        self.api.ui.game_action(tr("demo_about_game"), self.describe,
                                icon="info")

        # ── 3. a tab on every game, not only our own ────────────────────
        # This is the difference between a tab and an extension point: it
        # needs no cooperation from whoever provided the game.
        self.api.ui.game_tab(tr("demo_short"), self.game_tab, predicate=lambda game: True, id="demo_tab")

        # ── 4. a page in Settings ───────────────────────────────────────
        # Leave this out and Playrax builds one from SETTINGS instead.
        self.api.ui.settings_page(tr("demo_title"), self.settings_page)

        # ── 5. a whole screen of our own ────────────────────────────────
        self.api.ui.sidebar_item(tr("demo_short"), self.screen, icon="puzzle", id="screen")

        # And one in console mode, which Playrax paints in its theme. Since 2.25.
        if hasattr(self.api.ui, "console_page"):
            self.api.ui.console_page(tr("demo_short"), self.console_page, id="console")

        # ── 6. named actions, with shortcuts ────────────────────────────
        self.api.commands.add("hello", tr("demo_say_hello"), self.hello, shortcut="Ctrl+Shift+D",
                              description=tr("demo_counts"))

        # ── 7. events ───────────────────────────────────────────────────
        self.api.events.on("pre_launch", self.before_launch)      # returning False stops it
        self.api.events.on("launch_plan", self.change_launch)     # returning a plan changes it
        self.api.events.on("game_stopped", self.after_play)
        self.api.events.on("library_loaded", lambda games: self.log.info("%d games", len(games)))

        # ── 8. narrowing the library ────────────────────────────────────
        self.api.library.filter(LibraryFilter(
            id="never_played", title=tr("demo_never"),
            matches=lambda game: self.api.library.playtime(game) <= 0))

        # ── 9. a look ───────────────────────────────────────────────────
        self.api.themes.add(ThemeDef(
            key="demo_slate", name="Demo Slate", dark=True,
            colors={"base": "#0f1114", "surface": "#14171c", "raised": "#1a1e25",
                    "elevated": "#232832", "input": "#12151a", "accent": "#5ec8c0",
                    "text": "#e6eaf0", "text_muted": "#93a0b0", "text_faint": "#5d6a79",
                    "border": "rgba(255,255,255,0.07)"}))

        # ── 10. descriptions and pictures from somewhere new ────────────
        self.api.metadata.provide(self.metadata_for)
        self.api.artwork.provide(self.artwork_for, kinds=("icon",))

        # ── 11. playrax:// links ────────────────────────────────────────
        self.api.protocol.handle("demo", self.open_link,
                                 description=tr("demo_link"))

    def deactivate(self) -> None:
        """Only what Playrax cannot see needs tidying here.

        Buttons, menu entries, pages, filters, themes, commands, protocol
        handlers and event handlers are all removed for you.
        """
        self.api.storage.save("launches.json", self.launches)

    # ── 1. games ────────────────────────────────────────────────────────
    def games(self) -> list[dict]:
        """A game spec is a dict. Playrax builds the library entry from it.

        The interesting keys beyond name and launch: ``state`` says whether
        the game is ``ready``, ``missing`` or needs an ``update`` and turns
        the Play button into Install or Update; ``install``/``update`` say
        what those do; ``gate`` is one thing to settle first; ``tabs`` and
        ``properties`` are pages; ``status`` is the small line under Play.
        """
        if not self.config.get("show_demo_game"):
            return []
        return [{
            "key": "python-shell",
            "name": tr("demo_shell"),
            "platform": "linux",
            "metadata": {"description": tr("demo_shell_about"),
                         "genres": ["Example"]},
            "launch": lambda game: self.api.process.launch(game, [sys.executable, "-q"],
                                                           in_terminal=True),
            "status": lambda game: tr("demo_launched", launches=self.launches),
            "actions": [(tr("demo_pretend"), lambda game: self.fake_install(game))],
        }]

    def fake_install(self, game) -> None:
        """Work in the background, with the progress in place of the Play button.

        This is what an install looks like: a list of Steps run off the
        interface thread while the person carries on using Playrax.
        """
        def slowly(progress):
            for done in range(0, 101, 5):
                progress.text(tr("demo_pretending"), done, 100)
                progress.line(f"… {done}%")
                time.sleep(0.05)

        self.api.jobs.start(game, tr("demo_title"), [Step(tr("demo_nothing"), slowly)],
                            on_success=lambda: self.toast(tr("demo_promised")))

    # ── 2. buttons and menus ────────────────────────────────────────────
    def hello(self) -> None:
        shown = len(self.api.library.visible())
        self.notify(self.config.get("greeting"), tr("demo_on_screen", shown=shown))

    def describe(self, game) -> None:
        self.api.ui.alert(game.name,
                          f"id: {game.id}\nplatform: {game.platform}\nfrom: {game.source}\n"
                          f"played: {self.api.library.playtime(game) / 3600:.1f} h")

    # ── 3, 4, 5. pages ──────────────────────────────────────────────────
    def game_tab(self, game, parent) -> QWidget:
        widget = QWidget(parent)
        lay = QVBoxLayout(widget)
        lay.setContentsMargins(26, 18, 26, 26)
        lay.setSpacing(12)
        lay.addWidget(label(game.name, "title"))
        card = Card()
        card.add(label(tr("demo_tab"), "muted",
                       wrap=True))
        card.add(label(f"Playtime: {self.api.library.playtime(game) / 3600:.1f} hours", "muted"))
        lay.addWidget(card)
        lay.addStretch()
        return widget

    def settings_page(self, parent) -> QWidget:
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(26, 8, 26, 26)
        lay.setSpacing(12)
        lay.addWidget(label(tr("demo_extension"), "title"))
        lay.addWidget(label(tr("demo_page"), "muted", wrap=True))
        card = Card()
        row = ToggleRow(tr("demo_game"),
                        tr("demo_game_short"),
                        bool(self.config.get("show_demo_game")))
        row.toggled.connect(self.toggle_demo_game)
        card.add(row)
        card.add(label(tr("demo_seen", launches=self.launches), "muted"))
        card.add(button(tr("demo_notify"),
                        on_click=lambda: self.notify(tr("demo_extension"),
                                                     tr("demo_works"))))
        lay.addWidget(card)
        lay.addStretch()
        return page

    def console_page(self, _game):
        """The same for console mode: what is on it, and not how it looks."""
        from playrax.api.types import ConsolePage, ConsoleRow
        games = sorted(self.api.library.all(), key=self.api.library.last_played, reverse=True)[:12]
        return ConsolePage(tr("demo_title"), f"{len(games)} games", [
            ConsoleRow(game.name, value=f"{self.api.library.playtime(game) / 3600:.1f} h", picture=self.api.artwork.path(game, "icon") or "", id=game.id,
                       run=lambda game=game: self.api.ui.select_game(game)) for game in games])

    def screen(self, parent) -> QWidget:
        """A screen of the extension's own – it gets the whole main area."""
        widget = QWidget(parent)
        lay = QVBoxLayout(widget)
        lay.setContentsMargins(40, 32, 40, 32)
        lay.setSpacing(14)
        lay.addWidget(label(tr("demo_title"), "title"))
        lay.addWidget(section_label(tr("demo_take_over")))
        games = self.api.library.all()
        if not games:
            lay.addWidget(EmptyState("puzzle", tr("demo_empty")))
        else:
            card = Card()
            card.add(label(f"{len(games)} games, "
                           f"{sum(1 for g in games if self.api.library.is_favorite(g))} favourites",
                           "muted"))
            newest = sorted(games, key=self.api.library.last_played, reverse=True)[:5]
            for game in newest:
                card.add(label(f"{game.name}  ·  {self.api.library.playtime(game) / 3600:.1f} h",
                               "muted", size=9))
            lay.addWidget(card)
        lay.addWidget(button(tr("demo_first"), "primary",
                             on_click=lambda: games and self.api.ui.select_game(games[0])))
        lay.addStretch()
        return widget

    def toggle_demo_game(self, value) -> None:
        self.config.set("show_demo_game", bool(value))
        self.api.games.changed()

    # ── 7. events ───────────────────────────────────────────────────────
    def before_launch(self, game):
        """Return ``False`` to stop a launch. This one only counts."""
        self.launches += 1
        self.api.storage.save("launches.json", self.launches)
        every = max(1, int(self.config.get("shout_after") or 5))
        if self.launches % every == 0:
            self.notify(tr("demo_extension"), tr("demo_number", launches=self.launches))
        self.log.info("about to launch %s", game.name)

    def change_launch(self, plan, game):
        """A filter: whatever comes back is what actually runs.

        This is how an extension wraps every game in something – a recorder,
        a scheduler, a different environment – without touching the game.
        """
        return plan.set_env(PLAYRAX_DEMO_EXTENSION="1")

    def after_play(self, game, code, seconds) -> None:
        self.log.info("%s exited with %s after %ss", game.name, code, seconds)

    # ── 10. metadata and artwork ────────────────────────────────────────
    def metadata_for(self, game) -> dict | None:
        """Return a dict to describe a game, or ``None`` to leave it alone."""
        return None

    def artwork_for(self, game, kind: str) -> str | None:
        """Return a URL or a local path, or ``None``."""
        return None

    # ── 11. links ───────────────────────────────────────────────────────
    def open_link(self, url: str) -> None:
        self.notify(tr("demo_extension"), tr("demo_opened_with", url=url))
