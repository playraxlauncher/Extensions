"""The parts of the page and of the bar, painted by hand: walls of covers, lists of songs, and a line to drag along."""

from __future__ import annotations

from collections.abc import Callable

import shiboken6
from PySide6.QtCore import QObject, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from playrax.api import icons, theme, tr

from .model import Thing, clock

SIGNS = {"track": "music", "episode": "music", "station": "radio", "album": "disc", "artist": "user", "playlist": "list", "show": "music", "folder": "folder"}


class Pictures(QObject):
    """Covers at the size they are wanted at. ``None`` while one is still being fetched or read."""

    came = Signal()

    def __init__(self, hub):
        super().__init__()
        self.hub = hub
        self._made: dict[tuple, QPixmap | None] = {}
        hub.covers.came.connect(self.came)               # what is painted asks again, and then it is there to be read

    def get(self, ref: str, side: int, dpr: float) -> QPixmap | None:
        path = self.hub.covers.file(ref)
        if not path:
            return None
        size = max(1, round(side * dpr))
        key = (path, size)
        if key not in self._made:
            while len(self._made) >= 600:
                self._made.pop(next(iter(self._made)))
            self._made[key] = None
            self.hub.api.jobs.run_async(self._cut, path, size, on_done=lambda img: self._read(key, img, dpr))
        return self._made[key]

    def _read(self, key: tuple, img: QImage, dpr: float) -> None:
        if not img.isNull():
            pix = QPixmap.fromImage(img)
            pix.setDevicePixelRatio(dpr)
            self._made[key] = pix
            if shiboken6.isValid(self):
                self.came.emit()

    @staticmethod
    def _cut(path: str, size: int) -> QImage:
        img = QImage(path)
        if img.isNull():
            return img
        img = img.scaled(QSize(size, size), Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        return img.copy((img.width() - size) // 2, (img.height() - size) // 2, size, size)


def cover(p: QPainter, box: QRectF, thing: Thing | None, pictures: Pictures, radius: float, *, round_: bool = False) -> None:
    """A thing's picture, or a sign for what it is where it has none."""
    t = theme.current()
    path = QPainterPath()
    r = box.width() / 2 if round_ else radius
    path.addRoundedRect(box, r, r)
    pix = pictures.get(thing.cover, round(box.width()), p.device().devicePixelRatioF()) if thing is not None else None
    if pix is None:
        p.fillPath(path, t.c("text", 0.08))
        sign = icons.pixmap(SIGNS.get(thing.kind if thing is not None else "track", "music"), max(12, round(box.width() * 0.36)), t.c("text", 0.38))
        side = sign.deviceIndependentSize()
        p.drawPixmap(QPointF(box.center().x() - side.width() / 2, box.center().y() - side.height() / 2), sign)
        return
    p.save()
    p.setClipPath(path, Qt.ClipOperation.IntersectClip)
    p.drawPixmap(box, pix, QRectF(pix.rect()))
    p.restore()


def round_play(p: QPainter, middle: QPointF, size: float, *, pause: bool = False) -> None:
    t = theme.current()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(t.c("accent"))
    p.drawEllipse(middle, size / 2, size / 2)
    sign = icons.pixmap("pause" if pause else "play", round(size * 0.5), QColor(t.on_accent))
    side = sign.deviceIndependentSize()
    p.drawPixmap(QPointF(middle.x() - side.width() / 2, middle.y() - side.height() / 2), sign)


class _Painted(QWidget):
    """What a wall and a list have in common: things in boxes, one under the pointer and one with the keyboard."""

    opened = Signal(object)                       # it was pressed
    played = Signal(object)                       # its play button was
    asked = Signal(object, object)                # its menu, and where

    def __init__(self, things: list[Thing], pictures: Pictures, hub, parent=None):
        super().__init__(parent)
        self.things, self.pictures, self.hub = things, pictures, hub
        self.over, self.at = -1, -1
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        pictures.came.connect(self.update)
        hub.changed.connect(self.update)

    def box(self, i: int) -> QRectF:
        raise NotImplementedError

    def shown(self) -> int:
        return len(self.things)

    def found(self, pos: QPointF) -> int:
        return next((i for i in range(self.shown()) if self.box(i).contains(pos)), -1)

    def plays(self, thing: Thing) -> bool:
        now = self.hub.now.track
        return now is not None and (now.source, now.id) == (thing.source, thing.id)

    def on_play(self, _i: int, _pos: QPointF) -> bool:
        return False

    def mouseMoveEvent(self, e):                                 # noqa: N802 – Qt
        over = self.found(e.position())
        if over != self.over:
            self.over = over
            self.update()

    def leaveEvent(self, _e):                                    # noqa: N802
        self.over = -1
        self.update()

    def mouseReleaseEvent(self, e):                              # noqa: N802
        i = self.found(e.position())
        if i >= 0 and e.button() == Qt.MouseButton.LeftButton:
            (self.played if self.on_play(i, e.position()) else self.opened).emit(self.things[i])

    def contextMenuEvent(self, e):                               # noqa: N802
        i = self.found(QPointF(e.pos()))
        if i >= 0:
            self.asked.emit(self.things[i], e.globalPos())

    def focusInEvent(self, e):                                   # noqa: N802
        super().focusInEvent(e)
        if self.at < 0:
            self.at = 0
        self.update()

    def focusOutEvent(self, e):                                  # noqa: N802
        super().focusOutEvent(e)
        self.update()

    def _across(self) -> int:
        return 1

    def keyPressEvent(self, e):                                  # noqa: N802
        way = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1, Qt.Key.Key_Up: -self._across(), Qt.Key.Key_Down: self._across()}.get(e.key(), 0)
        if way and 0 <= self.at + way < self.shown():
            self.at += way
            self.update()
            self._see(self.at)
        elif e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) and 0 <= self.at < self.shown():
            self.opened.emit(self.things[self.at])
        elif e.key() == Qt.Key.Key_Menu and 0 <= self.at < self.shown():
            self.asked.emit(self.things[self.at], self.mapToGlobal(self.box(self.at).center().toPoint()))
        else:
            super().keyPressEvent(e)

    def _see(self, i: int) -> None:
        above = self.parentWidget()
        while above is not None and not hasattr(above, "ensureVisible"):
            above = above.parentWidget()
        if above is not None:
            middle = self.mapTo(above.widget(), self.box(i).center().toPoint())
            above.ensureVisible(middle.x(), middle.y(), 40, round(self.box(i).height()))


class Wall(_Painted):
    """Covers beside and under each other. ``rows`` of them, or all there are."""

    LEAST, GAP, WORDS, UNDER = 138, 16, 48, 14

    def __init__(self, things, pictures, hub, parent=None, *, rows: int = 0):
        super().__init__(things, pictures, hub, parent)
        self.rows = rows
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._fit()

    def _across(self) -> int:
        return max(2, (max(self.width(), 300) + self.GAP) // (self.LEAST + self.GAP))

    @property
    def side(self) -> float:
        n = self._across()
        return (max(self.width(), 300) - self.GAP * (n - 1)) / n

    def shown(self) -> int:
        return min(len(self.things), self._across() * self.rows) if self.rows else len(self.things)

    def box(self, i):
        n, side = self._across(), self.side
        return QRectF(i % n * (side + self.GAP), i // n * (side + self.WORDS + self.UNDER), side, side + self.WORDS)

    def _fit(self) -> None:
        lines = -(-self.shown() // self._across())
        tall = max(0, round(lines * (self.side + self.WORDS + self.UNDER) - self.UNDER))
        if tall != self.height():
            self.setFixedHeight(tall)

    def resizeEvent(self, e):                                    # noqa: N802
        super().resizeEvent(e)
        self._fit()

    def _button(self, i: int) -> QPointF:
        box, side = self.box(i), self.side
        return QPointF(box.left() + side - 28, box.top() + side - 28)

    def on_play(self, i, pos):
        away = pos - self._button(i)
        return self.things[i].kind not in ("folder",) and away.x() ** 2 + away.y() ** 2 < 22 ** 2

    def paintEvent(self, e):                                     # noqa: N802
        t, p = theme.current(), QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        bold, small = theme.font(9.5, QFont.Weight.DemiBold), theme.font(8.5)
        for i in range(self.shown()):
            box = self.box(i)
            if not box.intersects(QRectF(e.rect())):
                continue
            thing, side = self.things[i], self.side
            art = QRectF(box.left(), box.top(), side, side)
            plays = self.plays(thing)
            cover(p, art, thing, self.pictures, t.round(8), round_=thing.kind == "artist")
            if i == self.over and thing.kind != "folder":
                round_play(p, self._button(i), 38, pause=plays and self.hub.now.playing)
            if i == self.at and self.hasFocus():
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(t.c("accent"))
                p.drawRoundedRect(art.adjusted(0.5, 0.5, -0.5, -0.5), t.round(8), t.round(8))
            p.setFont(bold)
            p.setPen(t.c("accent") if plays else t.c("text"))
            p.drawText(QRectF(box.left(), art.bottom() + 7, side, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       QFontMetrics(bold).elidedText(thing.title, Qt.TextElideMode.ElideRight, round(side)))
            p.setFont(small)
            p.setPen(t.c("text_muted"))
            p.drawText(QRectF(box.left(), art.bottom() + 26, side, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       QFontMetrics(small).elidedText(thing.line, Qt.TextElideMode.ElideRight, round(side)))


class Songs(_Painted):
    """Songs under each other, with who they are by, what they are on and how long they are."""

    TALL = 52
    liked = Signal(object)

    def __init__(self, things, pictures, hub, parent=None, *, covers: bool = True):
        super().__init__(things, pictures, hub, parent)
        self.covers = covers
        self.setFixedHeight(len(things) * self.TALL)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def box(self, i):
        return QRectF(0, i * self.TALL, self.width(), self.TALL)

    def found(self, pos):
        i = int(pos.y() // self.TALL)
        return i if 0 <= i < len(self.things) and pos.y() >= 0 else -1

    def _heart(self, i: int) -> QRectF:
        return QRectF(self.width() - 92, i * self.TALL + self.TALL / 2 - 14, 28, 28)

    def mouseReleaseEvent(self, e):                              # noqa: N802
        i = self.found(e.position())
        if i >= 0 and e.button() == Qt.MouseButton.LeftButton and self._heart(i).contains(e.position()):
            source = self.hub.source(self.things[i].source)
            if source is not None and source.can_like(self.things[i]):
                self.liked.emit(self.things[i])
                self.update()
                return
        super().mouseReleaseEvent(e)

    def paintEvent(self, e):                                     # noqa: N802
        t, p, wide = theme.current(), QPainter(self), self.width()
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        bold, small = theme.font(10, QFont.Weight.Medium), theme.font(8.8)
        left, album = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, wide > 720 and self.covers      # on an album's own page it is known
        for i in range(max(0, e.rect().top() // self.TALL), min(len(self.things), e.rect().bottom() // self.TALL + 1)):
            thing, box, plays = self.things[i], self.box(i), self.plays(self.things[i])
            row = box.adjusted(0, 1, 0, -1)
            ink = t.c("text")
            if i == self.over or i == self.at and self.hasFocus():
                ink = theme.paint_row(p, t, row, selected=False, hovered=True, current=False) or ink
            if plays:
                ink = t.c("accent")
            x = 10.0
            if self.covers:
                art = QRectF(x, box.center().y() - 19, 38, 38)
                cover(p, art, thing, self.pictures, t.round(5))
                if i == self.over or plays:
                    path = QPainterPath()
                    path.addRoundedRect(art, t.round(5), t.round(5))
                    p.fillPath(path, QColor(0, 0, 0, 130))
                    sign = icons.pixmap("pause" if plays and self.hub.now.playing and i == self.over else "volume" if plays and self.hub.now.playing else "play", 16, QColor("#ffffff"))
                    p.drawPixmap(QPointF(art.center().x() - 8, art.center().y() - 8), sign)
                x += 52
            else:
                p.setFont(small)
                p.setPen(t.c("text_faint"))
                if i == self.over or plays:
                    p.drawPixmap(QPointF(x + 4, box.center().y() - 7), icons.pixmap("volume" if plays and self.hub.now.playing else "play", 14, ink))
                else:
                    p.drawText(QRectF(x, box.top(), 24, box.height()), Qt.AlignmentFlag.AlignCenter, str(i + 1))
                x += 38
            end = wide - 104
            room = (end - x) * (0.58 if album else 1.0) - 12
            p.setFont(bold)
            p.setPen(ink)
            two = bool(thing.line)
            p.drawText(QRectF(x, box.top() + (7 if two else 0), room, 20 if two else box.height()), left, QFontMetrics(bold).elidedText(thing.title, Qt.TextElideMode.ElideRight, round(room)))
            p.setFont(small)
            p.setPen(t.c("text_muted"))
            if two:
                p.drawText(QRectF(x, box.top() + 26, room, 18), left, QFontMetrics(small).elidedText(thing.line, Qt.TextElideMode.ElideRight, round(room)))
            if album and thing.album:
                p.drawText(QRectF(x + room + 12, box.top(), end - x - room - 12, box.height()), left,
                           QFontMetrics(small).elidedText(thing.album, Qt.TextElideMode.ElideRight, round(end - x - room - 16)))
            source = self.hub.source(thing.source)
            if source is not None and source.can_like(thing) and (source.liked(thing) or i == self.over):
                loved = bool(source.liked(thing))
                heart = self._heart(i)
                p.drawPixmap(QPointF(heart.center().x() - 8, heart.center().y() - 8), icons.pixmap("heart_filled" if loved else "heart", 16, t.c("accent") if loved else t.c("text_muted")))
            if thing.seconds:
                p.drawText(QRectF(wide - 60, box.top(), 48, box.height()), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, clock(thing.seconds))


class Line(QWidget):
    """How far something is, to be dragged. ``moved`` while it is, and ``let_go`` with where."""

    moved = Signal(float)
    let_go = Signal(float)

    def __init__(self, parent=None, *, says: Callable[[float], str] | None = None):
        super().__init__(parent)
        self.share, self._dragged, self._says = 0.0, None, says
        self.live = True
        self.setFixedHeight(18)
        self.setMinimumWidth(60)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    @property
    def dragging(self) -> bool:
        return self._dragged is not None

    def put(self, share: float, live: bool = True) -> None:
        if (share, live) != (self.share, self.live):
            self.share, self.live = share, live
            self.update()

    def _at(self, x: float) -> float:
        return max(0.0, min(1.0, (x - 6) / max(1, self.width() - 12)))

    def mousePressEvent(self, e):                                # noqa: N802
        if self.live and e.button() == Qt.MouseButton.LeftButton:
            self._dragged = self._at(e.position().x())
            self.moved.emit(self._dragged)
            self.update()

    def mouseMoveEvent(self, e):                                 # noqa: N802
        if self._dragged is not None:
            self._dragged = self._at(e.position().x())
            self.moved.emit(self._dragged)
            self.update()
        if self._says is not None and self.live:
            QToolTip.showText(e.globalPosition().toPoint(), self._says(self._at(e.position().x())), self, QRect())

    def mouseReleaseEvent(self, _e):                             # noqa: N802
        if self._dragged is not None:
            self.share, self._dragged = self._dragged, None
            self.let_go.emit(self.share)
            self.update()

    def wheelEvent(self, e):                                     # noqa: N802
        if self.live and e.angleDelta().y() and self.property("wheel"):
            self.put(max(0.0, min(1.0, self.share + (0.05 if e.angleDelta().y() > 0 else -0.05))))
            self.let_go.emit(self.share)
            e.accept()
        else:
            e.ignore()

    def paintEvent(self, _e):                                    # noqa: N802
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        lit = self.live and (self.underMouse() or self.dragging)
        share = self._dragged if self._dragged is not None else max(0.0, min(1.0, self.share))
        bar = QRectF(6, self.height() / 2 - 2, self.width() - 12, 4)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(t.c("text", 0.16))
        p.drawRoundedRect(bar, 2, 2)
        p.setBrush(t.c("accent") if lit else t.c("text", 0.75 if self.live else 0.3))
        p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(4.0, bar.width() * share), 4), 2, 2)
        if lit:
            p.setBrush(t.c("text"))
            p.drawEllipse(QPointF(bar.left() + bar.width() * share, bar.center().y()), 6, 6)


def empty_words(found) -> str:
    return found.trouble or tr("music_nothing_here")


__all__ = ["Line", "Pictures", "SIGNS", "Songs", "Wall", "cover", "empty_words", "round_play"]
