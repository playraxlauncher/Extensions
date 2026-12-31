"""The stores' shops as parts of Playrax's store, with a shop of our own on this computer in it, and what console mode is told of them."""

from __future__ import annotations

import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, Qt, QUrl

from playrax.api import require

pytest.importorskip("PySide6.QtWebEngineWidgets")

PAGES = {
    "/": "<title>Front</title><h1>Shop</h1>",
    "/game/willow_run": "<title>Willow Run</title>",
    "/game/meadow": "<title>Meadow</title>",
    "/checkout": "<title>Pay</title>",
    "/opens": "<title>Opens</title><script>let n = 0; function go(){window.open('/pay', 'pay' + n++, 'width=400,height=400')}</script>",
    "/pay": "<title>Bank</title>",
    "/launcher": "<title>Launcher</title><script>setTimeout(() => location.href = 'goggalaxy://apps/a%3Ab%3Awillow?action=install', 50)</script>",
    "/login": "<title>Login</title>",
    "/claims": "<title>Claims</title><script>function go(){fetch('/collections/add', {method: 'POST'})}</script>",
    "/paid": "<title>Paid</title><script>setTimeout(() => location.href = 'playrax:bought', 50)</script>",
}


class Handler(BaseHTTPRequestHandler):
    seen: list = []

    def do_GET(self):                                      # noqa: N802 – http.server
        path = self.path.split("?")[0]
        self.seen.append((path, self.headers.get("Cookie") or "", self.headers.get("User-Agent") or "", self.headers.get("Accept-Language") or ""))
        if path == "/file":
            self.send_response(200)
            self.send_header("Content-Disposition", 'attachment; filename="setup.bin"')
            self.send_header("Content-Length", "5")
            self.end_headers()
            self.wfile.write(b"hello")
            return
        if path == "/done":
            self.send_response(302)
            self.send_header("Location", "/back?code=abc")
            self.send_header("Set-Cookie", "session=mine; Path=/; Max-Age=9000")
            self.end_headers()
            return
        if path in ("/pass", "/quiet"):
            self.send_response(302)
            self.send_header("Location", self.path.partition("?to=")[2] or "/back?code=abc")
            if path == "/pass":
                self.send_header("Set-Cookie", "SSO=yes; Path=/; Max-Age=9000")
            self.end_headers()
            return
        body = PAGES.get(path, "").encode()
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body or b"<title>Nothing</title>")

    def do_POST(self):                                     # noqa: N802 – http.server
        self.do_GET()

    def log_message(self, *_args):
        pass


@pytest.fixture(scope="module")
def server():
    Handler.seen.clear()
    here = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=here.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{here.server_port}"
    require("storefronts").shops().close()                 # Qt wants the pages gone before their session
    here.shutdown()


def until(qapp, asked, seconds: float = 12.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qapp.processEvents()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)    # which a running application does by itself
        if asked():
            return True
        time.sleep(0.01)
    return bool(asked())


@pytest.fixture
def shop(manager, qapp, server, monkeypatch):
    """GOG's extension, with its shop on this computer, a game in the library and nobody to ask."""
    stores = require("storefronts")
    gog = manager.extensions["gog"].instance
    there = stores.shops()
    for name, value in {"home": server + "/", "shop_search": server + "/find?q={}", "shop_page": r"/game/([^/?#]+)", "shop_bought": r"/checkout"}.items():
        monkeypatch.setattr(gog, name, value, raising=False)
    signs, gog.web.signs = gog.web.signs, frozenset()      # as if the website were no matter of its own
    gog.config.set("shop_explained", True)
    monkeypatch.setattr(sys.modules[type(there).__module__].ShopPage, "GREETS", 10_000_000)      # it would wait for an answer
    refreshed = []
    monkeypatch.setattr(gog, "refresh", lambda quiet=False: refreshed.append(quiet))
    with gog.library.edit() as data:
        was = dict(data)
        data.update({"account": "somebody", "games": {"willow": {"id": "willow", "title": "Willow™ Run"}}, "fetched_at": time.time()})
    Handler.seen.clear()
    section = next(s for s in manager.store_sections() if s.title == "GOG")
    page = section.factory(None)
    page.resize(1100, 700)
    page.show()
    page.came()
    assert until(qapp, lambda: page.title()[0] == "Front")
    yield SimpleNamespace(page=page, place=page.place, store=gog, shops=there, refreshed=refreshed, at=server)
    page.went()
    page.close_pages()
    page.hide()
    there.pages.remove(page)
    page.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)          # now: a browser that is still there when Python ends takes it down
    gog.web.signs = signs
    gog._soon.clear()
    gog._soon_timer.stop()
    with gog.library.edit() as data:
        data.clear()
        data.update(was)


def goes_to(qapp, shop, path: str, title: str) -> None:
    shop.place.open(shop.at + path)
    assert until(qapp, lambda: shop.page.title()[0] == title), shop.page.title()


def test_every_store_is_a_part_of_the_store_and_has_no_button(manager):
    there = require("storefronts").shops()
    names = ["Amazon Games", "Epic Games", "GOG", "Humble Bundle", "itch.io", "Steam"]
    assert [s.store_name for s in there.stores.values()] == names
    ours = [e.value for e in manager.registry.get("store_sections") if e.owner != "recomp"]     # its games are not bought anywhere
    assert sorted(s.title for s in ours) == sorted(names) and all(s.web for s in ours)
    assert not [b for b in manager.toolbar_buttons() if b.id == "shop"]
    for store in there.stores.values():
        assert store.shop_home.startswith("https://") and (not store.shop_search or store.shop_search.count("{}") == 1)
        assert re.compile(store.shop_page) and re.compile(store.shop_bought)


def test_the_browser_does_not_say_that_it_is_qt(shop):
    path, _cookie, agent, language = Handler.seen[0]
    assert path == "/" and "Chrome/" in agent and "QtWebEngine" not in agent and language.startswith("en")


@pytest.mark.parametrize("typed, address", [
    ("itch.io/games", "https://itch.io/games"), ("https://x.test/a b", "S:https%3A%2F%2Fx.test%2Fa+b"), ("https://x.test/a", "https://x.test/a"),
    ("Baldur's Gate 3", "S:Baldur%27s+Gate+3"), ("hades", "S:hades"), ("S.T.A.L.K.E.R.", "S:S.T.A.L.K.E.R."), ("  ", ""), ("javascript:alert(1)", "S:javascript%3Aalert%281%29")])
def test_what_is_typed_is_an_address_or_a_search(manager, typed, address):
    from sys import modules
    shop = modules[require("storefronts").Shops.__module__]
    assert shop.wanted(typed, "S:{}") == address


def test_the_address_says_whose_page_it_is(manager):
    from sys import modules
    shop = modules[require("storefronts").Shops.__module__]
    assert shop.shown(QUrl("https://www.gog.com/en/game/x?a=1#b")) == "gog.com/en/game/x"
    assert shop.shown(QUrl("https://gog.com.evil.test/")) == "gog.com.evil.test"
    assert shop.shown(QUrl("http://gog.com/")) == "http://gog.com"
    assert shop.shown(QUrl("about:blank")) == ""


def test_a_game_somebody_has_is_known_by_its_page(qapp, shop):
    goes_to(qapp, shop, "/game/willow_run", "Willow Run")
    assert shop.page.owned_btn.isVisibleTo(shop.page)
    goes_to(qapp, shop, "/game/meadow", "Meadow")
    assert not shop.page.owned_btn.isVisibleTo(shop.page)
    assert not shop.page.sign_btn.isVisibleTo(shop.page), "somebody is signed in"


def test_the_library_is_looked_through_after_something_may_have_been_bought(qapp, shop):
    goes_to(qapp, shop, "/game/meadow", "Meadow")
    assert shop.refreshed == []
    goes_to(qapp, shop, "/checkout", "Pay")
    assert shop.refreshed == [], "not while somebody is paying"
    goes_to(qapp, shop, "/", "Front")
    assert until(qapp, lambda: shop.refreshed == [True])
    goes_to(qapp, shop, "/checkout", "Pay")
    goes_to(qapp, shop, "/", "Front")
    assert not until(qapp, lambda: len(shop.refreshed) > 1, 0.5), "and not again right away"


def test_what_a_shop_opens_comes_on_top_and_goes_again(qapp, shop):
    goes_to(qapp, shop, "/opens", "Opens")
    shop.place.view.page().runJavaScript("go()")
    assert until(qapp, lambda: shop.page.title()[0] == "Bank")
    assert len(shop.place.views) == 2 and shop.page.back_btn.isEnabled()
    shop.place.back()
    assert until(qapp, lambda: shop.page.title()[0] == "Opens") and len(shop.place.views) == 1
    shop.place.view.page().runJavaScript("go()")
    assert until(qapp, lambda: shop.page.title()[0] == "Bank")
    shop.place.view.page().runJavaScript("window.close()")
    assert until(qapp, lambda: len(shop.place.views) == 1), "a payment that is done closes itself"


def test_a_link_for_the_launcher_shows_the_game(qapp, shop, monkeypatch):
    asked = []
    monkeypatch.setattr(shop.store, "show_in_library", asked.append)
    goes_to(qapp, shop, "/launcher", "Launcher")
    assert until(qapp, lambda: asked == ["willow"])
    shop.place._app_link("goggalaxy://apps/nothing")
    assert shop.page.foot.isVisibleTo(shop.page) and asked == ["willow"]


def test_a_file_goes_to_the_downloads(qapp, shop, tmp_path, monkeypatch):
    from sys import modules
    module = modules[require("storefronts").Shops.__module__]
    monkeypatch.setattr(module.QStandardPaths, "writableLocation", lambda _where: str(tmp_path))
    shop.place.view.page().runJavaScript("location.href = '/file'")
    assert until(qapp, lambda: (tmp_path / "setup.bin").is_file() and shop.page._said is not None)
    assert (tmp_path / "setup.bin").read_bytes() == b"hello"
    assert until(qapp, lambda: shop.shops._downloads == [])
    assert shop.place.currentWidget() is shop.place.view, "a download is not a page that failed"


def test_a_page_that_cannot_be_reached_can_be_tried_again(qapp, shop):
    shop.place.open("http://127.0.0.1:9/")
    assert until(qapp, lambda: shop.place.currentWidget() is shop.place.trouble)
    assert "127.0.0.1" in shop.place.trouble_text.text()
    goes_to(qapp, shop, "/", "Front")
    assert shop.place.currentWidget() is shop.place.view
    goes_to(qapp, shop, "/not-there", "Nothing")
    assert shop.place.currentWidget() is shop.place.view, "the shop's own page for that is shown"


def test_the_sign_in_and_the_shop_are_one_session_until_somebody_signs_out(qapp, shop, monkeypatch):
    stores = require("storefronts")
    page = stores.SignInPage(store="GOG", address=shop.at + "/done", caught=lambda a: "abc" if "/back?code=abc" in a else "", finish=lambda code: "me")
    dialog = stores.SignIn(shop.store.api, page, None, shop.store.web)
    dialog.show()
    assert until(qapp, lambda: dialog.account == "me")
    Handler.seen.clear()
    shop.place.reload()
    assert until(qapp, lambda: any("session=mine" in cookie for _p, cookie, *_ in Handler.seen)), "the shop knows who it is"
    monkeypatch.setattr(shop.store, "forget_account", lambda: None)
    before = shop.store.web.folder / str(shop.store.web._number)
    assert before.is_dir()
    Handler.seen.clear()
    shop.store.sign_out()
    assert until(qapp, lambda: any(p == "/" for p, *_ in Handler.seen)), "the shop is there again, for anybody"
    assert not any("session" in cookie for _p, cookie, *_ in Handler.seen)
    assert until(qapp, lambda: not before.exists()), "and nothing is left of the session"


def test_a_shop_nobody_is_in_lets_go_of_its_pages(qapp, shop):
    shop.shops._make_room()
    assert shop.place.views, "somebody is looking at it"
    shop.page.went()
    assert shop.place.views
    shop.shops._make_room()
    assert shop.place.views == []
    shop.page.came()
    assert until(qapp, lambda: shop.page.title()[0] == "Front")


def test_escape_is_for_the_page_and_then_for_the_address(qapp, shop):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeyEvent
    asked = QKeyEvent(QEvent.Type.ShortcutOverride, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    asked.ignore()
    assert shop.place._keys.eventFilter(None, asked) and asked.isAccepted(), "the window does not hear of it"
    assert not shop.page.escape()


def test_a_page_that_is_gone_is_not_asked_to_close(qapp, shop, manager):
    before = len(shop.store.web._users)
    other = next(s for s in manager.store_sections() if s.title == "GOG").factory(None)
    assert len(shop.store.web._users) == before + 1 and other in shop.shops.pages
    other.deleteLater()
    assert until(qapp, lambda: len(shop.store.web._users) == before and len(shop.shops.pages) == 1)


def test_on_a_television(qapp, shop):
    shop.page.for_console(1.5)
    assert not shop.page.top.isVisibleTo(shop.page) and abs(shop.place.view.zoomFactor() - 1.5) < 0.01
    names = [c[0] for c in shop.page.choices()]
    from playrax.api import tr
    assert names[0] == tr("shop_search_word") and len(shop.page.choices()[0]) == 4 and tr("shop_home") in names
    goes_to(qapp, shop, "/game/willow_run", "Willow Run")
    assert shop.page.choices()[0][0] == tr("shop_owned")
    assert shop.page.back() and until(qapp, lambda: shop.page.title()[0] == "Front")
    assert until(qapp, lambda: shop.page.choices()[0][0] == tr("shop_search_word")) and not shop.page.back()
    shop.page.choices()[0][2]("meadow")
    assert until(qapp, lambda: shop.page.title()[0] == "Nothing")


# ── what console mode is told ────────────────────────────────────────────────
def catalogue(manager, monkeypatch, ext: str, answers: dict):
    found, asked = manager.extensions[ext].instance.catalogue(), []

    def ask(address, *, text=False, **params):
        asked.append((address, params))
        answer = next((a for part, a in answers.items() if part in address), None)
        if isinstance(answer, Exception) or answer is None:
            raise answer or OSError(address)
        return answer
    monkeypatch.setattr(found, "ask", ask)
    return found, asked


STEAM = {"item_type": 0, "success": 1, "visible": True, "name": "Hades", "appid": 1145360, "store_url_path": "app/1145360/Hades",
         "assets": {"asset_url_format": "steam/apps/1145360/${FILENAME}?t=1", "main_capsule": "x/capsule_616x353.jpg", "library_capsule": "library.jpg"},
         "basic_info": {"short_description": "Out of the Underworld", "developers": [{"name": "Supergiant"}]},
         "reviews": {"summary_filtered": {"review_score_label": "Very Positive", "percent_positive": 98}},
         "best_purchase_option": {"formatted_final_price": "$6.24", "formatted_original_price": "$24.99", "discount_pct": 75},
         "screenshots": {"all_ages_screenshots": [{"filename": "steam/apps/1145360/ss_1.jpg"}]}}


def test_steams_shelves(manager, monkeypatch):
    hidden = {**STEAM, "appid": 2, "visible": False}
    free = {"success": 1, "visible": True, "name": "Free one", "appid": 3, "is_free": True}
    shop, _asked = catalogue(manager, monkeypatch, "steam_library", {
        "featuredcategories": {"specials": {"items": [{"id": 1145360, "type": 0}, {"id": 2, "type": 0}, {"id": 9, "type": 1}]}, "new_releases": {"items": [{"id": 3, "type": 0}]}},
        "GetItems": {"response": {"store_items": [STEAM, hidden, free]}}, "storesearch": {"items": [{"type": "app", "id": 1145360}, {"type": "sub", "id": 5}]}})
    shelves = shop.shelves()
    assert [[o.title for o in s.offers] for s in shelves] == [["Hades"], [], ["Free one"], []]
    offer = shelves[0].offers[0]
    assert (offer.price, offer.before, offer.off) == ("$6.24", "$24.99", 75) and offer.address == "https://store.steampowered.com/app/1145360/Hades"
    assert offer.picture.endswith("/steam/apps/1145360/x/capsule_616x353.jpg?t=1") and offer.cover.endswith("library.jpg?t=1") and len(offer.shots) == 1
    assert shelves[2].offers[0].price == "Free" and shelves[2].offers[0].picture == ""
    assert [o.title for o in shop.find("hades")] == ["Hades"]


def test_gogs_shelves_go_on_without_one(manager, monkeypatch):
    one = {"id": "7", "title": "Seven", "storeLink": "https://www.gog.com/en/game/seven", "price": {"final": "€0.00", "base": "€5.00", "discount": "-100%", "finalMoney": {"amount": "0.00"}},
           "reviewsRating": 48, "operatingSystems": ["windows", "linux"], "screenshots": ["https://i.test/a_{formatter}.jpg"]}
    shop, asked = catalogue(manager, monkeypatch, "gog", {"catalog.gog.com": {"products": [one, {"id": "8"}]}, "/products/7": {"description": {"lead": "<b>Bold</b> &amp; plain<br>line<script>x()</script>"}}})
    shelves = shop.shelves()
    assert len(shelves) == 6 and [o.title for o in shelves[0].offers] == ["Seven"], "one without a name is no offer"
    offer = shop.details(shelves[0].offers[0])
    assert offer.price == "Free" and ("Reviews", "4.8 / 5") in offer.facts and offer.about == "Bold & plain\nline" and offer.shots == ["https://i.test/a_ggvgl_2x.jpg"]
    whole = shop.look
    monkeypatch.setattr(shop, "look", lambda **how: whole(**how) if "discounted" not in how else 1 / 0)
    assert len(shop.shelves()) == 5
    shop, _asked = catalogue(manager, monkeypatch, "gog", {})
    with pytest.raises(OSError):
        shop.shelves()


def test_itchs_feeds(manager, monkeypatch):
    item = ("<item><plainTitle>{}</plainTitle><link>{}</link><price>{}</price>{}<imageurl>https://i.test/a.png</imageurl><description><![CDATA[Nice.<br><img src='x'/>]]></description>"
            "<platforms><linux>yes</linux><html>yes</html></platforms></item>")
    feed = "<rss><channel>" + item.format("Oak", "https://ann.itch.io/oak", "$3.99", "<discountpercent>20</discountpercent><fullPrice>$4.99</fullPrice>") \
        + item.format("Free", "https://ann.itch.io/free", "$0.00", "<discountpercent>50</discountpercent>") + item.format("Bad", "javascript:alert(1)", "$1", "") + "</channel></rss>"
    shop, _asked = catalogue(manager, monkeypatch, "itchio", {"itch.io/": feed})
    oak, free = shop.shelves()[0].offers
    assert (oak.price, oak.before, oak.off, oak.about) == ("$3.99", "$4.99", 20, "Nice.") and ("By", "ann") in oak.facts
    assert (free.price, free.before, free.off) == ("Free", "", 0), "half of nothing is not an offer"
    assert shop.read("<!DOCTYPE x [<!ENTITY a 'b'>]><rss/>") == []


def test_what_epic_gives_away(manager):
    from sys import modules
    module = modules[type(manager.extensions["epic_games"].instance.catalogue()).__module__]

    def game(title, start, end, **more):
        when = [{"promotionalOffers": [{"startDate": start, "endDate": end, "discountSetting": {"discountPercentage": 0}}]}]
        return {"id": title, "title": title, "promotions": {"promotionalOffers": when}, "price": {"totalPrice": {"originalPrice": 999, "fmtPrice": {"originalPrice": "$9.99"}}}, **more}
    at = module.moment("2026-12-24T12:00:00.000Z")
    now, soon = module.EpicShop.read([game("Now", "2026-12-20T16:00:00.000Z", "2026-12-25T16:00:00.000Z", offerMappings=[{"pageSlug": "now-1"}]),
                                      game("Soon", "2026-12-25T16:00:00.000Z", "2026-12-26T16:00:00.000Z"), game("Over", "2026-11-20T16:00:00.000Z", "2026-11-25T16:00:00.000Z"),
                                      {"title": "Reduced", "promotions": None}], at)
    assert [o.title for o in now] == ["Now"] and [o.title for o in soon] == ["Soon"]
    assert now[0].address == "https://store.epicgames.com/p/now-1" and now[0].price == "Free" and now[0].before == "$9.99" and soon[0].price == ""


def test_the_answers_of_a_shop_are_kept_for_a_while(manager, monkeypatch):
    from sys import modules
    module, asked = modules[require("storefronts").Catalogue.__module__], []
    answer = SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"n": len(asked)}, text="")
    monkeypatch.setattr(module.requests, "get", lambda address, **_k: asked.append(address) or answer)
    shop = manager.extensions["gog"].instance.catalogue()
    assert shop.ask("https://a.test", page=1) == shop.ask("https://a.test", page=1) and len(asked) == 1
    shop.ask("https://a.test", page=2)
    assert len(asked) == 2


# ── what each store knows of its own pages ───────────────────────────────────
@pytest.mark.parametrize("ext, title, address, same", [
    ("gog", "The Witcher 3: Wild Hunt", "https://www.gog.com/en/game/the_witcher_3_wild_hunt", True),
    ("gog", "The Witcher 3: Wild Hunt", "https://www.gog.com/en/game/the_witcher_4", False),
    ("epic_games", "Control", "https://store.epicgames.com/p/control-316ad1", True),
    ("epic_games", "Control", "https://store.epicgames.com/en-US/p/control--season-pass", False),
    ("epic_games", "Alan Wake 2", "https://store.epicgames.com/en-US/p/alan-wake-2?lang=en-US", True),
    ("amazon_games", "Arcadia Fallen", "https://luna.amazon.com/claims/arcadia-fallen-aga/dp/amzn1.pg.item.5e2b?ingress=amzn", True),
    ("amazon_games", "Bloodshed", "https://luna.amazon.com/claims/bloodshed-epic/dp/amzn1.pg.item.8082", False),
    ("humble_bundle", "Fallout 4", "https://www.humblebundle.com/store/fallout-4", True),
    ("steam_library", "Hades", "https://store.steampowered.com/app/1145360/Hades/?snr=1", True),
    ("steam_library", "Hades", "https://store.steampowered.com/app/1145350/Hades_II/", False),
    ("itchio", "Celeste", "https://maddy.itch.io/celeste/purchase?popup=1", True),
    ("itchio", "Celeste", "https://maddy.itch.io/celeste64", False)])
def test_which_game_a_page_is_about(manager, monkeypatch, ext, title, address, same):
    store = manager.extensions[ext].instance
    game = require("storefronts").StoreGame(id="1145360", title=title, url="https://maddy.itch.io/celeste")
    monkeypatch.setattr(store, "games_known", lambda: {game.id: game})
    assert (store.shop_game(address) is game) is same


@pytest.mark.parametrize("ext, address, may", [
    ("gog", "https://www.gog.com/en/checkout/123", True), ("gog", "https://www.gog.com/en/game/x", False),
    ("epic_games", "https://store.epicgames.com/purchase?offers=1-a-b", True), ("epic_games", "https://store.epicgames.com/en-US/p/x", False),
    ("epic_games", "https://payment-website-pci.ol.epicgames.com/payment/v1/purchase", True),
    ("amazon_games", "https://luna.amazon.com/claims/x-aga/dp/amzn1.pg.item.1", True), ("amazon_games", "https://luna.amazon.com/claims/home", False),
    ("humble_bundle", "https://www.humblebundle.com/checkout", True), ("humble_bundle", "https://www.humblebundle.com/store/x", False),
    ("itchio", "https://a.itch.io/b/purchase", True), ("itchio", "https://a.itch.io/b/download/XYZ", True), ("itchio", "https://itch.io/games", False),
    ("steam_library", "https://store.steampowered.com/cart/", True), ("steam_library", "https://checkout.steampowered.com/checkout/", True),
    ("steam_library", "https://store.steampowered.com/app/1/", False)])
def test_where_something_may_be_bought(manager, ext, address, may):
    assert bool(re.search(manager.extensions[ext].instance.shop_bought, address)) is may


def test_steam_gets_the_links_that_are_for_it(manager, monkeypatch):
    steam, opened, shown = manager.extensions["steam_library"].instance, [], []
    game = require("storefronts").StoreGame(id="7", title="Seven")
    monkeypatch.setattr(steam, "games_known", lambda: {"7": game})
    monkeypatch.setattr(steam, "show_in_library", shown.append)
    monkeypatch.setattr(steam, "api", SimpleNamespace(tr=steam.api.tr, steam=SimpleNamespace(available=True), library=SimpleNamespace(get=lambda _i: None),
                                                      ui=SimpleNamespace(open_url=opened.append)))
    assert steam.app_link("steam://run/7") and shown == ["7"] and opened == [], "a page does not start a game"
    said = []
    monkeypatch.setattr(require("storefronts").shops(), "say", lambda _store, _text, action=None: said.append(action))
    assert steam.app_link("steam://friends/") and steam.app_link("steam://run/8") and opened == [], "nor does it open Steam"
    said[1][1]()
    assert opened == ["steam://run/8"], "somebody may"


# ── what is said, and what is noticed ────────────────────────────────────────
class Said:
    """A dialog that is answered at once."""

    seen: list = []
    wants_sign_in = False

    def __init__(self, store, _parent=None):
        self.seen.append(type(self).__name__)
        self.wants_sign_in = self.answer

    answer = False

    def exec(self):
        return 1

    def deleteLater(self):                                 # noqa: N802 – Qt
        pass


@pytest.fixture
def said(shop, monkeypatch):
    module = sys.modules[type(shop.page).__module__]
    how, who = type("Guide", (Said,), {}), type("NotSignedIn", (Said,), {})
    monkeypatch.setattr(Said, "seen", [])
    monkeypatch.setattr(module, "Guide", how)
    monkeypatch.setattr(module, "NotSignedIn", who)
    monkeypatch.setattr(type(shop.page), "GREETS", 10)
    asked = []
    monkeypatch.setattr(shop.store, "sign_in", lambda: asked.append("library"))
    monkeypatch.setattr(shop.store, "sign_in_website", lambda: asked.append("website"))
    shop.page.went()
    yield SimpleNamespace(seen=Said.seen, asked=asked, how=how, who=who)
    shop.store.web.signs = frozenset()
    shop.store.web._have = {}


def test_the_first_time_it_is_explained_and_never_again(qapp, shop, said):
    shop.store.config.set("shop_explained", False)
    shop.page.came()
    assert until(qapp, lambda: said.seen == ["Guide"])
    shop.page.went()
    shop.page.came()
    assert not until(qapp, lambda: len(said.seen) > 1, 0.4), "and somebody who is signed in is told nothing more"
    shop.page.how_btn.click()
    assert said.seen == ["Guide", "Guide"], "until they ask for it"


def test_whoever_is_not_signed_in_is_told_each_time(qapp, shop, said):
    store = shop.store
    store.web._have = {}                                   # another test was signed in
    store.web.signs = frozenset({"SSO"})                   # the library is signed in, and the website has never heard of anybody
    for times in (1, 2):
        shop.page.came()
        assert until(qapp, lambda n=times: said.seen == ["NotSignedIn"] * n)
        shop.page.went()
    shop.page.refresh()
    assert shop.page.sign_btn.isVisibleTo(shop.page), "there was no button at all for that"
    said.who.answer = True
    shop.page.came()
    assert until(qapp, lambda: said.asked == ["website"])
    store.web._have = {("SSO", "127.0.0.1", "/"): 0.0}
    shop.page.went()
    shop.page.came()
    shop.page.refresh()
    assert not until(qapp, lambda: len(said.seen) > 3, 0.4) and not shop.page.sign_btn.isVisibleTo(shop.page)


def test_the_guides_say_something_for_every_store(manager, qapp):
    module = sys.modules[require("storefronts").Shops.__module__]
    for store in require("storefronts").shops().stores.values():
        steps = store.shop_guide()
        assert len(steps) >= 3 and all(title and len(text) > 30 and "{" not in title + text and "guide" not in title for title, text in steps), store.store_name
        dialog = module.Guide(store)
        assert not dialog.wants_sign_in
        dialog.deleteLater()
        module.NotSignedIn(store).deleteLater()


def test_a_game_that_is_added_without_leaving_the_page_is_noticed(qapp, shop, monkeypatch):
    claimed, module = [], sys.modules[type(shop.store).__mro__[1].__module__]
    monkeypatch.setattr(module, "SOON", (0.1, 0.2, 0.2))
    monkeypatch.setattr(shop.store, "claimed", claimed.append)
    shop.page.close_pages()
    shop.store.web.close()
    monkeypatch.setattr(shop.store.web, "claims", r"^POST http://127[^?#]*/collections/")
    shop.page.came()
    goes_to(qapp, shop, "/claims", "Claims")
    assert shop.refreshed == []
    shop.place.view.page().runJavaScript("go()")
    assert until(qapp, lambda: len(shop.refreshed) == 3), "a store may take a while to know of it itself"
    assert claimed == [shop.at + "/claims"] and not until(qapp, lambda: len(shop.refreshed) > 3, 0.5)
    monkeypatch.undo()


def test_after_paying_it_goes_back_to_the_game(qapp, shop):
    goes_to(qapp, shop, "/game/meadow", "Meadow")
    shop.place.view.setUrl(QUrl(shop.at + "/paid"))
    assert until(qapp, lambda: shop.page.title()[0] == "Paid")
    assert until(qapp, lambda: shop.page.title()[0] == "Meadow")
    assert shop.store._soon_timer.isActive() and shop.page.foot.isVisibleTo(shop.page)


def test_the_way_to_a_launcher_ends_in_a_sentence(qapp, shop, monkeypatch):
    monkeypatch.setattr(shop.store, "shop_client", r"/find")
    goes_to(qapp, shop, "/game/meadow", "Meadow")
    shop.page.foot.hide()
    shop.place.view.page().runJavaScript("location.href = '/find'")
    assert until(qapp, lambda: shop.page.foot.isVisibleTo(shop.page)) and shop.page.title()[0] == "Meadow"


def test_what_is_the_same_as_before_disturbs_nobody(manager):
    gog = manager.extensions["gog"].instance
    stores = require("storefronts")
    games = [stores.StoreGame(id="a", title="A")]
    with gog.library.edit() as data:
        was = dict(data)
        data.clear()
    try:
        assert gog._keep(games, {"a"}) and not gog._keep(games, {"a"}) and not gog._keep(games, None)
        assert gog._keep(games, set()) and gog._keep([], None)
    finally:
        with gog.library.edit() as data:
            data.clear()
            data.update(was)


def test_the_library_is_looked_at_again_when_it_is_old(shop):
    shop.store.look_if_old(60)
    assert shop.refreshed == []
    with shop.store.library.edit() as data:
        data["fetched_at"] = time.time() - 700
    shop.store._tried = -1000.0
    shop.store.look_if_old(600)
    shop.store.look_if_old(600)
    assert shop.refreshed == [True], "and not over and over when it cannot be reached"


@pytest.fixture
def paper(qapp, shop):
    """A page with words of our own at an address of a store's, in a browser that has the store's script in it."""
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    module, gone, made = sys.modules[type(shop.page).__module__], [], []

    class Page(QWebEnginePage):
        def acceptNavigationRequest(self, url, _kind, _main):   # noqa: N802 – Qt
            gone.append(url.toString())
            return not url.scheme().startswith(("playrax", "steam"))

    def show(store, address, html):
        profile = QWebEngineProfile(shop.page)
        claims = [sys.modules[type(shop.store.web).__module__].claim(profile, s) for s in ("playrax", "steam")]
        page = Page(profile, shop.page)
        page.scripts().insert(module.script(store.shop_script, inside=store.script_inside))
        loaded = []
        page.loadFinished.connect(loaded.append)
        page.setHtml(html, QUrl(address))
        made.append((page, profile, claims))
        assert until(qapp, lambda: loaded)
        return page
    yield SimpleNamespace(show=show, gone=gone)
    for page, *_rest in made:
        page.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def ask(qapp, page, words):
    out = []
    page.runJavaScript(words, 0, out.append)
    assert until(qapp, lambda: out)
    return out[0]


def test_steams_page_does_not_ask_for_steam(qapp, manager, paper):
    steam = manager.extensions["steam_library"].instance
    page = paper.show(steam, "https://store.steampowered.com/app/440/", """<head><script>function ShowGotSteamModal(a){document.title='Got Steam?'}
        function DisplayReceiptPage(){document.title='Thank you'}</script></head><a class="header_installsteam_btn" href="#">Install Steam</a>""")
    assert ask(qapp, page, "getComputedStyle(document.querySelector('.header_installsteam_btn')).display") == "none"
    page.runJavaScript("ShowGotSteamModal('steam://run/440', 'x', 'y')")
    assert until(qapp, lambda: "steam://run/440" in paper.gone) and ask(qapp, page, "document.title") != "Got Steam?"
    page.runJavaScript("DisplayReceiptPage()")
    assert until(qapp, lambda: "playrax:bought" in paper.gone) and ask(qapp, page, "document.title") == "Thank you", "what the page does itself is still done"


def test_epics_window_about_its_launcher_is_closed(qapp, manager, paper):
    epic = manager.extensions["epic_games"].instance
    page = paper.show(epic, "https://store.epicgames.com/en-US/p/x", "<title>Game</title><div id='root'></div>")
    page.runJavaScript("""document.getElementById('root').innerHTML = `<div role="dialog" aria-labelledby="launcher-onboard-rewards-intro-title"><button onclick="document.title='wrong'">x</button></div>`""")
    assert not until(qapp, lambda: "playrax:bought" in paper.gone, 0.4), "the one that says thank you may stay"
    page.runJavaScript("""document.getElementById('root').innerHTML = `<div role="dialog" aria-labelledby="launcher-onboard-install-prompt-title"><button onclick="document.title='closed'">x</button>
        <a href="https://launcher-public-service-prod06.ol.epicgames.com/launcher/api/installer/download/EpicGamesLauncherInstaller.exe">Get</a></div>`""")
    assert until(qapp, lambda: "playrax:bought" in paper.gone) and ask(qapp, page, "document.title") == "closed"


@pytest.mark.parametrize("ext, request_, claims", [
    ("steam_library", "POST https://store.steampowered.com/freelicense/addfreelicense/1234", True), ("steam_library", "POST https://checkout.steampowered.com/checkout/finalizetransaction/", True),
    ("steam_library", "GET https://store.steampowered.com/freelicense/addfreelicense/1234", False), ("steam_library", "POST https://store.steampowered.com/cart/", False),
    ("itchio", "POST https://ann.itch.io/oak/add-to-collection?source=game", True), ("itchio", "POST https://itch.io/game/collections/77", True), ("itchio", "GET https://itch.io/game/collections/77", False),
    ("epic_games", "POST https://payment-website-pci.ol.epicgames.com/purchase/confirm-order?namespace=x", True), ("epic_games", "POST https://store.epicgames.com/graphql", False),
    ("gog", "GET https://www.gog.com/giveaway/claim", True)])
def test_the_requests_that_add_a_game(manager, ext, request_, claims):
    assert bool(re.search(manager.extensions[ext].instance.shop_claims, request_)) is claims


@pytest.mark.parametrize("ext, address, client", [
    ("steam_library", "https://store.steampowered.com/about/?snr=1", True), ("steam_library", "https://store.steampowered.com/app/1/about_a_boy/", False),
    ("epic_games", "https://store.epicgames.com/en-US/download", True), ("epic_games", "https://store.epicgames.com/en-US/p/download-the-game", False),
    ("gog", "https://www.gog.com/galaxy", True), ("gog", "https://www.gog.com/en/game/galaxy_trucker", False)])
def test_the_pages_about_a_launcher(manager, ext, address, client):
    assert bool(re.search(manager.extensions[ext].instance.shop_client, address)) is client


def test_a_free_game_steam_does_not_list_is_found(manager, monkeypatch):
    steam, asked = manager.extensions["steam_library"].instance, []

    def answer(*args, **_k):
        asked.append(args)
        return [{"app_id": 10, "name": "Ten", "type": "game"}] if "--license" not in args else [{"app_id": 440, "name": "TF", "type": "game"}, {"app_id": 9, "name": "Nine", "type": "game"}]
    monkeypatch.setattr(steam, "ask", answer)
    assert [g.id for g in steam.fetch_games(None)] == ["10"] and len(asked) == 1
    try:
        steam.claimed("https://store.steampowered.com/app/440/Team_Fortress_2/")
        steam.claimed("https://store.steampowered.com/app/440/")
        assert steam.config.get("claimed") == ["440"]
        assert [g.id for g in steam.fetch_games(None)] == ["10", "440"], "and no other that nobody asked for"
    finally:
        steam.config.set("claimed", [])


def test_humbles_shop_begins_with_the_session_of_the_library(manager, qapp, tmp_path, monkeypatch):
    humble = manager.extensions["humble_bundle"].instance
    site = type(humble.site)(tmp_path, humble.log)
    monkeypatch.setattr(humble, "site", site)
    monkeypatch.setattr(type(humble), "account", "me")
    site.keep_cookie("_sess", "one", ".humblebundle.com", "/")
    site.keep_cookie("csrf", "two", "auth.humblebundle.com", "/")
    cookies = {bytes(c.name()).decode(): (c.domain(), origin.host()) for c, origin in humble.web_cookies()}
    assert cookies == {"_sess": (".humblebundle.com", "humblebundle.com"), "csrf": ("", "auth.humblebundle.com")}
    from PySide6.QtNetwork import QNetworkCookie
    for name, value in ((b"_sess", b"new"), (b"advert", b"x")):
        cookie = QNetworkCookie(name, value)
        cookie.setDomain(".humblebundle.com")
        cookie.setPath("/")
        humble.web_cookie(cookie)
    humble._write_down()
    assert until(qapp, lambda: {c["value"] for c in site.cookies()} == {"new", "two"}), "renewed in the shop, and nothing else let in"


# ── one sign-in for the library and the website ──────────────────────────────
def cookie_of(session, name: str, value: str = "x", host: str = "127.0.0.1"):
    from PySide6.QtNetwork import QNetworkCookie
    made = QNetworkCookie(name.encode(), value.encode())
    made.setPath("/")
    session.profile().cookieStore().setCookie(made, QUrl(f"http://{host}/"))


@pytest.fixture
def passing(qapp, shop, monkeypatch):
    """The same shop, for a store whose library can sign its website in: the pass gives a cookie and goes on."""
    store, asked = shop.store, []
    Handler.passes = 0

    def web_pass(address):
        asked.append(address)
        return f"{shop.at}/pass?to={address}"
    for name, value in {"can_pass": True, "web_asks": r"/login", "web_pass": web_pass, "is_pass": lambda a: "/pass" in a, "after_sign_in": lambda a: ""}.items():
        monkeypatch.setattr(store, name, value, raising=False)
    store.web.signs = frozenset({"SSO"})
    shop.page.went()
    shop.page.close_pages()
    cookies = store.web.profile().cookieStore()
    cookies.cookieAdded.connect(store.web._came)
    cookies.cookieRemoved.connect(store.web._left)
    store.web._was = None                                  # as it is before the cookies of the last time are looked through
    store.web._tell.start()
    shop.place._passed = -1000.0
    shop.page.here = True
    yield SimpleNamespace(**vars(shop), asked=asked)
    vars(store).pop("_who", None)
    store.web.signs = frozenset()
    store.web.close()
    store.web.forget()


def test_the_website_is_signed_in_with_the_library(qapp, passing):
    passing.page.came()
    assert passing.place.currentWidget() is passing.place.waiting, "nobody sees it as a stranger first"
    assert until(qapp, lambda: passing.page.title()[0] == "Front" and passing.place.currentWidget() is passing.place.view)
    assert passing.asked == [passing.at + "/"] and passing.store.web.signed_in and not passing.place.bound_for
    passing.place.open(passing.at + "/game/meadow")
    assert until(qapp, lambda: passing.page.title()[0] == "Meadow")
    assert len(passing.asked) == 1, "it knows already"


def test_what_the_website_is_told_is_never_shown(qapp, passing):
    seen = set()
    passing.place.moved.connect(lambda: seen.add(passing.page.address.url.toString()))
    passing.page.came()
    assert until(qapp, lambda: passing.page.title()[0] == "Front")
    assert not any("/pass" in address for address in seen)


def test_the_websites_own_question_is_answered_by_the_library(qapp, passing, monkeypatch):
    passing.page.came()
    assert until(qapp, lambda: passing.page.title()[0] == "Front" and len(passing.asked) == 1)
    goes_to(qapp, passing, "/game/meadow", "Meadow")
    passing.place._passed = -1000.0                                              # a long time later it has forgotten who that was
    passing.place.view.setUrl(QUrl(passing.at + "/login"))
    assert until(qapp, lambda: len(passing.asked) == 2 and passing.page.title()[0] == "Meadow" and not passing.place.bound_for), "and back to where somebody was"
    passing.place.view.setUrl(QUrl(passing.at + "/login"))
    assert until(qapp, lambda: passing.page.title()[0] == "Login"), "told once and asked again: then it is for the person"
    assert len(passing.asked) == 2


def test_who_is_signed_in_is_still_known_the_next_time(qapp, passing):
    """The browser keeps its cookies and does not say so. The shop was signed in anew at every opening."""
    web, wait = passing.store.web, lambda s: until(qapp, lambda: False, s)
    passing.page.came()
    assert until(qapp, lambda: web.signed_in) and len(passing.asked) == 1
    note = passing.store.config.get("web_signs")
    assert not (note or {}).get("have"), "the browser itself writes it down later than that, and a crash would leave only this"
    passing.page.went()
    passing.page.close_pages()
    web.close()
    note = passing.store.config.get("web_signs")
    assert [one[:3] for one in note["have"]] == [["SSO", "127.0.0.1", "/"]] and "yes" not in str(note), "only that there is one"
    wait(0.3)
    passing.place._passed = -1000.0
    web._have = {}                                                     # as in a new Playrax
    Handler.seen.clear()
    passing.page.here = True
    passing.page.came()
    assert until(qapp, lambda: passing.page.title()[0] == "Front") and len(passing.asked) == 1 and web.signed_in
    assert any("SSO" in cookie for _path, cookie, *_ in Handler.seen), "and the website agrees"
    assert not until(qapp, lambda: passing.place.bound_for, 0.5)


def test_a_sign_that_has_run_out_is_none(passing):
    web = passing.store.web
    web._have = {("SSO", "127.0.0.1", "/"): time.time() - 5}
    assert not web.signed_in
    web._have = {("SSO", "help.x.test", "/"): time.time() + 500}
    assert not web.signed_in, "that is another website of theirs"
    web._have = {("SSO", "127.0.0.1", "/"): time.time() + 500, ("OLD", "127.0.0.1", "/"): 0.0}
    assert web.signed_in and web.has(["OLD"]) and not web.has(["NEW"])


def _taken(web, name="SSO"):
    """The website takes a sign away, the way the browser says so."""
    from PySide6.QtNetwork import QNetworkCookie
    gone = QNetworkCookie(name.encode(), b"x")
    gone.setDomain("127.0.0.1")
    gone.setPath("/")
    return gone


def test_a_sign_in_that_is_renewed_on_the_way_is_not_taken_for_none(qapp, passing, monkeypatch):
    """Steam does that once a day: it takes the old sign away, goes through two other addresses, and gives out the next one."""
    web, told = passing.store.web, []
    module = sys.modules[type(web).__module__]
    monkeypatch.setattr(module, "RENEWS", 0.5)
    monkeypatch.setattr(web, "told", told.append)
    web._have, web._was = {("SSO", "127.0.0.1", "/"): time.time() + 9000}, True
    web._left(_taken(web))
    assert web.signed_in, "for a moment it still counts"
    assert not until(qapp, lambda: told, 0.2)
    web._came(_taken(web))
    assert not until(qapp, lambda: told, 0.8) and web.signed_in and not web._going, "nobody was ever told of it"
    web._left(_taken(web))
    assert until(qapp, lambda: told == [False], 3) and not web.signed_in, "and somebody who really signed out is known to have"


def test_what_says_that_nobody_is_signed_in_goes_when_somebody_is(qapp, shop, said):
    store, gone = shop.store, []
    store.web._have, store.web.signs = {}, frozenset({"SSO"})
    said.who.reject = lambda _self: gone.append(True)
    shop.page._asking = said.who(store)
    shop.shops.website_changed(store)
    assert not gone, "nobody is, still"
    store.web._have = {("SSO", "127.0.0.1", "/"): 0.0}
    shop.shops.website_changed(store)
    assert gone == [True]
    shop.page._asking = None


def test_it_is_not_said_while_the_page_is_on_its_way(qapp, shop, said, monkeypatch):
    store, place = shop.store, type(shop.page.place)
    store.web._have, store.web.signs = {}, frozenset({"SSO"})
    monkeypatch.setattr(place, "loading", property(lambda _self: True))
    shop.page.came()
    assert not until(qapp, lambda: said.seen, 0.2)
    monkeypatch.setattr(place, "loading", property(lambda _self: False))
    assert until(qapp, lambda: said.seen == ["NotSignedIn"])


def test_a_website_that_does_not_renew_a_sign_in_is_told_again(qapp, passing, monkeypatch):
    monkeypatch.setattr(sys.modules[type(passing.place).__module__], "RENEWS", 100)
    monkeypatch.setattr(passing.store, "web_lives", ("SHORT",), raising=False)
    passing.store.web._have = {("SSO", "127.0.0.1", "/"): time.time() + 9000}          # signed in, from yesterday
    passing.place.open(passing.at + "/game/meadow")
    assert until(qapp, lambda: len(passing.asked) == 1), "it is there, and has renewed nothing"
    assert until(qapp, lambda: not passing.place.bound_for and passing.page.title()[0] == "Meadow")
    passing.place._passed = -1000.0
    passing.place.open(passing.at + "/")
    assert not until(qapp, lambda: len(passing.asked) > 1, 0.8), "once for each time the shop is opened"


def test_signing_in_before_a_page_is_all_there_comes_back_to_that_page(qapp, passing):
    passing.page.came()
    assert until(qapp, lambda: passing.page.title()[0] == "Front" and len(passing.asked) == 1 and not passing.place.bound_for)
    passing.place._passed = -1000.0
    passing.place._now_at(passing.place.view, QUrl(passing.at + "/game/meadow"))     # it has got there, and is still loading
    passing.place.view.setUrl(QUrl(passing.at + "/login"))
    assert until(qapp, lambda: len(passing.asked) == 2) and passing.asked[-1] == passing.at + "/game/meadow"
    assert until(qapp, lambda: passing.page.title()[0] == "Meadow" and not passing.place.bound_for)


def test_nobody_is_signed_in_anywhere_and_the_website_asks(qapp, passing, monkeypatch):
    monkeypatch.setattr(type(passing.store), "account", property(lambda self: getattr(self, "_who", "")))
    monkeypatch.setattr(passing.store, "ask_account", lambda: "me")
    monkeypatch.setattr(passing.store, "set_account", lambda name: setattr(passing.store, "_who", name))
    passing.page.came()
    assert until(qapp, lambda: passing.page.title()[0] == "Front") and passing.asked == []
    goes_to(qapp, passing, "/game/meadow", "Meadow")
    Handler.seen.clear()
    passing.place.view.setUrl(QUrl(passing.at + "/login"))
    assert until(qapp, lambda: passing.asked == [passing.at + "/game/meadow"] and passing.page.title()[0] == "Meadow" and not passing.place.bound_for)
    assert any(path == "/game/meadow" and "SSO" in cookie for path, cookie, *_ in Handler.seen), "it knows who is looking at it now"
    assert until(qapp, lambda: passing.store.web.signed_in, 3), "its cookies are told about a moment later"


def test_a_pass_that_cannot_be_had_leaves_the_shop(qapp, passing, monkeypatch):
    def no(_address):
        raise OSError("no network")
    monkeypatch.setattr(passing.store, "web_pass", no, raising=False)
    passing.page.came()
    assert until(qapp, lambda: passing.page.title()[0] == "Front" and passing.place.currentWidget() is passing.place.view)
    assert passing.page._said is not None and passing.page.foot.isVisibleTo(passing.page), "and it says so"


def test_the_library_is_signed_in_with_the_website(qapp, shop, monkeypatch):
    stores, store = require("storefronts"), shop.store
    page = stores.SignInPage(store="GOG", address=shop.at + "/quiet", caught=lambda a: "abc" if "/back?code=abc" in a else "", finish=lambda code: f"by {code}")
    monkeypatch.setattr(type(store), "account", property(lambda self: getattr(self, "_who", "")))
    monkeypatch.setattr(store, "set_account", lambda name: setattr(store, "_who", name))
    monkeypatch.setattr(store, "sign_in_page", lambda: page)
    monkeypatch.setattr(store, "quiet_sign_in", True, raising=False)
    store.web.signs = frozenset({"SSO"})
    store.web.profile().cookieStore().cookieAdded.connect(store.web._came)
    try:
        cookie_of(store.web, "OTHER")
        assert not until(qapp, lambda: store.account, 0.8)
        cookie_of(store.web, "SSO")
        assert until(qapp, lambda: store.account == "by abc") and store._quiet is None
        assert shop.page._said is None and shop.page.foot.isVisibleTo(shop.page), "and it is said"
        store._who = ""
        monkeypatch.setattr(store, "quiet_sign_in", False)
        store._website(True)
        assert shop.page._said is not None, "a store that wants to be asked is asked by the person"
    finally:
        vars(store).pop("_who", None)
        store.web.signs = frozenset()


def test_what_only_somebody_signed_in_has(manager):
    signs = {ext: manager.extensions[ext].instance.web_signs for ext in ("epic_games", "gog", "itchio", "steam_library", "amazon_games")}
    for names in signs.values():                         # what each of them gives a stranger, looked up on 2026-12-24
        assert names and not {"EPIC_DEVICE", "EPIC_SESSION_AP", "sessionid", "browserid", "itchio_token", "galaxy-login-s", "session-id", "session-token"} & set(names)


def test_epics_pass(manager, monkeypatch):
    epic = manager.extensions["epic_games"].instance
    monkeypatch.setattr(epic, "ensure_tools", lambda *_a: None)
    monkeypatch.setattr(epic, "_json", lambda *args, **_k: {"code": "0123456789abcdef0123456789abcdef"} if args[0] == "get-token" else 1 / 0)
    there = epic.web_pass("https://store.epicgames.com/en-US/p/x?a=1&b=2")
    assert there == "https://www.epicgames.com/id/exchange?exchangeCode=0123456789abcdef0123456789abcdef&redirectUrl=https%3A%2F%2Fstore.epicgames.com%2Fen-US%2Fp%2Fx%3Fa%3D1%26b%3D2"
    assert epic.is_pass(there) and "evil.test" not in epic.web_pass("https://epicgames.com.evil.test/")
    asks = re.compile(epic.web_asks)
    login = "https://www.epicgames.com/id/login?lang=en-US&redirectUrl=https%3A%2F%2Fstore.epicgames.com%2Fen-US%2Ffree-games"
    assert asks.search(login) and epic.after_sign_in(login) == "https://store.epicgames.com/en-US/free-games"
    assert epic.after_sign_in("https://www.epicgames.com/id/login?redirectUrl=https%3A%2F%2Fevil.test%2F") == ""
    assert not asks.search("https://www.epicgames.com/id/exchange?x=1") and not asks.search("https://store.epicgames.com/en-US/p/id/login")
    monkeypatch.setattr(epic, "_json", lambda *_a, **_k: {"code": "x&redirectUrl=//evil.test"})
    with pytest.raises(Exception, match="no code"):
        epic.web_pass("https://store.epicgames.com/")


def test_a_copied_code_is_all_it_takes(manager, qapp, monkeypatch):
    from PySide6.QtGui import QGuiApplication
    stores, epic, taken = require("storefronts"), manager.extensions["epic_games"].instance, []
    page = epic.sign_in_page()
    page.finish = lambda code: taken.append(code) or "me"
    dialog = stores.SignIn(epic.api, page, None, None)
    dialog.show()
    try:
        assert until(qapp, lambda: dialog.stack.currentWidget() is dialog.other), "its own page here turns everybody away"
        monkeypatch.setattr(type(dialog).__mro__[0].__init__.__globals__["QDesktopServices"], "openUrl", lambda _url: True)
        monkeypatch.setattr(QGuiApplication, "focusWindow", staticmethod(lambda: object()))
        board = QGuiApplication.clipboard()
        text = '{"redirectUrl":"https://localhost/launcher/authorized","authorizationCode":"%s","exchangeCode":null,"sid":null}'
        board.setText(text % ("0" * 32))
        dialog._look_at_clipboard()
        assert taken == [], "it was there before the browser was opened"
        dialog._open_elsewhere()
        board.setText("something private")
        board.setText('{"authorizationCode":null}')
        assert not until(qapp, lambda: taken, 0.2)
        board.setText(text % ("a1" * 16))
        assert until(qapp, lambda: dialog.account == "me") and taken == ["a1" * 16]
    finally:
        dialog.close()
        dialog.deleteLater()


def test_the_wheel_goes_as_far_in_a_shop_as_in_a_browser(qapp, shop):
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QKeyEvent, QWheelEvent
    shop.page.came()
    assert until(qapp, lambda: shop.page.title()[0] == "Front")
    view, seen = shop.place.view, []
    view.setHtml("<title>Long</title><body style='height:9000px'>", QUrl(shop.at + "/long"))
    assert until(qapp, lambda: shop.page.title()[0] == "Long" and view.focusProxy() is not None)
    until(qapp, lambda: False, 0.3)
    inside = view.focusProxy()
    escape = QKeyEvent(QEvent.Type.ShortcutOverride, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    escape.ignore()
    qapp.sendEvent(inside, escape)
    assert escape.isAccepted(), "Escape is for the page"
    at = QPointF(inside.rect().center())

    def turned() -> float:
        """How far down the page is, after another notch of the wheel."""
        qapp.sendEvent(inside, QWheelEvent(at, inside.mapToGlobal(at), QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                           Qt.ScrollPhase.NoScrollPhase, False))
        until(qapp, lambda: False, 0.5)
        seen.clear()
        view.page().runJavaScript("window.scrollY", 0, seen.append)
        until(qapp, lambda: seen)
        return seen[0]
    assert until(qapp, lambda: turned() > 0), "the first ones are lost while it is not painted yet"
    was = seen[0]
    assert 100 <= turned() - was <= 130
