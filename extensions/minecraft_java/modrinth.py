"""Modrinth API: search, install with dependencies, update checks and ``.mrpack`` import."""

from __future__ import annotations

import json
import logging
import shutil
import zipfile
from pathlib import Path, PurePosixPath

from . import content as C, net
from .instances import Instance

log = logging.getLogger("playrax.ext.minecraft_java")

API = "https://api.modrinth.com/v2"
SORTS = (("relevance", "Relevance"), ("downloads", "Downloads"), ("follows", "Followers"),
         ("newest", "Newest"), ("updated", "Recently updated"))


def modrinth_loaders(loader: str) -> list[str]:
    """Loader tags to accept for an instance loader (Quilt also runs Fabric mods)."""
    return {"quilt": ["quilt", "fabric"], "none": []}.get(loader, [loader])


def search(query: str, kind: C.Kind, *, mc: str = "", loader: str = "", category: str = "",
           sort: str = "relevance", offset: int = 0, limit: int = 30) -> dict:
    facets = [[f"project_type:{kind.key}"]]
    if mc:
        facets.append([f"versions:{mc}"])
    if kind.uses_loader and loader and loader != "none":
        facets.append([f"categories:{l}" for l in modrinth_loaders(loader)])
    if category:
        facets.append([f"categories:{category}"])
    return net.get_json(f"{API}/search", params={"query": query, "facets": json.dumps(facets), "index": sort,
                                                 "offset": offset, "limit": limit})


_categories: dict[str, list[tuple[str, str]]] = {}


def categories(kind: C.Kind) -> list[tuple[str, str]]:
    if kind.key not in _categories:
        try:
            data = net.get_json(f"{API}/tag/category")
        except net.DownloadError:
            return []
        items = sorted({(c["name"], c["name"].replace("-", " ").title()) for c in data
                        if c.get("project_type") == kind.key and c.get("header") != "resolutions"},
                       key=lambda x: x[1])
        _categories[kind.key] = items
    return _categories[kind.key]


def project(pid: str) -> dict:
    return net.get_json(f"{API}/project/{pid}")


def project_versions(pid: str, *, mc: str = "", loaders: list[str] | None = None) -> list[dict]:
    params = {}
    if mc:
        params["game_versions"] = json.dumps([mc])
    if loaders:
        params["loaders"] = json.dumps(loaders)
    return net.get_json(f"{API}/project/{pid}/version", params=params)


def primary_file(version: dict) -> dict | None:
    files = version.get("files") or []
    return next((f for f in files if f.get("primary")), files[0] if files else None)


def compatible_versions(pid: str, kind: C.Kind, inst: Instance) -> list[dict]:
    loader = inst.loader[0]
    loaders = modrinth_loaders(loader) if kind.uses_loader else None
    return project_versions(pid, mc=inst.mc_version, loaders=loaders or None)


def installed_projects(inst: Instance, kind: C.Kind) -> dict[str, Path]:
    """``project_id → file`` for content that came from Modrinth."""
    folder = inst.game_dir / kind.folder
    out = {}
    for p in C.list_files(folder, kind):
        stem = C.base_name(p.name).rsplit(".", 1)[0]
        pid = ((C.read_index(folder, stem).get("update") or {}).get("modrinth") or {}).get("mod-id")
        if pid:
            out[pid] = p
    return out


def install(inst: Instance, kind: C.Kind, version: dict, progress: net.Progress, *,
            with_dependencies: bool = True, project_info: dict | None = None) -> list[str]:
    """Download ``version`` (and its required dependencies) into the instance. Returns titles."""
    folder = inst.game_dir / kind.folder
    folder.mkdir(parents=True, exist_ok=True)
    installed = installed_projects(inst, kind)
    done: list[str] = []
    queue: list[tuple[dict, dict | None]] = [(version, project_info)]
    visited: set[str] = set()
    while queue:
        progress.check()
        ver, proj = queue.pop(0)
        pid = ver.get("project_id", "")
        if pid in visited:
            continue
        visited.add(pid)
        if proj is None:
            try:
                proj = project(pid)
            except net.DownloadError:
                proj = {}
        title = proj.get("title") or ver.get("name") or pid
        file = primary_file(ver)
        if file is None:
            raise net.DownloadError(f"{title} has no downloadable file")
        progress.stage(f"Downloading {title}", 1)
        dest = folder / file["filename"]
        old = installed.get(pid)
        net.download(net.Job(file["url"], dest, (file.get("hashes") or {}).get("sha1", ""), file.get("size", 0)),
                     progress.cancel)
        if old is not None and old.resolve() != dest.resolve():
            if old.is_dir():
                shutil.rmtree(old, ignore_errors=True)
            else:
                old.unlink(missing_ok=True)
            C.remove_index(folder, old.name)
        C.write_index(folder, dest.name, name=title, version=ver.get("version_number", ""), project_id=pid,
                      version_id=ver.get("id", ""), url=file["url"],
                      sha1=(file.get("hashes") or {}).get("sha1", ""), icon_url=proj.get("icon_url") or "")
        if proj.get("icon_url"):
            try:
                net.download(net.Job(proj["icon_url"], C.index_dir(folder) / f"{dest.stem}.icon.png"))
            except net.DownloadError:
                pass
        done.append(title)
        progress.step()
        if not with_dependencies or kind.key != "mod":
            continue
        for dep in ver.get("dependencies") or []:
            if dep.get("dependency_type") != "required":
                continue
            dep_pid = dep.get("project_id") or ""
            if dep_pid and (dep_pid in installed or dep_pid in visited):
                continue
            try:
                if dep.get("version_id"):
                    dep_ver = net.get_json(f"{API}/version/{dep['version_id']}")
                else:
                    options = compatible_versions(dep_pid, kind, inst)
                    if not options:
                        log.warning("no compatible version of dependency %s", dep_pid)
                        continue
                    dep_ver = options[0]
                if dep_ver.get("project_id") in installed:
                    continue
                queue.append((dep_ver, None))
            except net.DownloadError as exc:
                log.warning("dependency %s: %s", dep_pid, exc)
    return done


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
    if kind.uses_loader and inst.loader[0] != "none":
        body["loaders"] = modrinth_loaders(inst.loader[0])
    data = net.get_json(f"{API}/version_files/update", method="POST", json_body=body) or {}
    out = []
    for h, ver in data.items():
        p = hashes.get(h)
        f = primary_file(ver) if ver else None
        if p is not None and f and (f.get("hashes") or {}).get("sha1") != h:
            out.append((p, ver))
    return out


# ── modpacks ─────────────────────────────────────────────────────────────────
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


def _safe_target(root: Path, rel: str) -> Path | None:
    rel_path = PurePosixPath(rel)
    if rel_path.is_absolute() or ".." in rel_path.parts:
        return None
    return root / Path(*rel_path.parts)


def install_mrpack_files(path: Path, inst: Instance, progress: net.Progress, workers: int = 8) -> None:
    """Download a modpack's files and copy its overrides into the instance."""
    index = read_mrpack(path)
    jobs = []
    for f in index.get("files", []):
        if (f.get("env") or {}).get("client") == "unsupported":
            continue
        target = _safe_target(inst.game_dir, f.get("path", ""))
        urls = f.get("downloads") or []
        if target is None or not urls:
            continue
        jobs.append(net.Job(urls[0], target, (f.get("hashes") or {}).get("sha1", ""), int(f.get("fileSize", 0))))
    net.download_many(jobs, progress, "Modpack files", workers=workers)
    progress.stage("Copying modpack overrides")
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            name = info.filename
            for prefix in ("overrides/", "client-overrides/"):
                if name.startswith(prefix) and not info.is_dir():
                    target = _safe_target(inst.game_dir, name[len(prefix):])
                    if target is None:
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst)
    inst.set("modpack", {"name": index.get("name", ""), "version": index.get("versionId", ""),
                         "source": "mrpack"})
