#!/usr/bin/env python3
"""Look over somebody's source before it is put on the list.

    python3 tools/check_source.py https://raw.githubusercontent.com/you/yours/main/index.json
    python3 tools/check_source.py ../my-extensions/index.json

It reads the index, fetches every picture and archive in it and says what is
missing. Nothing that is fetched is ever run. The same file is in the
Extensions and the Themes repository, and takes an index of either.

It cannot tell whether something is safe. It can point at the places a person
should read first, and does, under "Worth reading".
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import stat
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from PIL import Image

HERE = Path(__file__).resolve().parent
UA = {"User-Agent": "Playrax source check"}
ID = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,63}$")
VERSION = re.compile(r"^\d+(\.\d+){1,3}([.-]?[a-z0-9]+)?$")

#: What is fetched at most, in bytes, and how much an archive may turn into.
INDEX_MAX, PICTURE_MAX, ARCHIVE_MAX, UNPACKED_MAX = 2 << 20, 15 << 20, 100 << 20, 300 << 20
FILES_MAX, ITEMS_MAX = 5000, 60

#: Code that is not wrong, but is where harm would be hidden.
TELLING = (
    (r"\b(exec|eval|compile|__import__)\s*\(", "runs code it puts together itself"),
    (r"\b(marshal|pickle)\.loads?\b|\bcPickle\b", "unpacks data that can be code"),
    (r"\bb(64|85|32)decode\b|\bunhexlify\b|\bzlib\.decompress\b", "decodes something"),
    (r"shell\s*=\s*True|\bos\.(system|popen)\b", "hands a command to a shell"),
    (r"\bctypes\b|\bcffi\b", "calls into native code"),
    (r"\.ssh\b|\.gnupg\b|\.mozilla\b|google-chrome|keyring|kwallet|login data|cookies\.sqlite", "names a place secrets are kept"),
    (r"accounts\.json|playrax/keys|ssfn|loginusers", "names somebody's sign-in"),
    (r"\.bashrc|\.profile\b|autostart|systemd|crontab", "names something that starts by itself"),
    (r"\bsudo\b|\bpkexec\b", "asks for more rights"),
)


class Report:
    def __init__(self):
        self.wrong: list[str] = []
        self.read: list[str] = []

    def bad(self, where: str, what: str) -> None:
        self.wrong.append(f"{where}: {what}")

    def look(self, where: str, what: str) -> None:
        self.read.append(f"{where}: {what}")


# ── fetching ─────────────────────────────────────────────────────────────────
def is_web(address: str) -> bool:
    return "://" in address


def fetch(address: str, most: int) -> bytes:
    """The bytes at a web address or a path, or an error that says why not."""
    if not is_web(address):
        path = Path(address)
        if path.stat().st_size > most:
            raise ValueError(f"is larger than {most >> 20} MB")
        return path.read_bytes()
    if urlparse(address).scheme != "https":
        raise ValueError("is not an https address")
    with requests.get(address, headers=UA, timeout=(10, 30), stream=True) as answer:
        answer.raise_for_status()
        if urlparse(answer.url).scheme != "https":
            raise ValueError("leads to an address that is not https")
        got = bytearray()
        for piece in answer.iter_content(1 << 16):
            got += piece
            if len(got) > most:
                raise ValueError(f"is larger than {most >> 20} MB")
    return bytes(got)


def beside(index: str, value: str) -> str:
    """A path in an index, found next to the index."""
    if is_web(value):
        return value
    return urljoin(index, value) if is_web(index) else str(Path(index).parent / value)


# ── one entry ────────────────────────────────────────────────────────────────
def picture(report: Report, where: str, what: str, index: str, value: str, *, least: tuple[int, int],
            shape: tuple[float, float]) -> None:
    if not value:
        report.bad(where, f"has no {what}")
        return
    try:
        with Image.open(io.BytesIO(fetch(beside(index, value), PICTURE_MAX))) as image:
            width, height = image.size
            image.verify()
    except Exception as exc:                                # noqa: BLE001 – whatever it is, it is no picture
        report.bad(where, f"its {what} could not be read: {short(exc)}")
        return
    if width < least[0] or height < least[1]:
        report.bad(where, f"its {what} is {width}x{height}, and has to be at least {least[0]}x{least[1]}")
    if not shape[0] <= width / height <= shape[1]:
        wanted = "square" if shape[1] < 1.1 else f"between {shape[0]:g} and {shape[1]:g} times as wide as it is tall"
        report.bad(where, f"its {what} is {width}x{height}, and has to be {wanted}")


def short(exc: Exception) -> str:
    return re.sub(r"\s+", " ", str(exc))[:160] or type(exc).__name__


def words(report: Report, where: str, entry: dict, themes: bool) -> None:
    for key, least in (("name", 2), ("author", 2), ("license", 2), ("description", 40)):
        if len(str(entry.get(key) or "").strip()) < least:
            report.bad(where, f"needs a {key}" + (" of a sentence or two" if key == "description" else ""))
    if str(entry.get("author") or "").strip().lower() in ("playrax", "playraxlauncher", "swight"):
        report.bad(where, "says that Playrax made it")
    if not VERSION.match(str(entry.get("version") or "")):
        report.bad(where, f"{entry.get('version')!r} is not a version like 1.0.0")
    if not entry.get("tags"):
        report.bad(where, "has no tags")
    kinds = ("launcher", "console", "menu") if themes else ("game", "tool", "library", "metadata", "artwork", "runner", "source",
                                                    "theme", "other")
    if entry.get("kind") not in kinds:
        report.bad(where, f"its kind is one of {', '.join(kinds)}, not {entry.get('kind')!r}")
    code = str(entry.get("repository") or entry.get("homepage") or "")
    if not code.startswith("https://"):
        report.bad(where, "does not say where its code can be read (repository)")


def unpack(data: bytes, into: Path) -> str:
    """Put an archive's files in a folder. Returns what is wrong with it, or ``""``."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        members = [i for i in zf.infolist() if not i.is_dir()]
        if len(members) > FILES_MAX or sum(i.file_size for i in members) > UNPACKED_MAX:
            return "unpacks to far too much"
        for info in members:
            parts = Path(info.filename).parts
            if info.filename.startswith("/") or ".." in parts or "\\" in info.filename:
                return f"has a file that wants to be outside its folder ({info.filename})"
            if stat.S_ISLNK(info.external_attr >> 16):
                return f"has a link in it ({info.filename})"
            target = into / info.filename
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as source:
                target.write_bytes(source.read(info.file_size + 1))
    return ""


def archive(report: Report, where: str, index: str, entry: dict, known: set[str], themes: bool) -> None:
    try:
        data = fetch(beside(index, str(entry.get("download") or "")), ARCHIVE_MAX)
    except Exception as exc:                                # noqa: BLE001
        report.bad(where, f"its archive could not be fetched: {short(exc)}")
        return
    said = str(entry.get("sha256") or "").lower()
    if not said:
        report.bad(where, "has no sha256")
    elif said != hashlib.sha256(data).hexdigest():
        report.bad(where, "its archive is not the one its sha256 is of")
    with tempfile.TemporaryDirectory(prefix="playrax-check-") as tmp:
        try:
            problem = unpack(data, Path(tmp))
        except Exception as exc:                            # noqa: BLE001
            problem = f"could not be unpacked: {short(exc)}"
        if problem:
            report.bad(where, f"its archive {problem}")
            return
        name = "theme.json" if themes else "manifest.json"
        found = sorted(Path(tmp).rglob(name), key=lambda p: len(p.parts))
        if not found:
            report.bad(where, f"there is no {name} in its archive")
            return
        folder = found[0].parent
        try:
            manifest = json.loads(found[0].read_text(encoding="utf-8"))
        except ValueError as exc:
            report.bad(where, f"its {name} is not JSON: {short(exc)}")
            return
        for key, inside in (("id", "key" if themes else "id"), ("version", "version")):
            if str(manifest.get(inside)) != str(entry.get(key)):
                report.bad(where, f"the index says {key} {entry.get(key)!r} and the archive {manifest.get(inside)!r}")
        if folder.name != entry["id"]:                      # the checkers want a folder of the right name
            folder = folder.rename(folder.with_name(str(entry["id"]))) if folder != Path(tmp) else folder
        report.wrong += [p for p in rules(folder, known, themes) if "preview" not in p]
        scripts = [p for p in folder.rglob("*") if p.suffix == ".py"]
        if themes and scripts and entry.get("code") is not True:
            report.bad(where, 'brings Python, and its entry has to say "code": true')
        read_code(report, where, folder)


def rules(folder: Path, known: set[str], themes: bool) -> list[str]:
    """What this repository's own checker has to say about it."""
    sys.path.insert(0, str(HERE))
    try:
        if themes:
            import check_themes
            return check_themes.check(folder)
        import check_extensions
        return check_extensions.check(folder, known)
    except ImportError:                                     # an index of the other kind than this repository's
        return []
    except Exception as exc:                                # noqa: BLE001 – made to trip it up, or just odd
        return [f"{folder.name}: could not be checked: {short(exc)}"]


def read_code(report: Report, where: str, folder: Path) -> None:
    hosts: set[str] = set()
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        rel = path.relative_to(folder)
        head = path.read_bytes()[:4]
        if head[:4] == b"\x7fELF" or head[:2] == b"MZ" or path.suffix in (".so", ".dll", ".exe", ".pyc", ".jar"):
            report.look(where, f"{rel} is a program nobody can read")
            continue
        if path.suffix not in (".py", ".sh", ".js", ".rs", ".qss"):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), 1):
            for pattern, what in TELLING:
                if re.search(pattern, line, re.IGNORECASE):
                    report.look(where, f"{rel}:{number} {what}")
            if len(line) > 1000:
                report.look(where, f"{rel}:{number} is a line of {len(line)} characters")
        hosts |= set(re.findall(r"https?://([A-Za-z0-9.-]+)", text))
    if hosts:
        report.look(where, "goes to " + ", ".join(sorted(hosts)[:40]))


# ── the whole of it ──────────────────────────────────────────────────────────
def check(index: str) -> Report:
    report = Report()
    if is_web(index) and urlparse(index).netloc == "github.com":
        report.bad("index", "that is a page on GitHub. The address wanted is the one of the index.json itself, "
                            "starting with https://raw.githubusercontent.com/")
        return report
    try:
        said = json.loads(fetch(index, INDEX_MAX))
    except Exception as exc:                                # noqa: BLE001
        report.bad("index", f"could not be read: {short(exc)}")
        return report
    themes = isinstance(said, dict) and isinstance(said.get("themes"), list)
    entries = said.get("themes" if themes else "extensions") if isinstance(said, dict) else None
    if not isinstance(entries, list) or not entries:
        report.bad("index", "has no list called extensions or themes with something in it")
        return report
    for key in ("name", "description", "homepage"):
        if not str(said.get(key) or "").strip():
            report.bad("index", f"has no {key}")
    if re.search(r"playrax\s*(extensions|themes)|official", str(said.get("name") or ""), re.IGNORECASE):
        report.bad("index", "its name could be taken for Playrax's own")
    if len(entries) > ITEMS_MAX:
        report.bad("index", f"only the first {ITEMS_MAX} were looked at")
    ours = set()
    if (HERE.parent / "index.json").is_file():
        own = json.loads((HERE.parent / "index.json").read_text(encoding="utf-8"))
        ours = {e["id"] for e in own.get("themes" if themes else "extensions") or []}
    theirs = {str(e.get("id")) for e in entries if isinstance(e, dict)}
    seen: set[str] = set()
    known = ours | theirs

    def look(entry: dict) -> Report:
        own, where = Report(), entry["id"]
        words(own, where, entry, themes)
        if themes:
            picture(own, where, "preview", index, str(entry.get("preview") or ""), least=(960, 540), shape=(1.3, 2.0))
        else:
            picture(own, where, "icon", index, str(entry.get("icon") or ""), least=(96, 96), shape=(0.98, 1.02))
            picture(own, where, "banner", index, str(entry.get("banner") or ""), least=(1200, 360), shape=(1.7, 3.6))
        archive(own, where, index, entry, known, themes)
        return own

    usable = []
    for entry in entries[:ITEMS_MAX]:
        if not isinstance(entry, dict) or not ID.match(str(entry.get("id") or "")):
            report.bad("index", f"{str(entry)[:60]!r} has no usable id")
            continue
        where = entry["id"]
        if where in seen:
            report.bad(where, "is in the index twice")
        seen.add(where)
        if where in ours:
            report.bad(where, "has the id of an official one. Playrax would never offer it")
        usable.append(entry)
    # Most of the time goes by waiting for a server, so a few at once.
    with ThreadPoolExecutor(6) as hands:
        for own in hands.map(look, usable):
            report.wrong += own.wrong
            report.read += own.read
    return report


def written(index: str, report: Report, *, fenced: bool = False) -> str:
    """The report as text. ``fenced`` for a comment on GitHub, where nothing in it may do anything."""
    def plain(line: str) -> str:
        return line.replace("`", "'").replace("\r", " ").replace("\n", " ")[:300]
    lines = [f"Looked at {plain(index)}", ""]
    if report.wrong:
        lines += [f"To put right ({len(report.wrong)}):", *(f"  - {plain(w)}" for w in report.wrong[:80])]
    else:
        lines += ["Nothing is missing."]
    if report.read:
        lines += ["", "Worth reading, for whoever looks at the code:", *(f"  - {plain(r)}" for r in report.read[:80])]
    text = "\n".join(lines)
    if fenced:
        text = f"```text\n{text}\n```\n\nThis was written by a script. It does not say whether something is safe; " \
               "somebody reads the code before anything is listed. Edit the request and it looks again."
    return text


def asked_for(body: str) -> str:
    """The address in a request, which is the first one under its first heading."""
    found = re.search(r"https://[^\s<>\"'`)\]]+", body or "")
    return found.group(0) if found else ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("index", nargs="?", help="the address of an index.json, or the path of one")
    ap.add_argument("--request", action="store_true", help="take the address from the request in $BODY")
    args = ap.parse_args()
    index = asked_for(os.environ.get("BODY", "")) if args.request else args.index
    if not index:
        print("```text\nThere is no https address in this request.\n```" if args.request else "Which index.json?")
        return 0 if args.request else 2
    report = check(index)
    print(written(index, report, fenced=args.request))
    return 0 if args.request else int(bool(report.wrong))


if __name__ == "__main__":
    sys.exit(main())
