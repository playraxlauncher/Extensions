"""Questions about BedrockOnLinux, answered as JSON.

This runs in its own bare interpreter with the BedrockOnLinux zipapp on the
path — never inside Playrax. Three reasons, and all of them have bitten
somebody:

* ``bol.config`` decides where everything lives *at import time*, from the
  environment. Importing it into a long-running process fixes those paths for
  the life of that process.
* ``bol`` writes to stdout through its own logger and calls ``sys.exit`` on
  fatal errors. In Playrax's process that is Playrax's stdout and Playrax's
  exit.
* it brings its own dependencies. A version of ``cryptography`` that suits
  BedrockOnLinux is not Playrax's business.

So Playrax asks a question, a fresh interpreter answers it in JSON, and
nothing survives the answer. Output is one JSON object per line on stdout;
anything BedrockOnLinux prints itself goes to stderr, where Playrax puts it
in the job log.

    python3 probe.py state
    python3 probe.py versions release
    python3 probe.py login
    python3 probe.py store-login
"""

from __future__ import annotations

import json
import os
import signal
import sys
import traceback


#: The channel Playrax reads, kept on a descriptor of its own.
_answer = None


def _split_channels() -> None:
    """Keep the answer and the noise apart, properly.

    BedrockOnLinux's logger writes to stdout, and so do the processes it
    starts — but stdout here is the channel carrying the JSON. Redirecting
    file descriptor 1 at stderr catches all of that; the catch is that it
    catches *this module's* writes as well, which is how the sign-in code
    ended up on stderr and never reached the screen.

    So: duplicate the real stdout first and answer on the copy, then point
    descriptor 1 at stderr. Anything anyone prints goes to the log; only
    :func:`say` reaches Playrax.
    """
    global _answer
    if _answer is not None:
        return
    _answer = os.fdopen(os.dup(sys.stdout.fileno()), "w", buffering=1)
    sys.stdout.flush()
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())


def say(**payload) -> None:
    """One JSON object, flushed, so Playrax sees it as it happens."""
    line = json.dumps(payload, default=str) + "\n"
    handle = _answer if _answer is not None else sys.stdout
    handle.write(line)
    handle.flush()


def state() -> dict:
    from bol import config
    from bol.auth import msa_gamertag, msa_signed_in
    from bol.games import mc_version_str
    from pathlib import Path

    from bol.util import load_settings

    settings = load_settings() or {}
    game_dir = settings.get("game_dir") or ""
    playable = bool(game_dir) and Path(game_dir, "Minecraft.Windows.exe").exists()
    out = {
        "bol_version": config.VERSION,
        "data": str(config.DATA),
        "signed_in": bool(msa_signed_in()),
        "gamertag": msa_gamertag() or "",
        "game_dir": game_dir,
        "playable": playable,
        "edition": settings.get("mc_edition") or "",
        "proton_source": settings.get("proton_source") or "",
    }
    if playable:
        try:
            out["mc_version"] = mc_version_str(Path(game_dir)) or ""
        except Exception:
            out["mc_version"] = ""
    try:
        from bol.xodus import signed_in as store_signed_in
        out["store_signed_in"] = bool(store_signed_in())
    except Exception:
        out["store_signed_in"] = False
    try:
        from bol.launch import direct_launch_readiness
        out["pending"] = list(direct_launch_readiness() or [])
    except Exception:
        out["pending"] = []
    return out


def editions(beta: bool = True) -> dict:
    from bol.games import list_editions
    return {"editions": [{"id": e["id"], "name": e["name"]} for e in list_editions(beta)]}


def versions(edition: str, refresh: bool = False) -> dict:
    from bol.games import list_versions
    found = list_versions(edition, ignore_cache=refresh) or []
    return {"versions": [{"version": v["version"], "installed": bool(v.get("installed"))}
                         for v in found]}


def builds() -> dict:
    from bol.games import installed_builds
    out = []
    for build in installed_builds() or []:
        out.append({"version": build.get("version", ""), "name": build.get("name", ""),
                    "path": str(build.get("path", "")), "size": int(build.get("size") or 0),
                    "in_use": bool(build.get("in_use")), "playable": bool(build.get("playable")),
                    "managed": bool(build.get("managed")), "edition": build.get("edition", "")})
    return {"builds": out}


def diagnose() -> dict:
    from bol.gamesetup import diagnose as run
    return {"findings": list(run() or [])}


def gpu_safety() -> dict:
    """Whether BedrockOnLinux will refuse to launch, and whether that is clearable.

    ``require_safe_graphics_session`` is fail-closed by design: after a
    Minecraft GPU session that never came back cleanly, BedrockOnLinux will not
    start Wine, Vulkan or Minecraft again until somebody has said the driver is
    in order. It is the one refusal that looks exactly like "the game stopped
    launching", because the reason is printed where Playrax was not looking.

    Read-only. The answer separates the two halves — is a launch blocked, and
    is the block one that may legitimately be cleared — so that Playrax can
    explain the thing rather than guess. ``can_acknowledge`` is false while the
    fault belongs to *this* boot, which is the case where a reboot comes first.
    """
    out: dict = {"blocked": False, "problem": "", "can_acknowledge": False,
                 "reason": "", "message": "", "marker_present": False,
                 "previous_boot_fault": False}
    try:
        from bol.gpu_safety import graphics_safety_problem
        out["problem"] = graphics_safety_problem(os.environ) or ""
        out["blocked"] = bool(out["problem"])
    except Exception as exc:                        # noqa: BLE001 – reported, not raised
        out["message"] = f"the graphics check could not be run: {exc}"
    try:
        from bol.gpu_safety import gpu_safety_acknowledgement_status
        status = gpu_safety_acknowledgement_status()
        out.update({"can_acknowledge": bool(status.can_acknowledge),
                    "reason": str(getattr(status, "reason", "") or ""),
                    "message": str(status.message or ""),
                    "marker_present": bool(status.marker_present),
                    "previous_boot_fault": bool(status.previous_boot_fault)})
    except Exception as exc:                        # noqa: BLE001 – absence is not fatal
        if not out["message"]:
            out["message"] = f"the acknowledgement state could not be read: {exc}"
    return out


#: The settings BedrockOnLinux keeps that are worth offering in Playrax, each
#: with the default BedrockOnLinux itself assumes when the key is absent. Read
#: out of its own code rather than invented, and deliberately not the whole
#: file: the keys describing *its* window — the theme, the changelog on
#: startup, closing on launch, controller navigation of its own interface —
#: describe a launcher Playrax never opens.
SETTING_DEFAULTS = {
    "renderer": "auto",             # "auto" or "opengl"
    "input_backend": "auto",        # "auto", "wayland", "x11"
    "limit_frame_rate": True,
    "ray_tracing": True,
    "confine_cursor": False,
    "gamescope": False,
    "xbl_presence": True,
    "warn_offline_play": True,
    "diagnostics": False,
    "custom_env": "",
}


def read_settings() -> dict:
    """Every offered setting, as it stands, with the defaults filled in."""
    from bol.util import load_settings
    stored = load_settings() or {}
    values = {}
    for name, fallback in SETTING_DEFAULTS.items():
        value = stored.get(name, fallback)
        if isinstance(fallback, bool):
            value = bool(value)
        elif isinstance(fallback, str):
            value = str(value or "")
        values[name] = value
    return {"settings": values, "defaults": dict(SETTING_DEFAULTS)}


def write_settings(args: list) -> dict:
    """Give settings new values, as ``name=value`` pairs.

    Written through BedrockOnLinux's own ``save_settings``, which takes its
    settings lock and replaces the file atomically — so a write from here
    cannot tear a file its own interface is reading.
    """
    from bol.util import load_settings, save_settings

    stored = load_settings() or {}
    changed = {}
    for item in args:
        if "=" not in item:
            raise SystemExit(f"{item!r} is not a name=value pair.")
        name, _, raw = item.partition("=")
        name = name.strip()
        if name not in SETTING_DEFAULTS:
            raise SystemExit(f"There is no setting called {name!r}. There is: "
                             f"{', '.join(sorted(SETTING_DEFAULTS))}.")
        fallback = SETTING_DEFAULTS[name]
        text = raw.strip()
        if isinstance(fallback, bool):
            if text.lower() not in ("1", "0", "true", "false", "yes", "no", "on", "off"):
                raise SystemExit(f"{name} is a yes or a no, not {raw!r}.")
            value: object = text.lower() in ("1", "true", "yes", "on")
        else:
            value = text
        stored[name] = value
        changed[name] = value
    if changed:
        save_settings(stored)
    return {"changed": changed}


def remove_build(path: str) -> dict:
    from pathlib import Path
    from bol.games import remove_build as remove
    remove(Path(path))
    return {"removed": path}


def logout() -> dict:
    from bol.auth import msa_logout
    msa_logout()
    return {"signed_out": True}


def without_a_password() -> None:
    """Have the sign-in register this computer with the Store without asking for root.

    The first sign-in makes this computer a device of the Microsoft Store, and
    xodus-cli reads the maker, model and serial number out of the firmware for
    that, through ``pkexec``: the system's password window comes up, in front
    of a sign-in, from a game launcher. It is not needed. Told no, xodus-cli
    registers the device without those, as it always does in the Flatpak,
    where there is no ``pkexec``. So it is told no here, before anybody is
    asked: for this process and what it starts, and nothing else.
    """
    import atexit
    import shutil
    import tempfile
    folder = tempfile.mkdtemp(prefix="playrax-bedrock-")
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    no = os.path.join(folder, "pkexec")
    with open(no, "w", encoding="ascii") as file:
        file.write("#!/bin/sh\nexit 126\n")          # what the real one says when the window is dismissed
    os.chmod(no, 0o755)
    os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin")
    try:
        from bol import xodus
        xodus._announce_device_registration = lambda _env: None        # it would say that a password is asked for
    except Exception:                               # noqa: BLE001 – only a line in the log
        pass


def _when_told_to_stop(stop) -> None:
    """Take Microsoft's window down before going, whoever ends this process.

    That window is not this process: xodus-cli runs it in a session of its own
    so that its WebKit children can be closed with it, which is exactly what
    stops it from being killed alongside this one. Left behind, it outlives
    Playrax's own idea of it, and the next attempt is refused because "a
    sign-in is already open".
    """
    def called_off(*_):
        try:
            stop()
        finally:
            os._exit(130)
    for name in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        try:
            signal.signal(name, called_off)
        except (OSError, ValueError):
            pass


def login() -> dict:
    """The Microsoft sign-in: one for playing online and for the download, reported as it happens.

    Microsoft's own window, opened by xodus-cli, which Playrax cannot see
    inside and does not want to. ``progress`` says how far what it needs is
    downloaded, ``window`` that the window is on its way and ``page`` that
    there is something in it. BedrockOnLinux gives the download the same
    account when it has none yet.
    """
    import inspect
    import threading
    from bol.auth import NativeAuth

    without_a_password()
    auth = NativeAuth()
    if auth.signed_in():
        return {"already": True}
    over = threading.Event()
    result: dict = {}

    def online():
        result["ok"] = True
        over.set()

    def failed(message=""):
        result["message"] = str(message or "")
        over.set()
    _when_told_to_stop(auth.stop)
    told = {"on_online": online, "on_failed": failed, "on_window": lambda: say(event="window"),
            "on_page": lambda: say(event="page"), "on_progress": lambda text: say(event="progress", text=str(text))}
    known = inspect.signature(auth.start).parameters
    auth.start(**{name: call for name, call in told.items() if name in known})
    over.wait(timeout=15 * 60)
    if not result.get("ok"):
        auth.stop()
        raise SystemExit(result.get("message") or "The Microsoft sign-in did not finish.")
    return {"signed_in": True}


def setup(args: list) -> dict:
    """Download a build and prepare everything it needs, saying how far along.

    Run here rather than through BedrockOnLinux's command line for one reason:
    the command line passes no progress callback, so the Store downloader's own
    byte counts are drawn as bars on a terminal nobody is watching and Playrax
    is left with a bar that cannot move. ``do_setup`` takes a ``progress``, and
    everything it is given goes straight out as an event.

    ``xodus.install`` calls it ``(done, total)`` in bytes, which is exactly what
    a Playrax job wants.
    """
    from bol.games import list_editions
    from bol.gamesetup import do_setup

    wanted = _option(args, "--mc").strip().lower()
    version = _option(args, "--version")
    force = "--force" in args

    # ``do_setup`` takes the edition as the entry the catalogue describes, not
    # its id – its own command line looks it up the same way before calling.
    edition = None
    if wanted:
        editions = list_editions(True)
        edition = next((e for e in editions if e["id"] == wanted), None)
        if edition is None:
            raise SystemExit(f"There is no Minecraft edition called {wanted!r}. "
                             f"Try {' or '.join(e['id'] for e in editions)}.")

    def on_progress(done, total):
        say(event="progress", done=int(done or 0), total=int(total or 0))

    do_setup(mc_edition=edition, mc_version=version or None,
             force=force, progress=on_progress)
    from bol.util import load_settings
    settings = load_settings() or {}
    return {"game_dir": settings.get("game_dir") or "",
            "mc_version": settings.get("mc_version") or version or ""}


def _option(args: list, name: str) -> str:
    """The value after ``name``, or ``""`` – argparse would be overkill here."""
    for index, item in enumerate(args):
        if item == name and index + 1 < len(args):
            return str(args[index + 1])
        if item.startswith(name + "="):
            return item.split("=", 1)[1]
    return ""


def store_login() -> dict:
    """The download's own sign-in, for when it is to be another account or the first one did not reach it."""
    from bol import xodus

    if xodus.signed_in():
        return {"already": True}
    without_a_password()
    _when_told_to_stop(xodus.cancel_login)
    import inspect
    told = {"on_line": lambda line: say(event="line", text=str(line).rstrip()), "on_page": lambda: say(event="page"),
            "on_status": lambda text: say(event="progress", text=str(text)) if text else say(event="window")}
    known = inspect.signature(xodus.login).parameters
    try:
        xodus.login(**{name: call for name, call in told.items() if name in known})
    except xodus.LoginCancelled:
        raise SystemExit("The Microsoft sign-in was cancelled.") from None
    if not xodus.signed_in():
        raise SystemExit("The Microsoft Store sign-in did not finish.")
    return {"signed_in": True}


COMMANDS = {
    "state": lambda a: state(),
    "editions": lambda a: editions("--beta" in a),
    "versions": lambda a: versions(a[0], "--refresh" in a),
    "builds": lambda a: builds(),
    "diagnose": lambda a: diagnose(),
    "gpu-safety": lambda a: gpu_safety(),
    "settings": lambda a: read_settings(),
    "set-settings": lambda a: write_settings(a),
    "remove-build": lambda a: remove_build(a[0]),
    "login": lambda a: login(),
    "logout": lambda a: logout(),
    "setup": lambda a: setup(a),
    "store-login": lambda a: store_login(),
}


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        say(event="error", message=f"usage: probe.py <{'|'.join(COMMANDS)}>")
        return 2
    command, args = sys.argv[1], sys.argv[2:]
    _split_channels()
    try:
        answer = COMMANDS[command](args)
    except KeyboardInterrupt:
        return 130
    except SystemExit as exc:                       # bol.log.die, mostly
        say(event="error", message=str(exc.code if exc.code is not None else exc)
            or "BedrockOnLinux stopped.")
        return 1
    except Exception as exc:                        # noqa: BLE001 – reported, not raised
        say(event="error", message=f"{type(exc).__name__}: {exc}")
        sys.stderr.write(traceback.format_exc())
        return 1
    say(event="result", **answer)
    return 0


if __name__ == "__main__":
    sys.exit(main())
