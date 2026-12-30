"""What games cost: from CheapShark in a dozen shops, and from Steam in the money of whoever asks. And the bundles there are, from IsThereAnyDeal.

None of them wants an account, and none learns more than which games were
asked about. https://apidocs.cheapshark.com, https://isthereanydeal.com
"""

from __future__ import annotations

import html
import json
import re
import time
from dataclasses import asdict, dataclass, field
from email.utils import parsedate_to_datetime

import requests

SHARK = "https://www.cheapshark.com/api/1.0"
DEAL = "https://www.cheapshark.com/redirect?dealID="
STEAM = "https://api.steampowered.com"
BUNDLES = "https://isthereanydeal.com/feeds/US/USD/bundles.rss"
CREDITS = (("CheapShark", "https://www.cheapshark.com"), ("IsThereAnyDeal", "https://isthereanydeal.com"))
#: Between two questions, in seconds. They are free, and to stay so.
PAUSE = 0.8
#: As many games are asked about at once.
AT_ONCE = 25
#: The shops by CheapShark's numbers. What is not in here is not asked about any more.
SHOPS = {"1": "Steam", "25": "Epic Games", "7": "GOG", "2": "GamersGate", "3": "Green Man Gaming", "15": "Fanatical", "11": "Humble Store", "13": "Ubisoft", "21": "WinGameStore", "23": "GameBillet", "27": "Gamesplanet", "30": "IndieGala", "32": "AllYouPlay", "35": "DreamGame"}


class Enough(Exception):
    """They have been asked too often, and want to be left alone for a while."""


@dataclass
class Deal:
    shop: str                                            # by its number
    price: float
    usual: float
    id: str = ""

    @property
    def off(self) -> int:
        return round(100 * (1 - self.price / self.usual)) if self.usual > 0 and self.price < self.usual else 0

    @property
    def address(self) -> str:
        return DEAL + self.id if self.id else ""


@dataclass
class Prices:
    """What is known of one game: every shop's price in dollars, the lowest there ever was, and Steam's own in somebody's money."""

    deals: list[Deal] = field(default_factory=list)
    lowest: float = 0.0
    lowest_when: float = 0.0
    steam: str = ""                                      # as it is written: "6,12€"
    steam_usual: str = ""
    steam_off: int = 0
    when: float = 0.0

    def best(self, shops: set[str] | None = None) -> Deal | None:
        some = [d for d in self.deals if shops is None or d.shop in shops]
        return min(some, key=lambda d: (d.price, d.shop != "1"), default=None)

    def pack(self) -> dict:
        return asdict(self)

    @classmethod
    def unpack(cls, said: dict) -> Prices:
        try:
            return cls(**{**{k: v for k, v in said.items() if k in cls.__dataclass_fields__}, "deals": [Deal(**d) for d in said.get("deals") or []]})
        except TypeError:
            return cls()


@dataclass
class Match:
    """A game somebody may mean."""

    title: str
    shark: str = ""                                      # CheapShark's number for it
    app: str = ""                                        # and Steam's
    picture: str = ""
    cheapest: float = 0.0


@dataclass
class Bundle:
    id: str
    title: str
    shop: str
    address: str
    began: float = 0.0
    ends: float = 0.0
    tiers: list[tuple[str, list[str]]] = field(default_factory=list)      # what each costs, and the games in it

    @property
    def games(self) -> list[str]:
        return [g for _price, some in self.tiers for g in some]

    @property
    def over(self) -> bool:
        return 0 < self.ends < time.time()


def plain(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", re.sub(r"[™®©]", "", title).casefold()) or title.strip().casefold()


def _get(address: str, **wanted) -> requests.Response:
    answer = requests.get(address, params=wanted, headers={"User-Agent": "Playrax"}, timeout=20)
    if answer.status_code == 429:
        raise Enough(address.split("/")[2])
    answer.raise_for_status()
    return answer


# ── finding a game ───────────────────────────────────────────────────────────
def search(words: str) -> list[Match]:
    out = []
    for one in _get(f"{SHARK}/games", title=words, limit=30).json():
        app = str(one.get("steamAppID") or "")
        out.append(Match(str(one.get("external") or ""), str(one["gameID"]), app, cover(app) or str(one.get("thumb") or ""), float(one.get("cheapest") or 0)))
    return sorted(out, key=lambda m: (plain(m.title) != plain(words), not m.app))


def by_app(app: str) -> Match | None:
    """The same game at CheapShark by its number on Steam."""
    found = _get(f"{SHARK}/games", steamAppID=app).json()
    return Match(str(found[0]["external"]), str(found[0]["gameID"]), app, cover(app), float(found[0].get("cheapest") or 0)) if found else None


def cover(app: str) -> str:
    return f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app}/header.jpg" if app else ""


# ── prices ───────────────────────────────────────────────────────────────────
def prices(sharks: list[str]) -> dict[str, Prices]:
    """By CheapShark's numbers, a few at once."""
    out = {}
    for i in range(0, len(sharks), AT_ONCE):
        if i:
            time.sleep(PAUSE)
        said = _get(f"{SHARK}/games", ids=",".join(sharks[i:i + AT_ONCE])).json()
        for key, one in (said.items() if isinstance(said, dict) else ()):
            ever = one.get("cheapestPriceEver") or {}
            out[str(key)] = Prices([Deal(str(d["storeID"]), float(d["price"]), float(d["retailPrice"]), str(d.get("dealID") or "")) for d in one.get("deals") or [] if str(d.get("storeID")) in SHOPS],
                                   float(ever.get("price") or 0), float(ever.get("date") or 0), when=time.time())
    return out


def on_steam(apps: list[str], country: str) -> dict[str, dict]:
    """What Steam says of some games: ``{number: {"name", "price", "usual", "off", "out", "picture"}}``. ``out`` is when it came out, or 0."""
    out = {}
    for i in range(0, len(apps), 100):
        asked = {"ids": [{"appid": int(a)} for a in apps[i:i + 100]], "context": {"language": "english", "country_code": country}, "data_request": {"include_release": True, "include_assets": True}}
        for one in _get(f"{STEAM}/IStoreBrowseService/GetItems/v1/", input_json=json.dumps(asked)).json().get("response", {}).get("store_items") or []:
            if not one.get("name"):
                continue
            buy, release, assets = one.get("best_purchase_option") or {}, one.get("release") or {}, one.get("assets") or {}
            shape, header = str(assets.get("asset_url_format") or ""), str(assets.get("header") or "")
            out[str(one["appid"])] = {"name": str(one["name"]), "price": str(buy.get("formatted_final_price") or ""), "usual": str(buy.get("formatted_original_price") or ""), "off": int(buy.get("discount_pct") or 0),
                                      "out": 0 if release.get("is_coming_soon") else int(release.get("steam_release_date") or 0), "free": bool(one.get("is_free")),
                                      "picture": f"https://shared.fastly.steamstatic.com/store_item_assets/{shape.replace('${FILENAME}', header)}" if shape and header else cover(str(one["appid"]))}
    return out


def steam_wishlist(who: str) -> list[str]:
    """The games on a wishlist on Steam that anybody may see, by their numbers, the most wanted first. ``who`` is a number, a name or a page."""
    found = re.search(r"(7656\d{13})", who)
    number = found[1] if found else ""
    if not number:
        name = re.sub(r"^.*steamcommunity\.com/id/", "", who.strip()).strip("/ ").split("/")[0]
        if not re.fullmatch(r"[\w-]{2,64}", name):
            return []
        page = _get(f"https://steamcommunity.com/id/{name}/", xml="1").text
        found = re.search(r"<steamID64>(\d+)</steamID64>", page)
        if found is None:
            return []
        number = found[1]
    items = _get(f"{STEAM}/IWishlistService/GetWishlist/v1/", steamid=number).json().get("response", {}).get("items") or []
    return [str(i["appid"]) for i in sorted(items, key=lambda i: (int(i.get("priority") or 0) or 1 << 30, -int(i.get("date_added") or 0)))]


# ── bundles ──────────────────────────────────────────────────────────────────
def bundles(page: str | None = None) -> list[Bundle]:
    page = _get(BUNDLES).text if page is None else page
    out = []
    for item in re.findall(r"<item>(.*?)</item>", page, re.S):
        part = lambda name, item=item: html.unescape((re.search(rf"<{name}>(.*?)</{name}>", item, re.S) or ["", ""])[1]).strip()            # noqa: E731
        title, said = part("title"), html.unescape(item)
        name, _, shop = title.rpartition(" by ")
        tiers = []
        for tier in re.split(r"<b>\s*Tier \d+\s*</b>", said)[1:] or [said]:
            price = re.search(r"Price:\s*([^<]+?)\s*<", tier)
            games = [html.unescape(g).strip() for g in re.findall(r'<a href="https://isthereanydeal\.com/game/[^"]*">(.*?)</a>', tier, re.S)]
            if games:
                tiers.append((price[1] if price else "", games))
        there = re.search(r"<a href=\"?(https?://[^\s\">]+)\"?>\s*go to bundle", said)
        ends = re.search(r"expires on ([A-Z][a-z]{2}, \d\d [A-Z][a-z]{2} \d{4} [\d:]+ [+-]\d{4})", said)
        if tiers:
            out.append(Bundle(part("guid"), name or title, shop or "IsThereAnyDeal", there[1] if there else part("link"), _moment(part("pubDate")), _moment(ends[1]) if ends else 0.0, tiers))
    return [b for b in out if not b.over]


def _moment(said: str) -> float:
    try:
        return parsedate_to_datetime(said).timestamp()
    except (TypeError, ValueError):
        return 0.0


__all__ = ["Bundle", "CREDITS", "Deal", "Enough", "Match", "PAUSE", "Prices", "SHOPS", "bundles", "by_app", "cover", "on_steam", "plain", "prices", "search", "steam_wishlist"]
