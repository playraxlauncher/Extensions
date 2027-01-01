"""Signing in to one service as a question over whatever is there. It closes by itself once somebody is in."""

from __future__ import annotations

from PySide6.QtCore import QTimer

from playrax.api.ui import PlayraxDialog


class Enter(PlayraxDialog):
    INSIDE = STAYS = True

    def __init__(self, account, parent=None):
        super().__init__(account.name, parent, size=(560, 660), footer=False)
        self.account = account
        self.body.setContentsMargins(0, 0, 0, 0)
        front = account.front(self)
        if front is not None:
            self.body.addWidget(front, 1)
        account.changed.connect(self._look)

    def _look(self) -> None:
        if self.account.on and self.account.how not in ("none", "starting", "getting"):
            QTimer.singleShot(500, self, self.accept)


__all__ = ["Enter"]
