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
"""

from __future__ import annotations

import json
import os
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


def remove_build(path: str) -> dict:
    from pathlib import Path
    from bol.games import remove_build as remove
    remove(Path(path))
    return {"removed": path}


def logout() -> dict:
    from bol.auth import msa_logout
    msa_logout()
    return {"signed_out": True}


def login() -> dict:
    """The Microsoft device-code sign-in, reported as it happens.

    Playrax never sees a password: Microsoft shows the form on its own site
    and this only learns, afterwards, that it went well. The code and the
    address go out as soon as Microsoft issues them so Playrax can put them on
    screen while the wait is still going on.
    """
    import threading
    from bol.auth import NativeAuth

    auth = NativeAuth()
    if auth.signed_in():
        return {"already": True}
    finished = threading.Event()
    result: dict = {}

    def on_auth(url, code):
        say(event="code", url=url, code=code)

    def on_online():
        result["ok"] = True
        finished.set()

    # _flow is what the CLI's own `login` calls; it blocks until Microsoft
    # answers, times out, or fails.
    worker = threading.Thread(target=auth._flow, args=(on_auth, on_online), daemon=True)
    worker.start()
    worker.join(timeout=15 * 60)
    finished.wait(timeout=1)
    if not result.get("ok"):
        from bol.auth import msa_signed_in
        result["ok"] = bool(msa_signed_in())
    if not result["ok"]:
        raise SystemExit("The Microsoft sign-in did not finish.")
    return {"signed_in": True}


def store_login() -> dict:
    """The second sign-in: the one the Store download itself needs.

    Microsoft's own window, opened by xodus-cli, which Playrax cannot see
    inside and does not want to. Whatever it prints on the way is passed on so
    Playrax can show it.
    """
    from bol import xodus
    if xodus.signed_in():
        return {"already": True}
    xodus.login(on_line=lambda line: say(event="line", text=str(line).rstrip()))
    if not xodus.signed_in():
        raise SystemExit("The Microsoft Store sign-in did not finish.")
    return {"signed_in": True}


COMMANDS = {
    "state": lambda a: state(),
    "editions": lambda a: editions("--beta" in a),
    "versions": lambda a: versions(a[0], "--refresh" in a),
    "builds": lambda a: builds(),
    "diagnose": lambda a: diagnose(),
    "remove-build": lambda a: remove_build(a[0]),
    "login": lambda a: login(),
    "logout": lambda a: logout(),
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
