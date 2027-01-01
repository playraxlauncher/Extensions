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

from playrax.api.run import Progress, StepError, download, run, unpack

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


class DownloadLog:
    """Reads what legendary, gogdl and nile print about a download, which is the same in all three.

    ::

        [DLManager] INFO: = Progress: 12.50% (100/800), Running for 00:01:00, ETA: 00:07:00
        [DLManager] INFO:  + Download\t- 42.10 MiB/s (raw) / 60.00 MiB/s (decompressed)
    """

    SHARE = re.compile(r"= Progress: ([\d.]+)%?[ ,]")
    LEFT = re.compile(r"ETA: (\d+):(\d\d):(\d\d)")
    SPEED = re.compile(r"\+ Download\s+- ([\d.]+) MiB/s")
    NOISE = re.compile(r"(?:= Progress:|= Downloaded:|- Downloaded:|\+ Download\s|\+ Disk\s|- Cache usage|\+ Cache)")

    def __init__(self, progress: Progress, total: int, label: str):
        self.progress, self.total, self.label = progress, int(total or 0), label
        self.share = 0.0
        self.left = self.speed = ""

    def __call__(self, line: str) -> bool:
        """``True`` when the line was about the download, and is not for the log."""
        found = self.SHARE.search(line)
        if found:
            self.share = max(self.share, min(100.0, float(found.group(1))))
            left = self.LEFT.search(line)
            self.left = _in_words(*map(int, left.groups())) if left else ""
        speed = self.SPEED.search(line)
        if speed:
            self.speed = f"{float(speed.group(1)):.1f} MB/s" if float(speed.group(1)) else ""
        if found or speed:
            self.say()
        return bool(found or speed or self.NOISE.search(line))

    def say(self) -> None:
        about = " · ".join(part for part in (self.label, self.speed, f"{self.left} left" if self.left else "") if part)
        if self.total > 0:
            self.progress.text(about, int(self.total * self.share / 100), self.total)
        else:
            self.progress.text(about, int(self.share), 100)


def _in_words(hours: int, minutes: int, seconds: int) -> str:
    if hours > 99:                                 # what they say before there is anything to go by
        return ""
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m"
    return f"{seconds}s" if seconds else ""
