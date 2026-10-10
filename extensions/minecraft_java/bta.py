"""Better than Adventure! – Beta 1.7.3 carried on as a game of its own.

BTA is not a mod loader and not a Minecraft version, and nothing about the
other loaders applies to it:

* It is a *jar mod*: its client is laid over Mojang's Beta 1.7.3 jar, with
  BTA's classes winning – the way MultiMC and Prism install it. Mojang's jar
  is still needed underneath.
* Its builds come from BTA's own server in three channels – ``release``,
  ``prerelease`` and ``nightly`` – each with a ``versions.json``.
* Each build ships a MultiMC/Prism instance pack (``bta.<v>.mmc.zip``), and
  that pack, not the build's ``manifest.json`` (which still describes a
  launchwrapper and Java 8 that 7.x and 8.x do not use), is the
  authoritative recipe: libraries, LWJGL 3, Java 17 and the arguments.
* Mods need *BTA Babric*, Turnip Labs' fork of Fabric Loader built for one
  BTA version at a time, published as instance packs on GitHub. Mods for
  ordinary Babric or Fabric do not work. On Modrinth they carry the
  ``bta-babric`` loader tag.

An instance records ``{"type": "bta", "bta": {"channel", "version",
"babric"}}``; the version JSONs written here are ``bta-<version>`` (the
game) and ``bta-<version>-babric-<loader>`` (with the loader on top).
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import time
import zipfile
from pathlib import Path

from playrax.api import read_json, write_json

from . import install as I, net, versions as V

log = logging.getLogger("playrax.ext.minecraft_java")

DOWNLOADS = "https://downloads.betterthanadventure.net/bta-client"
CHANNELS = ("release", "prerelease", "nightly")
CHANNEL_NAMES = {"release": "Releases", "prerelease": "Pre-releases", "nightly": "Nightly builds"}
BABRIC_REPO = "https://api.github.com/repos/Turnip-Labs/bta-fabric-instance-repo/releases"
VANILLA = "b1.7.3"
MODRINTH_LOADER = "bta-babric"
CACHE = V.CACHE_DIR / "bta"
INDEX_TTL = 3600
LEGACY_BEFORE = (7, 1)          # older builds have no instance pack; they are offered, with a warning

JAVA_COMPONENTS = {8: "jre-legacy", 17: "java-runtime-gamma", 21: "java-runtime-delta", 25: "java-runtime-epsilon"}

# LWJGL 3.3.3 for builds that come without a pack (the version 7.x packs use).
_LWJGL3 = ("lwjgl", "lwjgl-glfw", "lwjgl-openal", "lwjgl-opengl", "lwjgl-stb", "lwjgl-tinyfd",
           "lwjgl-jemalloc", "lwjgl-freetype")


# ── what exists ──────────────────────────────────────────────────────────────
def _cached_json(url: str, name: str, ttl: float = INDEX_TTL, *, force: bool = False):
    path = CACHE / name
    cached = read_json(path, None)
    if isinstance(cached, dict) and not force and time.time() - cached.get("_fetched", 0) < ttl:
        return cached.get("data")
    try:
        data = net.get_json(url, headers={"Accept": "application/vnd.github+json"} if "github" in url else None)
    except net.DownloadError:
        if isinstance(cached, dict):
            return cached.get("data")
        raise
    write_json(path, {"_fetched": time.time(), "data": data}, indent=None)
    return data


def version_tuple(version: str) -> tuple[int, ...]:
    """``v8.0.1`` → (8, 0, 1); ``v7.3_04`` → (7, 3, 4); nightlies (dates) → their numbers."""
    return tuple(int(x) for x in re.findall(r"\d+", version)[:4]) or (0,)


def is_legacy(channel: str, version: str) -> bool:
    if channel == "nightly":
        return False
    return version_tuple(version)[:2] < LEGACY_BEFORE


def versions(channel: str = "release", *, force: bool = False) -> tuple[list[str], str]:
    """``(versions newest first, the channel's default)``."""
    data = _cached_json(f"{DOWNLOADS}/{channel}/versions.json", f"{channel}.json", force=force) or {}
    found = [str(v) for v in data.get("versions", [])]
    if channel == "nightly":
        found.sort(reverse=True)
    else:
        found.sort(key=version_tuple, reverse=True)
    return found, str(data.get("default") or (found[0] if found else ""))


def babric_builds(*, force: bool = False) -> dict[str, dict]:
    """``{bta version: release}`` for every BTA Babric build Turnip Labs has published."""
    out: dict[str, dict] = {}
    try:
        releases = _cached_json(f"{BABRIC_REPO}?per_page=100", "babric.json", force=force) or []
    except net.DownloadError:
        return out
    for rel in releases:
        tag = str(rel.get("tag_name") or "")
        assets = [a for a in rel.get("assets") or []
                  if re.match(r"^bta_(fabric|babric)_instance_.*\.zip$", a.get("name", ""))
                  and "_old_" not in a.get("name", "")]
        if tag and assets:
            out[tag] = {"tag": tag, "url": assets[0]["browser_download_url"],
                        "size": int(assets[0].get("size") or 0), "published": rel.get("published_at", "")}
    return out


def babric_available(version: str) -> bool:
    try:
        return version in babric_builds()
    except Exception:
        return False


# ── version ids ──────────────────────────────────────────────────────────────
def game_id(version: str) -> str:
    return f"bta-{version}"


def describe(cfg: dict) -> str:
    b = cfg.get("bta") or {}
    text = f"BTA {b.get('version', '?')}"
    if b.get("channel") and b.get("channel") != "release":
        text += f" ({b['channel']})"
    if b.get("babric"):
        text += " · Babric"
    return text


# ── installing ───────────────────────────────────────────────────────────────
def _pack_path(channel: str, version: str) -> Path:
    return CACHE / "packs" / channel / f"bta.{version}.mmc.zip"


def _download_pack(channel: str, version: str, progress: net.Progress) -> Path | None:
    """The build's MultiMC/Prism pack, or ``None`` when that build has none."""
    dest = _pack_path(channel, version)
    if dest.is_file() and zipfile.is_zipfile(dest):
        return dest
    for name in (f"bta.{version}.mmc.zip", "instance.zip"):
        url = f"{DOWNLOADS}/{channel}/{version}/{name}"
        try:
            net.fetch(net.Job(url, dest), progress, f"Downloading Better than Adventure! {version}")
        except net.DownloadError as exc:
            log.info("no BTA pack at %s: %s", url, exc)
            dest.unlink(missing_ok=True)
            continue
        if zipfile.is_zipfile(dest):
            return dest
        dest.unlink(missing_ok=True)
    return None


def _read_pack(path: Path) -> dict:
    """``{patch uid: patch json}`` plus ``_files`` (every member) from an MMC pack."""
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        out: dict = {"_files": names}
        prefix = ""
        mmc = next((n for n in names if n.endswith("mmc-pack.json")), None)
        if mmc:
            prefix = mmc[: -len("mmc-pack.json")]
            out["_components"] = json.loads(zf.read(mmc)).get("components", [])
        for n in names:
            if n.startswith(prefix + "patches/") and n.endswith(".json"):
                try:
                    data = json.loads(zf.read(n))
                except ValueError:
                    continue
                out[data.get("uid") or Path(n).stem] = data
        out["_prefix"] = prefix
    return out


def _library_from_mmc(lib: dict, pack: Path | None, prefix: str, progress: net.Progress) -> dict | None:
    """A MultiMC library entry as one the rest of the extension understands.

    ``MMC-hint: local`` libraries live inside the pack (BTA Babric's loader
    does); they are copied into the shared library folder.
    """
    lib = dict(lib)
    name = lib.get("name", "")
    if not name:
        return None
    if lib.get("MMC-hint") == "local":
        path = V.LIBRARIES_DIR / I.maven_path(name)
        if not path.exists() and pack is not None:
            parts = name.split(":")
            filename = f"{parts[1]}-{parts[2]}.jar"
            with zipfile.ZipFile(pack) as zf:
                member = next((n for n in zf.namelist()
                               if n.startswith(prefix + "libraries/") and n.endswith("/" + filename)
                               or n == prefix + "libraries/" + filename), None)
                if member is None:
                    raise net.DownloadError(f"The BTA pack is missing its own {filename}")
                path.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member) as src, open(path, "wb") as dst:
                    shutil.copyfileobj(src, dst)
        lib.pop("url", None)
        lib.pop("downloads", None)
        lib.pop("MMC-hint", None)
        return lib
    art = (lib.get("downloads") or {}).get("artifact")
    if art and not art.get("path"):
        art["path"] = I.maven_path(name)
    return lib


def _jar_major(jar: Path) -> int:
    """The Java a jar was compiled for, from its main class's file version."""
    try:
        with zipfile.ZipFile(jar) as zf:
            for member in ("net/minecraft/client/Minecraft.class", "net/minecraft/client/main/Main.class"):
                try:
                    head = zf.read(member)[:8]
                except KeyError:
                    continue
                return max(8, int.from_bytes(head[6:8], "big") - 44)
    except (OSError, zipfile.BadZipFile):
        pass
    return 17


def _has_lwjgl3(jar: Path) -> bool:
    try:
        with zipfile.ZipFile(jar) as zf:
            return "org/lwjgl/glfw/GLFW.class" in set(zf.namelist())
    except (OSError, zipfile.BadZipFile):
        return True


def _lwjgl3_libraries() -> list[dict]:
    out = []
    for module in _LWJGL3:
        for classifier in ("", ":natives-linux"):
            out.append({"name": f"org.lwjgl:{module}:3.3.3{classifier}", "url": I.LIBRARIES_URL})
    return out


def _vanilla_client() -> dict:
    data = V.ensure_vanilla_json(VANILLA)
    return (data.get("downloads") or {}).get("client") or {}


def ensure_game_jar(merged: dict, progress: net.Progress) -> Path:
    """Mojang's Beta 1.7.3 with BTA laid over it, built once per build.

    BTA's classes win; Mojang's signature files are left out, or the JVM
    would refuse classes from two signers in one package.
    """
    build = merged.get("playraxBuild") or {}
    root = merged.get("_root") or merged["id"]
    target = V.VERSIONS_DIR / root / f"{root}.jar"
    stamp = target.with_suffix(".built.json")
    wanted = {"vanilla": build.get("vanilla", {}).get("sha1", ""), "mods": build.get("jarmods", []), "format": 2}
    if target.is_file() and read_json(stamp, {}) == wanted:
        return target
    vanilla_info = build.get("vanilla") or _vanilla_client()
    vanilla = V.VERSIONS_DIR / VANILLA / f"{VANILLA}.jar"
    net.fetch(net.Job(vanilla_info["url"], vanilla, vanilla_info.get("sha1", ""), vanilla_info.get("size", 0)),
              progress, "Minecraft Beta 1.7.3")
    mods = []
    for mod in build.get("jarmods", []):
        path = CACHE / "jarmods" / mod["file"]
        if mod.get("url"):
            net.fetch(net.Job(mod["url"], path, mod.get("sha1", ""), int(mod.get("size") or 0)), progress,
                      f"Downloading Better than Adventure! {build.get('version', '')}")
        elif not path.exists():
            raise net.DownloadError("Better than Adventure!'s own jar is missing – reinstall this instance.")
        mods.append(path)
    progress.stage("Putting Better than Adventure! together")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    seen: set[str] = set()
    folders: set[str] = set()
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:

        def add_folders(name: str) -> None:
            # BTA lists folders inside its jar to find textures, and a jar
            # only answers for a folder that has an entry of its own.
            parts = name.split("/")[:-1]
            for i in range(1, len(parts) + 1):
                folder = "/".join(parts[:i]) + "/"
                if folder not in folders:
                    folders.add(folder)
                    out.writestr(zipfile.ZipInfo(folder), b"")

        for source in reversed(mods):             # last listed wins, like MultiMC
            with zipfile.ZipFile(source) as zf:
                for info in zf.infolist():
                    if info.filename in seen or info.is_dir():
                        continue
                    seen.add(info.filename)
                    add_folders(info.filename)
                    out.writestr(info, zf.read(info))
        with zipfile.ZipFile(vanilla) as zf:
            for info in zf.infolist():
                name = info.filename
                if name in seen or info.is_dir() or name.upper().startswith("META-INF/"):
                    continue
                seen.add(name)
                add_folders(name)
                out.writestr(info, zf.read(info))
    tmp.replace(target)
    write_json(stamp, wanted)
    return target


def install(channel: str, version: str, progress: net.Progress) -> str:
    """Write the version JSON for one BTA build (the game itself). Returns its id."""
    V.ensure_dirs()
    vid = game_id(version)
    if V.is_installed(vid):
        return vid
    progress.stage(f"Reading Better than Adventure! {version}")
    vanilla = V.ensure_vanilla_json(VANILLA)
    pack = _download_pack(channel, version, progress)
    libraries: list[dict] = []
    jarmods: list[dict] = []
    main_class = "net.minecraft.client.Minecraft"
    arguments = "--username ${auth_player_name} --session ${auth_session} --gameDir ${game_directory} " \
                "--uuid ${auth_uuid}"
    java_major = 17
    asset_index = vanilla.get("assetIndex")
    if pack is not None:
        parts = _read_pack(pack)
        prefix = parts.get("_prefix", "")
        for uid in ("org.lwjgl", "org.lwjgl3", "net.minecraft"):
            for lib in (parts.get(uid) or {}).get("libraries", []):
                converted = _library_from_mmc(lib, pack, prefix, progress)
                if converted:
                    libraries.append(converted)
        mc = parts.get("net.minecraft") or {}
        main_class = mc.get("mainClass") or main_class
        arguments = mc.get("minecraftArguments") or arguments
        majors = mc.get("compatibleJavaMajors") or []
        if majors:
            java_major = int(sorted(majors)[0])
        asset_index = mc.get("assetIndex") or asset_index
        jar_patch = next((p for k, p in parts.items() if isinstance(p, dict) and p.get("jarMods")), {})
        for mod in jar_patch.get("jarMods", []):
            art = (mod.get("downloads") or {}).get("artifact")
            if art:
                jarmods.append({"file": f"{version}-{Path(art['url']).name}", "url": art["url"],
                                "sha1": art.get("sha1", ""), "size": art.get("size", 0)})
                continue
            filename = mod.get("MMC-filename") or ""
            member = next((n for n in parts["_files"] if n == f"{prefix}jarmods/{filename}"), None)
            if member is None:
                raise net.DownloadError(f"The Better than Adventure! {version} pack has no {filename}")
            dest = CACHE / "jarmods" / f"{version}-{filename}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(pack) as zf, zf.open(member) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
            jarmods.append({"file": dest.name})
    else:
        # Older builds: only the client jar. What it needs is read off the jar.
        url = f"{DOWNLOADS}/{channel}/{version}/client.jar"
        dest = CACHE / "jarmods" / f"{version}-client.jar"
        net.fetch(net.Job(url, dest), progress, f"Downloading Better than Adventure! {version}")
        jarmods.append({"file": dest.name, "url": url})
        java_major = _jar_major(dest)
        if _has_lwjgl3(dest):
            libraries += _lwjgl3_libraries()
        else:
            libraries += [lib for lib in vanilla.get("libraries", [])
                          if not str(lib.get("name", "")).startswith(("net.minecraft:launchwrapper",
                                                                      "org.ow2.asm:asm-all",
                                                                      "net.sf.jopt-simple"))]
            arguments = "${auth_player_name} ${auth_session} --gameDir ${game_directory}"
    data = {
        "id": vid, "type": "old_beta", "mainClass": main_class, "minecraftArguments": arguments,
        "libraries": libraries, "assetIndex": asset_index, "assets": vanilla.get("assets", "pre-1.6"),
        "javaVersion": {"majorVersion": java_major,
                        "component": JAVA_COMPONENTS.get(java_major, "java-runtime-gamma")},
        "releaseTime": vanilla.get("releaseTime", ""),
        "playraxGameVersion": VANILLA,
        "playraxLoader": {"loader": "bta", "version": version, "channel": channel},
        "playraxBuild": {"kind": "bta", "version": version, "channel": channel,
                         "vanilla": (vanilla.get("downloads") or {}).get("client") or {}, "jarmods": jarmods},
    }
    write_json(V.version_json_path(vid), data)
    return vid


def install_babric(version: str, base_id: str, progress: net.Progress, mods_dir: Path | None = None) -> str:
    """BTA Babric for this build on top of ``base_id``. Returns the new version id.

    The loader's starter mods (Mod Menu and HalpLibe, which most BTA mods
    need) are copied into ``mods_dir`` when they are not there yet.
    """
    builds = babric_builds()
    build = builds.get(version)
    if build is None:
        raise net.DownloadError(f"Turnip Labs has not published BTA Babric for {version} – "
                                "mods are only possible on the builds it supports.")
    pack = CACHE / "babric" / Path(build["url"]).name
    net.fetch(net.Job(build["url"], pack, "", build.get("size", 0)), progress, f"Downloading BTA Babric for {version}")
    parts = _read_pack(pack)
    prefix = parts.get("_prefix", "")
    loader = parts.get("net.fabricmc.fabric-loader") or {}
    if not loader:
        raise net.DownloadError("The BTA Babric pack has no loader in it")
    libraries = [lib for lib in (_library_from_mmc(entry, pack, prefix, progress)
                                 for entry in loader.get("libraries", [])) if lib]
    loader_version = str(loader.get("version") or build["tag"])
    vid = f"{base_id}-babric-{loader_version}"
    data = {
        "id": vid, "inheritsFrom": base_id, "type": "old_beta",
        "mainClass": loader.get("mainClass") or "net.fabricmc.loader.impl.launch.knot.KnotClient",
        "libraries": libraries,
        "playraxLoader": {"loader": "bta", "version": version, "babric": loader_version,
                          "channel": (V.declared_loader(base_id) or {}).get("channel", "release")},
    }
    write_json(V.version_json_path(vid), data)
    if mods_dir is not None:
        mods_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(pack) as zf:
            for member in zf.namelist():
                rel = member[len(prefix):] if member.startswith(prefix) else member
                if re.match(r"^(\.?minecraft)/mods/[^/]+\.jar$", rel):
                    target = mods_dir / Path(rel).name
                    stem = Path(rel).name.split("-")[0].lower()
                    if any(p.name.lower().startswith(stem) for p in mods_dir.iterdir()):
                        continue
                    with zf.open(member) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst)
    return vid


def install_full(channel: str, version: str, babric: bool, progress: net.Progress,
                 mods_dir: Path | None = None) -> str:
    base = install(channel, version, progress)
    return install_babric(version, base, progress, mods_dir) if babric else base


def ensure_installed(inst, progress: net.Progress) -> None:
    """Re-create an instance's BTA version JSONs if they were cleaned away."""
    b = inst.config.get("bta") or {}
    if not b.get("version") or V.is_installed(inst.version):
        return
    vid = install_full(b.get("channel", "release"), b["version"], bool(b.get("babric")), progress,
                       inst.game_dir / "mods")
    if vid != inst.version:
        inst.set("version", vid)
