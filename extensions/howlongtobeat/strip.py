"""The times, over the hero and above the Play bar.

Three figures and a link — the caption in the small spaced capitals Playrax
uses for a field name, the figure beside it. It sits on the control bar's top
edge, pushed right, which is the space that was empty.

Painted rather than built out of widgets. It is one row of text with a button
on the end, and a painter says that in sixty lines where a layout of labels
would take two hundred and still need its own spacing rules to line the
baselines up.

Every colour here is one of the theme's own, used for what the theme means it
for, so the strip looks like the rest of Playrax in whichever theme is on. The
difficulty is that it is drawn on somebody's key art, which can be any colour:
a pane of the theme's background at 62% went milky over a bright hero and took
the text with it. The answer is not to invent colours — that gave every theme
the same slightly-wrong strip — but to make the pane opaque enough that what
is behind it barely counts, and then to use the theme's surface and the
theme's text on it, exactly as a card elsewhere in Playrax would.

The figure is in ``text`` rather than ``accent``. An accent is a fill colour,
not a text colour: measured on each theme's own raised surface it comes out
between 1.95 and 3.58, and small text needs 4.5. That is what made the numbers
hard to read, and no amount of adjusting the colour fixes it without turning
it into a different colour.

:func:`readable` is still here as a floor, so a theme that ships an
unreadable pairing cannot produce an unreadable strip — but with the themes
Playrax has it never fires, and nothing is nudged.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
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

#: How opaque the pane is. Enough that the brightest hero shifts it by a
#: twentieth, not so much that the picture stops showing through at all.
PANE_ALPHA = 0.94
#: The floor every colour on the strip has to clear against the pane: 4.5 for
#: a figure and 3.0 for a caption, the readable-text and secondary-text
#: thresholds everybody uses. The themes Playrax ships clear both without
#: being touched — this is here so that one which does not cannot produce an
#: unreadable strip.
VALUE_CONTRAST = 4.5
LABEL_CONTRAST = 3.0


# ── making sure it can be read ───────────────────────────────────────────────
def _luminance(colour: QColor) -> float:
    """Relative luminance, 0 for black and 1 for white."""
    channels = []
    for raw in (colour.redF(), colour.greenF(), colour.blueF()):
        channels.append(raw / 12.92 if raw <= 0.04045 else ((raw + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast(one: QColor, other: QColor) -> float:
    """How far apart two colours are to read, 1 (identical) to 21 (black on white)."""
    a, b = _luminance(one), _luminance(other)
    light, dark = max(a, b), min(a, b)
    return (light + 0.05) / (dark + 0.05)


def over(top: QColor, bottom: QColor) -> QColor:
    """``top`` painted on ``bottom``, as the screen will end up showing it."""
    alpha = top.alphaF()
    return QColor.fromRgbF(
        top.redF() * alpha + bottom.redF() * (1 - alpha),
        top.greenF() * alpha + bottom.greenF() * (1 - alpha),
        top.blueF() * alpha + bottom.blueF() * (1 - alpha))


def readable(colour: QColor, on: QColor, target: float) -> QColor:
    """``colour``, moved away from ``on`` until it can be read against it.

    Only the lightness moves, so a theme's accent stays its own colour — a
    blue that cannot be read on this pane becomes a lighter blue, never a
    different hue and never plain white.
    """
    if contrast(colour, on) >= target:
        return colour
    hue, saturation, lightness, _ = colour.getHslF()
    up = _luminance(on) < 0.5
    best = QColor(colour)
    for step in range(1, 41):
        moved = lightness + step * 0.025 * (1 if up else -1)
        if not 0.0 <= moved <= 1.0:
            break
        best = QColor.fromHslF(max(hue, 0.0), saturation, moved)
        if contrast(best, on) >= target:
            return best
    return best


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
            width += lm.horizontalAdvance(theme().head(caption)) + LABEL_GAP + vm.horizontalAdvance(value)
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

        pane = self.pane_color()
        floor = self.worst_case()
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = min(t.m("radius"), box.height() / 2)
        path = QPainterPath()
        path.addRoundedRect(box, radius, radius)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(pane)
        p.drawPath(path)
        p.setPen(QPen(t.c("border"), max(1.0, t.m("border_width"))))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        # The theme's own text on the theme's own surface, which is what every
        # other panel in Playrax does. readable() is a floor, not a style: on
        # the themes Playrax ships it hands both of these straight back.
        label_colour = readable(t.c("text_muted"), floor, LABEL_CONTRAST)
        value_colour = readable(t.c("text"), floor, VALUE_CONTRAST)

        label_font, value_font = self._fonts()
        lm, vm = QFontMetricsF(label_font), QFontMetricsF(value_font)
        x = PAD_X

        for index, (caption, value) in enumerate(self._fields):
            text = t.head(caption)
            p.setFont(label_font)
            p.setPen(label_colour)
            p.drawText(QRectF(x, 0, lm.horizontalAdvance(text), self.height()),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), text)
            x += lm.horizontalAdvance(text) + LABEL_GAP

            p.setFont(value_font)
            p.setPen(value_colour)
            p.drawText(QRectF(x, 0, vm.horizontalAdvance(value), self.height()),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), value)
            x += vm.horizontalAdvance(value)
            if index < len(self._fields) - 1:
                x += GAP

        if self._link:
            rect = self._button_rect()
            if self._hover_button:
                # The one place the accent belongs: a fill, which is what an
                # accent is for, rather than text nobody can read.
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(t.c("accent", 0.22))
                p.drawRoundedRect(rect, radius, radius)
            size = 14
            tint = value_colour if self._hover_button else label_colour
            pixmap = icon("info", size, tint).pixmap(size, size)
            p.drawPixmap(int(rect.center().x() - size / 2),
                         int(rect.center().y() - size / 2), pixmap)

    # ── the pane, and the worst the art can make of it ──
    def pane_color(self) -> QColor:
        """The theme's own raised surface, nearly opaque.

        The same colour a card has elsewhere in Playrax, so a light theme gets
        a light strip and a dark one a dark strip. It is what makes this look
        like part of the launcher rather than a thing bolted onto the hero.
        """
        t = theme()
        colour = QColor(t.c("elevated"))
        colour.setAlphaF(PANE_ALPHA)
        return colour

    def worst_case(self) -> QColor:
        """The pane as it looks over the brightest hero there could be.

        Every colour drawn on the strip is checked against this rather than
        against the pane on its own, so a game with pale key art is the case
        the strip was designed for instead of the case that breaks it.
        """
        return over(self.pane_color(), QColor(255, 255, 255))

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
