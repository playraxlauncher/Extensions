#!/usr/bin/env python3
"""Minecraft: Bedrock, from a terminal — the extension's logic without Playrax.

The ``minecraft_bedrock`` extension is four files, and two of them are Qt: a
properties page and a web sign-in window. When the game does not start, that
window is in the way of finding out why. This is the other half of the
extension — fetching BedrockOnLinux's zipapp, driving it through
:mod:`bedrock_probe`, reading its state off disk, and running ``play`` — with
the pages replaced by subcommands and the job queue replaced by this process.

What is deliberately the same as the extension:

* the same zipapp, from the same release, checked against the same
  ``SHA256SUMS``;
* the same ``BOL_HOME``, ``XDG_CACHE_HOME``, ``PYTHONPATH`` and ``BOL_NO_GUI``
  environment, under the same ``~/Games/Playrax/games/minecraft_bedrock``;
* the same probe, in its own session, with its JSON read on stdout and
  BedrockOnLinux's own output read on stderr as it is written;
* the same two-part state: the four small JSON files read directly, with the
  probe's answer merged over them.

What is deliberately different:

* **sign-in is the device code**, not Microsoft's page in a Qt window. Same
  token, same file, same function in BedrockOnLinux — the extension's own
  docstring says so — and no browser engine to go wrong.
* ``play`` gives the terminal to the game, so its output is yours.
* nothing is cached between runs beyond what BedrockOnLinux writes, because a
  launcher that remembers things is a launcher that can lie to you.

Run it with no arguments for a menu of everything it can do; every entry is
also a subcommand, for a script or for repeating the one thing you are on:

    ./minecraft_bedrock.py                    # the menu
    ./minecraft_bedrock.py status
    ./minecraft_bedrock.py setup              # fetch the engine
    ./minecraft_bedrock.py login              # the in-game Microsoft account
    ./minecraft_bedrock.py store-login        # the Store download's own sign-in
    ./minecraft_bedrock.py versions release
    ./minecraft_bedrock.py install-build 1.21.44 --edition release
    ./minecraft_bedrock.py play

Point ``PLAYRAX_HOME`` somewhere else to work in a throwaway folder.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import requests                                      # noqa: E402

from shim import (Arg, Cancelled, Choice, Heading, Progress, Step, StepError,  # noqa: E402
                  answer, download, format_size, get_json, menu, on_interrupt, paths, play,
                  read_json, run as run_cmd, run_steps, say, write_json, UA)

REPO = "Wyze3306/BedrockOnLinux"
PROJECT_PAGE = f"https://github.com/{REPO}"
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases/latest"

BASE = paths.INSTALLED_GAMES_DIR / "minecraft_bedrock"
RUNTIME_DIR = BASE / "runtime"          # the zipapp and its checksum record
BOL_HOME = BASE / "home"                # everything BedrockOnLinux writes
STATE_FILE = BASE / "runtime.json"
PROBE = Path(__file__).resolve().parent / "bedrock_probe.py"

UPDATE_EVERY = 6 * 3600
PROBE_TIMEOUT = 120
LOGIN_TIMEOUT = 16 * 60
STOP_GRACE = 12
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
    return installed() and time.time() - float(state().get("checked") or 0) > UPDATE_EVERY


# ── getting it ───────────────────────────────────────────────────────────────
def latest_release() -> dict:
    return get_json(RELEASES_API, timeout=30)


def _asset(release: dict, ends_with: str) -> dict | None:
    for item in release.get("assets", []):
        if str(item.get("name", "")).endswith(ends_with):
            return item
    return None


def _published_sha256(release: dict, name: str) -> str:
    """The digest the release publishes for ``name``, or ``""`` if it does not."""
    sums = _asset(release, "SHA256SUMS")
    if sums is None:
        return ""
    try:
        response = requests.get(sums["browser_download_url"], headers=UA, timeout=30)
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
    download(item["browser_download_url"], target, progress,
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

    In Playrax this is Playrax's own interpreter, because the zipapp wants
    ``cryptography`` for the Xbox Live token signing and installs it itself
    when it is missing. Here it is whichever Python is running this script,
    which is the same bargain.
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
        # bedrock_probe.py ask BedrockOnLinux questions directly.
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{app}{os.pathsep}{existing}" if existing else str(app)
    cache = BASE / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    env["XDG_CACHE_HOME"] = str(cache)
    env["BOL_NO_GUI"] = "1"
    env.update(extra or {})
    return env


def require_runtime() -> Path:
    app = zipapp()
    if app is None:
        raise StepError("BedrockOnLinux is not installed yet. Run: setup")
    return app


def command(args: list[str]) -> tuple[list[str], dict, str]:
    """``(command, environment, working directory)`` for one BedrockOnLinux run."""
    app = require_runtime()
    return [interpreter(), str(app), *args], environment(), str(BASE)


def run(args: list[str], progress: Progress, *, text: str = "") -> int:
    """Run a BedrockOnLinux command with its output on the log."""
    cmd, env, cwd = command(args)
    return run_cmd(cmd, progress, cwd=Path(cwd), env=env,
                   text=text or f"BedrockOnLinux {args[0] if args else ''}")


# ── asking it things ─────────────────────────────────────────────────────────
class ProbeError(StepError):
    """BedrockOnLinux could not answer."""


def _own_group(process: subprocess.Popen) -> int | None:
    """The process group to signal, or ``None`` to signal the process alone.

    Signalling a group is how the Store downloader's own children are reached –
    and a way to kill this process by accident, because a process started
    without a session of its own is in *our* group. So it is used only once it
    is known not to be ours.
    """
    try:
        group = os.getpgid(process.pid)
    except OSError:
        return None
    return group if group != os.getpgid(0) else None


class Asking:
    """One question in flight, so the caller can watch it and call it off."""

    def __init__(self, process: subprocess.Popen):
        self.process = process
        self.cancelled = False

    def stop(self) -> None:
        """Ask it to stop, and return at once.

        The probe has to be given time to take Microsoft's sign-in window down
        with it – that window is a process group of its own, so killing the
        probe outright would orphan it and the next attempt would be refused
        because "a sign-in is already open".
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
    """Ask :mod:`bedrock_probe` a question in a throwaway interpreter.

    ``on_event(kind, payload)`` is called for everything the probe says before
    its answer, which is how a device code reaches the screen while the
    sign-in is still going on.

    ``secret`` is written to the probe's standard input and nowhere else. A
    token handed over as an argument would be readable out of ``/proc`` by
    every process on the machine for as long as the probe ran.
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
    result: dict = {}
    failure = ""
    tail: list[str] = []

    def drain_noise() -> None:
        """Read what BedrockOnLinux prints *while* it prints it."""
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
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        asking.stop()
        raise ProbeError(f"BedrockOnLinux did not answer within {int(timeout)} seconds.") from None
    finally:
        noise_reader.join(timeout=2)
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
    """:func:`probe`, but ``default`` instead of raising."""
    try:
        return probe(command_name, *args)
    except Exception as exc:                         # noqa: BLE001 – a question, not a job
        say(f"! the probe could not answer {command_name!r}: {exc}")
        return default


# ── the things Playrax asks ──────────────────────────────────────────────────
#: What a state answer always has, whatever happened while getting it.
UNKNOWN: dict = {"bol_version": "", "data": "", "signed_in": False, "gamertag": "",
                 "game_dir": "", "playable": False, "edition": "", "proton_source": "",
                 "mc_version": "", "store_signed_in": False, "pending": [],
                 "gpu_blocked": False, "gpu_problem": "", "gpu_can_acknowledge": False,
                 "gpu_message": ""}

#: Where each of BedrockOnLinux's own small files sits under ``BOL_HOME``.
#: Kept as parts and joined when they are read, not resolved once at import:
#: a path frozen at import time is a path that stops following ``BOL_HOME``.
MSA_TOKEN_FILE = ("msa", "token.json")
BOL_SETTINGS = ("settings.json",)
PREAUTH_DEVICE = ("winegdk-preauth", "device.json")
XODUS_KEYRING = ("xodus-home", ".xodus-keyring.ron")
#: The marker BedrockOnLinux leaves while a GPU session is in flight, and
#: refuses to launch over if that session never came back. It is the reason a
#: perfectly healthy install stops starting, and it is the first thing to look
#: at when it does.
GPU_MARKER = (".gpu-launch-in-progress.json",)
BOOT_ID_FILE = Path("/proc/sys/kernel/random/boot_id")

#: What the keyring holds once a *person* has signed in, as opposed to the
#: device credentials every xodus-cli command provisions for itself.
STORE_USER_TOKENS = b"user-tokens"

NO_BUILD = "No Minecraft build is installed yet. Run: install-build <version>"
NO_ACCOUNT = "No Microsoft account is linked yet. Run: login"
GPU_BLOCKED = ("BedrockOnLinux will not start Minecraft: the last graphics session did not "
               "come back cleanly. Check the graphics driver, then clear the block — "
               "`gpu-safety` says how.")
GPU_BLOCKED_THIS_BOOT = ("BedrockOnLinux will not start Minecraft: a graphics session was "
                         "interrupted during this boot. Reboot before trying again.")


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
    """Whether a launch is blocked, from the marker file alone.

    The same four cases BedrockOnLinux's own ``_acknowledgement_marker_scope``
    distinguishes: no marker, a previous boot's, this boot's, and one whose
    launch is still alive — which is Minecraft running, not a problem.
    """
    marker = read_json(bol_path(*GPU_MARKER), None)
    if not isinstance(marker, dict):
        return {"gpu_blocked": False, "gpu_problem": "", "gpu_can_acknowledge": False,
                "gpu_message": ""}
    boot, written = _boot_id(), str(marker.get("boot_id") or "")
    if not boot or not written:
        return {"gpu_blocked": True, "gpu_problem": GPU_BLOCKED, "gpu_can_acknowledge": False,
                "gpu_message": "The marker cannot prove which boot it belongs to."}
    if written != boot:
        return {"gpu_blocked": True, "gpu_problem": GPU_BLOCKED, "gpu_can_acknowledge": True,
                "gpu_message": "A graphics session from a previous boot never returned."}
    if _pid_alive(marker.get("launcher_pid")):
        return {"gpu_blocked": False, "gpu_problem": "", "gpu_can_acknowledge": False,
                "gpu_message": f"Minecraft is running (pid {marker.get('launcher_pid')})."}
    return {"gpu_blocked": True, "gpu_problem": GPU_BLOCKED_THIS_BOOT,
            "gpu_can_acknowledge": False,
            "gpu_message": "The interrupted session happened during this boot."}


def local_status() -> dict:
    """Everything the launcher needs, from files alone – no process, no network."""
    if not installed():
        return dict(UNKNOWN)
    settings = _json(*BOL_SETTINGS)
    game_dir = str(settings.get("game_dir") or "")
    playable = bool(game_dir) and (Path(game_dir) / "Minecraft.Windows.exe").exists()
    account = signed_in_locally()
    gpu = gpu_block_locally()
    pending = []
    if gpu["gpu_blocked"]:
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


def status(*, ask: bool = False) -> dict:
    """The state of things. ``ask`` goes to the probe and merges its answer over.

    Playrax asks the probe on a background thread and merges the same way.
    Here it is a flag, because asking costs a quarter of a second and most
    subcommands do not need it — but ``status --probe`` is how you find out
    whether these four files and BedrockOnLinux actually agree.
    """
    if not installed():
        return dict(UNKNOWN)
    local = local_status()
    if not ask:
        return local
    confirmed = quiet_probe("state", default=None)
    return {**local, **confirmed} if isinstance(confirmed, dict) and confirmed else local


def engine_label() -> str:
    """The Windows engine BedrockOnLinux runs the game with.

    It brings its own – a GDK-Proton build, or a Proton it was pointed at –
    so the name has to come from BedrockOnLinux's settings.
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


def play_command() -> tuple[list[str], dict, str]:
    """What the Play button runs: the game, and nothing else."""
    return command(["play"])


# ── signing in ───────────────────────────────────────────────────────────────
def save_token(token: str) -> dict:
    """Hand a refresh token obtained elsewhere to BedrockOnLinux.

    The extension gets this token out of the address Microsoft's sign-in page
    lands on, in a Qt window. There is no window here, so this is for a token
    you already have — ``sign-in-page`` prints the address to visit.
    """
    if not token:
        raise ProbeError("The sign-in did not return a token.")
    return probe("save-token", secret=token)


def device_login(progress: Progress) -> dict:
    """The device-code sign-in: a code typed on another device.

    BedrockOnLinux's own command line uses this, and the token it writes is
    the same token in the same file as the extension's web sign-in produces,
    so the rest of BedrockOnLinux cannot tell which way it was obtained.
    """
    holder: dict = {}

    def started(asking: Asking) -> None:
        holder["asking"] = asking

        def watch() -> None:
            while not holder.get("over"):
                if progress.cancel.is_set():
                    asking.stop()
                    return
                time.sleep(0.2)

        threading.Thread(target=watch, name="bedrock-cancel", daemon=True).start()

    def event(kind: str, payload: dict) -> None:
        if kind == "code":
            say("")
            say("  ┌─ Sign in to Microsoft")
            say(f"  │  open  {payload.get('url')}")
            say(f"  │  code  {payload.get('code')}")
            say("  └─ waiting for Microsoft (Ctrl-C to give up)")
            say("")
        elif kind == "line":
            text = str(payload.get("text") or "").strip()
            if text:
                progress.line(text)

    try:
        return probe("login", timeout=LOGIN_TIMEOUT, on_event=event, started=started)
    finally:
        holder["over"] = True


def store_login(progress: Progress) -> dict:
    """The second sign-in: the one the Store download itself needs.

    A device-bound token an OAuth token cannot stand in for, so xodus-cli
    opens a window of its own. That window is not ours and we cannot see
    inside it — all that arrives here is what it prints.
    """
    holder: dict = {}

    def started(asking: Asking) -> None:
        holder["asking"] = asking

        def watch() -> None:
            while not holder.get("over"):
                if progress.cancel.is_set():
                    asking.stop()
                    return
                time.sleep(0.2)

        threading.Thread(target=watch, name="bedrock-cancel", daemon=True).start()

    def event(kind: str, payload: dict) -> None:
        if kind == "line":
            text = str(payload.get("text") or "").strip()
            if text:
                progress.line(text)

    try:
        return probe("store-login", timeout=LOGIN_TIMEOUT, on_event=event, started=started)
    finally:
        holder["over"] = True


# ── installing a build ───────────────────────────────────────────────────────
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


def install_build(progress: Progress, edition: str = "", build: str = "", *,
                  force: bool = False) -> dict:
    """Download a build and prepare it, with the download's own bytes on the bar.

    BedrockOnLinux's command line takes no progress callback, so the Store
    downloader draws its bars on a terminal that was not there; the probe
    calls ``do_setup`` with one instead, and what it reports arrives here as
    it happens.
    """
    watching = threading.Event()

    def started(asking: Asking) -> None:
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
        return probe("setup", *args, timeout=INSTALL_TIMEOUT, on_event=event, started=started)
    finally:
        watching.set()


def _installing(build: str) -> str:
    return f"Downloading Minecraft {build}" if build else "Downloading Minecraft"


def uninstall_everything() -> None:
    shutil.rmtree(BASE, ignore_errors=True)


# ── the terminal ─────────────────────────────────────────────────────────────
def show_status(state_now: dict) -> None:
    def mark(ok: bool) -> str:
        return "yes" if ok else "no"

    say("")
    say(f"  BedrockOnLinux   {state_now['bol_version'] or '(not installed)'}"
        + ("  (an update is due)" if update_due() else ""))
    say(f"  engine           {engine_label() or '(not built yet)'}")
    say(f"  data             {state_now['data'] or BOL_HOME}")
    say(f"  signed in        {mark(state_now['signed_in'])}"
        + (f"  as {state_now['gamertag']}" if state_now["gamertag"] else ""))
    say(f"  store signed in  {mark(state_now['store_signed_in'])}")
    say(f"  Minecraft        {state_now['mc_version'] or '(no build)'}"
        + (f"  [{state_now['edition']}]" if state_now["edition"] else ""))
    say(f"  game folder      {state_now['game_dir'] or '(none)'}")
    say(f"  playable         {mark(state_now['playable'])}")
    if state_now.get("gpu_blocked"):
        say(f"  graphics         BLOCKED"
            f"{'  (clearable)' if state_now.get('gpu_can_acknowledge') else '  (reboot first)'}")
    for item in state_now["pending"]:
        say(f"  ! {item}")
    say("")


# ── the menu ─────────────────────────────────────────────────────────────────
def menu_rows() -> list:
    """The menu, rebuilt every time it is shown so it reflects what is there."""
    here = installed()
    state_now = status()
    return [
        Heading("Where it stands"),
        Choice("Status", ["status"], note="from BedrockOnLinux's own files"),
        Choice("Status, and ask BedrockOnLinux", ["status", "--probe"],
               note="the authority, if the two disagree"),
        Choice("BedrockOnLinux's own system check", ["diagnose"]),
        Choice("Why a launch is refused", ["gpu-safety"],
               note="blocked" if state_now.get("gpu_blocked") else ""),
        Heading("The engine"),
        Choice("Get BedrockOnLinux" if not here else "Check for a newer BedrockOnLinux",
               ["setup"], note=version() or "~1 MB zipapp"),
        Choice("Fetch BedrockOnLinux again", ["update"], note="whether or not it is current"),
        Choice("Repair the Windows environment", ["repair"], note="rebuilds the Wine prefix"),
        Heading("The Microsoft account"),
        Choice("Sign out" if state_now["signed_in"] else "Sign in  (a code on another device)",
               ["logout" if state_now["signed_in"] else "login"],
               note=state_now["gamertag"] or ""),
        Choice("Sign in to the Microsoft Store", ["store-login"],
               note="already signed in" if state_now["store_signed_in"]
                    else "needed to download the game"),
        Choice("Print Microsoft's sign-in address", ["sign-in-page"]),
        Heading("Minecraft itself"),
        Choice("Which editions there are", ["editions"]),
        Choice("Which builds an edition has", ["versions"],
               Arg("which edition", default="release")),
        Choice("Which builds are downloaded here", ["builds"]),
        Choice("Install a build", ["install-build"],
               Arg("which version", hint="blank for the newest"),
               Arg("which edition", flag="--edition", default="release"),
               Arg("fetch it again even if it is here", flag="--force", yes_no=True),
               note="several GB from the Store"),
        Choice("Delete a downloaded build", ["remove-build"],
               Arg("its path, as `builds` prints it", required=True)),
        Heading("Playing"),
        Choice("Play", ["play"], note="" if not state_now["pending"] else "not ready yet"),
        Choice("Print the launch command and stop", ["launch-command"]),
        Heading("How it runs"),
        Choice("BedrockOnLinux's settings", ["settings"]),
        Choice("Change a setting", ["set"],
               Arg("name=value", required=True,
                   hint="renderer=opengl, limit_frame_rate=false, …")),
        Heading("Odds and ends"),
        Choice("Run a raw BedrockOnLinux command", ["bol", "--"],
               Arg("its arguments", required=True, hint="e.g. --help")),
        Choice("Where everything is", ["path"]),
        Choice("Uninstall", ["uninstall"], note="asks first"),
    ]


def menu_status() -> str:
    """The two lines above the menu: enough to know what picking something will do."""
    state_now = status()
    engine = f"BedrockOnLinux {version()}" if installed() else "BedrockOnLinux is not installed"
    account = state_now["gamertag"] or ("signed in" if state_now["signed_in"] else "no account")
    build = state_now["mc_version"] or "no build"
    return f"{engine} · {account} · {build}\n{paths.BASE}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="minecraft_bedrock.py", description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Set PLAYRAX_HOME to work somewhere other than ~/Games/Playrax.")
    parser.add_argument("-q", "--quiet", action="store_true",
                        help="only the answer, no progress or log output")
    # Not required: with nothing to do, the menu is what it does.
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("status", help="what is installed, signed in and playable")
    p.add_argument("--probe", action="store_true",
                   help="also ask BedrockOnLinux, and merge its answer over the files")
    p.add_argument("--json", action="store_true", help="print the state as JSON")

    sub.add_parser("setup", help="fetch BedrockOnLinux's engine, or update it")
    sub.add_parser("update", help="force a re-fetch of BedrockOnLinux")
    sub.add_parser("repair", help="rebuild the Wine prefix")
    sub.add_parser("login", help="link a Microsoft account with a device code")
    sub.add_parser("logout", help="forget the linked Microsoft account")
    sub.add_parser("store-login", help="sign in to the Microsoft Store (opens its own window)")
    sub.add_parser("sign-in-page", help="print Microsoft's sign-in address and redirect")

    p = sub.add_parser("save-token", help="hand over a refresh token read from stdin")

    p = sub.add_parser("editions", help="which Minecraft editions BedrockOnLinux offers")
    p.add_argument("--beta", action="store_true", help="include previews")

    p = sub.add_parser("versions", help="which builds an edition has")
    p.add_argument("edition", help="release, preview, …")
    p.add_argument("--refresh", action="store_true", help="ignore the cached catalogue")

    sub.add_parser("builds", help="which builds are downloaded here")

    p = sub.add_parser("install-build", help="download one build and prepare it")
    p.add_argument("version", nargs="?", default="", help="blank for the newest")
    p.add_argument("--edition", default="", help="release, preview, …")
    p.add_argument("--force", action="store_true", help="fetch it again even if it is here")

    p = sub.add_parser("remove-build", help="delete one downloaded build")
    p.add_argument("path", help="its path, as `builds` prints it")

    sub.add_parser("diagnose", help="BedrockOnLinux's own system check")
    p = sub.add_parser("gpu-safety",
                       help="why a launch is refused, and whether that can be cleared")
    p.add_argument("--json", action="store_true", help="print the answer as JSON")
    p = sub.add_parser("settings", help="BedrockOnLinux's own settings")
    p.add_argument("--json", action="store_true", help="print them as JSON")
    p = sub.add_parser("set", help="change BedrockOnLinux settings")
    p.add_argument("pairs", nargs="+", metavar="NAME=VALUE",
                   help="e.g. renderer=opengl limit_frame_rate=false")
    sub.add_parser("play", help="start Minecraft, with its output here")
    p = sub.add_parser("launch-command", help="print what `play` would run, and stop")
    p = sub.add_parser("bol", help="run a raw BedrockOnLinux command")
    p.add_argument("args", nargs=argparse.REMAINDER)
    sub.add_parser("path", help="print the folders this uses")
    sub.add_parser("uninstall", help="delete the engine, the prefix and every build")
    sub.add_parser("menu", help="the menu, which is also what running with no arguments does")

    args = parser.parse_args(argv)
    progress = Progress(quiet=args.quiet)
    on_interrupt(progress)
    name = args.command or "menu"

    if name == "menu":
        # The menu runs the same subcommands through this same function, so
        # there is exactly one implementation of each and no way for the two
        # ways in to drift apart.
        return menu("Minecraft: Bedrock", menu_rows, main, status_for=menu_status)

    try:
        # ── looking ──
        if name == "path":
            answer({"base": str(BASE), "runtime": str(RUNTIME_DIR), "bol_home": str(BOL_HOME),
                    "cache": str(BASE / "cache"), "state": str(STATE_FILE),
                    "probe": str(PROBE), "zipapp": str(zipapp() or "")})
            return 0

        if name == "status":
            state_now = status(ask=args.probe)
            if args.json:
                answer({**state_now, "engine": engine_label(),
                        "update_due": update_due(), "installed": installed()})
            else:
                show_status(state_now)
            return 0

        if name == "launch-command":
            cmd, env, cwd = play_command()
            answer({"command": cmd, "cwd": cwd,
                    "env": {k: v for k, v in env.items()
                            if k.startswith(("BOL_", "PYTHONPATH", "XDG_CACHE"))}})
            return 0

        # ── the engine ──
        if name in ("setup", "update"):
            return run_steps("Getting BedrockOnLinux",
                             [Step("Getting BedrockOnLinux",
                                   lambda p: fetch(p, force=name == "update"))], progress)

        if name == "repair":
            return run_steps("Repairing the Windows environment", [
                Step("Getting BedrockOnLinux", lambda p: fetch(p, force=True)),
                Step("Rebuilding the Wine prefix",
                     lambda p: run(["repair"], p, text="Rebuilding the Wine prefix")),
            ], progress)

        if name == "bol":
            # Split what is given, so one typed string of arguments — which is
            # what the menu collects — becomes the words BedrockOnLinux wants.
            import shlex
            extra = [word for a in (args.args or []) if a != "--" for word in shlex.split(a)]
            if not extra:
                say("! nothing to run, e.g.: bol -- --help")
                return 2
            return run_steps(f"BedrockOnLinux {extra[0]}",
                             [Step(" ".join(extra), lambda p: run(extra, p))], progress)

        # ── accounts ──
        if name == "login":
            return run_steps("Signing in to Microsoft",
                             [Step("Waiting for Microsoft",
                                   lambda p: answer(device_login(p)))], progress)

        if name == "logout":
            answer(probe("logout"))
            return 0

        if name == "store-login":
            return run_steps("Signing in to the Microsoft Store",
                             [Step("Waiting for the Store",
                                   lambda p: answer(store_login(p)))], progress)

        if name == "sign-in-page":
            answer(probe("sign-in-page"))
            return 0

        if name == "save-token":
            token = sys.stdin.read().strip()
            answer(save_token(token))
            return 0

        # ── the catalogue, and builds ──
        if name == "editions":
            answer(probe("editions", *(["--beta"] if args.beta else [])))
            return 0

        if name == "versions":
            answer(probe("versions", args.edition,
                         *(["--refresh"] if args.refresh else []), timeout=180))
            return 0

        if name == "builds":
            found = probe("builds").get("builds", [])
            if args.quiet:
                answer({"builds": found})
                return 0
            if not found:
                say("  no builds are downloaded here")
            for build in found:
                flags = " ".join(k for k in ("in_use", "playable", "managed") if build.get(k))
                say(f"  {build.get('version', '?'):<14} {format_size(build.get('size') or 0):>10}"
                    f"  {flags:<24} {build.get('path', '')}")
            return 0

        if name == "install-build":
            label = f"Installing Minecraft {args.version or '(newest)'}"
            return run_steps(label, [
                Step("Getting BedrockOnLinux", lambda p: fetch(p)),
                Step(_installing(args.version),
                     lambda p: answer(install_build(p, args.edition, args.version,
                                                    force=args.force))),
            ], progress)

        if name == "remove-build":
            answer(probe("remove-build", args.path))
            return 0

        if name == "gpu-safety":
            # Both answers: the marker read here, and BedrockOnLinux's own
            # verdict, which also looks through the kernel journal.
            local = gpu_block_locally()
            asked = quiet_probe("gpu-safety", default=None)
            if args.json:
                answer({"local": local, "bedrockonlinux": asked})
                return 0
            say("")
            say(f"  from the marker  blocked={local['gpu_blocked']}  "
                f"clearable={local['gpu_can_acknowledge']}")
            if local["gpu_message"]:
                say(f"                   {local['gpu_message']}")
            if isinstance(asked, dict) and asked:
                say(f"  BedrockOnLinux   blocked={asked.get('blocked')}  "
                    f"clearable={asked.get('can_acknowledge')}")
                for field in ("problem", "message"):
                    if asked.get(field):
                        say(f"                   {asked[field]}")
            say("")
            if (isinstance(asked, dict) and asked.get("can_acknowledge")) \
                    or local["gpu_can_acknowledge"]:
                # Named, not run. The block is what stands between a known
                # driver fault and a machine that locks up a second time, so
                # clearing it is a thing somebody decides, having looked.
                say("  It can be cleared once the graphics driver is known good:")
                say(f"    {interpreter()} {zipapp() or ''} doctor --acknowledge-gpu-crash")
                say("")
            return 0

        if name == "settings":
            found = quiet_probe("settings", default=None) or {}
            values = found.get("settings") or {}
            defaults = found.get("defaults") or {}
            if args.json:
                answer(found)
                return 0
            if not values:
                say("  BedrockOnLinux did not answer about its settings")
                return 1
            say("")
            for key in sorted(values):
                mark = "" if values[key] == defaults.get(key) else "   <- changed"
                say(f"  {key:<20} {json.dumps(values[key])}{mark}")
            say("")
            return 0

        if name == "set":
            answer(probe("set-settings", *args.pairs))
            return 0

        if name == "diagnose":
            found = probe("diagnose", timeout=300).get("findings", [])
            if args.quiet:
                answer({"findings": found})
                return 0
            if not found:
                say("  nothing to report")
            for item in found:
                say(f"  {item}")
            return 0

        # ── playing ──
        if name == "play":
            state_now = status()
            if state_now["pending"]:
                for item in state_now["pending"]:
                    say(f"! {item}")
                say("\n! not starting — see `status` for the whole picture")
                return 1
            cmd, env, cwd = play_command()
            return play(cmd, env, cwd)

        if name == "uninstall":
            say(f"This deletes {BASE} — the engine, the prefix, every build and your worlds.")
            if input("Type the word 'delete' to go ahead: ").strip() != "delete":
                say("! left alone")
                return 1
            uninstall_everything()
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
