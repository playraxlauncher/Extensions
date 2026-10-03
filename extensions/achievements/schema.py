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
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from html import unescape
from pathlib import Path

SCHEMA_URL = "https://api.steampowered.com/IPlayerService/GetGameAchievements/v1/"

#: Where an achievement's picture lives, best address first.
#:
#: Steam moved these. ``community_assets`` is where they are now and has
#: everything, old games included; the ``steamcommunity/public`` path is the
#: one every schema still names and every other tool still uses, and it works
#: for games that existed before the move and 404s for the ones that did not.
#: That is why no picture appeared for a game released this year while an old
#: one was fine — so both are tried, the one that has everything first.
ICON_HOSTS = (
    "https://shared.fastly.steamstatic.com/community_assets/images/apps/{appid}/{icon}",
    "https://cdn.cloudflare.steamstatic.com/steamcommunity/public/images/apps/{appid}/{icon}",
)
#: The first of them, for anything that wants one address rather than a list.
ICON_URL = ICON_HOSTS[0]
COMMUNITY_URL = "https://steamcommunity.com/stats/{appid}/achievements"
HEADERS = {"User-Agent": "Playrax-Achievements (+https://github.com/playraxlauncher/Playrax)"}
#: The community pages answer a plain script with a sign-in page, so this one
#: asks the way a browser does. The content is public either way.
BROWSER_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                                 "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"}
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
        return icon_address(appid, name)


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


def icon_addresses(appid: str, name: str) -> list[str]:
    """Everywhere one achievement's picture might be, best first.

    The three places a schema comes from say it three different ways, and all
    three arrive here:

    * a bare file name – ``2b002…ce4.jpg`` – which is what Steam's own API,
      Steam's cached files and the emulators all write. That one is looked for
      on each of :data:`ICON_HOSTS` in turn.
    * a whole address, which is what the community page gives, and what some
      emulator schemas carry. Taken as it is.
    * a path to a file on this machine, which a few emulators ship beside the
      game rather than naming Steam's copy.
    """
    name = (name or "").strip()
    if not name:
        return []
    if name.startswith(("http://", "https://")):
        return [name]
    if name.startswith("/") and Path(name).is_file():
        return [name]
    leaf = name.lstrip("/")
    return [host.format(appid=appid, icon=leaf) for host in ICON_HOSTS]


def icon_address(appid: str, name: str) -> str:
    """The best address for one achievement's picture, or ``""``."""
    found = icon_addresses(appid, name)
    return found[0] if found else ""


class SchemaError(Exception):
    """Steam would not say what this game's achievements are."""


def fetch(appid: str, *, language: str = "english") -> Schema:
    """What ``appid``'s achievements are, from Steam, by whichever route works.

    The API is asked first: it is a documented endpoint, it answers in JSON,
    and it carries the rarity percentages. When it has nothing — which happens
    for a game whose achievements exist but are not published through it — the
    community stats page is read instead, which is the same list rendered as
    HTML and has the pictures in it. Sentinel does the same two in the same
    order, and it is the reason a game can have pictures at all when the API
    shrugs.
    """
    try:
        return fetch_from_api(appid, language=language)
    except SchemaError as api_failed:
        try:
            return fetch_from_community(appid, language=language)
        except SchemaError:
            raise api_failed from None


def fetch_from_api(appid: str, *, language: str = "english") -> Schema:
    """Ask Steam's own endpoint what ``appid``'s achievements are."""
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


#: One ``<div class="achieveRow">`` from the community stats page: the picture,
#: then the name, then the description. Read with a regular expression rather
#: than a parser because this extension may not add a dependency to read one
#: page, and the shape of a row is simple and has not moved in years.
_ROW = re.compile(
    r'achieveImgHolder.*?<img[^>]+src="(?P<icon>[^"]+)".*?'
    r'<h3[^>]*>(?P<name>.*?)</h3>\s*<h5[^>]*>(?P<desc>.*?)</h5>',
    re.DOTALL)


def fetch_from_community(appid: str, *, language: str = "english") -> Schema:
    """Read the game's public achievement list off steamcommunity.com.

    No key and no account, same as the API. The keys are not in this page —
    only the display names are — so what it is really for is the pictures and
    the descriptions of a game the API will not describe.
    """
    url = COMMUNITY_URL.format(appid=appid) + "?" + urllib.parse.urlencode({"l": language})
    request = urllib.request.Request(url, headers=BROWSER_HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            page = response.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as exc:
        raise SchemaError(f"could not reach the community page: {exc}") from exc
    entries: dict[str, Definition] = {}
    for match in _ROW.finditer(page):
        name = _plain(match.group("name"))
        if not name:
            continue
        entries[name] = Definition(key=name, name=name,
                                   description=_plain(match.group("desc")),
                                   icon=match.group("icon").strip(),
                                   hidden=not _plain(match.group("desc")))
    if not entries:
        raise SchemaError("the community page listed no achievements for this game")
    return Schema(appid=str(appid), entries=entries)


def _plain(html: str) -> str:
    """The text of a snippet of HTML, with the entities put back."""
    return unescape(re.sub(r"<[^>]+>", "", html or "")).strip()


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


def icon_cache_path(folder: Path, appid: str, name: str) -> Path:
    """Where this app's copy of ``name`` is kept.

    Named after the address rather than whatever the schema called it: the
    community page gives whole URLs and Steam's API gives bare file names for
    the same picture, and a slash in a file name is not a file name.
    """
    leaf = urllib.parse.unquote(name.rstrip("/").rsplit("/", 1)[-1]) or "icon"
    leaf = "".join(c if (c.isalnum() or c in "._-") else "_" for c in leaf)[:80]
    if "." not in leaf:
        leaf += ".jpg"
    return Path(folder) / "icons" / str(appid) / leaf


def cached_icon(folder: Path, appid: str, name: str, *, fetch=None) -> Path | None:
    """An achievement's picture on disk, fetching it the first time.

    Icons are small and there is one per achievement, so they are kept
    forever once fetched: the alternative is a list that flickers in from the
    network every time it is opened.

    ``fetch`` is :func:`playrax.api.run.fetch`. Without one, this only ever
    answers from what is already on disk.
    """
    addresses = icon_addresses(appid, name)
    if not addresses:
        return None
    if not addresses[0].startswith(("http://", "https://")):
        # Already a file on this machine – the emulator shipped it.
        local = Path(addresses[0])
        return local if local.is_file() else None
    path = icon_cache_path(folder, appid, addresses[0])
    if path.is_file() and path.stat().st_size > 0:
        return path
    if fetch is None:
        return None
    for address in addresses:
        got = fetch(address, path, headers=HEADERS)
        if got is not None:
            return got
    return None
