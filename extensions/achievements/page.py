"""How a game's achievements look: the tab, and the pop-up when one unlocks.

The tab wants to answer, at a glance, the three things anybody opens an
achievement list for: how far through am I, what did I just get, and what is
left. So it leads with a progress bar and the count, then the unlocked ones
newest first, then the locked ones — and rarity on every row, because that is
the number that makes an achievement feel like something.

The pop-up is drawn in an :class:`~playrax.api.types.Overlay`, which is a
layer over the whole window. It has to be: an achievement arrives while the
user is looking at whatever they are looking at, and a notification that only
appears if you happen to be on the right page is not a notification.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QHBoxLayout, QProgressBar, QScrollArea, QVBoxLayout, QWidget)

from playrax.api.ui import Card, EmptyState, SearchField, label, section_label, theme

ICON_SIZE = 44


def _rounded(pixmap: QPixmap, size: int, radius: int = 8) -> QPixmap:
    """A square picture with its corners taken off, at ``size``."""
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    if pixmap.isNull():
        return out
    scaled = pixmap.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                           Qt.TransformationMode.SmoothTransformation)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(0, 0, size, size, radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap((size - scaled.width()) // 2, (size - scaled.height()) // 2, scaled)
    painter.end()
    return out


def _when(stamp: int) -> str:
    """"3 days ago", from a unix time. ``""`` when the emulator wrote none."""
    if not stamp:
        return ""
    seconds = max(0, int(time.time()) - int(stamp))
    for cut, unit, name in ((60, 1, "second"), (3600, 60, "minute"), (86400, 3600, "hour"),
                            (2592000, 86400, "day"), (31536000, 2592000, "month")):
        if seconds < cut:
            count = max(1, seconds // unit)
            return f"{count} {name}{'s' if count != 1 else ''} ago"
    years = max(1, seconds // 31536000)
    return f"{years} year{'s' if years != 1 else ''} ago"


class AchievementRow(QWidget):
    """One achievement: picture, name, description, and how rare it is."""

    def __init__(self, definition, state, icon: QPixmap | None, parent=None,
                 *, on_toggle=None):
        super().__init__(parent)
        self.key = definition.key
        self.earned = bool(state is not None and state.earned)
        # What the search box matches against, decided here where the row
        # knows what it is showing — including not matching the description of
        # a hidden achievement, which is not on screen to be searched.
        self.haystack = definition.label.lower()
        if definition.description and not (definition.hidden and not self.earned):
            self.haystack += " " + definition.description.lower()
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 6, 4, 6)
        row.setSpacing(10)

        self._icon = _rounded(icon or QPixmap(), ICON_SIZE)
        self._locked = not self.earned
        self.picture = _IconLabel(self._icon, self._locked)
        self.has_icon = icon is not None and not icon.isNull()
        row.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignTop)

        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(2)
        name = definition.label
        # A hidden achievement that is still locked is hidden on purpose, and
        # printing its description would be the one thing the game did not
        # want. Once it is earned there is nothing left to spoil.
        if definition.hidden and not self.earned:
            text.addWidget(label(name, wrap=True))
            text.addWidget(label("Hidden until you earn it.", "faint", wrap=True, size=8))
        else:
            text.addWidget(label(name, wrap=True))
            if definition.description:
                text.addWidget(label(definition.description, "muted", wrap=True, size=8))

        footer = []
        if self.earned and state.earned_at:
            footer.append(f"Unlocked {_when(state.earned_at)}")
        if definition.percent is not None:
            footer.append(f"{definition.percent:.1f}% of players"
                          + (f" — {definition.rarity}" if definition.rarity else ""))
        if footer:
            text.addWidget(label("  ·  ".join(footer), "faint", size=8))

        # A counter part-way along gets a bar; a plain locked one does not,
        # because an empty bar on forty rows is just noise.
        if state is not None and state.partial:
            bar = QProgressBar()
            bar.setRange(0, max(1, state.target))
            bar.setValue(state.progress)
            bar.setTextVisible(True)
            bar.setFormat(f"{state.progress} / {state.target}")
            bar.setFixedHeight(16)
            text.addWidget(bar)
        row.addLayout(text, 1)

        # Cheat mode: a switch per achievement, only when it is turned on and
        # only for a real Steam game.
        self.switch = None
        if on_toggle is not None:
            from playrax.api.ui import Toggle
            switch = Toggle(self.earned)
            switch.setToolTip("Unlock or re-lock this in Steam")
            switch.toggled.connect(lambda value, k=definition.key: on_toggle(k, bool(value)))
            row.addWidget(switch, 0, Qt.AlignmentFlag.AlignVCenter)
            self.switch = switch

    def set_icon(self, icon: QPixmap | None) -> None:
        """Put the picture in once it has been fetched."""
        if icon is None or icon.isNull():
            return
        self._icon = _rounded(icon, ICON_SIZE)
        self.picture.set_pixmap(self._icon)
        self.has_icon = True


class _IconLabel(QWidget):
    """The picture, drawn dimmed and grey while the achievement is locked."""

    def __init__(self, pixmap: QPixmap, locked: bool, parent=None):
        super().__init__(parent)
        self._pixmap = pixmap
        self._locked = locked
        self.setFixedSize(ICON_SIZE, ICON_SIZE)

    def set_pixmap(self, pixmap: QPixmap) -> None:
        """The picture arrived after the row was drawn, which is the usual way."""
        self._pixmap = pixmap
        self._grey_cache = None
        self.update()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = theme()
        if self._pixmap.isNull():
            path = QPainterPath()
            path.addRoundedRect(0, 0, ICON_SIZE, ICON_SIZE, 8, 8)
            painter.setPen(QPen(t.c("border"), 1))
            painter.setBrush(t.c("text", 0.05))
            painter.drawPath(path)
            return
        if self._locked:
            # Grey as well as dim. A dimmed colour picture still reads as
            # "available", which is the opposite of what is meant — so the
            # colour comes out of the image itself rather than being painted
            # over, which Qt has no composition mode for.
            painter.setOpacity(0.45)
            painter.drawPixmap(0, 0, self._grey())
        else:
            painter.drawPixmap(0, 0, self._pixmap)

    def _grey(self) -> QPixmap:
        """The picture with its colour taken out, made once and kept."""
        cached = getattr(self, "_grey_cache", None)
        if cached is None:
            image = self._pixmap.toImage().convertToFormat(
                QImage.Format.Format_Grayscale8)
            cached = self._grey_cache = QPixmap.fromImage(image)
        return cached


class AchievementsPage(QWidget):
    """A game's achievements, with the summary first."""

    def __init__(self, extension, game, parent=None):
        super().__init__(parent)
        self.ext = extension
        self.game = game
        self._rows: list[AchievementRow] = []
        self._appid = ""
        self._schema = None
        # Pictures arrive after the list is drawn — there are hundreds of them
        # and they come one request at a time — so the page is told when some
        # have landed and puts them into the rows that are already there.
        self.ext.icons_ready.connect(self._icons_arrived)

        outer = QVBoxLayout(self)
        # The game page's stack adds no padding, so the tab sets its own.
        outer.setContentsMargins(28, 22, 28, 28)
        outer.setSpacing(10)

        self.summary = Card()
        self.headline = label("", size=12, bold=True)
        self.summary.add(self.headline)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        self.summary.add(self.bar)
        self.detail = label("", "faint", wrap=True, size=8)
        self.summary.add(self.detail)
        outer.addWidget(self.summary)

        self.search = SearchField("Search achievements")
        self.search.textChanged.connect(self._filter)
        outer.addWidget(self.search)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        holder = QWidget()
        self.list = QVBoxLayout(holder)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(0)
        self.scroll.setWidget(holder)
        outer.addWidget(self.scroll, 1)

        self.empty = EmptyState("trophy", "", "")
        outer.addWidget(self.empty, 1)

        self.reload()

    # ── drawing ──
    def reload(self) -> None:
        """Read what is on disk and draw it."""
        data = self.ext.state_for(self.game)
        if data is None:
            self._nothing(
                "No achievement data yet",
                "Nothing has written an achievement file for this game. That file appears the "
                "first time the game's Steam emulator records something, so play it once and "
                "come back.")
            return
        schema, states, where = data
        appid = schema.appid
        if not states and not len(schema):
            self._nothing(
                "No achievements found",
                "The save file is there but empty, and Steam does not list achievements for "
                "this game either.")
            return

        keys = sorted(set(schema.entries) | set(states))
        earned = [k for k in keys if states.get(k) is not None and states[k].earned]
        total = len(keys)
        self.headline.setText(f"{len(earned)} of {total} unlocked")
        self.bar.setRange(0, max(1, total))
        self.bar.setValue(len(earned))
        percent = (100.0 * len(earned) / total) if total else 0.0
        bits = [f"{percent:.0f}% complete"]
        if where:
            bits.append(f"read from {where}")
        self.detail.setText("  ·  ".join(bits))

        self._fill(schema, states, keys, earned, appid)
        self.empty.hide()
        self.scroll.show()
        self.search.show()
        self.summary.show()

    def _toggle(self, key: str, unlocked: bool) -> None:
        """A switch was flipped: tell Steam, then redraw from what it says."""
        self.ext.set_unlocked(self.game, key, unlocked,
                              on_done=lambda ok: self.reload() if ok else None)

    def _icons_arrived(self) -> None:
        """Some pictures were fetched. Put them in the rows waiting for them."""
        if self._schema is None:
            return
        for row in self._rows:
            if row.has_icon:
                continue
            try:
                row.set_icon(self.ext.icon_for(self.game, self._schema.get(row.key), self._appid))
            except RuntimeError:            # the row went while we were looking
                return

    def _fill(self, schema, states, keys, earned, appid="") -> None:
        cheating = self.ext.can_cheat(self.game)
        self._schema, self._appid = schema, appid
        while self.list.count():
            item = self.list.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._rows = []

        # Newest first among the unlocked: the one you just got is the one you
        # came to look at.
        got = sorted(earned, key=lambda k: states[k].earned_at or 0, reverse=True)
        left = [k for k in keys if k not in set(earned)]
        # Then the locked ones commonest first, which puts the ones most
        # people manage — and so probably the next ones you will — at the top.
        left.sort(key=lambda k: (-(schema.get(k).percent or 0.0), schema.get(k).label))

        for title, group in (("unlocked", got), ("locked", left)):
            if not group:
                continue
            heading = section_label(f"{title} — {len(group)}")
            heading.setContentsMargins(2, 10, 2, 2)
            self.list.addWidget(heading)
            for key in group:
                row = AchievementRow(schema.get(key), states.get(key),
                                     self.ext.icon_for(self.game, schema.get(key), appid),
                                     on_toggle=self._toggle if cheating else None)
                self.list.addWidget(row)
                self._rows.append(row)
        self.list.addStretch()

    def _nothing(self, title: str, text: str) -> None:
        self.summary.hide()
        self.search.hide()
        self.scroll.hide()
        self.empty.set_text(title, text)
        self.empty.show()

    def _filter(self, text: str) -> None:
        needle = text.strip().lower()
        for row in self._rows:
            row.setVisible(not needle or needle in row.haystack)


# ── the pop-up ───────────────────────────────────────────────────────────────
class UnlockToast(QWidget):
    """One achievement, announced over whatever is on screen.

    Lives in an overlay rather than in a page, so it shows up whichever screen
    the user is on — which is the only version of this that is any use, since
    an achievement arrives while they are doing something else.
    """

    WIDTH = 340
    HEIGHT = 76

    def __init__(self, definition, icon: QPixmap | None, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self._icon = _rounded(icon or QPixmap(), 48, radius=10)
        self._definition = definition
        self._opacity = 0.0

        row = QHBoxLayout(self)
        row.setContentsMargins(14, 14, 14, 14)
        row.setSpacing(12)
        row.addWidget(_IconLabel(self._icon, False), 0, Qt.AlignmentFlag.AlignVCenter)
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(1)
        heading = "Achievement unlocked"
        if definition.rarity:
            heading += f" · {definition.rarity}"
        text.addWidget(label(heading, "faint", size=7.5))
        text.addWidget(label(definition.label, bold=True, wrap=False))
        if definition.percent is not None:
            text.addWidget(label(f"{definition.percent:.1f}% of players have this",
                                 "muted", size=8))
        row.addLayout(text, 1)

    def paintEvent(self, _):
        t = theme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(0.5, 0.5, self.width() - 1, self.height() - 1, 12, 12)
        painter.setBrush(t.c("elevated"))
        # Rare ones get a gold edge instead of the usual accent. It is the one
        # bit of ceremony the format allows, and it is the moment for it.
        rare = (self._definition.percent is not None and self._definition.percent < 5)
        painter.setPen(QPen(QColor("#f0b43c") if rare else t.c("accent", 0.55), 1.4))
        painter.drawPath(path)


class ToastStack(QWidget):
    """Where the pop-ups go: bottom right, stacked, oldest leaving first.

    Several can unlock at once — a game that awards three for finishing a
    chapter — so they queue rather than landing on top of each other.
    """

    MARGIN = 18
    GAP = 8
    LIFETIME = 5200

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._toasts: list[UnlockToast] = []
        self._animations: list = []

    def show_unlock(self, definition, icon) -> None:
        toast = UnlockToast(definition, icon, self)
        self._toasts.append(toast)
        toast.show()
        self._reposition()
        self._slide_in(toast)
        QTimer.singleShot(self.LIFETIME, lambda: self._retire(toast))

    def _slide_in(self, toast: UnlockToast) -> None:
        end = toast.geometry()
        start = QRect(end)
        start.moveLeft(end.left() + 60)
        animation = QPropertyAnimation(toast, b"geometry", self)
        animation.setDuration(260)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.start()
        self._animations.append(animation)
        animation.finished.connect(lambda: self._animations.remove(animation)
                                   if animation in self._animations else None)

    def _retire(self, toast: UnlockToast) -> None:
        import shiboken6
        if not shiboken6.isValid(toast):
            return
        if toast in self._toasts:
            self._toasts.remove(toast)
        toast.hide()
        toast.deleteLater()
        self._reposition()

    def _reposition(self) -> None:
        if self.parent() is None:
            return
        area = self.parent().rect()
        self.setGeometry(area)
        y = area.height() - self.MARGIN
        for toast in reversed(self._toasts):
            y -= toast.height()
            toast.move(QPoint(area.width() - toast.width() - self.MARGIN, y))
            y -= self.GAP

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reposition()
