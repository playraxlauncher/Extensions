"""Where a Steam emulator writes down what you have unlocked, and how to read it.

A game that is not running through Steam still keeps score. The Steam emulator
standing in for the real API writes a file every time an achievement unlocks,
and that file is the whole story — there is no service to ask and no account
to log into. Finding and reading it is all an achievement watcher does.

Five of them, writing to two formats, all inside a Wine or Proton prefix under
``drive_c``:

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

The layout and the two formats are as
`Sentinel <https://github.com/RemakeCode/sentinel>`_ documents them.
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
    """One game's achievement file, found inside one prefix."""

    path: Path
    appid: str
    emulator: str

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
