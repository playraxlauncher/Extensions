"""Reading somebody's own game file, and telling what it is."""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

from .catalog import PORTS, Port

#: The first bytes of an N64 ROM in each of the three orders it is found in.
Z64, V64, N64 = b"\x80\x37\x12\x40", b"\x37\x80\x40\x12", b"\x40\x12\x37\x80"
ENDINGS = (".z64", ".n64", ".v64")
#: No N64 cartridge held more than this.
LARGEST = 80 * 1024 * 1024
SMALLEST = 1024 * 1024
#: How far into a folder of ROMs is looked.
DEEP = 3


def normalise(data: bytes) -> bytes | None:
    """The ROM with its bytes in the order every port reads (``.z64``). ``None`` for what is no N64 ROM."""
    start = data[:4]
    if start == Z64:
        return data
    if start not in (V64, N64):
        return None
    step = 2 if start == V64 else 4
    data = data[:len(data) - len(data) % step]
    out = bytearray(len(data))
    for offset in range(step):
        out[offset::step] = data[step - 1 - offset::step]
    return bytes(out)


def read(path: Path) -> bytes | None:
    """The ROM in ``path``, a ``.zip`` with one in it too, in ``.z64`` order. ``None`` when there is none."""
    path = Path(path)
    try:
        if path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as packed:
                inside = [i for i in packed.infolist() if Path(i.filename).suffix.lower() in ENDINGS and i.file_size <= LARGEST]
                return normalise(packed.read(inside[0])) if inside else None
        if not SMALLEST <= path.stat().st_size <= LARGEST:
            return None
        return normalise(path.read_bytes())
    except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError):
        return None


def sums(data: bytes) -> tuple[str, str]:
    return hashlib.sha1(data).hexdigest(), hashlib.md5(data).hexdigest()


def check(port: Port, data: bytes, found: tuple[str, str] | None = None) -> str:
    """What ``data`` is to ``port``: the name of the version it takes, or ``""`` for any other."""
    for digest in found or sums(data):
        if digest in port.sums:
            return port.sums[digest]
    if port.header is not None:
        name, country = port.header
        if data[0x20:0x34].decode("ascii", "replace").startswith(name) and data[0x3E:0x3F] == country.encode():
            return country
    return ""


def what_is(data: bytes) -> list[Port]:
    """Every port that takes this ROM."""
    found = sums(data)
    return [port for port in PORTS if check(port, data, found)]


def search(folder: Path, stop=lambda: False) -> dict[str, Path]:
    """``{port's key: the file}`` for every game in ``folder`` that a port takes."""
    out: dict[str, Path] = {}
    waiting = [(Path(folder), 0)]
    while waiting and not stop():
        here, depth = waiting.pop()
        try:
            entries = sorted(here.iterdir())
        except OSError:
            continue
        for path in entries:
            if stop():
                break
            if path.is_dir():
                if depth < DEEP and not path.is_symlink() and not path.name.startswith("."):
                    waiting.append((path, depth + 1))
            elif path.suffix.lower() in (*ENDINGS, ".zip"):
                data = read(path)
                if data is not None:
                    for port in what_is(data):
                        out.setdefault(port.key, path)
    return out
