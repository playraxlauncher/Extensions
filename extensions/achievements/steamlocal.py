"""Steam's own achievements, read off the disk rather than asked for.

Steam already knows every achievement of every game you own and which of them
you have, and it writes both down. Two files per game in
``<steam>/appcache/stats``:

``UserGameStatsSchema_<appid>.bin``
    What the achievements are — internal name, display name, description,
    whether it is hidden, and both icons. Downloaded by Steam for any game it
    has shown you.

``UserGameStats_<accountid>_<appid>.bin``
    Which of them you have. Not a list: a set of 32-bit masks, one per stat
    group, with each achievement occupying one bit at the position the schema
    gives it.

So the whole thing is readable with Steam closed, with no account, no API key
and no network — which is what makes showing a Steam game's achievements
instant rather than a request that may fail. It is the same fast path
`SamRewritten <https://github.com/PaulCombal/SamRewritten>`_ takes, and the
format is as its ``local_stats.rs`` documents it.

Unlocking is a different matter and lives in ``unlock.py``: Steam holds these
files open and rewrites them when it exits, so writing one underneath it
achieves nothing.
"""

from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path

from . import schema
from .binvdf import load_quietly

#: Steam's account id (the 32-bit one) is the middle number in the file name.
_USER_FILE = re.compile(r"^UserGameStats_(\d+)_(\d+)\.bin$")
_SCHEMA_FILE = re.compile(r"^UserGameStatsSchema_(\d+)\.bin$")

#: Where an achievement's picture comes from. Steam caches these next to the
#: stats, but not reliably, so the CDN is the dependable answer.
#: Where an achievement's picture is. Kept in one place – see
#: :data:`achievements.schema.ICON_HOSTS` for why there is more than one.
ICON_URL = schema.ICON_URL


@dataclass
class LocalAchievement:
    """One achievement, as Steam's own files describe it."""

    key: str
    name: str = ""
    description: str = ""
    icon: str = ""
    icon_locked: str = ""
    hidden: bool = False
    unlocked: bool = False
    #: When, as a unix time. 0 when Steam's file does not say.
    unlocked_at: int = 0
    #: Which of the game's sets it is in; 0 is the game's own.
    group: int = 0

    def icon_url(self, appid: str, *, locked: bool = False) -> str:
        name = (self.icon_locked or self.icon) if locked else self.icon
        return ICON_URL.format(appid=appid, icon=name) if name else ""


def stats_dir(steam_root: Path | None) -> Path | None:
    """``<steam>/appcache/stats``, if it is there."""
    if steam_root is None:
        return None
    folder = Path(steam_root) / "appcache" / "stats"
    return folder if folder.is_dir() else None


def account_ids(folder: Path) -> list[str]:
    """Every Steam account that has stats cached here, commonest first.

    Normally one. A shared machine has several, and the right one is the one
    with the most games — guessing is better than asking, and asking would be
    a settings page nobody wants.
    """
    counts: dict[str, int] = {}
    try:
        for entry in folder.iterdir():
            found = _USER_FILE.match(entry.name)
            if found:
                counts[found.group(1)] = counts.get(found.group(1), 0) + 1
    except OSError:
        return []
    return sorted(counts, key=lambda a: -counts[a])


def known_appids(folder: Path, account: str) -> set[str]:
    """Games this account has both a schema and stats for."""
    schemas, users = set(), set()
    try:
        for entry in folder.iterdir():
            found = _SCHEMA_FILE.match(entry.name)
            if found:
                schemas.add(found.group(1))
                continue
            found = _USER_FILE.match(entry.name)
            if found and found.group(1) == account:
                users.add(found.group(2))
    except OSError:
        return set()
    return schemas & users


# ── the schema ───────────────────────────────────────────────────────────────
def _language(block: dict, language: str) -> str:
    """One of Steam's localised strings, in the language asked for.

    The shape is ``{"english": "...", "token": "..."}``. ``token`` is the
    untranslated key and is never what to show.
    """
    if not isinstance(block, dict):
        return str(block or "")
    for key in (language, "english"):
        value = block.get(key)
        if isinstance(value, str) and value.strip():
            return value
    for key, value in block.items():
        if key != "token" and isinstance(value, str) and value.strip():
            return value
    return ""


#: Schemas read lately, by the file and what it looked like. Every name in one
#: is there in thirty languages, and a game with five hundred of them takes a
#: noticeable moment to read.
_READ: "OrderedDict[tuple, tuple[dict, dict]]" = OrderedDict()
_READ_MAX = 24


def schema_path(folder: Path, appid: str) -> Path:
    return Path(folder) / f"UserGameStatsSchema_{appid}.bin"


def stats_path(folder: Path, appid: str, account: str) -> Path:
    return Path(folder) / f"UserGameStats_{account}_{appid}.bin"


def read_schema(folder: Path, appid: str, *, language: str = "english") -> dict[str, dict]:
    """``{group: {position: achievement}}`` from a game's schema file.

    The grouping is kept because it is what the unlock masks are indexed by —
    an achievement's position only means anything inside its own group. It has
    nothing to do with the sets a DLC's achievements are put in, which are in
    :func:`read_groups`.
    """
    return {group: {position: replace(item) for position, item in entries.items()}
            for group, entries in _read(folder, appid, language)[0].items()}


def read_groups(folder: Path, appid: str, *, language: str = "english") -> dict[int, schema.Group]:
    """The sets the game's achievements are divided into, when Steam's file has them."""
    return dict(_read(folder, appid, language)[1])


def _read(folder: Path, appid: str, language: str) -> tuple[dict, dict]:
    path = schema_path(folder, appid)
    try:
        stat = path.stat()
    except OSError:
        return {}, {}
    seen = (str(path), stat.st_mtime_ns, stat.st_size, language)
    known = _READ.get(seen)
    if known is None:
        data = load_quietly(path) or {}
        root = data.get(str(appid))
        if not isinstance(root, dict):
            root = next((v for v in data.values() if isinstance(v, dict)), {})
        known = _entries(root, language), _sets(root, language)
        _READ[seen] = known
        while len(_READ) > _READ_MAX:
            _READ.popitem(last=False)
    return known


def _number(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _sets(root: dict, language: str) -> dict[int, schema.Group]:
    out: dict[int, schema.Group] = {}
    raw = root.get("groups")
    for number, item in (raw if isinstance(raw, dict) else {}).items():
        if not isinstance(item, dict) or not _number(number):
            continue
        name = _language(item.get("name") or {}, language)
        if name:
            out[_number(number)] = schema.Group(
                id=_number(number), name=name, dlc=str(_number(item.get("dlcappid")) or ""),
                order=_number(item.get("order")), archived=bool(_number(item.get("archived"))))
    return out


def _entries(root: dict, language: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for group, section in (root.get("stats") or {}).items():
        if not isinstance(section, dict):
            continue
        if str(section.get("type", "")).upper() != "ACHIEVEMENTS":
            continue
        bits = section.get("bits")
        if not isinstance(bits, dict):
            continue
        entries: dict[str, LocalAchievement] = {}
        for position, item in bits.items():
            if not isinstance(item, dict):
                continue
            key = str(item.get("name") or "").strip()
            if not key:
                continue
            display = item.get("display") or {}
            entries[str(position)] = LocalAchievement(
                key=key,
                name=_language(display.get("name"), language) or key,
                description=_language(display.get("desc"), language),
                icon=str(display.get("icon") or ""),
                icon_locked=str(display.get("icon_gray") or ""),
                hidden=str(display.get("hidden") or "0") not in ("0", "", "false"),
                group=_number(item.get("groupid")))
        if entries:
            out[str(group)] = entries
    return out


def _sections(folder: Path, appid: str, account: str) -> dict[str, dict]:
    """The stat groups in an account's own file, leaving out the plain numbers beside them."""
    data = load_quietly(stats_path(folder, appid, account))
    if not data:
        return {}
    cache = data.get("cache")
    if not isinstance(cache, dict):
        cache = next((v for v in data.values() if isinstance(v, dict) and "cache" not in data), {})
    return {str(group): section for group, section in (cache or {}).items() if isinstance(section, dict)}


def read_unlocks(folder: Path, appid: str, account: str) -> dict[str, int]:
    """``{group: mask}`` — which bits this account has set, per stat group."""
    return {group: _number(section.get("data", 0))
            for group, section in _sections(folder, appid, account).items()}


def read_times(folder: Path, appid: str, account: str) -> dict[str, dict[str, int]]:
    """``{group: {position: unix time}}`` — when each was unlocked."""
    out: dict[str, dict[str, int]] = {}
    for group, section in _sections(folder, appid, account).items():
        times = section.get("AchievementTimes")
        if isinstance(times, dict):
            out[group] = {str(position): _number(when) for position, when in times.items()}
    return out


def read(folder: Path, appid: str, account: str, *,
         language: str = "english") -> list[LocalAchievement]:
    """Every achievement for a game, with whether this account has it.

    Empty when Steam has not cached the game — which is normal for one you
    have never opened the store page of.
    """
    schema = read_schema(folder, appid, language=language)
    if not schema:
        return []
    masks = read_unlocks(folder, appid, account)
    times = read_times(folder, appid, account)
    out: list[LocalAchievement] = []
    for group, entries in schema.items():
        mask = masks.get(group, 0)
        for position, achievement in entries.items():
            try:
                bit = int(position)
            except ValueError:
                continue
            achievement.unlocked = bool(bit < 32 and (mask >> bit) & 1)
            if achievement.unlocked:
                achievement.unlocked_at = times.get(group, {}).get(position, 0)
            out.append(achievement)
    return out
