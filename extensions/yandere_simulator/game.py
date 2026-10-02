"""Yandere Simulator: the author's own build, under Proton.

The game is not on a store. Its author publishes one zip at a fixed address
and a text file beside it saying what version that zip is, and that is the
whole distribution — so an update here is: read the text file, compare, fetch
the zip again.

Everything about this is deliberately plain. There is no launcher to drive, no
patch to apply and no account to sign in to; the work is a download, an
unpack, a Proton build and one ``proton run``.

Adapted from a working terminal launcher, with its config kept in Playrax's
own folders instead of ``~/.config`` so that the game sits with Playrax's
other games and uninstalling it takes everything with it.
"""

from __future__ import annotations

import os
import platform
import shutil
import tarfile
import zipfile
from pathlib import Path

import requests

from playrax.api import paths, read_json, write_json
from playrax.api import run as gamekit
from playrax.api.run import Cancelled, Progress, StepError

BASE = paths.INSTALLED_GAMES_DIR / "yandere_simulator"
GAME_DIR = BASE / "game"
PROTON_DIR = BASE / "proton"
PREFIX = paths.PREFIXES_DIR / "Yandere Simulator"
#: Proton refuses to start without somewhere it believes Steam lives. Nothing
#: is ever written here; it exists so that the variable can point at it.
STEAM_STUB = BASE / "steam"
STATE_FILE = BASE / "state.json"

GAME_EXE = "YandereSimulator.exe"
VERSION_URL = "https://yanderesimulator.com/version.txt"
DOWNLOAD_URL = "https://yanderesimulator.com/dl/latest.zip"
PROTON_RELEASES = "https://api.github.com/repos/GloriousEggroll/proton-ge-custom/releases/latest"

#: The author's server answers quickly or not at all.
API_TIMEOUT = 20
#: A browser user agent: the site refuses the default one.
UA = {"User-Agent": "Mozilla/5.0"}


# ── what we know ─────────────────────────────────────────────────────────────
def state() -> dict:
    return read_json(STATE_FILE, {}) or {}


def save(**values) -> None:
    BASE.mkdir(parents=True, exist_ok=True)
    write_json(STATE_FILE, {**state(), **values})


def game_exe() -> Path:
    return GAME_DIR / GAME_EXE


def is_installed() -> bool:
    return game_exe().exists()


def installed_version() -> str:
    return str(state().get("version") or "")


def latest_version() -> str:
    """What the author's own version file says, or ``""`` if it cannot be read."""
    try:
        response = requests.get(VERSION_URL, headers=UA, timeout=API_TIMEOUT)
        response.raise_for_status()
        return response.text.strip()
    except requests.RequestException:
        return ""


def update_waiting() -> bool:
    """Whether the published version differs from the one on disk.

    Read from what was written down, so that asking costs nothing: the check
    itself is :func:`check_for_update`, which belongs on a background thread.
    """
    have, newest = installed_version(), str(state().get("newest") or "")
    return bool(have and newest and newest != have)


def check_for_update() -> str:
    """Ask the author's server what the current version is. Background only."""
    if not is_installed():
        return ""
    newest = latest_version()
    if newest:
        save(newest=newest)
    return newest


# ── proton ───────────────────────────────────────────────────────────────────
#: What this machine's architecture is called in a Proton-GE asset name.
#: Proton-GE publishes an aarch64 build beside the x86_64 one, and it is listed
#: first — so taking the first tarball installed an ARM build on an ordinary PC
#: and the game could not start at all.
ARCH_NAMES = {"x86_64": ("x86_64", "amd64"), "amd64": ("x86_64", "amd64"),
              "aarch64": ("aarch64", "arm64"), "arm64": ("aarch64", "arm64")}


def _proton_asset(release: dict) -> dict | None:
    """The tarball built for the machine this is running on."""
    wanted = ARCH_NAMES.get(platform.machine().lower(), (platform.machine().lower(),))
    tarballs = [a for a in release.get("assets", [])
                if str(a.get("name", "")).endswith((".tar.gz", ".tar.xz"))]
    for asset in tarballs:
        if any(name in str(asset.get("name", "")).lower() for name in wanted):
            return asset
    # An older release that published one build and did not say which: it was
    # x86_64, so take it rather than refusing to install on the usual machine.
    unmarked = [a for a in tarballs
                if not any(other in str(a.get("name", "")).lower()
                           for others in ARCH_NAMES.values() for other in others)]
    return unmarked[0] if unmarked and wanted[0] in ("x86_64", "amd64") else None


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
    progress.text("Looking for a Proton-GE build")
    try:
        release = gamekit.get_json(PROTON_RELEASES, timeout=API_TIMEOUT)
    except Exception as exc:                        # noqa: BLE001 – shown to the user
        raise StepError(f"GitHub could not be reached for a Proton build: {exc}") from exc
    asset = _proton_asset(release)
    if asset is None:
        raise StepError(f"That Proton-GE release publishes no build for {platform.machine()}.")
    PROTON_DIR.mkdir(parents=True, exist_ok=True)
    archive = PROTON_DIR / asset["name"]
    gamekit.download(asset["browser_download_url"], archive, progress,
                     f"Downloading {release.get('tag_name', 'Proton-GE')}")
    progress.text("Unpacking Proton")
    with tarfile.open(archive, "r:gz") as tf:
        tf.extractall(PROTON_DIR, filter="data")
    archive.unlink(missing_ok=True)
    build = installed_proton()
    if build is None:
        raise StepError("The Proton archive had no proton binary in it.")
    progress.line(f"{build.name} is in place.")
    return build


# ── the game ─────────────────────────────────────────────────────────────────
def download_game(progress: Progress, *, force: bool = False) -> str:
    """Fetch the published zip and unpack it over whatever is here."""
    progress.text("Asking which version is current")
    newest = latest_version()
    have = installed_version()
    if newest and have and newest == have and is_installed() and not force:
        save(newest=newest)
        progress.line(f"Yandere Simulator {newest} is already up to date.")
        return newest
    if newest:
        progress.line(f"{'Updating to' if have else 'Installing'} version {newest}.")
    else:
        # The version file is the only thing that says what a build is, so
        # without it the download still works but cannot be labelled.
        progress.line("The version file could not be read; fetching the current build anyway.")

    BASE.mkdir(parents=True, exist_ok=True)
    archive = BASE / "latest.zip"
    gamekit.download(DOWNLOAD_URL, archive, progress, "Downloading Yandere Simulator")

    progress.text("Unpacking Yandere Simulator")
    GAME_DIR.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(archive) as zf:
            members = [m for m in zf.infolist() if not m.is_dir()]
            total = len(members) or 1
            for index, member in enumerate(members, 1):
                progress.check()
                # Refuse anything that would land outside the game folder.
                target = (GAME_DIR / member.filename).resolve()
                if not str(target).startswith(str(GAME_DIR.resolve())):
                    continue
                zf.extract(member, GAME_DIR)
                progress.text("Unpacking Yandere Simulator", index, total)
    except zipfile.BadZipFile as exc:
        archive.unlink(missing_ok=True)
        raise StepError("The download is not a valid zip – it may have been "
                        "interrupted. Try again.") from exc
    except Cancelled:
        raise
    archive.unlink(missing_ok=True)

    if not is_installed():
        raise StepError(f"{GAME_EXE} is not in {GAME_DIR} after unpacking. The published "
                        "archive may have changed shape.")
    save(version=newest or have, newest=newest or have)
    progress.line(f"Yandere Simulator {newest or ''} is installed.".replace("  ", " "))
    return newest or have


# ── launching ────────────────────────────────────────────────────────────────
def environment() -> dict:
    env = dict(os.environ)
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    PREFIX.mkdir(parents=True, exist_ok=True)
    STEAM_STUB.mkdir(parents=True, exist_ok=True)
    env.update({
        "STEAM_COMPAT_DATA_PATH": str(PREFIX),
        "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(STEAM_STUB),
        "WINEDEBUG": "-all",
    })
    return env


def launch_command() -> tuple[list[str], dict, str]:
    proton = installed_proton()
    if proton is None or not is_installed():
        raise StepError("Yandere Simulator is not fully installed yet.")
    return [str(proton / "proton"), "run", str(game_exe())], environment(), str(GAME_DIR)


def uninstall() -> None:
    shutil.rmtree(PREFIX, ignore_errors=True)
    shutil.rmtree(BASE, ignore_errors=True)
