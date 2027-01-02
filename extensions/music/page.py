"""The page in the window: what can be listened to, the library, a search, what is playing, and where music comes from."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QStackedWidget, QVBoxLayout, QLabel, QWidget

from playrax.api import theme, tr
from playrax.api.ui import Chip, ElidedLabel, EmptyState, FlowLayout, IconButton, ScrollArea, SearchField, Spinner, button, discard, icon, label, make_menu, popup_below, turning

from .bar import plain
from .history import day_name
from .hub import PARTS
from .stage import Behind, Stage
from .model import Shelf, Thing, songs as counted
from .widgets import MarkChip, Quick, Row, Songs, Tabs, Wall, cover, mark

#: How many shelves of one source are on the first page, where all of them are, and where it is the only one.
SHELVES, ALL = 3, 12
#: So many songs are on the page with a little of everything.
FEW_SONGS = 8
#: The parts of the page, in the order they are beside each other.
PARTED = ("listen", "library", "history", "now", "services")
#: How many songs of the history are on the page at first, and how many more each time.
HEARD, MORE = 100, 200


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
        self.page.wash(self, self.page.area.y(), self.height())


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
        source = page.hub.source(thing.source)
        lay.addWidget(label("  ·  ".join(filter(None, [tr(f"music_kind_{thing.kind}"), source.name if source is not None else ""])), "muted", size=9.5))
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


def as_tall_as(row: QWidget, words: QLabel) -> None:
    """A row is as tall as its sentence needs at the width there is. In a narrow window, and in a longer language, that is three lines."""
    tall = max(74, words.heightForWidth(max(60, words.width())) + 42)
    if row.height() != tall:
        row.setFixedHeight(tall)


class Service(QWidget):
    """One place music can come from: whose it is, how it stands, and what is to be done."""

    def __init__(self, source, ext, parent=None):
        super().__init__(parent)
        self.source = source
        self.setFixedHeight(74)
        row = QHBoxLayout(self)
        row.setContentsMargins(66, 8, 4, 8)
        row.setSpacing(8)
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addStretch()
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(label(source.name, size=11.5, bold=True))
        whose = tr("music_part_of") if source.own is ext.api else tr("music_extension", version=source.own.version)
        top.addWidget(label(whose, "faint", size=8.8))
        top.addStretch()
        words.addLayout(top)
        self.words = label(source.about if source.ready else source.waiting or source.about, "muted", wrap=True, size=9.2)
        words.addWidget(self.words)
        words.addStretch()
        row.addLayout(words, 1)
        said, good = source.state
        ways = source.ways()
        if said and (good or not ways):                          # beside a button to sign in nobody has to be told that they are not
            row.addWidget(label(said, "success" if good else "muted", size=9.5, bold=True))
        for i, (what, icon, run) in enumerate(ways[:2]):
            row.addWidget(button(what, "primary" if not i and not good else None, compact=True, icon_name=icon, on_click=lambda _=False, run=run: run()))
        if source.has_settings:
            gear = plain(IconButton("gear", tr("music_settings_of", name=source.name), 32, 16))
            gear.clicked.connect(lambda: ext.open_settings(source.id))
            row.addWidget(gear)

    def resizeEvent(self, e):                                    # noqa: N802
        super().resizeEvent(e)
        as_tall_as(self, self.words)

    def paintEvent(self, _e):                                    # noqa: N802
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        mark(p, QPointF(28, self.height() / 2), 42, self.source)
        p.fillRect(QRectF(66, self.height() - 1, self.width() - 66, 1), t.c("text", 0.07))


class Offer(QWidget):
    """A service nobody has added yet. It is an extension of its own, which is fetched by a press on the button."""

    def __init__(self, service, ext, parent=None):
        super().__init__(parent)
        self.service = service
        self.setFixedHeight(74)
        row = QHBoxLayout(self)
        row.setContentsMargins(66, 8, 4, 8)
        row.setSpacing(12)
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addStretch()
        words.addWidget(label(service.name, size=11.5, bold=True))
        self.words = label(service.about, "muted", wrap=True, size=9.2)
        words.addWidget(self.words)
        words.addStretch()
        row.addLayout(words, 1)
        row.addWidget(button(tr("music_add"), compact=True, icon_name="plus", on_click=lambda: ext.fetch(service)))

    def resizeEvent(self, e):                                    # noqa: N802
        super().resizeEvent(e)
        as_tall_as(self, self.words)

    def paintEvent(self, _e):                                    # noqa: N802
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(0.55)
        mark(p, QPointF(28, self.height() / 2), 42, self.service)
        p.setOpacity(1.0)
        p.fillRect(QRectF(66, self.height() - 1, self.width() - 66, 1), t.c("text", 0.07))


class Titled(QWidget):
    """A heading, with whose it is before it where that is not known."""

    def __init__(self, words: str, source=None, more: Callable[[], None] | None = None, *, large: bool = False):
        super().__init__()
        self.source, self.large = source, large
        row = QHBoxLayout(self)
        row.setContentsMargins(34 if source is not None else 0, 30 if large else 18, 0, 0 if large else 8)
        row.addWidget(label(words, size=17 if large else 13.5, bold=True))
        row.addStretch()
        if more is not None:
            row.addWidget(button(tr("music_show_all"), "ghost", compact=True, on_click=lambda: more()))

    def paintEvent(self, _e):                                    # noqa: N802
        if self.source is not None:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            edges = self.layout().contentsMargins()
            mark(p, QPointF(12, edges.top() + (self.height() - edges.top() - edges.bottom()) / 2), 24, self.source)


class MusicPage(QWidget):
    def __init__(self, extension, parent=None):
        super().__init__(parent)
        self.ext, self.hub, self.pictures = extension, extension.hub, extension.pictures
        self.trail: list[Place] = []
        self.only = ""                                   # the one source that is looked in, where somebody chose one
        self.part = str(extension.config.get("library_part") or "")          # "" is all of it
        self._made: dict[str, tuple[object, QWidget]] = {}       # what is on the page, by a name of its own, and what it was made from
        self._shown: list[str] = []
        self._about: Thing | None = None                 # what the colour at the top is of
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.head = QWidget()                            # as tall as that of the store and of Settings, with the bell in the middle of it
        self.head.setFixedHeight(66)
        self._top = top = QHBoxLayout(self.head)
        top.setContentsMargins(26, 0, 26, 0)
        top.setSpacing(8)
        self.back = plain(IconButton("chevron_left", tr("music_back"), 34, 18))
        self.back.clicked.connect(self.go_back)
        top.addWidget(self.back)
        self.tabs = Tabs([("listen", tr("music_listen")), ("library", tr("music_library")), ("history", tr("music_history")), ("now", tr("music_now")), ("services", tr("music_services"))])
        self.tabs.chosen.connect(self.to)
        top.addWidget(self.tabs)
        top.addStretch(1)
        self.search = SearchField(tr("music_search"))
        self.search.setMaximumWidth(360)
        self.search.setMinimumWidth(90)
        self._typed = QTimer(self)
        self._typed.setSingleShot(True)
        self._typed.setInterval(300)
        self._typed.timeout.connect(self._look_for)
        self.search.textChanged.connect(lambda _t: self._typed.start())
        self.search.returnPressed.connect(self._look_for)
        top.addWidget(self.search, 2)
        lay.addWidget(self.head)
        self.scroll = ScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(ScrollArea.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body = Body(self)
        self.scroll.setWidget(self.body)
        self.area = QStackedWidget()                     # what is scrolled, or what is playing over all of it
        self.area.addWidget(self.scroll)
        self.behind, self.stage = Behind(self), Stage(self)
        self.area.addWidget(self.stage)
        lay.addWidget(self.area, 1)
        self.here = Place("listen")
        self._tint: QColor | None = None                 # the colour at the top as it is painted, on its way to another
        self._tinting = QVariantAnimation(self)
        self._tinting.setDuration(420)
        self._tinting.valueChanged.connect(self._tinted)
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(40)
        self._soon.timeout.connect(self.refresh)
        self.hub.stocked.connect(self._soon.start)
        self.hub.changed.connect(self._soon.start)
        extension.history.changed.connect(self._soon.start)
        self.which, self.wanted, self.upto = "", "", HEARD       # what of the history is shown: which songs, with which words, and how many
        self.pictures.came.connect(self.update)
        self.refresh()

    # ── the corner ──
    def set_room(self, room: int) -> None:
        """How much of the top right is the bell's, and that of the button beside it."""
        self._top.setContentsMargins(26, 0, max(26, room + 14), 0)

    def corner_buttons(self) -> list:
        return [("gear", tr("music_settings"), self._settings)]

    def _settings(self, under: QWidget) -> None:
        """What there is to set, with whose it is. What is being looked at comes first."""
        ext, hub = self.ext, self.hub
        about = self.here.about.source if isinstance(self.here.about, Thing) else self.only
        some = sorted(hub.settled(), key=lambda s: s.id != about)
        menu = make_menu(self)

        def add(words: str, sign: str, run: Callable[[], None]) -> None:
            menu.addAction(icon(sign, 16), words).triggered.connect(lambda _=False: run())

        def of(source) -> None:
            menu.addAction(self._badge(source), source.name).triggered.connect(lambda _=False: ext.open_settings(source.id))
        if about and some and some[0].id == about:
            of(some.pop(0))
            menu.addSeparator()
        add(tr("music_settings"), "music", lambda: ext.open_settings("music"))
        add(tr("music_over"), "gamepad", lambda: ext.open_settings("over"))
        if some:
            menu.addSeparator()
            for source in some:
                of(source)
        menu.addSeparator()
        add(tr("music_services_open"), "plus", lambda: self.to("services"))
        popup_below(menu, under)

    def _badge(self, source) -> QIcon:
        dpr = self.devicePixelRatioF()
        pix = QPixmap(round(18 * dpr), round(18 * dpr))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        mark(p, QPointF(9, 9), 17, source)
        p.end()
        return QIcon(pix)

    # ── getting about ──
    def go(self, place: Place) -> None:
        self.here.at = self.scroll.verticalScrollBar().value()
        if (place.what, place.about) == (self.here.what, self.here.about):
            return
        self.trail = [*self.trail[-30:], self.here]
        self._enter(place, (1, 0))

    def go_back(self) -> None:
        if self.trail:
            self._enter(self.trail.pop(), (-1, 0))

    def to(self, what: str) -> None:
        """One of the parts. That is a new beginning: there is no way back from there."""
        if what == self.here.what:
            return
        self._quietly("")
        self.trail.clear()
        before = self.here.what
        on = before not in PARTED or what not in PARTED or PARTED.index(what) > PARTED.index(before)
        self._enter(Place(what), (1 if on else -1, 0))

    def _enter(self, place: Place, way: tuple[int, int]) -> None:
        """Only what is under the head is another page. The head stays, and its light goes to the part that is open."""
        with turning(self.area, way):
            self.here = place
            if place.what == "search":
                self._quietly(str(place.about))
            self._put_away()
            self.refresh()
            self.body.adjustSize()
            self.scroll.verticalScrollBar().setValue(place.at)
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

    def _retint(self) -> None:
        """Have the colour at the top go to that of what the page is about now."""
        to = self.pictures.tint(self._about) if self._about is not None else None
        if self._about is not None and to is None:
            return                                       # it is not known yet, and until then it stays as it is
        to = QColor(to) if to is not None else QColor(0, 0, 0, 0)
        if to == self._tinting.endValue():
            return
        start = self._tint if self._tint is not None else QColor(to.red(), to.green(), to.blue(), 0)
        self._tinting.stop()
        self._tinting.setStartValue(start)
        self._tinting.setEndValue(to)
        self._tinting.start()

    def _tinted(self, colour) -> None:
        self._tint = QColor(colour)
        self.update()
        self.body.update(0, 0, self.body.width(), 480)

    def tint(self) -> QColor | None:
        return self._tint if self._tint is not None and self._tint.alpha() else None

    def wash(self, on: QWidget, down: int, tall: int, left: int = 0) -> None:
        """The colour of what the page is about, from the very top of it. ``down`` is how far ``on`` is from there, ``tall`` how much of that is painted,
        and ``left`` where that begins."""
        tint, whole = self.tint(), 480
        if tint is None:
            return
        g = QLinearGradient(0, -down, 0, whole - down)
        for at, share in ((0.0, 0.46), (0.5, 0.16), (1.0, 0.0)):
            c = QColor(tint)
            c.setAlphaF(share * tint.alphaF())
            g.setColorAt(at, c)
        QPainter(on).fillRect(QRectF(left, 0, on.width() - left, min(tall, whole - down)), g)

    def paintEvent(self, _e):                                    # noqa: N802
        if self.staged:
            self.behind.look()
            self.behind.paint(self)
        else:
            self.wash(self, 0, self.area.y())

    # ── putting the page together ──
    #
    # A page is a list of parts, each with a name. When there is news the ones that say the same stay exactly as they are, and
    # others are put between them: making all of it anew at every cover that arrived made it flicker and stand still.
    @property
    def staged(self) -> bool:
        """Whether what is playing has the page to itself."""
        return self.here.what == "now" and self.hub.now.track is not None

    def _to_stage(self) -> None:
        self.area.setCurrentWidget(self.stage if self.staged else self.scroll)
        self.hub.stage(self.staged and self.isVisible())

    def showEvent(self, e):                                      # noqa: N802
        super().showEvent(e)
        self._to_stage()

    def hideEvent(self, e):                                      # noqa: N802
        super().hideEvent(e)
        self.hub.stage(False)

    def _put_away(self) -> None:
        for _sign, widget in self._made.values():
            self.body.lay.removeWidget(widget)
            discard(widget)
        self._made.clear()
        self._shown = []

    def refresh(self) -> None:
        self.back.setVisible(bool(self.trail))
        self.tabs.put(self.here.what)
        self._about = None
        self._to_stage()
        if self.staged:
            self.stage.refresh()
            self.behind.look()
            self.update()
            return
        parts: list[tuple[str, object, Callable[[], QWidget], Callable | None]] = []
        {"listen": self._listen, "library": self._library, "history": self._history, "now": self._now, "services": self._services, "search": self._search, "open": self._open}[self.here.what](parts)
        names = [name for name, *_rest in parts]
        for name in [n for n in self._made if n not in names]:
            _sign, widget = self._made.pop(name)
            self.body.lay.removeWidget(widget)
            discard(widget)
        for i, (name, sign, make, change) in enumerate(parts):
            was, widget = self._made.get(name, (None, None))
            if widget is not None and was != sign:
                if change is not None:
                    change(widget)
                else:
                    self.body.lay.removeWidget(widget)
                    discard(widget)
                    widget = None
            if widget is None:
                widget = make()
            self._made[name] = (sign, widget)
            if self.body.lay.indexOf(widget) != i:
                self.body.lay.insertWidget(i, widget)
        self._shown = names
        self._retint()
        self.update()

    @staticmethod
    def _signed(things: list[Thing]) -> tuple:
        return tuple((t.source, t.id, t.title, t.cover) for t in things)

    def _heading(self, parts: list, words: str, more: Callable[[], None] | None = None, name: str = "", source=None, *, large: bool = False) -> None:
        parts.append((f"head {name or words}", (words, more is not None, source.id if source is not None else ""), lambda: Titled(words, source, more, large=large), None))

    def _wired(self, widget, of: Thing | None = None, *, alone: bool = False, marked: bool = True):
        """``alone`` is for things that have nothing to do with each other: pressing a song there plays that and nothing after it.
        ``marked`` is off where it is known already whose all of it is."""
        widget.named = marked and not self.only
        widget.marks = widget.marks and widget.named
        widget.opened.connect(lambda t: self.open(t, [t] if alone else widget.things, of))
        widget.played.connect(self._play)
        widget.asked.connect(self._menu)
        return widget

    def _row_of(self, parts: list, words: str, things: list[Thing], more: Thing | None = None, *, name: str = "", alone: bool = False, marked: bool = True) -> None:
        if not things:
            return
        name = name or words
        self._heading(parts, words, (lambda: self.go(Place("open", more))) if more is not None else None, name)
        parts.append((f"row {name}", self._signed(things), lambda: self._wired(Row(things, self.pictures, self.hub), alone=alone, marked=marked), lambda w: w.put(things)))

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
        self._sources(parts, all_=True)
        mine = [s for s in ready if not self.only or s.id == self.only]
        recent = [t for t in hub.recent() if not self.only or t.source == self.only]
        if recent:
            self._about = recent[0]
            parts.append(("recent head", None, lambda: self._spaced(label(tr("music_recent"), size=13.5, bold=True), 10, 10), None))
            parts.append(("recent", self._signed(recent[:8]), lambda: self._wired(Quick(recent[:8], self.pictures, hub), alone=True), lambda w: w.put(recent[:8])))
        self._row_of(parts, tr("music_playlists"), hub.library("playlists", self.only)[0][:40], name="playlists")
        self._row_of(parts, tr("music_albums_yours"), hub.library("albums", self.only)[0][:40], name="albums")
        self._row_of(parts, tr("music_stations_liked"), hub.library("stations", self.only)[0], name="stations", alone=True)
        own, busy = {tr("music_playlists"), tr("music_stations_liked"), tr("music_liked"), tr("music_artists"), tr("music_all_songs")}, False
        for source in mine:
            source.looked_at()
            found = hub.look(source)
            busy = busy or found.busy and not found.asked
            some = [s for s in found.shelves if s.title not in own and any(t.kind != "folder" for t in s.things)][:SHELVES if len(mine) > 1 else ALL]
            if some and len(mine) > 1:                   # whose it is once, over all that is its
                self._heading(parts, source.name, (lambda source=source: self._pick(source.id)) if source.searched else None, f"of {source.id}", source, large=True)
            for shelf in some:
                self._row_of(parts, shelf.title, shelf.things, shelf.more, name=f"{source.id} {shelf.title}", marked=False)
            if found.trouble and not found.shelves:
                self._heading(parts, source.name, None, f"of {source.id}", source, large=True)
                parts.append((f"trouble {source.id}", found.trouble, lambda words=found.trouble: self._spaced(label(words, "muted", wrap=True, size=9.5), 2, 6), None))
        if busy:
            self._busy(parts)
        elif not any(s.id != "radio" for s in ready):
            self._heading(parts, tr("music_add_yours"))
            self._service_rows(parts)

    def _pick(self, key: str) -> None:
        """Look at one source only, or at all of them."""
        if key == self.only:
            return
        some = ["", *(s.id for s in self.hub.ready())]
        on = self.only not in some or key not in some or some.index(key) > some.index(self.only)
        with turning(self.scroll, (1 if on else -1, 0)):
            self.only = key
            self._put_away()
            self.refresh()
            self.scroll.verticalScrollBar().setValue(0)

    @staticmethod
    def _spaced(widget: QWidget, over: int, under: int, *, wide: bool = True) -> QWidget:
        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, over, 0, under)
        lay.addWidget(widget, 0, Qt.AlignmentFlag(0) if wide else Qt.AlignmentFlag.AlignLeft)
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

    def _sources(self, parts: list, *, all_: bool = False) -> None:
        """Which source is looked in, where there is more than one. ``all_`` has those as well that cannot be searched."""
        some = [s for s in self.hub.ready() if s.searched or all_]
        if self.only not in [s.id for s in some]:
            self.only = ""
        if len(some) < 2:
            return

        def make() -> QWidget:
            holder = QWidget()
            row = FlowLayout(holder, h_spacing=6, v_spacing=6)
            row.setContentsMargins(0, 4, 0, 8)
            for key, words, source in [("", tr("music_everywhere"), None), *((s.id, s.name, s) for s in some)]:
                chip = MarkChip(words, source)
                chip.setChecked(key == self.only)
                chip.clicked.connect(lambda _on, key=key: self._pick(key))
                row.addWidget(chip)
            return holder
        parts.append(("sources", (tuple(s.id for s in some), self.only), make, None))

    def _library(self, parts: list) -> None:
        there = {part: self.hub.library(part, self.only) for part in PARTS}
        some = [part for part in PARTS if there[part][0]]
        self._sources(parts)
        if len(some) == 1:                                       # then there is nothing to choose between
            self.part = some[0]
        elif self.part not in some:
            self.part = ""

        def pick(part: str) -> None:
            self.part = part
            self.ext.config.set("library_part", part)
            self.scroll.verticalScrollBar().setValue(0)
            self.refresh()
        if some:
            if len(some) > 1:
                self._chips(parts, "parts", [("", tr("music_part_all")), *((part, f"{tr(f'music_part_{part}')}  {len(there[part][0])}") for part in some)], self.part, pick)
            things = there[self.part][0] if self.part else []
            if not self.part:                                    # one album among hundreds of playlists was behind a button nobody pressed
                for part in some:
                    mine = there[part][0]
                    self._heading(parts, tr(f"music_part_{part}"), (lambda part=part: pick(part)) if len(some) > 1 else None, f"of {part}")
                    if part == "songs":
                        self._songs_of(parts, mine[:FEW_SONGS], name="some songs", tagged=True)
                    else:
                        parts.append((f"some {part}", self._signed(mine[:60]), lambda mine=mine: self._wired(Row(mine[:60], self.pictures, self.hub), alone=True), lambda w, mine=mine: w.put(mine[:60])))
            elif self.part == "songs":
                self._songs_of(parts, things[:3000], name="library songs", tagged=True)
            else:
                parts.append((f"library {self.part}", self._signed(things), lambda: self._wired(Wall(things, self.pictures, self.hub), alone=True), lambda w: w.put(things)))
        if any(busy for _things, busy in there.values()):
            self._busy(parts)
        elif not some:
            self._say(parts, "none", "music", tr("music_no_sources"), tr("music_no_sources_text"))
            self._service_rows(parts)

    def _history(self, parts: list) -> None:
        """What was heard, by day. Pressing one plays it; one that cannot be played from here is looked for."""
        history = self.ext.history
        services = history.services()

        def pick(key: str) -> None:
            self.which, self.upto = key, HEARD
            self.scroll.verticalScrollBar().setValue(0)
            self.refresh()

        def write(words: str) -> None:
            self.wanted, self.upto = words.strip(), HEARD
            self._soon.start()

        def field() -> QWidget:
            search = SearchField(tr("music_history_find"))
            search.setText(self.wanted)
            search.setMaximumWidth(420)
            search.textChanged.connect(write)
            return self._spaced(search, 6, 2)
        if self.which.partition(":")[0] == "of" and self.which[3:] not in services:
            self.which = ""
        if history.some:
            parts.append(("history find", None, field, None))
            self._chips(parts, "history which", [("", tr("music_history_all")), ("liked", tr("music_history_liked")), ("games", tr("music_history_games")), *([(f"of:{s}", s) for s in services] if len(services) > 1 else [])], self.which, pick)
        found = history.find(liked=self.which == "liked", games=self.which == "games", service=self.which[3:] if self.which.startswith("of:") else "", words=self.wanted)
        days: dict = {}
        for one in found[:self.upto]:
            days.setdefault(one.day, []).append(one)
        for day, some in days.items():
            self._heading(parts, day_name(day), name=f"day {day}")
            self._heard_songs(parts, f"heard {day}", some)
        if not found:
            self._say(parts, "none", "clock", tr("music_history_none" if not history.some else "music_history_nothing"), tr("music_history_none_text" if self.ext.history.on else "music_history_off") if not history.some else "")
        elif len(found) > self.upto:
            def more() -> None:
                self.upto += MORE
                self.refresh()
            parts.append(("history more", len(found) - self.upto, lambda: self._spaced(button(tr("music_history_more", n=len(found) - self.upto), icon_name="chevron_down", on_click=more), 10, 4, wide=False), None))
        if history.some:
            parts.append(("history forget", None, lambda: self._spaced(button(tr("music_history_forget"), icon_name="trash", compact=True, on_click=self._forget), 18, 6, wide=False), None))

    def _forget(self) -> None:
        if self.ext.api.ui.confirm(tr("music_history_forget"), tr("music_history_forget_text"), ok_text=tr("music_history_forget_yes"), danger=True):
            self.ext.history.forget()

    def _heard_songs(self, parts: list, name: str, some: list) -> None:
        def shown() -> tuple[list[Thing], dict[int, Thing]]:
            things = []
            for h in some:
                source = self.hub.source(h.thing.source)
                heart = h.liked and not (source is not None and source.can_like(h.thing) and source.liked(h.thing))        # its own heart is drawn where it has one
                things.append(replace(h.thing, by="  ·  ".join(filter(None, (h.clock, h.thing.by))), album="  ·  ".join(filter(None, ("♥" if heart else "", tr("music_history_during", game=h.game) if h.game else h.thing.album)))))
            return things, {id(t): h.thing for t, h in zip(things, some, strict=True)}

        def put(widget) -> None:
            things, widget.real = shown()
            widget.put(things)

        def make() -> QWidget:
            things, real = shown()
            listed = Songs(things, self.pictures, self.hub, tagged=True)
            listed.real = real
            listed.named = len(self.ext.history.services()) > 1
            listed.marks = listed.marks and listed.named
            for signal in (listed.opened, listed.played):
                signal.connect(lambda t: self._again(listed.real.get(id(t), t)))
            listed.asked.connect(lambda t, at: self._menu(listed.real.get(id(t), t), at, [(tr("music_history_search"), lambda: self._look_up(listed.real.get(id(t), t)))]))
            listed.liked.connect(lambda t: self.ext.like(listed.real.get(id(t), t)))
            return listed
        parts.append((name, tuple((h.id, h.liked) for h in some), make, put))

    def _again(self, thing: Thing) -> None:
        source = self.hub.source(thing.source)
        if source is None or not source.ready or thing.source == "others":
            self._look_up(thing)
        else:
            self.open(thing, [thing])

    def _look_up(self, thing: Thing) -> None:
        self.only = ""
        self.go(Place("search", " ".join(filter(None, (thing.title, thing.by)))[:120]))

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
        """Only while nothing is: otherwise it has the page to itself, see :class:`~.stage.Stage`."""
        self._say(parts, "none", "music", tr("music_nothing_on"), tr("music_nothing_on_text"))

    def _services(self, parts: list) -> None:
        parts.append(("title", None, lambda: self._spaced(label(tr("music_services_text"), "muted", wrap=True, size=10), 8, 2), None))
        self._service_rows(parts)

    def _service_rows(self, parts: list) -> None:
        self._heading(parts, tr("music_services_here"))
        for source in self.hub.sources():
            sign = (source.name, source.state, source.waiting, source.own.version, tuple(w[0] for w in source.ways()))
            parts.append((f"service {source.id}", sign, lambda source=source: Service(source, self.ext), None))
        offers = self.ext.offers()
        if offers:
            self._heading(parts, tr("music_services_more"))
            parts.append(("more text", None, lambda: self._spaced(label(tr("music_services_more_text"), "muted", wrap=True, size=9.2), 0, 4), None))
        for service in offers:
            parts.append((f"offer {service.id}", None, lambda service=service: Offer(service, self.ext), None))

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

    def _menu(self, thing: Thing, pos, first: list | None = None) -> None:
        menu = make_menu(self)
        for words, run in first or []:
            menu.addAction(words).triggered.connect(lambda _=False, run=run: run())
        for words, _icon, run in self.ext.can_do(thing):
            menu.addAction(words).triggered.connect(lambda _=False, run=run: run())
        if not menu.isEmpty():
            menu.exec(pos)

    def changeEvent(self, e):                                    # noqa: N802
        super().changeEvent(e)
        if e.type() == QEvent.Type.StyleChange:
            self.update()


__all__ = ["MusicPage", "Place"]
