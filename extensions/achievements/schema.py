"""What each achievement *is* — its name, its picture, how rare it is.

An emulator's save file holds keys like ``ACH_WIN_100_GAMES`` and nothing
else. That is enough to count, and not enough to show anybody. The readable
half comes from Steam, which will say what a game's achievements are without
being asked who is asking:

    https://api.steampowered.com/IPlayerService/GetGameAchievements/v1/
        ?appid=<id>&language=english

No key, no account. It answers with every achievement's display name,
description, both icons, whether it is hidden, the target for a progress
achievement, and the percentage of players who have it — which is what makes
"only 2.1% of players have this" possible for a game that is not running
through Steam at all.

The two halves are joined on the achievement's internal name, which is the
same string the emulator uses, because both ultimately come from the same
place: the game.

Everything here is cached on disk. A schema changes when a game is updated,
which is rarely, and a game with five hundred achievements should not be
fetched twice.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

SCHEMA_URL = "https://api.steampowered.com/IPlayerService/GetGameAchievements/v1/"
ICON_URL = "https://cdn.cloudflare.steamstatic.com/steamcommunity/public/images/apps/{appid}/{icon}"
HEADERS = {"User-Agent": "Playrax-Achievements (+https://github.com/playraxlauncher/Playrax)"}
TIMEOUT = 20.0

#: How long a cached schema is trusted. A game adding achievements in an
#: update is the only thing that changes it, so this is generous.
MAX_AGE = 14 * 24 * 60 * 60


@dataclass
class Definition:
    """One achievement, as the game describes it."""

    key: str
    name: str = ""
    description: str = ""
    icon: str = ""                  # the unlocked picture, a bare filename
    icon_locked: str = ""
    hidden: bool = False
    #: What fraction of players have it, 0–100. ``None`` when Steam did not say.
    percent: float | None = None
    target: int = 0

    @property
    def label(self) -> str:
        return self.name or self.key

    @property
    def rarity(self) -> str:
        """A word for how rare it is, for somebody who does not want a number.

        The thresholds are the ones players already use when they talk about
        this, so the words mean what people expect them to mean.
        """
        if self.percent is None:
            return ""
        if self.percent < 1:
            return "ultra rare"
        if self.percent < 5:
            return "very rare"
        if self.percent < 20:
            return "rare"
        if self.percent < 50:
            return "uncommon"
        return "common"

    def icon_url(self, appid: str, *, locked: bool = False) -> str:
        name = (self.icon_locked or self.icon) if locked else self.icon
        if not name:
            return ""
        return ICON_URL.format(appid=appid, icon=name)


@dataclass
class Schema:
    """Every achievement a game has."""

    appid: str
    entries: dict[str, Definition] = field(default_factory=dict)

    def get(self, key: str) -> Definition:
        """The definition for ``key``, or a bare one standing in for it.

        An achievement in the save file that Steam does not list still has to
        be shown — a game patched with extra achievements, or an emulator
        writing a key that no longer exists. Showing the raw key is worse than
        a name, and far better than dropping it.
        """
        return self.entries.get(key) or Definition(key=key)

    def __len__(self) -> int:
        return len(self.entries)


class SchemaError(Exception):
    """Steam would not say what this game's achievements are."""


def fetch(appid: str, *, language: str = "english") -> Schema:
    """Ask Steam what ``appid``'s achievements are."""
    query = urllib.parse.urlencode({"appid": str(appid), "language": language})
    request = urllib.request.Request(f"{SCHEMA_URL}?{query}", headers=HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError) as exc:
        raise SchemaError(f"could not reach Steam: {exc}") from exc
    except ValueError as exc:
        raise SchemaError(f"Steam sent something that is not JSON: {exc}") from exc
    return parse(appid, payload)


def parse(appid: str, payload: dict) -> Schema:
    """Turn Steam's answer into a :class:`Schema`."""
    raw = ((payload or {}).get("response") or {}).get("achievements")
    if not isinstance(raw, list):
        raise SchemaError("Steam listed no achievements for this game")
    entries: dict[str, Definition] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        key = str(item.get("internal_name") or "").strip()
        if not key:
            continue
        entries[key] = Definition(
            key=key,
            name=str(item.get("localized_name") or "").strip(),
            description=str(item.get("localized_desc") or "").strip(),
            icon=str(item.get("icon") or "").strip(),
            icon_locked=str(item.get("icon_gray") or "").strip(),
            hidden=bool(item.get("hidden")),
            percent=_as_float(item.get("player_percent_unlocked")),
            target=_as_int(item.get("max_progress_int")))
    if not entries:
        raise SchemaError("Steam listed no achievements for this game")
    return Schema(appid=str(appid), entries=entries)


def _as_float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


# ── keeping it ───────────────────────────────────────────────────────────────
def load_cached(folder: Path, appid: str, *, max_age: float = MAX_AGE) -> Schema | None:
    """A schema from disk, if it is there and not too old."""
    path = Path(folder) / f"schema-{appid}.json"
    try:
        stat = path.stat()
    except OSError:
        return None
    import time
    if time.time() - stat.st_mtime > max_age:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    entries = {}
    for key, value in (data.get("entries") or {}).items():
        if isinstance(value, dict):
            entries[key] = Definition(key=key, **{
                k: v for k, v in value.items()
                if k in ("name", "description", "icon", "icon_locked", "hidden",
                         "percent", "target")})
    return Schema(appid=str(appid), entries=entries) if entries else None


def save_cached(folder: Path, schema: Schema) -> None:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    payload = {"appid": schema.appid, "entries": {
        key: {"name": d.name, "description": d.description, "icon": d.icon,
              "icon_locked": d.icon_locked, "hidden": d.hidden, "percent": d.percent,
              "target": d.target}
        for key, d in schema.entries.items()}}
    (folder / f"schema-{schema.appid}.json").write_text(
        json.dumps(payload, indent=1), encoding="utf-8")


def cached_icon(folder: Path, appid: str, name: str, *, download=None) -> Path | None:
    """An achievement's picture on disk, fetching it the first time.

    Icons are small and there is one per achievement, so they are kept
    forever once fetched: the alternative is a list that flickers in from the
    network every time it is opened.
    """
    if not name:
        return None
    path = Path(folder) / "icons" / str(appid) / name
    if path.is_file() and path.stat().st_size > 0:
        return path
    if download is None:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    url = ICON_URL.format(appid=appid, icon=name)
    try:
        download(url, path, lambda *_a, **_k: None)
    except Exception:
        return None
    return path if path.is_file() and path.stat().st_size > 0 else None
