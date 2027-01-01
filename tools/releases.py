#!/usr/bin/env python3
"""One release on GitHub for every version, and how often each was downloaded.

    python3 tools/releases.py publish     # a release for every version in index.json that has none yet
    python3 tools/releases.py count       # writes downloads.json

A release is called ``<id>-<version>`` and holds the archive from ``dist/``. GitHub counts how often that is downloaded, and
``downloads.json`` is the sum over all versions of an extension or theme. Playrax and the website read it. An update is a download
too, so the number says how often something was fetched and not how many people have it.

It uses the GitHub program ``gh``. The workflows in ``.github/workflows`` run it, so there is no need to do it by hand.
The same file is in Extensions and in Themes.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
INDEX = REPO / "index.json"
COUNTS = REPO / "downloads.json"
#: GitHub stops taking new releases for a while when too many come at once.
PAUSE = 1.5


def run(*args: str) -> str:
    return subprocess.run(args, cwd=REPO, check=True, capture_output=True, text=True).stdout


def entries(index: dict) -> tuple[str, list[dict]]:
    """Which kind of source this is, ``extensions`` or ``themes``, and what is in it."""
    what = "themes" if "themes" in index else "extensions"
    return what, index[what]


def releases() -> list[dict]:
    """Every release there is: its tag, when it came out and what is in it."""
    lines = run("gh", "api", "--paginate", "repos/{owner}/{repo}/releases?per_page=100", "--jq",
                ".[] | {tag: .tag_name, date: .published_at, assets: [.assets[] | {name, count: .download_count}]} | @json")
    return [json.loads(line) for line in lines.splitlines() if line.strip()]


def owner_of(tag: str, ids: list[str]) -> str:
    """Whose release that is. The longest name that fits, because one can begin with another."""
    return max((i for i in ids if tag.startswith(f"{i}-")), key=len, default="")


def count(found: list[dict], ids: list[str]) -> dict[str, dict]:
    """``{id: {"downloads": how often, "updated": the day of the newest version}}``"""
    out: dict[str, dict] = {}
    for release in found:
        name = owner_of(release["tag"], ids)
        if not name:
            continue
        mine = out.setdefault(name, {"downloads": 0, "updated": ""})
        mine["downloads"] += sum(a["count"] for a in release["assets"] if a["name"].endswith(".zip"))
        mine["updated"] = max(mine["updated"], str(release["date"] or "")[:10])
    return dict(sorted(out.items()))


def changes(what: str, name: str, since: str) -> list[str]:
    """What the commits that touched it say, newest first, from the last release on."""
    reach = [f"{since}..HEAD"] if since else ["-1"]
    try:
        said = run("git", "log", "--format=%s", *reach, "--", f"{what}/{name}").splitlines()
    except subprocess.CalledProcessError:
        return []                                # the last release is from before what was checked out
    return [line for line in dict.fromkeys(said) if not line.startswith("Rebuild index.json")]


def notes(what: str, entry: dict, said: list[str]) -> str:
    kind, folder = ("theme", "~/.local/share/playrax/themes") if what == "themes" else ("extension", "~/.local/share/playrax/extensions")
    parts = [entry.get("summary") or entry["name"], ""]
    if said:
        parts += ["**Changes**", "", *(f"- {line}" for line in said[:12]), ""]
    parts += ["**Installing**", "", f"Open the store in Playrax and press Install. By hand: unpack the zip into `{folder}`.", ""]
    if entry.get("playrax"):
        parts += [f"This {kind} needs Playrax {entry['playrax']}.", ""]
    return "\n".join([*parts, f"SHA-256: `{entry['sha256']}`"])


def publish(dry: bool = False) -> int:
    what, some = entries(json.loads(INDEX.read_text(encoding="utf-8")))
    ids = [e["id"] for e in some]
    there = releases()
    tags = {r["tag"]: r for r in there}
    made = 0
    for entry in some:
        tag, archive = f"{entry['id']}-{entry['version']}", REPO / entry["download"]
        old = tags.get(tag)
        if old and any(a["name"] == archive.name for a in old["assets"]):
            continue
        print(f"  {tag}", flush=True)
        made += 1
        if dry:
            continue
        if old:                                  # it was cut off between the release and its archive
            run("gh", "release", "upload", tag, str(archive), "--clobber")
        else:
            before = max((r for r in there if owner_of(r["tag"], ids) == entry["id"]), key=lambda r: str(r["date"]), default=None)
            run("gh", "release", "create", tag, str(archive), "--title", f"{entry['name']} {entry['version']}", "--latest=false",
                "--target", run("git", "rev-parse", "HEAD").strip(),
                "--notes", notes(what, entry, changes(what, entry["id"], before["tag"] if before else "")))
        time.sleep(PAUSE)
    print(f"{made} new")
    return 0


def write_counts() -> int:
    _what, some = entries(json.loads(INDEX.read_text(encoding="utf-8")))
    items = count(releases(), [e["id"] for e in some])
    before = json.loads(COUNTS.read_text(encoding="utf-8")) if COUNTS.is_file() else {}
    if before.get("items") == items:
        print("the same as before")
        return 0
    COUNTS.write_text(json.dumps({"counted": date.today().isoformat(), "items": items}, indent=1) + "\n", encoding="utf-8")
    print(f"{sum(i['downloads'] for i in items.values())} downloads of {len(items)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("do", choices=("publish", "count"))
    ap.add_argument("--dry-run", action="store_true", help="only say which releases are missing")
    args = ap.parse_args()
    return publish(args.dry_run) if args.do == "publish" else write_counts()


if __name__ == "__main__":
    sys.exit(main())
