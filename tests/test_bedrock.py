"""Minecraft Bedrock: BedrockOnLinux driven from Playrax, not around it.

The point of this extension is that nothing of BedrockOnLinux's own interface
ever appears: no AppImage, no second launcher window, nothing written outside
Playrax's folder for this game. These check that, and check the protocol the
two talk over.

The tests that would download the engine or ask Microsoft anything are marked
``network``; the rest run offline against a stand-in zipapp.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from conftest import load_extension


@pytest.fixture(scope="module")
def bedrock():
    return load_extension("minecraft_bedrock")


@pytest.fixture
def runtime(bedrock, tmp_path, monkeypatch):
    """The runtime, pointed at a folder of its own for the test."""
    module = bedrock.runtime
    monkeypatch.setattr(module, "BASE", tmp_path)
    monkeypatch.setattr(module, "RUNTIME_DIR", tmp_path / "runtime")
    monkeypatch.setattr(module, "BOL_HOME", tmp_path / "home")
    monkeypatch.setattr(module, "STATE_FILE", tmp_path / "runtime.json")
    return module


def _fake_zipapp(runtime, answers: dict) -> Path:
    """A zipapp with just enough ``bol`` in it to answer the probe."""
    runtime.RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    path = runtime.RUNTIME_DIR / "bedrock-on-linux-9.9.9.pyz"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("bol/__init__.py", "")
        zf.writestr("bol/config.py", "import os\nfrom pathlib import Path\n"
                                     "VERSION = '9.9.9'\n"
                                     "DATA = Path(os.environ['BOL_HOME'])\n")
        zf.writestr("bol/util.py", f"def load_settings(): return {answers.get('settings', {})!r}\n")
        zf.writestr("bol/auth.py",
                    f"def msa_signed_in(): return {answers.get('signed_in', False)!r}\n"
                    f"def msa_gamertag(): return {answers.get('gamertag', '')!r}\n"
                    "def msa_logout(): pass\n")
        zf.writestr("bol/games.py",
                    f"def list_editions(beta=True): return {answers.get('editions', [])!r}\n"
                    f"def list_versions(e, ignore_cache=False): return {answers.get('versions', [])!r}\n"
                    f"def installed_builds(with_size=True): return {answers.get('builds', [])!r}\n"
                    "def mc_version_str(p): return '1.2.3'\n")
        zf.writestr("bol/xodus.py", "def signed_in(): return False\n")
        zf.writestr("bol/launch.py", "def direct_launch_readiness(): return []\n")
        zf.writestr("bol/gamesetup.py",
                    f"def diagnose(): return {answers.get('findings', [])!r}\n")
    runtime.save(version="9.9.9", file=path.name, checked=0)
    return path


# ── no AppImage, no second launcher ──────────────────────────────────────────
def test_nothing_reaches_for_an_appimage(bedrock):
    """An AppImage is 174 MB, wants libfuse, unpacks into the user's temp
    directory and brings its own launcher window. The zipapp is one megabyte
    and has none of those properties. Saying so in a comment is fine; asking
    for one is not."""
    import re
    folder = Path(bedrock.__file__).resolve().parent
    reaching = re.compile(r'"[^"]*\.AppImage[^"]*"|APPIMAGE_\w+|appimagetool')
    for path in sorted(folder.rglob("*.py")):
        code = "\n".join(line for line in path.read_text(encoding="utf-8").splitlines()
                          if not line.lstrip().startswith("#"))
        assert not reaching.search(code), f"{path.name} still reaches for an AppImage"


def test_playing_runs_the_game_and_not_a_launcher_window(runtime):
    """``play`` starts Minecraft and waits on it – one process, no window."""
    _fake_zipapp(runtime, {})
    cmd, env, cwd = runtime.play_command()
    assert cmd[-1] == "play"
    assert cmd[0] == runtime.interpreter()
    assert "gui" not in cmd
    assert env["BOL_NO_GUI"] == "1"


def test_everything_it_writes_stays_in_playraxs_folder(runtime, tmp_path):
    _fake_zipapp(runtime, {})
    _cmd, env, cwd = runtime.command(["doctor"])
    assert env["BOL_HOME"] == str(tmp_path / "home")
    assert Path(env["XDG_CACHE_HOME"]) == tmp_path / "cache"
    assert Path(cwd) == tmp_path
    # and the zipapp is importable, which is what lets the probe ask it things
    assert str(runtime.zipapp()) in env["PYTHONPATH"]


# ── the probe protocol ───────────────────────────────────────────────────────
def test_the_probe_answers_in_json(runtime):
    _fake_zipapp(runtime, {"signed_in": True, "gamertag": "Steve",
                           "settings": {"game_dir": "", "mc_edition": "release"}})
    state = runtime.probe("state")
    assert state["bol_version"] == "9.9.9"
    assert state["signed_in"] is True and state["gamertag"] == "Steve"
    assert state["playable"] is False


def test_the_probe_lists_editions_and_builds(runtime):
    _fake_zipapp(runtime, {
        "editions": [{"id": "release", "name": "Minecraft for Windows"}],
        "versions": [{"version": "1.26.51.1", "installed": False}],
        "builds": [{"version": "1.2.3", "name": "MC", "path": "/x", "size": 1024,
                    "in_use": False, "playable": True, "managed": True, "edition": "release"}]})
    assert runtime.probe("editions")["editions"][0]["id"] == "release"
    assert runtime.probe("versions", "release")["versions"][0]["version"] == "1.26.51.1"
    assert runtime.probe("builds")["builds"][0]["size"] == 1024


def test_what_bedrockonlinux_prints_never_lands_in_the_answer(runtime):
    """Its logger writes to stdout, which here is the channel carrying JSON."""
    runtime.RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    path = runtime.RUNTIME_DIR / "bedrock-on-linux-9.9.9.pyz"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("bol/__init__.py", "")
        zf.writestr("bol/config.py", "import os, sys\nfrom pathlib import Path\n"
                                     "print('chatty import noise')\n"
                                     "VERSION = '9.9.9'\nDATA = Path(os.environ['BOL_HOME'])\n")
        zf.writestr("bol/util.py", "def load_settings(): return {}\n")
        zf.writestr("bol/auth.py", "print('more noise')\n"
                                   "def msa_signed_in(): return False\n"
                                   "def msa_gamertag(): return ''\n")
        zf.writestr("bol/games.py", "def mc_version_str(p): return ''\n")
        zf.writestr("bol/xodus.py", "def signed_in(): return False\n")
        zf.writestr("bol/launch.py", "def direct_launch_readiness(): return []\n")
    runtime.save(version="9.9.9", file=path.name, checked=0)
    assert runtime.probe("state")["bol_version"] == "9.9.9"


AUTH_TALKS = "\n".join([
    "import time",
    "def msa_signed_in(): return False",
    "class NativeAuth:",
    "    def signed_in(self): return False",
    "    def _flow(self, on_auth, on_online, epoch=None):",
    "        print('bol says something on stdout first')",
    "        on_auth('https://example.com/link', 'ABCD-1234')",
    "        print('and again, while waiting')",
    "        time.sleep(0.2)",
    "        on_online()",
])

AUTH_WAITS = "\n".join([
    "import time",
    "def msa_signed_in(): return False",
    "class NativeAuth:",
    "    def signed_in(self): return False",
    "    def _flow(self, on_auth, on_online, epoch=None):",
    "        on_auth('https://example.com/link', 'WAITING')",
    "        time.sleep(600)",
])

CONFIG = "\n".join([
    "import os",
    "from pathlib import Path",
    "VERSION = '9.9.9'",
    "DATA = Path(os.environ['BOL_HOME'])",
])


def _auth_zipapp(runtime, auth_source: str):
    runtime.RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    path = runtime.RUNTIME_DIR / "bedrock-on-linux-9.9.9.pyz"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("bol/__init__.py", "")
        zf.writestr("bol/config.py", CONFIG)
        zf.writestr("bol/auth.py", auth_source)
    runtime.save(version="9.9.9", file=path.name, checked=0)
    return path


def test_an_event_reaches_playrax_while_the_answer_is_still_coming(runtime):
    """The sign-in code has to arrive *during* the wait, not after it.

    It used to go to stderr: descriptor 1 was pointed at stderr to swallow
    BedrockOnLinux's own printing, and that swallowed the probe's own
    output with it — so the window sat empty while Microsoft waited for a
    code nobody could see.
    """
    _auth_zipapp(runtime, AUTH_TALKS)
    seen = []
    result = runtime.probe("login", timeout=60,
                           on_event=lambda kind, payload: seen.append((kind, payload)))
    assert ("code", {"url": "https://example.com/link", "code": "ABCD-1234"}) in seen
    assert result.get("signed_in") is True


def test_a_question_can_be_called_off(runtime):
    """Closing the sign-in window has to stop the sign-in, not hide it."""
    import threading
    from playrax.api.run import Cancelled
    _auth_zipapp(runtime, AUTH_WAITS)
    held = {}

    def stop_it(kind, payload):
        if kind == "code":
            threading.Timer(0.2, held["asking"].stop).start()

    with pytest.raises(Cancelled):
        runtime.probe("login", timeout=60, on_event=stop_it,
                      started=lambda asking: held.__setitem__("asking", asking))
    assert held["asking"].process.poll() is not None, "the sign-in was left running"

def test_a_probe_that_fails_says_why(runtime):
    runtime.RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    path = runtime.RUNTIME_DIR / "bedrock-on-linux-9.9.9.pyz"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("bol/__init__.py", "")
        zf.writestr("bol/config.py", "raise RuntimeError('the engine is broken')\n")
    runtime.save(version="9.9.9", file=path.name, checked=0)
    with pytest.raises(runtime.ProbeError, match="broken"):
        runtime.probe("state")


def test_a_page_never_falls_over_because_a_probe_did(runtime):
    """Drawing a page is not a job; a failed question shows as no answer."""
    runtime.RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    path = runtime.RUNTIME_DIR / "bedrock-on-linux-9.9.9.pyz"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("bol/__init__.py", "")
        zf.writestr("bol/config.py", "raise RuntimeError('nope')\n")
    runtime.save(version="9.9.9", file=path.name, checked=0)
    assert runtime.quiet_probe("state", default={"fell_back": True}) == {"fell_back": True}
    assert runtime.status()["playable"] is False


def test_nothing_can_be_run_before_the_engine_is_there(runtime):
    from playrax.api.run import StepError
    with pytest.raises(StepError, match="not installed"):
        runtime.command(["play"])


# ── what the setup command asks for ──────────────────────────────────────────
@pytest.mark.parametrize("edition,build,force,expected", [
    ("release", "1.26.51.1", False, ["setup", "--mc", "release", "--version", "1.26.51.1"]),
    ("preview", "1.26.0.1", False,
     ["setup", "--mc", "preview", "--version", "1.26.0.1", "--beta"]),
    ("release", "", True, ["setup", "--mc", "release", "--force"]),
])
def test_setup_asks_for_exactly_the_build_that_was_picked(runtime, edition, build, force, expected):
    assert runtime.setup_args(edition, build, force=force) == expected


# ── the game's own state ─────────────────────────────────────────────────────
def test_the_game_says_what_is_still_missing(bedrock, runtime, monkeypatch):
    controller = bedrock.MinecraftBedrock()
    monkeypatch.setattr(runtime, "status", lambda: {
        "signed_in": False, "playable": False, "pending": ["a", "b"]})
    monkeypatch.setattr(controller, "installed", lambda: True)
    assert "Sign in" in controller.status_text()
    monkeypatch.setattr(runtime, "status", lambda: {
        "signed_in": True, "playable": False, "pending": ["a"]})
    assert "build" in controller.status_text()
    monkeypatch.setattr(runtime, "status", lambda: {
        "signed_in": True, "playable": True, "pending": [], "mc_version": "1.2.3"})
    assert "1.2.3" in controller.status_text()


def test_the_game_cannot_be_started_into_a_failure(bedrock, runtime, monkeypatch):
    """A gate where Play would be, so the button opens the page that fixes it."""
    controller = bedrock.MinecraftBedrock()
    monkeypatch.setattr(controller, "installed", lambda: True)
    monkeypatch.setattr(runtime, "status", lambda: {"pending": ["no account"]})
    gate = controller.gate()
    assert gate is not None and callable(gate[1])
    monkeypatch.setattr(runtime, "status", lambda: {"pending": []})
    assert controller.gate() is None


def test_the_page_is_in_properties_not_a_tab(bedrock):
    """Everything about setting the game up lives where every game's does."""
    controller = bedrock.MinecraftBedrock()
    assert [title for title, _factory in controller.properties_pages()] == ["Minecraft"]
    assert controller.tabs() == []


# ── against the real project ─────────────────────────────────────────────────
@pytest.mark.network
def test_the_published_zipapp_is_what_playrax_downloads(runtime):
    """Not the AppImage, not the deb: the one-megabyte zipapp."""
    release = runtime.latest_release()
    assert runtime._asset(release, ".pyz") is not None
    assert runtime._asset(release, "SHA256SUMS") is not None


@pytest.mark.network
def test_the_real_engine_answers_the_probe(runtime):
    from playrax.api.run import Progress
    version = runtime.fetch(Progress())
    assert version and runtime.installed()
    state = runtime.probe("state")
    assert state["bol_version"] == version
    assert Path(state["data"]) == runtime.BOL_HOME
    editions = runtime.probe("editions", "--beta")["editions"]
    assert {e["id"] for e in editions} >= {"release", "preview"}
