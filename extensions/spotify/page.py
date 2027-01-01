"""Spotify's page in Settings: which way it plays, how that stands, and what can be done about it."""

from __future__ import annotations

import os
from PySide6.QtWidgets import QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import Card, FlowLayout, Segmented, ToggleRow, button, discard, label

from .choose import Needs


class SpotifySettings(QWidget):
    def __init__(self, extension, parent=None):
        super().__init__(parent)
        self.ext = extension
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(20, 14, 20, 14)
        self.lay.setSpacing(14)
        card = Card()
        card.add(label(tr("spotify_ways"), bold=True))
        self.ways = Segmented([("web", tr("spotify_way_web")), ("program", tr("spotify_way_program"))])
        card.add(self.ways)
        self.said = label("", "muted", wrap=True, size=9.2)
        card.add(self.said)
        self.lay.addWidget(card)
        self.part: QWidget | None = None
        self.lay.addStretch()
        self.ways.changed.connect(self._choose)
        self._show()

    def _choose(self, way: str) -> None:
        self.ext.go_through(way)
        self._show()

    def _show(self) -> None:
        way = self.ext.through
        self.ways.set_value(way)
        self.said.setText(tr(f"spotify_way_{way}_text"))
        old, self.part = self.part, Web(self.ext.source) if way == "web" else Program(self.ext)
        if old is not None:
            self.lay.removeWidget(old)
            discard(old)
        self.part.layout().setContentsMargins(0, 0, 0, 0)
        self.lay.insertWidget(1, self.part)


def Web(source) -> QWidget:                                      # noqa: N802 – it stands for a class
    """The part every service with a web player has."""
    from . import music
    return music.Web.settings(source)


class Program(QWidget):
    """How the connection to Spotify's program stands."""

    def __init__(self, extension, parent=None):
        super().__init__(parent)
        self.ext, self.source = extension, extension.source
        lay = QVBoxLayout(self)
        lay.setSpacing(14)
        self.card = Card()
        self.state = label("", size=12.5, bold=True)
        self.card.add(self.state)
        self.about = label("", "muted", wrap=True, size=9.5)
        self.card.add(self.about)
        self.needs = Needs(extension)
        self.card.add(self.needs)
        self.row = FlowLayout(h_spacing=8, v_spacing=8)
        self.card.body.addLayout(self.row)
        lay.addWidget(self.card)
        card = Card()
        toggle = ToggleRow(tr("spotify_with_playrax"), tr("spotify_with_playrax_hint") if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") else "", bool(extension.config.get("with_playrax")))
        toggle.toggled.connect(lambda on: extension.config.set("with_playrax", bool(on)))
        card.add(toggle)
        lay.addWidget(card)
        self._was = None
        self.source.stocked.connect(self.refresh)
        self.source.looked_at()
        self.refresh()

    def refresh(self) -> None:
        source, ext = self.source, self.ext
        if ext.source is not source:                             # it was changed to the other way in the meantime
            return
        ways = [(words, run) for words, _icon, run in source.ways()] if not source.ready else []
        if source.running:
            ways += [(tr("spotify_show"), ext.show), (tr("spotify_quit"), ext.quit)]
        if ext.put and not ext.working:
            ways.append((tr("spotify_disconnect"), ext.disconnect))
        now = (source.ready, source.waiting, tuple(w[0] for w in ways))
        if now == self._was:
            return
        self._was = now
        self.needs.setVisible(not source.ready)
        self.needs.look()
        self.state.setText(tr("spotify_connected" if source.ready else "spotify_not_connected"))
        self.about.setText(tr("spotify_connected_text") if source.ready else source.waiting)
        self.row.clear()
        for i, (words, run) in enumerate(ways):
            self.row.addWidget(button(words, "primary" if not i and not source.ready else None, on_click=lambda _=False, run=run: run()))


__all__ = ["Program", "SpotifySettings"]
