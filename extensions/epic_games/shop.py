"""What Epic gives away, for console mode. The rest of its shop is only told to a browser, and is shown in one."""

from __future__ import annotations

from datetime import datetime, timezone

from playrax.api import require, tr
from playrax.api.types import Offer, Shelf

stores = require("storefronts")

FREE = "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions"


def moment(text: str) -> float:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


class EpicShop(stores.Catalogue):
    def shelves(self) -> list:
        said = self.ask(FREE, locale="es-ES" if self.store.api.i18n.language == "es" else "en-US", country=stores.country(), allowCountries=stores.country())
        now, later = self.read(((said.get("data") or {}).get("Catalog") or {}).get("searchStore", {}).get("elements") or [])
        return [Shelf(tr("shop_free_now"), now, id="now"), Shelf(tr("shop_free_soon"), later, id="soon")]

    @staticmethod
    def read(elements: list, at: float | None = None) -> tuple[list, list]:
        """``(free now, free soon)``."""
        at = datetime.now(timezone.utc).timestamp() if at is None else at
        now, later = [], []
        for e in elements:
            said = e.get("promotions") or {}
            times = [o for part in ("promotionalOffers", "upcomingPromotionalOffers") for some in said.get(part) or [] for o in some.get("promotionalOffers") or []
                     if (o.get("discountSetting") or {}).get("discountPercentage") == 0 and o.get("startDate") and o.get("endDate")]
            times = sorted((moment(o["startDate"]), moment(o["endDate"])) for o in times)
            time_ = next((t for t in times if t[1] > at), None)
            if time_ is None or not e.get("title"):
                continue
            pages = [m.get("pageSlug") for m in [*(e.get("offerMappings") or []), *((e.get("catalogNs") or {}).get("mappings") or [])] if m.get("pageSlug")]
            page = next(iter(pages), None) or str(e.get("productSlug") or "").removesuffix("/home") or ""
            art = {i.get("type"): i.get("url") for i in e.get("keyImages") or []}
            price = ((e.get("price") or {}).get("totalPrice") or {})
            was = (price.get("fmtPrice") or {}).get("originalPrice") or ""
            here = time_[0] <= at
            offer = Offer(key=str(e.get("id") or e["title"]), title=e["title"], address=f"https://store.epicgames.com/p/{page}" if page else "https://store.epicgames.com/free-games",
                          picture=art.get("OfferImageWide") or art.get("DieselStoreFrontWide") or art.get("featuredMedia") or "",
                          cover=art.get("OfferImageTall") or art.get("DieselStoreFrontTall") or art.get("Thumbnail") or "",
                          price=tr("shop_free") if here else "", before=was if price.get("originalPrice") else "", off=100 if here and price.get("originalPrice") else 0,
                          about="" if e.get("description") == e["title"] else str(e.get("description") or ""),
                          note=tr("shop_until" if here else "shop_from", day=stores.day(time_[1] if here else time_[0])),
                          facts=[(tr("shop_made_by"), s) for s in [(e.get("seller") or {}).get("name")] if s and "Dev Test" not in s])
            (now if here else later).append(offer)
        return now, later
