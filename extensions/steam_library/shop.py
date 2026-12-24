"""What Steam's shop has, for console mode. Steam says all of it to anybody who asks."""

from __future__ import annotations

import json

from playrax.api import require, tr
from playrax.api.types import Offer, Shelf

stores = require("storefronts")

FRONT = "https://store.steampowered.com/api/featuredcategories"
SEARCH = "https://store.steampowered.com/api/storesearch/"
ITEMS = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/"
PICTURES = "https://shared.akamai.steamstatic.com/store_item_assets/"
#: What Steam calls the languages Playrax is in.
LANGUAGES = {"en": "english", "es": "spanish", "de": "german", "fr": "french", "it": "italian", "pt": "brazilian", "pl": "polish", "ru": "russian",
             "ja": "japanese", "zh": "schinese", "ko": "koreana", "tr": "turkish", "nl": "dutch", "uk": "ukrainian", "cs": "czech"}


class SteamShop(stores.Catalogue):
    ROWS = (("specials", "shop_on_sale"), ("top_sellers", "shop_best_selling"), ("new_releases", "shop_new"), ("coming_soon", "shop_coming"))

    @property
    def language(self) -> str:
        return LANGUAGES.get(self.store.api.i18n.language, "english")

    def shelves(self) -> list:
        said = self.ask(FRONT, l=self.language, cc=stores.country())
        rows = {key: list(dict.fromkeys(int(i["id"]) for i in (said.get(key) or {}).get("items") or [] if i.get("id") and i.get("type", 0) == 0))
                for key, _words in self.ROWS}
        offers = self.offers([i for row in rows.values() for i in row])
        return [Shelf(tr(words), [offers[i] for i in rows[key] if i in offers], id=key) for key, words in self.ROWS]

    def find(self, words: str) -> list:
        said = self.ask(SEARCH, term=words, l=self.language, cc=stores.country())
        numbers = [int(i["id"]) for i in said.get("items") or [] if i.get("type") == "app"]
        offers = self.offers(numbers)
        return [offers[i] for i in numbers if i in offers]

    def details(self, offer):
        found = self.offers([int(offer.key)], whole=True)
        return found.get(int(offer.key), offer)

    def offers(self, numbers: list[int], *, whole: bool = False) -> dict[int, Offer]:
        """Everything about some games, fifty at a time, by their number."""
        out: dict[int, Offer] = {}
        numbers = list(dict.fromkeys(numbers))
        for at in range(0, len(numbers), 50):
            wanted = {"ids": [{"appid": n} for n in numbers[at:at + 50]], "context": {"language": self.language, "country_code": stores.country()},
                      "data_request": {"include_assets": True, "include_basic_info": True, "include_release": True, "include_reviews": True,
                                       "include_screenshots": whole, "include_platforms": True}}
            said = self.ask(ITEMS, input_json=json.dumps(wanted, separators=(",", ":")))
            for item in (said.get("response") or {}).get("store_items") or []:
                if item.get("success") == 1 and item.get("visible") and item.get("name"):
                    out[int(item["appid"])] = self.read(item)
        return out

    @staticmethod
    def read(item: dict) -> Offer:
        art, about, buy = item.get("assets") or {}, item.get("basic_info") or {}, item.get("best_purchase_option") or {}

        def picture(*names: str) -> str:
            name = next((art[n] for n in names if art.get(n)), "")
            return PICTURES + art["asset_url_format"].replace("${FILENAME}", name) if name and art.get("asset_url_format") else ""
        release, reviews = item.get("release") or {}, (item.get("reviews") or {}).get("summary_filtered") or {}
        soon = bool(release.get("is_coming_soon"))
        facts = [(tr("shop_reviews"), f"{reviews['review_score_label']}  ({reviews.get('percent_positive', 0)} %)") if reviews.get("review_score_label") else None,
                 (tr("gui_developer"), ", ".join(d["name"] for d in about.get("developers") or [])),
                 (tr("gui_publisher"), ", ".join(d["name"] for d in about.get("publishers") or [])),
                 (tr("shop_released"), str(release.get("custom_release_date_message") or "") if soon and not release.get("steam_release_date")
                  else stores.day(release["steam_release_date"]) if release.get("steam_release_date") else ""),
                 (tr("shop_plays_on"), "Linux" if (item.get("platforms") or {}).get("steamos_linux") else "Windows, Proton")]
        off = int(buy.get("discount_pct") or 0)
        shots = [PICTURES + s["filename"] for s in (item.get("screenshots") or {}).get("all_ages_screenshots") or [] if s.get("filename")]
        price = tr("shop_free") if item.get("is_free") else str(buy.get("formatted_final_price") or "")
        return Offer(key=str(item["appid"]), title=item["name"], address=f"https://store.steampowered.com/{item.get('store_url_path') or 'app/' + str(item['appid'])}",
                     picture=picture("main_capsule", "header"), cover=picture("library_capsule_2x", "library_capsule", "hero_capsule"),
                     price=price or (tr("shop_coming") if soon else ""), before=str(buy.get("formatted_original_price") or "") if off else "", off=off,
                     about=str(about.get("short_description") or ""), facts=[f for f in facts if f and f[1]], shots=shots[:12],
                     data={"wide": picture("library_hero_2x", "library_hero", "main_capsule_2x")})
