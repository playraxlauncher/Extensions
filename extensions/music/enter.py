"""Signing in to one service, as a question over whatever is there: what its page in Settings has, and nothing round it."""

from __future__ import annotations

from PySide6.QtCore import QTimer

from playrax.api import tr
from playrax.api.ui import PlayraxDialog, ScrollArea


class Enter(PlayraxDialog):
    INSIDE = True

    def __init__(self, source, parent=None):
        super().__init__(source.name, parent, size=(600, 460), subtitle=source.about)
        self.source = source
        area = ScrollArea()
        area.setWidgetResizable(True)
        page = source.settings(area)
        page.layout().setContentsMargins(0, 0, 8, 0)
        area.setWidget(page)
        self.body.addWidget(area, 1)
        self.add_footer_button(tr("dlg_close"), on_click=self.reject)
        self._before = source.who_is
        source.stocked.connect(self._look)

    def _look(self) -> None:
        if self.source.who_is and not self._before:
            self._before = self.source.who_is
            QTimer.singleShot(700, self, self.accept)             # so that it is seen that it worked


__all__ = ["Enter"]
