"""Valve's binary KeyValues, which is how Steam writes its stats cache.

Steam keeps two files per game under ``appcache/stats``: the schema (what the
achievements *are*) and the user's stats (which of them are unlocked). Both are
binary KeyValues — the same tree-of-typed-values format as a ``.vdf``, written
as bytes rather than text.

The format is simple enough to read in forty lines: a type byte, a
NUL-terminated key, then a value whose length the type decides. ``0x00`` opens
a nested object and ``0x08`` closes one.

This is a reader only. Nothing here writes a byte back to Steam — unlocking an
achievement goes through Steam's own library, in ``unlock.py``, because Steam
holds these files in memory and would overwrite anything written underneath it.
"""

from __future__ import annotations

import struct
from pathlib import Path

NONE, STRING, INT32, FLOAT32, POINTER, WIDESTRING, COLOR, UINT64, END = range(9)

#: How deep a tree may nest before we assume the file is not what we think.
#: Steam's own are three or four deep; a malformed file can otherwise recurse
#: until Python gives up, and that should not take the launcher with it.
MAX_DEPTH = 32


class BinaryVdfError(Exception):
    """The file is not binary KeyValues, or is truncated."""


def _cstring(buf: bytes, index: int) -> tuple[str, int]:
    end = buf.find(b"\0", index)
    if end < 0:
        raise BinaryVdfError("a key or string runs off the end of the file")
    return buf[index:end].decode("utf-8", "replace"), end + 1


def parse(buf: bytes, index: int = 0, depth: int = 0) -> tuple[dict, int]:
    """Read one object, returning it and where it ended."""
    if depth > MAX_DEPTH:
        raise BinaryVdfError("nested deeper than any real Steam file")
    out: dict = {}
    size = len(buf)
    while index < size:
        kind = buf[index]
        index += 1
        if kind == END:
            return out, index
        key, index = _cstring(buf, index)
        if kind == NONE:
            out[key], index = parse(buf, index, depth + 1)
        elif kind == STRING:
            out[key], index = _cstring(buf, index)
        elif kind in (INT32, COLOR, POINTER):
            out[key] = struct.unpack_from("<i", buf, index)[0]
            index += 4
        elif kind == FLOAT32:
            out[key] = struct.unpack_from("<f", buf, index)[0]
            index += 4
        elif kind == UINT64:
            out[key] = struct.unpack_from("<Q", buf, index)[0]
            index += 8
        elif kind == WIDESTRING:
            raise BinaryVdfError("wide strings are not used by Steam's stats files")
        else:
            raise BinaryVdfError(f"unknown value type {kind} at byte {index - 1}")
    return out, index


def load(path: Path) -> dict:
    """Read a binary KeyValues file. Raises :class:`BinaryVdfError` if it is not one."""
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise BinaryVdfError(str(exc)) from exc
    if not data:
        raise BinaryVdfError("the file is empty")
    try:
        return parse(data)[0]
    except (struct.error, IndexError) as exc:
        raise BinaryVdfError(f"the file is truncated: {exc}") from exc


def load_quietly(path: Path) -> dict | None:
    """:func:`load`, or ``None``. Steam rewrites these files while it runs."""
    try:
        return load(path)
    except BinaryVdfError:
        return None
