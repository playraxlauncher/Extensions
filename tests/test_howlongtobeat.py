"""HowLongToBeat: matching a library title to a game, and caching the answer.

Nothing here goes to the network. The site has no public API and the one this
uses is its own search endpoint, which it changes when it likes — so what is
worth testing is everything around it: that a title is matched to the right
result, that a wrong guess is refused rather than accepted, and that the
answer is kept so a library of eighty games is eighty requests once.
"""

from __future__ import annotations

import pytest


@pytest.fixture(scope="module")
def hltb(manager):
    return manager.require("howlongtobeat")


def _times(mod, game_id, name, main=0, extra=0, full=0):
    return mod.hltb.Times(game_id=game_id, name=name, main=main,
                          main_extra=extra, completionist=full)


# ── saying how long something takes ──────────────────────────────────────────
def test_hours_are_written_the_way_the_site_writes_them(hltb):
    hours = hltb.hltb.hours
    assert hours(56827) == "15.8h"          # The Forest's main story
    assert hours(102188) == "28.4h"
    assert hours(213802) == "59.4h"


def test_a_short_game_is_in_minutes_and_a_long_one_loses_the_decimal(hltb):
    hours = hltb.hltb.hours
    assert hours(1800) == "30m"
    assert hours(400000) == "111h"          # "111.1h" is wider than the column
    assert hours(0) == "—"


# ── matching a title ─────────────────────────────────────────────────────────
def test_an_exact_title_wins(hltb):
    mod = hltb
    results = [_times(mod, 1, "The Forest: Something Else"), _times(mod, 2, "The Forest")]
    assert mod.hltb.best_match("The Forest", results).game_id == 2


def test_decoration_in_a_title_does_not_stop_a_match(hltb):
    """Libraries are full of these and HowLongToBeat is not."""
    mod = hltb
    results = [_times(mod, 7, "Middle-earth: Shadow of War")]
    for spelling in ("Middle-earth™: Shadow of War™",
                     "Middle-earth: Shadow of War - Definitive Edition",
                     "Middle-earth: Shadow of War GOTY"):
        assert mod.hltb.best_match(spelling, results) is not None, spelling


def test_a_game_it_has_never_heard_of_matches_nothing(hltb):
    """Returning nothing is a real answer.

    A library of games the site does not have should end up with no times,
    not with the times of whatever happened to come back first.
    """
    mod = hltb
    results = [_times(mod, 1, "Grand Theft Auto V"), _times(mod, 2, "Half-Life 2")]
    assert mod.hltb.best_match("Some Obscure Doujin Game", results) is None


def test_nothing_at_all_matches_nothing(hltb):
    assert hltb.hltb.best_match("Anything", []) is None


def test_normalising_leaves_what_two_spellings_share(hltb):
    normalise = hltb.hltb.normalise
    assert normalise("The Forest") == "forest"
    assert normalise("DOOM (2016)") == "doom 2016"
    assert normalise("Resident Evil 4 — Remastered") == "resident evil 4"


# ── keeping the answer ───────────────────────────────────────────────────────
def test_times_survive_being_written_and_read_back(hltb):
    original = _times(hltb, 18962, "The Forest", 56827, 102188, 213802)
    again = hltb.hltb.Times.from_dict(original.to_dict())
    assert again == original
    assert again.url.endswith("/game/18962")
    assert again.any


def test_a_game_with_no_figures_has_nothing_to_show(hltb):
    assert not _times(hltb, 1, "Something").any


def test_a_game_already_looked_up_is_not_looked_up_again(hltb):
    """The whole point of the cache: eighty games, eighty requests, once."""
    extension = _instance()
    game = _game("Cached Game")
    extension._times[extension.key(game)] = {
        "times": _times(hltb, 5, "Cached Game", 3600).to_dict(), "found_at": 1}
    try:
        assert extension._needs_lookup(game) is False
    finally:
        extension._times.pop(extension.key(game), None)


def test_a_miss_is_remembered_for_a_while_rather_than_retried_forever(hltb):
    """Asking on every start-up for a game that is not there is rude."""
    import time
    extension = _instance()
    game = _game("Missing Game")
    key = extension.key(game)
    try:
        extension._times[key] = {"missed_at": int(time.time())}
        assert extension._needs_lookup(game) is False
        # ...but not forever: a game may be added to the site later.
        extension._times[key] = {"missed_at": int(time.time()) - hltb.MISS_TTL - 10}
        assert extension._needs_lookup(game) is True
    finally:
        extension._times.pop(key, None)


def test_an_id_the_user_set_by_hand_is_never_overwritten(hltb):
    extension = _instance()
    game = _game("Corrected Game")
    key = extension.key(game)
    try:
        extension._times[key] = {"manual": True}
        assert extension._needs_lookup(game) is False
    finally:
        extension._times.pop(key, None)


# ── how it shows up ──────────────────────────────────────────────────────────
def test_it_draws_over_the_hero_and_offers_an_id_field(hltb, manager):
    regions = {e.value.slot: e.value
               for e in manager.registry.get("regions") if e.owner == "howlongtobeat"}
    # Above the Play bar, over the art — and in Edit metadata beside the
    # Steam and IGDB ids.
    assert "game.hero" in regions
    assert "metadata.ids" in regions


def test_nothing_is_drawn_for_a_game_with_no_times(hltb):
    extension = _instance()
    game = _game("Unknown Game")
    extension._times.pop(extension.key(game), None)
    assert extension.handles(game) is False


def test_the_strip_says_what_it_was_given(hltb, qapp):
    from playrax.ui import theme
    theme.apply(qapp)
    widget = hltb.strip.TimesStrip()
    widget.set_times([("Main story", "15.8h"), ("Completionist", "59.4h")],
                     "https://howlongtobeat.com/game/18962")
    assert widget.sizeHint().width() > 0
    assert widget.sizeHint().height() > 0

    # Nothing to say, nothing drawn — not an empty box over the artwork.
    widget.set_times([], "")
    assert widget.sizeHint() .width() == 0


def _game(name):
    from playrax.core.games import Game
    return Game(id="playrax_" + name.lower().replace(" ", "_"), name=name,
                source="playrax", exe="/tmp/x.exe", platform="windows")


def _instance():
    from playrax.ext import manager as ext_manager
    return ext_manager.current().extensions["howlongtobeat"].instance
