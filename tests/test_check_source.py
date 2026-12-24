"""The check on other people's sources finds what it is for, and never runs what it fetched."""

from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

import pytest
from PIL import Image

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import check_source  # noqa: E402

MANIFEST = {"id": "clock", "name": "Clock", "version": "1.0.0", "api": 3, "kind": "tool", "author": "Someone",
            "license": "MIT", "tags": ["Time"], "icon": "icon.png", "banner": "banner.png",
            "description": "A clock in the corner of the window. It can be dragged about."}


@pytest.fixture
def source(tmp_path):
    """Write a source with one extension in it. Returns the path of its index."""
    def make(entry: dict | None = None, manifest: dict | None = None, files: dict | None = None, **index) -> str:
        Image.new("RGB", (256, 256)).save(tmp_path / "icon.png")
        Image.new("RGB", (1200, 412)).save(tmp_path / "banner.png")
        said = {**MANIFEST, **(manifest or {})}
        with zipfile.ZipFile(tmp_path / "clock.zip", "w") as zf:
            zf.writestr("clock/manifest.json", json.dumps(said))
            zf.write(tmp_path / "icon.png", "clock/icon.png")
            zf.write(tmp_path / "banner.png", "clock/banner.png")
            for name, text in {"clock/__init__.py": "from playrax.api import Extension\n", **(files or {})}.items():
                zf.writestr(name, text)
        digest = hashlib.sha256((tmp_path / "clock.zip").read_bytes()).hexdigest()
        listed = {**MANIFEST, "repository": "https://example.com/clock", "download": "clock.zip", "sha256": digest,
                  **(entry or {})}
        (tmp_path / "index.json").write_text(json.dumps({
            "name": "Someone's things", "description": "Clocks.", "homepage": "https://example.com",
            "extensions": [listed], **index}))
        return str(tmp_path / "index.json")
    return make


def test_one_that_has_everything(source):
    report = check_source.check(source())
    assert report.wrong == [] and report.read == []


@pytest.mark.parametrize("entry, complaint", [
    ({"icon": ""}, "has no icon"), ({"banner": "icon.png"}, "its banner is 256x256"),
    ({"description": "A clock."}, "needs a description"), ({"author": "Playrax"}, "says that Playrax made it"),
    ({"tags": []}, "has no tags"), ({"license": ""}, "needs a license"), ({"repository": ""}, "where its code can be read"),
    ({"sha256": ""}, "has no sha256"), ({"sha256": "0" * 64}, "not the one its sha256 is of"),
    ({"version": "2.0.0"}, "the index says version '2.0.0'"), ({"id": "osu"}, "the id of an official one"),
    ({"download": "gone.zip"}, "could not be fetched")])
def test_what_is_missing_is_said(source, entry, complaint):
    assert any(complaint in line for line in check_source.check(source(entry)).wrong)


@pytest.mark.parametrize("files, complaint", [
    ({"../out.py": "x"}, "outside its folder"),
    ({"clock/more.py": "from playrax.core import paths\n"}, "imports the launcher's internals")])
def test_what_is_wrong_in_the_archive_is_said(source, files, complaint):
    assert any(complaint in line for line in check_source.check(source(files=files)).wrong)


def test_it_points_at_code_and_does_not_run_it(source, tmp_path):
    touched = tmp_path / "ran"
    code = (f"open({str(touched)!r}, 'w')\nimport base64\nexec(base64.b64decode('eA=='))\n"
            "KEYS = '~/.ssh/id_ed25519'\nURL = 'https://example.org/x'\n")
    report = check_source.check(source(files={"clock/__init__.py": code, "clock/tool.exe": "MZ"}))
    said = "\n".join(report.read)
    assert "clock: __init__.py:3 runs code it puts together itself" in said and "secrets are kept" in said
    assert "tool.exe is a program nobody can read" in said and "example.org" in said
    assert not touched.exists()


def test_a_name_that_pretends(source):
    assert any("taken for Playrax's own" in w for w in check_source.check(source(name="Playrax Extensions 2")).wrong)


def test_a_comment_cannot_get_out_of_its_box():
    report = check_source.Report()
    report.bad("x", "``` @someone\n# Big")
    text = check_source.written("https://example.com/`", report, fenced=True)
    assert text.count("```") == 2 and "\n# Big" not in text


def test_the_address_is_taken_from_the_request():
    body = "### Address of your index.json\n\nhttps://example.com/index.json\n\n### Where\n\nhttps://example.com/code"
    assert check_source.asked_for(body) == "https://example.com/index.json" and check_source.asked_for("") == ""


def test_the_list_of_other_sources_is_in_order():
    listed = json.loads((REPO / "sources.json").read_text(encoding="utf-8"))
    for item in listed:
        assert set(item) >= {"name", "url", "homepage", "description"} and item["url"].startswith("https://")
    assert json.loads((REPO / "index.json").read_text(encoding="utf-8"))["sources"] == listed
