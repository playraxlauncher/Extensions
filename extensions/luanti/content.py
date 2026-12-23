"""ContentDB – Luanti's games, mods and texture packs – and where the engine keeps them.

What is installed from here is written down the way Luanti's own content menu
does it, so the game knows it too and can update or remove it.
"""

from __future__ import annotations

import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from playrax.api.browser import Catalogue, Entry, Filter, Found, Page, Query, Release
from playrax.api.run import UA, Progress, StepError, download, unpack

SITE = "https://content.luanti.org"
FRESH = 1800
#: Where each kind goes, and the file in it that says what it is.
KINDS = {"game": ("games", "game.conf"), "mod": ("mods", "mod.conf"), "txp": ("textures", "texture_pack.conf")}
WHAT = {"game": "Game", "mod": "Mod", "txp": "Texture pack"}
_LINE = re.compile(r"^\s*([\w.]+)\s*=\s*(.*?)\s*$")

_session = requests.Session()
_session.headers.update(UA)
_lists: dict[tuple, tuple[float, list]] = {}
_lock = threading.Lock()


def user_folder() -> Path:
    """What Luanti calls its user folder. The Flatpak keeps one of its own."""
    app = Path.home() / ".var" / "app" / "org.luanti.luanti"
    return next((app / name for name in (".luanti", ".minetest") if (app / name).is_dir()), app / ".minetest")


def ask(path: str, **params):
    try:
        answer = _session.get(f"{SITE}/api/{path}", params=params or None, timeout=30)
        answer.raise_for_status()
        return answer.json()
    except (requests.RequestException, ValueError) as exc:
        raise StepError(f"ContentDB did not answer: {exc}") from exc


def packages(kind: str, sort: str) -> list[dict]:
    """Every package of a kind, in the site's own order. It sends them all at once, so they are kept."""
    with _lock:
        when, found = _lists.get((kind, sort), (0.0, []))
        if not found or time.time() - when > FRESH:
            # What the engine itself leaves out on a desktop: unfinished, and not for everybody.
            found = ask("packages/", type=kind, sort=sort, hide="desktop_default")
            _lists[kind, sort] = (time.time(), found)
        return found


def read_conf(path: Path) -> dict[str, str]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    return {m[1]: m[2] for m in map(_LINE.match, lines) if m}


def _id(package: dict) -> str:
    return f"{package['author']}/{package['name']}"


def there() -> dict[str, dict]:
    """``{author/name: {path, kind, release, title}}``. What did not come from ContentDB has no author: ``/name``."""
    out = {}
    for kind, (folder, conf) in KINDS.items():
        base = user_folder() / folder
        for path in sorted(base.iterdir()) if base.is_dir() else ():
            if path.is_dir() and not path.name.startswith("."):
                said = read_conf(path / conf) or (read_conf(path / "modpack.conf") if kind == "mod" else {})
                out[f"{said.get('author', '')}/{path.name}"] = {
                    "path": path, "kind": kind, "release": said.get("release", ""),
                    "title": said.get("title") or said.get("name") or path.name}
    return out


def provided() -> set[str]:
    """The names of every mod a game or modpack that is installed brings along, and of the mods themselves."""
    names = set()
    for conf in user_folder().glob("*/**/mod.conf"):
        names.add(read_conf(conf).get("name") or conf.parent.name)
    names.update(p.parent.name for p in user_folder().glob("*/**/init.lua"))
    return names


class ContentCatalogue(Catalogue):
    prompt = "Search ContentDB…"
    instant = True

    def sorts(self) -> list[tuple[str, str]]:
        return [("score", "Most popular"), ("downloads", "Most downloaded"), ("last_release", "Recently updated"),
                ("created_at", "Newest"), ("title", "Name")]

    def filters(self) -> list[Filter]:
        return [Filter("kind", [("game", "Games"), ("mod", "Mods"), ("txp", "Texture packs")], "game")]

    def search(self, query: Query) -> Found:
        found = packages(query.filters.get("kind") or "game", query.sort or "score")
        text = query.text.lower()
        for word in text.split():
            found = [p for p in found
                     if word in f"{p['title']} {p['name']} {p['author']} {p.get('short_description')}".lower()]
        if text:
            found = sorted(found, key=lambda p: (p["title"].lower() != text, text not in p["title"].lower()))
        return Found([Entry(_id(p), p["title"], p.get("short_description") or "", p["author"], p.get("thumbnail") or "",
                            tags=(WHAT[p["type"]],), link=f"{SITE}/packages/{_id(p)}/", data=p)
                      for p in found[query.offset:query.offset + query.limit]], len(found))

    def open(self, entry: Entry, query: Query) -> Page:
        with ThreadPoolExecutor(2) as pool:
            about, releases = pool.map(ask, (f"packages/{entry.id}/", f"packages/{entry.id}/releases/"))
        links = [(text, about[key]) for key, text in (("website", "Website"), ("repo", "Source"),
                                                      ("issue_tracker", "Issues"), ("video_url", "Video"))
                 if about.get(key)]
        if about.get("forums"):
            links.append(("Forum", f"https://forum.luanti.org/viewtopic.php?t={about['forums']}"))
        page = Page(about.get("long_description") or about.get("short_description") or "", True, links=links,
                    pictures=list(about.get("screenshots") or []))
        for r in releases[:60]:
            page.releases.append(Release(str(r["id"]), r.get("title") or r.get("name") or str(r["id"]), needs(r),
                                         r.get("release_date") or "", changes=r.get("release_notes") or "", data=r))
        if entry.data["type"] == "mod" and not any(t["kind"] == "game" for t in there().values()):
            page.warning = "A mod needs a game to go with. Install one first: switch the list from Mods to Games."
        return page

    # ── what is there ──
    def installed(self) -> dict[str, str]:
        return {key: found["release"] for key, found in there().items()}

    def shelf(self) -> list[Entry]:
        return [Entry(key, found["title"], WHAT[found["kind"]], data=found) for key, found in there().items()]

    def install(self, entry: Entry, release: Release | None, progress: Progress) -> list[str]:
        if release is not None:
            chosen = release.data
        else:
            chosen = next(iter(ask(f"packages/{entry.id}/releases/")), None)
            if chosen is None:
                raise StepError("it has no release")
        put(entry.data, chosen, progress)
        return self._fetch_needed(entry, progress) if entry.data["type"] == "mod" else []

    def _fetch_needed(self, entry: Entry, progress: Progress) -> list[str]:
        """The mods this one cannot do without, and theirs – unless a game brings them already."""
        needed = ask(f"packages/{entry.id}/dependencies/", only_hard=1)
        have, came, missing = provided(), [], []
        waiting, seen = [entry.id], set()
        while waiting:
            package = waiting.pop(0)
            for need in needed.get(package) or []:
                name = need["name"]
                if need.get("is_optional") or name in have or name in seen:
                    continue
                seen.add(name)
                # Most of what is named is whole games that have the mod in them. The mod itself is wanted.
                mods = {_id(p): p for p in packages("mod", "score")}
                best = next((mods[p] for p in need.get("packages") or [] if p in mods and mods[p]["name"] == name),
                            None) or next((mods[p] for p in need.get("packages") or [] if p in mods), None)
                releases = ask(f"packages/{_id(best)}/releases/") if best else []
                if not releases:
                    missing.append(name)
                    continue
                put(best, releases[0], progress)
                came.append(best["title"])
                if _id(best) not in needed:
                    needed.update(ask(f"packages/{_id(best)}/dependencies/", only_hard=1))
                waiting.append(_id(best))
        notes = [f"It needs {', '.join(came)}, so that came along."] if came else []
        if missing:
            notes.append(f"It also needs {', '.join(missing)}, which comes with some games and not with others.")
        return notes

    def remove(self, entry: Entry) -> None:
        found = there().get(entry.id)
        if found is not None:
            shutil.rmtree(found["path"])


def needs(release: dict) -> str:
    """The versions of the engine a release is for, in a few words."""
    low = (release.get("min_minetest_version") or {}).get("name")
    high = (release.get("max_minetest_version") or {}).get("name")
    return f"Luanti {low} – {high}" if low and high else f"Luanti {low}+" if low else f"up to {high}" if high else ""


def put(package: dict, release: dict, progress: Progress) -> None:
    """Unpack a release where the engine looks, in place of the one that was there."""
    folder, conf = KINDS[package["type"]]
    base = user_folder() / folder
    base.mkdir(parents=True, exist_ok=True)
    name = Path(package["name"]).name
    archive = base / f".{name}.zip"
    fresh = base / f".{name}.new"
    shutil.rmtree(fresh, ignore_errors=True)
    url = release["url"] if release["url"].startswith("http") else SITE + release["url"]
    try:
        download(url, archive, progress, f"Downloading {package['title']}", checksum=release.get("sha256") or "")
        unpack(archive, fresh, progress)
        inside = [p for p in fresh.iterdir()]
        root = inside[0] if len(inside) == 1 and inside[0].is_dir() else fresh     # some are zipped with their folder
        if package["type"] == "mod" and (root / "modpack.conf").is_file():
            conf = "modpack.conf"
        about = read_conf(root / conf)
        mark = {"name": about.get("name") or name, "title": about.get("title") or package["title"],
                "author": package["author"], "release": str(release["id"])}
        kept = [line for line in (root / conf).read_text(encoding="utf-8", errors="replace").splitlines()
                if (m := _LINE.match(line)) is None or m[1] not in mark] if (root / conf).is_file() else []
        (root / conf).write_text("\n".join([*kept, *(f"{k} = {v}" for k, v in mark.items())]) + "\n", encoding="utf-8")
        shutil.rmtree(base / name, ignore_errors=True)
        root.rename(base / name)
    finally:
        archive.unlink(missing_ok=True)
        shutil.rmtree(fresh, ignore_errors=True)
