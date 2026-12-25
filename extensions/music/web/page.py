"""A service's page in Settings: who is signed in, what that is good for, and the way in and out."""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import Card, button, confirm, label


class WebSettings(QWidget):
    def __init__(self, source, parent=None):
        super().__init__(parent)
        self.source = source
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(20, 14, 20, 14)
        self.lay.setSpacing(14)
        card = Card()
        self.state = label("", size=12.5, bold=True)
        card.add(self.state)
        self.about = label("", "muted", wrap=True, size=9.5)
        card.add(self.about)
        row = QHBoxLayout()
        self.go = button(tr("music_sign_in"), "primary", icon_name="user", on_click=source.show)
        self.page = button(tr("music_open_page", name=source.name), icon_name="external", on_click=source.show)
        self.out = button(tr("music_sign_out"), on_click=self._out)
        for one in (self.go, self.page, self.out):
            row.addWidget(one)
        row.addStretch()
        card.body.addLayout(row)
        self.lay.addWidget(card)
        self.more()
        self.lay.addStretch()
        source.stocked.connect(self.refresh)
        self.refresh()

    def more(self) -> None:
        """What else a service has to set."""

    def refresh(self) -> None:
        source = self.source
        self.state.setText(source.state[0])
        self.about.setText(source.waiting)
        self.go.setVisible(not source.signed_in)
        self.page.setVisible(source.signed_in)
        self.out.setVisible(source.signed_in)

    def _out(self) -> None:
        if confirm(self, tr("music_sign_out"), tr("music_sign_out_text", name=self.source.name), ok_text=tr("music_sign_out")):
            self.source.sign_out()


__all__ = ["WebSettings"]
