"""What GOG's shop has, for console mode: its public catalogue."""

from __future__ import annotations

from playrax.api import require, tr
from playrax.api.types import Offer, Shelf

stores = require("storefronts")

CATALOG = "https://catalog.gog.com/v1/catalog"
PRODUCT = "https://api.gog.com/products/{}"
LOCALES = {"en": "en-US", "de": "de-DE", "fr": "fr-FR", "pl": "pl-PL", "ru": "ru-RU", "zh": "zh-Hans"}      # those GOG is in


class GogShop(stores.Catalogue):
    ROWS = (("popular", "shop_popular", {"order": "desc:trending"}), ("sale", "shop_on_sale", {"order": "desc:trending", "discounted": "eq:true"}),
            ("new", "shop_new", {"order": "desc:storeReleaseDate", "releaseStatuses": "in:new-arrival"}),
            ("best", "shop_best_rated", {"order": "desc:reviewsRating"}), ("free", "shop_free_games", {"order": "desc:trending", "price": "between:0,0"}),
            ("soon", "shop_coming", {"order": "desc:trending", "releaseStatuses": "in:upcoming"}))

    @property
    def locale(self) -> str:
        return LOCALES.get(self.store.api.i18n.language, "en-US")

    def look(self, **how) -> list:
        said = self.ask(CATALOG, limit=30, page=1, productType="in:game,pack", countryCode=stores.country(), currencyCode=stores.currency(), locale=self.locale, **how)
        return [self.read(p) for p in said.get("products") or [] if p.get("title") and p.get("id")]

    def shelves(self) -> list:
        out = []
        for key, words, how in self.ROWS:
            try:
                out.append(Shelf(tr(words), self.look(**how), id=key))
            except Exception as exc:                       # noqa: BLE001 – one row of several
                self.store.log.info("the shop's %s: %s", key, exc)
                if key == "popular":
                    raise                                  # nothing came at all
        return out

    def find(self, words: str) -> list:
        return self.look(order="desc:score", query=f"like:{words}")

    @staticmethod
    def read(p: dict) -> Offer:
        price = p.get("price") or {}
        off = int("".join(c for c in str(price.get("discount") or "") if c.isdigit()) or 0)
        soon = p.get("productState") == "coming-soon"
        rating = float(p.get("reviewsRating") or 0) / 10
        systems = [{"windows": "Windows", "linux": "Linux", "osx": "macOS"}.get(s, s) for s in p.get("operatingSystems") or []]
        facts = [(tr("shop_reviews"), f"{rating:.1f} / 5" if rating else ""), (tr("gui_developer"), ", ".join(p.get("developers") or [])),
                 (tr("gui_publisher"), ", ".join(p.get("publishers") or [])), (tr("shop_released"), str(p.get("releaseDate") or "").replace(".", "-")),
                 (tr("gui_genres"), ", ".join(g["name"] for g in p.get("genres") or [])), (tr("shop_plays_on"), ", ".join(systems))]
        amount = (price.get("finalMoney") or {}).get("amount")
        shown = tr("shop_coming") if soon else stores.price_of(str(price.get("final") or ""), float(amount) if amount else None)
        return Offer(key=str(p["id"]), title=p["title"], address=str(p.get("storeLink") or ""), picture=str(p.get("coverHorizontal") or ""), cover=str(p.get("coverVertical") or ""),
                     price=shown, before=str(price.get("base") or "") if off else "", off=off, facts=[f for f in facts if f[1]],
                     shots=[s.replace("{formatter}", "ggvgl_2x") for s in (p.get("screenshots") or [])[:12]],
                     data={"wide": str(p.get("galaxyBackgroundImage") or "")})

    def details(self, offer):
        said = self.ask(PRODUCT.format(offer.key), expand="description", locale=self.locale)
        about = said.get("description") or {}
        offer.about = stores.words_of(about.get("lead") or about.get("full") or "")[:1600]
        return offer
