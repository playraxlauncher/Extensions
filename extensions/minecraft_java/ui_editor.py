"""Instance editor: version & loader, content, worlds, servers, notes, logs and settings."""

from __future__ import annotations

import functools
import shutil
from pathlib import Path

import shiboken6
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QCheckBox, QComboBox, QTextBrowser, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QScrollArea, QSpinBox, QStackedWidget, QVBoxLayout,
                               QWidget)

from playrax.api.ui import EnvTable
from playrax.api.ui import (Card, FormRow, IconButton, NavList, NavPanel, PlayraxDialog, Spinner, ToggleRow,
                                alert, button, confirm, label, section_label)

from . import content as C, install as I, java as J, loaders as LD, net, tasks, versions as V
from .instances import GLOBAL_DEFAULTS, Instance
from . import icons as mc_icons
from .ui_common import T, format_played, run_with_progress
from .ui_content import ContentPage, PageBase, ScreenshotsPage, ServersPage, WorldsPage, _open
from .ui_logs import LogsPage

PAGES = (("version", "cube", "Version & loader"), ("modpack", "download", "Modpack"), ("mods", "puzzle", "Mods"),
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
    def open(cls, ctl, inst: Instance, parent, page: str = "", *, log_file: Path | None = None) -> None:
        existing = cls._open.get(inst.id)
        if existing is not None and shiboken6.isValid(existing):
            existing._log_file = log_file
            existing.go(page)
            existing.raise_()
            existing.activateWindow()
            return
        dlg = cls(ctl, inst, parent)
        dlg._log_file = log_file
        cls._open[inst.id] = dlg
        dlg.go(page)
        dlg.setModal(False)
        dlg.finished.connect(lambda _: cls._open.pop(inst.id, None))
        dlg.finished.connect(lambda _: ctl.changed())
        dlg.show()

    def __init__(self, ctl, inst: Instance, parent=None):
        super().__init__(inst.name, parent, size=(1100, 740), subtitle=inst.describe())
        self.ctl, self.inst = ctl, inst
        self._log_file: Path | None = None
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
        self.pages = [p for p in PAGES if p[0] != "modpack" or inst.modpack]
        if inst.is_horizon:                      # which has no loader: that word is for the others
            self.pages[0] = ("version", "cube", "")
        for key, icon, title in self.pages:
            self.nav.add_page(key, T(f"mc_page_{key}", title) if title else T("mc_hz_page", "Version"), icon)
            self.stack.addWidget(QWidget())
        self.nav.currentRowChanged.connect(self._show)
        row.addWidget(NavPanel(self.nav, 210))
        row.addWidget(self.stack, 1)
        self.body.addLayout(row)
        self.add_footer_button(T("mc_close", "Close"), "primary", on_click=self.accept)

    def go(self, page: str) -> None:
        keys = [p[0] for p in self.pages]
        self.nav.setCurrentRow(keys.index(page) if page in keys else max(0, self.nav.currentRow()))

    def _show(self, row: int) -> None:
        if row < 0:
            return
        if not self._built.get(row):
            key = self.pages[row][0]
            factories = {
                "version": lambda: _scroll(BtaVersionPage(self) if self.inst.is_bta else VersionPage(self)),
                "modpack": lambda: _scroll(ModpackPage(self)),
                "mods": lambda: ContentPage(self.ctl, self.inst, C.kind_for(self.inst.loader[0], "mod")),
                "resourcepacks": lambda: ContentPage(self.ctl, self.inst, C.KINDS["resourcepack"]),
                "shaderpacks": lambda: ContentPage(self.ctl, self.inst, C.KINDS["shader"]),
                "worlds": lambda: WorldsPage(self.ctl, self.inst),
                "servers": lambda: ServersPage(self.ctl, self.inst),
                "screenshots": lambda: ScreenshotsPage(self.ctl, self.inst),
                "notes": lambda: NotesPage(self.inst),
                "logs": lambda: LogsPage(self.inst, self._log_file),
                "settings": lambda: _scroll(SettingsPage(self.ctl, self.inst)),
            }
            if self.inst.is_horizon:
                from . import horizon_mods as HM, ui_horizon as UH
                factories["version"] = lambda: _scroll(UH.HorizonVersionPage(self))
                factories.update({name: lambda k=kind: UH.HorizonContentPage(self.ctl, self.inst, HM.KINDS[k])
                                  for name, kind in (("mods", "mod"), ("resourcepacks", "resourcepack"),
                                                     ("shaderpacks", "shader"))})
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
        elif self.pages[row][0] == "logs" and self._log_file is not None:
            page = self.stack.widget(row)
            if isinstance(page, LogsPage):
                page.show_file(self._log_file)
        self._log_file = None
        self.stack.setCurrentIndex(row)

    def _play(self) -> None:
        self.ctl.play(self.inst)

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
        self.generation = QComboBox()
        self.generation.addItem(T("mc_ornithe_gen2", "Mappings generation 2 – current mods"), 2)
        self.generation.addItem(T("mc_ornithe_gen1", "Mappings generation 1 – older mods"), 1)
        self.generation.setCurrentIndex(max(0, self.generation.findData(self.inst.ornithe_generation)))
        self.generation.currentIndexChanged.connect(lambda _i: self._loader_selected())
        self.generation_row = FormRow(T("mc_ornithe_gen", "Ornithe mappings"), self.generation,
                                      T("mc_ornithe_gen_tip", "Ornithe mods are built for one generation of its "
                                        "mappings and do not load on the other."), control_stretch=2)
        card2.add(self.generation_row)
        self.support_note = label("", "muted", wrap=True, size=8.5)
        card2.add(self.support_note)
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
        self._supported: set[str] | None = None
        self._supported_token = 0

        self._versions: list[dict] = []
        for cb in (self.mc_snap, self.mc_old):
            cb.toggled.connect(self._fill_mc)
        self.mc_combo.currentIndexChanged.connect(self._load_loader_versions)
        self.loader_combo.currentIndexChanged.connect(self._loader_selected)
        self._update_current()
        tasks.run(self, V.list_versions, ("release", "snapshot", "experimental", "beta", "alpha"),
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
        auto = bool(self.ctl.settings.get("autoDownloadJava", True))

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

        tasks.run(self, _java_text, inst.version, inst.config.get("javaExecutable") if
                  inst.config.get("overrideJava") else "", auto, on_done=done,
                  on_error=lambda e: self.java_info.setText(str(e)))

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
        self._loader_selected()

    def _loader_selected(self) -> None:
        """Offer only the Minecraft versions the chosen loader exists for."""
        loader = self.loader_combo.currentData()
        self._supported_token += 1
        token = self._supported_token
        if loader in ("none", None):
            self._supported = None
            self.support_note.setText("")
            self._fill_mc()
            return
        self.support_note.setText(T("mc_add_checking_support", "Looking up which versions {loader} supports…",
                                    loader=V.LOADER_NAMES[loader]))
        tasks.run(self, LD.supported_versions, loader, self.generation.currentData() or 2,
                  on_done=lambda found: self._got_supported(token, loader, found),
                  on_error=lambda _e: self._got_supported(token, loader, None))

    def _got_supported(self, token: int, loader: str, found) -> None:
        if token != self._supported_token:
            return
        self._supported = found
        if found is None:
            self.support_note.setText("")
        else:
            n = sum(1 for v in self._versions if v["id"] in found)
            self.support_note.setText((T("mc_add_supported", "{n} versions have {loader}", n=n,
                                         loader=V.LOADER_NAMES[loader]) if n != 1 else
                                       T("mc_add_supported_one", "1 version has {loader}",
                                         loader=V.LOADER_NAMES[loader])) if n else
                                      T("mc_add_unsupported", "{loader} is not available for any version",
                                        loader=V.LOADER_NAMES[loader]))
        self._fill_mc()

    def _fill_mc(self) -> None:
        kinds = {"release"}
        if self.mc_snap.isChecked():
            kinds |= {"snapshot", "experimental"}
        if self.mc_old.isChecked():
            kinds |= {"beta", "alpha"}
        current = self.mc_combo.currentData() or self.inst.mc_version
        self.mc_combo.blockSignals(True)
        self.mc_combo.clear()
        supported = self._supported
        offered = [v for v in self._versions if supported is None or v["id"] in supported]
        if supported is not None and not any(V.kind_of(v) == "release" for v in offered):
            kinds |= {V.kind_of(v) for v in offered}
        ids = [v["id"] for v in offered if V.kind_of(v) in kinds]
        if current and current not in ids and (supported is None or current in supported):
            ids.insert(0, current)
        for vid in ids:
            self.mc_combo.addItem(vid, vid)
        self.mc_combo.setCurrentIndex(max(0, self.mc_combo.findData(current)))
        self.mc_combo.blockSignals(False)
        self.apply_btn.setEnabled(self.mc_combo.count() > 0)
        self._load_loader_versions()

    def _load_loader_versions(self) -> None:
        loader, mc = self.loader_combo.currentData(), self.mc_combo.currentData()
        self.generation_row.setVisible(loader == "ornithe")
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

        tasks.run(self, LD.versions_for, loader, mc, self.generation.currentData() or 2, on_done=done,
                  on_error=lambda e: done([]))

    def _apply(self) -> None:
        mc, loader = self.mc_combo.currentData(), self.loader_combo.currentData()
        lv = self.lv_combo.currentData() or ""
        if not mc or (loader != "none" and not lv):
            return
        cur_loader, cur_lv = self.inst.loader
        generation = self.generation.currentData() or 2
        if mc == self.inst.mc_version and loader == cur_loader and (loader == "none" or lv == cur_lv) and \
                (loader != "ornithe" or generation == self.inst.ornithe_generation):
            return
        if mc != self.inst.mc_version and not confirm(
                self, T("mc_change_confirm", "Switch to Minecraft {mc}?", mc=mc),
                T("mc_change_confirm_text", "Opening worlds in an older version than they were last played in "
                  "can break them. Consider backing up worlds first (Worlds → Back up)."),
                ok_text=T("mc_apply", "Apply")):
            return
        settings = dict(self.ctl.settings)
        old_version = self.inst.version
        ok, vid = run_with_progress(self.window(), T("mc_installing_version", "Installing…"),
                                    functools.partial(_change_version_job, mc, loader, lv, settings, generation))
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
                                  functools.partial(_repair_job, self.inst.version, workers))
        if ok:
            alert(self, T("mc_repaired_title", "All good"),
                  T("mc_repaired", "{name}: all game files are OK.", name=self.inst.name))


def _java_text(version: str, custom: str, auto: bool):
    try:
        merged = V.resolve(version)
    except (FileNotFoundError, net.DownloadError):
        # The loader's own files come with the first start. Which Java it will
        # want is the game's business, and that is known already.
        merged = V.resolve(V.base_version(version))
    major = V.java_major(merged)
    chosen = J.probe(custom) if custom else J.pick(major, exact_only=auto)
    return major, custom, chosen


def _change_version_job(mc: str, loader: str, lv: str, settings: dict, generation: int, progress):
    if loader != "ornithe":
        V.ensure_vanilla_json(mc)
    java_path = None
    if loader in ("forge", "neoforge"):
        merged = V.resolve(mc)
        java_path = J.ensure(V.java_major(merged), V.java_component(merged), progress,
                             allow_download=bool(settings.get("autoDownloadJava", True))).path
    vid = LD.install(loader, mc, lv, progress, java_path, generation=generation)
    I.install_version(vid, progress, workers=int(settings.get("downloadWorkers") or 8))
    return vid


def _repair_job(version: str, workers: int, progress) -> None:
    I.install_version(version, progress, workers=workers, verify=True)


def _bta_job(channel: str, version: str, babric: bool, mods_dir: Path, settings: dict, progress) -> str:
    from . import bta
    vid = bta.install_full(channel, version, babric, progress, mods_dir)
    I.install_version(vid, progress, workers=int(settings.get("downloadWorkers") or 8))
    return vid


def _modpack_check(instance_id: str):
    from . import instances as IM, modpacks
    inst = IM.get(instance_id)
    return modpacks.latest_for(inst) if inst is not None else None


# ── modpack ──────────────────────────────────────────────────────────────────
class ModpackCard(Card):
    """Which modpack an instance came from, and its update, right where its version is."""

    def __init__(self, editor: "InstanceEditor"):
        super().__init__()
        self.editor, self.ctl, self.inst = editor, editor.ctl, editor.inst
        pack = self.inst.modpack
        row = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addWidget(label(pack.get("name") or pack.get("title") or "?", size=11, bold=True))
        col.addWidget(label(T("mc_modpack_version", "Version {v}", v=pack.get("version_number") or
                              pack.get("version") or "?"), "muted", size=8.5))
        self.state = label("", "muted", wrap=True, size=8.5)
        col.addWidget(self.state)
        row.addLayout(col, 1)
        self.check_btn = button(T("mc_check_updates", "Check for updates"), icon_name="refresh", on_click=self._check)
        self.check_btn.setVisible(bool(pack.get("project_id")))
        row.addWidget(self.check_btn)
        self.update_btn = button(T("mc_update", "Update"), "primary", icon_name="download", on_click=self._update)
        self.update_btn.hide()
        row.addWidget(self.update_btn)
        if pack.get("slug") or pack.get("project_id"):
            page = IconButton("external", T("mc_open_page", "Modrinth page"), 32)
            page.clicked.connect(lambda: self.ctl.api.ui.open_url(
                f"https://modrinth.com/modpack/{pack.get('slug') or pack.get('project_id')}"))
            row.addWidget(page)
        self.body.addLayout(row)
        self._pending: dict | None = self.ctl.update_for(self.inst)
        self._show()

    def _show(self) -> None:
        if not self.inst.modpack.get("project_id"):
            self.state.setText(T("mc_modpack_file", "Installed from a file, so there is nothing to check for "
                                 "updates against."))
        elif self._pending:
            self.state.setText(T("mc_modpack_newer", "Version {v} is available.",
                                 v=self._pending.get("version_number", "")))
            self.update_btn.show()
        else:
            self.state.setText(T("mc_modpack_current", "Up to date as of the last check."))
            self.update_btn.hide()

    def _check(self) -> None:
        self.check_btn.setEnabled(False)
        self.state.setText(T("mc_updates_checking", "Checking Modrinth…"))
        tasks.run(self, _modpack_check, self.inst.id, on_done=self._checked,
                  on_error=lambda exc: (self.check_btn.setEnabled(True), self.state.setText(str(exc))))

    def _checked(self, newer) -> None:
        self.check_btn.setEnabled(True)
        if newer:
            self._pending = {"version_id": newer.get("id", ""), "version_number": newer.get("version_number", "")}
        else:
            self._pending = None
            self.ctl.forget_update(self.inst.id)
        self._show()

    def _update(self) -> None:
        if not self._pending or self.ctl.is_instance_running(self.inst):
            return
        from .ui_instances import _update_pack_job
        ok, number = run_with_progress(self.window(), T("mc_updating_pack", "Updating {name}…", name=self.inst.name),
                                       functools.partial(_update_pack_job, self.inst.id,
                                                         self._pending.get("version_id", ""),
                                                         dict(self.ctl.settings)))
        if ok:
            self.ctl.forget_update(self.inst.id)
            self.inst.reload()
            self.editor.refresh_header()
            self._pending = None
            self.state.setText(T("mc_updated_pack", "{name} is now on {v}", name=self.inst.name, v=number))
            self.update_btn.hide()
            self.ctl.changed()


class ModpackPage(PageBase):
    """The pack an instance was made from: its updates, every version of it, and how updates are looked for."""

    def __init__(self, editor: "InstanceEditor"):
        super().__init__(T("mc_page_modpack", "Modpack"),
                         T("mc_modpack_sub", "Updating keeps the mods you added, the mods you turned off and the "
                           "settings you changed; only what the pack itself put here is replaced."))
        self.editor, self.ctl, self.inst = editor, editor.ctl, editor.inst
        self.card = ModpackCard(editor)
        self.lay.addWidget(self.card)
        pack = self.inst.modpack
        if not pack.get("project_id"):
            self.lay.addStretch()
            return

        self.lay.addWidget(section_label(T("mc_modpack_versions", "Versions")))
        card = Card()
        self.lay.addWidget(card)
        row = QHBoxLayout()
        self.versions = QComboBox()
        self.versions.setMinimumWidth(320)
        self.versions.currentIndexChanged.connect(self._show_changelog)
        row.addWidget(self.versions, 1)
        self.spin = Spinner(18)
        row.addWidget(self.spin)
        self.install_btn = button(T("mc_modpack_install_version", "Install this version"), icon_name="download",
                                  on_click=self._install_selected)
        row.addWidget(self.install_btn)
        card.body.addLayout(row)
        self.changelog = QTextBrowser()
        self.changelog.setOpenExternalLinks(True)
        self.changelog.setMinimumHeight(220)
        card.add(self.changelog)

        self.lay.addWidget(section_label(T("mc_updates_section", "Updates")))
        card = Card()
        self.lay.addWidget(card)
        g, cfg, inst = self.ctl.settings, self.inst.config, self.inst
        check = QComboBox()
        for value, text in ((None, T("mc_updates_follow", "As in Settings → Minecraft ({state})",
                                     state=T("mc_on", "on") if g.get("checkModpackUpdates", True)
                                     else T("mc_off", "off"))),
                            (True, T("mc_updates_always", "Always check")),
                            (False, T("mc_updates_never", "Never check"))):
            check.addItem(text, value)
        check.setCurrentIndex({None: 0, True: 1, False: 2}.get(cfg.get("checkUpdates"), 0))
        check.currentIndexChanged.connect(lambda _i: inst.set("checkUpdates", check.currentData()))
        card.add(FormRow(T("mc_updates_check", "Look for new versions"), check, control_stretch=1))
        mark = ToggleRow(T("mc_updates_mark", "Mark this instance when there is an update"),
                         T("mc_updates_mark_hint", "\"Update available\" on its tile and a notification. Off, "
                           "updates are still found here but not pointed out."),
                         bool(cfg.get("markUpdates", True)))
        mark.toggled.connect(lambda v: (inst.set("markUpdates", None if v else False),
                                        self.ctl.updates_changed.emit()))
        card.add(mark)
        self.lay.addStretch()
        from . import modpacks
        tasks.run(self, modpacks.pack_versions, pack["project_id"], on_done=self._got_versions,
                  on_error=lambda exc: (self.spin.hide(), self.changelog.setPlainText(str(exc))))

    def _got_versions(self, versions: list[dict]) -> None:
        self.spin.hide()
        current = self.inst.modpack.get("version_id")
        self.versions.blockSignals(True)
        self.versions.clear()
        for v in versions:
            tag = "" if v.get("version_type") == "release" else f"  [{v.get('version_type')}]"
            here = T("mc_modpack_installed_tag", "  – installed") if v.get("id") == current else ""
            games = ", ".join(v.get("game_versions", [])[-2:])
            self.versions.addItem(f"{v.get('version_number', '')}{tag}  ·  {games}  ·  "
                                  f"{(v.get('date_published') or '')[:10]}{here}", v)
        pending = self.ctl.update_for(self.inst)
        pick = next((i for i, v in enumerate(versions) if pending and v.get("id") == pending.get("version_id")),
                    next((i for i, v in enumerate(versions) if v.get("id") == current), 0))
        self.versions.setCurrentIndex(pick)
        self.versions.blockSignals(False)
        self._show_changelog()

    def _show_changelog(self) -> None:
        v = self.versions.currentData()
        if not v:
            return
        self.install_btn.setEnabled(v.get("id") != self.inst.modpack.get("version_id"))
        text = v.get("changelog") or T("mc_modpack_no_changelog", "No changelog for this version.")
        try:
            import markdown2
            html = markdown2.markdown(text, extras=["fenced-code-blocks", "tables", "strike", "cuddled-lists"])
        except Exception:
            html = "<pre>" + text.replace("<", "&lt;") + "</pre>"
        import re as _re
        self.changelog.setHtml(_re.sub(r"<img[^>]*>", "", html))

    def _install_selected(self) -> None:
        v = self.versions.currentData()
        if not v or self.ctl.is_instance_running(self.inst):
            return
        from .ui_instances import _update_pack_job
        ok, number = run_with_progress(self.window(), T("mc_updating_pack", "Updating {name}…", name=self.inst.name),
                                       functools.partial(_update_pack_job, self.inst.id, v.get("id", ""),
                                                         dict(self.ctl.settings)))
        if ok:
            self.ctl.forget_update(self.inst.id)
            self.inst.reload()
            self.editor.refresh_header()
            self.ctl.changed()
            alert(self, T("mc_page_modpack", "Modpack"),
                  T("mc_updated_pack", "{name} is now on {v}", name=self.inst.name, v=number))
            self.card._pending = None
            self.card._show()
            from . import modpacks
            tasks.run(self, modpacks.pack_versions, self.inst.modpack.get("project_id", ""),
                      on_done=self._got_versions)


# ── Better than Adventure! ───────────────────────────────────────────────────
class BtaVersionPage(PageBase):
    """BTA has builds and channels instead of Minecraft versions and loaders."""

    def __init__(self, editor: "InstanceEditor"):
        from . import bta
        super().__init__(T("mc_page_version", "Version & loader"))
        self.editor, self.ctl, self.inst = editor, editor.ctl, editor.inst
        b = self.inst.config.get("bta") or {}
        card = Card()
        self.lay.addWidget(card)
        head = QHBoxLayout()
        badge = QLabel()
        badge.setPixmap(mc_icons.instance_icon(self.inst, 48))
        head.addWidget(badge)
        col = QVBoxLayout()
        self.cur_title = label(f"Better than Adventure! {b.get('version', '?')}", size=12, bold=True)
        col.addWidget(self.cur_title)
        self.cur_detail = label(bta.describe(self.inst.config) + "  ·  " +
                                T("mc_bta_channel", "{c} channel", c=bta.CHANNEL_NAMES.get(b.get("channel", "release"),
                                                                                       "")), "muted", size=8.5)
        col.addWidget(self.cur_detail)
        head.addLayout(col, 1)
        head.addWidget(button(T("mc_menu_repair", "Verify and repair files"), icon_name="refresh",
                              on_click=self._repair))
        card.body.addLayout(head)

        self.lay.addWidget(section_label(T("mc_bta_change", "Change build")))
        card2 = Card()
        self.lay.addWidget(card2)
        self.channel = QComboBox()
        for c in bta.CHANNELS:
            self.channel.addItem(bta.CHANNEL_NAMES[c], c)
        self.channel.setCurrentIndex(max(0, self.channel.findData(b.get("channel", "release"))))
        self.channel.currentIndexChanged.connect(lambda _i: self._load())
        card2.add(FormRow(T("mc_bta_channel_label", "Channel"), self.channel, control_stretch=2))
        vrow = QWidget()
        vl = QHBoxLayout(vrow)
        vl.setContentsMargins(0, 0, 0, 0)
        self.version = QComboBox()
        vl.addWidget(self.version, 1)
        self.spin = Spinner(18)
        vl.addWidget(self.spin)
        card2.add(FormRow(T("mc_bta_build", "Build"), vrow, control_stretch=2))
        self.babric = ToggleRow(T("mc_bta_babric_toggle", "BTA Babric (mods)"),
                                T("mc_bta_babric_hint", "Turnip Labs' loader for BTA mods. Only exists for some "
                                  "builds."), bool(b.get("babric")))
        card2.add(self.babric)
        row = QHBoxLayout()
        row.addWidget(label(T("mc_bta_change_warn", "Worlds are kept. Mods are kept too, but a mod made for "
                              "another BTA build may not load."), "muted", wrap=True, size=8.5), 1)
        row.addWidget(button(T("mc_apply", "Apply"), "primary", on_click=self._apply))
        card2.body.addLayout(row)
        self.java_info = label("", "muted", wrap=True, size=8.5)
        self.lay.addWidget(self.java_info)
        self.lay.addStretch()
        self._babric: set[str] = set()
        self.version.currentIndexChanged.connect(lambda _i: self._version_changed())
        self._token = 0
        self._load()

    def _load(self) -> None:
        from . import bta
        self._token += 1
        token = self._token
        self.spin.show()
        self.version.clear()
        channel = self.channel.currentData()

        def index():
            found, default = bta.versions(channel)
            return found, default, sorted(bta.babric_builds())

        tasks.run(self, index, on_done=lambda res: self._got(token, res),
                  on_error=lambda exc: (self.spin.hide(), self.java_info.setText(str(exc))))

    def _got(self, token: int, result) -> None:
        if token != self._token:
            return
        self.spin.hide()
        found, default, babric = result
        self._babric = set(babric)
        current = (self.inst.config.get("bta") or {}).get("version", "")
        self.version.blockSignals(True)
        for v in found:
            self.version.addItem(v + (f"   ({T('mc_bta_latest', 'latest')})" if v == default else ""), v)
        idx = self.version.findData(current)
        self.version.setCurrentIndex(idx if idx >= 0 else max(0, self.version.findData(default)))
        self.version.blockSignals(False)
        self._version_changed()

    def _version_changed(self) -> None:
        has = self.version.currentData() in self._babric
        self.babric.setEnabled(has)
        if not has:
            self.babric.setChecked(False)

    def _apply(self) -> None:
        channel, version = self.channel.currentData(), self.version.currentData()
        if not version:
            return
        babric = self.babric.isChecked() and self.babric.isEnabled()
        b = self.inst.config.get("bta") or {}
        if (channel, version, babric) == (b.get("channel"), b.get("version"), bool(b.get("babric"))):
            return
        ok, vid = run_with_progress(self.window(), T("mc_installing_version", "Installing…"),
                                    functools.partial(_bta_job, channel, version, babric, self.inst.game_dir / "mods",
                                                      dict(self.ctl.settings)))
        if ok and vid:
            declared = V.declared_loader(vid)
            self.inst.config["bta"] = {"channel": channel, "version": version, "babric": declared.get("babric", "")}
            self.inst.set("version", vid)
            self.editor.refresh_header()
            self.cur_title.setText(f"Better than Adventure! {version}")
            from . import bta
            self.cur_detail.setText(bta.describe(self.inst.config))
            self.ctl.changed()

    def _repair(self) -> None:
        workers = int(self.ctl.settings.get("downloadWorkers") or 8)
        ok, _ = run_with_progress(self.window(), T("mc_repairing", "Verifying {name}…", name=self.inst.name),
                                  functools.partial(_repair_job, self.inst.version, workers))
        if ok:
            alert(self, T("mc_repaired_title", "All good"),
                  T("mc_repaired", "{name}: all game files are OK.", name=self.inst.name))


# ── notes ────────────────────────────────────────────────────────────────────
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
        from .ui_accounts import AccountPicker
        card.add(FormRow(T("mc_play_as", "Play as"),
                         AccountPicker(ctl, cfg.get("account"), lambda v: inst.set("account", v), with_default=True,
                                       offline_name=lambda: inst.username(ctl.settings)),
                         control_stretch=1))
        name = QLineEdit(cfg.get("username", "") if cfg.get("overrideUsername") else "")
        name.setPlaceholderText(T("mc_player_default", "Default: {name}", name=g.get("username", "Player")))
        name.setMaxLength(16)
        name.textChanged.connect(lambda v: (inst.set("username", v.strip() or None, save=False),
                                            inst.set("overrideUsername", bool(v.strip()) or None)))
        card.add(FormRow(T("mc_player_name", "Offline name"), name,
                         T("mc_player_hint", "Used when this instance plays offline – singleplayer, LAN and "
                           "offline-mode servers."), control_stretch=1))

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

        tasks.run(self, J.detect, on_done=fill_java)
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
        self._only_for_java(card)

        # memory
        total = _total_ram_mib()
        card, box = self._override(T("mc_memory", "Memory"), "overrideMemory")
        self._only_for_java(card)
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
        self._only_for_java(card)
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
        if not inst.is_horizon:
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
        self._only_for_java(card)
        display = QComboBox()
        for value, text in (("", T("mc_display_default", "As in Settings → Minecraft")),
                            ("auto", T("mc_display_auto", "Automatic")),
                            ("wayland", T("mc_display_wayland", "Native Wayland")),
                            ("x11", T("mc_display_x11", "XWayland / X11"))):
            display.addItem(text, value)
        display.setCurrentIndex(max(0, display.findData(cfg.get("displayServer") or "")))
        display.currentIndexChanged.connect(lambda _i: inst.set("displayServer", display.currentData() or None))
        card.add(FormRow(T("mc_display", "Display server"), display,
                         T("mc_display_hint", "Automatic runs Minecraft 26.1 and newer natively on Wayland – "
                           "through XWayland their mouse look breaks – and older versions through XWayland, "
                           "where they have fewer window and cursor problems."), control_stretch=1))
        native_row = ToggleRow(T("mc_native_libs", "Use system GLFW / SDL / OpenAL"),
                               T("mc_native_hint", "Replace Minecraft's bundled libraries with the system ones."),
                               bool(cfg.get("overrideNativeLibs")))
        card.add(native_row)
        glfw = QLineEdit(cfg.get("systemGlfwPath", "") or "")
        glfw.setPlaceholderText("/usr/lib/libglfw.so.3")
        sdl = QLineEdit(cfg.get("systemSdlPath", "") or "")
        sdl.setPlaceholderText("/usr/lib/libSDL3.so.0")
        openal = QLineEdit(cfg.get("systemOpenAlPath", "") or "")
        openal.setPlaceholderText("/usr/lib/libopenal.so.1")

        def native_changed(v):
            inst.set("overrideNativeLibs", bool(v) or None)
            inst.set("useSystemGlfw", bool(v and glfw.text().strip()) or None)
            inst.set("useSystemSdl", bool(v and sdl.text().strip()) or None)
            inst.set("useSystemOpenAL", bool(v and openal.text().strip()) or None)
            for w in (glfw, sdl, openal):
                w.setEnabled(bool(v))
        native_row.toggled.connect(native_changed)
        glfw.editingFinished.connect(lambda: (inst.set("systemGlfwPath", glfw.text().strip() or None),
                                              native_changed(native_row.isChecked())))
        sdl.editingFinished.connect(lambda: (inst.set("systemSdlPath", sdl.text().strip() or None),
                                             native_changed(native_row.isChecked())))
        openal.editingFinished.connect(lambda: (inst.set("systemOpenAlPath", openal.text().strip() or None),
                                                native_changed(native_row.isChecked())))
        for w in (glfw, sdl, openal):
            w.setEnabled(native_row.isChecked())
        card.add(FormRow("SDL", sdl, control_stretch=1))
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
                        T("mc_total_time", "Total so far: {time}", time=format_played(inst.total_seconds)),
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
        card = Card()
        card.heading = section_label(title)
        self.lay.addWidget(card.heading)
        self.lay.addWidget(card)
        return card

    def _only_for_java(self, card: Card) -> None:
        """Horizon runs on no Java, and draws in ways of its own: what is about those is not for it."""
        if self.inst.is_horizon:
            card.hide()
            card.heading.hide()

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
    from .instances import total_ram_mib
    return total_ram_mib()
