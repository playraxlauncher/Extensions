"""Vintage Story: versions, installs, .NET, instances, launching and the mod database."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tarfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import requests

from playrax.api import paths as app_paths
from playrax.api import read_json, write_json
from playrax.api.run import version_key

log = logging.getLogger("playrax.ext.vintage_story")

API_STABLE = "https://api.vintagestory.at/stable.json"
API_UNSTABLE = "https://api.vintagestory.at/unstable.json"
MODDB = "https://mods.vintagestory.at"
DOTNET_META = "https://builds.dotnet.microsoft.com/dotnet/release-metadata/{major}.0/releases.json"
UA = {"User-Agent": "Playrax/2.0 (github.com/SwightsNotFound/Playrax)"}
LEGACY_CONFIG = Path.home() / ".vs_launcher" / "config.json"


class Cancelled(Exception):
    pass


class VSError(Exception):
    """Readable failure shown to the user."""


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
    # The config is what made this folder look adoptable; with it gone nothing
    # points here again.
    LEGACY_CONFIG.unlink(missing_ok=True)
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


# ── progress ─────────────────────────────────────────────────────────────────
class Progress:
    def __init__(self, cb: Callable[[str, int, int], None] | None = None, cancel: threading.Event | None = None):
        self.cb = cb
        self.cancel = cancel or threading.Event()
        self._last = 0.0

    def check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled()

    def report(self, text: str, done: int = 0, total: int = 0, force: bool = False) -> None:
        self.check()
        now = time.monotonic()
        if self.cb and (force or now - self._last > 0.15 or done >= total):
            self._last = now
            try:
                self.cb(text, done, total)
            except Exception:
                pass


def _get_json(url: str, **params) -> Any:
    try:
        r = requests.get(url, params=params or None, headers=UA, timeout=30)
        r.raise_for_status()
        return r.json()
    except (requests.RequestException, ValueError) as exc:
        raise VSError(f"{url}: {exc}") from exc


def _download(url: str, dest: Path, progress: Progress, text: str, *, md5: str = "", sha512: str = "") -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    h = hashlib.md5() if md5 else hashlib.sha512() if sha512 else None
    try:
        with requests.get(url, headers=UA, stream=True, timeout=(15, 60)) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length") or 0)
            done = 0
            with open(tmp, "wb") as fh:
                for chunk in r.iter_content(1 << 16):
                    progress.check()
                    fh.write(chunk)
                    if h:
                        h.update(chunk)
                    done += len(chunk)
                    progress.report(text, done, total)
    except Cancelled:
        tmp.unlink(missing_ok=True)
        raise
    except (requests.RequestException, OSError) as exc:
        tmp.unlink(missing_ok=True)
        raise VSError(f"Download failed: {exc}") from exc
    if h is not None and h.hexdigest().lower() != (md5 or sha512).lower():
        tmp.unlink(missing_ok=True)
        raise VSError(f"The download of {dest.name} is corrupted (checksum mismatch) – please try again.")
    os.replace(tmp, dest)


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
    except VSError as exc:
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


def install_version(f: Folders, entry: dict, progress: Progress) -> Path:
    ensure(f)
    target = f.versions / entry["version"]
    if _exe(target) is not None:
        return target
    archive = f.downloads / entry["filename"]
    if not archive.exists():
        _download(entry["url"], archive, progress, f"Downloading Vintage Story {entry['version']}",
                  md5=entry.get("md5", ""))
    progress.report(f"Unpacking Vintage Story {entry['version']}", force=True)
    tmp = f.versions / f".{entry['version']}.unpacking"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        with tarfile.open(archive) as tar:
            members = tar.getmembers()
            for i, m in enumerate(members):
                progress.check()
                parts = Path(m.name).parts
                if not parts or m.name.startswith("/") or ".." in parts:
                    continue
                m.name = str(Path(*parts[1:])) if len(parts) > 1 and parts[0].lower() == "vintagestory" else m.name
                if not m.name or m.name == ".":
                    continue
                tar.extract(m, tmp, filter="data" if hasattr(tarfile, "data_filter") else None)
                if i % 50 == 0:
                    progress.report(f"Unpacking Vintage Story {entry['version']}", i, len(members))
    except (tarfile.TarError, OSError) as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        archive.unlink(missing_ok=True)
        raise VSError(f"Unpacking failed: {exc}") from exc
    if target.exists():
        shutil.rmtree(target)
    tmp.rename(target)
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
        raise VSError(f"Microsoft offers no Linux download for .NET {major}")
    archive = f.downloads / f"dotnet-runtime-{runtime.get('version', major)}-linux-x64.tar.gz"
    _download(file["url"], archive, progress, f"Downloading .NET {runtime.get('version', major)}",
              sha512=file.get("hash", ""))
    progress.report(f"Installing .NET {major}", force=True)
    f.dotnet.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as tar:
        tar.extractall(f.dotnet, filter="data" if hasattr(tarfile, "data_filter") else None)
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
def prepare(f: Folders, inst: Instance, settings: dict, progress: Progress,
            available: list[dict] | None = None) -> tuple[list[str], dict, str]:
    vdir = f.versions / inst.version
    if _exe(vdir) is None:
        entry = next((v for v in (available or available_versions(f, True)) if v["version"] == inst.version), None)
        if entry is None:
            raise VSError(f"Vintage Story {inst.version} is not installed and can't be downloaded.")
        install_version(f, entry, progress)
    exe = _exe(vdir)
    env: dict[str, str | None] = {}
    if (vdir / "fonts.conf").exists():
        env["FONTCONFIG_FILE"] = str(vdir / "fonts.conf")
    need = required_dotnet(vdir)
    if exe.name.endswith(".exe"):
        mono = shutil.which("mono")
        if not mono:
            raise VSError(f"Vintage Story {inst.version} is an old Mono build – install mono to run it.")
        cmd = [mono, str(exe)]
    else:
        cmd = [str(exe)]
        if need:
            runtimes = dotnet_runtimes(f)
            where = runtimes.get(need)
            if where is None:
                if not settings.get("autoDownloadDotnet", True):
                    raise VSError(f"Vintage Story {inst.version} needs the .NET {need} runtime. Install it with "
                                  f"your package manager (e.g. dotnet-runtime-{need}.0) or enable automatic "
                                  ".NET downloads in Settings → Vintage Story.")
                where = install_dotnet(f, need, progress)
            if where != "system":
                env["DOTNET_ROOT"] = where
    inst.data_path.mkdir(parents=True, exist_ok=True)
    cmd += ["--dataPath", str(inst.data_path)]
    extra = inst.config.get("extraArgs") or ""
    if extra.strip():
        from playrax.api.run import split_command
        cmd += split_command(extra)
    if inst.config.get("dedicatedGpu", settings.get("dedicatedGpu")):
        env.update({"DRI_PRIME": "1", "__NV_PRIME_RENDER_OFFLOAD": "1", "__GLX_VENDOR_LIBRARY_NAME": "nvidia"})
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
_gameversion_tags: dict[str, int] | None = None


def gameversion_tag(version: str) -> int | None:
    global _gameversion_tags
    if _gameversion_tags is None:
        try:
            data = _get_json(f"{MODDB}/api/gameversions")
            _gameversion_tags = {g["name"]: g["tagid"] for g in data.get("gameversions", [])}
        except VSError:
            _gameversion_tags = {}
    return _gameversion_tags.get(version)


def search_mods(text: str, version: str = "", order: str = "downloads") -> list[dict]:
    params: dict[str, Any] = {"orderby": order, "orderdirection": "desc"}
    if text:
        params["text"] = text
    tag = gameversion_tag(version) if version else None
    if tag is not None:
        params["gameversion"] = tag
    return _get_json(f"{MODDB}/api/mods", **params).get("mods", [])[:150]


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
    inst.mods_dir.mkdir(parents=True, exist_ok=True)
    index = mod_index(inst)
    modid = release.get("modidstr") or str(mod.get("modid"))
    for fname, info in list(index.items()):
        if info.get("modid") == modid and fname != release["filename"]:
            for p in (inst.mods_dir / fname, inst.mods_dir / (fname + ".disabled")):
                p.unlink(missing_ok=True)
            index.pop(fname, None)
    _download(release["mainfile"], inst.mods_dir / release["filename"], progress,
              f"Downloading {mod.get('name', modid)}")
    index[release["filename"]] = {"modid": modid, "name": mod.get("name", ""), "version": release.get("modversion", ""),
                                  "assetid": mod.get("assetid"), "releaseid": release.get("releaseid")}
    write_json(inst.mods_dir / ".playrax-mods.json", index)
    return mod.get("name", modid)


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
