"""Getting a release of theirs and building the engine out of it.

Their source comes from the project's releases on GitHub, checked against the
sum GitHub gives for it. It is compiled here, on this computer, with its own
``Cargo.lock``. The engine that was here stays until the new one is whole, and
a release that cannot be built is remembered so that it is not tried again and
again while the old engine does the job.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

from playrax.api import read_json, write_json
from playrax.api.run import StepError, run

from . import generate

REPO = "elripalda/RecompLauncher"
RELEASES = f"https://api.github.com/repos/{REPO}/releases?per_page=10"
HOMEPAGE = "https://recomplauncher.com/"
BINARY = "recomp-engine"

#: What building takes: a program to look for, or a library ``pkg-config`` must know.
TOOLS = ("cargo", "rustc", "cc", "c++", "cmake", "pkg-config")
LIBRARIES = ("webkit2gtk-4.1", "gtk+-3.0")
#: How those are had, by the family of the system.
PACKAGES = {
    "arch": "sudo pacman -S --needed rust base-devel cmake webkit2gtk-4.1 gtk3",
    "debian": "sudo apt install cargo build-essential cmake pkg-config libwebkit2gtk-4.1-dev libgtk-3-dev libudev-dev",
    "fedora": "sudo dnf install cargo gcc-c++ cmake pkgconf webkit2gtk4.1-devel gtk3-devel systemd-devel",
    "suse": "sudo zypper install cargo gcc-c++ cmake pkg-config webkit2gtk3-soup2-devel gtk3-devel libudev-devel",
}
#: Roughly how many crates a build compiles, until one has been done here.
CRATES = 484


def pick(releases: list) -> dict:
    """The newest release with its source: ``{version, tag, source}``.

    Every release of theirs is marked as a pre-release so far, so GitHub's
    "latest release" answers with nothing: the list is what there is.
    """
    for release in releases or []:
        if release.get("draft"):
            continue
        source = next((a for a in release.get("assets") or [] if str(a.get("name", "")).endswith("-source.zip")), None)
        if source:
            tag = str(release.get("tag_name") or "")
            return {"version": tag.removeprefix("v"), "tag": tag, "source": source}
    return {}


def check_sum(path: Path, asset: dict) -> None:
    """Refuse a file that is not the one GitHub says it has."""
    kind, _, said = str(asset.get("digest") or "").partition(":")
    if kind != "sha256" or not said:
        raise StepError(f"GitHub gives no sum for {asset.get('name')}, so it cannot be checked")
    found = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            found.update(block)
    if found.hexdigest() != said.lower():
        path.unlink(missing_ok=True)
        raise StepError(f"{asset.get('name')} arrived damaged or changed, and was thrown away")


def unpack_source(archive: Path, dest: Path) -> Path:
    """Their source into ``dest``. Gives the folder that has ``src-tauri`` in it."""
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    with zipfile.ZipFile(archive) as zipped:
        for info in zipped.infolist():
            parts = Path(info.filename).parts
            if info.is_dir() or not parts or ".." in parts or Path(info.filename).is_absolute():
                continue
            target = dest.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zipped.read(info))
    for folder in (dest, *sorted(p for p in dest.iterdir() if p.is_dir())):
        if (folder / "src-tauri" / "Cargo.toml").is_file():
            return folder
    raise StepError("their source does not have the program where it was; this extension needs an update")


def family() -> str:
    try:
        said = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines() if "=" in line)
    except OSError:
        return ""
    like = f"{said.get('ID', '')} {said.get('ID_LIKE', '')}".replace('"', "").split()
    for name, known in (("arch", ("arch",)), ("debian", ("debian", "ubuntu")), ("fedora", ("fedora", "rhel")), ("suse", ("suse", "opensuse"))):
        if any(word in known for word in like):
            return name
    return ""


def missing() -> list[str]:
    """What building needs and this computer does not have."""
    out = [tool for tool in TOOLS if shutil.which(tool) is None]
    if "pkg-config" not in out:
        for library in LIBRARIES:
            try:
                there = subprocess.run(["pkg-config", "--exists", library], timeout=30).returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                there = False
            if not there:
                out.append(library)
    return out


def ours() -> str:
    """What this extension's part of the engine is: a change to it means building again."""
    found = hashlib.sha256()
    for name in ("generate.py", "driver.rs"):
        found.update((Path(__file__).resolve().parent / name).read_bytes())
    return found.hexdigest()[:16]


#: How long a build takes on twelve threads, in seconds, as measured. What a build took here is used once there was one.
TAKES = 230


class Builder:
    """The engine of one computer, in one folder of the extension's own.

    While it builds, :attr:`phase` says what it is at, and :meth:`going` how far along.
    """

    def __init__(self, folder: Path, get_json, download):
        self.folder = Path(folder)
        self.get_json, self.download = get_json, download
        self.binary = self.folder / BINARY
        self.phase = ""                                   # "download" or "compile" while building
        self.began = 0.0
        self.done = self.total = 0                        # parts of their program compiled, and how many there are

    def expected(self) -> float:
        """How long a build is likely to take on this computer, in seconds."""
        said = self.built().get("seconds")
        return float(said) if said else min(2400.0, max(120.0, TAKES * 12 / (os.cpu_count() or 4)))

    def going(self) -> tuple[float, float]:
        """``(share done, seconds left)`` of the build under way. ``0`` seconds is for one that takes longer than expected."""
        if not self.phase:
            return 0.0, 0.0
        # By the clock, not by the parts: the last of them alone takes nearly half of the time.
        passed, whole = time.monotonic() - self.began, self.expected()
        return min(0.97, passed / max(whole, passed + 10)), max(0.0, whole - passed)

    def built(self) -> dict:
        said = read_json(self.folder / "built.json", {})
        return said if isinstance(said, dict) else {}

    @property
    def version(self) -> str:
        """The release the engine that is here was built from, or ``""``."""
        return str(self.built().get("version") or "") if self.binary.is_file() else ""

    def ready(self) -> bool:
        """Whether the engine here can be run as it is. One built by an older extension still can."""
        return bool(self.version)

    def newest(self) -> dict:
        found = pick(self.get_json(RELEASES))
        if not found:
            raise StepError("RecompLauncher has no release with its source")
        return found

    def wanted(self, release: dict) -> bool:
        """Whether ``release`` is worth building: not what is here already, and not one that failed as it stands."""
        said = self.built()
        if self.version == release.get("version") and said.get("ours") == ours():
            return False
        failed = read_json(self.folder / "failed.json", {}) or {}
        return not (self.ready() and failed.get("version") == release.get("version") and failed.get("ours") == ours())

    def build(self, release: dict, progress, text: str) -> None:
        """Get ``release``, compile it, and put it in the old one's place."""
        lacking = missing()
        if lacking:
            command = PACKAGES.get(family(), "")
            raise StepError("Building RecompLauncher's code needs " + ", ".join(lacking) + "." +
                            (f"\n\nOn this system:\n{command}" if command else ""))
        self.folder.mkdir(parents=True, exist_ok=True)
        work = self.folder / "work"
        archive = self.folder / "source.zip"
        began = self.began = time.monotonic()
        self.phase, self.done, self.total = "download", 0, 0
        try:
            archive.unlink(missing_ok=True)
            progress.text(text)
            # A connection that fails says nothing about the release: only what follows is held against it.
            self.download(release["source"]["browser_download_url"], archive, progress, text=text)
            check_sum(archive, release["source"])
            try:
                source = unpack_source(archive, work)
                for name in generate.prepare(source):
                    progress.line(f"This release has no '{name}'; Playrax goes without it.")
                self._compile(source / "src-tauri", progress, text)
            except (generate.Unfit, StepError) as exc:
                write_json(self.folder / "failed.json", {"version": release.get("version"), "ours": ours(), "why": str(exc)})
                raise StepError(f"RecompLauncher {release.get('version')} could not be built: {exc}") from exc
        finally:
            self.phase = ""
            archive.unlink(missing_ok=True)
            shutil.rmtree(work, ignore_errors=True)
        (self.folder / "failed.json").unlink(missing_ok=True)
        write_json(self.folder / "built.json", {**self.built(), "seconds": round(time.monotonic() - began)})

    def _compile(self, tauri: Path, progress, text: str) -> None:
        total = int(self.built().get("crates") or CRATES)
        done = [0]
        self.phase, self.total = "compile", total
        tail: list[str] = []

        def heard(line: str) -> bool:
            word = line.strip().split(" ", 1)[0]
            tail.append(line)
            del tail[:-30]
            if word == "Compiling":
                done[0] += 1
                self.done = min(done[0], total - 1)
                progress.text(text, min(done[0], total - 1), total)
            return False

        target = self.folder / "target"
        env = {**os.environ, "CARGO_TARGET_DIR": str(target), "CARGO_TERM_COLOR": "never", "CARGO_TERM_PROGRESS_WHEN": "never",
               # Their release settings make a small program slowly. This one stays here.
               "CARGO_PROFILE_RELEASE_LTO": "off", "CARGO_PROFILE_RELEASE_CODEGEN_UNITS": "16"}
        try:
            run(["cargo", "build", "--release", "--locked"], progress, cwd=tauri, env=env, text=text, on_line=heard)
        except StepError as exc:
            errors = [line for line in tail if line.lstrip().startswith(("error", "-->"))][:6]
            raise StepError(f"{exc}\n" + "\n".join(errors or tail[-6:])) from exc
        made = target / "release" / "recomplauncher"
        if not made.is_file():
            raise StepError("cargo finished without making the program")
        fresh = self.folder / f"{BINARY}.new"
        shutil.move(made, fresh)
        fresh.chmod(0o755)
        os.replace(fresh, self.binary)
        version = json.loads((tauri / "tauri.conf.json").read_text(encoding="utf-8")).get("version")
        write_json(self.folder / "built.json", {"version": version, "ours": ours(), "crates": max(done[0], 1)})
        shutil.rmtree(target, ignore_errors=True)
