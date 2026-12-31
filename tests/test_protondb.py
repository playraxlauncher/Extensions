"""ProtonDB: which games are left out of the lists because they do not run."""

import time
from types import SimpleNamespace

import pytest


@pytest.fixture
def proton(manager, monkeypatch):
    ext = manager.require("protondb") and manager.extensions["protondb"].instance
    monkeypatch.setattr(ext, "known", {"1": {"tier": "borked", "total": 9, "when": time.time()}, "2": {"tier": "gold", "total": 9, "when": time.time()}})
    monkeypatch.setattr(ext, "number", lambda game: game.number)
    monkeypatch.setattr(type(ext.api.library), "is_here", lambda _s, game: game.here)
    monkeypatch.setattr(type(ext.api.library), "is_favorite", lambda _s, game: game.loved)
    yield ext
    ext.config.reset()


def game(number, *, here=False, loved=False, platform="windows"):
    return SimpleNamespace(id=f"x:{number}", name="X", number=number, here=here, loved=loved, platform=platform)


def test_borked_games_are_left_out_only_when_somebody_wants_that(proton):
    away, here, good = game("1"), game("1", here=True), game("2")
    assert not any(map(proton.leaves_out, (away, here, good)))
    proton.config.set("leave_out", "install")
    assert proton.leaves_out(away) and not proton.leaves_out(here) and not proton.leaves_out(good)
    proton.config.set("leave_out", "all")
    assert proton.leaves_out(here) and not proton.leaves_out(good)
    assert not proton.leaves_out(game("1", platform="linux")) and not proton.leaves_out(game("1", loved=True)), "one that runs all the same, and one they love"
    assert not proton.leaves_out(game("3")), "nobody has written about it"


def test_the_rule_reaches_the_library(proton, manager):
    assert [e.id for e in manager.registry.get("left_out")] == ["borked"]
    proton.config.set("leave_out", "all")
    assert manager.leaves_out(game("1")) and not manager.leaves_out(game("2"))
