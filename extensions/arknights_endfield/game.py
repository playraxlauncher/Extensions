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
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from playrax.api import paths
from playrax.api import run as gamekit
from playrax.api import require
from playrax.api.run import Cancelled, Progress, StepError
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

# Mods are off until somebody turns them on in the Mods tab: a mod loader
# is not part of installing a game.
DEFAULTS = {"use_xxmi": False, "use_gamemode": False, "use_mangohud": False, "use_wayland": True,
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
    # Retries are for a server that says no, not for one that says nothing:
    # a read that times out mid-transfer is handled by resuming, which keeps
    # the gigabytes already on disk.
    retry = Retry(total=3, backoff_factor=0.5, status_forcelist=[500, 502, 503, 504],
                  allowed_methods=frozenset({"GET", "POST"}))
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
        answer = http.post(BATCH_PROXY_URL, json=payload, timeout=API_TIMEOUT).json()
    except requests.Timeout as exc:
        raise StepError("Gryphline's launcher API did not answer within "
                        f"{API_TIMEOUT} seconds. Check the connection and try again.") from exc
    except requests.RequestException as exc:
        raise StepError(f"Gryphline's launcher API could not be reached: {exc}") from exc
    except ValueError as exc:
        raise StepError("Gryphline's launcher API answered with something that is not "
                        "JSON.") from exc
    replies = answer.get("proxy_rsps") or []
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
                    "What has been fetched is kept, so pressing Install again carries on "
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
                        "Press Install again to try it once more.")
    return target


_UPDATE_CACHE: dict = {"checked": 0.0, "version": ""}
_UPDATE_AGE = 3 * 3600


def game_update_waiting(*, force: bool = False) -> bool:
    """Whether Gryphline has a newer build than the one installed.

    Asked from the interface, so it answers from a kept result rather than
    going to the network every time a page is drawn; the answer is refreshed
    at most every few hours, or on demand.
    """
    installed = str(settings().get("installed_version") or "")
    if not installed or not is_installed():
        return False
    if not force and time.time() - _UPDATE_CACHE["checked"] < _UPDATE_AGE:
        return bool(_UPDATE_CACHE["version"]) and _UPDATE_CACHE["version"] != installed
    try:
        newest = latest_version(installed)["version"]
    except Exception:                                # noqa: BLE001 – offline is not an update
        _UPDATE_CACHE["checked"] = time.time()
        return False
    _UPDATE_CACHE.update({"checked": time.time(), "version": newest})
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

    sz = gamekit.seven_zip()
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
    gamekit.run([sz, "x", "-y", f"-o{GAME_DIR}", str(first)], progress,
                text=f"Unpacking Endfield {version}")
    for archive in parts:
        archive.unlink(missing_ok=True)
    shutil.rmtree(DOWNLOAD_DIR, ignore_errors=True)
    if not is_installed():
        raise StepError(f"{GAME_EXE} is not in {GAME_DIR} after unpacking – the download "
                        "may be incomplete. Try Repair.")
    cfg["installed_version"] = version
    save_settings(cfg)
    _UPDATE_CACHE.update({"checked": time.time(), "version": version})
    progress.line(f"Endfield {version} is installed.")
    return version


# ── XXMI (mods) ──────────────────────────────────────────────────────────────
# 3dmigoto, kept current by the ``migoto_mods`` extension — and kept *out* of
# Endfield's own folder, which is the only way it survives here.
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
    """What Playrax runs, and – when mods are on – where it runs it from.

    The working directory is the whole mechanism for the mods: Wine searches
    the executable's folder, then the working directory, then system32, and
    3dmigoto has to be found before DXVK's own ``d3d11.dll`` in system32. The
    executable stays where it is, so Anti-Cheat Expert and Unity both see the
    installation exactly as Gryphline's installer left it; only the working
    directory moves, and Unity locates ``Endfield_Data`` from the executable's
    path rather than from it.

    ``-force-d3d11`` is Endfield's own launch option, and XXMI passes the same
    one for the same reason: 3dmigoto is a Direct3D 11 layer and cannot do
    anything for a game that came up on 12.
    """
    cfg = settings()
    proton = installed_proton()
    if proton is None or not is_installed():
        raise StepError("Arknights: Endfield is not fully installed yet.")
    PREFIX.mkdir(parents=True, exist_ok=True)
    extra = [a for a in str(cfg.get("custom_launch_args") or "").split() if a]
    env = environment()
    mods = loader()
    work_dir = GAME_DIR
    if cfg.get("use_xxmi", False) and xxmi_ready():
        prefix = PREFIX / "pfx" if (PREFIX / "pfx").is_dir() else PREFIX
        work_dir = mods.stage(GAME_EXE, prefix=prefix)
    else:
        # Mods off means the game's folder holds nothing of ours, which is
        # also what it has to look like for the anti-cheat.
        mods.remove_from_game()
    cmd = [str(proton / "proton"), "run", str(game_exe()), "-force-d3d11", *extra]
    return cmd, env, str(work_dir)
