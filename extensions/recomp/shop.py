"""Every game of their catalogue in Playrax's store: a section in the window, and shelves in console mode.

Nothing is picked, ranked or left out here beyond what their own window does
on this computer: a game with no build for it is not offered, and their two
settings (Proton, and hiding AI-assisted projects) are followed.
"""

from __future__ import annotations

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QListView, QProgressBar, QStackedWidget, QStyle, QStyledItemDelegate,
                               QVBoxLayout, QWidget)

from playrax.api import icons, tr
from playrax.api.types import Offer, Shelf, Waiting
from playrax.api.ui import (Card, Chip, EmptyState, FlowLayout, ScrollArea, SearchField, button, font, label,
                            picture, section_label, theme)

from .catalogue import Entry, ordered, search, shown

#: Games made for the PC that an extension of Playrax looks after, by what they are called in the list: the extension. Those install and
#: update the game, and know its worlds, servers and mods, so nobody needs the one from here as well.
OWN = {"luanti": "luanti", "minetest": "luanti", "mindustry": "mindustry", "vintage story": "vintage_story", "osu!": "osu", "hytale": "hytale", "yandere simulator": "yandere_simulator"}

#: How many are on a shelf that is a chart; the shelves per console have every game.
TOP = 40


class Store:
    """What the two views of the store have in common."""

    def __init__(self, shelf):
        self.shelf, self.api, self.catalogue = shelf, shelf.api, shelf.catalogue

    def all(self) -> list[Entry]:
        """What can be had here. Reads the catalogue when it has changed: not for the interface's thread the first time."""
        entries = self.catalogue.entries()
        if not entries:
            self.catalogue.fetch()
            entries = self.catalogue.entries()
        return self.filtered(entries.values())

    def filtered(self, entries) -> list[Entry]:
        settings = self.shelf.records.settings()
        hidden = frozenset((settings.get("ui") or {}).get("hidden") or ())
        return shown(entries, proton=bool(settings.get("proton", True)), hide_ai=bool(settings.get("hide_ai")), hidden=hidden)

    def mine(self, recomp: str):
        """The game in the library for a release, when it is installed."""
        item = next((i for i in self.shelf.wanted.values() if i.recomp == recomp), None)
        if item is None or self.shelf.installing(recomp):
            return None
        return self.api.games.find(item.id)

    def own(self, entry: Entry) -> str:
        """The extension of Playrax that has this very game, or ``""``."""
        return OWN.get((entry.game or entry.name).strip().casefold(), "") if entry.origin in ("", "pc") else ""

    def own_text(self, entry: Entry) -> str:
        own = self.own(entry)
        return tr("recomp_own_there" if self.api.extensions.installed(own) else "recomp_own_text", name=entry.game or entry.name) if own else ""

    def mark(self, entry: Entry) -> tuple[str, str]:
        """What is to be seen on its cover: words, and the colour they are on. Nothing for one that is only to be had."""
        state = self.state(entry)
        if state == "installed":
            return tr("recomp_installed"), "success"
        if state == "installing":
            return tr("recomp_installing_word"), "accent"
        if self.own(entry):
            return tr("recomp_mark_own"), "text_muted"
        return (tr("recomp_coming_soon"), "text_muted") if state == "soon" else ("", "")

    def state(self, entry: Entry) -> str:
        """``installed`` | ``installing`` | ``soon`` | ``unavailable`` | ``get``"""
        if self.shelf.installing(entry.id):
            return "installing"
        if self.shelf.records.there(entry.id):
            return "installed"
        if entry.soon:
            return "soon"
        return "get" if entry.runs(bool(self.shelf.records.settings().get("proton", True))) else "unavailable"

    def facts(self, entry: Entry) -> list[tuple[str, str]]:
        facts = [(tr("recomp_fact_console"), entry.console), (tr("recomp_fact_by"), entry.author), (tr("recomp_fact_publisher"), entry.publisher),
                 (tr("recomp_fact_year"), str(entry.year or "")), (tr("recomp_fact_genres"), ", ".join(entry.genres)),
                 (tr("recomp_fact_version"), entry.version), (tr("recomp_fact_size"), entry.size),
                 (tr("recomp_fact_downloads"), f"{entry.downloads:,}" if entry.downloads else ""),
                 (tr("recomp_fact_runs"), tr("recomp_runs_linux" if "linux" in entry.systems else "recomp_runs_proton") if entry.systems else ""),
                 (tr("recomp_fact_needs"), entry.needs), (tr("recomp_fact_features"), ", ".join(entry.features)),
                 (tr("recomp_fact_license"), entry.license), (tr("recomp_fact_ai"), tr("recomp_ai_yes") if entry.ai else "")]
        return [(name, value) for name, value in facts if value]

    def project(self, entry: Entry) -> str:
        return f"https://github.com/{entry.repo}" if entry.repo.count("/") == 1 and "://" not in entry.repo else "https://recomplauncher.com/"

    def acts(self, entry: Entry) -> list[tuple[str, str, object]]:
        """``(words, icon, what it does)``, the first the most likely."""
        out = []
        state, own = self.state(entry), self.own(entry)
        if own and state != "installed":                  # the one from here stays to be had, for whoever wants just that
            if not self.api.extensions.installed(own):
                out.append((tr("recomp_own_get"), "puzzle", lambda: (self.api.extensions.fetch(own), self.shelf.changed())))
        if state == "get":
            out.append((tr("recomp_install"), "download", lambda: self.shelf.install(entry.id)))
        elif state == "installed":
            games = [self.shelf.games[i.id] for i in self.shelf.wanted.values() if i.recomp == entry.id and i.id in self.shelf.games]
            for ctl in games[:8]:
                words = tr("recomp_setup_of", name=ctl.spec.name) if len(games) > 1 else tr("recomp_setup_and_settings")
                out.append((words, "gear", lambda ctl=ctl: self.shelf.open_setup(ctl)))
        out.append((tr("recomp_project_page"), "globe", lambda: self.api.ui.open_url(self.project(entry))))
        return out


# ── console mode ─────────────────────────────────────────────────────────────
class Catalogue:
    """What console mode's store asks. See :class:`playrax.api.types.StoreSection`."""

    def __init__(self, store: Store):
        self.store = store

    def offer(self, entry: Entry) -> Offer:
        state = "installed" if self.store.shelf.records.there(entry.id) else ""
        note = self.store.mark(entry)[0] or entry.console
        return Offer(entry.id, entry.game or entry.name, address=self.store.project(entry), picture=entry.hero or entry.grid or entry.cover,
                     cover=entry.cover, note=note, about=entry.blurb, data={"wide": entry.hero, "id": entry.id})

    def shelves(self) -> list[Shelf]:
        if self.store.shelf.service.setup() is not None:          # see waiting()
            return []
        entries = self.store.all()
        by_id = {e.id: e for e in entries}
        out = []
        trending = [by_id[i] for i in self.store.catalogue.trending() if i in by_id]
        if trending:
            out.append(Shelf(tr("recomp_shelf_trending"), [self.offer(e) for e in trending[:TOP]], "trending"))
        for key in ("popular", "new", "updated"):
            out.append(Shelf(tr(f"recomp_shelf_{key}"), [self.offer(e) for e in ordered(entries, key)[:TOP]], key))
        consoles: dict[str, list[Entry]] = {}
        for entry in entries:
            consoles.setdefault(entry.console or tr("recomp_other"), []).append(entry)
        for name, games in sorted(consoles.items(), key=lambda pair: (-len(pair[1]), pair[0])):
            out.append(Shelf(name, [self.offer(e) for e in ordered(games, "popular")], f"console:{name}"))
        return out

    def waiting(self) -> Waiting | None:
        """While there is no engine there is nothing to install with: the store says so instead of its games."""
        setup = self.store.shelf.service.setup()
        if setup is None:
            return None
        ext = self.store.shelf.ext
        ext.prepare_engine()
        again = setup.state in ("failed", "lacking")
        text = "\n\n".join(t for t in (tr("recomp_setup_why"), setup.text, setup.time, setup.command) if t)
        return Waiting(tr("recomp_setup_title"), text, setup.share,
                       button=tr("recomp_try_again") if again else "", run=lambda: ext.prepare_engine(again=True))

    def find(self, words: str) -> list[Offer]:
        if self.store.shelf.service.setup() is not None:
            return []
        return [self.offer(e) for e in ordered(search(self.store.all(), words), "popular")[:200]]

    def details(self, offer: Offer) -> Offer:
        entry = self.store.catalogue.get(offer.key)
        if entry is None:
            return offer
        full = self.offer(entry)
        full.about = "\n\n".join(t for t in (self.store.own_text(entry), entry.blurb, entry.about) if t)
        full.facts, full.shots = self.store.facts(entry), list(entry.shots)
        return full

    def game(self, offer: Offer):
        return self.store.mine(offer.key)

    def acts(self, offer: Offer):
        """In place of Buy: getting it, and setting it up. Asked on the interface's thread."""
        entry = self.store.catalogue.get(offer.key)
        return self.store.acts(entry) if entry else []


# ── the window ───────────────────────────────────────────────────────────────
class Grid(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries: list[Entry] = []

    def rowCount(self, parent=QModelIndex()):              # noqa: N802 – Qt
        return 0 if parent.isValid() else len(self.entries)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        entry = self.entries[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return entry.game or entry.name
        if role == Qt.ItemDataRole.ToolTipRole:
            return entry.blurb
        return entry if role == Qt.ItemDataRole.UserRole else None

    def show(self, entries: list[Entry]) -> None:
        self.beginResetModel()
        self.entries = entries
        self.endResetModel()


class Cover(QStyledItemDelegate):
    """A cover with its name under it. Only what is on the screen is drawn, and only that fetches its picture."""

    WIDE, TALL, WORDS = 160, 213, 48

    def __init__(self, page: "StorePage"):
        super().__init__(page)
        self.page = page

    def sizeHint(self, option, index):                     # noqa: N802
        return QSize(self.WIDE + 16, self.TALL + self.WORDS + 12)

    def paint(self, painter: QPainter, option, index):
        entry: Entry = index.data(Qt.ItemDataRole.UserRole)
        colours = theme()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        box = QRectF(option.rect.x() + (option.rect.width() - self.WIDE) / 2, option.rect.y() + 6, self.WIDE, self.TALL)
        clip = QPainterPath()
        clip.addRoundedRect(box, 8, 8)
        painter.fillPath(clip, QColor(colours.raised))
        image = picture(entry.cover or entry.grid or entry.icon, 480, self.page.view.viewport()) if (entry.cover or entry.grid or entry.icon) else None
        painter.save()
        painter.setClipPath(clip)
        if image is not None and not image.isNull():
            wide, tall = image.width(), image.height()
            scale = max(box.width() / wide, box.height() / tall)
            take = QRectF((wide - box.width() / scale) / 2, (tall - box.height() / scale) / 2, box.width() / scale, box.height() / scale)
            painter.drawImage(box, image, take)
        else:
            painter.setPen(QColor(colours.text_muted))
            painter.setFont(font(10))
            painter.drawText(box.adjusted(10, 10, -10, -10), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, entry.game or entry.name)
        painter.restore()
        if option.state & (QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver):
            pen = painter.pen()
            pen.setColor(QColor(colours.accent))
            pen.setWidthF(2.0)
            painter.setPen(pen)
            painter.drawPath(clip)
        marked, colour = self.page.store.mark(entry)
        if marked:
            self._badge(painter, box, marked, colour, colours)
        under = entry.console
        words = QRectF(box.x(), box.bottom() + 6, self.WIDE, 18)
        painter.setPen(QColor(colours.text))
        painter.setFont(font(9.5))
        painter.drawText(words, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         painter.fontMetrics().elidedText(entry.game or entry.name, Qt.TextElideMode.ElideRight, int(self.WIDE)))
        painter.setPen(QColor(colours.text_muted))
        painter.setFont(font(8.5))
        painter.drawText(words.translated(0, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         painter.fontMetrics().elidedText(under, Qt.TextElideMode.ElideRight, int(self.WIDE)))
        painter.restore()


    def _badge(self, p: QPainter, box: QRectF, words: str, colour: str, colours) -> None:
        """On the cover itself, where it is seen while somebody runs through hundreds of them."""
        p.save()
        p.setFont(font(8.2, QFont.Weight.DemiBold))
        sign = {"success": "check", "accent": "download"}.get(colour, "")
        metrics = p.fontMetrics()
        words = metrics.elidedText(words, Qt.TextElideMode.ElideRight, round(box.width() - 44))
        wide = metrics.horizontalAdvance(words) + (36 if sign else 20)
        tag = QRectF(box.left() + 8, box.top() + 8, wide, 22)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(14, 14, 18, 225))                # dark whatever the theme: a cover has any colour
        p.drawRoundedRect(tag, 11, 11)
        ink = QColor("#f4f3f8") if colour == "text_muted" else QColor("#7be0a8") if colour == "success" else QColor("#b9b3ff")
        if sign:
            p.drawPixmap(QPointF(tag.left() + 9, tag.top() + 5), icons.pixmap(sign, 12, ink))
        p.setPen(ink)
        p.drawText(tag.adjusted(25 if sign else 10, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter, words)
        p.restore()


class Picture(QWidget):
    """A picture from the web, as wide as it is given and no taller than asked."""

    def __init__(self, address: str, tall: int, parent=None):
        super().__init__(parent)
        self.address = address
        self.setFixedHeight(tall)

    def paintEvent(self, _event):                          # noqa: N802
        image = picture(self.address, 1280, self)
        if image is None or image.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = max(self.width() / image.width(), self.height() / image.height())
        take = QRectF((image.width() - self.width() / scale) / 2, (image.height() - self.height() / scale) / 2,
                      self.width() / scale, self.height() / scale)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), 10, 10)
        painter.setClipPath(clip)
        painter.drawImage(QRectF(self.rect()), image, take)
        painter.end()


class Making(QWidget):
    """What the store shows while RecompLauncher's code is being built: how far it is, and how long it may take."""

    def __init__(self, store: Store, parent=None):
        super().__init__(parent)
        self.store, self.command = store, ""
        # One column of a set width, or lines that wrap are not given the height they need.
        column = QWidget()
        column.setFixedWidth(520)
        lay = QVBoxLayout(column)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(40, 40, 40, 40)
        across = QHBoxLayout()
        across.addStretch()
        across.addWidget(column)
        across.addStretch()
        outer.addStretch(2)
        outer.addLayout(across)
        outer.addStretch(3)
        middle = Qt.AlignmentFlag.AlignHCenter
        self.title = label(tr("recomp_setup_title"), "title", size=17)
        self.why = label(tr("recomp_setup_why"), "muted", wrap=True)
        self.text = label("", wrap=True)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedSize(420, 8)
        self.time = label("", "muted")
        self.line = label("", "muted", wrap=True)
        self.line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for one in (self.title, self.why, self.text, self.time, self.line):
            one.setAlignment(middle)
        self.copy = button(tr("recomp_setup_copy"), None, icon_name="copy", on_click=self._copy)
        self.again = button(tr("recomp_try_again"), "primary", on_click=lambda: store.shelf.ext.prepare_engine(again=True))
        for one in (self.title, self.why, self.bar, self.text, self.time, self.line, self.copy, self.again):
            if one in (self.bar, self.copy, self.again):
                lay.addWidget(one, alignment=middle)
            else:
                lay.addWidget(one)

    def say(self, setup) -> None:
        self.command = setup.command
        self.text.setText(setup.text)
        self.time.setText(setup.time)
        self.line.setText(setup.command)
        self.time.setVisible(bool(setup.time))
        self.line.setVisible(bool(setup.command))
        self.copy.setVisible(bool(setup.command))
        self.again.setVisible(setup.state in ("failed", "lacking"))
        self.bar.setVisible(setup.state in ("building", "starting"))
        self.bar.setRange(0, 1000 if setup.share >= 0 else 0)
        if setup.share >= 0:
            self.bar.setValue(round(setup.share * 1000))

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.command)
        self.store.api.ui.toast(tr("recomp_setup_copied"), "info", 3000)


class StorePage(QWidget):
    """The store section in the window: the whole catalogue, and each game's page."""

    KEYS = ("Ctrl+F",)

    def __init__(self, store: Store, parent=None):
        super().__init__(parent)
        self.store, self.api = store, store.api
        self.entries: list[Entry] = []
        self.open: str = ""                                # the game whose page is shown
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack)

        grid = QWidget()
        lay = QVBoxLayout(grid)
        lay.setContentsMargins(16, 12, 16, 0)
        bar = QHBoxLayout()
        self.search = SearchField()
        self.search.setPlaceholderText(tr("recomp_search"))
        bar.addWidget(self.search, 1)
        self.console = QComboBox()
        self.console.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.console.setMinimumWidth(190)
        bar.addWidget(self.console)
        self.sort = QComboBox()
        for key in ("popular", "new", "updated", "stars", "az"):
            self.sort.addItem(tr(f"recomp_sort_{key}"), key)
        bar.addWidget(self.sort)
        self.which = QComboBox()
        for key in ("all", "installed", "linux"):
            self.which.addItem(tr(f"recomp_show_{key}"), key)
        bar.addWidget(self.which)
        lay.addLayout(bar)
        self.count = label("", "faint", size=8.5)
        lay.addWidget(self.count)
        self.middle = QStackedWidget()
        self.view = QListView()
        self.model = Grid(self.view)
        self.view.setModel(self.model)
        self.view.setViewMode(QListView.ViewMode.IconMode)
        self.view.setResizeMode(QListView.ResizeMode.Adjust)
        self.view.setMovement(QListView.Movement.Static)
        self.view.setUniformItemSizes(True)
        self.view.setMouseTracking(True)
        self.view.setFrameShape(QListView.Shape.NoFrame)
        self.view.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.view.verticalScrollBar().setSingleStep(32)
        self.view.setStyleSheet("QListView{background:transparent;border:none;outline:none;}")
        self.view.setItemDelegate(Cover(self))
        self.view.clicked.connect(self._pressed)
        self.view.activated.connect(self._pressed)
        self.middle.addWidget(self.view)
        self.empty = EmptyState("search", tr("recomp_nothing_found"), "")
        self.middle.addWidget(self.empty)
        lay.addWidget(self.middle, 1)
        self.stack.addWidget(grid)

        self.detail = ScrollArea()
        self.detail.setWidgetResizable(True)
        self.detail.setFrameShape(ScrollArea.Shape.NoFrame)
        self.stack.addWidget(self.detail)
        self.making = Making(store)
        self.stack.addWidget(self.making)
        self._watch = QTimer(self)
        self._watch.setInterval(1000)
        self._watch.timeout.connect(self._look)

        self._typed = QTimer(self)
        self._typed.setSingleShot(True)
        self._typed.setInterval(180)
        self._typed.timeout.connect(self.filter)
        self.search.textChanged.connect(lambda _: self._typed.start())
        for box in (self.console, self.sort, self.which):
            box.currentIndexChanged.connect(lambda _: self.filter())
        store.shelf.watchers.append(self.again)
        self.destroyed.connect(lambda *_, watchers=store.shelf.watchers, mine=self.again: mine in watchers and watchers.remove(mine))
        if not self.not_yet():
            self.load()

    # ── before there is an engine ──
    def not_yet(self) -> bool:
        """Show how far the building is, instead of games nothing could be done with. ``False`` once it is done."""
        setup = self.store.shelf.service.setup()
        if setup is None:
            return False
        self.store.shelf.ext.prepare_engine()
        self.making.say(setup)
        self.stack.setCurrentWidget(self.making)
        self._watch.start()
        return True

    def waits(self) -> bool:
        return self.stack.currentWidget() is self.making

    def _look(self) -> None:
        setup = self.store.shelf.service.setup()
        if setup is not None:
            self.making.say(setup)
            return
        self._watch.stop()
        self.stack.setCurrentIndex(0)
        self.load(fresh=self.store.catalogue.stale())

    def resizeEvent(self, event):                          # noqa: N802 – Qt
        super().resizeEvent(event)
        QTimer.singleShot(0, self._spread)

    def _spread(self) -> None:
        """Share the width out among as many covers as fit, so that no empty strip is left down one side."""
        # The list keeps room for its scroll bar whether or not it is showing yet.
        wide = self.view.width() - self.view.verticalScrollBar().sizeHint().width() - 8
        cell = Cover.WIDE + 16
        if wide >= cell:
            self.view.setGridSize(QSize(wide // (wide // cell), Cover.TALL + Cover.WORDS + 12))

    # ── what the window asks of a store section ──
    def came(self) -> None:
        if self.not_yet():
            return
        if self.waits():
            self._look()
        elif self.store.catalogue.stale():
            self.load(fresh=True)
        else:
            self.again()

    def find(self) -> None:
        if self.waits():
            return
        self.stack.setCurrentIndex(0)
        self.search.setFocus()
        self.search.selectAll()

    def escape(self) -> bool:
        if self.stack.currentIndex() == 1:
            self.back()
            return True
        if self.search.text():
            self.search.clear()
            return True
        return False

    def go(self, address: str) -> None:
        """Show a game: by its id, or by its project's address."""
        if self.waits():
            return
        for entry in self.entries:
            if address in (entry.id, self.store.project(entry)):
                self.show_game(entry)

    # ── the grid ──
    def load(self, fresh: bool = False) -> None:
        self.count.setText(tr("recomp_loading"))

        def read():
            if fresh:
                self.store.catalogue.fetch()
            return self.store.all()

        def done(entries):
            self.entries = entries
            now = self.console.currentData()
            self.console.blockSignals(True)
            self.console.clear()
            self.console.addItem(tr("recomp_every_console"), "")
            names: dict[str, int] = {}
            for entry in entries:
                names[entry.console] = names.get(entry.console, 0) + 1
            for name, many in sorted(names.items(), key=lambda pair: (-pair[1], pair[0])):
                if name:
                    self.console.addItem(f"{name}  ({many})", name)
            self.console.setCurrentIndex(max(0, self.console.findData(now)))
            self.console.blockSignals(False)
            self.filter()

        def failed(exc):
            if self.entries:
                self.filter()
            else:
                self.count.setText(tr("recomp_no_catalogue", why=str(exc)))

        self.api.jobs.run_async(read, on_done=done, on_error=failed, until=self)

    def filter(self) -> None:
        entries = self.entries
        which, console = self.which.currentData(), self.console.currentData()
        if which == "installed":
            entries = [e for e in entries if self.store.shelf.records.there(e.id)]
        elif which == "linux":
            entries = [e for e in entries if "linux" in e.systems]
        if console:
            entries = [e for e in entries if e.console == console]
        words = self.search.text().strip()
        if words:
            entries = search(entries, words)
        entries = ordered(entries, self.sort.currentData() or "popular")
        self.model.show(entries)
        self.middle.setCurrentIndex(0 if entries else 1)
        QTimer.singleShot(0, self._spread)
        self.count.setText(tr("recomp_count", count=len(entries)))

    def again(self) -> None:
        """Something was installed, removed or set up."""
        if self.waits():
            self._look()
            return
        self.view.viewport().update()
        if self.stack.currentIndex() == 1 and self.open:
            entry = self.store.catalogue.get(self.open)
            if entry:
                self.show_game(entry)

    def _pressed(self, index) -> None:
        entry = index.data(Qt.ItemDataRole.UserRole)
        if entry is not None:
            self.show_game(entry)

    # ── one game ──
    def back(self) -> None:
        self.open = ""
        self.stack.setCurrentIndex(0)

    def show_game(self, entry: Entry) -> None:
        self.open = entry.id
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(20, 12, 24, 24)
        lay.setSpacing(10)
        top = QHBoxLayout()
        top.addWidget(button(tr("recomp_back"), "ghost", icon_name="chevron_left", on_click=self.back))
        top.addStretch()
        lay.addLayout(top)
        if entry.hero:
            lay.addWidget(Picture(entry.hero, 260))
        lay.addWidget(label(entry.game or entry.name, "title", wrap=True, size=18))
        if entry.game and entry.name != entry.game:
            lay.addWidget(label(entry.name, "muted", wrap=True))
        state, own = self.store.state(entry), self.store.own(entry)
        if state == "installed":
            line = QHBoxLayout()
            line.setSpacing(8)
            sign = QLabel()
            sign.setPixmap(icons.pixmap("check", 18, QColor(theme().success)))
            line.addWidget(sign)
            line.addWidget(label(tr("recomp_is_installed"), "success", bold=True), 1)
            lay.addLayout(line)
        if own:
            card = Card()
            card.add(label(tr("recomp_mark_own"), bold=True))
            card.add(label(self.store.own_text(entry), "muted", wrap=True))
            lay.addWidget(card)
        row = FlowLayout(h_spacing=8, v_spacing=8)
        if state == "installed":
            games = [i for i in self.store.shelf.wanted.values() if i.recomp == entry.id]
            for item in games[:8]:
                words = tr("recomp_show_in_library") if len(games) == 1 else item.name
                row.addWidget(button(words, "primary", on_click=lambda _=False, i=item.id: self.store.shelf.show(i)))
        if state == "installing":
            busy = button(tr("recomp_installing_word"), "primary")
            busy.setEnabled(False)
            row.addWidget(busy)
        for n, (words, icon, run) in enumerate(self.store.acts(entry)):
            row.addWidget(button(words, "primary" if n == 0 and (state == "get" or own and state != "installed") else None, icon_name=icon, on_click=lambda _=False, run=run: run()))
        lay.addLayout(row)
        if state == "soon":
            lay.addWidget(label(tr("recomp_coming_soon"), "muted"))
        elif state == "unavailable":
            lay.addWidget(label(tr("recomp_no_build"), "muted", wrap=True))
        if entry.needs and state in ("get", "installing"):
            lay.addWidget(label(tr("recomp_needs_copy_note", needs=entry.needs), "muted", wrap=True))
        if entry.parts:
            lay.addWidget(label(tr("recomp_includes", names=", ".join(name for _id, name in entry.parts)), "muted", wrap=True))
        tags = [*entry.tags, *([tr("recomp_fact_ai")] if entry.ai else [])]
        if tags:
            holder = QWidget()
            flow = FlowLayout(holder, 5, 5)
            for tag in tags:
                flow.addWidget(Chip(tag, checkable=False, parent=holder, small=True))
            lay.addWidget(holder)
        for text in (entry.blurb, entry.about if entry.about != entry.blurb else ""):
            if text:
                lay.addWidget(label(text, wrap=True))
        lay.addWidget(section_label(tr("recomp_about_it")))
        for name, value in self.store.facts(entry):
            line = QHBoxLayout()
            key = label(name, "muted")
            key.setFixedWidth(150)
            line.addWidget(key, alignment=Qt.AlignmentFlag.AlignTop)
            line.addWidget(label(value, wrap=True), 1)
            lay.addLayout(line)
        if entry.shots:
            lay.addWidget(section_label(tr("recomp_pictures")))
            for shot in entry.shots[:6]:
                lay.addWidget(Picture(shot, 300))
        lay.addStretch()
        at = self.detail.verticalScrollBar().value() if self.stack.currentIndex() == 1 else 0
        self.detail.setWidget(body)
        self.detail.verticalScrollBar().setValue(at)
        self.stack.setCurrentIndex(1)
