"""A project's newest release on GitHub: which file is for Linux, getting it, and finding the program in it."""

from __future__ import annotations

import ctypes
import re
import shutil
import threading
import time
from fnmatch import fnmatch
from pathlib import Path

import requests

from playrax.api.run import UA, Progress, StepError, download, unpack

API = "https://api.github.com/repos/{repo}/releases/latest"
#: GitHub lets one address ask 60 times an hour without signing in, so an answer is kept.
KEPT = 30 * 60
_answers: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()

#: Words in a file's name that say it is not for a 64-bit Linux PC.
NOT_OURS = ("arm64", "aarch64", "armv7", "windows", "win32", "win64", "-win", "mac", "osx", "darwin", "android", ".apk", ".ipa",
            "ios", "switch", "wiiu", "flatpak", ".exe", ".msi", ".dmg", ".sha256", ".txt", ".json", "i686", "x86-32")
PACKED = (".zip", ".tar.gz", ".tgz", ".tar.xz", ".tar.zst", ".7z")


def newest(repo: str, *, fresh: bool = False) -> dict:
    """``{"version", "name", "url", "sha256", "id"}`` comes from :func:`pick`; this is the release it picks from."""
    with _lock:
        asked, answer = _answers.get(repo, (0.0, {}))
    if answer and not fresh and time.time() - asked < KEPT:
        return answer
    try:
        reply = requests.get(API.format(repo=repo), headers={**UA, "Accept": "application/vnd.github+json"}, timeout=30)
    except requests.RequestException as exc:
        raise StepError(f"GitHub could not be reached: {exc}") from exc
    if reply.status_code in (403, 429):
        raise StepError("GitHub is not answering any more questions from this address for a while. Try again in an hour.")
    if reply.status_code == 404:
        raise StepError(f"github.com/{repo} has no release to download.")
    if not reply.ok:
        raise StepError(f"GitHub answered {reply.status_code} for {repo}.")
    answer = reply.json()
    with _lock:
        _answers[repo] = (time.time(), answer)
    return answer


def for_linux(name: str) -> bool:
    low = name.lower()
    return not any(word in low for word in NOT_OURS) and (low.endswith(".appimage") or low.endswith(PACKED))


def pick(release: dict, pattern: str = "") -> dict:
    """The file for a 64-bit Linux: the one ``pattern`` names, else the likeliest of the others."""
    assets = release.get("assets") or []
    found = [a for a in assets if pattern and re.search(pattern, a.get("name") or "", re.IGNORECASE)]
    if not found:
        ours = [a for a in assets if for_linux(a.get("name") or "")]
        found = sorted((a for a in ours if "linux" in a["name"].lower() or a["name"].lower().endswith(".appimage")),
                       key=lambda a: not a["name"].lower().endswith(".appimage"))
    if not found:
        raise StepError("The newest release has no build for Linux in it.")
    asset = found[0]
    digest = str(asset.get("digest") or "")
    return {"version": str(release.get("tag_name") or ""), "name": asset["name"], "url": asset["browser_download_url"],
            "sha256": digest.removeprefix("sha256:") if digest.startswith("sha256:") else "",
            # A project that moves one tag along (a rolling build) is told apart by the file itself.
            "id": digest or f"{asset.get('id')}-{asset.get('updated_at')}"}


def _is_elf(path: Path) -> bool:
    try:
        with open(path, "rb") as file:
            return file.read(4) == b"\x7fELF"
    except OSError:
        return False


def programs(folder: Path) -> list[Path]:
    out = []
    for path in folder.rglob("*"):
        if path.is_symlink() or not path.is_file() or len(path.relative_to(folder).parts) > 4:
            continue
        low = path.name.lower()
        if low.endswith(".appimage"):
            out.append(path)
        elif not (low.endswith(".so") or ".so." in low) and _is_elf(path):
            out.append(path)
    return out


def find_program(folder: Path, hint: str = "") -> Path | None:
    """The program to start: an AppImage first, then the one named after the game, then the largest."""
    wanted = re.sub(r"[^a-z0-9]", "", hint.lower())

    def rank(path: Path):
        name = re.sub(r"[^a-z0-9]", "", path.stem.lower())
        like = bool(wanted and name and (name.startswith(wanted[:5]) or wanted.startswith(name)))
        return (path.suffix.lower() == ".appimage", like, path.stat().st_size)

    found = programs(folder)
    return max(found, key=rank) if found else None


def fetch(found: dict, into: Path, progress: Progress, hint: str = "") -> Path:
    """Download the release and unpack it into the empty folder ``into``. Answers with the program."""
    shutil.rmtree(into, ignore_errors=True)
    into.mkdir(parents=True)
    name = Path(found["name"]).name                      # a name from somebody's release is never a path
    packed = name.lower().endswith(PACKED)
    at = into.parent / f"download-{name}" if packed else into / name
    download(found["url"], at, progress, f"Downloading {name}", checksum=found.get("sha256", ""))
    if packed:
        unpack(at, into, progress)
        at.unlink(missing_ok=True)
        inside = list(into.iterdir())
        if len(inside) == 1 and inside[0].is_dir():      # everything in one folder named after the version
            loose = into.parent / f"{into.name}.loose"
            shutil.rmtree(loose, ignore_errors=True)
            inside[0].rename(loose)
            into.rmdir()
            loose.rename(into)
    program = find_program(into, hint)
    if program is None:                                  # some releases are an archive within an archive
        for nested in [p for p in into.iterdir() if p.is_file() and p.name.lower().endswith(PACKED)]:
            unpack(nested, into, progress)
            nested.unlink()
        program = find_program(into, hint)
    if program is None:
        raise StepError("There is no program Playrax can start in what was downloaded.")
    for path in programs(into):
        path.chmod(path.stat().st_mode | 0o755)
    return program


def _kept(relative: Path, keeps) -> bool:
    return any(fnmatch(part, pattern) for part in relative.parts for pattern in keeps)


def merge(new: Path, into: Path, keeps=()) -> None:
    """Put a release over the one that is there. What matches ``keeps`` and is already there is left as it is."""
    for path in sorted(new.rglob("*")):
        relative = path.relative_to(new)
        target = into / relative
        if path.is_dir() and not path.is_symlink():
            target.mkdir(parents=True, exist_ok=True)
        elif not (_kept(relative, keeps) and target.exists()):
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_symlink() or target.is_file():
                target.unlink()
            path.replace(target)
    shutil.rmtree(new, ignore_errors=True)


def move_out(folder: Path, to: Path, keeps) -> None:
    """Move what is the person's out of a game that is being removed."""
    if not keeps or not folder.is_dir():
        return
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder)
        if path.is_file() and not path.is_symlink() and _kept(relative, keeps):
            target = to / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(target))


def needs_unpacking() -> bool:
    """Whether an AppImage has to unpack itself to start, for want of the old FUSE library."""
    try:
        ctypes.CDLL("libfuse.so.2")
    except OSError:
        return True
    return False
