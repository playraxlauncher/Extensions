"""What itch.io has, for console mode: the lists it publishes as feeds."""

from __future__ import annotations

import re
import xml.etree.ElementTree as xml

from playrax.api import require, tr
from playrax.api.types import Offer, Shelf

stores = require("storefronts")


class ItchShop(stores.Catalogue):
    ROWS = (("https://itch.io/feed/featured.xml", "shop_featured"), ("https://itch.io/games/new-and-popular.xml", "shop_popular"),
            ("https://itch.io/games/top-sellers.xml", "shop_best_selling"), ("https://itch.io/games/on-sale.xml", "shop_on_sale"),
            ("https://itch.io/games/top-rated.xml", "shop_best_rated"), ("https://itch.io/games/free.xml", "shop_free_games"))

    def shelves(self) -> list:
        out, trouble = [], None
        for address, words in self.ROWS:
            try:
                out.append(Shelf(tr(words), self.read(self.ask(address, text=True)), id=address.rsplit("/", 1)[-1][:-4]))
            except Exception as exc:                       # noqa: BLE001 – one row of several
                self.store.log.info("%s: %s", address, exc)
                trouble = exc
        if not out and trouble is not None:
            raise trouble
        return out

    @staticmethod
    def read(feed: str) -> list:
        if "<!DOCTYPE" in feed or "<!ENTITY" in feed:      # a feed has neither, and what they can do to a reader is nothing good
            return []
        out = []
        for item in xml.fromstring(feed).iter("item"):
            def say(name: str, item=item) -> str:
                return (item.findtext(name) or "").strip()
            address, title = say("link"), say("plainTitle") or say("title")
            if not title or not address.startswith("https://"):
                continue
            off = int(say("discountpercent") or 0) if say("discountpercent").isdigit() else 0
            systems = [name for tag, name in (("linux", "Linux"), ("windows", "Windows"), ("osx", "macOS"), ("html", tr("shop_in_browser")), ("android", "Android"))
                       if item.find(f"platforms/{tag}") is not None]
            price = stores.price_of(say("price"))
            off = 0 if price == tr("shop_free") else off   # half of nothing
            out.append(Offer(key=address, title=title.replace("\u200b", ""), address=address, picture=say("imageurl"), price=price, before=say("fullPrice") if off else "", off=off,
                             about=stores.words_of(say("description")), facts=[f for f in ((tr("shop_made_by"), re.sub(r"^https://([^.]+)\..*", r"\1", address)),
                                                                                           (tr("shop_plays_on"), ", ".join(systems))) if f[1]]))
        return out
