"""What ``locales/`` of an extension or a theme holds, for the tools beside this one.

One file for a language, ``locales/<code>.json``: a flat list of keys and what they say. ``en.json`` is the one the others are
translated from. Keys that begin with an underscore say which language it is, and the ones that begin with ``about.`` are what the
store shows: ``about.name``, ``about.description`` and ``about.status_note``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ABOUT = "about."
PLACE = re.compile(r"\{(\w+)[^{}]*\}")


def read(file: Path) -> dict:
    said = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(said, dict):
        raise ValueError("it is not a list of keys and what they say")
    return said


def files(folder: Path) -> list[Path]:
    return sorted((folder / "locales").glob("*.json"))


def words(said: dict) -> dict:
    return {k: v for k, v in said.items() if not k.startswith("_")}


def languages(folder: Path) -> dict[str, int]:
    """``{code: per cent of it that is translated}``."""
    some = {file.stem: words(read(file)) for file in files(folder)}
    whole = some.get("en") or {}
    return {code: 100 * sum(bool(said.get(k)) for k in whole) // len(whole) for code, said in some.items()} if whole else {}


def about(folder: Path) -> dict[str, dict]:
    """``{code: {"name": …, "description": …}}`` for every language but English, which the index has anyway."""
    out = {}
    for file in files(folder):
        said = {k.removeprefix(ABOUT): v for k, v in read(file).items() if k.startswith(ABOUT) and "." not in k.removeprefix(ABOUT) and v}
        if file.stem != "en" and said:
            out[file.stem] = said
    return out


def check(folder: Path, said_by_it: dict) -> list[str]:
    """What is wrong in there. ``said_by_it`` is its manifest or its theme.json."""
    out: list[str] = []
    some: dict[str, dict] = {}
    for file in files(folder):
        try:
            some[file.stem] = read(file)
        except (OSError, ValueError) as exc:
            out.append(f"{folder.name}: locales/{file.name} could not be read – {exc}")
            continue
        code = some[file.stem].get("_lang_code")
        if code != file.stem:
            out.append(f"{folder.name}: locales/{file.name} has to say \"_lang_code\": \"{file.stem}\"")
        if not some[file.stem].get("_language_name"):
            out.append(f"{folder.name}: locales/{file.name} has no _language_name")
        out += [f"{folder.name}: locales/{file.name}: {key} is not a sentence" for key, text in some[file.stem].items() if not isinstance(text, str)]
    if out:
        return out
    whole = some.get("en")
    if whole is None:
        return [f"{folder.name}: no locales/en.json. Every sentence somebody reads belongs in there, and its description as about.description"]
    for key in ("name", "description", "status_note"):
        here, there = whole.get(ABOUT + key), str(said_by_it.get(key) or "")
        if here is None and key == "description":
            out.append(f"{folder.name}: locales/en.json has no about.description")
        elif here is not None and here != there:
            out.append(f"{folder.name}: about.{key} in locales/en.json is not what it says itself")
    for code, said in some.items():
        for key in sorted(words(said).keys() - whole.keys()):
            out.append(f"{folder.name}: locales/{code}.json has {key}, which locales/en.json does not")
        for key in sorted(words(said).keys() & whole.keys()):
            if set(PLACE.findall(said[key])) != set(PLACE.findall(whole[key])):
                out.append(f"{folder.name}: locales/{code}.json: {key} does not have the same {{places}} as the English")
    return out


def missing(folder: Path) -> list[str]:
    """Languages that are not all there, in words. Nothing that stops anybody."""
    return [f"{folder.name}: {code} is {share} % translated" for code, share in languages(folder).items() if share < 100]
