"""The page with the games, and the one in Settings."""

from __future__ import annotations

import time

import shiboken6
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import Card, EmptyState, FormRow, IconButton, ScrollArea, ToggleRow, button, discard, icon, label, picture, theme

from .offers import CREDIT, SHOPS, Offer

#: How wide one is at least, how much is between two, and how much higher than its picture it is.
LEAST, GAP, UNDER = 250, 16, 88
WORTH = (0, 1, 3, 5, 10, 15, 20)


def groups(ext) -> list[tuple[str, list[Offer]]]:
    """What there is now, what is coming, and what somebody has already."""
    some = sorted(ext.shown(), key=lambda o: (list(SHOPS).index(o.shop), -o.price))
    now, later, had = [o for o in some if not o.later and o.key not in ext.had], [o for o in some if o.later], [o for o in some if not o.later and o.key in ext.had]
    return [(title, part) for title, part in ((tr("free_now"), now), (tr("free_later"), sorted(later, key=lambda o: o.begins)), (tr("free_had"), had)) if part]


class OfferCard(QWidget):
    """One game: its picture, what it is called, what it costs otherwise and how long there is."""

    def __init__(self, ext, one: Offer, parent=None):
        super().__init__(parent)
        self.ext, self.one = ext, one
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAccessibleName(f"{one.title}, {ext.shop_name(one)}, {ext.until(one)}")
        self.setToolTip(one.about)
        self.tick = IconButton("check", tr("free_have_not" if one.key in ext.had else "free_have"), 30, 15)
        self.tick.setParent(self)
        self.tick.clicked.connect(lambda: ext.have(one, one.key not in ext.had))
        self.tick.setVisible(not one.later)

    def resizeEvent(self, e):                                    # noqa: N802 – Qt
        super().resizeEvent(e)
        self.tick.move(self.width() - 42, self.height() - 42)

    def paintEvent(self, _e):                                    # noqa: N802
        t, p, one = theme(), QPainter(self), self.one
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.TextAntialiasing)
        box, near, had = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self.underMouse() or self.hasFocus(), one.key in self.ext.had
        shape = QPainterPath()
        shape.addRoundedRect(box, t.round(12), t.round(12))
        p.fillPath(shape, t.c("elevated" if near else "surface"))
        art = QRectF(0, 0, self.width(), self.height() - UNDER)
        p.save()
        p.setClipPath(shape)
        p.setOpacity(0.4 if had else 1.0)
        found = picture(one.picture, 640, self)
        if found is not None and not found.isNull():
            k = min(found.width() / art.width(), found.height() / art.height())
            part = QRectF(0, 0, art.width() * k, art.height() * k)
            part.moveCenter(QRectF(found.rect()).center())
            p.drawImage(art, found, part)
        else:
            ground = QLinearGradient(art.topLeft(), art.bottomRight())
            ground.setColorAt(0, QColor(SHOPS[one.shop][1]).darker(230))
            ground.setColorAt(1, QColor(SHOPS[one.shop][1]).darker(380))
            p.fillRect(art, ground)
            p.drawPixmap(round(art.center().x() - 20), round(art.center().y() - 20), icon("gift", 40, QColor(SHOPS[one.shop][1])).pixmap(40, 40))
        p.setOpacity(1.0)
        p.restore()
        self._tag(p, QPointF(10, 10), self.ext.shop_name(one), QColor(SHOPS[one.shop][1]))
        left, top, room = 14, art.bottom() + 11, self.width() - 28
        self._write(p, left, top, room, one.title, 10.4, t.c("text_muted" if had else "text"), bold=True)
        x = left
        if one.worth and not one.later:
            wide = self._write(p, x, top + 25, room, one.worth, 9.2, t.c("text_faint"))
            p.setPen(QPen(t.c("text_faint"), 1.2))
            p.drawLine(QPointF(x, top + 35), QPointF(x + wide, top + 35))
            x += wide + 9
        x += self._write(p, x, top + 25, room, tr("free_free"), 9.2, t.c("success"), bold=True) + 9 if not one.later else 0
        if one.extra:
            self._write(p, x, top + 25, left + room - x, tr("free_extra"), 9.2, t.c("text_muted"))
        soon = not one.later and 0 < one.ends - time.time() < 48 * 3600
        self._write(p, left, top + 47, room - 40, self.ext.until(one), 8.8, t.c("warning" if soon and not had else "text_muted"))
        p.setPen(QPen(t.c("accent") if near else t.c("border"), 1.4 if near else 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(shape)

    @staticmethod
    def _font(size: float, bold: bool) -> QFont:
        font = QFont()
        font.setFamilies(theme().families())
        font.setPointSizeF(size)
        font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
        return font

    def _write(self, p: QPainter, x: float, y: float, room: float, words: str, size: float, colour: QColor, *, bold: bool = False) -> float:
        font = self._font(size, bold)
        metrics = QFontMetricsF(font)
        words = metrics.elidedText(words, Qt.TextElideMode.ElideRight, room)
        p.setFont(font)
        p.setPen(colour)
        p.drawText(QRectF(x, y, room + 2, 20), Qt.AlignmentFlag.AlignVCenter, words)
        return metrics.horizontalAdvance(words)

    def _tag(self, p: QPainter, at: QPointF, words: str, colour: QColor) -> None:
        font = self._font(8.4, True)
        wide = QFontMetricsF(font).horizontalAdvance(words)
        box = QRectF(at.x(), at.y(), wide + 28, 23)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(14, 14, 18, 224))
        p.drawRoundedRect(box, 7, 7)
        p.setBrush(colour)
        p.drawEllipse(QPointF(box.left() + 11, box.center().y()), 3.6, 3.6)
        p.setFont(font)
        p.setPen(QColor("#f2f2f6"))
        p.drawText(box.adjusted(20, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, words)

    def mouseReleaseEvent(self, e):                              # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.ext.open(self.one)

    def keyPressEvent(self, e):                                  # noqa: N802
        self.ext.open(self.one) if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Space) else super().keyPressEvent(e)


class Wall(QWidget):
    """The cards, as many beside each other as there is room for."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.parts: list[tuple[QWidget, list[OfferCard]]] = []
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def put(self, ext) -> None:
        for title, cards in self.parts:
            for one in (title, *cards):
                discard(one)
        self.parts = []
        for name, some in groups(ext):
            title = label(name, bold=True, size=12)
            title.setParent(self)
            title.show()
            cards = [OfferCard(ext, one, self) for one in some]
            for card in cards:
                card.show()
            self.parts.append((title, cards))
        self.settle()

    def settle(self) -> None:
        many = max(1, (self.width() + GAP) // (LEAST + GAP))
        wide = (self.width() - GAP * (many - 1)) // many
        tall, y = round(wide * 9 / 16) + UNDER, 0
        for title, cards in self.parts:
            title.adjustSize()
            title.move(0, y)
            y += title.height() + 10
            for i, card in enumerate(cards):
                card.setGeometry(i % many * (wide + GAP), y + i // many * (tall + GAP), wide, tall)
            y += -(-len(cards) // many) * (tall + GAP) + 14
        self.setFixedHeight(max(1, y))

    def resizeEvent(self, e):                                    # noqa: N802
        super().resizeEvent(e)
        if e.size().width() != e.oldSize().width():
            self.settle()


class FreeGamesPage(QWidget):
    def __init__(self, ext, parent=None):
        super().__init__(parent)
        self.ext = ext
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 14, 0, 0)
        lay.setSpacing(6)
        self._top = QHBoxLayout()
        self._top.setContentsMargins(26, 0, 26, 0)
        self._top.addWidget(label(tr("free_title"), "title"))
        self._top.addStretch()
        lay.addLayout(self._top)
        row = QHBoxLayout()
        row.setContentsMargins(26, 0, 26, 4)
        self.said = label("", "muted", size=9.2)
        row.addWidget(self.said)
        self.again = IconButton("refresh", tr("free_look"), 28, 13)
        self.again.clicked.connect(ext.look)
        row.addWidget(self.again)
        row.addStretch()
        lay.addLayout(row)
        self.scroll = ScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inside = QWidget()
        column = QVBoxLayout(inside)
        column.setContentsMargins(26, 4, 26, 26)
        self.empty = EmptyState("gift", tr("free_none"), tr("free_none_text"))
        self.wall = Wall()
        column.addWidget(self.empty)
        column.addWidget(self.wall)
        credit = button(tr("free_credit"), compact=True, on_click=lambda: ext.api.ui.open_url(CREDIT))
        row = QHBoxLayout()
        row.addWidget(credit)
        row.addStretch()
        column.addLayout(row)
        column.addStretch()
        self.scroll.setWidget(inside)
        lay.addWidget(self.scroll, 1)
        self._shown: tuple | None = None
        ext.news.changed.connect(self.refresh)
        self._minute = QTimer(self)                      # "3 hours left" does not stay so
        self._minute.setInterval(60_000)
        self._minute.timeout.connect(self.refresh)
        self._minute.start()
        self.refresh()

    def refresh(self) -> None:
        if not shiboken6.isValid(self):
            return
        some = groups(self.ext)
        now = tuple((title, tuple((o.key, self.ext.until(o)) for o in part)) for title, part in some)
        if now != self._shown:
            self._shown = now
            self.wall.put(self.ext)
        self.wall.setVisible(bool(some))
        self.empty.setVisible(not some and not self.ext.busy)
        self.again.setEnabled(not self.ext.busy)
        age = int((time.time() - self.ext.when) / 60)
        self.said.setText(tr("free_looking") if self.ext.busy else tr("free_never") if not self.ext.when else tr("free_just_now") if age < 2 else tr("free_ago_minutes", n=age) if age < 90 else tr("free_ago_hours", n=round(age / 60)))
        if self.isVisible():
            self.ext.looked_at()

    def showEvent(self, e):                                      # noqa: N802 – Qt
        super().showEvent(e)
        self.refresh()

    def set_room(self, room: int) -> None:
        self._top.setContentsMargins(26, 0, max(26, room + 14), 0)

    def corner_buttons(self) -> list:
        return [("gear", tr("free_settings"), lambda _under: self.ext.api.ui.open_settings("ext:free_games:free"))]


class Settings(QWidget):
    def __init__(self, ext, parent=None):
        super().__init__(parent)
        from . import HOURS
        config = ext.config
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(14)

        def toggles(card: Card, some) -> None:
            for key, words, hint in some:
                row = ToggleRow(words, hint, bool(config.get(key)))
                row.toggled.connect(lambda on, key=key: config.set(key, bool(on)))
                card.add(row)

        def choice(card: Card, key: str, words: str, some: list[tuple[int, str]], hint: str = "") -> None:
            picks = QComboBox()
            for value, name in some:
                picks.addItem(name, value)
            picks.setCurrentIndex(max(0, picks.findData(int(config.get(key) or 0))))
            picks.currentIndexChanged.connect(lambda _i: config.set(key, picks.currentData()))
            card.add(FormRow(words, picks, hint))
        card = Card()
        toggles(card, (("tell", tr("free_set_tell"), tr("free_set_tell_hint")), ("remind", tr("free_set_remind"), tr("free_set_remind_hint"))))
        choice(card, "hours", tr("free_set_hours"), [(h, tr("free_every_hour") if h == 1 else tr("free_every", n=h)) for h in HOURS])
        lay.addWidget(card)
        card = Card()
        card.add(label(tr("free_set_shops"), bold=True))
        toggles(card, [(f"shop_{key}", name or tr("free_elsewhere"), tr("free_elsewhere_hint") if key == "other" else "") for key, (name, _colour) in SHOPS.items()])
        lay.addWidget(card)
        card = Card()
        toggles(card, (("extras", tr("free_set_extras"), tr("free_set_extras_hint")),))
        choice(card, "worth", tr("free_set_worth"), [(n, f"${n}" if n else tr("free_any")) for n in WORTH], tr("free_set_worth_hint"))
        lay.addWidget(card)
        lay.addWidget(label(tr("free_where_from"), "muted", wrap=True, size=9))
        lay.addStretch()


__all__ = ["FreeGamesPage", "OfferCard", "Settings", "Wall", "groups"]
