"""Arknights: Endfield – the official files, dwProton, and optional XXMI mods.

The game comes straight from Gryphline's own CDN: Playrax asks their API for
the current version, downloads its packs (checking each one's MD5), unpacks
them and runs the result under dwProton. Mods are 3dmigoto's, from the builds
XXMI publishes: Playrax keeps them current and puts them beside the game, where
the game loads them itself.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tarfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from playrax.api import paths
from playrax.api import run as gamekit
from playrax.api import require
from playrax.api.run import Progress, StepError
from playrax.api import read_json, write_json

# The 3dmigoto mod loader, named in this extension's manifest.
migoto = require("migoto_mods")

BASE = paths.INSTALLED_GAMES_DIR / "arknights_endfield"
GAME_DIR = BASE / "game"
DOWNLOAD_DIR = GAME_DIR / "_download"
PROTON_DIR = BASE / "proton"
MIGOTO_DIR = BASE / "migoto"
PREFIX = paths.PREFIXES_DIR / "Arknights Endfield"
SETTINGS_FILE = BASE / "settings.json"

GAME_APPCODE = "YDUTE5gscDZ229CW"
CHANNEL, SUB_CHANNEL, DEVICE_ID = "6", "9999", "llauncher"
BATCH_PROXY_URL = "https://launcher.gryphline.com/api/proxy/batch_proxy"
DWPROTON_URL = "https://dawn.wine/api/v1/repos/dawn-winery/dwproton/releases"

DEFAULTS = {"use_xxmi": True, "use_gamemode": False, "use_mangohud": False, "use_wayland": True,
            "use_dxvk_async": True, "disable_fsync": False, "disable_esync": False,
            "download_max_concurrent": 4, "custom_env_vars": "", "custom_launch_args": "",
            "skip_volatile_check": False,
            "installed_version": ""}


def settings() -> dict:
    return {**DEFAULTS, **(read_json(SETTINGS_FILE, {}) or {})}


def save_settings(values: dict) -> None:
    BASE.mkdir(parents=True, exist_ok=True)
    write_json(SETTINGS_FILE, values)


def _session() -> requests.Session:
    s = requests.Session()
    retry = Retry(total=3, backoff_factor=0.5, status_forcelist=[500, 502, 503, 504])
    adapter = HTTPAdapter(max_retries=retry, pool_connections=10, pool_maxsize=10)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    s.headers.update(gamekit.UA)
    return s


http = _session()


GAME_EXE = "Endfield.exe"


def game_exe() -> Path:
    return GAME_DIR / GAME_EXE


def is_installed() -> bool:
    return game_exe().exists()


# ── the game's own API ───────────────────────────────────────────────────────
def latest_version(current: str = "") -> dict:
    payload = {"seq": "1", "proxy_reqs": [{"kind": "get_latest_game", "get_latest_game_req": {
        "version": current, "appcode": GAME_APPCODE, "channel": CHANNEL,
        "sub_channel": SUB_CHANNEL, "device_id": DEVICE_ID}}]}
    answer = http.post(BATCH_PROXY_URL, json=payload, timeout=30).json()
    replies = answer.get("proxy_rsps") or []
    data = replies[0].get("get_latest_game_rsp") if replies else None
    if not data:
        raise StepError("Gryphline's launcher API did not answer with a version.")
    return {"version": data["version"], "packs": (data.get("pkg") or {}).get("packs", []),
            "diff_packs": (data.get("diff_pkg") or {}).get("packs", [])}


# ── proton ───────────────────────────────────────────────────────────────────
def installed_proton() -> Path | None:
    if not PROTON_DIR.is_dir():
        return None
    builds = [p for p in PROTON_DIR.iterdir() if p.is_dir() and (p / "proton").exists()]
    return sorted(builds)[-1] if builds else None


def install_proton(progress: Progress) -> Path:
    existing = installed_proton()
    if existing is not None:
        progress.line(f"Using {existing.name}.")
        return existing
    progress.text("Looking for a dwProton build")
    release = http.get(f"{DWPROTON_URL}/latest", timeout=30).json()
    asset = next((a for a in release.get("assets", [])
                  if "x86_64" in a["name"] and a["name"].endswith(".tar.xz")), None)
    if asset is None:
        raise StepError("No suitable dwProton build was offered by dawn.wine.")
    archive = PROTON_DIR / asset["name"]
    gamekit.download(asset["browser_download_url"], archive, progress,
                     f"Downloading {release.get('tag_name', 'dwProton')}")
    progress.text("Unpacking dwProton")
    with tarfile.open(archive, "r:xz") as tf:
        tf.extractall(PROTON_DIR, filter="data")
    archive.unlink(missing_ok=True)
    build = installed_proton()
    if build is None:
        raise StepError("The dwProton archive had no proton binary in it.")
    return build


# ── downloading the game ─────────────────────────────────────────────────────
def _md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _download_pack(pack: dict, dest: Path, progress: Progress) -> Path:
    name = Path(urlparse(pack["url"]).path).name
    target = dest / name
    if target.exists() and _md5(target) == pack.get("md5"):
        progress.line(f"{name} is already here and checks out.")
        return target
    with http.get(pack["url"], stream=True, timeout=(15, 60)) as r, open(target, "wb") as f:
        r.raise_for_status()
        for chunk in r.iter_content(1 << 20):
            progress.check()
            if chunk:
                f.write(chunk)
    if pack.get("md5") and _md5(target) != pack["md5"]:
        target.unlink(missing_ok=True)
        raise StepError(f"{name} did not download correctly (checksum mismatch).")
    return target


def download_game(progress: Progress, *, repair: bool = False) -> str:
    cfg = settings()
    current = "" if repair else str(cfg.get("installed_version") or "")
    progress.text("Asking Gryphline for the current version")
    info = latest_version(current)
    version = info["version"]
    if current and version == current and is_installed() and not repair:
        progress.line(f"Endfield {version} is already up to date.")
        return version
    packs = info["diff_packs"] if (not repair and current and info["diff_packs"]) else info["packs"]
    if not packs:
        raise StepError("The API offered no packages to download.")
    size = sum(p.get("size", 0) for p in packs) / (1024 ** 3)
    progress.line(f"{'Updating to' if current else 'Installing'} {version} ({size:.1f} GB in "
                  f"{len(packs)} packages)")
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    done = 0
    workers = max(1, min(int(cfg.get("download_max_concurrent") or 4), len(packs)))
    files: list[Path] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_download_pack, pack, DOWNLOAD_DIR, progress): pack for pack in packs}
        try:
            for future in as_completed(futures):
                files.append(future.result())
                done += 1
                progress.text(f"Downloading Endfield {version}", done, len(packs))
        except BaseException:
            for future in futures:
                future.cancel()
            raise
    sz = gamekit.seven_zip()
    if sz is None:
        raise StepError("7-Zip is needed to unpack the game (package “7zip” or “p7zip”).")
    GAME_DIR.mkdir(parents=True, exist_ok=True)
    for i, archive in enumerate(sorted(files), 1):
        progress.text(f"Unpacking {archive.name}", i, len(files))
        gamekit.run([sz, "x", "-y", f"-o{GAME_DIR}", str(archive)], progress,
                    text=f"Unpacking {archive.name}")
        archive.unlink(missing_ok=True)
    shutil.rmtree(DOWNLOAD_DIR, ignore_errors=True)
    cfg["installed_version"] = version
    save_settings(cfg)
    return version


# ── XXMI (mods) ──────────────────────────────────────────────────────────────
# 3dmigoto, kept current by the ``migoto_mods`` extension: a d3d11 wrapper in the
# game's own folder, which the game loads itself. No launcher, no injector.
def loader() -> migoto.ModLoader:
    return migoto.ModLoader("EFMI", MIGOTO_DIR, GAME_DIR)


def xxmi_ready() -> bool:
    return loader().ready()


def install_xxmi(progress: Progress) -> None:
    mods = loader()
    mods.install(progress)


def xxmi_update_waiting() -> bool:
    return xxmi_ready() and loader().update_available()


# ── launching ────────────────────────────────────────────────────────────────
def environment() -> dict:
    cfg = settings()
    steam_root = Path.home() / ".steam" / "steam"
    env = dict(os.environ)
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    env.update({
        "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(steam_root if steam_root.exists() else PROTON_DIR),
        "STEAM_COMPAT_DATA_PATH": str(PREFIX),
        "PROTON_USE_WINED3D": "0",
        "WINEDLLOVERRIDES": "d3dcompiler_47=n,b",
        "DXVK_LOG_LEVEL": "none",
    })
    if cfg.get("use_dxvk_async", True):
        env["DXVK_ASYNC"] = "1"
    if cfg.get("use_wayland", True):
        env["PROTON_ENABLE_WAYLAND"] = "1"
    if cfg.get("disable_esync"):
        env["PROTON_NO_ESYNC"] = "1"
    if cfg.get("disable_fsync"):
        env["PROTON_NO_FSYNC"] = "1"
    if cfg.get("skip_volatile_check"):
        # Endfield's anti-cheat probes for a Windows kernel feature Wine does
        # not have; this is the hole dwProton leaves for exactly that.
        env["WINE_CANONICAL_HOLE"] = "skip_volatile_check"
    if Path("/dev/ntsync").exists():
        env["PROTON_ENABLE_NTSYNC"] = "1"
    if cfg.get("use_gamemode"):
        env["GAMEMODERUN"] = "1"
    if cfg.get("use_mangohud"):
        env.update({"MANGOHUD": "1", "MANGOHUD_DLSYM": "1"})
    for line in str(cfg.get("custom_env_vars") or "").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip()
    return env


def launch_command() -> tuple[list[str], dict, str]:
    cfg = settings()
    proton = installed_proton()
    if proton is None or not is_installed():
        raise StepError("Arknights: Endfield is not fully installed yet.")
    PREFIX.mkdir(parents=True, exist_ok=True)
    extra = [a for a in str(cfg.get("custom_launch_args") or "").split() if a]
    env = environment()
    mods = loader()
    if cfg.get("use_xxmi", True) and xxmi_ready():
        # 3dmigoto goes beside the game and the prefix is told to prefer it;
        # dwProton then starts the game exactly as it always does.
        mods.deploy(GAME_EXE, prefix=PREFIX / "pfx" if (PREFIX / "pfx").is_dir() else PREFIX)
    else:
        mods.remove_from_game()
    cmd = [str(proton / "proton"), "run", str(game_exe()), "-force-d3d11", *extra]
    return cmd, env, str(GAME_DIR)
