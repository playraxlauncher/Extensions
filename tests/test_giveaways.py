"""Free Games and ProtonDB, with what the services would answer made up."""

import importlib
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest


def stamp(hours: float) -> str:
    return (datetime.now(UTC) + timedelta(hours=hours)).isoformat().replace("+00:00", "Z")


# ── free games ───────────────────────────────────────────────────────────────
@pytest.fixture
def free(manager, qapp):
    ext = manager.require("free_games") and manager.extensions["free_games"].instance
    ext._timer.stop()
    ext.offers, ext.told, ext.seen, ext.had, ext.reminded, ext.when, ext.silent, ext.busy, ext.ratings = [], {}, {}, {}, {}, 0.0, [], False, {}
    ext._rating = True                                   # nobody is asked for it here
    yield ext
    ext._timer.stop()
    ext.config.reset()


@pytest.fixture
def offers(free):
    return importlib.import_module("playrax_ext_free_games.offers")


@pytest.fixture
def said(free, monkeypatch):
    out = []
    monkeypatch.setattr(free.api.ui, "notify", lambda title, text="", **k: out.append((title, k["key"])))
    monkeypatch.setattr(free.api.ui, "withdraw", lambda key: out.append(("withdrawn", key)))
    return out


def element(title, percent=0, start=-5, end=20, upcoming=False, **more):
    offer = {"promotionalOffers": [{"startDate": stamp(start), "endDate": stamp(end), "discountSetting": {"discountPercentage": percent}}]}
    return {"title": title, "offerType": "BASE_GAME", "productSlug": f"{title.lower()}/home", "keyImages": [{"type": "OfferImageWide", "url": "https://x/a.jpg"}], "price": {"totalPrice": {"originalPrice": 1999, "fmtPrice": {"originalPrice": "$19.99"}}},
            "promotions": {"promotionalOffers": [] if upcoming else [offer], "upcomingPromotionalOffers": [offer] if upcoming else []}, **more}


def test_epic_says_what_is_free_and_what_is_next(offers):
    some = offers.epic({"data": {"Catalog": {"searchStore": {"elements": [element("One"), element("Cheaper", 50), element("Next", start=30, end=60, upcoming=True), {"title": "Nothing", "promotions": None},
                                                                         element("Secret", productSlug="[]"), element("Hidden", productSlug="", urlSlug="a" * 32)]}}}})
    assert [(o.title, o.later, o.worth) for o in some] == [("One", False, "$19.99"), ("Next", True, "$19.99"), ("Secret", False, "$19.99"), ("Hidden", False, "$19.99")]
    assert [o.address.rsplit("/", 1)[1] for o in some] == ["one", "next", "free-games", "free-games"], "a page that is not there yet is not made up"


def test_steam_only_what_is_really_free(offers):
    row = lambda app, final, off: (f'<a href="https://store.steampowered.com/app/{app}/x" data-ds-appid="{app}"><img src="https://x/{app}.jpg"><span class="title">Game &amp; {app}</span>'            # noqa: E731
                                   f'<div data-price-final="{final}" data-discount="{off}"><div class="discount_original_price">$9.99</div></div></a>')
    page = {"results_html": row(1, 0, 100) + row(2, 599, 80) + row(3, 0, 0) + row(4, 0, 100)}
    some = offers.steam(page, lambda app: {"type": "dlc" if app == "4" else "game"})
    assert [(o.title, o.extra, o.worth, o.address) for o in some] == [("Game & 1", False, "$9.99", "https://store.steampowered.com/app/1/"), ("Game & 4", True, "$9.99", "https://store.steampowered.com/app/4/")]


def test_itch_and_the_others(offers):
    item = lambda name, off: f"<item><plainTitle>{name}</plainTitle><discountpercent>{off}</discountpercent><fullPrice>$3.00</fullPrice><saleends>Tue, 05 Jan 2027 18:00:00 GMT</saleends><link>https://a.itch.io/{name}</link><description><![CDATA[A <b>game</b>]]></description></item>"     # noqa: E731
    some = offers.itch([item("One", 100) + item("Two", 75), item("One", 100)])
    assert [(o.title, o.about, datetime.fromtimestamp(o.ends, UTC).day) for o in some] == [("One", "A game", 5)]
    entry = lambda title, platforms, **more: {"title": title, "platforms": platforms, "status": "Active", "type": "Game", "open_giveaway_url": "https://www.gamerpower.com/open/x", "worth": "$4.99", "end_date": "N/A", **more}      # noqa: E731
    some = offers.others([entry("My Darkest Witch (IndieGala) Giveaway", "PC, DRM-Free"), entry("Memoria (GOG) Giveaway", "PC, GOG"), entry("Steampunk Itch (Stove) Giveaway", "PC"), entry("Dire Echo (itchio) Giveaway", "PC, Itch.io"),
                          entry("Dwarven Realms (Steam) Key Giveaway", "PC, Steam", worth="N/A"), entry("Old", "PC", status="Expired"), entry("Bad", "PC", open_giveaway_url="javascript:x"), entry("Skin", "PC, Steam", type="DLC")])
    assert [(o.shop, o.title, o.where) for o in some] == [("other", "My Darkest Witch", "IndieGala"), ("gog", "Memoria", ""), ("other", "Steampunk Itch", "Stove"), ("itch", "Dire Echo", ""), ("steam", "Dwarven Realms", ""), ("steam", "Skin", "")]
    assert some[4].worth == "" and some[5].extra


def test_the_shop_itself_counts_for_more(offers, monkeypatch):
    own = offers.Offer("steam", "The Game!", "https://store.steampowered.com/app/1/")
    listed = offers.Offer("steam", "the game", "https://www.gamerpower.com/open/x", worth="$5.00", ends=time.time() + 3600, listed=True)
    gone = offers.Offer("gog", "Gone", "https://x", ends=time.time() - 60, listed=True)

    def silent():
        raise ValueError("no")
    monkeypatch.setattr(offers, "SOURCES", {"steam": lambda: [own], "epic": silent, "others": lambda: [listed, gone]})
    some, quiet = offers.everything()
    assert [o.address for o in some] == [own.address] and some[0].ends and some[0].worth == "$5.00" and quiet == ["epic: ValueError"]


def test_somebody_is_told_once(free, offers, said):
    make = lambda n, **k: offers.Offer("epic", f"Game {n}", "https://x", worth="$10", ends=time.time() + 5 * 86400, **k)          # noqa: E731
    free._found(([make(n) for n in range(6)], []))
    assert said == [("6 games are being given away", "new")] and free.unseen() == 6
    free._found(([make(n) for n in range(6)], []))
    assert len(said) == 1, "it is no news the second time"
    free._found(([make(n) for n in range(7)], []))
    assert said[-1] == ("Game 6 is free on Epic Games", "new.epic:game6")
    free._found(([make(7, begins=time.time() + 9000)], []))
    assert len(said) == 2, "what is only coming is not free"
    free._found(([make(7)], []))
    assert said[-1][0].startswith("Game 7") and free._timer.isActive()


def test_what_is_wanted_can_be_chosen(free, offers, said):
    some = [offers.Offer("epic", "A", "https://x", worth="$20"), offers.Offer("itch", "B", "https://x", worth="$2"), offers.Offer("steam", "C", "https://x", worth="$20", extra=True), offers.Offer("steam", "D", "https://x"), offers.Offer("other", "E", "https://x")]
    free._found((some, []))
    names = lambda: [o.title for o in free.shown()]          # noqa: E731
    assert names() == ["A", "B", "D", "E"]
    free.config.set("worth", 5)
    assert names() == ["A", "D"], "a price nobody has said is not too low, except where anything can be on the list"
    free.config.set("extras", True)
    free.config.set("shop_epic", False)
    assert names() == ["C", "D"]


def test_a_shop_that_is_silent_keeps_what_it_had(free, offers, said):
    a, b, c = offers.Offer("epic", "A", "https://x"), offers.Offer("itch", "B", "https://x"), offers.Offer("gog", "C", "https://x", listed=True)
    free._found(([a, b, c], []))
    free._found(([b], ["epic: Timeout"]))
    assert {o.title for o in free.offers} == {"A", "B"}, "C is really gone"


def test_having_one_and_being_reminded(free, offers, said):
    free.config.set("remind", True)
    free.config.set("tell", False)
    a, b = (offers.Offer("epic", n, "https://x", ends=time.time() + 3 * 3600) for n in "AB")
    free.have(a)
    said.clear()
    free._found(([a, b], []))
    free._found(([a, b], []))
    assert said == [("B is not free for much longer", "ends.epic:b")] and free.unseen() == 1


def test_the_page_shows_them(free, offers, said, qapp, monkeypatch):
    page = importlib.import_module("playrax_ext_free_games.page")
    free._found(([offers.Offer("epic", "A", "https://x", worth="$9"), offers.Offer("gog", "B", "https://x", begins=time.time() + 90000)], []))
    one = page.FreeGamesPage(free)
    one.resize(900, 700)
    one.show()
    qapp.processEvents()
    assert [len(cards) for _t, cards in one.wall.parts] == [1, 1] and free.unseen() == 0 and not one.grab().isNull()
    opened = []
    monkeypatch.setattr(free.api.ui, "open_url", opened.append)
    one.wall.parts[0][1][0].tick.click()
    qapp.processEvents()
    assert [t.text() for t, _c in one.wall.parts] == ["Coming up", "You have these"] and not opened
    free.open(free.offers[0])
    assert opened == ["https://x"]
    page.Settings(free).deleteLater()
    rows = free._console(None).rows
    assert [r.words for r in rows] == ["Coming up", "B", "You have these", "A"]
    one.hide()
    one.deleteLater()


def test_only_the_weekly_game_of_epic(free, offers):
    free.offers = [offers.Offer("epic", "Weekly", "https://x"), offers.Offer("epic", "Some Promotion", "https://x", listed=True), offers.Offer("gog", "Other", "https://x", listed=True)]
    assert len(free.shown()) == 3
    free.config.set("epic_weekly", True)
    assert [o.title for o in free.shown()] == ["Weekly", "Other"]
    free.config.set("without", "horror, OTHER")
    assert [o.title for o in free.shown()] == ["Weekly"]


def test_only_what_enough_people_like(free, offers, said, monkeypatch):
    module = importlib.import_module("playrax_ext_free_games")
    monkeypatch.setattr(module, "PAUSE", 0)
    monkeypatch.setattr(module, "on_gui", lambda fn, *a: fn(*a))
    some = [offers.Offer("epic", "Good", "https://x"), offers.Offer("steam", "Bad", "https://store.steampowered.com/app/7/"), offers.Offer("itch", "Unknown", "https://x"), offers.Offer("steam", "Hat", "https://x", extra=True)]
    asked = []
    monkeypatch.setattr(module, "reviews", lambda app: asked.append(app) or {"Good": (93, 4000), "Bad": (31, 90)}.get(app))
    free.ratings = {}
    free.offers = some
    free._rate(some)
    assert asked == ["Good", "Bad", "Unknown"] and free.rating(some[0]) == (93, 4000) and free.rating(some[2]) is None
    free._rate(some)
    assert len(asked) == 3, "what is known is not asked again"
    free.config.set("rating", 70)
    assert [o.title for o in free.shown()] == ["Good", "Unknown"]
    free.ratings, free._rating, later = {}, False, []
    monkeypatch.setattr(free, "run_async", lambda fn, *a, on_done=None, **_k: later.append((fn, a, on_done)))
    free._found((some, []))
    assert not said, "nobody knows yet whether they are any good"
    later[0][0](*later[0][1])
    later[0][2]()
    assert said == [("2 games are being given away", "new")]
    free.config.set("unrated", False)
    assert [o.title for o in free.shown()] == ["Good"]
    free.config.set("many", 5000)
    assert not free.shown()


def test_what_steam_says_of_a_game(offers, monkeypatch):
    row = lambda name, about="": f'<a href="x"><span class="title">{name}</span><span class="search_review_summary" data-tooltip-html="Very Positive&lt;br&gt;{about}"></span></a>'            # noqa: E731
    page = {"results_html": row("Hades II", "97% of the 90,000 user reviews for this game are positive.") + row("Hades&trade;", "98% of the 261,384 user reviews for this game are positive.")}
    assert offers.reviews("Hades", page) == (98, 261384) and offers.reviews("Hades III", page) is None and offers.reviews("New", {"results_html": row("New", "No user reviews")}) is None
    monkeypatch.setattr(offers.requests, "get", lambda *_a, **_k: SimpleNamespace(status_code=429))
    with pytest.raises(offers.Enough):
        offers.reviews("Hades")


def test_what_is_in_the_library_is_not_news(free, offers, said, monkeypatch):
    monkeypatch.setattr(free.api.library, "all", lambda: [SimpleNamespace(name="Hades®", source="Epic Games"), SimpleNamespace(name="Celeste", source="steam")])
    free._library()
    some = [offers.Offer("epic", "Hades", "https://x"), offers.Offer("epic", "Celeste", "https://x"), offers.Offer("epic", "New", "https://x")]
    assert [free.has(o) for o in some] == [True, False, False]
    free.config.set("own_anywhere", True)
    assert [free.has(o) for o in some] == [True, True, False]
    free._found((some, []))
    assert "New" in str(said) or said and said[0][1] == "new"
    assert free.unseen() == 1
    free.config.set("own", False)
    assert free.unseen() == 3
    free._owned = None


def test_it_can_be_looked_from_the_settings(free, qapp, monkeypatch):
    page, looked = importlib.import_module("playrax_ext_free_games.page"), []
    monkeypatch.setattr(free, "look", lambda: looked.append(1))
    one = page.Settings(free)
    one.go.click()
    assert looked == [1] and one.go.isEnabled()
    free.busy = True
    free.news.changed.emit()
    assert not one.go.isEnabled() and "Looking" in one.said.text()
    one.deleteLater()


# ── ProtonDB ─────────────────────────────────────────────────────────────────
@pytest.fixture
def proton(manager, monkeypatch, qapp):
    ext = manager.require("protondb") and manager.extensions["protondb"].instance
    ext.known, ext.found, ext._busy, ext._waiting, ext._not_before = {}, {}, False, {}, 0.0
    ext.config.set("native", False)
    monkeypatch.setattr(ext.api.metadata, "search_steam", lambda _title: "")
    monkeypatch.setattr(ext.api.metadata, "steam_appid", lambda game: game.number)

    def at_once(fn, *a, on_done=None, on_error=None):
        try:
            found = fn(*a)
        except Exception as exc:                          # noqa: BLE001
            on_error(exc)
        else:
            on_done(found)
    monkeypatch.setattr(ext, "run_async", at_once)
    module = importlib.import_module("playrax_ext_protondb")
    monkeypatch.setattr(module, "PAUSE", 0)
    monkeypatch.setattr(module, "on_gui", lambda fn, *a: fn(*a))
    monkeypatch.setattr(ext.api.games, "updated", lambda _g: None)
    yield ext, module
    ext.config.reset()


def windows(number, **more):
    return SimpleNamespace(**{"id": f"g{number}", "name": f"Game {number}", "platform": "windows", "number": number, **more})


def answer(monkeypatch, module, says):
    asked = []

    def fetch(number):
        asked.append(number)
        said = says[number] if isinstance(says, dict) else says
        if isinstance(said, Exception):
            raise said
        return {"tier": said, "best": "platinum", "trend": "platinum", "sure": "strong", "score": 0.8, "total": 1200}
    monkeypatch.setattr(module, "fetch", fetch)
    return asked


def test_ratings_are_kept_until_they_are_old(proton, monkeypatch):
    ext, module = proton
    asked = answer(monkeypatch, module, {"1": "gold", "2": module.Unknown("2"), "3": "gold"})
    games = [windows("1"), windows("2"), windows("3", platform="linux"), windows("")]
    ext.look_up(games)
    assert asked == ["1", "2"] and ext.handles(games[0]) and not ext.handles(games[1])
    ext.look_up(games)
    assert asked == ["1", "2"], "nothing is asked twice"
    ext.known["1"]["when"] -= 15 * 86400
    ext.look_up(games)
    assert asked[2:] == ["1"]
    ext.config.set("days", 0)
    ext.known["1"]["when"] = 1
    assert not ext.old("1"), "only when somebody says so"
    ext.look_up(games, anyway=True)
    assert asked[3:] == ["1", "2"]
    ext.config.set("native", True)
    ext.look_up(games)
    assert asked[5:] == ["3"]


def test_games_from_other_stores_are_found_by_their_name(proton, monkeypatch):
    """Chivalry 2 from Epic had no rating, for nobody knew its number on Steam."""
    ext, module = proton
    asked, looked = answer(monkeypatch, module, "gold"), []
    monkeypatch.setattr(ext.api.metadata, "search_steam", lambda title: looked.append(title) or {"Chivalry 2": "1824220"}.get(title, ""))
    games = [windows("", id="a", name="Chivalry 2", source="epic"), windows("", id="b", name="Only On Epic", source="epic"), windows("", id="c", name="Tool", source="steam")]
    ext.look_up(games)
    assert looked == ["Chivalry 2", "Only On Epic"] and asked == ["1824220"] and ext.rating(games[0])["tier"] == "gold" and not ext.handles(games[1])
    ext.look_up(games)
    assert len(looked) == 2 and len(asked) == 1
    ext.look_up(games, anyway=True)
    assert looked[2:] == ["Only On Epic"] and len(asked) == 2


def test_what_is_asked_for_in_between_has_its_turn(proton, monkeypatch):
    ext, module = proton
    asked = answer(monkeypatch, module, "gold")
    first, second = windows("1"), windows("2")
    ext._busy = True
    ext.look_up([second])
    ext._busy = False
    ext.look_up([first])
    assert asked == ["1", "2"]


def test_right_after_installing_all_games_are_looked_up(proton, manager, monkeypatch):
    ext, module = proton
    asked = answer(monkeypatch, module, "gold")
    monkeypatch.setattr(ext.api.library, "all", lambda: [windows("1"), windows("3", platform="linux")])
    ext.config.reset()
    manager.events.send_to("protondb", "app_started")
    assert asked == ["1", "3"], "those made for Linux as well"


def test_a_service_that_does_not_answer_is_left_alone(proton, monkeypatch):
    ext, module = proton
    ext.known["1"] = {"tier": "gold", "when": 1}
    asked = answer(monkeypatch, module, module.Unreachable("Timeout"))
    ext.look_up([windows("1"), windows("2")])
    assert asked == ["1"] and ext.rating(windows("1"))["tier"] == "gold" and not ext._busy
    assert ext.look_up([windows("2")]) is False


def test_a_rating_that_changes_is_said_where_somebody_wants_that(proton, monkeypatch):
    ext, module = proton
    said = []
    monkeypatch.setattr(ext.api.ui, "notify", lambda title, text="", **_k: said.append((title, text)))
    ext.known["1"] = {"tier": "gold", "when": 1}
    answer(monkeypatch, module, "silver")
    ext.look_up([windows("1")])
    assert not said
    ext.known["1"] = {"tier": "gold", "when": 1}
    ext.config.set("tell", True)
    ext.look_up([windows("1")])
    assert said == [("Game 1 runs worse now", "Gold → Silver")]


def test_what_protondb_answers_is_read(proton, monkeypatch):
    ratings = importlib.import_module("playrax_ext_protondb.ratings")
    says = {"tier": "gold", "bestReportedTier": "platinum", "trendingTier": "platinum", "confidence": "strong", "score": 0.79, "total": 2115}

    def get(_address, **_k):
        return SimpleNamespace(status_code=code, raise_for_status=lambda: None, json=lambda: says)
    monkeypatch.setattr(ratings.requests, "get", get)
    code = 200
    assert ratings.fetch("5") == {"tier": "gold", "best": "platinum", "trend": "platinum", "sure": "strong", "score": 0.79, "total": 2115}
    assert ("Reports", "2 115", "users") in ratings.told(ratings.fetch("5"))
    for bad, how in (({"tier": "pending"}, 200), ([], 200), (says, 404)):
        says, code = bad, how
        with pytest.raises(ratings.Unknown):
            ratings.fetch("5")
    with pytest.raises(ratings.Unknown):
        ratings.fetch("../x")


def test_the_medal_and_the_page_can_be_seen(proton, qapp, monkeypatch):
    ext, _module = proton
    badge, page = importlib.import_module("playrax_ext_protondb.badge"), importlib.import_module("playrax_ext_protondb.page")
    for tier in ("platinum", "borked"):
        ext.known["1"] = {"tier": tier, "when": time.time(), "trend": "gold", "total": 12, "score": 0.5, "sure": "low", "best": "gold"}
        one = badge.Badge(ext, windows("1"))
        assert one.width() > 100 and not one.grab().isNull()
        one.deleteLater()
    monkeypatch.setattr(ext.api.library, "all", lambda: [windows("1"), windows("2")])
    settings = page.Settings(ext)
    assert "1 of 2" in settings.said.text() and not settings.grab().isNull()
    settings.deleteLater()
    assert [r.words for r in ext._console(windows("1")).rows][0] == "Rating"
