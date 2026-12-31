"""RecompLauncher's catalogue, as Playrax reads it. All of it is theirs; nothing is picked or left out.

The list is the file their site serves and their code keeps. Where the engine
has been here it is their copy that is read, and before that a copy of
Playrax's own, so that the store is there the first time it is opened.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

SITE = "https://recompstore.com"
LIST = f"{SITE}/pc-catalog.json"
CHART = f"{SITE}/trending.json"               # this week's most played
#: How old Playrax's own copy may be before it is got again.
AGE = 6 * 3600
#: Between a recomp and one of the games it carries, as their code writes it.
PART = "--"


@dataclass(frozen=True)
class Entry:
    id: str
    name: str                      # what the project calls itself
    game: str = ""                 # the game it is a recompilation of
    author: str = ""
    publisher: str = ""
    blurb: str = ""
    about: str = ""
    genres: tuple = ()
    modes: tuple = ()
    year: int = 0
    rating: int = 0
    cover: str = ""
    hero: str = ""
    logo: str = ""
    icon: str = ""
    grid: str = ""
    shots: tuple = ()
    downloads: int = 0
    stars: int = 0
    added: str = ""
    updated: str = ""
    origin: str = ""               # the console it is from
    console: str = ""              # … as it is written
    systems: tuple = ()
    soon: bool = False
    status: str = ""               # complete, ended or paused, as their site says
    archived: bool = False
    ai: bool = False
    needs: str = ""
    size: str = ""
    version: str = ""
    features: tuple = ()
    tags: tuple = ()
    repo: str = ""
    license: str = ""
    parts: tuple = ()              # ((id, name), …) for a recomp that carries several games
    words: str = field(default="", compare=False)   # what a search looks through

    def runs(self, proton: bool = True) -> str:
        """``linux``, ``proton``, or ``""`` when there is no build this computer can use."""
        if "linux" in self.systems:
            return "linux"
        return "proton" if proton and "windows" in self.systems else ""


def _texts(value) -> tuple:
    return tuple(str(v) for v in value or () if isinstance(v, str) and v)


def _web(value) -> str:
    value = str(value or "")
    return value if value.startswith("https://") else ""


def entry(raw: dict, consoles: dict) -> Entry:
    about = raw.get("about") or {}
    released = str(about.get("released") or raw.get("released") or "")
    files, assets = raw.get("files") or {}, raw.get("assets") or {}
    systems = tuple(dict.fromkeys([*_texts(raw.get("systems")), *(k for k in ("linux", "windows", "macos") if k in assets or k in files)]))
    parts = tuple((str(g.get("id")), str(g.get("name") or g.get("id"))) for g in raw.get("games") or () if isinstance(g, dict) and g.get("id"))
    shots = tuple(u for u in (_web(m.get("url") if isinstance(m, dict) else m) for m in raw.get("media") or ()) if u)
    origin = str(raw.get("origin") or "")
    name, game = str(raw.get("name") or raw.get("id")), str(raw.get("game") or about.get("name") or "")
    author = str(raw.get("author") or "")
    return Entry(
        id=str(raw["id"]), name=name, game=game, author=author, publisher=str(about.get("publisher") or ""),
        blurb=str(raw.get("blurb") or ""), about=str(raw.get("description") or about.get("summary") or ""),
        genres=_texts(about.get("genres")), modes=_texts(about.get("modes")), year=int(released[:4]) if released[:4].isdigit() else 0,
        rating=int(about.get("rating") or 0), cover=_web(raw.get("cover") or raw.get("project_cover")), hero=_web(raw.get("hero") or raw.get("project_hero")),
        logo=_web(raw.get("logo") or raw.get("project_logo")), icon=_web(raw.get("icon") or raw.get("project_icon")),          # a developer's face is not the game's icon
        grid=_web(raw.get("grid") or raw.get("project_grid")), shots=shots,
        downloads=int(raw.get("downloads") or 0), stars=int(raw.get("stars") or 0), added=str(raw.get("added") or ""),
        updated=str(raw.get("released_at") or ""), origin=origin, console=consoles.get(origin, origin.upper()), systems=systems,
        soon=bool(raw.get("soon")), status=str(raw.get("status") or ""), archived=bool(raw.get("archived") or raw.get("project_gone")),
        ai=bool(raw.get("ai")), needs=str(raw.get("needs") or ""), size=str(raw.get("size") or ""), version=str(raw.get("version") or ""),
        features=_texts(raw.get("features")), tags=_texts(raw.get("tags")), repo=str(raw.get("repo") or ""), license=str(raw.get("license") or ""),
        parts=parts, words=" ".join((name, game, author, consoles.get(origin, ""), *(n for _i, n in parts))).casefold(),
    )


def read(said: dict) -> tuple[dict, dict]:
    """``({id: Entry}, {console id: its name})`` from their list."""
    consoles = {str(o.get("id")): str(o.get("name") or o.get("id")) for o in said.get("origins") or () if isinstance(o, dict)}
    apps = said.get("apps") or (said.get("data") or {}).get("apps") or []
    out = {}
    for raw in apps:
        if isinstance(raw, dict) and raw.get("id"):
            try:
                out[str(raw["id"])] = entry(raw, consoles)
            except (TypeError, ValueError, AttributeError) as exc:
                log.debug("catalogue: %s could not be read: %s", raw.get("id"), exc)
    return out, consoles


class Catalogue:
    """The list, read again only when a file of it has changed. Safe to ask from any thread."""

    def __init__(self, theirs: Path, ours: Path, download):
        self.theirs = Path(theirs) / "cache" / "pc-catalog.json"
        self.ours = Path(ours) / "pc-catalog.json"
        self.download = download
        self.consoles: dict[str, str] = {}
        self._entries: dict[str, Entry] = {}
        self._stamp: tuple = ()
        self._reading = threading.Lock()

    def _newest(self) -> Path | None:
        there = []
        for path in (self.theirs, self.ours):
            try:
                there.append((path.stat().st_mtime_ns, path))
            except OSError:
                pass
        return max(there)[1] if there else None

    def loaded(self) -> dict[str, Entry]:
        """What has been read so far, without touching a file: for the interface's thread."""
        return self._entries

    def entries(self) -> dict[str, Entry]:
        """``{id: Entry}`` of the copy on disk. Reads megabytes when it has changed."""
        with self._reading:
            path = self._newest()
            if path is None:
                return self._entries
            try:
                stamp = (str(path), path.stat().st_mtime_ns)
                if stamp != self._stamp:
                    entries, consoles = read(json.loads(path.read_text(encoding="utf-8")))
                    if entries:
                        self._entries, self.consoles, self._stamp = entries, consoles, stamp
            except (OSError, ValueError) as exc:
                log.info("catalogue: %s could not be read: %s", path, exc)
            return self._entries

    def stale(self) -> bool:
        path = self._newest()
        try:
            return path is None or time.time() - path.stat().st_mtime > AGE
        except OSError:
            return True

    def fetch(self) -> None:
        """Get Playrax's own copy. Not for the interface's thread."""
        self.ours.parent.mkdir(parents=True, exist_ok=True)
        fresh = self.ours.with_name("pc-catalog.json.new")
        self.download(LIST, fresh, None)
        read_back, _ = read(json.loads(fresh.read_text(encoding="utf-8")))
        if not read_back:
            raise ValueError("their list came without any games")
        os.replace(fresh, self.ours)
        try:
            chart = self.ours.with_name("trending.json")
            self.download(CHART, chart, None)
        except Exception as exc:                            # noqa: BLE001 – the store does without it
            log.info("catalogue: no chart: %s", exc)

    def trending(self) -> list[str]:
        """The ids on this week's chart, the first first. Reads a file."""
        there = []
        for path in (self.theirs.with_name("trending.json"), self.ours.with_name("trending.json")):
            try:
                there.append((path.stat().st_mtime_ns, path))
            except OSError:
                pass
        if not there:
            return []
        try:
            said = json.loads(max(there)[1].read_text(encoding="utf-8"))
            return [str(e["id"]) for e in sorted(said.get("entries") or [], key=lambda e: e.get("rank") or 999) if e.get("id")]
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            return []

    def get(self, game_id: str) -> Entry | None:
        return self._entries.get(game_id.split(PART, 1)[0])


# ── choosing from it ─────────────────────────────────────────────────────────
SORTS = ("popular", "new", "updated", "stars", "az")


def ordered(entries, sort: str = "popular") -> list[Entry]:
    key = {"popular": lambda e: (-e.downloads, e.name.casefold()), "stars": lambda e: (-e.stars, e.name.casefold()),
           "new": lambda e: e.added, "updated": lambda e: e.updated, "az": lambda e: (e.game or e.name).casefold()}.get(sort) or (lambda e: -e.downloads)
    out = sorted(entries, key=key, reverse=sort in ("new", "updated"))
    return sorted(out, key=lambda e: e.soon) if sort != "az" else out      # what cannot be had yet comes last


def shown(entries, *, proton: bool = True, hide_ai: bool = False, hidden: frozenset = frozenset()) -> list[Entry]:
    """What can be had on this computer: the same things their own window would offer here."""
    return [e for e in entries if (e.runs(proton) or e.soon) and not (hide_ai and e.ai) and e.id not in hidden]


def search(entries, words: str) -> list[Entry]:
    wanted = words.casefold().split()
    return [e for e in entries if all(word in e.words for word in wanted)]
