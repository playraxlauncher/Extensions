"""Lossless NBT reading/writing (level.dat, servers.dat).

Values keep their tag type: a compound is ``{name: (tag_type, value)}``, a list
is ``(element_type, [values])``. Writing back what was read reproduces the
file exactly, so editing one field never damages the rest.
"""

from __future__ import annotations

import gzip
import io
import struct
from pathlib import Path
from typing import Any, BinaryIO

END, BYTE, SHORT, INT, LONG, FLOAT, DOUBLE, BYTE_ARRAY, STRING, LIST, COMPOUND, INT_ARRAY, LONG_ARRAY = range(13)
_FMT = {BYTE: ">b", SHORT: ">h", INT: ">i", LONG: ">q", FLOAT: ">f", DOUBLE: ">d"}


def _read_str(f: BinaryIO) -> str:
    (n,) = struct.unpack(">H", f.read(2))
    return f.read(n).decode("utf-8", "replace")


def _write_str(f: BinaryIO, s: str) -> None:
    data = s.encode("utf-8")
    f.write(struct.pack(">H", len(data)))
    f.write(data)


def _read(f: BinaryIO, t: int) -> Any:
    if t in _FMT:
        fmt = _FMT[t]
        return struct.unpack(fmt, f.read(struct.calcsize(fmt)))[0]
    if t == BYTE_ARRAY:
        (n,) = struct.unpack(">i", f.read(4))
        return f.read(n)
    if t == STRING:
        return _read_str(f)
    if t == LIST:
        (et,) = struct.unpack(">b", f.read(1))
        (n,) = struct.unpack(">i", f.read(4))
        return (et, [_read(f, et) for _ in range(n)])
    if t == COMPOUND:
        out: dict[str, tuple[int, Any]] = {}
        while True:
            (ct,) = struct.unpack(">b", f.read(1))
            if ct == END:
                return out
            name = _read_str(f)
            out[name] = (ct, _read(f, ct))
    if t == INT_ARRAY:
        (n,) = struct.unpack(">i", f.read(4))
        return list(struct.unpack(f">{n}i", f.read(4 * n)))
    if t == LONG_ARRAY:
        (n,) = struct.unpack(">i", f.read(4))
        return list(struct.unpack(f">{n}q", f.read(8 * n)))
    raise ValueError(f"unknown NBT tag {t}")


def _write(f: BinaryIO, t: int, v: Any) -> None:
    if t in _FMT:
        f.write(struct.pack(_FMT[t], v))
    elif t == BYTE_ARRAY:
        f.write(struct.pack(">i", len(v)))
        f.write(bytes(v))
    elif t == STRING:
        _write_str(f, v)
    elif t == LIST:
        et, items = v
        f.write(struct.pack(">b", et if items else (et or END)))
        f.write(struct.pack(">i", len(items)))
        for item in items:
            _write(f, et, item)
    elif t == COMPOUND:
        for name, (ct, cv) in v.items():
            f.write(struct.pack(">b", ct))
            _write_str(f, name)
            _write(f, ct, cv)
        f.write(struct.pack(">b", END))
    elif t == INT_ARRAY:
        f.write(struct.pack(">i", len(v)))
        f.write(struct.pack(f">{len(v)}i", *v))
    elif t == LONG_ARRAY:
        f.write(struct.pack(">i", len(v)))
        f.write(struct.pack(f">{len(v)}q", *v))
    else:
        raise ValueError(f"unknown NBT tag {t}")


def load(path: Path) -> tuple[str, dict, bool]:
    """``(root name, root compound, was gzipped)``."""
    raw = Path(path).read_bytes()
    gz = raw[:2] == b"\x1f\x8b"
    data = gzip.decompress(raw) if gz else raw
    f = io.BytesIO(data)
    (t,) = struct.unpack(">b", f.read(1))
    if t != COMPOUND:
        raise ValueError("NBT root is not a compound")
    name = _read_str(f)
    return name, _read(f, COMPOUND), gz


def save(path: Path, name: str, root: dict, gz: bool) -> None:
    f = io.BytesIO()
    f.write(struct.pack(">b", COMPOUND))
    _write_str(f, name)
    _write(f, COMPOUND, root)
    data = f.getvalue()
    tmp = Path(str(path) + ".tmp")
    tmp.write_bytes(gzip.compress(data) if gz else data)
    tmp.replace(path)


def value(compound: dict, *keys: str, default: Any = None) -> Any:
    cur: Any = compound
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k][1]
    return cur


# ── worlds ───────────────────────────────────────────────────────────────────
def world_info(world_dir: Path) -> dict:
    try:
        _, root, _ = load(world_dir / "level.dat")
    except (OSError, ValueError, EOFError, struct.error):
        return {}
    data = value(root, "Data", default={}) or {}
    seed = value(data, "WorldGenSettings", "seed")
    if seed is None:
        seed = value(data, "RandomSeed")
    if seed is None:      # 26.x keeps it in its own file
        try:
            _, gen, _ = load(world_dir / "data" / "minecraft" / "world_gen_settings.dat")
            seed = value(gen, "data", "seed")
        except (OSError, ValueError, EOFError, struct.error):
            pass
    mode = value(data, "GameType")
    hardcore = value(data, "hardcore")
    return {"name": value(data, "LevelName", default=world_dir.name), "seed": seed,
            "mode": {0: "Survival", 1: "Creative", 2: "Adventure", 3: "Spectator"}.get(mode, ""),
            "hardcore": bool(hardcore), "last_played": (value(data, "LastPlayed", default=0) or 0) / 1000,
            "version": value(data, "Version", "Name", default="")}


def rename_world(world_dir: Path, new_name: str) -> None:
    path = world_dir / "level.dat"
    name, root, gz = load(path)
    data = root["Data"][1]
    data["LevelName"] = (STRING, new_name)
    save(path, name, root, gz)


# ── servers.dat ──────────────────────────────────────────────────────────────
def read_servers(path: Path) -> list[dict]:
    if not path.exists():
        return []
    try:
        _, root, _ = load(path)
    except (OSError, ValueError, EOFError, struct.error):
        return []
    out = []
    for s in value(root, "servers", default=(COMPOUND, []))[1]:
        entry = {k: v for k, (_, v) in s.items()}
        entry["_raw"] = s
        out.append(entry)
    return out


def write_servers(path: Path, servers: list[dict]) -> None:
    items = []
    for s in servers:
        raw = dict(s.get("_raw") or {})
        raw["name"] = (STRING, str(s.get("name", "")))
        raw["ip"] = (STRING, str(s.get("ip", "")))
        if s.get("icon"):
            raw["icon"] = (STRING, s["icon"])
        if "acceptTextures" in s:
            raw["acceptTextures"] = (BYTE, int(bool(s["acceptTextures"])))
        items.append(raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    save(path, "", {"servers": (LIST, (COMPOUND, items))}, gz=False)
