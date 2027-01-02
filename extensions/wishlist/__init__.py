"""Wishlist: games somebody wants, what they cost in a dozen shops, and a word when one of them is cheap enough, given away or in a bundle."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass

from PySide6.QtCore import QLocale, QObject, QTimer, Signal

from playrax.api import Extension, tr
from playrax.api.types import ConsolePage, ConsoleRow

from . import deals
from .deals import OWN, PLACES, SHOPS, Bundle, Enough, Match, Prices, WrongKey, plain

KEPT, NAMES = "wishlist.json", "names.json"
#: A game no shop knows is asked for again after this many days.
UNKNOWN, AT_A_TIME = 7, 40
HOURS = (2, 6, 12, 24)
#: After Playrax has started, and after somebody did not answer, in seconds.
SOON, AGAIN = 40, 1800
#: What was said once is said again when it is cheaper still, or after this many days.
QUIET = 14
#: Prices kept of each game, for its line.
POINTS = 60
#: More new sales than this from one look are said in one notification.
AT_ONCE = 3
SETTINGS = [{"key": "tell", "type": "bool", "default": True}, {"key": "off", "type": "int", "default": 50}, {"key": "lowest", "type": "bool", "default": True}, {"key": "bundles", "type": "bool", "default": True}, {"key": "free", "type": "bool", "default": True},
            {"key": "released", "type": "bool", "default": True}, {"key": "new_bundles", "type": "bool", "default": False}, {"key": "owned", "type": "bool", "default": True}, {"key": "hours", "type": "int", "default": 6}, {"key": "country", "type": "str", "default": ""},
            {"key": "shops_out", "type": "list", "default": []}, {"key": "bundle_shops_out", "type": "list", "default": []}, {"key": "order", "type": "str", "default": "off"}, {"key": "places_out", "type": "list", "default": []},
            {"key": "steam_sync", "type": "bool", "default": False}, {"key": "grey", "type": "bool", "default": False}, {"key": "grey_tell", "type": "bool", "default": False}, {"key": "grey_shops", "type": "list", "default": ["loaded", "instant"]}, {"key": "grey_any", "type": "bool", "default": False}, {"key": "show", "type": "str", "default": "all"},
            #: Whose sales somebody hears of: "all", "mine" (added here, or marked) or "chosen" (marked only). And the number on the tab: "new", "all" or "off".
            {"key": "which", "type": "str", "default": "mine"}, {"key": "badge", "type": "str", "default": "new"}, {"key": "under", "type": "int", "default": 0}]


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
    watch: bool = False                                  # marked as one to hear about
    by: str = ""                                         # "steam" for one that is here because it is on the wishlist there
    asked: float = 0.0                                   # when no shop knew it the last time

    @property
    def key(self) -> str:
        return f"app:{self.app}" if self.app else f"shark:{self.shark}" if self.shark else plain(self.title)


class _News(QObject):
    changed = Signal()
    named = Signal()                                     # what a game in a bundle looks like is known
    part = Signal(object)                                # some of the prices are there while the rest is still asked for


class Wishlist(Extension):
    def activate(self) -> None:
        self.config.declare(SETTINGS)
        self._read()
        #: Numbers and pictures of games that only have a name in a bundle.
        self.names: dict[str, dict] = {str(k): v for k, v in (self.api.storage.load(NAMES, {}) or {}).items() if isinstance(v, dict)}
        self._naming: list[str] = []
        self.grey_trouble = ""
        self.busy, self.trouble = False, ""
        self.news = _News()
        #: How far a look is: ``(who is asked, how many, of how many)``, or nothing.
        self.step: tuple[str, int, int] | None = None
        self._came: list[Wish] = []                      # those that were found to have come out on the way
        self.news.part.connect(self._part)
        self._timer = QTimer(self.news)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.look)
        data = getattr(self.api, "data", None)           # Playrax 2.60: the list goes into somebody's backups
        if data is not None:
            data.files(tr("wish_title"), [KEPT], hint=tr("wish_data_hint"), merge=self._both, then=self._again)
        self.api.ui.sidebar_item(tr("wish_title"), self._page, icon="heart", id="wishlist", order=21, badge=self.badge)
        self.api.ui.console_page(tr("wish_title"), self._console, icon="heart", id="wishlist", order=21)
        self.api.ui.settings_page(tr("wish_title"), self._settings, icon="heart", id="wishlist")
        self.api.commands.add("look", tr("wish_look"), self.look)
        self.config.on_change(lambda _v, changed: (self._plan(), self._changed()) if changed else None)
        self._plan()

    def _read(self) -> None:
        """What is written down, as it is now."""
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
        #: ``{wish: price}``: the good deals somebody has had in front of them.
        self.seen: dict[str, float] = {str(k): float(v) for k, v in (kept.get("seen") or {}).items()}
        self.when = float(kept.get("when") or 0)
        self.wait_until = float(kept.get("wait_until") or 0)
        self.synced = float(kept.get("synced") or 0)
        #: Which shop's key for which game is for Steam: ``{"number at CheapShark:shop": whether}``.
        self.keys: dict[str, bool] = {str(k): bool(v) for k, v in (kept.get("keys") or {}).items()}
        #: What somebody has taken off the list here although it is still on Steam's, by its number.
        self.not_these: set[str] = {str(a) for a in kept.get("not_these") or []}
    def _again(self) -> None:
        """A backup has been brought back."""
        self._read()
        self._changed()

    @staticmethod
    def _both(_name: str, mine, theirs, wins: bool) -> dict:
        """The list here and the one out of a backup, together: a game is on it once."""
        mine, theirs = (mine if isinstance(mine, dict) else {}), (theirs if isinstance(theirs, dict) else {})
        first, second = (theirs, mine) if wins else (mine, theirs)          # the one that wins comes first
        out = {**second, **first}
        for part in ("prices", "lines", "told", "seen", "keys"):
            out[part] = {**(second.get(part) or {}), **(first.get(part) or {})}
        wishes: dict = {}
        for said in [*(first.get("wishes") or []), *(second.get("wishes") or [])]:
            if isinstance(said, dict) and said.get("title"):
                wishes.setdefault(Wish(**{k: v for k, v in said.items() if k in Wish.__dataclass_fields__}).key, said)
        out["wishes"] = list(wishes.values())
        there = {str(w.get("app")) for w in wishes.values()}
        out["not_these"] = sorted({str(a) for a in [*(first.get("not_these") or []), *(second.get("not_these") or [])]} - there)
        return out

    def deactivate(self) -> None:
        self._timer.stop()

    # ── what is on it ──
    def add(self, title: str, *, app: str = "", shark: str = "", picture: str = "", target: float = 0.0) -> Wish | None:
        """Put a game on the list. Other extensions may do so as well, because somebody has pressed a button of theirs for it."""
        one = Wish(title.strip(), str(app or ""), str(shark or ""), picture or deals.cover(str(app or "")), time.time(), target)
        self.not_these.discard(one.app)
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
        gone = self.wishes.pop(key, None)
        if gone is not None and gone.by == "steam" and gone.app:
            self.not_these.add(gone.app)                 # or it would be back the next time Steam is asked
        self.lines.pop(key, None)
        self.seen.pop(key, None)
        for what in ("sale", "bundle", "free", "out", "grey"):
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
        self.busy, self.step = True, ("steam", 0, len(self.wishes))
        self.news.changed.emit()
        wishes, country = [Wish(**asdict(w)) for w in self.wishes.values()], self.country
        self.run_async(self._ask, wishes, country, bool(self.config.get("steam_sync")), self.grey_key if self.config.get("grey") and self.config.get("grey_any") else "", on_done=self._found, on_error=self._nothing)

    def _ask(self, wishes: list[Wish], country: str, sync: bool = False, grey_key: str = "") -> dict:
        """On a worker. Whoever does not answer is left out, and what the others say counts all the same."""
        out: dict = {"wishes": wishes, "prices": {}, "steam": {}, "bundles": None, "silent": [], "wait": 0.0, "keys": dict(self.keys), "list": None, "grey": None, "grey_trouble": ""}

        def ask(name: str, run) -> None:
            try:
                run()
            except Enough as exc:
                out["silent"].append(f"{name}: asked too often ({exc})")
                out["wait"] = max(out["wait"], exc.wait)
            except WrongKey:
                out["grey_trouble"] = "key"
            except Exception as exc:                     # noqa: BLE001 – a page that is another one today
                out["silent"].append(f"{name}: {type(exc).__name__}")

        def heard(who: str, many: int, of: int, **some) -> None:
            self.news.part.emit({"who": who, "many": many, "of": of, "wishes": [Wish(**asdict(w)) for w in wishes] if some else [], "prices": {}, "steam": {}, "keys": dict(out["keys"]), **some})

        def there() -> None:
            out["list"] = self.api.steam.wishlist()
            here = {w.app for w in wishes}
            wishes.extend(Wish(f"#{i['app']}", i["app"], picture=deals.cover(i["app"]), added=float(i["added"] or time.time()), by="steam") for i in out["list"] or [] if i["app"] not in here and i["app"] not in self.not_these)

        def steam() -> None:
            some = [w.app for w in wishes if w.app]
            for i in range(0, len(some), 100):
                out["steam"].update(deals.on_steam(some[i:i + 100], country))
                heard("steam", min(len(some), i + 100), len(some), steam=dict(out["steam"]))

        def shark() -> None:
            pause = deals.PAUSE * (4 if len(wishes) > 60 else 1)          # nobody waits for it, and whoever hurries is shut out for an hour
            if time.time() < self.wait_until:
                raise Enough("cheapshark", self.wait_until - time.time())
            known: dict[str, str] = {}
            try:
                deals.numbers([w.app for w in wishes if w.app and not w.shark and time.time() - w.asked > UNKNOWN * 86400], known, pause=pause, heard=lambda many, of: heard("shops", many, of))
            finally:
                for w in wishes:
                    if not w.shark and w.app in known:
                        w.shark, w.asked = known[w.app], 0.0 if known[w.app] else time.time()
            for w in [w for w in wishes if not w.shark and not w.app and time.time() - w.asked > UNKNOWN * 86400][:AT_A_TIME]:       # only a name
                w.asked = time.time()
                time.sleep(pause)
                found = next((m for m in deals.search(w.title) if plain(m.title) == plain(w.title)), None)
                if found is not None:
                    w.shark, w.app, w.asked = found.shark, found.app, 0.0
            deals.prices(list(dict.fromkeys(w.shark for w in wishes if w.shark)), out["prices"], pause=pause, heard=lambda many, of: heard("prices", many, of, prices=dict(out["prices"])))
            # Which of the keys are for Steam is only asked where a shop has a game that it did not have before.
            new = {k: [f"{k}:{d.shop}" for d in p.deals if d.shop not in OWN and f"{k}:{d.shop}" not in out["keys"]] for k, p in out["prices"].items()}
            ask_for = [w.app for w in wishes if w.app and new.get(w.shark)]
            for i in range(0, len(ask_for), 12):
                time.sleep(pause)
                some, yes = ask_for[i:i + 12], {}
                deals.numbers(some, {}, steam_keys=yes)
                for w in wishes:
                    if w.app in some:
                        out["keys"].update({pair: pair in yes for pair in new.get(w.shark, [])})

        def bundles() -> None:
            out["bundles"] = deals.bundles()

        def grey() -> None:
            out["grey"] = deals.grey([w.app for w in wishes if w.app], grey_key, country)
        if sync:
            ask("Steam's wishlist", there)
        if any(w.app for w in wishes):
            ask("Steam", steam)
        ask("IsThereAnyDeal", bundles)
        if wishes:
            ask("CheapShark", shark)
        if grey_key and any(w.app for w in wishes):
            ask("gg.deals", grey)
        return out

    # ── the wishlist on Steam ──
    def bring(self, done) -> None:
        """Everything on the wishlist of whoever is signed in to Steam here, and from now on what changes there. ``done(how many, whether it could be had)``."""
        def there(some: list | None) -> None:
            if some is None:
                done(0, False)
                return
            self.not_these.clear()                       # they want all of it
            self.config.set("steam_sync", True)
            done(self._take_list(some), True)
            self._soon()
        self.run_async(self.api.steam.wishlist, on_done=there, on_error=lambda _exc: done(0, False))

    def _take_list(self, some: list[dict]) -> int:
        """What is on Steam's list is here, and what came from there and is on it no more is not. How many are new."""
        there, new = {i["app"] for i in some}, 0
        here = {w.app for w in self.wishes.values() if w.app}
        for one in some:
            if one["app"] not in here and one["app"] not in self.not_these:
                wish = Wish(f"#{one['app']}", one["app"], picture=deals.cover(one["app"]), added=float(one["added"] or time.time()), by="steam")
                self.wishes[wish.key] = wish
                new += 1
        if there:                                        # an empty one is more likely a mistake than a decision
            for key in [w.key for w in self.wishes.values() if w.by == "steam" and w.app not in there]:
                self.wishes.pop(key)
        self.not_these &= there
        self.synced = time.time()
        self._save()
        self._changed()
        return new

    # ── the grey market ──
    @property
    def grey_key(self) -> str:
        return str((self.api.storage.load("grey.json", {}) or {}).get("key") or "")

    def set_grey_key(self, key: str) -> None:
        import os
        path = self.api.storage.path("grey.json")
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
        os.chmod(path, 0o600)
        self.api.storage.save("grey.json", {"key": key} if key else {})
        self.grey_trouble = ""
        self._soon()

    def key_shops(self) -> list[tuple[str, str]]:
        """``(id, name)`` of the key shops somebody wants to look in; none while key shops are off."""
        chosen = self.config.get("grey_shops") or [] if self.config.get("grey") else []
        return [(key, name) for key, name, _own, _where in deals.KEY_SHOPS if key in chosen]

    # ── games in bundles, which only have a name ──
    def about_name(self, name: str) -> dict | None:
        """The number on Steam and the picture of a game, or ``None`` while it is being looked for."""
        key = plain(name)
        wish = self.find(name)
        if wish is not None and wish.picture:
            return {"app": wish.app, "picture": wish.picture}
        if key in self.names:
            return self.names[key]
        if name not in self._naming:
            self._naming.append(name)
            if not self._asks_names:
                self._asks_names = True
                QTimer.singleShot(60, self.news, self._name_next)
        return None

    _asks_names = False

    def _name_next(self) -> None:
        """A few at once, and those that somebody is looking at now before the ones they were."""
        some = self._naming[-8:]
        if not some:
            self._asks_names = False
            self.api.storage.save(NAMES, self.names)
            return
        country = self.country

        def work() -> list[dict]:
            from concurrent.futures import ThreadPoolExecutor

            def one(name: str) -> dict:
                try:
                    return deals.on_steam_by_name(name, country)
                except Exception:                        # noqa: BLE001 – it is only a picture
                    return {}
            with ThreadPoolExecutor(4) as many:
                return list(many.map(one, some))

        def there(found: list[dict]) -> None:
            for name, about in zip(some, found, strict=True):
                self.names[plain(name)] = {**about, "when": round(time.time())}
                self._naming.remove(name)
            self.news.named.emit()
            self._name_next()
        self.run_async(work, on_done=there, on_error=lambda _e: setattr(self, "_asks_names", False))

    def _nothing(self, exc: Exception) -> None:
        self.busy, self.step, self.trouble = False, None, type(exc).__name__
        self._plan(AGAIN)
        self.news.changed.emit()

    def _found(self, said: dict) -> None:
        self.busy, self.step, self.trouble = False, None, ", ".join(said["silent"])
        self.grey_trouble = str(said.get("grey_trouble") or "")
        if said.get("list") is not None and self.config.get("steam_sync"):
            self._take_list(said["list"])
        if self.trouble:
            self.log.info("prices: %s", self.trouble)
        came_out, self._came = self._came, []
        came_out += [w for w in self._take(said) if w not in came_out]
        if said["bundles"] is not None:
            known, self.bundles = {b.id for b in self.bundles}, said["bundles"]
            self._say_bundles(known)
        for one in came_out:
            if self.config.get("released") and self.wanted(one):
                self._say("out", one, 0.0, tr("wish_out", game=one.title), self._price_words(one))
        self._say_prices()
        still = {w.key for w in self.good()}             # a sale that is over is news again the next time
        self.seen = {k: v for k, v in self.seen.items() if k in still}
        if not said["silent"]:
            self.when = time.time()
        self._save()
        self.wait_until = time.time() + float(said.get("wait") or 0)
        self._plan(max(AGAIN, float(said.get("wait") or 0) + 60) if said["silent"] else None)
        self._changed()

    def _part(self, said: dict) -> None:
        """Some of it is there already, and is shown. What there is to say about it is said at the end, all at once."""
        if not self.busy:
            return
        self.step = (said["who"], said["many"], said["of"])
        if said["wishes"]:
            self._came += [w for w in self._take(said) if w not in self._came]
        self.news.changed.emit()

    def waiting(self, one: Wish) -> bool:
        """Whether nothing is known of a game yet, while it is being asked for."""
        return self.busy and one.key not in self.prices

    def _take(self, said: dict) -> list[Wish]:
        """Write down what the shops said. Gives the games that have come out since the last time."""
        came_out, self.keys = [], said.get("keys") or self.keys
        for asked in said["wishes"]:
            key, one = asked.key, self.wishes.get(asked.key) or next((w for w in self.wishes.values() if plain(w.title) == plain(asked.title)), None)
            if one is None:
                continue                                 # it was taken off the list in the meantime
            old = one.key
            one.shark, one.app, one.asked = asked.shark or one.shark, asked.app or one.app, asked.asked
            if one.key != old:                           # it is known by its number now
                self.wishes = {(w.key): w for w in self.wishes.values()}
                for kept in (self.prices, self.lines):
                    if old in kept:
                        kept[one.key] = kept.pop(old)
            key = one.key
            now, on_steam = said["prices"].get(one.shark), said["steam"].get(one.app)
            for deal in now.deals if now is not None else ():
                if not deal.to and f"{one.shark}:{deal.shop}" in self.keys:
                    deal.to = "steam" if self.keys[f"{one.shark}:{deal.shop}"] else "other"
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
            fresh.grey, fresh.grey_money, fresh.grey_page = before.grey, before.grey_money, before.grey_page
            if said.get("grey") is not None:
                fresh.grey, fresh.grey_money, fresh.grey_page = said["grey"].get(one.app) or (0.0, "", "")
            self.prices[key] = fresh
            best = fresh.best()
            line = self.lines.setdefault(key, [])
            if best is not None and (not line or line[-1][1] != best.price):
                line.append([round(time.time()), best.price])
                del line[:-POINTS]
        return came_out

    # ── whether it is good enough ──
    def shops(self) -> set[str]:
        out = set(self.config.get("shops_out") or [])
        return {s for s in SHOPS if s not in out}

    def places(self) -> set[str]:
        """Where somebody wants their games: a key for anywhere else is none for them."""
        out = set(self.config.get("places_out") or [])
        return {p for p in PLACES if p not in out}

    def counts(self, deal) -> bool:
        """Whether an offer is one somebody would take: from a shop they buy at, for a place they want it at."""
        return deal.shop in self.shops() and (deal.to or OWN.get(deal.shop, "steam")) in self.places()       # one that is not known yet is most likely for Steam

    def offers(self, one: Wish) -> list:
        """Those that count, the cheapest first, and Steam before others at the same price."""
        now = self.prices.get(one.key)
        return sorted((d for d in now.deals if self.counts(d)), key=lambda d: (d.price, d.shop != "1")) if now is not None else []

    def best(self, one: Wish):
        return next(iter(self.offers(one)), None)

    def grey_of(self, one: Wish):
        """``(price, money, page)`` on the grey market, for somebody who wants to know."""
        now = self.prices.get(one.key)
        return (now.grey, now.grey_money, now.grey_page) if self.config.get("grey") and self.config.get("grey_any") and now is not None and now.grey > 0 else None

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
        most = int(self.config.get("under") or 0)
        if most and best.price > most + 0.005:
            return ""
        if self.config.get("lowest") and self.is_lowest(one):
            return "lowest"
        least = int(self.config.get("off") or 0)
        return "off" if least and best.off >= least else ""

    def wanted(self, one: Wish) -> bool:
        """Whether somebody wants to hear of this one. Only these are told of and counted on the tab; the page shows every game all the same."""
        if one.quiet:
            return False
        if one.watch or one.target:                      # asked for by name
            return True
        which = self.config.get("which")
        return which == "all" or which == "mine" and one.by != "steam"

    def watch(self, key: str, on: bool) -> None:
        self.change(key, watch=on, quiet=not on)

    def good(self) -> list[Wish]:
        return [w for w in self.wishes.values() if self.wanted(w) and self.why(w) and not self.owned(w)]

    def fresh(self) -> list[Wish]:
        """The good deals somebody has not had in front of them, or not this cheap."""
        return [w for w in self.good() if w.key not in self.seen or self.best(w).price < self.seen[w.key] - 0.005]

    def badge(self) -> str:
        how = self.config.get("badge")
        return str(len(self.good() if how == "all" else self.fresh() if how == "new" else []) or "")

    def looked(self) -> None:
        """The list is in front of somebody: what is on sale now has been seen."""
        seen = {w.key: self.best(w).price for w in self.good()}
        if seen != self.seen:
            self.seen = seen
            self._save()
            self.api.ui.badges_changed()

    def owned(self, one: Wish) -> bool:
        return bool(self.config.get("owned")) and self.api.library.find(one.title) is not None

    def has(self, name: str) -> bool:
        """Whether a game is in somebody's library already."""
        return self.api.library.find(name) is not None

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
        words = f"{money(best.price)} – {where(best)}"
        return words + (f"  ·  −{best.off} %" if best.off else "") + (f"  ·  {now.steam}" if now is not None and now.steam and best.shop == "1" and now.steam != money(best.price) else "")

    def _news(self, what: str, one: Wish, price: float) -> bool:
        """Whether this has not been said yet, or not this cheap. It counts as said from now on."""
        last = self.told.get(f"{what}:{one.key}")
        if last is not None and not (price and price < last[0] - 0.005) and time.time() - last[1] < QUIET * 86400:
            return False
        self.told[f"{what}:{one.key}"] = [price, time.time()]
        return True

    def _say(self, what: str, one: Wish, price: float, title: str, text: str, address: str = "") -> None:
        if self._news(what, one, price) and self.config.get("tell"):
            self.api.ui.notify(title, text, key=f"{what}.{one.key}", action=(tr("wish_get"), (lambda: self.api.ui.open_url(address)) if address else (lambda: self.api.ui.show_page("wishlist"))))

    def _say_prices(self) -> None:
        free = self._free_now() if self.config.get("free") else {}
        sales: list = []
        for one in list(self.wishes.values()):
            if not self.wanted(one) or self.owned(one):
                continue
            gift = free.get(plain(one.title))
            if gift is not None:
                self._say("free", one, 0.0, tr("wish_free", game=one.title), gift[0], gift[1])
                continue
            why, best = self.why(one), self.best(one)
            if why:
                if self._news("sale", one, best.price):
                    sales.append((one, why, best))
            elif self._say_grey(one):
                pass
            else:                                        # over: the next sale is news again, however soon that is
                self.told.pop(f"sale:{one.key}", None)
        if not self.config.get("tell"):
            return
        if len(sales) > AT_ONCE:                         # a shop's big sale is one piece of news, not forty
            self.api.ui.notify(tr("wish_many_sales", n=len(sales)), ", ".join(one.title for one, _why, _best in sales[:AT_ONCE]) + " …", key="sales", action=(tr("wish_see"), lambda: self.api.ui.show_page("wishlist")))
            return
        for one, why, best in sales:
            self.api.ui.notify(tr(f"wish_say_{why}", game=one.title, price=money(best.price)), self._price_words(one), key=f"sale.{one.key}", action=(tr("wish_get"), (lambda: self.open_deal(one, best)) if best.address else (lambda: self.api.ui.show_page("wishlist"))))

    def _say_grey(self, one: Wish) -> bool:
        """The grey market is only ever told of with its name, and only to somebody who has asked for that and said what they would pay."""
        found = self.grey_of(one)
        if found is None or not self.config.get("grey_tell") or not one.target or found[1] != "USD" or found[0] > one.target:
            return False
        self._say("grey", one, found[0], tr("wish_say_grey", game=one.title, price=grey_money(found)), tr("wish_grey_short"), found[2])
        return True

    def _free_now(self) -> dict[str, tuple[str, str]]:
        """What is being given away, where the extension that knows is there."""
        other = self.api.extensions.get("free_games")
        some = getattr(getattr(other, "instance", other), "offers", None) or []
        return {plain(o.title): (str(o.shop).title(), o.address) for o in some if not getattr(o, "extra", False) and not getattr(o, "later", False) and not getattr(o, "over", False)}

    def _say_bundles(self, known: set[str]) -> None:
        if self.config.get("bundles"):
            for one in self.wishes.values():
                some = self.in_bundles(one)
                if some and self.wanted(one) and not self.owned(one):
                    tier = next((p for p, games in some[0].tiers if any(plain(g) == plain(one.title) for g in games)), "")
                    self._say("bundle", one, 0.0, tr("wish_bundle", game=one.title), "  ·  ".join(filter(None, (some[0].title, some[0].shop, tier))), some[0].address)
        new = [b for b in self.shown_bundles() if b.id not in known]
        if self.config.get("new_bundles") and self.config.get("tell") and known and new:
            self.api.ui.notify(tr("wish_new_bundle", name=new[0].title) if len(new) == 1 else tr("wish_new_bundles", n=len(new)), new[0].shop if len(new) == 1 else ", ".join(b.title for b in new[:3]), key="bundles", action=(tr("wish_see"), lambda: self.api.ui.show_page("wishlist")))

    # ── the rest ──
    def _save(self) -> None:
        keys = set(self.wishes)
        self.api.storage.save(KEPT, {"when": self.when, "wishes": [asdict(w) for w in self.wishes.values()], "prices": {k: p.pack() for k, p in self.prices.items() if k in keys}, "lines": {k: v for k, v in self.lines.items() if k in keys},
                                     "told": self.told, "seen": self.seen, "synced": self.synced, "not_these": sorted(self.not_these), "keys": self.keys, "wait_until": self.wait_until, "bundles": [asdict(b) for b in self.bundles]})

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
            self.looked()
            some = sorted(self.wishes.values(), key=lambda w: (not self.why(w), -(self.best(w).off if self.best(w) else 0), w.title.casefold()))
            return [ConsoleRow(w.title, self._price_words(w), tr(f"wish_why_{self.why(w)}") if self.why(w) else "", icon="heart", id=w.key, run=lambda w=w: self._open(w), more=lambda w=w: [ConsoleRow(tr("wish_unwatch" if self.wanted(w) else "wish_watch"), icon="star" if self.wanted(w) else "star_filled", run=lambda: self.watch(w.key, not self.wanted(w))), ConsoleRow(tr("wish_drop"), icon="trash", run=lambda: self.drop(w.key))]) for w in some] or [ConsoleRow(tr("wish_empty"), tr("wish_empty_text"), dim=True)]

        def bundles() -> list:
            return [ConsoleRow(b.title, bundle_words(b) + "  ·  " + ", ".join(b.games[:6]), b.shop, icon="gift", id=b.id, run=lambda b=b: self.api.ui.open_url(b.address)) for b in self.shown_bundles()] or [ConsoleRow(tr("wish_no_bundles"), dim=True)]
        return ConsolePage(tr("wish_title"), tabs=[(tr("wish_title"), wishes), (tr("wish_bundles"), bundles)], menu=lambda: [ConsoleRow(tr("wish_look"), icon="refresh", run=self.look)])

    def _open(self, one: Wish) -> None:
        self.open_deal(one, self.best(one))

    def open_deal(self, one: Wish, deal) -> None:
        """Where it is sold. The way there is CheapShark's, who found it, except for the browser of console mode: that one is not let in."""
        straight = deal.straight(one.title, one.app) if deal is not None and getattr(self.api.ui, "in_console", False) else ""
        usual = f"https://store.steampowered.com/app/{one.app}/" if one.app else f"https://www.cheapshark.com/search#q:{one.title}"
        self.api.ui.open_url(straight or (deal.address if deal is not None else "") or usual)


def money(price: float) -> str:
    return f"${price:.2f}"


def grey_money(found: tuple) -> str:
    price, sign, _page = found
    return f"{ {'USD': '$', 'GBP': '£'}.get(sign, '')}{price:.2f}" + ("" if sign in ("USD", "GBP") else {"EUR": " €"}.get(sign, f" {sign}"))


def place(deal) -> str:
    """Where a game ends up that is bought there."""
    to = deal.to or OWN.get(deal.shop, "other")
    return PLACES[to] or tr("wish_other_place")


def key_words(deal) -> str:
    """"Steam key", or only that it is a key while nobody has said what for."""
    return "" if not deal.key else tr("wish_key_for", place=place(deal)) if deal.to else tr("wish_key_some")


def where(deal) -> str:
    """The shop, and what its key is for where it sells one: "Green Man Gaming, Steam key"."""
    return ", ".join(filter(None, (SHOPS[deal.shop], key_words(deal))))


def bundle_words(one: Bundle) -> str:
    """What a bundle costs, in a sentence."""
    least, most = one.costs
    if one.own_choice:
        return tr("wish_bundle_own", n=len(one.games))
    if least == most:
        return tr("wish_bundle_one", n=len(one.games), price=most)
    return tr("wish_bundle_costs", least=least, some=len(one.tiers[0][1]), most=most, n=len(one.games))


__all__ = ["Match", "Wish", "Wishlist", "bundle_words", "grey_money", "key_words", "money", "place", "where"]
