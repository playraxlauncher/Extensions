"""Getting a game out of whatever Humble has it in.

Fifteen years of games are zips, tarballs, Debian packages, installers of
Windows' and of Linux' own, and single programs. Most say what they are only
by what is in them.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path

from playrax.api.run import Progress, StepError, run, seven_zip, unpack, untar


def kind(file: Path) -> str:
    """``zip``, ``tar``, ``deb``, ``rpm``, ``msi``, ``mojo``, ``shell``, ``exe``, ``elf`` or ``7z``; ``""`` for none of them."""
    with open(file, "rb") as f:
        head = f.read(300)
    if head.startswith(b"PK\x03\x04"):
        return "zip"
    if head[:2] == b"\x1f\x8b" or head[:3] == b"BZh" or head[:6] == b"\xfd7zXZ\x00" or head[257:262] == b"ustar":
        return "tar"
    if head.startswith(b"!<arch>\ndebian"):
        return "deb"
    if head.startswith(b"\xed\xab\xee\xdb"):
        return "rpm"
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return "msi"
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    if head.startswith(b"MZ"):
        return "exe"
    if head.startswith((b"#!", b"\x7fELF")):
        if zipfile.is_zipfile(file):                        # a zip with a program in front of it that unpacks it
            return "mojo"
        return "shell" if head.startswith(b"#!") else "elf"
    return ""


def installer_kind(file: Path) -> str:
    """Which program made a Windows installer: ``inno``, ``nsis``, or ``""`` for another, or none."""
    with open(file, "rb") as f:
        head = f.read(3 << 20)
    if b"Inno Setup" in head:
        return "inno"
    return "nsis" if b"Nullsoft" in head or b"NullsoftInst" in head else ""


def unwrap(folder: Path) -> None:
    """``Game-1.0-linux/…`` alone in the folder is one folder too many."""
    inside = [p for p in folder.iterdir() if p.name != "__MACOSX"]
    if len(inside) == 1 and inside[0].is_dir() and not inside[0].is_symlink():
        only = inside[0].rename(folder / f".{inside[0].name}.unwrapping")
        for entry in list(only.iterdir()):
            entry.rename(folder / entry.name)
        only.rmdir()
    shutil.rmtree(folder / "__MACOSX", ignore_errors=True)


def out_of_mojo(file: Path, folder: Path, progress: Progress) -> None:
    """MojoSetup keeps the game in ``data/``: what every machine gets, and what only one kind does."""
    machine = os.uname().machine
    mine = {"x86_64": ("noarch", "all", "x86_64", "amd64", "x64"), "aarch64": ("noarch", "all", "aarch64", "arm64")}.get(machine, ("noarch", "all", "x86"))
    with zipfile.ZipFile(file) as archive:
        members = [m for m in archive.infolist() if not m.is_dir()]
        kinds = {m.filename.split("/")[1] for m in members if m.filename.startswith("data/") and m.filename.count("/") > 1}
        known = {"noarch", "all", "x86", "x86_64", "amd64", "x64", "i386", "aarch64", "arm64"}
        if kinds & known and not kinds & set(mine[2:]) and machine == "x86_64":
            mine = (*mine, "x86", "i386")                   # there is only the old kind, which still runs
        wanted = []
        for member in members:
            parts = member.filename.split("/")
            if parts[0] == "data" and len(parts) > 2 and parts[1] in known:
                if parts[1] in mine:
                    wanted.append((member, "/".join(parts[2:])))
            elif parts[0] == "data" and len(parts) > 1:
                wanted.append((member, "/".join(parts[1:])))
        if not wanted:                                      # some other program's idea of the same thing
            wanted = [(m, m.filename) for m in members if not m.filename.startswith(("meta/", "scripts/", "guis/"))]
        total, done = sum(m.file_size for m, _n in wanted), 0
        for member, name in wanted:
            target = folder / name
            if ".." in Path(name).parts or Path(name).is_absolute():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            mode = member.external_attr >> 16
            if stat.S_ISLNK(mode):
                to = archive.read(member).decode("utf-8", "replace")
                if not Path(to).is_absolute() and ".." not in Path(to).parts:
                    target.unlink(missing_ok=True)
                    target.symlink_to(to)
                continue
            progress.stage("disk")
            with archive.open(member) as source, open(target, "wb") as out:
                while chunk := source.read(1 << 20):
                    out.write(chunk)
                    done += len(chunk)
                    progress.text(f"Unpacking {file.name}", done, total)
            if mode & 0o111:
                target.chmod(0o755)


def out_of_deb(file: Path, folder: Path, progress: Progress) -> None:
    """A Debian package is an ``ar`` with a tar in it, and the game is in ``/opt`` or ``/usr`` of that."""
    with tempfile.TemporaryDirectory(dir=folder.parent, prefix=".deb-") as work:
        inner = None
        with open(file, "rb") as f:
            f.seek(8)
            while len(header := f.read(60)) == 60:
                name, size = header[:16].decode().strip().rstrip("/"), int(header[48:58])
                if name.startswith("data.tar"):
                    inner = Path(work) / name
                    with open(inner, "wb") as out:
                        left = size
                        while left > 0 and (chunk := f.read(min(left, 1 << 20))):
                            out.write(chunk)
                            left -= len(chunk)
                    break
                f.seek(size + size % 2, 1)
        if inner is None:
            raise StepError(f"{file.name} is not a whole package.")
        out = Path(work) / "out"
        out.mkdir()
        untar(inner, out, progress, trusted=False)
        places = [p for p in [*out.glob("opt/*"), *out.glob("usr/share/games/*"), *out.glob("usr/games/*"), *out.glob("usr/local/games/*")] if p.is_dir()]
        source = max(places, key=lambda p: sum(f.stat().st_size for f in p.rglob("*") if f.is_file()), default=out)
        for entry in list(source.iterdir()):
            shutil.move(str(entry), folder / entry.name)


def out_of_shell(file: Path, folder: Path, progress: Progress) -> None:
    """Makeself – ``.run`` and most ``.sh`` – unpacks without running what is in it when it is asked to."""
    head = file.read_bytes()[:20000]
    if b"akeself" in head or b"--noexec" in head:
        run(["sh", str(file), "--noexec", "--nox11", "--target", str(folder)], progress, cwd=folder.parent, text=f"Unpacking {file.name}")
        return
    raise StepError("")


def unpack_linux(file: Path, folder: Path, progress: Progress) -> bool:
    """Put a Linux or a plain download in ``folder``. ``False`` for a kind this does not know."""
    what = kind(file)
    if what == "zip":
        named = file if file.name.lower().endswith(".zip") else file.rename(file.with_name(file.name + ".zip"))
        unpack(named, folder, progress)
        unwrap(folder)
    elif what == "tar":
        untar(file, folder, progress)
        unwrap(folder)
    elif what == "7z":
        if seven_zip() is None:
            raise StepError("7-Zip is needed to unpack this file. Install it with your package manager (package “7zip” or “p7zip”).")
        unpack(file if file.suffix == ".7z" else file.rename(file.with_name(file.name + ".7z")), folder, progress)
        unwrap(folder)
    elif what == "deb":
        out_of_deb(file, folder, progress)
    elif what == "mojo":
        out_of_mojo(file, folder, progress)
    elif what == "shell":
        try:
            out_of_shell(file, folder, progress)
        except StepError:
            return False
        unwrap(folder)
    elif what == "elf":                                     # an AppImage, or a game that is one file
        target = folder / re.sub(r"[^\w.+-]", "_", file.name)
        shutil.move(str(file), target)
        target.chmod(0o755)
    else:
        return False
    return True
