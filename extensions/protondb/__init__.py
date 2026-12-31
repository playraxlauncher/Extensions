"""ProtonDB: how well each Windows game runs on Linux, by the people who play it there. https://www.protondb.com

A small medal over a game's art says it, and a press on it says the rest. What
was looked up is kept, and asked for again only when it is as old as somebody
chose, or when they press the button for it. One small file is fetched for
each game, by its number on Steam, one after the other.
"""

from __future__ import annotations

import time

from playrax.api import Extension, LibraryFilter, on_gui, tr

from .ratings import ORDER, TIERS, Unknown, Unreachable, fetch, words

KEPT, FOUND = "ratings.json", "numbers.json"
#: Between two questions, in seconds. It is somebody else's server.
PAUSE = 0.4
#: One nobody has written about yet is asked for again after this many days, and all are left alone for this long after ProtonDB did not answer.
NOBODY, SULKS = 14, 900.0
DAYS = (3, 7, 14, 30, 90, 0)
SETTINGS = [{"key": "show", "type": "bool", "default": True}, {"key": "native", "type": "bool", "default": True}, {"key": "days", "type": "int", "default": 14}, {"key": "tell", "type": "bool", "default": False},
            {"key": "leave_out", "type": "str", "default": "none"}]
#: Which borked games are not shown: none of them, those that are not installed, or all.
LEAVES = ("none", "install", "all")


class ProtonDB(Extension):
    def activate(self) -> None:
        self.config.declare(SETTINGS)
        kept = self.api.storage.load(KEPT, {})
        #: By the number on Steam: what ProtonDB says and when that was, or only when, for one nobody has written about.
        self.known: dict[str, dict] = {str(k): v for k, v in kept.items() if isinstance(v, dict)} if isinstance(kept, dict) else {}
        #: Games from elsewhere that were looked for on Steam by their name: the number, or nothing, and when that was.
        found = self.api.storage.load(FOUND, {})
        self.found: dict[str, dict] = {str(k): v for k, v in found.items() if isinstance(v, dict)} if isinstance(found, dict) else {}
        self._busy = self._stopped = False
        self._waiting: dict[str, object] = {}            # games that were asked for while others were being looked up
        self._not_before = 0.0
        self.api.ui.region("game.hero", self._badge, id="rating", order=10, predicate=self.handles)
        self.api.ui.settings_page("ProtonDB", self._settings, icon="shield", id="protondb")
        self.api.ui.console_page("ProtonDB", self._console, icon="shield", games=True, predicate=lambda game: self.rating(game) is not None, value=lambda game: words((self.rating(game) or {}).get("tier", "")), id="protondb")
        for i, tier in enumerate(TIERS):
            self.api.library.filter(LibraryFilter(f"protondb_{tier}", f"ProtonDB: {words(tier)}", lambda game, tier=tier: (self.rating(game) or {}).get("tier") == tier, i))
        if hasattr(self.api.library, "leave_out"):       # since Playrax 2.50
            self.api.library.leave_out(self.leaves_out, id="borked")
        self.api.commands.add("refresh", tr("protondb_again_one"), lambda: self.look_up([g for g in [self.api.library.selected()] if g is not None], anyway=True))
        self.on("app_started", lambda: self.look_up(self.api.library.all()))         # also right after it was installed
        self.on("library_loaded", lambda games: self.look_up(games))
        self.on("game_added", lambda game: self.look_up([game]))
        self.on("game_selected", lambda game: self.look_up([game]) if game is not None else None)

    def deactivate(self) -> None:
        self._stopped = True
        self.api.ui.status("")

    # ── what is known ──
    def number(self, game) -> str:
        """A game's number on Steam, also of one from elsewhere that Playrax or this extension has found there."""
        return str(self.api.metadata.steam_appid(game) or "") or str((self.found.get(self._name(game)) or {}).get("number") or "")

    @staticmethod
    def _name(game) -> str:
        return " ".join(str(game.name).casefold().split())

    def nameless(self, game) -> bool:
        """One without a number that nobody has looked for on Steam yet, or not for a long time."""
        if self.number(game) or not self._name(game) or getattr(game, "source", "") == "steam":
            return False
        said = self.found.get(self._name(game))
        return said is None or time.time() - float(said.get("when") or 0) > 86400        # Steam may just not have answered

    def rating(self, game) -> dict | None:
        said = self.known.get(self.number(game)) or {}
        return said if said.get("tier") in TIERS else None

    def leaves_out(self, game) -> bool:
        """Whether a game is not shown because it does not run. One that is made for Linux runs whatever ProtonDB says, and a favourite stays."""
        how = self.config.get("leave_out")
        if how not in ("install", "all") or getattr(game, "platform", "") == "linux" or (self.rating(game) or {}).get("tier") != "borked" or self.api.library.is_favorite(game):
            return False
        return how == "all" or not self.api.library.is_here(game)

    def left_out(self) -> int:
        return sum(self.leaves_out(g) for g in self.api.library.all())

    def handles(self, game) -> bool:
        return bool(self.config.get("show")) and self.concerns(game) and self.rating(game) is not None

    def concerns(self, game) -> bool:
        """Whether Proton has anything to do with it. A game made for Linux only counts where somebody wants to know all the same."""
        return bool(self.number(game)) and self._wanted(game)

    def _wanted(self, game) -> bool:
        return getattr(game, "platform", "") != "linux" or bool(self.config.get("native"))

    def old(self, number: str) -> bool:
        said = self.known.get(number)
        if said is None:
            return True
        days = int(self.config.get("days") or 0) if said.get("tier") else NOBODY
        return days > 0 and time.time() - float(said.get("when") or 0) > days * 86400

    # ── asking ──
    def look_up(self, games, *, anyway: bool = False, done=None) -> bool:
        """Those that are not known, or not any more. One pass at a time: what comes in between has its turn after it."""
        wanted: dict[str, object] = {}
        for g in games:
            if not self._wanted(g):
                continue
            number = self.number(g)
            if number and (anyway or self.old(number)):
                wanted.setdefault(number, g)
            elif not number and self._name(g) and getattr(g, "source", "") != "steam" and (anyway or self.nameless(g)):
                wanted.setdefault(f"name {self._name(g)}", g)
        if not wanted:
            return False
        if self._busy:
            self._waiting.update({g.id: g for g in wanted.values()})
            return False
        if not anyway and time.monotonic() < self._not_before:
            return False
        self._busy = True
        many = len(wanted)

        def work() -> int:
            found = 0
            for i, (number, game) in enumerate(wanted.items(), 1):
                if self._stopped:
                    break
                if i > 1:
                    time.sleep(PAUSE)
                if many > 3:
                    self.api.ui.status(tr("protondb_looking", n=i, of=many, game=game.name))
                if number.startswith("name "):           # from another store: which one it is on Steam
                    name, number = number[5:], self.api.metadata.search_steam(game.name)
                    on_gui(self._named, name, number)
                    if not number or not self.old(number) and not anyway:
                        on_gui(self._learned, number, game, None, False)
                        continue
                try:
                    said = {**fetch(number), "when": int(time.time())}
                    found += 1
                except Unknown:
                    said = {"when": int(time.time())}
                on_gui(self._learned, number, game, said, i % 10 == 0)
            return found

        def over(found: int = 0, exc: Exception | None = None) -> None:
            self._busy = False
            self.api.ui.status("")
            self._save()
            if exc is not None:
                self._not_before = time.monotonic() + SULKS
                self.log.info("ProtonDB: %s", exc)
            if done is not None:
                done(found, exc)
            if exc is None and self._waiting and not self._stopped:
                some, self._waiting = list(self._waiting.values()), {}
                self.look_up(some)
        self.run_async(work, on_done=over, on_error=lambda exc: over(0, exc))
        return True

    def _named(self, name: str, number: str) -> None:
        self.found[name] = {"number": number, "when": int(time.time())}

    def _learned(self, number: str, game, said: dict | None, save: bool) -> None:
        if self._stopped:
            return
        if said is None:                                 # it is another one of a game that is known
            if number:
                self.api.games.updated(game)
            return
        before, self.known[number] = self.known.get(number) or {}, said
        if save:
            self._save()
        if {k: v for k, v in before.items() if k != "when"} != {k: v for k, v in said.items() if k != "when"}:
            self.api.games.updated(game)                 # only its own row and page
            if self.config.get("leave_out") in ("install", "all") and "borked" in (before.get("tier"), said.get("tier")):
                self.api.library.redraw()                # it comes, or it goes
        if self.config.get("tell") and before.get("tier") in TIERS and said.get("tier") in TIERS and before["tier"] != said["tier"]:
            better = ORDER[said["tier"]] > ORDER[before["tier"]]
            self.api.ui.notify(tr("protondb_better" if better else "protondb_worse", game=game.name), f"{words(before['tier'])} → {words(said['tier'])}", key=f"changed.{number}")

    def _save(self) -> None:
        self.api.storage.save(KEPT, self.known)
        self.api.storage.save(FOUND, self.found)

    def redraw(self) -> None:
        game = self.api.library.selected()
        if game is not None:
            self.api.games.updated(game)

    def address(self, game) -> str:
        return f"https://www.protondb.com/app/{self.number(game)}"

    # ── what is shown ──
    def _badge(self, game, parent):
        from .badge import Badge
        return Badge(self, game, parent)

    def _settings(self, parent):
        from .page import Settings
        return Settings(self, parent)

    def _console(self, game):
        from playrax.api.types import ConsolePage, ConsoleRow

        from .ratings import told
        said = self.rating(game) or {}
        rows = [ConsoleRow(name, value=value, icon=sign, id=name) for name, value, sign in told(said)]
        return ConsolePage(game.name, note="ProtonDB", rows=[*rows, ConsoleRow(tr("protondb_open"), icon="external", run=lambda: self.api.ui.open_url(self.address(game)), id="open")])


__all__ = ["ProtonDB", "Unreachable"]
