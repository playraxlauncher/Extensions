"""Games for consoles, handhelds and old computers, in the library like any other.

Somebody says which folders theirs are in. Playrax looks through them, gives
each game its name and pictures, and starts it with one press. Most systems it
plays itself, in a player of its own with Playrax's menu over it (``player/``
and ``cores.py``); for the machines that need more, it fetches the emulator
and starts it straight into the game (``emulators.py``).

No game is ever fetched: those come from whoever owns them. A file from the
console itself is, but only where its maker gives it to everybody or there is a
free one in its place – ``official.py`` has all there are.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
from fnmatch import fnmatch
from pathlib import Path

import requests

from playrax.api import ArtworkProvider, Extension, GameProvider, LibraryFilter, tr
from playrax.api.game import LaunchPage
from playrax.api.run import UA, Cancelled, LaunchPlan, Progress, Step, StepError, apply_wrappers, split_command, unpack

from . import cores, emulators, official, roms, session, systems
from .emulators import Where
from .facts import Facts

HERE = Path(__file__).resolve().parent

#: Files in a folder of arcade games that are parts of machines and not games.
PARTS = {"neogeo", "pgm", "qsound", "qsound_hle", "decocass", "cvs", "isgsm", "skns", "ym2608", "midssio", "nmk004", "cchip", "bubsys", "stvbios",
         "naomi", "naomi2", "naomigd", "awbios", "hikaru", "konamigv", "konamigx", "cpzn1", "cpzn2", "tps", "taitofx1", "atluspsx", "acpsx", "psarc95",
         "namcoc69", "namcoc70", "namcoc75", "k573", "sys573", "aleck64", "megatech", "megaplay", "nss", "playch10", "crysbios", "coh1000c", "coh1002m"}
ARCADE = ("arcade", "neogeo", "naomi")
#: How long it is believed that an emulator, a core or a BIOS is or is not here.
LOOK_AGAIN = 6.0
#: What was first choice before Playrax had a player of its own: kept for whoever has it, since their saves are in it.
BEFORE = {"gc": "dolphin", "wii": "dolphin", "gba": "mgba", "nds": "melonds", "3ds": "azahar", "dreamcast": "flycast", "psx": "duckstation", "psp": "ppsspp"}
#: Systems played with a keyboard: the keys go to the game.
COMPUTERS = {"c64", "amiga", "atarist", "msx", "zxspectrum", "amstradcpc", "x68000", "dos", "scummvm"}
#: Systems with a stick of their own, where the left one is not a second cross.
STICKS = {"n64", "gc", "wii", "psx", "psp", "dreamcast", "saturn", "3ds", "naomi"}
#: Systems played by touching or pointing.
POINTED = {"nds", "3ds", "wii", "dos", "scummvm"}
#: What the player says, in Playrax's language.
WORDS = ("gone", "refused", "no_gl", "close_hint", "paused", "resume", "save", "load", "reset", "quit", "slot", "empty", "no_states", "saved", "loaded",
         "bad_state", "shot", "disc")


def tell_apart(games: list[dict]) -> None:
    """Two copies of one game for one system are called what tells them apart: where they are from."""
    same: dict[tuple, list[dict]] = {}
    for game in games:
        same.setdefault((game["system"], game["name"].lower()), []).append(game)
    for group in same.values():
        if len(group) > 1:
            for game in group:
                said = " ".join(f"({part})" for part in re.findall(r"\(([^)]*)\)", game["stem"]))
                game["name"] += f" {said}" if said else ""


class _Launcher:
    """What Playrax's page for start options wants to know of a game."""

    def __init__(self, ext, key: str):
        self.launch_entry = lambda: ext.launch_entry(key)
        self.save_launch_entry = lambda entry: ext.save_launch_entry(key, entry)


class Emulation(Extension):
    def activate(self) -> None:
        self.found = self.api.storage.store("games.json")          # {"at", "games": [what roms.Rom is, and "about"]}
        self.chosen = self.api.storage.store("chosen.json")        # {game: how somebody wants it started}
        self.told = self.api.storage.store("descriptions.json")    # {game: {"at", "description", …}}
        self.facts = Facts(self.api.storage.path("facts", "x").parent, self.log)
        self._looked: dict = {}
        self._searching = False
        self._again = False
        self.so_far: dict[str, int] = {}                           # how many a search has come across until now, by system
        self._left_waiting = ""                                    # a console whose window was closed before its games were found
        self._stop = threading.Event()
        self._filters: set[str] = set()
        self._asking: set[str] = set()
        self._windows: list = []
        self._stopped_by_hand = ""
        self._told_nothing: Path | None = None                    # a folder that was just added, to say so if nothing is in it
        self._games_by_key: tuple = (None, {})
        self.running: dict[str, session.Running] = {}               # the games the player has open
        self._coming: dict[str, tuple[str, str]] = {}               # {game: (its socket, its core)} between the plan and the start
        self._word_system, self._word_title = self.tr("emu_system"), self.tr("emu_title")
        self.api.games.provide(GameProvider(games=self._games, id=self.id, refresh=self.search, source=self.tr("emu_title"), icon="gamepad"))
        self.api.artwork.provide(ArtworkProvider(name=self.id, fetch=self._art, handles=self.owns, kinds=("cover", "logo")))
        # A picture from the game itself is small, and used when nobody has drawn a better one.
        self.api.artwork.provide(ArtworkProvider(name=f"{self.id}.scene", fetch=self._scene, handles=self.owns, kinds=("hero",), last=True))
        self.api.ui.settings_page(self.tr("emu_title"), self._settings_page, icon="gamepad", id=self.id)
        self.on("app_started", self._started)
        self.on("game_selected", self._selected)
        self.on("game_stopping", self._stopping)
        self.on("game_stopped", self._stopped)
        self.on("home_menu", self._menu_over_game)
        self.api.ui.home_card(self._card, id="player", order=10)
        self.api.library.saves(self._saves)
        self.api.library.screenshots(self._screenshots)
        self._move_over()
        self._offer_filters()

    def deactivate(self) -> None:
        self._stop.set()
        for running in self.running.values():
            running.close()
        self.running.clear()

    def _move_over(self) -> None:
        """Once, after RetroArch: what was chosen then is what it is called now."""
        if self.config.get("player_since"):
            return
        self.config.set("player_since", time.strftime("%Y-%m-%d"))

        def now(way: str) -> str:
            return "core:" + way[3:] if way.startswith("ra:") else way
        chosen = {k: now(str(v)) for k, v in (self.config.get("emulators") or {}).items()}
        for system, before in BEFORE.items():
            if system not in chosen and system in self.count() and before in systems.BY_ID[system].play:
                where = self.where(before)
                if where.here and (not where.sandboxed or (Path.home() / ".var/app" / where.app).is_dir()):
                    chosen[system] = before
        self.config.set("emulators", chosen)
        with self.chosen.edit() as data:
            for entry in data.values():
                if str(entry.get("emulator") or "").startswith("ra:"):
                    entry["emulator"] = now(entry["emulator"])
        self.config.set("told", [w for w in self.config.get("told") or [] if w != "retroarch"])

    def _started(self) -> None:
        if self.folders:
            self.search()
        elif not self.config.get("said_hello"):
            self.config.set("said_hello", True)
            self.api.ui.notice(f"{self.id}.hello", self.tr("emu_hello_title"), self.tr("emu_hello_text"),
                               action=(self.tr("emu_set_up"), self.set_up))

    # ── the folders ──────────────────────────────────────────────────────
    @property
    def folders(self) -> list[dict]:
        """``[{"path", "system"}]``. ``system`` is empty where the names of the folders say it."""
        return [dict(f) for f in self.config.get("folders") or [] if isinstance(f, dict) and f.get("path")]

    def add_folder(self, system: str = "") -> bool:
        """Ask for a folder with games. ``system`` is what they are for, when that is known already."""
        chosen = self.api.ui.ask_folder(self.tr("emu_add_folder_title"), str(Path.home()))
        if not chosen:
            return False
        path = Path(chosen)
        if system and systems.of_folder(path.name) is systems.BY_ID[system]:
            system = ""                                        # its name says so, and may one day say something else
        elif not system and systems.of_folder(path.name) is None and not self._names_systems(path):
            anything = self.tr("emu_any_system")
            names = {f"{s.name}": s.id for s in sorted(systems.SYSTEMS, key=lambda s: s.name.lower())}
            answer = self.api.ui.ask_choice(self.tr("emu_which_system"), self.tr("emu_which_system_text", folder=path.name), [anything, *names])
            if answer is None:
                return False
            system = names.get(answer, "")
        self._told_nothing = path
        self._look_in(path, system)
        self.search()
        return True

    def _look_in(self, path: Path, system: str = "") -> None:
        kept = [f for f in self.folders if Path(f["path"]).expanduser() != path]
        self.config.set("folders", [*kept, {"path": str(path), "system": system}])
        self.api.ui.withdraw(f"{self.id}.hello")

    def folder_for(self, system: str) -> Path:
        """Where somebody's games for a system are, or where they would best be put."""
        known, shared = systems.BY_ID[system], None
        for entry in self.folders:
            path = Path(entry["path"]).expanduser()
            if entry.get("system") == system or not entry.get("system") and systems.of_folder(path.name) is known:
                return path
            if entry.get("system") or systems.of_folder(path.name) is not None or not path.is_dir():
                continue
            try:
                inside = [p for p in path.iterdir() if p.is_dir() and systems.of_folder(p.name) is not None]
            except OSError:
                continue
            for sub in inside:
                if systems.of_folder(sub.name) is known:
                    return sub
            if inside or path == self.home:
                # As the ones beside it are called: by their short names, or in full.
                brief = bool(inside) and all(p.name == p.name.lower() for p in inside)
                shared = shared or path / (known.folders[0] if brief else self._folder_name(known))
        return shared or self.home / self._folder_name(known)

    @property
    def home(self) -> Path:
        """The folder Playrax offers for all of them, with one inside it for every system."""
        return Path(str(self.api.settings.get("games_folder") or "~/Games")).expanduser() / "Emulation"

    @staticmethod
    def _folder_name(system) -> str:
        return system.name.replace(" / ", " - ")

    def open_games_folder(self, system: str) -> None:
        """Make the folder for a system's games if there is none, look in it from now on, and show it."""
        folder = self.folder_for(system)
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.api.ui.alert(systems.BY_ID[system].name, str(exc), kind="error")
            return
        looked = [Path(f["path"]).expanduser() for f in self.folders]
        if not any(place == folder or place in folder.parents for place in looked):
            self._look_in(folder.parent if folder.parent == self.home else folder, "" if folder.parent == self.home else system)
        self.api.ui.open_path(folder)

    # ── the way in ───────────────────────────────────────────────────────
    def set_up(self) -> None:
        """Which console, and then what it needs."""
        from .guide import ChooseConsole
        dialog = ChooseConsole(self, self.api.window)
        if dialog.exec() and dialog.system:
            self.open_console(dialog.system)

    def open_console(self, system: str) -> None:
        from .guide import ConsoleWindow
        self._windows = [w for w in self._windows if w is not None]
        window = ConsoleWindow(self, system, self.api.window)
        self._windows.append(window)
        try:
            window.exec()
        finally:
            if window in self._windows:
                self._windows.remove(window)
            if self._searching and not self.count().get(system):
                self._left_waiting = system                    # it goes on without the window, and says so when it is done
                self.api.ui.toast(self.tr("emu_goes_on"), "info")
            window.deleteLater()

    def has_told(self, way: str) -> bool:
        from .guide import base
        return base(way) in (self.config.get("told") or [])

    def _tell_how(self, way: str) -> bool:
        """Before the first game with an emulator: how to get out of it again. ``False`` when somebody would rather not start.

        It is said once, however it is closed. Whoever closed it with the cross had read it, and was told again before
        every game, which did not even start.
        """
        from .guide import HowTo, base
        if self.has_told(way) or self.api.window is None:
            return True
        self.config.set("told", sorted({*(self.config.get("told") or []), base(way)}))
        dialog = HowTo(self.emulator_name(way), way, self.api.window)
        dialog.exec()
        return not dialog.not_now

    def _stopping(self, game) -> None:
        self._stopped_by_hand = getattr(game, "id", "")

    def _stopped(self, game, _code=0, seconds=0) -> None:
        """One that was over at once has a reason, unless somebody pressed Stop. The emulator says it better than nothing at all."""
        by_hand, self._stopped_by_hand = self._stopped_by_hand, ""
        self.player_gone(getattr(game, "id", ""))
        if not self.owns(game) or seconds >= 6 or by_hand == game.id:
            return
        rom = self.rom(game.entry.get("key", ""))
        if rom is not None:
            name = self.emulator_name(self.way_of(rom["key"], rom["system"]))
            self.api.ui.toast(self.tr("emu_over_at_once", game=rom["name"], name=name), "warning", 12000,
                              action=(self.tr("emu_what_now"), lambda: self.open_console(rom["system"])))

    @staticmethod
    def _names_systems(path: Path) -> bool:
        try:
            return any(systems.of_folder(p.name) for p in path.iterdir() if p.is_dir())
        except OSError:
            return False

    def remove_folder(self, path: str) -> None:
        """Forget a folder. What is in it is not touched."""
        self.config.set("folders", [f for f in self.folders if f["path"] != path])
        self.search()

    # ── the search ───────────────────────────────────────────────────────
    @property
    def searching(self) -> bool:
        return self._searching

    def search(self) -> None:
        """Look through the folders, in the background. Asked again meanwhile, it does so once more after."""
        if self._searching:
            self._again = True
            return
        self._searching = True
        self.so_far = {}
        self._tell_page()

        def check() -> None:
            if self._stop.is_set():
                raise Cancelled()

        def work() -> list[dict]:
            before = {g["key"]: g for g in self.found.peek().get("games") or []}
            out = []
            for rom in roms.find_all(self.folders, check):
                check()
                entry = self._describe(rom, before.get(rom.key))
                if entry is not None:
                    out.append(entry)
                    self.so_far[rom.system] = self.so_far.get(rom.system, 0) + 1
            tell_apart(out)
            away = [f["path"] for f in self.folders if not Path(f["path"]).expanduser().is_dir()]
            # A drive that is not plugged in is no reason to forget what is on it.
            have = {g["key"] for g in out}
            return out + [g for key, g in before.items() if key not in have and g.get("folder") in away]

        def done(games) -> None:
            self._searching = False
            self.facts.forget()
            with self.found.edit() as data:
                data.update({"at": time.time(), "games": games})
            self._looked.clear()
            self._offer_filters()
            self.api.games.changed()
            self._tell_page()
            if self._again:                                    # a folder came while this one was looking, and is not in it yet
                self._again = False
                self.search()
                return
            added, self._told_nothing = self._told_nothing, None
            waits, self._left_waiting = self._left_waiting, ""
            if added is not None and not any(g.get("folder") == str(added) for g in games):
                self.api.ui.alert(self.tr("emu_nothing_title"), self.tr("emu_nothing_text", folder=str(added)))
            elif waits and self.count().get(waits):
                self.api.ui.toast(self.tr("emu_found_after", count=self.count()[waits], system=systems.BY_ID[waits].name), "success")

        def failed(exc) -> None:
            self._searching, self._left_waiting = False, ""
            if not isinstance(exc, Cancelled):
                self.log.warning("looking for games: %s", exc)
            self._tell_page()

        self.api.jobs.run_async(work, on_done=done, on_error=failed)

    def _describe(self, rom: roms.Rom, before: dict | None = None) -> dict | None:
        """A game with what is known of it, or ``None`` for a part of an arcade machine."""
        system, entry = systems.BY_ID[rom.system], rom.as_dict()
        if rom.system in ARCADE and rom.path.lower().endswith((".zip", ".7z", ".chd")):
            if rom.stem.lower() in PARTS:
                return None
            known = self.facts.arcade(rom.stem.lower())
            if known:
                entry.update(name=roms.tidy(known[0]), stem=known[0], about=known[1], art=known[2])
            return entry
        if not self.facts.known(system.art, rom.stem):
            # Its name is somebody's own. Reading it is slow, so the answer is kept with the file it is for.
            mark = [rom.path, rom.size]
            if before and before.get("mark") == mark:
                proper = before.get("proper") or ""
            else:
                proper = self.facts.identify(system.art, Path((rom.discs or [rom.path])[0]), roms.number_of(rom))
            entry.update(mark=mark, proper=proper)
            if proper:
                proper = roms.DISC.sub("", proper) if rom.discs else proper
                entry.update(name=roms.tidy(proper), stem=proper)
        entry["about"] = self.facts.about(system.art, entry["stem"])
        return entry

    def _offer_filters(self) -> None:
        for system in systems.SYSTEMS:
            if system.id not in self._filters and any(g["system"] == system.id for g in self.found.peek().get("games") or []):
                self._filters.add(system.id)
                self.api.library.filter(LibraryFilter(
                    id=f"{self.id}.{system.id}", title=system.name, order=50,
                    matches=lambda game, wanted=system.id: self.owns(game) and str(game.entry.get("system")) == wanted))

    def count(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for game in self.found.peek().get("games") or []:
            out[game["system"]] = out.get(game["system"], 0) + 1
        return out

    # ── one game ─────────────────────────────────────────────────────────
    def owns(self, game) -> bool:
        return getattr(game, "extension_id", "") == self.id

    def rom(self, key: str) -> dict | None:
        listed = self.found.peek().get("games") or []
        if self._games_by_key[0] is not listed:
            self._games_by_key = (listed, {g["key"]: g for g in listed})
        return self._games_by_key[1].get(key)

    def launch_entry(self, key: str) -> dict:
        return dict(self.chosen.peek().get(key) or {})

    def save_launch_entry(self, key: str, values: dict) -> None:
        with self.chosen.edit() as data:
            entry = {k: v for k, v in {**(data.get(key) or {}), **values}.items() if v not in (None, "", {}, [])}
            data[key] = entry
            if not entry:
                del data[key]

    # ── which emulator ───────────────────────────────────────────────────
    def _once(self, what: tuple, look):
        """``look()``, but not more often than every few seconds: the library asks for every game it draws."""
        when, answer = self._looked.get(what, (0.0, None))
        if time.monotonic() - when > LOOK_AGAIN or when == 0.0:
            answer = look()
            self._looked[what] = (time.monotonic(), answer)
        return answer

    @property
    def programs(self) -> Path:
        """Where emulators that Playrax fetches itself are put."""
        return self.api.storage.path("programs", "x").parent

    @property
    def cores_folder(self) -> Path:
        return self.api.storage.path("cores", "x").parent

    @property
    def system_folder(self) -> Path:
        """Where a core looks for the console's files: made up before each game out of what somebody has."""
        return self.api.storage.path("system", "x").parent

    @property
    def bios_home(self) -> Path:
        """Where somebody puts a console's own files for Playrax's player."""
        return self.home / "BIOS"

    def where(self, emulator: str) -> Where:
        own = str((self.config.get("own") or {}).get(emulator) or "")
        return self._once(("where", emulator, own), lambda: Where(emulators.BY_ID[emulator], own, self.programs))

    def ready(self, way: str) -> bool:
        """Whether a way to play can be started. A core of Playrax's player always can: it is fetched when it is first needed."""
        return way.startswith("core:") or self.where(way).here

    def ways(self, system: str) -> tuple[str, ...]:
        return systems.BY_ID[system].play

    def usual(self, system: str) -> str:
        """What a system is played with: what was chosen, or the best there is."""
        ways = self.ways(system)
        chosen = str((self.config.get("emulators") or {}).get(system) or "")
        if chosen in ways:
            return chosen
        return next((way for way in ways if self.ready(way)), ways[0])

    def way_of(self, key: str, system: str) -> str:
        chosen = str((self.chosen.peek().get(key) or {}).get("emulator") or "")
        return chosen if chosen in self.ways(system) else self.usual(system)

    def set_usual(self, system: str, way: str) -> None:
        self.config.set("emulators", {k: v for k, v in {**(self.config.get("emulators") or {}), system: way}.items() if v})
        self.api.games.changed()

    def emulator_name(self, way: str) -> str:
        """The program a way to play is, without which part of it."""
        return self.way_name(way).split(" · ")[0]

    @staticmethod
    def way_name(way: str) -> str:
        if way.startswith("core:"):
            return f"Playrax · {cores.name_of(way[5:])}"
        return emulators.BY_ID[way].name

    # ── a BIOS ───────────────────────────────────────────────────────────
    def _places(self, way: str) -> list[Path]:
        """Where a console's files may be for a way to play."""
        if way.startswith("core:"):
            return [self.bios_home, self.system_folder, *cores.retroarch_folders("system_directory", "system")]
        return [self.where(way).bios_folder]

    def _bios_folder(self, way: str) -> Path:
        return self.bios_home if way.startswith("core:") else self.where(way).bios_folder

    def missing_bios(self, system: str, way: str) -> tuple[list[str], Path | None, bool]:
        """``(the files that are needed and not there, the folder they go in, whether the emulator takes them itself)``."""
        def look():
            who = "core" if way.startswith("core:") else way
            needs, inside = [], False
            for bios in systems.BY_ID[system].bios:
                if not bios.needed or bios.where != who or way in bios.but or self._has(way, bios):
                    continue
                needs.append(bios.called or bios.names[0])
                inside = inside or bios.inside
            return needs, self._bios_folder(way) if needs else None, inside
        return self._once(("bios", system, way), look)

    def _has(self, way: str, bios) -> bool:
        if way == "xemu":                                      # its settings say where the files are, wherever that is
            try:
                return bool(re.search(r"^\s*flashrom_path\s*=\s*['\"].+['\"]", self.where(way).folder("xemu.toml").read_text(encoding="utf-8"), re.M))
            except OSError:
                return False
        if way == "vita3k":
            return (emulators.vita_folder() / "vs0/sys/external").is_dir()
        places = self._places(way)
        return any(cores.find_file(places, name) is not None for name in bios.names)

    def bios_wanted(self, system: str, way: str) -> dict | None:
        """What a way to play wants from the console itself, whether it is there or not. ``None`` when that is nothing."""
        who = "core" if way.startswith("core:") else way
        wants = [b for b in systems.BY_ID[system].bios if b.where == who and way not in b.but]
        if not wants:
            return None
        away = [b for b in wants if not self._has(way, b)]
        about = away or wants
        return {"needed": any(b.needed for b in about), "here": not away, "folder": self._bios_folder(way), "inside": any(b.inside for b in about),
                "free": next((official.SOURCES[b.free] for b in about if b.free), None),
                "own": [b.called or b.names[0].rpartition("/")[2] for b in about if not b.free],
                "guide": next((b.guide for b in about if b.guide), ""), "like": any("*" in name for b in about for name in b.names),
                "names": [b.called or name.rpartition("/")[2] for b in about for name in b.names[:3 if len(about) == 1 else 1]]}

    def ps1_in_ps3(self) -> Path | None:
        """The PlayStation's own BIOS, which is a part of the software for the PS3. There once RPCS3 has that."""
        file = self.where("rpcs3").folder("dev_flash/ps1emu/ps1_rom.bin")
        return file if file.is_file() else None

    def take_ps1(self, folder: Path) -> None:
        found = self.ps1_in_ps3()
        if found is None:
            return
        try:
            folder.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(found, folder / found.name)
        except OSError as exc:
            self.api.ui.toast(str(exc), "error")
        self._looked.clear()
        self.api.games.changed()

    def fetch_bios(self, way: str, source: str) -> bool:
        """Get a file that its maker gives away, or a free one in its place, and put it where it goes."""
        firmware = {"ps3": ("PS3UPDAT.PUP", official.ps3_software), "psvita": ("PSVUPDAT.PUP", official.vita_software)}
        title = self.tr("emu_getting", name=firmware[source][0] if source in firmware else official.SOURCES[source].who)
        folder = None if source in firmware else self._bios_folder(way)

        def work(progress: Progress) -> None:
            if source in firmware:
                where = Where(emulators.BY_ID[way], str((self.config.get("own") or {}).get(way) or ""), self.programs)
                if not where.here:
                    raise StepError(self.tr("emu_not_installed", name=where.emulator.name))
                file = firmware[source][1](self.api.storage.cache_dir, progress)
                progress.text(self.tr("emu_firmware_installing", name=where.emulator.name))
                emulators.install_firmware(where, file, progress)
                file.unlink(missing_ok=True)
                return
            folder.mkdir(parents=True, exist_ok=True)
            {"openbios": official.open_bios, "sharp": official.x68_rom}[source](folder, progress)

        def done() -> None:
            self._looked.clear()
            self.api.games.changed()
            self._tell_page()
        return self.api.jobs.start_task(f"{self.id}.bios.{source}", title, [Step(title, work)], on_success=done, queue="downloads",
                                        on_error=lambda exc: self.api.ui.toast(str(exc), "error"))

    def ignore_bios(self, system: str) -> None:
        self.config.set("bios_ignored", sorted({*(self.config.get("bios_ignored") or []), system}))
        self.api.games.changed()

    def open_bios_folder(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        self.api.ui.open_path(folder)

    def _gate(self, key: str, system: str):
        way = self.way_of(key, system)
        if not self.ready(way) or system in (self.config.get("bios_ignored") or []):
            return None
        return (self.tr("emu_finish"), lambda _game: self.open_console(system)) if self.missing_bios(system, way)[0] else None

    def standing_of(self, system: str) -> tuple[str, str]:
        """``(what is missing, that in words)``: ``emulator``, ``bios`` or, when it can be played, nothing."""
        way = self.usual(system)
        name = self.emulator_name(way)
        if not self.ready(way):
            return "emulator", self.tr("emu_needs_emulator", name=name)
        needs = self.missing_bios(system, way)[0]
        if needs and system not in (self.config.get("bios_ignored") or []):
            return "bios", self.tr("emu_needs_bios", files=", ".join(needs))
        return "", self.tr("emu_ready_with", name=name)

    # ── in the library ───────────────────────────────────────────────────
    def _games(self) -> list[dict]:
        self._looked = {k: v for k, v in self._looked.items() if time.monotonic() - v[0] < LOOK_AGAIN}
        chosen, told, ways = self.chosen.peek(), self.told.peek(), {}

        def about(way: str) -> tuple:
            """What is the same for every game played the same way. There can be thousands of them."""
            if way not in ways:
                name = self.way_name(way)
                emulator = name.split(" · ")[0]
                if way.startswith("core:"):
                    act = [(self.tr("emu_howto_player"), lambda _g: self.show_how(way))]
                else:
                    act = [(self.tr("emu_howto_title", name=emulator), lambda _g: self.show_how(way)),
                           (self.tr("emu_open_emulator", name=emulator), lambda _g: self.open_emulator(way))] if self.ready(way) else []
                ways[way] = name, self.tr("emu_get", name=emulator), act
            return ways[way]

        usual = {system: self.usual(system) for system in self.count() if system in systems.BY_ID}
        out = []
        for game in self.found.peek().get("games") or []:
            if game["system"] in usual:
                own = str((chosen.get(game["key"]) or {}).get("emulator") or "")
                way = own if own in self.ways(game["system"]) else usual[game["system"]]
                out.append(self._spec(game, told.get(game["key"]) or {}, about(way)))
        return out

    def _spec(self, game: dict, told: dict, way: tuple) -> dict:
        key, system = game["key"], systems.BY_ID[game["system"]]
        label, get, actions = way
        return {
            "key": key, "name": game["name"], "platform": "linux", "system": system.id, "time_name": f"{self.id}:{key}",
            "art_name": f"{self.id} {key}",                  # there is a Tetris for every one of them
            "metadata": {**told.get("metadata", {}), **(game.get("about") or {})}, "runner_label": label,
            "launch": self.play, "status": lambda _g: (self._word_system, system.name),
            "state": lambda _g: "ready" if self.ready(self.way_of(key, system.id)) else "missing",
            "gate": lambda _g: self._gate(key, system.id),
            "install": lambda _g: self.fetch_emulator(self.way_of(key, system.id), key),
            "install_label": get, "install_dir": game.get("whole") or str(Path(game["path"]).parent),
            "size": game.get("size") or 0, "size_path": game.get("whole") or "", "actions": actions,
            "properties": [(self._word_title, lambda _g, parent: self._game_page(key, parent)),
                           (tr("prop_tab_launch"), lambda _g, parent: LaunchPage(_Launcher(self, key), parent))],
        }

    def show_how(self, way: str) -> None:
        from .guide import HowTo
        HowTo(self.emulator_name(way), way, self.api.window, starting=False).exec()

    def _game_page(self, key: str, parent):
        from .pages import GamePage
        return GamePage(self, key, parent)

    def _settings_page(self, parent):
        from .pages import SettingsPage
        self._page = SettingsPage(self, parent)
        return self._page

    def _tell_page(self) -> None:
        for page in [getattr(self, "_page", None), *self._windows]:
            if page is not None:
                try:
                    page.refresh()
                except RuntimeError:                           # its window has been closed
                    if page is getattr(self, "_page", None):
                        self._page = None

    # ── pictures and words ───────────────────────────────────────────────
    def _art(self, game, kind: str) -> str:
        rom = self.rom(game.entry.get("key", ""))
        return self.facts.picture(rom.get("art") or systems.BY_ID[rom["system"]].art, kind, rom["stem"]) if rom else ""

    def _scene(self, game, kind: str) -> str:
        """A picture out of the game, made larger with its pixels left square."""
        address = self._art(game, kind)
        if not address:
            return ""
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage
        try:
            answer = requests.get(address, headers=UA, timeout=30)
            answer.raise_for_status()
        except requests.RequestException:
            return ""
        picture = QImage.fromData(answer.content)
        if picture.isNull():
            return ""
        times = max(1, -(-1280 // picture.width()))
        picture = picture.scaled(picture.width() * times, picture.height() * times, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
        file = self.api.storage.path("scenes", f"{game.entry.get('key')}.png")
        return str(file) if picture.save(str(file), "PNG") else ""

    def _selected(self, game) -> None:
        """Somebody is looking at a game: ask IGDB what it is, where there is a key for that."""
        if game is None or not self.owns(game):
            return
        key, rom = game.entry.get("key", ""), self.rom(game.entry.get("key", ""))
        if rom is None or key in self._asking or time.time() - float((self.told.peek().get(key) or {}).get("at") or 0) < 30 * 86400:
            return
        self._asking.add(key)

        def done(found) -> None:
            self._asking.discard(key)
            if found is None:
                return
            with self.told.edit() as data:
                data[key] = {"at": time.time(), "metadata": found}
            if found:
                self.api.games.changed()
        self.api.jobs.run_async(self.api.metadata.search_igdb, rom["name"], on_done=done, on_error=lambda _e: self._asking.discard(key))

    # ── getting an emulator ──────────────────────────────────────────────
    def fetch_emulator(self, way: str, key: str = "") -> bool:
        """Install an emulator that is a program of its own. Shown on the game that asked for it, if one did."""
        if way.startswith("core:"):
            return False
        name = emulators.BY_ID[way].name

        def work(progress: Progress) -> None:
            emulator = emulators.BY_ID[way]
            own = str((self.config.get("own") or {}).get(way) or "")
            if not Where(emulator, own, self.programs).here:
                emulators.install(emulator, progress, self.programs)
                if not Where(emulator, "", self.programs).here:
                    raise StepError(self.tr("emu_not_installed", name=emulator.name))

        def done() -> None:
            self._looked.clear()
            self.api.games.changed()
            self._tell_page()

        steps, title = [Step(self.tr("emu_getting", name=name), work)], self.tr("emu_getting", name=name)
        game = self.api.games.find(key) if key else None
        if game is not None:
            return self.api.jobs.start(game, title, steps, on_success=done, queue="downloads")
        return self.api.jobs.start_task(f"{self.id}.{way}", title, steps, on_success=done, queue="downloads",
                                        on_error=lambda exc: self.api.ui.toast(str(exc), "error"))

    def open_emulator(self, way: str) -> None:
        """The emulator by itself, for its own settings: controllers, pictures, the BIOS."""
        if way.startswith("core:"):
            return
        where = self.where(way)
        if where.here:
            self.api.process.run_detached(where.start([], see=[Path(f["path"]) for f in self.folders]))

    # ── playing ──────────────────────────────────────────────────────────
    def play(self, there) -> None:
        key, called_off = there.entry.get("key", ""), threading.Event()
        rom = self.rom(key)
        if rom is not None and not self._tell_how(self.way_of(key, rom["system"])):
            return
        self.api.process.preparing(there, self.tr("emu_starting"), cancel=called_off.set)
        look = self._look()                                      # asked of the window now: the rest is done to one side

        def work():
            return self.plan(key, Progress(report=lambda text, *_n: self.api.process.preparing(there, text), cancel=called_off), look)

        def ready(plan) -> None:
            coming = self._coming.pop(key, None)
            if called_off.is_set():
                self.api.process.preparing(there, None)
                return
            self.api.process.launch(there, plan.cmd, plan.env, plan.cwd)
            if coming is not None:
                self.player_gone(there.id)
                self.running[there.id] = session.Running(self, there.id, *coming)

        def failed(exc) -> None:
            if called_off.is_set() or isinstance(exc, Cancelled):
                self.api.process.preparing(there, None)
            else:
                self.api.process.failed(there, str(exc) or type(exc).__name__)

        self.api.jobs.run_async(work, on_done=ready, on_error=failed)

    def _look(self) -> dict:
        """What the player needs to look and speak like Playrax."""
        from PySide6.QtWidgets import QApplication
        theme = self.api.ui.theme
        colours = {name: str(getattr(theme, name, "") or "") for name in ("base", "surface", "text", "text_muted", "accent")}
        colours["font"] = QApplication.font().family()
        window = self.api.window
        screen = window.screen().name() if window is not None and window.screen() is not None else ""
        return {"colours": colours, "words": {word: self.tr(f"player_{word}") for word in WORDS}, "screen": screen}

    def plan(self, key: str, progress: Progress, look: dict | None = None) -> LaunchPlan:
        """The whole command for a game. Not from the interface thread: it may have to fetch or unpack something first."""
        rom, entry = self.rom(key), self.launch_entry(key)
        if rom is None or not Path(rom["path"]).exists():
            raise StepError(self.tr("emu_gone", path=rom["path"] if rom else key))
        way = self.way_of(key, rom["system"])
        env = {**(self.api.settings.get("default_env") or {}), **(entry.get("env") or {})}
        env = {str(k): str(v) for k, v in env.items()}
        if way.startswith("core:"):
            job = self._job(rom, entry, way[5:], progress, look or {})
            cmd = [sys.executable, str(HERE / "player" / "main.py"), str(job)]
            return LaunchPlan(apply_wrappers(cmd, entry), env, str(job.parent))
        emulator = emulators.BY_ID[way]
        where = Where(emulator, str((self.config.get("own") or {}).get(emulator.id) or ""), self.programs)
        if not where.here:
            raise StepError(self.tr("emu_not_installed", name=emulator.name))
        file = self._what_to_open(rom, entry, progress, zips=emulator.zips, discs=emulator.discs)
        args = where.args(file, bool(self.config.get("full_screen", True)))
        see = [file if file.is_dir() else file.parent, *(Path(disc).parent for disc in rom.get("discs") or [])]
        cmd = where.start([*args, *split_command(str(entry.get("args") or ""))], see=see, env=env)
        return LaunchPlan(apply_wrappers(cmd, entry), env, str(see[0]))

    def _job(self, rom: dict, entry: dict, core: str, progress: Progress, look: dict) -> Path:
        """Get together what the player needs for a game, and write down what it is to do."""
        system = rom["system"]
        found = cores.find_core(self.cores_folder, core) or cores.fetch_core(self.cores_folder, core, progress)
        cores.fetch_needs(self.system_folder, core, progress)
        names = [name for bios in systems.BY_ID[system].bios if bios.where == "core" for name in bios.names]
        cores.lay_out(self.system_folder, self.bios_home, names, cores.retroarch_folders("system_directory", "system"))
        content = self._what_to_open(rom, entry, progress, zips=core in cores.OPEN_ARCHIVES, discs=True)
        folder = re.sub(r"[^\w-]", "_", rom["key"])
        saves = self.api.storage.path("saves", system, folder, "x").parent
        states = self.api.storage.path("states", system, folder, core, "x").parent     # a state is only its own core's
        stem = re.sub(r'[/\\:*?"<>|]', "_", roms.DISC.sub("", Path(rom["path"]).stem)) or folder
        if not any(saves.iterdir()):
            cores.take_over([Path(rom["path"]).stem, rom["stem"], stem], saves, states, stem, core)
        run = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
        socket = str(run / f"playrax-player-{hashlib.sha1(f'{self.api.storage.path(folder)}'.encode()).hexdigest()[:12]}.sock")
        video = self.config.get("video") or {}
        job = {"core": str(found), "content": str(content), "system": str(self.system_folder), "saves": str(saves), "states": str(states),
               "shots": str(self.api.storage.path("shots", folder, "x").parent), "socket": socket, "title": rom["name"], "save_name": stem,
               "options": dict((self.config.get("options") or {}).get(core) or {}), "video": video,
               "full_screen": bool(self.config.get("full_screen", True)), "resume": bool(self.config.get("resume")),
               "pause_away": bool(self.config.get("pause_away", True)), "computer": system in COMPUTERS, "stick_is_cross": system not in STICKS | COMPUTERS,
               "pointer": system in POINTED, "buttons": session.SWAPPED if self.config.get("swap_buttons") else {},
               "language": str(self.api.settings.get("language") or "en"), **look}
        file = self.api.storage.path("jobs", f"{folder}.json")
        file.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
        self._coming[rom["key"]] = (socket, core)
        return file

    def _what_to_open(self, rom: dict, entry: dict, progress: Progress, *, zips: bool, discs: bool) -> Path:
        every = [d for d in rom.get("discs") or [] if Path(d).is_file()]
        if len(every) > 1:
            chosen = int(entry.get("disc") or 0)
            if discs and not chosen:
                # All of them in a list, so that the emulator can change discs itself.
                listing = self.api.storage.path("discs", f"{rom['key']}.m3u")
                listing.write_text("\n".join(every) + "\n", encoding="utf-8")
                return listing
            return Path(every[min(max(chosen, 1), len(every)) - 1])
        file = Path(rom["path"])
        if file.suffix.lower() in systems.ZIPS and not zips and file.is_file() and file.suffix.lower() not in systems.BY_ID[rom["system"]].endings:
            return self._unpacked(rom, file, progress)
        return file

    def _unpacked(self, rom: dict, file: Path, progress: Progress) -> Path:
        """For an emulator that does not open archives. The last few are kept."""
        keep = self.api.storage.cache_dir / "unpacked"
        folder = keep / re.sub(r"[^\w-]", "_", rom["key"])
        endings = systems.BY_ID[rom["system"]].endings

        def look() -> Path | None:
            inside = [p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in endings] if folder.is_dir() else []
            parts = {n.lower() for p in inside for n in roms.named_in(p)}
            inside = [p for p in inside if p.name.lower() not in parts]
            return min(inside, key=lambda p: (endings.index(p.suffix.lower()), -p.stat().st_size), default=None)

        found = look()
        if found is None or folder.stat().st_mtime < file.stat().st_mtime:
            for old in sorted((p for p in keep.glob("*") if p.is_dir()), key=lambda p: p.stat().st_mtime)[:-4]:
                shutil.rmtree(old, ignore_errors=True)
            shutil.rmtree(folder, ignore_errors=True)
            unpack(file, folder, progress)
            found = look()
        if found is None:
            shutil.rmtree(folder, ignore_errors=True)
            raise StepError(self.tr("emu_empty_archive", name=file.name))
        return found

    # ── the game that is running ─────────────────────────────────────────
    def player_gone(self, game_id: str) -> None:
        running = self.running.pop(game_id, None)
        if running is not None:
            running.close()
            self.api.ui.home_changed()

    def _menu_over_game(self, shown: bool) -> None:
        for running in self.running.values():
            running.pause(bool(shown))

    def menu_wanted(self, running, pad: bool) -> None:
        """The player's button for a menu was pressed: Playrax's, at the card for this game, or the player's own where that cannot be."""
        opened = self.api.ui.game_menu("player", hands=not pad)
        running.send("menu_ok" if opened else "own_menu")

    def _card(self, game):
        running = self.running.get(getattr(game, "id", ""))
        return running.card(game) if running is not None else None

    def save_core_option(self, core: str, key: str, value: str) -> None:
        options = {k: dict(v) for k, v in (self.config.get("options") or {}).items()}
        options.setdefault(core, {})[key] = value
        self.config.set("options", options)

    def _saves(self, game):
        """The game's own saves, for Playrax to back up."""
        rom = self.rom(game.entry.get("key", "")) if self.owns(game) else None
        if rom is None:
            return None
        folder = self.api.storage.path("saves", rom["system"], re.sub(r"[^\w-]", "_", rom["key"]))
        return {"Saves": folder} if folder.is_dir() and any(folder.iterdir()) else None

    def _screenshots(self, game):
        if not self.owns(game):
            return None
        folder = self.api.storage.path("shots", re.sub(r"[^\w-]", "_", str(game.entry.get("key", ""))))
        return [folder] if folder.is_dir() else None
