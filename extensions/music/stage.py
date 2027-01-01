"""What is playing, over the whole page: its cover on a soft picture of itself, everything there is to press, and what comes next."""

from __future__ import annotations

import shiboken6
from PySide6.QtCore import QEasingCurve, QPointF, QRect, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from playrax.api import theme, tr
from playrax.api.ui import ElidedLabel, IconButton, ScrollArea, label

from .bar import PlayButton, plain, sign
from .model import Thing, clock, songs as counted
from .widgets import Line, Songs, cover, mark

#: From how wide on the queue is beside the cover, and not under it.
BESIDE = 900
#: How large the cover gets, and how small.
LARGEST, SMALLEST = 480, 150
#: How long one background takes to become the next, in milliseconds.
MELTS = 700


def soft(path: str) -> QImage:
    """A cover as nothing but its colours: scaled right down and spread out again. On a worker."""
    img = QImage(path)
    if img.isNull():
        return img
    img = img.scaled(QSize(9, 9), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    for side in (18, 36, 72, 144, 288, 576):             # twice as large each time: in one step the squares it was can be seen
        img = img.scaled(QSize(side, side), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return img.convertToFormat(QImage.Format.Format_RGB32)


class Behind:
    """The soft picture behind all of the page. It goes over into the next one, and is only made anew for another size or another song."""

    def __init__(self, page):
        self.page, self.hub = page, page.hub
        self._made: dict[str, QPixmap | None] = {}
        self._cut: dict[tuple, QPixmap] = {}
        self.path, self.last = "", ""
        self.share = 1.0
        self._run = QVariantAnimation(page)
        self._run.setDuration(MELTS)
        self._run.setStartValue(0.0)
        self._run.setEndValue(1.0)
        self._run.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._run.valueChanged.connect(self._step)

    def look(self) -> None:
        """Have it be of what is playing now."""
        path = self.hub.covers.of(self.hub.now.track)
        if not path or path == self.path:
            return
        if path not in self._made:
            while len(self._made) > 12:
                self._made.pop(next(iter(self._made)))
            self._made[path] = None

            def done(img: QImage) -> None:
                self._made[path] = QPixmap.fromImage(img) if not img.isNull() else None
                if shiboken6.isValid(self.page):
                    self.look()
            self.hub.api.jobs.run_async(soft, path, on_done=done)
        if self._made[path] is None:
            return                                       # until it is there the one before stays
        self.last, self.path = self.path, path
        self._cut = {k: v for k, v in self._cut.items() if k[0] in (self.last, self.path)}
        self._run.stop()
        if self.page.isVisible() and self.last:
            self._run.start()
        else:
            self._step(1.0)

    def _step(self, share: float) -> None:
        self.share = float(share)
        self.page.update()
        self.page.stage.update()

    def _fitted(self, path: str) -> QPixmap | None:
        """It over all of the page, darkened or lightened so that everything on it can be read."""
        size, dpr, t = self.page.size(), self.page.devicePixelRatioF(), theme.current()
        key = (path, size.width(), size.height(), dpr, t.base)
        if key not in self._cut:
            source = self._made.get(path)
            if source is None:
                return None
            pix = QPixmap(size * dpr)
            pix.setDevicePixelRatio(dpr)
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            box = QRectF(0, 0, size.width(), size.height())
            side = max(box.width(), box.height())        # it is square, and stays so
            p.drawPixmap(QRectF(box.center().x() - side / 2, box.center().y() - side / 2, side, side), source, QRectF(source.rect()))
            shade = QLinearGradient(box.topLeft(), box.bottomLeft())
            for at, much in ((0.0, 0.58), (0.55, 0.66), (1.0, 0.84)):
                colour = QColor(t.c("base"))
                colour.setAlphaF(much)
                shade.setColorAt(at, colour)
            p.fillRect(box, shade)
            p.end()
            self._cut = {k: v for k, v in self._cut.items() if k[1:] == key[1:]}
            self._cut[key] = pix
        return self._cut[key]

    def paint(self, on: QWidget, down: int = 0) -> None:
        """``down`` is how far ``on`` is from the top of the page."""
        p = QPainter(on)
        for path, share in ((self.last, 1.0), (self.path, self.share)):
            pix = self._fitted(path) if path and (path != self.last or self.share < 1.0) else None
            if pix is not None:
                p.setOpacity(share)
                p.drawPixmap(0, -down, pix)
        p.end()


class Art(QWidget):
    """The cover, with a shadow. It draws back a little while nothing plays."""

    pressed = Signal()
    ROUND = 34                                            # the room there is for the shadow

    def __init__(self, stage: "Stage"):
        super().__init__(stage)
        self.stage, self.share = stage, 1.0
        self._shadow: tuple[tuple, QPixmap] | None = None
        self._run = QVariantAnimation(self)
        self._run.setDuration(320)
        self._run.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._run.valueChanged.connect(self._step)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("")
        stage.pictures.came.connect(self.update)

    def _step(self, share) -> None:
        self.share = float(share)
        self.update()

    def rest(self, on: bool, *, at_once: bool = False) -> None:
        to = 0.93 if on else 1.0
        if at_once or not self.isVisible():
            self._run.stop()
            self._run.setEndValue(to)
            self._step(to)
        elif self._run.endValue() != to:
            self._run.stop()
            self._run.setStartValue(self.share)
            self._run.setEndValue(to)
            self._run.start()

    def mouseReleaseEvent(self, e):                              # noqa: N802 – Qt
        if e.button() == Qt.MouseButton.LeftButton:
            self.pressed.emit()

    def _shade(self, side: float, r: float) -> QPixmap:
        key = (round(side), round(r), self.devicePixelRatioF(), theme.current().dark)
        if self._shadow is None or self._shadow[0] != key:
            pix = QPixmap(self.size() * key[2])
            pix.setDevicePixelRatio(key[2])
            pix.fill(Qt.GlobalColor.transparent)
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 7 if theme.current().dark else 4))
            box = QRectF((self.width() - side) / 2, (self.height() - side) / 2 + 6, side, side)
            for out in (28, 26, 24, 21, 18, 15, 12, 9, 7, 5, 3, 2, 1):
                p.drawRoundedRect(box.adjusted(-out, -out, out, out), r + out, r + out)
            p.end()
            self._shadow = (key, pix)
        return self._shadow[1]

    def paintEvent(self, _e):                                    # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        whole = min(self.width(), self.height()) - 2 * self.ROUND
        side, r = whole * self.share, theme.current().round(14)
        middle = QRectF(self.rect()).center()
        p.drawPixmap(0, 0, self._shade(whole, r))
        if cover(p, QRectF(middle.x() - side / 2, middle.y() - side / 2, side, side), self.stage.hub.now.track, self.stage.pictures, r, side=whole):
            QTimer.singleShot(12, self, self.update)


class From(QWidget):
    """Where it is played from: the source's mark, and what it is out of."""

    def __init__(self, hub, parent=None):
        super().__init__(parent)
        self.hub = hub
        self.setFixedHeight(22)

    def words(self) -> str:
        now, source = self.hub.now, self.hub.current
        if source is None:
            return ""
        first = now.asks or tr("music_loading_from" if now.loading else "music_playing_from", name=source.name)
        return "  ·  ".join(filter(None, [first, now.of if now.track is not None and now.of not in (now.track.album, "") else ""]))

    def paintEvent(self, _e):                                    # noqa: N802
        source = self.hub.current
        if source is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        mark(p, QPointF(10, 11), 19, source)
        font = theme.font(9.2)
        p.setFont(font)
        p.setPen(theme.current().c("text_muted"))
        p.drawText(QRectF(28, 0, self.width() - 28, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, p.fontMetrics().elidedText(self.words(), Qt.TextElideMode.ElideRight, self.width() - 28))


class Stage(QWidget):
    """The part of the page called "Now playing". Where everything goes is worked out by hand: beside each other where there is room, and otherwise under each other."""

    def __init__(self, page):
        super().__init__()
        self.page, self.hub, self.pictures = page, page.hub, page.pictures
        hub = self.hub
        self.art = Art(self)
        self.art.pressed.connect(hub.toggle)
        self.source = From(hub, self)
        self.title = ElidedLabel("", size=20, bold=True)
        self.by = ElidedLabel("", size=11.5)
        self.album = ElidedLabel("", role="muted", size=10)
        self.heart = IconButton("heart", tr("music_like"), 38, 20)
        self.more = IconButton("more", tr("music_more"), 38, 20)
        self.line = Line(says=lambda share: clock(share * hub.now.length))
        self.gone, self.left = label("0:00", "muted", size=8.8), label("0:00", "muted", size=8.8)
        self.left.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.shuffle, self.before = IconButton("shuffle", tr("music_shuffle"), 40, 19), IconButton("previous", tr("music_previous"), 46, 25)
        self.play = PlayButton(hub, 64)
        self.after, self.repeat = IconButton("next", tr("music_next"), 46, 25), IconButton("repeat", tr("music_repeat"), 40, 19)
        self.quiet = IconButton("volume", tr("music_volume"), 32, 16)
        self.volume = Line(says=lambda share: f"{round(share * 100)} %")
        self.volume.setProperty("wheel", True)
        self.away = IconButton("close", tr("music_close"), 32, 13)
        self.next = label(tr("music_up_next"), size=14, bold=True)
        self.many = label("", "muted", size=9.4)
        self.queue = ScrollArea()
        self.queue.setWidgetResizable(True)
        self.queue.setFrameShape(ScrollArea.Shape.NoFrame)
        self.queue.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.listed = Songs([], self.pictures, hub)
        self.queue.setWidget(self.listed)
        for one in (self.title, self.by, self.album, self.heart, self.more, self.line, self.gone, self.left, self.shuffle, self.before, self.play, self.after, self.repeat, self.quiet, self.volume, self.away,
                    self.next, self.many, self.queue):
            one.setParent(self)
        for one in (self.heart, self.more, self.shuffle, self.before, self.after, self.repeat, self.quiet, self.away):
            plain(one)
        self._loud = 0.5
        for one, run in ((self.heart, hub.like), (self.shuffle, hub.shuffle), (self.before, hub.previous), (self.after, hub.next), (self.repeat, hub.repeat), (self.away, hub.put_away), (self.quiet, self._hush),
                         (self.more, lambda: page._menu(hub.now.track, self.more.mapToGlobal(self.more.rect().bottomLeft())) if hub.now.track is not None else None)):
            one.clicked.connect(lambda _=False, run=run: run())
        self.play.pressed.connect(hub.toggle)
        self.line.let_go.connect(lambda share: hub.seek(share * hub.now.length))
        self.line.moved.connect(lambda share: self.gone.setText(clock(share * hub.now.length)))
        self.volume.moved.connect(hub.set_volume)
        self.volume.let_go.connect(hub.set_volume)
        self.listed.opened.connect(lambda t: hub.current.jump(self._place(t)) if hub.current is not None else None)
        self.listed.asked.connect(self._queue_menu)
        self.listed.liked.connect(page.ext.like)
        self._up: tuple = ()
        self._song = None
        self._clock = QTimer(self)
        self._clock.setInterval(500)
        self._clock.timeout.connect(self._tick)
        self.pictures.came.connect(self.update)

    def _place(self, thing: Thing) -> int:
        return next((i for i, one in enumerate(self.listed.things) if one is thing), 0)

    def _queue_menu(self, thing: Thing, pos) -> None:
        source, i = self.hub.current, self._place(thing)
        first = [(tr("music_unqueue"), lambda: source.drop(i))] if source is not None and source.drops else []
        self.page._menu(thing, pos, first)

    def _hush(self) -> None:
        loud = self.hub.now.volume or 0.0
        self._loud = loud or self._loud
        self.hub.set_volume(0.0 if loud > 0 else self._loud)

    # ── what it says ──
    def refresh(self) -> None:
        hub, now = self.hub, self.hub.now
        track = now.track
        if track is None:
            self._clock.stop()
            return
        up = hub.current.upcoming() if hub.current is not None else []
        for words, said in ((self.title, tr("music_advert") if now.advert else track.title), (self.by, track.by or track.note), (self.album, track.album)):
            if words.fullText() != said:
                words.setText(said)
        sign(self.heart, "heart_filled" if now.liked else "heart", bool(now.liked))
        sign(self.shuffle, "shuffle", bool(now.shuffle))
        sign(self.repeat, "repeat_one" if now.repeat == "one" else "repeat", now.repeat in ("all", "one"))
        for one, there in ((self.heart, now.liked is not None), (self.shuffle, now.shuffle is not None), (self.repeat, now.repeat is not None), (self.quiet, now.volume is not None), (self.volume, now.volume is not None),
                           (self.line, now.length > 0 or now.endless), (self.gone, now.length > 0 or now.endless), (self.left, now.length > 0 or now.endless)):
            one.setVisible(there)
        self.before.setEnabled(now.returns)
        self.after.setEnabled(now.skips)
        if now.volume is not None and not self.volume.dragging:
            self.volume.put(now.volume)
        signs = tuple((t.source, t.id, t.title, t.cover) for t in up)
        if signs != self._up:
            self._up = signs
            self.listed.put(up)
            long = sum(t.seconds for t in up)
            self.many.setText("  ·  ".join(filter(None, [counted(len(up)) if up else "", self._long(long) if up and all(t.seconds for t in up) else ""])))
        if self._song != (track.source, track.id):
            self._song = (track.source, track.id)
            self.queue.verticalScrollBar().setValue(0)
        self.art.rest(not now.playing)
        self.art.update()
        self.source.update()
        self.play.update()
        self.play.setToolTip(tr("music_loading") if now.loading else tr("music_pause" if now.playing else "music_play"))
        self.arrange()
        self._tick()
        self._clock.start() if now.playing else self._clock.stop()

    @staticmethod
    def _long(seconds: float) -> str:
        hours, minutes = int(seconds // 3600), round(seconds % 3600 / 60)
        return tr("music_hours", hours=hours, minutes=minutes) if hours else tr("music_minutes", minutes=max(1, minutes))

    def _tick(self) -> None:
        now = self.hub.now
        if now.endless:
            self.line.put(0.0, False, endless=True)
            self.gone.setText(clock(now.position))
            self.left.setText(tr("music_live"))
        elif now.length > 0 and not self.line.dragging:
            self.line.put(now.share, now.seeks)
            self.gone.setText(clock(now.position))
            self.left.setText(clock(now.length))

    # ── where it goes ──
    def arrange(self) -> None:
        wide, tall, up = self.width(), self.height(), bool(self._up)
        if wide < 100 or tall < 100:
            return
        beside = wide >= BESIDE or not up
        edge = 36 if wide > 700 else 22
        if beside:
            half = wide * 0.47 if up else float(wide)
            side = max(SMALLEST, min(LARGEST, half - 2 * edge, tall - 322))
            block = max(side, min(400.0, half - 2 * edge))
            x, y = (half - block) / 2 + (10 if up else 0), max(8.0, (tall - side - 292) / 2)
            self._put(self.art, x + (block - side) / 2 - Art.ROUND, y - Art.ROUND, side + 2 * Art.ROUND, side + 2 * Art.ROUND)
            self._controls(x, y + side + 22, block)
            listed = QRectF(half + 14, 14, min(760.0, wide - half - 14 - edge), tall - 14)
        else:
            side = max(SMALLEST, min(260.0, wide * 0.32, tall * 0.42))
            self._put(self.art, edge - Art.ROUND, 14 - Art.ROUND, side + 2 * Art.ROUND, side + 2 * Art.ROUND)
            foot = self._controls(edge + side + 26, 14 + max(0.0, (side - 236) / 2), wide - 2 * edge - side - 26)
            top = max(14 + side, foot) + 16
            listed = QRectF(edge, top, wide - 2 * edge, tall - top)
        for one in (self.next, self.many, self.queue):
            one.setVisible(up and listed.height() > 90)
        self.next.adjustSize()
        self._put(self.next, listed.left() + 8, listed.top(), self.next.sizeHint().width() + 4, 30)
        self._put(self.many, listed.left() + 8 + self.next.width() + 12, listed.top() + 2, listed.width() - self.next.width() - 24, 28)
        self._put(self.queue, listed.left(), listed.top() + 38, listed.width(), listed.height() - 38)

    @staticmethod
    def _put(one: QWidget, x: float, y: float, wide: float, tall: float) -> None:
        box = QRect(round(x), round(y), max(1, round(wide)), max(1, round(tall)))
        if one.geometry() != box:
            one.setGeometry(box)

    def _controls(self, x: float, y: float, wide: float) -> float:
        """The words, the line and the buttons, under each other. Answers with where that ends."""
        begun, ends = y, x + wide
        self._put(self.source, x, y, wide, 22)
        y += 28
        right = ends
        for one, there in ((self.more, True), (self.heart, self.heart.isVisibleTo(self))):
            one.setVisible(there)
            if there:
                self._put(one, right - 38 + 8, y + 4, 38, 38)
                right -= 40
        self._put(self.title, x, y, right - x, 34)
        y += 35
        self._put(self.by, x, y, right - x, 22)
        y += 23
        self.album.setVisible(bool(self.album.fullText()))
        if self.album.fullText():
            self._put(self.album, x, y, right - x, 20)
        y += 26
        self._put(self.line, x - 6, y, wide + 12, 18)
        self._put(self.gone, x, y + 17, 70, 18)
        self._put(self.left, ends - 70, y + 17, 70, 18)
        y += 36 if self.line.isVisibleTo(self) else 4
        middle, line = x + wide / 2, y + 34
        self._put(self.play, middle - 32, y + 2, 64, 64)
        for one, off, size in ((self.before, -66, 46), (self.after, 66, 46), (self.shuffle, -120, 40), (self.repeat, 120, 40)):
            self._put(one, middle + off - size / 2, line - size / 2, size, size)
        y += 74
        self._put(self.quiet, x - 8, y, 32, 32)
        self._put(self.volume, x + 24, y + 7, min(160.0, wide * 0.42), 18)
        self._put(self.away, ends - 24, y, 32, 32)
        return max(begun, y + 32)

    def resizeEvent(self, e):                                    # noqa: N802
        super().resizeEvent(e)
        self.arrange()

    def showEvent(self, e):                                      # noqa: N802
        super().showEvent(e)
        self.art.rest(not self.hub.now.playing, at_once=True)
        self.refresh()

    def hideEvent(self, e):                                      # noqa: N802
        super().hideEvent(e)
        self._clock.stop()

    def paintEvent(self, _e):                                    # noqa: N802
        self.page.behind.paint(self, self.y() + (self.parentWidget().y() if self.parentWidget() is not self.page else 0))


__all__ = ["Stage", "soft"]
