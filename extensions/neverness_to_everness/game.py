"""Neverness to Everness: umu + dwProton, the official installer, then the game.

The game has no Linux build, so Playrax fetches umu (the Steam-compatible
runtime wrapper) and a dwProton build, creates a prefix for them, and runs the
official Windows installer inside it. The installer has its own window, so
there is nothing to type anywhere.
"""

from __future__ import annotations

import os
import shutil
import stat
import tarfile
from pathlib import Path

from playrax.api import paths
from playrax.api import run as gamekit
from playrax.api.run import Progress, StepError

BASE = paths.INSTALLED_GAMES_DIR / "neverness_to_everness"
UMU_DIR = BASE / "umu"
UMU_BIN = UMU_DIR / "umu-run"
PROTON_DIR = BASE / "proton"
GAME_DIR = BASE / "game"
PREFIX = paths.PREFIXES_DIR / "Neverness to Everness"

UMU_RELEASE_URL = "https://api.github.com/repos/Open-Wine-Components/umu-launcher/releases/latest"
DWPROTON_API = "https://dawn.wine/api/v1/repos/dawn-winery/dwproton/releases"
GAME_ID = "umu-nte"

EDITIONS = {
    "Global": {
        "url": "https://ntecdn2.perfectworld.com/clientRes/installer-Global/"
               "YH_Singapore_common_setup_1.0.6.0423_20260424.exe",
        "filename": "YH_Singapore_common_setup_1.0.6.0423_20260424.exe",
        "launcher": "NTEGlobalLauncher.exe",
    },
    "Bilibili": {
        "url": "https://pkg.biligame.com/games/NevernessToEverness_setup_bilibili/664512/"
               "NevernessToEverness_setup_bilibili.exe",
        "filename": "NevernessToEverness_setup_bilibili.exe",
        "launcher": "NTELauncher.exe",
    },
    "China": {
        "url": "https://yhcdn1.wmupd.com/clientRes/OBInstaller/YH_common_setup_1.0.4.0415_20260416.exe",
        "filename": "YH_common_setup_1.0.4.0415_20260416.exe",
        "launcher": "NTELauncher.exe",
    },
}


def state() -> dict:
    return gamekit.InstalledGame("neverness_to_everness", BASE).state()


def save(**values) -> None:
    gamekit.InstalledGame("neverness_to_everness", BASE).save(**values)


def edition() -> str:
    return str(state().get("edition") or "Global")


def launcher_exe(name: str | None = None) -> Path:
    return GAME_DIR / EDITIONS[name or edition()]["launcher"]


def is_installed() -> bool:
    return any((GAME_DIR / info["launcher"]).exists() for info in EDITIONS.values())


# ── umu ──────────────────────────────────────────────────────────────────────
def umu_binary() -> Path | None:
    if UMU_BIN.exists():
        return UMU_BIN
    found = shutil.which("umu-run")
    return Path(found) if found else None


def install_umu(progress: Progress) -> Path:
    """The zipapp release, unpacked next to the game."""
    if umu_binary() is not None:
        progress.line("umu is already in place.")
        return umu_binary()
    progress.text("Looking for umu")
    release = gamekit.get_json(UMU_RELEASE_URL)
    asset = next((a for a in release.get("assets", [])
                  if "zipapp" in a.get("name", "").lower() and a["name"].endswith((".tar", ".tar.gz"))), None)
    if asset is None:
        raise StepError("No umu zipapp in the latest umu-launcher release.")
    archive = UMU_DIR / asset["name"]
    gamekit.download(asset["browser_download_url"], archive, progress, "Downloading umu")
    progress.text("Unpacking umu")
    with tarfile.open(archive) as tf:
        tf.extractall(UMU_DIR, filter="data")
    archive.unlink(missing_ok=True)
    found = next((p for p in UMU_DIR.rglob("umu-run") if p.is_file()), None)
    if found is None:
        raise StepError("umu-run was not in the umu archive.")
    if found != UMU_BIN:
        UMU_BIN.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(found, UMU_BIN)
    UMU_BIN.chmod(UMU_BIN.stat().st_mode | stat.S_IXUSR)
    return UMU_BIN


# ── proton ───────────────────────────────────────────────────────────────────
def installed_proton() -> Path | None:
    if not PROTON_DIR.is_dir():
        return None
    builds = [p for p in PROTON_DIR.iterdir() if p.is_dir() and (p / "files").is_dir()]
    return sorted(builds)[-1] if builds else None


def install_proton(progress: Progress) -> Path:
    existing = installed_proton()
    if existing is not None:
        progress.line(f"Using {existing.name}.")
        return existing
    progress.text("Looking for a dwProton build")
    releases = gamekit.get_json(DWPROTON_API)
    if not isinstance(releases, list) or not releases:
        raise StepError("dawn.wine did not offer any dwProton build.")
    release = releases[0]
    asset = next((a for a in release.get("assets", [])
                  if a.get("name", "").endswith((".tar.gz", ".tar.xz", ".tar.zst"))), None)
    if asset is None:
        raise StepError("That dwProton release has no archive to download.")
    archive = PROTON_DIR / asset["name"]
    gamekit.download(asset.get("browser_download_url") or asset["browser_download_url"], archive,
                     progress, f"Downloading {release.get('tag_name', 'dwProton')}")
    progress.text("Unpacking dwProton")
    gamekit.unpack(archive, PROTON_DIR, progress)
    archive.unlink(missing_ok=True)
    build = installed_proton()
    if build is None:
        raise StepError("The dwProton archive did not contain a usable build.")
    return build


# ── prefix, install, launch ──────────────────────────────────────────────────
def environment(proton: Path, *, building_prefix: bool = False) -> dict:
    env = {**os.environ, "PROTONPATH": str(proton), "WINEPREFIX": str(PREFIX), "GAMEID": GAME_ID,
           "PROTON_USE_WOW64": "1", "WINEDEBUG": "-all"}
    if building_prefix:
        # umu maps the game's folder onto a drive letter; while the prefix is
        # still being built there is nothing to map and it gets in the way.
        env["PROTON_SET_GAME_DRIVE"] = "0"
    return env


def create_prefix(proton: Path, progress: Progress) -> None:
    PREFIX.mkdir(parents=True, exist_ok=True)
    if (PREFIX / "system.reg").exists():
        return
    wineboot = next((proton / "files" / "bin" / name for name in ("wineboot", "wine64", "wine")
                     if (proton / "files" / "bin" / name).exists()), None)
    if wineboot is None:
        raise StepError(f"{proton.name} has no wine binary.")
    umu = umu_binary()
    gamekit.run([str(umu), str(wineboot), "-u"], progress,
                env=environment(proton, building_prefix=True),
                text="Creating the Windows environment")


def run_installer(name: str, proton: Path, progress: Progress) -> None:
    info = EDITIONS[name]
    installer = BASE / info["filename"]
    if not (GAME_DIR / info["launcher"]).exists():
        gamekit.download(info["url"], installer, progress, f"Downloading the {name} installer")
    GAME_DIR.mkdir(parents=True, exist_ok=True)
    umu = umu_binary()
    env = environment(proton)
    # InnoSetup takes the target folder on the command line; fall back to its
    # default location and move the result if that is ignored.
    wine_dest = "Z:" + str(GAME_DIR).replace("/", "\\")
    progress.text("Running the official installer – use its window")
    # NSIS, not InnoSetup. The installer is a Nullsoft one, and its switch for
    # the target folder is /D= — unquoted, and the last thing on the command
    # line. /DIR= is InnoSetup's and NSIS simply ignores it, which is why this
    # used to run the installer twice and then move the folder afterwards.
    gamekit.run([str(umu), str(installer), f"/D={wine_dest}"], progress, env=env,
                text="The game's own installer is open")
    if not (GAME_DIR / info["launcher"]).exists():
        progress.line("The installer ignored the folder – running it again with its default one.")
        gamekit.run([str(umu), str(installer)], progress, env=env, text="The game's own installer is open")
        default = PREFIX / "drive_c" / "Program Files" / "Neverness To Everness"
        if default.exists():
            shutil.rmtree(GAME_DIR, ignore_errors=True)
            shutil.move(str(default), str(GAME_DIR))
    installer.unlink(missing_ok=True)
    if not (GAME_DIR / info["launcher"]).exists():
        raise StepError("The game was not installed – its launcher is not in the game folder.")


def launch_command() -> tuple[list[str], dict, str]:
    umu = umu_binary()
    proton = installed_proton()
    exe = launcher_exe()
    if umu is None or proton is None or not exe.exists():
        raise StepError("Neverness to Everness is not fully installed yet.")
    return [str(umu), str(exe)], environment(proton), str(GAME_DIR)
