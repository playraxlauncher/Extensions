"""What is beside the chats: the spaces down the side."""

from __future__ import annotations

import time

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QToolTip, QWidget

from playrax.api import icons, theme, tr

from .model import Account, Chat
from .pictures import face


class Side(QWidget):
    """A part of the page beside what is written, a shade away from it."""

    def __init__(self, share: float = 0.028):
        super().__init__()
        self.share = share

    def paintEvent(self, _e):                                    # noqa: N802 – Qt
        QPainter(self).fillRect(self.rect(), theme.color("text", self.share))


def mark(p: QPainter, box: QRectF, account, *, share: float = 0.28, around: QColor | None = None) -> None:
    """The sign of a service: its letter on its own colour, the same wherever it is."""
    p.setPen(Qt.PenStyle.NoPen)
    if around is not None:                        # over a face, with an edge that sets it apart from that
        p.setBrush(around)
        p.drawRoundedRect(box.adjusted(-2, -2, 2, 2), box.width() * share + 2, box.width() * share + 2)
    p.setBrush(QColor(account.colour or "#5b6170"))
    p.drawRoundedRect(box, box.width() * share, box.width() * share)
    font = theme.font(9, QFont.Weight.Bold)
    font.setPixelSize(max(8, round(box.width() * (0.62 if box.width() < 24 else 0.46))))
    p.setFont(font)
    p.setPen(QColor("#ffffff"))
    p.drawText(box, Qt.AlignmentFlag.AlignCenter, account.letter)


class Rail(Side):
    """All chats at the top. Under that every space, by its picture; with several services each of them, and the spaces of the one that is chosen under it."""

    chosen = Signal(object)                       # a space, an account, or None for all of them
    asked = Signal(object, object)                # the menu of a space, and where
    EACH, FACE, SMALL = 54, 38, 32

    def __init__(self, hub, sign: str):
        super().__init__(0.055)
        self.hub, self.sign = hub, sign
        self.at: Chat | Account | None = None
        self.over = -1
        self.spaces: list[Chat] = []
        self.services: list[Account] = []         # only where there is more than one
        self.new: set[str] = set()                # those with something in them somebody has not read
        self.setFixedWidth(62)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName(tr("chats_spaces"))
        hub.came.connect(self.update)

    def show_spaces(self, spaces: list[Chat], at, services: list | None = None) -> None:
        self.spaces, self.at, self.services = spaces, at, services or []
        chats = [c for c in self.hub.chats() if c.new and c.loud != "none"]
        self.new = {s.key for s in spaces if (inside := self.hub._inside(s)) and any(c.account is s.account and c.id in inside for c in chats)}
        self.setVisible(bool(spaces or self.services))
        self.update()

    @staticmethod
    def _key(what) -> str:
        return "" if what is None else what.key if isinstance(what, Chat) else f"service:{what.id}"

    def _some(self) -> list:
        if not self.services:
            return [None, *self.spaces]
        out: list = [None]
        for account in self.services:
            out += [account, *(s for s in self.spaces if s.account is account)]
        return out

    def _boxes(self) -> list[QRectF]:
        """Where each of them is. The spaces under a service are a little smaller than it."""
        out, y = [], 14.0
        for i, what in enumerate(self._some()):
            size = self.SMALL if self.services and isinstance(what, Chat) else self.FACE
            out.append(QRectF((self.width() - size) / 2, y, size, size))
            y += size + 16 + (10 if i == 0 else 0)
        return out

    def _box(self, i: int) -> QRectF:
        return self._boxes()[i]

    def _found(self, pos) -> int:
        return next((i for i, box in enumerate(self._boxes()) if box.adjusted(-12, -8, 12, 8).contains(pos)), -1)

    def paintEvent(self, e):                                     # noqa: N802
        super().paintEvent(e)
        p, t = QPainter(self), theme.current()
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        some, boxes, chosen = self._some(), self._boxes(), self._key(self.at)
        if self.services:                                        # the spaces belong to the service above them
            under = [box for what, box in zip(some, boxes, strict=True) if isinstance(what, Chat)]
            if under:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(t.c("text", 0.05))
                p.drawRoundedRect(QRectF(under[0].left() - 5, under[0].top() - 7, self.SMALL + 10, under[-1].bottom() - under[0].top() + 14), 13, 13)
        for i, (what, box) in enumerate(zip(some, boxes, strict=True)):
            on = self._key(what) == chosen
            near = i == self.over or on and self.hasFocus()
            p.setPen(Qt.PenStyle.NoPen)
            if what is None:
                p.setBrush(t.c("accent") if on else t.c("text", 0.14 if near else 0.08))
                p.drawRoundedRect(box, self.FACE * 0.28, self.FACE * 0.28)
                sign = icons.pixmap(self.sign, 20, t.on_accent if on else t.c("text"))
                p.drawPixmap(round(box.center().x() - 10), round(box.center().y() - 10), sign)
                p.fillRect(QRectF(box.left() + 8, box.bottom() + 11, box.width() - 16, 1.5), t.c("text", 0.12))
            elif isinstance(what, Chat):
                p.setOpacity(1.0 if on or near else 0.82)
                face(p, box, self.hub.pictures, what.account.picture(what.picture) if what.picture else "", what.name, square=True)
                p.setOpacity(1.0)
            else:
                p.setOpacity(1.0 if what.on else 0.45)
                mark(p, box, what)
                p.setOpacity(1.0)
                if what.how in ("offline", "broken"):            # it does not stand, and that is seen without opening it
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(t.c("base"))
                    p.drawEllipse(QRectF(box.right() - 9, box.bottom() - 9, 14, 14))
                    p.setBrush(t.c("warning"))
                    p.drawEllipse(QRectF(box.right() - 7, box.bottom() - 7, 10, 10))
            p.setPen(Qt.PenStyle.NoPen)
            if on or near:                                       # which one it is, at the edge
                tall = 26 if on else 12
                p.setBrush(t.c("text") if on else t.c("text", 0.5))
                p.drawRoundedRect(QRectF(-3, box.center().y() - tall / 2, 6, tall), 3, 3)
            many_ = self.hub.new_at(what) if what is not None and not isinstance(what, Chat) else 0
            if many_:
                p.setFont(theme.font(7.6, QFont.Weight.Bold))
                said = str(many_) if many_ < 100 else "99+"
                wide = max(16.0, QFontMetrics(p.font()).horizontalAdvance(said) + 9.0)
                badge = QRectF(box.right() - wide + 8, box.top() - 6, wide, 16)
                p.setBrush(t.c("base"))
                p.drawRoundedRect(badge.adjusted(-2, -2, 2, 2), 10, 10)
                p.setBrush(t.c("accent"))
                p.drawRoundedRect(badge, 8, 8)
                p.setPen(t.on_accent)
                p.drawText(badge, Qt.AlignmentFlag.AlignCenter, said)
            elif isinstance(what, Chat) and what.key in self.new and not on:
                p.setBrush(t.c("base"))
                p.drawEllipse(QRectF(box.right() - 8, box.top() - 4, 13, 13))
                p.setBrush(t.c("accent"))
                p.drawEllipse(QRectF(box.right() - 6, box.top() - 2, 9, 9))

    @staticmethod
    def _says(what) -> str:
        if what is None:
            return tr("chats_all_spaces")
        if isinstance(what, Chat):
            return what.name
        return what.name if what.on else f"{what.name} – {tr(f'chats_how_{what.how}')}"

    def mouseMoveEvent(self, e):                                 # noqa: N802
        now = self._found(e.position())
        if now != self.over:
            self.over = now
            self.setCursor(Qt.CursorShape.PointingHandCursor if now >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()
            if now >= 0:
                QToolTip.showText(self.mapToGlobal(QPoint(self.width() + 2, round(self._box(now).center().y()) - 14)), self._says(self._some()[now]), self)

    def leaveEvent(self, _e):                                    # noqa: N802
        self.over = -1
        self.update()

    def mouseReleaseEvent(self, e):                              # noqa: N802
        i = self._found(e.position())
        if i < 0:
            return
        what = self._some()[i]
        if e.button() == Qt.MouseButton.LeftButton:
            self.chosen.emit(what)
        elif e.button() == Qt.MouseButton.RightButton and isinstance(what, Chat):
            self.asked.emit(what, e.globalPosition().toPoint())

    def keyPressEvent(self, e):                                  # noqa: N802
        way = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(e.key())
        some, chosen = self._some(), self._key(self.at)
        now = next((i for i, what in enumerate(some) if self._key(what) == chosen), 0)
        if way and 0 <= now + way < len(some):
            self.chosen.emit(some[now + way])
        else:
            super().keyPressEvent(e)


__all__ = ["Rail", "Side", "mark"]
