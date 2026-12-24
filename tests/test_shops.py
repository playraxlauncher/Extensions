"""The window with the stores' shops, with a shop of our own on this computer in it."""

from __future__ import annotations

import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QUrl

from playrax.api import require

pytest.importorskip("PySide6.QtWebEngineWidgets")

PAGES = {
    "/": "<title>Front</title><h1>Shop</h1>",
    "/game/willow_run": "<title>Willow Run</title>",
    "/game/meadow": "<title>Meadow</title>",
    "/checkout": "<title>Pay</title>",
    "/opens": "<title>Opens</title><script>function go(){window.open('/pay', 'pay', 'width=400,height=400')}</script>",
    "/pay": "<title>Bank</title>",
    "/launcher": "<title>Launcher</title><script>setTimeout(() => location.href = 'goggalaxy://apps/a%3Ab%3Awillow?action=install', 50)</script>",
    "/login": "<title>Login</title>",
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
        body = PAGES.get(path, "").encode()
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body or b"<title>Nothing</title>")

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
    refreshed = []
    monkeypatch.setattr(gog, "refresh", lambda quiet=False: refreshed.append(quiet))
    with gog.library.edit() as data:
        was = dict(data)
        data.update({"account": "somebody", "games": {"willow": {"id": "willow", "title": "Willow™ Run"}}})
    Handler.seen.clear()
    there.open("gog")
    window = there.window
    assert until(qapp, lambda: window.windowTitle().startswith("Front"))
    yield SimpleNamespace(window=window, place=window.place, store=gog, shops=there, refreshed=refreshed, at=server)
    window.close()
    window.let_go()
    window.foot.hide()
    with gog.library.edit() as data:
        data.clear()
        data.update(was)


def goes_to(qapp, shop, path: str, title: str) -> None:
    shop.place.open(shop.at + path)
    assert until(qapp, lambda: shop.window.windowTitle().startswith(title)), shop.window.windowTitle()


def test_every_store_is_a_tab_and_there_is_one_button(manager):
    there = require("storefronts").shops()
    assert [s.store_name for s in there.stores.values()] == ["Amazon Games", "Epic Games", "GOG", "Humble Bundle", "itch.io", "Steam"]
    assert len([b for b in manager.toolbar_buttons() if b.id == "shop"]) == 1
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
    assert shop.window.owned_btn.isVisibleTo(shop.window)
    goes_to(qapp, shop, "/game/meadow", "Meadow")
    assert not shop.window.owned_btn.isVisibleTo(shop.window)
    assert not shop.window.sign_btn.isVisibleTo(shop.window), "somebody is signed in"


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
    assert until(qapp, lambda: shop.window.windowTitle().startswith("Bank"))
    assert len(shop.place.views) == 2 and shop.window.back_btn.isEnabled()
    shop.place.back()
    assert until(qapp, lambda: shop.window.windowTitle().startswith("Opens")) and len(shop.place.views) == 1
    shop.place.view.page().runJavaScript("go()")
    assert until(qapp, lambda: shop.window.windowTitle().startswith("Bank"))
    shop.place.view.page().runJavaScript("window.close()")
    assert until(qapp, lambda: len(shop.place.views) == 1), "a payment that is done closes itself"


def test_a_link_for_the_launcher_shows_the_game(qapp, shop, monkeypatch):
    asked = []
    monkeypatch.setattr(shop.store, "show_in_library", asked.append)
    goes_to(qapp, shop, "/launcher", "Launcher")
    assert until(qapp, lambda: asked == ["willow"])
    shop.place._app_link("goggalaxy://apps/nothing")
    assert shop.window.foot.isVisibleTo(shop.window) and asked == ["willow"]


def test_a_file_goes_to_the_downloads(qapp, shop, tmp_path, monkeypatch):
    from sys import modules
    module = modules[require("storefronts").Shops.__module__]
    monkeypatch.setattr(module.QStandardPaths, "writableLocation", lambda _where: str(tmp_path))
    shop.place.view.page().runJavaScript("location.href = '/file'")
    assert until(qapp, lambda: (tmp_path / "setup.bin").is_file() and shop.window._said is not None)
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


def test_a_closed_shop_lets_go_of_its_pages(qapp, shop):
    shop.window.close()
    assert shop.place.views
    shop.shops._make_room()
    assert shop.place.views == []
    shop.shops.open("gog")
    assert until(qapp, lambda: shop.window.windowTitle().startswith("Front"))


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
    monkeypatch.setattr(steam, "api", SimpleNamespace(steam=SimpleNamespace(available=True), library=SimpleNamespace(get=lambda _i: None),
                                                      ui=SimpleNamespace(open_url=opened.append)))
    assert steam.app_link("steam://run/7") and shown == ["7"] and opened == [], "a page does not start a game"
    assert steam.app_link("steam://friends/") and opened == ["steam://friends/"]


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
