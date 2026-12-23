"""Boom Beach on Linux: the official Windows launcher, under Proton.

Why it needed fixing
--------------------
The official "Boom Beach Launcher" is an Electron app. Before it installs or
updates the game it checks free disk space with the ``check-disk-space`` npm
package, which on Windows 8+ runs ``where powershell`` and, if that succeeds,
``powershell Get-CimInstance Win32_LogicalDisk``. Wine ships a PowerShell
*stub* that prints nothing, so the check fails and the launcher refuses to
install. Installing real PowerShell, .NET or WMI does not help.

When ``where powershell`` fails, the package falls back to
``wmic logicaldisk get size,freespace,caption``. Wine's wmic answers that, but
when its output goes into a pipe it writes UTF-16 (Windows writes plain text),
so the parser still finds no "C:" line and gives up with "NoMatchError". Two
small fixes make the check pass:

* PowerShell is taken off the prefix's PATH, so the wmic route is used, and
* ``bin/wmic_fix.c`` – a 20 KB ``wmic.exe`` stand-in placed first on PATH –
  answers "logicaldisk get …" in plain text like Windows does and passes
  everything else to Wine's real wmic.

What cannot be fixed
--------------------
With those the launcher installs and updates the game, and starts it – and
the game stops at "BoomBeach failed to launch the protected process." That is
Promon SHIELD, the protection Supercell has put around BoomBeach.exe, refusing
to run under Wine. Tried on 2026-12-23 with version 64.112 and GE-Proton 10-34,
Proton 10.0, Proton Experimental and two Proton-CachyOS 11 builds, all with the
same answer. The launcher closes itself as soon as it has started the game, so
without being told somebody sees nothing happen at all.

It is a protection doing what it was put there for. Getting past it is not
something this extension does, or should: it is an online game, and an account
is what that would cost. It is checked again by simply pressing Play after
Supercell or Proton has changed something.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from playrax.api import paths
from playrax.api import run as gamekit
from playrax.api import run as runners
from playrax.api.run import Progress, StepError

HERE = Path(__file__).resolve().parent
BIN_DIR = HERE / "bin"
GAME_NAME = "Boom Beach"
LAUNCHER_DIR_REL = Path("drive_c") / "Program Files" / "Supercell" / "Boom Beach Launcher"
LAUNCHER_EXE = "Boom Beach Launcher.exe"
FIX_BIN_REL = Path("drive_c") / "Playrax" / "bin"           # C:\Playrax\bin
FIX_BIN_WIN = r"C:\Playrax\bin"
BLOCKED = ("Supercell protects the PC version against tampering, and that protection refuses to run under Wine and "
           "Proton. The launcher works and downloads the game, but the game then stops with “failed to launch the "
           "protected process” and closes.\n\nNothing on this side can change that. An update from Supercell might.")
OFFICIAL_PAGE = "https://supercell.com/en/games/boombeach/"
SUPPORT_PAGE = "https://support.supercell.com/boom-beach/en/articles/boom-beach-now-on-windows-pc.html"
# CurrentControlSet is a link; the real key is ControlSet001.
ENV_KEY_RE = re.compile(r"^\[System\\\\(?:ControlSet001|CurrentControlSet)"
                        r"\\\\Control\\\\Session Manager\\\\Environment\][^\n]*$", re.M)


def compat_dir() -> Path:
    return paths.prefix_for(GAME_NAME)


def launcher_path() -> Path:
    return compat_dir() / "pfx" / LAUNCHER_DIR_REL / LAUNCHER_EXE


def is_installed() -> bool:
    return launcher_path().exists()


def find_setup() -> Path | None:
    """The official setup.exe, if it is already in the Downloads folder."""
    sz = gamekit.seven_zip()
    if sz is None:
        return None
    downloads = Path(os.environ.get("XDG_DOWNLOAD_DIR") or Path.home() / "Downloads")
    seen: list[Path] = []
    for pattern in ("*oom*each*.exe", "*upercell*.exe", "*BoomBeach*.exe", "setup*.exe"):
        seen += sorted(downloads.glob(pattern), key=lambda p: -p.stat().st_mtime)
    for candidate in dict.fromkeys(seen):
        # It is over a hundred megabytes. 7-Zip is only shown the ones that
        # could be it: this runs while somebody waits for the first question,
        # and a Downloads folder is full of setup.exe.
        if candidate.stat().st_size > 60 << 20 and is_launcher_setup(candidate, sz):
            return candidate
    return None


def is_launcher_setup(exe: Path, sz: str | None = None) -> bool:
    sz = sz or gamekit.seven_zip()
    if sz is None or not exe.is_file():
        return False
    try:
        out = subprocess.run([sz, "l", "-ba", str(exe)], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "app-64.7z" in out


# ── steps ────────────────────────────────────────────────────────────────────
def unpack_launcher(setup: Path, pfx: Path, progress: Progress) -> Path:
    sz = gamekit.seven_zip()
    if sz is None:
        raise StepError("7-Zip is needed to unpack the launcher (package “7zip” or “p7zip”).")
    target = pfx / LAUNCHER_DIR_REL
    with tempfile.TemporaryDirectory(prefix="playrax-bb-") as tmp:
        gamekit.run([sz, "x", "-y", f"-o{tmp}", str(setup), "$PLUGINSDIR/app-64.7z"], progress,
                    text="Opening the installer")
        inner = Path(tmp) / "$PLUGINSDIR" / "app-64.7z"
        if not inner.exists():
            raise StepError("That installer does not contain the launcher (app-64.7z).")
        staging = Path(tmp) / "app"
        gamekit.run([sz, "x", "-y", f"-o{staging}", str(inner)], progress, text="Unpacking the launcher")
        if not (staging / LAUNCHER_EXE).exists():
            raise StepError(f"{LAUNCHER_EXE} is missing from the unpacked launcher.")
        # Unpack *over* an existing install: the downloaded game lives in its Apps folder.
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(staging, target, dirs_exist_ok=True)
    return target / LAUNCHER_EXE


def install_wmic_fix(pfx: Path, progress: Progress) -> Path:
    """Put the wmic.exe stand-in into C:\\Playrax\\bin (built from source if needed)."""
    exe = BIN_DIR / "wmic.exe"
    if not exe.exists():
        gcc = shutil.which("x86_64-w64-mingw32-gcc")
        if gcc is None:
            raise StepError("wmic.exe is missing from the extension and mingw-w64 is not installed "
                            "to build it (package “mingw-w64-gcc”).")
        gamekit.run([gcc, "-Os", "-s", "-o", str(exe), str(BIN_DIR / "wmic_fix.c")], progress,
                    text="Building the wmic stand-in")
    target = pfx / FIX_BIN_REL / "wmic.exe"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(exe, target)
    return target


def fix_path(pfx: Path) -> bool:
    """Edit system.reg (prefix must not be running): no WindowsPowerShell, C:\\Playrax\\bin first."""
    reg = pfx / "system.reg"
    text = reg.read_text(encoding="utf-8", errors="surrogateescape")
    key = ENV_KEY_RE.search(text)
    if key is None:
        raise StepError("Unexpected registry layout – the Environment key was not found.")
    start = key.start()
    end = text.find("\n[", key.end())
    end = len(text) if end < 0 else end
    block = text[start:end]
    m = re.search(r'^"PATH"=str\(2\):"(.*)"$', block, re.M)
    if not m:
        raise StepError("Unexpected registry layout – PATH was not found.")
    entries = m.group(1).split(";")
    reg_bin = FIX_BIN_WIN.replace("\\", "\\\\")      # system.reg escapes backslashes
    kept = [e for e in entries if "windowspowershell" not in e.lower() and e.lower() != reg_bin.lower()]
    kept.insert(0, reg_bin)
    if kept == entries:
        return False
    new_block = block[:m.start(1)] + ";".join(kept) + block[m.end(1):]
    shutil.copy2(reg, reg.with_name("system.reg.playrax-backup"))
    reg.write_text(text[:start] + new_block + text[end:], encoding="utf-8", errors="surrogateescape")
    return True


def runner() -> runners.Runner:
    """The Proton this install uses, or Playrax's default."""
    saved = gamekit.InstalledGame("boom_beach").state().get("runner")
    if saved and runners.resolve(saved, allow_default=False):
        return runners.resolve(saved)
    return gamekit.pick_runner()


def remember(exe: Path, chosen: runners.Runner) -> None:
    gamekit.InstalledGame("boom_beach").save(installed=True, exe=str(exe), runner=chosen.id)


def launch_command() -> tuple[list[str], dict, str]:
    exe = launcher_path()
    if not exe.exists():
        raise StepError("The Boom Beach launcher is not installed yet.")
    # Chromium's sandbox does not work under Wine; the launcher is fine without it.
    cmd, env = gamekit.prefix_command(runner(), compat_dir(), str(exe), ["--no-sandbox"])
    return cmd, env, str(exe.parent)
