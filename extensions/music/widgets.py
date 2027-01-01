"""The parts of the page and of the bar, painted by hand: shelves and walls of covers, lists of songs, and a line to drag along."""

from __future__ import annotations

import functools
import math
import time
from collections.abc import Callable

import shiboken6
from PySide6.QtCore import QObject, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QToolTip, QWidget

from playrax.api import icons, theme, tr

from .model import Thing, clock

SIGNS = {"track": "music", "episode": "music", "station": "radio", "album": "disc", "artist": "user", "playlist": "list", "show": "music", "folder": "folder"}
LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter


def colour_in(path: str) -> QColor:
    """The strong colour there is most of in a picture. On a worker."""
    img = QImage(path)
    if img.isNull():
        return QColor()
    img = img.scaled(24, 24, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_RGB32)
    found: dict[int, list[float]] = {}
    for y in range(24):
        for x in range(24):
            c = QColor(img.pixel(x, y))
            much = c.hsvSaturationF() ** 1.4 * (0.15 + c.valueF())
            kept = found.setdefault(max(0, c.hsvHue()) // 24, [0.0, 0.0, 0.0, 0.0])
            for i, part in enumerate((c.redF() * much, c.greenF() * much, c.blueF() * much, much)):
                kept[i] += part
    best = max(found.values(), key=lambda k: k[3])
    if best[3] < 5:
        return QColor("#5a6070")
    c = QColor.fromRgbF(*(min(1.0, v / best[3]) for v in best[:3]))
    return QColor.fromHslF(max(0.0, c.hslHueF()), min(0.75, max(0.3, c.hslSaturationF())), 0.45)


class Pictures(QObject):
    """Covers at the size they are wanted at. ``None`` while one is still being fetched or read."""

    came = Signal()

    def __init__(self, hub):
        super().__init__()
        self.hub = hub
        self._made: dict[tuple, QPixmap | None] = {}
        self._came: dict[tuple, float] = {}              # when each was read, for it to come up
        self._tints: dict[str, QColor | None] = {}
        hub.covers.came.connect(self.came)               # what is painted asks again, and then it is there to be read

    def tint(self, thing: Thing | None) -> QColor | None:
        """The colour of its cover, or ``None`` until that is known."""
        path = self.hub.covers.of(thing)
        if not path:
            return None
        if path not in self._tints:
            self._tints[path] = None

            def done(colour) -> None:
                self._tints[path] = colour if colour.isValid() else None
                if shiboken6.isValid(self):
                    self.came.emit()
            self.hub.api.jobs.run_async(colour_in, path, on_done=done)
        return self._tints[path]

    def shown(self, thing: Thing, side: int, dpr: float) -> float:
        """How far a cover has come up since it was there, from 0 to 1."""
        at = self._came.get((self.hub.covers.of(thing), max(1, round(side * dpr))))
        return 1.0 if at is None else min(1.0, (time.monotonic() - at) / 0.22)

    def get(self, thing: Thing | None, side: int, dpr: float) -> QPixmap | None:
        path = self.hub.covers.of(thing)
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
            self._made[key], self._came[key] = pix, time.monotonic()
            if shiboken6.isValid(self):
                self.came.emit()

    @staticmethod
    def _cut(path: str, size: int) -> QImage:
        img = QImage(path)
        if img.isNull():
            return img
        img = img.scaled(QSize(size, size), Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        return img.copy((img.width() - size) // 2, (img.height() - size) // 2, size, size)


def cover(p: QPainter, box: QRectF, thing: Thing | None, pictures: Pictures, radius: float, *, round_: bool = False, side: float = 0.0) -> bool:
    """A thing's picture, or a sign for what it is until that is there. ``side`` is the size it is made at, for one that grows. ``True`` while it is still coming up."""
    t = theme.current()
    path = QPainterPath()
    r = box.width() / 2 if round_ else radius
    path.addRoundedRect(box, r, r)
    size, dpr = round(side or box.width()), p.device().devicePixelRatioF()
    pix = pictures.get(thing, size, dpr) if thing is not None else None
    seen = pictures.shown(thing, size, dpr) if pix is not None else 0.0
    if seen < 1.0:
        p.fillPath(path, t.c("text", 0.08))
        sign = icons.pixmap(SIGNS.get(thing.kind if thing is not None else "track", "music"), max(12, round(box.width() * 0.36)), t.c("text", 0.38))
        side = sign.deviceIndependentSize()
        p.drawPixmap(QPointF(box.center().x() - side.width() / 2, box.center().y() - side.height() / 2), sign)
    if pix is None:
        return False
    was = p.opacity()
    p.setOpacity(was * seen)
    p.save()
    p.setClipPath(path, Qt.ClipOperation.IntersectClip)
    p.drawPixmap(box, pix, QRectF(pix.rect()))
    p.restore()
    p.setOpacity(was)
    return seen < 1.0


def mark(p: QPainter, middle: QPointF, size: float, source) -> None:
    """Whose something is: a letter or two on the source's colour."""
    colour = QColor(source.colour) if source.colour else theme.current().c("accent")
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colour)
    p.drawEllipse(middle, size / 2, size / 2)
    font = theme.font(9, QFont.Weight.Bold)
    font.setPixelSize(max(6, round(size * (0.58 if len(source.mark) == 1 else 0.44))))
    p.setFont(font)
    p.setPen(QColor("#ffffff"))
    p.drawText(QRectF(middle.x() - size, middle.y() - size, size * 2, size * 2), Qt.AlignmentFlag.AlignCenter, source.mark)
    p.restore()


def wheel(p: QPainter, middle: QPointF, size: float, colour: QColor, thick: float) -> None:
    """Something is on its way: a part of a ring that goes round. Whoever paints it has to go on doing so."""
    at = time.monotonic()
    pen = QPen(colour, thick)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawArc(QRectF(middle.x() - size / 2, middle.y() - size / 2, size, size), round(-at * 330 % 360 * 16), round((95 + 55 * math.sin(at * 2.6)) * 16))


def round_play(p: QPainter, middle: QPointF, size: float, *, pause: bool = False, busy: bool = False) -> None:
    """``busy`` has a wheel in it in place of the two bars: it was pressed, and is not to be heard yet."""
    if size < 4:
        return
    t = theme.current()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(t.c("accent"))
    p.drawEllipse(middle, size / 2, size / 2)
    if busy:
        wheel(p, middle, size * 0.50, QColor(t.on_accent), max(1.8, size * 0.066))
        return
    sign = icons.pixmap("pause" if pause else "play", round(size * 0.5), QColor(t.on_accent))
    side = sign.deviceIndependentSize()
    p.drawPixmap(QPointF(middle.x() - side.width() / 2, middle.y() - side.height() / 2), sign)


def settled(fit):
    """For a method that makes a widget as tall as its width wants it to be.

    Things that get smaller with less room can go round without end: narrower is shorter, then there is no scrollbar any more, so it
    is wider and taller again, and there is one. Here it is measured once more if the width has changed by it, the taller of the two
    is kept, and that is the end of it.
    """
    @functools.wraps(fit)
    def once(self, *args, **more):
        if self.__dict__.get("_settling"):
            return None
        self._settling, wide = True, self.width()
        try:
            out, tall = fit(self, *args, **more), self.height()
            if self.width() != wide:
                out = fit(self, *args, **more)
                if self.height() < tall:
                    self.setFixedHeight(tall)
            return out
        finally:
            self._settling = False
    return once


class _Painted(QWidget):
    """What shelves, walls and lists have in common: things in boxes, one under the pointer and one with the keyboard.

    What lies under the pointer comes up and goes down again a little at a
    time. Only while something does is there a clock running.
    """

    opened = Signal(object)                       # it was pressed
    played = Signal(object)                       # its play button was
    asked = Signal(object, object)                # its menu, and where

    #: Whether every cover says whose it is, with a mark, and in words. Where all of it is one source's that is known.
    marks = named = True

    def __init__(self, things: list[Thing], pictures: Pictures, hub, parent=None):
        super().__init__(parent)
        self.things, self.pictures, self.hub = things, pictures, hub
        self.marks = hub.api.config.get("marks") is not False
        self.over, self.at = -1, -1
        self._near: dict[int, float] = {}
        self._coming = False                             # a cover is still coming up
        self._then = 0.0
        self._clock = QTimer(self)
        self._clock.setTimerType(Qt.TimerType.PreciseTimer)
        self._clock.setInterval(8)
        self._clock.timeout.connect(self._step)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        pictures.came.connect(self._pictured)
        hub.changed.connect(self.update)

    def put(self, things: list[Thing]) -> None:
        """Have other things in it."""
        self.things = things
        self.over, self.at = -1, min(self.at, len(things) - 1)
        self._near.clear()
        self.fit()
        self.update()

    def fit(self) -> None:
        """Be as tall as it has to be."""

    # ── what moves ──
    def _pictured(self) -> None:
        self._coming = True
        self.go_on()
        self.update()

    def go_on(self) -> None:
        if not self._clock.isActive() and self.isVisible():
            self._then = time.monotonic()
            self._clock.start()

    def pass_time(self, seconds: float) -> bool:
        """Move everything on. ``False`` once all of it has arrived."""
        share, on = 1 - math.exp(-seconds * 16), False
        for i in {*self._near, self.over} - {-1}:
            to, now = 1.0 if i == self.over else 0.0, self._near.get(i, 0.0)
            now += (to - now) * share
            if abs(to - now) < 0.01:
                now = to
            else:
                on = True
            if now:
                self._near[i] = now
            else:
                self._near.pop(i, None)
        return on

    def _step(self) -> None:
        now = time.monotonic()
        on = self.pass_time(min(0.05, now - self._then))
        self._then = now
        coming, self._coming = self._coming, False       # painting says whether there is more to come
        self.update()
        if not on and not coming:
            self._clock.stop()

    def near(self, i: int) -> float:
        return max(self._near.get(i, 0.0), 1.0 if i == self.at and self.hasFocus() else 0.0)

    # ── where everything is ──
    def box(self, i: int) -> QRectF:
        raise NotImplementedError

    def shown(self) -> int:
        return len(self.things)

    def found(self, pos: QPointF) -> int:
        return next((i for i in range(self.shown()) if self.box(i).contains(pos)), -1)

    def plays(self, thing: Thing) -> bool:
        now = self.hub.now.track
        return now is not None and (now.source, now.id) == (thing.source, thing.id) or bool(self.hub.now.of) and self.hub.now.of == thing.title and not thing.played

    def play_at(self, _i: int) -> QPointF | None:
        """Where its play button is."""
        return None

    def more_at(self, _i: int) -> QPointF | None:
        """And where the one for its menu is."""
        return None

    @staticmethod
    def _on(pos: QPointF, middle: QPointF | None, reach: float) -> bool:
        return middle is not None and (pos.x() - middle.x()) ** 2 + (pos.y() - middle.y()) ** 2 < reach ** 2

    def _point(self, over: int) -> None:
        if over != self.over:
            self.over = over
            self.go_on()
            self.update()

    def mouseMoveEvent(self, e):                                 # noqa: N802 – Qt
        self._point(self.found(e.position()))

    def leaveEvent(self, _e):                                    # noqa: N802
        self._point(-1)

    def mouseReleaseEvent(self, e):                              # noqa: N802
        i = self.found(e.position())
        if i < 0 or e.button() != Qt.MouseButton.LeftButton:
            return
        if self._on(e.position(), self.more_at(i), 16):
            self.asked.emit(self.things[i], e.globalPosition().toPoint())
        elif self._on(e.position(), self.play_at(i), 23):
            self.played.emit(self.things[i])
        else:
            self.opened.emit(self.things[i])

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
        elif e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and 0 <= self.at < self.shown():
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

    # ── one of them ──
    def _more(self, p: QPainter, middle: QPointF, near: float, *, dark: bool) -> None:
        t, was = theme.current(), p.opacity()
        p.setOpacity(was * near)
        if dark:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 150))
            p.drawEllipse(middle, 14, 14)
        p.drawPixmap(QPointF(middle.x() - 8, middle.y() - 8), icons.pixmap("more", 16, QColor("#ffffff") if dark else t.c("text_muted")))
        p.setOpacity(was)

    def tile(self, p: QPainter, box: QRectF, i: int, side: float) -> None:
        """A cover, and what it is under it."""
        t, thing, near = theme.current(), self.things[i], self.near(i)
        plays, round_ = self.plays(thing), thing.kind == "artist"
        now = self.hub.now
        busy = plays and now.loading and now.playing
        self._coming = self._coming or busy
        art = QRectF(box.left(), box.top(), side, side)
        out = 3 * near
        grown = art.adjusted(-out, -out, out, out)
        r = side / 2 if round_ else t.round(9)
        self._coming = cover(p, grown, thing, self.pictures, r, round_=round_, side=side) or self._coming
        if near > 0.01:
            path = QPainterPath()
            path.addRoundedRect(grown, grown.width() / 2 if round_ else r, grown.width() / 2 if round_ else r)
            p.fillPath(path, QColor(0, 0, 0, round(70 * near)))
            if thing.kind != "folder":
                middle = self.play_at(i)
                was = p.opacity()
                p.setOpacity(was * near)
                round_play(p, middle + QPointF(0, 6 * (1 - near)), 40, pause=plays and now.playing, busy=busy)
                p.setOpacity(was)
                self._more(p, self.more_at(i), near, dark=True)
        elif plays:
            round_play(p, self.play_at(i), 30, pause=now.playing, busy=busy)
        source = self.hub.marked(thing) if self.marks else None
        if source is not None and not round_:
            mark(p, QPointF(grown.left() + 18, grown.top() + 18), 22, source)
        if i == self.at and self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(t.c("accent"), 2))
            p.drawRoundedRect(grown, r, r)
        bold, small = theme.font(9.8, QFont.Weight.DemiBold), theme.font(8.7)
        align = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter if round_ else LEFT
        p.setFont(bold)
        p.setPen(t.c("accent") if plays else t.c("text"))
        p.drawText(QRectF(box.left(), art.bottom() + 8, side, 19), align, QFontMetrics(bold).elidedText(thing.title, Qt.TextElideMode.ElideRight, round(side)))
        p.setFont(small)
        p.setPen(t.c("text_muted"))
        p.drawText(QRectF(box.left(), art.bottom() + 27, side, 17), align, QFontMetrics(small).elidedText(self.hub.tag(thing) if self.named else thing.line, Qt.TextElideMode.ElideRight, round(side)))


class Row(_Painted):
    """Covers beside each other. What does not fit is to the side, and goes there smoothly."""

    LEAST, GAP, WORDS = 152, 18, 48
    MOST = 190

    def __init__(self, things, pictures, hub, parent=None):
        super().__init__(things, pictures, hub, parent)
        self.shift = self._to = 0.0
        self._pressed = 0                                # which of the arrows the pointer is on
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.fit()

    @property
    def side(self) -> float:
        wide = max(self.width(), 320)
        n = max(2, int((wide + self.GAP) // (self.LEAST + self.GAP)))
        return min(self.MOST, (wide - self.GAP * (n - 1)) / n)

    @property
    def most(self) -> float:
        return max(0.0, len(self.things) * (self.side + self.GAP) - self.GAP - self.width() + 6)

    def box(self, i):
        return QRectF(3 + i * (self.side + self.GAP) - self.shift, 4, self.side, self.side + self.WORDS)

    @settled
    def fit(self) -> None:
        tall = round(self.side + self.WORDS + 8)
        if tall != self.height():
            self.setFixedHeight(tall)
        self._to = max(0.0, min(self._to, self.most))
        self.shift = max(0.0, min(self.shift, self.most))

    def resizeEvent(self, e):                                    # noqa: N802
        super().resizeEvent(e)
        self.fit()

    def play_at(self, i):
        box = self.box(i)
        return QPointF(box.left() + self.side - 28, box.top() + self.side - 28)

    def more_at(self, i):
        box = self.box(i)
        return QPointF(box.left() + self.side - 22, box.top() + 22) if self.things[i].kind != "folder" else None

    def pass_time(self, seconds):
        on = super().pass_time(seconds)
        self.shift += (self._to - self.shift) * (1 - math.exp(-seconds * 11))
        if abs(self._to - self.shift) < 0.4:
            self.shift = self._to
            return on
        return True

    def go(self, way: int) -> None:
        """A good part of what can be seen on to the side, and to where a cover begins."""
        each = self.side + self.GAP
        many = max(1, int(self.width() // each) - 1)
        self._to = max(0.0, min(self.most, (round(self._to / each) + way * many) * each))
        self.go_on()

    def _arrow(self, way: int) -> QPointF | None:
        there = self._to > 1 if way < 0 else self._to < self.most - 1
        return QPointF(24 if way < 0 else self.width() - 24, 4 + self.side / 2) if there else None

    def mouseMoveEvent(self, e):                                 # noqa: N802
        pressed = next((way for way in (-1, 1) if self._on(e.position(), self._arrow(way), 22)), 0)
        if pressed != self._pressed:
            self._pressed = pressed
            self.update()
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):                              # noqa: N802
        way = next((way for way in (-1, 1) if self._on(e.position(), self._arrow(way), 22)), 0)
        if way and e.button() == Qt.MouseButton.LeftButton:
            self.go(way)
            return
        super().mouseReleaseEvent(e)

    def wheelEvent(self, e):                                     # noqa: N802
        """Only what goes to the side. Up and down is the page's."""
        by = e.pixelDelta().x() or e.angleDelta().x() * 0.9
        if not by and e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            by = e.angleDelta().y() * 0.9
        if not by or self.most <= 0:
            e.ignore()
            return
        self._to = max(0.0, min(self.most, self._to - by))
        self.go_on()
        e.accept()

    def _see(self, i):
        each = self.side + self.GAP
        self._to = max(0.0, min(self.most, max(min(self._to, i * each), (i + 1) * each - self.width())))
        self.go_on()
        super()._see(i)

    def paintEvent(self, _e):                                    # noqa: N802
        t, p = theme.current(), QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        for i in range(len(self.things)):
            box = self.box(i)
            if box.right() > -10 and box.left() < self.width() + 10:
                self.tile(p, box, i, self.side)
        if self.underMouse():
            for way, name in ((-1, "chevron_left"), (1, "chevron_right")):
                middle = self._arrow(way)
                if middle is not None:
                    p.setPen(QPen(t.c("text", 0.12), 1))
                    p.setBrush(t.c("elevated"))
                    p.drawEllipse(middle, 19, 19)
                    p.drawPixmap(QPointF(middle.x() - 9, middle.y() - 9), icons.pixmap(name, 18, t.c("accent") if self._pressed == way else t.c("text")))
        if self._coming:
            self.go_on()


class Wall(_Painted):
    """All of them, in lines under each other."""

    LEAST, GAP, WORDS, UNDER = 148, 18, 48, 16

    def __init__(self, things, pictures, hub, parent=None):
        super().__init__(things, pictures, hub, parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.fit()

    def _across(self) -> int:
        return max(2, (max(self.width(), 320) + self.GAP) // (self.LEAST + self.GAP))

    @property
    def side(self) -> float:
        n = self._across()
        return (max(self.width(), 320) - 6 - self.GAP * (n - 1)) / n

    def box(self, i):
        n, side = self._across(), self.side
        return QRectF(3 + i % n * (side + self.GAP), 4 + i // n * (side + self.WORDS + self.UNDER), side, side + self.WORDS)

    @settled
    def fit(self) -> None:
        lines = -(-len(self.things) // self._across())
        tall = max(0, round(lines * (self.side + self.WORDS + self.UNDER) - self.UNDER + 8))
        if tall != self.height():
            self.setFixedHeight(tall)

    def resizeEvent(self, e):                                    # noqa: N802
        super().resizeEvent(e)
        self.fit()

    def found(self, pos):
        n, side = self._across(), self.side
        i = int((pos.y() - 4) // (side + self.WORDS + self.UNDER)) * n + int((pos.x() - 3) // (side + self.GAP))
        return i if 0 <= i < len(self.things) and self.box(i).contains(pos) else -1

    play_at, more_at = Row.play_at, Row.more_at

    def paintEvent(self, e):                                     # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        n, each = self._across(), self.side + self.WORDS + self.UNDER
        for i in range(max(0, int((e.rect().top() - 10) // each) * n), min(len(self.things), int(e.rect().bottom() // each + 1) * n)):
            self.tile(p, self.box(i), i, self.side)
        if self._coming:
            self.go_on()


class Quick(_Painted):
    """What was played last, as wide little buttons at the top of the page: the shortest way back to it."""

    TALL, GAP, LEAST = 62, 10, 250

    def __init__(self, things, pictures, hub, parent=None):
        super().__init__(things, pictures, hub, parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.fit()

    def _across(self) -> int:
        return max(1, min(4, (max(self.width(), 300) + self.GAP) // (self.LEAST + self.GAP)))

    def shown(self) -> int:
        n = self._across()
        return min(len(self.things), n * 2)

    def box(self, i):
        n = self._across()
        wide = (max(self.width(), 300) - self.GAP * (n - 1)) / n
        return QRectF(i % n * (wide + self.GAP), i // n * (self.TALL + self.GAP), wide, self.TALL)

    @settled
    def fit(self) -> None:
        lines = -(-self.shown() // self._across())
        tall = max(0, lines * (self.TALL + self.GAP) - self.GAP)
        if tall != self.height():
            self.setFixedHeight(tall)

    def resizeEvent(self, e):                                    # noqa: N802
        super().resizeEvent(e)
        self.fit()

    def play_at(self, i):
        box = self.box(i)
        return QPointF(box.right() - 32, box.center().y())

    def paintEvent(self, _e):                                    # noqa: N802
        t, p = theme.current(), QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        bold, small = theme.font(10, QFont.Weight.DemiBold), theme.font(8.7)
        for i in range(self.shown()):
            box, thing, near = self.box(i), self.things[i], self.near(i)
            plays, r = self.plays(thing), t.round(9)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.c("text", 0.06 + 0.05 * near))
            p.drawRoundedRect(box, r, r)
            art = QRectF(box.left(), box.top(), box.height(), box.height())
            self._coming = cover(p, art, thing, self.pictures, r) or self._coming
            source = self.hub.marked(thing) if self.marks else None
            if source is not None:
                mark(p, QPointF(art.left() + 13, art.top() + 13), 18, source)
            x, right = art.right() + 14, box.right() - (56 if near > 0.01 or plays else 14)
            p.setFont(bold)
            p.setPen(t.c("accent") if plays else t.c("text"))
            p.drawText(QRectF(x, box.top() + 11, right - x, 20), LEFT, QFontMetrics(bold).elidedText(thing.title, Qt.TextElideMode.ElideRight, round(right - x)))
            p.setFont(small)
            p.setPen(t.c("text_muted"))
            p.drawText(QRectF(x, box.top() + 32, right - x, 18), LEFT, QFontMetrics(small).elidedText(self.hub.tag(thing), Qt.TextElideMode.ElideRight, round(right - x)))
            if near > 0.01 or plays:
                p.setOpacity(max(near, 1.0 if plays else 0.0))
                busy = plays and self.hub.now.loading and self.hub.now.playing
                self._coming = self._coming or busy
                round_play(p, self.play_at(i), 36, pause=plays and self.hub.now.playing, busy=busy)
                p.setOpacity(1.0)
        if self._coming:
            self.go_on()


class Songs(_Painted):
    """Songs under each other, with who they are by, what they are on and how long they are."""

    TALL = 54
    liked = Signal(object)

    def __init__(self, things, pictures, hub, parent=None, *, covers: bool = True, tagged: bool = False):
        super().__init__(things, pictures, hub, parent)
        self.covers, self.tagged = covers, tagged
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.fit()

    def fit(self) -> None:
        self.setFixedHeight(len(self.things) * self.TALL)

    def box(self, i):
        return QRectF(0, i * self.TALL, self.width(), self.TALL)

    def found(self, pos):
        i = int(pos.y() // self.TALL)
        return i if 0 <= i < len(self.things) and pos.y() >= 0 else -1

    def _heart(self, i: int) -> QRectF:
        return QRectF(self.width() - 128, i * self.TALL + self.TALL / 2 - 14, 28, 28)

    def more_at(self, i):
        return QPointF(self.width() - 22, i * self.TALL + self.TALL / 2)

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
        bold, small = theme.font(10.2, QFont.Weight.Medium), theme.font(8.9)
        album = wide > 720 and self.covers               # on an album's own page it is known
        for i in range(max(0, e.rect().top() // self.TALL), min(len(self.things), e.rect().bottom() // self.TALL + 1)):
            thing, box, plays, near = self.things[i], self.box(i), self.plays(self.things[i]), self.near(i)
            ink = t.c("text")
            if near > 0.01:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(t.c("text", 0.075 * near))
                p.drawRoundedRect(box.adjusted(0, 1, 0, -1), t.round(8), t.round(8))
            if plays:
                ink = t.c("accent")
            x = 8.0
            playing = plays and self.hub.now.playing
            busy = playing and self.hub.now.loading
            self._coming = self._coming or busy
            if self.covers:
                art = QRectF(x, box.center().y() - 20, 40, 40)
                self._coming = cover(p, art, thing, self.pictures, t.round(6)) or self._coming
                if near > 0.01 or plays:
                    path = QPainterPath()
                    path.addRoundedRect(art, t.round(6), t.round(6))
                    p.setOpacity(1.0 if plays else near)
                    p.fillPath(path, QColor(0, 0, 0, 135))
                    if busy:
                        wheel(p, art.center(), 18, QColor("#ffffff"), 2.2)
                    else:
                        p.drawPixmap(QPointF(art.center().x() - 9, art.center().y() - 9), icons.pixmap("pause" if playing and near > 0.5 else "volume" if playing else "play", 18, QColor("#ffffff")))
                    p.setOpacity(1.0)
                x += 54
            else:
                p.setFont(small)
                p.setPen(t.c("text_faint"))
                if busy:
                    wheel(p, QPointF(x + 12, box.center().y()), 15, ink, 2.0)
                elif near > 0.4 or plays:
                    p.drawPixmap(QPointF(x + 5, box.center().y() - 7), icons.pixmap("pause" if playing and near > 0.4 else "volume" if playing else "play", 14, ink))
                else:
                    p.drawText(QRectF(x, box.top(), 26, box.height()), Qt.AlignmentFlag.AlignCenter, str(i + 1))
                x += 40
            end = wide - 140
            room = (end - x) * (0.58 if album else 1.0) - 12
            line = self.hub.tag(thing) if self.tagged and self.named else thing.line
            source = self.hub.marked(thing) if self.tagged and self.marks and self.covers else None
            if source is not None:
                mark(p, QPointF(art.right() - 1, art.bottom() - 1), 16, source)
            p.setFont(bold)
            p.setPen(ink)
            p.drawText(QRectF(x, box.top() + (8 if line else 0), room, 20 if line else box.height()), LEFT, QFontMetrics(bold).elidedText(thing.title, Qt.TextElideMode.ElideRight, round(room)))
            p.setFont(small)
            p.setPen(t.c("text_muted"))
            if line:
                p.drawText(QRectF(x, box.top() + 28, room, 18), LEFT, QFontMetrics(small).elidedText(line, Qt.TextElideMode.ElideRight, round(room)))
            if album and thing.album:
                p.drawText(QRectF(x + room + 12, box.top(), end - x - room - 12, box.height()), LEFT, QFontMetrics(small).elidedText(thing.album, Qt.TextElideMode.ElideRight, round(end - x - room - 16)))
            source = self.hub.source(thing.source)
            if source is not None and source.can_like(thing) and (source.liked(thing) or near > 0.01):
                loved = bool(source.liked(thing))
                heart = self._heart(i)
                p.setOpacity(1.0 if loved else near)
                p.drawPixmap(QPointF(heart.center().x() - 8, heart.center().y() - 8), icons.pixmap("heart_filled" if loved else "heart", 16, t.c("accent") if loved else t.c("text_muted")))
                p.setOpacity(1.0)
            if thing.seconds:
                p.drawText(QRectF(wide - 96, box.top(), 52, box.height()), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, clock(thing.seconds))
            if near > 0.01:
                self._more(p, self.more_at(i), near, dark=False)
        if self._coming:
            self.go_on()


class Line(QWidget):
    """How far something is, to be dragged. ``moved`` while it is, and ``let_go`` with where."""

    moved = Signal(float)
    let_go = Signal(float)

    def __init__(self, parent=None, *, says: Callable[[float], str] | None = None):
        super().__init__(parent)
        self.share, self._dragged, self._says = 0.0, None, says
        self.live = True
        self.endless = False                                     # it goes on, and nobody knows until when
        self.setFixedHeight(18)
        self.setMinimumWidth(60)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    @property
    def dragging(self) -> bool:
        return self._dragged is not None

    def put(self, share: float, live: bool = True, *, endless: bool = False) -> None:
        if (share, live, endless) != (self.share, self.live, self.endless):
            self.share, self.live, self.endless = share, live, endless
            self.setCursor(Qt.CursorShape.PointingHandCursor if live else Qt.CursorShape.ArrowCursor)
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
        if self.endless:                                         # all of it, and fading towards an end that is not known
            light = QLinearGradient(bar.topLeft(), bar.topRight())
            light.setColorAt(0.0, t.c("accent", 0.75))
            light.setColorAt(1.0, t.c("accent", 0.0))
            p.setBrush(light)
            p.drawRoundedRect(bar, 2, 2)
            return
        p.setBrush(t.c("accent") if lit else t.c("text", 0.75 if self.live else 0.3))
        p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(4.0, bar.width() * share), 4), 2, 2)
        if lit:
            p.setBrush(t.c("text"))
            p.drawEllipse(QPointF(bar.left() + bar.width() * share, bar.center().y()), 6, 6)


class Tabs(QWidget):
    """The parts of the page, with a light that goes from one to the next."""

    chosen = Signal(str)

    def __init__(self, parts: list[tuple[str, str]], parent=None):
        super().__init__(parent)
        self.parts, self.at, self._over = parts, "", -1
        self._light: list[float] = []
        self._then = 0.0
        self._clock = QTimer(self)
        self._clock.setTimerType(Qt.TimerType.PreciseTimer)
        self._clock.setInterval(8)
        self._clock.timeout.connect(self._step)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setFixedHeight(36)
        self.setFixedWidth(round(self._boxes()[-1].right()) + 1)

    def _boxes(self) -> list[QRectF]:
        metrics, x, out = QFontMetrics(theme.font(10.5, QFont.Weight.DemiBold)), 0.0, []
        for _key, words in self.parts:
            wide = metrics.horizontalAdvance(words) + 28
            out.append(QRectF(x, 1, wide, 34))
            x += wide + 4
        return out

    def put(self, key: str) -> None:
        if key != self.at:
            self.at = key
            self._then = time.monotonic()
            self._clock.start()
            self.update()

    def _step(self) -> None:
        i = next((i for i, (key, _w) in enumerate(self.parts) if key == self.at), -1)
        now = time.monotonic()
        share, self._then = 1 - math.exp(-(now - self._then) * 18), now
        if i >= 0:
            to = [self._boxes()[i].left(), self._boxes()[i].width()]
            self._light = [a + (b - a) * share for a, b in zip(self._light, to, strict=True)] if self._light else to
            if all(abs(a - b) < 0.4 for a, b in zip(self._light, to, strict=True)):
                self._light = to
                self._clock.stop()
        else:
            self._light = []
            self._clock.stop()
        self.update()

    def mouseMoveEvent(self, e):                                 # noqa: N802
        self._over = next((i for i, box in enumerate(self._boxes()) if box.contains(e.position())), -1)
        self.update()

    def leaveEvent(self, _e):                                    # noqa: N802
        self._over = -1
        self.update()

    def mouseReleaseEvent(self, e):                              # noqa: N802
        i = next((i for i, box in enumerate(self._boxes()) if box.contains(e.position())), -1)
        if i >= 0 and e.button() == Qt.MouseButton.LeftButton:
            self.chosen.emit(self.parts[i][0])

    def keyPressEvent(self, e):                                  # noqa: N802
        way = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(e.key(), 0)
        i = next((i for i, (key, _w) in enumerate(self.parts) if key == self.at), 0) + way
        if way and 0 <= i < len(self.parts):
            self.chosen.emit(self.parts[i][0])
        else:
            super().keyPressEvent(e)

    def paintEvent(self, _e):                                    # noqa: N802
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = min(17.0, t.round(17))
        if self._light:
            p.setPen(QPen(t.c("accent"), 1.5) if self.hasFocus() else Qt.PenStyle.NoPen)
            p.setBrush(t.c("text", 0.11))
            p.drawRoundedRect(QRectF(self._light[0], 1, self._light[1], 34), r, r)
        p.setFont(theme.font(10.5, QFont.Weight.DemiBold))
        for i, ((key, words), box) in enumerate(zip(self.parts, self._boxes(), strict=True)):
            p.setPen(t.c("text") if key == self.at or i == self._over else t.c("text_muted"))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, words)


class MarkChip(QAbstractButton):
    """A choice with the mark of a source on it, or with one of Playrax's icons."""

    def __init__(self, words: str, source=None, icon: str = "", parent=None):
        super().__init__(parent)
        self.setText(words)
        self.source, self.icon_name = source, icon
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFixedHeight(32)

    def _font(self) -> QFont:
        return theme.font(9.4, QFont.Weight.DemiBold)

    def sizeHint(self) -> QSize:                                 # noqa: N802 – Qt
        return QSize(QFontMetrics(self._font()).horizontalAdvance(self.text()) + (46 if self.source is not None or self.icon_name else 28), 32)

    minimumSizeHint = sizeHint                                   # noqa: N815

    def paintEvent(self, _e):                                    # noqa: N802
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on, near = self.isChecked(), self.underMouse() or self.hasFocus()
        r = min(16.0, t.round(16))
        p.setPen(QPen(t.c("accent") if on or self.hasFocus() else t.c("text", 0.14), 1))
        p.setBrush(t.c("accent", 0.22) if on else t.c("text", 0.09 if near else 0.04))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), r, r)
        x = 14.0
        if self.source is not None:
            mark(p, QPointF(18, 16), 19, self.source)
            x = 33
        elif self.icon_name:
            p.drawPixmap(QPointF(11, 8.5), icons.pixmap(self.icon_name, 15, t.c("text") if on else t.c("text_muted")))
            x = 32
        p.setFont(self._font())
        p.setPen(t.c("text") if on or near else t.c("text_muted"))
        p.drawText(QRectF(x, 0, self.width() - x - 4, 32), LEFT, self.text())


def empty_words(found) -> str:
    return found.trouble or tr("music_nothing_here")


__all__ = ["Line", "MarkChip", "Pictures", "Quick", "Row", "SIGNS", "Songs", "Tabs", "Wall", "cover", "empty_words", "mark", "round_play", "wheel"]
