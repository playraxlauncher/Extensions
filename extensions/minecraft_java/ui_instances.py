"""The "Instances" tab shown in the Minecraft game view."""

from __future__ import annotations

import shiboken6
from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QVBoxLayout, QWidget

from playrax.api.run import format_last_played, format_playtime
from playrax.api import icons
from playrax.api import theme
from playrax.api.ui import (EmptyState, FlowLayout, IconButton, SearchField, ask_text, button, confirm,
                                label, make_menu)

from . import instances as IM, versions as V
from .instances import Instance
from . import icons as mc_icons
from .ui_common import T

CARD_W, CARD_H = 232, 138


class InstanceCard(QWidget):
    clicked = Signal(object)
    double_clicked = Signal(object)
    menu_requested = Signal(object, QPoint)

    def __init__(self, inst: Instance, parent=None):
        super().__init__(parent)
        self.inst = inst
        self.selected = False
        self.running = False
        self._hover = False
        self.setFixedSize(CARD_W, CARD_H)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"{inst.name}\n{inst.describe()}\n{inst.dir}")
        self._icon: QPixmap = mc_icons.instance_icon(inst, 44)
        self._line2 = inst.describe()
        mins = inst.total_seconds / 60
        parts = []
        if mins >= 1:
            parts.append(format_playtime(mins))
        parts.append(format_last_played(inst.last_played) if inst.last_played else T("mc_never_played",
                                                                                     "Never played"))
        self._line3 = "  ·  ".join(parts)

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.inst)
        elif e.button() == Qt.MouseButton.RightButton:
            self.clicked.emit(self.inst)
            self.menu_requested.emit(self.inst, e.globalPosition().toPoint())

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit(self.inst)

    def paintEvent(self, _):
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        bg = t.c("raised")
        bg.setAlphaF(0.92)
        if self._hover:
            bg = bg.lighter(112) if t.dark else bg.darker(104)
        p.setBrush(bg)
        if self.selected:
            p.setPen(QPen(t.c("accent"), 2))
        else:
            p.setPen(QPen(t.c("border"), 1))
        p.drawRoundedRect(r, 11, 11)
        if self.selected:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.c("accent", 0.10))
            p.drawRoundedRect(r, 11, 11)

        p.drawPixmap(16, 16, self._icon)
        x = 72
        w = self.width() - x - 14
        f = theme.font(10.5, QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(t.c("text"))
        p.drawText(QRectF(x, 16, w, 22), Qt.AlignmentFlag.AlignVCenter,
                   QFontMetrics(f).elidedText(self.inst.name, Qt.TextElideMode.ElideRight, int(w)))
        f2 = theme.font(8.5)
        p.setFont(f2)
        p.setPen(t.c("text_muted"))
        p.drawText(QRectF(x, 38, w, 20), Qt.AlignmentFlag.AlignVCenter,
                   QFontMetrics(f2).elidedText(self._line2, Qt.TextElideMode.ElideRight, int(w)))

        y = self.height() - 58
        if self.running:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(t.success))
            p.drawEllipse(QRectF(16, y + 6, 8, 8))
            p.setPen(QColor(t.success))
            p.setFont(theme.font(8.5, QFont.Weight.DemiBold))
            p.drawText(QRectF(30, y, 150, 20), Qt.AlignmentFlag.AlignVCenter, T("mc_running", "Running"))
        else:
            p.setFont(f2)
            p.setPen(t.c("text_faint"))
            p.drawText(QRectF(16, y, self.width() - 70, 20), Qt.AlignmentFlag.AlignVCenter,
                       QFontMetrics(f2).elidedText(self._line3, Qt.TextElideMode.ElideRight, self.width() - 70))
        if self.selected:
            p.setFont(theme.font(7.5, QFont.Weight.Bold))
            p.setPen(t.c("accent"))
            p.drawText(QRectF(16, y + 24, self.width() - 70, 18), Qt.AlignmentFlag.AlignVCenter,
                       T("mc_play_target", "Default for Play").upper())


class InstancesTab(QWidget):
    def __init__(self, ctl, game, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.game = game
        self._cards: list[InstanceCard] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 22, 28, 28)
        lay.setSpacing(14)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.title = label("", size=12.5, bold=True)
        bar.addWidget(self.title)
        bar.addStretch()
        self.search = SearchField(T("mc_search_instances", "Search instances…"))
        self.search.setFixedWidth(220)
        self.search.textChanged.connect(self._apply_filter)
        bar.addWidget(self.search)
        self.sort = QComboBox()
        for key, text in (("played", T("mc_sort_played", "Last played")), ("name", T("mc_sort_name", "Name")),
                          ("created", T("mc_sort_created", "Newest")), ("version", T("mc_sort_version", "Version"))):
            self.sort.addItem(text, key)
        self.sort.setCurrentIndex(max(0, self.sort.findData(ctl.settings.get("instanceSort", "played"))))
        self.sort.currentIndexChanged.connect(self._sort_changed)
        bar.addWidget(self.sort)
        new = button(T("mc_new_instance", "New instance"), "primary", icon_name="plus", on_click=ctl.open_add)
        bar.addWidget(new)
        folder = IconButton("folder", T("mc_action_open_root", "Open Minecraft folder"), 34)
        folder.clicked.connect(lambda: ctl.open_path(V.INSTANCES_DIR))
        bar.addWidget(folder)
        lay.addLayout(bar)

        self.grid_host = QWidget()
        self.grid = FlowLayout(self.grid_host, 14, 14)
        lay.addWidget(self.grid_host)
        self.empty = EmptyState("cube", T("mc_empty_title", "No instances yet"),
                                T("mc_empty_text", "An instance is a separate Minecraft installation with its "
                                  "own version, mod loader, mods and worlds."),
                                button(T("mc_create_first", "Create an instance"), "primary", icon_name="plus",
                                       on_click=ctl.open_add))
        lay.addWidget(self.empty)
        lay.addStretch()

        ctl.instances_changed.connect(self.rebuild)
        ctl.selection_changed.connect(lambda _: self._refresh_state())
        # Through the API, not the launcher's process manager: this page has
        # no business knowing how Playrax tracks what is running. `until=self`
        # because an event handler, unlike a Qt connection, would otherwise
        # outlive this widget and keep calling into cards that are gone.
        ctl.api.events.on("game_started", lambda *_: self._refresh_state(), until=self)
        ctl.api.events.on("game_stopped", lambda *_: QTimer.singleShot(0, self._refresh_state),
                          until=self)
        self.rebuild()

    # ── content ──
    def _sorted(self, items: list[Instance]) -> list[Instance]:
        key = self.sort.currentData()
        if key == "name":
            return sorted(items, key=lambda i: i.name.lower())
        if key == "created":
            return sorted(items, key=lambda i: -float(i.config.get("created", 0) or 0))
        if key == "version":
            from playrax.api.run import version_key
            return sorted(items, key=lambda i: version_key(i.mc_version), reverse=True)
        return sorted(items, key=lambda i: (-i.last_played, i.name.lower()))

    def rebuild(self) -> None:
        self.grid.clear()
        self._cards = []
        items = self._sorted(self.ctl.instances())
        for inst in items:
            card = InstanceCard(inst, self.grid_host)
            card.clicked.connect(self.ctl.select)
            card.double_clicked.connect(self._play)
            card.menu_requested.connect(self._menu)
            self.grid.addWidget(card)
            self._cards.append(card)
        n = len(items)
        self.title.setText(T("mc_instances_count", "{n} instances", n=n) if n != 1 else
                           T("mc_instances_one", "1 instance"))
        self.empty.setVisible(n == 0)
        self.grid_host.setVisible(n > 0)
        self.search.setVisible(n > 3)
        self._apply_filter()
        self._refresh_state()

    def _sort_changed(self) -> None:
        self.ctl.set_setting("instanceSort", self.sort.currentData())
        self.rebuild()

    def _apply_filter(self) -> None:
        text = self.search.text().strip().lower()
        for card in self._cards:
            card.setVisible(not text or text in card.inst.name.lower() or text in card.inst.describe().lower())
        self.grid.invalidate()
        self.grid_host.updateGeometry()

    def _refresh_state(self) -> None:
        # A card the grid has already replaced is still in this list until the
        # next rebuild, and a deleted Qt object raises rather than ignoring you.
        self._cards = [card for card in self._cards if shiboken6.isValid(card)]
        sel = self.ctl.selected()
        for card in self._cards:
            card.selected = sel is not None and card.inst.id == sel.id
            card.running = self.ctl.is_instance_running(card.inst)
            card.update()

    # ── actions ──
    def _play(self, inst: Instance) -> None:
        game = self.ctl.game_for(inst)
        if game is None:
            return
        if game.entry.get("key") == "minecraft_java":
            self.ctl.select(inst)
        win = self.ctl.api.main_window
        if self.ctl.api.is_running(game):
            if self.ctl.running_instance(game) == inst.id:
                return
        if win is not None:
            if game.entry.get("key") == "minecraft_java":
                win.play_or_stop(game)
            else:
                self.ctl.api.process.play(game)

    def _play_or_stop(self, inst: Instance) -> None:
        if self.ctl.is_instance_running(inst):
            game = self.ctl.game_for(inst)
            if game is not None:
                self.ctl.api.stop(game)
            return
        self._play(inst)

    def _menu(self, inst: Instance, pos: QPoint) -> None:
        menu = make_menu(self)
        running = self.ctl.is_instance_running(inst)
        menu.addAction(icons.icon("stop" if running else "play", 14),
                       T("mc_menu_stop", "Stop") if running else T("mc_menu_play", "Play")).triggered.connect(
            lambda: self._play_or_stop(inst))
        menu.addSeparator()
        menu.addAction(icons.icon("sliders", 14), T("mc_menu_edit", "Edit…")).triggered.connect(
            lambda: self.ctl.open_editor(inst))
        menu.addAction(icons.icon("puzzle", 14), T("mc_menu_mods", "Mods…")).triggered.connect(
            lambda: self.ctl.open_editor(inst, "mods"))
        menu.addAction(icons.icon("folder", 14), T("mc_menu_folder", "Open folder")).triggered.connect(
            lambda: self.ctl.open_path(inst.dir))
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

    def _rename(self, inst: Instance) -> None:
        name = ask_text(self, T("mc_rename_title", "Rename instance"), T("mc_rename_prompt", "New name:"), inst.name)
        if name and name != inst.name:
            inst.set("name", name)
            self.ctl.changed()

    def _change_icon(self, inst: Instance) -> None:
        from .ui_icon import choose_icon
        if choose_icon(inst, self.window()):
            self.ctl.changed()

    def _duplicate(self, inst: Instance) -> None:
        name = ask_text(self, T("mc_duplicate_title", "Duplicate instance"),
                        T("mc_duplicate_prompt", "Name of the copy (worlds, mods and settings are copied):"),
                        T("mc_copy_of", "{name} (copy)", name=inst.name))
        if name:
            from .ui_common import run_with_progress
            ok, _ = run_with_progress(self.window(), T("mc_duplicating", "Copying instance…"),
                                      lambda progress: IM.duplicate(inst, name))
            if ok:
                self.ctl.changed()

    def _repair(self, inst: Instance) -> None:
        from . import install as I
        from .ui_common import run_with_progress
        workers = int(self.ctl.settings.get("downloadWorkers") or 8)
        ok, _ = run_with_progress(self.window(), T("mc_repairing", "Verifying {name}…", name=inst.name),
                                  lambda progress: I.install_version(inst.version, progress, workers=workers,
                                                                     verify=True))
        if ok:
            self.ctl.api.notify("Minecraft", T("mc_repaired", "{name}: all game files are OK.", name=inst.name))

    def _delete(self, inst: Instance) -> None:
        if not confirm(self, T("mc_delete_title", "Delete instance?"),
                       T("mc_delete_text", "“{name}” and everything in it – worlds, mods, screenshots – will be "
                         "moved to the trash.", name=inst.name),
                       ok_text=T("mc_delete_ok", "Delete"), danger=True):
            return
        IM.delete(inst)
        if self.ctl.settings.get("selected") == inst.id:
            self.ctl.set_setting("selected", None)
        self.ctl.changed()
