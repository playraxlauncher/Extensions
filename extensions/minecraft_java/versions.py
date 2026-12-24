"""Minecraft version manifests, version JSON inheritance and Mojang's rule system."""

from __future__ import annotations

import json
import logging
import platform
import re
import time
from pathlib import Path

from playrax.api import paths as app_paths
from playrax.api import read_json, write_json

from . import net

log = logging.getLogger("playrax.ext.minecraft_java")

ROOT = app_paths.INSTALLED_GAMES_DIR / "mc"
INSTANCES_DIR = ROOT / "instances"
VERSIONS_DIR = ROOT / "versions"
LIBRARIES_DIR = ROOT / "libraries"
ASSETS_DIR = ROOT / "assets"
NATIVES_DIR = ROOT / "natives"
RUNTIME_DIR = ROOT / "runtime"
TMP_DIR = ROOT / "tmp"
CACHE_DIR = ROOT / "cache"

MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
MANIFEST_CACHE = CACHE_DIR / "version_manifest_v2.json"
MANIFEST_TTL = 3600
net.KEPT = CACHE_DIR / "lists"

_SNAPSHOT_RE = re.compile(r"^\d{2}w\d{2}[a-z]$")


def ensure_dirs() -> None:
    for d in (INSTANCES_DIR, VERSIONS_DIR, LIBRARIES_DIR, ASSETS_DIR, NATIVES_DIR, RUNTIME_DIR, TMP_DIR,
              CACHE_DIR):
        d.mkdir(parents=True, exist_ok=True)
    profiles = ROOT / "launcher_profiles.json"
    if not profiles.exists():
        # Forge/NeoForge installers refuse to run without one.
        write_json(profiles, {"profiles": {}, "settings": {}, "version": 3})


# ── manifest ─────────────────────────────────────────────────────────────────
def manifest(force: bool = False) -> dict:
    cached = read_json(MANIFEST_CACHE, None)
    cached = cached if isinstance(cached, dict) and cached.get("versions") else None
    if cached and not force and time.time() - cached.get("_fetched", 0) < MANIFEST_TTL:
        return cached

    def ask() -> dict:
        data = net.get_json(MANIFEST_URL)
        data["_fetched"] = time.time()
        write_json(MANIFEST_CACHE, data, indent=None)
        return data
    return net.patiently(ask, cached)


def known_versions(kinds=("release",)) -> list[dict]:
    """What :func:`list_versions` said the last time, without asking anybody."""
    cached = read_json(MANIFEST_CACHE, None)
    wanted = set(kinds)
    return [v for v in (cached.get("versions") or [] if isinstance(cached, dict) else []) if kind_of(v) in wanted]


def kind_of(entry: dict) -> str:
    """``release`` | ``snapshot`` | ``experimental`` | ``beta`` | ``alpha``."""
    t = entry.get("type", "")
    if t == "snapshot":
        return "snapshot" if _SNAPSHOT_RE.match(entry.get("id", "")) or "-pre" in entry.get("id", "") \
            or "-rc" in entry.get("id", "") or "snapshot" in entry.get("id", "") else "experimental"
    return {"old_beta": "beta", "old_alpha": "alpha"}.get(t, t or "release")


def list_versions(kinds=("release",), force: bool = False) -> list[dict]:
    wanted = set(kinds)
    return [v for v in manifest(force).get("versions", []) if kind_of(v) in wanted]


def latest_release() -> str:
    try:
        return manifest().get("latest", {}).get("release", "")
    except net.DownloadError:
        return ""


# ── version json files ───────────────────────────────────────────────────────
def version_json_path(version_id: str) -> Path:
    return VERSIONS_DIR / version_id / f"{version_id}.json"


def is_installed(version_id: str) -> bool:
    return version_json_path(version_id).exists()


def installed_versions() -> list[str]:
    if not VERSIONS_DIR.is_dir():
        return []
    return sorted(d.name for d in VERSIONS_DIR.iterdir() if version_json_path(d.name).exists())


def load(version_id: str) -> dict:
    path = version_json_path(version_id)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FileNotFoundError(f"Version {version_id} is not installed ({exc})") from exc


def ensure_vanilla_json(version_id: str) -> dict:
    """Download a vanilla version JSON if needed (verified against the manifest)."""
    path = version_json_path(version_id)
    if path.exists():
        try:
            return load(version_id)
        except FileNotFoundError:
            path.unlink(missing_ok=True)
    entry = next((v for v in manifest().get("versions", []) if v["id"] == version_id), None)
    if entry is None:
        entry = next((v for v in manifest(force=True).get("versions", []) if v["id"] == version_id), None)
    if entry is None:
        raise net.DownloadError(f"Minecraft {version_id} does not exist in Mojang's version list")
    net.download(net.Job(entry["url"], path, entry.get("sha1", "")))
    return load(version_id)


def chain(version_id: str) -> list[dict]:
    """``[child, parent, grandparent …]`` following ``inheritsFrom``."""
    out: list[dict] = []
    seen: set[str] = set()
    vid = version_id
    while vid and vid not in seen:
        seen.add(vid)
        data = load(vid) if is_installed(vid) else ensure_vanilla_json(vid)
        out.append(data)
        vid = data.get("inheritsFrom", "")
    return out


def base_version(version_id: str) -> str:
    """The vanilla Minecraft version at the root of the inheritance chain.

    A base the extension built itself (Ornithe's, Better than Adventure's)
    says which game version it really is in ``playraxGameVersion``. From what
    is on the disk and, past that, from the name: this is asked while a list
    of instances is being drawn, which is no time to go looking on a network.
    """
    vid, seen = version_id, set()
    while vid not in seen and is_installed(vid):
        seen.add(vid)
        try:
            data = load(vid)
        except FileNotFoundError:
            break
        if data.get("playraxGameVersion"):
            return str(data["playraxGameVersion"])
        parent = data.get("inheritsFrom", "")
        if not parent:
            return str(data.get("id") or vid)
        vid = parent
    return _version_named(vid)


def _version_named(version_id: str) -> str:
    """The game version an id says it is for. An id with nothing to say is one itself."""
    m = re.match(r"^neoforge-(\S+)$", version_id)
    if m:
        from .loaders import _neoforge_minecraft
        return _neoforge_minecraft(m.group(1)) or version_id
    m = re.match(r"^(.+?)-(?:forge|ornithe-gen\d)", version_id) or \
        re.match(r"^(?:[a-z]+-)+(?:gen\d-)?loader-.+?-(\d.*|[abc]\d.*|\d{2}w.*)$", version_id) or \
        re.match(r"^(?:liteloader|rift|modloader)-.+-(\d[\d.]*|[ab]\d[\d._]*)$", version_id)
    return m.group(1) if m else version_id


def _lib_key(name: str) -> str:
    """``group:artifact[:classifier]`` – the identity used when a child overrides a parent library."""
    parts = name.split("@")[0].split(":")
    if len(parts) >= 4:
        return f"{parts[0]}:{parts[1]}:{parts[3]}"
    return ":".join(parts[:2])


def resolve(version_id: str) -> dict:
    """Merge the inheritance chain the way Mojang's launcher does.

    * libraries: child's first; a parent entry is dropped when the child has
      the same ``group:artifact[:classifier]`` (avoids duplicate ASM/Guava/…
      jars). Duplicates *within* one file are kept – they differ by OS rules.
    * ``arguments``: parent + child lists
    * ``minecraftArguments``: the child's replaces the parent's
    * everything else: child value wins
    """
    levels = chain(version_id)                  # child first
    items = list(reversed(levels))              # root first
    merged: dict = {}
    libraries: list[dict] = []
    claimed: set[str] = set()
    # Fabric-style loaders (Fabric, Quilt, Ornithe, Babric) start the game
    # themselves; the launchwrapper and its ancient ASM that old vanilla
    # versions list would sit on the classpath next to the loader's own ASM,
    # which Fabric Loader refuses to start with.
    main_class = next((d.get("mainClass") for d in levels if d.get("mainClass")), "")
    if "knot" in main_class.lower() or "quilt" in main_class.lower():
        claimed |= {"net.minecraft:launchwrapper", "org.ow2.asm:asm-all"}
    for data in levels:
        keys = set()
        for lib in data.get("libraries", []):
            key = _lib_key(lib.get("name", "")) if lib.get("name") else ""
            if key and key in claimed:
                continue
            libraries.append(lib)
            if key:
                keys.add(key)
        claimed |= keys
    game_args: list = []
    jvm_args: list = []
    for data in items:
        args = data.get("arguments") or {}
        game_args += args.get("game", [])
        jvm_args += args.get("jvm", [])
        for k, v in data.items():
            if k in ("libraries", "arguments", "inheritsFrom"):
                continue
            merged[k] = v
    merged["id"] = version_id
    merged["libraries"] = libraries
    if game_args or jvm_args:
        merged["arguments"] = {"game": game_args, "jvm": jvm_args}
    merged["_root"] = items[0].get("id", version_id)
    # Which form the arguments take decides how the command line is built; a
    # loader that ships modern ``arguments`` on top of an old vanilla version
    # (Babric does) means them to replace the legacy string, not to repeat it.
    merged["_modern_root"] = "arguments" in items[0]
    return merged


# ── rules ────────────────────────────────────────────────────────────────────
def _os_arch() -> str:
    m = platform.machine().lower()
    if m in ("x86_64", "amd64"):
        return "x86_64"
    if m in ("aarch64", "arm64"):
        return "arm64"
    if m in ("i386", "i686", "x86"):
        return "x86"
    return m


def _rule_matches(rule: dict, features: dict) -> bool:
    os_rule = rule.get("os") or {}
    if os_rule.get("name") and os_rule["name"] != "linux":
        return False
    arch = os_rule.get("arch")
    if arch:
        mine = _os_arch()
        if arch == "x86" and mine != "x86":
            return False
        if arch not in ("x86",) and arch != mine:
            return False
    for feat, value in (rule.get("features") or {}).items():
        if bool(features.get(feat, False)) != bool(value):
            return False
    return True


def allowed(obj: dict, features: dict | None = None) -> bool:
    rules = obj.get("rules")
    if not rules:
        return True
    result = False
    for rule in rules:
        if _rule_matches(rule, features or {}):
            result = rule.get("action") == "allow"
    return result


def expand_args(items: list, features: dict) -> list[str]:
    out: list[str] = []
    for item in items:
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict) and allowed(item, features):
            value = item.get("value", [])
            out.extend([value] if isinstance(value, str) else list(value))
    return out


# ── loader detection ─────────────────────────────────────────────────────────
LOADER_NAMES = {"none": "Vanilla", "fabric": "Fabric", "quilt": "Quilt", "forge": "Forge",
                "neoforge": "NeoForge", "ornithe": "Ornithe", "babric": "Babric",
                "liteloader": "LiteLoader", "rift": "Rift", "modloader": "ModLoader",
                "bta": "Better than Adventure!", "horizon": "Horizon"}

_loader_cache: dict[str, tuple[float, tuple[str, str]]] = {}


def declared_loader(version_id: str) -> dict:
    """What a version JSON the extension wrote says about itself (``playraxLoader``)."""
    try:
        return dict(load(version_id).get("playraxLoader") or {})
    except FileNotFoundError:
        return {}


def loader_of(version_id: str) -> tuple[str, str]:
    """``(loader, loader_version)`` of an installed version id (``("none", "")`` for vanilla)."""
    path = version_json_path(version_id)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = -1.0
    cached = _loader_cache.get(version_id)
    if cached is not None and cached[0] == mtime:
        return cached[1]
    result = _loader_of(version_id, mtime >= 0)
    _loader_cache[version_id] = (mtime, result)
    return result


def _loader_of(version_id: str, exists: bool) -> tuple[str, str]:
    if exists:
        declared = declared_loader(version_id)
        if declared.get("loader"):
            return str(declared["loader"]), str(declared.get("version", ""))
    vid = version_id
    m = re.match(r"^fabric-loader-(.+?)-(.+)$", vid)
    if m:
        return "fabric", m.group(1)
    m = re.match(r"^quilt-loader-(.+?)-(.+)$", vid)
    if m:
        return "quilt", m.group(1)
    m = re.match(r"^ornithe-(?:gen\d-)?(?:fabric-|quilt-)?loader-(.+?)-(.+)$", vid)
    if m:
        return "ornithe", m.group(1)
    m = re.match(r"^babric-loader-(.+?)-(.+)$", vid)
    if m:
        return "babric", m.group(1)
    m = re.match(r"^neoforge-(.+)$", vid)
    if m:
        return "neoforge", m.group(1)
    m = re.match(r"^(.+?)-forge-?(.+)$", vid)
    if m:
        return "forge", m.group(2)
    if is_installed(vid):
        try:
            data = load(vid)
        except FileNotFoundError:
            return "none", ""
        if data.get("inheritsFrom"):
            names = " ".join(lib.get("name", "") for lib in data.get("libraries", []))
            if "net.neoforged" in names:
                return "neoforge", vid
            if "net.minecraftforge" in names:
                return "forge", vid
            if "org.quiltmc:quilt-loader" in names:
                return "quilt", vid
            if "net.fabricmc:fabric-loader" in names:
                if "ornithe" in names or "ornithemc" in names:
                    return "ornithe", vid
                if "babric" in names:
                    return "babric", vid
                return "fabric", vid
    return "none", ""


def java_major(merged: dict) -> int:
    jv = merged.get("javaVersion") or {}
    try:
        return int(jv.get("majorVersion") or 8)
    except (TypeError, ValueError):
        return 8


def java_component(merged: dict) -> str:
    jv = merged.get("javaVersion") or {}
    return str(jv.get("component") or "jre-legacy")
