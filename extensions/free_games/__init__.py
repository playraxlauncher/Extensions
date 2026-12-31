"""Free Games: says when a game that costs something is given away, on Steam, Epic, GOG, itch.io and elsewhere."""

from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer, Signal

from playrax.api import Extension, on_gui, tr
from playrax.api.types import ConsolePage, ConsoleRow

from .offers import CREDIT, SHOPS, Enough, Offer, everything, plain, reviews, where_to

KEPT = "offers.json"
HOURS = (1, 3, 6, 12, 24)
#: After Playrax has started, and after nobody answered, in seconds.
SOON, AGAIN = 20, 900
#: More new ones than this at once are one notice.
FEW = 3
#: Between two questions to Steam, in seconds.
PAUSE = 1.2
#: How long before one is over somebody is reminded of it, in seconds.
ENDS_SOON = 24 * 3600
SETTINGS = [{"key": key, "type": "bool", "default": usual} for key, usual in (("tell", True), ("remind", False), ("extras", False), ("epic_weekly", False), ("own", True), ("own_anywhere", False), ("unrated", True), *((f"shop_{s}", True) for s in SHOPS))] + [{"key": "hours", "type": "int", "default": 6}, {"key": "worth", "type": "int", "default": 0}, {"key": "rating", "type": "int", "default": 0}, {"key": "many", "type": "int", "default": 0}, {"key": "without", "type": "str", "default": ""}]
#: How long what Steam says of a game is good for, and how long it is left alone where it says nothing, in seconds.
RATED, UNRATED = 30 * 86400, 3 * 86400


class _News(QObject):
    changed = Signal()


class FreeGames(Extension):
    def activate(self) -> None:
        self.config.declare(SETTINGS)
        kept = self.api.storage.load(KEPT, {})
        kept = kept if isinstance(kept, dict) else {}
        self.offers: list[Offer] = [o for said in kept.get("offers") or [] if isinstance(said, dict) and (o := Offer.unpack(said)) is not None]
        #: Those somebody was told of, those they have seen on the page, those they have, and those they were reminded of: by key, until when.
        self.told, self.seen, self.had, self.reminded = ({str(k): float(v) for k, v in (kept.get(name) or {}).items()} for name in ("told", "seen", "had", "reminded"))
        #: What people on Steam think of a game, by its name: how many of a hundred like it, how many there are, and when that was.
        self.ratings: dict[str, dict] = {str(k): v for k, v in (kept.get("ratings") or {}).items() if isinstance(v, dict)}
        self._owned: dict[str, set[str]] | None = None   # what is in the library, by its name: from which stores
        self.when = float(kept.get("when") or 0)
        self.silent: list[str] = []
        self.busy = self._rating = self._stopped = False
        self.news = _News()
        self._timer = QTimer(self.news)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.look)
        self.api.ui.sidebar_item(tr("free_title"), self._page, icon="gift", id="free", order=20, badge=lambda: str(self.unseen() or ""))
        self.api.ui.console_page(tr("free_title"), self._console, icon="gift", id="free", order=20)
        self.api.ui.settings_page(tr("free_title"), self._settings, icon="gift", id="free")
        self.api.commands.add("look", tr("free_look"), self.look)
        for what in ("library_loaded", "game_added", "game_removed"):
            self.on(what, self._library)
        self.config.on_change(lambda _values, changed: (self._plan(), self._changed()) if changed else None)
        self._plan()

    def deactivate(self) -> None:
        self._stopped = True
        self._timer.stop()

    # ── looking ──
    def _plan(self, after: float | None = None) -> None:
        """When it is looked next. Not before a moment after Playrax has started, for that has better things to do."""
        wait = self.when + max(1, int(self.config.get("hours") or 6)) * 3600 - time.time() if after is None else after
        self._timer.start(round(max(SOON, min(wait, 24 * 3600)) * 1000))

    def look(self) -> None:
        if self.busy:
            return
        self.busy = True
        self.news.changed.emit()
        self.run_async(everything, on_done=self._found, on_error=self._nothing)

    def _rate(self, some: list[Offer]) -> None:
        """On a worker: what people think of them. It takes a while the first time, and what is given away is there already."""
        wanted = {plain(o.title): o for o in some if not o.extra and self.config.get(f"shop_{o.shop}") and not o.title.startswith("Mystery Game")}
        # What is on itch.io is on Steam least often, and comes last.
        for name, one in sorted(wanted.items(), key=lambda kv: kv[1].shop == "itch"):
            if self._stopped:
                return
            said = self.ratings.get(name)
            if said is not None and time.time() - float(said.get("when") or 0) < (RATED if said.get("many") else UNRATED):
                continue
            try:
                found = reviews(one.title)
            except Enough:
                self.log.info("Steam has been asked enough for now")
                return
            on_gui(self._learned, name, found)
            time.sleep(PAUSE)

    def _learned(self, name: str, found: tuple[int, int] | None) -> None:
        self.ratings[name] = {"good": found[0] if found else 0, "many": found[1] if found else 0, "when": int(time.time())}
        if found:
            self.news.changed.emit()

    def _rated(self, first: bool) -> None:
        self._rating = False
        if self._choosy:                                 # only now it is known which of them somebody wants to hear of
            self._say(first)
        self._save()
        self._changed()

    @property
    def _choosy(self) -> bool:
        return bool(int(self.config.get("rating") or 0) or int(self.config.get("many") or 0))

    def _nothing(self, exc: Exception) -> None:
        self.busy = False
        self.log.warning("the free games could not be looked up: %s", exc)
        self._plan(AGAIN)
        self.news.changed.emit()

    def _found(self, found: tuple[list[Offer], list[str]]) -> None:
        some, self.silent = found
        self.busy = False
        if self.silent:
            self.log.info("did not answer: %s", ", ".join(self.silent))
            # What somebody who is silent said the last time is still so, as far as anybody knows.
            quiet = {s.split(":")[0] for s in self.silent}
            keys = {o.key for o in some}
            some += [o for o in self.offers if o.key not in keys and not o.over and (("others" in quiet) if o.listed else o.shop in quiet)]
        first, self.offers = not self.when, some
        if len(self.silent) < 4:
            self.when = time.time()
        if not self._choosy:
            self._say(first)
        if not self._rating:
            self._rating = True
            over = lambda *_: self._rated(first)         # noqa: E731
            self.run_async(self._rate, list(some), on_done=over, on_error=over)
        there, now = {o.key for o in some}, time.time()
        for kept in (self.told, self.seen, self.had, self.reminded):
            for key in [k for k, until in kept.items() if k not in there and until < now]:
                del kept[key]                            # over for good; should it be given away again, that is news
        names = {plain(o.title) for o in some}
        self.ratings = {k: v for k, v in self.ratings.items() if k in names or now - float(v.get("when") or 0) < RATED}
        self._save()
        self._plan(AGAIN if len(self.silent) == 4 else None)
        self._changed()

    def _say(self, first: bool) -> None:
        new = [o for o in self.shown() if not o.later and o.key not in self.told and not self.has(o)]
        for one in new:
            self.told[one.key] = self._until(one)
        if self.config.get("tell") and new:
            action = (tr("free_look_at"), lambda: self.api.ui.show_page("free"))
            if first or len(new) > FEW:
                best = sorted(new, key=lambda o: -o.price)[:3]
                self.api.ui.notify(tr("free_many", n=len(new)), ", ".join(o.title for o in best) + ("…" if len(new) > 3 else ""), key="new", action=action)
            else:
                for one in new:
                    self.api.ui.notify(tr("free_one", game=one.title, shop=self.shop_name(one)), self.until(one), key=f"new.{one.key}", action=(tr("free_get"), lambda one=one: self.open(one)))
        if self.config.get("remind"):
            for one in self.shown():
                if 0 < one.ends - time.time() < ENDS_SOON and not self.has(one) and one.key not in self.reminded and not one.later:
                    self.reminded[one.key] = self._until(one)
                    self.api.ui.notify(tr("free_ends_soon", game=one.title), f"{self.shop_name(one)}  ·  {self.until(one)}", key=f"ends.{one.key}", action=(tr("free_get"), lambda one=one: self.open(one)))

    @staticmethod
    def _until(one: Offer) -> float:
        """How long that is remembered: a few days longer than it is given away, for a list that is late."""
        return (one.ends or time.time() + 30 * 86400) + 3 * 86400

    # ── what there is ──
    def shown(self) -> list[Offer]:
        """Those somebody wants to know about."""
        get, least = self.config.get, int(self.config.get("worth") or 0)
        unwanted = [w for part in str(get("without") or "").split(",") if (w := part.strip().casefold())]
        return [o for o in self.offers if not o.over and get(f"shop_{o.shop}") and (get("extras") or not o.extra) and (o.price >= least or least and not o.worth and o.shop != "other" or not least)
                and not (o.shop == "epic" and o.listed and get("epic_weekly")) and self._good(o) and not any(w in f"{o.title} {o.about}".casefold() for w in unwanted)]

    def rating(self, one: Offer) -> tuple[int, int] | None:
        """How many of a hundred like it on Steam, and how many have said so."""
        said = self.ratings.get(plain(one.title)) or {}
        return (int(said.get("good") or 0), int(said["many"])) if said.get("many") else None

    def _good(self, one: Offer) -> bool:
        """Whether enough people like it, where that matters to somebody. Things for games have no reviews of their own."""
        least, many = int(self.config.get("rating") or 0), int(self.config.get("many") or 0)
        if not least and not many or one.extra:
            return True
        said = self.rating(one)
        return bool(self.config.get("unrated")) if said is None else said[0] >= least and said[1] >= many

    # ── whose it is already ──
    def _library(self, *_) -> None:
        self._owned = None
        self._changed()

    def owned(self, one: Offer) -> str:
        """The store somebody has it from already, as far as the library knows, or nothing. What is in there is every game of
        the stores whose extensions are signed in, installed or not."""
        if one.extra or not self.config.get("own"):
            return ""
        if self._owned is None:
            self._owned = {}
            for game in self.api.library.all():
                self._owned.setdefault(plain(game.name), set()).add(str(game.source or ""))
        there = self._owned.get(plain(one.title)) or set()
        same = next((s for s in there if one.shop != "other" and s.casefold().startswith(one.shop)), "")
        return same or (next(iter(sorted(there)), "") if self.config.get("own_anywhere") else "")

    def has(self, one: Offer) -> bool:
        return one.key in self.had or bool(self.owned(one))

    def unseen(self) -> int:
        return sum(not o.later and o.key not in self.seen and not self.has(o) for o in self.shown())

    def shop_name(self, one: Offer) -> str:
        return SHOPS[one.shop][0] or one.where or tr("free_elsewhere")

    def until(self, one: Offer) -> str:
        """Until when it is, or from when."""
        at, now = one.begins if one.later else one.ends, time.time()
        if not at:
            return tr("free_no_end")
        hours = (at - now) / 3600
        if hours < 48:
            wait = tr("free_hours", n=max(1, round(hours)))
        else:
            wait = tr("free_days", n=round(hours / 24))
        return tr("free_from" if one.later else "free_until", time=wait)

    # ── what can be done ──
    def open(self, one: Offer) -> None:
        """In Playrax's own shop of that store where there is one, and otherwise in the browser."""
        if one.address.startswith(CREDIT + "/open/"):          # an address that only sends on to the shop's
            return self.run_async(where_to, one.address, on_done=self._go, on_error=lambda _why: self._go(one.address))
        self._go(one.address)

    def _go(self, address: str) -> None:
        getattr(self.api.ui, "open_link", self.api.ui.open_url)(address)       # Playrax before 2.51 has the browser alone

    def have(self, one: Offer, yes: bool = True) -> None:
        """Somebody has it, and need not see it any more."""
        if yes:
            self.had[one.key] = self._until(one)
            for key in (f"new.{one.key}", f"ends.{one.key}"):
                self.api.ui.withdraw(key)
        else:
            self.had.pop(one.key, None)
        self._save()
        self._changed()

    def looked_at(self) -> None:
        """The page is open: all of them have been seen."""
        new = [o for o in self.shown() if o.key not in self.seen]
        for one in new:
            self.seen[one.key] = self._until(one)
        if new:
            self.api.ui.withdraw("new")
            self._save()
            self.api.ui.badges_changed()

    def _save(self) -> None:
        self.api.storage.save(KEPT, {"when": self.when, "offers": [o.pack() for o in self.offers], "told": self.told, "seen": self.seen, "had": self.had, "reminded": self.reminded, "ratings": self.ratings})

    def _changed(self) -> None:
        self.news.changed.emit()
        self.api.ui.badges_changed()
        self.api.ui.home_changed()

    # ── where it is seen ──
    def _page(self, parent):
        from .page import FreeGamesPage
        return FreeGamesPage(self, parent)

    def _settings(self, parent):
        from .page import Settings
        return Settings(self, parent)

    def _console(self, _game):
        from .page import groups
        self.looked_at()
        rows = []
        for title, some in groups(self):
            rows.append(ConsoleRow(title, head=True))
            for one in some:
                had, liked = self.has(one), self.rating(one)
                rows.append(ConsoleRow(one.title, hint="  ·  ".join(filter(None, (self.shop_name(one), self.until(one), tr("free_good", n=liked[0]) if liked else ""))), value=tr("free_have") if had else one.worth, icon="gift", dim=had, id=one.key, run=lambda one=one: self.open(one),
                                       more=lambda one=one, had=had: [ConsoleRow(tr("free_get"), icon="external", run=lambda: self.open(one)), ConsoleRow(tr("free_have_not" if had else "free_have"), icon="check", run=lambda: self.have(one, not had))]))
        return ConsolePage(tr("free_title"), rows=rows or [ConsoleRow(tr("free_looking" if self.busy else "free_none"), dim=True)], menu=lambda: [ConsoleRow(tr("free_look"), icon="refresh", run=self.look)])


__all__ = ["FreeGames"]
