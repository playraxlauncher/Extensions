"""The old and unusual loaders: LiteLoader, Rift, Risugami's ModLoader and NilLoader.

All four are abandoned or nearly so, and each works differently:

* **LiteLoader** (Mumfrey, Minecraft 1.5.2–1.12.2) is a launchwrapper
  tweaker. Its own ``versions.json`` lists every build – releases on
  ``dl.liteloader.com``, later ones as snapshots in Mumfrey's Maven
  repository – with the libraries each needs. Mods are ``.litemod`` files in
  ``mods``.
* **Rift** (DimensionalDevelopment, Minecraft 1.13) is a launchwrapper
  tweaker too. Its builds are GitHub releases; the patched Mixin it was built
  against lived on a Maven server that is gone, so SpongePowered's 0.7.11
  snapshot – the version it patched – is used instead.
* **Risugami's ModLoader** (alpha 1.1 to 1.6.2) is a *jar mod*: its classes
  are laid into Minecraft's own jar. Nobody hosts it any more except
  MCArchive, which keeps a SHA-256 of every file – some there directly,
  some as MediaFire pages – so every download is checked against it.
* **NilLoader** (unascribed) is a Java agent and patches any version, alone
  or on top of any other loader. Alone it reads ``mods``; layered on another
  loader it reads ``nilmods``.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
import xml.etree.ElementTree as ET

from playrax.api import write_json
from playrax.api.run import version_key

from . import install as I, net, versions as V

log = logging.getLogger("playrax.ext.minecraft_java")

MOJANG = "https://libraries.minecraft.net/"
MAVEN_CENTRAL = "https://repo1.maven.org/maven2/"
SPONGE = "https://repo.spongepowered.org/maven/"
LITELOADER_REPO = "https://repo.liteloader.com/"

LITELOADER_INDEX = "https://dl.liteloader.com/versions/versions.json"
LITELOADER_TWEAKER = "com.mumfrey.liteloader.launch.LiteLoaderTweaker"
RIFT_RELEASES = "https://api.github.com/repos/DimensionalDevelopment/Rift/releases?per_page=100"
RIFT_DOWNLOAD = "https://github.com/DimensionalDevelopment/Rift/releases/download/v{v}/Rift-{v}.jar"
RIFT_TWEAKER = "org.dimdev.riftloader.launch.RiftLoaderClientTweaker"
# Every Rift release is for 1.13 except the last, which was rebuilt against
# 1.13.2 (worked out from the obfuscated names in each build's refmap – the
# release notes do not say).
RIFT_FOR = {"1.0.4-106": "1.13.2"}
RIFT_MINECRAFT = ("1.13", "1.13.2")
MODLOADER_INDEX = "https://mcarchive.net/api/v1/mods/by_slug/modloader"
NILLOADER_REPO = "https://repo.sleeping.town/"
NILLOADER_METADATA = NILLOADER_REPO + "com/unascribed/nilloader/maven-metadata.xml"

LAUNCHWRAPPER_MAIN = "net.minecraft.launchwrapper.Launch"
LEGACY_MAIN = "org.playrax.legacy.LegacyLaunch"
LEGACY_JAR = __import__("pathlib").Path(__file__).parent / "assets" / "legacy" / "playrax-legacy-launch.jar"
EXTRA_LOADERS = ("liteloader", "rift", "modloader", "nilloader")

_cache: dict[str, tuple[float, object]] = {}


def _cached(key: str, fetch, ttl: float = 3600):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    value = fetch()
    _cache[key] = (time.time(), value)
    return value


# ── Maven, with snapshots ────────────────────────────────────────────────────
def _exists(url: str) -> bool:
    try:
        r = net.session().head(url, allow_redirects=True, timeout=20)
        return r.status_code == 200
    except Exception:
        return False


def resolve_maven(name: str, repos: list[str]) -> dict:
    """A library entry with an exact download for ``name``, from the first repository that has it.

    ``-SNAPSHOT`` versions are resolved through the repository's metadata to
    the timestamped file actually stored there; the jar is kept under the
    plain snapshot name locally.
    """
    group, artifact, version = name.split(":")[:3]
    folder = f"{group.replace('.', '/')}/{artifact}/{version}/"
    for repo in dict.fromkeys(r.rstrip("/") + "/" for r in repos if r):
        filename = f"{artifact}-{version}.jar"
        if version.endswith("-SNAPSHOT"):
            try:
                root = ET.fromstring(net.get_text(repo + folder + "maven-metadata.xml", timeout=20))
            except (net.DownloadError, ET.ParseError):
                continue
            value = None
            for sv in root.findall("./versioning/snapshotVersions/snapshotVersion"):
                if not (sv.findtext("classifier") or "") and sv.findtext("extension") == "jar":
                    value = sv.findtext("value")
            if value is None:
                stamp = root.findtext("./versioning/snapshot/timestamp")
                build = root.findtext("./versioning/snapshot/buildNumber")
                if stamp and build:
                    value = f"{version[: -len('-SNAPSHOT')]}-{stamp}-{build}"
            if not value:
                continue
            filename = f"{artifact}-{value}.jar"
        url = repo + folder + filename
        if _exists(url):
            return {"name": name, "downloads": {"artifact": {"path": I.maven_path(name), "url": url}}}
    raise net.DownloadError(f"{name} is no longer in any of the repositories that used to have it")


def _child(version_id: str, mc: str, loader: str, loader_version: str, **extra) -> str:
    data = {"id": version_id, "inheritsFrom": mc, "type": "release",
            "playraxLoader": {"loader": loader, "version": loader_version}, **extra}
    write_json(V.version_json_path(version_id), data)
    return version_id


def _tweaker_arguments(mc: str, tweaker: str) -> dict:
    """What a child version needs to start ``mc`` through launchwrapper with ``tweaker``."""
    vanilla = V.ensure_vanilla_json(mc)
    if vanilla.get("minecraftArguments"):
        return {"mainClass": LAUNCHWRAPPER_MAIN,
                "minecraftArguments": f"{vanilla['minecraftArguments']} --tweakClass {tweaker}"}
    return {"mainClass": LAUNCHWRAPPER_MAIN, "arguments": {"game": ["--tweakClass", tweaker], "jvm": []}}


# ── LiteLoader ───────────────────────────────────────────────────────────────
def _liteloader_index() -> dict:
    return _cached("liteloader", lambda: net.get_json(LITELOADER_INDEX).get("versions", {}))


def _liteloader_builds(mc: str) -> list[dict]:
    entry = _liteloader_index().get(mc) or {}
    builds: dict[str, dict] = {}
    for section, snapshot in (("artefacts", False), ("snapshots", True)):
        for key, build in ((entry.get(section) or {}).get("com.mumfrey:liteloader") or {}).items():
            if isinstance(build, dict) and build.get("version") and build["version"] not in builds:
                builds[build["version"]] = {**build, "_snapshot": snapshot,
                                            "_extra": (entry.get(section) or {}).get("libraries") or []}
    # Releases before snapshots, newest first in each.
    return sorted(builds.values(), key=lambda b: (b["_snapshot"], -int(b.get("timestamp") or 0)))


def liteloader_versions(mc: str) -> list[str]:
    try:
        return [b["version"] for b in _liteloader_builds(mc)]
    except net.DownloadError:
        return []


def install_liteloader(mc: str, version: str) -> str:
    entry = _liteloader_index().get(mc) or {}
    build = next((b for b in _liteloader_builds(mc) if b["version"] == version), None)
    if build is None:
        raise net.DownloadError(f"LiteLoader {version} does not exist for Minecraft {mc}")
    repo = ((entry.get("repo") or {}).get("url") or "https://dl.liteloader.com/versions/").replace("http://", "https://")
    name = f"com.mumfrey:liteloader:{version}"
    if build["_snapshot"] or version.endswith("-SNAPSHOT"):
        jar = resolve_maven(name, [repo, "https://repo.mumfrey.com/content/repositories/snapshots/"])
    else:
        jar = {"name": name, "downloads": {"artifact": {
            "path": I.maven_path(name), "url": f"{repo}com/mumfrey/liteloader/{mc}/{build['file']}"}}}
    libraries = [jar]
    seen = set()
    for lib in list(build.get("libraries") or []) + list(build["_extra"]):
        lname = lib.get("name", "")
        if not lname or lname in seen:
            continue
        seen.add(lname)
        repos = [lib.get("url", ""), MOJANG, LITELOADER_REPO, MAVEN_CENTRAL, SPONGE]
        libraries.append(resolve_maven(lname, repos))
    tweaker = build.get("tweakClass") or LITELOADER_TWEAKER
    return _child(f"liteloader-{version}-{mc}", mc, "liteloader", version, libraries=libraries,
                  **_tweaker_arguments(mc, tweaker))


# ── Rift ─────────────────────────────────────────────────────────────────────
def _rift_releases() -> list[str]:
    def fetch():
        data = net.get_json(RIFT_RELEASES, headers={"Accept": "application/vnd.github+json"}) or []
        found = []
        for rel in data:
            tag = str(rel.get("tag_name") or "").lstrip("v")
            if re.match(r"^\d", tag) and any(a.get("name") == f"Rift-{tag}.jar" for a in rel.get("assets") or []):
                found.append(tag)
        return sorted(found, key=version_key, reverse=True)
    return _cached("rift", fetch, 6 * 3600)


def rift_versions(mc: str) -> list[str]:
    if mc not in RIFT_MINECRAFT:
        return []
    try:
        return [v for v in _rift_releases() if RIFT_FOR.get(v, "1.13") == mc]
    except net.DownloadError:
        return []


def install_rift(mc: str, version: str) -> str:
    if RIFT_FOR.get(version, "1.13") != mc:
        raise net.DownloadError(f"Rift {version} is for Minecraft {RIFT_FOR.get(version, '1.13')}, not {mc}")
    name = f"org.dimdev:rift:{version}"
    libraries = [
        {"name": name, "downloads": {"artifact": {"path": I.maven_path(name), "url": RIFT_DOWNLOAD.format(v=version)}}},
        resolve_maven("org.spongepowered:mixin:0.7.11-SNAPSHOT", [SPONGE]),
        resolve_maven("org.ow2.asm:asm:6.2", [MAVEN_CENTRAL]),
        resolve_maven("org.ow2.asm:asm-commons:6.2", [MAVEN_CENTRAL]),
        resolve_maven("org.ow2.asm:asm-tree:6.2", [MAVEN_CENTRAL]),
        resolve_maven("net.minecraft:launchwrapper:1.12", [MOJANG]),
    ]
    return _child(f"rift-{version}-{mc}", mc, "rift", version, libraries=libraries,
                  **_tweaker_arguments(mc, RIFT_TWEAKER))


# ── Risugami's ModLoader ─────────────────────────────────────────────────────
def _modloader_index() -> dict[str, list[dict]]:
    """``{minecraft version: [builds]}`` from MCArchive, zips only (no rar, no javadoc)."""
    def fetch():
        data = net.get_json(MODLOADER_INDEX)
        out: dict[str, list[dict]] = {}
        for version in data.get("mod_versions", []):
            for file in version.get("files", []):
                fname = str(file.get("name") or "")
                url = file.get("archive_url") or file.get("direct_url") or file.get("redirect_url") \
                    or file.get("page_url") or ""
                if "javadoc" in fname.lower() or not fname.lower().endswith(".zip") or not url:
                    continue
                for gv in version.get("game_versions", []):
                    out.setdefault(gv.get("name", ""), []).append(
                        {"version": str(version.get("name") or fname), "file": fname, "url": url,
                         "sha256": file.get("sha256", "")})
        for builds in out.values():
            builds.sort(key=lambda b: _revision(b["version"]), reverse=True)
        return out
    return _cached("modloader", fetch, 6 * 3600)


def _revision(name: str) -> int:
    m = re.search(r"v(\d+)$", name)
    return int(m.group(1)) if m else 0


def modloader_versions(mc: str) -> list[str]:
    try:
        return [b["version"] for b in _modloader_index().get(mc, [])]
    except net.DownloadError:
        return []


def install_modloader(mc: str, version: str) -> str:
    build = next((b for b in _modloader_index().get(mc, []) if b["version"] == version), None)
    if build is None:
        raise net.DownloadError(f"ModLoader {version} does not exist for Minecraft {mc}")
    mod = {"file": f"modloader-{build['sha256'][:16] or version}.zip", "url": build["url"],
           "sha256": build["sha256"]}
    extra: dict = {"playraxJarMods": [mod]}
    if "launchwrapper" in str(V.ensure_vanilla_json(mc).get("mainClass", "")):
        # Before 1.6 Mojang starts these through launchwrapper, and ModLoader
        # cannot find Minecraft's jar from there. See assets/legacy.
        extra.update({"mainClass": LEGACY_MAIN, "playraxLegacyLaunch": True,
                      "minecraftArguments": "net.minecraft.client.Minecraft ${auth_player_name} ${auth_session}"})
    return _child(f"modloader-{version}-{mc}", mc, "modloader", version, **extra)


def direct_url(url: str) -> str:
    """A MediaFire page's actual download, or ``url`` itself."""
    if "mediafire.com/file/" not in url:
        return url
    html = net.session().get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"}).text
    m = re.search(r'aria-label="Download file"\s+href="([^"]+)"', html) or \
        re.search(r'href="(https?://download[^"]+mediafire\.com[^"]+)"', html)
    if not m:
        raise net.DownloadError("MediaFire did not offer the file – it may have been taken down")
    return m.group(1)


def fetch_jarmod(mod: dict, progress: net.Progress):
    """Download one jar mod into the cache, verified against its SHA-256. Returns its path."""
    dest = V.CACHE_DIR / "jarmods" / mod["file"]
    want = str(mod.get("sha256") or "").lower()
    if dest.is_file() and (not want or hashlib.sha256(dest.read_bytes()).hexdigest() == want):
        return dest
    net.fetch(net.Job(direct_url(mod["url"]), dest), progress, f"Downloading {mod['file']}")
    if want and hashlib.sha256(dest.read_bytes()).hexdigest() != want:
        dest.unlink(missing_ok=True)
        raise net.DownloadError(f"{mod['file']} is not the file MCArchive recorded – refusing to use it")
    return dest


# ── NilLoader ────────────────────────────────────────────────────────────────
def nilloader_versions(mc: str = "") -> list[str]:
    def fetch():
        root = ET.fromstring(net.get_text(NILLOADER_METADATA, timeout=20))
        return sorted((v.text for v in root.findall("./versioning/versions/version") if v.text),
                      key=version_key, reverse=True)
    try:
        return _cached("nilloader", fetch)
    except (net.DownloadError, ET.ParseError):
        return []


def nilloader_agent(version: str) -> dict:
    return {"name": f"com.unascribed:nilloader:{version}", "url": NILLOADER_REPO}


def install_nilloader(mc: str, version: str) -> str:
    return _child(f"nilloader-{version}-{mc}", mc, "nilloader", version, playraxAgents=[nilloader_agent(version)])


# ── dispatch ─────────────────────────────────────────────────────────────────
def versions_for(loader: str, mc: str) -> list[str]:
    return {"liteloader": liteloader_versions, "rift": rift_versions, "modloader": modloader_versions,
            "nilloader": nilloader_versions}[loader](mc)


def install(loader: str, mc: str, version: str) -> str:
    return {"liteloader": install_liteloader, "rift": install_rift, "modloader": install_modloader,
            "nilloader": install_nilloader}[loader](mc, version)


def supported_versions(loader: str) -> set[str] | None:
    """Every Minecraft version ``loader`` exists for; ``None`` for any."""
    if loader == "liteloader":
        return set(_liteloader_index())
    if loader == "rift":
        return set(RIFT_MINECRAFT)
    if loader == "modloader":
        return set(_modloader_index())
    return None
