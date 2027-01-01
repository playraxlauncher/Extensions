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
fetched twice. A cached copy is always used straight away, however old –
what changes over time is how many players have each achievement, and a
figure from last week is far better than an empty column while the page
waits. An old copy is refreshed behind it (see :data:`MAX_AGE`), and a game
Steam said nothing about is not asked again for a while (:data:`MISS_AGE`).
"""

from __future__ import annotations

import json
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from html import unescape
from pathlib import Path
from playrax.api import tr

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

#: How long a cached schema is taken as current. Past this it is still used,
#: and fetched again behind the page – the rarity figures drift, slowly.
MAX_AGE = 3 * 24 * 60 * 60
#: How long a game Steam had nothing about is left alone before asking again.
MISS_AGE = 7 * 24 * 60 * 60
#: How long after not being able to ask at all. The network comes back.
RETRY_AGE = 30 * 60
#: How old a list may be when somebody opens it before Steam is asked whether
#: there is anything new on it. The page shows what it has meanwhile.
OPEN_AGE = 60 * 60
#: What a cached list has to hold. One written before Steam divided the
#: achievements by DLC is used, and asked for again straight away.
FORMAT = 2

#: SteamHunters keeps Steam's own list with the internal names *and* how many
#: players have each, which is what the community page lacks. Sentinel's
#: default source, and the second one tried here.
STEAMHUNTERS_URL = "https://steamhunters.com/api/apps/{appid}/achievements"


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
    #: Which of the game's sets it is in – see :class:`Group`. 0 is the game itself.
    group: int = 0
    #: One that cannot be earned any more, by the developer's own word.
    archived: bool = False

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
            return tr("ach_r_ultra")
        if self.percent < 5:
            return tr("ach_r_very")
        if self.percent < 20:
            return tr("ach_r_rare")
        if self.percent < 50:
            return tr("ach_r_uncommon")
        return tr("ach_r_common")

    def icon_url(self, appid: str, *, locked: bool = False) -> str:
        name = (self.icon_locked or self.icon) if locked else self.icon
        return icon_address(appid, name)


@dataclass
class Group:
    """One set of a game's achievements: the game's own, or what a DLC added.

    Steam has let developers divide them up since the autumn of 2026. A game
    whose developer has not has one set, number 0, with no name.
    """

    id: int
    name: str = ""
    dlc: str = ""                   # the DLC's own app id, if it is one
    order: int = 0
    archived: bool = False


@dataclass
class Schema:
    """Every achievement a game has."""

    appid: str
    entries: dict[str, Definition] = field(default_factory=dict)
    groups: dict[int, Group] = field(default_factory=dict)
    #: When it was fetched, as a unix time. 0 for one that was never fetched.
    fetched_at: float = 0.0

    @property
    def stale(self) -> bool:
        """Whether it is old enough to be fetched again behind the page."""
        return self.older_than(MAX_AGE)

    def older_than(self, seconds: float) -> bool:
        import time
        return time.time() - self.fetched_at > seconds

    def same_as(self, other: "Schema | None") -> bool:
        """Whether this says what ``other`` did, whenever either was fetched."""
        return other is not None and self.entries == other.entries and self.groups == other.groups

    def sets(self) -> list[tuple[Group, list[str]]]:
        """``(set, keys)`` in the order Steam puts them: the game's own first.

        The sets nothing can be earned in any more come last. Only the ones
        with something in them, so a game nobody has divided up has one.
        """
        members: dict[int, list[str]] = {}
        for key, definition in self.entries.items():
            members.setdefault(definition.group if definition.group in self.groups else 0, []).append(key)
        found = [(self.groups.get(number) or Group(id=number), keys) for number, keys in members.items()]
        found.sort(key=lambda pair: (pair[0].id != 0, pair[0].archived, pair[0].order, pair[0].id))
        return found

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


class NoAchievements(SchemaError):
    """Steam answered, and there are none. Not the same as not being able to ask."""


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
            return fetch_from_steamhunters(appid, language=language)
        except SchemaError:
            pass
        try:
            return fetch_from_community(appid, language=language)
        except SchemaError:
            raise api_failed from None


def fetch_from_steamhunters(appid: str, *, language: str = "english") -> Schema:
    """Steam's list as SteamHunters keeps it, with the pictures from the community page.

    SteamHunters has the internal names – which is what the emulator's file
    is keyed by – and the rarity, but no pictures and no hidden flag. The
    community page has those, keyed by the display name, so the two are
    joined on that, case-insensitively, the way Sentinel joins them.
    """
    request = urllib.request.Request(STEAMHUNTERS_URL.format(appid=appid),
                                      headers=BROWSER_HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            items = json.loads(response.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError) as exc:
        raise SchemaError(f"could not reach SteamHunters: {exc}") from exc
    except ValueError as exc:
        raise SchemaError(f"SteamHunters sent something that is not JSON: {exc}") from exc
    if not isinstance(items, list):
        raise SchemaError("SteamHunters listed no achievements for this game")
    entries: dict[str, Definition] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        key = str(item.get("apiName") or "").strip()
        if not key:
            continue
        entries[key] = Definition(
            key=key, name=str(item.get("name") or "").strip(),
            description=str(item.get("description") or "").strip(),
            percent=_percent(item.get("steamPercentage")))
    if not entries:
        raise SchemaError("SteamHunters listed no achievements for this game")
    found = Schema(appid=str(appid), entries=entries)
    try:
        pictures = fetch_from_community(appid, language=language)
    except SchemaError:
        return found
    by_name = {d.label.lower(): d for d in pictures.entries.values()}
    for definition in found.entries.values():
        other = by_name.get(definition.label.lower())
        if other is not None:
            definition.icon = other.icon
            definition.hidden = other.hidden
    return found


def _percent(value) -> float | None:
    """A share of players, 0–100, from a number or a string. Anything else is unknown."""
    import math
    try:
        number = float(str(value).strip().strip('"'))
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number) or not 0 <= number <= 100:
        return None
    return number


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
    response = (payload or {}).get("response")
    if not isinstance(response, dict):
        raise SchemaError("Steam's answer was not one")
    raw = response.get("achievements")
    if not isinstance(raw, list):
        raise NoAchievements("Steam listed no achievements for this game")
    groups = _groups(response.get("groups"))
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
            percent=_percent(item.get("player_percent_unlocked")),
            target=_as_int(item.get("max_progress_int")),
            group=_as_int(item.get("groupid")), archived=bool(item.get("archived")))
    if not entries:
        raise NoAchievements("Steam listed no achievements for this game")
    return Schema(appid=str(appid), entries=entries, groups=groups)


def _groups(raw) -> dict[int, Group]:
    """The sets in Steam's answer that have a name and that players may see.

    One still being worked on is left out, and what is in it counts as the
    game's own – as Steam's page has it.
    """
    out: dict[int, Group] = {}
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or item.get("developeronly") or not item.get("ispublic", True):
            continue
        number, name = _as_int(item.get("groupid")), str(item.get("localized_name") or "").strip()
        if number and name:
            out[number] = Group(id=number, name=name, dlc=str(_as_int(item.get("dlcappid")) or ""),
                                order=_as_int(item.get("order")), archived=bool(item.get("archived")))
    return out


def _as_int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


# ── keeping it ───────────────────────────────────────────────────────────────
def load_cached(folder: Path, appid: str, *, max_age: float | None = None) -> Schema | None:
    """A schema from disk, if it is there – however old, unless ``max_age`` says.

    Its :attr:`Schema.stale` says whether it ought to be fetched again.
    """
    path = Path(folder) / f"schema-{appid}.json"
    try:
        stat = path.stat()
    except OSError:
        return None
    import time
    if max_age is not None and time.time() - stat.st_mtime > max_age:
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
                         "percent", "target", "group", "archived")})
    groups = {}
    for value in data.get("groups") or []:
        if isinstance(value, dict) and _as_int(value.get("id")):
            group = Group(**{k: v for k, v in value.items() if k in ("id", "name", "dlc", "order", "archived")})
            groups[group.id] = group
    fetched = data.get("fetched_at")
    fetched = float(fetched) if isinstance(fetched, (int, float)) else stat.st_mtime
    if data.get("format") != FORMAT:
        fetched = 0.0
    return Schema(appid=str(appid), entries=entries, groups=groups, fetched_at=fetched) if entries else None


def save_cached(folder: Path, schema: Schema) -> None:
    import time
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    schema.fetched_at = schema.fetched_at or time.time()
    (folder / f"schema-{schema.appid}.miss").unlink(missing_ok=True)
    payload = {"format": FORMAT, "appid": schema.appid, "fetched_at": schema.fetched_at,
               "groups": [asdict(group) for group in schema.groups.values()], "entries": {
        key: {"name": d.name, "description": d.description, "icon": d.icon,
              "icon_locked": d.icon_locked, "hidden": d.hidden, "percent": d.percent,
              "target": d.target, "group": d.group, "archived": d.archived}
        for key, d in schema.entries.items()}}
    path = folder / f"schema-{schema.appid}.json"
    # Beside it and then over it: a page may be reading the one that is there.
    part = path.with_suffix(f".{os.getpid()}-{threading.get_ident()}.part")
    part.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    part.replace(path)


def remember_miss(folder: Path, appid: str, *, certain: bool = True) -> None:
    """Note that Steam had nothing about this game, so it is not asked every time.

    ``certain`` when it said so itself, rather than when it could not be asked.
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"schema-{appid}.miss").write_text("none" if certain else "unreachable", encoding="utf-8")


def recently_missed(folder: Path, appid: str, *, max_age: float | None = None) -> bool:
    """Whether Steam was asked about this game lately and had nothing."""
    import time
    path = Path(folder) / f"schema-{appid}.miss"
    try:
        if max_age is None:
            max_age = MISS_AGE if path.read_text(encoding="utf-8", errors="replace") == "none" else RETRY_AGE
        return time.time() - path.stat().st_mtime < max_age
    except OSError:
        return False


def known_to_have_none(folder: Path, appid: str) -> bool:
    """Whether Steam's own answer, the last time it gave one, was that there are none."""
    try:
        return (Path(folder) / f"schema-{appid}.miss").read_text(encoding="utf-8", errors="replace") == "none"
    except OSError:
        return False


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
