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

import shutil
import zipfile
from pathlib import Path

import requests

from playrax.api import paths, read_json, write_json
from playrax.api import run as gamekit
from playrax.api.run import Progress, StepError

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
# Proton-GE, out of Playrax's own runners. This used to fetch a copy of its own
# however many were already here, half a gigabyte for one game.
def installed_proton() -> Path | None:
    return gamekit.installed_build("proton-ge") or _private_proton()


def _private_proton() -> Path | None:
    """The copy an older version of this extension kept for itself, if it is still here."""
    builds = [p for p in PROTON_DIR.glob("*") if (p / "proton").exists()]
    return max(builds, key=lambda p: gamekit.version_key(p.name)) if builds else None


def install_proton(progress: Progress) -> Path:
    private = _private_proton()
    if private is not None and gamekit.installed_build("proton-ge") is None:
        progress.line(f"Using {private.name}.")
        return private
    build = gamekit.ensure_build("proton-ge", progress)
    if private is not None:
        shutil.rmtree(PROTON_DIR, ignore_errors=True)
        progress.line("Removed the private copy of Proton; the shared one is used now.")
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

    try:
        gamekit.unpack(archive, GAME_DIR, progress)
    except zipfile.BadZipFile as exc:
        archive.unlink(missing_ok=True)
        raise StepError("The download is not a valid zip – it may have been "
                        "interrupted. Try again.") from exc
    archive.unlink(missing_ok=True)

    if not is_installed():
        raise StepError(f"{GAME_EXE} is not in {GAME_DIR} after unpacking. The published "
                        "archive may have changed shape.")
    save(version=newest or have, newest=newest or have)
    progress.line(f"Yandere Simulator {newest or ''} is installed.".replace("  ", " "))
    return newest or have


# ── launching ────────────────────────────────────────────────────────────────
def environment() -> dict:
    PREFIX.mkdir(parents=True, exist_ok=True)
    STEAM_STUB.mkdir(parents=True, exist_ok=True)
    return {
        "PYTHONHOME": None, "PYTHONPATH": None,          # Proton is Python, and not this Python
        "STEAM_COMPAT_DATA_PATH": str(PREFIX),
        "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(STEAM_STUB),
        "WINEDEBUG": "-all",
    }


def launch_command() -> tuple[list[str], dict, str]:
    proton = installed_proton()
    if proton is None or not is_installed():
        raise StepError("Yandere Simulator is not fully installed yet.")
    return [str(proton / "proton"), "run", str(game_exe())], environment(), str(GAME_DIR)


def uninstall() -> None:
    shutil.rmtree(PREFIX, ignore_errors=True)
    shutil.rmtree(BASE, ignore_errors=True)
