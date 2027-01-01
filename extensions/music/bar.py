"""What is playing, along the bottom of the window. It is there for as long as there is something."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import icons, theme, tr
from playrax.api.ui import ElidedLabel, IconButton, label

from .model import clock
from .widgets import Line, cover, mark, round_play


class CoverOf(QWidget):
    """The cover of what is playing. Pressing it opens the page that is all about that."""

    pressed = Signal()

    def __init__(self, hub, pictures, side: int = 0, parent=None):
        super().__init__(parent)
        self.hub, self.pictures = hub, pictures
        if side:
            self.setFixedSize(side, side)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        pictures.came.connect(self.update)

    def mouseReleaseEvent(self, e):                              # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton:
            self.pressed.emit()

    def paintEvent(self, _e):                                    # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        side = min(self.width(), self.height())
        track = self.hub.now.track
        if cover(p, QRectF(0, 0, side, side), track, self.pictures, theme.current().round(7 if side < 100 else 12)):
            QTimer.singleShot(12, self.update)           # it is still coming up
        source = self.hub.marked(track) if track is not None and self.hub.api.config.get("marks") is not False else None
        if source is not None:
            mark(p, QPointF(side - 11, side - 11), 18, source)


class PlayButton(QWidget):
    pressed = Signal()

    def __init__(self, hub, side: int = 40, parent=None):
        super().__init__(parent)
        self.hub = hub
        self.setFixedSize(QSize(side, side))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)

    def mouseReleaseEvent(self, e):                              # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton:
            self.pressed.emit()

    def keyPressEvent(self, e):                                  # noqa: N802
        if e.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.pressed.emit()
        else:
            super().keyPressEvent(e)

    def paintEvent(self, _e):                                    # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        now = self.hub.now
        busy = now.playing and now.loading
        round_play(p, QRectF(self.rect()).center(), self.width() * (0.95 if self.underMouse() or self.hasFocus() else 0.875), pause=now.playing, busy=busy)
        if busy:
            QTimer.singleShot(16, self.update)           # it goes round for as long as it has to be waited for


def plain(button: IconButton) -> IconButton:
    """Without a box round it: here are a dozen beside each other."""
    theme.styled(button, lambda t: f"QToolButton{{border:none;background:transparent;border-radius:{t.round(8):g}px;}}QToolButton:hover{{background:{t.rgba('text', 0.10)};}}")
    return button


def sign(button: IconButton, name: str, on: bool) -> None:
    """Lit when it is on. The icon is drawn in the accent, which a stylesheet cannot do to it."""
    wanted = (name, on, theme.current().accent)
    if getattr(button, "_is", None) != wanted:
        button._is = wanted
        button._icon_name = icons.icon(name, button.iconSize().width(), theme.current().c("accent")) if on else name
        button.refresh_icon()


class Bar(QWidget):
    def __init__(self, hub, pictures, show, parent=None):
        """``show(what)`` opens the page at ``"now"``."""
        super().__init__(parent)
        self.hub = hub
        self.setFixedHeight(74)
        # Three parts that are put in their places by hand: what stands on one side is never as wide as what stands on
        # the other, and the buttons are to be in the middle of the bar, not in the middle of what the two leave over.
        self._sides = [QWidget(self) for _ in range(3)]
        row = QHBoxLayout(self._sides[0])
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)

        self.cover = CoverOf(hub, pictures, 54)
        self.cover.setToolTip(tr("music_now"))
        self.cover.pressed.connect(lambda: show("now"))
        row.addWidget(self.cover)
        self.words = QWidget()                            # as wide as what it says, for the heart to be beside that
        words = QVBoxLayout(self.words)
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(1)
        words.addStretch()
        self.title, self.by = ElidedLabel("", size=10.5, bold=True), ElidedLabel("", role="muted", size=9)
        words.addWidget(self.title)
        words.addWidget(self.by)
        words.addStretch()
        left = QHBoxLayout()
        left.setSpacing(6)
        left.addWidget(self.words, 100)
        self.heart = IconButton("heart", tr("music_like"), 32, 17)
        self.heart.clicked.connect(hub.like)
        left.addWidget(self.heart)
        left.addStretch(1)
        row.addLayout(left, 1)

        middle = QVBoxLayout(self._sides[1])
        middle.setContentsMargins(0, 0, 0, 0)
        middle.setSpacing(0)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch()
        self.shuffle = IconButton("shuffle", tr("music_shuffle"), 32, 16)
        self.before = IconButton("previous", tr("music_previous"), 34, 18)
        self.play = PlayButton(hub)
        self.after = IconButton("next", tr("music_next"), 34, 18)
        self.repeat = IconButton("repeat", tr("music_repeat"), 32, 16)
        for button, run in ((self.shuffle, hub.shuffle), (self.before, hub.previous), (self.play, hub.toggle), (self.after, hub.next), (self.repeat, hub.repeat)):
            (button.pressed if isinstance(button, PlayButton) else button.clicked).connect(lambda *_, run=run: run())
            buttons.addWidget(button)
        buttons.addStretch()
        middle.addLayout(buttons)
        line = QHBoxLayout()
        line.setSpacing(6)
        self.gone, self.left = label("0:00", "faint", size=8), label("0:00", "faint", size=8)
        for words_, side in ((self.gone, Qt.AlignmentFlag.AlignRight), (self.left, Qt.AlignmentFlag.AlignLeft)):
            words_.setFixedWidth(46)
            words_.setAlignment(side | Qt.AlignmentFlag.AlignVCenter)
        self.line = Line(says=lambda share: clock(share * hub.now.length))
        self.line.let_go.connect(lambda share: hub.seek(share * hub.now.length))
        self.line.moved.connect(lambda share: self.gone.setText(clock(share * hub.now.length)))
        line.addWidget(self.gone)
        line.addWidget(self.line, 1)
        line.addWidget(self.left)
        middle.addLayout(line)

        row = QHBoxLayout(self._sides[2])
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        self.queue = IconButton("queue", tr("music_up_next"), 32, 17)
        self.queue.clicked.connect(lambda: show("now"))
        row.addStretch(1)
        row.addWidget(self.queue)
        self.loud = IconButton("volume", tr("music_volume"), 32, 16)
        self.loud.clicked.connect(self._quiet)
        self._before_quiet = 0.5
        row.addWidget(self.loud)
        self.volume = Line(says=lambda share: f"{round(share * 100)} %")
        self.volume.setFixedWidth(104)
        self.volume.setProperty("wheel", True)
        self.volume.moved.connect(hub.set_volume)
        self.volume.let_go.connect(hub.set_volume)
        row.addWidget(self.volume)
        # It ends the music rather than doing something to it: a button like the others, set apart from them by a hairline.
        rule = QWidget()
        rule.setFixedSize(1, 22)
        rule.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        theme.styled(rule, lambda t: f"background:{t.rgba('text', 0.12)};")
        row.addWidget(rule)
        self.away = IconButton("close", tr("music_close"), 32, 16)
        self.away.clicked.connect(hub.put_away)
        row.addWidget(self.away)

        for button in (self.heart, self.shuffle, self.before, self.after, self.repeat, self.queue, self.loud):
            plain(button)
        theme.styled(self.away, lambda t: f"QToolButton{{border:none;background:transparent;border-radius:{t.round(8):g}px;}}QToolButton:hover{{background:{t.rgba('danger', 0.20)};}}")
        self._clock = QTimer(self)
        self._clock.setInterval(500)
        self._clock.timeout.connect(self._tick)
        hub.changed.connect(self.refresh)
        hub.stocked.connect(self.cover.update)
        hub.staged.connect(self.refresh)
        self.refresh()

    def _quiet(self) -> None:
        loud = self.hub.now.volume or 0.0
        if loud > 0:
            self._before_quiet = loud
        self.hub.set_volume(0.0 if loud > 0 else self._before_quiet)

    def refresh(self) -> None:
        now = self.hub.now
        there = now.track is not None and self.hub.api.config.get("bar") is not False and not self.hub.on_stage
        if self.parentWidget() is not None or not there:     # by itself it would become a window
            self.setVisible(there)
        if not there:
            self._clock.stop()
            return
        track = now.track
        for words, said in ((self.title, tr("music_advert") if now.advert else track.title), (self.by, now.asks or self.hub.tag(track) or now.of)):
            if words.fullText() != said:
                words.setText(said)
        self.words.setMaximumWidth(max(w.fontMetrics().horizontalAdvance(w.fullText()) for w in (self.title, self.by)) + 14)
        self.heart.setVisible(now.liked is not None)
        sign(self.heart, "heart_filled" if now.liked else "heart", bool(now.liked))
        for button, there_is, other in ((self.shuffle, now.shuffle is not None, now.repeat), (self.repeat, now.repeat is not None, now.shuffle)):
            keeps = button.sizePolicy()                  # where there is only one of the two, the place of the other stays, or "play" would move
            keeps.setRetainSizeWhenHidden(other is not None and self.width() > 760)
            button.setSizePolicy(keeps)
            button.setVisible(there_is and self.width() > 760)
        sign(self.shuffle, "shuffle", bool(now.shuffle))
        sign(self.repeat, "repeat_one" if now.repeat == "one" else "repeat", now.repeat in ("all", "one"))
        self.before.setEnabled(now.returns)
        self.after.setEnabled(now.skips)
        for part in (self.loud, self.volume):
            part.setVisible(now.volume is not None and self.width() > 900)
        if now.volume is not None and not self.volume.dragging:
            self.volume.put(now.volume)
        self.play.update()
        self.play.setToolTip(tr("music_loading") if now.loading else tr("music_pause" if now.playing else "music_play"))
        self.cover.update()
        self._tick()
        self._place()
        self._clock.start() if now.playing else self._clock.stop()

    def _tick(self) -> None:
        now = self.hub.now
        long, endless = now.length > 0, now.endless
        for part in (self.line, self.gone, self.left):
            part.setVisible(long or endless)
        if endless:
            self.line.put(0.0, False, endless=True)
            self.gone.setText(clock(now.position))
            self.left.setText(tr("music_live"))
        elif long and not self.line.dragging:
            self.line.put(now.share, now.seeks)
            self.gone.setText(clock(now.position))
            self.left.setText(clock(now.length))

    def resizeEvent(self, e):                                    # noqa: N802
        super().resizeEvent(e)
        self.refresh()
        self._place()

    def _place(self) -> None:
        """The buttons in the middle, and on each side of them the same room."""
        left, middle, right = self._sides
        whole, tall = self.width() - 12 - 14, self.height() - 16
        needs = right.sizeHint().width()
        wide = max(230, min(640, round(whole * 0.42), whole - 2 * (needs + 16)))
        x = round((self.width() - wide) / 2)
        middle.setGeometry(x, 8, wide, tall)
        left.setGeometry(12, 8, max(60, x - 16 - 12), tall)
        room = self.width() - 14 - (x + wide + 16)
        right.setGeometry(self.width() - 14 - min(needs, room), 8, min(needs, room), tall)

    def paintEvent(self, _e):                                    # noqa: N802
        t, p = theme.current(), QPainter(self)
        theme.paint_backdrop(p, self)
        p.fillRect(QRectF(0, 0, self.width(), 1), t.c("text", 0.10))


__all__ = ["Bar", "CoverOf", "PlayButton", "plain", "sign"]
