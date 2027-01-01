"""What somebody signs in to a service with: a card in the middle with its sign, what it wants to know, and one thing to press. Every service has the same."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QSizePolicy, QVBoxLayout, QWidget

from playrax.api import theme, tr
from playrax.api.ui import ScrollArea, Spinner, button, discard, label

WIDE = 430
TALL = 40


class _Card(QWidget):
    """The card itself, with a breath of the service's colour at the top."""

    def __init__(self, colour: str):
        super().__init__()
        self.colour = colour

    def paintEvent(self, _e):                                    # noqa: N802 – Qt
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(t.c("border"), 1))
        p.setBrush(t.c("raised"))
        p.drawRoundedRect(box, t.round(16), t.round(16))
        tint = QLinearGradient(box.topLeft(), QPointF(box.left(), box.top() + 130))
        from PySide6.QtGui import QColor
        for at, strong in ((0.0, 0.16), (1.0, 0.0)):
            colour = QColor(self.colour or t.accent)
            colour.setAlphaF(strong)
            tint.setColorAt(at, colour)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(tint)
        p.drawRoundedRect(box, t.round(16), t.round(16))
        p.end()


class _Or(QWidget):
    """A line with "or" in the middle of it."""

    def __init__(self, words: str):
        super().__init__()
        self.words = words
        self.setFixedHeight(22)

    def paintEvent(self, _e):                                    # noqa: N802
        t, p = theme.current(), QPainter(self)
        p.setFont(theme.font(8.8))
        wide, middle = p.fontMetrics().horizontalAdvance(self.words) + 24, self.height() / 2
        p.setPen(QPen(t.c("text", 0.12), 1))
        p.drawLine(QPointF(0, middle), QPointF((self.width() - wide) / 2, middle))
        p.drawLine(QPointF((self.width() + wide) / 2, middle), QPointF(self.width(), middle))
        p.setPen(t.c("text_faint"))
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.words)
        p.end()


class Door(ScrollArea):
    """``clear()`` and then whatever it is to have: ``head``, ``field``, ``wrong``, ``go``, ``way``, ``foot`` or ``wait``, from the top down."""

    def __init__(self, account, parent=None):
        super().__init__(parent)
        self.account = account
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inside = QWidget()
        outer = QVBoxLayout(inside)
        outer.setContentsMargins(16, 20, 16, 20)
        outer.addStretch(2)
        across = QHBoxLayout()
        self.card = _Card(account.colour)
        self.card.setMaximumWidth(WIDE)
        self.card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        across.addStretch(1)
        across.addWidget(self.card, 100)
        across.addStretch(1)
        outer.addLayout(across)
        outer.addStretch(3)
        self.rows = QVBoxLayout(self.card)
        self.rows.setContentsMargins(34, 30, 34, 28)
        self.rows.setSpacing(12)
        self.setWidget(inside)
        self._fields: list[QLineEdit] = []
        self._needs: list[QLineEdit] = []
        self._go = None

    def clear(self) -> None:
        self._fields, self._needs, self._go = [], [], None
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget() is not None:
                discard(item.widget())

    def add(self, widget: QWidget) -> QWidget:
        self.rows.addWidget(widget)
        return widget

    def head(self, title: str, text: str = "") -> None:
        from .start import Mark
        sign = QWidget()
        row = QHBoxLayout(sign)
        row.setContentsMargins(0, 0, 0, 4)
        row.addStretch()
        row.addWidget(Mark(self.account, 58))
        row.addStretch()
        self.add(sign)
        for words, role, size, bold in ((title, None, 17, True), (text, "muted", 9.8, False)):
            if words:
                one = label(words, role, size=size, bold=bold, wrap=True)
                one.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.add(one)
        self.rows.addSpacing(4)

    def field(self, words: str, edit: QLineEdit, hint: str = "", *, secret: bool = False, needed: bool = True) -> QWidget:
        """``needed`` keeps the button from being pressed while there is nothing in it."""
        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)
        lay.addWidget(label(words, "muted", size=9.2, bold=True))
        edit.setMinimumHeight(TALL)
        edit.setAccessibleName(words)
        if secret:
            edit.setEchoMode(QLineEdit.EchoMode.Password)
        lay.addWidget(edit)
        if hint:
            lay.addWidget(label(hint, "faint", wrap=True, size=8.8))
        self._fields.append(edit)
        if needed:
            self._needs.append(edit)
            edit.textChanged.connect(lambda _t: self._ready())
        edit.returnPressed.connect(lambda: self._on(edit))
        return self.add(holder)

    def _on(self, edit: QLineEdit) -> None:
        """Return goes to the next field that has nothing in it, and presses the button once there is none."""
        empty = next((e for e in self._needs if not e.text().strip()), None)
        if empty is not None:
            empty.setFocus()
        elif self._go is not None and self._go.isEnabled():
            self._go.click()

    def _ready(self) -> None:
        if self._go is not None:
            self._go.setEnabled(all(e.text().strip() for e in self._needs))

    def wrong(self, words: str) -> None:
        if words:
            one = label(words, "error", wrap=True, size=9.4)
            one.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.add(one)

    def go(self, words: str, run: Callable[[], None], icon: str | None = None) -> None:
        self._go = button(words, "primary", icon_name=icon, on_click=lambda _=False: run())
        self._go.setMinimumHeight(TALL + 2)
        self.rows.addSpacing(4)
        self.add(self._go)
        self._ready()

    def way(self, words: str, run: Callable[[], None], icon: str | None = None) -> None:
        """Another way in, after what was there before."""
        self.add(_Or(tr("chats_door_or")))
        one = button(words, icon_name=icon, on_click=lambda _=False: run())
        one.setMinimumHeight(TALL)
        self.add(one)

    def foot(self, *links: tuple[str, Callable[[], None]]) -> None:
        """What only some want, small and at the end."""
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 2, 0, 0)
        row.setSpacing(4)
        row.addStretch()
        for words, run in links:
            row.addWidget(button(words, "link", compact=True, on_click=lambda _=False, run=run: run()))
        row.addStretch()
        self.add(holder)

    def wait(self, words: str) -> QWidget:
        """Something is under way. Gives back the words, which may change."""
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 8, 0, 8)
        row.setSpacing(12)
        row.addStretch()
        row.addWidget(Spinner(18))
        said = label(words, "muted", size=10)
        row.addWidget(said)
        row.addStretch()
        self.add(holder)
        return said

    def focus(self) -> None:
        """To the first field there is still something to type in."""
        one = next((e for e in self._fields if not e.text().strip()), self._fields[0] if self._fields else None)
        if one is not None:
            one.setFocus()


__all__ = ["Door"]
