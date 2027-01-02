"""The programs the stores are talked to with: fetched, checked, and run.

Each is one version with its checksum written here, so what runs is what was
looked at. A newer one comes with a newer version of the extension.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from playrax.api import tr
from playrax.api.run import Progress, StepError, download, run, unpack

MIB = 1 << 20

ERROR = re.compile(r"(?:^|\s|\])(?:ERROR|CRITICAL|FATAL)\s*:?\s+(?:\[[^\]]*\]:?\s*)?(.*)$|"
                   r"^\s*((?:[\w.]*(?:Error|Exception)|error)\s*:\s*.+)$")


def machine() -> str:
    """``x86_64`` or ``arm64``, as the tools' authors call them."""
    return "arm64" if platform.machine().lower() in ("aarch64", "arm64") else "x86_64"


@dataclass(frozen=True)
class Tool:
    """One program. ``builds`` is ``{machine: (address, sha256)}``.

    ``python`` is for one that is Python in a zip and needs an interpreter;
    ``archive`` for a download that has to be unpacked first, with the program
    in it named ``name``.
    """

    name: str
    version: str
    builds: dict = field(hash=False)
    python: bool = False
    archive: bool = False


class ToolBox:
    """The tools of one store, in a folder of its own."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)

    def where(self, tool: Tool) -> Path:
        return self.folder / f"{tool.name}-{tool.version}" / tool.name

    def ready(self, tool: Tool) -> bool:
        return os.access(self.where(tool), os.X_OK)

    def ensure(self, tool: Tool, progress: Progress | None = None) -> Path:
        """The program, fetched if it is not here in this version."""
        path = self.where(tool)
        if self.ready(tool):
            return path
        build = tool.builds.get(machine())
        if build is None:
            raise StepError(f"There is no {tool.name} for this kind of computer.")
        address, digest = build
        progress = progress or Progress()
        # Put together beside its place and moved there whole, so that a
        # folder with the version's name is never half a tool.
        fresh = path.parent.with_name(f".{path.parent.name}.new")
        shutil.rmtree(fresh, ignore_errors=True)
        fresh.mkdir(parents=True)
        fetched = download(address, fresh / (f"{tool.name}.zip" if tool.archive else tool.name), progress,
                           f"Getting {tool.name} {tool.version}", checksum=digest)
        if tool.archive:
            unpack(fetched, fresh, progress)
            fetched.unlink()
        program = fresh / tool.name
        if not program.is_file():
            raise StepError(f"{tool.name} was not in what was downloaded.")
        program.chmod(0o755)
        shutil.rmtree(path.parent, ignore_errors=True)
        fresh.rename(path.parent)
        for old in self.folder.glob(f"{tool.name}-*"):
            if old != path.parent:
                shutil.rmtree(old, ignore_errors=True)
        return path

    def command(self, tool: Tool, *args) -> list[str]:
        """How ``tool`` is started. It has to be here already."""
        start = [str(self.where(tool))]
        if tool.python and not getattr(sys, "frozen", False):
            start.insert(0, sys.executable)       # the Python Playrax runs on, whatever ``python3`` is
        return [*start, *(str(a) for a in args)]


@dataclass
class Answer:
    code: int
    out: str
    err: str

    @property
    def error(self) -> str:
        return last_error(self.err) or last_error(self.out)


def last_error(text: str) -> str:
    """The last thing a tool called an error, without what it puts in front."""
    found = ""
    for line in text.splitlines():
        match = ERROR.search(line)
        if match:
            found = (match.group(1) or match.group(2) or "").strip() or found
    return found


def clean_environment(extra: dict | None = None) -> dict:
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1"}
    for name in ("PYTHONHOME", "PYTHONPATH"):
        env.pop(name, None)
    env.update({k: str(v) for k, v in (extra or {}).items()})
    return env


def ask(cmd: list[str], env: dict | None = None, timeout: float = 120.0, stdin: str | None = None) -> Answer:
    """Run a tool for its answer."""
    try:
        done = subprocess.run(cmd, env=clean_environment(env), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, start_new_session=True,
                              **({"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}))
    except subprocess.TimeoutExpired:
        raise StepError(f"{_named(cmd)} did not answer.") from None
    except OSError as exc:
        raise StepError(f"{_named(cmd)} could not be started: {exc}") from None
    return Answer(done.returncode, done.stdout, done.stderr)


def _named(cmd: list[str]) -> str:
    first = Path(cmd[0]).name
    return Path(cmd[1]).name if first.startswith("python") and len(cmd) > 1 else first


def work(cmd: list[str], progress: Progress, *, env: dict | None = None, on_line=None, text: str = "",
         cwd: Path | None = None) -> None:
    """Run a tool that takes its time. What it calls an error is what the person is told."""
    errors: list[str] = []

    def heard(line: str):
        said = last_error(line)
        if said:
            errors.append(said)
        return on_line(line) if on_line is not None else None

    while True:
        held = progress.held
        try:
            run(cmd, progress, cwd=cwd, env=clean_environment(env), on_line=heard, text=text or _named(cmd))
            return
        except StepError:
            # Held still for a while, its connections are often gone by the time it goes on. What it has fetched
            # is kept, so it is started again rather than the pause being the end of the download.
            if progress.held <= held:
                raise StepError(errors[-1] if errors else f"{_named(cmd)} stopped before it was done.") from None
            errors.clear()


def writing(title: str) -> str:
    """What is said of a game that has all come and is not in its place yet."""
    return tr("store_writing", name=title)


class DownloadLog:
    """Reads what legendary, gogdl and nile print about a download, which is nearly the same in all three.

    ::

        [DLManager] INFO: = Progress: 12.50% (100/800), Running for 00:01:00, ETA: 00:07:00
        [DLManager] INFO:  - Downloaded: 812.20 MiB, Written: 1000.10 MiB
        [DLManager] INFO:  + Download\t- 42.10 MiB/s (raw) / 60.00 MiB/s (decompressed)
        [DLManager] INFO:  + Disk\t- 60.00 MiB/s (write) / 0.00 MiB/s (read)

    gogdl's share is of what it has written. A game for Linux it writes twice, packed and then unpacked, and counts that
    against one of the two: it is at 100 % half-way through. But it says beforehand how much it is going to fetch, and that
    is gone by. Whatever a tool still does once everything is here is called what it is, and is not "100 %" for minutes.
    """

    SHARE = re.compile(r"= Progress: ([\d.]+)%?[ ,]")
    LEFT = re.compile(r"ETA: (\d+):(\d\d):(\d\d)")
    SPEED = re.compile(r"\+ Download\s+- ([\d.]+) MiB/s")
    DISK = re.compile(r"\+ Disk\s+- ([\d.]+) MiB/s \(write\)(?: / ([\d.]+) MiB/s)?")
    GOT = re.compile(r"Downloaded: ([\d.]+) MiB")
    #: What gogdl prints before it begins: "(1.02, 'GB') 1093525910", first for what it fetches and then for the room it takes.
    WHOLE = re.compile(r"^\([\d.]+, '[KMGT]?i?B'\) (\d+)$")
    #: Legendary looking through what is there.
    CHECKED = re.compile(r"Verification progress: \S+ \(([\d.]+)%\)(?: \[([\d.]+) MiB/s\])?")
    NOISE = re.compile(r"(?:= Progress:|= Downloaded:|- Downloaded:|\+ Download\s|\+ Disk\s|- Cache usage|\+ Cache)")

    def __init__(self, progress: Progress, total: int, label: str):
        self.progress, self.total, self.label = progress, int(total or 0), label
        self.share = 0.0
        self.got = 0                                       # so many bytes have come, as the tool says
        self.whole: int | None = None                      # of so many that it has said it will fetch
        self.left: float | None = None
        self.speed: float | None = None
        self.disk: float | None = None

    def __call__(self, line: str) -> bool:
        """``True`` when the line was about the download, and is not for the log."""
        found = self.SHARE.search(line)
        if found:
            self.share = max(self.share, min(100.0, float(found.group(1))))
            left = self.LEFT.search(line)
            hours, minutes, seconds = map(int, left.groups()) if left else (0, 0, 0)
            # Hundreds of hours is what they say before there is anything to go by.
            self.left = hours * 3600 + minutes * 60 + seconds if left and hours < 100 else None
        got = self.GOT.search(line)
        if got:
            self.got = round(float(got.group(1)) * MIB)
        speed = self.SPEED.search(line)
        if speed:
            self.speed = float(speed.group(1)) * MIB
        disk = self.DISK.search(line)
        if disk:
            self.disk = max(float(disk.group(1)), float(disk.group(2) or 0)) * MIB
        checked = self.CHECKED.search(line)
        if checked:
            self.progress.stage("disk")
            self.progress.pace(disk=float(checked.group(2)) * MIB if checked.group(2) else None)
            self.progress.text(tr("store_checking", name=self.label), int(float(checked.group(1))), 100)
            return True
        whole = self.WHOLE.match(line.strip())
        if whole:
            if self.whole is None:
                self.whole = int(whole.group(1))
            return True
        if found or got or speed or disk:
            self.say()
        return bool(found or got or speed or disk or self.NOISE.search(line))

    @property
    def here(self) -> bool:
        """Whether everything has come, and what is left is between the tool and the disk."""
        return self.got >= self.whole * 0.998 if self.whole else self.share >= 99.95

    def say(self) -> None:
        if self.here:
            self.progress.stage("disk")
            self.progress.pace(disk=self.disk)
            known = self.whole and self.share < 99.95      # one that has written it all and goes on writing cannot say how far it is
            self.progress.text(writing(self.label), *((int(self.share), 100) if known else (0, 0)))
            return
        self.progress.stage("download")
        if self.whole:                                     # counted by what has come, so the time that is left is as well
            self.progress.pace(down=self.speed, disk=self.disk)
            self.progress.text(self.label, self.got, self.whole)
        else:
            self.progress.pace(down=self.speed, disk=self.disk, left=self.left)
            self.progress.text(self.label, *((int(self.total * self.share / 100), self.total) if self.total > 0 else (int(self.share), 100)))
