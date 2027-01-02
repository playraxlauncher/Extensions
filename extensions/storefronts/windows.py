"""Running a store's Windows games: the prefix, what has to be installed in it, and finding things on a disk."""

from __future__ import annotations

import logging
import os
import re
import shutil
from pathlib import Path

import requests

from playrax.api import anticheat, read_json, write_json
from playrax.api.run import (UA, Progress, Runner, StepError, ensure_build, init_prefix, prefix_command, resolve, run,
                             wait_prefix)

log = logging.getLogger("playrax.ext.storefronts")

UMU = "https://umu.openwinecomponents.org/umu_api.php"


class Box:
    """A prefix and the Proton or Wine that goes with it, for running installers in."""

    def __init__(self, runner: Runner, folder: Path, progress: Progress):
        self.runner, self.folder, self.progress = runner, Path(folder), progress

    @property
    def drive_c(self) -> Path:
        return self.folder / "pfx" / "drive_c"

    def make(self) -> None:
        init_prefix(self.runner, self.folder, self.progress)

    def run(self, exe: str, *args: str, text: str = "", cwd: Path | None = None) -> bool:
        """Run something in it and wait. ``False`` when it did not end well, which is written to the log.

        What installs an anti-cheat is left out, whichever store asks for it.
        It would make a Windows service, which nothing uses under Proton, and
        all there is to see of it is a black window that may never close.
        """
        if anticheat.is_installer(exe):
            self.progress.line(f"{Path(str(exe).replace(chr(92), '/')).name}: left out, Proton has its own way with anti-cheats")
            return True
        self.progress.text(text or Path(exe).name)
        cmd, env = prefix_command(self.runner, self.folder, exe, list(args))
        try:
            run(cmd, self.progress, env=env, cwd=cwd, text=text or Path(exe).name)
        except StepError as exc:
            self.progress.line(f"{Path(exe).name}: {exc}")
            return False
        wait_prefix(self.runner, self.folder / "pfx", timeout=60)
        return True

    @staticmethod
    def path(place: Path) -> str:
        """A path as Windows programs are told it: the whole disk is drive Z."""
        return "Z:" + str(place).replace("/", "\\")


def need_runner(chosen: str, progress: Progress) -> Runner:
    """The Proton or Wine to use. One is fetched when there is none at all."""
    found = resolve(chosen)
    if found is None and chosen and chosen != "auto":
        found = resolve("")
    if found is None:
        progress.line("There is no Proton or Wine yet, so Proton-GE is fetched.")
        ensure_build("proton-ge", progress)
        found = resolve("")
    if found is None:
        raise StepError("No Proton or Wine was found. Add one in Settings → Runners, then try again.")
    return found


def umu_id(cache: Path, store: str, release: str) -> str:
    """What umu's database calls this game, or ``""``. Asked once a week at most."""
    import time
    known = read_json(cache, {}) or {}
    entry = known.get(release) or {}
    if time.time() - float(entry.get("at") or 0) < 7 * 86400:
        return str(entry.get("id") or "")
    try:
        answer = requests.get(UMU, params={"store": store, "codename": release}, headers=UA, timeout=8)
        answer.raise_for_status()
        rows = answer.json()
    except (requests.RequestException, ValueError):
        return str(entry.get("id") or "")
    found = next((str(r.get("umu_id") or "") for r in rows if isinstance(r, dict)), "") if isinstance(rows, list) else ""
    known[release] = {"id": found, "at": time.time()}
    write_json(cache, known)
    return found


# ── looking on the disk ──────────────────────────────────────────────────────
def real_path(root: Path, relative: str) -> Path | None:
    """``relative`` inside ``root``, whatever its capitals: Windows does not mind them and Linux does.

    ``None`` when it is not there, or leads out of the folder.
    """
    here = Path(root)
    for part in re.split(r"[\\/]+", str(relative).strip()):
        if part in ("", "."):
            continue
        if part == "..":
            if here == Path(root):
                return None
            here = here.parent
            continue
        exact = here / part
        if exact.exists():
            here = exact
            continue
        try:
            here = next(p for p in here.iterdir() if p.name.lower() == part.lower())
        except (StopIteration, OSError):
            return None
    return here


#: Programs that come with games and are not the game.
NOT_THE_GAME = re.compile(
    r"unins|setup|install|redist|vc_?redist|dxwebsetup|dxsetup|dotnet|directx|crash|report|unitycrashhandler|"
    r"cefprocess|subprocess|helper|config|settings|editor|server|benchmark|updater|patcher|touchup|cleanup|quicksfv|"
    r"easyanticheat|battleye|beservice|oalinst|physx|7z|ffmpeg|python|node|notification_helper|dosbox_conf", re.I)
SKIP_FOLDERS = re.compile(r"^(_?_?redist.*|_?commonredist.*|directx|dotnet.*|vcredist.*|prereq.*|support|__installer|"
                          r"easyanticheat.*|battleye|mono|monobleedingedge|jre|jdk.*|python.*|node_modules)$", re.I)


def _words(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _likeness(name: str, title: str) -> int:
    """0…100: how much a file is named like the game."""
    initials = "".join(w[0] if not w.isdigit() else w for w in re.findall(r"[A-Za-z]+|\d+", title)).lower()
    name, title = _words(name), _words(title)
    if not name or not title:
        return 0
    if name == title:
        return 100
    if len(name) > 2 and (name in title or title in name):
        return 60 + min(len(name), len(title)) * 30 // max(len(name), len(title))
    return 40 if len(initials) > 1 and name.startswith(initials) else 0


def walk(root: Path, depth: int = 5):
    """Every file in ``root``, down to ``depth`` folders, with how deep it is."""
    queue = [(Path(root), 0)]
    while queue:
        folder, level = queue.pop(0)
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name.lower())
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if level < depth and not SKIP_FOLDERS.match(entry.name):
                        queue.append((Path(entry.path), level + 1))
                elif entry.is_file():
                    yield Path(entry.path), level, entry.stat().st_size
            except OSError:
                continue


def find_windows_program(root: Path, title: str) -> Path | None:
    """The program that is most likely the game: named like it, near the top, and not a tool that came along."""
    best, points = None, -10 ** 9
    for path, level, size in walk(root):
        if path.suffix.lower() != ".exe":
            continue
        score = _likeness(path.stem, title) * 3 - level * 12 + min(size >> 20, 60)
        if path.stem.lower() == "start_protected_game":
            score += 500                       # EasyAntiCheat's own: a game started past it never gets online
        elif NOT_THE_GAME.search(path.stem):
            score -= 400
        if re.search(r"shipping", path.stem, re.I):
            score -= 15                        # Unreal's own; the small one above it is what starts it
        if score > points:
            best, points = path, score
    return best


def kind_of(path: Path) -> str:
    """``elf``, ``script``, ``exe`` or ``""``, by what is in it."""
    try:
        with open(path, "rb") as f:
            head = f.read(20)
    except OSError:
        return ""
    if head.startswith(b"\x7fELF"):
        # A library is an ELF as well. Told apart by its type: 2 is a program, 3 either, and then the name says.
        shared = head[16] == 3 and (".so" in path.name)
        return "" if shared or head[16] not in (2, 3) else "elf"
    if head.startswith(b"#!"):
        return "script"
    return "exe" if head.startswith(b"MZ") else ""


def find_linux_program(root: Path, title: str) -> Path | None:
    """The same for a game built for Linux, where what may be run has no ending to go by."""
    best, points = None, -10 ** 9
    wrong = "32" if os.uname().machine == "x86_64" else "64"
    for path, level, size in walk(root):
        name = path.name.lower()
        if path.suffix.lower() in (".so", ".debug", ".dll", ".py", ".pl", ".txt", ".png", ".json", ".xml", ".cfg", ".desktop"):
            continue
        if size < 16 and path.suffix != ".sh":
            continue
        kind = kind_of(path)
        if kind not in ("elf", "script"):
            continue
        score = _likeness(re.sub(r"\.(sh|x86_64|x86|x64|amd64|appimage|bin|run)$", "", name), title) * 3 - level * 12
        score += {"start.sh": 90, "run.sh": 60, "launch.sh": 60, "launcher.sh": 60, "start": 40}.get(name, 0)
        score += min(size >> 20, 40) if kind == "elf" else 25
        if name.endswith((".x86_64", ".amd64", ".x64")) and wrong == "32":
            score += 30
        if name.endswith((".x86", ".i386", ".i686")) or f"linux{wrong}" in str(path.parent).lower():
            score -= 30
        if NOT_THE_GAME.search(path.stem) or name.startswith("lib"):
            score -= 400
        if score > points:
            best, points = path, score
    return best


# ── folders ──────────────────────────────────────────────────────────────────
def folder_name(title: str) -> str:
    """``title`` as the name of a folder that every filing system takes."""
    name = re.sub(r"[™®©]", "", title)
    name = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", " ", name)
    return re.sub(r"\s+", " ", name).strip(" .") or "Game"


def may_delete(folder: Path, others: list[Path], keep: list[Path]) -> bool:
    """Whether deleting ``folder`` takes one game with it and nothing else."""
    try:
        real = folder.resolve()
    except OSError:
        return False
    if folder.is_symlink() or not real.is_dir():
        return False
    home = Path.home().resolve()
    if real == home or real in home.parents or len(real.parts) < 3:
        return False
    if home in real.parents and len(real.relative_to(home).parts) < 2:
        return False
    for other in [*others, *keep]:
        try:
            other = other.resolve()
        except OSError:
            continue
        if other == real or real in other.parents:
            return False
    return True


def move_folder(source: Path, target: Path, progress: Progress) -> None:
    """Move a game, over to another disk if it has to be. Until all of it is there, the old one stays."""
    source, target = Path(source), Path(target)
    if target.exists() and any(target.iterdir()):
        raise StepError(f"There is something in {target} already.")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.rmdir()
    try:
        source.rename(target)
        return
    except OSError:
        pass                                          # another disk
    files = [Path(folder) / name for folder, _dirs, names in os.walk(source) for name in names]
    total = sum(f.lstat().st_size for f in files)
    if total > shutil.disk_usage(target.parent).free:
        raise StepError(f"There is not enough free space on the drive holding {target.parent}.")
    done = 0
    progress.stage("disk")
    try:
        for folder, dirs, _names in os.walk(source):
            here = target / Path(folder).relative_to(source)
            here.mkdir(parents=True, exist_ok=True)
            for name in list(dirs):
                link = Path(folder) / name
                if link.is_symlink():
                    (here / name).symlink_to(os.readlink(link))
        for file in files:
            there = target / file.relative_to(source)
            if file.is_symlink():
                there.symlink_to(os.readlink(file))
                continue
            with open(file, "rb") as read, open(there, "wb") as write:
                while chunk := read.read(1 << 22):
                    write.write(chunk)
                    done += len(chunk)
                    progress.text(f"Moving {file.name}", done, total)
            shutil.copystat(file, there)
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    progress.text("Removing the old copy")
    shutil.rmtree(source, ignore_errors=True)
