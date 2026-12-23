"""The mod database as something to browse, for one instance.

The database has no pages: ask it for mods and it sends every one it has, four
and a half megabytes of them, in two seconds or so. Asking again with each
letter typed is what made this slow. So the list is fetched once and kept, and
everything – searching, sorting, narrowing down – is done with it here.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

from playrax.api.browser import Catalogue, Entry, Filter, Found, Item, Outcome, Page, Plan, Query, Release
from playrax.api.run import Progress

from . import core as C

log = logging.getLogger("playrax.ext.vintage_story")
#: Tags on fewer mods than this are not worth a line in a menu.
COMMON = 40


def _text(key: str, default: str, **kw) -> str:
    from .ui import T
    return T(key, default, **kw)


def minor(version: str) -> str:
    """``1.21`` of ``1.21.6``. Mods made for one patch of it nearly always run on the others."""
    return ".".join(version.split(".")[:2])


def _entry(mod: dict) -> Entry:
    return Entry(str(mod["modid"]), mod.get("name") or "?", mod.get("summary") or "", mod.get("author") or "",
                 mod.get("logo") or "", int(mod.get("downloads") or 0), int(mod.get("follows") or 0),
                 mod.get("lastreleased") or "", tuple(mod.get("tags") or ()), C.mod_url(mod), mod)


def rank(mod: dict, words: list[str]) -> int:
    """How well a mod answers what was typed: 0 not at all, more is better."""
    name = (mod.get("name") or "").lower()
    ids = " ".join(mod.get("modidstrs") or []).lower()
    rest = f"{mod.get('author') or ''} {mod.get('summary') or ''} {' '.join(mod.get('tags') or [])}".lower()
    text = " ".join(words)
    if not all(w in name or w in ids or w in rest for w in words):
        return 0
    if name == text or ids == text.replace(" ", ""):
        return 5
    if name.startswith(text):
        return 4
    if text in name:
        return 3
    return 2 if all(w in name or w in ids for w in words) else 1


class ModCatalogue(Catalogue):
    instant = True

    def __init__(self, folders: C.Folders, inst: C.Instance):
        super().__init__()
        self.folders, self.inst = folders, inst
        self._switch_on: list = []
        self.prompt = _text("vs_search", "Search mods…")

    def sorts(self) -> list[tuple[str, str]]:
        return [("downloads", _text("vs_sort_downloads", "Most downloaded")),
                ("trendingpoints", _text("vs_sort_trending", "Trending")),
                ("lastreleased", _text("vs_sort_updated", "Recently updated")),
                ("follows", _text("vs_sort_follows", "Most followed")),
                ("name", _text("vs_sort_name", "Name"))]

    def filters(self) -> list[Filter]:
        v = self.inst.version
        return [Filter("version", [(minor(v), _text("vs_for_minor", "Made for {v}", v=f"{minor(v)}.x")),
                                   (v, _text("vs_for_exact", "Made for {v}", v=v)),
                                   ("", _text("vs_any_version", "Any game version"))], minor(v)),
                Filter("tag", self._tags, first=[("", _text("vs_all_tags", "All categories"))]),
                Filter("side", [("", _text("vs_any_side", "Any side")),
                                ("client", _text("vs_client", "Client only")),
                                ("server", _text("vs_server", "Server only"))])]

    def _mods(self) -> list[dict]:
        return [m for m in C.mod_list(self.folders, on_newer=self.updated) if m.get("type") == "mod"]

    def _tags(self) -> list[tuple[str, str]]:
        count: dict[str, int] = {}
        for mod in self._mods():
            for tag in mod.get("tags") or ():
                count[tag] = count.get(tag, 0) + 1
        return [(tag, tag) for tag in sorted(count, key=str.lower) if count[tag] >= COMMON]

    def search(self, query: Query) -> Found:
        wanted, tag, side = (query.filters.get(k) or "" for k in ("version", "tag", "side"))
        with ThreadPoolExecutor(2) as pool:      # both have to be fetched the first time
            every = pool.submit(self._mods)
            fits = pool.submit(C.mods_for, self.folders, wanted, self.updated) if wanted else None
            mods = every.result()
        if fits is not None:
            mods = [m for m in mods if m["modid"] in fits.result()]
        if tag:
            mods = [m for m in mods if tag in (m.get("tags") or ())]
        if side:
            mods = [m for m in mods if m.get("side") == side]
        order = query.sort or "downloads"
        if order == "name":
            mods.sort(key=lambda m: (m.get("name") or "").lower())
        else:
            mods.sort(key=lambda m: m.get(order) or ("" if order == "lastreleased" else 0), reverse=True)
        if words := query.text.lower().split():
            ranked = [(rank(m, words), m) for m in mods]
            mods = [m for score, m in sorted((r for r in ranked if r[0]), key=lambda r: -r[0])]
        return Found([_entry(m) for m in mods[query.offset:query.offset + query.limit]], len(mods))

    # ── one of them ──
    def _distance(self, tags: list[str]) -> int:
        """0 made for this very version, 1 for another patch of it, 2 for something else."""
        if self.inst.version in tags:
            return 0
        return 1 if any(minor(t) == minor(self.inst.version) for t in tags) else 2

    def open(self, entry: Entry, query: Query) -> Page:
        mod = C.mod_details(entry.id)
        links = [(text, mod[key]) for key, text in (
            ("homepageurl", _text("vs_home", "Website")), ("sourcecodeurl", _text("vs_source", "Source")),
            ("issuetrackerurl", _text("vs_issues", "Issues")), ("wikiurl", _text("vs_wiki", "Wiki")),
            ("trailervideourl", _text("vs_trailer", "Trailer"))) if mod.get(key)]
        page = Page(mod.get("text") or "", links=links,
                    pictures=[s["mainfile"] for s in mod.get("screenshots") or [] if s.get("mainfile")])
        releases = sorted(mod.get("releases") or [], key=lambda r: self._distance(r.get("tags") or []))
        for r in releases:
            tags = r.get("tags") or []
            page.releases.append(Release(str(r.get("releaseid")), str(r.get("modversion") or "?"), span(tags),
                                         str(r.get("created") or ""), self._distance(tags) < 2,
                                         r.get("changelog") or "", (mod, r)))
        if not releases:
            page.warning = _text("vs_no_release", "This mod has no downloadable release.")
        elif not page.releases[0].fits:
            page.warning = _text("vs_none_fit", "Nothing here is made for {v}. The newest is for {those}; it may still "
                                 "work – pick it from the list to try.", v=self.inst.version,
                                 those=page.releases[0].note or "?")
        return page

    def question(self, entry: Entry, release: Release) -> str:
        if release.fits:
            return ""
        return _text("vs_mismatch_text", "This release is marked for {tags}, not {v}. Install it anyway?",
                     tags=release.note or "?", v=self.inst.version)

    # ── what is there ──
    def installed(self) -> dict[str, str]:
        numbers = {name.lower(): str(m["modid"]) for m in self._mods() for name in m.get("modidstrs") or ()}
        return {numbers[modid]: str(info.get("releaseid") or "")
                for modid, info in C.installed_by_id(self.inst).items() if modid in numbers}

    # ── installing what is in the queue ──
    def plan(self, chosen: list[tuple[Entry, Release | None]], progress: Progress) -> Plan:
        wanted = [release.data if release is not None else ({"modid": entry.id, "name": entry.title}, None)
                  for entry, release in chosen]
        found = C.plan_mods(self.folders, self.inst, wanted, progress)
        self._switch_on = found.switch_on
        known = {str(m["modid"]): m for m in self._mods()} if found.mods else {}
        plan = Plan(problems=found.problems, already=found.already + [
            _text("vs_switched_on", "{name} (is off, and will be switched on)", name=name)
            for name, _path, _asking in found.switch_on])
        for mod in found.mods:
            entry = _entry(known[mod.number]) if mod.number in known else Entry(mod.number, mod.title)
            version = str(mod.release.get("modversion") or "?")
            plan.items.append(Item(entry, Release(str(mod.release.get("releaseid")), version), list(mod.needed_by),
                                   mod.replaces, mod.file.stat().st_size if mod.file.is_file() else 0, mod))
        return plan

    def install_all(self, items: list[Item], progress: Progress) -> Outcome:
        coming = {item.entry.id for item in items}
        C.install_planned(self.folders, self.inst, [item.data for item in items],
                          [found for found in self._switch_on if coming & set(found[2])], progress)
        return Outcome()

    def remove(self, entry: Entry) -> None:
        there = C.installed_by_id(self.inst)
        for modid in (entry.data or {}).get("modidstrs") or ():
            if modid.lower() in there:
                C.remove_mod(self.inst, there[modid.lower()]["path"])


def span(tags: list[str]) -> str:
    """The versions a release is for, in a few words: "1.21.0 – 1.21.6" rather than all seven."""
    if not tags:
        return ""
    ordered = sorted(tags, key=C.version_key)
    return ordered[0] if len(ordered) == 1 else f"{ordered[0]} – {ordered[-1]}"
