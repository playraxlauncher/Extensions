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
