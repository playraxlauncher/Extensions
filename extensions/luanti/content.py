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

from playrax.api.browser import Catalogue, Entry, Filter, Found, Item, Page, Plan, Query, Release
from playrax.api.run import UA, Progress, StepError, download, unpack
from playrax.api import tr

SITE = "https://content.luanti.org"
FRESH = 1800
#: Where each kind goes, and the file in it that says what it is.
KINDS = {"game": ("games", "game.conf"), "mod": ("mods", "mod.conf"), "txp": ("textures", "texture_pack.conf")}
WHAT = {"game": tr("luanti_game"), "mod": tr("luanti_mod"), "txp": tr("luanti_texture")}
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
        raise StepError(tr("luanti_silent", exc=exc)) from exc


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


def _entry(package: dict) -> Entry:
    return Entry(_id(package), package["title"], package.get("short_description") or "", package["author"],
                 package.get("thumbnail") or "", tags=(WHAT[package["type"]],),
                 link=f"{SITE}/packages/{_id(package)}/", data=package)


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
    prompt = tr("luanti_search")
    instant = True

    def sorts(self) -> list[tuple[str, str]]:
        return [("score", tr("luanti_popular")), ("downloads", tr("luanti_downloaded")), ("last_release", tr("luanti_updated")),
                ("created_at", tr("luanti_newest")), ("title", tr("luanti_name"))]

    def filters(self) -> list[Filter]:
        return [Filter("kind", [("game", tr("luanti_games")), ("mod", tr("luanti_mods")), ("txp", tr("luanti_textures"))], "game")]

    def search(self, query: Query) -> Found:
        found = packages(query.filters.get("kind") or "game", query.sort or "score")
        text = query.text.lower()
        for word in text.split():
            found = [p for p in found
                     if word in f"{p['title']} {p['name']} {p['author']} {p.get('short_description')}".lower()]
        if text:
            found = sorted(found, key=lambda p: (p["title"].lower() != text, text not in p["title"].lower()))
        return Found([_entry(p) for p in found[query.offset:query.offset + query.limit]], len(found))

    def open(self, entry: Entry, query: Query) -> Page:
        with ThreadPoolExecutor(2) as pool:
            about, releases = pool.map(ask, (f"packages/{entry.id}/", f"packages/{entry.id}/releases/"))
        links = [(text, about[key]) for key, text in (("website", tr("luanti_website")), ("repo", tr("luanti_source")),
                                                      ("issue_tracker", tr("luanti_issues")), ("video_url", tr("luanti_video")))
                 if about.get(key)]
        if about.get("forums"):
            links.append((tr("luanti_forum"), f"https://forum.luanti.org/viewtopic.php?t={about['forums']}"))
        page = Page(about.get("long_description") or about.get("short_description") or "", True, links=links,
                    pictures=list(about.get("screenshots") or []))
        for r in releases[:60]:
            page.releases.append(Release(str(r["id"]), r.get("title") or r.get("name") or str(r["id"]), needs(r),
                                         r.get("release_date") or "", changes=r.get("release_notes") or "", data=r))
        if entry.data["type"] == "mod" and not any(t["kind"] == "game" for t in there().values()):
            page.warning = tr("luanti_need_game")
        return page

    # ── what is there ──
    def installed(self) -> dict[str, str]:
        return {key: found["release"] for key, found in there().items()}

    def shelf(self) -> list[Entry]:
        return [Entry(key, found["title"], WHAT[found["kind"]], data=found) for key, found in there().items()]

    # ── installing what is in the queue ──
    def plan(self, chosen: list[tuple[Entry, Release | None]], progress: Progress) -> Plan:
        """What was picked, the mods those cannot do without, and theirs – unless a game brings them already."""
        plan = Plan()
        here = there()
        have = provided()
        planned: dict[str, Item] = {}

        def newest(package_id: str) -> Release | None:
            found = next(iter(ask(f"packages/{package_id}/releases/")), None)
            return Release(str(found["id"]), found.get("title") or str(found["id"]), needs(found),
                           data=found) if found else None

        def put_down(entry: Entry, release: Release | None, asking: str = "") -> bool:
            progress.text(tr("luanti_looking", title=entry.title))
            release = release or newest(entry.id)
            if release is None:
                return False
            old = here.get(entry.id, {}).get("release", "")
            planned[entry.id] = Item(entry, release, [asking] if asking else [],
                                     f"#{old}" if old and old != release.id else "", data=entry.data)
            plan.items.append(planned[entry.id])
            return True

        for entry, release in chosen:
            if not put_down(entry, release):
                plan.problems.append(tr("luanti_no_release", title=entry.title))
        if not any(item.entry.data["type"] == "mod" for item in plan.items):
            return plan
        mods = {_id(p): p for p in packages("mod", "score")}
        coming = {item.entry.data["name"]: key for key, item in planned.items() if item.entry.data["type"] == "mod"}
        hard: dict[str, list] = {}
        missing: dict[str, list[str]] = {}
        waiting = [key for key, item in planned.items() if item.entry.data["type"] == "mod"]
        while waiting:
            key = waiting.pop(0)
            if key not in hard:
                hard.update(ask(f"packages/{key}/dependencies/", only_hard=1))
            for need in hard.get(key) or []:
                name = need["name"]
                if need.get("is_optional") or name in have:
                    continue
                if name in coming:
                    item = planned[coming[name]]
                    if item.needed_by and key not in item.needed_by:
                        item.needed_by.append(key)
                    continue
                # Most of what is named is whole games that have the mod in them. The mod itself is wanted.
                offered = [mods[p] for p in need.get("packages") or [] if p in mods]
                best = next((p for p in offered if p["name"] == name), None) or next(iter(offered), None)
                if best is None or not put_down(_entry(best), None, key):
                    missing.setdefault(name, []).append(planned[key].entry.title)
                    continue
                coming[name] = _id(best)
                waiting.append(_id(best))
        plan.problems += [f"{', '.join(who)} needs {name}, which comes with some games and not with others."
                          for name, who in missing.items()]
        return plan

    def install(self, entry: Entry, release: Release | None, progress: Progress) -> list[str]:
        put(entry.data, release.data, progress)
        return []

    def remove(self, entry: Entry) -> None:
        found = there().get(entry.id)
        if found is not None:
            shutil.rmtree(found["path"])


def needs(release: dict) -> str:
    """The versions of the engine a release is for, in a few words."""
    low = (release.get("min_minetest_version") or {}).get("name")
    high = (release.get("max_minetest_version") or {}).get("name")
    return f"Luanti {low} – {high}" if low and high else f"Luanti {low}+" if low else tr("luanti_up_to", high=high) if high else ""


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
