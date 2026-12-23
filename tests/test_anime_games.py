"""The four an-anime-team games: Genshin, Honkai Impact, Star Rail, Zenless.

All four are one library and a page of facts each, so most of this is asked of
the library once and the rest of each game: that its facts are its own, and
that its Rust knows no state the library cannot explain.

The helper itself is a Rust program that takes minutes to build and a network
to do anything. A shell script that prints the same kind of lines stands in for
it, which is enough to prove the half that kept going wrong – what Playrax does
with what it hears, and what happens to it when somebody presses Stop.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

import pytest

from conftest import load_extension

GAMES = ("genshin_impact", "honkai_impact_3rd", "honkai_star_rail", "zenless_zone_zero")


@pytest.fixture
def library(manager):
    return load_extension("anime_games")


@pytest.fixture(params=GAMES)
def game(request, manager):
    """Each game's controller, as the running extension has it."""
    load_extension(request.param)
    return manager.extensions[request.param].instance.game


@pytest.fixture
def helper(library, tmp_path, monkeypatch):
    """A launcher whose helper is a script, written by the test."""
    from playrax.api import paths
    monkeypatch.setattr(paths, "INSTALLED_GAMES_DIR", tmp_path / "games")
    monkeypatch.setattr(paths, "PREFIXES_DIR", tmp_path / "prefixes")
    launcher = library.Launcher(name="Test Game", short="TG", exe="Test.exe", binary="helper",
                                config_dir="cfg", importer="GIMI", source=tmp_path,
                                community="a-launcher", sdk="1.0.0")

    def write(script: str):
        launcher.binary.parent.mkdir(parents=True, exist_ok=True)
        launcher.binary.write_text("#!/bin/bash\n" + script)
        launcher.binary.chmod(0o755)
        return launcher
    return write


# ── the four games ───────────────────────────────────────────────────────────
def test_the_games_share_nothing_that_is_theirs(manager):
    seen = [load_extension(g) and manager.extensions[g].instance.game.launcher for g in GAMES]
    for what in ("name", "exe", "importer", "root", "prefix", "binary", "config_file"):
        assert len({str(getattr(launcher, what)) for launcher in seen}) == 4, what


def test_a_game_has_everything_its_helper_is_built_from(game):
    assert (game.launcher.source / "main.rs").is_file()
    assert "__CORE_DEP__" in (game.launcher.source / "Cargo.toml.in").read_text()
    assert game.launcher.binary_name in (game.launcher.source / "Cargo.toml.in").read_text()


def test_every_state_the_helper_can_report_is_accounted_for(game, library):
    """A state the helper knows and this does not is a silent 'Update waiting'."""
    reported = set()
    for line in (game.launcher.source / "main.rs").read_text(encoding="utf-8").splitlines():
        if "=>" in line and "LauncherState::" in line and '"' in line:
            reported.add(line.split('"')[1])
    reported -= {"other"}
    states = library.states
    assert reported
    assert not [s for s in reported if s not in states.STATE_TEXT and s not in states.SHORT_STATE]


# ── which states are an update, and what each one gets ───────────────────────
def test_an_update_state_is_one_an_update_can_clear(library):
    """A state in ``UPDATE_STATES`` with no command of its own got ``update``,
    which for a patch state does nothing, so Update could be pressed forever."""
    states = library.states
    for state in states.UPDATE_STATES:
        assert state in states.STATE_COMMAND
        assert states.update_commands(state, "X")[0][0] in ("update", "patch", "prepare")


def test_the_patch_authors_advice_is_not_an_update(library):
    states = library.states
    for state in states.ADVISORY_STATES:
        assert state not in states.UPDATE_STATES and state not in states.MISSING_STATES
        assert states.SHORT_STATE[state] and states.STATE_TEXT[state]
        assert states.update_commands(state, "X") == []
    assert not set(states.UPDATE_STATES) & set(states.MISSING_STATES)


@pytest.mark.parametrize("state, command", [
    ("patch-missing", "patch"), ("patch-update", "patch"), ("game-update", "update"),
    ("voice-update", "update"), ("game-missing", "update"), ("voice-missing", "update"),
    ("prefix-missing", "prepare"), ("dxvk-missing", "prepare"), ("mfc140-missing", "prepare"),
    ("a-state-from-a-future-helper", "update"),
])
def test_a_state_gets_the_command_that_belongs_to_it(library, state, command):
    found = library.states.update_commands(state, "The Game")
    assert [c for c, _title in found] == [command]


def test_a_game_that_is_ready_is_asked_for_nothing(library):
    for state in library.states.SETTLED_STATES:
        assert library.states.update_commands(state, "X") == []


# ── what the page says ───────────────────────────────────────────────────────
@pytest.mark.parametrize("state, button, text", [
    ("ready", "ready", "Ready to play · 5.2"), ("patch-unverified", "ready", "Ready to play · 5.2"),
    ("unknown", "ready", "Ready to play · 5.2"), ("game-update", "update", "Update available · 5.2 installed"),
    ("wine-missing", "ready", "Needs a Wine build · 5.2"),
])
def test_the_button_and_the_line_beside_it_agree(game, monkeypatch, state, button, text):
    monkeypatch.setattr(type(game.launcher), "built", lambda self: True)
    monkeypatch.setattr(type(game.launcher), "installed", lambda self: True)
    monkeypatch.setattr(type(game.launcher), "game_version", lambda self: "5.2")
    monkeypatch.setattr(game, "_status", {"state": state})
    monkeypatch.setattr(game, "_mods_update", False)
    assert game.play_state() == button
    assert game.status_text() == text


def test_the_setup_page_can_be_opened(game, library, qapp):
    page = library.SetupPage(game)
    assert page.primary.text() == "Install" and not page.repair_btn.isEnabled()


# ── talking to the helper ────────────────────────────────────────────────────
def test_what_the_helper_says_becomes_progress_and_answers(helper):
    launcher = helper('echo "@step Working"; echo "@progress downloading 5 10"; echo "@log a note"; '
                      'echo "@json {\\"state\\": \\"ready\\"}"; echo "$XDG_DATA_HOME"')
    from playrax.api.run import Progress
    seen, lines = [], []
    told = launcher.cli(["status"], Progress(report=lambda *a: seen.append(a), log_line=lines.append))
    assert told == [{"state": "ready"}]
    assert ("Downloading", 5, 10) in seen
    assert "a note" in lines and str(launcher.sdk_home) in lines


def test_a_helper_that_fails_is_a_state_nobody_knows_and_not_a_crash(helper):
    assert helper("exit 3").status()["state"] == "unknown"


def test_stopping_stops_the_helper_and_everything_it_started(helper, tmp_path):
    """It used to go on downloading, with nobody left who could stop it."""
    from playrax.api.run import Cancelled, Progress
    launcher = helper(f'sleep 60 & echo $! > {tmp_path}/pid; '
                      'while true; do echo "@progress downloading 1 100"; sleep 0.05; done')
    stop = threading.Event()
    threading.Timer(0.6, stop.set).start()
    with pytest.raises(Cancelled):
        launcher.cli(["update"], Progress(report=lambda *a: None, cancel=stop))
    child = int(Path(tmp_path / "pid").read_text())
    for _ in range(40):
        try:
            os.kill(child, 0)
        except OSError:
            return
        if "Z" in Path(f"/proc/{child}/stat").read_text().split(")")[1][:3]:
            return
        time.sleep(0.05)
    pytest.fail("what the helper had started is still running")


def test_an_update_that_changes_nothing_is_not_called_a_success(helper):
    launcher = helper('echo "@json {\\"state\\": \\"patch-missing\\"}"')
    from playrax.api.run import StepError
    with pytest.raises(StepError, match="nothing changed"):
        launcher.check_moved("patch-missing")
    assert launcher.check_moved("game-update")["state"] == "patch-missing"


# ── keeping the helper itself current ────────────────────────────────────────
def test_a_helper_is_built_again_when_the_sdk_moves_on(helper, monkeypatch):
    from playrax.api.run import Progress, StepError
    launcher, built = helper("true"), []
    (launcher.binary.parent / "built-from").write_text("old")
    monkeypatch.setattr(launcher, "build_all", lambda p: built.append(1))
    for published, times in (("old", 0), ("", 0), ("new", 1)):
        monkeypatch.setattr(launcher, "sdk_release", lambda p=published: p)
        launcher.refresh_helper(Progress())
        assert len(built) == times, f"the SDK is at {published!r}"

    def broken(_progress):
        built.append(1)
        raise StepError("it does not compile")
    monkeypatch.setattr(launcher, "build_all", broken)
    lines = []
    launcher.refresh_helper(Progress(log_line=lines.append))        # the old one still does the job
    assert any("Carrying on" in line for line in lines)
    launcher.refresh_helper(Progress())
    assert len(built) == 2, "one that does not build is not tried again at every update"


def test_the_sdk_is_the_release_the_games_own_launcher_is_built_with(helper, monkeypatch):
    """Its newest commit is written for one game at a time; it stopped compiling for the other three."""
    launcher, ran = helper("true"), []
    mod = sys.modules[type(launcher).__module__]
    monkeypatch.setattr(mod.gamekit, "run", lambda cmd, *a, **k: ran.append(cmd))

    class Answer:
        text = '[dependencies.anime-launcher-sdk]\ngit = "https://x/sdk"\ntag = "1.36.13"\nfeatures = ["all"]\n'

        def raise_for_status(self):
            pass
    asked = []
    monkeypatch.setattr(mod.requests, "get", lambda url, **k: asked.append(url) or Answer())
    from playrax.api.run import Progress
    assert launcher.ensure_sdk(Progress()) == "1.36.13"
    assert f"/{launcher.community}/" in asked[0] and ran[0][:2] == ["git", "clone"] and "1.36.13" in ran[0]

    def offline(*_a, **_k):
        raise mod.requests.ConnectionError("no network")
    monkeypatch.setattr(mod.requests, "get", offline)
    (launcher.sdk_dir / ".git").mkdir(parents=True)
    ran.clear()
    assert launcher.ensure_sdk(Progress()) == launcher.sdk
    assert ran[0][:2] == ["git", "fetch"] and f"refs/tags/{launcher.sdk}" in ran[0]


def test_the_list_of_wine_builds_is_fetched_before_it_is_read(helper, monkeypatch):
    """Nothing ever did, so a first install stopped there – unless the community launcher had been used."""
    from playrax.api.run import Progress, StepError
    launcher, order = helper("true"), []
    mod = sys.modules[type(launcher).__module__]
    monkeypatch.setattr(mod.gamekit, "run", lambda cmd, *a, **k: order.append(cmd[1]))
    monkeypatch.setattr(launcher, "cli", lambda args, p=None: order.append(args[0]) or [])
    launcher.use_best_wine(Progress())
    assert order[:2] == ["clone", "wine-list"]

    (launcher.config_file.parent / "components" / ".git").mkdir(parents=True)

    def offline(*_a, **_k):
        raise StepError("no network")
    monkeypatch.setattr(mod.gamekit, "run", offline)
    order.clear()
    launcher.use_best_wine(Progress())
    assert order == ["wine-list"], "the list that is here still does"


def test_every_game_names_its_launcher_and_a_release_to_fall_back_on(game):
    launcher = game.launcher
    assert launcher.community and launcher.sdk.count(".") == 2
    assert '"all"' in (launcher.source / "Cargo.toml.in").read_text(), "only that is what its authors build"


@pytest.mark.parametrize("toml", [
    '[dependencies.anime-game-core]\ngit = "https://x/core.git"\ntag = "1.2.3"\nfeatures = ["all"]\n\n[features]\n',
    'anime-game-core = { git = "https://x/core.git", tag = "1.2.3" }\n',
])
def test_the_core_is_built_at_the_version_the_sdk_pins(helper, toml):
    launcher = helper("true")
    launcher.sdk_dir.mkdir(parents=True)
    (launcher.sdk_dir / "Cargo.toml").write_text(toml)
    line = launcher.core_dependency()
    assert 'git = "https://x/core.git"' in line and 'tag = "1.2.3"' in line


def test_the_sdks_config_always_points_at_playraxs_folders(helper):
    from playrax.api import read_json, write_json
    launcher = helper("true")
    write_json(launcher.config_file, {"game": {"wine": {"builds": "/somewhere/old", "selected": "w-1"},
                                               "environment": {"WINEDEBUG": "+all", "MINE": "1"}}})
    launcher.write_config()
    game = read_json(launcher.config_file)["game"]
    assert game["wine"]["builds"] == str(launcher.wine_builds) and game["wine"]["selected"] == "w-1"
    assert game["environment"] == {"MINE": "1"}
