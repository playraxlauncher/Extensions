"""Wishlist: games somebody wants, what they cost in a dozen shops, and a word when one of them is cheap enough, given away or in a bundle."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass

from PySide6.QtCore import QLocale, QObject, QTimer, Signal

from playrax.api import Extension, tr
from playrax.api.types import ConsolePage, ConsoleRow

from . import deals
from .deals import SHOPS, Bundle, Enough, Match, Prices, plain

KEPT = "wishlist.json"
HOURS = (2, 6, 12, 24)
#: After Playrax has started, and after somebody did not answer, in seconds.
SOON, AGAIN = 40, 1800
#: What was said once is said again when it is cheaper still, or after this many days.
QUIET = 14
#: Prices kept of each game, for its line.
POINTS = 60
SETTINGS = [{"key": "tell", "type": "bool", "default": True}, {"key": "off", "type": "int", "default": 50}, {"key": "lowest", "type": "bool", "default": True}, {"key": "bundles", "type": "bool", "default": True}, {"key": "free", "type": "bool", "default": True},
            {"key": "released", "type": "bool", "default": True}, {"key": "new_bundles", "type": "bool", "default": False}, {"key": "owned", "type": "bool", "default": True}, {"key": "hours", "type": "int", "default": 6}, {"key": "country", "type": "str", "default": ""},
            {"key": "shops_out", "type": "list", "default": []}, {"key": "bundle_shops_out", "type": "list", "default": []}, {"key": "order", "type": "str", "default": "off"}, {"key": "steam_who", "type": "str", "default": ""}]


@dataclass
class Wish:
    title: str
    app: str = ""                                        # its number on Steam
    shark: str = ""                                      # and at CheapShark
    picture: str = ""
    added: float = 0.0
    target: float = 0.0                                  # what somebody would pay, in dollars. 0 is that they have not said
    out: float = 1.0                                     # when it came out, 0 while it has not
    note: str = ""
    quiet: bool = False                                  # nothing is said about this one

    @property
    def key(self) -> str:
        return f"app:{self.app}" if self.app else f"shark:{self.shark}" if self.shark else plain(self.title)


class _News(QObject):
    changed = Signal()


class Wishlist(Extension):
    def activate(self) -> None:
        self.config.declare(SETTINGS)
        kept = self.api.storage.load(KEPT, {})
        kept = kept if isinstance(kept, dict) else {}
        self.wishes: dict[str, Wish] = {}
        for said in kept.get("wishes") or []:
            if isinstance(said, dict) and said.get("title"):
                one = Wish(**{k: v for k, v in said.items() if k in Wish.__dataclass_fields__})
                self.wishes[one.key] = one
        self.prices = {str(k): Prices.unpack(v) for k, v in (kept.get("prices") or {}).items() if isinstance(v, dict)}
        #: ``{wish: [[when, price], …]}``: what the best price was each time it was another one.
        self.lines: dict[str, list] = {str(k): list(v) for k, v in (kept.get("lines") or {}).items()}
        #: What somebody was told: ``{"what:wish": [price, when]}``.
        self.told: dict[str, list] = dict(kept.get("told") or {})
        self.bundles = [Bundle(**{**b, "tiers": [tuple(t) for t in b.get("tiers") or []]}) for b in kept.get("bundles") or [] if isinstance(b, dict) and b.get("id")]
        self.when = float(kept.get("when") or 0)
        self.busy, self.trouble = False, ""
        self.news = _News()
        self._timer = QTimer(self.news)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.look)
        self.api.ui.sidebar_item(tr("wish_title"), self._page, icon="heart", id="wishlist", order=21, badge=lambda: str(len(self.good()) or ""))
        self.api.ui.console_page(tr("wish_title"), self._console, icon="heart", id="wishlist", order=21)
        self.api.ui.settings_page(tr("wish_title"), self._settings, icon="heart", id="wishlist")
        self.api.commands.add("look", tr("wish_look"), self.look)
        self.config.on_change(lambda _v, changed: (self._plan(), self._changed()) if changed else None)
        self._plan()

    def deactivate(self) -> None:
        self._timer.stop()

    # ── what is on it ──
    def add(self, title: str, *, app: str = "", shark: str = "", picture: str = "", target: float = 0.0) -> Wish | None:
        """Put a game on the list. Other extensions may do so as well, because somebody has pressed a button of theirs for it."""
        one = Wish(title.strip(), str(app or ""), str(shark or ""), picture or deals.cover(str(app or "")), time.time(), target)
        if not one.title or self.find(title, app) is not None:
            return None
        self.wishes[one.key] = one
        self._save()
        self._changed()
        self._soon()
        return one

    def find(self, title: str, app: str = "") -> Wish | None:
        return next((w for w in self.wishes.values() if app and w.app == str(app) or plain(w.title) == plain(title)), None)

    def drop(self, key: str) -> None:
        self.wishes.pop(key, None)
        self.lines.pop(key, None)
        for what in ("sale", "bundle", "free", "out"):
            self.told.pop(f"{what}:{key}", None)
            self.api.ui.withdraw(f"{what}.{key}")
        self._save()
        self._changed()

    def change(self, key: str, **values) -> None:
        for name, value in values.items():
            setattr(self.wishes[key], name, value)
        self._save()
        self._changed()

    def _soon(self) -> None:
        """What was only just added has its price in a moment, and not in six hours."""
        if not self.busy:
            self._timer.start(1500)

    # ── looking ──
    def _plan(self, after: float | None = None) -> None:
        wait = self.when + max(1, int(self.config.get("hours") or 6)) * 3600 - time.time() if after is None else after
        self._timer.start(round(max(SOON, min(wait, 24 * 3600)) * 1000))

    @property
    def country(self) -> str:
        """Two letters, for Steam's prices."""
        chosen = str(self.config.get("country") or "").strip().upper()
        if len(chosen) == 2:
            return chosen
        name = QLocale.system().name().partition("_")[2]
        return name if len(name) == 2 else "US"

    def look(self) -> None:
        if self.busy:
            return
        self.busy = True
        self.news.changed.emit()
        wishes, country = [Wish(**asdict(w)) for w in self.wishes.values()], self.country
        self.run_async(self._ask, wishes, country, on_done=self._found, on_error=self._nothing)

    def _ask(self, wishes: list[Wish], country: str) -> dict:
        """On a worker. Whoever does not answer is left out, and what the others say counts all the same."""
        out: dict = {"wishes": wishes, "prices": {}, "steam": {}, "bundles": None, "silent": []}

        def ask(name: str, run) -> None:
            try:
                run()
            except Enough as exc:
                out["silent"].append(f"{name}: asked too often ({exc})")
            except Exception as exc:                     # noqa: BLE001 – a page that is another one today
                out["silent"].append(f"{name}: {type(exc).__name__}")

        def steam() -> None:
            out["steam"] = deals.on_steam([w.app for w in wishes if w.app], country)

        def shark() -> None:
            for w in wishes:
                if w.shark:
                    continue
                found = deals.by_app(w.app) if w.app else next((m for m in deals.search(w.title) if plain(m.title) == plain(w.title)), None)
                if found is not None:
                    w.shark, w.app = found.shark, w.app or found.app
                time.sleep(deals.PAUSE)
            out["prices"] = deals.prices([w.shark for w in wishes if w.shark])

        def bundles() -> None:
            out["bundles"] = deals.bundles()
        if any(w.app for w in wishes):
            ask("Steam", steam)
        if wishes:
            ask("CheapShark", shark)
        ask("IsThereAnyDeal", bundles)
        return out

    def _nothing(self, exc: Exception) -> None:
        self.busy, self.trouble = False, type(exc).__name__
        self._plan(AGAIN)
        self.news.changed.emit()

    def _found(self, said: dict) -> None:
        self.busy, self.trouble = False, ", ".join(said["silent"])
        if self.trouble:
            self.log.info("prices: %s", self.trouble)
        came_out = []
        for asked in said["wishes"]:
            key, one = asked.key, self.wishes.get(asked.key) or next((w for w in self.wishes.values() if plain(w.title) == plain(asked.title)), None)
            if one is None:
                continue                                 # it was taken off the list in the meantime
            old = one.key
            one.shark, one.app = asked.shark or one.shark, asked.app or one.app
            if one.key != old:                           # it is known by its number now
                self.wishes = {(w.key): w for w in self.wishes.values()}
                for kept in (self.prices, self.lines):
                    if old in kept:
                        kept[one.key] = kept.pop(old)
            key = one.key
            now, on_steam = said["prices"].get(one.shark), said["steam"].get(one.app)
            if now is None and on_steam is None:
                continue
            before = self.prices.get(key) or Prices()
            fresh = now or Prices(before.deals, before.lowest, before.lowest_when, when=time.time())
            fresh.steam, fresh.steam_usual, fresh.steam_off = before.steam, before.steam_usual, before.steam_off
            if on_steam is not None:
                fresh.steam, fresh.steam_usual, fresh.steam_off = on_steam["price"], on_steam["usual"], on_steam["off"]
                one.picture = on_steam["picture"] or one.picture
                if one.title.startswith("#"):            # from somebody's wishlist on Steam, where it is only a number
                    one.title = on_steam["name"]
                if not one.out and on_steam["out"]:
                    came_out.append(one)
                one.out = float(on_steam["out"])
            self.prices[key] = fresh
            best = fresh.best()
            line = self.lines.setdefault(key, [])
            if best is not None and (not line or line[-1][1] != best.price):
                line.append([round(time.time()), best.price])
                del line[:-POINTS]
        if said["bundles"] is not None:
            known, self.bundles = {b.id for b in self.bundles}, said["bundles"]
            self._say_bundles(known)
        for one in came_out:
            if self.config.get("released") and not one.quiet:
                self._say("out", one, 0.0, tr("wish_out", game=one.title), self._price_words(one))
        self._say_prices()
        if not said["silent"]:
            self.when = time.time()
        self._save()
        self._plan(AGAIN if said["silent"] else None)
        self._changed()

    # ── whether it is good enough ──
    def shops(self) -> set[str]:
        out = set(self.config.get("shops_out") or [])
        return {s for s in SHOPS if s not in out}

    def best(self, one: Wish):
        return (self.prices.get(one.key) or Prices()).best(self.shops())

    def is_lowest(self, one: Wish) -> bool:
        """Whether it has never been cheaper, and is cheaper than usual now."""
        now, best = self.prices.get(one.key), self.best(one)
        return best is not None and best.off > 0 and now is not None and 0 < best.price <= (now.lowest or 0) + 0.005

    def why(self, one: Wish) -> str:
        """Why somebody would want to hear of it: "target", "lowest" or "off". Nothing where they would not."""
        best = self.best(one)
        if best is None:
            return ""
        if one.target:
            return "target" if best.price <= one.target + 0.005 else ""        # they have said what they would pay, and nothing else counts
        if self.config.get("lowest") and self.is_lowest(one):
            return "lowest"
        least = int(self.config.get("off") or 0)
        return "off" if least and best.off >= least else ""

    def good(self) -> list[Wish]:
        return [w for w in self.wishes.values() if self.why(w) and not self.owned(w)]

    def owned(self, one: Wish) -> bool:
        return bool(self.config.get("owned")) and self.api.library.find(one.title) is not None

    def in_bundles(self, one: Wish) -> list[Bundle]:
        name, out = plain(one.title), set(self.config.get("bundle_shops_out") or [])
        return [b for b in self.bundles if b.shop not in out and any(plain(g) == name for g in b.games)]

    def shown_bundles(self) -> list[Bundle]:
        out = set(self.config.get("bundle_shops_out") or [])
        return [b for b in self.bundles if not b.over and b.shop not in out]

    # ── saying so ──
    def _price_words(self, one: Wish) -> str:
        best, now = self.best(one), self.prices.get(one.key)
        if best is None:
            return now.steam if now is not None else ""
        words = f"{money(best.price)} – {SHOPS[best.shop]}"
        return words + (f"  ·  −{best.off} %" if best.off else "") + (f"  ·  {now.steam}" if now is not None and now.steam and best.shop == "1" and now.steam != money(best.price) else "")

    def _say(self, what: str, one: Wish, price: float, title: str, text: str, address: str = "") -> None:
        last = self.told.get(f"{what}:{one.key}")
        if last is not None and not (price and price < last[0] - 0.005) and time.time() - last[1] < QUIET * 86400:
            return
        self.told[f"{what}:{one.key}"] = [price, time.time()]
        if self.config.get("tell"):
            self.api.ui.notify(title, text, key=f"{what}.{one.key}", action=(tr("wish_get"), (lambda: self.api.ui.open_url(address)) if address else (lambda: self.api.ui.show_page("wishlist"))))

    def _say_prices(self) -> None:
        free = self._free_now() if self.config.get("free") else {}
        for one in list(self.wishes.values()):
            if one.quiet or self.owned(one):
                continue
            gift = free.get(plain(one.title))
            if gift is not None:
                self._say("free", one, 0.0, tr("wish_free", game=one.title), gift[0], gift[1])
                continue
            why, best = self.why(one), self.best(one)
            if why:
                self._say("sale", one, best.price, tr(f"wish_say_{why}", game=one.title, price=money(best.price)), self._price_words(one), best.address)
            else:                                        # over: the next sale is news again, however soon that is
                self.told.pop(f"sale:{one.key}", None)

    def _free_now(self) -> dict[str, tuple[str, str]]:
        """What is being given away, where the extension that knows is there."""
        other = self.api.extensions.get("free_games")
        some = getattr(getattr(other, "instance", other), "offers", None) or []
        return {plain(o.title): (str(o.shop).title(), o.address) for o in some if not getattr(o, "extra", False) and not getattr(o, "later", False) and not getattr(o, "over", False)}

    def _say_bundles(self, known: set[str]) -> None:
        if self.config.get("bundles"):
            for one in self.wishes.values():
                some = self.in_bundles(one)
                if some and not one.quiet and not self.owned(one):
                    tier = next((p for p, games in some[0].tiers if any(plain(g) == plain(one.title) for g in games)), "")
                    self._say("bundle", one, 0.0, tr("wish_bundle", game=one.title), "  ·  ".join(filter(None, (some[0].title, some[0].shop, tier))), some[0].address)
        new = [b for b in self.shown_bundles() if b.id not in known]
        if self.config.get("new_bundles") and self.config.get("tell") and known and new:
            self.api.ui.notify(tr("wish_new_bundle", name=new[0].title) if len(new) == 1 else tr("wish_new_bundles", n=len(new)), new[0].shop if len(new) == 1 else ", ".join(b.title for b in new[:3]), key="bundles", action=(tr("wish_see"), lambda: self.api.ui.show_page("wishlist")))

    # ── from Steam ──
    def bring(self, who: str, done) -> None:
        """Everything on a wishlist on Steam. ``done(how many, what went wrong)``."""
        def work() -> list[str]:
            return deals.steam_wishlist(who)

        def there(apps: list[str]) -> None:
            new = [a for a in apps if not any(w.app == a for w in self.wishes.values())]
            for app in new:
                one = Wish(f"#{app}", app, picture=deals.cover(app), added=time.time())
                self.wishes[one.key] = one
            if apps:
                self.config.set("steam_who", who)
            self._save()
            self._changed()
            self._soon()
            done(len(new), "" if apps else tr("wish_steam_nothing"))
        self.run_async(work, on_done=there, on_error=lambda exc: done(0, tr("wish_no_answer")))

    # ── the rest ──
    def _save(self) -> None:
        keys = set(self.wishes)
        self.api.storage.save(KEPT, {"when": self.when, "wishes": [asdict(w) for w in self.wishes.values()], "prices": {k: p.pack() for k, p in self.prices.items() if k in keys}, "lines": {k: v for k, v in self.lines.items() if k in keys},
                                     "told": self.told, "bundles": [asdict(b) for b in self.bundles]})

    def _changed(self) -> None:
        self.news.changed.emit()
        self.api.ui.badges_changed()
        self.api.ui.home_changed()

    def _page(self, parent):
        from .page import WishlistPage
        return WishlistPage(self, parent)

    def _settings(self, parent):
        from .page import Settings
        return Settings(self, parent)

    def _console(self, _game):
        def wishes() -> list:
            some = sorted(self.wishes.values(), key=lambda w: (not self.why(w), -(self.best(w).off if self.best(w) else 0), w.title.casefold()))
            return [ConsoleRow(w.title, self._price_words(w), tr(f"wish_why_{self.why(w)}") if self.why(w) else "", icon="heart", id=w.key, run=lambda w=w: self._open(w), more=lambda w=w: [ConsoleRow(tr("wish_drop"), icon="trash", run=lambda: self.drop(w.key))]) for w in some] or [ConsoleRow(tr("wish_empty"), tr("wish_empty_text"), dim=True)]

        def bundles() -> list:
            return [ConsoleRow(b.title, ", ".join(b.games[:6]), b.shop, icon="gift", id=b.id, run=lambda b=b: self.api.ui.open_url(b.address)) for b in self.shown_bundles()] or [ConsoleRow(tr("wish_no_bundles"), dim=True)]
        return ConsolePage(tr("wish_title"), tabs=[(tr("wish_title"), wishes), (tr("wish_bundles"), bundles)], menu=lambda: [ConsoleRow(tr("wish_look"), icon="refresh", run=self.look)])

    def _open(self, one: Wish) -> None:
        best = self.best(one)
        self.api.ui.open_url(best.address if best is not None and best.address else f"https://store.steampowered.com/app/{one.app}/" if one.app else f"https://www.cheapshark.com/search#q:{one.title}")


def money(price: float) -> str:
    return f"${price:.2f}"


__all__ = ["Match", "Wish", "Wishlist", "money"]
