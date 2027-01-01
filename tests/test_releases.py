"""A release for every version, and the downloads of all of them added up."""

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import releases  # noqa: E402


def _release(tag: str, count: int, date: str = "2027-01-01T10:00:00Z", name: str = "") -> dict:
    return {"tag": tag, "date": date, "assets": [{"name": name or f"{tag}.zip", "count": count}]}


def test_every_version_of_one_thing_is_added_up():
    found = releases.count([_release("music-1.0.0", 5, "2026-12-01T00:00:00Z"), _release("music-1.1.0", 7), _release("music_box-1.0.0", 2),
                            _release("v2.0", 99), _release("music-1.2.0", 50, name="notes.txt")], ["music", "music_box", "unused"])
    assert found == {"music": {"downloads": 12, "updated": "2027-01-01"}, "music_box": {"downloads": 2, "updated": "2027-01-01"}}


def test_only_what_has_no_release_yet_gets_one(monkeypatch):
    what, some = releases.entries(json.loads((REPO / "index.json").read_text(encoding="utf-8")))
    missing, cut_off = some[0], some[1]
    there = [_release(f"{e['id']}-{e['version']}", 0) for e in some[1:]]
    there[0]["assets"] = []
    called = []
    monkeypatch.setattr(releases, "PAUSE", 0)
    monkeypatch.setattr(releases, "releases", lambda: there)
    monkeypatch.setattr(releases, "run", lambda *args: called.append(args) or "")
    releases.publish()
    made = [args[2:4] for args in called if args[0] == "gh"]
    assert made == [("create", f"{missing['id']}-{missing['version']}"), ("upload", f"{cut_off['id']}-{cut_off['version']}")]


def test_the_index_points_at_the_release():
    _what, some = releases.entries(json.loads((REPO / "index.json").read_text(encoding="utf-8")))
    for entry in some:
        tag = f"{entry['id']}-{entry['version']}"
        assert entry["release"].endswith(f"/releases/download/{tag}/{tag}.zip") and (REPO / entry["download"]).name == f"{tag}.zip"
