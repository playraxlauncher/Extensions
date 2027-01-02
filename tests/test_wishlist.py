"""The Wishlist extension, with what the services would answer made up."""

import importlib
import time

import pytest

FEED = """<rss><channel><title>Bundle feed</title><item>
<guid>https://isthereanydeal.com/bundles/1/</guid><title>Night &amp; Day Bundle by Humble Bundle</title><link>https://isthereanydeal.com/bundles/1/</link>
<pubDate>Wed, 30 Dec 2026 22:26:51 +0100</pubDate><description><![CDATA[ <b>Tier 1</b><br /> <div> Price: $5.00 </div>
<a href="https://isthereanydeal.com/game/one/info/">Lantern &amp; Co</a><br /><a href="https://isthereanydeal.com/game/two/info/">Second Game</a><br />
<b>Tier 2</b><br /> <div> Price: $12.00 </div> <a href="https://isthereanydeal.com/game/three/info/">Third Game</a>
<br /> expires on Thu, 21 Jan 2100 06:00:28 +0100 | <a href=https://www.humblebundle.com/games/night>go to bundle</a> ]]></description></item>
<item><guid>2</guid><title>Old Bundle by Fanatical</title><link>https://x</link><pubDate>nonsense</pubDate><description><![CDATA[<b>Tier 1</b>
<a href="https://isthereanydeal.com/game/one/info/">Gone</a> expires on Thu, 21 Jan 2021 06:00:28 +0100 ]]></description></item></channel></rss>"""


@pytest.fixture
def wish(manager, qapp):
    ext = manager.require("wishlist") and manager.extensions["wishlist"].instance
    ext._timer.stop()
    ext.wishes, ext.prices, ext.lines, ext.told, ext.bundles, ext.when, ext.busy, ext.trouble = {}, {}, {}, {}, [], 0.0, False, ""
    ext.keys, ext.names, ext.not_these, ext.wait_until = {}, {}, set(), 0.0
    yield ext
    ext._timer.stop()
    ext.config.reset()


@pytest.fixture
def deals(wish):
    return importlib.import_module("playrax_ext_wishlist.deals")


@pytest.fixture
def said(wish, monkeypatch):
    out = []
    monkeypatch.setattr(wish.api.ui, "notify", lambda title, text="", **k: out.append((title, k["key"])))
    monkeypatch.setattr(wish.api.ui, "withdraw", lambda key: None)
    return out


def answer(wish, deals, *, prices=None, steam=None, bundles=None, silent=()):
    """As if the services had said this just now."""
    from copy import copy
    wishes = [copy(w) for w in wish.wishes.values()]
    wish.busy = True
    wish._found({"wishes": wishes, "prices": prices or {}, "steam": steam or {}, "bundles": bundles, "silent": list(silent)})


def cost(deals, *some, lowest=1.0):
    return deals.Prices([deals.Deal(shop, price, usual, "x") for shop, price, usual in some], lowest, 1.0, when=time.time())


def test_bundles_are_read_from_the_feed(deals):
    some = deals.bundles(FEED)
    assert len(some) == 1                                # the other is over
    one = some[0]
    assert (one.title, one.shop, one.address) == ("Night & Day Bundle", "Humble Bundle", "https://www.humblebundle.com/games/night")
    assert one.tiers == [("$5.00", ["Lantern & Co", "Second Game"]), ("$12.00", ["Third Game"])]
    assert one.began and one.ends > time.time()


def test_a_page_that_is_something_else_has_no_bundles(deals):
    assert deals.bundles("<html>try later</html>") == []


def test_a_game_is_on_the_list_once(wish):
    assert wish.add("Lantern", app="10") is not None
    assert wish.add("LANTERN™") is None
    assert wish.add("Other name", app="10") is None
    assert wish.add("  ") is None
    wish.drop("app:10")
    assert not wish.wishes


def test_what_is_worth_telling(wish, deals, said):
    one = wish.add("Lantern", app="10", shark="5")
    answer(wish, deals, prices={"5": cost(deals, ("1", 15, 20), ("7", 14, 20))})
    assert said == [] and wish.best(one).shop == "7"
    answer(wish, deals, prices={"5": cost(deals, ("1", 8, 20))})
    assert [k for _t, k in said] == ["sale.app:10"]
    answer(wish, deals, prices={"5": cost(deals, ("1", 8, 20))})
    assert len(said) == 1                                # once is enough
    answer(wish, deals, prices={"5": cost(deals, ("1", 5, 20))})
    assert len(said) == 2                                # cheaper still
    answer(wish, deals, prices={"5": cost(deals, ("1", 20, 20))})
    answer(wish, deals, prices={"5": cost(deals, ("1", 8, 20))})
    assert len(said) == 3                                # the next sale is another one
    assert [p for _w, p in wish.lines[one.key]] == [14, 8, 5, 20, 8]


def test_a_price_of_ones_own_is_what_counts(wish, deals, said):
    one = wish.add("Lantern", app="10", shark="5", target=4)
    answer(wish, deals, prices={"5": cost(deals, ("1", 5, 20), lowest=5)})
    assert said == [] and wish.why(one) == ""
    answer(wish, deals, prices={"5": cost(deals, ("1", 4, 20))})
    assert wish.why(one) == "target" and len(said) == 1


def test_the_lowest_price_ever_and_shops_left_out(wish, deals):
    one = wish.add("Lantern", app="10", shark="5")
    answer(wish, deals, prices={"5": cost(deals, ("1", 15, 20), ("7", 14, 20), lowest=14)})
    assert wish.why(one) == "lowest"
    wish.config.set("shops_out", ["7"])
    assert wish.best(one).shop == "1" and wish.why(one) == ""
    wish.config.set("shops_out", list(deals.SHOPS))
    assert wish.best(one) is None and wish.why(one) == ""


def test_quiet_games_say_nothing(wish, deals, said):
    one = wish.add("Lantern", app="10", shark="5")
    wish.change(one.key, quiet=True)
    answer(wish, deals, prices={"5": cost(deals, ("1", 1, 20))}, bundles=deals.bundles(FEED))
    assert said == []


def test_a_game_in_a_bundle(wish, deals, said):
    one = wish.add("Lantern & Co")
    answer(wish, deals, bundles=deals.bundles(FEED))
    assert [k for _t, k in said] == [f"bundle.{one.key}"]
    wish.config.set("bundle_shops_out", ["Humble Bundle"])
    assert wish.in_bundles(one) == [] and wish.shown_bundles() == []


def test_a_game_comes_out(wish, deals, said):
    wish.add("Lantern", app="10")
    there = {"name": "Lantern", "price": "", "usual": "", "off": 0, "out": 0, "picture": ""}
    answer(wish, deals, steam={"10": there})
    assert said == []
    answer(wish, deals, steam={"10": {**there, "out": 1700000000, "price": "9,99€"}})
    assert [k for _t, k in said] == ["out.app:10"]


def test_a_game_known_by_name_keeps_its_prices_when_its_number_is_found(wish, deals):
    from copy import copy
    one = wish.add("Lantern")
    asked = copy(one)
    asked.shark, asked.app = "5", "10"
    before = asked.key
    wish.lines[one.key] = [[1, 9.0]]
    # the worker filled its copy in, and the list still has the old one
    wish._found({"wishes": [asked], "prices": {"5": cost(deals, ("1", 8, 20))}, "steam": {}, "bundles": None, "silent": []})
    assert before == "app:10" and list(wish.wishes) == ["app:10"]
    assert [p for _w, p in wish.lines["app:10"]] == [9.0, 8]


def test_a_service_that_is_silent_costs_nothing(wish, deals, said):
    one = wish.add("Lantern", app="10", shark="5")
    answer(wish, deals, prices={"5": cost(deals, ("1", 15, 20))})
    wish.when = 0
    answer(wish, deals, silent=["CheapShark: Timeout"])
    assert wish.best(one).price == 15 and wish.when == 0 and not wish.busy


def test_what_was_kept_comes_back(wish, deals):
    wish.add("Lantern", app="10", shark="5", target=4)
    answer(wish, deals, prices={"5": cost(deals, ("1", 15, 20))}, bundles=deals.bundles(FEED))
    kept = wish.api.storage.load("wishlist.json", {})
    assert deals.Prices.unpack(kept["prices"]["app:10"]).best().price == 15
    assert kept["wishes"][0]["target"] == 4 and kept["bundles"][0]["tiers"][0][0] == "$5.00"


def test_the_pages_open(wish, deals, qapp):
    from playrax_ext_wishlist.page import AddWish, OneWish, Settings, WishlistPage
    one = wish.add("Lantern & Co", app="10", shark="5")
    answer(wish, deals, prices={"5": cost(deals, ("1", 8, 20), ("7", 9, 20))}, bundles=deals.bundles(FEED))
    for made in (WishlistPage(wish), OneWish(wish, one), AddWish(wish), Settings(wish)):
        made.resize(900, 600)
        assert not made.grab().isNull()
        if isinstance(made, WishlistPage):
            made.to("bundles")
            assert not made.grab().isNull()
        made.deleteLater()
    assert wish._console(None) is not None


# ── since 2.0 ────────────────────────────────────────────────────────────────
def keyed(deals, *some):
    return deals.Prices([deals.Deal(shop, price, 20.0, "x", to) for shop, price, to in some], 1.0, 1.0, when=time.time())


def test_a_key_for_steam_counts_wherever_it_is_sold(wish, deals):
    one = wish.add("Lantern", app="10")
    answer(wish, deals, prices={}, steam={})
    one.shark = "7"
    answer(wish, deals, prices={"7": keyed(deals, ("1", 9.0, "steam"), ("3", 6.0, "steam"), ("7", 5.0, "gog"), ("15", 4.0, "other"))})
    assert wish.best(one).shop == "15" and [d.shop for d in wish.offers(one)] == ["15", "7", "3", "1"]
    wish.config.set("places_out", ["gog", "epic", "ubisoft", "other"])
    assert [d.shop for d in wish.offers(one)] == ["3", "1"], "whoever only wants it on Steam hears of keys from Green Man Gaming, and not of GOG"
    from playrax_ext_wishlist import where
    assert "Steam" in where(wish.best(one)) and where(wish.offers(one)[1]) == "Steam"
    wish.config.set("shops_out", ["3"])
    assert [d.shop for d in wish.offers(one)] == ["1"]


def test_which_keys_are_for_steam_and_how_seldom_that_is_asked(wish, deals, monkeypatch):
    asked = []

    def get(address, **wanted):
        asked.append((address.rsplit("/", 1)[1], bool(wanted.get("steamworks"))))
        if address.endswith("/deals"):
            some = [{"gameID": "7", "steamAppID": "10", "storeID": "3"}] + ([] if wanted.get("steamworks") else [{"gameID": "7", "steamAppID": "10", "storeID": "15"}])
        else:
            some = {"7": {"cheapestPriceEver": {"price": "1", "date": 5}, "deals": [{"storeID": s, "price": "2", "retailPrice": "4", "dealID": "d"} for s in ("1", "3", "7", "15", "999")]}}
        return type("A", (), {"json": lambda _s: some, "text": ""})()
    monkeypatch.setattr(deals, "_get", get)
    monkeypatch.setattr(deals, "PAUSE", 0)
    monkeypatch.setattr(deals, "on_steam", lambda *_a: {})
    one, nowhere = wish.add("Lantern", app="10"), wish.add("Not sold", app="11")
    from copy import copy
    wish._found(wish._ask([copy(one), copy(nowhere)], "US"))
    assert [(d.shop, d.to, d.key) for d in wish.prices[one.key].deals] == [("1", "steam", False), ("3", "steam", True), ("7", "gog", False), ("15", "other", True)]
    assert asked.count(("deals", True)) == 1 and nowhere.asked and not nowhere.shark
    asked.clear()
    wish._found(wish._ask([copy(w) for w in wish.wishes.values()], "US"))
    assert ("deals", True) not in asked and ("deals", False) not in asked and wish.prices[one.key].deals[1].to == "steam", "it is known now"


def test_what_came_before_it_was_too_much_is_kept(wish, deals, monkeypatch):
    def get(address, **wanted):
        if address.endswith("/deals"):
            if wanted.get("steamworks"):
                raise deals.Enough("cheapshark", 900)
            some = [{"gameID": "7", "steamAppID": "10", "storeID": "3"}]
        else:
            some = {"7": {"deals": [{"storeID": "3", "price": "2", "retailPrice": "4", "dealID": "d"}]}}
        return type("A", (), {"json": lambda _s: some, "text": ""})()
    monkeypatch.setattr(deals, "_get", get)
    monkeypatch.setattr(deals, "PAUSE", 0)
    monkeypatch.setattr(deals, "on_steam", lambda *_a: {})
    one = wish.add("Lantern", app="10")
    from copy import copy
    wish._found(wish._ask([copy(one)], "US"))
    assert "too often" in wish.trouble and wish.best(one).price == 2.0 and wish.best(one).to == "" and one.shark == "7"
    assert 890 < wish.wait_until - time.time() <= 900 and wish._timer.interval() >= 900_000, "they have said how long to stay away"
    monkeypatch.setattr(deals, "_get", lambda *a, **k: 1 / 0)
    monkeypatch.setattr(deals, "bundles", lambda: [])
    assert wish._ask([copy(one)], "US")["silent"] == ["CheapShark: asked too often (cheapshark)"], "and nobody asks before that"
    wish.config.set("places_out", ["gog", "epic", "ubisoft", "other"])
    assert wish.best(one) is not None, "a key nobody has said anything about is most likely for Steam"


def test_the_list_keeps_in_step_with_steam(wish, monkeypatch):
    own = wish.add("Own game", app="1")
    there = [{"app": "1", "added": 5, "priority": 1}, {"app": "2", "added": 6, "priority": 2}, {"app": "3", "added": 7, "priority": 3}]
    assert wish._take_list(there) == 2 and {w.app for w in wish.wishes.values()} == {"1", "2", "3"}
    wish.drop("app:3")
    assert wish._take_list(there) == 0 and {w.app for w in wish.wishes.values()} == {"1", "2"}, "what was taken off here is not back in an hour"
    wish._take_list(there[2:])
    assert [w.app for w in wish.wishes.values()] == ["1"] and own.by == "", "gone from Steam, gone from here, but for what was added here"
    wish._take_list([])
    assert len(wish.wishes) == 1, "an empty answer empties nothing"


def test_bringing_it_from_steam(wish, monkeypatch, qapp):
    from tests.test_music import until
    some, got = [None], []
    monkeypatch.setattr(type(wish.api.steam), "wishlist", lambda _s: some[0], raising=False)
    wish.bring(lambda *a: got.append(a))
    assert until(qapp, lambda: got) and got == [(0, False)] and not wish.config.get("steam_sync"), "nobody is signed in"
    some[0] = [{"app": "5", "added": 1, "priority": 1}]
    wish.bring(lambda *a: got.append(a))
    assert until(qapp, lambda: len(got) == 2) and got[1] == (1, True) and wish.config.get("steam_sync")
    wish._timer.stop()


def test_the_grey_market_is_never_the_best_price(wish, deals, said, monkeypatch):
    one = wish.add("Lantern", app="10", target=5.0)
    one.shark = "7"
    grey = {"prices": {"7": keyed(deals, ("1", 9.0, "steam"))}, "steam": {}, "bundles": None, "silent": [], "grey": {"10": (3.2, "USD", "https://x")}}
    wish.busy = True
    from copy import copy
    wish._found({"wishes": [copy(one)], **grey})
    assert wish.grey_of(one) is None and wish.best(one).price == 9.0 and not said, "off, and nobody hears of it"
    wish.config.set("grey", True)
    wish._found({"wishes": [copy(one)], **grey})
    assert wish.grey_of(one) is None, "a number from any shop only for somebody who has asked for that"
    wish.config.set("grey_any", True)
    wish._found({"wishes": [copy(one)], **grey})
    assert wish.grey_of(one)[0] == 3.2 and wish.best(one).price == 9.0 and not wish.why(one) and not said, "seen, but not told of"
    wish.config.set("grey_tell", True)
    wish._found({"wishes": [copy(one)], **grey})
    assert said and said[-1][1] == "grey.app:10" and "key shop" in said[-1][0]
    answers = [{"success": False, "data": {"message": "Invalid key."}}, {"success": True, "data": {"10": {"url": "https://g/10", "prices": {"currentKeyshops": "3.10", "currency": "USD"}}, "11": None, "12": {"prices": {"currentKeyshops": None}}}}]
    monkeypatch.setattr(deals.requests, "get", lambda *a, **k: type("A", (), {"status_code": 200, "json": lambda _s: answers.pop(0)})())
    with pytest.raises(deals.WrongKey):
        deals.grey(["10"], "no", "US")
    assert deals.grey(["10", "11", "12"], "yes", "US") == {"10": (3.1, "USD", "https://g/10")}


def test_nobody_sees_the_grey_market_without_having_read_about_it(wish, qapp):
    from playrax_ext_wishlist.page import GreyMarket
    dialog = GreyMarket(wish)
    assert not dialog.yes.isEnabled()
    assert dialog.chosen() == ["loaded", "instant"] and not dialog.any.isChecked(), "no marketplace unless somebody picks it"
    dialog.any.setChecked(True)
    dialog.key.setText("a key")
    assert not dialog.yes.isEnabled()
    dialog.sure.setChecked(True)
    assert dialog.yes.isEnabled()
    dialog._yes()
    assert wish.config.get("grey") and wish.grey_key == "a key" and (wish.api.storage.path("grey.json").stat().st_mode & 0o777) == 0o600
    wish.set_grey_key("")
    wish._timer.stop()
    dialog.deleteLater()


def test_only_the_key_shops_somebody_picked_are_looked_in(wish, deals, qapp):
    from playrax_ext_wishlist.page import GreyMarket
    assert wish.key_shops() == []
    dialog = GreyMarket(wish)
    dialog.sure.setChecked(True)
    assert dialog.yes.isEnabled(), "no account is needed for the shops themselves"
    dialog.shops["instant"].setChecked(False)
    dialog.shops["kinguin"].setChecked(True)
    dialog._yes()
    assert [name for _id, name in wish.key_shops()] == ["Loaded (CDKeys)", "Kinguin"] and not wish.config.get("grey_any")
    assert deals.key_search("kinguin", "Tom & Jerry?") == "https://www.kinguin.net/listing?phrase=Tom%20%26%20Jerry%3F"
    wish._timer.stop()
    dialog.deleteLater()


def test_what_a_bundle_costs_is_a_sentence(wish, deals):
    from playrax_ext_wishlist import bundle_words
    one = deals.bundles(FEED)[0]
    assert bundle_words(one) == "$5.00 for 2 games, or $12.00 for all 3"
    one.tiers = [("$3.00", ["A", "B"])]
    assert bundle_words(one) == "$3.00 for 2 games"
    one.tiers = [("", ["A", "B"])]
    assert "Choose" in bundle_words(one)


def test_only_the_games_somebody_wants_are_told_of_and_counted(wish, deals, said):
    mine = wish.add("Lantern", app="10", shark="5")
    theirs = wish.add("Other", app="20", shark="6")
    theirs.by = "steam"
    cheap = {"5": cost(deals, ("1", 5, 20)), "6": cost(deals, ("1", 5, 20))}
    answer(wish, deals, prices=cheap)
    assert [k for _t, k in said] == [f"sale.{mine.key}"] and wish.badge() == "1", "what came from Steam's list is quiet until it is marked"
    wish.looked()
    assert wish.badge() == "", "seen"
    wish.watch(theirs.key, True)
    assert wish.badge() == "1"
    wish.config.set("badge", "all")
    assert wish.badge() == "2"
    wish.config.set("badge", "off")
    assert wish.badge() == ""
    wish.config.set("badge", "new")
    wish.config.set("which", "chosen")
    assert [w.key for w in wish.good()] == [theirs.key]
    wish.config.set("which", "all")
    wish.watch(mine.key, False)
    assert [w.key for w in wish.good()] == [theirs.key], "no is no, whatever else is chosen"
    wish.config.set("under", 3)
    assert not wish.good()


def test_a_big_sale_is_one_piece_of_news(wish, deals, said):
    for n in range(5):
        wish.add(f"Game {n}", app=str(100 + n), shark=str(n))
    answer(wish, deals, prices={str(n): cost(deals, ("1", 5, 20)) for n in range(5)})
    assert [k for _t, k in said] == ["sales"]


def test_the_list_out_of_a_backup_is_put_together_with_this_one(wish):
    here = {"wishes": [{"title": "Lantern", "app": "10", "target": 5.0}], "not_these": ["20"], "told": {"a": [1, 2]}}
    there = {"wishes": [{"title": "Lantern", "app": "10", "target": 9.0}, {"title": "Other", "app": "20"}], "told": {"b": [3, 4]}}
    both = wish._both("wishlist.json", here, there, True)
    assert [(w["app"], w.get("target")) for w in both["wishes"]] == [("10", 9.0), ("20", None)] and both["not_these"] == [] and set(both["told"]) == {"a", "b"}
    assert wish._both("wishlist.json", here, there, False)["wishes"][0]["target"] == 5.0
    assert [w["app"] for w in wish._both("wishlist.json", None, there, False)["wishes"]] == ["10", "20"]


# ── while the prices come in ──
def test_games_appear_with_their_prices_and_not_before(wish, deals, qapp):
    """All of a wishlist was there at once, without a price and with a button to buy, for as long as the looking took."""
    page_of = importlib.import_module("playrax_ext_wishlist.page")
    one, other = wish.add("Lantern", app="10", shark="5"), wish.add("Meadow", app="20", shark="6")
    page = page_of.WishlistPage(wish)
    page.resize(1000, 700)
    wish.busy = True
    wish._part({"who": "steam", "many": 0, "of": 2, "wishes": [], "prices": {}, "steam": {}, "keys": {}})
    page.refresh()
    assert wish.waiting(one) and page._sorted() == [] and page.findChildren(page_of.Coming) and not page.rows._at
    assert not page.grab().isNull()
    from copy import copy
    wish._part({"who": "prices", "many": 1, "of": 2, "wishes": [copy(w) for w in wish.wishes.values()], "prices": {"5": cost(deals, ("1", 8, 20))}, "steam": {}, "keys": {}})
    page.refresh()
    assert [w.title for w in page._sorted()] == ["Lantern"] and wish.step == ("prices", 1, 2) and page.findChildren(page_of.Coming)
    answer(wish, deals, prices={"5": cost(deals, ("1", 8, 20)), "6": cost(deals, ("1", 9, 9))})
    page.refresh()
    assert len(page._sorted()) == 2 and not wish.waiting(other) and wish.step is None
    page.deleteLater()


def test_a_long_list_has_rows_only_where_somebody_looks(wish, deals, qapp):
    """Every game was a row of its own, all of them were made again for each price that came in, and each step of the wheel painted them anew."""
    page_of = importlib.import_module("playrax_ext_wishlist.page")
    for n in range(300):
        wish.add(f"Game {n:03}", app=str(1000 + n), shark=str(n))
    answer(wish, deals, prices={str(n): cost(deals, ("1", 5, 20)) for n in range(300)})
    wish.config.set("order", "name")
    page = page_of.WishlistPage(wish)
    page.resize(1000, 700)
    page.show()
    for _ in range(20):
        qapp.processEvents()
    page.refresh()
    rows = page.findChildren(page_of.WishRow)
    assert 5 < len(rows) < 14 and page.rows._at[0].one.title == "Game 000"
    bar = page.scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    assert page.rows._at[299].one.title == "Game 299" and 0 not in page.rows._at
    page.refresh()
    assert len(page.findChildren(page_of.WishRow)) <= len(rows) + 2, "the same ones, going round"
    painted = []
    row = page.rows._at[299]
    row.draw = lambda p, was=row.draw: (painted.append(1), was(p))
    page.grab(), page.grab()
    assert len(painted) <= 1, "what has not changed is not painted again"
    wish.watch(row.one.key, False)
    page.refresh()
    page.grab()
    assert painted and page.rows._at[299].star.toolTip()
    page.deleteLater()


def test_what_came_out_on_the_way_is_still_said(wish, deals, said):
    from copy import copy
    one = wish.add("Lantern", app="10", shark="5")
    wish.change(one.key, out=0.0, watch=True)
    wish.busy = True
    out = {"10": {"name": "Lantern", "price": "", "usual": "", "off": 0, "out": 5, "picture": "", "free": False}}
    wish._part({"who": "steam", "many": 1, "of": 1, "wishes": [copy(one)], "prices": {}, "steam": out, "keys": {}})
    assert not said
    wish._found({"wishes": [copy(one)], "prices": {}, "steam": out, "bundles": None, "silent": []})
    assert any("out" in key for _t, key in said)
