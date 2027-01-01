#!/usr/bin/env python3
"""Build ``index.json`` and the downloadable archives.

``index.json`` at the root of this repository is the official Playrax
extension source: Playrax fetches it over https and shows what is in it. Every
extension under ``extensions/`` is listed with what the store needs – its
name, version, kind, summary, tags, art – and a ``download`` pointing at the
archive in ``dist/`` next to it, with the checksum Playrax verifies.

    python3 tools/build_index.py              # index.json and dist/*.zip
    python3 tools/build_index.py --check      # is everything up to date?

Relative paths in the index are resolved by Playrax against the index's own
address, so nothing here has to know the branch it will be served from – but
``--base`` can set an absolute prefix if the files are served from elsewhere.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import locales  # noqa: E402 – beside this one

REPO = Path(__file__).resolve().parents[1]
EXTENSIONS = REPO / "extensions"
DIST = REPO / "dist"
INDEX = REPO / "index.json"
SOURCES = REPO / "sources.json"
THUMBS = REPO / "thumbs"

NAME = "Playrax Extensions"
DESCRIPTION = "The official source of extensions for Playrax."
HOMEPAGE = "https://github.com/playraxlauncher/Extensions"

#: Where ``tools/releases.py`` puts the archives, which is what counts the downloads. Empty for a source without releases.
RELEASES = f"{HOMEPAGE}/releases/download"
#: How wide the small picture of a banner is.
THUMB_WIDTH = 720

SKIP_PARTS = {"__pycache__"}
SKIP_SUFFIXES = (".pyc", ".pyo", ".orig", ".rej")


def files_of(folder: Path) -> list[Path]:
    """Everything that belongs in an extension's archive, in a stable order."""
    out = []
    for path in sorted(folder.rglob("*")):
        inside = path.relative_to(folder).parts
        if path.is_dir() or any(part.startswith(".") for part in inside[:-1]):
            continue
        if SKIP_PARTS & set(inside) or path.name.endswith(SKIP_SUFFIXES):
            continue
        if path.name.startswith(".") and path.name != ".gitkeep":
            continue
        out.append(path)
    return out


class OutOfDate(Exception):
    """``--check`` found something a build would change."""


def _members(folder: Path) -> list[tuple[str, int, bytes]]:
    return [(str(Path(folder.name) / path.relative_to(folder)),
             (0o755 if path.stat().st_mode & 0o100 else 0o644) << 16, path.read_bytes())
            for path in files_of(folder)]


def _holds(archive: Path, members: list[tuple[str, int, bytes]]) -> bool:
    """Whether an archive already has exactly these files in it."""
    try:
        with zipfile.ZipFile(archive) as zf:
            return [(i.filename, i.external_attr, i.CRC) for i in zf.infolist()] == \
                [(name, mode, zlib.crc32(data)) for name, mode, data in members]
    except (OSError, zipfile.BadZipFile):
        return False


def build_zip(folder: Path, version: str, *, check: bool = False) -> tuple[Path, str, int]:
    """Pack an extension. Returns ``(archive, sha256, size)``.

    An archive that already holds these very files is left alone. Fixed
    timestamps and sorted members are not enough to get the same bytes twice:
    two versions of zlib pack the same file differently, and the checksum of
    an extension nobody touched would change with the machine it was built on.
    """
    archive = DIST / f"{folder.name}-{version}.zip"
    members = _members(folder)
    stale = [old for old in DIST.glob(f"{folder.name}-*.zip") if old != archive]
    if not _holds(archive, members) or stale:
        if check:
            raise OutOfDate(f"dist/{archive.name} is not what {folder.name} holds now")
        DIST.mkdir(parents=True, exist_ok=True)
        for old in stale:
            old.unlink()
        if not _holds(archive, members):
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
                for name, mode, data in members:
                    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = mode
                    zf.writestr(info, data)
    data = archive.read_bytes()
    return archive, hashlib.sha256(data).hexdigest(), len(data)


def thumb_of(folder: Path, banner: str, check: bool) -> str:
    """A small version of the banner, for lists of many. Named after what is in the banner, so it is only made when that changes."""
    source = folder / banner
    if not banner or not source.is_file():
        return ""
    name = f"{folder.name}-{hashlib.sha256(source.read_bytes()).hexdigest()[:8]}.jpg"
    thumb = THUMBS / name
    stale = [old for old in THUMBS.glob(f"{folder.name}-????????.jpg") if old != thumb]
    if not thumb.is_file() or stale:
        if check:
            raise OutOfDate(f"thumbs/{name} is not there yet, or an old one is")
        for old in stale:
            old.unlink()
    if not thumb.is_file():
        from PIL import Image
        THUMBS.mkdir(exist_ok=True)
        with Image.open(source) as picture:
            small = picture.convert("RGB")
            small.thumbnail((THUMB_WIDTH, THUMB_WIDTH))
            small.save(thumb, quality=84, optimize=True, progressive=True)
    return f"thumbs/{name}"


def summary_of(manifest: dict) -> str:
    """One sentence for the card, from the manifest's description."""
    text = " ".join(str(manifest.get("description") or "").split())
    if len(text) <= 180:
        return text
    cut = re.split(r"(?<=[.!?])\s", text)[0]
    return cut if len(cut) <= 220 else text[:177].rstrip() + "…"


def entry_for(folder: Path, base: str, check: bool) -> dict:
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    version = str(manifest.get("version") or "0.0.0")
    archive, digest, size = build_zip(folder, version, check=check)

    def art(key: str) -> str:
        value = str(manifest.get(key) or "")
        if not value:
            return ""
        return f"{base}extensions/{folder.name}/{value}"

    requires = [r.get("id") if isinstance(r, dict) else r for r in (manifest.get("requires") or [])]
    entry = {
        "id": manifest["id"],
        "name": manifest["name"],
        "version": version,
        "kind": manifest.get("kind", "tool"),
        "summary": summary_of(manifest),
        "description": str(manifest.get("description") or ""),
        "author": manifest.get("author", "Playrax"),
        "license": manifest.get("license", "GPL-3.0-or-later"),
        "homepage": manifest.get("homepage", HOMEPAGE),
        "repository": manifest.get("repository", HOMEPAGE),
        "tags": list(manifest.get("tags") or []),
        "icon": art("icon"),
        "banner": art("banner"),
        "thumb": f"{base}{thumb}" if (thumb := thumb_of(folder, str(manifest.get("banner") or ""), check)) else "",
        "playrax": manifest.get("playrax", ""),
        "requires": [r for r in requires if r],
        # What the thing it installs ends up taking – wildly different from the
        # download for a game extension, and the number people actually need.
        "install_size": manifest.get("install_size", ""),
        # What the author says the state of it is, so the store can warn
        # before anything is downloaded. Omitted when it is "working", which
        # is the default and would only be noise in every entry.
        "status": (manifest.get("status") or "").strip().lower()
                  if (manifest.get("status") or "working").strip().lower() != "working" else "",
        "status_note": (manifest.get("status_note") or "").strip(),
        # What it can be read in, and what the store says of it in those languages.
        "languages": locales.languages(folder),
        "translations": {code: {**said, **({"summary": summary_of(said)} if said.get("description") else {})}
                         for code, said in locales.about(folder).items()},
        "download": f"{base}dist/{archive.name}",
        # The same archive on the releases page. Playrax tries this one first, because GitHub counts it.
        "release": f"{RELEASES}/{archive.stem}/{archive.name}" if RELEASES else "",
        "sha256": digest,
        "size": size,
    }
    return {k: v for k, v in entry.items() if v not in ("", [], {}, None)}


def build(base: str, check: bool = False) -> dict:
    entries = []
    for folder in sorted(EXTENSIONS.iterdir()):
        if not folder.is_dir() or not (folder / "manifest.json").is_file():
            continue
        entry = entry_for(folder, base, check)
        entries.append(entry)
        print(f"  {entry['id']:26} v{entry['version']:9} {entry['kind']:8} "
              f"{entry['size'] / 1024:8.0f} KiB")
    return {"name": NAME, "description": DESCRIPTION, "homepage": HOMEPAGE, "downloads": "downloads.json",
            "extensions": entries, "sources": others()}


def others() -> list[dict]:
    """The sources other people keep, from ``sources.json``. Playrax offers them, and calls them unofficial."""
    listed = json.loads(SOURCES.read_text(encoding="utf-8"))
    return [{k: str(s[k]) for k in ("name", "url", "homepage", "description")} for s in listed]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base", default="", help="absolute prefix for the links (default: relative)")
    ap.add_argument("--check", action="store_true",
                    help="fail if index.json is not what a build would write")
    args = ap.parse_args()

    base = args.base.rstrip("/") + "/" if args.base else ""
    try:
        index = build(base, args.check)
    except OutOfDate as exc:
        print(f"\n{exc} – run: python3 tools/build_index.py")
        return 1
    text = json.dumps(index, indent=2, ensure_ascii=False) + "\n"
    if args.check:
        current = INDEX.read_text(encoding="utf-8") if INDEX.exists() else ""
        if current != text:
            print("\nindex.json is out of date – run: python3 tools/build_index.py")
            return 1
        print(f"\nindex.json is up to date ({len(index['extensions'])} extensions)")
        return 0
    INDEX.write_text(text, encoding="utf-8")
    print(f"\nindex.json – {len(index['extensions'])} extensions, archives in dist/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
