"""The BedrockOnLinux runtime: getting it, keeping it current, driving it.

BedrockOnLinux (MIT, github.com/Wyze3306/BedrockOnLinux) is how the *Windows*
build of Minecraft Bedrock runs on Linux: its own GDK-Proton engine, the Xbox
Live GameInput and XUser shims, the prefix fixups, and the Store download that
fetches the game with your own Microsoft account. It is a Python project, and
it publishes a one-megabyte zipapp of itself.

That zipapp is what Playrax uses. Not the AppImage: an AppImage is 174 MB,
wants libfuse, unpacks itself into the user's temp directory, and — the point
of this extension — brings its own launcher window. The whole idea here is
that Minecraft Bedrock is a game *in Playrax*, with Playrax's own pages, so a
second launcher appearing is the failure, not the feature.

What runs where:

* **Questions** (which builds exist, is an account linked, what is installed)
  go to :mod:`probe`, in a throwaway interpreter that prints JSON. Nothing
  from BedrockOnLinux is ever imported into Playrax's own process.
* **Work** (install, update, repair) runs the zipapp's own command line inside
  a Playrax job, with its output in the job log.
* **Playing** runs ``play``, tracked by Playrax like any other game — one
  process, no window of its own.

Everything it writes goes to Playrax's folder for this game, so the engine,
the prefix, the builds and your worlds sit with Playrax's other games rather
than in ``~/.local/share``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from playrax.api import paths, read_json, write_json
from playrax.api import run as gamekit
from playrax.api.run import Cancelled, Progress, StepError

REPO = "Wyze3306/BedrockOnLinux"
PROJECT_PAGE = f"https://github.com/{REPO}"
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases/latest"

BASE = paths.INSTALLED_GAMES_DIR / "minecraft_bedrock"
RUNTIME_DIR = BASE / "runtime"          # the zipapp and its checksum record
BOL_HOME = BASE / "home"                # everything BedrockOnLinux writes
STATE_FILE = BASE / "runtime.json"
PROBE = Path(__file__).resolve().parent / "probe.py"

#: How often to look for a newer BedrockOnLinux. It is an actively developed
#: project that follows Minecraft's own releases, so this is short.
UPDATE_EVERY = 6 * 3600

#: A question should be quick. Signing in is a person typing a code on another
#: device, so it is given the quarter of an hour Microsoft allows.
PROBE_TIMEOUT = 120
LOGIN_TIMEOUT = 16 * 60


# ── what we know about the runtime we have ───────────────────────────────────
def state() -> dict:
    return read_json(STATE_FILE, {}) or {}


def save(**values) -> None:
    BASE.mkdir(parents=True, exist_ok=True)
    write_json(STATE_FILE, {**state(), **values})


def zipapp() -> Path | None:
    """The BedrockOnLinux zipapp in use, if one has been downloaded."""
    name = state().get("file")
    if name:
        path = RUNTIME_DIR / name
        if path.is_file():
            return path
    found = sorted(RUNTIME_DIR.glob("*.pyz")) if RUNTIME_DIR.is_dir() else []
    return found[-1] if found else None


def installed() -> bool:
    return zipapp() is not None


def version() -> str:
    return str(state().get("version") or "")


def update_due() -> bool:
    return installed() and time.time() - float(state().get("checked") or 0) > UPDATE_EVERY


# ── getting it ───────────────────────────────────────────────────────────────
def latest_release() -> dict:
    return gamekit.get_json(RELEASES_API, timeout=30)


def _asset(release: dict, ends_with: str) -> dict | None:
    for item in release.get("assets", []):
        if str(item.get("name", "")).endswith(ends_with):
            return item
    return None


def _published_sha256(release: dict, name: str) -> str:
    """The digest the release publishes for ``name``, or ``""`` if it does not.

    BedrockOnLinux signs its releases with a ``SHA256SUMS`` file. Playrax
    downloads a program that will run on this machine, so it checks.
    """
    sums = _asset(release, "SHA256SUMS")
    if sums is None:
        return ""
    try:
        import requests
        response = requests.get(sums["browser_download_url"], headers=gamekit.UA, timeout=30)
        response.raise_for_status()
        text = response.text
    except Exception:                                # noqa: BLE001 – absence is not fatal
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
    except Exception as exc:                         # noqa: BLE001 – shown to the user
        if installed() and not force:
            progress.line(f"Could not check for a newer BedrockOnLinux ({exc}) – "
                          "using the one already here.")
            return version()
        raise StepError(f"BedrockOnLinux could not be downloaded: {exc}") from exc

    newest = str(release.get("tag_name", "")).lstrip("vV")
    if installed() and newest == version() and not force:
        save(checked=time.time())
        progress.line(f"BedrockOnLinux {newest} is already the newest.")
        return newest

    item = _asset(release, ".pyz")
    if item is None:
        raise StepError("That BedrockOnLinux release publishes no zipapp – see "
                        f"{PROJECT_PAGE}/releases")
    wanted = _published_sha256(release, item["name"])
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    target = RUNTIME_DIR / item["name"]
    gamekit.download(item["browser_download_url"], target, progress,
                     f"Downloading BedrockOnLinux {newest}", sha256=wanted)
    if not wanted:
        progress.line("Note: this release published no checksum for the zipapp.")
    for old in RUNTIME_DIR.glob("*.pyz"):
        if old != target:
            old.unlink(missing_ok=True)
    save(version=newest, file=item["name"], checked=time.time(),
         sha256=wanted or hashlib.sha256(target.read_bytes()).hexdigest())
    progress.line(f"BedrockOnLinux {newest} is in place.")
    return newest


# ── running it ───────────────────────────────────────────────────────────────
def interpreter() -> str:
    """The Python to run BedrockOnLinux with.

    Playrax's own interpreter, which is a real CPython with a working
    ``site-packages`` – the zipapp needs ``cryptography`` for the Xbox Live
    token signing, and BedrockOnLinux installs that itself when it is missing.
    """
    return sys.executable or shutil.which("python3") or "python3"


def environment(extra: dict | None = None) -> dict:
    """The environment BedrockOnLinux runs in, pointed at Playrax's folder."""
    env = dict(os.environ)
    app = zipapp()
    BOL_HOME.mkdir(parents=True, exist_ok=True)
    env["BOL_HOME"] = str(BOL_HOME)
    if app is not None:
        # The zipapp is importable as well as runnable, which is what lets
        # probe.py ask BedrockOnLinux questions directly.
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{app}{os.pathsep}{existing}" if existing else str(app)
    cache = BASE / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    # Set, not defaulted: Playrax has its own XDG_CACHE_HOME, and inheriting it
    # would put BedrockOnLinux's engine cache outside this game's folder.
    env["XDG_CACHE_HOME"] = str(cache)
    # Nothing here should ever draw a window of its own.
    env["BOL_NO_GUI"] = "1"
    env.update(extra or {})
    return env


def require_runtime() -> Path:
    app = zipapp()
    if app is None:
        raise StepError("BedrockOnLinux is not installed yet. Press Install on the game.")
    return app


def command(args: list[str]) -> tuple[list[str], dict, str]:
    """``(command, environment, working directory)`` for one BedrockOnLinux run."""
    app = require_runtime()
    return [interpreter(), str(app), *args], environment(), str(BASE)


def run(args: list[str], progress: Progress, *, text: str = "") -> int:
    """Run a BedrockOnLinux command inside a job, output going to its log."""
    cmd, env, cwd = command(args)
    return gamekit.run(cmd, progress, cwd=Path(cwd), env=env,
                       text=text or f"BedrockOnLinux {args[0] if args else ''}")


# ── asking it things ─────────────────────────────────────────────────────────
class ProbeError(StepError):
    """BedrockOnLinux could not answer."""


class Asking:
    """One question in flight, so the caller can watch it and call it off.

    A sign-in is a person typing a code on another device, which means the
    question outlives any sensible wait and the window showing it has to be
    closable. Closing it has to actually stop the asking, or the flow carries
    on invisibly and the next attempt races it.
    """

    def __init__(self, process: subprocess.Popen):
        self.process = process
        self.cancelled = False

    def stop(self) -> None:
        self.cancelled = True
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()


def probe(command_name: str, *args: str, timeout: float = PROBE_TIMEOUT,
          on_event=None, log=None, started=None) -> dict:
    """Ask :mod:`probe` a question in a throwaway interpreter, and read the JSON.

    ``on_event(kind, payload)`` is called for everything the probe says before
    its answer, which is how a sign-in code reaches the screen while the
    sign-in is still going on. It runs on whichever thread is reading, so a
    caller that touches widgets has to hand the news over itself.

    ``started(asking)`` is handed an :class:`Asking` as soon as there is one,
    so the caller can stop it.
    """
    require_runtime()
    cmd = [interpreter(), str(PROBE), command_name, *args]
    process = subprocess.Popen(cmd, env=environment(), cwd=str(BASE),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, errors="replace", bufsize=1)
    asking = Asking(process)
    if started is not None:
        started(asking)
    result: dict = {}
    failure = ""
    noise = ""
    try:
        assert process.stdout is not None
        for line in process.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except ValueError:
                continue
            kind = payload.pop("event", "")
            if kind == "result":
                result = payload
            elif kind == "error":
                failure = str(payload.get("message") or "")
            elif on_event is not None:
                on_event(kind, payload)
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        raise ProbeError(f"BedrockOnLinux did not answer within {int(timeout)} seconds.") from None
    finally:
        if process.stderr is not None:
            noise = process.stderr.read() or ""
        if noise and log is not None:
            log(noise)
    if asking.cancelled:
        raise Cancelled()
    if failure:
        raise ProbeError(failure)
    if process.returncode != 0 and not result:
        raise ProbeError(f"BedrockOnLinux stopped with exit code {process.returncode}."
                         + (f"\n{noise.strip()[-400:]}" if noise.strip() else ""))
    return result


def quiet_probe(command_name: str, *args: str, default=None):
    """:func:`probe`, but ``default`` instead of raising – for drawing a page."""
    try:
        return probe(command_name, *args)
    except Exception:                                # noqa: BLE001 – a page, not a job
        return default


# ── the things Playrax asks ──────────────────────────────────────────────────
#: What a state answer always has, whatever happened while getting it. A page
#: reading this must never have to guard every key.
UNKNOWN: dict = {"bol_version": "", "data": "", "signed_in": False, "gamertag": "",
                 "game_dir": "", "playable": False, "edition": "", "proton_source": "",
                 "mc_version": "", "store_signed_in": False, "pending": []}


def status() -> dict:
    """Everything the game's page needs, in one question."""
    if not installed():
        return dict(UNKNOWN)
    return {**UNKNOWN, **(quiet_probe("state", default={}) or {})}


def game_ready() -> bool:
    return bool(status().get("playable"))


def signed_in() -> bool:
    return bool(status().get("signed_in"))


def play_command() -> tuple[list[str], dict, str]:
    """What Playrax runs for the Play button: the game, and nothing else.

    ``play`` starts Minecraft and waits on it, so Playrax tracks one process
    and gets the exit code, the play time and the log. BedrockOnLinux's own
    window is never opened.
    """
    return command(["play"])


def setup_args(edition: str = "", build: str = "", *, force: bool = False) -> list[str]:
    args = ["setup"]
    if edition:
        args += ["--mc", edition]
    if build:
        args += ["--version", build]
    if force:
        args.append("--force")
    if edition == "preview" or state().get("beta"):
        args.append("--beta")
    return args


def uninstall_everything() -> None:
    shutil.rmtree(BASE, ignore_errors=True)
