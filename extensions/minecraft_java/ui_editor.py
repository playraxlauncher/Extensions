"""Instance editor: version & loader, content, worlds, servers, notes, logs and settings."""

from __future__ import annotations

import gzip
import os
import shutil
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QScrollArea, QSpinBox, QStackedWidget, QVBoxLayout,
                               QWidget)

from playrax.api import run_async
from playrax.api.run import format_playtime
from playrax.api import ui as theme
from playrax.api.ui import EnvTable
from playrax.api.ui import (Card, FormRow, IconButton, NavList, NavPanel, PlayraxDialog, Spinner, ToggleRow,
                                alert, button, confirm, label, section_label)

from . import content as C, install as I, java as J, loaders as LD, versions as V
from .instances import GLOBAL_DEFAULTS, Instance
from . import icons as mc_icons
from .ui_common import T, run_with_progress
from .ui_content import ContentPage, PageBase, ScreenshotsPage, ServersPage, WorldsPage, _open

PAGES = (("version", "cube", "Version & loader"), ("mods", "puzzle", "Mods"),
         ("resourcepacks", "palette", "Resource packs"), ("shaderpacks", "bolt", "Shader packs"),
         ("worlds", "globe", "Worlds"), ("servers", "link", "Servers"), ("screenshots", "image", "Screenshots"),
         ("notes", "pencil", "Notes"), ("logs", "logs", "Logs"), ("settings", "sliders", "Settings"))


def _scroll(w: QWidget) -> QScrollArea:
    s = QScrollArea()
    s.setWidgetResizable(True)
    s.setFrameShape(QFrame.Shape.NoFrame)
    s.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    s.setWidget(w)
    return s


class InstanceEditor(PlayraxDialog):
    _open: dict[str, "InstanceEditor"] = {}

    @classmethod
    def open(cls, ctl, inst: Instance, parent, page: str = "") -> None:
        existing = cls._open.get(inst.id)
        if existing is not None:
            existing.go(page)
            existing.raise_()
            existing.activateWindow()
            return
        dlg = cls(ctl, inst, parent)
        cls._open[inst.id] = dlg
        dlg.go(page)
        dlg.setModal(False)
        dlg.finished.connect(lambda _: cls._open.pop(inst.id, None))
        dlg.finished.connect(lambda _: ctl.changed())
        dlg.show()

    def __init__(self, ctl, inst: Instance, parent=None):
        super().__init__(inst.name, parent, size=(1100, 740), subtitle=inst.describe())
        self.ctl, self.inst = ctl, inst
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.body.setContentsMargins(0, 0, 0, 0)
        play = button(T("mc_menu_play", "Play"), "primary", icon_name="play", on_click=self._play)
        self.header_extra.addWidget(play)
        folder = IconButton("folder", T("mc_menu_folder", "Open folder"), 32)
        folder.clicked.connect(lambda: _open(inst.dir))
        self.header_extra.addWidget(folder)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.nav = NavList()
        self.stack = QStackedWidget()
        self._built: dict[int, bool] = {}
        for key, icon, title in PAGES:
            self.nav.add_page(key, T(f"mc_page_{key}", title), icon)
            self.stack.addWidget(QWidget())
        self.nav.currentRowChanged.connect(self._show)
        row.addWidget(NavPanel(self.nav, 210))
        row.addWidget(self.stack, 1)
        self.body.addLayout(row)
        self.add_footer_button(T("mc_close", "Close"), "primary", on_click=self.accept)

    def go(self, page: str) -> None:
        keys = [p[0] for p in PAGES]
        self.nav.setCurrentRow(keys.index(page) if page in keys else max(0, self.nav.currentRow()))

    def _show(self, row: int) -> None:
        if row < 0:
            return
        if not self._built.get(row):
            key = PAGES[row][0]
            factories = {
                "version": lambda: _scroll(VersionPage(self)),
                "mods": lambda: ContentPage(self.ctl, self.inst, C.KINDS["mod"]),
                "resourcepacks": lambda: ContentPage(self.ctl, self.inst, C.KINDS["resourcepack"]),
                "shaderpacks": lambda: ContentPage(self.ctl, self.inst, C.KINDS["shader"]),
                "worlds": lambda: WorldsPage(self.ctl, self.inst),
                "servers": lambda: ServersPage(self.ctl, self.inst),
                "screenshots": lambda: ScreenshotsPage(self.ctl, self.inst),
                "notes": lambda: NotesPage(self.inst),
                "logs": lambda: LogsPage(self.inst),
                "settings": lambda: _scroll(SettingsPage(self.ctl, self.inst)),
            }
            try:
                page = factories[key]()
            except Exception as exc:
                page = QWidget()
                QVBoxLayout(page).addWidget(label(str(exc), "error", wrap=True))
            old = self.stack.widget(row)
            self.stack.insertWidget(row, page)
            self.stack.removeWidget(old)
            old.deleteLater()
            self._built[row] = True
        self.stack.setCurrentIndex(row)

    def _play(self) -> None:
        game = self.ctl.game_for(self.inst)
        if game is None:
            return
        if game.entry.get("key") == "minecraft_java":
            self.ctl.select(self.inst)
        win = self.ctl.api.main_window
        if win is not None and not self.ctl.api.is_running(game):
            win.play_or_stop(game)

    def refresh_header(self) -> None:
        self.inst.reload()
        self.title_label.setText(self.inst.name)
        self.set_subtitle(self.inst.describe())


# ── version & loader ─────────────────────────────────────────────────────────
class VersionPage(PageBase):
    def __init__(self, editor: InstanceEditor):
        super().__init__(T("mc_page_version", "Version & loader"))
        self.editor, self.ctl, self.inst = editor, editor.ctl, editor.inst
        self._token = 0

        card = Card()
        self.lay.addWidget(card)
        head = QHBoxLayout()
        self._badge = QLabel()
        self._badge.setFixedSize(48, 48)
        self._badge.setCursor(Qt.CursorShape.PointingHandCursor)
        self._badge.setToolTip(T("mc_choose_icon", "Choose icon…"))
        self._badge.mouseReleaseEvent = lambda _e: self._choose_icon()
        head.addWidget(self._badge)
        col = QVBoxLayout()
        self.cur_title = label("", size=12, bold=True)
        self.cur_detail = label("", "muted", wrap=True, size=8.5)
        col.addWidget(self.cur_title)
        col.addWidget(self.cur_detail)
        head.addLayout(col, 1)
        head.addWidget(button(T("mc_menu_repair", "Verify and repair files"), icon_name="refresh",
                              on_click=self._repair))
        card.body.addLayout(head)

        self.lay.addWidget(section_label(T("mc_change_version", "Change version")))
        card2 = Card()
        self.lay.addWidget(card2)
        self.mc_combo = QComboBox()
        self.mc_combo.setMinimumWidth(220)
        self.mc_snap = QCheckBox(T("mc_add_snapshots", "Snapshots"))
        self.mc_old = QCheckBox(T("mc_add_old", "Beta and alpha"))
        mc_row = QWidget()
        mrl = QHBoxLayout(mc_row)
        mrl.setContentsMargins(0, 0, 0, 0)
        mrl.addWidget(self.mc_combo, 1)
        mrl.addWidget(self.mc_snap)
        mrl.addWidget(self.mc_old)
        card2.add(FormRow(T("mc_add_version", "Minecraft version"), mc_row, control_stretch=2))
        self.loader_combo = QComboBox()
        for key in LD.LOADERS:
            self.loader_combo.addItem(QIcon(mc_icons.pixmap(mc_icons.loader_icon_name(key), 18)),
                                      V.LOADER_NAMES[key], key)
        card2.add(FormRow(T("mc_add_loader", "Mod loader"), self.loader_combo, control_stretch=2))
        lv = QWidget()
        lvl = QHBoxLayout(lv)
        lvl.setContentsMargins(0, 0, 0, 0)
        self.lv_combo = QComboBox()
        lvl.addWidget(self.lv_combo, 1)
        self.lv_spin = Spinner(18)
        self.lv_spin.hide()
        lvl.addWidget(self.lv_spin)
        card2.add(FormRow(T("mc_add_loader_version", "Loader version"), lv, control_stretch=2))
        apply_row = QHBoxLayout()
        self.warn = label(T("mc_change_warn", "Mods and worlds are kept. Mods made for another version or loader "
                            "won't load – update them in the Mods page. Back up worlds before a big version jump."),
                          "muted", wrap=True, size=8.5)
        apply_row.addWidget(self.warn, 1)
        self.apply_btn = button(T("mc_apply", "Apply"), "primary", on_click=self._apply)
        apply_row.addWidget(self.apply_btn)
        card2.body.addLayout(apply_row)

        self.lay.addWidget(section_label("Java"))
        card3 = Card()
        self.lay.addWidget(card3)
        self.java_info = label(T("mc_loading", "Loading…"), wrap=True)
        card3.add(self.java_info)
        self.lay.addStretch()

        self._versions: list[dict] = []
        for cb in (self.mc_snap, self.mc_old):
            cb.toggled.connect(self._fill_mc)
        self.mc_combo.currentIndexChanged.connect(self._load_loader_versions)
        self.loader_combo.currentIndexChanged.connect(self._load_loader_versions)
        self._update_current()
        run_async(lambda: V.list_versions(("release", "snapshot", "experimental", "beta", "alpha")),
                  on_done=self._got_versions, on_error=lambda e: self._got_versions([]))

    def _choose_icon(self) -> None:
        from .ui_icon import choose_icon
        if choose_icon(self.inst, self.window()):
            self._badge.setPixmap(mc_icons.instance_icon(self.inst, 48))
            self.editor.ctl.changed()

    def _update_current(self) -> None:
        inst = self.inst
        loader, lv = inst.loader
        self._badge.setPixmap(mc_icons.instance_icon(inst, 48))
        self.cur_title.setText(f"Minecraft {inst.mc_version}" + (f" · {V.LOADER_NAMES[loader]} {lv}"
                                                                if loader != "none" else ""))
        backup = inst.config.get("forge_version_backup") or inst.config.get("loaderBackup")
        detail = T("mc_version_id", "Version id: {vid}", vid=inst.version)
        if backup:
            detail += "\n" + T("mc_loader_backup", "A disabled loader is remembered: {vid} – pick it again "
                               "below to restore it.", vid=backup)
        self.cur_detail.setText(detail)

        def java_text():
            merged = V.resolve(inst.version)
            major = V.java_major(merged)
            custom = inst.config.get("javaExecutable") if inst.config.get("overrideJava") else ""
            chosen = J.probe(custom) if custom else J.pick(major, exact_only=bool(
                self.ctl.settings.get("autoDownloadJava", True)))
            return major, custom, chosen

        def done(res):
            major, custom, chosen = res
            if custom:
                txt = T("mc_java_custom", "Needs Java {major}. Using the Java set in Settings: {path}",
                        major=major, path=custom) if chosen else \
                    T("mc_java_custom_bad", "The Java set in Settings doesn't work: {path}", path=custom)
            elif chosen:
                txt = T("mc_java_auto", "Needs Java {major} – will use {label}", major=major, label=chosen.label)
            else:
                txt = T("mc_java_download", "Needs Java {major}, which isn't installed – Mojang's Java {major} "
                        "will be downloaded automatically on first launch.", major=major) \
                    if self.ctl.settings.get("autoDownloadJava", True) else \
                    T("mc_java_missing", "Needs Java {major}, which isn't installed. Install it with your package "
                      "manager or enable automatic Java downloads in Settings → Minecraft.", major=major)
            self.java_info.setText(txt)

        run_async(java_text, on_done=done, on_error=lambda e: self.java_info.setText(str(e)))

    def _got_versions(self, versions: list[dict]) -> None:
        self._versions = versions
        mc = self.inst.mc_version
        kind = next((V.kind_of(v) for v in versions if v["id"] == mc), "release")
        self.mc_snap.setChecked(kind in ("snapshot", "experimental"))
        self.mc_old.setChecked(kind in ("beta", "alpha"))
        self._fill_mc()
        self.loader_combo.blockSignals(True)
        self.loader_combo.setCurrentIndex(max(0, self.loader_combo.findData(self.inst.loader[0])))
        self.loader_combo.blockSignals(False)
        self._load_loader_versions()

    def _fill_mc(self) -> None:
        kinds = {"release"}
        if self.mc_snap.isChecked():
            kinds |= {"snapshot", "experimental"}
        if self.mc_old.isChecked():
            kinds |= {"beta", "alpha"}
        current = self.mc_combo.currentData() or self.inst.mc_version
        self.mc_combo.blockSignals(True)
        self.mc_combo.clear()
        ids = [v["id"] for v in self._versions if V.kind_of(v) in kinds]
        if current and current not in ids:
            ids.insert(0, current)
        for vid in ids:
            self.mc_combo.addItem(vid, vid)
        self.mc_combo.setCurrentIndex(max(0, self.mc_combo.findData(current)))
        self.mc_combo.blockSignals(False)
        self._load_loader_versions()

    def _load_loader_versions(self) -> None:
        loader, mc = self.loader_combo.currentData(), self.mc_combo.currentData()
        self.lv_combo.clear()
        if loader == "none" or not mc:
            self.lv_combo.setEnabled(False)
            self.lv_spin.hide()
            return
        self._token += 1
        token = self._token
        self.lv_combo.setEnabled(False)
        self.lv_spin.show()
        current_loader, current_lv = self.inst.loader

        def done(items):
            if token != self._token:
                return
            self.lv_spin.hide()
            for i, v in enumerate(items):
                self.lv_combo.addItem(v + (T("mc_add_recommended", "  (recommended)") if i == 0 else ""), v)
            if loader == current_loader and mc == self.inst.mc_version:
                idx = self.lv_combo.findData(current_lv)
                if idx >= 0:
                    self.lv_combo.setCurrentIndex(idx)
            self.lv_combo.setEnabled(bool(items))

        run_async(LD.versions_for, loader, mc, on_done=done, on_error=lambda e: done([]))

    def _apply(self) -> None:
        mc, loader = self.mc_combo.currentData(), self.loader_combo.currentData()
        lv = self.lv_combo.currentData() or ""
        if not mc or (loader != "none" and not lv):
            return
        cur_loader, cur_lv = self.inst.loader
        if mc == self.inst.mc_version and loader == cur_loader and (loader == "none" or lv == cur_lv):
            return
        if mc != self.inst.mc_version and not confirm(
                self, T("mc_change_confirm", "Switch to Minecraft {mc}?", mc=mc),
                T("mc_change_confirm_text", "Opening worlds in an older version than they were last played in "
                  "can break them. Consider backing up worlds first (Worlds → Back up)."),
                ok_text=T("mc_apply", "Apply")):
            return
        settings = dict(self.ctl.settings)
        old_version = self.inst.version

        def job(progress):
            V.ensure_vanilla_json(mc)
            java_path = None
            if loader in ("forge", "neoforge"):
                merged = V.resolve(mc)
                java_path = J.ensure(V.java_major(merged), V.java_component(merged), progress,
                                     allow_download=bool(settings.get("autoDownloadJava", True))).path
            vid = LD.install(loader, mc, lv, progress, java_path)
            I.install_version(vid, progress, workers=int(settings.get("downloadWorkers") or 8))
            return vid

        ok, vid = run_with_progress(self.window(), T("mc_installing_version", "Installing…"), job)
        if ok and vid:
            if loader == "none" and cur_loader != "none":
                self.inst.set("loaderBackup", old_version, save=False)
            elif loader != "none":
                self.inst.config.pop("forge_version_backup", None)
                self.inst.config.pop("loaderBackup", None)
            self.inst.set("version", vid)
            self.editor.refresh_header()
            self._update_current()
            self.ctl.changed()

    def _repair(self) -> None:
        workers = int(self.ctl.settings.get("downloadWorkers") or 8)
        ok, _ = run_with_progress(self.window(), T("mc_repairing", "Verifying {name}…", name=self.inst.name),
                                  lambda progress: I.install_version(self.inst.version, progress, workers=workers,
                                                                     verify=True))
        if ok:
            alert(self, T("mc_repaired_title", "All good"),
                  T("mc_repaired", "{name}: all game files are OK.", name=self.inst.name))


# ── notes & logs ─────────────────────────────────────────────────────────────
class NotesPage(PageBase):
    def __init__(self, inst: Instance):
        super().__init__(T("mc_page_notes", "Notes"), T("mc_notes_sub", "Anything you want to remember about "
                                                        "this instance. Saved automatically."))
        self.inst = inst
        self.edit = QPlainTextEdit()
        try:
            self.edit.setPlainText(inst.notes_file.read_text(encoding="utf-8"))
        except OSError:
            pass
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(600)
        self._timer.timeout.connect(self._save)
        self.edit.textChanged.connect(self._timer.start)
        self.lay.addWidget(self.edit, 1)

    def _save(self) -> None:
        try:
            self.inst.notes_file.write_text(self.edit.toPlainText(), encoding="utf-8")
        except OSError:
            pass

    def hideEvent(self, e):
        if self._timer.isActive():
            self._timer.stop()
            self._save()
        super().hideEvent(e)


class LogsPage(PageBase):
    def __init__(self, inst: Instance):
        super().__init__(T("mc_page_logs", "Logs"), T("mc_logs_sub", "Minecraft's own logs and crash reports. "
                                                      "Live output of a running game is in Playrax's console."))
        self.inst = inst
        bar = self.toolbar()
        self.combo = QComboBox()
        self.combo.currentIndexChanged.connect(self._load)
        bar.addWidget(self.combo, 1)
        bar.addWidget(button(T("mc_refresh", "Refresh"), icon_name="refresh", on_click=self._fill))
        bar.addWidget(button(T("mc_copy", "Copy"), icon_name="copy",
                             on_click=lambda: QApplication.clipboard().setText(self.text.toPlainText())))
        folder = IconButton("folder", T("mc_open_folder", "Open folder"), 34)
        folder.clicked.connect(lambda: _open(inst.game_dir / "logs"))
        bar.addWidget(folder)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setFont(theme.font(9, mono=True))
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.lay.addWidget(self.text, 1)
        self._fill()

    def _fill(self) -> None:
        d = self.inst.game_dir
        files = []
        for folder in (d / "crash-reports", d / "logs"):
            if folder.is_dir():
                files += [p for p in folder.iterdir() if p.is_file() and p.suffix in (".txt", ".log", ".gz")]
        files.sort(key=lambda p: -p.stat().st_mtime)
        self.combo.blockSignals(True)
        self.combo.clear()
        for p in files[:200]:
            prefix = "💥 " if p.parent.name == "crash-reports" else ""
            self.combo.addItem(f"{prefix}{p.parent.name}/{p.name}", str(p))
        self.combo.blockSignals(False)
        if files:
            latest = d / "logs" / "latest.log"
            idx = self.combo.findData(str(latest))
            self.combo.setCurrentIndex(idx if idx >= 0 and files[0].parent.name != "crash-reports" else 0)
            self._load()
        else:
            self.text.setPlainText(T("mc_no_logs", "No logs yet – start the instance once."))

    def _load(self) -> None:
        path = Path(self.combo.currentData() or "")
        if not path.is_file():
            return
        try:
            raw = gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()
            text = raw.decode("utf-8", "replace")
        except OSError as exc:
            text = str(exc)
        lines = text.splitlines()
        if len(lines) > 20000:
            lines = lines[-20000:]
        self.text.setPlainText("\n".join(lines))
        self.text.moveCursor(self.text.textCursor().MoveOperation.End)


# ── per-instance settings ────────────────────────────────────────────────────
class SettingsPage(PageBase):
    def __init__(self, ctl, inst: Instance):
        super().__init__(T("mc_page_settings", "Settings"),
                         T("mc_settings_sub", "Each group uses the defaults from Settings → Minecraft unless "
                           "you switch on “Override”. Changes apply the next time the game starts."))
        self.ctl, self.inst = ctl, inst
        cfg = inst.config
        g = ctl.settings

        # account
        card = self._section(T("mc_account", "Account"))
        name = QLineEdit(cfg.get("username", "") if cfg.get("overrideUsername") else "")
        name.setPlaceholderText(T("mc_player_default", "Default: {name}", name=g.get("username", "Player")))
        name.setMaxLength(16)
        name.textChanged.connect(lambda v: (inst.set("username", v.strip() or None, save=False),
                                            inst.set("overrideUsername", bool(v.strip()) or None)))
        card.add(FormRow(T("mc_player_name", "Player name"), name,
                         T("mc_player_hint", "Offline account – works in singleplayer, LAN and offline-mode "
                           "servers."), control_stretch=1))

        # java
        card, box = self._override(T("mc_java", "Java"), "overrideJava")
        java = QComboBox()
        java.setEditable(True)
        java.setMinimumWidth(360)
        java.addItem(T("mc_java_pick", "Detecting…"), "")
        java.setCurrentText(cfg.get("javaExecutable", ""))

        def fill_java(found):
            current = cfg.get("javaExecutable", "")
            java.blockSignals(True)
            java.clear()
            java.addItem(T("mc_java_automatic", "Automatic (best match for the game version)"), "")
            for j in found:
                java.addItem(j.label, j.path)
            idx = java.findData(current or "")
            if idx >= 0:
                java.setCurrentIndex(idx)
            else:
                java.setEditText(current)
            java.blockSignals(False)

        def java_changed():
            idx = java.findText(java.currentText())
            value = java.itemData(idx) if idx >= 0 else java.currentText().strip()
            inst.set("javaExecutable", value or None)

        run_async(J.detect, on_done=fill_java)
        java.activated.connect(lambda _: java_changed())
        java.lineEdit().editingFinished.connect(java_changed)
        box.addWidget(FormRow(T("mc_java_path", "Java executable"), java, control_stretch=1))
        browse = button(T("mc_browse", "Browse…"), icon_name="folder")

        def pick_java():
            path, _ = QFileDialog.getOpenFileName(self, "Java", "/usr/lib/jvm")
            if path:
                java.setEditText(path)
                inst.set("javaExecutable", path)
        browse.clicked.connect(pick_java)
        box.addWidget(browse, 0, Qt.AlignmentFlag.AlignRight)

        # memory
        total = _total_ram_mib()
        card, box = self._override(T("mc_memory", "Memory"), "overrideMemory")
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        mn, mx = self._spin(inst.setting("minMemory", g), 256, max(1024, total), 256, " MiB"), \
            self._spin(inst.setting("maxMemory", g), 512, max(1024, total), 512, " MiB")
        mn.valueChanged.connect(lambda v: inst.set("minMemory", v))
        mx.valueChanged.connect(lambda v: inst.set("maxMemory", v))
        rl.addWidget(label(T("mc_min", "Minimum")))
        rl.addWidget(mn)
        rl.addSpacing(12)
        rl.addWidget(label(T("mc_max", "Maximum")))
        rl.addWidget(mx)
        rl.addStretch()
        box.addWidget(row)
        box.addWidget(label(T("mc_memory_hint", "Your PC has {ram} GiB. 4–6 GiB is plenty for vanilla and light "
                              "modpacks, 6–10 GiB for big ones. Never give more than about half your RAM.",
                              ram=round(total / 1024)), "muted", wrap=True, size=8.5))

        # arguments
        card, box = self._override(T("mc_arguments", "Arguments"), "overrideJvmArgs")
        jvm = QLineEdit(inst.config.get("jvmArgs", ""))
        jvm.setPlaceholderText("-XX:+UseZGC -XX:+ZGenerational")
        jvm.editingFinished.connect(lambda: inst.set("jvmArgs", jvm.text().strip() or None))
        box.addWidget(FormRow(T("mc_jvm_args", "Extra JVM arguments"), jvm, control_stretch=1))
        game_args = QLineEdit(inst.config.get("additionalArgs", ""))
        game_args.setPlaceholderText("--quickPlaySingleplayer \"My World\"")
        game_args.editingFinished.connect(lambda: inst.set("additionalArgs", game_args.text().strip() or None))
        box.addWidget(FormRow(T("mc_game_args", "Extra game arguments"), game_args, control_stretch=1))

        # window
        card, box = self._override(T("mc_window", "Window"), "overrideWindow")
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        w = self._spin(cfg.get("windowWidth", 0) or 0, 0, 7680, 10, " px")
        h = self._spin(cfg.get("windowHeight", 0) or 0, 0, 4320, 10, " px")
        w.setSpecialValueText(T("mc_default", "Default"))
        h.setSpecialValueText(T("mc_default", "Default"))
        w.valueChanged.connect(lambda v: inst.set("windowWidth", v or None))
        h.valueChanged.connect(lambda v: inst.set("windowHeight", v or None))
        rl.addWidget(label(T("mc_width", "Width")))
        rl.addWidget(w)
        rl.addSpacing(12)
        rl.addWidget(label(T("mc_height", "Height")))
        rl.addWidget(h)
        rl.addStretch()
        box.addWidget(row)
        self._toggle(box, T("mc_fullscreen", "Start in fullscreen"), "launchMaximised")

        # performance
        card, box = self._override(T("mc_performance", "Performance"), "overridePerformance")
        self._toggle(box, T("mc_gamemode", "Feral GameMode"), "enableGameMode",
                     T("mc_gamemode_hint", "Asks the system for more CPU performance while playing "
                       "(needs gamemode installed)." if shutil.which("gamemoderun") else
                       "gamemode is not installed on this system."))
        self._toggle(box, T("mc_mangohud", "MangoHud overlay"), "enableMangoHud",
                     T("mc_mangohud_hint", "FPS and frame-time overlay (needs mangohud)."))
        self._toggle(box, T("mc_zink", "Zink (OpenGL on Vulkan)"), "useZink",
                     T("mc_zink_hint", "Can help on some AMD/Intel setups; usually slower on NVIDIA."))
        self._toggle(box, T("mc_dgpu", "Use the dedicated GPU"), "useDiscreteGpu",
                     T("mc_dgpu_hint", "For laptops with hybrid graphics (PRIME)."))

        # commands
        card, box = self._override(T("mc_commands", "Custom commands"), "overrideCommands")
        for key, text, ph in (("preLaunchCommand", T("mc_pre_launch", "Before launch"), "notify-send 'Starting'"),
                              ("wrapperCommand", T("mc_wrapper", "Wrapper"), "gamescope -f --"),
                              ("postExitCommand", T("mc_post_exit", "After exit"), "")):
            edit = QLineEdit(cfg.get(key, ""))
            edit.setPlaceholderText(ph)
            edit.editingFinished.connect(lambda k=key, e=edit: inst.set(k, e.text().strip() or None))
            box.addWidget(FormRow(text, edit, control_stretch=1))
        box.addWidget(label(T("mc_commands_hint", "Available variables: $INST_NAME, $INST_ID, $INST_DIR, "
                              "$INST_MC_DIR, $INST_JAVA, $INST_JAVA_ARGS. A failing pre-launch command cancels "
                              "the launch."), "muted", wrap=True, size=8.5))

        # environment
        card = self._section(T("mc_env", "Environment variables"))
        env = EnvTable(cfg.get("envVars") or {})
        env.table.itemChanged.connect(lambda _: inst.set("envVars", env.value() or None))
        env.table.model().rowsRemoved.connect(lambda *_: inst.set("envVars", env.value() or None))
        card.add(env)

        # workarounds
        card = self._section(T("mc_workarounds", "Workarounds"))
        wl = ToggleRow(T("mc_x11", "Run through XWayland"),
                       T("mc_x11_hint", "Recommended on Wayland: Minecraft's native Wayland support still has "
                         "cursor and window glitches."), bool(inst.setting("waylandX11Compat", g)))
        wl.toggled.connect(lambda v: inst.set("waylandX11Compat", bool(v)))
        card.add(wl)
        native_row = ToggleRow(T("mc_native_libs", "Use system GLFW / OpenAL"),
                               T("mc_native_hint", "Replace Minecraft's bundled libraries with the system ones."),
                               bool(cfg.get("overrideNativeLibs")))
        card.add(native_row)
        glfw = QLineEdit(cfg.get("systemGlfwPath", "") or "")
        glfw.setPlaceholderText("/usr/lib/libglfw.so.3")
        openal = QLineEdit(cfg.get("systemOpenAlPath", "") or "")
        openal.setPlaceholderText("/usr/lib/libopenal.so.1")

        def native_changed(v):
            inst.set("overrideNativeLibs", bool(v))
            inst.set("useSystemGlfw", bool(v and glfw.text().strip()) or None)
            inst.set("useSystemOpenAL", bool(v and openal.text().strip()) or None)
            glfw.setEnabled(v)
            openal.setEnabled(v)
        native_row.toggled.connect(native_changed)
        glfw.editingFinished.connect(lambda: (inst.set("systemGlfwPath", glfw.text().strip() or None),
                                              native_changed(native_row.isChecked())))
        openal.editingFinished.connect(lambda: (inst.set("systemOpenAlPath", openal.text().strip() or None),
                                                native_changed(native_row.isChecked())))
        glfw.setEnabled(native_row.isChecked())
        openal.setEnabled(native_row.isChecked())
        card.add(FormRow("GLFW", glfw, control_stretch=1))
        card.add(FormRow("OpenAL", openal, control_stretch=1))
        gl = ToggleRow(T("mc_force_gl", "Override the reported OpenGL version"),
                       T("mc_force_gl_hint", "Mesa only (MESA_GL_VERSION_OVERRIDE), for old drivers."),
                       bool(cfg.get("forceGLVersion")))
        gl_ver = QLineEdit(cfg.get("glVersionString", "") or "")
        gl_ver.setPlaceholderText("4.6")
        gl.toggled.connect(lambda v: inst.set("forceGLVersion", bool(v) or None))
        gl_ver.editingFinished.connect(lambda: inst.set("glVersionString", gl_ver.text().strip() or None))
        card.add(gl)
        card.add(FormRow(T("mc_gl_version", "OpenGL version"), gl_ver))
        for key, text, hint in (("useCpuRenderer", T("mc_cpu_render", "Software rendering"),
                                 T("mc_cpu_render_hint", "Very slow – only to test driver problems.")),
                                ("setLdLibPath", T("mc_ld_path", "Add natives to LD_LIBRARY_PATH"),
                                 T("mc_ld_path_hint", "For mods that load native libraries themselves."))):
            row_t = ToggleRow(text, hint, bool(cfg.get(key)))
            row_t.toggled.connect(lambda v, k=key: inst.set(k, bool(v) or None))
            card.add(row_t)

        # play time & icon
        card = self._section(T("mc_misc", "Other"))
        rec = ToggleRow(T("mc_record_time", "Record play time for this instance"),
                        T("mc_total_time", "Total so far: {time}", time=format_playtime(inst.total_seconds / 60)),
                        bool(cfg.get("recordGameTime", True)))
        rec.toggled.connect(lambda v: inst.set("recordGameTime", bool(v)))
        card.add(rec)
        icon_row = QWidget()
        irl = QHBoxLayout(icon_row)
        irl.setContentsMargins(0, 0, 0, 0)
        irl.setSpacing(10)
        self.icon_preview = QLabel()
        self.icon_preview.setFixedSize(36, 36)
        self.icon_preview.setPixmap(mc_icons.instance_icon(inst, 36))
        irl.addWidget(self.icon_preview)
        irl.addWidget(button(T("mc_choose_icon", "Choose icon…"), icon_name="image", on_click=self._choose_icon))
        irl.addStretch()
        card.add(FormRow(T("mc_icon", "Instance icon"), icon_row))
        self.lay.addStretch()

    # helpers
    def _section(self, title: str) -> Card:
        self.lay.addWidget(section_label(title))
        card = Card()
        self.lay.addWidget(card)
        return card

    def _override(self, title: str, flag: str) -> tuple[Card, QVBoxLayout]:
        card = self._section(title)
        toggle = ToggleRow(T("mc_override", "Override the global settings"), "", bool(self.inst.config.get(flag)))
        card.add(toggle)
        box_w = QWidget()
        box = QVBoxLayout(box_w)
        box.setContentsMargins(0, 4, 0, 0)
        box.setSpacing(8)
        card.add(box_w)
        box_w.setEnabled(toggle.isChecked())

        def changed(v):
            self.inst.set(flag, bool(v) or None)
            box_w.setEnabled(bool(v))
        toggle.toggled.connect(changed)
        return card, box

    def _toggle(self, box: QVBoxLayout, text: str, key: str, hint: str = "") -> None:
        row = ToggleRow(text, hint, bool(self.inst.config.get(key, GLOBAL_DEFAULTS.get(key, False))))
        row.toggled.connect(lambda v: self.inst.set(key, bool(v)))
        box.addWidget(row)

    @staticmethod
    def _spin(value: int, lo: int, hi: int, step: int, suffix: str) -> QSpinBox:
        s = QSpinBox()
        s.setRange(lo, hi)
        s.setSingleStep(step)
        s.setSuffix(suffix)
        s.setValue(int(value or 0))
        s.setMinimumWidth(130)
        return s

    def _choose_icon(self) -> None:
        from .ui_icon import choose_icon
        if choose_icon(self.inst, self.window()):
            self.icon_preview.setPixmap(mc_icons.instance_icon(self.inst, 36))
            self.ctl.changed()


def _total_ram_mib() -> int:
    try:
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / (1024 * 1024))
    except (ValueError, OSError):
        return 16384
