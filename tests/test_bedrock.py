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
    "import threading, time",
    "class NativeAuth:",
    "    def signed_in(self): return False",
    "    def stop(self): pass",
    "    def start(self, on_online=None, on_page=None, **_more):",
    "        def flow():",
    "            print('bol says something on stdout first')",
    "            on_page()",
    "            print('and again, while waiting')",
    "            time.sleep(0.2)",
    "            on_online()",
    "        threading.Thread(target=flow, daemon=True).start()",
])

AUTH_WAITS = "\n".join([
    "class NativeAuth:",
    "    def signed_in(self): return False",
    "    def stop(self): pass",
    "    def start(self, on_page=None, **_more): on_page()",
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
    """What is going on has to arrive *during* the wait, not after it.

    It used to go to stderr: descriptor 1 was pointed at stderr to swallow
    BedrockOnLinux's own printing, and that swallowed the probe's own
    output with it — so the window sat empty while Microsoft waited.
    """
    _auth_zipapp(runtime, AUTH_TALKS)
    seen = []
    result = runtime.probe("login", timeout=60,
                           on_event=lambda kind, payload: seen.append((kind, payload)))
    assert ("page", {}) in seen
    assert result.get("signed_in") is True


def test_a_question_can_be_called_off(runtime):
    """Closing the sign-in window has to stop the sign-in, not hide it."""
    import threading
    from playrax.api.run import Cancelled
    _auth_zipapp(runtime, AUTH_WAITS)
    held = {}

    def stop_it(kind, payload):
        if kind == "page":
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


# ── selecting the game must not cost a subprocess ────────────────────────────
# Playrax asks a game several times over whenever it draws it: is it installed,
# what does its status line say, which mode is the Play button in, is a gate in
# the way. Each of those used to spawn a throwaway interpreter and import
# BedrockOnLinux, a quarter of a second at a time, on the interface thread –
# so picking this game out of the library froze the window for about a second
# while every other game was instant. Every one of those answers is in four
# small files that Playrax itself put there.
def _bol_home(runtime, *, token: str = "", settings: dict | None = None,
              gamertag: str = "", store: bool = False) -> None:
    """Write the state BedrockOnLinux would have written."""
    home = runtime.BOL_HOME
    home.mkdir(parents=True, exist_ok=True)
    (home / "settings.json").write_text(json.dumps(settings or {}))
    if token:
        (home / "msa").mkdir(exist_ok=True)
        (home / "msa" / "token.json").write_text(json.dumps({"refresh_token": token}))
    if gamertag:
        (home / "winegdk-preauth").mkdir(exist_ok=True)
        (home / "winegdk-preauth" / "device.json").write_text(
            json.dumps({"xbl_gamertag": gamertag}))
    if store:
        (home / "xodus-home").mkdir(exist_ok=True)
        (home / "xodus-home" / ".xodus-keyring.ron").write_bytes(
            b'(entries:{"user-tokens":"..."})')


def test_the_state_is_read_from_files_and_starts_nothing(runtime, monkeypatch):
    _fake_zipapp(runtime, {})
    game = runtime.BASE / "builds" / "release"
    game.mkdir(parents=True)
    (game / "Minecraft.Windows.exe").write_bytes(b"MZ")
    _bol_home(runtime, token="refresh", gamertag="Steve", store=True,
              settings={"game_dir": str(game), "mc_version": "1.26.51.1",
                        "mc_edition": "release", "proton_source": "winegdk"})

    def refuse(*_a, **_kw):
        raise AssertionError("drawing the library must not start a process")

    monkeypatch.setattr(runtime.subprocess, "Popen", refuse)
    state = runtime.status()
    assert state["signed_in"] is True
    assert state["gamertag"] == "Steve"
    assert state["store_signed_in"] is True
    assert state["playable"] is True
    assert state["mc_version"] == "1.26.51.1"
    assert state["pending"] == []


def test_what_is_missing_is_named_without_asking_bedrockonlinux(runtime, monkeypatch):
    _fake_zipapp(runtime, {})
    _bol_home(runtime)
    monkeypatch.setattr(runtime.subprocess, "Popen",
                        lambda *a, **k: pytest.fail("no process here either"))
    pending = runtime.status()["pending"]
    assert pending == [runtime.NO_BUILD, runtime.NO_ACCOUNT]


def test_the_probe_still_gets_the_last_word(runtime):
    """The files are the fast answer; BedrockOnLinux remains the authority."""
    _fake_zipapp(runtime, {"signed_in": True, "gamertag": "Alex",
                           "settings": {"game_dir": "", "mc_edition": "preview"}})
    _bol_home(runtime)                       # the files say nobody is signed in
    assert runtime.status()["signed_in"] is False
    runtime.confirm()
    assert runtime.status()["signed_in"] is True
    assert runtime.status()["gamertag"] == "Alex"
    runtime.forget_confirmation()
    assert runtime.status()["signed_in"] is False


def test_the_fast_answer_agrees_with_the_slow_one(runtime):
    """The two have to say the same thing, or the page corrects itself visibly."""
    game = runtime.BASE / "builds" / "release"
    game.mkdir(parents=True)
    (game / "Minecraft.Windows.exe").write_bytes(b"MZ")
    settings = {"game_dir": str(game), "mc_edition": "release", "proton_source": "winegdk"}
    _fake_zipapp(runtime, {"signed_in": True, "gamertag": "Steve", "settings": settings})
    _bol_home(runtime, token="refresh", gamertag="Steve",
              settings={**settings, "mc_version": "1.2.3"})

    fast, slow = runtime.local_status(), runtime.probe("state")
    for key in ("signed_in", "gamertag", "game_dir", "playable", "edition",
                "proton_source", "mc_version", "store_signed_in"):
        assert fast[key] == slow[key], key


# ── signing in to Microsoft ──────────────────────────────────────────────────
def _sign_in_zipapp(runtime, flow: str) -> None:
    """A BedrockOnLinux whose sign-in does what ``flow`` says, with the calls its real one has."""
    runtime.RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    path = runtime.RUNTIME_DIR / "bedrock-on-linux-9.9.9.pyz"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("bol/__init__.py", "")
        zf.writestr("bol/xodus.py", "")
        zf.writestr("bol/auth.py", "import shutil, subprocess, threading\n"
                                   "class NativeAuth:\n"
                                   "    def signed_in(self): return False\n"
                                   "    def stop(self): pass\n"
                                   "    def start(self, on_auth=None, on_online=None, on_window=None, on_failed=None, on_page=None, on_progress=None):\n"
                                   "        def flow():\n" + "".join(f"            {line}\n" for line in flow.splitlines()) +
                                   "        threading.Thread(target=flow, daemon=True).start()\n")
    runtime.save(version="9.9.9", file=path.name, checked=0)


def test_the_sign_in_says_what_is_going_on(runtime):
    _sign_in_zipapp(runtime, "on_progress('Downloading… 1 of 2 MB')\non_window()\non_page()\non_online()")
    heard = []
    assert runtime.probe("login", on_event=lambda kind, payload: heard.append((kind, payload.get("text", "")))) == {"signed_in": True}
    assert [h for h in heard if h[0] != "line"] == [("progress", "Downloading… 1 of 2 MB"), ("window", ""), ("page", "")]


def test_a_sign_in_that_fails_says_why(runtime):
    _sign_in_zipapp(runtime, "on_window()\non_failed('The window was closed.')")
    with pytest.raises(runtime.ProbeError, match="The window was closed"):
        runtime.probe("login")


def test_signing_in_never_asks_for_the_systems_password(runtime):
    """xodus-cli reads the serial number of the computer through pkexec, and does as well without."""
    _sign_in_zipapp(runtime, "done = subprocess.run(['pkexec', 'cat', '/sys/firmware/dmi/entries/1-0/raw'], capture_output=True)\n"
                             "on_progress(f\"{done.returncode} {shutil.which('pkexec')}\")\non_online()")
    heard = []
    runtime.probe("login", on_event=lambda kind, payload: heard.append(payload.get("text", "")))
    code, where = next(h for h in heard if "pkexec" in h).split(" ", 1)
    assert code == "126" and "playrax-bedrock-" in where
    assert not Path(where).exists()                                  # and it is gone with the sign-in


def _page(manager, monkeypatch, state, versions):
    """Bedrock's page as it is with these builds, asking nobody."""
    ctl = manager.extensions["minecraft_bedrock"].instance.game
    module = __import__(type(ctl).__module__ + ".page", fromlist=["x"])
    monkeypatch.setattr(ctl.api.jobs, "run_async", lambda *a, **k: None)
    monkeypatch.setattr(ctl, "busy", lambda: False)
    widget = module.BedrockPage(ctl)
    widget.edition.blockSignals(True)
    widget.edition.addItem("Release", "release")
    widget.edition.blockSignals(False)
    widget._got_state({"signed_in": True, "store_signed_in": True, "edition": "release", "playable": bool(state), "mc_version": state})
    widget.versions = [{"version": v, "installed": i} for v, i in versions]
    widget.version.clear()
    for v, _i in versions:
        widget.version.addItem(v, v)
    return ctl, widget


def test_the_button_says_what_it_would_do_with_a_build(bedrock, runtime, qapp, manager, monkeypatch):
    """It offered to install what was installed."""
    ctl, widget = _page(manager, monkeypatch, "1.26.70.0", [("1.26.71.1", False), ("1.26.70.0", True), ("1.26.60.0", True), ("1.26.50.0", False)])

    def said(build):
        widget.version.setCurrentIndex(widget.version.findData(build))
        return None if widget.install_btn.isHidden() else widget.install_btn.text()
    assert [said(v["version"]) for v in widget.versions] == ["Update to this build", None, "Play this one", "Install this build"]
    assert widget.version_note.text() == "Playing build 1.26.70.0. 1.26.71.1 is newer."
    monkeypatch.setattr(ctl, "busy", lambda: True)
    widget._say_what_install_does()
    assert widget.install_btn.text() == "Working on it…" and not widget.install_btn.isEnabled()
    widget.deleteLater()


def test_one_sign_in_is_offered_and_not_two(bedrock, runtime, qapp, manager, monkeypatch):
    _ctl, widget = _page(manager, monkeypatch, "", [])
    widget._got_state({"signed_in": False, "store_signed_in": False})
    assert not widget.signin_btn.isHidden() and widget.store_btn.isHidden() and not widget.version_locked.isHidden()
    widget._got_state({"signed_in": True, "store_signed_in": False})
    assert widget.signin_btn.isHidden() and not widget.store_btn.isHidden()
    widget.deleteLater()


def test_closing_a_sign_in_does_not_hold_the_window(runtime):
    """Closing has to return at once; the waiting happens somewhere else."""
    import time
    _fake_zipapp(runtime, {})
    runtime.RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    slow = runtime.RUNTIME_DIR / "slow.py"
    slow.write_text("import signal, time\n"
                    "signal.signal(signal.SIGTERM, lambda *_: time.sleep(30))\n"
                    "time.sleep(60)\n")
    process = subprocess.Popen([sys.executable, str(slow)], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE)
    asking = runtime.Asking(process)
    started = time.monotonic()
    asking.stop()
    took = time.monotonic() - started
    assert took < 1.0, f"closing the dialog blocked for {took:.1f}s"
    assert asking.cancelled is True
    process.kill()
    process.wait()


# ── the download, and being able to watch it ─────────────────────────────────
# Several gigabytes from the Microsoft Store, and it used to report nothing at
# all: BedrockOnLinux's command line takes no progress callback, so the
# downloader drew its bars on a terminal that was not there and the bar in
# Playrax sat still for the whole of it. Worse, Stop could not be pressed,
# because nothing was reading while it was quiet.
def _setup_zipapp(runtime, *, steps: int = 5, hang: bool = False) -> None:
    runtime.RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    path = runtime.RUNTIME_DIR / "bedrock-on-linux-9.9.9.pyz"
    settings = runtime.BOL_HOME / "settings.json"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("bol/__init__.py", "")
        zf.writestr("bol/config.py", "import os\nfrom pathlib import Path\n"
                                     "VERSION = '9.9.9'\nDATA = Path(os.environ['BOL_HOME'])\n")
        zf.writestr("bol/util.py",
                    "import json\n"
                    f"def load_settings():\n"
                    f"    try: return json.loads(open({str(settings)!r}).read())\n"
                    "    except Exception: return {}\n")
        zf.writestr("bol/games.py",
                    "def list_editions(beta=True):\n"
                    "    return [{'id': 'release', 'name': 'Minecraft for Windows'},\n"
                    "            {'id': 'preview', 'name': 'Preview'}]\n")
        zf.writestr("bol/gamesetup.py",
                    "import json, sys, time\n"
                    "from .config import DATA\n"
                    "def do_setup(game_dir=None, mc_edition=None, mc_version=None,\n"
                    "             proton_tag=None, force=False, progress=None):\n"
                    "    print('info   Installing Minecraft', mc_version, file=sys.stderr)\n"
                    f"    for i in range({steps} + 1):\n"
                    f"        if progress: progress(i * (2 << 30) // {steps}, 2 << 30)\n"
                    "        time.sleep(0.02)\n"
                    + ("    time.sleep(120)\n" if hang else "") +
                    "    DATA.mkdir(parents=True, exist_ok=True)\n"
                    "    (DATA / 'settings.json').write_text(json.dumps(\n"
                    "        {'game_dir': str(DATA / 'game'), 'mc_version': mc_version,\n"
                    "         'mc_edition': (mc_edition or {}).get('id', '')}))\n")
    runtime.save(version="9.9.9", file=path.name, checked=0)


def test_the_download_reports_how_far_along_it_is(runtime):
    from playrax.api.run import Progress

    _setup_zipapp(runtime, steps=5)
    seen: list[tuple[int, int]] = []
    lines: list[str] = []
    progress = Progress(report=lambda text, done, total: seen.append((done, total)),
                        log_line=lines.append)
    answer = runtime.install_build(progress, "release", "1.26.51.1")

    assert answer["game_dir"].endswith("game")
    assert len(seen) >= 5, f"the bar only moved {len(seen)} times"
    assert seen[-1][0] == seen[-1][1] > 0, "it never reached the end"
    assert [d for d, _t in seen] == sorted(d for d, _t in seen), "it went backwards"
    # and what BedrockOnLinux said about itself arrived while it was saying it
    assert any("Installing Minecraft" in line for line in lines)


def test_the_edition_is_looked_up_the_way_bedrockonlinux_does(runtime):
    """``do_setup`` wants the catalogue entry, not the id – passing the id
    raised ``TypeError: string indices must be integers`` and the whole
    download died on its first line."""
    from playrax.api.run import Progress

    _setup_zipapp(runtime, steps=1)
    runtime.install_build(Progress(), "release", "1.26.51.1")
    import json as _json
    saved = _json.loads((runtime.BOL_HOME / "settings.json").read_text())
    assert saved["mc_edition"] == "release"


def test_an_unknown_edition_says_so_rather_than_failing_obscurely(runtime):
    from playrax.api.run import Progress

    _setup_zipapp(runtime, steps=1)
    with pytest.raises(runtime.ProbeError, match="no Minecraft edition"):
        runtime.install_build(Progress(), "nonsense", "1.0.0")


def test_a_download_can_be_stopped_while_it_is_quiet(runtime):
    """The long silent stretch in the middle is exactly when Stop is pressed."""
    import threading
    import time as _time
    from playrax.api.run import Cancelled, Progress

    _setup_zipapp(runtime, steps=2, hang=True)
    progress = Progress()
    outcome: dict = {}

    def go():
        try:
            runtime.install_build(progress, "release", "1.26.51.1")
        except Cancelled:
            outcome["cancelled"] = True
        except Exception as exc:                        # noqa: BLE001 – recorded
            outcome["error"] = exc

    worker = threading.Thread(target=go)
    worker.start()
    _time.sleep(1.5)                                    # it is well into the quiet part
    started = _time.monotonic()
    progress.cancel.set()
    worker.join(timeout=30)
    took = _time.monotonic() - started
    assert not worker.is_alive()
    assert outcome.get("cancelled"), outcome
    assert took < 20, f"Stop took {took:.0f}s"


# ── the graphics block ───────────────────────────────────────────────────────
# BedrockOnLinux refuses to launch after a Minecraft GPU session that never
# came back, and the refusal is printed where Playrax was not looking — so the
# game simply stopped starting, with the library still saying "Ready". These
# check that the state is read, and read cheaply: the marker, a boot id and a
# signal of nothing, with no process started.
def _marker(runtime, **fields) -> None:
    runtime.BOL_HOME.mkdir(parents=True, exist_ok=True)
    (runtime.BOL_HOME / runtime.GPU_MARKER[0]).write_text(json.dumps(
        {"version": 2, "phase": "running", **fields}))


def test_no_marker_is_not_a_block(runtime):
    _fake_zipapp(runtime, {})
    _bol_home(runtime)
    assert runtime.gpu_block_locally()["gpu_blocked"] is False
    assert runtime.status()["gpu_blocked"] is False


def test_a_marker_from_a_previous_boot_blocks_and_can_be_cleared(runtime, monkeypatch):
    _fake_zipapp(runtime, {})
    _bol_home(runtime)
    monkeypatch.setattr(runtime.subprocess, "Popen",
                        lambda *a, **k: pytest.fail("deciding this must not cost a process"))
    _marker(runtime, boot_id="a-boot-that-has-been-and-gone", launcher_pid=999999)
    state = runtime.gpu_block_locally()
    assert state["gpu_blocked"] is True
    assert state["gpu_can_acknowledge"] is True
    # And it is the first thing the library is told about.
    assert runtime.status()["pending"][0] == runtime.GPU_BLOCKED


def test_a_marker_from_this_boot_blocks_and_asks_for_a_reboot(runtime, monkeypatch):
    """Clearing a fault from the boot it happened on is the unsafe case."""
    _fake_zipapp(runtime, {})
    _bol_home(runtime)
    monkeypatch.setattr(runtime, "_boot_id", lambda: "this-boot")
    _marker(runtime, boot_id="this-boot", launcher_pid=999999)
    state = runtime.gpu_block_locally()
    assert state["gpu_blocked"] is True
    assert state["gpu_can_acknowledge"] is False
    assert runtime.status()["pending"][0] == runtime.GPU_BLOCKED_THIS_BOOT


def test_a_marker_whose_launch_is_still_running_is_not_a_block(runtime, monkeypatch):
    """Minecraft running right now is the opposite of a problem."""
    _fake_zipapp(runtime, {})
    _bol_home(runtime)
    monkeypatch.setattr(runtime, "_boot_id", lambda: "this-boot")
    _marker(runtime, boot_id="this-boot", launcher_pid=os.getpid())
    assert runtime.gpu_block_locally()["gpu_blocked"] is False


def test_a_marker_that_cannot_prove_its_boot_is_not_clearable(runtime):
    _fake_zipapp(runtime, {})
    _bol_home(runtime)
    _marker(runtime, launcher_pid=999999)            # no boot_id at all
    state = runtime.gpu_block_locally()
    assert state["gpu_blocked"] is True
    assert state["gpu_can_acknowledge"] is False


def test_the_block_stops_an_otherwise_ready_game(runtime):
    """The case that looked like nothing: signed in, a build installed, and Play
    leading nowhere. ``pending`` is what ``gate()`` reads, so the block has to
    reach it even when everything else about the game is in order."""
    _fake_zipapp(runtime, {})
    game = runtime.BASE / "builds" / "release"
    game.mkdir(parents=True)
    (game / "Minecraft.Windows.exe").write_bytes(b"MZ")
    _bol_home(runtime, token="refresh", gamertag="Steve", store=True,
              settings={"game_dir": str(game), "mc_version": "1.26.51.1",
                        "mc_edition": "release"})
    assert runtime.status()["pending"] == []          # ready, as it reads today

    _marker(runtime, boot_id="a-boot-that-has-been-and-gone", launcher_pid=999999)
    state = runtime.status()
    assert state["gpu_blocked"] is True
    assert state["playable"] is True                  # nothing is missing
    assert state["pending"] == [runtime.GPU_BLOCKED]  # and yet it cannot start


# ── BedrockOnLinux's own settings ────────────────────────────────────────────
# It keeps ``custom_env`` as one shell-quoted line and splits it with shlex, so
# a value with a space in it is one variable and not two.
def test_custom_env_is_read_the_way_bedrockonlinux_reads_it(runtime):
    assert runtime.env_pairs("DXVK_HUD=fps MANGOHUD=1") == {"DXVK_HUD": "fps",
                                                            "MANGOHUD": "1"}
    assert runtime.env_pairs('FOO="a b c" BAR=1') == {"FOO": "a b c", "BAR": "1"}
    assert runtime.env_pairs("") == {}
    assert runtime.env_pairs("   ") == {}
    # A token with no "=" in it is not a variable; BedrockOnLinux skips it.
    assert runtime.env_pairs("JUSTAWORD FOO=1") == {"FOO": "1"}


def test_an_unclosed_quote_reads_as_nothing_rather_than_a_guess(runtime):
    """BedrockOnLinux ignores the whole field and says so; showing none matches."""
    assert runtime.env_pairs('BROKEN="unclosed') == {}


def test_custom_env_survives_a_round_trip_through_the_table(runtime):
    for pairs in ({"DXVK_HUD": "fps"},
                  {"FOO": "a b c", "BAR": "1"},
                  {"QUOTED": 'say "hi"'},
                  {}):
        assert runtime.env_pairs(runtime.env_text(pairs)) == pairs


# ── is there a newer Minecraft? ──────────────────────────────────────────────
# "Update waiting" only ever meant BedrockOnLinux's own release, so a Minecraft
# build could arrive — or the game could update itself on launch, which it does
# — and the extension would go on saying the game was current.
def test_a_newer_build_in_the_catalogue_is_an_update(runtime):
    _fake_zipapp(runtime, {})
    game = runtime.BASE / "builds" / "release"
    game.mkdir(parents=True)
    (game / "Minecraft.Windows.exe").write_bytes(b"MZ")
    _bol_home(runtime, token="t", store=True,
              settings={"game_dir": str(game), "mc_version": "1.26.51.1",
                        "mc_edition": "release"})
    assert runtime.game_update_waiting() is False     # nothing known yet
    runtime.save(newest_build="1.26.52.3", game_checked=9e9)
    assert runtime.game_update_waiting() is True
    assert runtime.newer_build() == "1.26.52.3"


def test_the_installed_build_being_newest_is_not_an_update(runtime):
    _fake_zipapp(runtime, {})
    game = runtime.BASE / "builds" / "release"
    game.mkdir(parents=True)
    (game / "Minecraft.Windows.exe").write_bytes(b"MZ")
    _bol_home(runtime, settings={"game_dir": str(game), "mc_version": "1.26.52.3"})
    runtime.save(newest_build="1.26.52.3", game_checked=9e9)
    assert runtime.game_update_waiting() is False


def test_a_build_the_game_updated_itself_to_is_noticed(runtime):
    """BedrockOnLinux updates the build on launch, so the installed version can
    move without Playrax doing anything. Reading it back must not keep claiming
    the older one is current."""
    _fake_zipapp(runtime, {})
    game = runtime.BASE / "builds" / "release"
    game.mkdir(parents=True)
    (game / "Minecraft.Windows.exe").write_bytes(b"MZ")
    _bol_home(runtime, settings={"game_dir": str(game), "mc_version": "1.26.51.1"})
    runtime.save(newest_build="1.26.52.3", game_checked=9e9)
    assert runtime.game_update_waiting() is True
    # The game updates itself; the files now say so.
    _bol_home(runtime, settings={"game_dir": str(game), "mc_version": "1.26.52.3"})
    assert runtime.game_update_waiting() is False


def test_builds_are_compared_as_numbers_not_as_text(runtime):
    """``1.26.9`` is older than ``1.26.51``, which sorting as text gets wrong."""
    _fake_zipapp(runtime, {})
    _bol_home(runtime)
    runtime.save(newest_build="1.26.9.1", game_checked=9e9)
    assert not runtime.game_update_waiting(), "1.26.9 is older than 1.26.51"


def test_six_hours_going_by_is_not_an_update(runtime, monkeypatch):
    """The Play button said Update every time it had been a while since the last look."""
    _fake_zipapp(runtime, {})
    assert runtime.update_due() and not runtime.engine_update_waiting()
    monkeypatch.setattr(runtime, "latest_release", lambda: {"tag_name": "v9.9.9"})
    runtime.check_engine_update()
    assert not runtime.update_due() and not runtime.engine_update_waiting()
    runtime.save(checked=0)
    monkeypatch.setattr(runtime, "latest_release", lambda: {"tag_name": "v9.9.10"})
    runtime.check_engine_update()
    assert runtime.engine_update_waiting()


def test_a_question_that_never_ends_is_given_up_on(runtime):
    """The limit was only looked at once the probe had finished talking, which it never did."""
    import time
    _setup_zipapp(runtime, steps=1, hang=True)
    began = time.monotonic()
    with pytest.raises(runtime.ProbeError, match="did not answer"):
        runtime.probe("setup", "--mc", "release", timeout=1.0)
    assert time.monotonic() - began < 20


def test_a_checksum_that_cannot_be_read_stops_the_download(runtime, monkeypatch):
    import requests

    def down(*_a, **_k):
        raise requests.ConnectionError("no")
    monkeypatch.setattr(requests, "get", down)
    release = {"assets": [{"name": "SHA256SUMS", "browser_download_url": "https://x"}]}
    with pytest.raises(runtime.StepError, match="checksums"):
        runtime._published_sha256(release, "app.pyz")
    assert runtime._published_sha256({"assets": []}, "app.pyz") == ""


def test_a_sign_in_closed_before_it_started_is_still_stopped(bedrock, runtime, qapp, manager):
    ctl = manager.extensions["minecraft_bedrock"].instance.game
    signin = __import__(type(ctl).__module__ + ".signin", fromlist=["x"])
    dialog = signin.StoreSignIn(ctl)
    dialog.reject()
    stopped = []
    dialog._begun(type("A", (), {"stop": lambda self: stopped.append(1)})())
    assert stopped == [1]


def test_the_page_lists_each_build_once(bedrock, runtime, qapp, manager, monkeypatch):
    """Two answers to the same question, one after the other, drew the list twice."""
    ctl = manager.extensions["minecraft_bedrock"].instance.game
    page = __import__(type(ctl).__module__ + ".page", fromlist=["x"])
    waiting = []
    monkeypatch.setattr(ctl.api.jobs, "run_async",
                        lambda fn, *a, on_done=None, **k: waiting.append(on_done))
    widget = page.BedrockPage(ctl)
    waiting.clear()
    widget._load_builds()
    widget._load_builds()
    for answer in waiting:
        answer({"builds": [{"version": "1.26", "path": "/x", "managed": True, "playable": True}]})
    assert widget.builds_body.count() == 1


def test_asking_whether_an_update_waits_never_touches_the_network(runtime, monkeypatch):
    """Playrax asks this every time the game is drawn."""
    _fake_zipapp(runtime, {})
    _bol_home(runtime)
    monkeypatch.setattr(runtime.subprocess, "Popen",
                        lambda *a, **k: pytest.fail("the library must not start a probe"))
    monkeypatch.setattr(runtime.gamekit, "get_json",
                        lambda *a, **k: pytest.fail("nor go to the network"))
    runtime.save(newest_build="9.9.9.9", game_checked=9e9)
    runtime.game_update_waiting()
    runtime.newer_build()
    runtime.game_check_due()


def test_a_catalogue_that_cannot_be_reached_is_not_an_update(runtime, monkeypatch):
    _fake_zipapp(runtime, {})
    _bol_home(runtime)
    monkeypatch.setattr(runtime, "quiet_probe", lambda *a, **k: None)
    assert runtime.check_game_update(force=True) == ""
    assert runtime.game_update_waiting() is False
    # And it wrote down that it looked, so it is quiet for a while.
    assert runtime.state().get("game_checked")
