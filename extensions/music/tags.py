"""What a file with music in it says about itself: MP3, FLAC, Ogg, Opus, M4A and WAV. Read here, so that nothing has to be installed for it."""

from __future__ import annotations

import base64
import re
import struct
from dataclasses import dataclass
from pathlib import Path

KINDS = {".mp3", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".m4b", ".mp4", ".aac", ".wav", ".wma", ".aif", ".aiff", ".ape", ".wv", ".mka"}


@dataclass
class Tags:
    title: str = ""
    artist: str = ""
    album: str = ""
    albumartist: str = ""
    track: int = 0
    disc: int = 0
    year: str = ""
    seconds: float = 0.0
    pictured: bool = False


#: What each kind of file calls the same thing.
_ID3 = {"TIT2": "title", "TT2": "title", "TPE1": "artist", "TP1": "artist", "TALB": "album", "TAL": "album", "TPE2": "albumartist", "TP2": "albumartist", "TRCK": "track", "TRK": "track",
        "TPOS": "disc", "TPA": "disc", "TDRC": "year", "TYER": "year", "TYE": "year", "TDRL": "year"}
_VORBIS = {"title": "title", "artist": "artist", "album": "album", "albumartist": "albumartist", "album artist": "albumartist", "tracknumber": "track", "discnumber": "disc", "date": "year", "year": "year"}
_MP4 = {b"\xa9nam": "title", b"\xa9ART": "artist", b"\xa9alb": "album", b"aART": "albumartist", b"trkn": "track", b"disk": "disc", b"\xa9day": "year"}


def _put(tags: Tags, name: str, value) -> None:
    value = str(value).strip().strip("\0")
    if not value or getattr(tags, name) and name != "artist":
        return
    if name in ("track", "disc"):
        found = re.match(r"\d+", value)
        setattr(tags, name, int(found[0]) if found else 0)
    elif name == "year":
        found = re.search(r"\d{4}", value)
        tags.year = found[0] if found else ""
    elif name == "artist" and tags.artist:
        if value not in tags.artist.split(", "):
            tags.artist += f", {value}"
    else:
        setattr(tags, name, value)


# ── MP3 ──────────────────────────────────────────────────────────────────────
def _syncsafe(b: bytes) -> int:
    return b[0] << 21 | b[1] << 14 | b[2] << 7 | b[3]


def _id3_frames(f, start: int = 0):
    """``(name, what is in it)`` for each frame, and at the end where the sound begins as ``("", position)``."""
    f.seek(start)
    head = f.read(10)
    if len(head) < 10 or head[:3] != b"ID3":
        yield "", start
        return
    version, flags, size = head[3], head[5], _syncsafe(head[6:10])
    data = f.read(size)
    if flags & 0x80 and version < 4:
        data = data.replace(b"\xff\x00", b"\xff")
    at = 0
    if flags & 0x40 and version >= 3 and len(data) >= 4:
        at = _syncsafe(data[:4]) if version == 4 else struct.unpack(">I", data[:4])[0] + 4
    long = 10 if version >= 3 else 6
    while at + long <= len(data):
        if version >= 3:
            name, much = data[at:at + 4], data[at + 4:at + 8]
            size_ = _syncsafe(much) if version == 4 else struct.unpack(">I", much)[0]
            if version == 4 and any(b & 0x80 for b in much):     # written by one that did not know the rule
                size_ = struct.unpack(">I", much)[0]
            marks = data[at + 9]
        else:
            name, size_, marks = data[at:at + 3], int.from_bytes(data[at + 3:at + 6], "big"), 0
        if not name.strip(b"\0") or size_ <= 0:
            break
        inner = data[at + long:at + long + size_]
        if version == 4 and marks & 0x02:
            inner = inner.replace(b"\xff\x00", b"\xff")
        if version == 4 and marks & 0x01:
            inner = inner[4:]
        yield name.decode("latin-1"), inner
        at += long + size_
    yield "", start + 10 + size + (10 if flags & 0x10 else 0)


def _words(data: bytes) -> list[str]:
    if not data:
        return []
    kind, rest = data[0], data[1:]
    try:
        text = rest.decode({0: "latin-1", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}.get(kind, "latin-1"), "replace")
    except (UnicodeError, LookupError):
        return []
    return [w.lstrip("\ufeff").strip() for w in text.split("\0") if w.strip("\0\ufeff ")]


def _picture_of(data: bytes) -> bytes | None:
    """What is in an APIC or a PIC frame, without what is said about it."""
    for sign in (b"\xff\xd8\xff", b"\x89PNG\r\n", b"RIFF", b"GIF8"):
        at = data.find(sign, 0, 1200)
        if at > 0:
            return data[at:]
    return None


_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}
_BITS = {(1, 1): (32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448), (1, 2): (32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),
         (1, 3): (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320), (2, 1): (32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256),
         (2, 2): (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160), (2, 3): (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)}


def _mp3_length(f, start: int, end: int) -> float:
    f.seek(start)
    data = f.read(65536)
    at = 0
    while (at := data.find(b"\xff", at)) >= 0 and at + 4 <= len(data):
        b1, b2, b3 = data[at + 1], data[at + 2], data[at + 3]
        version, layer, bits, rate = b1 >> 3 & 3, 4 - (b1 >> 1 & 3), b2 >> 4, b2 >> 2 & 3
        if b1 & 0xE0 != 0xE0 or version == 1 or layer == 4 or bits in (0, 15) or rate == 3:
            at += 1
            continue
        hertz, kbit = _RATES[version][rate], _BITS[(1 if version == 3 else 2, layer)][bits - 1]
        samples = 384 if layer == 1 else 1152 if layer == 2 or version == 3 else 576
        size = (12 * kbit * 1000 // hertz + (b2 >> 1 & 1)) * 4 if layer == 1 else samples // 8 * kbit * 1000 // hertz + (b2 >> 1 & 1)
        follows = data[at + size:at + size + 2]
        if len(follows) == 2 and (follows[0] != 0xFF or follows[1] & 0xE0 != 0xE0):
            at += 1                                      # it only looked like one
            continue
        side = (32 if b3 >> 6 != 3 else 17) if version == 3 else (17 if b3 >> 6 != 3 else 9)
        info = at + 4 + side
        if data[info:info + 4] in (b"Xing", b"Info") and data[info + 7] & 1:
            return struct.unpack(">I", data[info + 8:info + 12])[0] * samples / hertz
        if data[at + 36:at + 40] == b"VBRI":
            return struct.unpack(">I", data[at + 50:at + 54])[0] * samples / hertz
        return (end - start - at) * 8 / (kbit * 1000)
    return 0.0


def _mp3(f, size: int, tags: Tags, want: bool) -> bytes | None:
    start, front = 0, None
    for name, data in _id3_frames(f):
        if name == "":
            start = data
        elif name in ("APIC", "PIC"):
            tags.pictured = True
            if want and front is None:
                front = _picture_of(data)
        elif name in _ID3:
            for word in _words(data) if _ID3[name] == "artist" else _words(data)[:1]:
                _put(tags, _ID3[name], word)
    if want:
        return front
    end = size
    if size > 128:
        f.seek(size - 128)
        last = f.read(128)
        if last[:3] == b"TAG":
            end -= 128
            for name, (a, b) in {"title": (3, 33), "artist": (33, 63), "album": (63, 93), "year": (93, 97)}.items():
                if not getattr(tags, name):
                    _put(tags, name, last[a:b].split(b"\0")[0].decode("latin-1"))
            if last[125] == 0 and last[126] and not tags.track:
                tags.track = last[126]
    tags.seconds = _mp3_length(f, start, end)
    return None


# ── FLAC, Vorbis and Opus ────────────────────────────────────────────────────
def _comments(data: bytes, tags: Tags, want: bool) -> bytes | None:
    picture, at = None, 4 + struct.unpack("<I", data[:4])[0]
    for _ in range(struct.unpack("<I", data[at:at + 4])[0]):
        if at + 8 > len(data):
            break
        long = struct.unpack("<I", data[at + 4:at + 8])[0]
        name, _eq, value = data[at + 8:at + 8 + long].partition(b"=")
        at += 4 + long
        key = name.decode("utf-8", "replace").lower()
        if key == "metadata_block_picture":
            tags.pictured = True
            if want and picture is None:
                picture = _flac_picture(base64.b64decode(value + b"=" * (-len(value) % 4)))
        elif key in _VORBIS:
            _put(tags, _VORBIS[key], value.decode("utf-8", "replace"))
    return picture


def _flac_picture(data: bytes) -> bytes | None:
    at = 4
    for _ in range(2):                                   # what kind it is, and what is said about it
        at += 4 + struct.unpack(">I", data[at:at + 4])[0]
    at += 16
    return data[at + 4:at + 4 + struct.unpack(">I", data[at:at + 4])[0]] or None


def _flac(f, tags: Tags, want: bool) -> bytes | None:
    picture = None
    while True:
        head = f.read(4)
        if len(head) < 4:
            break
        kind, long = head[0] & 0x7F, int.from_bytes(head[1:], "big")
        if kind == 0:
            data = f.read(long)
            packed = int.from_bytes(data[10:18], "big")
            hertz, samples = packed >> 44, packed & 0xFFFFFFFFF
            tags.seconds = samples / hertz if hertz else 0.0
        elif kind == 4:
            picture = _comments(f.read(long), tags, want) or picture
        elif kind == 6:
            tags.pictured = True
            data = f.read(long) if want and picture is None else f.seek(long, 1) and None
            picture = picture or (_flac_picture(data) if data else None)
        else:
            f.seek(long, 1)
        if head[0] & 0x80:
            break
    return picture


def _ogg(f, size: int, tags: Tags, want: bool) -> bytes | None:
    f.seek(0)
    packets, part, serial, hertz, skip = [], b"", None, 48000, 0
    while len(packets) < 2:                              # the first says what it is, and the second has the words
        head = f.read(27)
        if len(head) < 27 or head[:4] != b"OggS":
            return None
        sizes = f.read(head[26])
        body = f.read(sum(sizes))
        if serial is None:
            serial = head[14:18]
        if head[14:18] != serial:
            continue
        at = 0
        for one in sizes:
            part += body[at:at + one]
            at += one
            if one < 255:
                packets.append(part)
                part = b""
    first, second = packets[0], packets[1]
    if first[:8] == b"OpusHead":
        skip, words = struct.unpack("<H", first[10:12])[0], second[8:]
    elif first[1:7] == b"vorbis":
        hertz, words = struct.unpack("<I", first[12:16])[0], second[7:]
    elif first[1:5] == b"FLAC":
        hertz, words = int.from_bytes(first[27:30], "big") >> 4, second[4:]
    else:
        return None
    picture = _comments(words, tags, want)
    if not want:
        f.seek(max(0, size - 65536))
        tail = f.read()
        at = tail.rfind(b"OggS")
        while at >= 0 and tail[at + 14:at + 18] != serial:
            at = tail.rfind(b"OggS", 0, at)
        if at >= 0 and hertz:
            tags.seconds = max(0, struct.unpack("<q", tail[at + 6:at + 14])[0] - skip) / hertz
    return picture


# ── MP4 ──────────────────────────────────────────────────────────────────────
def _atoms(f, end: int):
    while f.tell() + 8 <= end:
        at = f.tell()
        long, name = struct.unpack(">I4s", f.read(8))
        head = 8
        if long == 1:
            long, head = struct.unpack(">Q", f.read(8))[0], 16
        elif long == 0:
            long = end - at
        if long < head:
            return
        yield name, at + head, at + long
        f.seek(at + long)


def _mp4(f, size: int, tags: Tags, want: bool) -> bytes | None:
    f.seek(0)
    picture = None
    for name, start, end in _atoms(f, size):
        if name != b"moov":
            continue
        f.seek(start)
        for inner, a, b in _atoms(f, end):
            f.seek(a)
            if inner == b"mvhd":
                data = f.read(32)
                scale, long = struct.unpack(">IQ", data[20:32]) if data[0] == 1 else struct.unpack(">II", data[12:20])
                tags.seconds = long / scale if scale else 0.0
            elif inner == b"udta":
                for meta, c, d in _atoms(f, b):
                    if meta != b"meta":
                        continue
                    f.seek(c + 4)
                    for ilst, e, g in _atoms(f, d):
                        if ilst != b"ilst":
                            continue
                        f.seek(e)
                        for key, h, i in _atoms(f, g):
                            if key == b"covr":
                                tags.pictured = True
                            if key not in _MP4 and not (key == b"covr" and want):
                                continue
                            f.seek(h)
                            data = f.read(i - h)[16:]
                            if key == b"covr":
                                picture = picture or data
                            elif key in (b"trkn", b"disk"):
                                _put(tags, _MP4[key], int.from_bytes(data[2:4], "big"))
                            else:
                                _put(tags, _MP4[key], data.decode("utf-8", "replace"))
    return picture


def _wav(f, size: int, tags: Tags) -> None:
    f.seek(12)
    rate = 0
    while f.tell() + 8 <= size:
        name, long = struct.unpack("<4sI", f.read(8))
        at = f.tell()
        if name == b"fmt ":
            rate = struct.unpack("<I", f.read(16)[8:12])[0]
        elif name == b"data" and rate:
            tags.seconds = min(long, size - at) / rate
        f.seek(at + long + long % 2)


# ── all of them ──────────────────────────────────────────────────────────────
def _read(path: Path, want: bool) -> tuple[Tags, bytes | None]:
    tags, picture = Tags(), None
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            head = f.read(12)
            f.seek(4)
            if head[:4] == b"fLaC":
                picture = _flac(f, tags, want)
            elif head[:4] == b"OggS":
                picture = _ogg(f, size, tags, want)
            elif head[4:8] == b"ftyp":
                picture = _mp4(f, size, tags, want)
            elif head[:4] == b"RIFF":
                _wav(f, size, tags)
            elif head[:3] == b"ID3" or head[:1] == b"\xff" or path.suffix.lower() == ".mp3":
                picture = _mp3(f, size, tags, want)
    except (OSError, struct.error, ValueError, IndexError, KeyError):
        pass                                             # a broken file still has a name
    return tags, picture


def read(path) -> Tags:
    """What it says about itself. What it does not say comes from its name."""
    path = Path(path)
    tags, _picture = _read(path, False)
    if not tags.title:
        name = path.stem.replace("_", " ").strip()
        found = re.match(r"^(\d{1,3})(?:[.\-)\s]+)(.+)$", name)
        if found:
            tags.track, name = tags.track or int(found[1]), found[2].strip()
        by, dash, title = name.partition(" - ")
        if dash and not tags.artist:
            tags.artist, name = by.strip(), title.strip()
        tags.title = name or path.name
    return tags


def picture(path) -> bytes | None:
    """The cover that is in the file."""
    return _read(Path(path), True)[1]


__all__ = ["KINDS", "Tags", "picture", "read"]
