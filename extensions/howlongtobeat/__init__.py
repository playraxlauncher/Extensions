"""HowLongToBeat: how long each game in the library takes.

Three figures over a game's key art, just above the Play button — the main
story, the main story with the side things, and everything. The small button on
the end opens the game's page on HowLongToBeat.

Every game is looked up once and kept. A game's length does not change, so a
library of eighty is eighty requests the first time and none after; a game
added later is looked up when it appears. The match is on the title, which
means it is sometimes wrong, so the id it settled on is in **Edit metadata**
next to the Steam and IGDB ones and can be corrected there.

Nothing here blocks anything. Looking a game up happens off the interface
thread, failures are logged rather than shown, and a game HowLongToBeat has
never heard of simply has no strip over its art.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QObject, Signal

from playrax.api import Extension

from . import hltb
from .strip import TimesStrip


class _Bridge(QObject):
    """Carries news from the lookup thread back to the interface thread.

    The sweep runs off the interface thread and has two things to say while
    it works — what it is doing, and that one game now has times. Neither may
    touch a widget from a worker, so both go through a signal, which Qt
    queues onto the right thread for us.
    """

    said = Signal(str)
    found = Signal(object)

SETTINGS = [
    {"key": "enabled", "type": "bool", "default": True,
     "title": "Show times over a game's artwork",
     "hint": "The strip above the Play button. Off keeps the times and the ids, and "
             "stops drawing them."},
    {"key": "show_main", "type": "bool", "default": True, "title": "Main story"},
    {"key": "show_extra", "type": "bool", "default": True, "title": "Main + extras"},
    {"key": "show_completionist", "type": "bool", "default": True, "title": "Completionist"},
    {"key": "look_up_new", "type": "bool", "default": True,
     "title": "Look up games as they are added",
     "hint": "Otherwise only games you open are looked up."},
]

#: How long a lookup that found nothing is believed before trying again. A game
#: that is not on HowLongToBeat today may be next month, but asking on every
#: start-up for the rest of time is somebody else's bandwidth.
MISS_TTL = 30 * 24 * 60 * 60


class HowLongToBeat(Extension):
    """The times, the cache, and the id the user can correct."""

    def activate(self) -> None:
        self.config.declare(SETTINGS)
        self.client = hltb.Client()
        self._times: dict[str, dict] = self.api.storage.load("times.json", {}) or {}
        self._looking: set[str] = set()
        self._sweeping = False
        self._bridge = _Bridge()
        self._bridge.said.connect(self.api.ui.status)
        self._bridge.found.connect(self.api.games.updated)

        # Over the hero, above the Play bar, on the right.
        self.api.ui.region("game.hero", self.strip, id="times", predicate=self.handles)
        # And the id it matched, where somebody would go to correct it.
        self.api.ui.region("metadata.ids", self.id_field, id="hltb_id")
        self.api.ui.settings_page("HowLongToBeat", self.settings_page, icon="clock")
        self.api.commands.add("refresh", "Look this game up on HowLongToBeat again",
                              self.refresh_selected)

        if self.config.get("look_up_new"):
            self.on("library_loaded", self._library_loaded)

    def deactivate(self) -> None:
        self._sweeping = False
        self.api.ui.status("")
        self._save()

    # ── what is known ──
    def key(self, game) -> str:
        return getattr(game, "id", "") or getattr(game, "name", "")

    def record(self, game) -> dict:
        return self._times.get(self.key(game)) or {}

    def times_for(self, game) -> hltb.Times | None:
        """What this game's times are, if they have been looked up."""
        stored = self.record(game).get("times")
        return hltb.Times.from_dict(stored) if stored else None

    def handles(self, game) -> bool:
        """Only draw over art for a game we actually have figures for."""
        if not self.config.get("enabled"):
            return False
        found = self.times_for(game)
        return bool(found and found.any)

    # ── looking a game up ──
    #
    # The sweep must not touch the library. api.games.changed() rebuilds it,
    # which re-emits library_loaded, which starts another sweep — and with
    # fifty games in flight that is a full library reload every third of a
    # second, which starves artwork loading and makes the page thrash. So a
    # game that is found redraws only itself, and only one sweep runs at once.

    def _library_loaded(self, games) -> None:
        """Look up anything new, one at a time, in the background."""
        if self._sweeping:
            return
        wanted = [g for g in games if self._needs_lookup(g)]
        if not wanted:
            return
        # Claimed up front, so a library reload arriving mid-sweep finds
        # nothing left to do rather than starting a second pass over the same
        # games.
        self._sweeping = True
        for game in wanted:
            self._looking.add(self.key(game))
        self.api.ui.status(f"Getting play times for {len(wanted)} games")
        self.run_async(self._look_up_many, wanted,
                       on_done=self._sweep_finished,
                       on_error=self._sweep_failed)

    def _sweep_finished(self, found: int) -> None:
        self._sweeping = False
        self._looking.clear()
        self.api.ui.status("")
        self.log.info("HowLongToBeat: %d games looked up", found)

    def _sweep_failed(self, exc: BaseException) -> None:
        self._sweeping = False
        self._looking.clear()
        self.api.ui.status("")
        self.log.info("HowLongToBeat lookups stopped: %s", exc)

    def _needs_lookup(self, game) -> bool:
        key = self.key(game)
        if key in self._looking:
            return False
        stored = self.record(game)
        if stored.get("times") or stored.get("manual"):
            return False
        missed = stored.get("missed_at") or 0
        return time.time() - missed > MISS_TTL

    def _look_up_many(self, games, progress=None) -> int:
        """One at a time, with a pause. It is somebody else's server."""
        found = 0
        total = len(games)
        for index, game in enumerate(games, start=1):
            self._say(f"Getting play times — {index} of {total}", game.name)
            if self._look_up(game):
                found += 1
                # Just this game's row and page, never the whole library.
                self._bridge.found.emit(game)
            if index % 10 == 0:
                self._save()
            time.sleep(0.35)
        self._save()
        return found

    def _look_up(self, game) -> bool:
        """One game, by title. Returns whether anything was found.

        A game that fails takes only itself down: the sweep is fifty of these
        and one bad answer should not end it.
        """
        key = self.key(game)
        try:
            results = self.client.search(game.name)
            best = hltb.best_match(game.name, results)
        except Exception as exc:                        # noqa: BLE001 - one game
            self.log.info("HowLongToBeat failed on %r: %s", game.name, exc)
            return False
        if best is None:
            self._times.setdefault(key, {})["missed_at"] = int(time.time())
            return False
        self._times[key] = {"times": best.to_dict(), "found_at": int(time.time())}
        self.log.info("%s: %s / %s / %s", game.name, hltb.hours(best.main),
                      hltb.hours(best.main_extra), hltb.hours(best.completionist))
        return True

    def _say(self, text: str, name: str = "") -> None:
        """Say what the sweep is doing, from the thread doing it."""
        self._bridge.said.emit(f"{text}: {name}" if name else text)

    def set_id(self, game, game_id: int) -> None:
        """Use a particular HowLongToBeat game, because the match was wrong."""
        key = self.key(game)
        if not game_id:
            self._times.pop(key, None)
            self._save()
            self.api.games.updated(game)
            return

        def work():
            return self.client.by_id(int(game_id))

        def done(found):
            if found is None:
                self.toast(f"HowLongToBeat has no game {game_id}.", "warning")
                return
            self._times[key] = {"times": found.to_dict(), "found_at": int(time.time()),
                                "manual": True}
            self._save()
            self.api.games.updated(game)
            self.toast(f"{game.name}: {found.name}", "success")

        self.run_async(work, on_done=done,
                       on_error=lambda exc: self.toast(f"Could not look that up: {exc}", "error"))

    def refresh_selected(self) -> None:
        game = self.api.library.selected()
        if game is None:
            return
        self._times.pop(self.key(game), None)

        def work():
            self._look_up(game)
            self._save()

        self.run_async(work, on_done=lambda _: self.api.games.updated(game))
        self.toast(f"Looking {game.name} up again.", "info")

    def _save(self) -> None:
        self.api.storage.save("times.json", self._times)

    # ── what it draws ──
    def strip(self, game, parent):
        """The three figures, over the hero and above the Play bar."""
        found = self.times_for(game)
        widget = TimesStrip(parent)
        if found is None:
            return widget
        fields = []
        if self.config.get("show_main"):
            fields.append(("Main story", hltb.hours(found.main)))
        if self.config.get("show_extra"):
            fields.append(("Main + extras", hltb.hours(found.main_extra)))
        if self.config.get("show_completionist"):
            fields.append(("Completionist", hltb.hours(found.completionist)))
        widget.set_times(fields, found.url)
        widget.opened.connect(lambda: self.api.ui.open_url(found.url))
        return widget

    def id_field(self, game, parent):
        """The id it matched, in Edit metadata, so a wrong match can be fixed."""
        from PySide6.QtWidgets import QLineEdit, QWidget
        from playrax.api.ui import field, label

        found = self.times_for(game)
        extension = self

        class IdField(QWidget):
            def __init__(self, parent=None):
                super().__init__(parent)
                from PySide6.QtWidgets import QVBoxLayout
                box = QVBoxLayout(self)
                box.setContentsMargins(0, 0, 0, 0)
                box.setSpacing(4)
                self.edit = QLineEdit()
                self.edit.setPlaceholderText("e.g. 18962")
                self.edit.setText(str(found.game_id) if found else "")
                box.addWidget(field("HowLongToBeat id", self.edit))
                caption = (f"Matched “{found.name}”. Clear it to look again."
                           if found else "Nothing matched. Put an id here to say which game.")
                box.addWidget(label(caption, "faint", size=8, wrap=True))
                self._was = self.edit.text().strip()

            def save(self) -> None:
                """Called when the dialog is saved."""
                now = self.edit.text().strip()
                if now == self._was:
                    return
                extension.set_id(game, int(now) if now.isdigit() else 0)

        return IdField(parent)

    # ── its settings page ──
    def settings_page(self, parent):
        from PySide6.QtWidgets import QVBoxLayout, QWidget
        from playrax.api.ui import Card, ToggleRow, button, label

        widget = QWidget(parent)
        lay = QVBoxLayout(widget)
        lay.setContentsMargins(26, 8, 26, 26)
        lay.setSpacing(12)
        lay.addWidget(label("HowLongToBeat", "title"))
        lay.addWidget(label(
            "How long each game takes, over its artwork and above the Play button. Every game "
            "is looked up once by its title and kept — a game's length does not change — so "
            "this is quiet after the first pass.", "muted", wrap=True))
        lay.addWidget(label(
            "Matching on a title is sometimes wrong. Each game's Edit metadata has the id it "
            "settled on, next to the Steam and IGDB ones, and correcting it there looks the "
            "right game up.", "faint", wrap=True, size=8))

        card = Card()
        for item in SETTINGS:
            row = ToggleRow(item["title"], item.get("hint", ""), bool(self.config.get(item["key"])))
            row.toggled.connect(lambda value, key=item["key"]: self._setting_changed(key, value))
            card.add(row)
        lay.addWidget(card)

        card = Card()
        known = sum(1 for v in self._times.values() if v.get("times"))
        missed = sum(1 for v in self._times.values() if not v.get("times"))
        card.add(label(f"{known} games have times. {missed} were looked up and not found.",
                       "muted", wrap=True))
        card.add(button("Look everything up again", "ghost", icon_name="refresh",
                        on_click=self._refresh_all))
        lay.addWidget(card)
        lay.addStretch()
        return widget

    def _setting_changed(self, key: str, value) -> None:
        self.config.set(key, bool(value))
        # Only the game on screen has a strip drawn, so only it needs redrawing.
        # Rebuilding the whole library for a checkbox is how the artwork
        # started thrashing in the first place.
        selected = self.api.library.selected()
        if selected is not None:
            self.api.games.updated(selected)

    def _refresh_all(self) -> None:
        if self._sweeping:
            self.toast("Already looking games up.", "info")
            return
        self._times.clear()
        self._looking.clear()
        self._save()
        self.toast("Looking every game up again.", "info")
        self._library_loaded(self.api.library.all())
