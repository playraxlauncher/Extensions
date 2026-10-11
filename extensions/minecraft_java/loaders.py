"""Mod loader versions and installation.

Fabric, Quilt, Forge, NeoForge, Ornithe and Babric here; LiteLoader, Rift,
Risugami's ModLoader and NilLoader in :mod:`extra_loaders`.
"""

from __future__ import annotations

import logging
import subprocess
import time
import urllib.parse
import xml.etree.ElementTree as ET

from playrax.api import write_json
from playrax.api.run import version_key

from . import extra_loaders as XL, net, versions as V

log = logging.getLogger("playrax.ext.minecraft_java")

LOADERS = ("none", "fabric", "quilt", "forge", "neoforge", "ornithe", "babric", "liteloader", "rift",
           "modloader", "nilloader")

_FABRIC_FAMILY = {
    "fabric": "https://meta.fabricmc.net/v2/versions",
    "quilt": "https://meta.quiltmc.org/v3/versions",
    "babric": "https://meta.babric.glass-launcher.net/v2/versions",
}
# Ornithe is Fabric Loader running on Ornithe's own intermediary mappings, on
# top of a vanilla version taken from Ornithe's manifest. The mappings come in
# two generations that do not mix: a mod built for one does not load on the
# other. Generation 2 is the current one; generation 1 is what Ornithe's old
# loader used, so the mods of instances made with it are built for it. (Its
# old v2 meta still answers with that 2022 loader, which no current Ornithe
# mod runs on – it is what instances made before 3.2 were given.)
ORNITHE_META = "https://meta.ornithemc.net/v3/versions/gen{gen}"
ORNITHE_MANIFEST = "https://ornithemc.net/mc-versions/gen{gen}/version_manifest.json"
ORNITHE_GEN = 2
ORNITHE_GENERATIONS = (2, 1)
FORGE_MAVEN = "https://maven.minecraftforge.net/net/minecraftforge/forge"
FORGE_PROMOS = "https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json"
NEOFORGE_API = "https://maven.neoforged.net/api/maven/versions/releases/net/neoforged/"
NEOFORGE_MAVEN = "https://maven.neoforged.net/releases/net/neoforged/"


# ── version lists (newest first; "recommended" first where known) ────────────
_supported: dict[tuple[str, int], tuple[float, set[str] | None]] = {}


def supported_versions(loader: str, generation: int = ORNITHE_GEN) -> set[str] | None:
    """Every Minecraft version ``loader`` can be installed on; ``None`` means any.

    Asked before anything is offered, so a loader is never shown as available
    for a version it does not exist for – which Ornithe's loader list alone
    would do: it answers the same for every version, supported or not.
    """
    key = (loader, generation if loader == "ornithe" else 0)
    hit = _supported.get(key)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    found: set[str] | None
    if loader in ("", "none", None, "nilloader"):
        found = None
    elif loader in _FABRIC_FAMILY:
        found = {e["version"] for e in net.get_json(f"{_FABRIC_FAMILY[loader]}/game") or [] if e.get("version")}
    elif loader == "ornithe":
        data = net.get_json(f"{ORNITHE_META.format(gen=generation)}/intermediary") or []
        found = {e["gameVersion"] for e in data if e.get("gameVersion") and e.get("environment") in ("*", "client")}
    elif loader == "forge":
        root = ET.fromstring(net.session().get(f"{FORGE_MAVEN}/maven-metadata.xml", timeout=30).text)
        found = {v.text.split("-", 1)[0] for v in root.findall("./versioning/versions/version") if v.text}
    elif loader == "neoforge":
        data = net.get_json(NEOFORGE_API + "neoforge") or {}
        found = {mc for mc in (_neoforge_minecraft(v) for v in data.get("versions", [])) if mc} | {"1.20.1"}
    else:
        found = XL.supported_versions(loader)
    _supported[key] = (time.time(), found)
    return found


def _neoforge_minecraft(version: str) -> str:
    """``21.1.258`` → ``1.21.1``; ``21.0.3`` → ``1.21``; ``26.1.2.7`` → ``26.1.2``; ``26.3.0.67-beta`` → ``26.3``."""
    parts = version.split("-", 1)[0].split(".")
    if not all(p.isdigit() for p in parts) or len(parts) < 3:
        return ""
    if int(parts[0]) < 26:
        return f"1.{parts[0]}" + (f".{parts[1]}" if parts[1] != "0" else "")
    return f"{parts[0]}.{parts[1]}" + (f".{parts[2]}" if parts[2] != "0" else "")


def versions_for(loader: str, mc: str, generation: int = ORNITHE_GEN) -> list[str]:
    if loader in XL.EXTRA_LOADERS:
        return XL.versions_for(loader, mc)
    if loader in _FABRIC_FAMILY:
        return _fabric_family_versions(loader, mc)
    if loader == "ornithe":
        return ornithe_versions(mc, generation)
    if loader == "forge":
        return forge_versions(mc)
    if loader == "neoforge":
        return neoforge_versions(mc)
    return []


def _sorted_loader_versions(data) -> list[str]:
    out = []
    for entry in data or []:
        info = entry.get("loader") or {}
        if info.get("version"):
            out.append((info["version"], bool(info.get("stable", "beta" not in info["version"]))))
    # stable ones first, each group newest first (Quilt's API isn't strictly ordered)
    stable = sorted((v for v, s in out if s), key=version_key, reverse=True)
    unstable = sorted((v for v, s in out if not s), key=version_key, reverse=True)
    return stable + unstable


def _fabric_family_versions(loader: str, mc: str) -> list[str]:
    url = f"{_FABRIC_FAMILY[loader]}/loader/{urllib.parse.quote(mc, safe='')}"
    try:
        data = net.get_json(url)
    except net.DownloadError:
        return []
    return _sorted_loader_versions(data)


def ornithe_versions(mc: str, generation: int = ORNITHE_GEN) -> list[str]:
    try:
        supported = supported_versions("ornithe", generation)
        if supported is not None and mc not in supported:
            return []
        data = net.get_json(f"{ORNITHE_META.format(gen=generation)}/fabric-loader/{urllib.parse.quote(mc, safe='')}")
    except net.DownloadError:
        return []
    return _sorted_loader_versions([e for e in data or [] if e.get("type", "FABRIC") == "FABRIC"])


def forge_versions(mc: str) -> list[str]:
    try:
        xml = net.session().get(f"{FORGE_MAVEN}/maven-metadata.xml", timeout=30).text
        root = ET.fromstring(xml)
    except Exception as exc:
        log.warning("forge versions: %s", exc)
        return []
    prefix = f"{mc}-"
    found = [v.text[len(prefix):] for v in root.findall("./versioning/versions/version")
             if v.text and v.text.startswith(prefix)]
    found.sort(key=version_key, reverse=True)
    try:
        promos = net.get_json(FORGE_PROMOS).get("promos", {})
    except net.DownloadError:
        promos = {}
    pinned = [promos.get(f"{mc}-recommended"), promos.get(f"{mc}-latest")]
    head = []
    for p in pinned:
        match = next((v for v in found if v == p or v.startswith(f"{p}-")), None)
        if match and match not in head:
            head.append(match)
    return head + [v for v in found if v not in head]


def _neoforge_prefix(mc: str) -> tuple[str, str]:
    """``(artifact, version prefix)``.

    ``1.20.1`` → legacy ``forge`` artifact, ``1.20.1-``; ``1.21.1`` → ``21.1.``;
    ``1.21`` → ``21.0.``; year versions ``26.2`` → ``26.2.0.``, ``26.1.2`` → ``26.1.2.``
    """
    if mc == "1.20.1":
        return "forge", "1.20.1-"
    parts = mc.split(".")
    if parts[0] == "1":
        minor = parts[1] if len(parts) > 1 else "0"
        patch = parts[2] if len(parts) > 2 else "0"
        return "neoforge", f"{minor}.{patch}."
    while len(parts) < 3:
        parts.append("0")
    return "neoforge", ".".join(parts[:3]) + "."


def neoforge_versions(mc: str) -> list[str]:
    artifact, prefix = _neoforge_prefix(mc)
    try:
        data = net.get_json(NEOFORGE_API + artifact)
    except net.DownloadError:
        return []
    found = [v for v in data.get("versions", []) if v.startswith(prefix)]
    found.sort(key=version_key, reverse=True)
    stable = [v for v in found if "beta" not in v and "alpha" not in v]
    return stable + [v for v in found if v not in stable]


# ── installation ─────────────────────────────────────────────────────────────
def install(loader: str, mc: str, loader_version: str, progress: net.Progress,
            java_path: str | None = None, *, generation: int = ORNITHE_GEN) -> str:
    """Install a loader for ``mc``; returns the new version id (``mc`` for vanilla).

    ``generation`` is Ornithe's mappings generation and means nothing to the others.
    """
    V.ensure_dirs()
    if loader != "ornithe":
        V.ensure_vanilla_json(mc)
    if loader in ("", "none", None):
        return mc
    if not loader_version:
        options = versions_for(loader, mc, generation)
        if not options:
            raise net.DownloadError(f"{V.LOADER_NAMES.get(loader, loader)} is not available for Minecraft {mc}")
        loader_version = options[0]
    progress.stage(f"Installing {V.LOADER_NAMES.get(loader, loader)} {loader_version}")
    if loader in _FABRIC_FAMILY:
        return _install_fabric_family(loader, mc, loader_version)
    if loader == "ornithe":
        return _install_ornithe(mc, loader_version, generation)
    if loader in ("forge", "neoforge"):
        if not java_path:
            raise RuntimeError("a Java runtime is needed to run the installer")
        return _install_forge_like(loader, mc, loader_version, java_path, progress)
    if loader in XL.EXTRA_LOADERS:
        return XL.install(loader, mc, loader_version)
    raise ValueError(f"unknown loader {loader!r}")


def _install_fabric_family(loader: str, mc: str, loader_version: str) -> str:
    base = _FABRIC_FAMILY[loader]
    url = (f"{base}/loader/{urllib.parse.quote(mc, safe='')}/"
           f"{urllib.parse.quote(loader_version, safe='')}/profile/json")
    profile = net.get_json(url)
    if not isinstance(profile, dict) or not profile.get("id"):
        raise net.DownloadError(f"{loader} returned no profile for {mc} / {loader_version}")
    version_id = profile["id"]
    if loader == "babric" and not version_id.startswith(loader):
        # Babric's profiles reuse "fabric-loader-…" ids; keep them apart from real Fabric.
        version_id = f"{loader}-loader-{loader_version}-{mc}"
        profile["id"] = version_id
    profile.setdefault("inheritsFrom", mc)
    profile["playraxLoader"] = {"loader": loader, "version": loader_version}
    write_json(V.version_json_path(version_id), profile)
    return version_id


def ornithe_base(mc: str, generation: int = ORNITHE_GEN) -> str:
    """Ornithe's vanilla version for ``mc`` (``<mc>-ornithe-gen<n>``), written if missing.

    Ornithe keeps its own manifest because some old versions are named
    differently there than in Mojang's. Its JSON is otherwise Mojang's.
    """
    vid = f"{mc}-ornithe-gen{generation}"
    if V.is_installed(vid):
        return vid
    manifest = net.get_json(ORNITHE_MANIFEST.format(gen=generation))
    entry = next((v for v in manifest.get("versions", []) if v.get("id") == mc), None)
    if entry is None:
        raise net.DownloadError(f"Ornithe does not support Minecraft {mc}")
    data = net.get_json(entry["url"])
    if not isinstance(data, dict) or not data.get("downloads"):
        raise net.DownloadError(f"Ornithe's description of Minecraft {mc} is incomplete")
    data["id"] = vid
    data["playraxGameVersion"] = mc
    data.pop("inheritsFrom", None)
    write_json(V.version_json_path(vid), data)
    return vid


def ornithe_version_id(mc: str, loader_version: str, generation: int) -> str:
    gen = "" if generation == ORNITHE_GEN else f"gen{generation}-"
    return f"ornithe-{gen}loader-{loader_version}-{mc}"


def _install_ornithe(mc: str, loader_version: str, generation: int = ORNITHE_GEN) -> str:
    q = urllib.parse.quote
    meta = ORNITHE_META.format(gen=generation)
    try:
        intermediary = [e for e in net.get_json(f"{meta}/intermediary/{q(mc, safe='')}") or []
                        if e.get("environment") in ("*", "client")]
        # Very old versions have separate client and server mappings.
        intermediary.sort(key=lambda e: e.get("environment") != "*")
        inter_version = (intermediary[0] or {}).get("version") or mc
    except (net.DownloadError, IndexError, TypeError, AttributeError):
        inter_version = mc
    profile = net.get_json(f"{meta}/fabric-loader/{q(inter_version, safe='')}/"
                           f"{q(loader_version, safe='')}/profile/json")
    if not isinstance(profile, dict) or not profile.get("libraries"):
        raise net.DownloadError(f"Ornithe returned no profile for {mc} / {loader_version}")
    base = ornithe_base(mc, generation)
    try:
        upgrades = net.get_json(f"{meta}/libraries/{q(mc, safe='')}") or []
    except net.DownloadError:
        upgrades = []
    version_id = ornithe_version_id(mc, loader_version, generation)
    profile["id"] = version_id
    profile["inheritsFrom"] = base
    # The library upgrades replace what vanilla ships (newer log4j, guava …);
    # listed in the child, they win over the parent's older copies.
    profile["libraries"] = list(profile.get("libraries") or []) + [dict(u) for u in upgrades if u.get("name")]
    profile["playraxLoader"] = {"loader": "ornithe", "version": loader_version, "generation": generation}
    write_json(V.version_json_path(version_id), profile)
    return version_id


def _install_forge_like(loader: str, mc: str, loader_version: str, java_path: str,
                        progress: net.Progress) -> str:
    if loader == "forge":
        full = loader_version if loader_version.startswith(f"{mc}-") else f"{mc}-{loader_version}"
        url = f"{FORGE_MAVEN}/{full}/forge-{full}-installer.jar"
        jar = V.TMP_DIR / f"forge-{full}-installer.jar"
    else:
        artifact, _ = _neoforge_prefix(mc)
        url = f"{NEOFORGE_MAVEN}{artifact}/{loader_version}/{artifact}-{loader_version}-installer.jar"
        jar = V.TMP_DIR / f"{artifact}-{loader_version}-installer.jar"
    sha1 = ""
    try:
        sha1 = net.get_text(url + ".sha1", timeout=15).strip().split()[0]
    except (net.DownloadError, IndexError):
        pass
    job = net.Job(url, jar, sha1)
    if not job.satisfied(verify=bool(sha1)):
        net.fetch(job, progress, f"Downloading the {V.LOADER_NAMES[loader]} installer")
    # The installer needs the vanilla version files present.
    from . import install as I
    I.ensure_client_jar(V.resolve(mc), progress)
    before = {d.name for d in V.VERSIONS_DIR.iterdir() if d.is_dir()}
    progress.stage(f"Running the {V.LOADER_NAMES[loader]} installer (this can take a few minutes)")
    log_lines: list[str] = []
    try:
        proc = subprocess.Popen([java_path, "-jar", str(jar), "--installClient", str(V.ROOT)],
                                cwd=str(V.TMP_DIR), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace")
    except OSError as exc:
        raise net.DownloadError(f"Could not run Java: {exc}")
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            log_lines.append(line.rstrip("\n"))
            if progress.cancel.is_set():
                proc.kill()
                raise net.Cancelled()
            shown = _installer_status(line)
            if shown:
                progress.set_text(f"{V.LOADER_NAMES[loader]}: {shown}")
        code = proc.wait(timeout=1200)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise net.DownloadError("The installer did not finish within 20 minutes")
    finally:
        if proc.poll() is None:
            proc.kill()
        (V.TMP_DIR / f"{jar.stem}.log").write_text("\n".join(log_lines), encoding="utf-8")
    if code != 0:
        tail = "\n".join(log_lines[-12:])
        raise net.DownloadError(f"The {V.LOADER_NAMES[loader]} installer failed:\n{tail}")
    return _find_installed(loader, mc, loader_version, before)


def _installer_status(line: str) -> str:
    """A short, readable version of what the Forge/NeoForge installer just said."""
    line = line.strip()
    if not line:
        return ""
    for prefix in ("Downloading library from ", "Considering library ", "  Downloading "):
        if line.startswith(prefix):
            return "downloading " + line[len(prefix):].rsplit("/", 1)[-1][:70]
    if line.startswith(("Processor ", "Task: ", "  MainClass:", "Extracting")):
        return line[:90]
    return ""


def _find_installed(loader: str, mc: str, loader_version: str, before: set[str]) -> str:
    expected = [f"neoforge-{loader_version}"] if loader == "neoforge" else [
        f"{mc}-forge-{loader_version}", f"{mc}-forge{mc}-{loader_version}",
        f"{mc}-Forge{loader_version}", f"forge-{mc}-{loader_version}"]
    if loader == "neoforge" and mc == "1.20.1":
        expected.insert(0, f"1.20.1-forge-{loader_version.split('-', 1)[-1]}")
    for vid in expected:
        if V.is_installed(vid):
            return vid
    after = [d.name for d in V.VERSIONS_DIR.iterdir() if d.is_dir() and V.is_installed(d.name)]
    new = [v for v in after if v not in before] or after
    hint = "neoforge" if loader == "neoforge" else "forge"
    for vid in new:
        try:
            data = V.load(vid)
        except FileNotFoundError:
            continue
        if data.get("inheritsFrom") == mc and hint in vid.lower() and loader_version.split("-")[-1] in vid:
            return vid
    raise net.DownloadError("The installer finished but its version could not be found in versions/")

