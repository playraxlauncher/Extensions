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


@pytest.fixture
def run_now(hltb, monkeypatch):
    """The extension, doing its background work on the spot and forgetting it afterwards."""
    extension = _instance()

    def now(fn, *args, on_done=None, on_error=None, **_kw):
        try:
            result = fn(*args)
        except Exception as exc:
            return on_error(exc)
        on_done(result)

    monkeypatch.setattr(extension, "run_async", now)
    monkeypatch.setattr(extension.api.ui, "status", lambda text="": None)
    monkeypatch.setattr(extension, "_times", {})
    extension._not_before = 0.0
    yield extension
    extension._not_before = 0.0


# ── the sweep must not touch the library ─────────────────────────────────────
#
# api.games.changed() rebuilds the library, which re-emits library_loaded,
# which starts another sweep. With fifty games in flight that was a full
# library reload every third of a second — which starved artwork loading and
# made every game's hero and logo fail to appear.

def test_a_sweep_never_rebuilds_the_library(hltb, monkeypatch, qapp):
    import time
    extension = _instance()
    games = [_game(f"Sweep Game {i}") for i in range(6)]

    rebuilds, sweeps = [], []
    original = extension._library_loaded

    class _Games:
        @staticmethod
        def changed():
            rebuilds.append(1)
            original(games)             # what the real one causes

        @staticmethod
        def updated(_game):
            pass

    monkeypatch.setattr(extension.api, "games", _Games())
    monkeypatch.setattr(extension.api.ui, "status", lambda text="": None)
    monkeypatch.setattr(extension.client, "search", lambda title, limit=8: [])
    monkeypatch.setattr(hltb, "MISS_TTL", 0, raising=False)

    def counted(found):
        sweeps.append(1)
        original(found)

    monkeypatch.setattr(extension, "_library_loaded", counted)
    for game in games:
        extension._times.pop(extension.key(game), None)

    try:
        counted(games)
        deadline = time.time() + 20
        while extension._sweeping and time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.02)
        for _ in range(40):
            qapp.processEvents()
            time.sleep(0.01)

        assert rebuilds == [], "the sweep rebuilt the library"
        assert len(sweeps) == 1, f"the sweep re-entered {len(sweeps)} times"
        assert not extension._sweeping
    finally:
        for game in games:
            extension._times.pop(extension.key(game), None)
        extension._sweeping = False
        extension._looking.clear()


def test_a_second_sweep_is_refused_while_one_is_running(hltb, monkeypatch):
    extension = _instance()
    monkeypatch.setattr(extension.api.ui, "status", lambda text="": None)
    extension._sweeping = True
    try:
        started = []
        monkeypatch.setattr(extension, "run_async",
                            lambda *a, **k: started.append(1))
        extension._library_loaded([_game("Anything")])
        assert started == []
    finally:
        extension._sweeping = False


def test_no_connection_is_not_the_same_as_no_such_game(hltb, monkeypatch, run_now):
    """One start-up offline marked a whole library as not found, for a month."""
    extension = run_now
    game = _game("Offline Game")

    def offline(_title, limit=8):
        raise hltb.hltb.Unreachable("no network")

    monkeypatch.setattr(extension.client, "search", offline)
    extension._sweep([game])
    assert extension.record(game) == {} and not extension._sweeping
    assert extension._needs_lookup(game)
    asked = []
    monkeypatch.setattr(extension.client, "search", lambda title: asked.append(title) or [])
    extension._sweep([game])
    assert asked == [], "it should leave the site alone for a while first"
    extension._not_before = 0
    extension._sweep([game])
    assert asked == ["Offline Game"] and not extension._needs_lookup(game)


def test_looking_everything_up_again_keeps_what_somebody_corrected(hltb, monkeypatch, run_now):
    extension = run_now
    mine, other = _game("Mine"), _game("Other")
    monkeypatch.setattr(extension.api, "library", type("L", (), {"all": staticmethod(lambda: [mine, other])}))
    extension._times[extension.key(mine)] = {"times": _times(hltb, 5, "Mine", 60).to_dict(), "manual": True}
    extension._times[extension.key(other)] = {"times": _times(hltb, 6, "Other", 60).to_dict()}
    monkeypatch.setattr(extension.client, "search", lambda title: [])
    extension._refresh_all()
    assert extension.times_for(mine).game_id == 5
    assert extension.times_for(other).game_id == 6, "nothing found is no reason to forget"


def test_only_the_game_you_open_when_that_is_what_you_chose(hltb, monkeypatch, run_now):
    extension = run_now
    game = _game("Opened Game")
    monkeypatch.setattr(extension.client, "search", lambda title: [_times(hltb, 9, title, 3600)])
    extension.config.set("look_up_new", False)
    try:
        extension._library_loaded([game])
        assert extension.times_for(game) is None
        extension._game_opened(game)
        assert extension.times_for(game).game_id == 9
    finally:
        extension.config.set("look_up_new", True)


def test_an_id_is_read_from_the_games_own_page(hltb, monkeypatch):
    """The search does not know ids, so correcting a wrong match never worked."""
    page = ('<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"game":'
            '{"data":{"game":[{"game_id":18962,"game_name":"The Forest","comp_main":56600}]}}}}}</script>')
    asked = []
    monkeypatch.setattr(hltb.hltb, "_ask", lambda request, missing=None: asked.append(request.full_url) or page)
    found = hltb.hltb.Client().by_id(18962)
    assert found.name == "The Forest" and found.main == 56600
    assert asked == ["https://howlongtobeat.com/game/18962"]
    monkeypatch.setattr(hltb.hltb, "_ask", lambda request, missing=None: missing)
    assert hltb.hltb.Client().by_id(1) is None


def test_a_sequel_is_not_its_predecessor(hltb):
    match = hltb.hltb.best_match
    assert match("Resident Evil 5", [_times(hltb, 4, "Resident Evil 4")]) is None
    assert match("Dead Space II", [_times(hltb, 1, "Dead Space 3"), _times(hltb, 2, "Dead Space 2")]).game_id == 2


def test_a_dressed_up_title_is_tried_plainly(hltb, monkeypatch):
    asked = []
    monkeypatch.setattr(hltb.hltb.Client, "_search", lambda self, title, limit: asked.append(title) or [])
    hltb.hltb.Client().search("Middle-earth™: Shadow of War™ - Definitive Edition")
    assert asked == ["Middle-earth: Shadow of War - Definitive Edition", "Middle-earth: Shadow of War"]


def test_the_status_line_says_what_it_is_doing(hltb, monkeypatch, run_now):
    """The same quiet line at the foot of the library that artwork uses."""
    extension = run_now
    said = []
    monkeypatch.setattr(extension.api.ui, "status", said.append)
    monkeypatch.setattr(extension.client, "search", lambda title: [])
    extension._sweep([_game("Some Game")])
    assert "1 of 1" in said[0] and "Some Game" in said[0] and said[-1] == ""


# ── the strip has to be readable on anybody's key art ────────────────────────
#
# It is drawn over the hero, which can be any colour. The first version used
# the theme's background at 62% with the caption in the faint text colour and
# the figure in the accent: on a pale hero that put the figure at 1.01 against
# its own background in one theme, which is invisible. Nothing on the strip may
# depend on what is behind it.
def _strip(hltb, qapp):
    from playrax.ui import theme as th
    th.apply(qapp)
    return hltb.strip


def test_colours_are_measured_the_way_contrast_is_measured(hltb, qapp):
    from PySide6.QtGui import QColor
    strip = _strip(hltb, qapp)
    black, white = QColor(0, 0, 0), QColor(255, 255, 255)
    assert strip.contrast(black, white) == pytest.approx(21.0, abs=0.1)
    assert strip.contrast(white, white) == pytest.approx(1.0, abs=0.01)
    assert strip.contrast(black, white) == strip.contrast(white, black)


def test_a_half_transparent_pane_is_measured_as_it_will_look(hltb, qapp):
    from PySide6.QtGui import QColor
    strip = _strip(hltb, qapp)
    half = QColor(0, 0, 0)
    half.setAlphaF(0.5)
    blended = strip.over(half, QColor(255, 255, 255))
    assert blended.red() == pytest.approx(128, abs=2)
    assert blended.alpha() == 255


def test_an_unreadable_colour_is_lightened_until_it_can_be_read(hltb, qapp):
    from PySide6.QtGui import QColor
    strip = _strip(hltb, qapp)
    pane = QColor(60, 60, 64)
    nearly_the_same = QColor(70, 70, 80)
    fixed = strip.readable(nearly_the_same, pane, 4.5)
    assert strip.contrast(fixed, pane) >= 4.5
    # Its own colour, not white: only the lightness moved.
    assert fixed.hslHueF() == pytest.approx(nearly_the_same.hslHueF(), abs=0.02)
    assert fixed.hslSaturationF() == pytest.approx(nearly_the_same.hslSaturationF(), abs=0.02)


def test_a_colour_that_already_reads_is_left_alone(hltb, qapp):
    from PySide6.QtGui import QColor
    strip = _strip(hltb, qapp)
    assert strip.readable(QColor(255, 255, 255), QColor(20, 20, 24), 4.5) == QColor(255, 255, 255)


def test_every_theme_reads_on_the_brightest_hero_there_could_be(hltb, qapp):
    """The real check: the theme's own colours, on the theme's own surface,
    measured against the worst the key art can make of that surface."""
    from playrax.core.settings import settings
    from playrax.ui import theme as th
    strip = _strip(hltb, qapp)
    for key in th.all_presets():
        settings.set("theme", key)
        th.apply(qapp)
        t = th.current()
        widget = strip.TimesStrip()
        floor = widget.worst_case()
        caption = strip.readable(t.c("text_muted"), floor, strip.LABEL_CONTRAST)
        figure = strip.readable(t.c("text"), floor, strip.VALUE_CONTRAST)
        assert strip.contrast(caption, floor) >= strip.LABEL_CONTRAST, f"{key}: caption"
        assert strip.contrast(figure, floor) >= strip.VALUE_CONTRAST, f"{key}: figure"
        # The number is what somebody came for, so it outshines its caption.
        assert strip.contrast(figure, floor) > strip.contrast(caption, floor), f"{key}: order"
        widget.deleteLater()


def test_the_strip_is_the_theme_and_nothing_is_invented(hltb, qapp):
    """The complaint that followed the first fix: it looked the same in every
    theme and the colours were always slightly off. They were invented ones.

    The pane is the theme's own raised surface and the text is the theme's own
    text, so no theme needs a single colour moved — and two themes cannot
    produce the same strip."""
    from playrax.core.settings import settings
    from playrax.ui import theme as th
    strip = _strip(hltb, qapp)
    panes = {}
    for key in th.all_presets():
        settings.set("theme", key)
        th.apply(qapp)
        t = th.current()
        widget = strip.TimesStrip()
        floor = widget.worst_case()
        assert widget.pane_color().rgb() == t.c("elevated").rgb(), f"{key}: not the theme's surface"
        for token, target in (("text_muted", strip.LABEL_CONTRAST), ("text", strip.VALUE_CONTRAST)):
            wanted = t.c(token)
            assert strip.readable(wanted, floor, target).rgb() == wanted.rgb(), \
                f"{key}: {token} had to be changed to be read"
        panes[key] = widget.pane_color().name()
        widget.deleteLater()
    assert len(set(panes.values())) > 1, f"every theme drew the same strip: {panes}"


def test_a_light_theme_gets_a_light_strip(hltb, qapp):
    """It used to force a dark scrim whatever the theme, which is what made it
    look like somebody else's widget sitting on the page."""
    from playrax.core.settings import settings
    from playrax.ui import theme as th
    strip = _strip(hltb, qapp)
    settings.set("theme", "daylight")
    th.apply(qapp)
    light = strip.TimesStrip().pane_color().lightnessF()
    settings.set("theme", "obsidian")
    th.apply(qapp)
    dark = strip.TimesStrip().pane_color().lightnessF()
    assert light > 0.5 > dark, f"light theme {light:.2f}, dark theme {dark:.2f}"
