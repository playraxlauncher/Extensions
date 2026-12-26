"""Round buttons, painted here: for sending, for a call, and for the few signs over a message's menu."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QWidget

from playrax.api import icons, theme


class Round(QAbstractButton):
    """A sign on a disc. ``kind`` is "plain", "accent", "good", "danger", or "off" for something that is switched off right now."""

    def __init__(self, icon: str, words: str = "", size: int = 34, sign: int = 17, kind: str = "plain", parent=None):
        super().__init__(parent)
        self.icon_name, self.sign, self.kind = icon, sign, kind
        self.quiet = False                        # no disc until the pointer is on it
        self.setFixedSize(QSize(size, size))
        self.say(words)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)

    def say(self, words: str) -> None:
        self.setToolTip(words)
        self.setAccessibleName(words)

    def be(self, icon: str, kind: str = "plain", words: str | None = None) -> None:
        if words is not None:
            self.say(words)
        if (icon, kind) != (self.icon_name, self.kind):
            self.icon_name, self.kind = icon, kind
            self.update()

    def sizeHint(self) -> QSize:                                 # noqa: N802 – Qt
        return self.size()

    def paintEvent(self, _e):                                    # noqa: N802
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        near, live = self.underMouse() or self.hasFocus(), self.isEnabled()
        ground, ink = {"accent": (t.c("accent"), QColor(t.on_accent)), "good": (t.c("success"), QColor("#ffffff")), "danger": (t.c("danger"), QColor("#ffffff")), "off": (t.c("danger", 0.18), t.c("danger"))}.get(self.kind, (t.c("text", 0.10), t.c("text")))
        if not live:
            ground, ink = t.c("text", 0.05), t.c("text_faint")
        elif near:
            ground = theme.mix(ground, "#ffffff" if t.dark else "#000000", 0.14) if self.kind in ("accent", "good", "danger") else t.c("text", 0.18) if self.kind == "plain" else t.c("danger", 0.28)
        box = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self.isDown():
            box = box.adjusted(1, 1, -1, -1)
        if not self.quiet or near and live or self.kind != "plain":
            p.setPen(QPen(t.c("accent"), 1.6) if self.hasFocus() and self.kind != "accent" else Qt.PenStyle.NoPen)
            p.setBrush(ground)
            p.drawEllipse(box)
        pix = icons.pixmap(self.icon_name, self.sign, ink)
        # What is seen is put in the middle, and not the square it was drawn on: a paper plane has its weight on one side.
        seen = icons.ink(self.icon_name, self.sign)
        p.drawPixmap(QPointF(box.center().x() - seen.center().x(), box.center().y() - seen.center().y()), pix)


class Few(QWidget):
    """The signs most people answer with, beside each other at the top of a menu, and one more button for all of them."""

    picked = Signal(str)
    more = Signal()
    EACH = 34

    def __init__(self, signs, mine: set[str], parent=None):
        super().__init__(parent)
        self.signs, self.mine, self.over = list(signs), mine, -1
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(self.EACH * (len(self.signs) + 1) + 12, self.EACH + 8)

    def _box(self, i: int) -> QRectF:
        return QRectF(6 + i * self.EACH, 4, self.EACH, self.EACH)

    def _found(self, pos) -> int:
        return next((i for i in range(len(self.signs) + 1) if self._box(i).contains(pos)), -1)

    def mouseMoveEvent(self, e):                                 # noqa: N802
        now = self._found(e.position())
        if now != self.over:
            self.over = now
            self.update()

    def leaveEvent(self, _e):                                    # noqa: N802
        self.over = -1
        self.update()

    def mouseReleaseEvent(self, e):                              # noqa: N802
        i = self._found(e.position())
        if 0 <= i < len(self.signs):
            self.picked.emit(self.signs[i])
        elif i == len(self.signs):
            self.more.emit()

    def paintEvent(self, _e):                                    # noqa: N802
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for i in range(len(self.signs) + 1):
            box, mine = self._box(i), i < len(self.signs) and self.signs[i] in self.mine
            if i == self.over or mine:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(t.c("accent", 0.30 if mine else 0.18) if mine or i < len(self.signs) else t.c("text", 0.12))
                p.drawEllipse(box.adjusted(1, 1, -1, -1))
            if i < len(self.signs):
                p.setPen(t.c("text"))
                p.setFont(theme.font(15 if i == self.over else 13.5))
                p.drawText(box, Qt.AlignmentFlag.AlignCenter, self.signs[i])
            else:
                p.drawPixmap(QPointF(box.center().x() - 8, box.center().y() - 8), icons.pixmap("plus", 16, t.c("text_muted")))


class Pulse(QTimer):
    """A clock for whatever moves by itself. It only runs while there is something that does, and somebody to see it."""

    def __init__(self, widget: QWidget, paint, every: int = 50):
        super().__init__(widget)
        self._widget, self._paint = widget, paint
        self.setInterval(every)
        self.timeout.connect(self._tick)

    def want(self, on: bool) -> None:
        if on and not self.isActive():
            self.start()
        elif not on:
            self.stop()

    def _tick(self) -> None:
        if self._widget.isVisible():
            self._paint()


def line_of(*buttons: QWidget, gap: int = 10) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(gap)
    for one in buttons:
        row.addWidget(one)
    return row


__all__ = ["Few", "Pulse", "Round", "line_of"]
