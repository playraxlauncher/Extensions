"""Games that cost something and are given away at the moment, from whoever gives them.

Epic says it itself, Steam's own search does, and so do itch.io's lists of
what is on sale. GOG and the smaller shops have nothing of the kind, so for
those there is GamerPower, a list kept by people: https://www.gamerpower.com
Nothing about anybody is sent to any of them.
"""

from __future__ import annotations

import html
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import requests

EPIC = "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions?locale=en-US&country=US"
STEAM = "https://store.steampowered.com/search/results/?query&start=0&count=50&maxprice=free&specials=1&infinite=1&cc=us&l=english"
STEAM_ABOUT = "https://store.steampowered.com/api/appdetails?appids={app}&cc=us&filters=basic"
STEAM_ONE = "https://store.steampowered.com/search/results/?count=8&infinite=1&cc=us&l=english&category1=998"
ITCH = ("https://itch.io/games/on-sale.xml", "https://itch.io/games/new-and-popular/on-sale.xml")
OTHERS = "https://www.gamerpower.com/api/giveaways?platform=pc"
CREDIT = "https://www.gamerpower.com"
#: Each shop: what it is called, and its colour.
SHOPS = {"epic": ("Epic Games", "#8a8a94"), "steam": ("Steam", "#4d9fe0"), "gog": ("GOG", "#b06cf0"), "itch": ("itch.io", "#fa5c5c"), "other": ("", "#2ecc8f")}
#: How GamerPower names the shops there is a line of their own for.
_NAMED = tuple((re.compile(rf"\b{words}\b"), key) for words, key in (("epic games", "epic"), ("steam", "steam"), ("gog", "gog"), (r"itch\.?(io)?", "itch")))
_TAIL = re.compile(r"\s*(\([^)]*\))?\s*(\w+\s+)?(key\s+)?giveaway\s*$", re.I)


@dataclass
class Offer:
    shop: str
    title: str
    address: str
    picture: str = ""
    worth: str = ""                                      # as it is written: "$19.99"
    begins: float = 0.0                                  # 0 is now
    ends: float = 0.0                                    # 0 is not known
    extra: bool = False                                  # something for a game, and not a game
    where: str = ""                                      # which shop, where it is one of the others
    about: str = ""
    listed: bool = False                                 # from GamerPower

    @property
    def key(self) -> str:
        """The same one again, whoever says so."""
        return f"{self.shop}:{plain(self.title)}"

    @property
    def later(self) -> bool:
        return self.begins > time.time()

    @property
    def over(self) -> bool:
        return 0 < self.ends < time.time()

    @property
    def price(self) -> float:
        found = re.search(r"\d+(?:\.\d+)?", self.worth.replace(",", ""))
        return float(found[0]) if found else 0.0

    def pack(self) -> dict:
        return asdict(self)

    @classmethod
    def unpack(cls, said: dict) -> Offer | None:
        try:
            return cls(**{k: v for k, v in said.items() if k in cls.__dataclass_fields__})
        except TypeError:
            return None


def plain(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", title.lower()) or title.strip().lower()


def moment(said: str) -> float:
    try:
        found = datetime.fromisoformat(str(said).replace("Z", "+00:00"))
        return (found if found.tzinfo else found.replace(tzinfo=UTC)).timestamp()
    except ValueError:
        return 0.0


def _get(address: str) -> requests.Response:
    answer = requests.get(address, headers={"User-Agent": "Playrax"}, timeout=20)
    answer.raise_for_status()
    return answer


# ── each of them ─────────────────────────────────────────────────────────────
def epic(said: dict | None = None) -> list[Offer]:
    said = _get(EPIC).json() if said is None else said
    out = []
    for one in said["data"]["Catalog"]["searchStore"]["elements"]:
        promotions = one.get("promotions") or {}
        price = ((one.get("price") or {}).get("totalPrice") or {})
        for when in ("promotionalOffers", "upcomingPromotionalOffers"):
            for part in promotions.get(when) or []:
                for offer in part.get("promotionalOffers") or []:
                    if (offer.get("discountSetting") or {}).get("discountPercentage") != 0:
                        continue                         # only cheaper, and not free
                    pages = [m.get("pageSlug") for m in ((one.get("catalogNs") or {}).get("mappings") or []) + (one.get("offerMappings") or []) if m.get("pageSlug")]
                    slug = next(iter(pages), "") or str(one.get("productSlug") or one.get("urlSlug") or "").removesuffix("/home")
                    pictures = {p.get("type"): p.get("url") for p in one.get("keyImages") or []}
                    known = re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug) is not None and re.fullmatch(r"[0-9a-f]{32}", slug) is None
                    out.append(Offer("epic", str(one.get("title") or "?"), f"https://store.epicgames.com/en-US/{'bundles' if one.get('offerType') == 'BUNDLE' else 'p'}/{slug}" if slug and known else "https://store.epicgames.com/en-US/free-games",
                                     next((pictures[k] for k in ("OfferImageWide", "DieselStoreFrontWide", "Thumbnail", "OfferImageTall") if pictures.get(k)), ""), str((price.get("fmtPrice") or {}).get("originalPrice") or "") if price.get("originalPrice") else "",
                                     moment(offer.get("startDate")), moment(offer.get("endDate")), one.get("offerType") in ("ADD_ON", "DLC"), about=str(one.get("description") or "")))
    return out


def steam(said: dict | None = None, about: Callable[[str], dict] | None = None) -> list[Offer]:
    said = _get(STEAM).json() if said is None else said
    out = []
    for row in str(said.get("results_html") or "").split("<a href=")[1:]:
        app, title = re.search(r'data-ds-appid="(\d+)"', row), re.search(r'<span class="title">(.*?)</span>', row, re.S)
        if app is None or title is None or 'data-price-final="0"' not in row or 'data-discount="100"' not in row:
            continue
        picture, worth = re.search(r'<img src="([^"]+)"', row), re.search(r'discount_original_price">([^<]+)<', row)
        what = (about or _steam_about)(app[1])
        out.append(Offer("steam", html.unescape(title[1]).strip(), f"https://store.steampowered.com/app/{app[1]}/", str(what.get("header_image") or (picture[1] if picture else "")), html.unescape(worth[1]) if worth else "",
                         extra=what.get("type", "game") != "game", about=html.unescape(str(what.get("short_description") or ""))))
    return out


def _steam_about(app: str) -> dict:
    try:
        return (_get(STEAM_ABOUT.format(app=app)).json().get(app) or {}).get("data") or {}
    except (requests.RequestException, ValueError, AttributeError):
        return {}


def itch(pages: list[str] | None = None) -> list[Offer]:
    out: dict[str, Offer] = {}
    for page in [_get(address).text for address in ITCH] if pages is None else pages:
        for item in re.findall(r"<item>(.*?)</item>", page, re.S):
            part = lambda name, item=item: html.unescape((re.search(rf"<{name}>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</{name}>", item, re.S) or ["", ""])[1]).strip()        # noqa: E731
            if part("discountpercent") != "100" or not part("link").startswith("https://"):
                continue
            try:
                ends = parsedate_to_datetime(part("saleends")).timestamp()
            except (TypeError, ValueError):
                ends = 0.0
            one = Offer("itch", part("plainTitle") or part("title"), part("link"), part("imageurl"), part("fullPrice"), ends=ends, about=" ".join(re.sub(r"<[^>]+>", " ", part("description")).split())[:300])
            out.setdefault(one.key, one)
    return list(out.values())


def others(said: list | None = None) -> list[Offer]:
    said = _get(OTHERS).json() if said is None else said
    out = []
    for one in said if isinstance(said, list) else []:
        if one.get("status") != "Active" or one.get("type") not in ("Game", "DLC", "Loot") or not str(one.get("open_giveaway_url") or "").startswith("https://"):
            continue
        name = html.unescape(str(one.get("title") or ""))
        said = " ".join(re.findall(r"\(([^)]*)\)", name))
        there = f"{one.get('platforms') or ''} {said}".lower()          # not in what the game is called
        shop = next((key for named_, key in _NAMED if named_.search(there)), "other")
        named = re.search(r"\(([^)]+)\)[^()]*$", name)
        worth = str(one.get("worth") or "")
        out.append(Offer(shop, _TAIL.sub("", name).strip() or name, str(one["open_giveaway_url"]), str(one.get("image") or one.get("thumbnail") or ""), "" if worth == "N/A" else worth, ends=moment(str(one.get("end_date")).replace(" ", "T")) if one.get("end_date") != "N/A" else 0.0,
                         extra=one.get("type") != "Game", where=named[1] if shop == "other" and named else "", about=html.unescape(str(one.get("description") or ""))[:300], listed=True))
    return out


def where_to(address: str) -> str:
    """Where an address that only sends on leads. On a worker."""
    answer = requests.head(address, headers={"User-Agent": "Playrax"}, timeout=15, allow_redirects=False)
    there = str(answer.headers.get("Location") or "")
    return there if there.startswith("https://") else address


class Enough(Exception):
    """Steam has been asked too often, and wants to be left alone for a while."""


def reviews(title: str, said: dict | None = None) -> tuple[int, int] | None:
    """How many of a hundred like it on Steam, and how many have said so: from its own search, which has both in one
    answer. ``None`` where there is no game that is called that, or nobody has written about it."""
    if said is None:
        answer = requests.get(STEAM_ONE, params={"term": title}, headers={"User-Agent": "Playrax"}, timeout=20)
        if answer.status_code in (403, 429):
            raise Enough(answer.status_code)
        answer.raise_for_status()
        said = answer.json()
    for row in str(said.get("results_html") or "").split("<a href=")[1:]:
        name, found = re.search(r'<span class="title">(.*?)</span>', row, re.S), re.search(r"(\d+)% of the ([\d,.]+) user reviews", row)
        if name is not None and plain(html.unescape(name[1])) == plain(title):
            return (int(found[1]), int(re.sub(r"\D", "", found[2]))) if found else None
    return None


SOURCES: dict[str, Callable[[], list[Offer]]] = {"epic": epic, "steam": steam, "itch": itch, "others": others}


def everything() -> tuple[list[Offer], list[str]]:
    """All there is at the moment, and which of them did not answer. On a worker. What a shop says itself counts for more than what somebody says about it."""
    found: dict[str, Offer] = {}
    silent = []
    for name, ask in SOURCES.items():
        try:
            some = ask()
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as exc:
            silent.append(f"{name}: {type(exc).__name__}")
            continue
        for one in some:
            before = found.get(one.key)
            if before is None:
                found[one.key] = one
            else:                                        # Steam does not say until when, and Epic not always what it costs
                before.ends, before.worth = before.ends or one.ends, before.worth or one.worth
    return [one for one in found.values() if not one.over], silent


__all__ = ["CREDIT", "SHOPS", "SOURCES", "Offer", "epic", "everything", "itch", "moment", "others", "plain", "steam", "where_to"]
