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

    # ── which games ──
    def appid_of(self, game) -> str:
        """The Steam app id a save folder would be named after.

        An emulator names the folder after the app id it was told to pretend
        to be, so a game with no app id anywhere cannot be matched to a folder
        — there is nothing to match on.
        """
        for source in (getattr(game, "appid", ""), (getattr(game, "entry", {}) or {}).get("appid"),
                       (getattr(game, "entry", {}) or {}).get("steam_appid")):
            if source and str(source).isdigit():
                return str(source)
        return ""

    def prefixes(self, game) -> list[Path]:
        """Where this game's Wine prefix might be.

        A game's own prefix first, then every prefix Playrax knows about. The
        second part matters because a fix often runs the game in a prefix set
        up for something else, and the save folder is wherever the emulator
        actually ran.
        """
        from playrax.api import paths
        out: list[Path] = []
        entry = getattr(game, "entry", {}) or {}
        for key in ("prefix", "compat_data", "wineprefix"):
            value = entry.get(key)
            if value:
                out.append(Path(str(value)))
        exe = getattr(game, "exe", "") or ""
        if exe:
            # Playrax keeps a prefix per game beside its own data.
            out.append(Path(paths.PREFIXES_DIR) / _safe(getattr(game, "id", "")))
        root = Path(paths.PREFIXES_DIR)
        if root.is_dir():
            out.extend(p for p in sorted(root.iterdir()) if p.is_dir())
        seen, unique = set(), []
        for path in out:
            key = str(path)
            if key not in seen:
                seen.add(key)
                unique.append(path)
        return unique

    def save_file(self, game) -> sources.SaveFile | None:
        """The achievement file for this game, newest if there are several."""
        appid = self.appid_of(game)
        if not appid:
            return None
        found: list[sources.SaveFile] = []
        for prefix in self.prefixes(game):
            found.extend(sources.find_in_prefix(prefix, appid))
        return sources.newest(found)

    def handles(self, game) -> bool:
        """Show the tab when there is either a save file or a schema to show.

        Not only when a file exists: a game that has one *coming* should have
        somewhere to say so, which is better than the tab appearing out of
        nowhere after the first unlock.
        """
        return bool(self.appid_of(game))

    # ── reading ──
    def state_for(self, game):
        """``(schema, states, where)`` for a game, or ``None`` if there is nothing."""
        found = self.save_file(game)
        if found is None:
            return None
        states = sources.read(found.path)
        appid = self.appid_of(game)
        return self.schema_for(appid), states, found.emulator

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

    def icon_for(self, game, definition) -> QPixmap | None:
        """An achievement's picture, from disk, fetched the first time."""
        if not self.config.get("fetch_details") or not definition.icon:
            return None
        appid = self.appid_of(game)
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


def _safe(text: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in str(text))
