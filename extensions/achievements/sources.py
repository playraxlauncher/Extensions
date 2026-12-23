"""Where a Steam emulator writes down what you have unlocked, and how to read it.

A game that is not running through Steam still keeps score. The Steam emulator
standing in for the real API writes a file every time an achievement unlocks,
and that file is the whole story — there is no service to ask and no account
to log into. Finding and reading it is all an achievement watcher does.

They fall into three families.

**In the prefix.** Under ``drive_c``, a folder per Steam app id:

=====================  ===========================================================
Goldberg / GSE         ``users/<you>/AppData/Roaming/GSE Saves``
Goldberg (older)       ``users/<you>/AppData/Roaming/Goldberg SteamEmu Saves``
Goldberg Uplay R2      ``users/<you>/AppData/Roaming/Goldberg UplayEmu Saves``
CODEX                  ``users/Public/Documents/Steam/CODEX``
CODEX (older)          ``users/<you>/AppData/Roaming/Steam/CODEX``
RUNE                   ``users/Public/Documents/Steam/RUNE``
Online-Fix             ``users/Public/Documents/OnlineFix`` (``Stats/Achievements.ini``)
=====================  ===========================================================

``<you>`` is ``steamuser`` under Proton and your own login name under plain
Wine, so every user folder is looked in rather than only Proton's. Goldberg's
Uplay build names its folder after the *Ubisoft* id, which is mapped back to
the Steam one with ``uplay-steam.json`` (from Sentinel, which took it from
PSerban93's Achievements); one with no Steam id is skipped.

**On Linux itself.** A native game patched with Goldberg's Linux build saves
the same way under ``$XDG_DATA_HOME`` – ``~/.local/share/GSE Saves`` – because
that is where the Linux build puts AppData.

**In the game folder.** TENOKE keeps everything beside the game: ``tenoke.ini``
holds the real Steam app id *and the whole achievement schema*, and
``SteamData/user_stats.ini`` holds what has been unlocked. Goldberg can be set
up the same way (``local_save_path``). Nothing of it is in the prefix.

Watching is by modification time rather than by a file-system notifier: the
file is rewritten wholesale on every unlock, the game writes it at most a few
times a minute, and a poll has no inotify limits to run into on a prefix that
contains tens of thousands of files.

The prefix layouts and their two formats are as
`Sentinel <https://github.com/RemakeCode/sentinel>`_ documents them; TENOKE's
and Online-Fix's are read off real installations.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

#: The formats, by what reads them.
JSON, INI, TENOKE = "json", "ini", "tenoke"

#: Each emulator that saves in a prefix: a name, where it saves under
#: ``drive_c`` (``*`` is any user), and which file in an app's folder to read.
EMULATORS: tuple[tuple[str, str, str], ...] = (
    ("Goldberg / GSE", "users/*/AppData/Roaming/GSE Saves", "achievements.json"),
    ("Goldberg (older)", "users/*/AppData/Roaming/Goldberg SteamEmu Saves", "achievements.json"),
    ("Goldberg Uplay R2", "users/*/AppData/Roaming/Goldberg UplayEmu Saves", "achievements.json"),
    ("CODEX", "users/Public/Documents/Steam/CODEX", "achievements.ini"),
    ("CODEX (older)", "users/*/AppData/Roaming/Steam/CODEX", "achievements.ini"),
    ("RUNE", "users/Public/Documents/Steam/RUNE", "achievements.ini"),
    ("Online-Fix", "users/Public/Documents/OnlineFix", "Stats/Achievements.ini"),
)

#: The ones a native Linux game uses, under ``$XDG_DATA_HOME``.
NATIVE: tuple[tuple[str, str, str], ...] = (
    ("Goldberg / GSE (Linux)", "GSE Saves", "achievements.json"),
    ("Goldberg (older, Linux)", "Goldberg SteamEmu Saves", "achievements.json"),
)

#: The emulator whose folders are named after Ubisoft's ids, not Steam's.
UPLAY = "Goldberg Uplay R2"

_APPID = re.compile(r"^\d+$")

#: Emulators that keep their files in the game's own folder rather than in the
#: prefix. ``marker`` identifies one; ``state`` is what it writes.
GAME_FOLDER_EMULATORS: tuple[tuple[str, str, str], ...] = (
    ("TENOKE", "tenoke.ini", "SteamData/user_stats.ini"),
)


@dataclass(frozen=True)
class Unlocked:
    """What an emulator recorded about one achievement.

    Deliberately only the facts in the file. The name, the description and the
    icon come from Steam and are joined on :attr:`key` later — keeping the two
    apart is what lets the watcher work for a game Steam has never heard of.
    """

    key: str
    earned: bool = False
    #: Unix time, or 0 when the emulator did not write one.
    earned_at: int = 0
    progress: int = 0
    target: int = 0

    @property
    def partial(self) -> bool:
        """Whether this is a counter part-way along rather than a yes or no."""
        return not self.earned and self.target > 0 and self.progress > 0

    @property
    def fraction(self) -> float:
        if self.earned:
            return 1.0
        if self.target <= 0:
            return 0.0
        return max(0.0, min(1.0, self.progress / self.target))


@dataclass(frozen=True)
class SaveFile:
    """One game's achievement state, wherever it turned out to be.

    ``path`` need not exist yet: an emulator that has not recorded anything
    has not written its file, and knowing where it *will* is what lets the
    first unlock of a game be announced, and lets one be earned by hand.
    """

    path: Path
    appid: str
    emulator: str
    #: The emulator's own description of its achievements, when it ships one.
    #: TENOKE does, which means a game using it needs nothing from Steam at
    #: all — names, descriptions and icons are already on the disk.
    schema_path: Path | None = None

    @property
    def mtime(self) -> float:
        try:
            return self.path.stat().st_mtime
        except OSError:
            return 0.0

    @property
    def exists(self) -> bool:
        return self.path.is_file()

    @property
    def format(self) -> str:
        if self.emulator == "TENOKE":
            return TENOKE
        return JSON if self.path.suffix.lower() == ".json" else INI


# ── Ubisoft's ids ────────────────────────────────────────────────────────────
_UPLAY: dict[str, str] | None = None


def uplay_to_steam(uplay_id: str) -> str:
    """The Steam app id a Ubisoft game id corresponds to, or ``""``."""
    global _UPLAY
    if _UPLAY is None:
        try:
            _UPLAY = json.loads((Path(__file__).parent / "uplay-steam.json").read_text())
        except (OSError, ValueError):
            _UPLAY = {}
    return _UPLAY.get(str(uplay_id), "")


# ── finding the files ────────────────────────────────────────────────────────
def _drive_c(prefix: Path) -> Path | None:
    for candidate in (Path(prefix) / "drive_c", Path(prefix) / "pfx" / "drive_c"):
        if candidate.is_dir():
            return candidate
    return None


def _users(drive_c: Path) -> list[Path]:
    """The user folders in a prefix, Proton's first. ``Public`` is not one."""
    users = drive_c / "users"
    try:
        found = [entry for entry in users.iterdir()
                 if entry.is_dir() and entry.name.lower() not in ("public", "default")]
    except OSError:
        return []
    return sorted(found, key=lambda p: (p.name != "steamuser", p.name.lower()))


def emulator_roots(prefix: Path, extra_names: tuple[str, ...] = ()) -> list[tuple[str, Path, str]]:
    """``(emulator, folder, file)`` for every save folder a prefix could hold.

    Whether it exists or not – the caller decides. ``extra_names`` are save
    folders a Goldberg config renamed (``saves_folder_name``), looked for in
    AppData the way ``GSE Saves`` is.
    """
    drive_c = _drive_c(prefix)
    if drive_c is None:
        return []
    users = _users(drive_c)
    out = []
    for name, relative, filename in EMULATORS:
        if relative.startswith("users/*/"):
            rest = relative[len("users/*/"):]
            out.extend((name, user / rest, filename) for user in users)
        else:
            out.append((name, drive_c / relative, filename))
    for extra in extra_names:
        out.extend(("Goldberg / GSE", user / "AppData" / "Roaming" / extra, "achievements.json")
                   for user in users)
    return out


def native_roots(extra_names: tuple[str, ...] = ()) -> list[tuple[str, Path, str]]:
    """Where Goldberg's Linux build saves: ``$XDG_DATA_HOME/GSE Saves`` and kin."""
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    out = [(name, data / folder, filename) for name, folder, filename in NATIVE]
    out.extend(("Goldberg / GSE (Linux)", data / extra, "achievements.json")
               for extra in extra_names)
    return out


def prefix_roots(prefix: Path) -> list[Path]:
    """The emulator save folders that exist inside one prefix."""
    return [folder for _, folder, _ in emulator_roots(prefix) if folder.is_dir()]


def find_in_roots(roots, appid: str = "") -> list[SaveFile]:
    """Every achievement file under some save folders, or just one game's.

    More than one can turn up for the same game — a game played under two
    emulators, or a CODEX release later replaced by a Goldberg one. All of
    them are returned and the caller takes the newest, because that is the
    one the user has been playing.
    """
    found: list[SaveFile] = []
    seen: set[Path] = set()
    for name, root, filename in roots:
        if root in seen or not root.is_dir():
            continue
        seen.add(root)
        try:
            entries = list(root.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir() or not _APPID.match(entry.name):
                continue
            real = uplay_to_steam(entry.name) if name == UPLAY else entry.name
            if not real or (appid and real != str(appid)):
                continue
            path = _file_in(entry, filename)
            if path is not None:
                found.append(SaveFile(path, real, name))
    return found


def _file_in(folder: Path, filename: str) -> Path | None:
    """``folder/filename``, whatever case it was written in."""
    path = folder / filename
    if path.is_file():
        return path
    # Online-Fix in particular has been seen both ways round.
    parent = path.parent
    try:
        for entry in parent.iterdir():
            if entry.name.lower() == path.name.lower() and entry.is_file():
                return entry
    except OSError:
        pass
    return None


def find_in_prefix(prefix: Path, appid: str = "", extra_names: tuple[str, ...] = ()) -> list[SaveFile]:
    """Every achievement file in a prefix, or just one game's."""
    return find_in_roots(emulator_roots(prefix, extra_names), appid)


def find_native(appid: str = "", extra_names: tuple[str, ...] = ()) -> list[SaveFile]:
    """Every achievement file Goldberg's Linux build has written, or one game's."""
    return find_in_roots(native_roots(extra_names), appid)


def find_in_local_save(folder: Path, appid: str) -> list[SaveFile]:
    """A Goldberg set up to save beside the game rather than in AppData.

    Its folder holds one per app id, the same as ``GSE Saves`` does. Some
    builds leave the app id out and write straight into it, so that is
    looked for too.
    """
    folder = Path(folder)
    found = find_in_roots([("Goldberg / GSE (local)", folder, "achievements.json")], appid)
    direct = folder / "achievements.json"
    if not found and direct.is_file():
        found.append(SaveFile(direct, str(appid or ""), "Goldberg / GSE (local)"))
    return found


def newest(files: list[SaveFile]) -> SaveFile | None:
    """The most recently written of several files for the same game."""
    return max(files, key=lambda f: f.mtime, default=None)


# ── reading them ─────────────────────────────────────────────────────────────
def read(path: Path) -> dict[str, Unlocked]:
    """Read an achievement file, whichever of the two formats it is in."""
    suffix = Path(path).suffix.lower()
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    if suffix == ".json":
        return _read_json(text)
    if suffix == ".ini":
        return _read_ini(text)
    return {}


def read_state(save: SaveFile) -> dict[str, Unlocked]:
    """Whatever this save file's emulator writes."""
    if save.format == TENOKE:
        return read_tenoke_state(save.path)
    return read(save.path)


def _read_json(text: str) -> dict[str, Unlocked]:
    """Goldberg's format: one object per achievement, keyed by its name.

    ``earned`` is written as a real boolean by some builds and as ``0``/``1``
    by others, and a half-written file is not valid JSON at all — the game may
    be saving at the moment we look. Both are ordinary, not errors.
    """
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, Unlocked] = {}
    for key, value in data.items():
        if not isinstance(value, dict):
            continue
        out[str(key)] = Unlocked(
            key=str(key),
            earned=_as_bool(value.get("earned")),
            earned_at=_seconds(value.get("earned_time")),
            progress=_as_int(value.get("progress")),
            target=_as_int(value.get("max_progress")))
    return out


#: The names each field goes by. CODEX and RUNE write the first; Online-Fix
#: writes its own; all are read the same way, case-insensitively.
_INI_EARNED = ("achieved", "unlocked", "earned", "state")
_INI_TIME = ("unlocktime", "timestamp", "time", "earned_time")
_INI_PROGRESS = ("curprogress", "progress")
_INI_TARGET = ("maxprogress", "max_progress")


def _read_ini(text: str) -> dict[str, Unlocked]:
    """CODEX, RUNE and Online-Fix write an INI: a section per achievement.

    ``[SteamAchievements]`` is the file's own header rather than an
    achievement, so it is skipped — counted as one, it shows up in the list as
    a locked achievement that never unlocks.
    """
    out: dict[str, Unlocked] = {}
    section = ""
    fields: dict[str, dict[str, str]] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith((";", "#")):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            if section and not _is_header(section):
                fields.setdefault(section, {})
            continue
        if not section or _is_header(section) or "=" not in line:
            continue
        key, _, value = line.partition("=")
        fields.setdefault(section, {})[key.strip().lower()] = value.strip()

    for name, values in fields.items():
        out[name] = Unlocked(
            key=name,
            earned=_as_bool(_first(values, _INI_EARNED, "0")),
            earned_at=_seconds(_first(values, _INI_TIME, "0")),
            progress=_as_int(_first(values, _INI_PROGRESS, "0")),
            target=_as_int(_first(values, _INI_TARGET, "0")))
    return out


def _is_header(section: str) -> bool:
    return section.lower() == "steamachievements"


def _first(values: dict, names: tuple[str, ...], default: str) -> str:
    for name in names:
        if name in values:
            return values[name]
    return default


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().strip('"').lower() in ("1", "true", "yes")


def _as_int(value) -> int:
    try:
        return int(str(value).strip().strip('"') or 0)
    except (TypeError, ValueError):
        return 0


def _seconds(value) -> int:
    """A unix time, whether it was written in seconds or in milliseconds."""
    stamp = _as_int(value)
    # Nothing has happened in seconds past the year 5000; a number that large
    # is milliseconds.
    return stamp // 1000 if stamp > 100_000_000_000 else stamp


# ── what changed ─────────────────────────────────────────────────────────────
@dataclass
class Change:
    """What happened between two readings of the same file."""

    unlocked: list[Unlocked]
    progressed: list[Unlocked]

    @property
    def any(self) -> bool:
        return bool(self.unlocked or self.progressed)


def compare(old: dict[str, Unlocked] | None, new: dict[str, Unlocked]) -> Change:
    """What is newly earned, and what only moved along.

    The first reading is the interesting case. Everything in it is "new" in
    the sense that we had not seen it, but it is not new to the *player* —
    announcing forty achievements the moment the extension is switched on is
    not a feature. So when there is no previous reading at all (``None``, or
    an empty one that was never taken), nothing is reported as unlocked.

    The exception is a game whose file was looked for and was *not there*:
    the emulator writes it at the first unlock, so everything in the first
    version of it was earned just now. The caller says so by passing an empty
    reading it marked as taken – see :class:`Baseline`.
    """
    if old is None or (not old and not isinstance(old, Baseline)):
        return Change([], [])
    unlocked, progressed = [], []
    for key, entry in new.items():
        before = old.get(key)
        if entry.earned and (before is None or not before.earned):
            unlocked.append(entry)
        elif not entry.earned and before is not None and entry.progress > before.progress:
            progressed.append(entry)
    unlocked.sort(key=lambda e: e.earned_at)
    return Change(unlocked, progressed)


class Baseline(dict):
    """A reading that was taken, even if it found nothing.

    An empty dict means "never looked"; an empty Baseline means "looked, and
    the game had not recorded anything yet" – after which everything that
    appears is new.
    """


# ── emulators that live in the game's folder ─────────────────────────────────
def find_in_game_folder(folder: Path, *, state_root: Path | None = None) -> list[SaveFile]:
    """TENOKE, beside the executable or anywhere in the game folder.

    ``tenoke.ini`` names the real Steam app id and describes every
    achievement. It is next to the Steam library, which in a Unity game is
    ``<Name>_Data/Plugins/x86_64``; ``SteamData/user_stats.ini`` is written to
    the folder the game runs from, which is the game's own. Both are looked
    for: beside the config, then in ``state_root``.
    """
    folder = Path(folder)
    if not folder.is_dir():
        return []
    configs = [folder / marker for _, marker, _ in GAME_FOLDER_EMULATORS
               if (folder / marker).is_file()]
    if not configs:
        from .gamefolder import scan
        configs = scan(folder).tenoke
    return [tenoke_save(config, state_root or folder) for config in configs]


def tenoke_save(config: Path, state_root: Path) -> SaveFile:
    """Where a TENOKE game's state is, or will be once it unlocks something."""
    relative = GAME_FOLDER_EMULATORS[0][2]
    candidates = [Path(state_root) / relative, Path(config).parent / relative]
    path = next((p for p in candidates if p.is_file()), candidates[0])
    return SaveFile(path=path, appid=tenoke_appid(config) or "", emulator="TENOKE",
                    schema_path=Path(config))


def tenoke_appid(config: Path) -> str:
    """The Steam app id out of a ``tenoke.ini``.

    Written as ``id = 2533600 # Bloodthief``, so the trailing comment has to
    come off before it is a number.
    """
    for key, value in _plain_ini(config).get("tenoke", {}).items():
        if key == "id":
            digits = value.split("#")[0].strip().strip('"')
            return digits if digits.isdigit() else ""
    return ""


def read_tenoke_state(path: Path) -> dict[str, Unlocked]:
    """TENOKE's ``user_stats.ini``.

    One line per unlocked achievement, in a shape that is neither INI nor
    JSON::

        [ACHIEVEMENTS]
        "beat_level_1" = {unlocked = true, time = 1781022610}

    Only unlocked ones are written, so anything absent is simply locked. The
    keys are lower-cased here while the schema spells them in capitals, so
    callers match case-insensitively.
    """
    out: dict[str, Unlocked] = {}
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith((";", "#")):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            continue
        if section != "achievements" or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().strip('"').strip()
        if not key:
            continue
        unlocked = "unlocked" not in value or "true" in value.lower()
        stamp = re.search(r"time\s*=\s*(\d+)", value)
        out[key] = Unlocked(key=key, earned=unlocked,
                            earned_at=_seconds(stamp.group(1)) if stamp else 0)
    return out


def read_tenoke_schema(config: Path) -> dict[str, dict]:
    """The achievement descriptions TENOKE ships in its own ``tenoke.ini``.

    ``[ACHIEVEMENTS.NAME]`` carries the icons and the hidden flag, and
    ``[ACHIEVEMENTS.NAME.name]`` / ``[ACHIEVEMENTS.NAME.desc]`` carry the
    localised strings. Having these means a TENOKE game needs nothing from
    Steam to show a complete, named list.
    """
    data = _plain_ini(config)
    out: dict[str, dict] = {}
    for section, values in data.items():
        if not section.startswith("achievements."):
            continue
        rest = section[len("achievements."):]
        parts = rest.split(".")
        key = parts[0]
        entry = out.setdefault(key, {"key": key})
        if len(parts) == 1:
            entry["icon"] = values.get("icon", "").strip('"')
            entry["icon_locked"] = values.get("icon_gray", "").strip('"')
            entry["hidden"] = values.get("hidden", "0").strip('"') not in ("0", "", "false")
        elif parts[1] in ("name", "desc"):
            text = (values.get("english") or next(iter(values.values()), "")).strip('"')
            entry["name" if parts[1] == "name" else "description"] = text
    return {k: v for k, v in out.items() if v.get("name") or v.get("icon")}


def _plain_ini(path: Path) -> dict[str, dict[str, str]]:
    """A forgiving INI read that keeps section names as written, lower-cased.

    Not ``configparser``: TENOKE's files use duplicate-looking dotted sections
    and values with braces in them, and configparser is stricter about both
    than there is any need to be here.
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
        out.setdefault(section, {})[key.strip().lower()] = value.split("#")[0].strip()
    return out


# ── changing them ────────────────────────────────────────────────────────────
#
# For earning or taking back an achievement by hand. Each writer changes the
# one line it has to and leaves the rest of the file exactly as the emulator
# wrote it – other achievements, progress counters, fields this does not know
# about – because the emulator reads the whole file back the next time the
# game starts, and anything mangled here is mangled there.

def write(save: SaveFile, key: str, earned: bool, *, when: int | None = None) -> None:
    """Mark one achievement earned or not, in whichever format the save is in.

    Never while the game is running: the emulator holds its own copy and
    writes it back over this at the next unlock. The caller checks that.
    """
    when = int(time.time()) if when is None else int(when)
    fmt = save.format
    if fmt == TENOKE:
        text = _write_tenoke(_read_text(save.path), key, earned, when)
    elif fmt == JSON:
        text = _write_json(_read_text(save.path), key, earned, when)
    else:
        text = _write_ini(_read_text(save.path), key, earned, when)
    _replace(save.path, text)


def _read_text(path: Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _replace(path: Path, text: str) -> None:
    """Write a file so that a reader never sees half of it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".achievements-", dir=str(path.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as out:
            out.write(text)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _write_json(text: str, key: str, earned: bool, when: int) -> str:
    """Goldberg: ``{"KEY": {"earned": true, "earned_time": 1700000000}}``."""
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    entry = data.get(key)
    if not isinstance(entry, dict):
        entry = {}
    entry["earned"] = bool(earned)
    entry["earned_time"] = when if earned else 0
    if not earned and "progress" in entry:
        entry["progress"] = 0
    data[key] = entry
    return json.dumps(data, indent=2) + "\n"


def _write_ini(text: str, key: str, earned: bool, when: int) -> str:
    """CODEX, RUNE and Online-Fix: one section per achievement.

    CODEX and RUNE also keep an index in ``[SteamAchievements]`` – a numbered
    line per section and a ``Count`` – and an achievement missing from it is
    one the emulator does not know it has, so a new one is added there too.
    Which spelling of ``Achieved`` the file already uses is kept.
    """
    lines = text.splitlines()
    sections = _ini_sections(lines)
    found = next((name for name in sections if name.lower() == key.lower()), None)
    stamp = str(when if earned else 0)
    flag = "1" if earned else "0"
    if found is None:
        body = [f"[{key}]", *_ini_fields(lines, sections, earned, stamp)]
        if any(n.lower() == "steamachievements" for n in sections) or not sections:
            lines = _add_to_index(lines, key)
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend(body)
        return "\n".join(lines) + "\n"

    start, end = sections[found]
    seen_flag = seen_time = False
    for index in range(start + 1, end):
        name, sep, value = lines[index].partition("=")
        if not sep:
            continue
        lower = name.strip().lower()
        if lower in _INI_EARNED and not seen_flag:
            # Online-Fix writes true/false; CODEX writes 1/0.
            words = value.strip().lower() in ("true", "false")
            lines[index] = f"{name}={('true' if earned else 'false') if words else flag}"
            seen_flag = True
        elif lower in _INI_TIME and not seen_time:
            lines[index] = f"{name}={stamp}"
            seen_time = True
    extra = []
    if not seen_flag:
        extra.append(f"Achieved={flag}")
    if not seen_time:
        extra.append(f"UnlockTime={stamp}")
    lines[end:end] = extra
    return "\n".join(lines) + "\n"


def _ini_fields(lines: list[str], sections: dict, earned: bool, stamp: str) -> list[str]:
    """The lines of a new achievement's section, in the file's own style.

    An existing achievement is the pattern – same field names in the same
    order, ``true``/``false`` if that is what it says – because the emulators
    that write these do not all spell them alike. With nothing to copy, the
    CODEX layout, which RUNE shares.
    """
    pattern = next((span for name, span in sections.items() if name.lower() != "steamachievements"),
                   None)
    if pattern is None:
        return [f"Achieved={'1' if earned else '0'}", "CurProgress=0", "MaxProgress=0",
                f"UnlockTime={stamp}"]
    out = []
    for raw in lines[pattern[0] + 1:pattern[1]]:
        name, sep, value = raw.partition("=")
        if not sep:
            continue
        lower = name.strip().lower()
        if lower in _INI_EARNED:
            words = value.strip().lower() in ("true", "false")
            value = ("true" if earned else "false") if words else ("1" if earned else "0")
        elif lower in _INI_TIME:
            value = stamp
        else:
            value = "0"
        out.append(f"{name.strip()}={value}")
    if not any(line.split("=")[0].lower() in _INI_EARNED for line in out):
        out[:0] = [f"Achieved={'1' if earned else '0'}", f"UnlockTime={stamp}"]
    return out


def _ini_sections(lines: list[str]) -> dict[str, tuple[int, int]]:
    """``{name: (header line, line after the last)}`` for every section."""
    out: dict[str, tuple[int, int]] = {}
    current, start = None, 0
    for index, raw in enumerate(lines):
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            if current is not None:
                out[current] = (start, _trim(lines, start, index))
            current, start = line[1:-1].strip(), index
    if current is not None:
        out[current] = (start, _trim(lines, start, len(lines)))
    return out


def _trim(lines: list[str], start: int, end: int) -> int:
    """The end of a section, before the blank lines that separate it from the next."""
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    return end


def _add_to_index(lines: list[str], key: str) -> list[str]:
    """Add ``key`` to ``[SteamAchievements]``, creating it if there is none."""
    sections = _ini_sections(lines)
    header = next((n for n in sections if n.lower() == "steamachievements"), None)
    if header is None:
        return ["[SteamAchievements]", f"00000={key}", "Count=1", "", *lines]
    start, end = sections[header]
    entries = [i for i in range(start + 1, end) if lines[i].split("=")[0].strip().isdigit()]
    count_line = next((i for i in range(start + 1, end)
                       if lines[i].split("=")[0].strip().lower() == "count"), None)
    number = len(entries)
    new_line = f"{number:05d}={key}"
    insert_at = (entries[-1] + 1) if entries else start + 1
    lines = lines[:insert_at] + [new_line] + lines[insert_at:]
    if count_line is not None:
        if count_line >= insert_at:
            count_line += 1
        lines[count_line] = f"Count={number + 1}"
    else:
        lines.insert(insert_at + 1, f"Count={number + 1}")
    return lines


def _write_tenoke(text: str, key: str, earned: bool, when: int) -> str:
    """TENOKE: a line per unlocked one; taking one back removes its line.

    Keys are written lower-case, the way TENOKE itself writes them.
    """
    lines = text.splitlines()
    wanted = key.lower()
    out, section, header_at = [], "", None
    for raw in lines:
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            if section == "achievements":
                header_at = len(out)
            out.append(raw)
            continue
        if section == "achievements" and "=" in line:
            name = line.partition("=")[0].strip().strip('"').strip().lower()
            if name == wanted:
                continue
        out.append(raw)
    if earned:
        entry = f'"{wanted}" = {{unlocked = true, time = {when}}}'
        if header_at is None:
            if out and out[-1].strip():
                out.append("")
            out.extend(["[ACHIEVEMENTS]", entry])
        else:
            out.insert(header_at + 1, entry)
    return "\n".join(out) + "\n"
