"""Minecraft instances: ``<mc root>/instances/<folder>/instance.json`` + the game directory.

The file format is the one the 1.x launcher wrote (so existing instances keep
working); settings that the 1.x launcher stored but never applied are honoured
now. Grouped settings only apply when their ``override…`` flag is set, else
the extension-wide defaults are used.
"""

from __future__ import annotations

import logging
import re
import shutil
import time
from pathlib import Path
from typing import Any

from playrax.api import read_json, write_json

from . import versions as V

log = logging.getLogger("playrax.ext.minecraft_java")

CONFIG = "instance.json"

# Extension-wide defaults (Settings → Minecraft), used unless an instance overrides them.
GLOBAL_DEFAULTS: dict[str, Any] = {
    "username": "Player",
    "minMemory": 512,
    "maxMemory": 4096,
    "jvmArgs": "",
    "autoDownloadJava": True,
    "windowWidth": 0,
    "windowHeight": 0,
    "enableGameMode": False,
    "enableMangoHud": False,
    "useZink": False,
    "useDiscreteGpu": False,
    "waylandX11Compat": True,
    "showSnapshots": False,
    "showOldVersions": False,
    "libraryEntries": False,
    "downloadWorkers": 8,
}

# override flag → keys it controls
GROUPS: dict[str, tuple[str, ...]] = {
    "overrideJava": ("javaExecutable",),
    "overrideMemory": ("minMemory", "maxMemory"),
    "overrideJvmArgs": ("jvmArgs", "additionalArgs"),
    "overrideWindow": ("windowWidth", "windowHeight", "launchMaximised"),
    "overridePerformance": ("enableGameMode", "enableMangoHud", "useZink", "useDiscreteGpu"),
    "overrideCommands": ("preLaunchCommand", "wrapperCommand", "postExitCommand"),
    "overrideNativeLibs": ("useSystemGlfw", "systemGlfwPath", "useSystemOpenAL", "systemOpenAlPath"),
}


def _parse_memory(value: Any) -> int:
    """``"4G"`` / ``"2048M"`` / ``4096`` → MiB."""
    if isinstance(value, (int, float)):
        return int(value)
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([gGmMkK]?)", str(value or ""))
    if not m:
        return 0
    num, unit = float(m.group(1)), m.group(2).lower()
    return int(num * 1024) if unit == "g" else int(num / 1024) if unit == "k" else int(num)


def safe_folder_name(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    return cleaned or "Instance"


class Instance:
    def __init__(self, folder: Path):
        self.dir = folder
        self.config: dict = read_json(folder / CONFIG, {}) or {}
        self._migrate()

    # ── identity ──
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
    def game_dir(self) -> Path:
        return self.dir

    @property
    def mc_version(self) -> str:
        cached = self.config.get("_mc")
        if cached and self.config.get("_mc_for") == self.version:
            return cached
        mc = V.base_version(self.version) if self.version else ""
        self.config["_mc"], self.config["_mc_for"] = mc, self.version
        return mc

    @property
    def loader(self) -> tuple[str, str]:
        return V.loader_of(self.version) if self.version else ("none", "")

    def describe(self) -> str:
        loader, lv = self.loader
        mc = self.mc_version or "?"
        if loader == "none":
            return f"Minecraft {mc}"
        return f"{mc} · {V.LOADER_NAMES.get(loader, loader)} {lv}".strip()

    # ── persistence ──
    def _migrate(self) -> None:
        cfg = self.config
        changed = False
        java = cfg.get("javaExecutable")
        if java and java != "java" and "overrideJava" not in cfg:
            cfg["overrideJava"] = True           # 1.x stored it without the flag
            changed = True
        if "memory" in cfg:
            mib = _parse_memory(cfg.pop("memory"))
            if mib and mib != GLOBAL_DEFAULTS["maxMemory"] and "overrideMemory" not in cfg:
                cfg["overrideMemory"] = True
                cfg["maxMemory"] = mib
                cfg.setdefault("minMemory", min(512, mib))
            changed = True
        if cfg.get("useSystemGlfw") and "overrideNativeLibs" not in cfg:
            cfg["overrideNativeLibs"] = True
            changed = True
        if changed and (self.dir / CONFIG).exists():
            self.save()

    def save(self) -> None:
        data = {k: v for k, v in self.config.items() if not k.startswith("_")}
        write_json(self.dir / CONFIG, data)

    def reload(self) -> None:
        self.config = read_json(self.dir / CONFIG, {}) or {}
        self._migrate()

    def set(self, key: str, value: Any, *, save: bool = True) -> None:
        if value is None:
            self.config.pop(key, None)
        else:
            self.config[key] = value
        if save:
            self.save()

    # ── effective settings ──
    def setting(self, key: str, global_settings: dict) -> Any:
        """Instance value if its group is overridden (or the key is ungrouped), else the global one."""
        for flag, keys in GROUPS.items():
            if key in keys:
                if self.config.get(flag):
                    return self.config.get(key, global_settings.get(key, GLOBAL_DEFAULTS.get(key)))
                return global_settings.get(key, GLOBAL_DEFAULTS.get(key))
        if key in self.config:
            return self.config[key]
        return global_settings.get(key, GLOBAL_DEFAULTS.get(key))

    def username(self, global_settings: dict) -> str:
        name = str(self.config.get("username") or "").strip()
        if not name or (name == "Player" and not self.config.get("overrideUsername")):
            name = str(global_settings.get("username") or "Player")
        return name

    # ── bookkeeping ──
    @property
    def total_seconds(self) -> int:
        return int(self.config.get("totalTimePlayed", 0) or 0)

    @property
    def last_played(self) -> float:
        value = float(self.config.get("lastPlayed", 0) or 0)
        if not value:
            # Instances from the 1.x launcher never recorded it; their logs tell us.
            for log_file in (self.dir / "logs" / "latest.log", self.dir / "instance.log"):
                try:
                    value = max(value, log_file.stat().st_mtime)
                except OSError:
                    pass
        return value

    def record_session(self, seconds: int) -> None:
        self.reload()
        if self.config.get("recordGameTime", True):
            self.config["totalTimePlayed"] = self.total_seconds + int(seconds)
        self.config["lastPlayed"] = time.time()
        self.save()

    @property
    def notes_file(self) -> Path:
        return self.dir / "notes.txt"

    @property
    def icon_path(self) -> Path | None:
        icon = self.config.get("icon")
        if icon and Path(icon).is_file():
            return Path(icon)
        local = self.dir / "icon.png"
        return local if local.is_file() else None


# ── collection helpers ───────────────────────────────────────────────────────
def list_all() -> list[Instance]:
    if not V.INSTANCES_DIR.is_dir():
        return []
    out = []
    for d in sorted(V.INSTANCES_DIR.iterdir(), key=lambda p: p.name.lower()):
        if d.is_dir() and (d / CONFIG).exists():
            try:
                out.append(Instance(d))
            except Exception:
                log.exception("broken instance %s", d)
    return out


def get(instance_id: str) -> Instance | None:
    d = V.INSTANCES_DIR / instance_id
    return Instance(d) if (d / CONFIG).exists() else None


def unique_folder(name: str) -> Path:
    base = safe_folder_name(name)
    candidate = V.INSTANCES_DIR / base
    n = 2
    while candidate.exists():
        candidate = V.INSTANCES_DIR / f"{base} ({n})"
        n += 1
    return candidate


def create(name: str, version_id: str, extra: dict | None = None) -> Instance:
    V.ensure_dirs()
    folder = unique_folder(name)
    folder.mkdir(parents=True)
    cfg = {"name": name, "version": version_id, "created": time.time()}
    cfg.update(extra or {})
    write_json(folder / CONFIG, cfg)
    return Instance(folder)


def duplicate(inst: Instance, new_name: str) -> Instance:
    folder = unique_folder(new_name)
    shutil.copytree(inst.dir, folder, symlinks=True,
                    ignore=shutil.ignore_patterns("logs", "crash-reports", "*.log"))
    copy = Instance(folder)
    copy.config.update({"name": new_name, "created": time.time(), "totalTimePlayed": 0})
    copy.config.pop("lastPlayed", None)
    copy.save()
    return copy


def delete(inst: Instance) -> None:
    """Move to the desktop trash when possible, so a misclick is recoverable."""
    try:
        from PySide6.QtCore import QFile
        if QFile.moveToTrash(str(inst.dir)):
            return
    except Exception:
        pass
    shutil.rmtree(inst.dir)
