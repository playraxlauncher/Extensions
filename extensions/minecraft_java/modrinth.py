"""Modrinth: search, dependency-aware install plans, update checks and modpack files.

Installing goes in two steps. :func:`plan` turns what somebody picked into
the complete list of files – the versions they chose, every required
dependency (and the dependencies of those), with what is already installed
left out and anything that conflicts called out. :func:`execute` then
downloads the lot in parallel with exact progress, and only touches the
instance once every file has arrived intact.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
import zipfile
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

from . import content as C, net
from .instances import Instance

log = logging.getLogger("playrax.ext.minecraft_java")

API = "https://api.modrinth.com/v2"
SORTS = (("relevance", "Relevance"), ("downloads", "Downloads"), ("follows", "Followers"),
         ("newest", "Newest"), ("updated", "Recently updated"))
ENVIRONMENTS = (("", "Any side"), ("client", "Client side"), ("server", "Server side"))

# Loaders shown in the browser's loader filter, per kind of content.
MOD_LOADERS = ("fabric", "quilt", "forge", "neoforge", "ornithe", "babric", "bta-babric", "legacy-fabric",
               "liteloader", "modloader", "rift")
PACK_LOADERS = {"shader": ("iris", "optifine", "canvas", "vanilla"), "resourcepack": ()}
LOADER_LABELS = {"bta-babric": "BTA Babric", "legacy-fabric": "Legacy Fabric", "neoforge": "NeoForge",
                 "liteloader": "LiteLoader", "modloader": "Risugami's ModLoader", "iris": "Iris",
                 "optifine": "OptiFine", "vanilla": "Vanilla shaders"}


def loader_label(tag: str) -> str:
    return LOADER_LABELS.get(tag, tag.replace("-", " ").title())


def modrinth_loaders(loader: str) -> list[str]:
    """Loader tags to accept for an instance loader (Quilt also runs Fabric mods)."""
    return {"quilt": ["quilt", "fabric"], "none": [], "bta": ["bta-babric"]}.get(loader, [loader])


# ── lookups ──────────────────────────────────────────────────────────────────
def search(query: str, kind: C.Kind | str, *, mc: str | list[str] = "", loader: str = "",
           loaders: list[str] | None = None, categories: list[str] | None = None, category: str = "",
           environment: str = "", sort: str = "relevance", offset: int = 0, limit: int = 30,
           open_source: bool = False) -> dict:
    project_type = kind if isinstance(kind, str) else kind.key
    uses_loader = project_type in ("mod", "modpack") if isinstance(kind, str) else kind.uses_loader
    facets: list[list[str]] = [[f"project_type:{project_type}"]]
    versions = [mc] if isinstance(mc, str) and mc else list(mc or [])
    if versions:
        facets.append([f"versions:{v}" for v in versions])
    tags = list(loaders or []) or (modrinth_loaders(loader) if uses_loader and loader and loader != "none" else [])
    if tags:
        facets.append([f"categories:{t}" for t in tags])
    for cat in [c for c in (categories or []) + ([category] if category else []) if c]:
        facets.append([f"categories:{cat}"])
    if environment in ("client", "server"):
        facets.append([f"{environment}_side:required", f"{environment}_side:optional"])
    if open_source:
        facets.append(["open_source:true"])
    return net.get_json(f"{API}/search", params={"query": query, "facets": json.dumps(facets), "index": sort,
                                                 "offset": offset, "limit": limit})


_tags: dict[str, tuple[float, object]] = {}


def _tag(name: str):
    cached = _tags.get(name)
    if cached and time.time() - cached[0] < 6 * 3600:
        return cached[1]
    data = net.get_json(f"{API}/tag/{name}")
    _tags[name] = (time.time(), data)
    return data


def categories(kind: C.Kind | str) -> list[tuple[str, str, str]]:
    """``(name, label, header)`` for the categories Modrinth has for ``kind``."""
    key = kind if isinstance(kind, str) else kind.key
    try:
        data = _tag("category")
    except net.DownloadError:
        return []
    items = {(c["name"], c["name"].replace("-", " ").title(), c.get("header") or "")
             for c in data if c.get("project_type") == key}
    return sorted(items, key=lambda x: (x[2] != "categories", x[2], x[1]))


def game_versions(*, include_snapshots: bool = False) -> list[str]:
    """Every Minecraft version Modrinth knows, newest first."""
    try:
        data = _tag("game_version")
    except net.DownloadError:
        return []
    return [v["version"] for v in data if include_snapshots or v.get("version_type") == "release"]


def project(pid: str) -> dict:
    return net.get_json(f"{API}/project/{pid}")


def projects(ids: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for i in range(0, len(ids), 100):
        chunk = ids[i:i + 100]
        if chunk:
            for p in net.get_json(f"{API}/projects", params={"ids": json.dumps(chunk)}) or []:
                out[p["id"]] = p
    return out


def versions_by_id(ids: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for i in range(0, len(ids), 100):
        chunk = ids[i:i + 100]
        if chunk:
            for v in net.get_json(f"{API}/versions", params={"ids": json.dumps(chunk)}) or []:
                out[v["id"]] = v
    return out


def project_versions(pid: str, *, mc: str | list[str] = "", loaders: list[str] | None = None) -> list[dict]:
    params = {}
    versions = [mc] if isinstance(mc, str) and mc else list(mc or [])
    if versions:
        params["game_versions"] = json.dumps(versions)
    if loaders:
        params["loaders"] = json.dumps(loaders)
    return net.get_json(f"{API}/project/{pid}/version", params=params) or []


def primary_file(version: dict) -> dict | None:
    files = version.get("files") or []
    file = next((f for f in files if f.get("primary")), files[0] if files else None)
    # A name, whatever the answer says: this is where the file is written.
    return {**file, "filename": Path(str(file.get("filename") or "file")).name} if file else None


def kind_uses_loader(kind: C.Kind) -> bool:
    return kind.uses_loader


def compatible_versions(pid: str, kind: C.Kind, inst: Instance) -> list[dict]:
    loaders = inst.modrinth_loaders if kind.uses_loader else None
    found = project_versions(pid, mc=inst.mc_version, loaders=loaders or None)
    if inst.is_bta:
        # Modrinth files every BTA build under Beta 1.7.3; a mod made for BTA
        # 7.3 crashes 8.0. Only what names another build is left out.
        found = [v for v in found if not bta_mismatch(v, inst)]
    return sort_versions(found, inst)


_BTA_MENTION = re.compile(r"(?i)(?:\bBTA[\s_-]*v?|\+|\bfor\s+)(\d+)\.(\d+)")


def bta_build_named(*texts: str, own_version: str = "") -> tuple[int, int] | None:
    """The BTA build a mod's name or version says it is for – ``(8, 0)`` from "BTA 8.0", "+8.0.1".

    Only numbers that can be a BTA build count (7.x and later, or the old
    1.7.x), and never the mod's own version number repeated in its file name
    ("modmenu-bta-5.0.2" is Mod Menu 5.0.2, not a BTA build).
    """
    own = re.match(r"(\d+)\.(\d+)", own_version or "")
    own_pair = (int(own.group(1)), int(own.group(2))) if own else None
    for text in texts:
        for m in _BTA_MENTION.finditer(text or ""):
            pair = (int(m.group(1)), int(m.group(2)))
            if pair == own_pair and not m.group(0).lower().startswith(("bta", "for")):
                continue
            if pair == own_pair and m.group(0).lower().startswith("bta-"):
                continue
            if 7 <= pair[0] <= 40 or pair == (1, 7):
                return pair
    return None


def bta_mismatch(version: dict, inst: Instance) -> str:
    """``"7.3"`` when a Modrinth version names a BTA build other than the instance's, else ``""``."""
    from . import bta
    want = bta.version_tuple(inst.loader[1])[:2]
    files = " ".join(f.get("filename", "") for f in version.get("files") or [])
    named = bta_build_named(version.get("name", ""), version.get("version_number", ""), files,
                            own_version=version.get("version_number", ""))
    if named is None or named == tuple(want):
        return ""
    return f"{named[0]}.{named[1]}"


def sort_versions(found: list[dict], inst: Instance | None = None) -> list[dict]:
    """Releases before betas before alphas, newest first in each.

    For a Better than Adventure! instance, versions that name its BTA build
    (``7.3``, ``8.0``) come first: Modrinth only knows them as Beta 1.7.3.
    """
    rank = {"release": 0, "beta": 1, "alpha": 2}
    bta_tag = ""
    if inst is not None and inst.is_bta:
        from . import bta
        numbers = bta.version_tuple(inst.loader[1])
        bta_tag = ".".join(str(n) for n in numbers[:2])

    def key(v: dict):
        text = f"{v.get('version_number', '')} {v.get('name', '')}"
        mentions = bool(bta_tag) and bta_tag in text
        return (0 if mentions or not bta_tag else 1, rank.get(v.get("version_type", "release"), 3),
                -_timestamp(v.get("date_published", "")))
    return sorted(found, key=key)


def _timestamp(text: str) -> float:
    try:
        from datetime import datetime
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return 0.0


def installed_projects(inst: Instance, kind: C.Kind) -> dict[str, Path]:
    """``project_id → file`` for content that came from Modrinth."""
    folder = inst.game_dir / kind.folder
    out = {}
    for p in C.list_files(folder, kind):
        stem = C.base_name(p.name).rsplit(".", 1)[0] if p.is_file() else p.name
        pid = ((C.read_index(folder, stem).get("update") or {}).get("modrinth") or {}).get("mod-id")
        if pid:
            out[pid] = p
    return out


# ── install plans ────────────────────────────────────────────────────────────
@dataclass
class PlanItem:
    kind: C.Kind
    project_id: str
    title: str
    version: dict
    file: dict
    icon_url: str = ""
    reason: str = ""                     # "" for something picked, else the title of what needs it
    replaces: Path | None = None         # the copy already installed, removed once this one is in
    #: The ids of the projects it is there for. Empty for something picked.
    needed_by: list[str] = field(default_factory=list)

    @property
    def size(self) -> int:
        return int(self.file.get("size") or 0)


@dataclass
class Plan:
    items: list[PlanItem] = field(default_factory=list)
    already: list[str] = field(default_factory=list)       # dependencies already installed
    problems: list[str] = field(default_factory=list)      # missing dependencies, conflicts
    #: Dependencies that are installed and switched off: ``(title, file, ids of what needs it)``.
    switch_on: list[tuple[str, Path, list[str]]] = field(default_factory=list)

    @property
    def total_bytes(self) -> int:
        return sum(i.size for i in self.items)

    def picked(self) -> list[PlanItem]:
        return [i for i in self.items if not i.reason]

    def dependencies(self) -> list[PlanItem]:
        return [i for i in self.items if i.reason]


#: What to take in a mod's place on Quilt, where there is a build of it: Quilt's
#: own version of Fabric API and of the Kotlin library. The two do not go together.
ON_QUILT = {"P7dR8mSH": "qvIfYCYJ", "Ha28R6CL": "lwVhp9o5"}


def runs_in(version: dict, kind: C.Kind, inst: Instance) -> bool:
    """Whether a version is made for this instance's Minecraft and loader."""
    own = inst.modrinth_loaders
    return inst.mc_version in (version.get("game_versions") or []) \
        and (not kind.uses_loader or not own or bool(set(own) & set(version.get("loaders") or []))) \
        and not (inst.is_bta and bta_mismatch(version, inst))


def plan(inst: Instance, requests: list[tuple[C.Kind, dict, dict | None]], progress: net.Progress | None = None,
         *, with_dependencies: bool = True, installed: dict[str, Path] | None = None) -> Plan:
    """Everything that has to be downloaded to install ``requests``.

    Each request is ``(kind, project, version)``; a ``None`` version means
    "the newest one that works with this instance". ``installed`` is what is
    known to be there besides what was installed from here – jars somebody put
    in by hand – so that none of it comes a second time.
    """
    result = Plan()
    installed = dict(installed or {})
    for kind in C.KINDS.values():
        installed.update(installed_projects(inst, kind))
    planned: dict[str, PlanItem] = {}
    waiting: list[tuple[C.Kind, dict, dict | None, str]] = [(k, p, v, "") for k, p, v in requests]
    infos: dict[str, dict] = {p.get("id") or p.get("project_id", ""): p for _k, p, _v in requests}
    switched_off: dict[str, tuple[str, Path, list[str]]] = {}
    clashes: list[tuple[str, str]] = []             # (id of what says so, id of what it cannot be with)

    def titled(pid: str) -> str:
        return (infos.get(pid) or {}).get("title") or pid

    def because(asking: str) -> str:
        return f" (needed by {titled(asking)})" if asking else ""

    while waiting:
        if progress is not None:
            progress.check()
        kind, proj, version, asking = waiting.pop(0)
        pid = proj.get("id") or proj.get("project_id") or (version or {}).get("project_id", "")
        title = proj.get("title") or pid
        if not pid:
            continue
        if pid in planned:                          # asked for by two things in the same round
            if asking and planned[pid].needed_by and asking not in planned[pid].needed_by:
                planned[pid].needed_by.append(asking)
            continue
        if progress is not None:
            progress.set_text(f"Working out what {title} needs")
        if version is not None and asking and not runs_in(version, kind, inst):
            version = None                          # named for another Minecraft; there may be one for this
        if version is None:
            options = compatible_versions(pid, kind, inst)
            if not options:
                result.problems.append(f"{title}: no version works with {inst.describe()}{because(asking)}")
                continue
            version = options[0]
            if kind.key == "mod" and inst.loader[0] == "ornithe":
                version = _ornithe_match(inst, options, progress) or version
        file = primary_file(version)
        if file is None:
            result.problems.append(f"{title}: Modrinth has no file for {version.get('version_number', '?')}"
                                   f"{because(asking)}")
            continue
        old = installed.get(pid)
        item = PlanItem(kind, pid, title, version, file, proj.get("icon_url") or "", titled(asking) if asking else "",
                        old if old is not None and C.base_name(old.name) != file.get("filename") else None,
                        [asking] if asking else [])
        planned[pid] = item
        result.items.append(item)
        if not with_dependencies:
            continue
        deps = [d for d in version.get("dependencies") or []]
        wanted_versions = [d["version_id"] for d in deps if d.get("dependency_type") == "required"
                           and d.get("version_id")]
        dep_versions = versions_by_id(wanted_versions) if wanted_versions else {}
        dep_pids = list({d.get("project_id") or dep_versions.get(d.get("version_id") or "", {}).get("project_id", "")
                         for d in deps} - {""} - set(infos))
        if inst.loader[0] == "quilt":
            dep_pids += [ON_QUILT[d] for d in dep_pids if d in ON_QUILT]
        if dep_pids:
            try:
                infos.update(projects(dep_pids))
            except net.DownloadError as exc:
                log.warning("dependency details: %s", exc)
        for dep in deps:
            dtype = dep.get("dependency_type")
            dver = dep_versions.get(dep.get("version_id") or "")
            dpid = dep.get("project_id") or (dver or {}).get("project_id", "")
            if not dpid:
                continue
            if dtype == "incompatible":
                clashes.append((pid, dpid))
                continue
            if dtype != "required":
                continue
            instead = ON_QUILT.get(dpid) if inst.loader[0] == "quilt" and dpid not in installed else None
            if instead and dpid not in planned and (instead in installed or instead in planned
                                                    or compatible_versions(instead, kind, inst)):
                dpid, dver = instead, None
            dinfo = infos.setdefault(dpid, {"id": dpid, "title": dpid})
            dtitle = titled(dpid)
            if dpid in planned:
                if planned[dpid].needed_by and pid not in planned[dpid].needed_by:
                    planned[dpid].needed_by.append(pid)
            elif dpid in installed:
                if installed[dpid].name.endswith(C.DISABLED):
                    switched_off.setdefault(dpid, (dtitle, installed[dpid], []))[2].append(pid)
                elif dtitle not in result.already:
                    result.already.append(dtitle)
            else:
                waiting.append((C.KINDS.get(dinfo.get("project_type", "mod"), kind), dinfo, dver, pid))
    result.switch_on = [found for pid, found in switched_off.items() if pid not in planned]
    result.problems += _clashing(inst, planned, installed, clashes, infos)
    return result


def _clashing(inst: Instance, planned: dict[str, PlanItem], installed: dict[str, Path],
              clashes: list[tuple[str, str]], infos: dict[str, dict]) -> list[str]:
    """What will not work together: new things with each other, and with what is there – whoever of them says so."""
    there = {pid: path for pid, path in installed.items() if not path.name.endswith(C.DISABLED)}
    known = {}
    for pid, path in there.items():
        about = C.read_index(path.parent, C.base_name(path.name).rsplit(".", 1)[0])
        version = ((about.get("update") or {}).get("modrinth") or {}).get("version")
        if version and pid not in planned:
            known[version] = pid
    try:
        for version in versions_by_id(list(known)).values():
            clashes = clashes + [(known[version["id"]], dep["project_id"]) for dep in version.get("dependencies") or []
                                 if dep.get("dependency_type") == "incompatible" and dep.get("project_id") in planned]
    except net.DownloadError as exc:
        log.info("could not ask what the installed ones do not go with: %s", exc)
    pairs = []
    for one, other in clashes:
        if (one in planned or one in there) and (other in planned or other in there) and {one, other} not in pairs:
            pairs.append({one, other})
    nameless = [pid for pair in pairs for pid in pair if not (infos.get(pid) or {}).get("title")]
    if nameless:
        try:
            infos.update(projects(nameless))
        except net.DownloadError:
            pass
    out = []
    for pair in pairs:
        names = sorted((infos.get(pid) or {}).get("title") or pid for pid in pair)
        out.append(f"{names[0]} does not work together with {names[1]}")
    return out


def _staged(inst: Instance, file: dict) -> net.Job:
    staging = inst.game_dir / ".playrax" / "downloads"
    return net.Job(file["url"], staging / file["filename"], (file.get("hashes") or {}).get("sha1", ""),
                   int(file.get("size") or 0))


def _ornithe_match(inst: Instance, options: list[dict], progress: net.Progress | None) -> dict | None:
    """The newest of ``options`` built for the instance's Ornithe mappings generation.

    Modrinth does not say which generation a build is for, so the jars are
    looked at. A project moves from generation 1 to 2 once, so its history is
    newest-first generation 2, then generation 1, and the newest build of the
    wanted generation is found by halving – a handful of downloads even for a
    long history. What is fetched stays where the install picks it up again.
    """
    want = inst.ornithe_generation
    ordered = sorted(options, key=lambda v: -_timestamp(v.get("date_published", "")))
    seen: dict[int, int | None] = {}

    def generation(i: int) -> int | None:
        if i not in seen:
            file = primary_file(ordered[i])
            seen[i] = None
            if file is not None:
                job = _staged(inst, file)
                try:
                    if not job.satisfied():
                        net.download(job, progress.cancel if progress is not None else None)
                    seen[i] = C.mapping_generation(job.dest) or 0
                except net.DownloadError:
                    seen[i] = None
        return seen[i]

    def fits(i: int) -> bool:
        return generation(i) in (want, 0)

    if not ordered:
        return None
    if fits(0):
        return ordered[0]
    if want == 2:
        return None                         # the newest is generation 1: there is no later one
    lo, hi = 0, len(ordered) - 1
    if not fits(hi):
        return None
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if fits(mid):
            hi = mid
        else:
            lo = mid
    return ordered[hi]


def execute(inst: Instance, the_plan: Plan, progress: net.Progress, workers: int = 6) -> list[str]:
    """Download everything in ``the_plan`` into the instance. Returns the titles installed."""
    if not the_plan.items:
        _switch_on(the_plan)
        return []
    staging = inst.game_dir / ".playrax" / "downloads"
    staging.mkdir(parents=True, exist_ok=True)
    jobs = [_staged(inst, item.file) for item in the_plan.items]
    count = len(jobs)
    net.download_many(jobs, progress, f"Downloading {count} file{'s' if count != 1 else ''}", workers=workers)
    progress.stage("Putting the files in place", count)
    if inst.loader[0] == "ornithe":
        want = inst.ornithe_generation
        for item, job in zip(the_plan.items, jobs):
            if item.kind.key == "mod" and C.mapping_generation(job.dest) not in (want, None):
                the_plan.problems.append(f"{item.title} {item.version.get('version_number', '')} is built for "
                                         f"Ornithe mappings generation {3 - want}; this instance uses "
                                         f"generation {want}, so it will not load")
    done: list[str] = []
    for item, job in zip(the_plan.items, jobs):
        folder = inst.game_dir / item.kind.folder
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / item.file["filename"]
        was_disabled = False
        if item.replaces is not None:
            was_disabled = item.replaces.name.endswith(C.DISABLED)
            _remove_content(folder, item.replaces)
        disabled_twin = folder / (item.file["filename"] + C.DISABLED)
        if disabled_twin.exists():
            was_disabled = True
            disabled_twin.unlink()
        shutil.move(str(job.dest), str(dest))
        C.write_index(folder, dest.name, name=item.title, version=item.version.get("version_number", ""),
                      project_id=item.project_id, version_id=item.version.get("id", ""), url=item.file["url"],
                      sha1=(item.file.get("hashes") or {}).get("sha1", ""), icon_url=item.icon_url)
        if item.icon_url:
            try:
                net.download(net.Job(item.icon_url, C.index_dir(folder) / f"{dest.stem}.icon.png"),
                             progress.cancel, retries=1)
            except (net.DownloadError, net.Cancelled):
                pass
        if was_disabled:
            C.set_enabled(dest, False)
        done.append(item.title)
        progress.step()
    shutil.rmtree(staging, ignore_errors=True)
    _switch_on(the_plan)
    return done


def _switch_on(the_plan: Plan) -> None:
    for _title, path, _asking in the_plan.switch_on:
        if path.exists():
            C.set_enabled(path, True)


def _remove_content(folder: Path, path: Path) -> None:
    C.remove_index(folder, path.name)
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


def install(inst: Instance, kind: C.Kind, version: dict, progress: net.Progress, *,
            with_dependencies: bool = True, project_info: dict | None = None) -> list[str]:
    """One project at a version, with its dependencies (for callers that do not plan)."""
    proj = project_info or {"id": version.get("project_id", "")}
    the_plan = plan(inst, [(kind, proj, version)], progress, with_dependencies=with_dependencies)
    return execute(inst, the_plan, progress)


def matching_generation(inst: Instance, paths: list[Path], progress: net.Progress) -> Plan:
    """A plan that swaps mods built for the other Ornithe mappings for ones built for this instance's."""
    result = Plan()
    progress.stage("Looking the mods up on Modrinth")
    found = identify(paths)
    kind = C.KINDS["mod"]
    infos = projects(list({v.get("project_id", "") for v in found.values()} - {""})) if found else {}
    for path in paths:
        progress.check()
        ver = found.get(path)
        if ver is None:
            result.problems.append(f"{path.name} is not on Modrinth – replace it by hand")
            continue
        pid = ver.get("project_id", "")
        info = infos.get(pid, {"id": pid, "title": path.name})
        progress.set_text(f"Finding a build of {info.get('title', path.name)} for this instance")
        match = _ornithe_match(inst, compatible_versions(pid, kind, inst), progress)
        if match is None:
            result.problems.append(f"{info.get('title', path.name)} has no build for Ornithe mappings generation "
                                   f"{inst.ornithe_generation} on Minecraft {inst.mc_version}")
            continue
        file = primary_file(match)
        if file is None:
            continue
        result.items.append(PlanItem(kind, pid, info.get("title") or path.name, match, file,
                                     info.get("icon_url") or "", "", path))
    return result


def identify(paths: list[Path]) -> dict[Path, dict]:
    """Look files up on Modrinth by hash (for content added by hand)."""
    hashes = {}
    for p in paths:
        if p.is_file():
            try:
                hashes[net.sha1_file(p)] = p
            except OSError:
                pass
    if not hashes:
        return {}
    data = net.get_json(f"{API}/version_files", method="POST",
                        json_body={"hashes": list(hashes), "algorithm": "sha1"})
    return {hashes[h]: v for h, v in (data or {}).items() if h in hashes}


def check_updates(inst: Instance, kind: C.Kind) -> list[tuple[Path, dict]]:
    """``[(file, newer version)]`` for Modrinth content with an update for this instance."""
    folder = inst.game_dir / kind.folder
    files = [p for p in C.list_files(folder, kind) if p.is_file()]
    hashes = {}
    for p in files:
        try:
            hashes[net.sha1_file(p)] = p
        except OSError:
            pass
    if not hashes:
        return []
    body = {"hashes": list(hashes), "algorithm": "sha1", "game_versions": [inst.mc_version]}
    if kind.uses_loader and inst.modrinth_loaders:
        body["loaders"] = inst.modrinth_loaders
    data = net.get_json(f"{API}/version_files/update", method="POST", json_body=body) or {}
    out = []
    for h, ver in data.items():
        p = hashes.get(h)
        f = primary_file(ver) if ver else None
        if p is not None and f and (f.get("hashes") or {}).get("sha1") != h:
            out.append((p, ver))
    return out


# ── modpack files (.mrpack) ──────────────────────────────────────────────────
def read_mrpack(path: Path) -> dict:
    with zipfile.ZipFile(path) as zf:
        return json.loads(zf.read("modrinth.index.json"))


def mrpack_loader(index: dict) -> tuple[str, str, str]:
    """``(mc version, loader, loader version)`` from a modpack index."""
    deps = index.get("dependencies") or {}
    mc = deps.get("minecraft", "")
    for key, loader in (("neoforge", "neoforge"), ("forge", "forge"), ("quilt-loader", "quilt"),
                        ("fabric-loader", "fabric")):
        if deps.get(key):
            return mc, loader, deps[key]
    return mc, "none", ""


def safe_target(root: Path, rel: str) -> Path | None:
    rel_path = PurePosixPath(rel)
    if rel_path.is_absolute() or ".." in rel_path.parts or not rel_path.parts:
        return None
    return root / Path(*rel_path.parts)


_safe_target = safe_target


def mrpack_jobs(index: dict, root: Path) -> list[tuple[str, net.Job]]:
    """``[(relative path, job)]`` for every client file a modpack lists."""
    out = []
    for f in index.get("files", []):
        if (f.get("env") or {}).get("client") == "unsupported":
            continue
        rel = f.get("path", "")
        target = safe_target(root, rel)
        urls = f.get("downloads") or []
        if target is None or not urls:
            continue
        out.append((rel, net.Job(urls[0], target, (f.get("hashes") or {}).get("sha1", ""),
                                 int(f.get("fileSize", 0)))))
    return out


def install_mrpack_files(path: Path, inst: Instance, progress: net.Progress, workers: int = 8,
                         *, keep_changed: dict[str, str] | None = None, before_placing=None) -> dict:
    """Download a modpack's files and copy its overrides into the instance.

    Everything is fetched to one side first. Only once all of it is here is
    ``before_placing`` called – for an update to take the old version out –
    and the files moved in, so a connection that drops half-way leaves the
    instance exactly as it was, and what had arrived is there to carry on from.

    Returns ``{"files": {path: sha1}, "overrides": {path: sha1}}`` – what the
    pack put where, so an update knows what it may replace or remove.
    ``keep_changed`` maps override paths to the hash the pack installed last
    time; a file the player has changed since is left alone.
    """
    index = read_mrpack(path)
    jobs = mrpack_jobs(index, inst.game_dir)
    staging = inst.game_dir / ".playrax" / "modpack"
    staged = {rel: replace(job, dest=staging / rel) for rel, job in jobs if not job.satisfied(verify=True)}
    net.download_many(list(staged.values()), progress, "Modpack files", workers=workers)
    progress.check()
    if before_placing is not None:
        before_placing()
    for rel, job in jobs:
        if rel in staged:
            job.dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staged[rel].dest, job.dest)
    shutil.rmtree(staging, ignore_errors=True)
    files = {rel: job.sha1 for rel, job in jobs}
    overrides: dict[str, str] = {}
    progress.stage("Copying the modpack's settings")
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            name = info.filename
            for prefix in ("overrides/", "client-overrides/"):
                if not name.startswith(prefix) or info.is_dir():
                    continue
                rel = name[len(prefix):]
                target = safe_target(inst.game_dir, rel)
                if target is None:
                    continue
                if keep_changed is not None and target.exists():
                    before = keep_changed.get(rel)
                    try:
                        current = net.sha1_file(target)
                    except OSError:
                        current = ""
                    if before is None or current != before:
                        overrides[rel] = before or current
                        continue          # the player's own, or changed by them
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                try:
                    overrides[rel] = net.sha1_file(target)
                except OSError:
                    pass
    return {"files": files, "overrides": overrides}
