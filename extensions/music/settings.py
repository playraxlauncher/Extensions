"""Music's pages in Settings: what is about all of it, and what is shown over a game. Every service has a page of its own beside them."""

from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QLinearGradient, QPainter, QPainterPath
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QSizePolicy, QSlider, QVBoxLayout, QWidget

from playrax.api import icons, theme, tr
from playrax.api.layer import PLACES
from playrax.api.ui import Card, Chip, FlowLayout, FormRow, IconButton, Segmented, ToggleRow, button, discard, label

from .over import LEFT, SAMPLE, USUAL
from .overlay import LOOKS, PARTS, NowPlaying


#: Seeing blurred what is behind something is asked of the desktop, and Hyprland is the one that can be asked.
GLASS = bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"))


class Programs(Card):
    """Which other programs are listened to: all of them, all but some, or only some."""

    def __init__(self, extension, parent=None):
        super().__init__(parent)
        self.ext, others = extension, extension.hub.others
        self.add(label(tr("music_apps"), bold=True))
        self.add(label(tr("music_apps_hint"), "muted", wrap=True, size=9))
        self.how = QComboBox()
        for mode in others.MODES:
            self.how.addItem(tr(f"music_apps_{mode}"), mode)
        self.how.setCurrentIndex(max(0, self.how.findData(others.mode)))
        self.how.currentIndexChanged.connect(lambda _i: (others.choose(self.how.currentData()), self.refresh()))
        self.add(FormRow(tr("music_apps_how"), self.how))
        holder = QWidget()
        self.chips = FlowLayout(holder, h_spacing=6, v_spacing=6)
        self.chips.setContentsMargins(0, 0, 0, 0)
        self.holder = holder
        self.add(holder)
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        self.name = QLineEdit()
        self.name.setPlaceholderText(tr("music_apps_name"))
        self.name.returnPressed.connect(self._add_name)
        line.addWidget(self.name, 1)
        line.addWidget(button(tr("music_apps_add"), icon_name="plus", on_click=self._add_name))
        self.row = row
        self.add(row)
        self.none = label(tr("music_apps_none"), "muted", wrap=True, size=9)
        self.add(self.none)
        self.refresh()

    def _add_name(self) -> None:
        name = self.name.text().strip()
        if name:
            self.ext.hub.others.tick(name, True)
            self.name.clear()
            self.refresh()

    def refresh(self) -> None:
        others = self.ext.hub.others
        while self.chips.count():
            item = self.chips.takeAt(0)
            if item.widget() is not None:
                discard(item.widget())
        picking = others.mode != "all"
        ticked, names = others.ticked(), others.seen()
        for name in names:
            chip = Chip(name)
            chip.setCheckable(True)
            chip.setChecked(name.casefold() in ticked)
            chip.toggled.connect(lambda on, n=name: others.tick(n, bool(on)))
            self.chips.addWidget(chip)
        self.holder.setVisible(picking and bool(names))
        self.row.setVisible(picking)
        self.none.setVisible(picking and not names)


class Tracking(Card):
    """What keeps a list of what is listened to, said on the page somebody looks at first."""

    def __init__(self, extension, parent=None):
        super().__init__(parent)
        self.add(label(tr("music_track_page"), bold=True))
        on = [t.name for t in extension.trackers.on]
        self.add(label(tr("music_track_on", names=", ".join(on)) if on else tr("music_track_none"), "muted", wrap=True, size=9))
        row = QHBoxLayout()
        row.addWidget(button(tr("music_track_set_up"), icon_name="chart", on_click=lambda: extension.api.ui.open_settings("ext:music:trackers")))
        row.addStretch()
        self.body.addLayout(row)


class General(QWidget):
    """What is about all of it, and the music on this computer."""

    def __init__(self, extension, parent=None):
        super().__init__(parent)
        self.ext, self.local = extension, extension.local
        config = extension.config
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(14)
        card = Card()
        self.how = QComboBox()
        for key in ("keep", "quiet", "pause"):
            self.how.addItem(tr(f"music_in_games_{key}"), key)
        self.how.setCurrentIndex(max(0, self.how.findData(config.get("in_games") or "keep")))
        self.how.currentIndexChanged.connect(lambda _i: config.set("in_games", self.how.currentData()))
        card.add(FormRow(tr("music_in_games"), self.how))
        for key, title, hint in (("bar", "music_bar", "music_bar_hint"), ("marks", "music_marks", "music_marks_hint"), ("radio", "music_radio_on", "music_radio_on_hint"), ("others", "music_others_on", "music_others_on_hint"), ("tell_lost", "music_tell_lost", "music_tell_lost_hint"), ("history", "music_history_on", "music_history_on_hint")):
            toggle = ToggleRow(tr(title), tr(hint), config.get(key, True) is not False)
            toggle.toggled.connect(lambda on, key=key: config.set(key, bool(on)))
            card.add(toggle)
        lay.addWidget(card)
        lay.addWidget(Programs(extension))
        lay.addWidget(Tracking(extension))

        card = Card()
        card.add(label(tr("music_folders"), bold=True))
        card.add(label(tr("music_folders_hint"), "muted", wrap=True, size=9))
        self.folders = QVBoxLayout()
        self.folders.setSpacing(6)
        card.body.addLayout(self.folders)
        row = QHBoxLayout()
        row.addWidget(button(tr("music_folder_add"), icon_name="plus", on_click=self._add))
        row.addWidget(button(tr("music_look_again"), icon_name="refresh", on_click=lambda: self.local.look_again()))
        row.addStretch()
        card.body.addLayout(row)
        lay.addWidget(card)

        card = Card()
        card.add(label(tr("music_services"), bold=True))
        card.add(label(tr("music_services_where"), "muted", wrap=True, size=9))
        row = QHBoxLayout()
        row.addWidget(button(tr("music_services_open"), icon_name="plus", on_click=lambda: extension.show_part("services")))
        row.addStretch()
        card.body.addLayout(row)
        lay.addWidget(card)
        lay.addStretch()
        self._list()

    def _list(self) -> None:
        while self.folders.count():
            discard(self.folders.takeAt(0).widget())
        for folder in self.local.folders():
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            home = str(Path.home())
            line.addWidget(label("~" + str(folder)[len(home):] if str(folder).startswith(home + "/") else str(folder)), 1)
            line.addWidget(IconButton("trash", tr("music_folder_remove"), 28, 14))
            line.itemAt(1).widget().clicked.connect(lambda _=False, f=folder: self._remove(f))
            self.folders.addWidget(row)

    def _add(self) -> None:
        folder = self.ext.api.ui.ask_folder(tr("music_folder_add"))
        if folder is not None and folder not in self.local.folders():
            self.local.set_folders([*self.local.folders(), folder])
            self._list()

    def _remove(self, folder: Path) -> None:
        """Only from the list: nothing on the disk is touched."""
        self.local.set_folders([f for f in self.local.folders() if f != folder])
        self._list()


# ── what is shown over a game ────────────────────────────────────────────────
class Preview(QWidget):
    """A game's screen, small, with the overlay in it where it is going to be and as large as it is going to be."""

    def __init__(self, over, parent=None):
        super().__init__(parent)
        self.over = over
        self.picture = NowPlaying()                      # it is never shown: only what it paints is
        self.picture.setParent(self)
        self.picture.hide()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._then = time.time() - 74
        self._tick = QTimer(self)
        self._tick.setInterval(500)
        self._tick.timeout.connect(self.update)
        over.config.on_change(self._changed)
        over.hub.changed.connect(self.update)

    def _changed(self, _values, _changed) -> None:
        import shiboken6
        if shiboken6.isValid(self):
            self.update()

    def sizeHint(self) -> QSize:                                 # noqa: N802 – Qt
        return QSize(560, 315)

    def resizeEvent(self, e):                                    # noqa: N802
        super().resizeEvent(e)
        self.setFixedHeight(round(min(self.width(), 640) * 9 / 16))

    def showEvent(self, e):                                      # noqa: N802
        super().showEvent(e)
        self._tick.start()

    def hideEvent(self, e):                                      # noqa: N802
        super().hideEvent(e)
        self._tick.stop()

    def paintEvent(self, _e):                                    # noqa: N802
        t, p = theme.current(), QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        wide = min(self.width(), 640)
        box = QRectF((self.width() - wide) / 2, 0, wide, wide * 9 / 16)
        path = QPainterPath()
        path.addRoundedRect(box, t.round(12), t.round(12))
        p.setClipPath(path)
        self._scene(p, box)
        screen = QGuiApplication.primaryScreen()
        share = box.width() / (screen.geometry().width() if screen is not None else 1920)
        about, look = self.over.about(), self.over.look()
        if about["song"] is None:
            about = {**SAMPLE, "at_": 74.0, "when": self._then + 74}
        elif self.over.hub.now.track is None:
            about |= {"at_": 74.0, "when": self._then + 74}
        else:
            about |= {"at_": self.over.hub.now.position, "when": time.time()}
        colours = {n: getattr(t, n) for n in ("elevated", "text", "accent")}
        self.picture.said = {**about, **look, "show": True, "colours": colours, "fonts": t.families()}
        self.picture._way = {"paused": (0, 0 if about["playing"] else 1, 0, 0), "loading": (0, 1 if about["loading"] else 0, 0, 0)}
        large, tall = self.picture.wanted()
        across, down = look["margin"]
        at = look["at"]
        x = across if "left" in at else box.width() / share - large - across if "right" in at else (box.width() / share - large) / 2
        y = down if "top" in at else box.height() / share - tall - down if "bottom" in at else (box.height() / share - tall) / 2
        p.save()
        p.translate(box.topLeft())
        p.scale(share, share)
        p.translate(x, y)
        p.setOpacity(1.0 if self.over.on else 0.45)
        self.picture.paint(p)
        p.restore()

    @staticmethod
    def _scene(p: QPainter, box: QRectF) -> None:
        """An evening in some game or other."""
        g = QLinearGradient(box.topLeft(), box.bottomLeft())
        for at, colour in ((0.0, "#26335f"), (0.45, "#8a5a86"), (0.72, "#e79a6a"), (1.0, "#f3c58a")):
            g.setColorAt(at, QColor(colour))
        p.fillRect(box, g)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 236, 200, 230))
        p.drawEllipse(QPointF(box.left() + box.width() * 0.62, box.top() + box.height() * 0.60), box.width() * 0.045, box.width() * 0.045)
        for colour, base, some in (("#6d4a78", 0.70, (0.10, 0.02, 0.13, 0.05, 0.11, 0.03, 0.09)), ("#3d3358", 0.80, (0.02, 0.10, 0.04, 0.13, 0.05, 0.09, 0.01)), ("#1b1a30", 0.92, (0.05, 0.02, 0.08, 0.03, 0.05, 0.07, 0.04))):
            hills = QPainterPath(QPointF(box.left(), box.bottom()))
            hills.lineTo(box.left(), box.top() + box.height() * (base - some[0]))
            step = box.width() / (len(some) - 1)
            for i in range(1, len(some)):
                x, y = box.left() + step * i, box.top() + box.height() * (base - some[i])
                before = box.top() + box.height() * (base - some[i - 1])
                hills.cubicTo(x - step / 2, before, x - step / 2, y, x, y)
            hills.lineTo(box.right(), box.bottom())
            p.setBrush(QColor(colour))
            p.drawPath(hills)


class PlacePicker(QWidget):
    """The edges and corners of a screen, to press on one."""

    chosen = Signal(str)
    CELLS = ("top-left", "top", "top-right", "left", "", "right", "bottom-left", "bottom", "bottom-right")

    def __init__(self, at: str, parent=None):
        super().__init__(parent)
        self.at, self._over = at, -1
        self.setFixedSize(148, 84)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _box(self, i: int) -> QRectF:
        wide, tall = self.width() / 3, self.height() / 3
        return QRectF(i % 3 * wide, i // 3 * tall, wide, tall).adjusted(5, 5, -5, -5)

    def put(self, at: str) -> None:
        if at in PLACES and at != self.at:
            self.at = at
            self.update()
            self.chosen.emit(at)

    def mouseMoveEvent(self, e):                                 # noqa: N802
        self._over = next((i for i in range(9) if self._box(i).adjusted(-5, -5, 5, 5).contains(e.position())), -1)
        self.update()

    def leaveEvent(self, _e):                                    # noqa: N802
        self._over = -1
        self.update()

    def mouseReleaseEvent(self, e):                              # noqa: N802
        if self._over >= 0 and e.button() == Qt.MouseButton.LeftButton:
            self.put(self.CELLS[self._over])

    def keyPressEvent(self, e):                                  # noqa: N802
        way = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1, Qt.Key.Key_Up: -3, Qt.Key.Key_Down: 3}.get(e.key())
        if way is None:
            super().keyPressEvent(e)
            return
        i = self.CELLS.index(self.at) + way
        self.put(self.CELLS[i + way if i == 4 else i] if 0 <= (i + way if i == 4 else i) < 9 else self.at)

    def paintEvent(self, _e):                                    # noqa: N802
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(t.c("accent", 0.8) if self.hasFocus() else t.c("text", 0.16))
        p.setBrush(t.c("text", 0.04))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), t.round(8), t.round(8))
        p.setPen(Qt.PenStyle.NoPen)
        for i, name in enumerate(self.CELLS):
            if name:
                p.setBrush(t.c("accent") if name == self.at else t.c("text", 0.30 if i == self._over else 0.13))
                p.drawRoundedRect(self._box(i), 4, 4)


class OverSettings(QWidget):
    def __init__(self, extension, parent=None):
        super().__init__(parent)
        self.ext, self.over = extension, extension.over
        self._page = QVBoxLayout(self)
        self._page.setContentsMargins(20, 14, 20, 14)
        self._page.setSpacing(0)
        self._inside: QWidget | None = None
        self.over.tried.connect(self._tried)
        self.destroyed.connect(lambda *_, over=self.over: over.try_it(False))       # one that console mode has read was never on the screen
        self._fill()
        self._page.addStretch()

    def _fill(self) -> None:
        old, self._inside = self._inside, QWidget()
        if old is not None:
            self._page.removeWidget(old)
            discard(old)
        config, get = self.ext.config, self.over.get
        lay = QVBoxLayout(self._inside)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)

        card = Card()
        toggle = ToggleRow(tr("music_over_on"), tr("music_over_on_hint"), self.over.on)
        toggle.toggled.connect(self._on)
        card.add(toggle)
        self.said = label("", "muted", wrap=True, size=9)
        card.add(self.said)
        self.over.hub.changed.connect(self._say)
        self._say()
        self.preview = Preview(self.over)
        card.add(self.preview)
        row = QHBoxLayout()
        row.addStretch()
        self.test = button(tr("music_over_try"), icon_name="eye", on_click=self._try)
        row.addWidget(self.test)
        reads = QWidget()                                # console mode reads this page and never shows it: as long as it does, somebody is there
        reads.on_console = lambda: self.over.still_trying() or []
        row.addWidget(reads)
        row.addWidget(button(tr("music_over_usual"), icon_name="refresh", on_click=self._usual))
        row.addStretch()
        card.body.addLayout(row)
        self._tried(self.over.trying)
        if not self.over.layer.available:
            self.test.setEnabled(False)
            card.add(label(tr("music_over_not_here"), "muted", wrap=True, size=9))
        lay.addWidget(card)

        def choice(card: Card, key: str, words: str, some: list[tuple[str, str]], hint: str = "") -> None:
            picks = QComboBox()
            for name, said in some:
                picks.addItem(said, name)
            picks.setCurrentIndex(max(0, picks.findData(get(key))))
            picks.currentIndexChanged.connect(lambda _i: config.set(key, picks.currentData()))
            card.add(FormRow(tr(words), picks, hint))

        def slider(card: Card, key: str, words: str, least: int, most: int, unit: str, step: int = 1) -> None:
            holder = QWidget()
            line = QHBoxLayout(holder)
            line.setContentsMargins(0, 0, 0, 0)
            slide = QSlider(Qt.Orientation.Horizontal)
            slide.setRange(least // step, most // step)
            slide.setValue(round(float(get(key)) / step))
            slide.setMinimumWidth(180)
            slide.wheelEvent = lambda e: e.ignore()              # the page is what a wheel is for
            said = label(f"{round(float(get(key)))}{unit}", "muted")
            said.setFixedWidth(52)
            said.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

            def moved(value: int) -> None:
                said.setText(f"{value * step}{unit}")
                config.set(key, value * step)
            slide.valueChanged.connect(moved)
            line.addWidget(slide, 1)
            line.addWidget(said)
            card.add(FormRow(tr(words), holder, control_stretch=1))

        card = Card()
        looks = Segmented([(name, tr(f"music_over_look_{name}")) for name in LOOKS])
        looks.set_value(get("over_look"))
        looks.changed.connect(lambda name: config.set("over_look", name))
        card.add(label(tr("music_over_look"), bold=True))
        card.add(looks)
        slider(card, "over_size", "music_over_size", 60, 220, " %", 5)
        choice(card, "over_colours", "music_over_colours", [(k, tr(f"music_over_colours_{k}")) for k in ("cover", "theme", "dark", "light")])
        slider(card, "over_solid", "music_over_solid", 0, 100, " %", 2)
        slider(card, "over_round", "music_over_round", 0, 100, " %", 5)
        glass = ToggleRow(tr("music_over_glass"), tr("music_over_glass_hint"), bool(get("over_glass")))
        glass.toggled.connect(lambda on: config.set("over_glass", bool(on)))
        if GLASS or get("over_glass"):
            card.add(glass)
        else:
            glass.deleteLater()
        lay.addWidget(card)

        card = Card()
        card.add(label(tr("music_over_parts"), bold=True))
        holder = QWidget()
        flow = FlowLayout(holder, h_spacing=6, v_spacing=6)
        flow.setContentsMargins(0, 0, 0, 0)
        for part in PARTS:
            chip = Chip(tr(f"music_over_part_{part}"))
            chip.setCheckable(True)
            chip.setChecked(part in get("over_parts"))
            chip.toggled.connect(lambda on, part=part: config.set("over_parts", [p for p in PARTS if (on if p == part else p in get("over_parts"))]))
            flow.addWidget(chip)
        card.add(holder)
        lay.addWidget(card)

        card = Card()
        self.places, named, holder = PlacePicker(get("over_at")), QComboBox(), QWidget()
        for at in PLACES:
            named.addItem(tr(f"music_place_{at}"), at)
        named.setCurrentIndex(max(0, named.findData(get("over_at"))))
        self.places.chosen.connect(lambda at: named.setCurrentIndex(named.findData(at)))
        named.currentIndexChanged.connect(lambda _i: (self.places.put(named.currentData()), config.set("over_at", named.currentData())))
        line = QHBoxLayout(holder)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(12)
        line.addWidget(named)
        line.addWidget(self.places)
        card.add(FormRow(tr("music_over_at"), holder))
        slider(card, "over_x", "music_over_x", 0, 400, " px", 4)
        slider(card, "over_y", "music_over_y", 0, 400, " px", 4)
        screens = QGuiApplication.screens()
        if len(screens) > 1:
            choice(card, "over_screen", "music_over_screen", [("", tr("music_over_screen_game")), *((s.name(), s.name()) for s in screens)])
        lay.addWidget(card)

        card = Card()
        choice(card, "over_when", "music_over_when", [("always", tr("music_over_when_always")), ("songs", tr("music_over_when_songs"))])
        slider(card, "over_seconds", "music_over_seconds", 3, 30, " s")
        choice(card, "over_where", "music_over_where", [("games", tr("music_over_where_games")), ("everywhere", tr("music_over_where_everywhere"))])
        choice(card, "over_paused", "music_over_paused", [("show", tr("music_over_paused_show")), ("hide", tr("music_over_paused_hide"))])
        lay.addWidget(card)

        self._page.insertWidget(0, self._inside)

    def _say(self) -> None:
        import shiboken6
        if shiboken6.isValid(self) and shiboken6.isValid(getattr(self, "said", None)):
            self.said.setText(self.over.status() if self.over.layer.available else "")

    def _on(self, on: bool) -> None:
        self.ext.config.set("over_on", bool(on))
        self.preview.update()
        self._say()

    def _try(self, *_) -> None:
        self.over.try_it(lasts=0.0 if self.isVisible() else LEFT)

    def _tried(self, on: bool) -> None:
        import shiboken6
        if shiboken6.isValid(self) and shiboken6.isValid(self.test):
            self.test.setText(tr("music_over_hide" if on else "music_over_try"))
            self.test.set_icon_name("eye_off" if on else "eye")

    def hideEvent(self, e):                                      # noqa: N802 – Qt
        """Somebody has gone elsewhere, and what they were looking at goes with them."""
        super().hideEvent(e)
        self.over.try_it(False)

    def _usual(self) -> None:
        self.ext.config.update({key: value for key, value in USUAL.items() if key != "over_on"})
        QTimer.singleShot(0, self, self._fill)           # all of its sliders are somewhere else now


__all__ = ["General", "OverSettings", "PlacePicker", "Preview"]
