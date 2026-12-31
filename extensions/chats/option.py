"""A row of a list of places to sign in or up at, the same for every service."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QVBoxLayout, QWidget

from playrax.api.ui import label, theme


class Option(QWidget):
    """One of a list to pick from, such as a network or a server: its name, what is there, and a thin line under it.

    ``words`` is all of that in small letters, to narrow a list down by."""

    clicked = Signal()

    def __init__(self, name: str, what: str, note: str = "", parent=None):
        super().__init__(parent)
        self.words = f"{name} {what} {note}".casefold()
        self._over = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName(f"{name}. {what}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 9)
        lay.setSpacing(1)
        lay.addWidget(label(name, size=10.8, bold=True))
        lay.addWidget(label("  ·  ".join(filter(None, [what, note])), "muted", wrap=True, size=9.2))

    def paintEvent(self, _e) -> None:                       # noqa: N802 – Qt
        p, t = QPainter(self), theme()
        if self._over or self.hasFocus():
            p.fillRect(self.rect(), t.c("text", 0.05))
        p.fillRect(0, self.height() - 1, self.width(), 1, t.c("text", 0.09))

    def enterEvent(self, _e) -> None:                       # noqa: N802
        self._over = True
        self.update()

    def leaveEvent(self, _e) -> None:                       # noqa: N802
        self._over = False
        self.update()

    def mouseReleaseEvent(self, e) -> None:                 # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def keyPressEvent(self, e) -> None:                     # noqa: N802
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
        else:
            super().keyPressEvent(e)


__all__ = ["Option"]
