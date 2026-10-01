#!/usr/bin/env python3
"""Arknights: Endfield, from a terminal — the extension's logic without Playrax.

``arknights_endfield``'s ``game.py`` is the whole of it: Gryphline's launcher
API, forty-odd one-gibibyte packages fetched in parallel and checked by MD5,
7-Zip over the split archive, a dwProton build from dawn.wine, and the
environment Endfield's anti-cheat needs. None of that is Qt. What is Qt is the
job panel it reports into — and a 53 GiB download that dies at two gigabytes is
much easier to understand when the bar is a line of text and the traceback is
right there.

Everything here is that logic, moved across as it stands:

* the same ``batch_proxy`` call with the same appcode and channel, reading
  ``package_size`` as the string Gryphline sends it as;
* the same resumable, retrying, MD5-checked per-package download, the same
  shared byte tally across every worker thread, the same stall timeout and the
  same room check before it starts;
* the same ``~/Games/Playrax`` folders, the same ``settings.json`` with the
  same defaults, and the same prefix;
* the same launch command and the same environment, down to
  ``WINE_CANONICAL_HOLE=skip_volatile_check`` and ``-force-d3d11``;
* **the mods.** XXMI is why this game is worth debugging at all, so the
  3dmigoto loader came across too, in :mod:`migoto` — the same EFMI package,
  the same outside-the-game placement that Anti-Cheat Expert cannot object to,
  the same ``d3dx.ini``, the same prefix registry edits, and the same working
  directory handed to the game.

Run it with no arguments for a menu of everything it can do; every entry is
also a subcommand, for a script or for repeating the one thing you are on:

    ./arknights_endfield.py                   # the menu
    ./arknights_endfield.py status
    ./arknights_endfield.py install           # dwProton, then the game
    ./arknights_endfield.py mods install      # 3dmigoto and EFMI
    ./arknights_endfield.py mods on
    ./arknights_endfield.py play
    ./arknights_endfield.py set use_wayland false

Point ``PLAYRAX_HOME`` somewhere else to work in a throwaway folder.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tarfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))

import requests                                      # noqa: E402
from requests.adapters import HTTPAdapter            # noqa: E402
from urllib3.util.retry import Retry                 # noqa: E402

import migoto                                      # noqa: E402 – the extracted mod loader
from shim import (Arg, Cancelled, Choice, Heading, Progress, Step, StepError,  # noqa: E402
                  answer, download, format_size, menu, on_interrupt, paths, play, read_json,
                  run as run_cmd, run_steps, say, seven_zip, write_json, UA)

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

# Asking what the current version is should be instant. If it is not, the
# network is the problem and saying so beats sitting on a spinner.
API_TIMEOUT = 30
# A multi-gigabyte transfer may take as long as it takes, but it may not go
# this long without the server sending anything at all.
STALL_TIMEOUT = 30
# How many times one package may be picked up again before its failure is
# allowed to stop the whole install. Generous, because every attempt resumes
# from what is already on disk rather than starting over: hg-cdn drops a
# connection every few hundred megabytes, and each retry makes real progress.
MAX_ATTEMPTS = 12
RETRY_PAUSE = 2.0

# The extension's own defaults, written to the extension's own settings file:
# ``use_xxmi`` set here is the setting Playrax launches with, and vice versa.
DEFAULTS = {"use_xxmi": False, "use_gamemode": False, "use_mangohud": False, "use_wayland": True,
            "use_dxvk_async": True, "disable_fsync": False, "disable_esync": False,
            "download_max_concurrent": 4, "custom_env_vars": "", "custom_launch_args": "",
            "skip_volatile_check": False,
            "installed_version": ""}

#: Settings that are a yes or a no, for ``set`` to parse rather than guess.
FLAGS = tuple(k for k, v in DEFAULTS.items() if isinstance(v, bool))


def settings() -> dict:
    return {**DEFAULTS, **(read_json(SETTINGS_FILE, {}) or {})}


def save_settings(values: dict) -> None:
    BASE.mkdir(parents=True, exist_ok=True)
    write_json(SETTINGS_FILE, values)


def _session() -> requests.Session:
    s = requests.Session()
    # Retries are for a server that says no, not for one that says nothing:
    # a read that times out mid-transfer is handled by resuming, which keeps
    # the gigabytes already on disk.
    retry = Retry(total=3, backoff_factor=0.5, status_forcelist=[500, 502, 503, 504],
                  allowed_methods=frozenset({"GET", "POST"}))
    adapter = HTTPAdapter(max_retries=retry, pool_connections=10, pool_maxsize=10)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    s.headers.update(UA)
    return s


http = _session()


GAME_EXE = "Endfield.exe"


def game_exe() -> Path:
    return GAME_DIR / GAME_EXE


def is_installed() -> bool:
    return game_exe().exists()


# ── the game's own API ───────────────────────────────────────────────────────
def pack_size(pack: dict) -> int:
    """How big one package is.

    Gryphline sends ``package_size`` as a *string*. Reading ``size`` instead
    is why the install used to announce "0.0 GB in 43 packages" and why the
    bar had nothing to fill.
    """
    for key in ("package_size", "size"):
        try:
            value = int(pack.get(key) or 0)
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    return 0


def latest_version(current: str = "") -> dict:
    payload = {"seq": "1", "proxy_reqs": [{"kind": "get_latest_game", "get_latest_game_req": {
        "version": current, "appcode": GAME_APPCODE, "channel": CHANNEL,
        "sub_channel": SUB_CHANNEL, "device_id": DEVICE_ID}}]}
    try:
        answer_body = http.post(BATCH_PROXY_URL, json=payload, timeout=API_TIMEOUT).json()
    except requests.Timeout as exc:
        raise StepError("Gryphline's launcher API did not answer within "
                        f"{API_TIMEOUT} seconds. Check the connection and try again.") from exc
    except requests.RequestException as exc:
        raise StepError(f"Gryphline's launcher API could not be reached: {exc}") from exc
    except ValueError as exc:
        raise StepError("Gryphline's launcher API answered with something that is not "
                        "JSON.") from exc
    replies = answer_body.get("proxy_rsps") or []
    data = replies[0].get("get_latest_game_rsp") if replies else None
    if not data or not data.get("version"):
        raise StepError("Gryphline's launcher API did not answer with a version.")
    pkg = data.get("pkg") or {}
    return {"version": data["version"], "packs": pkg.get("packs", []),
            "diff_packs": (data.get("diff_pkg") or {}).get("packs", []),
            "total_size": int(pkg.get("total_size") or 0)}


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
    try:
        release = http.get(f"{DWPROTON_URL}/latest", timeout=API_TIMEOUT).json()
    except requests.Timeout as exc:
        raise StepError(f"dawn.wine did not answer within {API_TIMEOUT} seconds. "
                        "Check the connection and try again.") from exc
    except requests.RequestException as exc:
        raise StepError(f"dawn.wine could not be reached: {exc}") from exc
    except ValueError as exc:
        raise StepError("dawn.wine answered with something that is not JSON.") from exc
    asset = next((a for a in release.get("assets", [])
                  if "x86_64" in a["name"] and a["name"].endswith(".tar.xz")), None)
    if asset is None:
        raise StepError("No suitable dwProton build was offered by dawn.wine.")
    archive = PROTON_DIR / asset["name"]
    download(asset["browser_download_url"], archive, progress,
             f"Downloading {release.get('tag_name', 'dwProton')}")
    progress.text("Unpacking dwProton")
    with tarfile.open(archive, "r:xz") as tf:
        tf.extractall(PROTON_DIR, filter="data")
    archive.unlink(missing_ok=True)
    build = installed_proton()
    if build is None:
        raise StepError("The dwProton archive had no proton binary in it.")
    progress.line(f"{build.name} is in place.")
    return build


# ── downloading the game ─────────────────────────────────────────────────────
# Endfield arrives as ~43 one-gibibyte packages. Three things have to be true
# or a download that is working looks exactly like one that has hung:
#
#   * progress is counted in bytes, across all of them at once. Counting whole
#     packages means the bar sits on 0/43 for the first ten minutes.
#   * an interrupted package resumes rather than starting again, and checking
#     one that is already here reports progress while it reads — 43 GiB of
#     silent MD5 is the "stuck forever" this used to be.
#   * a server that stops sending is given up on. No total time limit: a
#     multi-gigabyte transfer takes as long as it takes.
class Tally:
    """Bytes done out of bytes wanted, shared by every download thread."""

    def __init__(self, progress: Progress, total: int, label: str):
        self.progress = progress
        self.total = total
        self.label = label
        self.done = 0
        self._lock = threading.Lock()
        self._last = 0.0
        self._started = time.monotonic()

    def add(self, count: int, what: str = "") -> None:
        with self._lock:
            self.done += count
            now = time.monotonic()
            if now - self._last < 0.15:
                return
            self._last = now
            done, total = self.done, self.total
        elapsed = max(0.001, time.monotonic() - self._started)
        speed = done / elapsed
        text = f"{self.label}{f' · {what}' if what else ''}"
        if speed > 0 and total > done:
            left = (total - done) / speed
            text += f" · {speed / (1024 ** 2):.1f} MB/s · {_remaining(left)} left"
        self.progress.text(text, done, total)

    def drop(self, count: int) -> None:
        with self._lock:
            self.done = max(0, self.done - count)


def _remaining(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 90:
        return f"{seconds}s"
    if seconds < 5400:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h {(seconds % 3600) // 60}m"


def _md5_file(path: Path, progress: Progress, tally: Tally | None = None,
              what: str = "") -> str:
    """The MD5 of a file, saying how far it has got as it reads.

    A gibibyte takes a couple of seconds and there are forty of them, so doing
    this quietly is indistinguishable from having crashed.
    """
    digest = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            progress.check()
            chunk = f.read(4 << 20)
            if not chunk:
                break
            digest.update(chunk)
            if tally is not None:
                tally.add(len(chunk), what)
    return digest.hexdigest()


def _stream_to(response, handle, tally: Tally, what: str, progress: Progress,
               digest=None) -> None:
    """Write a streamed body out, counting bytes and giving up on a dead server."""
    last = time.monotonic()
    for chunk in response.iter_content(1 << 20):
        progress.check()
        if not chunk:
            # A keep-alive, not data. Still proof the server is alive.
            if time.monotonic() - last > STALL_TIMEOUT:
                raise StepError(f"{what} stopped sending data for {STALL_TIMEOUT} seconds.")
            continue
        handle.write(chunk)
        if digest is not None:
            digest.update(chunk)
        tally.add(len(chunk), what)
        last = time.monotonic()


# What hg-cdn does instead of finishing: cuts the connection part-way through
# a package. requests reports it half a dozen different ways depending on
# where in the stack it noticed, and every one of them means the same thing –
# ask again from where we got to.
_BROKEN = (
    requests.exceptions.ChunkedEncodingError,
    requests.exceptions.ConnectionError,
    requests.exceptions.ContentDecodingError,
    requests.exceptions.ReadTimeout,
    requests.exceptions.Timeout,
    ConnectionError,
    OSError,
)


def download_pack(pack: dict, dest: Path, progress: Progress, tally: Tally) -> Path:
    """One package, picked up again as many times as the CDN needs.

    A dropped connection is the normal case on a 53 GiB download, not an
    error: hg-cdn cuts one every few hundred megabytes. Because every attempt
    resumes from the bytes already written, retrying costs nothing and always
    moves forward — which is the difference between an install that finishes
    and one that dies two gigabytes in.
    """
    name = Path(urlparse(pack["url"]).path).name
    for attempt in range(1, MAX_ATTEMPTS + 1):
        progress.check()
        try:
            return _attempt_pack(pack, dest, progress, tally)
        except Cancelled:
            raise
        except StepError:
            raise                                  # a checksum failure is not transient
        except _BROKEN as exc:
            if attempt >= MAX_ATTEMPTS:
                raise StepError(
                    f"{name} could not be downloaded after {MAX_ATTEMPTS} attempts: {exc}. "
                    "What has been fetched is kept, so running install again carries on "
                    "from here.") from exc
            have = (dest / name).stat().st_size if (dest / name).exists() else 0
            progress.line(f"{name}: the connection dropped at {have / (1024 ** 2):.0f} MB "
                          f"(attempt {attempt} of {MAX_ATTEMPTS}) – picking it up again.")
            _pause(progress, RETRY_PAUSE)
    raise StepError(f"{name} could not be downloaded.")     # unreachable


def _pause(progress: Progress, seconds: float) -> None:
    """Wait, but notice a cancel while waiting."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        progress.check()
        time.sleep(0.1)


def _attempt_pack(pack: dict, dest: Path, progress: Progress, tally: Tally) -> Path:
    """One go at one package: kept if it is already right, resumed if it is half here."""
    name = Path(urlparse(pack["url"]).path).name
    target = dest / name
    wanted = pack.get("md5") or ""
    expected = pack_size(pack)
    have = target.stat().st_size if target.exists() else 0

    digest = hashlib.md5()
    resume_from = 0
    if have and expected and have > expected:
        # More on disk than the package is: something else wrote here, or a
        # server ignored a Range and appended. Start it over.
        progress.line(f"{name} is larger than it should be – fetching it again.")
        tally.drop(have)
        target.unlink(missing_ok=True)
        have = 0
    if have and (not expected or have >= expected):
        # It looks complete. Check it – reporting progress, because this is
        # where a resumed install spends its first several minutes.
        if not wanted or _md5_file(target, progress, tally, name) == wanted:
            progress.line(f"{name} was already here and checks out.")
            return target
        progress.line(f"{name} was here but did not check out – fetching it again.")
        tally.drop(have)
        target.unlink(missing_ok=True)
        have = 0
    elif have:
        # Half a package from an interrupted download. Hash what is there so
        # the final check still covers the whole file, then ask for the rest.
        with open(target, "rb") as f:
            while True:
                progress.check()
                chunk = f.read(4 << 20)
                if not chunk:
                    break
                digest.update(chunk)
                tally.add(len(chunk), name)
        resume_from = have
        progress.line(f"Carrying on with {name} from {have / (1024 ** 2):.0f} MB.")

    headers = {"Range": f"bytes={resume_from}-"} if resume_from else {}
    with http.get(pack["url"], stream=True, headers=headers,
                  timeout=(15, STALL_TIMEOUT)) as r:
        if resume_from and r.status_code != 206:
            # The server ignored the range; start over rather than corrupt it.
            progress.line(f"{name}: the server would not resume, starting it again.")
            tally.drop(resume_from)
            digest, resume_from = hashlib.md5(), 0
        r.raise_for_status()
        mode = "ab" if resume_from else "wb"
        with open(target, mode) as f:
            _stream_to(r, f, tally, name, progress, digest)

    if wanted and digest.hexdigest() != wanted:
        target.unlink(missing_ok=True)
        raise StepError(f"{name} did not download correctly (checksum mismatch). "
                        "Run install again to try it once more.")
    return target


def game_update_waiting(*, force: bool = True) -> bool:
    """Whether Gryphline has a newer build than the one installed.

    The extension keeps this answer for a few hours because a page redraw asks
    it; a subcommand is asked once, so it goes to the network by default.
    """
    installed = str(settings().get("installed_version") or "")
    if not installed or not is_installed():
        return False
    try:
        newest = latest_version(installed)["version"]
    except Exception:                                # noqa: BLE001 – offline is not an update
        return False
    return bool(newest) and newest != installed


def free_space(path: Path) -> int:
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    return shutil.disk_usage(probe).free


def download_game(progress: Progress, *, repair: bool = False) -> str:
    cfg = settings()
    current = "" if repair else str(cfg.get("installed_version") or "")
    progress.text("Asking Gryphline which version is current")
    info = latest_version(current)
    version = info["version"]
    if current and version == current and is_installed() and not repair:
        progress.line(f"Endfield {version} is already up to date.")
        return version
    packs = info["diff_packs"] if (not repair and current and info["diff_packs"]) else info["packs"]
    if not packs:
        raise StepError("Gryphline offered no packages to download.")

    total = sum(pack_size(p) for p in packs) or info.get("total_size") or 0
    gigabytes = total / (1024 ** 3)
    progress.line(f"{'Updating to' if current else 'Installing'} Endfield {version} – "
                  f"{len(packs)} packages, {gigabytes:.1f} GiB to fetch.")

    # The packages are unpacked beside themselves, so the room needed is the
    # download plus the game. Finding that out now beats finding it out forty
    # gigabytes in.
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    already = sum(f.stat().st_size for f in DOWNLOAD_DIR.glob("*") if f.is_file())
    needed = int(total * 2.1) - already
    room = free_space(DOWNLOAD_DIR)
    if total and room < needed:
        raise StepError(
            f"There is not enough room for Endfield {version}: about "
            f"{needed / (1024 ** 3):.0f} GiB is needed in {BASE} (the download and the "
            f"game unpacked from it), and {room / (1024 ** 3):.0f} GiB is free.")

    # Anything already downloaded is read through once to check it, so the
    # tally covers that too and the bar reflects the whole job.
    tally = Tally(progress, total + already, f"Endfield {version}")
    workers = max(1, min(int(cfg.get("download_max_concurrent") or 4), len(packs)))
    progress.line(f"{workers} download threads.")
    files: list[Path] = []
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="endfield-dl") as pool:
        futures = [pool.submit(download_pack, pack, DOWNLOAD_DIR, progress, tally)
                   for pack in packs]
        try:
            for future in as_completed(futures):
                files.append(future.result())
        except BaseException:
            for future in futures:
                future.cancel()
            progress.cancel.set()          # stop the threads already running
            raise

    sz = seven_zip()
    if sz is None:
        raise StepError("7-Zip is needed to unpack the game (package “7zip” or “p7zip”).")
    GAME_DIR.mkdir(parents=True, exist_ok=True)
    # The packages are one split archive: 7-Zip is given the first part and
    # reads the rest itself, so handing it every part unpacks the lot N times.
    parts = sorted(files)
    first = next((f for f in parts if f.name.endswith(".001")), parts[0] if parts else None)
    if first is None:
        raise StepError("Nothing was downloaded to unpack.")
    progress.text(f"Unpacking Endfield {version}")
    run_cmd([sz, "x", "-y", f"-o{GAME_DIR}", str(first)], progress,
            text=f"Unpacking Endfield {version}")
    for archive in parts:
        archive.unlink(missing_ok=True)
    shutil.rmtree(DOWNLOAD_DIR, ignore_errors=True)
    if not is_installed():
        raise StepError(f"{GAME_EXE} is not in {GAME_DIR} after unpacking – the download "
                        "may be incomplete. Try repair.")
    cfg["installed_version"] = version
    save_settings(cfg)
    progress.line(f"Endfield {version} is installed.")
    return version


# ── XXMI (mods) ──────────────────────────────────────────────────────────────
# 3dmigoto, from the extracted ``migoto`` module — and kept *out* of Endfield's
# own folder, which is the only way it survives here.
#
# Endfield ships Anti-Cheat Expert, and ACE audits the folder its executable
# sits in. A ``d3d11.dll`` left there is found, removed and objected to
# part-way through a session, which is exactly the "works for a while, then
# crashes" this used to produce. XXMI does not put it there either: its
# Endfield package runs in Inject mode with ``use_hook`` off, and the DLL lives
# in the launcher's own ``EFMI`` folder for the whole session.
#
# So the whole 3dmigoto tree lives in Playrax's folder and the game is started
# with that folder as its working directory, which is what puts it ahead of
# system32 in Wine's DLL search. Endfield's folder ends up holding nothing of
# ours at all.
def loader() -> migoto.ModLoader:
    return migoto.ModLoader("EFMI", MIGOTO_DIR, GAME_DIR, outside=True)


def xxmi_ready() -> bool:
    return loader().ready()


def install_xxmi(progress: Progress) -> None:
    mods = loader()
    mods.install(progress)


def xxmi_update_waiting() -> bool:
    return xxmi_ready() and loader().update_available()


def mods_enabled() -> bool:
    """Whether the next start will load 3dmigoto.

    Both halves have to be true: somebody asked for mods, *and* the loader is
    actually installed. A setting on its own would mean a start that quietly
    ran without them.
    """
    return xxmi_ready() and bool(settings().get("use_xxmi", False))


def set_mods_enabled(on: bool) -> dict:
    cfg = settings()
    cfg["use_xxmi"] = bool(on)
    save_settings(cfg)
    if on and not xxmi_ready():
        say("! 3dmigoto is not installed yet, so a start will still run without mods."
            " Run: mods install")
    return {"use_xxmi": bool(on)}


def mod_options(**changes) -> migoto.Options:
    """Read, and optionally change, the 3dmigoto settings written into ``d3dx.ini``."""
    mods = loader()
    options = mods.options()
    if changes:
        for name, value in changes.items():
            if name not in options.as_dict():
                raise StepError(f"There is no loader option called {name!r}. There is: "
                                f"{', '.join(sorted(options.as_dict()))}.")
            setattr(options, name, bool(value))
        mods.set_options(options)
    return options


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


def launch_command(progress: Progress | None = None) -> tuple[list[str], dict, str]:
    """What is run, and – when mods are on – where it runs it from.

    The working directory is the whole mechanism for the mods: Wine searches
    the executable's folder, then the working directory, then system32, and
    3dmigoto has to be found before DXVK's own ``d3d11.dll`` in system32. The
    executable stays where it is, so Anti-Cheat Expert and Unity both see the
    installation exactly as Gryphline's installer left it; only the working
    directory moves, and Unity locates ``Endfield_Data`` from the executable's
    path rather than from it.

    ``stage`` runs on every start, not once, so the game always gets the build
    that is installed now and the settings as they are set now — and so that a
    stale copy a repair or a game update put back beside the game is cleared
    before the anti-cheat finds it.

    ``-force-d3d11`` is Endfield's own launch option, and XXMI passes the same
    one for the same reason: 3dmigoto is a Direct3D 11 layer and cannot do
    anything for a game that came up on 12.
    """
    cfg = settings()
    proton = installed_proton()
    if proton is None or not is_installed():
        raise StepError("Arknights: Endfield is not fully installed yet. Run: install")
    PREFIX.mkdir(parents=True, exist_ok=True)
    extra = [a for a in str(cfg.get("custom_launch_args") or "").split() if a]
    env = environment()
    mods = loader()
    work_dir = GAME_DIR
    if cfg.get("use_xxmi", False) and xxmi_ready():
        prefix = PREFIX / "pfx" if (PREFIX / "pfx").is_dir() else PREFIX
        work_dir = mods.stage(GAME_EXE, prefix=prefix, progress=progress)
    else:
        # Mods off means the game's folder holds nothing of ours, which is
        # also what it has to look like for the anti-cheat.
        mods.remove_from_game()
    cmd = [str(proton / "proton"), "run", str(game_exe()), "-force-d3d11", *extra]
    return cmd, env, str(work_dir)


# ── the terminal ─────────────────────────────────────────────────────────────
def show_status(*, check: bool) -> dict:
    cfg = settings()
    proton = installed_proton()
    newest = ""
    if check:
        try:
            newest = latest_version(str(cfg.get("installed_version") or ""))["version"]
        except StepError as exc:
            say(f"! could not ask Gryphline: {exc}")
    downloaded = 0
    if DOWNLOAD_DIR.is_dir():
        downloaded = sum(f.stat().st_size for f in DOWNLOAD_DIR.glob("*") if f.is_file())

    say("")
    say(f"  installed        {'yes' if is_installed() else 'no'}  ({game_exe()})")
    say(f"  version          {cfg.get('installed_version') or '(unknown)'}")
    if newest:
        say(f"  current          {newest}"
            + ("  — an update is waiting" if newest != cfg.get("installed_version") else ""))
    say(f"  proton           {proton.name if proton else '(none)'}")
    say(f"  prefix           {PREFIX}{'' if PREFIX.is_dir() else '  (not created yet)'}")
    say(f"  7-Zip            {seven_zip() or '(missing — install 7zip or p7zip)'}")
    if downloaded:
        say(f"  part-downloaded  {format_size(downloaded)} in {DOWNLOAD_DIR}")
    say(f"  free here        {format_size(free_space(BASE))}")
    mods = loader()
    say(f"  3dmigoto         {mods.version() or '(not installed)'}"
        + ("  (an update is waiting)" if check and xxmi_update_waiting() else ""))
    say(f"  mods on          {'yes' if mods_enabled() else 'no'}"
        + ("" if xxmi_ready() or not cfg.get("use_xxmi")
           else "   <- asked for, but the loader is not installed"))
    say(f"  loads from       {mods.loader_dir}")
    say(f"  mods folder      {mods.mods_dir()}")
    installed_mods = mods.mods()
    if installed_mods:
        on = sum(1 for m in installed_mods if m["enabled"])
        say(f"  mods installed   {len(installed_mods)}, {on} enabled")
    say("  settings")
    for key in sorted(DEFAULTS):
        if key == "installed_version":
            continue
        value = cfg.get(key)
        mark = "" if value == DEFAULTS[key] else "   <- changed"
        say(f"    {key:<26} {json.dumps(value)}{mark}")
    say("")
    return {"installed": is_installed(), "version": cfg.get("installed_version") or "",
            "current": newest, "proton": proton.name if proton else "",
            "prefix": str(PREFIX), "seven_zip": seven_zip() or "",
            "part_downloaded": downloaded, "migoto": mods.version(),
            "mods_enabled": mods_enabled(), "mods": len(installed_mods), "settings": cfg}


def set_setting(key: str, raw: str) -> dict:
    if key not in DEFAULTS:
        raise StepError(f"There is no setting called {key!r}. "
                        f"There is: {', '.join(sorted(DEFAULTS))}.")
    if key in FLAGS:
        lowered = raw.strip().lower()
        if lowered not in ("true", "false", "yes", "no", "on", "off", "1", "0"):
            raise StepError(f"{key} is a yes or a no, not {raw!r}.")
        value: object = lowered in ("true", "yes", "on", "1")
    elif isinstance(DEFAULTS[key], int):
        try:
            value = int(raw)
        except ValueError as exc:
            raise StepError(f"{key} is a number, not {raw!r}.") from exc
    else:
        value = raw
    cfg = settings()
    cfg[key] = value
    save_settings(cfg)
    return {key: value}


def show_mods() -> dict:
    """Every mod under ``Mods/``, and where 3dmigoto will look for them."""
    mods = loader()
    found = mods.mods()
    say("")
    say(f"  loader           {mods.version() or '(not installed)'}"
        f"   {'ready' if xxmi_ready() else 'incomplete — run: mods install'}")
    say(f"  mods on          {'yes' if mods_enabled() else 'no'}")
    say(f"  mods folder      {mods.mods_dir()}")
    log = mods.log_file()
    say(f"  loader log       {log if log.exists() else '(nothing written yet)'}")
    say("")
    if not found:
        say("  no mods are installed — put a folder or a .zip in with: mods add <path>")
    for mod in found:
        say(f"  {'on ' if mod['enabled'] else 'off'}  {mod['name']:<34}"
            f"{format_size(mod['size']):>10}")
    say("")
    options = mods.options()
    say("  loader options")
    for key, value in sorted(options.as_dict().items()):
        say(f"    {key:<26} {json.dumps(value)}")
    say("")
    return {"version": mods.version(), "ready": xxmi_ready(), "enabled": mods_enabled(),
            "folder": str(mods.mods_dir()),
            "mods": [{**m, "path": str(m["path"])} for m in found],
            "options": options.as_dict()}


def find_mod(name: str) -> dict:
    mods = loader().mods()
    wanted = name.strip().lower()
    for mod in mods:
        if mod["name"].lower() == wanted:
            return mod
    matches = [m for m in mods if wanted in m["name"].lower()]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise StepError(f"There is no mod called {name!r}. "
                        f"There is: {', '.join(m['name'] for m in mods) or '(nothing)'}.")
    raise StepError(f"{name!r} could be any of: {', '.join(m['name'] for m in matches)}.")


def do_mods(args, progress: Progress) -> int:
    """Everything the Mods tab offered, as one subcommand with an action."""
    action, rest = args.action, list(args.rest)
    mods = loader()

    if action in ("list", "options"):
        if args.json:
            answer(_mods_json())
        else:
            show_mods()
        return 0

    if action in ("install", "update"):
        return run_steps("Setting up 3dmigoto",
                         [Step("Installing XXMI and EFMI", install_xxmi)], progress)

    if action in ("on", "off"):
        answer(set_mods_enabled(action == "on"))
        return 0

    if action == "add":
        if not rest:
            raise StepError("Give a folder or a .zip to take the mod from.")
        source = Path(rest[0]).expanduser()
        if not source.exists():
            raise StepError(f"{source} is not there.")
        name = mods.add(source)
        answer({"added": name, "into": str(mods.mods_dir())})
        return 0

    if action in ("enable", "disable"):
        if not rest:
            raise StepError("Give the name of a mod. `mods list` prints them.")
        mod = find_mod(rest[0])
        path = mods.set_enabled(mod, action == "enable")
        answer({mod["name"]: action + "d", "path": str(path)})
        return 0

    if action == "remove":
        if not rest:
            raise StepError("Give the name of a mod. `mods list` prints them.")
        mod = find_mod(rest[0])
        say(f"This deletes {mod['path']} ({format_size(mod['size'])}).")
        if input("Type the word 'delete' to go ahead: ").strip() != "delete":
            say("! left alone")
            return 1
        mods.remove_mod(mod)
        answer({"removed": mod["name"]})
        return 0

    if action == "option":
        if len(rest) < 2:
            raise StepError("Give an option and whether it is on, e.g.: "
                            "mods option debug_logging on")
        name, value = rest[0], rest[1].strip().lower()
        if value not in ("on", "off", "true", "false", "yes", "no", "1", "0"):
            raise StepError(f"{name} is on or off, not {rest[1]!r}.")
        changed = mod_options(**{name: value in ("on", "true", "yes", "1")})
        answer(changed.as_dict())
        return 0

    if action == "log":
        log = mods.log_file()
        if not log.exists():
            say(f"! 3dmigoto has written nothing to {log} yet. It writes it the first time "
                "it initialises, so a missing log means it was never loaded.")
            return 1
        say(f"-- {log}  ({format_size(log.stat().st_size)})")
        answer(log.read_text(encoding="utf-8", errors="replace"))
        return 0

    if action == "stage":
        # What `play` does to the loader, without starting anything — so the
        # ini, the links and the prefix edits can be looked at as they are.
        prefix = PREFIX / "pfx" if (PREFIX / "pfx").is_dir() else PREFIX
        folder = mods.stage(GAME_EXE, prefix=prefix, progress=progress)
        progress.done()
        answer({"loader_dir": str(folder), "ini": str(folder / "d3dx.ini"),
                "mods": str(mods.mods_dir()), "prefix": str(prefix)})
        return 0

    if action == "uninstall":
        say(f"This deletes {MIGOTO_DIR} — the loader, and every mod in it.")
        if input("Type the word 'delete' to go ahead: ").strip() != "delete":
            say("! left alone")
            return 1
        mods.remove()
        set_mods_enabled(False)
        say("== gone")
        return 0

    raise StepError(f"nothing handles mods {action!r}")


def _mods_json() -> dict:
    mods = loader()
    found = mods.mods()
    return {"version": mods.version(), "ready": xxmi_ready(), "enabled": mods_enabled(),
            "loader_dir": str(mods.loader_dir), "folder": str(mods.mods_dir()),
            "log": str(mods.log_file()),
            "mods": [{"name": m["name"], "enabled": m["enabled"], "size": m["size"],
                      "path": str(m["path"])} for m in found],
            "options": mods.options().as_dict()}


# ── the menu ─────────────────────────────────────────────────────────────────
def menu_rows() -> list:
    """The menu, rebuilt every time it is shown so it reflects what is there."""
    there = is_installed()
    mods = loader()
    rows = [
        Heading("The game"),
        Choice("Status", ["status"], note="what is installed and how it is set"),
        Choice("Status, and ask Gryphline", ["status", "--check"]),
        Choice("Install  (dwProton, then the game)" if not there else "Install again",
               ["install"], note="" if there else "~53 GiB"),
        Choice("Update", ["update"]),
        Choice("Repair  (re-check every file)", ["repair"]),
        Choice("Which version Gryphline offers", ["version"]),
        Heading("Mods — 3dmigoto / XXMI"),
        Choice("Mods: what is installed", ["mods", "list"]),
        Choice("Mods: install the loader" if not xxmi_ready() else "Mods: update the loader",
               ["mods", "install"], note=mods.version() or "EFMI + 3dmigoto libraries"),
        Choice("Mods: turn off" if mods_enabled() else "Mods: turn on",
               ["mods", "off" if mods_enabled() else "on"]),
        Choice("Mods: add one from a folder or .zip", ["mods", "add"],
               Arg("the folder or .zip", required=True)),
        Choice("Mods: enable one", ["mods", "enable"], Arg("which mod", required=True)),
        Choice("Mods: disable one", ["mods", "disable"], Arg("which mod", required=True)),
        Choice("Mods: delete one", ["mods", "remove"], Arg("which mod", required=True)),
        Choice("Mods: a loader option", ["mods", "option"],
               Arg("which option", required=True,
                   hint=", ".join(sorted(migoto.Options().as_dict()))),
               Arg("on or off", required=True, hint="on/off")),
        Choice("Mods: the loader's log", ["mods", "log"]),
        Choice("Mods: stage the loader now, without starting", ["mods", "stage"]),
        Heading("Playing"),
        Choice("Play", ["play"], note="mods on" if mods_enabled() else "no mods"),
        Choice("Print the launch command and stop", ["launch-command"]),
        Heading("Settings and folders"),
        Choice("Change a setting", ["set"],
               Arg("which setting", required=True,
                   hint=", ".join(k for k in sorted(DEFAULTS) if k != "installed_version")),
               Arg("its value", required=True)),
        Choice("Where everything is", ["path"]),
        Choice("Uninstall", ["uninstall"], note="asks first"),
    ]
    return rows


def menu_status() -> str:
    """The two lines above the menu: enough to know what picking something will do."""
    cfg = settings()
    proton = installed_proton()
    mods = loader()
    game = (f"Endfield {cfg.get('installed_version') or '?'}" if is_installed()
            else "Endfield is not installed")
    return (f"{game} · {proton.name if proton else 'no proton'} · "
            f"mods {'on' if mods_enabled() else 'off'}"
            f"{f' ({mods.version()})' if mods.version() else ''}\n"
            f"{paths.BASE}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="arknights_endfield.py", description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Set PLAYRAX_HOME to work somewhere other than ~/Games/Playrax.")
    parser.add_argument("-q", "--quiet", action="store_true",
                        help="only the answer, no progress or log output")
    # Not required: with nothing to do, the menu is what it does.
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("status", help="what is installed, and how it is configured")
    p.add_argument("--check", action="store_true", help="ask Gryphline for the current version")
    p.add_argument("--json", action="store_true", help="print the state as JSON")

    sub.add_parser("install", help="dwProton, then the game")
    sub.add_parser("proton", help="just the dwProton build")
    sub.add_parser("update", help="fetch a newer build if there is one")
    sub.add_parser("repair", help="re-check every file against Gryphline's checksums")
    sub.add_parser("version", help="print the version Gryphline currently offers")

    p = sub.add_parser("set", help="change one setting")
    p.add_argument("key", help="e.g. use_wayland, download_max_concurrent")
    p.add_argument("value")

    p = sub.add_parser("mods", help="3dmigoto: the loader, the mods, and its settings")
    p.add_argument("action", nargs="?", default="list",
                   choices=("list", "install", "update", "on", "off", "add", "enable",
                            "disable", "remove", "option", "options", "log", "stage",
                            "uninstall"),
                   help="list by default")
    p.add_argument("rest", nargs="*", help="a mod's name, a path, or an option and its value")
    p.add_argument("--json", action="store_true", help="print the answer as JSON")

    sub.add_parser("play", help="start the game, with its output here")
    sub.add_parser("launch-command", help="print what `play` would run, and stop")
    sub.add_parser("path", help="print the folders this uses")
    sub.add_parser("uninstall", help="delete the game and its prefix")
    sub.add_parser("menu", help="the menu, which is also what running with no arguments does")

    args = parser.parse_args(argv)
    progress = Progress(quiet=args.quiet)
    on_interrupt(progress)
    name = args.command or "menu"

    if name == "menu":
        # The menu runs the same subcommands through this same function, so
        # there is exactly one implementation of each and no way for the two
        # ways in to drift apart.
        return menu("Arknights: Endfield", menu_rows, main, status_for=menu_status)

    try:
        # ── looking ──
        if name == "path":
            answer({"base": str(BASE), "game": str(GAME_DIR), "download": str(DOWNLOAD_DIR),
                    "proton": str(PROTON_DIR), "prefix": str(PREFIX),
                    "settings": str(SETTINGS_FILE), "migoto": str(MIGOTO_DIR)})
            return 0

        if name == "status":
            if not args.json:
                show_status(check=args.check)
            else:
                cfg = settings()
                proton = installed_proton()
                answer({"installed": is_installed(),
                        "version": cfg.get("installed_version") or "",
                        "proton": proton.name if proton else "",
                        "prefix": str(PREFIX), "seven_zip": seven_zip() or "",
                        "update_waiting": game_update_waiting() if args.check else None,
                        "settings": cfg})
            return 0

        if name == "version":
            answer(latest_version(str(settings().get("installed_version") or "")))
            return 0

        if name == "launch-command":
            cmd, env, cwd = launch_command(progress)
            progress.done()
            answer({"command": cmd, "cwd": cwd,
                    "env": {k: v for k, v in env.items()
                            if k.startswith(("PROTON", "WINE", "DXVK", "STEAM_COMPAT",
                                             "MANGOHUD", "GAMEMODE"))}})
            return 0

        if name == "set":
            answer(set_setting(args.key, args.value))
            return 0

        # ── installing ──
        if name == "proton":
            return run_steps("Getting dwProton",
                             [Step("Getting dwProton", install_proton)], progress)

        if name == "install":
            return run_steps("Installing Arknights: Endfield", [
                Step("Getting dwProton", install_proton),
                Step("Downloading the game", download_game),
            ], progress)

        if name == "update":
            return run_steps("Updating Arknights: Endfield", [
                Step("Getting dwProton", install_proton),
                Step("Updating Endfield", download_game),
            ], progress)

        if name == "repair":
            return run_steps("Repairing Arknights: Endfield", [
                Step("Getting dwProton", install_proton),
                Step("Checking and repairing the game files",
                     lambda p: download_game(p, repair=True)),
            ], progress)

        # ── mods ──
        if name == "mods":
            return do_mods(args, progress)

        # ── playing ──
        if name == "play":
            # Staging reports through the progress, so the lines about the
            # loader and the prefix appear before the game's own output.
            cmd, env, cwd = launch_command(progress)
            progress.done()
            return play(cmd, env, cwd)

        if name == "uninstall":
            say(f"This deletes {BASE} and {PREFIX} — the game, and its whole prefix.")
            if input("Type the word 'delete' to go ahead: ").strip() != "delete":
                say("! left alone")
                return 1
            shutil.rmtree(PREFIX, ignore_errors=True)
            shutil.rmtree(BASE, ignore_errors=True)
            say("== gone")
            return 0

    except Cancelled:
        say("\n** stopped")
        return 130
    except StepError as exc:
        say(f"\n** {exc}")
        return 1
    except requests.RequestException as exc:
        say(f"\n** the network failed: {exc}")
        return 1

    parser.error(f"nothing handles {name!r}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
