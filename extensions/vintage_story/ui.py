"""Vintage Story windows: instances tab, new-instance dialog and instance editor."""

from __future__ import annotations

import re
import shutil
import threading
from pathlib import Path
from typing import Any, Callable

import shiboken6
from PySide6.QtCore import QObject, QPoint, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QFontMetrics, QPainter, QPen,
                           QPixmap)
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QProgressBar, QTabWidget, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from playrax.api import icons, run_async, theme, tr
from playrax.api.run import (Cancelled, Progress, dir_size, download, format_last_played,
                             format_playtime, format_size, version_key)
from playrax.api.ui import (Card, EmptyState, EnvTable, FlowLayout, FormRow,
                            IconButton, PlayraxDialog, Spinner, ToggleRow, alert,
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
        self.update_btn = button(T("vs_update_mods", "Check for updates"), icon_name="refresh",
                                 on_click=self._check_updates)
        bar.addWidget(self.update_btn)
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
        """Every mod is a zip that has to be opened to know its name, so not on this thread."""
        run_async(C.describe_mods, self.inst, until=self, on_done=self._show_mods,
                  on_error=lambda exc: self.mod_count.setText(str(exc)))

    def _show_mods(self, mods: list[tuple[Path, str, str]]) -> None:
        self.mods.blockSignals(True)
        self.mods.clear()
        for path, name, version in mods:
            it = QTreeWidgetItem([name, version, path.name.removesuffix(C.OFF)])
            it.setData(0, ROLE, str(path))
            it.setCheckState(0, Qt.CheckState.Unchecked if path.name.endswith(C.OFF) else Qt.CheckState.Checked)
            self.mods.addTopLevelItem(it)
        self.mods.blockSignals(False)
        self.remove_btn.setEnabled(False)
        self.update_btn.setEnabled(bool(mods))
        self.mod_count.setText(T("vs_mod_count", "{n} mods", n=len(mods)))

    def _check_updates(self) -> None:
        self.update_btn.setEnabled(False)
        self.mod_count.setText(T("vs_checking", "Checking for updates…"))

        def failed(exc) -> None:
            self.update_btn.setEnabled(True)
            self.mod_count.setText(str(exc))

        run_async(C.mod_updates, self.inst, until=self, on_done=self._offer_updates, on_error=failed)

    def _offer_updates(self, updates: list[dict]) -> None:
        self.update_btn.setEnabled(True)
        if not updates:
            self.mod_count.setText(T("vs_up_to_date", "Every mod is up to date"))
            return
        self.mod_count.setText("")
        what = "\n".join(f"{u['name']}   {u['version']} → {u['release'].get('modversion')}" for u in updates)
        if not confirm(self, T("vs_updates", "{n} updates", n=len(updates)), what,
                       ok_text=T("vs_update_all", "Update all")):
            return

        def job(progress):
            for u in updates:
                C.install_mod(self.inst, u["mod"], u["release"], progress)
            return C.install_needed(self.inst, progress)

        ok, result = run_with_progress(self, T("vs_updating", "Updating mods"), job)
        if ok and result[1]:
            alert(self, T("vs_updating", "Updating mods"), "\n".join(result[1]), kind="warning")
        self._fill_mods()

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
                C.remove_mod(self.inst, Path(it.data(0, ROLE)))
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
