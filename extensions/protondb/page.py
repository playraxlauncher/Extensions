"""ProtonDB's page in Settings."""

from __future__ import annotations

import time
from collections import Counter

import shiboken6
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import Card, FormRow, ToggleRow, button, label, theme

from .badge import medal
from .ratings import TIERS, words


class Shelf(QWidget):
    """How many games of the library there are of each."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.many: Counter = Counter()
        self.setFixedHeight(92)

    def paintEvent(self, _e):                                    # noqa: N802 – Qt
        t, p = theme(), QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        whole, each = sum(self.many.values()) or 1, self.width() / len(TIERS)
        x = 0.0
        for tier, colour in TIERS.items():               # all of them as one line, cut where the next begins
            wide = self.width() * self.many[tier] / whole
            if wide > 0:
                p.fillRect(QRectF(x, 0, max(1.0, wide - 2), 8), QColor(colour))
            x += wide
        for i, tier in enumerate(TIERS):
            left = each * i
            medal(p, QPointF(left + 14, 44), 26, tier)
            font = self.font()
            font.setPointSizeF(14)
            font.setBold(True)
            p.setFont(font)
            p.setPen(t.c("text"))
            p.drawText(QRectF(left + 36, 28, each - 36, 24), Qt.AlignmentFlag.AlignVCenter, str(self.many[tier]))
            p.setFont(self.font())
            p.setPen(t.c("text_muted"))
            p.drawText(QRectF(left + 36, 52, each - 38, 20), Qt.AlignmentFlag.AlignVCenter, words(tier))


class Settings(QWidget):
    def __init__(self, extension, parent=None):
        super().__init__(parent)
        from . import DAYS, LEAVES
        self.ext, config = extension, extension.config
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(14)
        card = Card()
        self.shelf = Shelf()
        card.add(self.shelf)
        self.said = label("", "muted", wrap=True, size=9.4)
        card.add(self.said)
        row = QHBoxLayout()
        self.go = button(tr("protondb_again_all"), icon_name="refresh", on_click=self._again)
        row.addWidget(self.go)
        row.addStretch()
        row.addWidget(button("protondb.com", icon_name="external", on_click=lambda: extension.api.ui.open_url("https://www.protondb.com")))
        card.body.addLayout(row)
        lay.addWidget(card)

        card = Card()
        for key, redraw in (("show", True), ("native", True), ("tell", False)):
            toggle = ToggleRow(tr(f"protondb_set_{key}"), tr(f"protondb_set_{key}_hint"), bool(config.get(key)))
            toggle.toggled.connect(lambda on, key=key, redraw=redraw: self._set(key, bool(on), redraw))
            card.add(toggle)
        if hasattr(extension.api.library, "leave_out"):
            leaves = QComboBox()
            for how in LEAVES:
                leaves.addItem(tr(f"protondb_leave_{how}"), how)
            leaves.setCurrentIndex(max(0, leaves.findData(config.get("leave_out"))))
            leaves.currentIndexChanged.connect(lambda _i: self._leave_out(leaves.currentData()))
            card.add(FormRow(tr("protondb_leave"), leaves, tr("protondb_leave_hint")))
            self.gone = label("", "muted", size=9.2)
            card.add(self.gone)
        often = QComboBox()
        for days in DAYS:
            often.addItem(tr("protondb_every", n=days) if days else tr("protondb_by_hand"), days)
        often.setCurrentIndex(max(0, often.findData(int(config.get("days") or 0))))
        often.currentIndexChanged.connect(lambda _i: config.set("days", often.currentData()))
        card.add(FormRow(tr("protondb_often"), often, tr("protondb_often_hint")))
        lay.addWidget(card)
        lay.addStretch()
        self.refresh()

    def refresh(self) -> None:
        library = self.ext.api.library.all()
        games = [g for g in library if self.ext._wanted(g)]
        rated = [r for g in games if (r := self.ext.rating(g)) is not None]
        self.shelf.many = Counter(r["tier"] for r in rated)
        self.shelf.update()
        oldest = min((float(r.get("when") or 0) for r in rated), default=0)
        words_ = tr("protondb_known", n=len(rated), of=len(games))
        if time.time() - oldest >= 2 * 86400 and oldest:
            words_ += " " + tr("protondb_oldest", n=int((time.time() - oldest) / 86400))
        without = [g.name for g in library if self.ext._wanted(g) and self.ext.rating(g) is None]
        if without:                                      # it is said which, and not only how many are missing
            words_ += "\n" + tr("protondb_without", names=", ".join(sorted(without)[:12]) + ("…" if len(without) > 12 else ""))
        self.said.setText(words_)
        if hasattr(self, "gone"):
            many = self.ext.left_out()
            self.gone.setText(tr("protondb_left_out", n=many) if many else "")
            self.gone.setVisible(bool(many))

    def _leave_out(self, how: str) -> None:
        self.ext.config.set("leave_out", how)
        self.ext.api.library.redraw()
        self.refresh()

    def _set(self, key: str, value: bool, redraw: bool) -> None:
        self.ext.config.set(key, value)
        if key == "native" and value:
            self.ext.look_up(self.ext.api.library.all())
        if redraw:
            self.ext.redraw()
        self.refresh()

    def _again(self) -> None:
        def done(found: int, exc) -> None:
            if shiboken6.isValid(self):
                self.go.setEnabled(True)
                self.refresh()
            self.ext.toast(tr("protondb_no_answer") if exc is not None else tr("protondb_done", n=found), "error" if exc is not None else "success")
        if self.ext.look_up(self.ext.api.library.all(), anyway=True, done=done):
            self.go.setEnabled(False)


__all__ = ["Settings", "Shelf"]
