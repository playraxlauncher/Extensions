"""Games for consoles, handhelds and old computers, in the library like any other.

Somebody says which folders theirs are in. Playrax looks through them, gives
each game its name and pictures, fetches the emulator for it when there is
none, and starts it with one press.

No game is ever fetched: those come from whoever owns them. A file from the
console itself is, but only where its maker gives it to everybody or there is a
free one in its place – ``official.py`` has all there are.
"""

from __future__ import annotations

import re
import shutil
import threading
import time
from fnmatch import fnmatch
from pathlib import Path

import requests

from playrax.api import ArtworkProvider, Extension, GameProvider, LibraryFilter, tr
from playrax.api.game import LaunchPage
from playrax.api.run import UA, Cancelled, LaunchPlan, Progress, Step, StepError, apply_wrappers, split_command, unpack

from . import emulators, official, roms, systems
from .emulators import Where
from .facts import Facts

#: Files in a folder of arcade games that are parts of machines and not games.
PARTS = {"neogeo", "pgm", "qsound", "qsound_hle", "decocass", "cvs", "isgsm", "skns", "ym2608", "midssio", "nmk004", "cchip", "bubsys", "stvbios",
         "naomi", "naomi2", "naomigd", "awbios", "hikaru", "konamigv", "konamigx", "cpzn1", "cpzn2", "tps", "taitofx1", "atluspsx", "acpsx", "psarc95",
         "namcoc69", "namcoc70", "namcoc75", "k573", "sys573", "aleck64", "megatech", "megaplay", "nss", "playch10", "crysbios", "coh1000c", "coh1002m"}
ARCADE = ("arcade", "neogeo", "naomi")
#: How long it is believed that an emulator, a core or a BIOS is or is not here.
LOOK_AGAIN = 6.0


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
        self._stop = threading.Event()
        self._filters: set[str] = set()
        self._asking: set[str] = set()
        self._windows: list = []
        self._stopped_by_hand = ""
        self._told_nothing: Path | None = None                    # a folder that was just added, to say so if nothing is in it
        self._games_by_key: tuple = (None, {})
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
        self._offer_filters()

    def deactivate(self) -> None:
        self._stop.set()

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
            self._windows.remove(window)
            window.deleteLater()

    def has_told(self, way: str) -> bool:
        from .guide import base
        return base(way) in (self.config.get("told") or [])

    def _tell_how(self, way: str) -> bool:
        """Before the first game with an emulator: how to get out of it again. ``False`` when somebody would rather not start."""
        from .guide import HowTo, base
        if self.has_told(way) or self.api.window is None:
            return True
        if not HowTo(self.emulator_name(way), way, self.api.window).exec():
            return False
        self.config.set("told", sorted({*(self.config.get("told") or []), base(way)}))
        return True

    def _stopping(self, game) -> None:
        self._stopped_by_hand = getattr(game, "id", "")

    def _stopped(self, game, _code=0, seconds=0) -> None:
        """One that was over at once has a reason, unless somebody pressed Stop. The emulator says it better than nothing at all."""
        by_hand, self._stopped_by_hand = self._stopped_by_hand, ""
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
            added, self._told_nothing = self._told_nothing, None
            if added is not None and not any(g.get("folder") == str(added) for g in games):
                self.api.ui.alert(self.tr("emu_nothing_title"), self.tr("emu_nothing_text", folder=str(added)))
            if self._again:
                self._again = False
                self.search()

        def failed(exc) -> None:
            self._searching = False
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

    def where(self, emulator: str) -> Where:
        own = str((self.config.get("own") or {}).get(emulator) or "")
        return self._once(("where", emulator, own), lambda: Where(emulators.BY_ID[emulator], own))

    def core(self, name: str) -> Path | None:
        return self._once(("core", name), lambda: emulators.find_core(self.where("retroarch"), name))

    def ready(self, way: str) -> bool:
        """Whether a way to play – an emulator, or ``ra:`` and a core – is all here."""
        if way.startswith("ra:"):
            return self.where("retroarch").here and self.core(way[3:]) is not None
        return self.where(way).here

    def ways(self, system: str) -> tuple[str, ...]:
        return systems.BY_ID[system].play

    def usual(self, system: str) -> str:
        """What a system is played with: what was chosen, or the best there is here, or the best to get."""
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
        if way.startswith("ra:"):
            core = way[3:].removeprefix("mednafen_").replace("_", " ")
            return f"RetroArch · {core}"
        return emulators.BY_ID[way].name

    # ── a BIOS ───────────────────────────────────────────────────────────
    def missing_bios(self, system: str, way: str) -> tuple[list[str], Path | None, bool]:
        """``(the files that are needed and not there, the folder they go in, whether the emulator takes them itself)``."""
        def look():
            who = "ra" if way.startswith("ra:") else way
            where = self.where("retroarch" if who == "ra" else way)
            needs, inside = [], False
            for bios in systems.BY_ID[system].bios:
                if not bios.needed or bios.where != who or way in bios.but or self._has(where, bios):
                    continue
                needs.append(bios.called or bios.names[0])
                inside = inside or bios.inside
            return needs, where.bios_folder if needs else None, inside
        return self._once(("bios", system, way), look)

    @staticmethod
    def _has(where: Where, bios) -> bool:
        if where.emulator.id == "xemu":                        # its settings say where the files are, wherever that is
            try:
                return bool(re.search(r"^\s*flashrom_path\s*=\s*['\"].+['\"]", where.folder("xemu.toml").read_text(encoding="utf-8"), re.M))
            except OSError:
                return False
        for name in bios.names:
            folder, _, last = name.rpartition("/")
            try:
                if any(fnmatch(p.name.lower(), last.lower()) for p in (where.bios_folder / folder).iterdir()):
                    return True
            except OSError:
                continue
        return False

    def bios_wanted(self, system: str, way: str) -> dict | None:
        """What a way to play wants from the console itself, whether it is there or not. ``None`` when that is nothing."""
        who = "ra" if way.startswith("ra:") else way
        wants = [b for b in systems.BY_ID[system].bios if b.where == who and way not in b.but]
        if not wants:
            return None
        where = self.where("retroarch" if who == "ra" else way)
        away = [b for b in wants if not self._has(where, b)]
        about = away or wants
        return {"needed": any(b.needed for b in about), "here": not away, "folder": where.bios_folder, "inside": any(b.inside for b in about),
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
        who = "retroarch" if way.startswith("ra:") else way
        title = self.tr("emu_getting", name=official.SOURCES[source].who if source != "ps3" else "PS3UPDAT.PUP")

        def work(progress: Progress) -> None:
            where = Where(emulators.BY_ID[who], str((self.config.get("own") or {}).get(who) or ""))
            if not where.here:
                raise StepError(self.tr("emu_not_installed", name=where.emulator.name))
            if source == "ps3":
                file = official.ps3_software(self.api.storage.cache_dir, progress)
                progress.text(self.tr("emu_ps3_installing"))
                emulators.install_firmware(where, file, progress)
                file.unlink(missing_ok=True)
                return
            folder = where.bios_folder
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
        """Install what is missing of a way to play. Shown on the game that asked for it, if one did."""
        name = self.way_name(way).split(" · ")[0]

        def work(progress: Progress) -> None:
            emulator = emulators.BY_ID["retroarch" if way.startswith("ra:") else way]
            here = Where(emulator, str((self.config.get("own") or {}).get(emulator.id) or ""))
            if not here.here:
                emulators.install(emulator, progress)
                here = Where(emulator)
                if not here.here:
                    raise StepError(self.tr("emu_not_installed", name=emulator.name))
            if way.startswith("ra:") and emulators.find_core(here, way[3:]) is None:
                emulators.fetch_core(here, way[3:], progress)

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
        where = self.where("retroarch" if way.startswith("ra:") else way)
        if where.here:
            self.api.process.run_detached(where.start([], see=[Path(f["path"]) for f in self.folders]))

    # ── playing ──────────────────────────────────────────────────────────
    def play(self, there) -> None:
        key, called_off = there.entry.get("key", ""), threading.Event()
        rom = self.rom(key)
        if rom is not None and not self._tell_how(self.way_of(key, rom["system"])):
            return
        self.api.process.preparing(there, self.tr("emu_starting"), cancel=called_off.set)

        def work():
            return self.plan(key, Progress(report=lambda text, *_n: self.api.process.preparing(there, text), cancel=called_off))

        def ready(plan) -> None:
            if called_off.is_set():
                self.api.process.preparing(there, None)
            else:
                self.api.process.launch(there, plan.cmd, plan.env, plan.cwd)

        def failed(exc) -> None:
            if called_off.is_set() or isinstance(exc, Cancelled):
                self.api.process.preparing(there, None)
            else:
                self.api.process.failed(there, str(exc) or type(exc).__name__)

        self.api.jobs.run_async(work, on_done=ready, on_error=failed)

    def plan(self, key: str, progress: Progress) -> LaunchPlan:
        """The whole command for a game. Not from the interface thread: it may have to unpack something first."""
        rom, entry = self.rom(key), self.launch_entry(key)
        if rom is None or not Path(rom["path"]).exists():
            raise StepError(self.tr("emu_gone", path=rom["path"] if rom else key))
        way = self.way_of(key, rom["system"])
        emulator = emulators.BY_ID["retroarch" if way.startswith("ra:") else way]
        where = Where(emulator, str((self.config.get("own") or {}).get(emulator.id) or ""))
        if not where.here:
            raise StepError(self.tr("emu_not_installed", name=emulator.name))
        file = self._what_to_open(rom, entry, emulator, progress)
        args = where.args(file, bool(self.config.get("full_screen", True)))
        see = [file if file.is_dir() else file.parent, *(Path(disc).parent for disc in rom.get("discs") or [])]
        if way.startswith("ra:"):
            core = emulators.find_core(where, way[3:])
            if core is None:
                raise StepError(self.tr("emu_not_installed", name=self.way_name(way)))
            args = ["-L", str(core), *args]
        env = {**(self.api.settings.get("default_env") or {}), **(entry.get("env") or {})}
        env = {str(k): str(v) for k, v in env.items()}
        cmd = where.start([*args, *split_command(str(entry.get("args") or ""))], see=see, env=env)
        return LaunchPlan(apply_wrappers(cmd, entry), env, str(see[0]))

    def _what_to_open(self, rom: dict, entry: dict, emulator, progress: Progress) -> Path:
        discs = [d for d in rom.get("discs") or [] if Path(d).is_file()]
        if len(discs) > 1:
            chosen = int(entry.get("disc") or 0)
            if emulator.discs and not chosen:
                # All of them in a list, so that the emulator can change discs itself.
                listing = self.api.storage.path("discs", f"{rom['key']}.m3u")
                listing.write_text("\n".join(discs) + "\n", encoding="utf-8")
                return listing
            return Path(discs[min(max(chosen, 1), len(discs)) - 1])
        file = Path(rom["path"])
        if file.suffix.lower() in systems.ZIPS and not emulator.zips and file.is_file():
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
