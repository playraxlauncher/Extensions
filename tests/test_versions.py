"""An extension that changed has to say it changed.

Playrax decides there is an update by comparing the version in the index
against the version of the copy installed. So an extension whose files change
without its ``manifest.json`` version changing is invisible to the launcher:
the code is different, the version is not, and the update is never offered.

That is not a hypothetical. Eight extensions were changed in one commit — the
whole an-anime-team update fix among them — with no version bumps, and nothing
in Playrax or in this repository noticed. This is the check that notices.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
#: What the published state is compared against. The remote's main is what
#: anybody else's Playrax is actually fetching from.
BASELINE = "origin/main"


def _git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else ""


def _baseline_exists() -> bool:
    return bool(_git("rev-parse", "--verify", "--quiet", BASELINE).strip())


def _version_at(ref: str, ext: str) -> str:
    raw = _git("show", f"{ref}:extensions/{ext}/manifest.json")
    if not raw.strip():
        return ""
    try:
        return str(json.loads(raw).get("version") or "")
    except ValueError:
        return ""


def _changed_extensions() -> set[str]:
    """Extensions whose files differ from the baseline, tracked changes only."""
    names = set()
    for line in _git("diff", "--name-only", BASELINE, "--", "extensions/").split():
        parts = line.split("/")
        if len(parts) > 2 and parts[0] == "extensions":
            names.add(parts[1])
    return names


needs_git = pytest.mark.skipif(not _baseline_exists(),
                               reason=f"{BASELINE} is not available in this checkout")


@needs_git
def test_every_changed_extension_has_a_new_version():
    """The bug this file exists for."""
    stale = []
    for ext in sorted(_changed_extensions()):
        before = _version_at(BASELINE, ext)
        if not before:
            continue                       # brand new, so there is nothing to bump
        manifest = REPO / "extensions" / ext / "manifest.json"
        if not manifest.is_file():
            continue                       # removed
        now = str(json.loads(manifest.read_text()).get("version") or "")
        if now == before:
            stale.append(f"{ext} changed but is still {now}")
    assert not stale, (
        "these extensions changed without a version to say so, so Playrax will "
        "not offer the update:\n  " + "\n  ".join(stale))


@needs_git
def test_a_version_never_goes_backwards():
    """A lowered version is an update nobody can ever receive."""
    from playrax.core.util import version_key
    backwards = []
    for ext in sorted(_changed_extensions()):
        before = _version_at(BASELINE, ext)
        manifest = REPO / "extensions" / ext / "manifest.json"
        if not before or not manifest.is_file():
            continue
        now = str(json.loads(manifest.read_text()).get("version") or "")
        if version_key(now) < version_key(before):
            backwards.append(f"{ext}: {before} -> {now}")
    assert not backwards, "these versions went down:\n  " + "\n  ".join(backwards)


def test_the_index_agrees_with_every_manifest():
    """A rebuilt index is the only thing Playrax reads; a stale one undoes the bump."""
    index = json.loads((REPO / "index.json").read_text())
    published = {e["id"]: e["version"] for e in index["extensions"]}
    wrong = []
    for manifest in sorted((REPO / "extensions").glob("*/manifest.json")):
        data = json.loads(manifest.read_text())
        listed = published.get(data["id"])
        if listed is None:
            wrong.append(f"{data['id']} is not in index.json at all")
        elif listed != data["version"]:
            wrong.append(f"{data['id']}: manifest {data['version']}, index {listed}")
    assert not wrong, ("index.json does not match the manifests — run "
                       "`python3 tools/build_index.py`:\n  " + "\n  ".join(wrong))


def test_every_published_entry_has_an_archive_to_download():
    index = json.loads((REPO / "index.json").read_text())
    missing = []
    for entry in index["extensions"]:
        name = str(entry.get("download") or "").rsplit("/", 1)[-1]
        if not name or not (REPO / "dist" / name).is_file():
            missing.append(f"{entry['id']} -> {name or '(no download)'}")
    assert not missing, "published with no archive behind them:\n  " + "\n  ".join(missing)
