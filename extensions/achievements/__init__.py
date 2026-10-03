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
from . import steamlocal
from . import steamworks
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
    {"key": "cheat_mode", "type": "bool", "default": False,
     "title": "Let me unlock and re-lock Steam achievements",
     "hint": "Adds a switch to each achievement of a Steam game. This changes your real "
             "Steam profile and other people can see it. Steam must be running."},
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
    # Three places, because there are three kinds of game:
    #
    # 1. **The game's own folder.** TENOKE keeps everything there — the app
    #    id, the whole schema and the unlock state. Nothing is in the prefix,
    #    so a game using it looked like a game with no achievements.
    # 2. **The prefix.** Goldberg, GSE, CODEX and RUNE write a folder named
    #    after the app id the game was told to pretend to be. The app id is
    #    read off the folder, not required up front.
    # 3. **Steam itself.** A real Steam game has both files cached on disk,
    #    so nothing needs asking for.
    #
    # And the app id, when none of those supply one, comes from Playrax —
    # which already looks a title up on the Steam store for its description
    # and keeps what it matched.

    def save_file(self, game):
        """Where this game's achievements are recorded, or ``None``."""
        folder = self.game_folder(game)
        if folder is not None:
            found = sources.find_in_game_folder(folder)
            if found:
                return found[0]

        prefix = self.api.library.prefix(game)
        if prefix is not None:
            found = sources.find_in_prefix(prefix)
            if found:
                return sources.newest(found)

        # Playrax's id, not appid_of — that asks this method, and two
        # functions asking each other is a stack overflow, not a lookup.
        appid = self.api.metadata.steam_appid(game)
        if not appid:
            return None
        found = []
        for other in self.api.library.prefixes():
            found.extend(sources.find_in_prefix(other, appid))
        return sources.newest(found)

    @staticmethod
    def game_folder(game):
        """The folder the game runs from, for the emulators that live there."""
        exe = getattr(game, "exe", "") or ""
        if not exe:
            return None
        path = Path(exe)
        if path.is_file():
            return path.parent
        return path if path.is_dir() else None

    def appid_of(self, game) -> str:
        """The Steam app id this game's achievements belong to.

        An emulator's own answer wins — it is the id the game was actually
        patched to use, and the id Steam's achievement list has to be looked
        up by for the names to match. Otherwise Playrax's, which knows one for
        almost every game whether or not it came from Steam.
        """
        cache = getattr(self, "_appids", None)
        if cache is None:
            cache = self._appids = {}
        game_id = getattr(game, "id", "")
        if game_id in cache:
            return cache[game_id]

        found = self.save_file(game)
        answer = (found.appid if found is not None and found.appid else "") or \
            self.api.metadata.steam_appid(game)
        cache[game_id] = answer
        return answer

    def steam_stats(self):
        """Steam's own cached stats folder and the account using it."""
        cached = getattr(self, "_steam_stats", None)
        if cached is not None:
            return cached
        folder = steamlocal.stats_dir(self.api.steam.root)
        account = ""
        if folder is not None:
            accounts = steamlocal.account_ids(folder)
            account = accounts[0] if accounts else ""
        cached = self._steam_stats = (folder, account)
        return cached

    def handles(self, game) -> bool:
        """Whether to offer the tab.

        Cached, because this is a predicate asked for every game on every
        redraw and answering it walks a folder.
        """
        game_id = getattr(game, "id", "")
        cache = getattr(self, "_handles", None)
        if cache is None:
            cache = self._handles = {}
        if game_id not in cache:
            cache[game_id] = self._would_show(game)
        return cache[game_id]

    def _would_show(self, game) -> bool:
        if self.save_file(game) is not None:
            return True
        appid = self.appid_of(game)
        if not appid:
            return False
        folder, account = self.steam_stats()
        if folder is not None and account:
            return bool(steamlocal.read_schema(folder, appid))
        return bool(getattr(game, "is_steam", False))

    def forget(self, game=None) -> None:
        """Look again — after a game is played, or the library is rebuilt."""
        for name in ("_handles", "_appids"):
            cache = getattr(self, name, None)
            if cache is None:
                continue
            if game is None:
                cache.clear()
            else:
                cache.pop(getattr(game, "id", ""), None)

    # ── reading ──
    def state_for(self, game):
        """``(schema, states, where)`` for a game, or ``None``.

        The schema and the state come from different places and are looked for
        separately — an emulator that records two unlocks still has twenty
        more achievements to show, and a game whose state file is empty should
        say "0 of 22", not "nothing here".
        """
        appid = self.appid_of(game)
        found = self.save_file(game)
        states: dict = {}
        where = ""

        if found is not None:
            where = found.emulator
            states = self._read_state(found)
            if found.schema_path is not None:
                own = sources.read_tenoke_schema(found.schema_path)
                if own:
                    return self._schema_from_emulator(appid, own), states, where

        built = self._local_schema(appid)
        if built is None:
            built = self.schema_for(appid)
            if built is not None and len(built):
                built = schema_mod.Schema(appid=appid, entries=dict(built.entries))
        if built is None or not len(built):
            # No description of the achievements from anywhere. The state file
            # alone is still worth showing: the keys are not pretty but the
            # count is right.
            if not states and found is None:
                return None
            built = schema_mod.Schema(appid=appid, entries={})

        if found is None:
            # A real Steam game: the state is in Steam's files beside the schema.
            folder, account = self.steam_stats()
            if folder is None or not account or not appid:
                return None
            entries = steamlocal.read(folder, appid, account)
            if not entries:
                return None
            states = {e.key: sources.Unlocked(key=e.key, earned=e.unlocked) for e in entries}
            where = "Steam"
        return built, states, where

    def _local_schema(self, appid: str):
        """Steam's own cached description of a game's achievements, if it has one.

        Works with Steam closed and no network, which is why it is tried
        before asking anything. Steam only caches a game it has shown you, so
        a non-Steam copy of something you do not own will not be here.
        """
        if not appid:
            return None
        folder, account = self.steam_stats()
        if folder is None:
            return None
        entries = steamlocal.read_schema(folder, appid)
        if not entries:
            return None
        built = schema_mod.Schema(appid=appid, entries={})
        for group in entries.values():
            for achievement in group.values():
                built.entries[achievement.key] = schema_mod.Definition(
                    key=achievement.key, name=achievement.name,
                    description=achievement.description, icon=achievement.icon,
                    icon_locked=achievement.icon_locked, hidden=achievement.hidden)
        self._merge_percentages(appid, built)
        return built

    def _schema_from_emulator(self, appid: str, own: dict) -> schema_mod.Schema:
        """A schema the emulator shipped, with Steam's rarity added if we have it."""
        built = schema_mod.Schema(appid=appid, entries={
            key: schema_mod.Definition(
                key=key, name=item.get("name") or key,
                description=item.get("description", ""), icon=item.get("icon", ""),
                icon_locked=item.get("icon_locked", ""), hidden=bool(item.get("hidden")))
            for key, item in own.items()})
        self._merge_percentages(appid, built)
        return built

    def _merge_percentages(self, appid: str, built) -> None:
        """Put Steam's global unlock percentages onto a schema from elsewhere.

        Rarity is the one thing no local file has, and the one that makes an
        achievement feel like something. It is fetched in the background and
        joined on the key, case-insensitively, because emulators disagree with
        Steam about capitalisation.
        """
        known = self._schemas.get(appid)
        if known is None:
            if self.config.get("fetch_details"):
                self._fetch_schema(appid)
            return
        by_key = {k.lower(): v for k, v in known.entries.items()}
        for key, definition in built.entries.items():
            other = by_key.get(key.lower())
            if other is not None and other.percent is not None:
                definition.percent = other.percent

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

    def _read_state(self, found) -> dict:
        """Whichever format this emulator writes."""
        if found.schema_path is not None:
            return sources.read_tenoke_state(found.path)
        return sources.read(found.path)

    def _remember(self, game) -> None:
        found = self.save_file(game)
        if found is None:
            return
        self._seen[game.id] = self._read_state(found)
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
        now = self._read_state(found)
        change = sources.compare(self._seen.get(game.id, {}), now)
        self._seen[game.id] = now
        if not change.any:
            return

        data = self.state_for(game)
        found_schema = data[0] if data else schema_mod.Schema(appid=self.appid_of(game))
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

    # ── changing a Steam achievement ──
    #
    # Reading needs nothing; changing needs Steam, because Steam holds its own
    # files open and rewrites them when it exits. So this goes through the
    # same library a game uses, in a child process — see steamworks.py for why
    # it is never done in Playrax's own.

    def can_cheat(self, game) -> bool:
        """Whether the switches should be offered for this game."""
        if not self.config.get("cheat_mode"):
            return False
        if not getattr(game, "is_steam", False):
            # Only a real Steam game. An emulator's file is the game's own
            # business and editing it behind its back breaks it as often as not.
            return False
        return steamworks.available(self.api.steam.root)

    def set_unlocked(self, game, key: str, unlocked: bool, *, on_done=None) -> None:
        """Unlock or re-lock one achievement, through Steam."""
        appid = self.appid_of(game)
        root = self.api.steam.root
        if not appid or root is None:
            return
        if not self.api.steam.is_running():
            self.api.ui.alert(
                "Steam is not running",
                "Changing an achievement means telling Steam, and there is nobody to tell. "
                "Start Steam, sign in, and try again.", kind="warning")
            return

        def work():
            return steamworks.apply(root, appid,
                                    [key] if unlocked else [],
                                    [] if unlocked else [key])

        def finished(result):
            if not result.ok:
                self.api.ui.alert("Steam would not change it", result.error, kind="error")
            else:
                self.forget(game)
                self.toast(f"{'Unlocked' if unlocked else 'Re-locked'} {key}.", "success")
            if callable(on_done):
                on_done(result.ok)

        self.run_async(work, on_done=finished,
                       on_error=lambda exc: self.api.ui.alert(
                           "Steam would not change it", str(exc), kind="error"))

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
