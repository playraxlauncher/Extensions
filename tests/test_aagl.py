"""The four an-anime-team games: Genshin, Honkai Impact, Star Rail, Zenless.

All four drive the same helper through the same ``aagl`` module, so a mistake
in one of them is a mistake in four — which is what happened. Star Rail sat on
"Update waiting" that Update could not clear, because the state it was in
(``patch-unverified``) is jadeite's own advice about the patch rather than work
waiting, and because the helper's ``patch`` command was never called from
anywhere at all.

These check the two halves of that: which states count as an update, and which
command each state gets. They are parametrised over all four games, because
the thing worth asserting is that the four agree.
"""

from __future__ import annotations

import pytest

from conftest import load_extension

GAMES = ("genshin_impact", "honkai_impact_3rd", "honkai_star_rail", "zenless_zone_zero")


@pytest.fixture(params=GAMES)
def aagl(request, manager):
    """Each game's ``aagl``, one test run per game."""
    module = load_extension(request.param)
    module.aagl.GAME_ID = getattr(module.aagl, "GAME_ID", request.param)
    return module.aagl


# ── which states are an update ───────────────────────────────────────────────
def test_an_update_state_is_one_an_update_can_clear(aagl):
    """Every state listed as an update has a command that addresses it.

    This is the invariant the bug broke: a state in ``UPDATE_STATES`` with no
    command of its own got ``update``, which for a patch state does nothing,
    so the badge never cleared and Update could be pressed forever.
    """
    for state in aagl.UPDATE_STATES:
        command, _ = aagl.update_commands(state)[0]
        assert state in aagl.STATE_COMMAND, f"{state} is an update with no command"
        assert command in ("update", "patch", "prepare")


def test_the_patch_authors_advice_is_not_an_update(aagl):
    """``patch-unverified`` is a remote opinion, not something to download."""
    assert "patch-unverified" in aagl.ADVISORY_STATES
    assert "patch-unverified" not in aagl.UPDATE_STATES
    assert "patch-concerning" not in aagl.UPDATE_STATES


def test_every_advisory_state_can_be_explained(aagl):
    """A badge with no sentence behind it is what made this unreadable."""
    for state in aagl.ADVISORY_STATES:
        assert aagl.SHORT_STATE.get(state), f"{state} has no short text"
        assert aagl.STATE_TEXT.get(state), f"{state} has no explanation"


def test_the_update_and_missing_lists_do_not_overlap(aagl):
    assert not set(aagl.UPDATE_STATES) & set(aagl.MISSING_STATES)
    assert not set(aagl.UPDATE_STATES) & set(aagl.ADVISORY_STATES)


# ── which command a state gets ───────────────────────────────────────────────
def test_a_patch_state_runs_the_patch_command(aagl):
    """The command that exists in the helper and was never once called."""
    for state in ("patch-missing", "patch-update"):
        command, label = aagl.update_commands(state)[0]
        assert command == "patch"
        assert "patch" in label.lower()


def test_a_game_state_runs_the_update_command(aagl):
    for state in ("game-update", "voice-update", "game-missing", "voice-missing"):
        command, _ = aagl.update_commands(state)[0]
        assert command == "update"


def test_an_environment_state_runs_prepare(aagl):
    for state in ("prefix-missing", "dxvk-missing", "mfc140-missing"):
        command, _ = aagl.update_commands(state)[0]
        assert command == "prepare"


def test_an_unknown_state_still_tries_an_update(aagl):
    """The helper gains states faster than this does; the old default stands."""
    command, label = aagl.update_commands("a-state-from-a-future-helper")[0]
    assert command == "update"
    assert aagl.GAME_NAME in label


def test_every_command_is_one_the_helper_implements(aagl):
    """Guards against naming a command the Rust side does not have."""
    known = {"status", "prepare", "update", "repair", "telemetry", "launch", "patch"}
    for state in aagl.STATE_COMMAND:
        command, _ = aagl.update_commands(state)[0]
        assert command in known, f"{state} asks for {command!r}, which the helper has not got"


def test_every_named_state_the_helper_can_report_is_accounted_for(aagl):
    """A state the helper knows and this does not is a silent 'Update waiting'."""
    from pathlib import Path
    source = Path(aagl.__file__).resolve().parent / "launcher" / "main.rs"
    text = source.read_text(encoding="utf-8", errors="replace")
    reported = set()
    for line in text.splitlines():
        if "=>" in line and 'LauncherState::' in line:
            quoted = line.split('"')
            if len(quoted) >= 2 and quoted[1] and "-" in quoted[1] or (
                    len(quoted) >= 2 and quoted[1] in ("ready", "telemetry", "other")):
                reported.add(quoted[1])
    reported.discard("other")
    unexplained = sorted(s for s in reported
                         if s not in aagl.STATE_TEXT and s not in aagl.SHORT_STATE)
    assert not unexplained, f"the helper can report {unexplained} and nothing here says what it means"


# ── not calling a no-op a success ────────────────────────────────────────────
def test_a_state_that_did_not_move_is_reported_as_a_failure(aagl, monkeypatch):
    """The job going green while the badge stayed is the thing to prevent."""
    monkeypatch.setattr(aagl, "status", lambda progress=None: {"state": "patch-missing"})
    with pytest.raises(aagl.StepError) as caught:
        aagl.check_moved("patch-missing")
    assert "nothing changed" in str(caught.value)


def test_a_state_that_moved_is_handed_back(aagl, monkeypatch):
    monkeypatch.setattr(aagl, "status", lambda progress=None: {"state": "ready"})
    assert aagl.check_moved("patch-missing")["state"] == "ready"


def test_an_advisory_left_behind_is_not_a_failure(aagl, monkeypatch):
    """Updating out of ``patch-missing`` into ``patch-unverified`` is progress."""
    monkeypatch.setattr(aagl, "status", lambda progress=None: {"state": "patch-unverified"})
    assert aagl.check_moved("patch-missing")["state"] == "patch-unverified"
    # And landing on it from itself is not a loop either, because it is not an
    # update state in the first place.
    assert aagl.check_moved("patch-unverified")["state"] == "patch-unverified"
