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
from PySide6.QtCore import QByteArray, QMimeData, QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from playrax.api import icons, theme
from playrax.api.run import format_last_played, format_playtime
from playrax.api.ui import (EmptyState, FlowLayout, IconButton, SearchField, alert, ask_text, button, confirm,
                            label, make_menu)
from playrax.api.ui import Segmented

from . import icons as mc_icons, instances as IM, versions as V
from .instances import Instance
from .ui_common import T, run_with_progress

TILE_W, TILE_H = 224, 70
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
        self.setFixedSize(TILE_W, TILE_H)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        mins = inst.total_seconds / 60
        played = format_last_played(inst.last_played) if inst.last_played else T("mc_never_played", "Never played")
        self.stats = f"{format_playtime(mins)}  ·  {played}" if mins >= 1 else played
        parts = [inst.name, self.detail]
        if inst.modpack.get("name"):
            parts.append(T("mc_tile_pack", "Modpack: {name} {version}", name=inst.modpack.get("name", ""),
                           version=inst.modpack.get("version_number") or inst.modpack.get("version", "")))
        if mins >= 1:
            parts.append(T("mc_tile_played", "Played {time}", time=format_playtime(mins)))
        parts.append(format_last_played(inst.last_played) if inst.last_played else T("mc_never_played",
                                                                                     "Never played"))
        if update:
            parts.append(T("mc_tile_update", "Update available: {v}", v=update.get("version_number", "")))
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
        self._press = None
        self._start_drag()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._press is not None:
            if self._play_rect().contains(e.position().toPoint()):
                _later(self, self.play_clicked.emit, self.inst_id)
        self._press = None

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and not self._play_rect().contains(e.position().toPoint()):
            _later(self, self.activated.emit, self.inst_id)

    def _start_drag(self) -> None:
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
        drag.setHotSpot(QPoint(self.width() // 2, self.height() // 2))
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
        self._press = None
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME_SECTION, QByteArray(self.section_id.encode("utf-8")))
        drag.setMimeData(mime)
        drag.setPixmap(self.grab())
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
        self.flow = FlowLayout(self.body, 8, 8)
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
        return QRect(top_left.x(), top_left.y(), 3, g.height())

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
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(14)
        self.views: list[SectionView] = []
        self._marker_y: int | None = None

    def _index_at(self, y: int) -> tuple[int, int]:
        views = [v for v in self.views if _valid(v) and v.isVisible()]
        for i, v in enumerate(views):
            g = v.geometry()
            if y < g.center().y():
                return self.views.index(v), g.top() - 8
        if views:
            return len(self.views), views[-1].geometry().bottom() + 6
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


# ── modpack updates ──────────────────────────────────────────────────────────
class UpdatesView(QWidget):
    def __init__(self, tab: "InstancesTab"):
        super().__init__()
        self.tab = tab
        self.ctl = tab.ctl
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        bar = QHBoxLayout()
        self.summary = label("", "muted", wrap=True)
        bar.addWidget(self.summary, 1)
        self.check_btn = button(T("mc_check_now", "Check now"), icon_name="refresh", on_click=self._check)
        bar.addWidget(self.check_btn)
        self.all_btn = button(T("mc_update_all", "Update all"), "primary", icon_name="download",
                              on_click=self._update_all)
        bar.addWidget(self.all_btn)
        lay.addLayout(bar)
        self.list_host = QWidget()
        self.list = QVBoxLayout(self.list_host)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(4)
        lay.addWidget(self.list_host)
        self.empty = EmptyState("check", T("mc_updates_none", "Every modpack is up to date"),
                                T("mc_updates_none_text", "Instances made from a Modrinth modpack are checked for "
                                  "new versions every few hours. Turn that off, or hide an instance from this "
                                  "list, in the instance's Settings."))
        lay.addWidget(self.empty)
        lay.addStretch()

    def rebuild(self) -> None:
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        insts = [i for i in self.ctl.instances() if self.ctl.update_for(i)]
        packs = [i for i in self.ctl.instances() if i.modpack.get("project_id")]
        for inst in insts:
            self.list.addWidget(self._row(inst, self.ctl.update_for(inst)))
        self.empty.setVisible(not insts)
        self.all_btn.setVisible(len(insts) > 1)
        checking = self.ctl.checking_updates()
        if checking:
            self.summary.setText(T("mc_updates_checking", "Checking Modrinth…"))
        elif not packs:
            self.summary.setText(T("mc_updates_no_packs", "No instance here was made from a Modrinth modpack yet. "
                                   "New instance → Modpacks makes one."))
        else:
            self.summary.setText(T("mc_updates_summary", "{n} of {total} modpack instances have an update.",
                                   n=len(insts), total=len(packs)))

    def _row(self, inst: Instance, info: dict) -> QWidget:
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(12)
        icon = label()
        icon.setPixmap(mc_icons.instance_icon(inst, 36))
        lay.addWidget(icon)
        col = QVBoxLayout()
        col.setSpacing(1)
        col.addWidget(label(inst.name, size=10, bold=True))
        pack = inst.modpack
        now = pack.get("version_number") or pack.get("version") or "?"
        text = T("mc_update_line", "{pack}: {old} → {new}", pack=pack.get("name") or pack.get("title", ""),
                 old=now, new=info.get("version_number", "?"))
        games = info.get("game_versions") or []
        if games and inst.mc_version not in games:
            text += "  ·  " + T("mc_update_mc", "moves to Minecraft {mc}", mc=games[-1])
        col.addWidget(label(text, "muted", size=8.5))
        changelog = (info.get("changelog") or "").strip()
        if changelog:
            log_label = label(changelog[:600] + ("…" if len(changelog) > 600 else ""), "muted", wrap=True, size=8)
            log_label.hide()
            col.addWidget(log_label)
            more = button(T("mc_changelog", "Changelog"), on_click=lambda: log_label.setVisible(not log_label.isVisible()))
            more.setFlat(True)
            lay.addLayout(col, 1)
            lay.addWidget(more, 0, Qt.AlignmentFlag.AlignTop)
        else:
            lay.addLayout(col, 1)
        running = self.ctl.is_instance_running(inst)
        upd = button(T("mc_update", "Update"), "primary", icon_name="download",
                     on_click=lambda i=inst.id, v=info.get("version_id", ""): self._update(i, v))
        upd.setEnabled(not running)
        if running:
            upd.setToolTip(T("mc_update_running", "Close the game first"))
        lay.addWidget(upd, 0, Qt.AlignmentFlag.AlignTop)
        skip = IconButton("close", T("mc_update_skip", "Skip this version"), 30, 14)
        skip.clicked.connect(lambda _=False, i=inst.id: (self.ctl.forget_update(i)))
        lay.addWidget(skip, 0, Qt.AlignmentFlag.AlignTop)
        return row

    def _check(self) -> None:
        self.ctl.check_updates(manual=True)
        self.summary.setText(T("mc_updates_checking", "Checking Modrinth…"))

    def _update(self, instance_id: str, version_id: str) -> bool:
        inst = IM.get(instance_id)
        if inst is None or not version_id:
            return False
        ok, number = run_with_progress(self.window(), T("mc_updating_pack", "Updating {name}…", name=inst.name),
                                       functools.partial(_update_pack_job, instance_id, version_id,
                                                         dict(self.ctl.settings)))
        if ok:
            self.ctl.forget_update(instance_id)
            self.ctl.changed()
            self.ctl.api.ui.toast(T("mc_updated_pack", "{name} is now on {v}", name=inst.name, v=number),
                                  "success")
        return ok

    def _update_all(self) -> None:
        for inst in [i for i in self.ctl.instances() if self.ctl.update_for(i)]:
            info = self.ctl.update_for(inst)
            if info and not self.ctl.is_instance_running(inst):
                if not self._update(inst.id, info.get("version_id", "")):
                    break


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
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 20, 28, 28)
        lay.setSpacing(14)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.view = Segmented([("instances", T("mc_view_instances", "Instances")),
                               ("updates", T("mc_view_updates", "Updates"))])
        self.view.set_value("instances")
        self.view.changed.connect(self._view_changed)
        bar.addWidget(self.view)
        self.title = label("", "muted", size=9)
        bar.addWidget(self.title)
        bar.addStretch()
        self.search = SearchField(T("mc_search_instances", "Search instances…"))
        self.search.setFixedWidth(220)
        self.search.textChanged.connect(self._apply_filter)
        bar.addWidget(self.search)
        self.new_section = button(T("mc_new_section", "New section"), icon_name="plus", on_click=self._add_section)
        bar.addWidget(self.new_section)
        bar.addWidget(button(T("mc_new_instance", "New instance"), "primary", icon_name="plus",
                             on_click=lambda: ctl.open_add()))
        folder = IconButton("folder", T("mc_action_open_root", "Open Minecraft folder"), 34)
        folder.clicked.connect(lambda: ctl.open_path(V.INSTANCES_DIR))
        bar.addWidget(folder)
        lay.addLayout(bar)

        self.stack = QStackedWidget()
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
        self.stack.addWidget(page)
        self.updates = UpdatesView(self)
        self.stack.addWidget(self.updates)
        lay.addWidget(self.stack)
        lay.addStretch()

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
        self.title.setText(count)
        self.empty.setVisible(n == 0)
        self.sections.setVisible(n > 0)
        self._apply_filter()
        self._refresh_state()
        self.updates.rebuild()

    def _view_changed(self, key: str) -> None:
        self.stack.setCurrentIndex(0 if key == "instances" else 1)
        self.search.setVisible(key == "instances")
        self.new_section.setVisible(key == "instances")
        if key == "updates":
            self.updates.rebuild()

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
        menu.addAction(icons.icon("folder", 14), T("mc_menu_folder", "Open folder")).triggered.connect(
            lambda: self.ctl.open_path(inst.dir))
        info = self.ctl.update_for(inst)
        if info:
            menu.addAction(icons.icon("download", 14), T("mc_menu_update", "Update modpack to {v}",
                                                          v=info.get("version_number", ""))).triggered.connect(
                lambda: self.updates._update(instance_id, info.get("version_id", "")))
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
