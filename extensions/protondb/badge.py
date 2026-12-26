"""The medal over a game's art, and what comes up when it is pressed."""

from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget, QWidgetAction

from playrax.api import tr
from playrax.api.ui import button, icon, label, make_menu, popup_below, theme

from .ratings import ORDER, TIERS, told, words

#: Between it and what another extension has over the art.
BESIDE = 8
EDGE = 14


def medal(p: QPainter, at: QPointF, size: float, tier: str) -> None:
    """A round medal in the metal of a rating."""
    metal = QColor(TIERS.get(tier, "#888888"))
    shine = QLinearGradient(at.x() - size / 2, at.y() - size / 2, at.x() + size / 2, at.y() + size / 2)
    shine.setColorAt(0, metal.lighter(135))
    shine.setColorAt(0.55, metal)
    shine.setColorAt(1, metal.darker(135))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(shine)
    p.drawEllipse(at, size / 2, size / 2)
    p.setBrush(Qt.BrushStyle.NoBrush)
    ink = QColor("#1a1a20")
    ink.setAlphaF(0.72)
    p.setPen(QPen(ink, max(1.2, size * 0.085), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    s = size * 0.2
    if tier == "borked":
        p.drawLine(at + QPointF(-s, -s), at + QPointF(s, s))
        p.drawLine(at + QPointF(-s, s), at + QPointF(s, -s))
    else:
        p.drawPolyline([at + QPointF(-s * 1.15, s * 0.05), at + QPointF(-s * 0.3, s * 0.85), at + QPointF(s * 1.2, -s * 0.8)])


class Badge(QWidget):
    def __init__(self, extension, game, parent=None):
        super().__init__(parent)
        self.ext, self.game, self.said = extension, game, extension.rating(game) or {}
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName(f"ProtonDB: {words(self.said.get('tier', ''))}")
        self.setToolTip(tr("protondb_tip", total=self.said.get("total", 0)))
        self.setFixedSize(self.sizeHint())

    def _fonts(self) -> tuple[QFont, QFont]:
        t = theme()
        name, small = QFont(), QFont()
        for font, size, weight in ((name, t.m("font_size"), QFont.Weight.DemiBold), (small, max(7.0, t.m("font_size_small")), QFont.Weight.Normal)):
            font.setFamilies(t.families())
            font.setPointSizeF(size)
            font.setWeight(weight)
        return name, small

    def _parts(self) -> tuple[str, str]:
        return words(self.said.get("tier", "")), tr("protondb_of", n=f"{self.said.get('total', 0):,}".replace(",", " "))

    def sizeHint(self) -> QSize:                                 # noqa: N802 – Qt
        (name, small), (tier, count) = self._fonts(), self._parts()
        return QSize(round(BESIDE + EDGE + 20 + 8 + QFontMetricsF(name).horizontalAdvance(tier) + 9 + QFontMetricsF(small).horizontalAdvance(count) + (18 if self._turn() else 0) + EDGE), self._high(name, small))

    @staticmethod
    def _high(name: QFont, small: QFont) -> int:
        """As high as the times of HowLongToBeat, which are next to it as often as not."""
        return int(max(QFontMetricsF(name).height(), QFontMetricsF(small).height(), 22) + 14)

    def _turn(self) -> int:
        """Whether it has become better or worse lately."""
        now, then = ORDER.get(self.said.get("trend", "")), ORDER.get(self.said.get("tier", ""))
        return 0 if now is None or then is None else (now > then) - (now < then)

    def paintEvent(self, _e):                                    # noqa: N802
        t, p = theme(), QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        box = QRectF(BESIDE + 0.5, 0.5, self.width() - BESIDE - 1, self.height() - 1)
        pane = QColor(t.c("elevated"))
        pane.setAlphaF(0.94)                             # over any picture at all, and still to be read
        radius = min(t.m("radius"), box.height() / 2)
        near = self.underMouse() or self.hasFocus()
        p.setPen(QPen(QColor(TIERS[self.said["tier"]]) if near else t.c("border"), 1.2 if near else 1))
        p.setBrush(pane)
        p.drawRoundedRect(box, radius, radius)
        x, middle = box.left() + EDGE, box.center().y()
        medal(p, QPointF(x + 10, middle), 20, self.said["tier"])
        x += 28
        for font, said, colour in zip(self._fonts(), self._parts(), (t.c("text"), t.c("text_muted")), strict=True):
            wide = QFontMetricsF(font).horizontalAdvance(said)
            p.setFont(font)
            p.setPen(colour)
            p.drawText(QRectF(x, box.top(), wide + 2, box.height()), Qt.AlignmentFlag.AlignVCenter, said)
            x += wide + 9
        if self._turn():
            up = self._turn() > 0
            p.drawPixmap(round(x), round(middle - 6), icon("chevron_up" if up else "chevron_down", 12, t.c("success" if up else "warning")).pixmap(12, 12))

    def mouseReleaseEvent(self, e):                              # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.more()

    def keyPressEvent(self, e):                                  # noqa: N802
        self.more() if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Space) else super().keyPressEvent(e)

    def more(self) -> None:
        """All there is, in a small window under it."""
        menu, holder = make_menu(self), QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(7)
        lay.addWidget(label("ProtonDB", bold=True, size=11))
        for name, value, _sign in told(self.said):
            row = QHBoxLayout()
            row.addWidget(label(name, "muted", size=9.4))
            row.addSpacing(34)
            row.addStretch()
            row.addWidget(label(value, size=9.4, bold=True))
            lay.addLayout(row)
        age = int((time.time() - float(self.said.get("when") or time.time())) / 86400)
        lay.addWidget(label(tr("protondb_age_today") if age < 1 else tr("protondb_age", n=age), "faint", size=8.4))
        row = QHBoxLayout()
        row.addWidget(button(tr("protondb_open"), "primary", icon_name="external", compact=True, on_click=lambda: (menu.close(), self.ext.api.ui.open_url(self.ext.address(self.game)))))
        row.addWidget(button(tr("protondb_again"), icon_name="refresh", compact=True, on_click=lambda: (menu.close(), self.ext.look_up([self.game], anyway=True))))
        lay.addLayout(row)
        action = QWidgetAction(menu)
        action.setDefaultWidget(holder)
        menu.addAction(action)
        popup_below(menu, self)
        menu.deleteLater()


__all__ = ["Badge", "medal"]
