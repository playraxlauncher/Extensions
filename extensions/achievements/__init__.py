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

Which emulators and which formats are in ``sources.py``; what a game's own
folder says about which one it uses is in ``gamefolder.py``; where the
readable half comes from is in ``schema.py``. The approach follows
`Sentinel <https://github.com/RemakeCode/sentinel>`_, which worked out the
paths, the file formats and the order to ask Steam's sources in.
"""

from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QPixmap

from playrax.api import Extension
from playrax.api.run import fetch

from . import gamefolder
from . import schema as schema_mod
from . import sources
from . import steamlocal
from . import steamworks
from .page import AchievementsPage, ToastStack
from .stats import page as stats_page

#: Where the pop-up over the game goes, and what each is called on the page.
CORNERS = [("bottom-left", "Bottom left"), ("bottom-right", "Bottom right"),
           ("top-left", "Top left"), ("top-right", "Top right")]

SETTINGS = [
    {"key": "notify", "type": "bool", "default": True,
     "title": "Announce an achievement when it unlocks",
     "hint": "A card in the corner of the screen, over the game — the way Steam does it."},
    {"key": "notify_corner", "type": "choice", "default": "bottom-left",
     "options": [key for key, _ in CORNERS],
     "title": "Which corner the pop-up appears in",
     "hint": "Bottom left by default, which is where Steam puts it and the corner games "
             "are least likely to be using."},
    {"key": "notify_desktop", "type": "bool", "default": False,
     "title": "Also send a desktop notification",
     "hint": "A line in the desktop's notification tray as well as the card over the game. "
             "Off: the card is the announcement."},
    {"key": "notify_progress", "type": "bool", "default": False,
     "title": "Announce progress as well as unlocks",
     "hint": "Counters like \"47 of 100 wins\". Off by default: a game that counts every "
             "kill is relentless about it."},
    {"key": "fetch_details", "type": "bool", "default": True,
     "title": "Get names and pictures from Steam",
     "hint": "Off shows the raw achievement keys and no icons, and asks Steam nothing."},
    {"key": "fetch_ahead", "type": "bool", "default": True,
     "title": "Have every game's achievements ready",
     "hint": "Fetches the list and the pictures for the whole library after Playrax has started, "
             "so that a game's page is there the moment you open it."},
    {"key": "cheat_mode", "type": "bool", "default": False,
     "title": "Let me unlock and re-lock Steam achievements",
     "hint": "Adds a switch to each achievement of a Steam game. This changes your real "
             "Steam profile and other people can see it. Steam must be running."},
    {"key": "cheat_emulated", "type": "bool", "default": False,
     "title": "Let me unlock and re-lock achievements of games not on Steam",
     "hint": "Adds a switch to each achievement of a game that runs through a Steam "
             "emulator. It changes the emulator's own save file, nothing online. The game "
             "has to be closed while you do it."},
    {"key": "sort", "type": "choice", "default": "progress",
     "options": ["progress", "global", "name"],
     "title": "How the achievement list is ordered",
     "hint": "Chosen on the list itself rather than here, and remembered."},
    {"key": "poll_seconds", "type": "int", "default": 5, "min": 2, "max": 60,
     "title": "How often to look while a game is running",
     "hint": "Seconds. The file is only looked at while something is actually playing."},
]


@dataclass
class Snapshot:
    """What was read for one game, and what it was read from."""

    data: tuple | None
    places: tuple[Path, ...]
    stamp: tuple
    schema: object                      # Steam's list as it was then


def _stamp(places) -> tuple:
    """What some files look like now. A different answer means one was written to."""
    out = []
    for path in places:
        try:
            stat = path.stat()
            out.append((stat.st_mtime_ns, stat.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


class _Bridge(QObject):
    """Carries news from the fetching threads back to the interface thread.

    ``icons`` says some pictures have arrived; an open page puts them into the
    rows already drawn. ``schema`` says Steam's list for an app id has arrived
    – names, and how many players have each – and ``state`` that a game's
    file changed while it was being watched. A plain callback would be
    called on the wrong thread, and a signal queues onto the right one for us.
    """

    icons = Signal()
    schema = Signal(str)
    state = Signal(str)


class Achievements(Extension):
    """Watches the save files, and shows what is in them."""

    def activate(self) -> None:
        self.config.declare(SETTINGS)
        self.api.stats.page("Achievements", lambda ask: stats_page(self, ask), id="achievements", icon="trophy", order=55)
        self._schemas: dict[str, schema_mod.Schema] = {}
        #: Per game being watched: the file it was read from, and what was in it.
        self._seen: dict[str, tuple] = {}
        self._mtimes: dict[str, float] = {}
        self._started_at: dict[str, float] = {}
        self._appids: dict[str, str] = {}
        self._folders: dict = {}
        #: App ids being fetched now, and when others were last asked about.
        self._fetching: set[str] = set()
        self._asked: dict[str, float] = {}
        #: What was last read for each game, so opening its page is instant.
        self._snapshots: dict[str, Snapshot] = {}
        #: ``{game id: {"appid", "total"}}`` from the last time, so that a game
        #: has its tab – or does not – from the first moment.
        self._index: dict[str, dict] = {str(k): v for k, v in (
            self.api.storage.load("index.json", {}) or {}).items() if isinstance(v, dict)}
        self._index_timer = QTimer()
        self._index_timer.setSingleShot(True)
        self._index_timer.setInterval(800)
        self._index_timer.timeout.connect(self._save_index)
        #: Changes Steam has agreed to and not written to its own file yet.
        self._told_steam: dict[tuple[str, str], tuple[bool, float]] = {}
        self._to_look: deque[str] = deque()             # games waiting to be looked at
        self._to_picture: deque[str] = deque()          # and to have their pictures fetched
        self._looking = ""
        self._said_so = False
        self._closing = False
        self._icons: dict[tuple[str, str], QPixmap] = {}
        self._stack: ToastStack | None = None
        self._watching: set[str] = set()
        self._bridge = _Bridge()
        self._icon_queue: list[tuple[str, str]] = []
        self._icon_wanted: set[tuple[str, str]] = set()
        self._icon_failed: dict[tuple[str, str], int] = {}
        self._icon_running = 0
        # A moment's wait, so the whole list is queued before anything is
        # fetched rather than the first row starting a fetch of its own.
        self._icon_timer = QTimer()
        self._icon_timer.setSingleShot(True)
        self._icon_timer.setInterval(60)
        self._icon_timer.timeout.connect(self._start_icon_fetch)

        self.api.ui.game_tab("Achievements", self.tab, predicate=self.handles,
                             id="achievements", order=35)
        # The pop-up goes in an overlay so it appears over whatever screen is
        # up, which is the only way it is any use: an achievement arrives
        # while the user is looking at something else.
        self.api.ui.overlay(self.build_overlay, id="achievement_toasts")
        self.api.ui.settings_page("Achievements", self.settings_page, icon="trophy")
        if hasattr(self.api.ui, "quick_switch"):         # under Overlays in the menus over a game, from Playrax 2.57
            self.api.ui.quick_switch("Achievement pop-ups", lambda: bool(self.config.get("notify")), lambda on: self.config.set("notify", on),
                                     id="notify", icon="trophy", hint="A card when one unlocks while you play", order=10)
        # On the menu a controller's home button brings up over the game. Playrax has one since 2.24.
        if hasattr(self.api.ui, "home_card"):
            self.api.ui.home_card(self.home_card, id="achievements", order=10)
            self._bridge.state.connect(lambda _game: self.api.ui.home_changed())
            self._bridge.icons.connect(self.api.ui.home_changed)
        # And in console mode itself, for one game and for all of them. Since 2.25.
        if hasattr(self.api.library, "progress"):          # Playrax 2.61: one with all of them is taken to be completed
            self.api.library.progress(self.progress)
        if hasattr(self.api.ui, "console_page"):
            self.api.ui.console_page("Achievements", self.console_game, icon="trophy", games=True, predicate=self.known_to_have, value=self.console_count, id="game", order=10)
            self.api.ui.console_page("Achievements", self.console_games, icon="trophy", id="games", order=10)
        self.api.commands.add("refresh", "Re-read achievements for the selected game",
                              self.refresh_selected, shortcut="Ctrl+Shift+A")

        # Watching only while something is playing: the file does not change
        # when nothing is running, and a timer that polls a Wine prefix all
        # day for no reason is rude.
        self.on("game_started", self._started)
        self.on("game_stopped", self._stopped)
        self._timer = QTimer()
        self._timer.timeout.connect(self._poll)

        # After the window is up and the library is in it. When this is
        # switched on later than that, there is no such event left to wait for.
        self.on("app_started", lambda *_: self._begin())
        self.on("app_quit", lambda *_: self._stop_working())
        self.on("game_added", lambda game: self.look_at(game))
        self.on("game_removed", self._game_gone)
        self.on("game_updated", self._game_updated)
        self.config.on_change(self._settings_changed)
        if self.api.window is not None:
            self._begin()

    @property
    def icons_ready(self):
        """Emitted when some achievement pictures have been fetched."""
        return self._bridge.icons

    @property
    def schema_ready(self):
        """Emitted with an app id when Steam's list for it has been fetched."""
        return self._bridge.schema

    @property
    def state_changed(self):
        """Emitted with a game's id when its achievements changed while it ran."""
        return self._bridge.state

    # ── how the list is ordered ──
    def sort_order(self) -> str:
        """``progress`` | ``global`` | ``name`` – remembered between games."""
        from .page import SORTS
        chosen = str(self.config.get("sort") or "progress")
        return chosen if chosen in {key for key, *_ in SORTS} else "progress"

    def set_sort_order(self, order: str) -> None:
        self.config.set("sort", order)

    def deactivate(self) -> None:
        self._stop_working()
        if self._index_timer.isActive():
            self._index_timer.stop()
            self._save_index()
        self._timer.stop()
        self._icon_timer.stop()
        self._watching.clear()
        self._icon_queue.clear()

    # ── finding a game's achievements ──
    #
    # Four places, because there are four kinds of game:
    #
    # 1. **The game's own folder.** TENOKE keeps everything there — the app
    #    id, the whole schema and the unlock state — and a Goldberg can be set
    #    up to. Even when it does not, the emulator's config is there, and it
    #    names the app id the save folder is called after.
    # 2. **The prefix.** Goldberg, GSE, CODEX, RUNE and Online-Fix write a
    #    folder named after the app id the game was told to pretend to be.
    # 3. **Linux itself.** A native game patched with Goldberg's Linux build
    #    saves under ~/.local/share the same way.
    # 4. **Steam.** A real Steam game – or a native one run against the real
    #    Steam library – has both files cached on disk, so nothing needs
    #    asking for.
    #
    # And the app id, when none of those supply one, comes from Playrax —
    # which already looks a title up on the Steam store for its description
    # and keeps what it matched.

    def folder_info(self, game):
        """What the game's own folder says, read once per game and kept.

        ``None`` for a game with no folder of its own – a Steam game, or an
        extension's game that has no executable.
        """
        game_id = getattr(game, "id", "")
        cache = self._folders
        if game_id in cache:
            return cache[game_id]
        info = None
        if not getattr(game, "is_steam", False):
            root = self.game_folder(game)
            if root is not None:
                shallow = gamefolder.broad(root, self._games_folder())
                info = gamefolder.scan(root, depth=0 if shallow else gamefolder.MAX_DEPTH)
        cache[game_id] = info
        return info

    def game_folder(self, game):
        """The folder a game lives in, worked out from its executable."""
        exe = getattr(game, "exe", "") or ""
        if not exe:
            return None
        return gamefolder.game_root(Path(exe), self._games_folder())

    def _games_folder(self) -> Path | None:
        """Where Playrax keeps games, if this Playrax has the setting."""
        try:
            told = self.api.settings.get("games_folder")
        except Exception:                       # noqa: BLE001 – an older Playrax
            return None
        return Path(str(told)).expanduser() if told else None

    def _run_folder(self, game) -> Path | None:
        """The folder the game runs in, which is where TENOKE writes its state."""
        entry = getattr(game, "entry", None) or {}
        told = str(entry.get("workdir") or "").strip() if isinstance(entry, dict) else ""
        if told:
            return Path(told).expanduser()
        exe = getattr(game, "exe", "") or ""
        if not exe:
            return None
        path = Path(exe).expanduser()
        return path if path.is_dir() else path.parent

    def _saves_names(self, info) -> tuple[str, ...]:
        """Save folders a Goldberg config renamed from ``GSE Saves``."""
        if info is None:
            return ()
        return tuple(dict.fromkeys(g.saves_name for g in info.gbe
                                   if g.saves_name and g.saves_name != "GSE Saves"))

    def _native(self, game) -> bool:
        return getattr(game, "platform", "windows") == "linux" \
            or self.api.library.prefix(game) is None

    def save_file(self, game):
        """Where this game's achievements are recorded, or ``None``.

        Only a file that is there. :meth:`expected_save` says where one will
        be for a game that has not recorded anything yet.
        """
        info = self.folder_info(game)
        appids = list(info.appids) if info is not None else []

        # 1. Beside the game.
        if info is not None:
            local = [sources.tenoke_save(config, self._run_folder(game) or info.root)
                     for config in info.tenoke]
            for gbe in info.gbe:
                if gbe.local_save is not None:
                    local.extend(sources.find_in_local_save(gbe.local_save, gbe.appid))
            for folder in info.local_saves:
                for appid in appids or [""]:
                    local.extend(sources.find_in_local_save(folder, appid))
            local = [save for save in local if save.exists]
            if local:
                return sources.newest(local)

        # 2. and 3. In the game's prefix, or on Linux itself – by the app id
        # its own config names when there is one, so another game's folder in
        # a shared prefix is never picked up by mistake.
        extra = self._saves_names(info)
        prefix = self.api.library.prefix(game)
        found = []
        for appid in appids:
            if prefix is not None:
                found.extend(sources.find_in_prefix(prefix, appid, extra))
            found.extend(sources.find_native(appid, extra))
        if found:
            return sources.newest(found)
        if prefix is not None:
            everything = sources.find_in_prefix(prefix, "", extra)
            # Without an id to go by, the newest save in the game's own prefix
            # is the game's. Not when its config named one: an emulator saves
            # under exactly the id it was given, so that id not being there
            # means the game has not saved yet – not that somebody else's
            # folder in a shared prefix is this game's.
            if everything and not appids:
                return sources.newest(everything)

        # 4. Playrax's id, across every prefix. Not appid_of — that asks this
        # method, and two functions asking each other is a stack overflow,
        # not a lookup.
        appid = self.api.metadata.steam_appid(game)
        if not appid:
            return None
        found = sources.find_native(appid, extra) if self._native(game) else []
        for other in self.api.library.prefixes():
            found.extend(sources.find_in_prefix(other, appid, extra))
        return sources.newest(found)

    def expected_save(self, game):
        """Where an emulator *will* record this game's achievements.

        For a game whose emulator is installed but has not unlocked anything
        yet, so has written nothing. Knowing the path means its first unlock is
        caught the moment the file appears, and that an achievement can be
        earned by hand before the game has earned any itself.
        """
        info = self.folder_info(game)
        if info is None:
            return None
        if info.tenoke:
            return sources.tenoke_save(info.tenoke[0], self._run_folder(game) or info.root)
        appid = info.appids[0] if info.appids else ""
        if not appid:
            return None
        prefix = self.api.library.prefix(game)
        for gbe in info.gbe:
            name = gbe.saves_name or "GSE Saves"
            if gbe.local_save is not None:
                return sources.SaveFile(gbe.local_save / appid / "achievements.json", appid,
                                        "Goldberg / GSE (local)")
            if prefix is None or self._native(game):
                data = sources.native_roots()[0][1].parent
                return sources.SaveFile(data / name / appid / "achievements.json", appid,
                                        "Goldberg / GSE (Linux)")
            roots = [r for r in sources.emulator_roots(prefix, (name,))
                     if r[1].name == name]
            if roots:
                return sources.SaveFile(roots[0][1] / appid / "achievements.json", appid,
                                        "Goldberg / GSE")
        if prefix is not None:
            for _config, emulator in info.codex:
                roots = [r for r in sources.emulator_roots(prefix) if r[0] == emulator]
                if roots:
                    return sources.SaveFile(roots[0][1] / appid / "achievements.ini", appid,
                                            emulator)
            if info.onlinefix:
                roots = [r for r in sources.emulator_roots(prefix) if r[0] == "Online-Fix"]
                if roots:
                    return sources.SaveFile(roots[0][1] / appid / roots[0][2], appid,
                                            "Online-Fix")
        return None

    def appid_of(self, game) -> str:
        """The Steam app id this game's achievements belong to.

        An emulator's own answer wins — it is the id the game was actually
        patched to use, and the id Steam's achievement list has to be looked
        up by for the names to match. Then the game folder's config, then
        Playrax's, which knows one for almost every game whether or not it
        came from Steam.
        """
        game_id = getattr(game, "id", "")
        cache = self._appids
        if game_id in cache:
            return cache[game_id]
        found = self.save_file(game)
        info = self.folder_info(game)
        answer = (found.appid if found is not None and found.appid else "") or \
            (info.appids[0] if info is not None and info.appids else "") or \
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
        """Whether to offer the tab: only for a game that has achievements.

        Answered from what was found out last time, because this is asked
        every time a game is selected. A game not looked at before is asked
        what this machine alone knows about it, and Steam in the background;
        the tab comes when there turns out to be something to put in it.
        """
        known = self._index.get(getattr(game, "id", ""))
        if known is None:
            total = self._count(game)
            if total:
                self._note(game, total)
            self.look_at(game, first=True)
            return bool(total)
        if known.get("total") is None:
            self.look_at(game, first=True)
        return bool(known.get("total"))

    def _count(self, game) -> int:
        """How many achievements there are to show for a game."""
        data = self.state_for(game)
        return len(set(data[0].entries) | set(data[1])) if data is not None else 0

    def forget(self, game=None) -> None:
        """Look again — after a game is played, or the library is rebuilt."""
        for cache in (self._appids, self._folders, self._snapshots):
            if game is None:
                cache.clear()
            else:
                cache.pop(getattr(game, "id", ""), None)
        if game is None:
            self._index.clear()

    # ── having it all ready ──
    #
    # Once the window is up, every game in the library is looked at, one after
    # the other and never on the interface thread: which app id it goes by,
    # what Steam says there is to earn, and what has been earned. After that
    # its page opens from memory. Steam is only asked about a list that is not
    # on the disk or has grown old, so this is a few seconds the first time
    # and nothing much after it. The pictures come last, when every game has
    # its list, because those are what takes the time.

    #: How long after the start, so as not to be in the way of it.
    BEGIN_AFTER = 1500
    #: What is being looked at while it is pictures and not a game.
    PICTURES = "*"

    def _begin(self) -> None:
        QTimer.singleShot(self.BEGIN_AFTER, self._timer, self.survey)

    def _stop_working(self) -> None:
        self._closing = True
        self._to_look.clear()
        self._to_picture.clear()

    def survey(self) -> None:
        """Look at every game there is."""
        if self._closing or not self.config.get("fetch_ahead"):
            return
        chosen = self.api.library.selected()
        games = self.api.library.all()
        if chosen is not None:
            games = [chosen] + [g for g in games if g.id != chosen.id]
        here = {game.id for game in games}
        for gone in [game_id for game_id in self._index if game_id not in here]:
            del self._index[gone]
        for game in games:
            self.look_at(game)

    def look_at(self, game, *, first: bool = False) -> None:
        """Find out about one game in the background; ``first`` before any others waiting."""
        game_id = getattr(game, "id", "")
        if self._closing or not game_id or game_id == self._looking:
            return
        if game_id in self._to_look:
            if not first or self._to_look[0] == game_id:
                return
            self._to_look.remove(game_id)
        if first:
            self._to_look.appendleft(game_id)
        else:
            self._to_look.append(game_id)
        if not self._looking:
            self._next_look()

    def _next_look(self) -> None:
        self._looking = ""
        while self._to_look and not self._closing:
            game = self.api.library.get(self._to_look.popleft())
            if game is None:
                continue
            self._looking = game.id
            self.run_async(self._look, game,
                           on_done=lambda found, g=game: self._looked(g, found),
                           on_error=lambda exc, g=game: self._look_failed(g, exc))
            return
        if self._said_so:
            self._said_so = False
            self.api.ui.status("")
        self._next_pictures()

    def _look(self, game) -> tuple[int | None, str]:
        """``(how many there are, app id)``. ``None`` when Steam could not be asked."""
        if not self._could_have(game):
            return 0, self.appid_of(game)
        appid = self.appid_of(game)
        reached = self._bring_in(game, appid)
        total = self._count(game)
        return (total if total or reached else None), appid

    def _could_have(self, game) -> bool:
        """Whether anything records this game's achievements, before asking Steam what they are."""
        if getattr(game, "is_steam", False) or self.save_file(game) is not None \
                or self.expected_save(game) is not None:
            return True
        folder, _account = self.steam_stats()
        appid = self.appid_of(game)
        return bool(folder is not None and appid and steamlocal.schema_path(folder, appid).is_file())

    def _bring_in(self, game, appid: str) -> bool:
        """Have Steam's list for ``appid`` on the disk and no older than it should be.

        Waits for the answer, so never on the interface thread. ``False`` when
        there was no answer to be had.
        """
        if not appid or not self.config.get("fetch_details"):
            return True
        folder = self.api.storage.dir
        known = self._schemas.get(appid)
        if known is None or not len(known):
            known = schema_mod.load_cached(folder, appid)
            if known is not None:
                self._schemas[appid] = known
        if known is not None and not known.stale:
            return True
        if appid in self._fetching:
            return known is not None
        if schema_mod.recently_missed(folder, appid):
            return known is not None or schema_mod.known_to_have_none(folder, appid)
        self._fetching.add(appid)
        self._asked[appid] = time.monotonic()
        if self._to_look:
            self._said_so = True
            self.api.ui.status(f"Fetching achievements — {game.name}")
        try:
            found = schema_mod.fetch(appid)
            schema_mod.save_cached(folder, found)
        except schema_mod.SchemaError as exc:
            certain = isinstance(exc, schema_mod.NoAchievements)
            schema_mod.remember_miss(folder, appid, certain=certain)
            self.log.info("Steam had nothing about app %s: %s", appid, exc)
            return certain or known is not None
        finally:
            self._fetching.discard(appid)
        self._schemas[appid] = found
        if not found.same_as(known):
            self._bridge.schema.emit(appid)
        return True

    def _looked(self, game, found) -> None:
        total, appid = found
        self._note(game, total, appid)
        if total and self.config.get("fetch_details") and self.config.get("fetch_ahead"):
            self._to_picture.append(game.id)
        self._next_look()

    def _look_failed(self, game, exc: BaseException) -> None:
        self.log.warning("could not look for the achievements of %s: %s", game.name, exc)
        self._next_look()

    def _note(self, game, total: int | None, appid: str = "") -> None:
        """Remember how many a game has, and give or take its tab if that changed."""
        before = self._index.get(game.id)
        now = {"appid": appid or self.appid_of(game), "total": total}
        kept = self._snapshots.get(game.id)
        if total and kept is not None and kept.data is not None:
            now["done"] = sum(1 for one in kept.data[1].values() if one.earned)
        if now == before:
            return
        self._index[game.id] = now
        self._index_timer.start()
        if before is not None and bool(before.get("total")) != bool(total) or before is None and total:
            self.api.ui.tabs_changed()

    def progress(self, game) -> tuple[int, int] | None:
        """``(got, there are)``, from the last look. Playrax asks this of every game, so nothing is read for it."""
        known = self._index.get(getattr(game, "id", "")) or {}
        return (known["done"], known["total"]) if "done" in known and known.get("total") else None

    def _save_index(self) -> None:
        self.api.storage.save("index.json", self._index)

    def _next_pictures(self) -> None:
        """Fetch one game's missing pictures, then the next one's."""
        while self._to_picture and not self._to_look and not self._looking and not self._closing:
            game = self.api.library.get(self._to_picture.popleft())
            snapshot = self._snapshots.get(game.id) if game is not None else None
            if snapshot is None or snapshot.data is None:
                continue
            schema = snapshot.data[0]
            names = [d.icon for d in schema.entries.values() if d.icon]
            if not names:
                continue                     # which of them are missing is found out over there: that asks the disk for each
            self._looking = self.PICTURES

            def done(finished, game_id=game.id):
                if not finished:
                    self._to_picture.append(game_id)
                self._next_look()

            self.run_async(self._fetch_pictures, schema.appid, names, on_done=done,
                           on_error=lambda _exc: self._next_look())
            return

    def _fetch_pictures(self, appid: str, names) -> bool:
        """Fetch them one by one. ``False`` when something more pressing came along."""
        missed = 0
        for name in names:
            # A game somebody has just added is not kept waiting behind a few
            # thousand pictures.
            if self._closing or self._to_look:
                return False
            if schema_mod.cached_icon(self.api.storage.dir, appid, name, fetch=fetch) is None:
                missed += 1
                if missed >= 5:                 # the network has gone, more likely than not
                    break
        return True

    def _game_gone(self, game) -> None:
        self.forget(game)
        if self._index.pop(getattr(game, "id", ""), None) is not None:
            self._index_timer.start()

    def _game_updated(self, game, what="") -> None:
        """Playrax found out which Steam game this is, or somebody corrected it."""
        known = self._index.get(getattr(game, "id", ""))
        if what != "metadata" or known is None or known.get("total"):
            return
        if self.api.metadata.steam_appid(game) not in ("", known.get("appid")):
            self.forget(game)
            self.look_at(game, first=True)

    def _settings_changed(self, _values, changed) -> None:
        if {"fetch_details", "fetch_ahead"} & set(changed):
            self.survey()

    def opened(self, game) -> None:
        """A game's page was opened: see whether Steam has anything new for it."""
        appid = self.appid_of(game)
        for key in [k for k in self._icon_failed if k[0] == appid]:
            del self._icon_failed[key]
        known = self.schema_for(appid) if appid else None
        if known is not None and known.older_than(schema_mod.OPEN_AGE):
            self._fetch_schema(appid)

    def stamp(self, game):
        """What the files behind a game's page look like now. It is asked often, so it is quick."""
        kept = self._snapshots.get(getattr(game, "id", ""))
        return _stamp(kept.places) if kept is not None else None

    def installed_dlc(self, game) -> set[str] | None:
        """The app ids of the DLC that is installed, or ``None`` when there is no telling."""
        if not getattr(game, "is_steam", False):
            return None
        path = self.api.steam.manifest_path(str(game.appid))
        try:
            text = path.read_text(encoding="utf-8", errors="replace") if path is not None else ""
        except OSError:
            text = ""
        return set(re.findall(r'"dlcappid"\s+"(\d+)"', text)) if text else None

    def folded(self, appid: str) -> dict[str, bool]:
        """``{set: folded}`` for a game whose achievements come in sets, as somebody left them."""
        kept = (self.api.storage.load("folded.json", {}) or {}).get(str(appid))
        return dict(kept) if isinstance(kept, dict) else {}

    def set_folded(self, appid: str, number: int, folded: bool) -> None:
        everything = self.api.storage.load("folded.json", {}) or {}
        everything.setdefault(str(appid), {})[str(number)] = bool(folded)
        self.api.storage.save("folded.json", everything)

    # ── reading ──
    def state_for(self, game):
        """``(schema, states, where)`` for a game, or ``None``.

        The schema and the state come from different places and are looked for
        separately — an emulator that records two unlocks still has twenty
        more achievements to show, and a game whose state file is empty should
        say "0 of 22", not "nothing here".

        Kept, with what the files it came from looked like: the same files
        and the same list from Steam give the same answer, and finding them
        means walking a prefix.
        """
        waiting = self._waiting_on_steam(game)
        kept = self._snapshots.get(game.id)
        if kept is not None and not waiting \
                and kept.schema is self._schemas.get(self.appid_of(game)) \
                and kept.stamp == _stamp(kept.places):
            return kept.data
        places: list[Path] = []
        data = self._read_state(game, places)
        self._snapshots[game.id] = Snapshot(data, tuple(places), _stamp(places),
                                            self._schemas.get(self.appid_of(game)))
        return data

    def _waiting_on_steam(self, game) -> bool:
        now = time.monotonic()
        for key in [k for k, (_on, until) in self._told_steam.items() if until < now]:
            del self._told_steam[key]
            self._snapshots.pop(key[0], None)
        return any(game_id == game.id for game_id, _key in self._told_steam)

    def _read_state(self, game, places: list[Path]):
        appid = self.appid_of(game)
        found = self.save_file(game)
        expected = None if found is not None else self.expected_save(game)
        states: dict = {}
        where = ""
        folder, account = self.steam_stats()
        places.extend(save.path for save in (found, expected) if save is not None)
        if folder is not None and appid:
            places += [steamlocal.schema_path(folder, appid), steamlocal.stats_path(folder, appid, account)]
        if found is not None:
            where = found.emulator
            states = sources.read_state(found)

        built = self._emulator_schema(game, found or expected, appid)
        if built is None:
            built = self._local_schema(appid)
        if built is None:
            known = self.schema_for(appid) if appid else None
            built = schema_mod.Schema(appid=appid, entries={
                key: replace(definition) for key, definition in known.entries.items()},
                groups=dict(known.groups)) if known is not None else schema_mod.Schema(appid=appid)

        if found is None:
            # An emulator installed in the game records this copy's progress,
            # and the Steam account's – for a game also owned on Steam – is a
            # different copy's. Online-Fix is the exception: it runs the game
            # through the real Steam client, so Steam's is the one it has.
            emulated = expected is not None and expected.emulator != "Online-Fix"
            entries = steamlocal.read(folder, appid, account) \
                if folder is not None and account and appid and not emulated else []
            if entries:
                # A real Steam game, or a native one run against the real Steam
                # library: the state is in Steam's files beside the schema.
                states = {e.key: sources.Unlocked(key=e.key, earned=e.unlocked, earned_at=e.unlocked_at)
                          for e in entries}
                where = "Steam"
            elif getattr(game, "is_steam", False) and not emulated and len(built):
                # One Steam has not kept anything about on this machine, which
                # is a game nobody has started here. All of it is still to do.
                where = "Steam"
            elif expected is not None and len(built):
                # The emulator is there and has not recorded anything yet.
                where = expected.emulator
            else:
                return None
        elif not len(built) and not states:
            return None
        for (game_id, key), (unlocked, _until) in list(self._told_steam.items()):
            if game_id == game.id:
                states[key] = sources.Unlocked(key=key, earned=unlocked)
        return built, _match_keys(states, built), where

    def _emulator_schema(self, game, save, appid: str):
        """The list an emulator shipped with the game, with Steam's rarity added."""
        own = None
        if save is not None and save.schema_path is not None:
            own = sources.read_tenoke_schema(save.schema_path)
        if not own:
            info = self.folder_info(game)
            for gbe in (info.gbe if info is not None else []):
                if gbe.schema is not None and (not gbe.appid or not appid or gbe.appid == appid):
                    own = gamefolder.read_gbe_schema(gbe.schema)
                    if own:
                        break
        if not own:
            return None
        return self._schema_from_emulator(appid, own)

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
        built = schema_mod.Schema(appid=appid, entries={}, groups=steamlocal.read_groups(folder, appid))
        for group in entries.values():
            for achievement in group.values():
                built.entries[achievement.key] = schema_mod.Definition(
                    key=achievement.key, name=achievement.name,
                    description=achievement.description, icon=achievement.icon,
                    icon_locked=achievement.icon_locked, hidden=achievement.hidden,
                    group=achievement.group)
        self._add_from_steam(appid, built, new_ones=True)
        return built

    def _schema_from_emulator(self, appid: str, own: dict) -> schema_mod.Schema:
        """A schema the emulator shipped, with Steam's rarity added if we have it."""
        built = schema_mod.Schema(appid=appid, entries={
            key: schema_mod.Definition(
                key=key, name=item.get("name") or key,
                description=item.get("description", ""), icon=item.get("icon", ""),
                icon_locked=item.get("icon_locked", ""), hidden=bool(item.get("hidden")))
            for key, item in own.items()})
        self._add_from_steam(appid, built)
        return built

    def _add_from_steam(self, appid: str, built, *, new_ones: bool = False) -> None:
        """Put what only Steam's own list has onto one from elsewhere: rarity, and the sets.

        Rarity is the one thing no local file has, and the one that makes an
        achievement feel like something. It comes from the cached copy of
        Steam's list, which is on disk after the first time and refreshed
        behind the page when it is old – never fetched while the page waits.
        Joined on the key, case-insensitively, because emulators disagree with
        Steam about capitalisation; then on the name, for a list that came
        from somewhere with no keys in it.

        ``new_ones`` puts in what the list here has not got yet as well. The
        file Steam keeps on this machine is only as new as the last time it
        had a reason to fetch it. Not for an emulator's: that is the list for
        the version it was made for, and the rest cannot be earned in it.
        """
        known = self.schema_for(appid) if appid else None
        if known is None or not len(known):
            return
        by_key = {k.lower(): v for k, v in known.entries.items()}
        by_name = {v.label.lower(): v for v in known.entries.values() if v.name}
        for key, definition in built.entries.items():
            other = by_key.get(key.lower()) or by_name.get(definition.label.lower())
            if other is None:
                continue
            if other.percent is not None:
                definition.percent = other.percent
            definition.archived = other.archived
            if known.groups:
                definition.group = other.group
        if known.groups:
            built.groups = dict(known.groups)
        if new_ones:
            have = {key.lower() for key in built.entries} | {d.label.lower() for d in built.entries.values()}
            for key, definition in known.entries.items():
                if key.lower() not in have and definition.label.lower() not in have:
                    built.entries[key] = replace(definition)

    def schema_for(self, appid: str) -> schema_mod.Schema:
        """Steam's description of a game's achievements, cached hard.

        Never fetched on the interface thread: what is on disk is answered at
        once, however old, and an empty schema when there is nothing — which
        draws the keys, so the list is still correct. Anything missing or old
        is fetched behind it, once a session, and the open page is told when
        it lands (:attr:`schema_ready`).
        """
        known = self._schemas.get(appid)
        if known is None:
            known = schema_mod.load_cached(self.api.storage.dir, appid) or \
                schema_mod.Schema(appid=appid)
            self._schemas[appid] = known
        if not len(known) or known.stale:
            self._fetch_schema(appid)
        return known

    def _fetch_schema(self, appid: str, *, force: bool = False) -> None:
        """Ask Steam, unless it was asked this session or said nothing lately."""
        if not appid or not self.config.get("fetch_details") or appid in self._fetching:
            return
        asked = self._asked.get(appid)
        if not force and (asked is not None and time.monotonic() - asked < schema_mod.OPEN_AGE
                          or schema_mod.recently_missed(self.api.storage.dir, appid)):
            return
        self._asked[appid] = time.monotonic()
        self._fetching.add(appid)

        def work():
            found = schema_mod.fetch(appid)
            schema_mod.save_cached(self.api.storage.dir, found)
            return found

        self.run_async(work,
                       on_done=lambda found: self._schema_ready(appid, found),
                       on_error=lambda exc: self._schema_failed(appid, exc))

    def _schema_ready(self, appid: str, found) -> None:
        self._fetching.discard(appid)
        before, self._schemas[appid] = self._schemas.get(appid), found
        self.log.info("Steam described %d achievements for app %s", len(found), appid)
        if not found.same_as(before):
            self._bridge.schema.emit(appid)
            self._count_again(appid)

    def _count_again(self, appid: str) -> None:
        """Steam's list for a game changed: so may have whether there is anything to show."""
        for game_id, known in list(self._index.items()):
            game = self.api.library.get(game_id) if known.get("appid") == appid else None
            if game is not None:
                self._note(game, self._count(game), appid)

    def _schema_failed(self, appid: str, exc: BaseException) -> None:
        self._fetching.discard(appid)
        schema_mod.remember_miss(self.api.storage.dir, appid,
                                 certain=isinstance(exc, schema_mod.NoAchievements))
        # Not an error worth telling anybody about: a game Steam does not
        # know is a normal thing to be watching, and the keys still show.
        self.log.info("Steam had nothing about app %s: %s", appid, exc)

    def icon_for(self, game, definition, appid: str = "") -> QPixmap | None:
        """An achievement's picture, from disk. Asks for it if it is not there.

        Never fetches here: this is called once per row while a list of five
        hundred is being drawn. A picture that is not on disk yet is queued,
        and the page is told when some have landed.

        ``appid`` is passed in by the page, which already knows it: working it
        out walks a prefix, and a list of five hundred achievements would
        otherwise do that five hundred times.
        """
        if not definition.icon:
            return None
        local = Path(definition.icon)
        if local.is_absolute() and local.is_file():
            # The emulator shipped it beside the game; there is nothing to ask.
            return self._pixmap((appid, definition.icon), local)
        if not self.config.get("fetch_details"):
            return None
        appid = appid or self.appid_of(game)
        key = (appid, definition.icon)
        if key in self._icons:
            return self._icons[key]
        path = schema_mod.cached_icon(self.api.storage.dir, appid, definition.icon)
        if path is None:
            self._want_icon(appid, definition.icon)
            return None
        return self._pixmap(key, path)

    def _pixmap(self, key, path: Path) -> QPixmap | None:
        if key in self._icons:
            return self._icons[key]
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            return None
        self._icons[key] = pixmap
        return pixmap

    # ── fetching the pictures ──
    #
    # There is one per achievement and a game can have five hundred, so this
    # used to start five hundred background tasks, each downloading one file.
    # That took every thread Playrax had and left the window unusable while a
    # list drew. They are queued instead, fetched by a few workers in this
    # extension's own lane, and the page is told in batches so the rows fill
    # in as they arrive rather than all at the end.

    #: How many go to one worker before it says so.
    REPORT_EVERY = 12
    #: How many workers share the queue. The lane has four threads; using all
    #: of them to hammer one CDN is neither faster nor polite.
    WORKERS = 3
    #: How often one is tried before it is left alone until the page is opened
    #: again. One that failed used to be left alone for good.
    TRIES = 3

    def _want_icon(self, appid: str, name: str) -> None:
        if not name:
            return
        key = (appid, name)
        if key in self._icon_wanted or self._icon_failed.get(key, 0) >= self.TRIES:
            return
        self._icon_wanted.add(key)
        self._icon_queue.append(key)
        # Not at once: icon_for is called in a tight loop while the list is
        # built, and starting on the first row would fetch them one at a time.
        if not self._icon_timer.isActive():
            self._icon_timer.start()

    def _start_icon_fetch(self) -> None:
        queued, self._icon_queue = self._icon_queue, []
        if not queued:
            return
        chunks = [queued[i::self.WORKERS] for i in range(self.WORKERS)]
        for chunk in chunks:
            if chunk:
                self._icon_running += 1
                self.run_async(self._fetch_icons, chunk, on_done=self._icons_done,
                               on_error=self._icons_done)

    def _fetch_icons(self, wanted) -> int:
        """Fetch a share of the queue, saying so every so often."""
        folder = self.api.storage.dir
        got = 0
        for index, key in enumerate(wanted, start=1):
            if self._closing:
                break
            path = None
            try:
                path = schema_mod.cached_icon(folder, *key, fetch=fetch)
            except Exception:                   # noqa: BLE001 – one picture of hundreds
                self.log.debug("could not fetch the icon %s for %s", key[1], key[0])
            if path is not None:
                got += 1
            else:
                self._icon_failed[key] = self._icon_failed.get(key, 0) + 1
            self._icon_wanted.discard(key)
            if got and index % self.REPORT_EVERY == 0:
                self._bridge.icons.emit()
        return got

    def _icons_done(self, _result) -> None:
        self._icon_running = max(0, self._icon_running - 1)
        self._bridge.icons.emit()
        if self._icon_queue and not self._icon_timer.isActive():
            self._icon_timer.start()

    # ── watching ──
    #
    # Every game that starts is watched, not only the ones already known to
    # have achievements: a game played for the first time has written nothing
    # yet, and the first unlock is the one most worth catching. What is
    # recorded at the start is the baseline; a file that was not there at all
    # is a baseline too – an empty one – so everything in the first version of
    # it is announced, which is what Sentinel does for a file it sees created.

    def _started(self, game) -> None:
        self.forget(game)
        self._watching.add(game.id)
        self._started_at[game.id] = time.time()
        # Record what is already there before anything is announced, so the
        # first poll of a game does not report its whole back catalogue.
        self._remember(game)
        interval = max(2, int(self.config.get("poll_seconds") or 5)) * 1000
        self._timer.setInterval(interval)
        if not self._timer.isActive():
            self._timer.start()

    def _stopped(self, game, *_rest) -> None:
        game_id = getattr(game, "id", game)
        self._watching.discard(game_id)
        if not self._watching:
            self._timer.stop()
        if not hasattr(game, "id"):
            return
        # One last look: the last achievement of a session is usually written
        # as the game shuts down, after the final poll.
        QTimer.singleShot(1500, lambda: self._finish(game))

    def _finish(self, game) -> None:
        self._check(game)
        # A game played for the first time may only now have a file, and so
        # only now a tab.
        self._read_again(game)
        # Steam writes its own a little after the game has gone.
        QTimer.singleShot(6000, self._timer, lambda: self._read_again(game))

    def _read_again(self, game) -> None:
        self.forget(game)
        total = self._count(game)
        if total:
            self._note(game, total)
        self._bridge.state.emit(game.id)

    def _remember(self, game) -> None:
        found = self.save_file(game)
        if found is None:
            expected = self.expected_save(game)
            self._seen[game.id] = (expected.path if expected is not None else None,
                                   sources.Baseline())
            self._mtimes[game.id] = 0.0
            return
        self._seen[game.id] = (found.path, sources.Baseline(sources.read_state(found)))
        self._mtimes[game.id] = found.mtime

    def _poll(self) -> None:
        for game_id in list(self._watching):
            game = self.api.library.get(game_id)
            if game is not None:
                self._check(game)

    def _check(self, game) -> None:
        """Look at the file, and announce whatever is new since last time."""
        # Asked afresh each time: a file that was not there when the game
        # started appears with its first unlock.
        self._appids.pop(game.id, None)
        found = self.save_file(game)
        if found is None:
            return
        mtime = found.mtime
        path, before = self._seen.get(game.id, (None, None))
        if path == found.path and mtime and self._mtimes.get(game.id) == mtime:
            return                              # untouched since we last read it
        self._mtimes[game.id] = mtime
        now = sources.read_state(found)
        if path is not None and path != found.path:
            # A different file from the one the game started with. It is new
            # if it was not there then, and anything in it from before this
            # session is not news.
            before = sources.Baseline()
        change = sources.compare(before, now)
        self._seen[game.id] = (found.path, sources.Baseline(now))
        started = self._started_at.get(game.id, 0.0)
        unlocked = [entry for entry in change.unlocked
                    if not entry.earned_at or entry.earned_at >= started - 60]
        if not unlocked and not change.progressed:
            return

        data = self.state_for(game)
        found_schema = data[0] if data else schema_mod.Schema(appid=self.appid_of(game))
        lookup = {key.lower(): key for key in found_schema.entries}
        for entry in unlocked:
            self._announce(game, found_schema.get(lookup.get(entry.key.lower(), entry.key)))
        if self.config.get("notify_progress"):
            for entry in change.progressed:
                definition = found_schema.get(lookup.get(entry.key.lower(), entry.key))
                self.toast(f"{definition.label} — {entry.progress} of {entry.target}", "info")
        self._bridge.state.emit(game.id)

    def _announce(self, game, definition) -> None:
        """Say so, over the game.

        The game is what is on the screen when an achievement unlocks, so that
        is where the announcement has to be. Playrax's own overlay draws
        inside its window, which is behind the game at exactly that moment, so
        it is the fallback rather than the plan — used when the session cannot
        put a window over everything, and when Playrax is what you are looking
        at anyway.
        """
        self.log.info("%s unlocked %s", game.name, definition.label)
        if not self.config.get("notify"):
            return
        icon = self.icon_for(game, definition)
        heading = "Achievement unlocked"
        if definition.rarity:
            heading += f" · {definition.rarity}"
        note = (f"{definition.percent:.1f}% of players have this"
                if definition.percent is not None else game.name)
        rare = definition.percent is not None and definition.percent < 5

        over_the_game = self.api.ui.screen_notice(
            heading, definition.label, note=note,
            icon=self.icon_path(game, definition),
            corner=str(self.config.get("notify_corner") or "bottom-left"),
            highlight=rare)
        if not over_the_game and self._stack is not None:
            self._stack.show_unlock(definition, icon)
        if self.config.get("notify_desktop"):
            self.notify(heading, f"{definition.label} — {game.name}")

    def icon_path(self, game, definition, appid: str = "") -> str:
        """The achievement's picture as a file on disk, for the pop-up.

        The card over the game is drawn in a process of its own, which cannot
        be handed a pixmap – only a path to open.

        From the disk only. This is called the instant an achievement unlocks,
        on the interface thread, and a card that waits for a download is a card
        that arrives after the moment it is about. A picture that is not there
        is asked for in the background, so the next one has it, and this one
        goes out without it.
        """
        if not definition.icon:
            return ""
        appid = appid or self.appid_of(game)
        found = schema_mod.cached_icon(self.api.storage.dir, appid, definition.icon)
        if found is None:
            self._want_icon(appid, definition.icon)
            return ""
        return str(found)

    # ── on the home menu, over a game ──
    def home_card(self, game):
        """How far somebody is in the game they are playing, or ``None`` for one without achievements."""
        from playrax.api.types import HomeCard

        from .page import listed
        if game is None or not self.handles(game):
            return None
        data = self.state_for(game)
        if data is None:
            return None
        schema, states, _where = data
        keys, earned = listed(schema, states)
        if not keys:
            return None
        newest = sorted(earned, key=lambda k: states[k].earned_at or 0, reverse=True)
        pictures = [path for path in (self.icon_path(game, schema.get(k), schema.appid) for k in newest[:5]) if path]
        note = f"Latest: {schema.get(newest[0]).label}" if newest else "None unlocked yet"
        return HomeCard("Achievements", note, f"{len(earned)} / {len(keys)}", len(earned) / len(keys), "trophy", pictures, page=lambda: self.home_page(game))

    def home_page(self, game):
        """All of them as a wall of badges: what is new first, and what is left with the easiest at the top. The one that is chosen says what it is for."""
        from playrax.api.types import ConsolePage
        parts = self.parts(game, dates=True)
        if not parts:
            return None
        many = {heading: len(rows) for heading, rows in parts}
        have = next((n for heading, n in many.items() if heading.startswith("Unlocked")), 0)
        whole = sum(many.values())

        return ConsolePage("Achievements", f"{100 * have // whole} % done" if have < whole else "All of them unlocked", value=f"{have} / {whole}", share=have / whole,
                           tabs=[(heading, lambda rows=rows: self.badges(rows)) for heading, rows in parts])

    @staticmethod
    def badges(rows) -> list:
        from playrax.api.types import ConsoleRow
        return [ConsoleRow(r.words, r.hint, r.value, r.icon, r.picture, r.share, r.dim, look="badge") for r in rows]

    def parts(self, game, *, dates: bool = False) -> list[tuple[str, list]]:
        """What somebody has and what is left, each under its heading. A secret one keeps its secret."""
        from playrax.api.types import HomeRow

        from .page import _when, groups_for, listed
        data = self.state_for(game)
        if data is None:
            return []
        schema, states, _where = data
        keys, earned = listed(schema, states)
        found = dict(groups_for("progress", schema, states, keys, earned))
        parts = []
        for part, heading in (("unlocked", "Unlocked"), ("locked", "Still locked")):
            some = found.get(part) or []
            if not some:
                continue
            out = []
            parts.append((f"{heading} \u00b7 {len(some)}", out))
            for key in some:
                about, state, locked = schema.get(key), states.get(key), part == "locked"
                secret = locked and about.hidden
                target = (getattr(state, "target", 0) or about.target) if locked else 0
                so_far = getattr(state, "progress", 0) or 0
                out.append(HomeRow(about.label, "A secret one. What it is for shows once you have it." if secret else about.description,
                                   "  \u00b7  ".join(filter(None, (_when(getattr(state, "earned_at", 0) or 0) if dates and not locked else "",
                                                               f"{about.percent:.0f} %" if about.percent is not None else ""))), "trophy", self.icon_path(game, about, schema.appid),
                                   min(1.0, so_far / target) if target and so_far else -1.0, dim=locked))
        return parts

    # ── in console mode ──
    def known_to_have(self, game) -> bool:
        """The same as :meth:`handles`, without waiting for anything: it is asked while somebody goes along a shelf."""
        known = self._index.get(getattr(game, "id", ""))
        if known is None or known.get("total") is None:
            self.look_at(game, first=True)
        return bool(known and known.get("total"))

    def console_count(self, game) -> str:
        """How many of how many, from what was last read."""
        from .page import listed
        kept = self._snapshots.get(getattr(game, "id", ""))
        if kept is None or kept.data is None:
            return ""
        keys, earned = listed(kept.data[0], kept.data[1])
        return f"{len(earned)} / {len(keys)}" if keys else ""

    def console_game(self, game):
        """The achievements of one game, as a page there."""
        from playrax.api.types import ConsolePage

        from .page import listed
        data = self.state_for(game) if game is not None else None
        if data is None:
            return None
        keys, earned = listed(data[0], data[1])
        if not keys:
            return None
        parts = self.parts(game, dates=True)
        return ConsolePage(game.name, f"{len(earned)} of {len(keys)} unlocked  \u00b7  {100 * len(earned) // len(keys)} %", share=len(earned) / len(keys),
                           tabs=[(heading, lambda rows=rows: self.badges(rows)) for heading, rows in parts])

    def console_games(self, _game=None):
        """Every game with achievements, what was played last first."""
        from playrax.api.types import ConsolePage, ConsoleRow

        from .page import listed
        some, all_of_them = [], 0
        for game_id, kept in list(self._snapshots.items()):
            game = self.api.library.get(game_id) if kept.data is not None else None
            if game is None:
                continue
            schema, states, _where = kept.data
            keys, earned = listed(schema, states)
            if not keys:
                continue
            all_of_them += len(earned)
            newest = max(earned, key=lambda k: states[k].earned_at or 0, default=None)
            picture = self.api.artwork.path(game, "hero") or self.api.artwork.path(game, "cover") or ""
            row = ConsoleRow(game.name, f"Latest: {schema.get(newest).label}" if newest else "None unlocked yet", f"{len(earned)} / {len(keys)}", picture=str(picture),
                             share=len(earned) / len(keys), id=game.id, page=lambda game=game: self.console_game(game))
            some.append((self.api.library.last_played(game) or 0, len(earned), row))
        some.sort(key=lambda one: (-one[0], -one[1], one[2].words.lower()))
        rows = [row for _when_, _many, row in some] or [ConsoleRow("Nothing yet", "Games with achievements show up here once they have been looked at.")]
        return ConsolePage("Achievements", f"{all_of_them} unlocked in {len(some)} games" if some else "", rows, cards=bool(some))

    # ── what it puts on the screen ──
    def tab(self, game, parent):
        return AchievementsPage(self, game, parent)

    def build_overlay(self, parent):
        self._stack = ToastStack(parent)
        return self._stack

    # ── changing an achievement by hand ──
    #
    # A Steam game is changed through Steam, because Steam holds its own files
    # open and rewrites them when it exits – see steamworks.py for why that is
    # done in a child process and never in Playrax's own.
    #
    # A game run through an emulator is changed in the emulator's own file,
    # which is the whole record: the emulator reads it back the next time the
    # game starts. Never while the game is running, because the emulator keeps
    # its own copy then and writes it straight back over the change.

    def can_cheat(self, game) -> bool:
        """Whether the switches should be offered for this game."""
        if getattr(game, "is_steam", False):
            if not self.config.get("cheat_mode"):
                return False
            return steamworks.available(self.api.steam.root)
        if not self.config.get("cheat_emulated"):
            return False
        return self.editable_save(game) is not None

    def editable_save(self, game):
        """The emulator file an achievement can be changed in, or ``None``.

        One that is not there yet is fine for the emulators whose format is
        known exactly – Goldberg, CODEX, RUNE and TENOKE write it the same way
        every time. Online-Fix's is only edited once it has written one, so
        there is a file to copy the layout from.
        """
        save = self.save_file(game) or self.expected_save(game)
        if save is None:
            return None
        if save.emulator == "Online-Fix" and not save.exists:
            return None
        return save

    def set_unlocked(self, game, key: str, unlocked: bool, *, on_done=None) -> None:
        """Unlock or re-lock one achievement, through Steam or in the emulator's file."""
        if not getattr(game, "is_steam", False):
            ok = self._set_emulated(game, key, unlocked)
            if callable(on_done):
                on_done(ok)
            return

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
                # Steam writes it down when it gets round to it; until then its
                # file still says what was true before.
                self._told_steam[game.id, key] = (unlocked, time.monotonic() + 20)
                self.forget(game)
            if callable(on_done):
                on_done(result.ok)

        self.run_async(work, on_done=finished,
                       on_error=lambda exc: self.api.ui.alert(
                           "Steam would not change it", str(exc), kind="error"))

    def _set_emulated(self, game, key: str, unlocked: bool) -> bool:
        save = self.editable_save(game)
        if save is None:
            return False
        if self.api.process.is_running(game):
            self.api.ui.alert(
                "Close the game first",
                f"{game.name} is running, and its emulator keeps its own copy of what is "
                "unlocked while it does – it would write that straight back over this change. "
                "Quit the game and try again.", kind="warning")
            return False
        # The spelling the file already uses, if it has this one at all.
        current = sources.read_state(save) if save.exists else {}
        written = next((k for k in current if k.lower() == key.lower()), key)
        try:
            sources.write(save, written, unlocked)
        except OSError as exc:
            self.api.ui.alert("The achievement could not be changed", str(exc), kind="error")
            return False
        self.log.info("%s %s for %s in %s", "unlocked" if unlocked else "re-locked", key,
                      game.name, save.path)
        # What is on disk now is what the game will start from; the change
        # was made here and is not news to announce at the next launch.
        if game.id in self._seen:
            self._seen[game.id] = (save.path, sources.Baseline(sources.read_state(save)))
            self._mtimes[game.id] = save.mtime
        self.forget(game)
        return True

    def refresh_selected(self) -> None:
        game = self.api.library.selected()
        if game is None:
            self.toast("Pick a game with achievements first.", "info")
            return
        self.forget(game)
        appid = self.appid_of(game)
        if not self.handles(game):
            self._fetch_schema(appid, force=True)
            self.toast(f"{game.name} has no achievements that Playrax knows of.", "info")
            return
        self._mtimes.pop(game.id, None)
        self._fetch_schema(appid, force=True)
        self._check(game)
        self._bridge.state.emit(game.id)

    def _corner_row(self):
        """Which corner the pop-up goes in, and a line saying what it is for."""
        from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
        from playrax.api.ui import Segmented, label

        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(1)
        text.addWidget(label("Which corner the pop-up appears in"))
        text.addWidget(label("Bottom left by default, which is where Steam puts it and the "
                             "corner games are least likely to be using.",
                             "faint", wrap=True, size=8))
        line.addLayout(text, 1)
        picker = Segmented(CORNERS)
        picker.set_value(str(self.config.get("notify_corner") or "bottom-left"))
        picker.changed.connect(lambda key: self.config.set("notify_corner", key))
        line.addWidget(picker, 0)
        return row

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
            if field["type"] == "bool":
                row = ToggleRow(field["title"], field.get("hint", ""),
                                bool(self.config.get(field["key"])))
                row.toggled.connect(
                    lambda value, key=field["key"]: self.config.set(key, bool(value)))
                card.add(row)
            elif field["key"] == "notify_corner":
                card.add(self._corner_row())
        lay.addWidget(card)

        if not self.api.ui.screen_notices_available():
            lay.addWidget(label(
                "This session cannot put a window over everything, so the pop-up appears "
                "inside Playrax instead of over the game. On Wayland that needs the "
                "layer-shell support Playrax uses for it; on X11 it always works.",
                "faint", wrap=True, size=8))

        card = Card()
        card.add(label("Where it looks", bold=True))
        for name, relative, filename in sources.EMULATORS:
            relative = relative.replace("users/*/", "users/<you>/")
            card.add(label(f"{name} — drive_c/{relative}/<appid>/{filename}",
                           "faint", wrap=True, size=8))
        for name, folder, filename in sources.NATIVE:
            card.add(label(f"{name} — ~/.local/share/{folder}/<appid>/{filename}",
                           "faint", wrap=True, size=8))
        card.add(label("TENOKE — tenoke.ini anywhere in the game's folder, and "
                       "SteamData/user_stats.ini beside the game", "faint", wrap=True, size=8))
        card.add(label("Goldberg set up to save beside the game — steam_settings/configs.user.ini "
                       "(local_save_path), or local_save.txt", "faint", wrap=True, size=8))
        card.add(label("Steam — its own cached stats, for Steam games and for native games "
                       "run against the real Steam library", "faint", wrap=True, size=8))
        lay.addWidget(card)
        lay.addStretch()
        return widget


def _match_keys(states: dict, schema) -> dict:
    """The state, keyed the way the schema spells each key.

    Emulators disagree with Steam about capitals – TENOKE writes every key in
    lower case – and a key matched only as written shows up twice: once from
    the list, locked, and once from the file, unlocked.
    """
    spelled = {key.lower(): key for key in schema.entries}
    out = {}
    for key, entry in states.items():
        right = spelled.get(key.lower(), key)
        out[right] = entry if right == key else replace(entry, key=right)
    return out
