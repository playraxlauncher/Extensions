"""Vintage Story: versions, installs, .NET, instances, launching and the mod database."""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import tarfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import requests

from playrax.api import paths as app_paths
from playrax.api import read_json, write_json
from playrax.api.run import (UA, Progress, StepError, discrete_gpu_env, download, split_command,
                             untar, version_key)

log = logging.getLogger("playrax.ext.vintage_story")

API_STABLE = "https://api.vintagestory.at/stable.json"
API_UNSTABLE = "https://api.vintagestory.at/unstable.json"
MODDB = "https://mods.vintagestory.at"
DOTNET_META = "https://builds.dotnet.microsoft.com/dotnet/release-metadata/{major}.0/releases.json"
LEGACY_CONFIG = Path.home() / ".vs_launcher" / "config.json"
OFF = ".disabled"           # on the end of a mod's file name: the game skips it


# ── folders ──────────────────────────────────────────────────────────────────
@dataclass
class Folders:
    root: Path
    versions: Path
    instances: Path
    downloads: Path
    dotnet: Path
    cache: Path


def default_root() -> Path:
    """Where Playrax keeps this game, unless told otherwise."""
    return app_paths.INSTALLED_GAMES_DIR / "vintagestory"


def _layout(root: Path) -> Folders:
    return Folders(root, root / "versions", root / "instances", root / "downloads",
                   root / "dotnet", root / "cache")


def folders(settings: dict) -> Folders:
    """Where everything lives.

    ``~/.vs_launcher`` is where the old standalone launcher kept things, and
    this used to simply adopt it — which meant that for anybody who had ever
    run that launcher, Playrax quietly kept several gigabytes of versions and
    instances outside its own folders forever, and uninstalling the game left
    all of it behind. It is a place to migrate *from* now, once, and the game
    lives with Playrax's other games afterwards.
    """
    custom = settings.get("dataFolder")
    if custom:
        return _layout(Path(custom).expanduser())
    return _layout(default_root())


def legacy_root() -> Path | None:
    """The old standalone launcher's folder, if it still holds anything."""
    root = LEGACY_CONFIG.parent
    if not root.is_dir():
        return None
    return root if any(root.iterdir()) else None


def migrate_legacy(log=None) -> list[str]:
    """Move the old standalone launcher's folder into Playrax's, once.

    Moves rather than copies: it is the same filesystem in every ordinary case
    and these are gigabytes of game versions. Anything already on the Playrax
    side wins and the old copy is left, so running it twice is safe.
    """
    said: list[str] = []

    def note(text: str) -> None:
        said.append(text)
        if log is not None:
            log(text)

    old = legacy_root()
    if old is None:
        return said
    root = default_root()
    root.mkdir(parents=True, exist_ok=True)
    for item in sorted(old.iterdir()):
        if item.name == "config.json":
            continue                      # the old launcher's own, not ours
        target = root / item.name
        if target.exists():
            note(f"{item.name} is already in Playrax's folder, left where it is")
            continue
        try:
            item.rename(target)
        except OSError:
            shutil.move(str(item), str(target))
        note(f"{item.name} -> {target}")
    # The config is what made this folder look adoptable; with it out of the
    # way nothing points here again. Kept, because it is not ours to delete.
    kept = root / "old-launcher-config.json"
    if LEGACY_CONFIG.exists() and not kept.exists():
        shutil.move(str(LEGACY_CONFIG), str(kept))
    try:
        if not any(old.iterdir()):
            old.rmdir()
            note(f"{old} was empty and has been removed")
    except OSError:
        pass
    return said


def ensure(f: Folders) -> None:
    for d in (f.versions, f.instances, f.downloads, f.cache):
        d.mkdir(parents=True, exist_ok=True)


# ── the network ──────────────────────────────────────────────────────────────
#: Its connections are kept open and shared by every thread: saying hello to
#: this server takes several times as long as its answers do.
_session = requests.Session()
_session.headers.update(UA)
_session.mount("https://", requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=8, max_retries=1))


def _get_json(url: str, **params) -> Any:
    try:
        r = _session.get(url, params=params or None, timeout=30)
        r.raise_for_status()
        return r.json()
    except (requests.RequestException, ValueError) as exc:
        raise StepError(f"{url}: {exc}") from exc


# ── game versions ────────────────────────────────────────────────────────────
def available_versions(f: Folders, include_unstable: bool = False) -> list[dict]:
    """``[{version, channel, url, md5, size}]`` newest first; cached for offline use."""
    cache = f.cache / "versions.json"
    out: list[dict] = []
    try:
        channels = [("stable", API_STABLE)] + ([("unstable", API_UNSTABLE)] if include_unstable else [])
        for channel, url in channels:
            for ver, files in _get_json(url).items():
                lin = files.get("linux")
                if not lin:
                    continue
                out.append({"version": ver, "channel": channel, "url": lin["urls"].get("cdn") or lin["urls"].get("local"),
                            "md5": lin.get("md5", ""), "size": lin.get("filesize", ""), "filename": lin["filename"]})
        write_json(cache, out)
    except (StepError, AttributeError, KeyError, TypeError) as exc:
        log.warning("version list: %s", exc)
        out = read_json(cache, []) or []
    out.sort(key=lambda v: version_key(v["version"]), reverse=True)
    return out


def installed_versions(f: Folders) -> list[str]:
    if not f.versions.is_dir():
        return []
    vs = [d.name for d in f.versions.iterdir() if d.is_dir() and _exe(d) is not None]
    return sorted(vs, key=version_key, reverse=True)


def _exe(vdir: Path) -> Path | None:
    for name in ("Vintagestory", "Vintagestory.exe"):
        if (vdir / name).exists():
            return vdir / name
    return None


def unused_versions(f: Folders) -> list[str]:
    """Installed versions that no instance is set to. Some 600 MB each."""
    wanted = {inst.version for inst in list_instances(f)}
    return [v for v in installed_versions(f) if v not in wanted]


def install_version(f: Folders, entry: dict, progress: Progress) -> Path:
    ensure(f)
    version = entry["version"]
    target = f.versions / version
    if _exe(target) is not None:
        return target
    archive = f.downloads / Path(entry["filename"]).name
    if not archive.exists():
        download(entry["url"], archive, progress, f"Downloading Vintage Story {version}",
                 checksum=entry.get("md5", ""))
    tmp = f.versions / f".{version}.unpacking"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        untar(archive, tmp, progress)
        # It all sits in one folder called "vintagestory".
        inside = list(tmp.iterdir())
        root = inside[0] if len(inside) == 1 and inside[0].is_dir() else tmp
        if _exe(root) is None:
            raise StepError(f"The download of Vintage Story {version} has no game in it.")
        shutil.rmtree(target, ignore_errors=True)
        root.rename(target)
    except (tarfile.TarError, OSError) as exc:
        archive.unlink(missing_ok=True)
        raise StepError(f"Unpacking failed: {exc}") from exc
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    archive.unlink(missing_ok=True)          # 600 MB we don't need any more
    return target


# ── .NET ─────────────────────────────────────────────────────────────────────
def required_dotnet(vdir: Path) -> int:
    """Major .NET version a VS build needs (0 for old Mono builds)."""
    cfg = read_json(vdir / "Vintagestory.runtimeconfig.json", None)
    if not isinstance(cfg, dict):
        return 0
    fw = (cfg.get("runtimeOptions") or {}).get("framework") or {}
    m = re.match(r"(\d+)", str(fw.get("version", "")))
    return int(m.group(1)) if m else 0


def dotnet_runtimes(f: Folders) -> dict[int, str]:
    """``{major: "system" | local dotnet root}`` for installed Microsoft.NETCore.App runtimes."""
    found: dict[int, str] = {}
    local = f.dotnet / "shared" / "Microsoft.NETCore.App"
    if local.is_dir():
        for d in local.iterdir():
            m = re.match(r"(\d+)\.", d.name)
            if m:
                found[int(m.group(1))] = str(f.dotnet)
    dotnet = shutil.which("dotnet")
    if dotnet:
        try:
            out = subprocess.run([dotnet, "--list-runtimes"], capture_output=True, text=True, timeout=20).stdout
            for m in re.finditer(r"Microsoft\.NETCore\.App (\d+)\.", out):
                found[int(m.group(1))] = "system"
        except (OSError, subprocess.TimeoutExpired):
            pass
    return found


def install_dotnet(f: Folders, major: int, progress: Progress) -> str:
    meta = _get_json(DOTNET_META.format(major=major))
    runtime = (meta.get("releases") or [{}])[0].get("runtime") or {}
    file = next((x for x in runtime.get("files", []) if x.get("name") == "dotnet-runtime-linux-x64.tar.gz"), None)
    if not file:
        raise StepError(f"Microsoft offers no Linux download for .NET {major}")
    archive = f.downloads / f"dotnet-runtime-{runtime.get('version', major)}-linux-x64.tar.gz"
    download(file["url"], archive, progress, f"Downloading .NET {runtime.get('version', major)}",
             checksum=file.get("hash", ""))
    f.dotnet.mkdir(parents=True, exist_ok=True)
    untar(archive, f.dotnet, progress)
    archive.unlink(missing_ok=True)
    return str(f.dotnet)


# ── instances ────────────────────────────────────────────────────────────────
class Instance:
    def __init__(self, folder: Path):
        self.dir = folder
        self.config: dict = read_json(folder / "instance.json", {}) or {}

    @property
    def id(self) -> str:
        return self.dir.name

    @property
    def name(self) -> str:
        return str(self.config.get("name") or self.dir.name)

    @property
    def version(self) -> str:
        return str(self.config.get("version") or "")

    @property
    def data_path(self) -> Path:
        return self.dir / "data"

    @property
    def mods_dir(self) -> Path:
        return self.data_path / "Mods"

    @property
    def last_played(self) -> float:
        v = float(self.config.get("lastPlayed", 0) or 0)
        if not v:
            try:
                v = (self.data_path / "clientsettings.json").stat().st_mtime
            except OSError:
                v = 0.0
        return v

    @property
    def total_seconds(self) -> int:
        return int(self.config.get("totalTimePlayed", 0) or 0)

    def set(self, key: str, value: Any) -> None:
        if value is None:
            self.config.pop(key, None)
        else:
            self.config[key] = value
        write_json(self.dir / "instance.json", self.config)

    def record_session(self, seconds: int) -> None:
        self.config = read_json(self.dir / "instance.json", {}) or {}
        self.config["totalTimePlayed"] = self.total_seconds + int(seconds)
        self.config["lastPlayed"] = time.time()
        write_json(self.dir / "instance.json", self.config)


def list_instances(f: Folders) -> list[Instance]:
    if not f.instances.is_dir():
        return []
    return [Instance(d) for d in sorted(f.instances.iterdir(), key=lambda p: p.name.lower())
            if d.is_dir() and (d / "instance.json").exists()]


def create_instance(f: Folders, name: str, version: str) -> Instance:
    ensure(f)
    base = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .") or "Instance"
    folder = f.instances / base
    n = 2
    while folder.exists():
        folder = f.instances / f"{base} ({n})"
        n += 1
    (folder / "data" / "Mods").mkdir(parents=True)
    write_json(folder / "instance.json", {"name": name, "version": version, "created": time.time()})
    return Instance(folder)


# ── launching ────────────────────────────────────────────────────────────────
def missing(f: Folders, inst: Instance, settings: dict) -> bool:
    """Whether something has to be downloaded before this instance can start."""
    vdir = f.versions / inst.version
    if _exe(vdir) is None:
        return True
    need = required_dotnet(vdir)
    return bool(need and settings.get("autoDownloadDotnet", True) and need not in dotnet_runtimes(f))


def fetch_missing(f: Folders, inst: Instance, settings: dict, progress: Progress) -> None:
    """Get the game version an instance is set to and the .NET it runs on."""
    vdir = f.versions / inst.version
    if _exe(vdir) is None:
        progress.text(f"Looking for Vintage Story {inst.version}")
        entry = next((v for v in available_versions(f, True) if v["version"] == inst.version), None)
        if entry is None:
            raise StepError(f"Vintage Story {inst.version} is not installed and can't be downloaded.")
        install_version(f, entry, progress)
    need = required_dotnet(vdir)
    if need and settings.get("autoDownloadDotnet", True) and need not in dotnet_runtimes(f):
        install_dotnet(f, need, progress)


def command(f: Folders, inst: Instance, settings: dict) -> tuple[list[str], dict, str]:
    """What starts an instance: ``(command, environment, folder)``."""
    vdir = f.versions / inst.version
    exe = _exe(vdir)
    if exe is None:
        raise StepError(f"Vintage Story {inst.version} is not installed.")
    env: dict[str, str | None] = {}
    if (vdir / "fonts.conf").exists():
        env["FONTCONFIG_FILE"] = str(vdir / "fonts.conf")
    if exe.name.endswith(".exe"):
        mono = shutil.which("mono")
        if not mono:
            raise StepError(f"Vintage Story {inst.version} is an old Mono build – install mono to run it.")
        cmd = [mono, str(exe)]
    else:
        cmd = [str(exe)]
        need = required_dotnet(vdir)
        if need:
            where = dotnet_runtimes(f).get(need)
            if where is None:
                raise StepError(f"Vintage Story {inst.version} needs the .NET {need} runtime. Install it with "
                                f"your package manager (e.g. dotnet-runtime-{need}.0) or enable automatic "
                                ".NET downloads in Settings → Vintage Story.")
            if where != "system":
                env["DOTNET_ROOT"] = where
    inst.data_path.mkdir(parents=True, exist_ok=True)
    cmd += ["--dataPath", str(inst.data_path), *split_command(inst.config.get("extraArgs") or "")]
    if inst.config.get("dedicatedGpu", settings.get("dedicatedGpu")):
        env.update(discrete_gpu_env())
    for k, v in (inst.config.get("envVars") or {}).items():
        env[str(k)] = str(v)
    wrappers = []
    if settings.get("gamemode") and shutil.which("gamemoderun"):
        wrappers.append("gamemoderun")
    if settings.get("mangohud") and shutil.which("mangohud"):
        wrappers += ["mangohud", "--dlsym"]
    return wrappers + cmd, env, str(vdir)


def game_icon(f: Folders) -> Path | None:
    """Vintage Story's own icon, from any installed version (not shipped with Playrax)."""
    for version in installed_versions(f):
        icon = f.versions / version / "assets" / "gameicon.png"
        if icon.exists():
            return icon
    return None


def instance_icon(f: Folders, inst: "Instance") -> Path | None:
    own = inst.dir / "icon.png"
    return own if own.exists() else game_icon(f)


# ── mod database ─────────────────────────────────────────────────────────────
#: How long a list is as good as new. An older one is still used at once, and
#: the newer one shown when it has come.
FRESH = 30 * 60
#: What of each mod the lists are kept for: the rest is three quarters of them.
_KEPT = ("modid", "assetid", "name", "summary", "author", "logo", "tags", "side", "type", "downloads", "follows",
         "trendingpoints", "lastreleased", "urlalias", "modidstrs")
_lists: dict[str, tuple[float, Any]] = {}
_fetching: set[str] = set()
_locks: dict[str, threading.Lock] = {}


def _kept_list(f: Folders, name: str, fetch: Callable[[], Any], on_newer: Callable[[], None] | None) -> Any:
    """A list from memory, else from disk, else from the server – and a newer one on its way if it is old."""
    path = f.cache / f"mods-{name}.json"
    key = str(path)
    with _locks.setdefault(key, threading.Lock()):
        when, data = _lists.get(key, (0.0, None))
        if data is None:
            data = read_json(path, None)
            if data is not None:
                when = path.stat().st_mtime
                _lists[key] = (when, data)

        def get_newer() -> Any:
            newer = fetch()
            f.cache.mkdir(parents=True, exist_ok=True)
            write_json(path, newer, indent=None)
            _lists[key] = (time.time(), newer)
            return newer

        if data is None:
            return get_newer()                   # and whoever else wants it waits for this one
        if time.time() - when > FRESH and key not in _fetching:
            _fetching.add(key)

            def behind() -> None:
                try:
                    changed = get_newer() != data
                except (StepError, OSError) as exc:
                    log.info("the mod list stays as old as it is: %s", exc)
                    changed = False
                finally:
                    _fetching.discard(key)
                if changed and on_newer is not None:
                    on_newer()
            threading.Thread(target=behind, name="vs-mod-list", daemon=True).start()
        return data


def mod_list(f: Folders, on_newer: Callable[[], None] | None = None) -> list[dict]:
    """Every mod there is. ``on_newer`` is called, on another thread, when a newer list has replaced this one."""
    return _kept_list(f, "all", lambda: [{k: m[k] for k in _KEPT if m.get(k) is not None}
                                         for m in _get_json(f"{MODDB}/api/mods").get("mods", [])], on_newer)


def mods_for(f: Folders, version: str, on_newer: Callable[[], None] | None = None) -> set[int]:
    """The ``modid`` of every mod with a release for ``version`` – all of 1.21's, for "1.21"."""
    def fetch() -> list[int]:
        tags = {g["name"]: g["tagid"] for g in _get_json(f"{MODDB}/api/gameversions").get("gameversions", [])}
        wanted = [tag for name, tag in tags.items() if name == version or
                  (version.count(".") == 1 and name.startswith(version + "."))]
        if not wanted:
            return []
        found = _get_json(f"{MODDB}/api/mods", **{"gameversions[]": wanted})
        return sorted(m["modid"] for m in found.get("mods", []))
    return set(_kept_list(f, re.sub(r"[^\w.-]", "_", version), fetch, on_newer))


def mod_details(mod_id: int | str) -> dict:
    return _get_json(f"{MODDB}/api/mod/{mod_id}").get("mod", {})


def mod_url(mod: dict) -> str:
    alias = mod.get("urlalias") or f"show/mod/{mod.get('assetid')}"
    return f"{MODDB}/{alias}"


def release_date(release: dict) -> str:
    raw = str(release.get("created") or "")
    return raw.split(" ")[0] if raw else ""


def compatible_release(mod: dict, version: str) -> dict | None:
    releases = mod.get("releases") or []
    exact = [r for r in releases if version in (r.get("tags") or [])]
    if exact:
        return exact[0]
    minor = ".".join(version.split(".")[:2])
    near = [r for r in releases if any(t.startswith(minor + ".") for t in r.get("tags") or [])]
    return near[0] if near else None


def mod_index(inst: Instance) -> dict:
    return read_json(inst.mods_dir / ".playrax-mods.json", {}) or {}


def install_mod(inst: Instance, mod: dict, release: dict, progress: Progress) -> str:
    """Fetch a release and put it in the place of whichever one was there.

    In that order: a download that fails must not cost the mod that worked.
    One that was switched off stays off.
    """
    inst.mods_dir.mkdir(parents=True, exist_ok=True)
    fresh = inst.mods_dir / f".{Path(release['filename']).name}.new"
    download(release["mainfile"], fresh, progress, f"Downloading {mod.get('name') or release.get('modidstr')}")
    return _put_in_place(inst, mod, release, fresh)


def _put_in_place(inst: Instance, mod: dict, release: dict, fresh: Path) -> str:
    """Have ``fresh`` be the mod's file, instead of whichever was."""
    name = Path(release["filename"]).name
    modid = release.get("modidstr") or str(mod.get("modid"))
    title = mod.get("name") or modid
    index = mod_index(inst)
    off = False
    there = installed_by_id(inst).get(str(modid).lower())        # one that was put in by hand, too
    for old in dict.fromkeys([name, *(f for f, info in index.items() if info.get("modid") == modid),
                              *([there["path"].name.removesuffix(OFF)] if there and there["path"].is_file() else [])]):
        off = off or (inst.mods_dir / (old + OFF)).exists()
        for path in (inst.mods_dir / old, inst.mods_dir / (old + OFF)):
            path.unlink(missing_ok=True)
        index.pop(old, None)
    fresh.rename(inst.mods_dir / (name + OFF if off else name))
    index[name] = {"modid": modid, "name": mod.get("name", ""), "version": release.get("modversion", ""),
                   "assetid": mod.get("assetid"), "releaseid": release.get("releaseid")}
    write_json(inst.mods_dir / ".playrax-mods.json", index)
    return title


def installed_by_id(inst: Instance) -> dict[str, dict]:
    """What is in the Mods folder by the mods' own ids: ``{modid: {path, version, releaseid, needs}}``."""
    index = mod_index(inst)
    out: dict[str, dict] = {}
    for path in installed_mods(inst):
        meta = read_mod_info(path)
        known = index.get(path.name.removesuffix(OFF)) or {}
        modid = str(meta.get("modid") or known.get("modid") or "").lower()
        if not modid:
            continue
        needs = meta.get("dependencies")
        out[modid] = {"path": path, "name": known.get("name") or meta.get("name") or path.name,
                      "version": str(known.get("version") or meta.get("version") or ""),
                      "releaseid": known.get("releaseid"),
                      "needs": {str(k).lower(): str(v or "") for k, v in needs.items()}
                      if isinstance(needs, dict) else {}}
    return out


def describe_mods(inst: Instance) -> list[tuple[Path, str, str]]:
    """``(file, name, version)`` for everything in the Mods folder."""
    index = mod_index(inst)
    out = []
    for path in installed_mods(inst):
        known = index.get(path.name.removesuffix(OFF)) or read_mod_info(path)
        out.append((path, str(known.get("name") or path.name.removesuffix(OFF)), str(known.get("version") or "")))
    return sorted(out, key=lambda m: m[1].lower())


#: What the game brings along itself. Every mod names at least the first.
BUILT_IN = {"game", "survival", "creative"}


def install_needed(inst: Instance, progress: Progress) -> tuple[list[str], list[str]]:
    """Fetch the mods the installed ones say they cannot do without: ``(what came, what could not)``.

    The game does not load a mod whose dependency is missing, and says so only
    in a log. What the fetched ones need in turn is looked at as well.
    """
    came: list[str] = []
    problems: list[str] = []
    tried: set[str] = set()
    while True:
        there = installed_by_id(inst)
        missing = {need: mod["name"] for mod in there.values() if not mod["path"].name.endswith(OFF)
                   for need in mod["needs"] if need not in there and need not in BUILT_IN and need not in tried}
        if not missing:
            return came, problems
        for need, wanted_by in missing.items():
            tried.add(need)
            try:
                mod = mod_details(need)
                release = compatible_release(mod, inst.version) if mod else None
                if release is None:
                    problems.append(f"{wanted_by} needs {mod.get('name') or need}, "
                                    f"which has no release for {inst.version}.")
                    continue
                came.append(install_mod(inst, mod, release, progress))
            except StepError as exc:
                problems.append(f"{wanted_by} needs {need}, which could not be fetched: {exc}")


# ── a whole queue at once ────────────────────────────────────────────────────
# The database does not say what a mod needs: only the mod itself does, in the
# file. So working a queue out means fetching it. That is done to one side,
# and what was fetched is what is put in place once somebody has agreed.
@dataclass
class Wanted:
    """One mod a queue comes to, fetched and waiting."""

    mod: dict
    release: dict
    file: Path
    #: The numbers of the mods it is there for. Empty for one that was picked.
    needed_by: list[str] = field(default_factory=list)
    replaces: str = ""

    @property
    def number(self) -> str:
        return str(self.mod.get("modid"))

    @property
    def title(self) -> str:
        return self.mod.get("name") or str(self.release.get("modidstr"))


@dataclass
class ModPlan:
    mods: list[Wanted] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    already: list[str] = field(default_factory=list)
    #: Needed, there, and switched off: ``(name, file, numbers of what needs it)``.
    switch_on: list[tuple[str, Path, list[str]]] = field(default_factory=list)


def _older(have: str, wanted: str) -> bool:
    """Whether ``have`` is less than ``wanted``. No version, or ``*``, is any at all."""
    return bool(wanted.strip("* ")) and bool(have) and version_key(have) < version_key(wanted)


def _staged(f: Folders, release: dict) -> Path:
    return f.cache / "queue" / f"{release.get('releaseid') or 0}-{Path(release['filename']).name}"


def _release_for(mod: dict, inst: Instance, at_least: str) -> dict | None:
    """The best release for the instance, and one that is new enough if there is such a one."""
    best = compatible_release(mod, inst.version)
    if best is None or not _older(str(best.get("modversion") or ""), at_least):
        return best
    enough = [r for r in mod.get("releases") or [] if not _older(str(r.get("modversion") or ""), at_least)]
    return compatible_release({"releases": enough}, inst.version) or best


def plan_mods(f: Folders, inst: Instance, chosen: list[tuple[dict, dict | None]], progress: Progress,
              workers: int = 4) -> ModPlan:
    """Fetch ``chosen`` and everything they need, and say what that is. Nothing is installed yet.

    ``chosen`` is ``(mod, release)``; without a release it is the best one for
    the instance.
    """
    plan = ModPlan()
    there = installed_by_id(inst)
    planned: dict[str, Wanted] = {}                  # by the mods' own ids, which is what they name each other by
    off: dict[str, tuple[str, Path, list[str]]] = {}
    titles: dict[str, str] = {}
    waiting: list[tuple[dict, dict | None, str]] = [(mod, release, "") for mod, release in chosen]
    seen: set[str] = set()

    def details(mod: dict) -> dict:
        return mod if mod.get("releases") else mod_details(mod.get("modid") or "") or mod

    while waiting:
        progress.check()
        ready: list[Wanted] = []
        for mod, release, asking in waiting:
            if release is None:
                progress.text(f"Looking at {mod.get('name') or mod.get('modid')}")
                mod = details(mod)
                release = compatible_release(mod, inst.version)
            if release is None:
                plan.problems.append(f"{mod.get('name') or mod.get('modid')} has no release for {inst.version}.")
                continue
            ready.append(Wanted(mod, release, _staged(f, release), [asking] if asking else []))

        def get(item: Wanted) -> None:
            if not item.file.is_file():
                item.file.parent.mkdir(parents=True, exist_ok=True)
                # Under a name of its own until it is whole.
                part = item.file.with_name(item.file.name + ".new")
                download(item.release["mainfile"], part, Progress(cancel=progress.cancel), "")
                part.rename(item.file)

        with ThreadPoolExecutor(workers) as pool:
            for item, answer in [(item, pool.submit(get, item)) for item in ready]:
                progress.text(f"Seeing what {item.title} needs")
                answer.result()
        waiting = []
        for item in ready:
            about = read_mod_info(item.file)
            modid = str(about.get("modid") or item.release.get("modidstr") or item.number).lower()
            titles[item.number] = item.title
            if modid in planned:
                planned[modid].needed_by += [n for n in item.needed_by if planned[modid].needed_by
                                             and n not in planned[modid].needed_by]
                continue
            old = there.get(modid)
            if old is not None:
                item.replaces = old["version"] or "?"
            planned[modid] = item
            plan.mods.append(item)
        for modid, item in list(planned.items()):
            if modid in seen:
                continue
            seen.add(modid)
            needs = read_mod_info(item.file).get("dependencies")
            for need, at_least in (needs.items() if isinstance(needs, dict) else ()):
                need, at_least = str(need).lower(), str(at_least or "")
                if need in BUILT_IN:
                    if need == "game" and _older(inst.version, at_least):
                        plan.problems.append(f"{item.title} is made for Vintage Story {at_least} or newer, and this "
                                             f"instance is {inst.version}.")
                    continue
                if need in planned:
                    if planned[need].needed_by and item.number not in planned[need].needed_by:
                        planned[need].needed_by.append(item.number)
                    continue
                have = there.get(need)
                if have is not None and not _older(have["version"], at_least):
                    if have["path"].name.endswith(OFF):
                        off.setdefault(need, (have["name"], have["path"], []))[2].append(item.number)
                    elif have["name"] not in plan.already:
                        plan.already.append(have["name"])
                    continue
                progress.text(f"Looking for what {item.title} needs")
                try:
                    mod = mod_details(need)
                except StepError as exc:
                    plan.problems.append(f"{item.title} needs {need}, which could not be looked up: {exc}")
                    continue
                release = _release_for(mod, inst, at_least) if mod else None
                name = (mod or {}).get("name") or need
                if release is None:
                    plan.problems.append(f"{item.title} needs {name}, which has no release for {inst.version}.")
                    continue
                if _older(str(release.get("modversion") or ""), at_least):
                    plan.problems.append(f"{item.title} needs {name} {at_least} or newer. The newest for "
                                         f"{inst.version} is {release.get('modversion')}.")
                    if have is not None:
                        continue
                waiting.append((mod, release, item.number))
    plan.switch_on = [found for modid, found in off.items() if modid not in planned]
    return plan


def install_planned(f: Folders, inst: Instance, mods: list[Wanted], switch_on, progress: Progress) -> None:
    """Put what :func:`plan_mods` fetched in the Mods folder. All of it is here already, so this is quick."""
    inst.mods_dir.mkdir(parents=True, exist_ok=True)
    missing = [item for item in mods if not item.file.is_file()]
    for item in missing:                             # somebody has cleaned up in the meantime
        item.file.parent.mkdir(parents=True, exist_ok=True)
        download(item.release["mainfile"], item.file, progress, f"Downloading {item.title}")
    progress.check()
    for n, item in enumerate(mods, start=1):
        fresh = inst.mods_dir / f".{Path(item.release['filename']).name}.new"
        shutil.move(str(item.file), str(fresh))
        _put_in_place(inst, item.mod, item.release, fresh)
        progress.text(f"Installing {item.title}", n, len(mods))
    for _name, path, _asking in switch_on:
        if path.exists():
            set_mod_enabled(path, True)
    shutil.rmtree(f.cache / "queue", ignore_errors=True)


def remove_mod(inst: Instance, path: Path) -> None:
    """Take a mod out: into the bin where there is one."""
    from PySide6.QtCore import QFile
    index = mod_index(inst)
    if index.pop(path.name.removesuffix(OFF), None) is not None:
        write_json(inst.mods_dir / ".playrax-mods.json", index)
    done = QFile.moveToTrash(str(path))
    if done[0] if isinstance(done, tuple) else done:
        return
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def mod_updates(inst: Instance) -> list[dict]:
    """The installed mods with a newer release for this instance's version: ``[{name, version, mod, release}]``."""
    there = {k: m for k, m in installed_by_id(inst).items() if m["version"] and not m["path"].is_dir()}
    if not there:
        return []
    asked = ",".join(f"{modid}@{mod['version']}" for modid, mod in there.items())
    newer = _get_json(f"{MODDB}/api/updates", mods=asked).get("updates") or {}
    if not isinstance(newer, dict):              # an empty answer is an empty list
        return []

    def look(modid: str) -> dict | None:
        """The newest anywhere is what the server names. What is wanted is the newest that runs here."""
        mod = mod_details(modid)
        release = compatible_release(mod, inst.version)
        have = there[modid]["version"]
        if release is None or version_key(str(release.get("modversion") or "")) <= version_key(have):
            return None
        return {"name": there[modid]["name"], "version": have, "mod": mod, "release": release}

    with ThreadPoolExecutor(6) as pool:
        found = pool.map(look, [m for m in newer if m in there])
        return sorted((u for u in found if u), key=lambda u: u["name"].lower())


def installed_mods(inst: Instance) -> list[Path]:
    """Everything in the Mods folder, on or off, by name."""
    if not inst.mods_dir.is_dir():
        return []
    return sorted((p for p in inst.mods_dir.iterdir() if not p.name.startswith(".")),
                  key=lambda p: p.name.lower())


def set_mod_enabled(path: Path, enabled: bool) -> Path:
    """Switch a mod by renaming it, which is all the game looks at. Where it is now."""
    is_on = not path.name.endswith(OFF)
    if enabled == is_on:
        return path
    target = path.with_name(path.name.removesuffix(OFF) if enabled else path.name + OFF)
    if target.exists():
        raise FileExistsError(f"There is already a file called {target.name}.")
    return path.rename(target)


def read_mod_info(path: Path) -> dict:
    """``modinfo.json`` of a mod zip (name, version, description)."""
    import zipfile
    try:
        if path.is_dir():
            raw = (path / "modinfo.json").read_text(encoding="utf-8-sig")
        else:
            with zipfile.ZipFile(path) as zf:
                name = next((n for n in zf.namelist() if n.lower() == "modinfo.json"), None)
                if name is None:
                    return {}
                raw = zf.read(name).decode("utf-8-sig", "replace")
        data = json.loads(raw, strict=False)
        return {k.lower(): v for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError, zipfile.BadZipFile):
        return {}
