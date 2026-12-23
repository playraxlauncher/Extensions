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
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from playrax.api import paths, read_json, write_json
from playrax.api import run as gamekit
from playrax.api.run import Cancelled, Progress, StepError, version_key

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

#: How long a cancelled probe is given to close Microsoft's own window before
#: it is killed. ``xodus.cancel_login`` allows itself five seconds.
STOP_GRACE = 12

#: A build is several gigabytes over somebody's home connection, and the prefix
#: is built afterwards. There is no sensible deadline for that, only one that
#: says "this is not going to finish".
INSTALL_TIMEOUT = 8 * 3600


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
    """Whether it is time to *look* for a newer BedrockOnLinux. Not whether there is one."""
    return installed() and time.time() - float(state().get("checked") or 0) > UPDATE_EVERY


def engine_update_waiting() -> bool:
    """Whether a newer BedrockOnLinux than this one is known about, from what was written down."""
    newest = str(state().get("newest_engine") or "")
    return bool(installed() and newest and version_key(newest) > version_key(version()))


def check_engine_update() -> None:
    """Ask GitHub what the newest BedrockOnLinux is, and write it down. Background only."""
    if not update_due():
        return
    try:
        newest = str(latest_release().get("tag_name") or "").lstrip("vV")
    except Exception:                                # noqa: BLE001 – offline is not an update
        return
    save(checked=time.time(), newest_engine=newest)


# ── is there a newer Minecraft? ──────────────────────────────────────────────
# Separate from the engine above. The answer costs a Store catalogue lookup, so
# it happens in :func:`check_game_update` on a background thread, and what it
# learns is written down. Asking is a file read.
#: How long a catalogue answer is trusted. Bedrock ships a build every week or
#: two, so this only has to be shorter than that.
GAME_CHECK_EVERY = 6 * 3600


def newer_build() -> str:
    """The build the Store has that is newer than the installed one, if any."""
    return str(state().get("newest_build") or "")


def game_update_waiting() -> bool:
    """Whether a newer Minecraft build than the installed one is known about.

    From what was written down, never from the network – see above.
    """
    if not installed():
        return False
    newest = newer_build()
    current = str(local_status().get("mc_version") or "")
    if not newest or not current:
        return False
    return version_key(newest) > version_key(current)


def game_check_due() -> bool:
    return installed() and \
        time.time() - float(state().get("game_checked") or 0) > GAME_CHECK_EVERY


def check_game_update(*, force: bool = False) -> str:
    """Ask the Store what the newest build is, and write it down. Background only.

    Quiet about failure: being offline is not an update, and a game that
    announced "could not check" every time it was drawn would be worse than
    one that checks again in six hours.
    """
    if not installed() or (not force and not game_check_due()):
        return newer_build()
    current = local_status()
    edition = str(current.get("edition") or "release")
    answer = quiet_probe("versions", edition, default=None)
    builds = (answer or {}).get("versions") or []
    newest = ""
    for item in builds:
        version = str(item.get("version") or "")
        if version and (not newest or version_key(version) > version_key(newest)):
            newest = version
    # Written even when nothing is newer, so the next six hours are quiet.
    save(game_checked=time.time(), newest_build=newest)
    return newest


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

    BedrockOnLinux publishes a ``SHA256SUMS`` file with its releases. Playrax
    downloads a program that will run on this machine, so it checks – and one
    that is published but cannot be read is a reason to stop, not to go
    without.
    """
    sums = _asset(release, "SHA256SUMS")
    if sums is None:
        return ""
    try:
        import requests
        response = requests.get(sums["browser_download_url"], headers=gamekit.UA, timeout=30)
        response.raise_for_status()
        text = response.text
    except Exception as exc:                         # noqa: BLE001 – shown to the user
        raise StepError(f"BedrockOnLinux's checksums could not be read: {exc}") from exc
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
        save(checked=time.time(), newest_engine=newest)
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
                     f"Downloading BedrockOnLinux {newest}", checksum=wanted)
    if not wanted:
        progress.line("Note: this release published no checksum for the zipapp.")
    for old in RUNTIME_DIR.glob("*.pyz"):
        if old != target:
            old.unlink(missing_ok=True)
    save(version=newest, file=item["name"], checked=time.time(), newest_engine=newest,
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


def terminal_command(*args: str) -> str:
    """The same run, as something to paste into a terminal.

    With the folder it is to act on: without that, BedrockOnLinux looks at the
    installation its own launcher would have made, and finds nothing there.
    """
    return shlex.join(["env", f"BOL_HOME={BOL_HOME}", interpreter(), str(zipapp() or ""), *args])


def run(args: list[str], progress: Progress, *, text: str = "") -> int:
    """Run a BedrockOnLinux command inside a job, output going to its log."""
    cmd, env, cwd = command(args)
    return gamekit.run(cmd, progress, cwd=Path(cwd), env=env,
                       text=text or f"BedrockOnLinux {args[0] if args else ''}")


# ── asking it things ─────────────────────────────────────────────────────────
class ProbeError(StepError):
    """BedrockOnLinux could not answer."""


def _own_group(process: subprocess.Popen) -> int | None:
    """The process group to signal, or ``None`` to signal the process alone.

    Signalling a group is how the Store downloader's own children are reached –
    and a way to kill Playrax by accident, because a process started without a
    session of its own is in *Playrax's* group. So it is used only once it is
    known not to be ours.
    """
    try:
        group = os.getpgid(process.pid)
    except OSError:
        return None
    return group if group != os.getpgid(0) else None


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
        """Ask it to stop, and return at once.

        The probe has to be given time to take Microsoft's sign-in window down
        with it – that window is a process group of its own, so killing the
        probe outright would orphan it and the next attempt would be refused
        because "a sign-in is already open". So: terminate, and let a thread of
        its own do the waiting. This runs when a dialog is closed, on the
        interface thread, and closing a window must never hang the launcher.
        """
        self.cancelled = True
        process = self.process
        if process.poll() is not None:
            return

        group = _own_group(process)

        def press() -> None:
            for signal_number in (signal.SIGTERM, signal.SIGKILL):
                if process.poll() is not None:
                    return
                try:
                    if group is not None:
                        os.killpg(group, signal_number)
                    else:
                        process.send_signal(signal_number)
                except OSError:
                    return
                try:
                    process.wait(timeout=STOP_GRACE)
                    return
                except subprocess.TimeoutExpired:
                    continue

        threading.Thread(target=press, name="bedrock-stop", daemon=True).start()


def probe(command_name: str, *args: str, timeout: float = PROBE_TIMEOUT,
          on_event=None, log=None, started=None, secret: str = "") -> dict:
    """Ask :mod:`probe` a question in a throwaway interpreter, and read the JSON.

    ``on_event(kind, payload)`` is called for everything the probe says before
    its answer, which is how a sign-in code reaches the screen while the
    sign-in is still going on. It runs on whichever thread is reading, so a
    caller that touches widgets has to hand the news over itself.

    ``started(asking)`` is handed an :class:`Asking` as soon as there is one,
    so the caller can stop it.

    ``secret`` is written to the probe's standard input and nowhere else. A
    sign-in token handed over as an argument would be readable out of
    ``/proc`` by every process on the machine for as long as the probe ran.
    """
    require_runtime()
    cmd = [interpreter(), str(PROBE), command_name, *args]
    process = subprocess.Popen(cmd, env=environment(), cwd=str(BASE),
                               stdin=subprocess.PIPE if secret else subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, errors="replace", bufsize=1,
                               # Its own session: the Store downloader starts
                               # children, and stopping has to reach them too.
                               start_new_session=True)
    if secret and process.stdin is not None:
        try:
            process.stdin.write(secret)
        finally:
            process.stdin.close()
    asking = Asking(process)
    if started is not None:
        started(asking)
    # Reading waits for as long as the probe has its output open, so the limit
    # has to be kept by something that is not reading.
    too_long = threading.Event()

    def give_up() -> None:
        too_long.set()
        asking.stop()

    limit = threading.Timer(timeout, give_up)
    limit.daemon = True
    limit.start()
    result: dict = {}
    failure = ""
    tail: list[str] = []

    def drain_noise() -> None:
        """Read what BedrockOnLinux prints *while* it prints it.

        Everything it says about itself – which build it is installing, which
        step the prefix is on, every warning – comes out here, and reading it
        only once the command had ended meant a download reported nothing for
        the twenty minutes it took and then everything at once. It is also the
        only place a failure explains itself.
        """
        if process.stderr is None:
            return
        for raw in process.stderr:
            text = raw.rstrip()
            if not text:
                continue
            tail.append(text)
            del tail[:-60]
            if log is not None:
                log(text)
            if on_event is not None:
                on_event("line", {"text": text})

    noise_reader = threading.Thread(target=drain_noise, name="bedrock-log", daemon=True)
    noise_reader.start()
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
        process.wait()
    finally:
        limit.cancel()
        noise_reader.join(timeout=2)
    if too_long.is_set():
        raise ProbeError(f"BedrockOnLinux did not answer within {int(timeout)} seconds.")
    noise = "\n".join(tail)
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
                 "mc_version": "", "store_signed_in": False, "pending": [],
                 "gpu_blocked": False, "gpu_problem": "", "gpu_can_acknowledge": False,
                 "gpu_message": ""}


# ── what BedrockOnLinux writes down, read directly ───────────────────────────
# Every one of these files is BedrockOnLinux's, under the folder Playrax gives
# it as ``BOL_HOME``, and every one of them is small. Reading them here is not
# a shortcut around the probe: it is what makes selecting this game in the
# library as quick as selecting any other one.
#
# Asking the probe cost a quarter of a second each time, and Playrax asks
# several times whenever the game is drawn – whether it is installed, what its
# status line says, which mode the Play button is in, whether a gate is in the
# way. That was a second of a frozen window every time the game was clicked,
# and the answer was four small JSON files all along.
#
# The probe is still the authority: :func:`confirm` asks it in the background
# and its answer is merged over this one, so if BedrockOnLinux ever keeps these
# things somewhere else, the page corrects itself rather than lying.
#: Where each of them sits under BedrockOnLinux's data folder. Kept as parts
#: and joined when they are read, not resolved once at import: ``BOL_HOME`` is
#: what Playrax hands BedrockOnLinux, and a path frozen at import time is a
#: path that stops following it.
MSA_TOKEN_FILE = ("msa", "token.json")
BOL_SETTINGS = ("settings.json",)
PREAUTH_DEVICE = ("winegdk-preauth", "device.json")
XODUS_KEYRING = ("xodus-home", ".xodus-keyring.ron")
#: The marker BedrockOnLinux leaves while a GPU session is in flight, and
#: refuses to launch over if that session never came back.
GPU_MARKER = (".gpu-launch-in-progress.json",)

#: Where the kernel keeps the identity of this boot. The marker records the
#: boot it was written on, and the difference between "this boot" and "a boot
#: ago" is the difference between "reboot first" and "this can be cleared".
BOOT_ID_FILE = Path("/proc/sys/kernel/random/boot_id")

#: What the keyring holds once a *person* has signed in, as opposed to the
#: device credentials every xodus-cli command provisions for itself.
STORE_USER_TOKENS = b"user-tokens"

NO_BUILD = ("No Minecraft build is installed yet. Pick one in this game's Properties.")
NO_ACCOUNT = ("No Microsoft account is linked yet. Sign in from this game's Properties.")
#: Said when a launch is refused over a previous session that never returned.
#: It names the command, because clearing the block is deliberately not
#: something Playrax does on somebody's behalf – see :func:`gpu_safety`.
GPU_BLOCKED = (
    "BedrockOnLinux will not start Minecraft: the last graphics session did not come back "
    "cleanly. Check the graphics driver, then clear the block from this game's Properties.")
GPU_BLOCKED_THIS_BOOT = (
    "BedrockOnLinux will not start Minecraft: a graphics session was interrupted during this "
    "boot. Reboot before trying again.")


def bol_path(*parts: str) -> Path:
    return BOL_HOME.joinpath(*parts)


def _json(*parts: str) -> dict:
    data = read_json(bol_path(*parts), {})
    return data if isinstance(data, dict) else {}


def signed_in_locally() -> bool:
    """Whether BedrockOnLinux holds a refresh token for the in-game account."""
    return bool(_json(*MSA_TOKEN_FILE).get("refresh_token"))


def store_signed_in_locally() -> bool:
    """Whether xodus holds a *user* session, which is what a download needs."""
    try:
        return STORE_USER_TOKENS in bol_path(*XODUS_KEYRING).read_bytes()
    except OSError:
        return False


def _boot_id() -> str:
    try:
        return BOOT_ID_FILE.read_text().strip()
    except OSError:
        return ""


def _pid_alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
    except (OSError, TypeError, ValueError):
        return False
    return True


def gpu_block_locally() -> dict:
    """Whether a launch is blocked, decided from the marker file alone.

    The same four cases BedrockOnLinux's own ``_acknowledgement_marker_scope``
    distinguishes, read here so that the library can say "this will not start"
    without paying for a probe on every redraw. It is the common case and the
    cheap one: a marker, a boot id and a ``kill(pid, 0)``.

    It is deliberately not the whole truth – a fatal driver event in the
    journal blocks a launch with no marker at all, and only BedrockOnLinux
    looks there. :func:`gpu_safety` asks it, and :func:`confirm` merges that
    answer over this one.
    """
    marker = read_json(bol_path(*GPU_MARKER), None)
    if not isinstance(marker, dict):
        return {"gpu_blocked": False, "gpu_problem": "", "gpu_can_acknowledge": False,
                "gpu_message": ""}
    boot, written = _boot_id(), str(marker.get("boot_id") or "")
    if not boot or not written:
        # It cannot prove which boot it belongs to, which BedrockOnLinux treats
        # as unclearable rather than harmless.
        return {"gpu_blocked": True, "gpu_problem": GPU_BLOCKED,
                "gpu_can_acknowledge": False,
                "gpu_message": "The interrupted-launch marker cannot prove which boot it "
                               "belongs to."}
    if written != boot:
        return {"gpu_blocked": True, "gpu_problem": GPU_BLOCKED,
                "gpu_can_acknowledge": True,
                "gpu_message": "A Minecraft graphics session from a previous boot never "
                               "returned."}
    if _pid_alive(marker.get("launcher_pid")):
        # Minecraft is running right now. Not a block – the opposite.
        return {"gpu_blocked": False, "gpu_problem": "", "gpu_can_acknowledge": False,
                "gpu_message": ""}
    return {"gpu_blocked": True, "gpu_problem": GPU_BLOCKED_THIS_BOOT,
            "gpu_can_acknowledge": False,
            "gpu_message": "The interrupted graphics session happened during this boot."}


def local_status() -> dict:
    """Everything the library needs, from files alone – no process, no network."""
    if not installed():
        return dict(UNKNOWN)
    settings = _json(*BOL_SETTINGS)
    game_dir = str(settings.get("game_dir") or "")
    playable = bool(game_dir) and (Path(game_dir) / "Minecraft.Windows.exe").exists()
    account = signed_in_locally()
    gpu = gpu_block_locally()
    pending = []
    if gpu["gpu_blocked"]:
        # First: it is the one that stops a launch outright, and the only one
        # whose cause is nothing the player did.
        pending.append(gpu["gpu_problem"])
    if not playable:
        pending.append(NO_BUILD)
    if not account:
        pending.append(NO_ACCOUNT)
    return {**UNKNOWN, **gpu,
            "bol_version": version(),
            "data": str(BOL_HOME),
            "signed_in": account,
            "gamertag": str(_json(*PREAUTH_DEVICE).get("xbl_gamertag") or ""),
            "game_dir": game_dir,
            "playable": playable,
            "edition": str(settings.get("mc_edition") or ""),
            "proton_source": str(settings.get("proton_source") or ""),
            "mc_version": str(settings.get("mc_version") or "") if playable else "",
            "store_signed_in": store_signed_in_locally(),
            "pending": pending}


#: The probe's own answer, once it has given one. Merged over the local read so
#: that anything BedrockOnLinux knows and these files do not still gets through.
_confirmed: dict = {}


def status() -> dict:
    """Everything the game's page needs. Cheap enough to call on every redraw."""
    if not installed():
        return dict(UNKNOWN)
    here = local_status()
    known = {**here, **_confirmed}
    if here["gpu_blocked"]:
        # The marker is there now, whatever the answer was a while ago.
        known.update({key: here[key] for key in here if key.startswith("gpu_")})
    return known


def engine_label() -> str:
    """The Windows engine BedrockOnLinux runs the game with.

    It brings its own – a GDK-Proton build, or a Proton it was pointed at –
    so Playrax's own runner list knows nothing about it and the name has to
    come from BedrockOnLinux's settings.
    """
    settings = _json(*BOL_SETTINGS)
    tag = str(settings.get("proton_tag") or settings.get("proton_source") or "")
    if tag == "winegdk":
        built = str(settings.get("winegdk_built") or "")
        detail = built.split(":", 1)[-1] if ":" in built else built
        return f"GDK-Proton {detail}".strip() if detail else "GDK-Proton"
    if tag:
        return tag
    proton = str(settings.get("proton") or "")
    return Path(proton).name if proton else ""


def gpu_safety() -> dict:
    """What BedrockOnLinux says about the graphics session, authoritatively.

    Costs a probe and a look through the kernel journal, so it is asked when a
    page is opened rather than whenever the library draws a tile.

    Clearing the block is not here, and that is on purpose. The refusal exists
    so that a machine which locked up rendering Minecraft is not told to render
    Minecraft again on the next click; a launcher that quietly cleared it on
    the way past would have removed the only thing standing between a known
    driver fault and a hard lock. Playrax's part is to say what is wrong and
    name the deliberate action — ``bedrock-on-linux doctor
    --acknowledge-gpu-crash`` — which re-checks eligibility itself.
    """
    answer = quiet_probe("gpu-safety", default=None)
    if not isinstance(answer, dict) or not answer:
        return gpu_block_locally()
    problem = str(answer.get("problem") or "")
    blocked = bool(answer.get("blocked"))
    return {"gpu_blocked": blocked,
            "gpu_problem": (GPU_BLOCKED if blocked and answer.get("can_acknowledge")
                            else problem or (GPU_BLOCKED_THIS_BOOT if blocked else "")),
            "gpu_can_acknowledge": bool(answer.get("can_acknowledge")),
            "gpu_message": str(answer.get("message") or ""),
            "gpu_detail": problem}


# ── BedrockOnLinux's own settings ────────────────────────────────────────────
def game_settings() -> dict:
    """The BedrockOnLinux settings Playrax offers, and their defaults.

    Read through the probe rather than straight out of ``settings.json``,
    because the defaults belong to BedrockOnLinux: a key absent from the file
    is not "off", it is whatever that version assumes, and that is a thing to
    ask rather than to copy.
    """
    answer = quiet_probe("settings", default=None)
    if isinstance(answer, dict) and isinstance(answer.get("settings"), dict):
        return {"settings": answer["settings"],
                "defaults": answer.get("defaults") or {}}
    return {"settings": {}, "defaults": {}}


def env_pairs(text: str) -> dict:
    """BedrockOnLinux's ``custom_env`` string, as the variables it sets.

    It keeps them as one shell-quoted line rather than a mapping, and splits
    it with :func:`shlex.split` – so that is what reads it here, or a value
    with a space in it would come back as two variables.
    """
    if not str(text or "").strip():
        return {}
    try:
        tokens = shlex.split(str(text).strip())
    except ValueError:
        # An unclosed quote. BedrockOnLinux ignores the lot and says so in its
        # log; showing nothing matches that rather than guessing a repair.
        return {}
    found = {}
    for token in tokens:
        if "=" not in token:
            continue
        key, _, value = token.partition("=")
        if key.strip():
            found[key.strip()] = value
    return found


def env_text(pairs: dict) -> str:
    """The inverse: variables back into the one line BedrockOnLinux stores."""
    return " ".join(shlex.quote(f"{key}={value}") for key, value in pairs.items() if key)


def set_game_settings(values: dict) -> dict:
    """Give BedrockOnLinux settings new values, through its own writer."""
    pairs = []
    for name, value in values.items():
        if isinstance(value, bool):
            value = "true" if value else "false"
        pairs.append(f"{name}={value}")
    if not pairs:
        return {}
    answer = probe("set-settings", *pairs)
    return dict(answer.get("changed") or {})


def confirm() -> dict:
    """Ask the probe, and remember what it said. For a background thread."""
    global _confirmed
    answer = quiet_probe("state", default=None)
    if isinstance(answer, dict) and answer:
        _confirmed = answer
    return status()


def forget_confirmation() -> None:
    """After a sign-in, a sign-out or an install – the old answer is stale."""
    global _confirmed
    _confirmed = {}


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


# ── signing in to Microsoft ──────────────────────────────────────────────────
_page: dict = {}


def sign_in_page() -> dict:
    """Microsoft's sign-in address, and the address the token comes back on.

    Asked of BedrockOnLinux rather than written down here, so the client and
    the scope are always the ones the rest of it uses. The answer cannot change
    while Playrax is running, so it is asked for once.
    """
    global _page
    if not _page:
        answer = probe("sign-in-page")
        if not answer.get("url") or not answer.get("redirect"):
            raise ProbeError("BedrockOnLinux did not say where Microsoft's sign-in page is.")
        _page = answer
    return dict(_page)


def save_token(token: str) -> dict:
    """Hand a refresh token from the sign-in window to BedrockOnLinux."""
    if not token:
        raise ProbeError("The sign-in did not return a token.")
    answer = probe("save-token", secret=token)
    forget_confirmation()
    return answer


def install_build(progress: Progress, edition: str = "", build: str = "", *,
                  force: bool = False) -> dict:
    """Download a build and prepare it, with the download's own bytes on the bar.

    This is the one piece of work worth watching – several gigabytes from the
    Microsoft Store – and it used to report nothing at all. BedrockOnLinux's
    command line takes no progress callback, so the downloader drew its bars on
    a terminal that was not there; the probe calls ``do_setup`` with one
    instead, and what it reports arrives here as it happens.

    Pressing Stop has to work at every moment of it, including the long quiet
    stretches, so the cancel is watched on a thread of its own rather than
    only between two lines of output.
    """
    watching = threading.Event()
    holder: dict = {}

    def started(asking: Asking) -> None:
        holder["asking"] = asking

        def watch() -> None:
            while not watching.wait(0.2):
                if progress.cancel.is_set():
                    asking.stop()
                    return

        threading.Thread(target=watch, name="bedrock-cancel", daemon=True).start()

    def event(kind: str, payload: dict) -> None:
        if kind == "progress":
            total = int(payload.get("total") or 0)
            done = min(int(payload.get("done") or 0), total) if total else 0
            progress.text(_installing(build), done, total)
        elif kind == "line":
            text = str(payload.get("text") or "").strip()
            if text:
                progress.line(text)

    # setup_args() leads with the command name, which the probe supplies itself.
    args = setup_args(edition, build, force=force)[1:]
    try:
        return probe("setup", *args, timeout=INSTALL_TIMEOUT, on_event=event,
                     started=started)
    finally:
        watching.set()


def _installing(build: str) -> str:
    return f"Downloading Minecraft {build}" if build else "Downloading Minecraft"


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
