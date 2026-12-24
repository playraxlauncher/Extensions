"""Names, facts and pictures of games, from what the libretro project keeps for everybody.

Pictures are in a repository for each system, by the name the No-Intro and
Redump lists have for a game, which is what well kept files are called. Facts
are in small text files of the same names. Both are fetched for a system the
first time it has a game, and kept for a month.

A file with a name of somebody's own is told by what is in it: a cartridge by
its checksum, a disc by the number the maker gave it.
"""

from __future__ import annotations

import re
import threading
import time
import zipfile
import zlib
from collections import OrderedDict
from pathlib import Path
from urllib.parse import quote

import requests

from playrax.api import read_json, write_json
from playrax.api.run import UA

TREE = "https://api.github.com/repos/libretro-thumbnails/{repo}/git/trees/{what}"
PICTURE = "https://raw.githubusercontent.com/libretro-thumbnails/{repo}/master/{path}"
DATA = "https://raw.githubusercontent.com/libretro/libretro-database/master/metadat/{kind}/{name}.dat"
#: The folders of pictures, by what Playrax calls them. The first there is, is taken.
KINDS = {"cover": ("Named_Boxarts",), "logo": ("Named_Logos",), "hero": ("Named_Snaps", "Named_Titles")}
FACTS = {"genre": "genres", "developer": "developers", "publisher": "publishers", "releaseyear": "release_year"}
MONTH = 30 * 86400
#: How long a list that could not be had is not asked for again.
LATER = 600.0
#: How many lists stay in memory. They are large, and are gone through one system at a time.
AT_ONCE = 4
#: Which copy's picture to take when there is none for the very one: what most people have first.
REGIONS = ("(world", "(usa", "(europe", "(japan, usa", "(uk", "(japan")


def picture_name(stem: str) -> str:
    """How the repositories spell a name: the signs a file name may not have are underscores."""
    return re.sub(r'[&*/:`<>?\\|"]', "_", stem)


def base(name: str) -> str:
    """A name without its brackets and signs, to tell that two mean the same game."""
    name = re.sub(r"\s*[(\[].*", "", name.lower())
    name = re.sub(r"^(.*), (the|a|an)\b", r"\2 \1", name)
    return re.sub(r"[^a-z0-9]", "", name.replace("&", "and").replace("_", " "))


class Facts:
    def __init__(self, folder: Path, log):
        self.folder, self.log = Path(folder), log
        self._loaded: OrderedDict[str, dict] = OrderedDict()
        self._not_now: dict[str, float] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def forget(self) -> None:
        """Let go of the lists in memory. They are read again when somebody asks."""
        with self._guard:
            self._loaded.clear()

    def _kept(self, name: str, make) -> dict:
        """What is in a file here, made anew when it is a month old. An old one is better than none."""
        with self._guard:
            if name in self._loaded:
                self._loaded.move_to_end(name)
                return self._loaded[name]
            lock = self._locks.setdefault(name, threading.Lock())
        with lock:                                           # several pictures are asked for at once
            with self._guard:
                if name in self._loaded:
                    return self._loaded[name]
            file = self.folder / f"{name}.json"
            found = read_json(file, None)
            old = not isinstance(found, dict) or time.time() - float(found.get("at") or 0) > MONTH
            if old and time.monotonic() > self._not_now.get(name, 0.0):
                fresh = make()
                if fresh is None:
                    self._not_now[name] = time.monotonic() + LATER
                else:
                    found = {"at": time.time(), **fresh}
                    write_json(file, found, indent=None)
            found = found if isinstance(found, dict) else {}
            if found:
                if "files" in found:
                    found["bases"] = _by_base(found["files"])
                with self._guard:
                    self._loaded[name] = found
                    while len(self._loaded) > AT_ONCE:
                        self._loaded.popitem(last=False)
            return found

    def _get(self, address: str):
        try:
            return requests.get(address, headers=UA, timeout=40)
        except requests.RequestException as exc:
            self.log.info("%s: %s", address.split("?")[0], type(exc).__name__)
            return None

    # ── pictures ─────────────────────────────────────────────────────────
    def pictures(self, art: str) -> dict:
        """``{"files": {folder: {name: 1, or 2 for one that only points at another}}, "bases": …}`` of a system."""
        repo = art.replace(" ", "_")

        def tree(what: str, into: str, files: dict) -> bool | None:
            """``True`` when all of it came, ``False`` when it is too much for one answer, ``None`` when it did not."""
            answer = self._get(TREE.format(repo=quote(repo), what=what))
            if answer is None or not answer.ok:
                return None if answer is None or answer.status_code != 404 else True
            try:
                listed = answer.json()
            except ValueError:
                return None
            for entry in listed.get("tree") or []:
                folder, _, name = (into + entry.get("path", "")).partition("/")
                if folder.startswith("Named_") and name.endswith(".png"):
                    files.setdefault(folder, {})[name[:-4]] = 2 if entry.get("mode") == "120000" else 1
            return not listed.get("truncated")

        def make():
            files: dict[str, dict] = {}
            whole = tree("master?recursive=1", "", files)
            if whole is False:
                for folder in ("Named_Boxarts", "Named_Logos", "Named_Snaps"):
                    tree(f"master:{folder}", folder + "/", files)
            return None if whole is None else {"files": files}
        return self._kept(f"pictures-{repo}", make)

    def picture(self, art: str, kind: str, stem: str) -> str:
        """The address of a picture, or ``""``."""
        if not art:
            return ""
        known = self.pictures(art)
        repo, wanted = art.replace(" ", "_"), picture_name(stem)
        if "files" not in known:
            # GitHub gives out so many lists an hour and no more. A well kept
            # file is called what its picture is called, so that is the guess.
            return PICTURE.format(repo=quote(repo), path=quote(f"{KINDS[kind][0]}/{wanted}.png")) if kind in KINDS else ""
        for folder in KINDS.get(kind, ()):
            names = (known.get("files") or {}).get(folder) or {}
            name = wanted if wanted in names else self._nearest(known, folder, stem)
            if not name:
                continue
            address = PICTURE.format(repo=quote(repo), path=quote(f"{folder}/{name}.png"))
            if names[name] == 2:                             # one that is only the name of the right one
                answer = self._get(address)
                target = answer.text.strip() if answer is not None and answer.ok and len(answer.content) < 400 else ""
                if not target.endswith(".png"):
                    continue
                address = PICTURE.format(repo=quote(repo), path=quote(f"{folder}/{target.rsplit('/', 1)[-1]}"))
            return address
        return ""

    @staticmethod
    def _nearest(known: dict, folder: str, stem: str) -> str:
        """Another copy of the same game: from another country, or another revision."""
        same = ((known.get("bases") or {}).get(folder) or {}).get(base(stem)) or []
        if not same:
            return ""
        low = stem.lower()
        mine = next((r for r in REGIONS if r in low), "")

        def rank(name: str) -> tuple:
            here = name.lower()
            unfinished = any(word in here for word in ("(beta", "(proto", "(demo", "(sample", "(pirate", "(unl", "(aftermarket"))
            return unfinished, not (mine and mine in here), next((i for i, r in enumerate(REGIONS) if r in here), 9), len(name)
        return min(same, key=rank)

    # ── what a file is ───────────────────────────────────────────────────
    def known(self, art: str, stem: str) -> bool:
        """Whether a file is called what its game is called, so that nobody has to look inside."""
        files = self.pictures(art).get("files") or {} if art else {}
        name = picture_name(stem)
        return any(name in names for names in files.values())

    def identify(self, art: str, file: Path, number: str = "") -> str:
        """The proper name of a game from what is in its file, or ``""``."""
        if not art:
            return ""
        cartridge = art not in DISCS
        if cartridge:
            marks = checksums(file)
        else:
            number = number or disc_number(file, art)
            marks = [number] if number else []
        if not marks:
            return ""
        names = self._kept(f"names-{art.replace(' ', '_')}", lambda: self._make_names(art, cartridge)).get("names") or {}
        return next((names[mark] for mark in marks if mark in names), "")

    def _make_names(self, art: str, cartridge: bool) -> dict | None:
        answer = self._get(DATA.format(kind="no-intro" if cartridge else "redump", name=quote(art)))
        if answer is None or not answer.ok and answer.status_code != 404:
            return None
        names: dict[str, str] = {}
        if answer.ok:
            answer.encoding = "utf-8"
            for block in _blocks(answer.text):
                name = re.search(r'^\s*name "([^"]*)"', block, re.M)
                found = re.findall(r"\bcrc ([0-9A-Fa-f]{8})\b", block) if cartridge else re.findall(r'serial "([^"]+)"', block)
                for mark in found if name else ():
                    mark, called = mark.upper() if cartridge else plain_number(mark), name.group(1)
                    # One number can be on the discs of several countries.
                    if mark and (mark not in names or _far(called, mark) < _far(names[mark], mark)):
                        names[mark] = called
        return {"names": names}

    # ── facts ────────────────────────────────────────────────────────────
    def about(self, art: str, stem: str) -> dict:
        """Genre, developer, publisher and year, as far as they are known."""
        if not art:
            return {}
        known = self._kept(f"facts-{art.replace(' ', '_')}", lambda: self._make_facts(art))
        entry = (known.get("games") or {}).get(base(stem)) or {}
        out: dict = {}
        for kind, name in FACTS.items():
            value = entry.get(kind)
            if value and kind == "releaseyear":
                out[name] = int(value)
            elif value:
                out[name] = [part.strip() for part in re.split(r"\s*/\s*", value) if part.strip()]
        return out

    def _make_facts(self, art: str) -> dict | None:
        games: dict[str, dict] = {}
        reached = False
        for kind in FACTS:
            answer = self._get(DATA.format(kind=kind, name=quote(art)))
            if answer is None:
                continue
            reached = True
            if answer.ok:
                answer.encoding = "utf-8"
                for name, value in facts_in(answer.text, kind):
                    games.setdefault(base(name), {}).setdefault(kind, value)
        return {"games": games} if reached else None

    # ── arcade ───────────────────────────────────────────────────────────
    def arcade(self, short: str) -> tuple[str, dict, str] | None:
        """``(name, facts, whose pictures)`` for the short name an arcade file has: ``sf2``."""
        for kind, art in (("fbneo-split", "FBNeo - Arcade Games"), ("mame", "MAME")):
            found = self._kept(f"arcade-{kind}", lambda k=kind, a=art: self._make_arcade(k, a)).get("games") or {}
            if short in found:
                name, year, maker = found[short]
                return name, {**({"release_year": year} if year else {}), **({"publishers": [maker]} if maker else {})}, art
        return None

    def _make_arcade(self, kind: str, name: str) -> dict | None:
        answer = self._get(DATA.format(kind=kind, name=quote(name)))
        if answer is None or not answer.ok:
            return None
        answer.encoding = "utf-8"
        return {"games": arcade_in(answer.text)}


def _by_base(files: dict) -> dict:
    out: dict[str, dict] = {}
    for folder, names in files.items():
        mine = out.setdefault(folder, {})
        for name in names:
            mine.setdefault(base(name), []).append(name)
    return out


# ── looking inside ───────────────────────────────────────────────────────────
DISCS = {"Sony - PlayStation", "Sony - PlayStation 2", "Sony - PlayStation 3", "Sony - PlayStation Portable", "Nintendo - GameCube", "Nintendo - Wii"}
#: A cartridge is never larger. What is, is not worth the time to read.
LARGEST = 600 << 20


def checksums(file: Path) -> list[str]:
    """The checksums a cartridge may be listed under: as it is, and without what copiers put in front."""
    try:
        if file.suffix.lower() == ".zip":
            with zipfile.ZipFile(file) as archive:
                inside = [i for i in archive.infolist() if not i.is_dir()]
            return [f"{max(inside, key=lambda i: i.file_size).CRC:08X}"] if inside else []
        size = file.stat().st_size
        if not file.is_file() or size > LARGEST:
            return []
        with open(file, "rb") as f:
            head = f.read(512)
            skip = 16 if head[:4] == b"NES\x1a" else 512 if size % 1024 == 512 else 0
            swapped = head[:4] == b"\x37\x80\x40\x12"          # a Nintendo 64 one, with every two bytes the other way round
            whole, rest = zlib.crc32(head), zlib.crc32(head[skip:]) if skip else 0
            turned = zlib.crc32(_turned(head)) if swapped else 0
            while chunk := f.read(1 << 20):
                whole = zlib.crc32(chunk, whole)
                if skip:
                    rest = zlib.crc32(chunk, rest)
                if swapped:
                    turned = zlib.crc32(_turned(chunk), turned)
        return [f"{n:08X}" for n in (whole, *([rest] if skip else []), *([turned] if swapped else []))]
    except (OSError, zipfile.BadZipFile, ValueError):
        return []


def _turned(data: bytes) -> bytes:
    out = bytearray(data[:len(data) & ~1])
    out[0::2], out[1::2] = data[1:len(out):2], data[0:len(out):2]
    return bytes(out)


def _far(name: str, mark: str) -> int:
    """How far from home a name is for a number: the consoles of Nintendo have the country as its last letter."""
    home = {"E": "(usa", "P": "(europe", "J": "(japan", "K": "(korea"}.get(mark[3]) if len(mark) == 4 else None
    low = name.lower()
    return 0 if home and home in low else 1 + next((i for i, r in enumerate(REGIONS) if r in low), len(REGIONS))


def plain_number(number: str) -> str:
    """``SLUS_203.12`` and ``SLUS-20312`` are one number; of ``DL-DOL-GM8E-USA`` the console knows ``GM8E``."""
    parts = number.upper().split("-")
    if parts[0] in ("DL", "RVL", "DOL") and len(parts) > 1:
        return next((p for p in parts[1:] if len(p) == 4 and p != "DOL"), "")
    return re.sub(r"[^A-Z0-9]", "", "".join(parts[:2]))


def disc_number(file: Path, art: str) -> str:
    """The number on a disc, from the first few megabytes of its image."""
    from .roms import named_in
    try:
        if file.suffix.lower() in (".cue", ".m3u", ".ccd", ".toc"):
            inner = next((file.parent / n for n in named_in(file) if (file.parent / n).is_file()), None)
            return disc_number(inner, art) if inner is not None else ""
        with open(file, "rb") as f:
            data = f.read(4 << 20)
    except OSError:
        return ""
    if art.startswith("Nintendo"):
        at = 0x58 if data[:3] in (b"RVZ", b"WIA") else 0x200 if data[:4] == b"WBFS" else 0
        code = data[at:at + 4]
        return code.decode("ascii") if re.fullmatch(rb"[A-Z0-9]{4}", code) else ""
    wanted = rb"\b([UN][LCP][A-Z]{2}-?\d{5})\b" if "Portable" in art else rb"(S[CLI][A-Z]{2}[_-]\d{3}\.?\d{2})"
    match = re.search(wanted, data)
    return plain_number(match.group(1).decode().replace("_", "")) if match else ""


def _blocks(text: str):
    for block in re.split(r"^game \(", text, flags=re.M)[1:]:
        yield block


def facts_in(text: str, kind: str):
    """``(name, value)`` of every game in one of the files."""
    for block in _blocks(text):
        name = re.search(r'^\s*(?:comment|name) "([^"]*)"', block, re.M)
        value = re.search(rf'^\s*{kind} "?([^"\n]*)"?', block, re.M)
        if name and value and (kind != "releaseyear" or value.group(1).strip().isdigit()):
            yield name.group(1), value.group(1).replace("???", "").strip()


def arcade_in(text: str) -> dict:
    out = {}
    for block in _blocks(text):
        name, file = re.search(r'^\s*name "([^"]*)"', block, re.M), re.search(r'rom \( name "?([^\s"]+?)\.zip', block)
        if name and file:
            year, maker = re.search(r'\b(?:release)?year "(\d{4})"', block), re.search(r'\b(?:publisher|developer) "([^"]*)"', block)
            out[file.group(1)] = [name.group(1), int(year.group(1)) if year else 0, maker.group(1) if maker else ""]
    return out
