"""Mod loader versions and installation (Fabric, Quilt, Forge, NeoForge, Ornithe, Babric)."""

from __future__ import annotations

import logging
import re
import subprocess
import urllib.parse
import xml.etree.ElementTree as ET

from playrax.api import write_json
from playrax.api.run import version_key

from . import net, versions as V

log = logging.getLogger("playrax.ext.minecraft_java")

LOADERS = ("none", "fabric", "quilt", "forge", "neoforge", "ornithe", "babric")

_FABRIC_FAMILY = {
    "fabric": "https://meta.fabricmc.net/v2/versions",
    "quilt": "https://meta.quiltmc.org/v3/versions",
    "ornithe": "https://meta.ornithemc.net/v2/versions",
    "babric": "https://meta.babric.glass-launcher.net/v2/versions",
}
FORGE_MAVEN = "https://maven.minecraftforge.net/net/minecraftforge/forge"
FORGE_PROMOS = "https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json"
NEOFORGE_API = "https://maven.neoforged.net/api/maven/versions/releases/net/neoforged/"
NEOFORGE_MAVEN = "https://maven.neoforged.net/releases/net/neoforged/"


# ── version lists (newest first; "recommended" first where known) ────────────
def versions_for(loader: str, mc: str) -> list[str]:
    if loader in _FABRIC_FAMILY:
        return _fabric_family_versions(loader, mc)
    if loader == "forge":
        return forge_versions(mc)
    if loader == "neoforge":
        return neoforge_versions(mc)
    return []


def _fabric_family_versions(loader: str, mc: str) -> list[str]:
    url = f"{_FABRIC_FAMILY[loader]}/loader/{urllib.parse.quote(mc, safe='')}"
    try:
        data = net.get_json(url)
    except net.DownloadError:
        return []
    out = []
    for entry in data or []:
        info = entry.get("loader") or {}
        if info.get("version"):
            out.append((info["version"], bool(info.get("stable", "beta" not in info["version"]))))
    # stable ones first, each group newest first (Quilt's API isn't strictly ordered)
    stable = sorted((v for v, s in out if s), key=version_key, reverse=True)
    unstable = sorted((v for v, s in out if not s), key=version_key, reverse=True)
    return stable + unstable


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
            java_path: str | None = None) -> str:
    """Install a loader for ``mc``; returns the new version id (``mc`` for vanilla)."""
    V.ensure_dirs()
    V.ensure_vanilla_json(mc)
    if loader in ("", "none", None):
        return mc
    if not loader_version:
        options = versions_for(loader, mc)
        if not options:
            raise net.DownloadError(f"{V.LOADER_NAMES.get(loader, loader)} is not available for Minecraft {mc}")
        loader_version = options[0]
    progress.stage(f"Installing {V.LOADER_NAMES.get(loader, loader)} {loader_version}")
    if loader in _FABRIC_FAMILY:
        return _install_fabric_family(loader, mc, loader_version)
    if loader in ("forge", "neoforge"):
        if not java_path:
            raise RuntimeError("a Java runtime is needed to run the installer")
        return _install_forge_like(loader, mc, loader_version, java_path, progress)
    raise ValueError(f"unknown loader {loader!r}")


def _install_fabric_family(loader: str, mc: str, loader_version: str) -> str:
    base = _FABRIC_FAMILY[loader]
    url = (f"{base}/loader/{urllib.parse.quote(mc, safe='')}/"
           f"{urllib.parse.quote(loader_version, safe='')}/profile/json")
    profile = net.get_json(url)
    if not isinstance(profile, dict) or not profile.get("id"):
        raise net.DownloadError(f"{loader} returned no profile for {mc} / {loader_version}")
    version_id = profile["id"]
    if loader in ("ornithe", "babric") and not version_id.startswith(loader):
        # Their profiles reuse "fabric-loader-…" ids; keep them apart from real Fabric.
        version_id = f"{loader}-loader-{loader_version}-{mc}"
        profile["id"] = version_id
    profile.setdefault("inheritsFrom", mc)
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
        progress.stage(f"Downloading the {V.LOADER_NAMES[loader]} installer", 1)
        net.download(job, progress.cancel)
    # The installer needs the vanilla version files present.
    from . import install as I
    I.ensure_client_jar(V.resolve(mc), progress)
    before = {d.name for d in V.VERSIONS_DIR.iterdir() if d.is_dir()}
    progress.stage(f"Running the {V.LOADER_NAMES[loader]} installer (this can take a few minutes)")
    try:
        proc = subprocess.run([java_path, "-jar", str(jar), "--installClient", str(V.ROOT)],
                              cwd=str(V.TMP_DIR), capture_output=True, text=True, timeout=1200)
    except subprocess.TimeoutExpired:
        raise net.DownloadError("The installer did not finish within 20 minutes")
    except OSError as exc:
        raise net.DownloadError(f"Could not run Java: {exc}")
    (V.TMP_DIR / f"{jar.stem}.log").write_text(proc.stdout + "\n" + proc.stderr, encoding="utf-8")
    if proc.returncode != 0:
        tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-12:])
        raise net.DownloadError(f"The {V.LOADER_NAMES[loader]} installer failed:\n{tail}")
    return _find_installed(loader, mc, loader_version, before)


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

