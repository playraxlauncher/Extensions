#!/usr/bin/env python3
"""Check every extension before it reaches anybody.

Run on its own, or by CI before the index is built. It reads the manifests and
the code without importing either, so it works without Playrax installed:

    python3 tools/check_extensions.py

What it refuses:

* a manifest that is not valid JSON, or is missing a name, version or api
* an id that does not match its folder
* an old API version
* a requirement on an extension that is not here
* no description, author, licence or tags
* no icon or no banner, or one of the wrong shape
* a declared picture or entry point that is not in the folder
* no English words, or a translation with other keys or other places for names in it
* an import of the launcher's internals instead of ``playrax.api``

The last one is the one that matters. An extension that reaches into
``playrax.ui`` or ``playrax.core`` works until the launcher is next tidied up,
and then it does not – which is exactly the thing the public API exists to
prevent.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import locales  # noqa: E402 – beside this one

REPO = Path(__file__).resolve().parents[1]
EXTENSIONS = REPO / "extensions"
#: To copy from, and not in the store. Held to the same rules all the same.
EXAMPLES = REPO / "examples"

API_VERSION = 3
#: What a picture has to be: the least it may measure, and how many times as wide as it is tall.
PICTURES = {"icon": ((96, 96), (0.98, 1.02)), "banner": ((1200, 360), (1.7, 3.6))}
KINDS = {"game", "library", "tool", "theme", "metadata", "artwork", "runner", "source", "other"}
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,63}$")
PRIVATE_IMPORT = re.compile(r"\bfrom\s+playrax\.(core|ui|gameext)\b|\bimport\s+playrax\.(core|ui)\b")


def shape(path: Path, key: str) -> list[str]:
    """What is wrong with a picture. Nothing, where there is no Pillow to measure it with."""
    try:
        from PIL import Image
    except ImportError:
        return []
    try:
        with Image.open(path) as image:
            width, height = image.size
    except OSError:
        return [f"{key} is not a picture"]
    least, (narrow, wide) = PICTURES[key]
    if width < least[0] or height < least[1] or not narrow <= width / height <= wide:
        return [f"{key} is {width}x{height}. It has to be " + (
            "square, and 96 pixels or more" if key == "icon" else "1200 pixels wide or more, and two to three times as wide "
                                                                  "as it is tall")]
    return []


def check(folder: Path, known: set[str]) -> list[str]:
    problems = []
    path = folder / "manifest.json"
    if not path.is_file():
        return [f"{folder.name}: no manifest.json"]
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        return [f"{folder.name}: manifest.json is not valid JSON – {exc}"]

    ext_id = manifest.get("id")
    if not ext_id or not ID_RE.match(str(ext_id)):
        problems.append(f"{folder.name}: {ext_id!r} is not a usable id")
    elif ext_id != folder.name:
        problems.append(f"{folder.name}: the manifest says id {ext_id!r}")
    for key in ("name", "version", "description", "author", "license", "tags"):
        if not manifest.get(key):
            problems.append(f"{folder.name}: no {key}")
    if int(manifest.get("api") or 0) != API_VERSION:
        problems.append(f"{folder.name}: api is {manifest.get('api')!r}, not {API_VERSION}")
    if manifest.get("kind") and manifest["kind"] not in KINDS:
        problems.append(f"{folder.name}: kind {manifest['kind']!r} is not one of {sorted(KINDS)}")

    if not isinstance(manifest.get("theming", True), (bool, dict)):
        problems.append(f"{folder.name}: theming is true, false or a theme, not {manifest['theming']!r}")

    for req in manifest.get("requires") or []:
        req_id = req.get("id") if isinstance(req, dict) else req
        if req_id not in known:
            problems.append(f"{folder.name}: requires {req_id!r}, which is not in this source")

    for key in ("icon", "banner", "cover", "logo"):
        rel = manifest.get(key)
        if rel and not (folder / rel).is_file():
            problems.append(f"{folder.name}: {key} points at {rel}, which is not there")
        elif key in PICTURES:
            problems += [f"{folder.name}: {p}" for p in ([f"no {key}"] if not rel else shape(folder / rel, key))]

    entry = str(manifest.get("entry") or "__init__.py").split(":", 1)[0]
    is_library = manifest.get("kind") == "library"
    if not (folder / entry).is_file() and not is_library:
        problems.append(f"{folder.name}: the entry point {entry} is not there")

    # Asked of everything that is published from here. Of somebody's own source only what is there has to be right.
    if (folder / "locales").is_dir() or REPO in folder.resolve().parents:
        problems += locales.check(folder, manifest)
    for source in sorted(folder.rglob("*.py")):
        if "__pycache__" in source.parts:
            continue
        for number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
            if PRIVATE_IMPORT.search(line):
                rel = source.relative_to(folder.parent)
                problems.append(f"{rel}:{number}: imports the launcher's internals – "
                                f"use playrax.api instead\n      {line.strip()}")
    return problems



def for_python_311(text: str) -> list[int]:
    """Lines with an f-string that only Python 3.12 and later can read: a backslash, or its own quotes again, between the braces."""
    import io
    import tokenize
    if not hasattr(tokenize, "FSTRING_START"):
        return []                                            # this is an older one, which says so itself
    wrong, open_ones = [], []
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type == tokenize.FSTRING_START:
            if open_ones and open_ones[-1] in token.string:
                wrong.append(token.start[0])
            open_ones.append(token.string.lstrip("rRfFbB"))
        elif token.type == tokenize.FSTRING_END:
            open_ones.pop()
        elif open_ones and token.type != tokenize.FSTRING_MIDDLE and ("\\" in token.string or token.type == tokenize.STRING and open_ones[-1] in token.string):
            wrong.append(token.start[0])
    return sorted(set(wrong))


def main() -> int:
    folders = [f for where in (EXTENSIONS, EXAMPLES) for f in sorted(where.iterdir()) if f.is_dir()]
    known = {f.name for f in folders}
    problems = []
    for folder in folders:
        found = check(folder, known)
        found += [f"{p.relative_to(folder.parent)}:{n}: Python 3.11 cannot read this f-string" for p in folder.rglob("*.py") for n in for_python_311(p.read_text(encoding="utf-8"))]
        print(f"  {'✗' if found else '✓'} {folder.name}")
        problems += found
    if problems:
        print("\n" + "\n".join(f"  {p}" for p in problems))
        print(f"\n{len(problems)} problem(s).")
        return 1
    for note in (n for folder in folders for n in locales.missing(folder)):
        print(f"  {note}")
    print(f"\n{len(folders)} extensions, all in order.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
