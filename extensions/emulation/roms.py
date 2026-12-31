"""Finding games in the folders somebody keeps them in, and what to call them."""

from __future__ import annotations

import hashlib
import os
import re
import struct
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import systems

#: Folders beside games that hold everything but.
NOT_GAMES = re.compile(r"^(media|images?|videos?|manuals?|bios|firmware|saves?|states?|savestates?|screenshots?|textures?|shaders?|cheats?|downloaded_media|"
                       r"covers?|snaps?|boxarts?|artwork|themes?|system|gamelists?|\..*)$", re.I)
DISC = re.compile(r"\s*[(\[]\s*(?:disc|disk|cd|side)\s*([0-9]+|[a-h])(?:\s*of\s*[0-9]+)?\s*[)\]]", re.I)
#: What is in brackets says where a copy is from. These say that it is not the finished game.
UNFINISHED = re.compile(r"\((?:beta|proto|demo|sample|kiosk|program|unl)[^)]*\)", re.I)
#: What the pieces of a disc are called when nobody gave them a name. The folder has it then.
NAMELESS = re.compile(r"^(disc|disk|game|image|track ?0?1|cd|cdimage|eboot|default|rom|dump|boot)$", re.I)
#: A folder that is searched too deep is somebody's whole disk.
DEPTH = 5


@dataclass
class Rom:
    """One game found: a file, or – for the systems that have it so – a folder."""

    key: str
    system: str
    path: str                              # what an emulator is given
    name: str                              # as it is shown
    stem: str                              # as the file has it, which is what the lists of names know it by
    folder: str = ""                       # the folder of the search it was found in
    discs: list[str] = field(default_factory=list)
    size: int = 0
    whole: str = ""                        # the folder that is the game, where it is one

    def as_dict(self) -> dict:
        return asdict(self)


# ── names ────────────────────────────────────────────────────────────────────
def tidy(stem: str) -> str:
    """``Legend of Zelda, The - Link's Awakening (USA, Europe) (Rev 2)`` → ``The Legend of Zelda: Link's Awakening``."""
    name = stem.replace("_", " ") if " " not in stem else stem
    name = re.sub(r"\s*[(\[][^)\]]*[)\]]", "", name)
    name = re.sub(r"[™®©]", "", re.sub(r"\s+v\d+(\.\d+)+$", "", name)).strip(" -")
    if name == name.lower():
        name = re.sub(r"(?<![\w'])(?!(?:of|the|and|in|to|a|vs)\b)[a-z]", lambda m: m.group().upper(), name)
        name = name[:1].upper() + name[1:]
    first, dash, rest = name.partition(" - ")
    match = re.match(r"^(.*), (The|A|An|Der|Die|Das|Le|La|Les|El|Los|Las|Il)$", first)
    if match:
        first = f"{match.group(2)} {match.group(1)}"
    name = f"{first}: {rest}" if dash else first
    return re.sub(r"\s+", " ", name).strip() or stem


def key_of(system: str, name: str) -> str:
    """The same for the same file wherever it is moved to, so that nothing that was kept about it is lost."""
    return f"{system}-{hashlib.sha1(name.lower().encode('utf-8', 'replace')).hexdigest()[:14]}"


def sfo(file: Path) -> dict:
    """What a PlayStation game says about itself, in its ``PARAM.SFO``."""
    try:
        return sfo_bytes(file.read_bytes())
    except OSError:
        return {}


def sfo_bytes(data: bytes) -> dict:
    try:
        if data[:4] != b"\0PSF":
            return {}
        names, values, count = struct.unpack_from("<III", data, 8)
        out = {}
        for i in range(min(count, 200)):
            name_at, _kind, length, _room, value_at = struct.unpack_from("<HHIII", data, 20 + i * 16)
            start = names + name_at
            name = data[start:data.index(b"\0", start)].decode("ascii", "replace")
            out[name] = data[values + value_at:values + value_at + length].rstrip(b"\0").decode("utf-8", "replace")
        return out
    except (struct.error, ValueError):
        return {}


def number_of(rom: Rom) -> str:
    """The number of a game that is a folder: its files say it."""
    boot = Path(rom.path)
    for file in (boot.parents[1] / "PARAM.SFO", boot.parent / "sce_sys/param.sfo") if rom.system in ("ps3", "ps4") else ():
        number = sfo(file).get("TITLE_ID")
        if number:
            return re.sub(r"[^A-Z0-9]", "", number.upper())
    return ""


# ── files that belong to another file ────────────────────────────────────────
def named_in(file: Path) -> list[str]:
    """The files a ``.cue``, ``.gdi``, ``.m3u``, ``.ccd`` or ``.toc`` is the list of."""
    ending = file.suffix.lower()
    if ending in (".ccd", ".mds"):
        return [file.stem + e for e in (".img", ".sub", ".mdf", ".IMG", ".SUB")]
    if ending not in (".cue", ".gdi", ".m3u", ".toc"):
        return []
    try:
        if file.stat().st_size > 1 << 18:
            return []
        text = file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    if ending in (".cue", ".toc"):
        return re.findall(r'^\s*(?:FILE|DATAFILE)\s+"([^"]+)"', text, re.M | re.I) or re.findall(r"^\s*FILE\s+(\S+)", text, re.M | re.I)
    if ending == ".gdi":
        return [q or w for q, w in re.findall(r'^\s*\d+\s+\d+\s+\d+\s+\d+\s+(?:"([^"]+)"|(\S+))', text, re.M)]
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


def in_zip(file: Path) -> systems.System | None:
    """What a zip lying about is for, by what is in it."""
    if file.suffix.lower() != ".zip":
        return None
    try:
        with zipfile.ZipFile(file) as archive:
            names = [n for n in archive.namelist()[:50] if not n.endswith("/")]
    except (OSError, zipfile.BadZipFile, NotImplementedError):
        return None
    return next(filter(None, (systems.of_ending(os.path.splitext(n)[1]) for n in names)), None)


# ── games that are folders ───────────────────────────────────────────────────
def _folder_game(folder: Path, layout: str) -> tuple[Path, str] | None:
    """``(what starts it, its name)`` if this folder is one game."""
    try:
        if layout == "ps3":
            boot = next((p for p in (folder / "PS3_GAME/USRDIR/EBOOT.BIN", folder / "USRDIR/EBOOT.BIN") if p.is_file()), None)
            return (boot, sfo(boot.parents[1] / "PARAM.SFO").get("TITLE") or folder.name) if boot else None
        if layout == "ps4":
            boot = folder / "eboot.bin"
            return (boot, sfo(folder / "sce_sys/param.sfo").get("TITLE") or folder.name) if boot.is_file() else None
        if layout == "x360":
            boot = folder / "default.xex"
            return (boot, folder.name) if boot.is_file() else None
        if layout == "wiiu":
            code = folder / "code"
            boot = next(iter(sorted(code.glob("*.rpx"))), None) if code.is_dir() else None
            return (boot, folder.name) if boot else None
        if layout == "scummvm":
            named = next(iter(sorted(folder.glob("*.scummvm"))), None)
            has = any(p.is_file() for p in folder.iterdir())
            return (named or folder, folder.name) if has else None
        if layout == "dos":
            files = sorted(p for p in folder.iterdir() if p.is_file())
            for wanted in ("dosbox.conf", "start.bat", "run.bat", "play.bat"):
                found = next((p for p in files if p.name.lower() == wanted), None)
                if found:
                    return found, folder.name
            programs = [p for p in files if p.suffix.lower() in (".exe", ".com", ".bat") and not re.search(r"setup|install|config|uninst|sound", p.stem, re.I)]
            if not programs:
                return None
            like = re.sub(r"[^a-z0-9]", "", folder.name.lower())
            programs.sort(key=lambda p: (not like.startswith(re.sub(r"[^a-z0-9]", "", p.stem.lower())[:8] or "?"), p.suffix.lower() == ".bat", -p.stat().st_size))
            return programs[0], folder.name
    except OSError:
        return None
    return None


# ── the search ───────────────────────────────────────────────────────────────
class Search:
    """One look through one folder. ``found`` are the games, in the order they turned up."""

    def __init__(self, root: Path, system: str = "", check=lambda: None):
        self.root, self.check = Path(root), check
        self.fixed = systems.BY_ID.get(system)
        self.found: list[Rom] = []

    def run(self) -> list[Rom]:
        start = self.fixed or systems.of_folder(self.root.name)
        self._look(self.root, start, 0)
        return join_discs(self.found)

    def _look(self, folder: Path, system: systems.System | None, depth: int) -> None:
        self.check()
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name.lower())
        except OSError:
            return
        files = [Path(e.path) for e in entries if _is(e, "file")]
        folders = [Path(e.path) for e in entries if _is(e, "dir")]
        parts = {str(folder / name).lower() for file in files for name in named_in(file)}
        for file in files:
            if file.name.startswith(".") or str(file).lower() in parts:
                continue
            ending = file.suffix.lower()
            its = system if system is not None and self._belongs(file, ending, system) else \
                None if system is not None else systems.of_ending(ending) or in_zip(file)
            if its is not None:
                stem = folder.name if NAMELESS.match(file.stem) and depth else file.stem
                title = ""
                if its.id == "psvita":                          # its files are named by number as often as not: it says itself what it is
                    from .emulators import vita_title
                    title = str(vita_title(file).get("TITLE") or "").replace("\n", " ")
                self._add(file, its, title or stem, tidy(title or stem))
        if depth >= DEPTH:
            return
        for sub in folders:
            if NOT_GAMES.match(sub.name):
                continue
            its = self.fixed or systems.of_folder(sub.name) or system
            if its is not None and its.layout != "files" and its is system:
                game = _folder_game(sub, its.layout)
                if game is not None:
                    self._add(game[0], its, game[1], tidy(game[1]), whole=sub)
                    continue
            self._look(sub, its, depth + 1)

    @staticmethod
    def _belongs(file: Path, ending: str, system: systems.System) -> bool:
        if ending in system.endings:
            # A .bin with a sheet beside it is a piece of a disc, also when
            # the sheet names it wrongly, as renamed ones do.
            if ending == ".bin" and system.discs and any(file.with_suffix(e).is_file() for e in (".cue", ".gdi", ".CUE")):
                return False
            return True
        return system.zipped and ending in systems.ZIPS

    def _add(self, path: Path, system: systems.System, stem: str, name: str, whole: Path | None = None) -> None:
        try:
            size = path.stat().st_size if whole is None else 0
            for part in named_in(path) if whole is None else ():       # a sheet is small, the disc it is for is not
                piece = path.parent / part
                size += piece.stat().st_size if piece.is_file() else 0
        except OSError:
            return
        self.found.append(Rom(key_of(system.id, (whole or path).name), system.id, str(path), name, stem, str(self.root), size=size, whole=str(whole or "")))


def _is(entry: os.DirEntry, what: str) -> bool:
    try:
        return entry.is_dir() if what == "dir" else entry.is_file()
    except OSError:
        return False


#: What lies beside games and is no mistake.
BESIDE = {".txt", ".nfo", ".sav", ".srm", ".state", ".auto", ".jpg", ".jpeg", ".png", ".xml", ".dat", ".sbi", ".md5", ".sha1", ".url", ".html", ".pdf", ".cfg", ".ini",
          ".json", ".log", ".bak", ".rtc", ".mcr", ".mcd", ".ps2", ".keys", ".part", ".crdownload", ".download"}
ARCHIVES = {".rar", ".7z", ".zip", ".tar", ".gz", ".xz", ".bz2", ".tgz"}


def strangers(folder: Path, system: systems.System, most: int = 3) -> list[tuple[str, str]]:
    """Files somebody put there for a system that are no game for it: ``[(name, why)]``.

    ``why`` is ``archive`` for one that has to be unpacked first, the id of
    the system it is a game for instead, or ``""``.
    """
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name.lower())
    except OSError:
        return []
    files = [Path(e.path) for e in entries if _is(e, "file") and not e.name.startswith(".")]
    parts = {name.lower() for file in files for name in named_in(file)}
    out: list[tuple[str, str]] = []
    for file in files:
        ending = file.suffix.lower()
        if Search._belongs(file, ending, system) or ending in BESIDE or file.name.lower() in parts or ending == ".bin" and system.discs:
            continue
        other = systems.of_ending(ending)
        out.append((file.name, "archive" if ending in ARCHIVES else other.id if other is not None else ""))
        if len(out) >= most:
            break
    return out


def join_discs(found: list[Rom]) -> list[Rom]:
    """``… (Disc 1)`` and ``… (Disc 2)`` are one game. So are they and the list of them, where there is one."""
    out: list[Rom] = []
    groups: dict[tuple, list[tuple[str, Rom]]] = {}
    lists = {(rom.system, rom.stem.lower()) for rom in found if rom.path.lower().endswith(".m3u")}
    listed = {str(Path(rom.path).parent / name).lower() for rom in found if rom.path.lower().endswith(".m3u") for name in named_in(Path(rom.path))}
    for rom in found:
        if rom.path.lower() in listed:
            continue
        match = DISC.search(rom.stem)
        if not match or not systems.BY_ID[rom.system].discs and rom.system not in ("c64", "amiga", "atarist", "x68000", "amstradcpc"):
            out.append(rom)
            continue
        together = DISC.sub("", rom.stem)
        if (rom.system, together.lower()) in lists:
            continue
        group = (rom.system, together.lower())
        if group not in groups:
            groups[group] = []
            out.append(rom)                                  # holds the place of all of them
        groups[group].append((match.group(1).rjust(3, "0").lower(), rom))
    for (system, _name), discs in groups.items():
        discs.sort(key=lambda d: d[0])
        first = discs[0][1]
        place = next(i for i, rom in enumerate(out) if any(rom is d for _n, d in discs))
        together = DISC.sub("", first.stem)
        out[place] = Rom(key_of(system, together), system, first.path, tidy(together), first.stem, first.folder,
                         [d.path for _n, d in discs] if len(discs) > 1 else [], sum(d.size for _n, d in discs))
    return out


def find_all(folders: list[dict], check=lambda: None) -> list[Rom]:
    """The games in every folder. The same file found twice, by folders inside each other, is one game."""
    out: dict[str, Rom] = {}
    paths: set[str] = set()
    for entry in folders:
        root = Path(str(entry.get("path") or "")).expanduser()
        if not root.is_dir():
            continue
        for rom in Search(root, str(entry.get("system") or ""), check).run():
            real = os.path.realpath(rom.path)
            if real in paths:
                continue
            paths.add(real)
            key, more = rom.key, 2
            while key in out:                                # two files of one name in two folders
                key, more = f"{rom.key}-{more}", more + 1
            rom.key = key
            out[key] = rom
    return list(out.values())
