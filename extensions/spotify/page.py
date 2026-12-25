"""Spotify's page in Settings: how the connection stands, and what can be done about it."""

from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import Card, FlowLayout, ToggleRow, button, label


class SpotifySettings(QWidget):
    def __init__(self, extension, parent=None):
        super().__init__(parent)
        self.ext, self.source = extension, extension.source
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(14)
        self.card = Card()
        self.state = label("", size=12.5, bold=True)
        self.card.add(self.state)
        self.about = label("", "muted", wrap=True, size=9.5)
        self.card.add(self.about)
        self.row = FlowLayout(h_spacing=8, v_spacing=8)
        self.card.body.addLayout(self.row)
        lay.addWidget(self.card)
        card = Card()
        toggle = ToggleRow(tr("spotify_with_playrax"), tr("spotify_with_playrax_hint"), bool(extension.config.get("with_playrax")))
        toggle.toggled.connect(lambda on: extension.config.set("with_playrax", bool(on)))
        card.add(toggle)
        lay.addWidget(card)
        lay.addStretch()
        self._was = None
        self.source.stocked.connect(self.refresh)
        self.source.looked_at()
        self.refresh()

    def refresh(self) -> None:
        source, ext = self.source, self.ext
        ways = [(words, run) for words, _icon, run in source.ways()] if not source.ready else []
        if source.running:
            ways += [(tr("spotify_show"), ext.show), (tr("spotify_quit"), ext.quit)]
        if ext.put and not ext.working:
            ways.append((tr("spotify_disconnect"), ext.disconnect))
        now = (source.ready, source.waiting, tuple(w[0] for w in ways))
        if now == self._was:
            return
        self._was = now
        self.state.setText(tr("spotify_connected" if source.ready else "spotify_not_connected"))
        self.about.setText(tr("spotify_connected_text") if source.ready else source.waiting)
        self.row.clear()
        for i, (words, run) in enumerate(ways):
            self.row.addWidget(button(words, "primary" if not i and not source.ready else None, on_click=lambda _=False, run=run: run()))


__all__ = ["SpotifySettings"]
