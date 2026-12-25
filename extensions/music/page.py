"""The page in the window: what every source has, what is in an album, what was looked for, and what is playing."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from playrax.api import theme, tr
from playrax.api.ui import Chip, ElidedLabel, EmptyState, IconButton, ScrollArea, SearchField, Spinner, button, label, make_menu

from .bar import CoverOf
from .model import Thing, songs as counted
from .widgets import Songs, Wall, empty_words


@dataclass
class Place:
    """Where somebody is on the page. ``at`` is how far down it was scrolled."""

    what: str                                     # home, open, search or now
    source: str = ""
    about: object = None
    at: int = 0


class MusicPage(QWidget):
    def __init__(self, extension, parent=None):
        super().__init__(parent)
        self.ext, self.hub, self.pictures = extension, extension.hub, extension.pictures
        self.trail: list[Place] = []
        self._sign: tuple = ()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 18, 26, 0)
        lay.setSpacing(12)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.back = IconButton("chevron_left", tr("music_back"), 30, 16)
        self.back.clicked.connect(self.go_back)
        top.addWidget(self.back)
        self.chips, self.group = QHBoxLayout(), QButtonGroup(self)
        self.chips.setSpacing(6)
        top.addLayout(self.chips)
        top.addStretch(1)
        self.search = SearchField(tr("music_search"))
        self.search.setMaximumWidth(280)
        self.search.setMinimumWidth(150)
        self._typed = QTimer(self)
        self._typed.setSingleShot(True)
        self._typed.setInterval(350)
        self._typed.timeout.connect(self._look_for)
        self.search.textChanged.connect(lambda _t: self._typed.start())
        self.search.returnPressed.connect(self._look_for)
        top.addWidget(self.search, 2)
        gear = IconButton("gear", tr("music_settings"), 30, 16)
        gear.clicked.connect(extension.open_settings)
        top.addWidget(gear)
        top.addSpacing(24)                               # the bell is in that corner
        lay.addLayout(top)
        self.scroll = ScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(ScrollArea.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        lay.addWidget(self.scroll, 1)

        first = next((s for s in self.hub.sources() if s.id == self.ext.config.get("last_source")), None) or next((s for s in self.hub.sources() if s.ready), None)
        self.here = Place("home", first.id if first is not None else "")
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(30)
        self._soon.timeout.connect(self.refresh)
        self.hub.stocked.connect(self._soon.start)
        self.hub.changed.connect(self._changed)
        self._list_sources()
        self.refresh()

    # ── getting about ──
    def go(self, place: Place) -> None:
        self.here.at = self.scroll.verticalScrollBar().value()
        if (place.what, place.source, place.about) == (self.here.what, self.here.source, self.here.about):
            return
        self.trail = [*self.trail[-30:], self.here]
        self._enter(place)

    def go_back(self) -> None:
        if self.trail:
            self._enter(self.trail.pop())

    def _enter(self, place: Place) -> None:
        self.here = place
        self._sign = ()
        self.refresh()
        QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(place.at))

    def to_source(self, source_id: str) -> None:
        self.ext.config.set("last_source", source_id)
        source = self.hub.source(source_id)
        if source is not None:
            source.looked_at()
        self.trail.clear()
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self._enter(Place("home", source_id))

    def show_now(self) -> None:
        self.go(Place("now"))

    def _look_for(self) -> None:
        self._typed.stop()
        words = self.search.text().strip()
        if len(words) < 2:
            if self.here.what == "search" and not words:
                self.go_back()
            return
        if self.here.what == "search":                   # the same page, with other words
            self.here = Place("search", self.here.source, words)
            self._sign = ()
            self.refresh()
        else:
            self.go(Place("search", "", words))

    def keyPressEvent(self, e):                                  # noqa: N802
        if e.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Back) and self.trail:
            self.go_back()
        else:
            super().keyPressEvent(e)

    def mousePressEvent(self, e):                                # noqa: N802
        if e.button() == Qt.MouseButton.BackButton:
            self.go_back()
        else:
            super().mousePressEvent(e)

    # ── what is on it ──
    def _list_sources(self) -> None:
        some = [(s.id, s.name) for s in self.hub.sources()]
        if some == getattr(self, "_listed", None):
            return
        self._listed = some
        while self.chips.count():
            self.chips.takeAt(0).widget().deleteLater()
        for source_id, name in some:
            chip = Chip(name)
            chip.clicked.connect(lambda _on, i=source_id: self.to_source(i))
            chip.setProperty("source", source_id)
            self.group.addButton(chip)
            self.chips.addWidget(chip)

    def _changed(self) -> None:
        if self.here.what == "now":
            self._soon.start()

    def _parts(self) -> tuple:
        """What the page is made from, and so whether it has to be made anew."""
        place = self.here
        if place.what == "now":
            now = self.hub.now
            up = self.hub.current.upcoming() if self.hub.current is not None else []
            return "now", now.track.id if now.track is not None else "", now.of, tuple(t.id for t in up)
        if place.what == "search":
            asked = [(s, self.hub.look(s, "search", place.about)) for s in self.hub.sources() if s.searched and s.ready]
            return "search", place.about, tuple((s.id, f.busy, f.trouble, f.when) for s, f in asked)
        source = self.hub.source(place.source)
        if source is None:
            return ("none",)
        if not source.ready:
            return "waiting", source.id, source.waiting, tuple(w[0] for w in source.ways())
        found = self.hub.look(source, place.what, place.about)
        return place.what, source.id, found.busy and not found.asked, found.trouble, found.when

    def refresh(self) -> None:
        self._list_sources()
        if self.here.what == "home" and self.hub.source(self.here.source) is None and self.hub.sources():
            self.here = Place("home", self.hub.sources()[0].id)
        for chip in self.group.buttons():
            on = self.here.what in ("home", "open") and chip.property("source") == self.here.source
            self.group.setExclusive(False)
            chip.setChecked(on)
            self.group.setExclusive(True)
        self.back.setVisible(bool(self.trail))
        parts = self._parts()
        if parts == self._sign:
            return
        same = bool(self._sign) and parts[:2] == self._sign[:2]
        at = self.scroll.verticalScrollBar().value()
        self._sign = parts
        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, 4, 14, 26)
        lay.setSpacing(10)
        {"now": self._now, "search": self._search, "waiting": self._waiting, "none": self._none}.get(parts[0], self._shelves)(lay)
        lay.addStretch(1)
        self.scroll.setWidget(holder)
        if same:                                         # it is the same page with something else on it
            QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(at))

    def _none(self, lay) -> None:
        lay.addWidget(EmptyState("music", tr("music_no_sources"), tr("music_no_sources_text")), 1)

    def _waiting(self, lay) -> None:
        source = self.hub.source(self.here.source)
        ways = QWidget()
        row = QHBoxLayout(ways)
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch()
        for i, (words, icon, run) in enumerate(source.ways()):
            row.addWidget(button(words, "primary" if not i else None, icon_name=icon, on_click=lambda _=False, run=run: run()))
        row.addStretch()
        lay.addSpacing(60)
        lay.addWidget(EmptyState(source.icon, source.name, source.waiting, ways if source.ways() else None))

    def _busy(self, lay) -> None:
        lay.addSpacing(80)
        lay.addWidget(Spinner(28), 0, Qt.AlignmentFlag.AlignHCenter)

    def _shelves(self, lay) -> None:
        place = self.here
        source = self.hub.source(place.source)
        found = self.hub.look(source, place.what, place.about)
        thing = place.about if place.what == "open" else None
        if thing is not None:
            self._head(lay, thing, found)
        if found.shelves:
            for shelf in found.shelves:
                self._shelf(lay, shelf, thing)
        elif found.busy:
            self._busy(lay)
        else:
            lay.addSpacing(60)
            again = button(tr("music_try_again"), icon_name="refresh", on_click=lambda: source.stocked.emit()) if found.trouble else None
            lay.addWidget(EmptyState("warning" if found.trouble else source.icon, empty_words(found), "", again))

    def _head(self, lay, thing: Thing, found) -> None:
        row = QHBoxLayout()
        row.setSpacing(20)
        if thing.kind != "folder":
            art = _Cover(thing, self.pictures)
            row.addWidget(art)
        words = QVBoxLayout()
        words.setSpacing(4)
        words.addStretch()
        if thing.kind != "folder":
            words.addWidget(label(tr(f"music_kind_{thing.kind}"), "muted", size=9))
        words.addWidget(ElidedLabel(thing.title, size=20, bold=True))
        songs = [t for t in found.things if t.played]
        said = "  ·  ".join(filter(None, [thing.by, thing.note if not thing.by or thing.kind == "album" else "", counted(len(songs)) if len(songs) > 1 and thing.kind != "artist" else ""]))
        if said:
            words.addWidget(ElidedLabel(said, role="muted", size=10))
        if songs or thing.kind not in ("folder",):
            words.addSpacing(8)
            buttons = QHBoxLayout()
            buttons.setSpacing(8)
            buttons.addWidget(button(tr("music_play"), "primary", icon_name="play", on_click=lambda: self._play_all(thing, songs, False)))
            if len(songs) != 1:
                buttons.addWidget(button(tr("music_shuffle"), icon_name="shuffle", on_click=lambda: self._play_all(thing, songs, True)))
            buttons.addStretch()
            words.addLayout(buttons)
        words.addStretch()
        row.addLayout(words, 1)
        lay.addLayout(row)
        lay.addSpacing(10)

    def _play_all(self, thing: Thing, songs: list[Thing], shuffle: bool) -> None:
        if songs:
            self.hub.play(songs, 0, thing, shuffle=shuffle)
        else:
            self.hub.play_all(thing, shuffle=shuffle)

    def _shelf(self, lay, shelf, of: Thing | None = None, *, rows: int = 1) -> None:
        if not shelf.things:
            return
        songs = [t for t in shelf.things if t.played and t.kind != "station"]
        rest = [t for t in shelf.things if t not in songs] if len(songs) != len(shelf.things) else []
        if shelf.title:
            head = QHBoxLayout()
            head.addWidget(label(shelf.title, size=13, bold=True))
            head.addStretch()
            if shelf.more is not None:
                head.addWidget(button(tr("music_show_all"), compact=True, on_click=lambda: self.go(Place("open", shelf.more.source, shelf.more))))
            lay.addSpacing(8)
            lay.addLayout(head)
        if rest:
            wall = Wall(rest, self.pictures, self.hub, rows=0 if not shelf.title or len(rest) > 14 else rows)
            wall.opened.connect(lambda t: self.open(t, rest, of))
            wall.played.connect(self.hub.play_all)
            wall.asked.connect(self._menu)
            lay.addWidget(wall)
        if songs:
            covers = not (of is not None and of.kind == "album")
            listed = Songs(songs, self.pictures, self.hub, covers=covers)
            listed.opened.connect(lambda t: self.open(t, songs, of))
            listed.asked.connect(self._menu)
            listed.liked.connect(self._like)
            lay.addWidget(listed)

    def open(self, thing: Thing, among: list[Thing], of: Thing | None = None) -> None:
        """Press on something: what can be played is, with what is round it, and the rest is opened."""
        if not thing.played:
            self.go(Place("open", thing.source, thing))
        elif (now := self.hub.now.track) is not None and (now.source, now.id) == (thing.source, thing.id):
            self.hub.toggle()
        elif thing.kind == "station":
            self.hub.play([thing])
        else:
            self.hub.play(among, next(i for i, t in enumerate(among) if t is thing), of)

    def _like(self, thing: Thing) -> None:
        self.ext.like(thing)

    def _menu(self, thing: Thing, pos) -> None:
        menu = make_menu(self)
        for words, _icon, run in self.ext.can_do(thing):
            menu.addAction(words).triggered.connect(lambda _=False, run=run: run())
        if not menu.isEmpty():
            menu.exec(pos)

    def _search(self, lay) -> None:
        asked = [(s, self.hub.look(s, "search", self.here.about)) for s in self.hub.sources() if s.searched and s.ready]
        many = len(asked) > 1
        for source, found in asked:
            for i, shelf in enumerate(found.shelves):
                if many and not i:
                    lay.addSpacing(6)
                    lay.addWidget(label(source.name, "muted", size=10, bold=True))
                self._shelf(lay, shelf)
            if found.trouble:
                lay.addWidget(label(found.trouble, "muted", wrap=True))
        if any(f.busy for _s, f in asked):
            self._busy(lay) if not any(f.shelves for _s, f in asked) else lay.addWidget(Spinner(20), 0, Qt.AlignmentFlag.AlignHCenter)
        elif not any(f.shelves for _s, f in asked):
            lay.addSpacing(60)
            lay.addWidget(EmptyState("search", tr("music_not_found", words=self.here.about)))

    def _now(self, lay) -> None:
        now = self.hub.now
        if now.track is None:
            lay.addSpacing(60)
            lay.addWidget(EmptyState("music", tr("music_nothing_on"), tr("music_nothing_on_text")))
            return
        row = QHBoxLayout()
        row.setSpacing(30)
        left = QVBoxLayout()
        left.setSpacing(3)
        art = CoverOf(self.hub, self.pictures, 320)
        art.setCursor(Qt.CursorShape.ArrowCursor)
        left.addWidget(art)
        left.addSpacing(8)
        for words, size, role in ((now.track.title, 15, None), (now.track.by, 11, None), (now.track.album, 10, "muted")):
            if words:
                said = ElidedLabel(words, size=size, bold=size == 15, role=role)
                said.setFixedWidth(320)
                said.fit()
                left.addWidget(said)
        if now.of and now.of != now.track.album:
            left.addWidget(label(tr("music_from", name=now.of), "faint", size=9))
        left.addStretch(1)
        row.addLayout(left)
        right = QVBoxLayout()
        right.setSpacing(6)
        up = self.hub.current.upcoming() if self.hub.current is not None else []
        right.addWidget(label(tr("music_up_next"), size=13, bold=True))
        if up:
            listed = Songs(up, self.pictures, self.hub)
            listed.opened.connect(lambda t: self.hub.current.jump(next(i for i, u in enumerate(up) if u is t)))
            right.addWidget(listed)
        else:
            right.addWidget(label(tr("music_nothing_next"), "muted"))
        right.addStretch(1)
        row.addLayout(right, 1)
        lay.addLayout(row)

    def changeEvent(self, e):                                    # noqa: N802
        super().changeEvent(e)
        if e.type() == QEvent.Type.StyleChange:
            self.update()


class _Cover(QLabel):
    """One thing's cover, large."""

    def __init__(self, thing: Thing, pictures, side: int = 168):
        super().__init__()
        self.thing, self.pictures = thing, pictures
        self.setFixedSize(side, side)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        pictures.came.connect(self.update)

    def paintEvent(self, _e):                                    # noqa: N802
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QPainter

        from .widgets import cover
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        cover(p, QRectF(self.rect()), self.thing, self.pictures, theme.current().round(10), round_=self.thing.kind == "artist")


__all__ = ["MusicPage", "Place"]
