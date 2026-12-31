"""The cores Playrax's own player runs: getting them, and putting where they look what they need.

A core is the part of an emulator that does the emulating, as a library. They
are built by the libretro project and fetched from its server, a few megabytes
each, the first time a game needs one. Nothing of RetroArch is used to run
them; where somebody has played with RetroArch before, their saves and console
files are taken over, and nothing of theirs is changed.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import struct
import tempfile
import zlib
from fnmatch import fnmatch
from pathlib import Path

import requests

from playrax.api.run import UA, Progress, StepError, download, unpack

BUILDBOT = "https://buildbot.libretro.com/"
CORES = BUILDBOT + "nightly/linux/{machine}/latest/"
ASSETS = BUILDBOT + "assets/system/"
#: Cores a distribution has packaged, which are as good as the ones from the server.
SYSTEM_CORES = ("/usr/lib/libretro", "/usr/lib/x86_64-linux-gnu/libretro", "/usr/lib64/libretro", "/usr/lib/aarch64-linux-gnu/libretro",
                "/usr/local/lib/libretro")

#: What a core is called, where its file name does not say it well enough.
NAMES = {
    "a5200": "a5200", "azahar": "Azahar", "blastem": "BlastEm", "bluemsx": "blueMSX", "bsnes": "bsnes", "cap32": "Caprice32", "crocods": "CrocoDS",
    "desmume": "DeSmuME", "dolphin": "Dolphin", "dosbox_pure": "DOSBox Pure", "fbneo": "FinalBurn Neo", "fceumm": "FCEUmm", "flycast": "Flycast",
    "fmsx": "fMSX", "freeintv": "FreeIntv", "fuse": "Fuse", "gambatte": "Gambatte", "gearcoleco": "Gearcoleco", "geargrafx": "Geargrafx",
    "gearsystem": "Gearsystem", "genesis_plus_gx": "Genesis Plus GX", "geolith": "Geolith", "handy": "Handy", "hatari": "Hatari", "hatarib": "hatariB",
    "kronos": "Kronos", "mame": "MAME", "mame2003_plus": "MAME 2003-Plus", "mednafen_lynx": "Beetle Lynx", "mednafen_ngp": "Beetle NeoPop",
    "mednafen_pce": "Beetle PCE", "mednafen_pcfx": "Beetle PC-FX", "mednafen_psx_hw": "Beetle PSX", "mednafen_saturn": "Beetle Saturn",
    "mednafen_vb": "Beetle VB", "mednafen_wswan": "Beetle Cygne", "melondsds": "melonDS", "mesen": "Mesen", "mesen-s": "Mesen-S", "mgba": "mGBA",
    "mupen64plus_next": "Mupen64Plus", "neocd": "NeoCD", "nestopia": "Nestopia", "o2em": "O2EM", "opera": "Opera", "parallel_n64": "ParaLLEl N64",
    "pcsx_rearmed": "PCSX ReARMed", "picodrive": "PicoDrive", "pokemini": "PokeMini", "ppsspp": "PPSSPP", "prosystem": "ProSystem", "puae": "PUAE",
    "px68k": "PX68k", "race": "RACE", "retro8": "Retro8", "sameboy": "SameBoy", "scummvm": "ScummVM", "snes9x": "Snes9x", "stella": "Stella",
    "stella2023": "Stella 2023", "swanstation": "SwanStation", "tic80": "TIC-80", "vbam": "VBA-M", "vecx": "vecx", "vice_x64": "VICE",
    "vice_x64sc": "VICE (accurate)", "virtualjaguar": "Virtual Jaguar", "wasm4": "WASM-4", "yabasanshiro": "YabaSanshiro", "ymir": "Ymir",
}
#: Files a core cannot do without, besides itself: the archive on libretro's server.
NEEDS = {"ppsspp": "PPSSPP.zip", "dolphin": "Dolphin.zip", "bluemsx": "blueMSX.zip", "scummvm": "ScummVM.zip"}
#: Cores that open an archive themselves, and for which it is the game.
OPEN_ARCHIVES = {"fbneo", "mame", "mame2003_plus", "geolith", "dosbox_pure"}


def machine() -> str:
    return {"aarch64": "aarch64", "arm64": "aarch64"}.get(platform.machine().lower(), "x86_64")


def name_of(core: str) -> str:
    return NAMES.get(core) or core.replace("_", " ")


def core_file(core: str) -> str:
    return f"{core}_libretro.so"


def find_core(folder: Path, core: str) -> Path | None:
    """A core that is here: one Playrax fetched first, then one the system brought."""
    places = [Path(folder), *map(Path, SYSTEM_CORES)]
    return next((p / core_file(core) for p in places if (p / core_file(core)).is_file()), None)


def fetch_core(folder: Path, core: str, progress: Progress) -> Path:
    """Get a core from libretro's server. It is checked against the list there before it takes its place."""
    base, name = CORES.format(machine=machine()), core_file(core) + ".zip"
    try:
        listing = requests.get(base + ".index-extended", headers=UA, timeout=30)
        listing.raise_for_status()
    except requests.RequestException as exc:
        raise StepError(f"The server with the emulators could not be reached: {type(exc).__name__}") from None
    wanted = next((line.split()[1] for line in listing.text.splitlines() if line.split()[2:] == [name]), None)
    if wanted is None:
        raise StepError(f"There is no {name_of(core)} for this kind of computer.")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    # Beside where it goes, and moved there whole: a game may be running with the old one.
    with tempfile.TemporaryDirectory(prefix=".new-", dir=folder) as fresh:
        archive = download(base + name, Path(fresh) / name, progress, f"Getting {name_of(core)}")
        unpack(archive, Path(fresh) / "in", progress)
        made = Path(fresh) / "in" / core_file(core)
        if not made.is_file() or f"{_checksum(made):08x}" != wanted.lower().rjust(8, "0"):
            raise StepError(f"{name_of(core)} did not arrive whole. Try again.")
        os.replace(made, folder / core_file(core))
    return folder / core_file(core)


def fetch_needs(system: Path, core: str, progress: Progress) -> None:
    """The files a core keeps beside the console's own, unpacked into the system folder. Once."""
    archive = NEEDS.get(core)
    stamp = Path(system) / f".{core}"
    if not archive or stamp.exists():
        return
    Path(system).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".new-", dir=system) as fresh:
        file = download(ASSETS + archive, Path(fresh) / archive, progress, f"Getting {name_of(core)}'s files")
        unpack(file, Path(system), progress)
    stamp.touch()


def _checksum(file: Path) -> int:
    crc = 0
    with open(file, "rb") as f:
        while chunk := f.read(1 << 20):
            crc = zlib.crc32(chunk, crc)
    return crc


# ── what RetroArch has ───────────────────────────────────────────────────────
def retroarch_homes() -> list[Path]:
    """The folders RetroArch keeps its things in, installed by the system or from Flathub."""
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return [p for p in (config / "retroarch", Path.home() / ".var/app/org.libretro.RetroArch/config/retroarch") if p.is_dir()]


def retroarch_folders(setting: str, usual: str) -> list[Path]:
    """Where RetroArch has its saves, states or console files: what its settings say, or where they are when they say nothing."""
    out: list[Path] = []
    for home in retroarch_homes():
        try:
            text = (home / "retroarch.cfg").read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        found = re.search(rf'^\s*{setting}\s*=\s*"(.*?)"\s*$', text, re.M)
        said = found.group(1) if found else ""
        if said and said != "default" and not said.startswith(":"):
            out.append(Path(said).expanduser())
        out.append(home / usual)
    return [p for p in dict.fromkeys(out) if p.is_dir()]


def rzip(data: bytes) -> bytes:
    """A state as RetroArch packs it, unpacked. Anything else is given back as it is."""
    if not data.startswith(b"#RZIPv"):
        return data
    try:
        _chunk, total = struct.unpack_from("<IQ", data, 8)
        out, at = bytearray(), 20
        while at + 4 <= len(data) and len(out) < total:
            length = struct.unpack_from("<I", data, at)[0]
            out += zlib.decompress(data[at + 4:at + 4 + length])
            at += 4 + length
        return bytes(out) if len(out) == total else b""
    except (struct.error, zlib.error):
        return b""


def take_over(stems: list[str], saves: Path, states: Path, save_name: str, core: str) -> list[str]:
    """Copy what RetroArch kept of a game, where this player has nothing of it yet. Gives back what was taken."""
    taken: list[str] = []
    wanted = [s for s in dict.fromkeys(stems) if s]

    def newest(folders: list[Path], ending: str, under: str = "") -> Path | None:
        found = []
        for folder in folders:
            for stem in wanted:
                for place in (folder, *(p for p in folder.iterdir() if p.is_dir() and (not under or p.name.lower().startswith(under)))):
                    file = place / f"{stem}{ending}"
                    if file.is_file():
                        found.append(file)
        return max(found, key=lambda p: p.stat().st_mtime, default=None)

    try:
        for ending in (".srm", ".rtc"):
            target = saves / f"{save_name}{ending}"
            if not target.exists() and (file := newest(retroarch_folders("savefile_directory", "saves"), ending)) is not None:
                data = rzip(file.read_bytes())
                if data:
                    saves.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
                    taken.append(ending)
        # A state only means something to the core that made it, and RetroArch's folder for one is named after it.
        if not any(states.glob("*.state")):
            file = newest(retroarch_folders("savestate_directory", "states"), ".state", under=name_of(core).split()[0].lower())
            data = rzip(file.read_bytes()) if file is not None else b""
            if data:
                states.mkdir(parents=True, exist_ok=True)
                (states / "slot1.state").write_bytes(data)
                taken.append(".state")
    except OSError:
        pass
    return taken


# ── the console's own files ──────────────────────────────────────────────────
def find_file(places: list[Path], name: str) -> Path | None:
    """A console's file by the name it goes by, which may have ``*`` in it, in any of these folders.

    ``keropi/iplrom.dat`` is looked for there, and also lying about on its own.
    """
    folder, _, last = name.rpartition("/")
    for place in places:
        for inside in dict.fromkeys((Path(place) / folder, Path(place))):
            try:
                for file in inside.iterdir():
                    if fnmatch(file.name.lower(), last.lower()) and file.is_file():
                        return file
            except OSError:
                continue
    return None


def lay_out(system: Path, own: Path, names: list[str], others: list[Path]) -> None:
    """Make the folder a core looks in have somebody's console files in it.

    ``own`` is the folder they put them in, all of which is shown there.
    ``names`` are the ones this game's machine asks for, which are also looked
    for in ``others``. Links only: nothing is moved, and nothing that is there
    already is touched.
    """
    system.mkdir(parents=True, exist_ok=True)

    def link(source: Path, target: Path) -> None:
        try:
            if target.is_symlink() and not target.exists():
                target.unlink()
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.symlink_to(source.resolve())
        except OSError:
            try:
                shutil.copyfile(source, target)
            except OSError:
                pass

    if own.is_dir():
        for file in own.rglob("*"):
            if file.is_file():
                link(file, system / file.relative_to(own))
    for name in names:
        if find_file([system], name) is None and (found := find_file([own, *others], name)) is not None:
            last = found.name if "*" in name else name.rpartition("/")[2]
            link(found, system / name.rpartition("/")[0] / last)


__all__ = ["NAMES", "NEEDS", "OPEN_ARCHIVES", "SYSTEM_CORES", "core_file", "fetch_core", "fetch_needs", "find_core", "find_file", "lay_out",
           "machine", "name_of", "retroarch_folders", "retroarch_homes", "rzip", "take_over"]
