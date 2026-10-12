"""The "Instances" tab shown in the Minecraft game view.

Instances are small tiles in sections the player makes, in the order the
player puts them – drag a tile to move it, drag a section's title to move
the section. Nothing is ever re-sorted behind their back.

A second view, **Updates**, lists the instances whose modpack has a newer
version on Modrinth.

Drag and drop here is careful about one thing: a drop never rebuilds the
widgets it is being delivered to. The move is recorded and the rebuild
happens on the next turn of the event loop, after Qt has finished with them.
"""

from __future__ import annotations

import functools

import shiboken6
from PySide6.QtCore import QByteArray, QMimeData, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLayout, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from playrax.api import icons, theme
from playrax.api.run import format_last_played
from playrax.api.ui import (EmptyState, IconButton, SearchField, alert, ask_text, button, confirm, label,
                            make_menu)

from . import icons as mc_icons, instances as IM, versions as V
from .instances import Instance
from .ui_common import T, format_played, run_with_progress

#: Tiles are never narrower than this; a row holds as many as fit and they
#: share whatever is left over, so every row reaches the edge.
TILE_MIN_W, TILE_H = 220, 70
TILE_GAP = 8
#: Below this width the bar above the tiles drops its button labels.
COMPACT_BELOW = 780
MIME_INSTANCE = "application/x-playrax-mc-instance"
MIME_SECTION = "application/x-playrax-mc-section"


def _valid(w) -> bool:
    return w is not None and shiboken6.isValid(w)


def _later(owner: QWidget, fn, *args) -> None:
    """Call ``fn`` on the next turn of the event loop, if ``owner`` still exists then."""
    QTimer.singleShot(0, lambda: fn(*args) if _valid(owner) else None)


def _busy() -> bool:
    """A menu, a dialog or a drag has an event loop of its own running right now."""
    return QApplication.activePopupWidget() is not None or QApplication.activeModalWidget() is not None


def _autoscroll(widget: QWidget, pos: QPoint) -> None:
    """Scroll the page a dragged tile is over when it nears an edge."""
    parent = widget.parentWidget()
    while parent is not None and not isinstance(parent, QScrollArea):
        parent = parent.parentWidget()
    if parent is None:
        return
    view = parent.viewport()
    at = widget.mapTo(view, pos)
    bar = parent.verticalScrollBar()
    if at.y() < 40:
        bar.setValue(bar.value() - 18)
    elif at.y() > view.height() - 40:
        bar.setValue(bar.value() + 18)


# ── one instance ─────────────────────────────────────────────────────────────
class Tile(QWidget):
    clicked = Signal(str)
    activated = Signal(str)
    play_clicked = Signal(str)
    menu_requested = Signal(str, QPoint)
    drag_started = Signal()
    drag_finished = Signal()

    def __init__(self, inst: Instance, update: dict | None, parent=None):
        super().__init__(parent)
        self.inst_id = inst.id
        self.name = inst.name
        self.detail = inst.describe()
        self.search_text = f"{inst.name} {self.detail} {inst.modpack.get('name', '')}".lower()
        self.pending_update = update
        self.selected = False
        self.running = False
        self._hover = False
        self._hover_play = False
        self._press: QPoint | None = None
        self.setFixedHeight(TILE_H)
        self.setMinimumWidth(TILE_MIN_W)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        secs = inst.total_seconds
        played = format_last_played(inst.last_played) if inst.last_played else T("mc_never_played", "Never played")
        self.stats = f"{format_played(secs)}  ·  {played}" if secs > 0 else played
        self.crash = inst.config.get("lastCrash") if isinstance(inst.config.get("lastCrash"), dict) else None
        parts = [inst.name, self.detail]
        if inst.modpack.get("name"):
            parts.append(T("mc_tile_pack", "Modpack: {name} {version}", name=inst.modpack.get("name", ""),
                           version=inst.modpack.get("version_number") or inst.modpack.get("version", "")))
        if secs > 0:
            parts.append(T("mc_tile_played", "Played {time}", time=format_played(secs)))
        parts.append(format_last_played(inst.last_played) if inst.last_played else T("mc_never_played",
                                                                                     "Never played"))
        if update:
            parts.append(T("mc_tile_update", "Update available: {v}", v=update.get("version_number", "")))
        if self.crash:
            parts.append(T("mc_tile_crashed", "Last time it crashed: {why}",
                           why=f"{self.crash.get('title', '')} – {self.crash.get('text', '')}"))
        self.setToolTip("\n".join(parts))
        self._icon: QPixmap = mc_icons.instance_icon(inst, 34)

    def _play_rect(self) -> QRect:
        return QRect(self.width() - 38, (self.height() - 28) // 2, 28, 28)

    # events
    def enterEvent(self, e):
        self._hover = True
        self.update_view()

    def leaveEvent(self, e):
        self._hover = self._hover_play = False
        self.update_view()

    def update_view(self) -> None:
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = e.position().toPoint()
            if not self._play_rect().contains(self._press):
                self.clicked.emit(self.inst_id)
        elif e.button() == Qt.MouseButton.RightButton:
            self.clicked.emit(self.inst_id)
            # After this handler has returned: the menu's actions can rebuild the
            # tab, and this tile must not be deleted underneath its own event.
            _later(self, self.menu_requested.emit, self.inst_id, e.globalPosition().toPoint())

    def mouseMoveEvent(self, e):
        pos = e.position().toPoint()
        over = self._play_rect().contains(pos)
        if over != self._hover_play:
            self._hover_play = over
            self.update()
        if self._press is None or not (e.buttons() & Qt.MouseButton.LeftButton):
            return
        if (pos - self._press).manhattanLength() < QApplication.startDragDistance():
            return
        grabbed = self._press
        self._press = None
        self._start_drag(grabbed)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._press is not None:
            if self._play_rect().contains(e.position().toPoint()):
                _later(self, self.play_clicked.emit, self.inst_id)
        self._press = None

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and not self._play_rect().contains(e.position().toPoint()):
            _later(self, self.activated.emit, self.inst_id)

    def _start_drag(self, grabbed: QPoint | None = None) -> None:
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME_INSTANCE, QByteArray(self.inst_id.encode("utf-8")))
        drag.setMimeData(mime)
        pix = self.grab()
        faded = QPixmap(pix.size())
        faded.setDevicePixelRatio(pix.devicePixelRatio())
        faded.fill(Qt.GlobalColor.transparent)
        p = QPainter(faded)
        p.setOpacity(0.85)
        p.drawPixmap(0, 0, pix)
        p.end()
        drag.setPixmap(faded)
        # Held where it was picked up, so the cursor is where the person is aiming.
        drag.setHotSpot(grabbed if grabbed is not None else QPoint(self.width() // 2, self.height() // 2))
        self.drag_started.emit()
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            if _valid(self):
                self._hover = False
                self.update()
                self.drag_finished.emit()

    def paintEvent(self, _):
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        bg = t.c("raised")
        bg.setAlphaF(0.9)
        if self._hover:
            bg = bg.lighter(114) if t.dark else bg.darker(105)
        p.setBrush(bg)
        p.setPen(QPen(t.c("accent"), 1.6) if self.selected else QPen(t.c("border"), 1))
        p.drawRoundedRect(r, 9, 9)
        if self.selected:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.c("accent", 0.10))
            p.drawRoundedRect(r, 9, 9)

        p.drawPixmap(12, (self.height() - 34) // 2, self._icon)
        x = 56
        right = self.width() - (44 if (self._hover or self.running) else 12)
        w = right - x
        f = theme.font(9.5, QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(t.c("text"))
        name_w = w - (14 if self.pending_update else 0)
        p.drawText(QRectF(x, 8, name_w, 20), Qt.AlignmentFlag.AlignVCenter,
                   QFontMetrics(f).elidedText(self.name, Qt.TextElideMode.ElideRight, int(name_w)))
        if self.pending_update:
            used = min(QFontMetrics(f).horizontalAdvance(self.name), int(name_w))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.c("accent"))
            p.drawEllipse(QRectF(x + used + 6, 16, 7, 7))
        f2 = theme.font(8)
        p.setFont(f2)
        if self.running:
            p.setPen(QColor(t.success))
            line = T("mc_running", "Running")
        else:
            p.setPen(t.c("text_muted"))
            line = self.detail
        p.drawText(QRectF(x, 27, w, 18), Qt.AlignmentFlag.AlignVCenter,
                   QFontMetrics(f2).elidedText(line, Qt.TextElideMode.ElideRight, int(w)))
        f3 = theme.font(7.5)
        p.setFont(f3)
        if self.crash:
            p.setPen(t.c("danger"))
            third = T("mc_tile_crashed_short", "Crashed: {title}", title=self.crash.get("title", ""))
        else:
            p.setPen(t.c("accent") if self.pending_update else t.c("text_faint"))
            third = T("mc_tile_needs_update", "Update available") if self.pending_update else self.stats
        p.drawText(QRectF(x, 44, w, 16), Qt.AlignmentFlag.AlignVCenter,
                   QFontMetrics(f3).elidedText(third, Qt.TextElideMode.ElideRight, int(w)))

        if self._hover or self.running:
            pr = QRectF(self._play_rect())
            colour = t.c("danger" if self.running else "accent")
            if not self._hover_play:
                colour.setAlphaF(0.85)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(colour)
            p.drawEllipse(pr)
            p.setBrush(QColor(t.on_accent))
            c = pr.center()
            if self.running:
                p.drawRoundedRect(QRectF(c.x() - 4.5, c.y() - 4.5, 9, 9), 1.5, 1.5)
            else:
                path = QPainterPath()
                path.moveTo(c.x() - 3.5, c.y() - 6)
                path.lineTo(c.x() + 6.5, c.y())
                path.lineTo(c.x() - 3.5, c.y() + 6)
                path.closeSubpath()
                p.drawPath(path)


# ── a section ────────────────────────────────────────────────────────────────
class TileGrid(QLayout):
    """Tiles in equal columns that always fill the row.

    As many columns as tiles of :data:`TILE_MIN_W` fit, and the tiles are
    stretched to share the rest – so there is never a strip of nothing at the
    end of a row, at any window width, and one column when even one barely fits.
    """

    def __init__(self, parent: QWidget | None = None, gap: int = TILE_GAP):
        super().__init__(parent)
        self._items: list = []
        self._gap = gap
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._place(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._place(rect, apply=True)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        m = self.contentsMargins()
        return QSize(TILE_MIN_W + m.left() + m.right(), TILE_H + m.top() + m.bottom())

    def columns(self, width: int) -> int:
        m = self.contentsMargins()
        room = width - m.left() - m.right()
        return max(1, (room + self._gap) // (TILE_MIN_W + self._gap))

    def _place(self, rect: QRect, apply: bool) -> int:
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        shown = [i for i in self._items if not (i.widget() is not None and i.widget().isHidden())]
        cols = self.columns(rect.width())
        rows = (len(shown) + cols - 1) // cols
        if apply and shown:
            # Whole pixels, with the remainder handed out from the left, so the
            # last column ends exactly on the edge.
            room = area.width() - self._gap * (cols - 1)
            base, extra = divmod(max(room, cols), cols)
            lefts, x = [], area.x()
            for c in range(cols):
                w = base + (1 if c < extra else 0)
                lefts.append((x, w))
                x += w + self._gap
            for n, item in enumerate(shown):
                left, w = lefts[n % cols]
                item.setGeometry(QRect(left, area.y() + (n // cols) * (TILE_H + self._gap), w, TILE_H))
        height = rows * TILE_H + max(0, rows - 1) * self._gap
        return height + m.top() + m.bottom()


class _Chevron(QWidget):
    def __init__(self, collapsed: bool, parent=None):
        super().__init__(parent)
        self.collapsed = collapsed
        self.setFixedSize(16, 16)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(theme.current().c("text_muted"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))
        path = QPainterPath()
        if self.collapsed:
            path.moveTo(6, 4)
            path.lineTo(10, 8)
            path.lineTo(6, 12)
        else:
            path.moveTo(4, 6)
            path.lineTo(8, 10)
            path.lineTo(12, 6)
        p.drawPath(path)


class SectionHeader(QWidget):
    toggled = Signal()
    menu_requested = Signal(QPoint)
    add_clicked = Signal()

    def __init__(self, section: dict, count: int, parent=None):
        super().__init__(parent)
        self.section_id = section["id"]
        self.collapsed = bool(section.get("collapsed"))
        self._press: QPoint | None = None
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 2, 0, 2)
        lay.setSpacing(6)
        self.chevron = _Chevron(self.collapsed)
        lay.addWidget(self.chevron)
        name = section.get("name") or T("mc_section_ungrouped", "Ungrouped")
        self.title = label(name, size=10, bold=True)
        lay.addWidget(self.title)
        self.count = label(str(count), "muted", size=8.5)
        lay.addWidget(self.count)
        lay.addStretch()
        add = IconButton("plus", T("mc_new_in_section", "New instance in this section"), 26, 14)
        add.clicked.connect(lambda: _later(self, self.add_clicked.emit))
        lay.addWidget(add)
        more = IconButton("more", T("mc_section_menu", "Section options"), 26, 14)
        more.clicked.connect(lambda: _later(self, self.menu_requested.emit,
                                            more.mapToGlobal(QPoint(0, more.height()))))
        lay.addWidget(more)
        self.setToolTip(T("mc_section_tip", "Click to fold, drag to move the section"))

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = e.position().toPoint()
        elif e.button() == Qt.MouseButton.RightButton:
            _later(self, self.menu_requested.emit, e.globalPosition().toPoint())

    def mouseMoveEvent(self, e):
        if self._press is None or not (e.buttons() & Qt.MouseButton.LeftButton):
            return
        if (e.position().toPoint() - self._press).manhattanLength() < QApplication.startDragDistance():
            return
        grabbed = self._press
        self._press = None
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME_SECTION, QByteArray(self.section_id.encode("utf-8")))
        drag.setMimeData(mime)
        drag.setPixmap(self.grab())
        drag.setHotSpot(grabbed)
        drag.exec(Qt.DropAction.MoveAction)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._press is not None:
            self._press = None
            _later(self, self.toggled.emit)


class SectionView(QWidget):
    """A section: its header and its tiles. Takes tile drops."""

    instance_dropped = Signal(str, str, int)        # instance id, section id, index

    def __init__(self, section: dict, show_header: bool, parent=None):
        super().__init__(parent)
        self.section_id = section["id"]
        self.items: list[str] = list(section["items"])
        self.collapsed = bool(section.get("collapsed")) and show_header
        self.setAcceptDrops(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.header = SectionHeader(section, len(self.items)) if show_header else None
        if self.header is not None:
            lay.addWidget(self.header)
        self.body = QWidget()
        self.flow = TileGrid(self.body)
        self.flow.setContentsMargins(6, 0, 0, 0)        # room for the drop marker before the first tile
        lay.addWidget(self.body)
        self.hint = label(T("mc_section_empty", "Empty – drag instances here"), "muted", size=8.5)
        self.hint.setContentsMargins(18, 6, 0, 10)
        lay.addWidget(self.hint)
        self.tiles: list[Tile] = []
        self._indicator: QRect | None = None
        self.body.setVisible(not self.collapsed)
        self.hint.setVisible(not self.collapsed and not self.items)

    def add_tile(self, tile: Tile) -> None:
        tile.setParent(self.body)
        self.flow.addWidget(tile)
        self.tiles.append(tile)

    def visible_tiles(self) -> list[Tile]:
        return [t for t in self.tiles if _valid(t) and not t.isHidden()]

    def apply_filter(self, text: str) -> int:
        shown = 0
        for tile in self.tiles:
            if not _valid(tile):
                continue
            visible = not text or text in tile.search_text
            tile.setVisible(visible)
            shown += visible
        self.flow.invalidate()
        self.body.updateGeometry()
        self.hint.setVisible(not self.collapsed and not self.items and not text)
        return shown

    # drops
    def _drop_index(self, pos: QPoint) -> tuple[int, QRect]:
        """Where a tile dropped at ``pos`` goes, and where to draw the marker."""
        tiles = self.visible_tiles()
        if self.collapsed or not tiles:
            y = (self.header.geometry().bottom() + 4) if self.header is not None else 4
            return len(self.items), QRect(6, y, 3, TILE_H)
        local = self.body.mapFrom(self, pos)
        for tile in tiles:
            g = tile.geometry()
            if local.y() < g.top() - 4:
                return self.items.index(tile.inst_id), self._marker(g, before=True)
            if g.top() - 4 <= local.y() <= g.bottom() + 4 and local.x() < g.center().x():
                return self.items.index(tile.inst_id), self._marker(g, before=True)
        last = tiles[-1]
        return self.items.index(last.inst_id) + 1, self._marker(last.geometry(), before=False)

    def _marker(self, g: QRect, before: bool) -> QRect:
        x = g.left() - 6 if before else g.right() + 3
        top_left = self.body.mapTo(self, QPoint(x, g.top()))
        # Before the first tile and after the last in a row – which now ends on
        # the edge – there is no gap to draw in; keep the marker on the widget.
        return QRect(max(0, min(top_left.x(), self.width() - 3)), top_left.y(), 3, g.height())

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat(MIME_INSTANCE):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if not e.mimeData().hasFormat(MIME_INSTANCE):
            e.ignore()
            return
        pos = e.position().toPoint()
        _index, marker = self._drop_index(pos)
        if marker != self._indicator:
            self._indicator = marker
            self.update()
        _autoscroll(self, pos)
        e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self._indicator = None
        self.update()

    def dropEvent(self, e):
        self._indicator = None
        self.update()
        if not e.mimeData().hasFormat(MIME_INSTANCE):
            e.ignore()
            return
        inst_id = bytes(e.mimeData().data(MIME_INSTANCE)).decode("utf-8")
        index, _m = self._drop_index(e.position().toPoint())
        e.acceptProposedAction()
        self.instance_dropped.emit(inst_id, self.section_id, index)

    def paintEvent(self, _):
        if self._indicator is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.current().c("accent"))
        p.drawRoundedRect(QRectF(self._indicator), 1.5, 1.5)


class SectionsHost(QWidget):
    """The column of sections. Takes section drops (reordering)."""

    section_dropped = Signal(str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.lay = QVBoxLayout(self)
        # Room for the marker above the first section and below the last: a
        # widget cannot paint outside itself, so without the bottom margin the
        # marker for "move to the end" is drawn and clipped away.
        self.lay.setContentsMargins(0, 8, 0, 8)
        self.lay.setSpacing(14)
        self.views: list[SectionView] = []
        self._marker_y: int | None = None

    def _index_at(self, y: int) -> tuple[int, int]:
        views = [v for v in self.views if _valid(v) and v.isVisible()]
        for i, v in enumerate(views):
            g = v.geometry()
            if y < g.center().y():
                return self.views.index(v), max(0, g.top() - 8)
        if views:
            return len(self.views), views[-1].geometry().bottom() + 3
        return 0, 0

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat(MIME_SECTION):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if not e.mimeData().hasFormat(MIME_SECTION):
            e.ignore()
            return
        _i, y = self._index_at(e.position().toPoint().y())
        if y != self._marker_y:
            self._marker_y = y
            self.update()
        _autoscroll(self, e.position().toPoint())
        e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self._marker_y = None
        self.update()

    def dropEvent(self, e):
        self._marker_y = None
        self.update()
        if not e.mimeData().hasFormat(MIME_SECTION):
            e.ignore()
            return
        sid = bytes(e.mimeData().data(MIME_SECTION)).decode("utf-8")
        index, _y = self._index_at(e.position().toPoint().y())
        e.acceptProposedAction()
        self.section_dropped.emit(sid, index)

    def paintEvent(self, e):
        super().paintEvent(e)
        if self._marker_y is None:
            return
        p = QPainter(self)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.current().c("accent"))
        p.drawRoundedRect(QRectF(0, self._marker_y, self.width(), 3), 1.5, 1.5)


# ── jobs (worker side – no widgets) ──────────────────────────────────────────
def _update_pack_job(instance_id: str, version_id: str, settings: dict, progress) -> str:
    from . import modpacks
    return modpacks.update(progress, instance_id, version_id, settings)


def _duplicate_job(inst: Instance, name: str, progress) -> str:
    progress.stage(T("mc_duplicating", "Copying instance…"))
    return IM.duplicate(inst, name).id


def _repair_job(version: str, workers: int, progress) -> None:
    from . import install as I
    I.install_version(version, progress, workers=workers, verify=True)


# ── the tab ──────────────────────────────────────────────────────────────────
class InstancesTab(QWidget):
    def __init__(self, ctl, game, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.game = game
        self._tiles: dict[str, Tile] = {}
        self._dragging = False
        self._rebuild_pending = False
        self._lay = lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 20, 28, 28)
        lay.setSpacing(14)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.title = label("", size=12.5, bold=True)
        self.title.setMinimumWidth(1)
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bar.addWidget(self.title, 1)
        self.search = SearchField(T("mc_search_instances", "Search instances…"))
        self.search.setMinimumWidth(120)
        self.search.setMaximumWidth(240)
        self.search.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.search.textChanged.connect(self._apply_filter)
        bar.addWidget(self.search, 2)
        self.new_section = button(T("mc_new_section", "New section"), icon_name="plus", on_click=self._add_section)
        self.new_section.setToolTip(T("mc_new_section", "New section"))
        bar.addWidget(self.new_section)
        self.new_instance = button(T("mc_new_instance", "New instance"), "primary", icon_name="plus",
                                   on_click=lambda: ctl.open_add())
        self.new_instance.setToolTip(T("mc_new_instance", "New instance"))
        bar.addWidget(self.new_instance)
        self._compact: bool | None = None
        folder = IconButton("folder", T("mc_action_open_root", "Open Minecraft folder"), 34)
        folder.clicked.connect(lambda: ctl.open_path(V.INSTANCES_DIR))
        bar.addWidget(folder)
        lay.addLayout(bar)

        page = QWidget()
        pl = QVBoxLayout(page)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(0)
        self.sections = SectionsHost()
        self.sections.section_dropped.connect(self._section_dropped)
        pl.addWidget(self.sections)
        self.empty = EmptyState("cube", T("mc_empty_title", "No instances yet"),
                                T("mc_empty_text", "An instance is a separate Minecraft installation with its "
                                  "own version, mod loader, mods and worlds."),
                                button(T("mc_create_first", "Create an instance"), "primary", icon_name="plus",
                                       on_click=lambda: ctl.open_add()))
        pl.addWidget(self.empty)
        pl.addStretch()
        lay.addWidget(page)
        lay.addStretch()

        self.setAcceptDrops(True)
        self._forward_view: SectionView | None = None
        ctl.instances_changed.connect(self._schedule_rebuild)
        ctl.layout_changed.connect(self._schedule_rebuild)
        ctl.updates_changed.connect(self._schedule_rebuild)
        ctl.selection_changed.connect(lambda _: self._refresh_state())
        # Through the API, not the launcher's process manager. `until=self`
        # because an event handler, unlike a Qt connection, would otherwise
        # outlive this widget and keep calling into tiles that are gone.
        ctl.api.events.on("game_started", lambda *_: QTimer.singleShot(0, self._refresh_state), until=self)
        ctl.api.events.on("game_stopped", lambda *_: QTimer.singleShot(0, self._refresh_state), until=self)
        self.rebuild()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_bar()
        self._elide_title()

    def _elide_title(self) -> None:
        text = getattr(self, "_title_text", "")
        room = max(0, self.title.width())
        shown = self.title.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, room) if room else text
        self.title.setText(shown)
        self.title.setToolTip(text if shown != text else "")

    def _fit_bar(self) -> None:
        """Narrow windows get icon-only buttons and slimmer margins, so nothing is cut off."""
        compact = self.width() < COMPACT_BELOW
        if compact == self._compact:
            return
        self._compact = compact
        side = 16 if compact else 28
        self._lay.setContentsMargins(side, 20, side, 28)
        self.new_section.setText("" if compact else T("mc_new_section", "New section"))
        self.new_instance.setText("" if compact else T("mc_new_instance", "New instance"))

    # ── building ──
    def _schedule_rebuild(self) -> None:
        if self._rebuild_pending:
            return
        self._rebuild_pending = True
        QTimer.singleShot(0, self._run_scheduled)

    def _run_scheduled(self) -> None:
        if not _valid(self):
            return
        if self._dragging or _busy():
            # Rebuilding deletes tiles, and one of them may be under a menu or a
            # dialog that is still running from its own event handler.
            QTimer.singleShot(200, self._run_scheduled)
            return
        self._rebuild_pending = False
        self.rebuild()

    def rebuild(self) -> None:
        for view in self.sections.views:
            if _valid(view):
                self.sections.lay.removeWidget(view)
                view.hide()
                view.deleteLater()
        self.sections.views = []
        self._tiles = {}
        layout = self.ctl.layout()
        by_id = {i.id: i for i in self.ctl.instances()}
        show_headers = len(layout) > 1 or bool(layout and layout[0].get("name"))
        for section in layout:
            view = SectionView(section, show_headers, self.sections)
            view.instance_dropped.connect(self._instance_dropped)
            if view.header is not None:
                sid = section["id"]
                view.header.toggled.connect(lambda s=sid, v=view: self.ctl.set_collapsed(s, not v.collapsed))
                view.header.menu_requested.connect(lambda pos, s=sid: self._section_menu(s, pos))
                view.header.add_clicked.connect(lambda s=sid: self.ctl.open_add(s))
            for iid in section["items"]:
                inst = by_id.get(iid)
                if inst is None:
                    continue
                tile = Tile(inst, self.ctl.update_for(inst))
                tile.clicked.connect(self._clicked)
                tile.activated.connect(self._play)
                tile.play_clicked.connect(self._play_or_stop)
                tile.menu_requested.connect(self._menu)
                tile.drag_started.connect(self._drag_started)
                tile.drag_finished.connect(self._drag_finished)
                view.add_tile(tile)
                self._tiles[iid] = tile
            self.sections.lay.addWidget(view)
            self.sections.views.append(view)
        n = len(by_id)
        n_updates = sum(1 for i in by_id.values() if self.ctl.update_for(i))
        count = T("mc_instances_count", "{n} instances", n=n) if n != 1 else T("mc_instances_one", "1 instance")
        if n_updates:
            count += "  ·  " + (T("mc_updates_count", "{n} updates", n=n_updates) if n_updates != 1
                                else T("mc_updates_one", "1 update"))
        self._title_text = count
        self._elide_title()
        self.empty.setVisible(n == 0)
        self.sections.setVisible(n > 0)
        self._apply_filter()
        self._refresh_state()

    def _apply_filter(self) -> None:
        text = self.search.text().strip().lower()
        for view in self.sections.views:
            if not _valid(view):
                continue
            shown = view.apply_filter(text)
            view.setVisible(not text or shown > 0)

    def _refresh_state(self) -> None:
        if not _valid(self):
            return
        sel = self.ctl.selected()
        running = {i.id for i in self.ctl.instances() if self.ctl.is_instance_running(i)}
        for iid, tile in list(self._tiles.items()):
            if not _valid(tile):
                self._tiles.pop(iid, None)
                continue
            tile.selected = sel is not None and iid == sel.id
            tile.running = iid in running
            tile.update()

    # ── drag and drop ──
    # A drop anywhere on the tab counts – beside the tiles, in the margin, in the
    # gap between sections – and goes to the nearest section. Over a section,
    # the section itself takes it; this only sees what nothing nearer wanted.
    def _nearest_view(self, pos: QPoint) -> tuple["SectionView | None", QPoint]:
        views = [v for v in self.sections.views if _valid(v) and v.isVisible()]
        if not views:
            return None, pos
        y = self.sections.mapFrom(self, pos).y()
        best = min(views, key=lambda v: 0 if v.geometry().top() <= y <= v.geometry().bottom()
                   else min(abs(y - v.geometry().top()), abs(y - v.geometry().bottom())))
        local = best.mapFrom(self, pos)
        local = QPoint(max(0, min(local.x(), best.width() - 1)), max(0, min(local.y(), best.height() - 1)))
        return best, local

    def _clear_forward(self) -> None:
        if self._forward_view is not None and _valid(self._forward_view):
            self._forward_view._indicator = None
            self._forward_view.update()
        self._forward_view = None
        if _valid(self.sections):
            self.sections._marker_y = None
            self.sections.update()

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat(MIME_INSTANCE) or e.mimeData().hasFormat(MIME_SECTION):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        pos = e.position().toPoint()
        if e.mimeData().hasFormat(MIME_SECTION):
            local = self.sections.mapFrom(self, pos)
            _i, y = self.sections._index_at(local.y())
            self.sections._marker_y = y
            self.sections.update()
            e.acceptProposedAction()
            return
        if not e.mimeData().hasFormat(MIME_INSTANCE):
            e.ignore()
            return
        view, local = self._nearest_view(pos)
        if view is None:
            e.ignore()
            return
        if view is not self._forward_view:
            self._clear_forward()
            self._forward_view = view
        _index, marker = view._drop_index(local)
        view._indicator = marker
        view.update()
        _autoscroll(self, pos)
        e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self._clear_forward()

    def dropEvent(self, e):
        pos = e.position().toPoint()
        self._clear_forward()
        if e.mimeData().hasFormat(MIME_SECTION):
            sid = bytes(e.mimeData().data(MIME_SECTION)).decode("utf-8")
            index, _y = self.sections._index_at(self.sections.mapFrom(self, pos).y())
            e.acceptProposedAction()
            self._section_dropped(sid, index)
            return
        if not e.mimeData().hasFormat(MIME_INSTANCE):
            e.ignore()
            return
        view, local = self._nearest_view(pos)
        if view is None:
            e.ignore()
            return
        inst_id = bytes(e.mimeData().data(MIME_INSTANCE)).decode("utf-8")
        index, _m = view._drop_index(local)
        e.acceptProposedAction()
        self._instance_dropped(inst_id, view.section_id, index)

    def _drag_started(self) -> None:
        self._dragging = True

    def _drag_finished(self) -> None:
        self._dragging = False

    def _instance_dropped(self, inst_id: str, section_id: str, index: int) -> None:
        # After the drop has finished being delivered – the move rebuilds these widgets.
        QTimer.singleShot(0, lambda: self.ctl.move_instance(inst_id, section_id, index))

    def _section_dropped(self, section_id: str, index: int) -> None:
        QTimer.singleShot(0, lambda: self.ctl.move_section(section_id, index))

    # ── sections ──
    def _add_section(self) -> None:
        name = ask_text(self, T("mc_new_section", "New section"), T("mc_section_name", "Name:"),
                        placeholder=T("mc_section_placeholder", "e.g. Modpacks, Old versions"))
        if name and name.strip():
            self.ctl.add_section(name)

    def _section_menu(self, section_id: str, pos: QPoint) -> None:
        sections = self.ctl.layout()
        section = next((s for s in sections if s["id"] == section_id), None)
        if section is None:
            return
        menu = make_menu(self)
        menu.addAction(icons.icon("plus", 14), T("mc_new_in_section", "New instance in this section")).triggered \
            .connect(lambda: self.ctl.open_add(section_id))
        menu.addAction(icons.icon("pencil", 14), T("mc_section_rename", "Rename…")).triggered.connect(
            lambda: self._rename_section(section))
        menu.addAction(icons.icon("plus", 14), T("mc_section_add_below", "Add a section below")).triggered.connect(
            lambda: self._add_section_after(section_id))
        index = sections.index(section)
        up = menu.addAction(T("mc_move_up", "Move up"))
        up.setEnabled(index > 0)
        up.triggered.connect(lambda: self.ctl.move_section(section_id, index - 1))
        down = menu.addAction(T("mc_move_down", "Move down"))
        down.setEnabled(index < len(sections) - 1)
        down.triggered.connect(lambda: self.ctl.move_section(section_id, index + 2))
        if section_id != "default":
            menu.addSeparator()
            menu.addAction(icons.icon("trash", 14), T("mc_section_delete", "Remove section")).triggered.connect(
                lambda: self._delete_section(section))
        menu.exec(pos)

    def _rename_section(self, section: dict) -> None:
        name = ask_text(self, T("mc_section_rename_title", "Rename section"), T("mc_section_name", "Name:"),
                        section.get("name", ""))
        if name is not None and name != section.get("name"):
            self.ctl.rename_section(section["id"], name)

    def _add_section_after(self, section_id: str) -> None:
        name = ask_text(self, T("mc_new_section", "New section"), T("mc_section_name", "Name:"))
        if name and name.strip():
            self.ctl.add_section(name, after=section_id)

    def _delete_section(self, section: dict) -> None:
        if section["items"] and not confirm(
                self, T("mc_section_delete_title", "Remove “{name}”?", name=section.get("name", "")),
                T("mc_section_delete_text", "Its {n} instances are kept and move to the first section.",
                  n=len(section["items"])), ok_text=T("mc_section_delete", "Remove section")):
            return
        self.ctl.delete_section(section["id"])

    # ── instance actions ──
    def _inst(self, instance_id: str) -> Instance | None:
        return self.ctl.instance(instance_id)

    def _clicked(self, instance_id: str) -> None:
        inst = self._inst(instance_id)
        if inst is not None:
            self.ctl.select(inst)
            self._refresh_state()

    def _play(self, instance_id: str) -> None:
        inst = self._inst(instance_id)
        if inst is not None:
            self.ctl.play(inst)

    def _play_or_stop(self, instance_id: str) -> None:
        inst = self._inst(instance_id)
        if inst is None:
            return
        if self.ctl.is_instance_running(inst):
            game = self.ctl.game_for(inst)
            if game is not None:
                self.ctl.api.stop(game)
            return
        self.ctl.play(inst)

    def _menu(self, instance_id: str, pos: QPoint) -> None:
        inst = self._inst(instance_id)
        if inst is None:
            return
        menu = make_menu(self)
        running = self.ctl.is_instance_running(inst)
        menu.addAction(icons.icon("stop" if running else "play", 14),
                       T("mc_menu_stop", "Stop") if running else T("mc_menu_play", "Play")).triggered.connect(
            lambda: self._play_or_stop(instance_id))
        menu.addSeparator()
        menu.addAction(icons.icon("sliders", 14), T("mc_menu_edit", "Edit…")).triggered.connect(
            lambda: self.ctl.open_editor(inst))
        menu.addAction(icons.icon("puzzle", 14), T("mc_menu_mods", "Mods…")).triggered.connect(
            lambda: self.ctl.open_editor(inst, "mods"))
        menu.addAction(icons.icon("logs", 14), T("mc_menu_logs", "Logs…")).triggered.connect(
            lambda: self.ctl.open_editor(inst, "logs"))
        if inst.config.get("lastCrash"):
            menu.addAction(icons.icon("warning", 14), T("mc_menu_why_crashed", "Why it crashed…")).triggered.connect(
                lambda: self.ctl.open_crash(inst))
        menu.addAction(icons.icon("folder", 14), T("mc_menu_folder", "Open folder")).triggered.connect(
            lambda: self.ctl.open_path(inst.dir))
        info = self.ctl.update_for(inst)
        if info:
            menu.addAction(icons.icon("download", 14), T("mc_menu_update", "Update modpack to {v}…",
                                                          v=info.get("version_number", ""))).triggered.connect(
                lambda: self.ctl.open_editor(inst, "modpack"))
        move = menu.addMenu(icons.icon("grid", 14), T("mc_menu_move", "Move to section"))
        current = self.ctl.section_of(instance_id)
        for section in self.ctl.layout():
            act = move.addAction(section.get("name") or T("mc_section_ungrouped", "Ungrouped"))
            act.setEnabled(section["id"] != current)
            act.triggered.connect(lambda _=False, s=section["id"]: self.ctl.move_instance(instance_id, s, 10 ** 6))
        move.addSeparator()
        move.addAction(T("mc_menu_move_new", "New section…")).triggered.connect(
            lambda: self._move_to_new_section(instance_id))
        menu.addSeparator()
        menu.addAction(icons.icon("pencil", 14), T("mc_menu_rename", "Rename…")).triggered.connect(
            lambda: self._rename(inst))
        menu.addAction(icons.icon("image", 14), T("mc_menu_icon", "Change icon…")).triggered.connect(
            lambda: self._change_icon(inst))
        menu.addAction(icons.icon("copy", 14), T("mc_menu_duplicate", "Duplicate…")).triggered.connect(
            lambda: self._duplicate(inst))
        menu.addAction(icons.icon("refresh", 14), T("mc_menu_repair", "Verify and repair files")).triggered.connect(
            lambda: self._repair(inst))
        menu.addSeparator()
        act = menu.addAction(icons.icon("trash", 14), T("mc_menu_delete", "Delete…"))
        act.setEnabled(not running)
        act.triggered.connect(lambda: self._delete(inst))
        menu.exec(pos)

    def _move_to_new_section(self, instance_id: str) -> None:
        name = ask_text(self, T("mc_new_section", "New section"), T("mc_section_name", "Name:"))
        if name and name.strip():
            sid = self.ctl.add_section(name)
            self.ctl.move_instance(instance_id, sid, 0)

    def _rename(self, inst: Instance) -> None:
        name = ask_text(self, T("mc_rename_title", "Rename instance"), T("mc_rename_prompt", "New name:"), inst.name)
        if name and name.strip() and name != inst.name:
            inst.set("name", name.strip())
            self.ctl.changed()

    def _change_icon(self, inst: Instance) -> None:
        from .ui_icon import choose_icon
        if choose_icon(inst, self.window()):
            self.ctl.changed()

    def _duplicate(self, inst: Instance) -> None:
        name = ask_text(self, T("mc_duplicate_title", "Duplicate instance"),
                        T("mc_duplicate_prompt", "Name of the copy (worlds, mods and settings are copied):"),
                        T("mc_copy_of", "{name} (copy)", name=inst.name))
        if not name:
            return
        section = self.ctl.section_of(inst.id)
        ok, new_id = run_with_progress(self.window(), T("mc_duplicating", "Copying instance…"),
                                       functools.partial(_duplicate_job, inst, name))
        if ok and new_id:
            self.ctl.changed()
            items = next((s["items"] for s in self.ctl.layout() if s["id"] == section), [])
            at = items.index(inst.id) + 1 if inst.id in items else len(items)
            self.ctl.move_instance(new_id, section, at)

    def _repair(self, inst: Instance) -> None:
        workers = int(self.ctl.settings.get("downloadWorkers") or 8)
        ok, _ = run_with_progress(self.window(), T("mc_repairing", "Verifying {name}…", name=inst.name),
                                  functools.partial(_repair_job, inst.version, workers))
        if ok:
            self.ctl.api.ui.toast(T("mc_repaired", "{name}: all game files are OK.", name=inst.name), "success")

    def _delete(self, inst: Instance) -> None:
        if not confirm(self, T("mc_delete_title", "Delete instance?"),
                       T("mc_delete_text", "“{name}” and everything in it – worlds, mods, screenshots – will be "
                         "moved to the trash.", name=inst.name),
                       ok_text=T("mc_delete_ok", "Delete"), danger=True):
            return
        try:
            IM.delete(inst)
        except OSError as exc:
            alert(self, T("mc_failed_title", "Something went wrong"), str(exc), kind="error")
            return
        if self.ctl.settings.get("selected") == inst.id:
            self.ctl.set_setting("selected", None)
        self.ctl.forget_update(inst.id)
        self.ctl.changed()
