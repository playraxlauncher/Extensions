"""BedrockOnLinux: downloading it, keeping it current, and starting the game.

BedrockOnLinux (MIT, github.com/Wyze3306/BedrockOnLinux) runs the *Windows*
build of Minecraft Bedrock under its own Wine/Proton engine, with real Xbox
sign-in, friends, servers and Realms. The game itself is downloaded from the
Microsoft Store with your own account – neither BedrockOnLinux nor Playrax
ships any Minecraft files, so you need an account that owns the game.

Everything it writes stays in Playrax's own folder for this game (BOL_HOME),
so the game, its Windows environment and your worlds sit with Playrax's other
games instead of somewhere in your home folder.
"""

from __future__ import annotations

import os
import shutil
import stat
import time
from pathlib import Path

from playrax.api import paths
from playrax.api import run as gamekit
from playrax.api.run import Progress, StepError
from playrax.api import read_json, write_json

REPO = "Wyze3306/BedrockOnLinux"
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases/latest"
PROJECT_PAGE = f"https://github.com/{REPO}"

BASE = paths.INSTALLED_GAMES_DIR / "minecraft_bedrock"
APPIMAGE = BASE / "BedrockOnLinux.AppImage"
BOL_HOME = BASE / "home"
STATE = BASE / "bedrock-on-linux.json"
UPDATE_EVERY = 12 * 3600


def state() -> dict:
    return read_json(STATE, {}) or {}


def save(**values) -> None:
    BASE.mkdir(parents=True, exist_ok=True)
    write_json(STATE, {**state(), **values})


def installed() -> bool:
    return APPIMAGE.exists()


def game_ready() -> bool:
    """Whether BedrockOnLinux already has a Minecraft build to start."""
    settings = read_json(BOL_HOME / "settings.json", {}) or {}
    game_dir = settings.get("game_dir")
    return bool(game_dir) and Path(game_dir, "Minecraft.Windows.exe").exists()


def update_due() -> bool:
    return installed() and time.time() - float(state().get("checked") or 0) > UPDATE_EVERY


# ── release ──────────────────────────────────────────────────────────────────
def latest_release() -> dict:
    return gamekit.get_json(RELEASES_API)


def asset(release: dict, suffix: str) -> dict | None:
    for a in release.get("assets", []):
        if str(a.get("name", "")).lower().endswith(suffix.lower()):
            return a
    return None


def published_sha256(release: dict, name: str) -> str:
    """The AppImage's digest from the release's SHA256SUMS file (empty if absent)."""
    sums = asset(release, "SHA256SUMS")
    if sums is None:
        return ""
    try:
        import requests
        r = requests.get(sums["browser_download_url"], headers=gamekit.UA, timeout=30)
        r.raise_for_status()
        text = r.text
    except Exception:
        return ""
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == name:
            return parts[0].lower()
    return ""


def fetch(progress: Progress, *, force: bool = False) -> str:
    """Download BedrockOnLinux if it is missing or out of date. Returns its version."""
    progress.text("Looking for the newest BedrockOnLinux")
    try:
        release = latest_release()
    except Exception as exc:
        if installed() and not force:
            progress.line(f"Could not check for updates ({exc}) – using the copy you have.")
            return str(state().get("version") or "")
        raise StepError(f"BedrockOnLinux could not be downloaded: {exc}")
    version = str(release.get("tag_name", "")).lstrip("v")
    if installed() and version == state().get("version") and not force:
        save(checked=time.time())
        progress.line(f"BedrockOnLinux {version} is already the newest.")
        return version
    item = asset(release, ".AppImage")
    if item is None:
        raise StepError(f"That BedrockOnLinux release has no AppImage – see {PROJECT_PAGE}/releases")
    want = published_sha256(release, item["name"])
    gamekit.download(item["browser_download_url"], APPIMAGE, progress,
                     f"Downloading BedrockOnLinux {version}", sha256=want)
    if not want:
        progress.line("Note: the release published no checksum for this file.")
    APPIMAGE.chmod(APPIMAGE.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    save(version=version, checked=time.time(), installed=True)
    progress.line(f"BedrockOnLinux {version} is in place.")
    return version


def environment() -> dict:
    env = dict(os.environ)
    env["BOL_HOME"] = str(BOL_HOME)
    # AppImages need libfuse2; without it they can still run by unpacking themselves.
    if not (shutil.which("fusermount") or shutil.which("fusermount3")):
        env["APPIMAGE_EXTRACT_AND_RUN"] = "1"
    tmp = BASE / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    env.setdefault("TMPDIR", str(tmp))
    return env


def command(args: list[str] | None = None) -> tuple[list[str], dict, str]:
    if not installed():
        raise StepError("BedrockOnLinux is not installed yet.")
    BOL_HOME.mkdir(parents=True, exist_ok=True)
    return [str(APPIMAGE), *(args or [])], environment(), str(BASE)


def play_command() -> tuple[list[str], dict, str]:
    """Straight into the game when one is installed, otherwise its own window."""
    return command(["play"] if game_ready() else [])
