"""Mindustry's mods: the list the game itself uses, and putting one where the game looks for it."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

import requests

from playrax.api import read_json, write_json
from playrax.api.browser import Catalogue, Entry, Filter, Found, Item, Page, Plan, Query, Release
from playrax.api.run import UA, Progress, StepError, download, fetch, get_json

LIST = "https://raw.githubusercontent.com/Anuken/MindustryMods/master"
FRESH = 3600
#: What the game refuses to load: a mod made for less than this, whatever it is played with.
OLDEST, OLDEST_JAVA = 136, 154
_COLOUR = re.compile(r"\[(?:#[0-9a-fA-F]{3,8}|[a-zA-Z_]+|)\]")
#: What a mod cannot do without, in the file about itself. That file is Hjson, where quotes and commas are optional.
_NEEDS = re.compile(r"^\s*[\"']?dependencies[\"']?\s*:\s*\[(.*?)\]", re.M | re.S)
_RELATIVE = re.compile(r"(!\[[^\]]*\]\(|<img[^>]*?\ssrc=[\"'])(?!https?:|data:|#)\.?/?", re.I)


def data_folder() -> Path:
    told = os.environ.get("MINDUSTRY_DATA_DIR")
    if told:
        return Path(told)
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "Mindustry"


def mods_folder() -> Path:
    return data_folder() / "mods"


def plain(text) -> str:
    """Text without the game's colour codes: ``[accent]New[] thing``."""
    return _COLOUR.sub("", str(text or "")).strip()


def needs(mod: dict) -> int:
    """The build a mod asks for at least."""
    found = re.match(r"\d+", str(mod.get("minGameVersion") or ""))
    return int(found[0]) if found else 0


def runs_on(mod: dict, build: int) -> bool:
    """The game's own rule for whether it would load a mod."""
    wants = needs(mod)
    return (OLDEST_JAVA if mod.get("hasJava") else OLDEST) <= wants and (not build or wants <= build)


def _stem(repo: str) -> str:
    """What the game calls the file of a mod it has downloaded."""
    return repo.replace("/", "")


class ModCatalogue(Catalogue):
    prompt = "Search mods…"
    instant = True

    def __init__(self, game):
        super().__init__()
        self.game = game
        self.build = game.build_number()
        self._cache = game.game_folder.root / "mods.json"
        self._record = game.game_folder.root / "installed-mods.json"

    def _mods(self) -> list[dict]:
        old = not self._cache.is_file() or time.time() - self._cache.stat().st_mtime > FRESH
        if old and fetch(f"{LIST}/mods.json", self._cache, refresh=True) is None and not self._cache.is_file():
            raise StepError("The mod list could not be fetched.")
        return read_json(self._cache, []) or []

    def sorts(self) -> list[tuple[str, str]]:
        return [("stars", "Most stars"), ("lastUpdated", "Recently updated"), ("name", "Name")]

    def filters(self) -> list[Filter]:
        mine = f"Works with build {self.build}" if self.build else "Works with this version"
        return [Filter("fits", [("yes", mine), ("", "Any game version")], "yes"),
                Filter("kind", [("", "All mods"), ("java", "Java mods"), ("script", "Content and scripts")])]

    def _entry(self, mod: dict) -> Entry:
        repo = mod["repo"]
        icon = f"{LIST}/icons/{repo.replace('/', '_')}" if mod.get("hasIcon") else ""
        text = " ".join(plain(mod.get("subtitle") or mod.get("description")).split())
        return Entry(repo, plain(mod.get("name")) or repo, text, plain(mod.get("author")).split("\n")[0], icon,
                     updated=mod.get("lastUpdated") or "",
                     tags=(f"{mod.get('stars', 0)} ★", "Java" if mod.get("hasJava") else "Script",
                           f"build {mod.get('minGameVersion') or '?'}+"),
                     link=f"https://github.com/{repo}", data=mod)

    def search(self, query: Query) -> Found:
        mods = self._mods()
        if query.filters.get("fits"):
            mods = [m for m in mods if runs_on(m, self.build)]
        if kind := query.filters.get("kind"):
            mods = [m for m in mods if bool(m.get("hasJava")) == (kind == "java")]
        for word in query.text.lower().split():
            mods = [m for m in mods if word in f"{m.get('name')} {m.get('author')} {m.get('description')} "
                                               f"{m['repo']}".lower()]
        if query.sort == "name":
            mods = sorted(mods, key=lambda m: plain(m.get("name")).lower())
        else:
            mods = sorted(mods, key=lambda m: m.get(query.sort or "stars") or 0, reverse=True)
        if query.text:                                   # what is called that, before what mentions it
            mods.sort(key=lambda m: query.text.lower() not in plain(m.get("name")).lower())
        return Found([self._entry(m) for m in mods[query.offset:query.offset + query.limit]], len(mods))

    def open(self, entry: Entry, query: Query) -> Page:
        mod = entry.data
        base = f"https://raw.githubusercontent.com/{entry.id}/HEAD/"
        readme = None
        folder = self.game.game_folder.root / "readmes"
        for name in ("README.md", "readme.md", "Readme.md"):
            readme = fetch(base + name, folder / f"{_stem(entry.id)}.md")
            if readme is not None:
                break
        text = readme.read_text(errors="replace") if readme is not None else plain(mod.get("description"))
        page = Page(_RELATIVE.sub(lambda m: m[1] + base, text), True)
        page.releases = [Release(plain(mod.get("version")), plain(mod.get("version")) or "newest",
                                 f"build {mod.get('minGameVersion') or '?'}+", mod.get("lastUpdated") or "",
                                 runs_on(mod, self.build))]
        if not page.releases[0].fits:
            page.warning = (f"This is made for build {mod.get('minGameVersion') or '?'}, and Mindustry "
                            f"{self.build or ''} will not load it.")
        return page

    def question(self, entry: Entry, release: Release) -> str:
        return "" if release.fits else "Mindustry will not load this mod. Install it anyway?"

    # ── what is there ──
    def _files(self) -> dict[str, Path]:
        folder = mods_folder()
        if not folder.is_dir():
            return {}
        return {p.stem.lower(): p for p in folder.iterdir() if p.suffix in (".zip", ".jar") and p.is_file()}

    def installed(self) -> dict[str, str]:
        there, known = self._files(), read_json(self._record, {}) or {}
        return {m["repo"]: str(known.get(m["repo"]) or "") for m in self._mods() if _stem(m["repo"]).lower() in there}

    def shelf(self) -> list[Entry]:
        there, known = self._files(), read_json(self._record, {}) or {}
        by_file = {_stem(m["repo"]).lower(): m for m in (self._mods() if there else [])}
        out = []
        for stem, path in there.items():
            mod = by_file.get(stem)
            out.append(Entry(mod["repo"], plain(mod.get("name")), str(known.get(mod["repo"]) or ""), data=mod)
                       if mod else Entry(f"file:{path.name}", path.stem, path.suffix[1:]))
        return out

    def plan(self, chosen: list[tuple[Entry, Release | None]], progress: Progress) -> Plan:
        plan = Plan()
        by_name = {str(m.get("internalName")).lower(): m for m in self._mods()}
        here = self.installed()
        planned: dict[str, Item] = {}
        waiting = [(entry, "") for entry, _release in chosen]
        while waiting:
            entry, asking = waiting.pop(0)
            if entry.id in planned:
                if asking and planned[entry.id].needed_by and asking not in planned[entry.id].needed_by:
                    planned[entry.id].needed_by.append(asking)
                continue
            progress.text(f"Looking at {entry.title}")
            version = plain(entry.data.get("version"))
            old = here.get(entry.id, "")
            planned[entry.id] = Item(entry, Release(version, version or "newest"), [asking] if asking else [],
                                     old if old != version else "")
            plan.items.append(planned[entry.id])
            if not runs_on(entry.data, self.build):
                plan.problems.append(f"{entry.title} is made for build {entry.data.get('minGameVersion') or '?'}, and "
                                     "will not load.")
            for name in self._needs(entry.id):
                mod = by_name.get(name.lower())
                if mod is None:
                    plan.problems.append(f"{entry.title} needs {name}, which is not in the list of mods.")
                elif mod["repo"] in here:
                    plan.already.append(plain(mod.get("name")))
                else:
                    waiting.append((self._entry(mod), entry.id))
        return plan

    @staticmethod
    def _needs(repo: str) -> list[str]:
        """The names of the mods one asks for. Nothing but its own file says so."""
        for name in ("mod.hjson", "mod.json", "assets/mod.hjson", "assets/mod.json"):
            try:
                answer = requests.get(f"https://raw.githubusercontent.com/{repo}/HEAD/{name}", timeout=15, headers=UA)
            except requests.RequestException:
                return []
            if answer.ok:
                found = _NEEDS.search(answer.text)
                return [w.strip(" \t\r\"'") for w in re.split(r"[,\n]", found[1]) if w.strip(" \t\r\"'")] if found else []
        return []

    def install(self, entry: Entry, release: Release | None, progress: Progress) -> list[str]:
        folder, mod = mods_folder(), entry.data
        folder.mkdir(parents=True, exist_ok=True)
        if mod.get("hasJava"):
            files = [a for a in get_json(f"https://api.github.com/repos/{entry.id}/releases/latest").get("assets") or []
                     if str(a.get("name")).endswith(".jar")]
            if not files:
                raise StepError("its newest release has no .jar to install")
            # A "dexed" one runs on phones as well as here, and is the one the game itself takes.
            best = next((a for a in files if a["name"].startswith("dexed")), files[0])
            url, suffix = best["browser_download_url"], ".jar"
        else:
            url, suffix = f"https://github.com/{entry.id}/archive/HEAD.zip", ".zip"
        fresh = download(url, folder / f".{_stem(entry.id)}.new", progress, f"Downloading {entry.title}")
        self._drop(entry.id)
        fresh.rename(folder / f"{_stem(entry.id)}{suffix}")
        write_json(self._record, {**(read_json(self._record, {}) or {}), entry.id: plain(mod.get("version"))})
        return []

    def _drop(self, repo: str) -> None:
        path = self._files().get(_stem(repo).lower())
        if path is not None:
            path.unlink()

    def remove(self, entry: Entry) -> None:
        if entry.id.startswith("file:"):
            (mods_folder() / Path(entry.id[5:]).name).unlink(missing_ok=True)
        else:
            self._drop(entry.id)
