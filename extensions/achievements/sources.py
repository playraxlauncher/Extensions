"""Where a Steam emulator writes down what you have unlocked, and how to read it.

A game that is not running through Steam still keeps score. The Steam emulator
standing in for the real API writes a file every time an achievement unlocks,
and that file is the whole story — there is no service to ask and no account
to log into. Finding and reading it is all an achievement watcher does.

They fall into two families, and missing the second is why this found nothing
for a game that plainly had achievements.

**In the prefix.** Five emulators, two formats, all under ``drive_c``:

======================  ==================================================
Goldberg / GSE          ``users/steamuser/AppData/Roaming/GSE Saves``
Goldberg (older)        ``users/steamuser/AppData/Roaming/Goldberg SteamEmu Saves``
Goldberg Uplay R2       ``users/steamuser/AppData/Roaming/Goldberg UplayEmu Saves``
CODEX                   ``users/Public/Documents/Steam/CODEX``
RUNE                    ``users/Public/Documents/Steam/RUNE``
======================  ==================================================

Inside each is a folder per Steam app id, and inside that an
``achievements.json`` (Goldberg) or ``achievements.ini`` (CODEX, RUNE). The
app id is how a save folder is matched to a game, which is also why a game
with no app id cannot be watched — there would be nothing to match.

Watching is by modification time rather than by a file-system notifier: the
file is rewritten wholesale on every unlock, the game writes it at most a few
times a minute, and a poll has no inotify limits to run into on a prefix that
contains tens of thousands of files.

**In the game folder.** TENOKE keeps everything beside the executable instead:
``tenoke.ini`` holds the real Steam app id *and the whole achievement schema*,
and ``SteamData/user_stats.ini`` holds what has been unlocked. Nothing of it is
in the prefix, so looking only there finds a game with no achievements at all.

The prefix layouts and their two formats are as
`Sentinel <https://github.com/RemakeCode/sentinel>`_ documents them; TENOKE's
is read off a real installation.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

#: Each emulator: a name, where it saves, and which file to read.
EMULATORS: tuple[tuple[str, str, str], ...] = (
    ("Goldberg / GSE", "users/steamuser/AppData/Roaming/GSE Saves", "achievements.json"),
    ("Goldberg (older)", "users/steamuser/AppData/Roaming/Goldberg SteamEmu Saves",
     "achievements.json"),
    ("Goldberg Uplay R2", "users/steamuser/AppData/Roaming/Goldberg UplayEmu Saves",
     "achievements.json"),
    ("CODEX", "users/Public/Documents/Steam/CODEX", "achievements.ini"),
    ("RUNE", "users/Public/Documents/Steam/RUNE", "achievements.ini"),
)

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
    """One game's achievement state, wherever it turned out to be."""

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


# ── finding the files ────────────────────────────────────────────────────────
def prefix_roots(prefix: Path) -> list[Path]:
    """The emulator save folders that exist inside one prefix."""
    drive_c = Path(prefix) / "drive_c"
    if not drive_c.is_dir():
        # A ``compatdata`` folder was handed over rather than the prefix inside it.
        alternative = Path(prefix) / "pfx" / "drive_c"
        if not alternative.is_dir():
            return []
        drive_c = alternative
    return [drive_c / relative for _, relative, _ in EMULATORS
            if (drive_c / relative).is_dir()]


def find_in_prefix(prefix: Path, appid: str = "") -> list[SaveFile]:
    """Every achievement file in a prefix, or just one game's.

    More than one can turn up for the same game — a game played under two
    emulators, or a CODEX release later replaced by a Goldberg one. All of
    them are returned and the caller takes the newest, because that is the
    one the user has been playing.
    """
    drive_c = _drive_c(prefix)
    if drive_c is None:
        return []
    found: list[SaveFile] = []
    for name, relative, filename in EMULATORS:
        root = drive_c / relative
        if not root.is_dir():
            continue
        try:
            entries = list(root.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir() or not _APPID.match(entry.name):
                continue
            if appid and entry.name != str(appid):
                continue
            path = entry / filename
            if path.is_file():
                found.append(SaveFile(path, entry.name, name))
    return found


def _drive_c(prefix: Path) -> Path | None:
    for candidate in (Path(prefix) / "drive_c", Path(prefix) / "pfx" / "drive_c"):
        if candidate.is_dir():
            return candidate
    return None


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
            earned_at=_as_int(value.get("earned_time")),
            progress=_as_int(value.get("progress")),
            target=_as_int(value.get("max_progress")))
    return out


def _read_ini(text: str) -> dict[str, Unlocked]:
    """CODEX and RUNE write an INI: a section per achievement.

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
            if section and section.lower() != "steamachievements":
                fields.setdefault(section, {})
            continue
        if not section or section.lower() == "steamachievements" or "=" not in line:
            continue
        key, _, value = line.partition("=")
        fields.setdefault(section, {})[key.strip().lower()] = value.strip()

    for name, values in fields.items():
        out[name] = Unlocked(
            key=name,
            earned=values.get("achieved", "0").strip() in ("1", "true", "True"),
            earned_at=_as_int(values.get("unlocktime")),
            progress=_as_int(values.get("curprogress")),
            target=_as_int(values.get("maxprogress")))
    return out


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes")


def _as_int(value) -> int:
    try:
        return int(str(value).strip() or 0)
    except (TypeError, ValueError):
        return 0


# ── what changed ─────────────────────────────────────────────────────────────
@dataclass
class Change:
    """What happened between two readings of the same file."""

    unlocked: list[Unlocked]
    progressed: list[Unlocked]

    @property
    def any(self) -> bool:
        return bool(self.unlocked or self.progressed)


def compare(old: dict[str, Unlocked], new: dict[str, Unlocked]) -> Change:
    """What is newly earned, and what only moved along.

    The first reading is the interesting case. Everything in it is "new" in
    the sense that we had not seen it, but it is not new to the *player* —
    announcing forty achievements the moment the extension is switched on is
    not a feature. So when there is no previous reading at all, nothing is
    reported as unlocked; the state is simply recorded.
    """
    if not old:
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


# ── emulators that live in the game's folder ─────────────────────────────────
def find_in_game_folder(folder: Path) -> list[SaveFile]:
    """Emulators that keep their files beside the executable.

    TENOKE is the one in the wild: ``tenoke.ini`` names the real Steam app id
    and describes every achievement, and ``SteamData/user_stats.ini`` records
    what has been unlocked. Both are in the game folder; nothing is written to
    the prefix, which is why looking only there finds nothing.
    """
    folder = Path(folder)
    if not folder.is_dir():
        return []
    out: list[SaveFile] = []
    for name, marker, state in GAME_FOLDER_EMULATORS:
        config = folder / marker
        if not config.is_file():
            continue
        out.append(SaveFile(path=folder / state, appid=tenoke_appid(config) or "",
                            emulator=name, schema_path=config))
    return out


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
                            earned_at=int(stamp.group(1)) if stamp else 0)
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
