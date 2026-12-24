"""The old and unusual loaders: LiteLoader, Rift and Risugami's ModLoader.

All three are abandoned, and each works differently:

* **LiteLoader** (Mumfrey, Minecraft 1.5.2–1.12.2) is a launchwrapper
  tweaker. Its own ``versions.json`` lists every build – releases on
  ``dl.liteloader.com``, later ones as snapshots in Mumfrey's Maven
  repository – with the libraries each needs. Mods are ``.litemod`` files in
  ``mods``.
* **Rift** (DimensionalDevelopment, Minecraft 1.13) is a launchwrapper
  tweaker too. Its builds are GitHub releases; the patched Mixin it needs
  lived on a Maven server that is gone and comes from the Internet Archive.
* **Risugami's ModLoader** (alpha 1.1 to 1.6.2) is a *jar mod*: its classes
  are laid into Minecraft's own jar. Nobody hosts it any more except
  MCArchive, which keeps a SHA-256 of every file – some there directly,
  some as MediaFire pages – so every download is checked against it.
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
LITELOADER_RELEASES = "https://dl.liteloader.com/versions/"
LITELOADER_SNAPSHOTS = "https://repo.mumfrey.com/content/repositories/snapshots/"
LITELOADER_TWEAKER = "com.mumfrey.liteloader.launch.LiteLoaderTweaker"
RIFT_RELEASES = "https://api.github.com/repos/DimensionalDevelopment/Rift/releases?per_page=100"
RIFT_DOWNLOAD = "https://github.com/DimensionalDevelopment/Rift/releases/download/v{v}/Rift-{v}.jar"
RIFT_TWEAKER = "org.dimdev.riftloader.launch.RiftLoaderClientTweaker"
# Every official Rift release is for 1.13. The last, 1.0.4-106, says 1.13.2,
# but its core mixin still shadows 1.13's array of worlds and fails the moment
# a 1.13.2 server class loads – opening a world, or any mod that touches one.
# The 1.13.2 Rift everybody actually used is Chocohead's fork, built on
# JitPack; JitPack can no longer build it, and the Internet Archive has the
# final build (commit d4cd7b0, May 2019).
RIFT_BROKEN = {"1.0.4-106"}
RIFT_1132 = "1.0.4-d4cd7b0"
RIFT_1132_URL = ("https://web.archive.org/web/20190522004401id_/https://jitpack.io/com/github/Chocohead/Rift/"
                 "jitpack-d4cd7b00ba-1/Rift-jitpack-d4cd7b00ba-1.jar")
RIFT_1132_SHA1 = "50427cd57ac8671b053fc0942e86d7be2708b6af"
RIFT_1132_SIZE = 158673
RIFT_MINECRAFT = ("1.13", "1.13.2")
# Rift needs its own build of Mixin 0.7.11: SpongePowered's gives up with
# "target … was already transformed" as soon as a mod mixes into a class Rift's
# access transformer has already loaded. dimdev.org, which hosted it, is gone;
# the Internet Archive kept the jar, and its checksum pins it.
RIFT_MIXIN = "org.dimdev:mixin:0.7.11-SNAPSHOT"
RIFT_MIXIN_URL = ("https://web.archive.org/web/20180813161025id_/"
                  "https://www.dimdev.org/maven/org/dimdev/mixin/0.7.11-SNAPSHOT/mixin-0.7.11-SNAPSHOT.jar")
RIFT_MIXIN_SHA1 = "81814a44fbd03bff4dd3efd08b2791a47ba7191b"
RIFT_MIXIN_SIZE = 956423
MODLOADER_INDEX = "https://mcarchive.net/api/v1/mods/by_slug/modloader"

LAUNCHWRAPPER_MAIN = "net.minecraft.launchwrapper.Launch"
LEGACY_MAIN = "org.playrax.legacy.LegacyLaunch"
LEGACY_JAR = __import__("pathlib").Path(__file__).parent / "assets" / "legacy" / "playrax-legacy-launch.jar"
EXTRA_LOADERS = ("liteloader", "rift", "modloader")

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


# Bumped when the way a loader is installed changes, so instances installed the
# old way are put right at their next launch (see :func:`repair`). LiteLoader 2:
# the -release jar, not MCP's. Rift 2: a Mixin and a 1.13.2 build that work.
REVISIONS = {"liteloader": 2, "rift": 2}


def _child(version_id: str, mc: str, loader: str, loader_version: str, **extra) -> str:
    declared = {"loader": loader, "version": loader_version}
    if loader in REVISIONS:
        declared["revision"] = REVISIONS[loader]
    data = {"id": version_id, "inheritsFrom": mc, "type": "release", "playraxLoader": declared, **extra}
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
    return _cached("liteloader", lambda: net.get_list(LITELOADER_INDEX).get("versions", {}))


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


def _snapshot_jars(version: str) -> list[str]:
    """Every runtime jar Mumfrey's snapshot repository has for ``version``: ``-release`` ones first, newest first."""
    folder = f"{LITELOADER_SNAPSHOTS}com/mumfrey/liteloader/{version}/"
    try:
        listing = net.get_text(folder, timeout=30)
    except net.DownloadError:
        return []
    names = {m for m in re.findall(r'href="[^"]*/([^"/]+\.jar)"', listing)
             if not m.endswith(("-sources.jar", "-javadoc.jar"))}
    ordered = sorted(names, reverse=True)
    return [folder + n for n in sorted(ordered, key=lambda n: "-release" not in n)]


def _md5_file(path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _liteloader_jar(mc: str, build: dict) -> dict:
    """The library entry for LiteLoader itself – the very file LiteLoader's index names by its MD5.

    Snapshots are in Mumfrey's repository twice: the ``-release`` jar, made for
    the obfuscated game, and a plain one made for MCP's development names that
    cannot load in a real game (it fails with ``NoClassDefFoundError`` on the
    first Minecraft class). Only the MD5 tells them apart reliably, so the
    candidates are fetched and checked rather than guessed.
    """
    version = build["version"]
    want = str(build.get("md5") or "").lower()
    if build["_snapshot"] or version.endswith("-SNAPSHOT"):
        name = f"com.mumfrey:liteloader:{version}:release"
        candidates = _snapshot_jars(version)
    else:
        name = f"com.mumfrey:liteloader:{version}"
        candidates = [f"{LITELOADER_RELEASES}com/mumfrey/liteloader/{mc}/{build['file']}"]
    path = V.LIBRARIES_DIR / I.maven_path(name)
    for url in candidates:
        if want and "-SNAPSHOT" in version:
            try:                                  # the repository keeps an .md5 beside each file
                if net.get_text(url + ".md5", timeout=20).strip()[:32].lower() != want:
                    continue
            except net.DownloadError:
                pass
        if not (path.is_file() and (not want or _md5_file(path) == want)):
            net.download(net.Job(url, path))
        if want and _md5_file(path) != want:
            path.unlink(missing_ok=True)
            continue
        return {"name": name, "downloads": {"artifact": {"path": I.maven_path(name), "url": url,
                                                         "sha1": net.sha1_file(path), "size": path.stat().st_size}}}
    raise net.DownloadError(f"LiteLoader {version} is no longer available in the form LiteLoader's own index lists")


def install_liteloader(mc: str, version: str) -> str:
    build = next((b for b in _liteloader_builds(mc) if b["version"] == version), None)
    if build is None:
        raise net.DownloadError(f"LiteLoader {version} does not exist for Minecraft {mc}")
    libraries = [_liteloader_jar(mc, build)]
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
        data = net.get_list(RIFT_RELEASES, headers={"Accept": "application/vnd.github+json"}) or []
        found = []
        for rel in data:
            tag = str(rel.get("tag_name") or "").lstrip("v")
            if re.match(r"^\d", tag) and any(a.get("name") == f"Rift-{tag}.jar" for a in rel.get("assets") or []):
                found.append(tag)
        return sorted(found, key=version_key, reverse=True)
    return _cached("rift", fetch, 6 * 3600)


def rift_versions(mc: str) -> list[str]:
    if mc == "1.13.2":
        return [RIFT_1132]
    if mc != "1.13":
        return []
    try:
        return [v for v in _rift_releases() if v not in RIFT_BROKEN]
    except net.DownloadError:
        return []


def _rift_jar(mc: str, version: str) -> dict:
    if version == RIFT_1132:
        if mc != "1.13.2":
            raise net.DownloadError(f"Rift {version} is for Minecraft 1.13.2, not {mc}")
        name = f"com.github.Chocohead:Rift:{version}"
        return {"name": name, "downloads": {"artifact": {"path": I.maven_path(name), "url": RIFT_1132_URL,
                                                         "sha1": RIFT_1132_SHA1, "size": RIFT_1132_SIZE}}}
    if mc != "1.13" or version in RIFT_BROKEN:
        raise net.DownloadError(f"Rift {version} does not work on Minecraft {mc}")
    name = f"org.dimdev:rift:{version}"
    return {"name": name, "downloads": {"artifact": {"path": I.maven_path(name), "url": RIFT_DOWNLOAD.format(v=version)}}}


def install_rift(mc: str, version: str) -> str:
    libraries = [
        _rift_jar(mc, version),
        {"name": RIFT_MIXIN, "downloads": {"artifact": {"path": I.maven_path(RIFT_MIXIN), "url": RIFT_MIXIN_URL,
                                                       "sha1": RIFT_MIXIN_SHA1, "size": RIFT_MIXIN_SIZE}}},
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
        data = net.get_list(MODLOADER_INDEX)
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


# ── repairs ──────────────────────────────────────────────────────────────────
def needs_repair(data: dict) -> bool:
    """Whether a version JSON was written by an installer that has since been fixed."""
    declared = data.get("playraxLoader") or {}
    loader = str(declared.get("loader") or "")
    if loader not in REVISIONS:
        return False
    try:
        return int(declared.get("revision") or 1) < REVISIONS[loader]
    except (TypeError, ValueError):
        return True


def repair(version_id: str, data: dict, mc: str) -> str | None:
    """Reinstall a version made by an older, broken installer. Returns the id to use, or ``None``."""
    if not needs_repair(data):
        return None
    declared = data.get("playraxLoader") or {}
    loader = str(declared.get("loader") or "")
    version = str(declared.get("version") or "")
    if loader == "rift" and version not in rift_versions(mc):
        options = rift_versions(mc)
        if not options:
            return None
        version = options[0]
    return install(loader, mc, version)


# ── dispatch ─────────────────────────────────────────────────────────────────
def versions_for(loader: str, mc: str) -> list[str]:
    return {"liteloader": liteloader_versions, "rift": rift_versions, "modloader": modloader_versions}[loader](mc)


def install(loader: str, mc: str, version: str) -> str:
    return {"liteloader": install_liteloader, "rift": install_rift, "modloader": install_modloader}[loader](mc, version)


def supported_versions(loader: str) -> set[str] | None:
    """Every Minecraft version ``loader`` exists for; ``None`` for any."""
    if loader == "liteloader":
        return set(_liteloader_index())
    if loader == "rift":
        return set(RIFT_MINECRAFT)
    if loader == "modloader":
        return set(_modloader_index())
    return None
