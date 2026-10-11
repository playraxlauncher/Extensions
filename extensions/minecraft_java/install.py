"""Downloading everything a version needs: client jar, libraries, natives and assets."""

from __future__ import annotations

import json
import logging
import os
import shutil
import zipfile
from pathlib import Path

from playrax.api import read_json, write_json

from . import net, versions as V

log = logging.getLogger("playrax.ext.minecraft_java")

LIBRARIES_URL = "https://libraries.minecraft.net/"
RESOURCES_URL = "https://resources.download.minecraft.net/"


def maven_path(name: str) -> str:
    """``group:artifact:version[:classifier][@ext]`` → relative repository path."""
    ext = "jar"
    if "@" in name:
        name, ext = name.split("@", 1)
    parts = name.split(":")
    if len(parts) < 3:
        raise ValueError(f"bad maven coordinate {name!r}")
    group, artifact, version = parts[0], parts[1], parts[2]
    classifier = f"-{parts[3]}" if len(parts) > 3 else ""
    return f"{group.replace('.', '/')}/{artifact}/{version}/{artifact}-{version}{classifier}.{ext}"


class LibrarySet:
    """Classpath entries, downloads and native archives for a resolved version."""

    def __init__(self) -> None:
        self.classpath: list[Path] = []
        self.jobs: list[net.Job] = []
        self.natives: list[tuple[Path, list[str]]] = []   # (jar, exclude prefixes)
        self.missing: list[str] = []                      # no download URL and not on disk


def libraries(merged: dict, features: dict | None = None) -> LibrarySet:
    out = LibrarySet()
    seen: set[Path] = set()

    def add(path: Path, url: str, sha1: str = "", size: int = 0, *, classpath: bool = True) -> None:
        if path in seen:
            return
        seen.add(path)
        if classpath:
            out.classpath.append(path)
        if url:
            out.jobs.append(net.Job(url, path, sha1 or "", int(size or 0)))
        elif not path.exists():
            out.missing.append(path.name)

    for lib in merged.get("libraries", []):
        if not V.allowed(lib, features):
            continue
        name = lib.get("name", "")
        downloads = lib.get("downloads") or {}
        artifact = downloads.get("artifact")
        natives_map = lib.get("natives") or {}
        if artifact:
            path = V.LIBRARIES_DIR / (artifact.get("path") or maven_path(name))
            add(path, artifact.get("url", ""), artifact.get("sha1", ""), artifact.get("size", 0))
        elif name and not natives_map:
            path = V.LIBRARIES_DIR / maven_path(name)
            base = lib.get("url") or LIBRARIES_URL
            add(path, base.rstrip("/") + "/" + maven_path(name), lib.get("sha1", ""), lib.get("size", 0))
        # Pre-1.19 natives: separate classifier jars that get extracted.
        if natives_map.get("linux"):
            classifier = natives_map["linux"].replace("${arch}", "64")
            info = (downloads.get("classifiers") or {}).get(classifier)
            if info:
                path = V.LIBRARIES_DIR / info["path"]
                add(path, info.get("url", ""), info.get("sha1", ""), info.get("size", 0), classpath=False)
            elif name:
                coord = f"{name}:{classifier}"
                path = V.LIBRARIES_DIR / maven_path(coord)
                base = lib.get("url") or LIBRARIES_URL
                add(path, base.rstrip("/") + "/" + maven_path(coord), classpath=False)
            else:
                continue
            exclude = list((lib.get("extract") or {}).get("exclude", []))
            out.natives.append((path, exclude))
        # 1.19+: natives-linux jars are ordinary classpath entries (LWJGL loads
        # them itself); extract them too so java.library.path works everywhere.
        elif ":natives-linux" in name and artifact:
            arch = V._os_arch()
            if ("arm64" in name or "aarch64" in name) != (arch == "arm64"):
                continue
            out.natives.append((V.LIBRARIES_DIR / artifact["path"], ["META-INF/"]))
    return out


def natives_dir(version_id: str) -> Path:
    """Per-version natives folder (1.x shared one folder, so LWJGL 2 and 3 clobbered each other)."""
    return V.NATIVES_DIR / version_id


def extract_natives(version_id: str, natives: list[tuple[Path, list[str]]]) -> Path:
    dest = natives_dir(version_id)
    stamp = dest / ".playrax-natives.json"
    wanted = sorted(str(p) for p, _ in natives)
    if dest.is_dir() and read_json(stamp, {}).get("jars") == wanted:
        return dest
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True, exist_ok=True)
    for jar, exclude in natives:
        try:
            with zipfile.ZipFile(jar) as zf:
                for info in zf.infolist():
                    name = info.filename
                    if info.is_dir() or any(name.startswith(e) for e in exclude):
                        continue
                    base = os.path.basename(name)
                    if not (base.endswith(".so") or ".so." in base):
                        continue
                    target = dest / base
                    with zf.open(info) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst)
        except (OSError, zipfile.BadZipFile) as exc:
            log.warning("could not extract natives from %s: %s", jar.name, exc)
    write_json(stamp, {"jars": wanted})
    return dest


def client_jar(merged: dict) -> Path:
    """The jar on the classpath: ``versions/<id>/<id>.jar`` (a copy of the vanilla jar for loaders).

    Modern Forge/NeoForge list ``${version_name}.jar`` in their ``ignoreList``,
    and Fabric/legacy Forge simply use it as the game jar, so this mirrors what
    Mojang's launcher does.
    """
    vid = merged["id"]
    return V.VERSIONS_DIR / vid / f"{merged.get('jar') or vid}.jar"


def merge_jars(target: Path, base: Path, mods: list[Path]) -> None:
    """Write ``target``: ``base`` with each of ``mods`` laid over it, the last one winning.

    This is what a "jar mod" is – Risugami's ModLoader, Better than
    Adventure!. The base's signature files are left out, or the JVM would
    refuse classes from two signers in one package. Every folder gets an
    entry of its own, because a jar only answers for a folder that has one,
    and games that list their own textures need that.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    seen: set[str] = set()
    folders: set[str] = set()
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:

        def add_folders(name: str) -> None:
            parts = name.split("/")[:-1]
            for i in range(1, len(parts) + 1):
                folder = "/".join(parts[:i]) + "/"
                if folder not in folders:
                    folders.add(folder)
                    out.writestr(zipfile.ZipInfo(folder), b"")

        sources = [(m, False) for m in reversed(mods)] + [(base, True)]
        for source, is_base in sources:
            with zipfile.ZipFile(source) as zf:
                for info in zf.infolist():
                    name = info.filename
                    if name in seen or info.is_dir():
                        continue
                    if is_base and name.upper().startswith("META-INF/"):
                        continue
                    seen.add(name)
                    add_folders(name)
                    out.writestr(info, zf.read(info))
    tmp.replace(target)


def _ensure_jarmods(merged: dict, root_jar: Path, target: Path, progress: net.Progress) -> Path:
    from . import extra_loaders as XL
    mods = merged.get("playraxJarMods") or []
    stamp = target.with_suffix(".built.json")
    wanted = {"base": root_jar.stat().st_size, "mods": mods}
    if target.is_file() and read_json(stamp, {}) == wanted:
        return target
    paths = [XL.fetch_jarmod(mod, progress) for mod in mods]
    progress.stage("Putting the jar mods in")
    merge_jars(target, root_jar, paths)
    write_json(stamp, wanted)
    return target


def ensure_agents(merged: dict, extra: list[dict], progress: net.Progress) -> list[Path]:
    """Download the Java agents a version (or an instance) asks for. Returns their jars."""
    from . import extra_loaders as XL
    out = []
    for agent in list(merged.get("playraxAgents") or []) + list(extra):
        path = V.LIBRARIES_DIR / maven_path(agent["name"])
        if not path.is_file():
            lib = XL.resolve_maven(agent["name"], [agent.get("url", "")])
            net.fetch(net.Job(lib["downloads"]["artifact"]["url"], path), progress, f"Downloading {path.name}")
        out.append(path)
    return out


def ensure_client_jar(merged: dict, progress: net.Progress) -> Path:
    root = merged.get("_root") or merged["id"]
    root_jar = V.VERSIONS_DIR / root / f"{root}.jar"
    if (merged.get("playraxBuild") or {}).get("kind") == "bta":
        from . import bta
        root_jar = bta.ensure_game_jar(merged, progress)
    else:
        client = (merged.get("downloads") or {}).get("client")
        if client is None:
            raise net.DownloadError(f"Minecraft {root} has no client download")
        net.fetch(net.Job(client["url"], root_jar, client.get("sha1", ""), client.get("size", 0)), progress,
                  f"Minecraft {merged.get('playraxGameVersion') or root}")
    target = client_jar(merged)
    if merged.get("playraxJarMods"):
        return _ensure_jarmods(merged, root_jar, target, progress)
    if target != root_jar and (not target.exists() or target.stat().st_size != root_jar.stat().st_size
                               or target.stat().st_mtime < root_jar.stat().st_mtime):
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            target.unlink(missing_ok=True)
            os.link(root_jar, target)
        except OSError:
            shutil.copy2(root_jar, target)
    return target


# ── assets ───────────────────────────────────────────────────────────────────
def asset_index(merged: dict) -> tuple[str, dict]:
    info = merged.get("assetIndex")
    if not info:
        return merged.get("assets", "legacy"), {"objects": {}}
    path = V.ASSETS_DIR / "indexes" / f"{info['id']}.json"
    job = net.Job(info["url"], path, info.get("sha1", ""), info.get("size", 0))
    if not job.satisfied():
        net.download(job)
    try:
        return info["id"], json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        path.unlink(missing_ok=True)
        net.download(job)
        return info["id"], json.loads(path.read_text(encoding="utf-8"))


def asset_jobs(index: dict) -> list[net.Job]:
    jobs = []
    for obj in index.get("objects", {}).values():
        h = obj["hash"]
        jobs.append(net.Job(RESOURCES_URL + h[:2] + "/" + h, V.ASSETS_DIR / "objects" / h[:2] / h, h,
                            int(obj.get("size", 0))))
    return jobs


def legacy_assets_dir(index_id: str, index: dict, game_dir: Path) -> Path | None:
    """Old versions read assets from a plain file tree instead of the object store."""
    if index.get("map_to_resources"):
        target = game_dir / "resources"
    elif index.get("virtual"):
        target = V.ASSETS_DIR / "virtual" / index_id
    else:
        return None
    for rel, obj in index.get("objects", {}).items():
        h = obj["hash"]
        src = V.ASSETS_DIR / "objects" / h[:2] / h
        dst = target / rel
        if dst.exists() or not src.exists():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)
    return target


def logging_config(merged: dict) -> tuple[str, Path] | None:
    client = ((merged.get("logging") or {}).get("client") or {})
    info = client.get("file")
    if not info or not client.get("argument"):
        return None
    path = V.ASSETS_DIR / "log_configs" / info["id"]
    job = net.Job(info["url"], path, info.get("sha1", ""), info.get("size", 0))
    if not job.satisfied():
        try:
            net.download(job)
        except net.DownloadError as exc:
            log.warning("logging config: %s", exc)
            return None
    return client["argument"], path


def install_version(version_id: str, progress: net.Progress, *, features: dict | None = None,
                    workers: int = 8, verify: bool = False) -> dict:
    """Make sure every file of an installed/vanilla version is present. Returns the merged JSON."""
    V.ensure_dirs()
    progress.stage("Reading version information")
    merged = V.resolve(version_id)
    ensure_client_jar(merged, progress)
    libs = libraries(merged, features)
    net.download_many(libs.jobs, progress, "Libraries", workers=workers, verify=verify)
    if libs.missing:
        raise net.DownloadError("Missing libraries (reinstall the mod loader): " + ", ".join(libs.missing[:5]))
    progress.stage("Native libraries")
    extract_natives(version_id, libs.natives)
    progress.stage("Asset index")
    _, index = asset_index(merged)
    net.download_many(asset_jobs(index), progress, "Assets", workers=max(workers, 12), verify=verify)
    logging_config(merged)
    return merged
