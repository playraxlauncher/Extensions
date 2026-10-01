"""A Wine prefix's registry, edited as the files it is kept in.

Copied verbatim from ``extensions/migoto_mods/winereg.py`` for the terminal
launchers beside this file. It imports nothing of Playrax, so there was nothing
to change; if the extension's copy changes, copy it again.

A prefix keeps its registry in ``user.reg`` and ``system.reg`` – plain text,
one section per key, written by wineserver when it shuts down. Editing them
directly is how every Wine wrapper has always set a DLL override, and it costs
nothing: no Wine process to start, no wineserver to wait for.

The catch is that a *running* wineserver holds the registry in memory and
writes it back over the file when it exits, so an edit made while the game is
running can be lost. Everything here is therefore written before the game
starts and is idempotent, so a lost write is corrected by the next one.

Nothing here raises: a prefix that cannot be read is one with nothing to say,
and every caller has something sensible to do about that.

**This copy diverges from the extension's.** The extension matches a key by its
literal section name, which means every write under ``CurrentControlSet`` — the
DLL search order among them — lands in a section Wine resolves to nothing and
throws away. :func:`resolve` maps those to the control set the prefix really
uses. See the note on :data:`_CURRENT`.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
import time
from pathlib import Path

log = logging.getLogger(__name__)

DLL_OVERRIDES = "Software\\Wine\\DllOverrides"

_SECTION = re.compile(r"^\[(.*)\](?:\s+\d+)?\s*$")

#: Windows exposes the live control set as ``CurrentControlSet``, but that is a
#: registry *link*: what the prefix actually stores is ``ControlSet001`` (or
#: whichever number ``System\Select\Current`` names). Writing the literal
#: ``CurrentControlSet`` path into the file adds a section that resolves to
#: nothing and that wineserver discards on its next write, so a value set that
#: way silently never takes effect. Every key under it is therefore resolved to
#: the real control set before anything is read or written.
_CURRENT = "System\\CurrentControlSet"
_SELECT = "System\\Select"


def control_set(prefix: Path) -> str:
    """The control set this prefix is actually using, e.g. ``ControlSet001``."""
    current = values(prefix, _SELECT, registry="system.reg").get("Current", "")
    found = re.search(r"dword:([0-9a-fA-F]+)", current or "")
    number = int(found.group(1), 16) if found else 1
    return f"ControlSet{number or 1:03d}"


def resolve(prefix: Path, key: str) -> str:
    """``key`` with ``CurrentControlSet`` replaced by the set it stands for."""
    if not key.lower().startswith(_CURRENT.lower()):
        return key
    return f"System\\{control_set(Path(prefix))}{key[len(_CURRENT):]}"


def _escape(key: str) -> str:
    """A key path as a .reg section name: every backslash doubled."""
    return key.replace("\\", "\\\\")


def _read(path: Path) -> list[str] | None:
    try:
        with open(path, encoding="utf-8", errors="replace", newline="") as f:
            return f.read().splitlines(keepends=True)
    except OSError as exc:
        log.debug("%s could not be read: %s", path, exc)
        return None


def _write(path: Path, lines: list[str]) -> bool:
    """Replace the file in one step, so a crash cannot leave half a registry."""
    try:
        handle, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as f:
            f.writelines(lines)
        os.replace(tmp, path)
        return True
    except OSError as exc:
        log.warning("%s could not be written: %s", path, exc)
        return False


def _section_bounds(lines: list[str], key: str) -> tuple[int, int] | None:
    """Where ``key``'s values start and end, or ``None`` if it is not there."""
    wanted = _escape(key).lower()
    start = None
    for index, raw in enumerate(lines):
        found = _SECTION.match(raw.rstrip("\r\n"))
        if not found:
            continue
        if start is not None:
            return start, index
        if found.group(1).lower() == wanted:
            start = index + 1
    return (start, len(lines)) if start is not None else None


def values(prefix: Path, key: str, *, registry: str = "user.reg") -> dict[str, str]:
    """Every ``"name"=value`` under ``key``, exactly as the file spells them."""
    lines = _read(Path(prefix) / registry)
    if lines is None:
        return {}
    # Not resolve(): that reads System\Select through this function, and the
    # one key that must never recurse is the one naming the control set.
    if key.lower().startswith(_CURRENT.lower()):
        key = resolve(prefix, key)
    bounds = _section_bounds(lines, key)
    if bounds is None:
        return {}
    out: dict[str, str] = {}
    for raw in lines[bounds[0]:bounds[1]]:
        line = raw.strip()
        if line.startswith('"') and '"=' in line:
            name, _, value = line.partition("=")
            out[name.strip('"')] = value
    return out


def set_values(prefix: Path, key: str, wanted: dict[str, str], *,
               registry: str = "user.reg") -> list[str]:
    """Give each name its value, adding the key or the name when missing.

    ``wanted`` holds values as .reg writes them – ``'"native,builtin"'`` for a
    string, ``'dword:0000003c'`` for a number. Returns the names it changed, so
    a caller can say what it did and stay quiet when there was nothing to do.
    """
    prefix, path = Path(prefix), Path(prefix) / registry
    key = resolve(prefix, key)
    lines = _read(path)
    if lines is None:
        return []
    bounds = _section_bounds(lines, key)
    changed: list[str] = []

    if bounds is None:
        missing = {name: value for name, value in wanted.items()}
        if not missing:
            return []
        block = [f"\n[{_escape(key)}] {int(time.time())}\n"]
        block += [f'"{name}"={value}\n' for name, value in missing.items()]
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        return list(missing) if _write(path, lines + block) else []

    start, end = bounds
    seen: set[str] = set()
    for index in range(start, end):
        line = lines[index].strip()
        if not (line.startswith('"') and '"=' in line):
            continue
        name = line.partition("=")[0].strip('"')
        if name not in wanted:
            continue
        seen.add(name)
        if line != f'"{name}"={wanted[name]}':
            lines[index] = f'"{name}"={wanted[name]}\n'
            changed.append(name)

    added = [name for name in wanted if name not in seen]
    if added:
        # After the key's last value, before whatever blank line follows it.
        at = end
        while at > start and not lines[at - 1].strip():
            at -= 1
        for offset, name in enumerate(added):
            lines.insert(at + offset, f'"{name}"={wanted[name]}\n')
        changed += added

    if not changed:
        return []
    return changed if _write(path, lines) else []


def set_dll_overrides(prefix: Path, overrides: dict[str, str]) -> list[str]:
    """``{"d3d11": "native,builtin"}`` – which DLL Wine loads for a name."""
    return set_values(prefix, DLL_OVERRIDES,
                      {name: f'"{value}"' for name, value in overrides.items()})


def dll_overrides(prefix: Path) -> dict[str, str]:
    return {name: value.strip('"') for name, value in values(prefix, DLL_OVERRIDES).items()}


def set_dword(prefix: Path, key: str, name: str, value: int, *,
              registry: str = "system.reg") -> list[str]:
    return set_values(prefix, key, {name: f"dword:{value:08x}"}, registry=registry)
