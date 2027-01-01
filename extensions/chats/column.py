"""The chats there are, painted: a face, a name, what was written last, when, and how much is new."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QAbstractScrollArea

from playrax.api import icons, theme, tr

from .model import Chat
from .pictures import badge as portrait
from .rail import mark
from .words import line, many, when

ROW, HEAD, FACE = 60, 32, 42
VLEFT, VRIGHT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


class Column(QAbstractScrollArea):
    opened = Signal(object)                       # a Chat
    asked = Signal(object, object)                # its menu, and where
    folded = Signal(str)                          # the name of a part

    def __init__(self, hub, parent=None):
        super().__init__(parent)
        self.hub = hub
        self.at = ""                              # the key of the one that is open
        self.over = -1
        self.shut: set[str] = set()               # the parts that are folded up
        self.rows: list[tuple[float, float, object]] = []       # top, height, and a Chat or (name, how many, how many are new)
        self._parts: list[tuple[str, list[Chat]]] = []
        self.nothing = ""                         # what is said where there are none
        self.marks = False                        # whose a chat is, where there is more than one account
        self.setFrameShape(QAbstractScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.viewport().setMouseTracking(True)
        self.viewport().setAutoFillBackground(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(tr("chats_title"))
        self.verticalScrollBar().setSingleStep(36)
        hub.came.connect(self.viewport().update)

    def show_parts(self, parts: list[tuple[str, list[Chat]]], *, marks: bool = False) -> None:
        self._parts, self.marks = parts, marks
        self._lay()

    def _lay(self) -> None:
        y, self.rows = 4.0, []
        for name, some in self._parts:
            self.rows.append((y, HEAD, (name, len(some), sum(c.new for c in some))))
            y += HEAD
            if name in self.shut:
                continue
            for chat in some:
                self.rows.append((y, ROW, chat))
                y += ROW
            y += 6
        scroll = self.verticalScrollBar()
        scroll.setPageStep(self.viewport().height())
        scroll.setRange(0, max(0, round(y + 8 - self.viewport().height())))
        self.viewport().update()

    def resizeEvent(self, e):                                    # noqa: N802 – Qt
        super().resizeEvent(e)
        self._lay()

    def paintEvent(self, _):                                     # noqa: N802
        p, t, at = QPainter(self.viewport()), theme.current(), self.verticalScrollBar().value()
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        width = self.viewport().width()
        if not self.rows and self.nothing:
            p.setFont(theme.font(9.6))
            p.setPen(t.c("text_faint"))
            p.drawText(QRectF(18, 14, width - 36, 120), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, self.nothing)
        for i, (y, tall, what) in enumerate(self.rows):
            box = QRectF(0, y - at, width, tall)
            if box.bottom() < 0 or box.top() > self.viewport().height():
                continue
            if isinstance(what, tuple):
                self._head(p, t, box, what)
            else:
                self._row(p, t, box, what, i == self.over)

    def _head(self, p: QPainter, t, box: QRectF, what: tuple) -> None:
        name, count, new = what
        shut = name in self.shut
        p.drawPixmap(box.left() + 12, round(box.center().y() - 5), icons.pixmap("chevron_right" if shut else "chevron_down", 11, t.c("text_faint")))
        p.setFont(theme.font(8.8, QFont.Weight.DemiBold))
        p.setPen(t.c("text_faint"))
        service = self.hub.account(name.removeprefix("service:")) if name.startswith("service:") else None
        if service is not None:                  # a service's own part, under its sign and its name
            mark(p, QRectF(30, box.center().y() - 9, 18, 18), service)
            p.setFont(theme.font(10, QFont.Weight.DemiBold))
            p.setPen(t.c("text"))
            p.drawText(box.adjusted(56, 0, -40, 0), VLEFT, service.name)
        else:
            p.drawText(box.adjusted(28, 0, -14, 0), VLEFT, tr(f"chats_part_{name}"))
        if shut:
            p.setPen(t.c("accent" if new else "text_faint"))
            p.drawText(box.adjusted(28, 0, -16, 0), VRIGHT, str(new or count))

    def _row(self, p: QPainter, t, box: QRectF, chat: Chat, over: bool) -> None:
        on, new = chat.key == self.at, chat.new and chat.loud != "none"
        inner = box.adjusted(8, 1, -8, -1)
        if on or over:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.c("accent", 0.17) if on else t.c("text", 0.05))
            p.drawRoundedRect(inner, t.round(9), t.round(9))
        side = QRectF(inner.left() + 8, inner.center().y() - FACE / 2, FACE, FACE)
        portrait(p, side, self.hub.pictures, chat)
        if self.marks:                            # whose it is
            mark(p, QRectF(side.left() - 4, side.top() - 4, 17, 17), chat.account, around=t.c("base"))
        x, right = side.right() + 11, inner.right() - 10
        p.setFont(theme.font(8.6))
        time_ = when(chat.time) if chat.last else ""
        wide = QFontMetrics(p.font()).horizontalAdvance(time_)
        p.setPen(t.c("accent" if new else "text_faint"))
        p.drawText(QRectF(right - wide, inner.top() + 11, wide, 18), VRIGHT, time_)
        p.setFont(theme.font(10.4, QFont.Weight.DemiBold if new else QFont.Weight.Medium))
        p.setPen(t.c("text" if new or on or chat.loud != "none" else "text_muted"))
        p.drawText(QRectF(x, inner.top() + 9, right - x - wide - 8, 20), VLEFT, QFontMetrics(p.font()).elidedText(chat.name, Qt.TextElideMode.ElideRight, round(right - x - wide - 8)))
        end = right
        if chat.there == "invite":
            words = tr("chats_invited_by", name=chat.byName) if chat.byName else tr("chats_invited")
        elif chat.there == "knock":
            words = tr("chats_knocked")
        elif chat.calling:
            words = many("chats_in_call", len(chat.calling))
            p.drawPixmap(round(x), round(inner.top() + 33), icons.pixmap("phone", 13, t.c("success")))
        else:
            words = line(chat.last, named=chat.kind != "person") if chat.last else chat.topic
        if new:
            count, loud = chat.mentions or chat.unread, chat.mentions > 0 or chat.kind == "person"
            if count:
                p.setFont(theme.font(8.6, QFont.Weight.Bold))
                said = str(count) if count < 100 else "99+"
                badge = QRectF(0, inner.top() + 31, max(18, QFontMetrics(p.font()).horizontalAdvance(said) + 11), 18)
                badge.moveRight(right)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(t.c("accent") if loud else t.c("text", 0.2))
                p.drawRoundedRect(badge, 9, 9)
                p.setPen(t.on_accent if loud else t.c("text"))
                p.drawText(badge, Qt.AlignmentFlag.AlignCenter, said)
                end = badge.left() - 6
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(t.c("accent"))
                p.drawEllipse(QRectF(right - 9, inner.top() + 36, 8, 8))
                end = right - 14
        elif chat.loud == "none":
            p.drawPixmap(round(right - 13), round(inner.top() + 33), icons.pixmap("moon", 13, t.c("text_faint")))
            end = right - 18
        p.setFont(theme.font(9.2))
        p.setPen(t.c("success") if chat.calling else t.c("text_muted" if new else "text_faint"))
        left = x + (18 if chat.calling and chat.there == "join" else 0)
        p.drawText(QRectF(left, inner.top() + 30, end - left, 20), VLEFT, QFontMetrics(p.font()).elidedText(" ".join(words.split()), Qt.TextElideMode.ElideRight, round(end - left)))

    # ── the pointer and the keys ──
    def _at(self, pos: QPoint) -> int:
        y = pos.y() + self.verticalScrollBar().value()
        return next((i for i, (top, tall, _w) in enumerate(self.rows) if top <= y < top + tall), -1)

    def viewportEvent(self, e):                                  # noqa: N802
        if e.type() == QEvent.Type.Leave:
            self.over = -1
            self.viewport().update()
        return super().viewportEvent(e)

    def mouseMoveEvent(self, e):                                 # noqa: N802
        now = self._at(e.position().toPoint())
        if now != self.over:
            self.over = now
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if now >= 0 else Qt.CursorShape.ArrowCursor)
            self.viewport().update()

    def mousePressEvent(self, e):                                # noqa: N802
        i = self._at(e.position().toPoint())
        if i < 0:
            return
        what = self.rows[i][2]
        if isinstance(what, tuple):
            self.shut ^= {what[0]}
            self.folded.emit(what[0])
            self._lay()
        elif e.button() == Qt.MouseButton.RightButton:
            self.asked.emit(what, e.globalPosition().toPoint())
        elif e.button() == Qt.MouseButton.LeftButton:
            self.opened.emit(what)

    def keyPressEvent(self, e):                                  # noqa: N802
        some = [r[2] for r in self.rows if isinstance(r[2], Chat)]
        if e.key() not in (Qt.Key.Key_Up, Qt.Key.Key_Down) or not some:
            return super().keyPressEvent(e)
        now = next((i for i, c in enumerate(some) if c.key == self.at), -1)
        to = some[max(0, min(len(some) - 1, now + (1 if e.key() == Qt.Key.Key_Down else -1)))]
        self.opened.emit(to)
        top = next(r[0] for r in self.rows if r[2] is to)
        self.verticalScrollBar().setValue(max(0, min(self.verticalScrollBar().maximum(), max(round(top + ROW - self.viewport().height()), min(self.verticalScrollBar().value(), round(top))))))


__all__ = ["Column"]
