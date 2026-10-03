"""The times, over the hero and above the Play bar.

Three figures and a link, drawn in whatever the current theme makes of them —
the caption in the small spaced capitals Playrax uses for a field name, the
figure in the accent colour beside it. It sits on the control bar's top edge,
pushed right, which is the space that was empty.

Painted rather than built out of widgets. It is one row of text with a button
on the end, and a painter says that in sixty lines where a layout of labels
would take two hundred and still need its own spacing rules to line the
baselines up.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from playrax.api.ui import icon, theme

#: Space either side of the whole strip's background.
PAD_X, PAD_Y = 14, 7
#: Between one figure and the next.
GAP = 18
#: Between a caption and the figure it belongs to.
LABEL_GAP = 7
#: The link button on the end.
BUTTON = 22


class TimesStrip(QWidget):
    """``MAIN STORY 15.8h   MAIN + EXTRAS 28.4h   COMPLETIONIST 59.4h  (i)``"""

    opened = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._fields: list[tuple[str, str]] = []
        self._link = ""
        self._hover_button = False
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    # ── what it says ──
    def set_times(self, fields: list[tuple[str, str]], link: str = "") -> None:
        self._fields = [(caption, value) for caption, value in fields if value and value != "—"]
        self._link = link
        self.setVisible(bool(self._fields))
        self.updateGeometry()
        self.adjustSize()
        self.update()

    # ── size ──
    def _fonts(self) -> tuple[QFont, QFont]:
        t = theme()
        label = QFont()
        label.setFamilies(t.families())
        label.setPointSizeF(max(6.5, t.m("font_size_small") - 0.8))
        label.setWeight(QFont.Weight.Bold)
        label.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, t.m("letter_spacing") * 0.5)
        value = QFont()
        value.setFamilies(t.families())
        value.setPointSizeF(t.m("font_size"))
        value.setWeight(QFont.Weight.DemiBold)
        return label, value

    def sizeHint(self) -> QSize:
        if not self._fields:
            return QSize(0, 0)
        label_font, value_font = self._fonts()
        lm, vm = QFontMetricsF(label_font), QFontMetricsF(value_font)
        width = PAD_X * 2
        for index, (caption, value) in enumerate(self._fields):
            width += lm.horizontalAdvance(caption.upper()) + LABEL_GAP + vm.horizontalAdvance(value)
            if index < len(self._fields) - 1:
                width += GAP
        if self._link:
            width += GAP + BUTTON
        height = int(max(vm.height(), lm.height(), BUTTON) + PAD_Y * 2)
        return QSize(int(width), height)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    # ── drawing ──
    def paintEvent(self, _event):
        if not self._fields:
            return
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        # A dark pane rather than a solid block: it sits on key art, and the
        # picture should still be there behind it.
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = t.m("radius")
        path = QPainterPath()
        path.addRoundedRect(box, radius, radius)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(t.c("base", 0.62))
        p.drawPath(path)
        p.setPen(QPen(t.c("border"), t.m("border_width")))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        label_font, value_font = self._fonts()
        lm, vm = QFontMetricsF(label_font), QFontMetricsF(value_font)
        middle = self.height() / 2
        x = PAD_X

        for index, (caption, value) in enumerate(self._fields):
            text = caption.upper()
            p.setFont(label_font)
            p.setPen(t.c("text_faint"))
            p.drawText(QRectF(x, 0, lm.horizontalAdvance(text), self.height()),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), text)
            x += lm.horizontalAdvance(text) + LABEL_GAP

            p.setFont(value_font)
            p.setPen(t.c("accent"))
            p.drawText(QRectF(x, 0, vm.horizontalAdvance(value), self.height()),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), value)
            x += vm.horizontalAdvance(value)
            if index < len(self._fields) - 1:
                x += GAP

        if self._link:
            rect = self._button_rect()
            if self._hover_button:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(t.c("text", 0.10))
                p.drawRoundedRect(rect, radius, radius)
            size = 14
            pixmap = icon("info", size, t.c("text") if self._hover_button
                          else t.c("text_muted")).pixmap(size, size)
            p.drawPixmap(int(rect.center().x() - size / 2),
                         int(rect.center().y() - size / 2), pixmap)

    def _button_rect(self) -> QRectF:
        return QRectF(self.width() - PAD_X - BUTTON, (self.height() - BUTTON) / 2,
                      BUTTON, BUTTON)

    # ── the link ──
    def mouseMoveEvent(self, event):
        over = bool(self._link) and self._button_rect().contains(event.position())
        if over != self._hover_button:
            self._hover_button = over
            self.setCursor(Qt.CursorShape.PointingHandCursor if over
                           else Qt.CursorShape.ArrowCursor)
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self._hover_button:
            self._hover_button = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if self._link and self._button_rect().contains(event.position()):
            self.opened.emit()
            event.accept()
            return
        super().mousePressEvent(event)
