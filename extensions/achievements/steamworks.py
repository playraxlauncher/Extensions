"""Unlocking and re-locking a Steam game's achievements, through Steam itself.

Reading achievements needs nothing — Steam writes them to disk and
``steamlocal.py`` reads them. Changing one is different: Steam holds those
files open and rewrites them when it exits, so anything written underneath it
is thrown away. The only thing that sticks is telling Steam, through the same
library a game uses.

That library is ``libsteam_api.so``, which Steam ships in its own runtime. It
is loaded here with ctypes and driven through the flat C API:

    SteamAPI_InitFlat                       connect, as the app in SteamAppId
    SteamAPI_SteamUserStats_v013            the stats interface
    SteamAPI_ISteamUserStats_SetAchievement
    SteamAPI_ISteamUserStats_ClearAchievement
    SteamAPI_ISteamUserStats_StoreStats     and only this makes it real

**In a subprocess, always.** ``SteamAPI_Init`` binds the whole process to one
app id for as long as it lives — Steam will show you as playing that game, and
a second app id cannot be initialised afterwards. Playrax must not become "in
game: Terraria" because somebody opened an achievement list, so the connection
lives and dies inside a child process that does one job and exits. This is the
same reason `SamRewritten <https://github.com/PaulCombal/SamRewritten>`_ runs
an app server per game rather than doing it in its own process.

Steam has to be running and logged in. There is no way around that and no
point pretending otherwise: without it there is nobody to tell.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

#: Where Steam keeps the copy of the library it ships. Games bundle their own
#: too, but those are whatever version the game was built against; Steam's own
#: is the one that matches the client that is running.
RUNTIME_PATHS = (
    "steamrt64/libsteam_api.so",
    "ubuntu12_64/steamclient.so",
)

#: How long one unlock is given before it is assumed to have hung. Steam
#: answers in milliseconds when it is there and never when it is not.
TIMEOUT = 25.0


class SteamworksError(Exception):
    """Steam could not be told. The message is for the user."""


def library(steam_root: Path | None) -> Path | None:
    """Steam's own ``libsteam_api.so``, if it is installed."""
    if steam_root is None:
        return None
    for relative in RUNTIME_PATHS:
        candidate = Path(steam_root) / relative
        if candidate.is_file() and candidate.name == "libsteam_api.so":
            return candidate
    return None


def available(steam_root: Path | None) -> bool:
    return library(steam_root) is not None


@dataclass
class Result:
    """What the child process managed to do."""

    ok: bool
    changed: tuple[str, ...] = ()
    error: str = ""


def apply(steam_root: Path, appid: str, unlock: list[str], relock: list[str]) -> Result:
    """Set and clear achievements for one game, in a process of its own.

    Returns rather than raises for anything the user can act on — Steam not
    running is the common case and is not exceptional.
    """
    lib = library(steam_root)
    if lib is None:
        return Result(False, error="Steam's own libsteam_api.so was not found.")
    if not unlock and not relock:
        return Result(True)

    request = json.dumps({"library": str(lib), "appid": str(appid),
                          "unlock": list(unlock), "relock": list(relock)})
    environment = dict(os.environ)
    # What the library reads to know which game it is speaking for.
    environment["SteamAppId"] = str(appid)
    environment["SteamGameId"] = str(appid)
    # Never let the child try to relaunch anything through Steam.
    environment.pop("SteamOverlayGameId", None)

    try:
        done = subprocess.run(
            [sys.executable, "-c", _CHILD, request],
            capture_output=True, text=True, timeout=TIMEOUT, env=environment,
            cwd=str(Path(lib).parent))
    except subprocess.TimeoutExpired:
        return Result(False, error="Steam did not answer. Is it running and signed in?")
    except OSError as exc:
        return Result(False, error=f"The helper could not be started: {exc}")

    line = (done.stdout or "").strip().splitlines()
    if not line:
        detail = (done.stderr or "").strip().splitlines()
        return Result(False, error=detail[-1] if detail else "The helper said nothing.")
    try:
        answer = json.loads(line[-1])
    except ValueError:
        return Result(False, error="The helper said something unreadable.")
    if not answer.get("ok"):
        return Result(False, error=str(answer.get("error") or "Steam refused."))
    return Result(True, tuple(answer.get("changed") or ()))


#: The child. Kept as source rather than a file beside this one so there is no
#: question of which copy runs after an update, and so it is obvious that the
#: only thing with a Steam connection is a process that exits immediately.
_CHILD = r'''
import ctypes, json, sys, time

def main(payload):
    spec = json.loads(payload)
    try:
        lib = ctypes.CDLL(spec["library"])
    except OSError as exc:
        return {"ok": False, "error": f"libsteam_api.so would not load: {exc}"}

    # The newer SDK has InitFlat, which reports why it failed; older ones only
    # have Init, which returns a bool and leaves you guessing.
    message = ctypes.create_string_buffer(1024)
    if hasattr(lib, "SteamAPI_InitFlat"):
        lib.SteamAPI_InitFlat.restype = ctypes.c_int
        lib.SteamAPI_InitFlat.argtypes = [ctypes.c_char_p]
        code = lib.SteamAPI_InitFlat(message)
        started = code == 0
    else:
        lib.SteamAPI_Init.restype = ctypes.c_bool
        started = bool(lib.SteamAPI_Init())
    if not started:
        detail = message.value.decode("utf-8", "replace").strip()
        return {"ok": False,
                "error": detail or "Steam is not running, or is not signed in."}

    try:
        getter = getattr(lib, "SteamAPI_SteamUserStats_v013", None)
        if getter is None:
            return {"ok": False, "error": "This Steam has a stats interface we do not know."}
        getter.restype = ctypes.c_void_p
        stats = getter()
        if not stats:
            return {"ok": False, "error": "Steam would not hand over the stats interface."}

        lib.SteamAPI_ISteamUserStats_SetAchievement.restype = ctypes.c_bool
        lib.SteamAPI_ISteamUserStats_SetAchievement.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.SteamAPI_ISteamUserStats_ClearAchievement.restype = ctypes.c_bool
        lib.SteamAPI_ISteamUserStats_ClearAchievement.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.SteamAPI_ISteamUserStats_StoreStats.restype = ctypes.c_bool
        lib.SteamAPI_ISteamUserStats_StoreStats.argtypes = [ctypes.c_void_p]

        # Stats have to be in hand before they can be changed. Steam answers
        # this one through its callback pump, so it is given a moment.
        request = getattr(lib, "SteamAPI_ISteamUserStats_RequestCurrentStats", None)
        if request is not None:
            request.restype = ctypes.c_bool
            request.argtypes = [ctypes.c_void_p]
            request(stats)
        for _ in range(40):
            lib.SteamAPI_RunCallbacks()
            time.sleep(0.02)

        changed = []
        for name in spec["unlock"]:
            if lib.SteamAPI_ISteamUserStats_SetAchievement(stats, name.encode()):
                changed.append(name)
        for name in spec["relock"]:
            if lib.SteamAPI_ISteamUserStats_ClearAchievement(stats, name.encode()):
                changed.append(name)

        # Nothing above is real until this succeeds.
        if not lib.SteamAPI_ISteamUserStats_StoreStats(stats):
            return {"ok": False, "error": "Steam would not store the change."}
        for _ in range(25):
            lib.SteamAPI_RunCallbacks()
            time.sleep(0.02)
        return {"ok": True, "changed": changed}
    finally:
        if hasattr(lib, "SteamAPI_Shutdown"):
            lib.SteamAPI_Shutdown()

print(json.dumps(main(sys.argv[1])))
'''
