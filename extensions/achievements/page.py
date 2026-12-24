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
from dataclasses import dataclass

from PySide6.QtCore import (QEasingCurve, QPoint, QPropertyAnimation, QRect, QRectF, Qt,
                            QTimer, QVariantAnimation)
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QGraphicsOpacityEffect, QHBoxLayout, QProgressBar,
                               QScrollArea, QVBoxLayout, QWidget)

from playrax.api import icons
from playrax.api.ui import Chip, EmptyState, SearchField, label, section_label, theme

ICON_SIZE = 44
#: The tick on the corner of a picture you have unlocked.
TICK_SIZE = 15
#: Room for the figure at the end of a row – "100.0%" and a little air.
PERCENT_WIDTH = 54
#: The bright edge at the end of the rarity bar.
EDGE_WIDTH = 2
#: How long the rarity takes to arrive on a row that was drawn without it.
FADE_MS = 420

#: How the list can be ordered: the key, the chip, and what the chip says it
#: does when you hover it.
SORTS = [
    ("progress", "Progress", "What is left to do first, then what you have done"),
    ("global", "Global", "Everything in one list, from what most players have "
                         "unlocked down to what almost nobody has"),
    ("name", "Name", "Everything in one list, A to Z"),
]


def archived(schema, key: str) -> bool:
    """Whether nobody can earn it any more."""
    definition = schema.get(key)
    group = schema.groups.get(definition.group)
    return definition.archived or bool(group is not None and group.archived)


def listed(schema, states) -> tuple[list[str], list[str]]:
    """``(every achievement to show, those somebody has)``. One that can no longer be earned is only of interest to whoever has it."""
    keys = sorted(set(schema.entries) | set(states))
    earned = [k for k in keys if states.get(k) is not None and states[k].earned]
    got = set(earned)
    return [k for k in keys if k in got or not archived(schema, k)], earned


def groups_for(order: str, schema, states, keys, earned) -> list[tuple[str, list[str]]]:
    """The rows in order, as ``(heading, keys)``. An empty heading draws none.

    ``progress`` keeps the two halves apart and puts the **locked** ones
    first. What is left to do is what somebody opens this page for, and the
    list used to open on the things they had already done.

    ``global`` is one flat list by how many players have each, commonest
    first — the order Steam's own achievement page uses, which reads as a
    difficulty curve: everything most people manage at the top, the handful
    almost nobody has at the bottom.

    ``name`` is one flat list, A to Z, for finding a particular one.
    """
    commonest_first = {k: -(schema.get(k).percent or 0.0) for k in keys}

    def by_rarity(group):
        return sorted(group, key=lambda k: (commonest_first[k], schema.get(k).label.lower()))

    def by_name(group):
        return sorted(group, key=lambda k: schema.get(k).label.lower())

    if order == "global":
        return [("", by_rarity(keys))]
    if order == "name":
        return [("", by_name(keys))]
    got = set(earned)
    locked = [k for k in keys if k not in got]
    # Newest first among the unlocked: the one just earned is the one
    # somebody came to look at.
    unlocked = sorted(got, key=lambda k: (getattr(states.get(k), "earned_at", 0) or 0),
                      reverse=True)
    return [("locked", by_rarity(locked)), ("unlocked", unlocked)]


@dataclass
class Section:
    """A part of the list: a heading, and what goes under it."""

    title: str
    keys: list[str]
    #: The set it is, when the game's achievements come in sets.
    group: object = None
    done: int = 0


BASE_SET = "Base game"


def sections_for(order: str, schema, states, keys, earned) -> list[Section]:
    """The whole list in the order it is drawn.

    A game with one set of achievements is drawn as :func:`groups_for` says.
    One whose developer has divided them by DLC gets a section for each, the
    game's own first, with the chosen order inside every one of them – the way
    Steam shows it, so that a DLC nobody bought does not hang over the game.
    """
    sets = schema.sets()
    if len(sets) < 2:
        return [Section(title, group) for title, group in groups_for(order, schema, states, keys, earned)]
    showing, got = set(keys), set(earned)
    listed = {key for _group, members in sets for key in members}
    out = []
    for i, (group, members) in enumerate(sets):
        members = [key for key in members if key in showing]
        if i == 0:                      # and whatever is in the save file but on nobody's list
            members += [key for key in keys if key not in listed]
        if not members:
            continue
        mine = [key for key in members if key in got]
        ordered = [key for _title, part in groups_for(order, schema, states, members, mine) for key in part]
        out.append(Section(group.name or BASE_SET, ordered, group, len(mine)))
    return out


def _rounded(pixmap: QPixmap, size: int, radius: int = 8) -> QPixmap:
    """A square picture with its corners taken off, at ``size``."""
    if pixmap.isNull():
        return QPixmap()                # no picture, and not a see-through one either
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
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
    """One achievement: picture, name, description, and how rare it is.

    A hidden one that has not been earned is *concealed*: no picture, no name,
    nothing but the word Hidden. Clicking it shows everything. That is how
    Steam does it, and it is the right way round — a game hides an achievement
    because knowing about it spoils something, so it stays hidden until
    somebody decides for themselves that they want to know.

    How many players have it is still shown, as Steam shows it. It spoils
    nothing, and a row with a blank where every other row has a figure reads
    as missing data rather than as a secret.
    """

    HIDDEN_NAME = "Hidden"
    HIDDEN_HINT = "Click to show what this is."

    def __init__(self, definition, state, icon: QPixmap | None, parent=None,
                 *, on_toggle=None):
        super().__init__(parent)
        self.key = definition.key
        self.definition = definition
        self.earned = bool(state is not None and state.earned)
        #: Hidden, not yet earned, and not yet asked about.
        self.concealed = bool(definition.hidden and not self.earned)
        #: Somebody clicked it to see what it was – kept when the row is redrawn.
        self.asked = False
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        if self.concealed:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setToolTip(self.HIDDEN_HINT)

        row = QHBoxLayout(self)
        row.setContentsMargins(4, 6, 4, 6)
        row.setSpacing(10)

        self._icon = _rounded(icon or QPixmap(), ICON_SIZE)
        self._locked = not self.earned
        # The tick sits on the corner of the picture rather than in a column
        # of its own: a column indents every row away from its own heading,
        # including the locked ones that have no tick to show.
        self.picture = _IconLabel(self._icon, self._locked, concealed=self.concealed,
                                  earned=self.earned)
        self.has_icon = icon is not None and not icon.isNull()
        row.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignTop)

        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(2)
        self._name = label("", wrap=True)
        text.addWidget(self._name)
        self._description = label("", "muted", wrap=True, size=8)
        text.addWidget(self._description)
        self._footer = label("", "faint", size=8)
        text.addWidget(self._footer)
        row.addLayout(text, 1)

        # How many people have it, at the right-hand end. The bar behind the
        # row says the same thing at a glance; this is the number itself.
        self._percent = label("", "muted", size=9.5, bold=True)
        self._percent.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._percent.setFixedWidth(PERCENT_WIDTH)
        row.addWidget(self._percent, 0, Qt.AlignmentFlag.AlignVCenter)

        # A counter part-way along gets a bar; a plain locked one does not,
        # because an empty bar on forty rows is just noise.
        self._bar = None
        if state is not None and state.partial:
            bar = QProgressBar()
            bar.setRange(0, max(1, state.target))
            bar.setValue(state.progress)
            bar.setTextVisible(True)
            bar.setFormat(f"{state.progress} / {state.target}")
            bar.setFixedHeight(16)
            text.addWidget(bar)
            self._bar = bar

        self._state = state
        #: 0 → 1 while the rarity arrives; 1 when it was there from the start.
        self._fade = 1.0
        self._animation = None
        self._fill_text()

        # Cheat mode: a switch per achievement, only when it is turned on for
        # this kind of game – Steam's or an emulator's.
        self.switch = None
        if on_toggle is not None:
            from playrax.api.ui import Toggle
            switch = Toggle(self.earned)
            switch.setToolTip("Unlock or re-lock this achievement")
            switch.toggled.connect(lambda value, k=definition.key: on_toggle(k, bool(value)))
            row.addWidget(switch, 0, Qt.AlignmentFlag.AlignVCenter)
            self.switch = switch

    # ── what it says ──
    def _fill_text(self) -> None:
        definition, state = self.definition, self._state
        self._fill_percent()
        if self.concealed:
            self._name.setText(self.HIDDEN_NAME)
            self._description.setText(self.HIDDEN_HINT)
            self._description.setVisible(True)
            self._footer.setVisible(False)
            self.update()
            # Nothing about a concealed one is searchable, including its name:
            # a search box that finds what the page will not show is a spoiler
            # with extra steps.
            self.haystack = ""
            return

        self._name.setText(definition.label)
        self._description.setText(definition.description)
        self._description.setVisible(bool(definition.description))

        when = (f"Unlocked {_when(state.earned_at)}"
                if self.earned and state is not None and state.earned_at else "")
        self._footer.setText(when)
        self._footer.setVisible(bool(when))
        self.update()

        self.haystack = definition.label.lower()
        if definition.description:
            self.haystack += " " + definition.description.lower()

    def _fill_percent(self) -> None:
        """How rare it is: the bar behind the row and the figure at the end of it.

        Not a sentence: "73.0% of players — common" on forty rows is forty
        copies of the same sentence to read instead of one shape to glance at.
        """
        definition = self.definition
        if definition.percent is not None:
            self._percent.setText(f"{definition.percent:.1f}%")
            self._percent.setToolTip(
                f"{definition.percent:.1f}% of players have this"
                + (f" — {definition.rarity}" if definition.rarity else ""))
        else:
            self._percent.setText("")
            self._percent.setToolTip("")

    def matches(self, definition, state) -> bool:
        """Whether this row can stand for ``definition`` and ``state`` as it is.

        A row is kept between redraws when only its rarity moved – the picture,
        the name and the switch stay put, and the figure fades in – and made
        again when anything a person would read has changed.
        """
        earned = bool(state is not None and state.earned)
        mine = self._state
        return (self.definition.label == definition.label
                and self.definition.description == definition.description
                and self.definition.hidden == definition.hidden
                and self.earned == earned
                and getattr(mine, "progress", 0) == getattr(state, "progress", 0)
                and getattr(mine, "earned_at", 0) == getattr(state, "earned_at", 0))

    def set_definition(self, definition) -> None:
        """Take a newer description of the same achievement – one with its rarity.

        The figure and the bar fade in rather than appear, because they arrive
        while somebody is already reading the list and a column of numbers
        snapping in under them is the jolt this exists to avoid.
        """
        arriving = self.definition.percent is None and definition.percent is not None
        self.definition = definition
        self._fill_percent()
        if arriving and self.isVisible():
            self._fade_in()
        else:
            self.update()

    def _fade_in(self) -> None:
        effect = QGraphicsOpacityEffect(self._percent)
        effect.setOpacity(0.0)
        self._percent.setGraphicsEffect(effect)
        animation = QVariantAnimation(self)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.setDuration(FADE_MS)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)

        def step(value):
            self._fade = float(value)
            effect.setOpacity(self._fade)
            self.update()

        def done():
            self._fade = 1.0
            # An effect per row costs a render per row; it goes once it is done.
            self._percent.setGraphicsEffect(None)
            self._animation = None
            self.update()

        animation.valueChanged.connect(step)
        animation.finished.connect(done)
        self._fade = 0.0
        self._animation = animation
        animation.start()

    def reveal(self) -> None:
        """Show what a hidden one actually is, because somebody asked."""
        if not self.concealed:
            return
        self.asked = True
        self.concealed = False
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setToolTip("")
        self.picture.set_concealed(False)
        self._fill_text()

    def mousePressEvent(self, event):
        if self.concealed and event.button() == Qt.MouseButton.LeftButton:
            self.reveal()
            event.accept()
            return
        super().mousePressEvent(event)

    def set_icon(self, icon: QPixmap | None) -> None:
        """Put the picture in once it has been fetched."""
        if icon is None or icon.isNull():
            return
        self._icon = _rounded(icon, ICON_SIZE)
        self.picture.set_pixmap(self._icon)
        self.has_icon = True

    # ── how rare it is, drawn behind the row ──
    def paintEvent(self, _):
        """A bar across the row as wide as the share of players who have it.

        The number alone makes you read and compare forty of them; the bar is
        the same fact as a shape, so a list sorted by rarity reads as a slope.
        Behind the row rather than beside it, because a column of bars would
        take width from the only thing that needs it, which is the name.
        """
        percent = self.definition.percent
        if percent is None:
            return
        t = theme()
        painter = QPainter(self)
        # Arriving, it grows from the left as it fades in: the length is the
        # thing it says, so the length is what moves.
        fade = self._fade
        # As far as the figure at the end and no further, or the edge of a
        # common one runs through its own number.
        room = self.width() - PERCENT_WIDTH - 16
        width = room * max(0.0, min(100.0, percent)) / 100.0 * fade
        if width < 1:
            return
        # A lift rather than a colour: it is behind the text, and text on a
        # coloured band is the thing this is meant to avoid.
        painter.fillRect(QRectF(0, 0, width, self.height()), t.c("text", 0.05 * fade))
        # The edge is the part you actually read the length from.
        painter.fillRect(QRectF(width - EDGE_WIDTH, 0, EDGE_WIDTH, self.height()),
                         t.c("accent", 0.85 * fade))


class SetHeading(QWidget):
    """The name of one set, how far through it you are, and a click to fold it away."""

    HEIGHT = 46

    def __init__(self, title: str, done: int, total: int, folded: bool, on_click, parent=None):
        super().__init__(parent)
        self.title, self.done, self.total, self.is_folded = title, done, total, folded
        self._on_click = on_click
        self.setFixedHeight(self.HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAccessibleName(f"{title}, {done} of {total}")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self._on_click()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._on_click()
            return
        super().keyPressEvent(event)

    def paintEvent(self, _):
        t = theme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        lit = self.underMouse() or self.hasFocus()
        line = QRectF(4, 10, self.width() - 8, 22)
        mark = icons.pixmap("chevron_right" if self.is_folded else "chevron_down", 14,
                            t.c("text") if lit else t.c("text_muted"))
        painter.drawPixmap(int(line.left()), int(line.center().y() - 7), mark)
        font = painter.font()
        font.setPointSizeF(10.5)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        count = f"{self.done} of {self.total}"
        metrics = painter.fontMetrics()
        room = metrics.horizontalAdvance(count) + 16
        painter.setPen(t.c("text"))
        painter.drawText(line.adjusted(22, 0, -room, 0),
                         int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                         metrics.elidedText(self.title, Qt.TextElideMode.ElideRight, int(line.width()) - 22 - room))
        painter.setPen(t.c("text") if self.done == self.total else t.c("text_muted"))
        painter.drawText(line, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight), count)
        track = QRectF(4, self.HEIGHT - 9, self.width() - 8, 3)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(t.c("text", 0.09))
        painter.drawRoundedRect(track, 1.5, 1.5)
        if self.done and self.total:
            track.setWidth(max(3.0, track.width() * self.done / self.total))
            painter.setBrush(t.c("accent"))
            painter.drawRoundedRect(track, 1.5, 1.5)


class _IconLabel(QWidget):
    """The picture, drawn dimmed and grey while the achievement is locked.

    A concealed one is not drawn at all – a question mark in its place, so the
    artwork gives nothing away before somebody asks to see it.
    """

    def __init__(self, pixmap: QPixmap, locked: bool, parent=None, *, concealed: bool = False,
                 earned: bool = False):
        super().__init__(parent)
        self._pixmap = pixmap
        self._locked = locked
        self._concealed = concealed
        self._earned = earned
        self.setFixedSize(ICON_SIZE, ICON_SIZE)
        if earned:
            self.setToolTip("Unlocked")

    def set_pixmap(self, pixmap: QPixmap) -> None:
        """The picture arrived after the row was drawn, which is the usual way."""
        self._pixmap = pixmap
        self._grey_cache = None
        self.update()

    def set_concealed(self, concealed: bool) -> None:
        self._concealed = concealed
        self.update()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = theme()
        if self._concealed or self._pixmap.isNull():
            path = QPainterPath()
            path.addRoundedRect(0, 0, ICON_SIZE, ICON_SIZE, t.round(8), t.round(8))
            painter.setPen(QPen(t.c("border"), 1))
            painter.setBrush(t.c("text", 0.05))
            painter.drawPath(path)
            if self._concealed:
                mark = painter.font()
                mark.setPointSizeF(max(10.0, ICON_SIZE * 0.42))
                mark.setWeight(QFont.Weight.Bold)
                painter.setFont(mark)
                painter.setPen(t.c("text", 0.32))
                painter.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter), "?")
            self._draw_tick(painter, t)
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
        painter.setOpacity(1.0)
        self._draw_tick(painter, t)

    def _draw_tick(self, painter: QPainter, t) -> None:
        """A tick on the corner of one you have.

        The greyed picture says it too, but in a flat list the unlocked ones
        are scattered through the rest and greyness is not something the eye
        can pick out of a column.
        """
        if not self._earned:
            return
        box = QRectF(ICON_SIZE - TICK_SIZE, ICON_SIZE - TICK_SIZE, TICK_SIZE, TICK_SIZE)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(t.c("accent"))
        painter.drawEllipse(box)
        tick = QPainterPath()
        tick.moveTo(box.left() + TICK_SIZE * 0.26, box.top() + TICK_SIZE * 0.52)
        tick.lineTo(box.left() + TICK_SIZE * 0.44, box.top() + TICK_SIZE * 0.70)
        tick.lineTo(box.left() + TICK_SIZE * 0.76, box.top() + TICK_SIZE * 0.32)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(t.on_accent), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                            Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(tick)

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

    #: How many new rows are made before the window gets a turn.
    AT_ONCE = 60
    #: How often an open page asks whether the files behind it have changed.
    LOOK_EVERY = 2500

    def __init__(self, extension, game, parent=None):
        super().__init__(parent)
        self.ext = extension
        self.game = game
        self._rows: list[AchievementRow] = []
        self._keep: dict[str, AchievementRow] = {}     # drawn before, not placed again yet
        self._laying = None                            # the rows still to come
        self._cheating = False
        self._appid = ""
        self._schema = None
        self._sections: list[tuple[QWidget | None, list[AchievementRow]]] = []
        self._folded: dict[int, bool] = {}             # as they are drawn now
        self._searching = False
        self._stamp = None
        # Pictures arrive after the list is drawn — there are hundreds of them
        # and they come one request at a time — so the page is told when some
        # have landed and puts them into the rows that are already there.
        self.ext.icons_ready.connect(self._icons_arrived)
        # So does how rare each one is, when Steam's list was not on disk yet:
        # the rows already drawn take it in place rather than the page waiting
        # for the next time it is opened, which is what it used to do.
        self.ext.schema_ready.connect(self._schema_arrived)
        # And an unlock while the game runs, for a page left open beside it.
        self.ext.state_changed.connect(self._state_arrived)

        outer = QVBoxLayout(self)
        # The game page's stack adds no padding, so the tab sets its own.
        outer.setContentsMargins(28, 22, 28, 28)
        outer.setSpacing(10)

        # One line, not a panel. How far through you are is two numbers, and a
        # card with a heading, a bar and a sentence about which emulator wrote
        # the file took a fifth of the page to say them. Where it was read from
        # is still worth knowing and is in the tooltip.
        self.summary = label("", size=11, bold=True)
        outer.addWidget(self.summary)

        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(10)
        self.search = SearchField("Search achievements")
        self.search.textChanged.connect(self._filter)
        controls.addWidget(self.search, 1)
        # Chips, the same as the store's filters: this picks which of several
        # lists you are looking at, which is what a chip is for in Playrax.
        self.sort_group = QButtonGroup(self)
        self.sort_group.setExclusive(True)
        self.sort_chips: dict[str, Chip] = {}
        chosen = self.ext.sort_order()
        for key, text, hint in SORTS:
            chip = Chip(text, parent=self)
            chip.setToolTip(hint)
            chip.setChecked(key == chosen)
            chip.clicked.connect(lambda _=False, k=key: self._sort_changed(k))
            self.sort_group.addButton(chip)
            self.sort_chips[key] = chip
            controls.addWidget(chip, 0)
        outer.addLayout(controls)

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

        # The list changes while the page is open – a game played beside it, or
        # one Steam has just caught up on – and while it is not, when nobody
        # is told. So it looks for itself, but only while it is being looked at.
        self._looking = QTimer(self)
        self._looking.setInterval(self.LOOK_EVERY)
        self._looking.timeout.connect(self._look)
        self.reload()
        self.ext.opened(self.game)

    def showEvent(self, event):
        super().showEvent(event)
        self._look()
        self._looking.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._looking.stop()

    def _look(self) -> None:
        """Draw it again if any of the files it came from has been written to."""
        stamp = self.ext.stamp(self.game)
        if stamp != self._stamp:
            self.reload()

    # ── drawing ──
    def reload(self) -> None:
        """Read what is on disk and draw it."""
        data = self.ext.state_for(self.game)
        self._stamp = self.ext.stamp(self.game)
        if data is None:
            self._appid = self.ext.appid_of(self.game)      # so that its list arriving is noticed
            self._nothing(
                "No achievement data yet",
                "Nothing has written an achievement file for this game. That file appears the "
                "first time the game's Steam emulator records something, so play it once and "
                "come back.")
            return
        schema, states, where = data
        self._appid = appid = schema.appid
        if not states and not len(schema):
            self._nothing(
                "No achievements found",
                "The save file is there but empty, and Steam does not list achievements for "
                "this game either.")
            return

        keys, earned = listed(schema, states)
        total = len(keys)
        percent = (100.0 * len(earned) / total) if total else 0.0
        self.summary.setText(f"{len(earned)} of {total} unlocked  ·  {percent:.0f}%")
        self.summary.setToolTip(f"Read from {where}" if where else "")

        self._fill(schema, states, keys, earned, appid)
        self.empty.hide()
        self.scroll.show()
        self.search.show()
        for chip in self.sort_chips.values():
            chip.show()
        self.summary.show()

    def _toggle(self, key: str, unlocked: bool) -> None:
        """A switch was flipped: change it, then redraw from what is now true.

        Redrawn either way – a change that was refused has to put the switch
        back where it was, not leave it saying something that is not so.
        """
        self.ext.set_unlocked(self.game, key, unlocked, on_done=lambda _ok: self.reload())

    def _schema_arrived(self, appid: str) -> None:
        """Steam's list for some game landed. If it is this one, take it in."""
        if appid and appid == self._appid:
            self.reload()

    def _state_arrived(self, game_id: str) -> None:
        if game_id == getattr(self.game, "id", None):
            self.reload()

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
        """Lay the rows out, keeping every one that has not changed.

        Redrawing from scratch made the list blink each time anything moved –
        a sort, an unlock, the rarity arriving. A row whose achievement reads
        the same is moved rather than rebuilt, so what changes is only what
        actually changed, and the scroll position stays where it was.
        """
        cheating = self.ext.can_cheat(self.game)
        self._schema, self._appid = schema, appid
        old = {row.key: row for row in self._rows}
        asked = {key for key, row in old.items() if row.asked}
        # Rows an unfinished redraw had not got to yet, and – when the switches
        # came or went – all of them.
        spare = list(self._keep.values())
        if self._cheating != cheating:
            spare, old = spare + list(old.values()), {}
        for row in spare:
            row.setParent(None)
            row.deleteLater()
        self._keep, self._cheating = old, cheating
        scrolled = self.scroll.verticalScrollBar().value()

        holder = self.list.parentWidget()
        holder.setUpdatesEnabled(False)
        # As tall as it was until all of it is back, or the page jumps to the
        # top while a long one is being laid.
        holder.setMinimumHeight(holder.height() if old else 0)
        while self.list.count():
            item = self.list.takeAt(0)
            widget = item.widget()
            if isinstance(widget, AchievementRow):
                # Out of sight until it has its new place: left where it was,
                # it was drawn over whatever came to be there.
                widget.hide()
            elif widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._rows, self._sections = [], []
        sections = self._groups(schema, states, keys, earned)
        self._folded = self._folds(sections, appid)
        self._laying = self._lay_rows(sections, schema, states, appid, asked, scrolled)
        self._lay_some()

    def _folds(self, sections, appid: str) -> dict[int, bool]:
        """Which sets start folded away: a DLC that is not here and has nothing earned in it.

        Unless somebody has said otherwise about it, which is remembered.
        """
        sets = [section for section in sections if section.group is not None]
        if not sets:
            return {}
        chosen, installed = self.ext.folded(appid), self.ext.installed_dlc(self.game)
        return {s.group.id: chosen.get(str(s.group.id), bool(
            installed is not None and s.group.dlc and s.group.dlc not in installed and not s.done))
            for s in sets}

    def _fold(self, number: int) -> None:
        self.ext.set_folded(self._appid, number, not self._folded.get(number, False))
        self.reload()

    def _lay_some(self) -> None:
        """Lay rows until a screenful of new ones is made; the rest follow at once.

        A new row is most of a millisecond and there can be five hundred,
        which all together is a window that has stopped.
        """
        if self._laying is None:
            return
        holder = self.list.parentWidget()
        holder.setUpdatesEnabled(False)
        try:
            for _ in range(self.AT_ONCE):
                next(self._laying)
        except StopIteration:
            self._laying = None
            holder.setMinimumHeight(0)
        self.list.activate()                    # placed before it is drawn, not after
        holder.setUpdatesEnabled(True)
        if self._laying is not None:
            QTimer.singleShot(0, self, self._lay_some)

    def _lay_rows(self, sections, schema, states, appid, asked, scrolled):
        """Every row in order, stopping after each that had to be made."""
        needle = self.search.text().strip().lower()
        for section in sections:
            if not section.keys:
                continue
            heading, rows, folded = None, [], False
            if section.group is not None:
                number = section.group.id
                # What is being searched for may be in one that is folded away.
                folded = self._folded.get(number, False) and not needle
                heading = SetHeading(section.title, section.done, len(section.keys), folded,
                                     lambda n=number: self._fold(n))
                self.list.addWidget(heading)
            elif section.title:
                heading = section_label(f"{section.title} — {len(section.keys)}")
                heading.setContentsMargins(2, 10, 2, 2)
                self.list.addWidget(heading)
            self._sections.append((heading, rows))
            for key in section.keys if not folded else ():
                definition, state = schema.get(key), states.get(key)
                row = self._keep.get(key)
                kept = row is not None and row.matches(definition, state)
                if kept:
                    del self._keep[key]
                    row.set_definition(definition)
                else:
                    row = AchievementRow(definition, state,
                                         self.ext.icon_for(self.game, definition, appid),
                                         on_toggle=self._toggle if self._cheating else None)
                    if key in asked:
                        row.reveal()        # somebody had already asked to see this hidden one
                self.list.addWidget(row)
                row.setVisible(not needle or needle in row.haystack)
                self._rows.append(row)
                rows.append(row)
                if not kept:
                    yield
        for row in self._keep.values():
            row.setParent(None)
            row.deleteLater()
        self._keep = {}
        self.list.addStretch()
        self._filter(self.search.text())
        QTimer.singleShot(0, self, lambda: self._scroll_to(scrolled))

    def _scroll_to(self, value: int) -> None:
        try:
            self.scroll.verticalScrollBar().setValue(value)
        except RuntimeError:                    # the page went in the meantime
            pass

    def _groups(self, schema, states, keys, earned) -> list[Section]:
        return sections_for(self.ext.sort_order(), schema, states, keys, earned)

    def _sort_changed(self, order: str) -> None:
        self.ext.set_sort_order(order)
        if self._schema is not None:
            self.reload()

    def _nothing(self, title: str, text: str) -> None:
        self._laying = None
        self.summary.hide()
        self.search.hide()
        for chip in self.sort_chips.values():
            chip.hide()
        self.scroll.hide()
        self.empty.set_text(title, text)
        self.empty.show()

    def _filter(self, text: str) -> None:
        needle = text.strip().lower()
        searching, self._searching = self._searching, bool(needle)
        if searching != self._searching and any(self._folded.values()) and self._schema is not None:
            self.reload()               # the folded ones open for the search, and close after it
            return
        for heading, rows in self._sections:
            for row in rows:
                row.setVisible(not needle or needle in row.haystack)
            if heading is not None:
                # A heading over nothing says there is something under it.
                heading.setVisible(not needle or any(needle in row.haystack for row in rows))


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
        path.addRoundedRect(0.5, 0.5, self.width() - 1, self.height() - 1, t.round(12), t.round(12))
        painter.setBrush(t.c("elevated"))
        # Rare ones get the theme's gold for an edge instead of the usual accent. It is the one
        # bit of ceremony the format allows, and it is the moment for it.
        rare = (self._definition.percent is not None and self._definition.percent < 5)
        painter.setPen(QPen(t.c("warning") if rare else t.c("accent", 0.55), 1.4))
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
