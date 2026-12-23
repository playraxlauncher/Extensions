"""What a game's own folder says about its achievements.

An emulator is installed *into* a game: a replacement ``steam_api64.dll`` and a
config file beside it. That config is the most reliable thing there is about
the game — it names the Steam app id the game was patched to use, which is the
name of the folder the emulator saves into, and some emulators ship the whole
achievement list with it. Reading it means the right save folder is found
straight away, rather than guessed at from whatever happens to be in a prefix.

The config is rarely beside the executable. A Unity game keeps its Steam
library in ``<Name>_Data/Plugins/x86_64``, an Unreal one under
``Engine/Binaries/ThirdParty/Steamworks/…/Win64``, Ren'Py under
``lib/py3-windows-x86_64``. So the folder is walked, a few levels deep and
without going into the folders that hold a game's data rather than its code.

What is looked for:

=======================  =====================================================
``steam_appid.txt``      the app id, for any emulator and for Steam itself
``steam_settings/``      Goldberg / GSE: the app id, the achievement list,
                         and where it saves (``configs.user.ini``)
``local_save.txt``       older Goldberg: saves beside the game, not in AppData
``steam_emu.ini``        CODEX and RUNE: the app id, and which of the two
``tenoke.ini``           TENOKE: the app id and the whole achievement list
``OnlineFix.ini``        Online-Fix: the real app id behind the fake one
=======================  =====================================================
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

#: How far below the game's folder a config can be. Unreal's is six down.
MAX_DEPTH = 7
#: How many folders one game may cost. A game with a mod folder of fifty
#: thousand entries is not walked to the end of it.
MAX_FOLDERS = 2500

#: Folders that hold a game's data rather than its code, and so never an
#: emulator's config. Lower-case.
SKIP = {
    "content", "paks", "streamingassets", "resources", "managed", "mono",
    "monobleedingedge", "il2cpp_data", "movies", "video", "videos", "audio", "sound",
    "sounds", "music", "fonts", "localization", "locales", "shadercache", "saved",
    "screenshots", "logs", "__pycache__", ".git", "renpy", "cache", "gi", "textures",
    "maps", "levels", "assets", "data.unity3d", "steamdata", "mods", "workshop",
}

#: Folder names an executable lives in rather than a game. Climbing out of
#: them finds the game's own folder from wherever the executable is.
_BINARY_FOLDERS = {"win64", "win32", "x64", "x86", "x86_64", "binaries", "bin", "bin64",
                   "bin32", "linux", "linux64", "linux32", "linuxnosteam", "wingdk"}

_DIGITS = re.compile(r"\d+")


@dataclass
class Gbe:
    """One Goldberg / GSE ``steam_settings`` folder."""

    folder: Path
    appid: str = ""
    #: What its saves folder is called, ``GSE Saves`` unless told otherwise.
    saves_name: str = ""
    #: A folder it saves into instead of AppData, when it was set up that way.
    local_save: Path | None = None
    #: Its own ``achievements.json``: names, descriptions and pictures.
    schema: Path | None = None


@dataclass
class GameFolder:
    """Everything the game's folder says, in the order it was found."""

    root: Path
    appids: list[str] = field(default_factory=list)
    gbe: list[Gbe] = field(default_factory=list)
    #: ``(config, emulator)`` — CODEX or RUNE, from ``steam_emu.ini``.
    codex: list[tuple[Path, str]] = field(default_factory=list)
    tenoke: list[Path] = field(default_factory=list)
    onlinefix: list[Path] = field(default_factory=list)
    #: Older Goldberg's ``local_save.txt`` folders, made absolute.
    local_saves: list[Path] = field(default_factory=list)

    def add_appid(self, appid: str) -> None:
        if appid and appid not in self.appids:
            self.appids.append(appid)

    @property
    def emulated(self) -> bool:
        """Whether an emulator is installed – which means it will be recording."""
        return bool(self.gbe or self.codex or self.tenoke or self.onlinefix or self.local_saves)


# ── where the game is ────────────────────────────────────────────────────────
def game_root(exe: Path, games_folder: Path | None = None) -> Path | None:
    """The folder a game lives in, from the path to its executable.

    Inside the games folder it is the folder directly under that one – which
    is how people lay a game out, wherever its executable is. Anywhere else,
    the executable's folder, climbed out of anything named like a binaries
    folder, and out of an Unreal game's project folder to the one holding
    ``Engine`` as well.
    """
    exe = Path(exe).expanduser()
    if exe.is_dir():
        folder = exe
    elif exe.parent.is_dir():
        folder = exe.parent
    else:
        return None
    if games_folder is not None:
        try:
            inside = folder.resolve().relative_to(Path(games_folder).expanduser().resolve()).parts
        except (OSError, ValueError):
            inside = ()
        if inside:
            return Path(games_folder).expanduser() / inside[0]
    home = Path.home()
    while folder.name.lower() in _BINARY_FOLDERS and folder.parent != folder \
            and folder.parent != home:
        folder = folder.parent
    if (folder.parent / "Engine").is_dir() and folder.parent != home:
        folder = folder.parent
    return folder


def broad(folder: Path, games_folder: Path | None = None) -> bool:
    """Whether a folder holds more than one game, and so must not be walked.

    An executable added from ``~/Downloads`` or ``/tmp`` has that as its
    folder, and walking it would find every other game's config in there and
    take them for this one's.
    """
    try:
        folder = Path(folder).resolve()
        home = Path.home().resolve()
    except OSError:
        return True
    keep = {Path("/"), home, *home.parents, Path("/tmp")}
    if games_folder is not None:
        try:
            keep.add(Path(games_folder).expanduser().resolve())
        except OSError:
            pass
    if folder in keep:
        return True
    if home in folder.parents:
        return len(folder.relative_to(home).parts) < 2
    return len(folder.parts) < 3


# ── reading it ───────────────────────────────────────────────────────────────
def scan(root: Path, *, depth: int = MAX_DEPTH) -> GameFolder:
    """Walk a game's folder for every emulator config in it.

    ``depth`` 0 reads the folder itself and nothing below it – for a game
    whose folder is somewhere :func:`broad`.
    """
    root = Path(root)
    found = GameFolder(root=root)
    if not root.is_dir():
        return found
    visited = 0
    queue: list[tuple[Path, int]] = [(root, 0)]
    while queue and visited < MAX_FOLDERS:
        folder, level = queue.pop(0)
        visited += 1
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        names = {entry.name.lower(): entry for entry in entries}
        _read_markers(found, Path(folder), names)
        if level >= depth:
            continue
        for entry in entries:
            try:
                if not entry.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            lower = entry.name.lower()
            if lower in SKIP or lower == "steam_settings" or lower.endswith(".app"):
                continue
            queue.append((Path(entry.path), level + 1))
    return found


def _read_markers(found: GameFolder, folder: Path, names: dict) -> None:
    """What one folder contributes. ``names`` maps lower-case names to entries."""
    if "steam_appid.txt" in names:
        found.add_appid(read_appid_txt(folder / names["steam_appid.txt"].name))
    if "steam_settings" in names and names["steam_settings"].is_dir():
        gbe = read_gbe(folder / names["steam_settings"].name)
        found.gbe.append(gbe)
        found.add_appid(gbe.appid)
    if "local_save.txt" in names:
        local = read_local_save(folder / names["local_save.txt"].name)
        if local is not None:
            found.local_saves.append(local)
    if "steam_emu.ini" in names:
        config = folder / names["steam_emu.ini"].name
        appid, emulator = read_steam_emu(config)
        found.codex.append((config, emulator))
        found.add_appid(appid)
    if "tenoke.ini" in names:
        from .sources import tenoke_appid
        config = folder / names["tenoke.ini"].name
        found.tenoke.append(config)
        found.add_appid(tenoke_appid(config))
    for name in ("onlinefix.ini", "onlinefix64.ini"):
        if name in names:
            config = folder / names[name].name
            found.onlinefix.append(config)
            found.add_appid(read_onlinefix(config))


def read_appid_txt(path: Path) -> str:
    """The number in a ``steam_appid.txt``, ignoring whatever else is in it."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    match = _DIGITS.search(text)
    return match.group(0) if match else ""


def read_gbe(settings: Path) -> Gbe:
    """A ``steam_settings`` folder: its app id, its save location, its list.

    ``configs.user.ini`` decides where it saves:

        [user::saves]
        local_save_path=./saves      # beside the game instead of AppData
        saves_folder_name=GSE Saves  # what the AppData folder is called

    A relative ``local_save_path`` is relative to the folder ``steam_settings``
    is in – which is the folder the emulator's library is in.
    """
    settings = Path(settings)
    gbe = Gbe(folder=settings)
    gbe.appid = read_appid_txt(settings / "steam_appid.txt") or \
        read_appid_txt(settings.parent / "steam_appid.txt")
    for name in ("achievements.json",):
        if (settings / name).is_file():
            gbe.schema = settings / name
    user = plain_ini(settings / "configs.user.ini").get("user::saves", {})
    gbe.saves_name = user.get("saves_folder_name", "").strip().strip('"')
    local = user.get("local_save_path", "").strip().strip('"')
    if local:
        path = Path(local.replace("\\", "/")).expanduser()
        gbe.local_save = path if path.is_absolute() else (settings.parent / path)
    return gbe


def read_local_save(path: Path) -> Path | None:
    """Older Goldberg's ``local_save.txt``: the folder to save in, beside it."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    name = (text.splitlines() or [""])[0].strip() or "SAVE"
    folder = Path(name.replace("\\", "/"))
    return folder if folder.is_absolute() else Path(path).parent / folder


def read_steam_emu(config: Path) -> tuple[str, str]:
    """``(appid, emulator)`` out of CODEX's or RUNE's ``steam_emu.ini``.

    The two write the same file and save to different folders. Which one this
    is, is in the file's own banner — RUNE says where it keeps its data
    (``…\\Steam\\RUNE\\690830``) — and CODEX is the one that does not say.
    """
    try:
        text = Path(config).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "", "CODEX"
    emulator = "RUNE" if re.search(r"\\Steam\\RUNE\\|-RUNE-|\bRUNE\b", text) else "CODEX"
    appid = ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.lower().startswith("appid") and "=" in stripped:
            match = _DIGITS.search(stripped.partition("=")[2])
            if match:
                appid = match.group(0)
                break
    return appid, emulator


def read_onlinefix(config: Path) -> str:
    """The real app id out of ``OnlineFix.ini``.

    ``[Main] RealAppId`` is the game; ``FakeAppId`` is Spacewar (480), which
    every Online-Fix game pretends to be on the network and is never the one
    the achievements belong to. The Linux build of the fix moves the real one
    to ``[OnlineFix Linux]`` and puts the fake in ``[Main]``, so that section
    wins when it is there.
    """
    data = plain_ini(config)
    for section in ("onlinefix linux", "main"):
        value = data.get(section, {}).get("realappid", "")
        match = _DIGITS.search(value)
        if match and match.group(0) != "480":
            return match.group(0)
    return ""


def read_gbe_schema(path: Path) -> dict[str, dict]:
    """Goldberg's own ``steam_settings/achievements.json``.

    A list of ``{"name", "displayName", "description", "hidden", "icon",
    "icongray"}``. ``displayName`` and ``description`` are sometimes a string
    and sometimes ``{"english": …, "german": …}``; pictures are paths relative
    to ``steam_settings``.
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}
    if isinstance(data, dict):
        data = list(data.values())
    if not isinstance(data, list):
        return {}
    base = Path(path).parent
    out: dict[str, dict] = {}
    for item in data:
        if not isinstance(item, dict):
            continue
        key = str(item.get("name") or "").strip()
        if not key:
            continue
        icon = _local_picture(base, item.get("icon"))
        gray = _local_picture(base, item.get("icon_gray") or item.get("icongray"))
        out[key] = {
            "key": key,
            "name": _localised(item.get("displayName")) or key,
            "description": _localised(item.get("description")),
            "hidden": str(item.get("hidden", "0")).strip().lower() not in ("0", "", "false"),
            "icon": icon,
            "icon_locked": gray,
        }
    return out


def _localised(value) -> str:
    if isinstance(value, dict):
        return str(value.get("english") or next(iter(value.values()), "") or "").strip()
    return str(value or "").strip()


def _local_picture(base: Path, name) -> str:
    """A picture an emulator shipped, as a path on disk; or the bare name if it did not."""
    name = str(name or "").strip()
    if not name or name.startswith(("http://", "https://")):
        return name
    local = base / name.replace("\\", "/")
    return str(local) if local.is_file() else Path(name).name


def plain_ini(path: Path) -> dict[str, dict[str, str]]:
    """A forgiving INI read: section names lower-cased, keys lower-cased.

    Not ``configparser``: these files repeat keys, put braces in values and
    comment with ``#`` after a value, and configparser is stricter about all
    three than there is any need to be here.
    """
    out: dict[str, dict[str, str]] = {}
    section = ""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith((";", "#")):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            out.setdefault(section, {})
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        out.setdefault(section, {})[key.strip().lower()] = value.split(" #")[0].strip()
    return out
