"""Vintage Story windows: instances tab, new-instance dialog, instance editor and mod browser."""

from __future__ import annotations

import hashlib
import html
import re
import shutil
import threading
from pathlib import Path
from typing import Any, Callable

import shiboken6
from PySide6.QtCore import QObject, QPoint, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QFontMetrics, QImage, QPainter, QPen,
                           QPixmap)
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QProgressBar, QSplitter, QTabWidget, QTextBrowser, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from playrax.api import icons, run_async, theme, tr
from playrax.api.run import (Cancelled, Progress, dir_size, download, format_last_played,
                             format_playtime, format_size, version_key)
from playrax.api.ui import (Card, Chip, ElidedLabel, EmptyState, EnvTable, FlowLayout, FormRow,
                            IconButton, PlayraxDialog, SearchField, Spinner, ToggleRow, alert,
                            ask_text, button, confirm, label, make_menu, section_label)

from . import core as C
from . import icons as vs_icons

ROLE = Qt.ItemDataRole.UserRole


def T(key: str, default: str, **kw) -> str:
    text = tr(key)
    if text == key:
        text = default
    try:
        return text.format(**kw) if kw else text
    except (KeyError, IndexError, ValueError):
        return text


def open_path(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


# ── progress ─────────────────────────────────────────────────────────────────
class _Bridge(QObject):
    progress = Signal(str, object, object)        # sizes past two gigabytes do not fit an int


class ProgressDialog(PlayraxDialog):
    """Runs ``job(progress)`` on a worker thread; Cancel/Esc/× stop it."""

    def __init__(self, title: str, parent=None):
        super().__init__(title, parent, size=(540, 210))
        self.setMinimumWidth(540)
        self.status = label(T("vs_working", "Working…"), wrap=True)
        self.status.setMinimumHeight(36)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        self.detail = label("", "muted", size=8.5)
        for w in (self.status, self.bar, self.detail):
            self.body.addWidget(w)
        self.cancel = threading.Event()
        self.cancel_btn = self.add_footer_button(tr("dlg_cancel"), on_click=self.reject)
        self._bridge = _Bridge()
        self._bridge.progress.connect(self._on_progress)
        self.result: dict = {}

    def _on_progress(self, text: str, done: int, total: int) -> None:
        self.status.setText(text)
        if total > 0:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(done * 1000 / total))
            self.detail.setText(f"{done / 1048576:.0f} / {total / 1048576:.0f} MB" if total > 5_000_000
                                else f"{done} / {total}")
        else:
            self.bar.setRange(0, 0)
            self.detail.setText("")

    def reject(self) -> None:
        self.cancel.set()
        self.cancel_btn.setEnabled(False)
        self.status.setText(T("vs_cancelling", "Cancelling…"))

    def run(self, job) -> None:
        def done(value):
            self.result["value"] = value
            self.accept()

        def failed(exc):
            self.result["error"] = exc
            self.done(0)

        run_async(job, Progress(self._bridge.progress.emit, cancel=self.cancel),
                  on_done=done, on_error=failed)
        self.exec()


def run_with_progress(parent, title: str, job: Callable[[Progress], Any]) -> tuple[bool, Any]:
    dlg = ProgressDialog(title, parent)
    dlg.run(job)
    err = dlg.result.get("error")
    if isinstance(err, Cancelled):
        return False, None
    if err is not None:
        alert(parent, T("vs_failed", "Something went wrong"), str(err), kind="error")
        return False, None
    return True, dlg.result.get("value")


# ── instances tab ────────────────────────────────────────────────────────────
class InstanceCard(QWidget):
    clicked = Signal(object)
    activated = Signal(object)
    menu = Signal(object, QPoint)

    def __init__(self, inst: C.Instance, icon: QPixmap, parent=None):
        super().__init__(parent)
        self.inst = inst
        self.icon = icon
        self.selected = self.running = self._hover = False
        self.setFixedSize(232, 112)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        mods = len(C.installed_mods(inst))
        self._line2 = (T("vs_card_line_one", "Version {v} · 1 mod", v=inst.version) if mods == 1
                       else T("vs_card_line", "Version {v} · {n} mods", v=inst.version, n=mods))
        parts = [format_playtime(inst.total_seconds / 60)] if inst.total_seconds >= 60 else []
        parts.append(format_last_played(inst.last_played) if inst.last_played else T("vs_never", "Never played"))
        self._line3 = "  ·  ".join(parts)

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def mousePressEvent(self, e):
        self.clicked.emit(self.inst)
        if e.button() == Qt.MouseButton.RightButton:
            self.menu.emit(self.inst, e.globalPosition().toPoint())

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.activated.emit(self.inst)

    def paintEvent(self, _):
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        bg = t.c("raised")
        if self._hover:
            bg = bg.lighter(112) if t.dark else bg.darker(104)
        p.setBrush(bg)
        p.setPen(QPen(t.c("accent") if self.selected else t.c("border"), 2 if self.selected else 1))
        p.drawRoundedRect(r, 11, 11)
        pix = self.icon if not self.icon.isNull() else icons.pixmap("cube", 32, vs_icons.FALLBACK_COLOR)
        size = pix.size() / pix.devicePixelRatio()
        p.drawPixmap(QRectF(16 + (32 - size.width()) / 2, 16 + (32 - size.height()) / 2,
                            size.width(), size.height()), pix, QRectF(pix.rect()))
        f = theme.font(10.5, QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(t.c("text"))
        w = self.width() - 70
        p.drawText(QRectF(58, 14, w, 22), Qt.AlignmentFlag.AlignVCenter,
                   QFontMetrics(f).elidedText(self.inst.name, Qt.TextElideMode.ElideRight, w))
        f2 = theme.font(8.5)
        p.setFont(f2)
        p.setPen(t.c("text_muted"))
        p.drawText(QRectF(58, 36, w, 18), Qt.AlignmentFlag.AlignVCenter, self._line2)
        p.setPen(QColor(t.success) if self.running else t.c("text_faint"))
        text = T("vs_running", "Running") if self.running else self._line3
        p.drawText(QRectF(16, self.height() - 34, self.width() - 32, 18), Qt.AlignmentFlag.AlignVCenter,
                   QFontMetrics(f2).elidedText(text, Qt.TextElideMode.ElideRight, self.width() - 32))
        if self.selected:
            p.setFont(theme.font(7.5, QFont.Weight.Bold))
            p.setPen(t.c("accent"))
            p.drawText(QRectF(16, self.height() - 20, 200, 16), Qt.AlignmentFlag.AlignVCenter,
                       T("vs_default_play", "Default for Play").upper())


class InstancesTab(QWidget):
    def __init__(self, ctl, game, parent=None):
        super().__init__(parent)
        self.ctl, self.game = ctl, game
        self._cards: list[InstanceCard] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 22, 28, 28)
        lay.setSpacing(14)
        bar = QHBoxLayout()
        self.title = label("", size=12.5, bold=True)
        bar.addWidget(self.title)
        bar.addStretch()
        bar.addWidget(button(T("vs_new", "New instance"), "primary", icon_name="plus", on_click=ctl.open_new))
        bar.addWidget(button(T("vs_browse_mods", "Browse mods"), icon_name="download",
                             on_click=lambda: ctl.open_mods(ctl.selected())))
        folder = IconButton("folder", T("vs_open_folder", "Open folder"), 34)
        folder.clicked.connect(lambda: open_path(ctl.folders().root))
        bar.addWidget(folder)
        lay.addLayout(bar)
        self.host = QWidget()
        self.grid = FlowLayout(self.host, 14, 14)
        lay.addWidget(self.host)
        self.empty = EmptyState("cube", T("vs_empty", "No instances yet"),
                                T("vs_empty_text", "Each instance is a separate Vintage Story setup with its own "
                                  "version, mods, worlds and settings. Versions are shared, so they're only "
                                  "downloaded once."),
                                button(T("vs_create_first", "Create an instance"), "primary", icon_name="plus",
                                       on_click=ctl.open_new))
        lay.addWidget(self.empty)
        lay.addStretch()
        ctl.changed.connect(self.rebuild)
        # Through the API, not the launcher's process manager. `until=self`
        # because an event handler, unlike a Qt connection, would otherwise
        # outlive this widget and keep calling into cards that are gone.
        ctl.api.events.on("game_started", lambda *_: self._refresh(), until=self)
        ctl.api.events.on("game_stopped", lambda *_: QTimer.singleShot(0, self._refresh),
                          until=self)
        self.rebuild()

    def rebuild(self) -> None:
        self.grid.clear()
        self._cards = []
        f = self.ctl.folders()
        items = sorted(self.ctl.instances(), key=lambda i: -i.last_played)
        for inst in items:
            card = InstanceCard(inst, vs_icons.instance_pixmap(f, inst, 32), self.host)
            card.clicked.connect(self.ctl.select)
            card.activated.connect(self._play)
            card.menu.connect(self._menu)
            self.grid.addWidget(card)
            self._cards.append(card)
        self.title.setText(T("vs_count_one", "1 instance") if len(items) == 1
                           else T("vs_count", "{n} instances", n=len(items)))
        self.empty.setVisible(not items)
        self.host.setVisible(bool(items))
        self._refresh()

    def _refresh(self) -> None:
        # A card the grid has already replaced is still in this list until the
        # next rebuild, and a deleted Qt object raises rather than ignoring you.
        self._cards = [c for c in self._cards if shiboken6.isValid(c)]
        sel = self.ctl.selected()
        for c in self._cards:
            c.selected = sel is not None and sel.id == c.inst.id
            c.running = self.ctl.running_instance() == c.inst.id
            c.update()

    def _play(self, inst: C.Instance) -> None:
        self.ctl.select(inst)
        if not self.ctl.api.is_running(self.game):
            self.ctl.api.process.play(self.game)

    def _menu(self, inst: C.Instance, pos: QPoint) -> None:
        m = make_menu(self)
        m.addAction(icons.icon("play", 14), T("vs_play", "Play")).triggered.connect(lambda: self._play(inst))
        m.addAction(icons.icon("sliders", 14), T("vs_edit", "Edit…")).triggered.connect(lambda: self.ctl.open_editor(inst))
        m.addAction(icons.icon("download", 14), T("vs_browse_mods", "Browse mods")).triggered.connect(
            lambda: self.ctl.open_mods(inst))
        m.addAction(icons.icon("folder", 14), T("vs_open_data", "Open data folder")).triggered.connect(
            lambda: open_path(inst.data_path))
        m.addSeparator()
        m.addAction(icons.icon("pencil", 14), T("vs_rename", "Rename…")).triggered.connect(lambda: self._rename(inst))
        m.addAction(icons.icon("image", 14), T("vs_change_icon", "Change icon…")).triggered.connect(
            lambda: change_icon(self, inst) and self.ctl.changed.emit())
        act = m.addAction(icons.icon("trash", 14), T("vs_delete", "Delete…"))
        act.setEnabled(self.ctl.running_instance() != inst.id)
        act.triggered.connect(lambda: self._delete(inst))
        m.exec(pos)

    def _rename(self, inst: C.Instance) -> None:
        name = ask_text(self, T("vs_rename", "Rename…"), T("vs_new_name", "New name:"), inst.name)
        if name:
            inst.set("name", name)
            self.ctl.changed.emit()

    def _delete(self, inst: C.Instance) -> None:
        if confirm(self, T("vs_delete_title", "Delete instance?"),
                   T("vs_delete_text", "“{name}” with its worlds, mods and settings will be moved to the trash. "
                     "The game version stays installed.", name=inst.name),
                   ok_text=T("vs_delete_ok", "Delete"), danger=True):
            from PySide6.QtCore import QFile
            ok = QFile.moveToTrash(str(inst.dir))
            if isinstance(ok, tuple):
                ok = ok[0]
            if not ok:
                shutil.rmtree(inst.dir, ignore_errors=True)
            self.ctl.changed.emit()


# ── new instance ─────────────────────────────────────────────────────────────
class NewInstanceDialog(PlayraxDialog):
    def __init__(self, ctl, parent=None):
        super().__init__(T("vs_new_title", "New Vintage Story instance"), parent, size=(560, 360))
        self.ctl = ctl
        self.name = QLineEdit()
        self.name.setPlaceholderText(T("vs_name_ph", "My instance"))
        self.body.addWidget(FormRow(T("vs_name", "Name"), self.name, control_stretch=1))
        self.version = QComboBox()
        self.version.setMinimumWidth(260)
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.version, 1)
        self.spin = Spinner(18)
        rl.addWidget(self.spin)
        self.body.addWidget(FormRow(T("vs_version", "Game version"), row, control_stretch=1))
        self.unstable = QCheckBox(T("vs_unstable", "Show pre-releases"))
        self.unstable.toggled.connect(self._load)
        self.body.addWidget(self.unstable)
        self.body.addWidget(label(T("vs_new_hint", "You need a Vintage Story account (vintagestory.at) to play – "
                                    "the game asks you to log in on first start. Installed versions are shared "
                                    "between instances."), "muted", wrap=True, size=8.5))
        self.body.addStretch()
        self.add_footer_button(tr("dlg_cancel"), on_click=self.reject)
        self.ok = self.add_footer_button(T("vs_create", "Create"), "primary", on_click=self._create)
        self._versions: list[dict] = []
        self._load()

    def _load(self) -> None:
        self.spin.show()
        f = self.ctl.folders()
        installed = set(C.installed_versions(f))

        def done(items):
            self.spin.hide()
            self._versions = items
            self.version.clear()
            for v in items:
                extra = T("vs_installed", "installed") if v["version"] in installed else v.get("size", "")
                tag = "  (pre-release)" if v.get("channel") == "unstable" else ""
                self.version.addItem(f"{v['version']}{tag}   ·   {extra}", v["version"])
            for v in sorted(installed - {x["version"] for x in items}, reverse=True):
                self.version.addItem(f"{v}   ·   {T('vs_installed', 'installed')}", v)

        run_async(C.available_versions, f, self.unstable.isChecked(), until=self,
                  on_done=done, on_error=lambda e: done([]))

    def _create(self) -> None:
        version = self.version.currentData()
        if not version:
            return
        name = self.name.text().strip() or f"Vintage Story {version}"
        f = self.ctl.folders()
        entry = next((v for v in self._versions if v["version"] == version), None)

        def job(progress):
            if entry is not None:
                C.install_version(f, entry, progress)
            return C.create_instance(f, name, version)

        ok, inst = run_with_progress(self, T("vs_creating", "Setting up {name}…", name=name), job)
        if ok and inst is not None:
            self.ctl.select(inst)
            self.ctl.changed.emit()
            self.accept()


# ── instance editor ──────────────────────────────────────────────────────────
class InstanceDialog(PlayraxDialog):
    def __init__(self, ctl, inst: C.Instance, parent=None):
        super().__init__(inst.name, parent, size=(900, 640), subtitle=T("vs_version_sub", "Vintage Story {v}",
                                                                        v=inst.version))
        self.ctl, self.inst = ctl, inst
        tabs = QTabWidget()
        tabs.addTab(self._mods_page(), T("vs_mods", "Mods"))
        tabs.addTab(self._settings_page(), T("vs_settings", "Settings"))
        self.body.addWidget(tabs, 1)
        self.add_footer_button(T("vs_close", "Close"), "primary", on_click=self.accept)

    # mods
    def _mods_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        bar = QHBoxLayout()
        bar.addWidget(button(T("vs_browse_mods", "Browse mods"), "primary", icon_name="download",
                             on_click=lambda: (self.ctl.open_mods(self.inst, self), self._fill_mods())))
        bar.addStretch()
        folder = IconButton("folder", T("vs_open_folder", "Open folder"), 34)
        folder.clicked.connect(lambda: open_path(self.inst.mods_dir))
        bar.addWidget(folder)
        lay.addLayout(bar)
        self.mods = QTreeWidget()
        self.mods.setHeaderLabels([T("vs_col_name", "Name"), T("vs_col_version", "Version"), T("vs_col_file", "File")])
        self.mods.setRootIsDecorated(False)
        self.mods.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.mods.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.mods.itemChanged.connect(self._mod_toggled)
        lay.addWidget(self.mods, 1)
        row = QHBoxLayout()
        self.mod_count = label("", "muted", size=8.5)
        row.addWidget(self.mod_count, 1)
        self.remove_btn = button(T("vs_remove", "Remove"), "danger", icon_name="trash", on_click=self._remove_mods)
        self.remove_btn.setEnabled(False)
        self.mods.itemSelectionChanged.connect(
            lambda: self.remove_btn.setEnabled(bool(self.mods.selectedItems())))
        row.addWidget(self.remove_btn)
        lay.addLayout(row)
        self._fill_mods()
        return page

    def _fill_mods(self) -> None:
        files = C.installed_mods(self.inst)
        index = C.mod_index(self.inst)
        self.mods.blockSignals(True)
        self.mods.clear()
        for p in files:
            base = p.name.removesuffix(C.OFF)
            info = index.get(base) or {}
            meta = C.read_mod_info(p) if not info else {}
            it = QTreeWidgetItem([info.get("name") or meta.get("name") or base,
                                  info.get("version") or str(meta.get("version", "")), base])
            it.setData(0, ROLE, str(p))
            it.setCheckState(0, Qt.CheckState.Unchecked if p.name.endswith(C.OFF) else Qt.CheckState.Checked)
            self.mods.addTopLevelItem(it)
        self.mods.blockSignals(False)
        self.remove_btn.setEnabled(False)
        self.mod_count.setText(T("vs_mod_count", "{n} mods", n=len(files)))

    def _mod_toggled(self, item: QTreeWidgetItem, col: int) -> None:
        if col != 0:
            return
        # Only this row changes. Filling the list again from here would delete
        # the item Qt is still in the middle of telling us about.
        try:
            path = C.set_mod_enabled(Path(item.data(0, ROLE)), item.checkState(0) == Qt.CheckState.Checked)
        except OSError as exc:
            QTimer.singleShot(0, self._fill_mods)
            alert(self, T("vs_failed", "Something went wrong"), str(exc), kind="error")
            return
        self.mods.blockSignals(True)
        item.setData(0, ROLE, str(path))
        self.mods.blockSignals(False)

    def _remove_mods(self) -> None:
        items = self.mods.selectedItems()
        if items and confirm(self, T("vs_remove_title", "Remove {n} mod(s)?", n=len(items)),
                             ", ".join(i.text(0) for i in items[:6]), ok_text=T("vs_remove", "Remove"), danger=True):
            for it in items:
                p = Path(it.data(0, ROLE))
                if p.is_dir():
                    shutil.rmtree(p)
                else:
                    p.unlink(missing_ok=True)
            self._fill_mods()

    # settings
    def _settings_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setSpacing(10)
        card = Card()
        lay.addWidget(card)
        self.icon_preview = QLabel()
        self.icon_preview.setFixedSize(48, 48)
        self.icon_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_row = QWidget()
        il = QHBoxLayout(icon_row)
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(10)
        il.addWidget(self.icon_preview)
        il.addWidget(button(T("vs_change_icon", "Change icon…"), icon_name="upload", on_click=self._change_icon))
        il.addWidget(button(T("vs_default_icon", "Use the default"), on_click=self._reset_icon))
        il.addStretch()
        self._show_icon()
        card.add(FormRow(T("vs_icon", "Icon"), icon_row,
                         T("vs_icon_hint", "A square PNG or JPG looks best. Without one the instance uses "
                           "Vintage Story's own icon.")))
        self.version = QComboBox()
        self.version.setMinimumWidth(240)
        self._offer_versions([])
        self.version.activated.connect(lambda _: self.inst.set("version", self.version.currentData()))
        card.add(FormRow(T("vs_version", "Game version"), self.version,
                         T("vs_version_hint", "One that isn't installed yet is downloaded the next time you "
                           "press Play. Keep a copy of your worlds before going back to an older version.")))
        run_async(C.available_versions, self.ctl.folders(), until=self, on_done=self._offer_versions,
                  on_error=lambda _exc: None)
        args = QLineEdit(self.inst.config.get("extraArgs", ""))
        args.setPlaceholderText("--connect=server.example.net")
        args.editingFinished.connect(lambda: self.inst.set("extraArgs", args.text().strip() or None))
        card.add(FormRow(T("vs_args", "Extra launch arguments"), args, control_stretch=1))
        gpu = ToggleRow(T("vs_dgpu", "Use the dedicated GPU"), T("vs_dgpu_hint", "For laptops with hybrid graphics."),
                        bool(self.inst.config.get("dedicatedGpu", self.ctl.settings.get("dedicatedGpu"))))
        gpu.toggled.connect(lambda v: self.inst.set("dedicatedGpu", bool(v)))
        card.add(gpu)
        lay.addWidget(section_label(T("vs_env", "Environment variables")))
        env = EnvTable(self.inst.config.get("envVars") or {})
        env.table.itemChanged.connect(lambda _: self.inst.set("envVars", env.value() or None))
        env.table.model().rowsRemoved.connect(lambda *_: self.inst.set("envVars", env.value() or None))
        lay.addWidget(env)
        row = QHBoxLayout()
        row.addWidget(button(T("vs_open_data", "Open data folder"), icon_name="folder",
                             on_click=lambda: open_path(self.inst.data_path)))
        row.addWidget(button(T("vs_open_logs", "Open logs"), icon_name="logs",
                             on_click=lambda: open_path(self.inst.data_path / "Logs")))
        row.addStretch()
        lay.addLayout(row)
        lay.addStretch()
        return page

    def _offer_versions(self, published: list[dict]) -> None:
        installed = C.installed_versions(self.ctl.folders())
        known = [*installed, self.inst.version, *(v["version"] for v in published)]
        self.version.clear()
        for v in sorted(set(known), key=version_key, reverse=True):
            self.version.addItem(f"{v}   ·   {T('vs_installed', 'installed')}" if v in installed else v, v)
        self.version.setCurrentIndex(max(0, self.version.findData(self.inst.version)))

    def _show_icon(self) -> None:
        self.icon_preview.setPixmap(vs_icons.instance_pixmap(self.ctl.folders(), self.inst, 48))

    def _change_icon(self) -> None:
        if change_icon(self, self.inst):
            self._show_icon()
            self.ctl.changed.emit()

    def _reset_icon(self) -> None:
        vs_icons.clear_instance_icon(self.inst)
        self._show_icon()
        self.ctl.changed.emit()


def change_icon(parent, inst: C.Instance) -> bool:
    """Pick an image for an instance. True when one was stored."""
    path, _ = QFileDialog.getOpenFileName(parent, T("vs_change_icon", "Change icon…"), str(Path.home()),
                                          "Images (*.png *.jpg *.jpeg *.webp *.bmp)")
    if not path:
        return False
    try:
        vs_icons.set_instance_icon(inst, Path(path))
    except Exception as exc:
        alert(parent, T("vs_failed", "Something went wrong"), str(exc), kind="error")
        return False
    return True


# ── mod browser ──────────────────────────────────────────────────────────────
_STYLE_ATTR = re.compile(r'\s(?:style|bgcolor|color|background|class)="[^"]*"', re.I)
_TAG_DROP = re.compile(r"<\s*(script|style|img|iframe)[^>]*>.*?<\s*/\s*\1\s*>|<\s*(img|br/?)[^>]*>", re.I | re.S)


def clean_html(text: str) -> str:
    """Mod pages bring their own colours and images; strip those so the text stays readable."""
    text = _TAG_DROP.sub(lambda m: "<br>" if (m.group(2) or "").lower().startswith("br") else "", text or "")
    return _STYLE_ATTR.sub("", text)


class IconLoader(QObject):
    """Mod logos, fetched and cached next to the game data."""
    loaded = Signal(str, QImage)

    def __init__(self, cache_dir: Path, parent=None):
        super().__init__(parent)
        self._dir = cache_dir
        self._mem: dict[str, QImage] = {}
        self._pending: set[str] = set()

    def get(self, url: str) -> QImage | None:
        if not url:
            return None
        if url in self._mem:
            return self._mem[url]
        if url not in self._pending:
            self._pending.add(url)
            run_async(self._fetch, url, until=self, on_done=lambda img: self._have(url, img))
        return None

    def _fetch(self, url: str) -> QImage:
        path = self._dir / hashlib.sha1(url.encode()).hexdigest()
        img = QImage()
        try:
            if not path.exists():
                self._dir.mkdir(parents=True, exist_ok=True)
                download(url, path)
            img = QImage(str(path))
            if not img.isNull():
                img = img.scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        except Exception:                               # noqa: BLE001 – a logo is not worth a word
            pass
        return img

    def _have(self, url: str, img: QImage) -> None:
        self._pending.discard(url)
        self._mem[url] = img
        self.loaded.emit(url, img)


class ModRow(QWidget):
    def __init__(self, mod: dict, installed: bool):
        super().__init__()
        self.mod = mod
        self.setFixedHeight(74)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(10)
        self.logo = QLabel()
        self.logo.setFixedSize(46, 46)
        self.logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo.setPixmap(icons.pixmap("cube", 28, vs_icons.FALLBACK_COLOR))
        lay.addWidget(self.logo, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(1)
        head = QHBoxLayout()
        head.setSpacing(6)
        title = ElidedLabel(mod.get("name", ""))
        f = title.font()
        f.setWeight(QFont.Weight.DemiBold)
        f.setPointSizeF(10.5)
        title.setFont(f)
        head.addWidget(title, 1)
        if installed:
            badge = label(T("vs_installed_badge", "Installed"), size=8, bold=True)
            badge.setStyleSheet(f"color:{theme.current().success};")
            head.addWidget(badge)
        col.addLayout(head)
        summary = label(mod.get("summary") or "", "muted", wrap=True, size=8.5)
        summary.setFixedHeight(30)
        summary.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        col.addWidget(summary)
        meta = label(T("vs_mod_row_meta", "by {author}  ·  {dl} downloads  ·  {side}",
                       author=mod.get("author", "?"), dl=f"{int(mod.get('downloads', 0)):,}",
                       side=mod.get("side", "")), "muted", size=8)
        col.addWidget(meta)
        lay.addLayout(col, 1)

    def set_logo(self, img: QImage) -> None:
        if not img.isNull():
            self.logo.setPixmap(QPixmap.fromImage(img).scaled(46, 46, Qt.AspectRatioMode.KeepAspectRatio,
                                                              Qt.TransformationMode.SmoothTransformation))


class ModBrowser(PlayraxDialog):
    def __init__(self, ctl, inst: C.Instance, parent=None):
        super().__init__(T("vs_mods_title", "Mods – {name}", name=inst.name), parent, size=(1120, 760),
                         subtitle=T("vs_mods_sub", "From mods.vintagestory.at · game version {v}", v=inst.version))
        self.ctl, self.inst = ctl, inst
        self._mod: dict | None = None
        self.icons = IconLoader(ctl.folders().cache / "modlogos", self)
        self.icons.loaded.connect(self._logo_loaded)
        self._rows: dict[str, list[ModRow]] = {}
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.search = SearchField(T("vs_search", "Search mods…"))
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(400)
        self._debounce.timeout.connect(self._search)
        self.search.textChanged.connect(lambda _: self._debounce.start())
        self.search.returnPressed.connect(self._search)
        bar.addWidget(self.search, 1)
        self.order = QComboBox()
        for key, text in (("downloads", T("vs_sort_downloads", "Most downloaded")),
                          ("trendingpoints", T("vs_sort_trending", "Trending")),
                          ("lastreleased", T("vs_sort_updated", "Recently updated")),
                          ("follows", T("vs_sort_follows", "Most followed"))):
            self.order.addItem(text, key)
        self.order.currentIndexChanged.connect(self._search)
        bar.addWidget(self.order)
        self.only = QCheckBox(T("vs_only_version", "Only for {v}", v=inst.version))
        self.only.setChecked(True)
        self.only.toggled.connect(self._search)
        bar.addWidget(self.only)
        self.body.addLayout(bar)

        split = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.results = QListWidget()
        self.results.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.results.currentItemChanged.connect(lambda cur, _: self._select(cur))
        ll.addWidget(self.results, 1)
        self.status = label("", "muted", size=8.5)
        ll.addWidget(self.status)
        left.setMinimumWidth(380)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(14, 0, 0, 0)
        rl.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(12)
        self.d_logo = QLabel()
        self.d_logo.setFixedSize(64, 64)
        self.d_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        head.addWidget(self.d_logo, 0, Qt.AlignmentFlag.AlignTop)
        hcol = QVBoxLayout()
        hcol.setSpacing(2)
        self.d_title = label("", size=14, bold=True)
        self.d_title.setWordWrap(True)
        hcol.addWidget(self.d_title)
        self.d_meta = label("", "muted", wrap=True, size=8.5)
        hcol.addWidget(self.d_meta)
        self.tags = QWidget()
        self._tag_layout = FlowLayout(self.tags, 4, 4)
        hcol.addWidget(self.tags)
        head.addLayout(hcol, 1)
        rl.addLayout(head)
        vrow = QHBoxLayout()
        vrow.setSpacing(8)
        self.release = QComboBox()
        self.release.setMinimumWidth(240)
        self.release.currentIndexChanged.connect(self._release_changed)
        vrow.addWidget(self.release, 1)
        self.install = button(T("vs_install", "Install"), "primary", icon_name="download", on_click=self._install)
        vrow.addWidget(self.install)
        rl.addLayout(vrow)
        self.compat = label("", "muted", wrap=True, size=8.5)
        rl.addWidget(self.compat)
        links = QHBoxLayout()
        links.setSpacing(6)
        self.link_buttons: dict[str, object] = {}
        for key, text in (("page", T("vs_page", "Mod page")), ("homepageurl", T("vs_home", "Website")),
                          ("sourcecodeurl", T("vs_source", "Source")), ("issuetrackerurl", T("vs_issues", "Issues")),
                          ("wikiurl", T("vs_wiki", "Wiki"))):
            b = button(text, icon_name="external", on_click=lambda _=False, k=key: self._open_link(k))
            b.hide()
            links.addWidget(b)
            self.link_buttons[key] = b
        links.addStretch()
        rl.addLayout(links)
        self.tabs = QTabWidget()
        self.d_body = QTextBrowser()
        self.d_body.setOpenExternalLinks(True)
        self.tabs.addTab(self.d_body, T("vs_tab_about", "About"))
        self.d_change = QTextBrowser()
        self.d_change.setOpenExternalLinks(True)
        self.tabs.addTab(self.d_change, T("vs_tab_changelog", "Changelog"))
        rl.addWidget(self.tabs, 1)
        right.setMinimumWidth(420)
        split.addWidget(right)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        self.body.addWidget(split, 1)
        self.add_footer_button(T("vs_done", "Done"), "primary", on_click=self.accept)
        for w in (self.release, self.install):
            w.setEnabled(False)
        QTimer.singleShot(0, self._search)

    # ── search ──
    def _search(self) -> None:
        self.status.setText(T("vs_searching", "Searching…"))
        text, order = self.search.text().strip(), self.order.currentData()
        version = self.inst.version if self.only.isChecked() else ""

        self._asked = asked = object()

        def done(mods):
            if self._asked is not asked:
                return                  # typed on since; a newer answer is coming
            self.results.clear()
            self._rows.clear()
            installed = {v.get("modid") for v in C.mod_index(self.inst).values()}
            for m in mods:
                row = ModRow(m, bool(set(m.get("modidstrs") or []) & installed))
                item = QListWidgetItem()
                item.setData(ROLE, m)
                item.setSizeHint(QSize(100, 74))
                self.results.addItem(item)
                self.results.setItemWidget(item, row)
                url = m.get("logo") or ""
                if url:
                    self._rows.setdefault(url, []).append(row)
                    img = self.icons.get(url)
                    if img is not None:
                        row.set_logo(img)
            self.status.setText(T("vs_results_one", "1 mod") if len(mods) == 1
                                else T("vs_results", "{n} mods", n=len(mods)))
            if self.results.count():
                self.results.setCurrentRow(0)

        run_async(C.search_mods, text, version, order, until=self, on_done=done,
                  on_error=lambda e: self.status.setText(str(e)))

    def _logo_loaded(self, url: str, img: QImage) -> None:
        for row in self._rows.get(url, []):
            try:
                row.set_logo(img)
            except RuntimeError:
                pass
        if self._mod and not img.isNull() and url in (self._mod.get("logo"), self._mod.get("logofile")):
            self._set_detail_logo(img)

    # ── details ──
    def _set_detail_logo(self, img: QImage) -> None:
        self.d_logo.setPixmap(QPixmap.fromImage(img).scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio,
                                                            Qt.TransformationMode.SmoothTransformation))

    def _select(self, item) -> None:
        if item is None:
            return
        m = item.data(ROLE)
        self._mod = m
        self.d_title.setText(m.get("name", ""))
        self.d_meta.setText(T("vs_mod_meta", "by {author} · {dl} downloads · {fol} followers · {side}",
                              author=m.get("author", "?"), dl=f"{int(m.get('downloads', 0)):,}",
                              fol=m.get("follows", 0), side=m.get("side", "")))
        self._tag_layout.clear()
        for tag in (m.get("tags") or [])[:10]:
            self._tag_layout.addWidget(Chip(tag, checkable=False, parent=self.tags, small=True))
        img = self.icons.get(m.get("logo") or "")
        if img is not None and not img.isNull():
            self._set_detail_logo(img)
        else:
            self.d_logo.setPixmap(icons.pixmap("cube", 40, vs_icons.FALLBACK_COLOR))
        self.d_body.setHtml(f"<p style='color:gray'>{T('vs_loading', 'Loading…')}</p>")
        self.release.clear()
        self.compat.setText("")
        for w in (self.release, self.install):
            w.setEnabled(False)
        self.link_buttons["page"].show()
        mid = m.get("modid")

        def done(detail):
            if not self._mod or self._mod.get("modid") != mid:
                return
            self._mod = {**m, **detail}
            self.d_body.setHtml(clean_html(detail.get("text") or "") or html.escape(m.get("summary") or ""))
            for key in ("homepageurl", "sourcecodeurl", "issuetrackerurl", "wikiurl"):
                self.link_buttons[key].setVisible(bool(detail.get(key)))
            best = C.compatible_release(detail, self.inst.version)
            for r in detail.get("releases") or []:
                tags = r.get("tags") or []
                ok = self.inst.version in tags
                date = C.release_date(r)
                self.release.addItem(f"{r.get('modversion')}   ·   {date}   ·   "
                                     f"{'✓ ' if ok else ''}{', '.join(tags[:3])}", r)
            if best is not None:
                idx = next((i for i in range(self.release.count())
                            if self.release.itemData(i).get("releaseid") == best.get("releaseid")), 0)
                self.release.setCurrentIndex(idx)
            for w in (self.release, self.install):
                w.setEnabled(self.release.count() > 0)
            self._release_changed()

        run_async(C.mod_details, mid, until=self, on_done=done,
                  on_error=lambda e: self.d_body.setPlainText(str(e)))

    def _release_changed(self) -> None:
        release = self.release.currentData()
        if not release:
            self.compat.setText(T("vs_no_release", "This mod has no downloadable release."))
            self.d_change.clear()
            return
        self.d_change.setHtml(clean_html(release.get("changelog") or "")
                              or f"<p style='color:gray'>{T('vs_no_changelog', 'No changelog for this release.')}</p>")
        tags = release.get("tags") or []
        if self.inst.version in tags:
            self.compat.setText(T("vs_compatible", "Made for Vintage Story {v}.", v=self.inst.version))
        else:
            self.compat.setText(T("vs_incompatible", "Marked for {tags} – not for {v}. It may still work.",
                                  tags=", ".join(tags[:6]) or "?", v=self.inst.version))

    def _install(self) -> None:
        release = self.release.currentData()
        if not release or not self._mod:
            return
        if self.inst.version not in (release.get("tags") or []) and not confirm(
                self, T("vs_mismatch", "Different game version"),
                T("vs_mismatch_text", "This release is marked for {tags}, not {v}. Install anyway?",
                  tags=", ".join(release.get("tags") or []), v=self.inst.version)):
            return
        mod = dict(self._mod)
        ok, name = run_with_progress(self, T("vs_installing", "Installing…"),
                                     lambda progress: C.install_mod(self.inst, mod, release, progress))
        if ok:
            self.status.setText(T("vs_installed_mod", "Installed {name}", name=name))
            item = self.results.currentItem()
            if item is not None:
                row = ModRow(item.data(ROLE), True)
                self.results.setItemWidget(item, row)
                img = self.icons.get(item.data(ROLE).get("logo") or "")
                if img is not None:
                    row.set_logo(img)

    def _open_link(self, key: str) -> None:
        if not self._mod:
            return
        url = C.mod_url(self._mod) if key == "page" else self._mod.get(key)
        if url:
            QDesktopServices.openUrl(QUrl(url))


# ── settings page ────────────────────────────────────────────────────────────
class SettingsPage(QWidget):
    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 8, 26, 26)
        lay.setSpacing(12)
        lay.addWidget(label("Vintage Story", "title"))
        card = Card()
        lay.addWidget(card)
        f = ctl.folders()
        card.add(FormRow(T("vs_data_folder", "Data folder"), label(str(f.root), "muted"),
                         T("vs_data_hint", "Versions, instances and downloads. The old VS launcher's folder "
                           "(~/.vs_launcher) is brought in automatically the first time.")))
        for key, text, hint in (
                ("autoDownloadDotnet", T("vs_auto_dotnet", "Download .NET automatically"),
                 T("vs_auto_dotnet_hint", "Vintage Story 1.20+ needs Microsoft's .NET runtime. If the right "
                   "version isn't installed, it is downloaded into the data folder.")),
                ("dedicatedGpu", T("vs_dgpu", "Use the dedicated GPU"), T("vs_dgpu_hint", "For laptops with hybrid graphics.")),
                ("gamemode", T("vs_gamemode", "Feral GameMode"), ""),
                ("mangohud", T("vs_mangohud", "MangoHud overlay"), "")):
            row = ToggleRow(text, hint, bool(ctl.settings.get(key, key == "autoDownloadDotnet")))
            row.toggled.connect(lambda v, k=key: ctl.set_setting(k, bool(v)))
            card.add(row)
        runtimes = label(T("vs_checking", "Checking .NET…"), "muted", wrap=True, size=8.5)
        card.add(runtimes)

        def show_runtimes(found):
            names = ", ".join(f"{k} ({'system' if v == 'system' else 'Playrax'})"
                              for k, v in sorted(found.items()))
            runtimes.setText(T("vs_dotnet_found", ".NET runtimes found: {list}",
                               list=names or T("vs_none", "none")))

        run_async(C.dotnet_runtimes, f, on_done=show_runtimes, until=runtimes)
        self.versions = label("", "muted", wrap=True, size=8.5)
        card.add(self.versions)
        row = QHBoxLayout()
        row.addWidget(button(T("vs_open_folder", "Open folder"), icon_name="folder", on_click=lambda: open_path(f.root)))
        self.tidy = button(T("vs_tidy", "Free up space…"), icon_name="trash", on_click=self._tidy)
        row.addWidget(self.tidy)
        row.addStretch()
        card.body.addLayout(row)
        lay.addStretch()
        self._show_versions()

    def _show_versions(self) -> None:
        f = self.ctl.folders()
        self.versions.setText(T("vs_installed_versions", "Installed game versions: {list}",
                                list=", ".join(C.installed_versions(f)) or T("vs_none", "none")))
        self.tidy.setEnabled(bool(self._spare()))

    def _spare(self) -> list[Path]:
        """What could go: versions nothing is set to, and half-finished downloads."""
        f = self.ctl.folders()
        left = list(f.downloads.iterdir()) if f.downloads.is_dir() else []
        return [f.versions / v for v in C.unused_versions(f)] + left

    def _tidy(self) -> None:
        spare = self._spare()
        run_async(lambda: sum(dir_size(p) if p.is_dir() else p.stat().st_size for p in spare),
                  until=self, on_done=lambda size: self._tidy_these(spare, size))

    def _tidy_these(self, spare: list[Path], size: int) -> None:
        if not confirm(self, T("vs_tidy_title", "Free up {size}?", size=format_size(size)),
                       T("vs_tidy_text", "Game versions that no instance uses and leftover downloads are "
                         "deleted: {list}. Worlds, mods and settings are not touched.",
                         list=", ".join(p.name for p in spare)),
                       ok_text=T("vs_delete_ok", "Delete"), danger=True):
            return

        def delete() -> None:
            for path in spare:
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink(missing_ok=True)
        run_async(delete, until=self, on_done=lambda _: self._show_versions())
