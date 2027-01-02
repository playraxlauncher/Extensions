"""What games cost: from CheapShark in a dozen shops, and from Steam in the money of whoever asks. And the bundles there are, from IsThereAnyDeal.

None of them wants an account, and none learns more than which games were
asked about. https://apidocs.cheapshark.com, https://isthereanydeal.com

Most of the shops sell keys, and a key is for one place: nearly always Steam.
Which it is comes with every price here. What the grey market asks is only
looked up for somebody who has switched that on, at https://gg.deals, with a
key of their own.
"""

from __future__ import annotations

import html
import json
import re
import time
from functools import lru_cache
from dataclasses import asdict, dataclass, field
from urllib.parse import quote
from email.utils import parsedate_to_datetime

import requests

SHARK = "https://www.cheapshark.com/api/1.0"
DEAL = "https://www.cheapshark.com/redirect?dealID="
STEAM = "https://api.steampowered.com"
GREY = "https://api.gg.deals/v1/prices/by-steam-app-id/"
GREY_KEY, GREY_PAGE = "https://gg.deals/settings/", "https://gg.deals/steam/app/{app}/"
BUNDLES = "https://isthereanydeal.com/feeds/US/USD/bundles.rss"
CREDITS = (("CheapShark", "https://www.cheapshark.com"), ("IsThereAnyDeal", "https://isthereanydeal.com"))
#: Between two questions, in seconds. They are free, and to stay so.
PAUSE = 0.8
#: As many games are asked about at once.
AT_ONCE = 25
#: The shops by CheapShark's numbers. What is not in here is not asked about any more.
SHOPS = {"1": "Steam", "25": "Epic Games", "7": "GOG", "2": "GamersGate", "3": "Green Man Gaming", "15": "Fanatical", "13": "Ubisoft", "21": "WinGameStore", "23": "GameBillet", "27": "Gamesplanet", "30": "IndieGala", "32": "AllYouPlay", "35": "DreamGame"}
#: The shops whose games stay in a library of their own. All the others sell keys.
OWN = {"1": "steam", "7": "gog", "25": "epic", "13": "ubisoft"}
#: The same shops without the way through CheapShark, which lets in only the big browsers and not the one of console mode: their search.
STRAIGHT = {"25": "https://store.epicgames.com/browse?q={}", "7": "https://www.gog.com/en/games?query={}", "2": "https://www.gamersgate.com/games/?query={}",
            "3": "https://www.greenmangaming.com/search?query={}", "15": "https://www.fanatical.com/en/search?search={}", "13": "https://store.ubisoft.com/us/search?q={}",
            "21": "https://www.wingamestore.com/", "23": "https://www.gamebillet.com/search?q={}", "27": "https://us.gamesplanet.com/search?query={}",
            "30": "https://www.indiegala.com/search/{}", "32": "https://www.allyouplay.com/", "35": "https://www.dreamgame.com/en/search?q={}"}
#: Where a game can end up.
PLACES = {"steam": "Steam", "gog": "GOG", "epic": "Epic Games", "ubisoft": "Ubisoft Connect", "other": ""}


class WrongKey(Exception):
    """gg.deals does not know the key somebody has entered."""


class Enough(Exception):
    """They have been asked too often, and want to be left alone for a while: ``wait`` seconds, where they have said."""

    def __init__(self, who: str, wait: float = 0.0):
        super().__init__(who)
        self.wait = wait


@dataclass
class Deal:
    shop: str                                            # by its number
    price: float
    usual: float
    id: str = ""
    to: str = ""                                         # where it ends up: one of ``PLACES``, or nothing while that is not known

    @property
    def key(self) -> bool:
        """Whether it is a key that has to be entered somewhere, and not a game in the shop's own library."""
        return self.shop not in OWN

    @property
    def off(self) -> int:
        return round(100 * (1 - self.price / self.usual)) if self.usual > 0 and self.price < self.usual else 0

    @property
    def address(self) -> str:
        return DEAL + self.id if self.id else ""

    def straight(self, title: str, app: str = "") -> str:
        """The shop itself, without CheapShark in between."""
        if self.shop == "1" and app:
            return f"https://store.steampowered.com/app/{app}/"
        return STRAIGHT.get(self.shop, "").format(quote(title))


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
    grey: float = 0.0                                    # the lowest on the grey market, in ``grey_money``
    grey_money: str = ""
    grey_page: str = ""

    def best(self, shops: set[str] | None = None, places: set[str] | None = None) -> Deal | None:
        some = [d for d in self.deals if (shops is None or d.shop in shops) and (places is None or (d.to or OWN.get(d.shop, "other")) in places)]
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
    def costs(self) -> tuple[str, str]:
        """What the smallest part of it costs, and all of it. The same where there is only one part, and nothing for one that everybody puts together themself."""
        some = [p for p, _games in self.tiers if p]
        return (some[0], some[-1]) if some else ("", "")

    @property
    def own_choice(self) -> bool:
        return not any(p for p, _games in self.tiers)

    @property
    def over(self) -> bool:
        return 0 < self.ends < time.time()


@lru_cache(20_000)
def plain(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", re.sub(r"[™®©]", "", title).casefold()) or title.strip().casefold()


def _get(address: str, **wanted) -> requests.Response:
    answer = requests.get(address, params=wanted, headers={"User-Agent": "Playrax"}, timeout=20)
    if answer.status_code == 429:
        said = answer.headers.get("Retry-After", "")
        raise Enough(address.split("/")[2], float(said) if said.isdigit() else 0.0)
    answer.raise_for_status()
    return answer


# ── finding a game ───────────────────────────────────────────────────────────
def search(words: str) -> list[Match]:
    out = []
    for one in _get(f"{SHARK}/games", title=words, limit=30).json():
        app = str(one.get("steamAppID") or "")
        out.append(Match(str(one.get("external") or ""), str(one["gameID"]), app, cover(app) or str(one.get("thumb") or ""), float(one.get("cheapest") or 0)))
    return sorted(out, key=lambda m: (plain(m.title) != plain(words), not m.app))


def cover(app: str) -> str:
    return f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app}/header.jpg" if app else ""


# ── prices ───────────────────────────────────────────────────────────────────
def numbers(apps: list[str], known: dict[str, str], *, steam_keys: dict[str, bool] | None = None, pause: float = PAUSE, heard=None) -> None:
    """CheapShark's numbers of games by those on Steam, put into ``known`` as they come: whoever is told to stop asking keeps what there is.

    With ``steam_keys`` it is asked the other way: which shops' keys for these games are for Steam. ``{"number:shop": whether}``.
    """
    flag = {} if steam_keys is None else {"steamworks": 1}
    for i in range(0, len(apps), 12):
        if i:
            time.sleep(pause)
        some = apps[i:i + 12]
        for one in _get(f"{SHARK}/deals", steamAppID=",".join(some), pageSize=60, **flag).json():
            shark, app = str(one.get("gameID") or ""), str(one.get("steamAppID") or "")
            if shark and app:
                known.setdefault(app, shark)
                if steam_keys is not None:
                    steam_keys[f"{shark}:{one.get('storeID')}"] = True
        for app in some:
            known.setdefault(app, "")                    # asked for, and sold nowhere
        if heard is not None:
            heard(min(len(apps), i + 12), len(apps))


def prices(sharks: list[str], into: dict[str, Prices], *, pause: float = PAUSE, heard=None) -> None:
    """By CheapShark's numbers, a few at once, put into ``into`` as they come. ``heard(how many, of how many)`` after each."""
    for i in range(0, len(sharks), AT_ONCE):
        if i:
            time.sleep(pause)
        said = _get(f"{SHARK}/games", ids=",".join(sharks[i:i + AT_ONCE])).json()
        for key, one in (said.items() if isinstance(said, dict) else ()):
            ever = one.get("cheapestPriceEver") or {}
            into[str(key)] = Prices([Deal(shop, float(d["price"]), float(d["retailPrice"]), str(d.get("dealID") or ""), OWN.get(shop, "")) for d in one.get("deals") or [] if (shop := str(d.get("storeID"))) in SHOPS],
                                    float(ever.get("price") or 0), float(ever.get("date") or 0), when=time.time())
        if heard is not None:
            heard(min(len(sharks), i + AT_ONCE), len(sharks))


#: The key shops somebody can choose to look in: ``(id, name, own_stock, where their search is)``. ``own_stock``: the shop
#: itself is the seller. The rest are marketplaces, where anybody can put keys up.
KEY_SHOPS = (("loaded", "Loaded (CDKeys)", True, "https://www.loaded.com/catalogsearch/result/?q={}"),
             ("instant", "Instant Gaming", True, "https://www.instant-gaming.com/en/search/?q={}"),
             ("eneba", "Eneba", False, "https://www.eneba.com/store/all?text={}"),
             ("kinguin", "Kinguin", False, "https://www.kinguin.net/listing?phrase={}"),
             ("gamivo", "GAMIVO", False, "https://www.gamivo.com/search/{}"),
             ("k4g", "K4G", False, "https://k4g.com/store?q={}"),
             ("driffle", "Driffle", False, "https://driffle.com/store?q={}"),
             ("g2a", "G2A", False, "https://www.g2a.com/search?query={}"))
#: Where what is said about key shops comes from: ``(wording, address)``.
KEY_SOURCES = (("wish_src_factorio", "https://www.gamingonlinux.com/2020/05/g2a-has-paid-wube-software-over-illegitimate-factorio-keys/"),
               ("wish_src_pirate", "https://www.pcgamer.com/developers-tell-people-to-pirate-their-games-instead-of-using-g2a/"),
               ("wish_src_revoked", "https://www.gamesradar.com/games/simulation/just-buy-the-game-on-steam-indie-publisher-behind-a-recent-banger-that-sold-300k-copies-in-its-first-week-warns-against-key-resellers-after-canceling-hundreds-of-scalped-keys/"),
               ("wish_src_stolen", "https://www.pcgamer.com/uk/ubisoft-says-canceled-uplay-game-keys-were-fraudulent"),
               ("wish_src_loaded", "https://lootverdict.com/is-loaded-legit"),
               ("wish_src_risks", "https://gg.deals/page/keyshop-risks/"))


def key_search(shop: str, title: str) -> str:
    """The address of ``shop``'s own search for ``title``."""
    return next(where.format(quote(title, safe="")) for key, _name, _own, where in KEY_SHOPS if key == shop)


def grey(apps: list[str], key: str, country: str) -> dict[str, tuple[float, str, str]]:
    """``{number: (price, money, page)}``: the lowest that anybody asks for a key on the grey market."""
    out = {}
    for i in range(0, len(apps), 100):
        if i:
            time.sleep(PAUSE)
        answer = requests.get(GREY, params={"ids": ",".join(apps[i:i + 100]), "key": key, "region": country.lower()}, headers={"User-Agent": "Playrax"}, timeout=20)
        if answer.status_code == 429:
            raise Enough("gg.deals")
        try:
            said = answer.json()
        except ValueError:
            answer.raise_for_status()
            raise
        if not said.get("success"):
            words = str((said.get("data") or {}).get("message") or "")
            raise WrongKey(words) if "key" in words.casefold() else ValueError(words)
        for app, one in (said.get("data") or {}).items():
            asked = (one or {}).get("prices") or {}
            try:
                price = float(asked.get("currentKeyshops") or 0)
            except (TypeError, ValueError):
                continue
            if price > 0:
                out[str(app)] = (price, str(asked.get("currency") or ""), str(one.get("url") or GREY_PAGE.format(app=app)))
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


def on_steam_by_name(name: str, country: str = "US") -> dict:
    """The number and the picture of a game in a bundle, which only has a name there. Nothing where Steam has none that is called like it."""
    for words in dict.fromkeys((name, re.split(r"\s+[-–:]\s+|:\s+", name)[0])):
        asked = {"query_name": "SearchSuggestions", "context": {"language": "english", "country_code": country}, "search_term": words, "max_results": 5, "data_request": {"include_assets": True},
                 "filters": {"type_filters": {"include_games": True, "include_dlc": True, "include_software": True}}}
        for one in _get(f"{STEAM}/IStoreQueryService/SearchSuggestions/v1/", input_json=json.dumps(asked)).json().get("response", {}).get("store_items") or []:
            if plain(str(one.get("name") or "")) == plain(words):
                shape, header = str((one.get("assets") or {}).get("asset_url_format") or ""), str((one.get("assets") or {}).get("header") or "")
                return {"app": str(one["appid"]), "picture": f"https://shared.fastly.steamstatic.com/store_item_assets/{shape.replace('${FILENAME}', header)}" if shape and header else cover(str(one["appid"]))}
    return {}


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


__all__ = ["Bundle", "CREDITS", "Deal", "Enough", "GREY_KEY", "GREY_PAGE", "KEY_SHOPS", "KEY_SOURCES", "Match", "OWN", "PAUSE", "PLACES", "Prices", "SHOPS", "WrongKey", "bundles", "cover", "grey", "key_search", "numbers", "on_steam", "on_steam_by_name", "plain", "prices", "search"]
