"""Achievements: Steam-style achievements for games that are not on Steam.

A game running under a Steam emulator still keeps score. The emulator writes
an achievement file every time one unlocks, and that file is the whole record
— there is no service to ask. This extension watches those files, joins what
is in them to Steam's own description of each achievement, and shows the
result where you would expect to find it: a tab on the game, and a pop-up
over the window when one unlocks.

The two halves are worth keeping apart, because it is why this works for a
game Steam has never heard of:

* the **emulator's file** says *which* achievements you have, as keys —
  ``ACH_WIN_100_GAMES`` and nothing more readable;
* **Steam** says what each key *is*: name, description, picture, and how many
  players have it — asked without a key or an account.

They join on that key, because both come from the game. If Steam has nothing
to say about a game, the keys are shown as they are and the counting still
works.

Which emulators and which formats are in ``sources.py``; where the readable
half comes from is in ``schema.py``. The approach follows
`Sentinel <https://github.com/RemakeCode/sentinel>`_, which worked out the
paths and the file formats.
"""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QPixmap

from playrax.api import Extension
from playrax.api.run import download

from . import schema as schema_mod
from . import sources
from .page import AchievementsPage, ToastStack

SETTINGS = [
    {"key": "notify", "type": "bool", "default": True,
     "title": "Announce an achievement when it unlocks",
     "hint": "A pop-up in the corner of Playrax, over whatever you are looking at."},
    {"key": "notify_desktop", "type": "bool", "default": False,
     "title": "Also send a desktop notification",
     "hint": "For when Playrax is behind the game, which it usually is."},
    {"key": "notify_progress", "type": "bool", "default": False,
     "title": "Announce progress as well as unlocks",
     "hint": "Counters like \"47 of 100 wins\". Off by default: a game that counts every "
             "kill is relentless about it."},
    {"key": "fetch_details", "type": "bool", "default": True,
     "title": "Get names and pictures from Steam",
     "hint": "Off shows the raw achievement keys and no icons, and asks Steam nothing."},
    {"key": "poll_seconds", "type": "int", "default": 5, "min": 2, "max": 60,
     "title": "How often to look while a game is running",
     "hint": "Seconds. The file is only looked at while something is actually playing."},
]


class Achievements(Extension):
    """Watches the save files, and shows what is in them."""

    def activate(self) -> None:
        self.config.declare(SETTINGS)
        self._schemas: dict[str, schema_mod.Schema] = {}
        self._seen: dict[str, dict[str, sources.Unlocked]] = {}
        self._mtimes: dict[str, float] = {}
        self._icons: dict[tuple[str, str], QPixmap] = {}
        self._stack: ToastStack | None = None
        self._watching: set[str] = set()

        self.api.ui.game_tab("Achievements", self.tab, predicate=self.handles,
                             id="achievements", order=35)
        # The pop-up goes in an overlay so it appears over whatever screen is
        # up, which is the only way it is any use: an achievement arrives
        # while the user is looking at something else.
        self.api.ui.overlay(self.build_overlay, id="achievement_toasts")
        self.api.ui.settings_page("Achievements", self.settings_page, icon="trophy")
        self.api.commands.add("refresh", "Re-read achievements for the selected game",
                              self.refresh_selected, shortcut="Ctrl+Shift+A")

        # Watching only while something is playing: the file does not change
        # when nothing is running, and a timer that polls a Wine prefix all
        # day for no reason is rude.
        self.on("game_started", self._started)
        self.on("game_stopped", self._stopped)
        self._timer = QTimer()
        self._timer.timeout.connect(self._poll)

    def deactivate(self) -> None:
        self._timer.stop()
        self._watching.clear()

    # ── finding a game's achievements ──
    #
    # The app id is *discovered*, not required. An emulator names its save
    # folder after the app id the game was told to pretend to be, and for a
    # game that is not on Steam there is no app id anywhere in the library to
    # match it against — which is most of what this extension is for. So the
    # link is the prefix: whatever app id folder sits inside a game's own
    # prefix belongs to that game.

    def save_file(self, game):
        """The achievement file for this game, or ``None``.

        Looked for in this order, stopping at the first that answers:

        1. the game's own prefix — any app id folder in it is this game's,
           whatever it is numbered, which is what makes a non-Steam game work;
        2. for a Steam game, the prefix Steam made for that app id;
        3. every other prefix, matched on the game's app id if it has one.
        """
        prefix = self.api.library.prefix(game)
        if prefix is not None:
            found = sources.find_in_prefix(prefix)
            if found:
                return sources.newest(found)

        appid = self.declared_appid(game)
        if not appid:
            return None
        found = []
        for other in self.api.library.prefixes():
            found.extend(sources.find_in_prefix(other, appid))
        return sources.newest(found)

    @staticmethod
    def declared_appid(game) -> str:
        """The app id the library already knows, if any. Often there is none."""
        entry = getattr(game, "entry", {}) or {}
        for source in (getattr(game, "appid", ""), entry.get("appid"),
                       entry.get("steam_appid")):
            if source and str(source).isdigit():
                return str(source)
        return ""

    def appid_of(self, game) -> str:
        """The app id this game's achievements are filed under.

        The folder wins over the library: an emulator writes whatever id the
        game was patched to use, and that is the id Steam's own achievement
        list has to be looked up by for the names to match.
        """
        found = self.save_file(game)
        if found is not None:
            return found.appid
        return self.declared_appid(game)

    def handles(self, game) -> bool:
        """Whether to offer the tab: there is a save file, or an app id to use.

        Cached, because this is a predicate asked for every game on every
        redraw and answering it walks a prefix.
        """
        game_id = getattr(game, "id", "")
        cache = getattr(self, "_handles", None)
        if cache is None:
            cache = self._handles = {}
        if game_id not in cache:
            cache[game_id] = bool(self.save_file(game) or self.declared_appid(game))
        return cache[game_id]

    def forget(self, game=None) -> None:
        """Look again — after a game is played, or the library is rebuilt."""
        cache = getattr(self, "_handles", None)
        if cache is None:
            return
        if game is None:
            cache.clear()
        else:
            cache.pop(getattr(game, "id", ""), None)

    # ── reading ──
    def state_for(self, game):
        """``(schema, states, where)`` for a game, or ``None`` if there is nothing."""
        found = self.save_file(game)
        if found is None:
            return None
        states = sources.read(found.path)
        # The id the file is filed under, not the one the library guessed.
        return self.schema_for(found.appid), states, found.emulator

    def schema_for(self, appid: str) -> schema_mod.Schema:
        """Steam's description of a game's achievements, cached hard.

        Never fetched on the interface thread: a miss returns an empty schema
        at once — which draws the keys, so the list is still correct — and the
        fetch happens behind it, refreshing the page when it lands.
        """
        if appid in self._schemas:
            return self._schemas[appid]
        folder = self.api.storage.dir
        cached = schema_mod.load_cached(folder, appid)
        if cached is not None:
            self._schemas[appid] = cached
            return cached
        empty = schema_mod.Schema(appid=appid)
        self._schemas[appid] = empty
        if self.config.get("fetch_details"):
            self._fetch_schema(appid)
        return empty

    def _fetch_schema(self, appid: str) -> None:
        if appid in getattr(self, "_fetching", set()):
            return
        fetching = getattr(self, "_fetching", None)
        if fetching is None:
            fetching = self._fetching = set()
        fetching.add(appid)

        def work():
            found = schema_mod.fetch(appid)
            schema_mod.save_cached(self.api.storage.dir, found)
            return found

        self.run_async(work,
                       on_done=lambda found: self._schema_ready(appid, found),
                       on_error=lambda exc: self._schema_failed(appid, exc))

    def _schema_ready(self, appid: str, found) -> None:
        getattr(self, "_fetching", set()).discard(appid)
        self._schemas[appid] = found
        self.log.info("Steam described %d achievements for app %s", len(found), appid)
        self.api.games.changed()

    def _schema_failed(self, appid: str, exc: BaseException) -> None:
        getattr(self, "_fetching", set()).discard(appid)
        # Not an error worth telling anybody about: a game Steam does not
        # know is a normal thing to be watching, and the keys still show.
        self.log.info("Steam had nothing about app %s: %s", appid, exc)

    def icon_for(self, game, definition, appid: str = "") -> QPixmap | None:
        """An achievement's picture, from disk, fetched the first time.

        ``appid`` is passed in by the page, which already knows it: working it
        out walks a prefix, and a list of five hundred achievements would
        otherwise do that five hundred times.
        """
        if not self.config.get("fetch_details") or not definition.icon:
            return None
        appid = appid or self.appid_of(game)
        key = (appid, definition.icon)
        if key in self._icons:
            return self._icons[key]
        path = schema_mod.cached_icon(self.api.storage.dir, appid, definition.icon)
        if path is None:
            self._fetch_icon(appid, definition.icon)
            return None
        pixmap = QPixmap(str(path))
        self._icons[key] = pixmap
        return pixmap

    def _fetch_icon(self, appid: str, name: str) -> None:
        pending = getattr(self, "_pending_icons", None)
        if pending is None:
            pending = self._pending_icons = set()
        key = (appid, name)
        if key in pending:
            return
        pending.add(key)

        def work():
            return schema_mod.cached_icon(self.api.storage.dir, appid, name, download=download)

        self.run_async(work, on_done=lambda path: pending.discard(key),
                       on_error=lambda exc: pending.discard(key))

    # ── watching ──
    def _started(self, game) -> None:
        if not self.handles(game):
            return
        self._watching.add(game.id)
        # Record what is already there before anything is announced, so the
        # first poll of a game does not report its whole back catalogue.
        self._remember(game)
        interval = max(2, int(self.config.get("poll_seconds") or 5)) * 1000
        self._timer.setInterval(interval)
        if not self._timer.isActive():
            self._timer.start()

    def _stopped(self, game, *_rest) -> None:
        self._watching.discard(getattr(game, "id", game))
        if not self._watching:
            self._timer.stop()
        # One last look: the last achievement of a session is usually written
        # as the game shuts down, after the final poll.
        if self.handles(game):
            QTimer.singleShot(1500, lambda: self._check(game))

    def _remember(self, game) -> None:
        found = self.save_file(game)
        if found is None:
            return
        self._seen[game.id] = sources.read(found.path)
        self._mtimes[game.id] = found.mtime

    def _poll(self) -> None:
        for game_id in list(self._watching):
            game = self.api.library.get(game_id)
            if game is not None:
                self._check(game)

    def _check(self, game) -> None:
        """Look at the file, and announce whatever is new since last time."""
        found = self.save_file(game)
        if found is None:
            return
        mtime = found.mtime
        if mtime and self._mtimes.get(game.id) == mtime:
            return                              # untouched since we last read it
        self._mtimes[game.id] = mtime
        now = sources.read(found.path)
        change = sources.compare(self._seen.get(game.id, {}), now)
        self._seen[game.id] = now
        if not change.any:
            return

        appid = self.appid_of(game)
        found_schema = self.schema_for(appid)
        for entry in change.unlocked:
            self._announce(game, found_schema.get(entry.key))
        if self.config.get("notify_progress"):
            for entry in change.progressed:
                definition = found_schema.get(entry.key)
                self.toast(f"{definition.label} — {entry.progress} of {entry.target}", "info")
        self.api.games.changed()

    def _announce(self, game, definition) -> None:
        self.log.info("%s unlocked %s", game.name, definition.label)
        if self.config.get("notify") and self._stack is not None:
            self._stack.show_unlock(definition, self.icon_for(game, definition))
        if self.config.get("notify_desktop"):
            rarity = f" · {definition.rarity}" if definition.rarity else ""
            self.notify(f"Achievement unlocked{rarity}",
                        f"{definition.label} — {game.name}")

    # ── what it puts on the screen ──
    def tab(self, game, parent):
        return AchievementsPage(self, game, parent)

    def build_overlay(self, parent):
        self._stack = ToastStack(parent)
        return self._stack

    def refresh_selected(self) -> None:
        game = self.api.library.selected()
        if game is None or not self.handles(game):
            self.toast("Pick a game with achievements first.", "info")
            return
        appid = self.appid_of(game)
        self._schemas.pop(appid, None)
        self._mtimes.pop(game.id, None)
        self._fetch_schema(appid)
        self._check(game)
        self.toast("Looking again.", "info")

    def settings_page(self, parent):
        from PySide6.QtWidgets import QVBoxLayout, QWidget
        from playrax.api.ui import Card, ToggleRow, label

        widget = QWidget(parent)
        lay = QVBoxLayout(widget)
        lay.setContentsMargins(26, 8, 26, 26)
        lay.setSpacing(12)
        lay.addWidget(label("Achievements", "title"))
        lay.addWidget(label(
            "Games running under a Steam emulator still record what you unlock. This reads "
            "those files and shows the result on each game's own page, with a pop-up over the "
            "window when something unlocks.", "muted", wrap=True))
        lay.addWidget(label(
            "The emulator's file says which achievements you have, as internal keys. Steam is "
            "asked — with no key and no account — what each of those keys is called, what it "
            "looks like, and how many players have it. A game Steam knows nothing about still "
            "counts correctly; it just shows the keys.", "faint", wrap=True, size=8))
        card = Card()
        for field in SETTINGS:
            if field["type"] != "bool":
                continue
            row = ToggleRow(field["title"], field.get("hint", ""),
                            bool(self.config.get(field["key"])))
            row.toggled.connect(
                lambda value, key=field["key"]: self.config.set(key, bool(value)))
            card.add(row)
        lay.addWidget(card)

        card = Card()
        card.add(label("Where it looks", bold=True))
        for name, relative, filename in sources.EMULATORS:
            card.add(label(f"{name} — drive_c/{relative}/<appid>/{filename}",
                           "faint", wrap=True, size=8))
        lay.addWidget(card)
        lay.addStretch()
        return widget
