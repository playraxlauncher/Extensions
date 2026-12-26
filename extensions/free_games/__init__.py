"""Free Games: says when a game that costs something is given away, on Steam, Epic, GOG, itch.io and elsewhere."""

from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer, Signal

from playrax.api import Extension, tr
from playrax.api.types import ConsolePage, ConsoleRow

from .offers import SHOPS, Offer, everything

KEPT = "offers.json"
HOURS = (1, 3, 6, 12, 24)
#: After Playrax has started, and after nobody answered, in seconds.
SOON, AGAIN = 20, 900
#: More new ones than this at once are one notice.
FEW = 3
#: How long before one is over somebody is reminded of it, in seconds.
ENDS_SOON = 24 * 3600
SETTINGS = [{"key": key, "type": "bool", "default": usual} for key, usual in (("tell", True), ("remind", False), ("extras", False), *((f"shop_{s}", True) for s in SHOPS))] + [{"key": "hours", "type": "int", "default": 6}, {"key": "worth", "type": "int", "default": 0}]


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
        self.when = float(kept.get("when") or 0)
        self.silent: list[str] = []
        self.busy = False
        self.news = _News()
        self._timer = QTimer(self.news)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.look)
        self.api.ui.sidebar_item(tr("free_title"), self._page, icon="gift", id="free", order=20, badge=lambda: str(self.unseen() or ""))
        self.api.ui.console_page(tr("free_title"), self._console, icon="gift", id="free", order=20)
        self.api.ui.settings_page(tr("free_title"), self._settings, icon="gift", id="free")
        self.api.commands.add("look", tr("free_look"), self.look)
        self.config.on_change(lambda _values, changed: (self._plan(), self._changed()) if changed else None)
        self._plan()

    def deactivate(self) -> None:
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
        self._say(first)
        there, now = {o.key for o in some}, time.time()
        for kept in (self.told, self.seen, self.had, self.reminded):
            for key in [k for k, until in kept.items() if k not in there and until < now]:
                del kept[key]                            # over for good; should it be given away again, that is news
        self._save()
        self._plan(AGAIN if len(self.silent) == 4 else None)
        self._changed()

    def _say(self, first: bool) -> None:
        new = [o for o in self.shown() if not o.later and o.key not in self.told]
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
                if 0 < one.ends - time.time() < ENDS_SOON and one.key not in self.had and one.key not in self.reminded and not one.later:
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
        return [o for o in self.offers if not o.over and get(f"shop_{o.shop}") and (get("extras") or not o.extra) and (o.price >= least or least and not o.worth and o.shop != "other" or not least)]

    def unseen(self) -> int:
        return sum(not o.later and o.key not in self.seen and o.key not in self.had for o in self.shown())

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
        self.api.ui.open_url(one.address)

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
        self.api.storage.save(KEPT, {"when": self.when, "offers": [o.pack() for o in self.offers], "told": self.told, "seen": self.seen, "had": self.had, "reminded": self.reminded})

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
                had = one.key in self.had
                rows.append(ConsoleRow(one.title, hint=f"{self.shop_name(one)}  ·  {self.until(one)}", value=tr("free_have") if had else one.worth, icon="gift", dim=had, id=one.key, run=lambda one=one: self.open(one),
                                       more=lambda one=one, had=had: [ConsoleRow(tr("free_get"), icon="external", run=lambda: self.open(one)), ConsoleRow(tr("free_have_not" if had else "free_have"), icon="check", run=lambda: self.have(one, not had))]))
        return ConsolePage(tr("free_title"), rows=rows or [ConsoleRow(tr("free_looking" if self.busy else "free_none"), dim=True)], menu=lambda: [ConsoleRow(tr("free_look"), icon="refresh", run=self.look)])


__all__ = ["FreeGames"]
