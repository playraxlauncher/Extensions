"""The page in the window: what can be listened to, the library, a search, what is playing, and where music comes from."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QLinearGradient, QPainter
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import icons, theme, tr
from playrax.api.ui import Chip, ElidedLabel, EmptyState, FlowLayout, IconButton, ScrollArea, SearchField, Spinner, button, label, make_menu

from .bar import plain
from .hub import PARTS
from .model import Shelf, Thing, songs as counted
from .widgets import Quick, Row, Songs, Tabs, Wall, cover

#: How many shelves of one source are on the first page.
SHELVES = 5


@dataclass
class Place:
    """Where somebody is on the page. ``at`` is how far down it was scrolled."""

    what: str                                     # listen, library, now, services, search or open
    about: object = None
    at: int = 0


class Body(QWidget):
    """What is scrolled. At its top is a little of the colour of whatever it is about."""

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(26, 10, 26, 30)
        self.lay.setSpacing(0)
        self.lay.addStretch(1)

    def paintEvent(self, _e):                                    # noqa: N802 – Qt
        self.page.wash(self, self.page.scroll.y(), self.height())


class Veil(QWidget):
    """What was there before, going away over what is there now."""

    def __init__(self, over: QWidget):
        super().__init__(over)
        self._picture = over.grab()
        self._share = 1.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setGeometry(over.rect())
        self._run = QVariantAnimation(self)
        self._run.setStartValue(1.0)
        self._run.setEndValue(0.0)
        self._run.setDuration(150)
        self._run.valueChanged.connect(self._go)
        self._run.finished.connect(self.deleteLater)
        self.show()
        self.raise_()
        self._run.start()

    def _go(self, share) -> None:
        self._share = float(share)
        self.update()

    def paintEvent(self, _e):                                    # noqa: N802
        p = QPainter(self)
        p.setOpacity(self._share)
        p.drawPixmap(0, 0, self._picture)


class Head(QWidget):
    """The top of an album, a playlist or an artist: its cover, what it is, and the buttons to play it."""

    def __init__(self, thing: Thing, page):
        super().__init__()
        self.thing, self.pictures = thing, page.pictures
        page.pictures.came.connect(self.update)
        self.setFixedHeight(216)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(232, 8, 0, 8)
        lay.setSpacing(3)
        lay.addStretch()
        lay.addWidget(label(tr(f"music_kind_{thing.kind}"), "muted", size=9.5))
        lay.addWidget(ElidedLabel(thing.title, size=24, bold=True))
        self.note = ElidedLabel("", role="muted", size=10.5)
        lay.addWidget(self.note)
        lay.addSpacing(12)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(button(tr("music_play"), "primary", icon_name="play", on_click=lambda: page.play_all(thing, False)))
        row.addWidget(button(tr("music_shuffle"), icon_name="shuffle", on_click=lambda: page.play_all(thing, True)))
        row.addStretch()
        lay.addLayout(row)
        lay.addStretch()

    def say(self, songs: list[Thing]) -> None:
        thing = self.thing
        self.note.setText("  ·  ".join(filter(None, [thing.by, thing.note, counted(len(songs)) if len(songs) > 1 and thing.kind != "artist" and str(len(songs)) not in thing.note else ""])))
        self.note.setVisible(bool(self.note.fullText()))

    def paintEvent(self, _e):                                    # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        cover(p, QRectF(0, 6, 204, 204), self.thing, self.pictures, theme.current().round(12), round_=self.thing.kind == "artist")


class Playing(QWidget):
    """What is playing, large."""

    def __init__(self, page):
        super().__init__()
        self.hub, self.pictures = page.hub, page.pictures
        self.setFixedWidth(340)
        self.setFixedHeight(470)
        page.pictures.came.connect(self.update)
        page.hub.changed.connect(self.update)

    def paintEvent(self, _e):                                    # noqa: N802
        now, t, p = self.hub.now, theme.current(), QPainter(self)
        if now.track is None:
            return
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        cover(p, QRectF(0, 0, 340, 340), now.track, self.pictures, t.round(14))
        y = 356.0
        for words, size, weight, ink in ((tr("music_advert") if now.advert else now.track.title, 16, 700, "text"), (now.track.by, 11.5, 500, "text"), (now.track.album, 10, 400, "text_muted"),
                                         (tr("music_from", name=now.of) if now.of and now.of != now.track.album else "", 9.5, 400, "text_faint")):
            if not words:
                continue
            from PySide6.QtGui import QFont, QFontMetrics
            font = theme.font(size, QFont.Weight(weight))
            p.setFont(font)
            p.setPen(t.c(ink))
            tall = QFontMetrics(font).height() + 3
            p.drawText(QRectF(0, y, 340, tall), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, QFontMetrics(font).elidedText(words, Qt.TextElideMode.ElideRight, 340))
            y += tall


class Service(QWidget):
    """One place music can come from: what it is, how it stands, and what is to be done."""

    def __init__(self, source, parent=None):
        super().__init__(parent)
        self.source = source
        self.setFixedHeight(76)
        row = QHBoxLayout(self)
        row.setContentsMargins(66, 8, 4, 8)
        row.setSpacing(8)
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addStretch()
        words.addWidget(label(source.name, size=11.5, bold=True))
        said = source.about if source.ready else source.waiting or source.about
        self.words = label(said, "muted", wrap=True, size=9.2)
        words.addWidget(self.words)
        words.addStretch()
        row.addLayout(words, 1)
        ways = source.ways()
        words_, good = source.state
        if words_:
            row.addWidget(label(words_, "success" if good else "muted", size=9.5, bold=True))
        for i, (what, icon, run) in enumerate(ways[:2]):
            row.addWidget(button(what, "primary" if not i and not source.ready else None, compact=True, icon_name=icon, on_click=lambda _=False, run=run: run()))

    def paintEvent(self, _e):                                    # noqa: N802
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(6, self.height() / 2 - 22, 44, 44)
        colour = QColor(getattr(self.source, "colour", "") or t.accent)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(colour if self.source.ready else theme.mix(colour.name(), t.base, 0.45) if hasattr(theme, "mix") else colour)
        p.drawRoundedRect(box, t.round(11), t.round(11))
        p.drawPixmap(QPointF(box.center().x() - 11, box.center().y() - 11), icons.pixmap(self.source.icon, 22, QColor("#ffffff")))
        p.fillRect(QRectF(66, self.height() - 1, self.width() - 66, 1), t.c("text", 0.07))


class MusicPage(QWidget):
    def __init__(self, extension, parent=None):
        super().__init__(parent)
        self.ext, self.hub, self.pictures = extension, extension.hub, extension.pictures
        self.trail: list[Place] = []
        self.only = ""                                   # the one source that is looked in, where somebody chose one
        self.part = str(extension.config.get("library_part") or "playlists")
        self._made: dict[str, tuple[object, QWidget]] = {}       # what is on the page, by a name of its own, and what it was made from
        self._shown: list[str] = []
        self._about: Thing | None = None                 # what the colour at the top is of
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 14, 0, 0)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.setContentsMargins(26, 0, 26, 0)
        top.setSpacing(8)
        self.back = plain(IconButton("chevron_left", tr("music_back"), 34, 18))
        self.back.clicked.connect(self.go_back)
        top.addWidget(self.back)
        self.tabs = Tabs([("listen", tr("music_listen")), ("library", tr("music_library")), ("now", tr("music_now")), ("services", tr("music_services"))])
        self.tabs.chosen.connect(self.to)
        top.addWidget(self.tabs)
        top.addStretch(1)
        self.search = SearchField(tr("music_search"))
        self.search.setMaximumWidth(360)
        self.search.setMinimumWidth(160)
        self._typed = QTimer(self)
        self._typed.setSingleShot(True)
        self._typed.setInterval(300)
        self._typed.timeout.connect(self._look_for)
        self.search.textChanged.connect(lambda _t: self._typed.start())
        self.search.returnPressed.connect(self._look_for)
        top.addWidget(self.search, 2)
        gear = plain(IconButton("gear", tr("music_settings"), 34, 17))
        gear.clicked.connect(extension.open_settings)
        top.addWidget(gear)
        top.addSpacing(24)                               # the bell is in that corner
        lay.addLayout(top)
        self.scroll = ScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(ScrollArea.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body = Body(self)
        self.scroll.setWidget(self.body)
        lay.addWidget(self.scroll, 1)
        self.here = Place("listen")
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(40)
        self._soon.timeout.connect(self.refresh)
        self.hub.stocked.connect(self._soon.start)
        self.hub.changed.connect(self._soon.start)
        self.pictures.came.connect(self.update)
        self.refresh()

    # ── getting about ──
    def go(self, place: Place) -> None:
        self.here.at = self.scroll.verticalScrollBar().value()
        if (place.what, place.about) == (self.here.what, self.here.about):
            return
        self.trail = [*self.trail[-30:], self.here]
        self._enter(place)

    def go_back(self) -> None:
        if self.trail:
            self._enter(self.trail.pop())

    def to(self, what: str) -> None:
        """One of the parts. That is a new beginning: there is no way back from there."""
        if what == self.here.what:
            return
        self._quietly("")
        self.trail.clear()
        self._enter(Place(what))

    def _enter(self, place: Place) -> None:
        if self.isVisible():
            Veil(self.scroll.viewport())
        self.here = place
        if place.what == "search":
            self._quietly(str(place.about))
        self._put_away()
        self.refresh()
        QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(place.at))

    def _quietly(self, words: str) -> None:
        if self.search.text() != words:
            self.search.blockSignals(True)
            self.search.setText(words)
            self.search.blockSignals(False)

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
            if self.here.about != words:
                self.here = Place("search", words)
                self.refresh()
        else:
            self.go(Place("search", words))

    def keyPressEvent(self, e):                                  # noqa: N802
        if e.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Back) and self.trail:
            self.go_back()
        elif e.key() == Qt.Key.Key_Space:
            self.hub.toggle()
        elif e.key() in (Qt.Key.Key_Slash, Qt.Key.Key_Search):
            self.search.setFocus()
        else:
            super().keyPressEvent(e)

    def mousePressEvent(self, e):                                # noqa: N802
        if e.button() == Qt.MouseButton.BackButton:
            self.go_back()
        else:
            super().mousePressEvent(e)

    def tint(self) -> QColor | None:
        return self.pictures.tint(self._about) if self._about is not None else None

    def wash(self, on: QWidget, down: int, tall: int) -> None:
        """The colour of what the page is about, from the very top of it. ``down`` is how far ``on`` is from there, and ``tall`` how much of that is painted."""
        tint, whole = self.tint(), 480
        if tint is None:
            return
        g = QLinearGradient(0, -down, 0, whole - down)
        for at, share in ((0.0, 0.46), (0.5, 0.16), (1.0, 0.0)):
            c = QColor(tint)
            c.setAlphaF(share)
            g.setColorAt(at, c)
        QPainter(on).fillRect(QRectF(0, 0, on.width(), min(tall, whole - down)), g)

    def paintEvent(self, _e):                                    # noqa: N802
        self.wash(self, 0, self.scroll.y())

    # ── putting the page together ──
    #
    # A page is a list of parts, each with a name. When there is news the ones that say the same stay exactly as they are, and
    # others are put between them: making all of it anew at every cover that arrived made it flicker and stand still.
    def _put_away(self) -> None:
        for _sign, widget in self._made.values():
            widget.hide()
            self.body.lay.removeWidget(widget)
            widget.deleteLater()
        self._made.clear()
        self._shown = []

    def refresh(self) -> None:
        self.back.setVisible(bool(self.trail))
        self.tabs.put(self.here.what)
        self._about = None
        parts: list[tuple[str, object, Callable[[], QWidget], Callable | None]] = []
        {"listen": self._listen, "library": self._library, "now": self._now, "services": self._services, "search": self._search, "open": self._open}[self.here.what](parts)
        names = [name for name, *_rest in parts]
        for name in [n for n in self._made if n not in names]:
            _sign, widget = self._made.pop(name)
            widget.hide()
            self.body.lay.removeWidget(widget)
            widget.deleteLater()
        for i, (name, sign, make, change) in enumerate(parts):
            was, widget = self._made.get(name, (None, None))
            if widget is not None and was != sign:
                if change is not None:
                    change(widget)
                else:
                    self.body.lay.removeWidget(widget)
                    widget.hide()
                    widget.deleteLater()
                    widget = None
            if widget is None:
                widget = make()
            self._made[name] = (sign, widget)
            if self.body.lay.indexOf(widget) != i:
                self.body.lay.insertWidget(i, widget)
        self._shown = names
        self.update()

    @staticmethod
    def _signed(things: list[Thing]) -> tuple:
        return tuple((t.source, t.id, t.title, t.cover) for t in things)

    def _heading(self, parts: list, words: str, more: Callable[[], None] | None = None, name: str = "") -> None:
        def make() -> QWidget:
            holder = QWidget()
            row = QHBoxLayout(holder)
            row.setContentsMargins(0, 24, 0, 8)
            row.addWidget(label(words, size=14, bold=True))
            row.addStretch()
            if more is not None:
                row.addWidget(button(tr("music_show_all"), "ghost", compact=True, on_click=lambda: more()))
            return holder
        parts.append((f"head {name or words}", (words, more is not None), make, None))

    def _wired(self, widget, of: Thing | None = None, *, alone: bool = False):
        """``alone`` is for things that have nothing to do with each other: pressing a song there plays that and nothing after it."""
        widget.opened.connect(lambda t: self.open(t, [t] if alone else widget.things, of))
        widget.played.connect(self._play)
        widget.asked.connect(self._menu)
        return widget

    def _row_of(self, parts: list, words: str, things: list[Thing], more: Thing | None = None, *, name: str = "", alone: bool = False) -> None:
        if not things:
            return
        name = name or words
        self._heading(parts, words, (lambda: self.go(Place("open", more))) if more is not None else None, name)
        parts.append((f"row {name}", self._signed(things), lambda: self._wired(Row(things, self.pictures, self.hub), alone=alone), lambda w: w.put(things)))

    def _songs_of(self, parts: list, things: list[Thing], of: Thing | None = None, *, name: str = "songs", covers: bool = True, tagged: bool = False) -> None:
        def make() -> QWidget:
            listed = self._wired(Songs(things, self.pictures, self.hub, covers=covers, tagged=tagged), of)
            listed.liked.connect(self.ext.like)
            return listed
        parts.append((name, self._signed(things), make, lambda w: w.put(things)))

    def _say(self, parts: list, name: str, icon: str, words: str, under: str = "", again: Callable[[], None] | None = None) -> None:
        def make() -> QWidget:
            holder = QWidget()
            lay = QVBoxLayout(holder)
            lay.setContentsMargins(0, 70, 0, 20)
            lay.addWidget(EmptyState(icon, words, under, button(tr("music_try_again"), icon_name="refresh", on_click=lambda: again()) if again is not None else None))
            return holder
        parts.append((name, (icon, words, under, again is not None), make, None))

    @staticmethod
    def _busy(parts: list) -> None:
        def make() -> QWidget:
            holder = QWidget()
            lay = QVBoxLayout(holder)
            lay.setContentsMargins(0, 40, 0, 30)
            lay.addWidget(Spinner(26), 0, Qt.AlignmentFlag.AlignHCenter)
            return holder
        parts.append(("busy", None, make, None))

    # ── its parts ──
    def _listen(self, parts: list) -> None:
        hub, ready = self.hub, self.hub.ready()
        recent = hub.recent()
        if recent:
            self._about = recent[0]
            parts.append(("recent head", None, lambda: self._spaced(label(tr("music_recent"), size=14, bold=True), 6, 10), None))
            parts.append(("recent", self._signed(recent[:8]), lambda: self._wired(Quick(recent[:8], self.pictures, hub), alone=True), lambda w: w.put(recent[:8])))
        self._row_of(parts, tr("music_playlists"), hub.library("playlists")[0][:40], name="playlists")
        self._row_of(parts, tr("music_stations_liked"), hub.library("stations")[0], name="stations", alone=True)
        own, busy = {tr("music_playlists"), tr("music_stations_liked"), tr("music_liked"), tr("music_artists"), tr("music_all_songs")}, False
        for source in ready:
            source.looked_at()
            found = hub.look(source)
            busy = busy or found.busy and not found.asked
            some = [s for s in found.shelves if s.title not in own and any(t.kind != "folder" for t in s.things)][:SHELVES]
            for shelf in some:
                words = f"{source.name}  ·  {shelf.title}" if len(ready) > 1 else shelf.title
                self._row_of(parts, words, shelf.things, shelf.more, name=f"{source.id} {shelf.title}")
        if busy:
            self._busy(parts)
        elif not any(s.id != "radio" for s in ready):
            self._heading(parts, tr("music_add_yours"))
            self._service_rows(parts)

    @staticmethod
    def _spaced(widget: QWidget, over: int, under: int) -> QWidget:
        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, over, 0, under)
        lay.addWidget(widget)
        return holder

    def _chips(self, parts: list, name: str, some: list[tuple[str, str]], on: str, pick: Callable[[str], None]) -> None:
        def make() -> QWidget:
            holder = QWidget()
            row = FlowLayout(holder, h_spacing=6, v_spacing=6)
            row.setContentsMargins(0, 6, 0, 8)
            for key, words in some:
                chip = Chip(words)
                chip.setChecked(key == on)
                chip.clicked.connect(lambda _on, key=key: pick(key))
                row.addWidget(chip)
            return holder
        parts.append((name, (tuple(some), on), make, None))

    def _sources(self, parts: list) -> None:
        """Which source is looked in, where there is more than one."""
        some = [(s.id, s.name) for s in self.hub.ready() if s.searched]
        if self.only not in [key for key, _n in some]:
            self.only = ""
        if len(some) > 1:
            def pick(key: str) -> None:
                self.only = key
                self.refresh()
            self._chips(parts, "sources", [("", tr("music_everywhere")), *some], self.only, pick)

    def _library(self, parts: list) -> None:
        there = {part: self.hub.library(part, self.only) for part in PARTS}
        some = [part for part in PARTS if there[part][0]]
        self._sources(parts)
        if self.part not in some and some:
            self.part = some[0]

        def pick(part: str) -> None:
            self.part = part
            self.ext.config.set("library_part", part)
            self.scroll.verticalScrollBar().setValue(0)
            self.refresh()
        if some:
            self._chips(parts, "parts", [(part, f"{tr(f'music_part_{part}')}  {len(there[part][0])}") for part in some], self.part, pick)
            things = there[self.part][0]
            if self.part == "songs":
                self._songs_of(parts, things[:3000], name="library songs", tagged=True)
            else:
                parts.append((f"library {self.part}", self._signed(things), lambda: self._wired(Wall(things, self.pictures, self.hub), alone=True), lambda w: w.put(things)))
        if any(busy for _things, busy in there.values()):
            self._busy(parts)
        elif not some:
            self._say(parts, "none", "music", tr("music_no_sources"), tr("music_no_sources_text"))
            self._service_rows(parts)

    def _search(self, parts: list) -> None:
        found, busy, troubles = self.hub.find(str(self.here.about), self.only)
        self._sources(parts)
        for part, things in found.items():
            if part == "songs":
                self._heading(parts, tr("music_part_songs"), name="found songs")
                self._songs_of(parts, things[:25], name="found list", tagged=True)
            else:
                self._row_of(parts, tr(f"music_part_{part}"), things[:40], name=f"found {part}", alone=True)
        if busy:
            self._busy(parts)
        elif not found:
            self._say(parts, "none", "search", troubles[0] if troubles else tr("music_not_found", words=self.here.about))

    def _open(self, parts: list) -> None:
        thing = self.here.about
        source = self.hub.source(thing.source)
        if source is None:
            self._say(parts, "none", "music", tr("music_nothing_here"))
            return
        found = self.hub.look(source, "open", thing)
        songs = [t for t in found.things if t.played]
        if thing.kind != "folder":
            self._about = thing
            head = self._made.get("head of it", (None, None))[1]
            parts.append(("head of it", (thing.source, thing.id), lambda: Head(thing, self), None))
            if head is not None:
                head.say(songs)
            else:
                QTimer.singleShot(0, self._soon.start)
        else:
            parts.append(("title", thing.title, lambda: self._spaced(label(thing.title, size=18, bold=True), 6, 12), None))
        for n, shelf in enumerate(found.shelves):
            self._shelf(parts, shelf, thing, n)
        if not found.shelves:
            if found.busy:
                self._busy(parts)
            else:
                self._say(parts, "none", "warning" if found.trouble else source.icon, found.trouble or tr("music_nothing_here"), again=source.stocked.emit if found.trouble else None)

    def _shelf(self, parts: list, shelf: Shelf, of: Thing, n: int) -> None:
        songs = [t for t in shelf.things if t.kind in ("track", "episode")]
        rest = [t for t in shelf.things if t.kind not in ("track", "episode")]
        if rest and shelf.title:
            self._row_of(parts, shelf.title, rest, shelf.more, name=f"{n} {shelf.title}")
        elif rest:
            parts.append((f"wall {n}", self._signed(rest), lambda: self._wired(Wall(rest, self.pictures, self.hub), alone=True), lambda w: w.put(rest)))
        if songs:
            if shelf.title:
                self._heading(parts, shelf.title, (lambda: self.go(Place("open", shelf.more))) if shelf.more is not None else None, f"{n} {shelf.title}")
            else:
                parts.append((f"gap {n}", None, lambda: self._spaced(QWidget(), 6, 6), None))
            self._songs_of(parts, songs, of, name=f"songs {n}", covers=of.kind != "album")

    def _now(self, parts: list) -> None:
        now = self.hub.now
        if now.track is None:
            self._say(parts, "none", "music", tr("music_nothing_on"), tr("music_nothing_on_text"))
            return
        self._about = now.track
        up = self.hub.current.upcoming() if self.hub.current is not None else []

        def make() -> QWidget:
            holder = QWidget()
            row = QHBoxLayout(holder)
            row.setContentsMargins(0, 12, 0, 0)
            row.setSpacing(36)
            row.addWidget(Playing(self), 0, Qt.AlignmentFlag.AlignTop)
            right = QVBoxLayout()
            right.setSpacing(8)
            right.addWidget(label(tr("music_up_next"), size=14, bold=True))
            holder.none = label(tr("music_nothing_next"), "muted")
            right.addWidget(holder.none)
            holder.listed = Songs(up, self.pictures, self.hub)
            holder.listed.opened.connect(lambda t: self.hub.current.jump(next(i for i, u in enumerate(holder.listed.things) if u is t)))
            holder.listed.asked.connect(self._menu)
            holder.listed.liked.connect(self.ext.like)
            holder.none.setVisible(not up)
            right.addWidget(holder.listed)
            right.addStretch(1)
            row.addLayout(right, 1)
            return holder

        def change(holder) -> None:
            holder.none.setVisible(not up)
            holder.listed.put(up)
        parts.append(("playing", self._signed(up), make, change))

    def _services(self, parts: list) -> None:
        parts.append(("title", None, lambda: self._spaced(label(tr("music_services_text"), "muted", wrap=True, size=10), 8, 10), None))
        self._service_rows(parts)

    def _service_rows(self, parts: list) -> None:
        for source in self.hub.sources():
            parts.append((f"service {source.id}", (source.state, source.waiting, tuple(w[0] for w in source.ways())), lambda source=source: Service(source), None))

    # ── doing something ──
    def play_all(self, thing: Thing, shuffle: bool) -> None:
        source = self.hub.source(thing.source)
        songs = [t for t in self.hub.look(source, "open", thing).things if t.kind in ("track", "episode")] if source is not None else []
        if songs:
            self.hub.play(songs, 0, thing, shuffle=shuffle)
        else:
            self.hub.play_all(thing, shuffle=shuffle)

    def _play(self, thing: Thing) -> None:
        """The button on a cover: play all of it, or stop when that is what plays."""
        now = self.hub.now
        if now.track is not None and ((now.track.source, now.track.id) == (thing.source, thing.id) or now.of and now.of == thing.title):
            self.hub.toggle()
        else:
            self.hub.play_all(thing)

    def open(self, thing: Thing, among: list[Thing], of: Thing | None = None) -> None:
        """Press on something: what can be played is, with what is round it, and the rest is opened."""
        if not thing.played:
            self.go(Place("open", thing))
        elif (now := self.hub.now.track) is not None and (now.source, now.id) == (thing.source, thing.id):
            self.hub.toggle()
        elif thing.kind == "station":
            self.hub.play([thing])
        else:
            some = [t for t in among if t.source == thing.source and t.kind in ("track", "episode")]       # one player cannot go on into another's
            self.hub.play(some, next((i for i, t in enumerate(some) if t is thing), 0), of)

    def _menu(self, thing: Thing, pos) -> None:
        menu = make_menu(self)
        for words, _icon, run in self.ext.can_do(thing):
            menu.addAction(words).triggered.connect(lambda _=False, run=run: run())
        if not menu.isEmpty():
            menu.exec(pos)

    def changeEvent(self, e):                                    # noqa: N802
        super().changeEvent(e)
        if e.type() == QEvent.Type.StyleChange:
            self.update()


__all__ = ["MusicPage", "Place"]
