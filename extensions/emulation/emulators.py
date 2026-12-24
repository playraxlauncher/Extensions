"""The programs that play them: where they are, how they are fetched, and how each is told to start a game.

Every one comes from Flathub, or is used as it is when it is installed some
other way. RetroArch is one program with a part for each system – a core –
which comes from the libretro project's own server.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from playrax.api.run import UA, Progress, StepError, download, flatpak, flatpak_install, flatpak_installed, run, unpack

CORES = "https://buildbot.libretro.com/nightly/linux/{machine}/latest/"


@dataclass(frozen=True)
class Emulator:
    """``start`` gives the arguments for a game: ``start(file, full_screen)``."""

    id: str
    name: str
    flathub: str
    commands: tuple[str, ...]                                  # what it is called when it was installed otherwise
    start: Callable[[Path, bool], list[str]]
    data: str = ""                                             # its folder below ~/.config or ~/.local/share, for a BIOS
    bios: str = ""                                             # the folder in there a BIOS goes in
    discs: bool = False                                        # whether it takes an .m3u with all the discs of a game
    zips: bool = False                                         # whether it opens a .zip by itself
    home: str = ""
    older: str = ""                                            # what Flathub called it before
    own: Callable[[Path, bool], list[str]] | None = None       # the arguments where it is not Flathub's, if those are others
    told: tuple[str, str] = ("", "")                           # its file of settings, and the line there that moves the folder for a BIOS
    pad: str = "own"                                           # how a controller gets to work: a text ``emu_pad_…``
    first: str = ""                                            # what it does the first time: a text ``emu_first_…``


#: The keys that matter, as each has them unless somebody changed them. From their own source code: ``leave`` is ``menu``
#: where its menu is the way out. One that is not here is left with Stop in Playrax, which works for all of them.
KEYS: dict[str, dict[str, str]] = {
    "retroarch": {"leave": "2x Esc", "menu": "F1", "save": "F2", "load": "F4"},
    "dolphin": {"leave": "Esc", "save": "Shift + F1", "load": "F1"},
    "pcsx2": {"leave": "menu", "menu": "Esc", "save": "F1", "load": "F3"},
    "duckstation": {"leave": "menu", "menu": "Esc", "save": "F2", "load": "F1"},
    "ppsspp": {"leave": "menu", "menu": "Esc"},
    "mgba": {"save": "Shift + F1", "load": "F1"},
    "mame": {"leave": "Esc", "menu": "Tab"},
    "flycast": {"menu": "Tab"},
    "scummvm": {"menu": "Ctrl + F5"},
    "supermodel": {"leave": "Esc", "save": "F5", "load": "F7"},
    "azahar": {"leave": "Ctrl + Q"},
    "rpcs3": {"menu": "Shift + F10"},
}


def _full(on: bool, *args: str) -> list[str]:
    return list(args) if on else []


EMULATORS: tuple[Emulator, ...] = (
    Emulator("retroarch", "RetroArch", "org.libretro.RetroArch", ("retroarch",), lambda f, full: [*_full(full, "-f"), str(f)],
             "config/retroarch", "system", True, True, "https://www.retroarch.com/", told=("retroarch.cfg", "system_directory"), pad="auto"),
    Emulator("dolphin", "Dolphin", "org.DolphinEmu.dolphin-emu", ("dolphin-emu",),
             lambda f, full: ["-b", *_full(full, "-C", "Dolphin.Display.Fullscreen=True"), "-e", str(f)], "share/dolphin-emu", "", True,
             home="https://dolphin-emu.org/", pad="dolphin"),
    Emulator("pcsx2", "PCSX2", "net.pcsx2.PCSX2", ("pcsx2-qt", "pcsx2"), lambda f, full: ["-batch", *_full(full, "-fullscreen"), "--", str(f)],
             "config/PCSX2", "bios", home="https://pcsx2.net/", told=("inis/PCSX2.ini", "Bios"), pad="map", first="map"),
    Emulator("duckstation", "DuckStation", "org.duckstation.DuckStation", ("duckstation-qt", "duckstation-nogui"),
             lambda f, full: ["-batch", *_full(full, "-fullscreen"), "--", str(f)], "config/duckstation", "bios", True, home="https://www.duckstation.org/",
             told=("settings.ini", "SearchDirectory"), pad="map", first="map"),
    Emulator("ppsspp", "PPSSPP", "org.ppsspp.PPSSPP", ("PPSSPPSDL", "ppsspp", "PPSSPPQt"), lambda f, full: [*_full(full, "--fullscreen"), str(f)],
             home="https://www.ppsspp.org/", pad="auto"),
    Emulator("rpcs3", "RPCS3", "net.rpcs3.RPCS3", ("rpcs3",), lambda f, full: ["--no-gui", *_full(full, "--fullscreen"), str(f)], "config/rpcs3",
             home="https://rpcs3.net/"),
    Emulator("shadps4", "shadPS4", "net.shadps4.shadPS4", ("shadps4",), lambda f, full: ["-d", "-g", str(f), *_full(full, "--", "--fullscreen", "true")],
             home="https://shadps4.net/", own=lambda f, full: ["-g", str(f), *_full(full, "--fullscreen", "true")]),
    Emulator("cemu", "Cemu", "info.cemu.Cemu", ("cemu", "Cemu"), lambda f, full: [*_full(full, "-f"), "-g", str(f)], home="https://cemu.info/", first="ask"),
    Emulator("azahar", "Azahar", "org.azahar_emu.Azahar", ("azahar",), lambda f, full: [*_full(full, "-f"), str(f)], home="https://azahar-emu.org/"),
    Emulator("melonds", "melonDS", "net.kuribo64.melonDS", ("melonDS", "melonds"), lambda f, full: [*_full(full, "-f"), str(f)], zips=True,
             home="https://melonds.kuribo64.net/"),
    Emulator("mgba", "mGBA", "io.mgba.mGBA", ("mgba-qt", "mgba"), lambda f, full: [*_full(full, "-f"), str(f)], zips=True, home="https://mgba.io/"),
    Emulator("rmg", "Rosalie's Mupen GUI", "com.github.Rosalie241.RMG", ("RMG",), lambda f, full: ["-n", "-q", *_full(full, "-f"), str(f)], zips=True,
             home="https://github.com/Rosalie241/RMG"),
    Emulator("flycast", "Flycast", "org.flycast.Flycast", ("flycast",), lambda f, full: [*_full(full, "-config", "window:fullscreen=yes"), str(f)],
             "share/flycast", "", True, home="https://github.com/flyinghead/flycast"),
    Emulator("xemu", "xemu", "app.xemu.xemu", ("xemu",), lambda f, full: [*_full(full, "-full-screen"), "-dvd_path", str(f)], "share/xemu/xemu", "",
             home="https://xemu.app/"),
    Emulator("ryujinx", "Ryujinx", "app.ryujinx.Ryujinx", ("ryujinx", "Ryujinx"), lambda f, full: [*_full(full, "--fullscreen"), str(f)],
             "config/Ryujinx", "system", home="https://ryujinx.app/", older="io.github.ryubing.Ryujinx"),
    Emulator("eden", "Eden", "dev.eden_emu.eden", ("eden",), lambda f, full: [*_full(full, "-f"), "-g", str(f)], "share/eden", "keys", home="https://eden-emu.dev/"),
    Emulator("scummvm", "ScummVM", "org.scummvm.ScummVM", ("scummvm",),
             lambda f, full: [*_full(full, "-f"), "-p", str(f if f.is_dir() else f.parent), *(["--auto-detect"] if f.is_dir() or not _said(f) else [_said(f)])],
             home="https://www.scummvm.org/"),
    Emulator("dosbox", "DOSBox Staging", "io.github.dosbox-staging", ("dosbox-staging", "dosbox"), lambda f, full: [*_full(full, "--fullscreen"), str(f)],
             home="https://www.dosbox-staging.org/"),
    Emulator("mame", "MAME", "org.mamedev.MAME", ("mame",),
             lambda f, full: ["-rompath", str(f.parent), "-skip_gameinfo", *([] if full else ["-window"]), f.stem], zips=True, home="https://www.mamedev.org/"),
    Emulator("supermodel", "Supermodel", "com.supermodel3.Supermodel", ("supermodel",), lambda f, full: [*_full(full, "-fullscreen"), str(f)], zips=True,
             home="https://github.com/trzy/Supermodel"),
)

BY_ID = {emulator.id: emulator for emulator in EMULATORS}


def _said(file: Path) -> str:
    """The game a ``.scummvm`` file names, which is all that is in it."""
    try:
        return file.read_text(encoding="utf-8", errors="replace").strip().split("\n")[0]
    except OSError:
        return ""


def machine() -> str:
    return {"aarch64": "aarch64", "arm64": "aarch64"}.get(platform.machine().lower(), "x86_64")


class Where:
    """One emulator as it is on this computer: a command of the system's, a Flatpak, or not here."""

    def __init__(self, emulator: Emulator, own: str = ""):
        self.emulator = emulator
        self.command: list[str] = []
        self.sandboxed = False
        self.app = emulator.flathub
        if own and os.access(Path(own).expanduser(), os.X_OK):              # one somebody pointed at: an AppImage, a build of their own
            self.command = [str(Path(own).expanduser())]
            return
        found = next(filter(None, map(shutil.which, emulator.commands)), None)
        if found:
            self.command = [found]
            return
        for app in filter(None, (emulator.flathub, emulator.older)):
            if flatpak_installed(app):
                self.command, self.sandboxed, self.app = [flatpak() or "flatpak", "run"], True, app
                return

    @property
    def here(self) -> bool:
        return bool(self.command)

    def folder(self, *parts: str) -> Path:
        """Its own folder for settings and the like. A Flatpak keeps those apart from everybody else's."""
        kind, _, rest = self.emulator.data.partition("/")
        if self.sandboxed:
            places = {k: Path.home() / ".var/app" / self.app / d for k, d in (("config", "config"), ("share", "data"))}
        else:
            places = {"config": Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"),
                      "share": Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")}
        # Some keep to the one place or the other depending on how they were built.
        usual, other = places.get(kind, places["share"]) / rest, places["share" if kind == "config" else "config"] / rest
        return (other if rest and not usual.is_dir() and other.is_dir() else usual).joinpath(*parts)

    def told(self, line: str) -> str:
        """What its own settings say: ``name = value``, as nearly all of them write it."""
        try:
            text = self.folder(self.emulator.told[0]).read_text(encoding="utf-8", errors="replace") if self.emulator.told[0] else ""
        except OSError:
            return ""
        found = re.search(rf"^\s*{re.escape(line)}\s*=[ \t]*[\"']?(.*?)[\"']?[ \t]*$", text, re.M)
        return found.group(1) if found else ""

    def _set(self, line: str, usual: str) -> Path:
        """A folder of its own, or the one its settings say it is instead."""
        said = self.told(line) if line else ""
        if not said or said == "default" or said.startswith(":"):
            return self.folder(usual) if usual else self.folder()
        said = str(Path.home()) + said[1:] if said.startswith("~") else said
        return Path(said) if said.startswith("/") else self.folder(said)

    @property
    def bios_folder(self) -> Path:
        return self._set(self.emulator.told[1], self.emulator.bios)

    @property
    def cores(self) -> Path:
        return self._set("libretro_directory", "cores")

    def args(self, file: Path, full: bool) -> list[str]:
        """What it is told to start a game."""
        return (self.emulator.own if self.emulator.own and not self.sandboxed else self.emulator.start)(file, full)

    def start(self, args: list[str], *, see: list[Path], env: dict | None = None) -> list[str]:
        """The whole command. ``see`` are the folders a Flatpak has to be let into for this."""
        if not self.sandboxed:
            return [*self.command, *args]
        # Written to as well: some keep the saves of a game beside it.
        doors = [f"--filesystem={folder}" for folder in dict.fromkeys(map(str, see))]
        told = [f"--env={key}={value}" for key, value in (env or {}).items()]
        return [*self.command, *doors, *told, self.app, *args]


def install(emulator: Emulator, progress: Progress) -> None:
    if not flatpak():
        raise StepError(f"{emulator.name} is installed from Flathub, and Flatpak is not here. Install Flatpak with your package manager, "
                        f"or {emulator.name} itself, then try again.")
    flatpak_install(emulator.flathub, progress)


def install_firmware(where: Where, file: Path, progress: Progress) -> None:
    """Have RPCS3 put the console's own software in place. It does that without a window, and is told where the file is."""
    try:
        run(where.start(["--headless", "--installfw", str(file)], see=[file.parent]), progress, text="RPCS3")
    except StepError:
        pass                                                   # what counts is whether it is there now
    if not where.folder("dev_flash/vsh/module/vsh.self").is_file():
        raise StepError(f"RPCS3 did not take the file. Open RPCS3 and choose File → Install Firmware. The file is {file}")


# ── RetroArch's cores ────────────────────────────────────────────────────────
SYSTEM_CORES = ("/usr/lib/libretro", "/usr/lib/x86_64-linux-gnu/libretro", "/usr/lib64/libretro", "/usr/lib/aarch64-linux-gnu/libretro",
                "/usr/local/lib/libretro")


def core_file(core: str) -> str:
    return f"{core}_libretro.so"


def find_core(where: Where, core: str) -> Path | None:
    """A core that is here: RetroArch's own first, then one the system brought."""
    places = [where.cores]
    if not where.sandboxed:                                    # a Flatpak cannot see those, and could not run them
        places += map(Path, SYSTEM_CORES)
    return next((p / core_file(core) for p in places if (p / core_file(core)).is_file()), None)


def fetch_core(where: Where, core: str, progress: Progress) -> Path:
    """Get a core from libretro's server into RetroArch's own folder, where RetroArch finds it too."""
    base, name = CORES.format(machine=machine()), core_file(core) + ".zip"
    try:
        listing = requests.get(base + ".index-extended", headers=UA, timeout=30)
        listing.raise_for_status()
    except requests.RequestException as exc:
        raise StepError(f"The server for RetroArch's cores could not be reached: {type(exc).__name__}") from None
    wanted = next((line.split()[1] for line in listing.text.splitlines() if line.split()[2:] == [name]), None)
    if wanted is None:
        raise StepError(f"There is no “{core}” core for this kind of computer.")
    folder = where.cores
    folder.mkdir(parents=True, exist_ok=True)
    # Beside where it goes, and moved there whole: a game may be running with the old one.
    with tempfile.TemporaryDirectory(prefix=".new-", dir=folder) as fresh:
        archive = download(base + name, Path(fresh) / name, progress, f"Getting the {core} core")
        unpack(archive, Path(fresh) / "in", progress)
        made = Path(fresh) / "in" / core_file(core)
        if not made.is_file() or f"{_checksum(made):08x}" != wanted.lower().rjust(8, "0"):
            raise StepError(f"The {core} core did not arrive whole. Try again.")
        os.replace(made, folder / core_file(core))
    return folder / core_file(core)


def _checksum(file: Path) -> int:
    crc = 0
    with open(file, "rb") as f:
        while chunk := f.read(1 << 20):
            crc = zlib.crc32(chunk, crc)
    return crc
