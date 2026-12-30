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
thread, and a game HowLongToBeat has never heard of simply has no strip over
its art. Without a connection the pass stops and is picked up another time.
"""

from __future__ import annotations

import time

from playrax.api import Extension, on_gui

from . import hltb
from .strip import TimesStrip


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
#: And how long to leave the site alone after it could not be reached.
RETRY_AFTER = 10 * 60


class HowLongToBeat(Extension):
    """The times, the cache, and the id the user can correct."""

    def activate(self) -> None:
        self.config.declare(SETTINGS)
        self.client = hltb.Client()
        self._times: dict[str, dict] = self.api.storage.load("times.json", {}) or {}
        self._looking: set[str] = set()
        self._sweeping = False
        self._stopped = False
        self._not_before = 0.0          # when the site may be asked again

        # Over the hero, above the Play bar, on the right.
        self.api.ui.region("game.hero", self.strip, id="times", predicate=self.handles)
        if hasattr(self.api.library, "length"):          # Playrax 2.43: suggestions and the backlog go by it
            self.api.library.length(self.hours)
        # And the id it matched, where somebody would go to correct it.
        self.api.ui.region("metadata.ids", self.id_field, id="hltb_id")
        self.api.ui.settings_page("HowLongToBeat", self.settings_page, icon="clock")
        self.api.commands.add("refresh", "Look this game up on HowLongToBeat again",
                              self.refresh_selected)

        self.on("library_loaded", self._library_loaded)
        self.on("game_selected", self._game_opened)

    def deactivate(self) -> None:
        self._stopped = True
        self.api.ui.status("")

    # ── what is known ──
    def key(self, game) -> str:
        return getattr(game, "id", "") or getattr(game, "name", "")

    def record(self, game) -> dict:
        return self._times.get(self.key(game)) or {}

    def times_for(self, game) -> hltb.Times | None:
        """What this game's times are, if they have been looked up."""
        stored = self.record(game).get("times")
        return hltb.Times.from_dict(stored) if stored else None

    def hours(self, game) -> float:
        """How long its story takes, or all of it where it has none."""
        found = self.times_for(game)
        return (found.main or found.main_extra or found.all_styles or 0) / 3600 if found is not None else 0.0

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

    #
    # What is known is only ever changed on the interface thread. The lookups
    # run beside it and hand each answer over as they get it.

    def _library_loaded(self, games) -> None:
        """Look up anything new, one at a time, in the background."""
        if self.config.get("look_up_new"):
            self._sweep([g for g in games if self._needs_lookup(g)])

    def _game_opened(self, game) -> None:
        if game is not None and not self._sweeping and self._needs_lookup(game):
            self._sweep([game], quietly=True)

    def _sweep(self, wanted: list, quietly: bool = False) -> None:
        if self._sweeping or not wanted or time.time() < self._not_before:
            return
        # Claimed up front, so a library reload arriving mid-sweep finds
        # nothing left to do rather than starting a second pass over the same
        # games.
        self._sweeping = True
        self._looking.update(self.key(game) for game in wanted)
        self.run_async(self._look_up_many, wanted, quietly,
                       on_done=self._sweep_finished, on_error=self._sweep_failed)

    def _sweep_finished(self, found: int) -> None:
        self._sweep_over()
        self.log.info("HowLongToBeat: %d games found", found)

    def _sweep_failed(self, exc: BaseException) -> None:
        self._sweep_over()
        self._not_before = time.time() + RETRY_AFTER
        self.log.info("HowLongToBeat lookups stopped: %s", exc)

    def _sweep_over(self) -> None:
        self._sweeping = False
        self._looking.clear()
        self.api.ui.status("")
        self._save()

    def _needs_lookup(self, game) -> bool:
        key = self.key(game)
        if key in self._looking:
            return False
        stored = self.record(game)
        if stored.get("times") or stored.get("manual"):
            return False
        missed = stored.get("missed_at") or 0
        return time.time() - missed > MISS_TTL

    def _look_up_many(self, games, quietly: bool = False) -> int:
        """One at a time, with a pause. It is somebody else's server."""
        found = 0
        for index, game in enumerate(games, start=1):
            if self._stopped:
                break
            if index > 1:
                time.sleep(0.35)
            if not quietly:
                self.api.ui.status(f"Getting play times — {index} of {len(games)}: {game.name}")
            record = self._look_up(game)
            found += "times" in record
            on_gui(self._learned, game, record, index % 10 == 0)
        return found

    def _look_up(self, game) -> dict:
        """What to remember about one game: its times, or that it has none."""
        now = int(time.time())
        best = hltb.best_match(game.name, self.client.search(game.name))
        if best is None:
            return {"missed_at": now}
        return {"times": best.to_dict(), "found_at": now}

    def _learned(self, game, record: dict, save: bool = True) -> None:
        if self._stopped:
            return
        known = self.record(game)
        if known.get("manual") or (known.get("times") and "times" not in record):
            return                      # corrected meanwhile, or better than nothing
        self._times[self.key(game)] = record
        if save:
            self._save()
        if "times" in record:
            # Just this game's row and page, never the whole library.
            self.api.games.updated(game)

    def set_id(self, game, game_id: int) -> None:
        """Use a particular HowLongToBeat game, because the match was wrong."""
        key = self.key(game)
        if not game_id:
            self._times.pop(key, None)
            self._save()
            self.api.games.updated(game)
            self._sweep([game], quietly=True)
            return

        def done(found):
            if found is None:
                self.toast(f"HowLongToBeat has no game {game_id}.", "warning")
                return
            self._times[key] = {"times": found.to_dict(), "found_at": int(time.time()),
                                "manual": True}
            self._save()
            self.api.games.updated(game)

        self.run_async(self.client.by_id, int(game_id), on_done=done, on_error=self._could_not)

    def _could_not(self, exc: Exception) -> None:
        self.toast(str(exc) or "HowLongToBeat would not answer.", "error")

    def refresh_selected(self) -> None:
        game = self.api.library.selected()
        if game is None:
            return

        def found(record: dict) -> None:
            if "times" not in record:
                self.toast(f"HowLongToBeat has no match for {game.name}.", "info")
                return
            self._times[self.key(game)] = record
            self._save()
            self.api.games.updated(game)
            self.toast(f"{game.name} matched “{record['times']['name']}”.", "success")

        self.run_async(self._look_up, game, on_done=found, on_error=self._could_not)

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
                caption = (f"Matched “{found.name}”. Another id here corrects it; clear it to look again."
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
        from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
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
        records = [self.record(game) for game in self.api.library.all()]
        known = sum(1 for v in records if v.get("times"))
        missed = sum(1 for v in records if v and not v.get("times"))
        card.add(label(f"{known} games have times. {missed} were looked up and not found.",
                       "muted", wrap=True))
        row = QHBoxLayout()
        row.addWidget(button("Look everything up again", icon_name="refresh", on_click=self._refresh_all))
        row.addStretch()
        card.body.addLayout(row)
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
        # What is known stays until something better replaces it, and an id put
        # in by hand is the answer to exactly this going wrong.
        self._not_before = 0.0
        self._sweep([g for g in self.api.library.all() if not self.record(g).get("manual")])
