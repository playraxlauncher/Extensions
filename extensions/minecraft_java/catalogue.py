"""Modrinth as something to browse: what Playrax's browser asks of it, for an instance or for modpacks.

No widgets in here. Playrax calls everything but the choices themselves from
a worker thread.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from playrax.api.browser import Catalogue, Entry, Filter, Found, Item, Outcome, Page, Plan, Query, Release
from playrax.api.run import Cancelled, Progress

from . import content as C, modrinth as MR, net, versions as V
from .instances import Instance
from .ui_common import T

log = logging.getLogger("playrax.ext.minecraft_java")
SITE = "https://modrinth.com"
#: A project that has been around has hundreds. Nobody goes looking further back than this.
RELEASES = 150


def _entry(hit: dict) -> Entry:
    kind = hit.get("project_type") or "mod"
    return Entry(hit["project_id"], hit.get("title") or "?", hit.get("description") or "", hit.get("author") or "",
                 hit.get("icon_url") or "", int(hit.get("downloads") or 0), int(hit.get("follows") or 0),
                 hit.get("date_modified") or "",
                 tuple(MR.loader_label(c) for c in hit.get("display_categories") or []),
                 f"{SITE}/{kind}/{hit.get('slug') or hit['project_id']}", hit)


def _links(project: dict) -> list[tuple[str, str]]:
    named = (("source_url", T("mc_link_source", "Source")), ("issues_url", T("mc_link_issues", "Issues")),
             ("wiki_url", T("mc_link_wiki", "Wiki")), ("discord_url", "Discord"))
    return [(text, project[key]) for key, text in named if project.get(key)]


def _pictures(project: dict) -> list[str]:
    shots = sorted(project.get("gallery") or [], key=lambda g: (not g.get("featured"), g.get("ordering") or 0))
    return [g["url"] for g in shots if g.get("url")]


class _Modrinth(Catalogue):
    kind = "mod"

    def sorts(self) -> list[tuple[str, str]]:
        return [(key, T(f"mc_sort_{key}", text)) for key, text in MR.SORTS]

    def _categories(self) -> list[tuple[str, str]]:
        out, group = [], None
        for key, text, header in MR.categories(self.kind):
            if group not in (None, header):
                out.append(("", ""))                 # a line between "Categories" and "Resolutions"
            group = header
            out.append((key, text))
        return out

    def _category_filter(self) -> Filter:
        return Filter("category", self._categories, first=[("", T("mc_all_categories", "All categories"))])

    def _look(self, query: Query, **more) -> Found:
        category = query.filters.get("category") or ""
        data = MR.search(query.text, self.kind, categories=[category] if category else [],
                         sort=query.sort or "relevance", offset=query.offset, limit=min(100, query.limit), **more)
        return Found([_entry(hit) for hit in data.get("hits") or []], int(data.get("total_hits") or 0))

    @staticmethod
    def _read(entry: Entry, versions, *args, **kwargs) -> tuple[dict, list[dict]]:
        """The project and its versions, asked for side by side."""
        with ThreadPoolExecutor(2) as pool:
            project = pool.submit(MR.project, entry.id)
            found = pool.submit(versions, entry.id, *args, **kwargs)
            return project.result(), found.result()


class ContentCatalogue(_Modrinth):
    """Mods, resource packs or shader packs for one instance."""

    def __init__(self, inst: Instance, kind: C.Kind, workers: int = 8):
        super().__init__()
        self.inst, self.content, self.kind, self.workers = inst, kind, kind.key, workers
        self.placeholder = "cube" if kind.key == "mod" else "image"
        self.prompt = T("mc_browse_prompt", "Search {kind} on Modrinth…", kind=T(f"mc_kind_{kind.key}", kind.title).lower())
        self._known: dict[tuple, tuple[str, str]] = {}        # files looked up by their contents
        self._files: dict[str, Path] = {}
        self._switch_on: list[tuple[str, Path, list[str]]] = []

    # ── narrowing it down ──
    def filters(self) -> list[Filter]:
        mc = self.inst.mc_version
        out = [Filter("mc", lambda: [("", "")] + [(v, v) for v in MR.game_versions() if v != mc],
                      mc if self.content.mc_filter_default else "",
                      [(mc, f"Minecraft {mc}"), ("", T("mc_any_version", "Any Minecraft version"))])]
        own = self.inst.modrinth_loaders
        if self.kind == "mod":
            loaders = [(",".join(own), " / ".join(MR.loader_label(tag) for tag in own))] if own else []
            loaders.append(("", T("mc_any_loader", "Any loader")))
            loaders += [(tag, MR.loader_label(tag)) for tag in MR.MOD_LOADERS if [tag] != own]
            out.append(Filter("loader", loaders, ",".join(own)))
        elif MR.PACK_LOADERS.get(self.kind):
            out.append(Filter("loader", [("", T("mc_any_loader", "Any loader")),
                                         *((tag, MR.loader_label(tag)) for tag in MR.PACK_LOADERS[self.kind])]))
        out.append(self._category_filter())
        if self.kind == "mod":
            out.append(Filter("side", [(key, T(f"mc_env_{key or 'any'}", text)) for key, text in MR.ENVIRONMENTS]))
        return out

    @staticmethod
    def _loaders(query: Query) -> list[str]:
        return [tag for tag in (query.filters.get("loader") or "").split(",") if tag]

    def search(self, query: Query) -> Found:
        return self._look(query, mc=query.filters.get("mc") or "", loaders=self._loaders(query),
                          environment=query.filters.get("side") or "")

    # ── one of them ──
    def _fits(self, version: dict) -> bool:
        if self.inst.is_bta and MR.bta_mismatch(version, self.inst):
            return False
        if self.inst.mc_version not in (version.get("game_versions") or []) and self.content.mc_filter_default:
            return False
        own = self.inst.modrinth_loaders
        return not (self.content.uses_loader and own) or bool(set(own) & set(version.get("loaders") or []))

    def open(self, entry: Entry, query: Query) -> Page:
        mc = query.filters.get("mc") or ""
        loaders = self._loaders(query)
        if not loaders and self.content.uses_loader and mc == self.inst.mc_version:
            loaders = self.inst.modrinth_loaders
        project, versions = self._read(entry, MR.project_versions, mc=mc, loaders=loaders or None)
        fits = {v["id"]: self._fits(v) for v in versions}
        versions = sorted(MR.sort_versions(versions, self.inst), key=lambda v: not fits[v["id"]])[:RELEASES]
        page = Page(project.get("body") or project.get("description") or "", True, links=_links(project),
                    pictures=_pictures(project))
        for v in versions:
            channel = v.get("version_type", "release")
            made_for = ", ".join((v.get("game_versions") or [])[-2:])
            if self.content.uses_loader:
                made_for += " " + "/".join(MR.loader_label(tag) for tag in (v.get("loaders") or [])[:2])
            page.releases.append(Release(
                v["id"], v.get("version_number") or v.get("name") or "?",
                ("" if channel == "release" else f"{channel}, ") + made_for.strip(),
                v.get("date_published") or "", fits[v["id"]], v.get("changelog") or "", v))
        if versions and not any(fits.values()):
            page.warning = T("mc_none_fit", "None of these versions is made for {inst}, so it will probably not load.",
                             inst=self.inst.describe())
        elif not versions:
            page.warning = T("mc_no_versions", "There is no version of this for {inst}.", inst=self.inst.describe())
        return page

    def question(self, entry: Entry, release: Release) -> str:
        if release.fits:
            return ""
        return T("mc_does_not_fit", "This version is for {those}, not {inst}. It will probably not load.",
                 those=release.note, inst=self.inst.describe())

    # ── what is there ──
    def installed(self) -> dict[str, str]:
        """What is in the folder already, however it got there.

        What was installed from here says so beside it. A jar somebody dropped
        in does not, so it is looked up by its contents, once.
        """
        folder = self.inst.game_dir / self.content.folder
        found: dict[str, str] = {}
        self._files = {}
        strangers = {}
        for path in C.list_files(folder, self.content):
            stem = C.base_name(path.name).rsplit(".", 1)[0] if path.is_file() else path.name
            about = (C.read_index(folder, stem).get("update") or {}).get("modrinth") or {}
            if about.get("mod-id"):
                found[about["mod-id"]] = str(about.get("version") or "")
                self._files[about["mod-id"]] = path
            elif path.is_file():
                stat = path.stat()
                strangers[(C.base_name(path.name), stat.st_size, stat.st_mtime_ns)] = path
        unknown = [path for key, path in strangers.items() if key not in self._known]
        if unknown:
            try:
                looked_up = MR.identify(unknown)
            except net.DownloadError as exc:
                log.info("could not look up what is in %s: %s", folder, exc)
                looked_up = None
            if looked_up is not None:
                for key, path in strangers.items():
                    if key not in self._known:
                        version = looked_up.get(path) or {}
                        self._known[key] = (version.get("project_id", ""), version.get("id", ""))
        for key, path in strangers.items():
            project, version = self._known.get(key, ("", ""))
            if project:
                found.setdefault(project, version)
                self._files.setdefault(project, path)
        return found

    # ── installing what is in the queue ──
    def plan(self, chosen: list[tuple[Entry, Release | None]], progress: Progress) -> Plan:
        self.installed()                         # what was put in by hand counts as there, too
        there = dict(self._files)
        requests = [(self.content, {"id": entry.id, "title": entry.title, "icon_url": entry.icon,
                                    "project_type": self.kind}, release.data if release is not None else None)
                    for entry, release in chosen]
        try:
            found = MR.plan(self.inst, requests, _passing_on(progress), installed=there)
        except net.Cancelled:
            raise Cancelled() from None
        plan = Plan(problems=list(found.problems), already=list(found.already))
        for item in found.items:
            version, old = item.version, item.replaces
            plan.items.append(Item(
                Entry(item.project_id, item.title, icon=item.icon_url),
                Release(version.get("id", ""), version.get("version_number") or version.get("name") or "?", data=version),
                list(item.needed_by), self._version_of(old, item.kind) if old is not None else "", item.size, item))
        self._switch_on = found.switch_on
        plan.already += [T("mc_switched_on", "{name} (is off, and will be switched on)", name=title)
                         for title, _path, _asking in found.switch_on]
        return plan

    def _version_of(self, path: Path, kind: C.Kind) -> str:
        about = C.read_index(self.inst.game_dir / kind.folder, C.base_name(path.name).rsplit(".", 1)[0])
        return str(about.get("version") or "") or T("mc_the_old_one", "the one there")

    def install_all(self, items: list[Item], progress: Progress) -> Outcome:
        """All of it, or – when anything cannot be fetched – none of it."""
        coming = {item.entry.id for item in items}
        plan = MR.Plan([item.data for item in items],
                       switch_on=[found for found in self._switch_on if coming & set(found[2])])
        try:
            MR.execute(self.inst, plan, _passing_on(progress), self.workers)
        except net.Cancelled:
            raise Cancelled() from None
        return Outcome(notes=plan.problems)

    def remove(self, entry: Entry) -> None:
        path = self._files.get(entry.id)
        if path is not None:
            C.throw_away(self.inst.game_dir / self.content.folder, path)


def _passing_on(progress: Progress) -> net.Progress:
    """This extension's own progress, reporting to the browser's."""
    def report(snapshot: tuple) -> None:
        text, done, total, got, size = snapshot
        if size:
            progress.stage("download")
        progress.text(text, *((got, size) if size else (done, total)))
    return net.Progress(report, progress.cancel)


class ModpackCatalogue(_Modrinth):
    """Every modpack, to start an instance from."""

    kind = "modpack"
    placeholder = "cube"

    def __init__(self) -> None:
        super().__init__()
        self.prompt = T("mc_pack_search", "Search modpacks on Modrinth…")

    def filters(self) -> list[Filter]:
        return [Filter("mc", lambda: [(v, v) for v in MR.game_versions()],
                       first=[("", T("mc_any_version", "Any Minecraft version"))]),
                Filter("loader", [("", T("mc_any_loader", "Any loader")),
                                  *((tag, MR.loader_label(tag)) for tag in ("fabric", "quilt", "forge", "neoforge"))]),
                self._category_filter()]

    def search(self, query: Query) -> Found:
        loader = query.filters.get("loader") or ""
        return self._look(query, mc=query.filters.get("mc") or "", loaders=[loader] if loader else [])

    def open(self, entry: Entry, query: Query) -> Page:
        loader = query.filters.get("loader") or ""
        project, versions = self._read(entry, MR.project_versions, mc=query.filters.get("mc") or "",
                                       loaders=[loader] if loader else None)
        page = Page(project.get("body") or project.get("description") or "", True, links=_links(project),
                    pictures=_pictures(project))
        for v in MR.sort_versions(versions)[:RELEASES]:
            channel = v.get("version_type", "release")
            made_for = ", ".join((v.get("game_versions") or [])[-2:])
            loaders = "/".join(V.LOADER_NAMES.get(tag, MR.loader_label(tag)) for tag in v.get("loaders") or [])
            page.releases.append(Release(v["id"], v.get("version_number") or "?",
                                         ("" if channel == "release" else f"{channel}, ") + f"{made_for} {loaders}",
                                         v.get("date_published") or "", True, v.get("changelog") or "", v))
        return page
