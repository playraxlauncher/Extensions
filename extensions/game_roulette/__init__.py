"""Game Roulette: a toolbar dice that picks a random game from the visible list."""

from __future__ import annotations

import random

from PySide6.QtWidgets import QVBoxLayout, QWidget

from playrax.api import Extension, tr
from playrax.api.ui import Card, ToggleRow, label

SETTINGS = [
    {"key": "only_installed", "type": "bool", "default": True,
     "title": tr("roulette_installed"), "hint": tr("roulette_installed_hint")},
    {"key": "prefer_unplayed", "type": "bool", "default": True,
     "title": tr("roulette_unplayed"), "hint": tr("roulette_unplayed_hint")},
    {"key": "avoid_repeats", "type": "bool", "default": True,
     "title": tr("roulette_repeats")},
    {"key": "skip_running", "type": "bool", "default": True,
     "title": tr("roulette_running")},
    {"key": "launch", "type": "bool", "default": False,
     "title": tr("roulette_start"), "hint": tr("roulette_start_hint")},
]


class GameRoulette(Extension):
    """A dice in the toolbar. Everything it remembers, it remembers on itself."""

    def activate(self) -> None:
        self.recent: list[str] = []
        self.config.declare(SETTINGS)
        self.api.ui.toolbar_button("dice", tr("roulette_pick"), self.roll, id="roll")
        self.api.ui.settings_page(tr("roulette_title"), self.page, icon="dice")
        self.api.commands.add("roll", tr("roulette_pick"), self.roll, shortcut="Ctrl+Shift+R",
                              description=tr("roulette_pick_about"))

    # ── the dice ──
    def weight(self, game) -> float:
        """Games with little play time get picked more often (when that is on)."""
        if not self.config.get("prefer_unplayed"):
            return 1.0
        minutes = self.api.library.playtime(game) / 60.0
        return 1.0 / (1.0 + minutes / 120.0)

    def roll(self) -> None:
        games = list(self.api.library.visible())
        here = getattr(self.api.library, "is_here", None)
        if self.config.get("only_installed") and here is not None:
            games = [g for g in games if here(g)]
        if self.config.get("skip_running"):
            games = [g for g in games if not self.api.process.is_running(g)]
        if self.config.get("avoid_repeats") and len(games) > 3:
            games = [g for g in games if g.id not in self.recent] or games
        if not games:
            self.toast(tr("roulette_none"), "warning")
            return
        chosen = random.choices(games, weights=[self.weight(g) for g in games], k=1)[0]
        self.recent.append(chosen.id)
        del self.recent[:-5]
        self.api.ui.select_game(chosen)
        if self.config.get("launch"):
            self.api.process.play(chosen)
        else:
            self.toast(chosen.name, "success")

    # ── its page ──
    def page(self, parent) -> QWidget:
        """Its own page, rather than the one Playrax would build from SETTINGS.

        There is nothing wrong with the built one – this is here to show that
        an extension can always draw its own instead.
        """
        widget = QWidget(parent)
        lay = QVBoxLayout(widget)
        lay.setContentsMargins(26, 8, 26, 26)
        lay.setSpacing(12)
        lay.addWidget(label(tr("roulette_title"), "title"))
        lay.addWidget(label(tr("roulette_about"), "muted", wrap=True))
        card = Card()
        for field in SETTINGS:
            row = ToggleRow(field["title"], field.get("hint", ""), bool(self.config.get(field["key"])))
            row.toggled.connect(lambda value, key=field["key"]: self.config.set(key, bool(value)))
            card.add(row)
        lay.addWidget(card)
        lay.addStretch()
        return widget
