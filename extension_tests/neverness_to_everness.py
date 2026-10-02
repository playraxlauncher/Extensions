#!/usr/bin/env python3
"""Neverness to Everness, from a terminal — the extension's logic without Playrax.

The game has no Linux build and no public download of its own: what there is
is an official Windows installer per region, which has to be run inside a Wine
prefix and which puts up its own window. So the install is four things in
order — fetch umu, fetch a dwProton build, build a prefix, run somebody else's
installer in it — and any one of them failing looks the same from inside
Playrax: a job that stopped.

This is that sequence with each step on its own, so the one that fails can be
run again by itself and watched. ``prefix``, in particular, is the step worth
having alone: a prefix that will not build is the usual reason this game does
not install, and BUILDING one takes a minute of Wine output that Playrax
summarises into a single line.

    ./neverness_to_everness.py              # the menu
    ./neverness_to_everness.py status
    ./neverness_to_everness.py umu          # just the runtime wrapper
    ./neverness_to_everness.py proton       # just the Proton build
    ./neverness_to_everness.py prefix       # just the Windows environment
    ./neverness_to_everness.py installer    # just the game's own installer
    ./neverness_to_everness.py play

Point ``PLAYRAX_HOME`` somewhere else to work in a throwaway folder.
"""

from __future__ import annotations

import argparse
import os
import shutil
import stat
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import requests                                      # noqa: E402

from shim import (Arg, Cancelled, Choice, Heading, Progress, Step, StepError,  # noqa: E402
                  answer, download, format_size, get_json, menu, on_interrupt, paths, play,
                  read_json, run as run_cmd, run_steps, say, unpack, write_json)

BASE = paths.INSTALLED_GAMES_DIR / "neverness_to_everness"
UMU_DIR = BASE / "umu"
UMU_BIN = UMU_DIR / "umu-run"
PROTON_DIR = BASE / "proton"
GAME_DIR = BASE / "game"
PREFIX = paths.PREFIXES_DIR / "Neverness to Everness"
STATE_FILE = BASE / "playrax-game.json"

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


# ── what we know ─────────────────────────────────────────────────────────────
def state() -> dict:
    return read_json(STATE_FILE, {}) or {}


def save(**values) -> None:
    BASE.mkdir(parents=True, exist_ok=True)
    write_json(STATE_FILE, {**state(), **values})


def edition() -> str:
    return str(state().get("edition") or "Global")


def launcher_exe(name: str | None = None) -> Path:
    return GAME_DIR / EDITIONS[name or edition()]["launcher"]


def is_installed() -> bool:
    return any((GAME_DIR / info["launcher"]).exists() for info in EDITIONS.values())


def prefix_built() -> bool:
    return (PREFIX / "system.reg").exists()


# ── umu ──────────────────────────────────────────────────────────────────────
def umu_binary() -> Path | None:
    if UMU_BIN.exists():
        return UMU_BIN
    found = shutil.which("umu-run")
    return Path(found) if found else None


def install_umu(progress: Progress) -> Path:
    """The zipapp release, unpacked next to the game."""
    if umu_binary() is not None:
        progress.line(f"umu is already in place ({umu_binary()}).")
        return umu_binary()
    progress.text("Looking for umu")
    release = get_json(UMU_RELEASE_URL)
    asset = next((a for a in release.get("assets", [])
                  if "zipapp" in a.get("name", "").lower()
                  and a["name"].endswith((".tar", ".tar.gz"))), None)
    if asset is None:
        names = ", ".join(a.get("name", "?") for a in release.get("assets", [])) or "nothing"
        raise StepError(f"No umu zipapp in the latest umu-launcher release. It published: {names}")
    archive = UMU_DIR / asset["name"]
    download(asset["browser_download_url"], archive, progress, "Downloading umu")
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
    progress.line(f"umu is at {UMU_BIN}.")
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
    releases = get_json(DWPROTON_API)
    if not isinstance(releases, list) or not releases:
        raise StepError("dawn.wine did not offer any dwProton build.")
    release = releases[0]
    asset = next((a for a in release.get("assets", [])
                  if a.get("name", "").endswith((".tar.gz", ".tar.xz", ".tar.zst"))), None)
    if asset is None:
        raise StepError("That dwProton release has no archive to download.")
    archive = PROTON_DIR / asset["name"]
    download(asset["browser_download_url"], archive, progress,
             f"Downloading {release.get('tag_name', 'dwProton')}")
    unpack(archive, PROTON_DIR, progress)
    archive.unlink(missing_ok=True)
    build = installed_proton()
    if build is None:
        # Worth saying what did arrive: a build whose layout is not what this
        # expects is the difference between "no build" and "a build in the
        # wrong shape", and the two are fixed differently.
        here = ", ".join(p.name for p in PROTON_DIR.iterdir()) if PROTON_DIR.is_dir() else "nothing"
        raise StepError("The dwProton archive did not contain a usable build "
                        f"(a folder with a 'files' directory in it). {PROTON_DIR} holds: {here}")
    progress.line(f"{build.name} is in place.")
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


def create_prefix(progress: Progress, *, force: bool = False) -> None:
    proton = require_proton()
    PREFIX.mkdir(parents=True, exist_ok=True)
    if prefix_built() and not force:
        progress.line(f"The prefix is already built ({PREFIX}).")
        return
    wineboot = next((proton / "files" / "bin" / name
                     for name in ("wineboot", "wine64", "wine")
                     if (proton / "files" / "bin" / name).exists()), None)
    if wineboot is None:
        raise StepError(f"{proton.name} has no wine binary in files/bin.")
    run_cmd([str(require_umu()), str(wineboot), "-u"], progress,
            env=environment(proton, building_prefix=True),
            text="Creating the Windows environment")
    if not prefix_built():
        raise StepError("Wine finished but the prefix has no system.reg, so nothing was "
                        "created. The output above is the whole of what it said.")


def require_umu() -> Path:
    umu = umu_binary()
    if umu is None:
        raise StepError("umu is not installed yet. Run: umu")
    return umu


def require_proton() -> Path:
    proton = installed_proton()
    if proton is None:
        raise StepError("No dwProton build is installed yet. Run: proton")
    return proton


def run_installer(progress: Progress, name: str = "", *, keep: bool = False) -> None:
    name = name or edition()
    if name not in EDITIONS:
        raise StepError(f"There is no edition called {name!r}. There is: "
                        f"{', '.join(EDITIONS)}.")
    info = EDITIONS[name]
    proton, umu = require_proton(), require_umu()
    installer = BASE / info["filename"]
    if not installer.exists():
        download(info["url"], installer, progress, f"Downloading the {name} installer")
    else:
        progress.line(f"Using the installer already here ({format_size(installer.stat().st_size)}).")
    GAME_DIR.mkdir(parents=True, exist_ok=True)
    env = environment(proton)
    wine_dest = "Z:" + str(GAME_DIR).replace("/", "\\")
    progress.text("The game's own installer is open – use its window")
    # NSIS, not InnoSetup: its switch is /D=, unquoted and last. Confirmed by
    # the "Nullsoft" marker in the published .exe. /DIR= is InnoSetup's and is
    # ignored, which is what the retry below was papering over.
    run_cmd([str(umu), str(installer), f"/D={wine_dest}"], progress, env=env,
            text="The game's own installer is open")
    if not (GAME_DIR / info["launcher"]).exists():
        progress.line("The installer ignored the folder it was given – running it again "
                      "with its own default.")
        run_cmd([str(umu), str(installer)], progress, env=env,
                text="The game's own installer is open")
        default = PREFIX / "drive_c" / "Program Files" / "Neverness To Everness"
        if default.exists():
            shutil.rmtree(GAME_DIR, ignore_errors=True)
            shutil.move(str(default), str(GAME_DIR))
    if not keep:
        installer.unlink(missing_ok=True)
    if not (GAME_DIR / info["launcher"]).exists():
        here = ", ".join(sorted(p.name for p in GAME_DIR.iterdir())) if GAME_DIR.is_dir() else "nothing"
        raise StepError(f"{info['launcher']} is not in {GAME_DIR} after the installer ran. "
                        f"The folder holds: {here}")
    save(edition=name)
    progress.line(f"The {name} edition is installed.")


def launch_command() -> tuple[list[str], dict, str]:
    umu, proton = require_umu(), require_proton()
    exe = launcher_exe()
    if not exe.exists():
        raise StepError(f"{exe.name} is not in {GAME_DIR}. Run: installer")
    return [str(umu), str(exe)], environment(proton), str(GAME_DIR)


def wine_shell(progress: Progress, command: list[str]) -> int:
    """Run anything inside this game's prefix, for poking at it by hand."""
    proton, umu = require_proton(), require_umu()
    return run_cmd([str(umu), *command], progress, env=environment(proton),
                   text=" ".join(command[:2]))


def uninstall() -> None:
    shutil.rmtree(PREFIX, ignore_errors=True)
    shutil.rmtree(BASE, ignore_errors=True)


# ── the terminal ─────────────────────────────────────────────────────────────
def show_status() -> dict:
    umu, proton = umu_binary(), installed_proton()
    found = {name: (GAME_DIR / info["launcher"]).exists() for name, info in EDITIONS.items()}
    say("")
    say(f"  umu              {umu or '(not installed)'}")
    say(f"  proton           {proton.name if proton else '(not installed)'}")
    say(f"  prefix           {PREFIX}"
        f"{'' if prefix_built() else '   <- not built'}")
    say(f"  edition          {edition()}")
    say(f"  installed        {'yes' if is_installed() else 'no'}")
    for name, there in found.items():
        say(f"    {name:<10} {'the launcher is here' if there else '—'}")
    say(f"  game folder      {GAME_DIR}")
    if GAME_DIR.is_dir():
        entries = sorted(p.name for p in GAME_DIR.iterdir())
        say(f"    holds          {len(entries)} item(s)"
            + (f": {', '.join(entries[:4])}{'…' if len(entries) > 4 else ''}" if entries else ""))
    say("")
    return {"umu": str(umu or ""), "proton": proton.name if proton else "",
            "prefix": str(PREFIX), "prefix_built": prefix_built(),
            "edition": edition(), "installed": is_installed(),
            "editions_present": found}


def menu_rows() -> list:
    there = is_installed()
    return [
        Heading("Where it stands"),
        Choice("Status", ["status"]),
        Choice("Where everything is", ["path"]),
        Heading("The pieces, one at a time"),
        Choice("1. Get umu", ["umu"],
               note="installed" if umu_binary() else "the Steam runtime wrapper"),
        Choice("2. Get dwProton", ["proton"],
               note=installed_proton().name if installed_proton() else "the Windows engine"),
        Choice("3. Build the Windows prefix", ["prefix"],
               note="built" if prefix_built() else "where this usually fails"),
        Choice("4. Run the game's own installer", ["installer"],
               Arg("which edition", default="Global",
                   hint="/".join(EDITIONS)),
               note="installed" if there else "opens its own window"),
        Choice("All four, in order", ["install"],
               Arg("which edition", default="Global", hint="/".join(EDITIONS))),
        Heading("Poking at it"),
        Choice("Run something in the prefix", ["wine"],
               Arg("what to run", required=True, hint="e.g. winecfg, or a path to an .exe")),
        Choice("Rebuild the prefix from scratch", ["prefix", "--force"]),
        Heading("Playing"),
        Choice("Play", ["play"], note="" if there else "not installed yet"),
        Choice("Print the launch command and stop", ["launch-command"]),
        Choice("Uninstall", ["uninstall"], note="asks first"),
    ]


def menu_status() -> str:
    bits = [f"umu {'yes' if umu_binary() else 'no'}",
            f"proton {installed_proton().name if installed_proton() else 'no'}",
            f"prefix {'built' if prefix_built() else 'not built'}",
            f"game {'installed' if is_installed() else 'not installed'}"]
    return " · ".join(bits) + f"\n{BASE}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="neverness_to_everness.py", description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Set PLAYRAX_HOME to work somewhere other than the real Playrax folders.")
    parser.add_argument("-q", "--quiet", action="store_true",
                        help="only the answer, no progress or log output")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("status", help="what is installed and what is not")
    p.add_argument("--json", action="store_true")
    sub.add_parser("umu", help="fetch umu, the Steam-compatible runtime wrapper")
    sub.add_parser("proton", help="fetch a dwProton build")
    p = sub.add_parser("prefix", help="build the Windows environment")
    p.add_argument("--force", action="store_true", help="build it again even if it is there")
    p = sub.add_parser("installer", help="run the game's own installer")
    p.add_argument("edition", nargs="?", default="", help="Global, Bilibili or China")
    p.add_argument("--keep", action="store_true", help="keep the installer afterwards")
    p = sub.add_parser("install", help="all four steps, in order")
    p.add_argument("edition", nargs="?", default="Global")
    p = sub.add_parser("wine", help="run something inside this game's prefix")
    p.add_argument("args", nargs=argparse.REMAINDER)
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
        return menu("Neverness to Everness", menu_rows, main, status_for=menu_status)

    try:
        if name == "path":
            answer({"base": str(BASE), "umu": str(UMU_DIR), "proton": str(PROTON_DIR),
                    "game": str(GAME_DIR), "prefix": str(PREFIX), "state": str(STATE_FILE)})
            return 0

        if name == "status":
            if args.json:
                import io, contextlib
                with contextlib.redirect_stderr(io.StringIO()):
                    answer(show_status())
                return 0
            show_status()
            return 0

        if name == "umu":
            return run_steps("Getting umu", [Step("Getting umu", install_umu)], progress)

        if name == "proton":
            return run_steps("Getting dwProton",
                             [Step("Getting dwProton", install_proton)], progress)

        if name == "prefix":
            return run_steps("Creating the Windows environment",
                             [Step("Creating the Windows environment",
                                   lambda p: create_prefix(p, force=args.force))], progress)

        if name == "installer":
            return run_steps("Running the game's own installer",
                             [Step("The installer's own window",
                                   lambda p: run_installer(p, args.edition, keep=args.keep))],
                             progress)

        if name == "install":
            return run_steps("Installing Neverness to Everness", [
                Step("Getting umu", install_umu),
                Step("Getting dwProton", install_proton),
                Step("Creating the Windows environment", create_prefix),
                Step("The game's own installer", lambda p: run_installer(p, args.edition)),
            ], progress)

        if name == "wine":
            extra = [a for a in (args.args or []) if a != "--"]
            if not extra:
                say("! nothing to run, e.g.: wine -- winecfg")
                return 2
            return run_steps(f"Running {extra[0]} in the prefix",
                             [Step(" ".join(extra), lambda p: wine_shell(p, extra))], progress)

        if name == "launch-command":
            cmd, env, cwd = launch_command()
            answer({"command": cmd, "cwd": cwd,
                    "env": {k: v for k, v in env.items()
                            if k.startswith(("PROTON", "WINE", "GAMEID"))}})
            return 0

        if name == "play":
            cmd, env, cwd = launch_command()
            return play(cmd, env, cwd)

        if name == "uninstall":
            say(f"This deletes {BASE} and {PREFIX}.")
            if input("Type the word 'delete' to go ahead: ").strip() != "delete":
                say("! left alone")
                return 1
            uninstall()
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
