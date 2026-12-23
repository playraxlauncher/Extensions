"""The rail of covers along the bottom, which is this layout's whole library.

Playrax's own library is a vertical list down the left with a search box over
it. This is the opposite: one horizontal row, covers only, no panel, no
chrome, scrolled with the wheel or the arrow keys and centred on whatever is
selected.

It is a :class:`~playrax.api.types.LibraryView`, which means Playrax hands it
the games *already* searched, filtered and sorted — so the search box in the
top bar and every filter keep working without this file knowing they exist.
All it has to do is draw them and say which one was clicked.
"""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QScrollArea, QWidget

from playrax.api.ui import font, library_view_base, theme

CARD_W, CARD_H = 132, 198
GAP = 14
PAD = 28


class Cover(QWidget):
    """One game's cover, lifted and outlined when it is the selected one."""

    clicked = Signal(object)
    activated = Signal(object)
    menu_wanted = Signal(object, QPoint)

    def __init__(self, game, parent=None):
        super().__init__(parent)
        self.game = game
        self._pixmap = QPixmap()
        self._named = False
        self._selected = False
        self._hover = False
        self.setFixedSize(CARD_W, CARD_H)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def set_picture(self, pixmap: QPixmap, named: bool = False) -> None:
        """``named`` writes the game's name over it, for a picture that has none in it."""
        self._pixmap, self._named = pixmap, named
        self.update()

    def set_selected(self, value: bool) -> None:
        if self._selected != value:
            self._selected = value
            self.update()

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.menu_wanted.emit(self.game, event.globalPosition().toPoint())
        else:
            self.clicked.emit(self.game)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.activated.emit(self.game)
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, _):
        t = theme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Square corners: this look is built on straight edges, and the radius
        # comes from the theme's own metrics so the two agree.
        radius = t.m("radius")
        lift = 6 if (self._selected or self._hover) else 0
        box = QRectF(0, lift, self.width(), self.height() - lift)

        path = QPainterPath()
        path.addRoundedRect(box, radius, radius)
        painter.setClipPath(path)
        if self._pixmap.isNull():
            painter.fillRect(box, t.c("raised"))
            painter.setPen(QPen(t.c("text_muted")))
            painter.setFont(font(9.5))
            painter.drawText(box.adjusted(10, 0, -10, 0),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.game.name)
        else:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            size = self._pixmap.deviceIndependentSize().scaled(
                box.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding)
            painter.drawPixmap(QRectF(box.left() + (box.width() - size.width()) / 2,
                                      box.top() + (box.height() - size.height()) / 2,
                                      size.width(), size.height()),
                               self._pixmap, QRectF(self._pixmap.rect()))
            if not self._selected:
                # Everything but the chosen one is pushed back, so the eye has
                # somewhere to land in a row of forty covers.
                painter.fillRect(box, QColor(0, 0, 0, 110 if not self._hover else 60))
            if self._named:
                painter.setPen(QColor(255, 255, 255, 235))
                painter.setFont(font(10.5, weight=font().Weight.Bold))
                painter.drawText(box.adjusted(10, 0, -10, -14), Qt.AlignmentFlag.AlignHCenter
                                 | Qt.AlignmentFlag.AlignBottom | Qt.TextFlag.TextWordWrap, self.game.name)
        painter.setClipping(False)
        painter.setPen(QPen(t.c("accent") if self._selected else t.c("border"),
                            2.0 if self._selected else 1.0))
        painter.drawRoundedRect(box.adjusted(1, 1, -1, -1), radius, radius)


class CoverRail(QScrollArea):
    """The row itself: covers, keyboard navigation, and it keeps up with Playrax.

    Subclasses the base class ``api.ui.library_view_base()`` gives out, which
    is what defines the three signals Playrax listens to. Everything else here
    is ordinary Qt.
    """

    def __init__(self, host, base, parent=None):
        super().__init__(parent)
        self.host = host
        #: Covers by file, at the size of a card – a few hundred kilobytes each.
        self._pictures: dict[str, QPixmap] = {}
        self._base = base
        self._covers: list[Cover] = []
        self._selected_id = ""
        self._animation: QPropertyAnimation | None = None

        self.setWidgetResizable(False)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedHeight(CARD_H + PAD)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._strip = QWidget()
        self.setWidget(self._strip)

    # ── what Playrax calls ──
    def set_games(self, games: list) -> None:
        """Draw these games. Already searched, filtered and sorted for us."""
        for cover in self._covers:
            cover.setParent(None)
            cover.deleteLater()
        self._covers = []

        x = PAD
        for game in games:
            cover = Cover(game, self._strip)
            self._dress(cover)
            cover.move(x, PAD // 2)
            cover.show()
            cover.clicked.connect(self._pick)
            cover.activated.connect(self._base.game_activated.emit)
            cover.menu_wanted.connect(self._base.context_requested.emit)
            self._covers.append(cover)
            x += CARD_W + GAP
        self._strip.setFixedSize(x - GAP + PAD, CARD_H + PAD)
        self._mark(self._selected_id)

    def _dress(self, cover: Cover) -> None:
        """Put a game's cover on its card – or its hero, when it has no cover.

        A row of covers with gaps in it looks broken; a hero cropped to a
        portrait shape looks deliberate.
        """
        kind = "cover" if self.host.picture_path(cover.game, "cover") else "hero"
        path = self.host.picture_path(cover.game, kind)
        if path in self._pictures:
            cover.set_picture(self._pictures[path], kind == "hero")
            return
        scale = self.devicePixelRatioF()

        def arrived(pixmap: QPixmap) -> None:
            pixmap.setDevicePixelRatio(scale)
            self._pictures[path] = pixmap
            cover.set_picture(pixmap, kind == "hero")
        self.host.picture(cover.game, kind, round(CARD_W * scale), round(CARD_H * scale), arrived,
                          until=cover)

    def redraw(self, game) -> None:
        """This game's pictures changed."""
        for cover in self._covers:
            if cover.game.id == game.id:
                for kind in ("cover", "hero"):
                    self._pictures.pop(self.host.picture_path(game, kind), None)
                self._dress(cover)

    def show_selected(self, game) -> None:
        """Playrax says the selection changed; follow it.

        Needed because the selection can change without this view: a click in
        another extension's screen, a game started from the tray, a command.
        """
        self._mark(getattr(game, "id", "") if game is not None else "")
        self._centre()

    # ── picking ──
    def _pick(self, game) -> None:
        self._mark(game.id)
        self._centre()
        self._base.game_selected.emit(game)

    def _mark(self, game_id: str) -> None:
        self._selected_id = game_id
        for cover in self._covers:
            cover.set_selected(cover.game.id == game_id)

    def _current(self) -> int:
        for index, cover in enumerate(self._covers):
            if cover.game.id == self._selected_id:
                return index
        return -1

    def _centre(self) -> None:
        """Slide the chosen cover into the middle, rather than jumping to it."""
        index = self._current()
        if index < 0:
            return
        cover = self._covers[index]
        target = cover.x() + cover.width() // 2 - self.viewport().width() // 2
        bar = self.horizontalScrollBar()
        target = max(bar.minimum(), min(bar.maximum(), target))
        if self._animation is not None:
            self._animation.stop()
        self._animation = QPropertyAnimation(bar, b"value", self)
        self._animation.setDuration(260)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.setEndValue(target)
        self._animation.start()

    def _step(self, delta: int) -> None:
        if not self._covers:
            return
        index = self._current()
        index = 0 if index < 0 else max(0, min(len(self._covers) - 1, index + delta))
        self._pick(self._covers[index].game)

    # ── input ──
    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            self._step(1)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self._step(-1)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            index = self._current()
            if index >= 0:
                self._base.game_activated.emit(self._covers[index].game)
        elif key == Qt.Key.Key_Home:
            self._step(-len(self._covers))
        elif key == Qt.Key.Key_End:
            self._step(len(self._covers))
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def wheelEvent(self, event):
        """A vertical wheel scrolls the row sideways, which is what one row wants."""
        bar = self.horizontalScrollBar()
        delta = event.angleDelta().y() or event.angleDelta().x()
        bar.setValue(bar.value() - delta)
        event.accept()

    def paintEvent(self, event):
        painter = QPainter(self.viewport())
        painter.fillRect(self.viewport().rect(), theme().c("base"))
        painter.end()
        super().paintEvent(event)


def build(host, parent):
    """The rail, wearing the contract Playrax's library views use.

    The base class is fetched here rather than at import because it is the one
    piece of this that needs Qt to exist already. Using it even though this
    rail is a theme's own means the three signals are the ones Playrax already
    understands, so the context menu and double-click-to-play are its.
    """
    Base = library_view_base()

    class Rail(Base):
        def __init__(self, parent=None):
            super().__init__(parent)
            from PySide6.QtWidgets import QVBoxLayout
            box = QVBoxLayout(self)
            box.setContentsMargins(0, 0, 0, 0)
            self.rail = CoverRail(host, self, self)
            box.addWidget(self.rail)

        def set_games(self, games):
            self.rail.set_games(games)

        def show_selected(self, game):
            self.rail.show_selected(game)

        def redraw(self, game):
            self.rail.redraw(game)

    return Rail(parent)
