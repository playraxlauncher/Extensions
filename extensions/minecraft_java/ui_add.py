"""New instance: a version and mod loader, a Modrinth modpack, Better than Adventure!, or a .mrpack file."""

from __future__ import annotations

import functools
import re
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QSplitter, QStackedWidget, QTextBrowser, QVBoxLayout, QWidget)

from playrax.api import theme
from playrax.api.ui import PathField, Segmented
from playrax.api.ui import Card, PlayraxDialog, SearchField, Spinner, label, section_label

from . import bta, install as I, instances as IM, java as J, loaders as LD, modrinth as MR, net, tasks, \
    versions as V
from . import icons as mc_icons
from .ui_browser import ROW_H, IconCache, ResultDelegate
from .ui_common import T, run_with_progress

ROLE = Qt.ItemDataRole.UserRole
_KIND_LABEL = {"release": "", "snapshot": "Snapshot", "experimental": "Experimental", "beta": "Beta",
               "alpha": "Alpha"}


# ── jobs (worker side – no widgets) ──────────────────────────────────────────
def create_instance_job(progress: net.Progress, name: str, mc: str, loader: str, loader_version: str,
                        settings: dict, mrpack: Path | None = None, generation: int = 2) -> IM.Instance:
    if mrpack is not None:
        from . import modpacks
        return modpacks.create_from_file(progress, name, mrpack, settings)
    if loader != "ornithe":
        V.ensure_vanilla_json(mc)
    java_path = None
    if loader in ("forge", "neoforge"):
        merged = V.resolve(mc)
        java_path = J.ensure(V.java_major(merged), V.java_component(merged), progress,
                             allow_download=bool(settings.get("autoDownloadJava", True))).path
    version_id = LD.install(loader, mc, loader_version, progress, java_path, generation=generation)
    inst = IM.create(name, version_id)
    # Fetch the game files now so the first launch is quick (a failure here is
    # fixed by the next launch, so the instance is kept either way).
    try:
        I.install_version(version_id, progress, workers=int(settings.get("downloadWorkers") or 8))
    except net.DownloadError:
        pass
    return inst


def _custom_job(name, mc, loader, lv, settings, generation, progress):
    return create_instance_job(progress, name, mc, loader, lv, settings, generation=generation)


def _file_job(name, path, settings, progress):
    from . import modpacks
    return modpacks.create_from_file(progress, name, path, settings)


def _modrinth_job(name, project, version, settings, progress):
    from . import modpacks
    return modpacks.create_from_modrinth(progress, name, project, version, settings)


def create_bta_job(name: str, channel: str, version: str, babric: bool, settings: dict, progress) -> IM.Instance:
    inst = IM.create(name, bta.game_id(version), {"type": "bta", "bta": {"channel": channel, "version": version,
                                                                        "babric": ""}})
    try:
        vid = bta.install_full(channel, version, babric, progress, inst.game_dir / "mods")
        loader = V.declared_loader(vid)
        inst.config["bta"] = {"channel": channel, "version": version, "babric": loader.get("babric", "")}
        inst.config["version"] = vid
        inst.save()
        I.install_version(vid, progress, workers=int(settings.get("downloadWorkers") or 8))
    except net.Cancelled:
        IM.delete(inst)
        raise
    return inst


def _pack_details(pid: str):
    from . import modpacks
    return MR.project(pid), modpacks.pack_versions(pid)


def _bta_index(channel: str):
    found, default = bta.versions(channel)
    return found, default, sorted(bta.babric_builds())


# ── the dialog ───────────────────────────────────────────────────────────────
class AddInstanceDialog(PlayraxDialog):
    _open: "AddInstanceDialog | None" = None
    PAGE = 30

    @classmethod
    def open(cls, ctl, parent, section: str = "") -> None:
        if cls._open is not None:
            cls._open.raise_()
            cls._open.activateWindow()
            return
        dlg = cls(ctl, parent, section)
        cls._open = dlg
        try:
            dlg.exec()
        finally:
            cls._open = None
            dlg.deleteLater()

    def __init__(self, ctl, parent=None, section: str = ""):
        super().__init__(T("mc_add_title", "New Minecraft instance"), parent, size=(1040, 720),
                         subtitle=T("mc_add_subtitle", "A game version with a mod loader, a modpack from "
                                    "Modrinth, or Better than Adventure!"))
        self.ctl = ctl
        self._versions: list[dict] = []
        self._name_edited = False
        self._loader_token = 0
        self._supported: set[str] | None = None
        self._supported_token = 0
        self._mrpack: dict | None = None
        self.queue: dict = {}            # for the shared result painter
        self.installed: dict = {}
        self.icons = IconCache(self, lambda _url: self._pack_icon_loaded())
        self._pack_token = 0
        self._pack_offset = 0
        self._pack_total = 0
        self._pack_loading = False
        self._pack: dict | None = None
        self._bta_token = 0
        self._bta_babric: set[str] = set()

        top = QHBoxLayout()
        top.setSpacing(10)
        self.mode = Segmented([("create", T("mc_add_create", "Version & loader").replace("&", "&&")),
                               ("modrinth", T("mc_add_modpacks", "Modpacks")),
                               ("bta", T("mc_add_bta", "Better than Adventure!")),
                               ("import", T("mc_add_import", "Import .mrpack"))])
        self.mode.set_value("create")
        self.mode.changed.connect(self._mode_changed)
        top.addWidget(self.mode, 1)
        self.body.addLayout(top)

        name_row = QHBoxLayout()
        name_row.setSpacing(10)
        name_row.addWidget(label(T("mc_add_name", "Name")))
        self.name = QLineEdit()
        self.name.setPlaceholderText(T("mc_add_name_placeholder", "My instance"))
        self.name.textEdited.connect(self._on_name_edited)
        name_row.addWidget(self.name, 1)
        name_row.addSpacing(12)
        name_row.addWidget(label(T("mc_add_section", "Section")))
        self.section = QComboBox()
        self.section.setMinimumWidth(180)
        for s in ctl.layout():
            self.section.addItem(s.get("name") or T("mc_section_ungrouped", "Ungrouped"), s["id"])
        idx = self.section.findData(section)
        self.section.setCurrentIndex(idx if idx >= 0 else 0)
        self.section.setVisible(self.section.count() > 1)
        name_row.addWidget(self.section)
        self.body.addLayout(name_row)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_create())
        self.pages.addWidget(self._build_modrinth())
        self.pages.addWidget(self._build_bta())
        self.pages.addWidget(self._build_import())
        self.body.addWidget(self.pages, 1)

        self.status = label("", "muted", wrap=True, size=8.5)
        self.footer.insertWidget(0, self.status, 1)
        self.add_footer_button(T("mc_cancel", "Cancel"), on_click=self.reject)
        self.create_btn = self.add_footer_button(T("mc_add_do_create", "Create"), "primary", on_click=self._create)
        self.create_btn.setDefault(True)
        self._load_versions()

    # ── version & loader ──
    def _build_create(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 4, 0, 0)
        row.setSpacing(16)

        left = QVBoxLayout()
        left.setSpacing(8)
        left.addWidget(section_label(T("mc_add_version", "Minecraft version")))
        self.search = SearchField(T("mc_add_search", "Filter versions…"))
        self.search.textChanged.connect(self._fill_versions)
        left.addWidget(self.search)
        filters = QHBoxLayout()
        self.show_snapshots = QCheckBox(T("mc_add_snapshots", "Snapshots"))
        self.show_snapshots.setChecked(bool(self.ctl.settings.get("showSnapshots")))
        self.show_old = QCheckBox(T("mc_add_old", "Beta and alpha"))
        self.show_old.setChecked(bool(self.ctl.settings.get("showOldVersions")))
        for cb in (self.show_snapshots, self.show_old):
            cb.toggled.connect(self._fill_versions)
            filters.addWidget(cb)
        filters.addStretch()
        left.addLayout(filters)
        self.version_list = QListWidget()
        self.version_list.currentItemChanged.connect(lambda *_: self._loader_changed())
        left.addWidget(self.version_list, 1)
        self.version_hint = label("", "muted", size=8.5)
        left.addWidget(self.version_hint)
        self.versions_spinner = Spinner(20)
        left.addWidget(self.versions_spinner, 0, Qt.AlignmentFlag.AlignHCenter)
        row.addLayout(left, 1)

        right = QVBoxLayout()
        right.setSpacing(8)
        right.addWidget(section_label(T("mc_add_loader", "Mod loader")))
        self.loader_list = QListWidget()
        self.loader_list.setIconSize(QSize(28, 28))
        hints = {"none": T("mc_loader_none", "Plain Minecraft"),
                 "fabric": T("mc_loader_fabric", "Lightweight, most performance mods"),
                 "quilt": T("mc_loader_quilt", "Fabric fork, runs most Fabric mods"),
                 "forge": T("mc_loader_forge", "The classic loader for big modpacks"),
                 "neoforge": T("mc_loader_neoforge", "Modern Forge successor (1.20.2+)"),
                 "ornithe": T("mc_loader_ornithe", "Fabric mods for old versions (Ornithe)"),
                 "babric": T("mc_loader_babric", "Fabric for Beta 1.7.3"),
                 "liteloader": T("mc_loader_liteloader", "Light mods for 1.5.2 – 1.12.2, alongside Forge"),
                 "rift": T("mc_loader_rift", "The short-lived 1.13 loader"),
                 "modloader": T("mc_loader_modloader", "Risugami's – the original, alpha to 1.6.2"),
                 "nilloader": T("mc_loader_nilloader", "Bytecode patches for any version")}
        for key in LD.LOADERS:
            item = QListWidgetItem(QIcon(mc_icons.pixmap(mc_icons.loader_icon_name(key), 28)),
                                   f"{V.LOADER_NAMES[key]}\n{hints[key]}")
            item.setData(ROLE, key)
            item.setToolTip(hints[key])
            item.setSizeHint(QSize(100, 46))
            self.loader_list.addItem(item)
        self.loader_list.setWordWrap(True)
        self.loader_list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.loader_list.setCurrentRow(0)
        self.loader_list.setMinimumHeight(6 * 46 + 6)
        self.loader_list.currentItemChanged.connect(lambda *_: self._loader_selected())
        right.addWidget(self.loader_list)
        right.addWidget(section_label(T("mc_add_loader_version", "Loader version")))
        lv_row = QHBoxLayout()
        self.loader_version = QComboBox()
        self.loader_version.setMinimumWidth(200)
        lv_row.addWidget(self.loader_version, 1)
        self.loader_spinner = Spinner(18)
        self.loader_spinner.hide()
        lv_row.addWidget(self.loader_spinner)
        right.addLayout(lv_row)
        self.generation = QComboBox()
        self.generation.addItem(T("mc_ornithe_gen2", "Mappings generation 2 – current mods"), 2)
        self.generation.addItem(T("mc_ornithe_gen1", "Mappings generation 1 – older mods"), 1)
        self.generation.setToolTip(T("mc_ornithe_gen_tip", "Ornithe mods are built for one generation of its "
                                     "mappings and do not load on the other."))
        self.generation.currentIndexChanged.connect(lambda _i: self._loader_selected())
        right.addWidget(self.generation)
        self.loader_note = label("", "muted", wrap=True, size=8.5)
        right.addWidget(self.loader_note)
        right.addStretch()
        row.addLayout(right, 1)
        return page

    # ── Modrinth modpacks ──
    def _build_modrinth(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(8)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.p_search = SearchField(T("mc_pack_search", "Search modpacks on Modrinth…"))
        self._p_debounce = QTimer(self)
        self._p_debounce.setSingleShot(True)
        self._p_debounce.setInterval(350)
        self._p_debounce.timeout.connect(self._pack_search)
        self.p_search.textChanged.connect(lambda _: self._p_debounce.start())
        bar.addWidget(self.p_search, 1)
        self.p_version = QComboBox()
        self.p_version.addItem(T("mc_any_version", "Any Minecraft version"), "")
        self.p_version.setMinimumWidth(160)
        self.p_version.currentIndexChanged.connect(self._pack_search)
        bar.addWidget(self.p_version)
        self.p_loader = QComboBox()
        self.p_loader.addItem(T("mc_any_loader", "Any loader"), "")
        for tag in ("fabric", "quilt", "forge", "neoforge"):
            self.p_loader.addItem(MR.loader_label(tag), tag)
        self.p_loader.currentIndexChanged.connect(self._pack_search)
        bar.addWidget(self.p_loader)
        self.p_category = QComboBox()
        self.p_category.addItem(T("mc_all_categories", "All categories"), "")
        self.p_category.currentIndexChanged.connect(self._pack_search)
        bar.addWidget(self.p_category)
        self.p_sort = QComboBox()
        for key, text in MR.SORTS:
            self.p_sort.addItem(T(f"mc_sort_{key}", text), key)
        self.p_sort.currentIndexChanged.connect(self._pack_search)
        bar.addWidget(self.p_sort)
        lay.addLayout(bar)
        split = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.p_results = QListWidget()
        self.p_results.setItemDelegate(ResultDelegate(self))
        self.p_results.setMouseTracking(True)
        self.p_results.setUniformItemSizes(True)
        self.p_results.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.p_results.currentItemChanged.connect(lambda cur, _p: self._pack_selected(cur))
        self.p_results.itemDoubleClicked.connect(lambda _i: self._create())
        self.p_results.verticalScrollBar().valueChanged.connect(self._pack_more)
        ll.addWidget(self.p_results, 1)
        self.p_status = label("", "muted", size=8.5)
        ll.addWidget(self.p_status)
        split.addWidget(left)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(12, 0, 0, 0)
        rl.setSpacing(8)
        self.p_title = label("", size=13, bold=True)
        self.p_title.setWordWrap(True)
        rl.addWidget(self.p_title)
        vrow = QHBoxLayout()
        vrow.addWidget(label(T("mc_pack_version", "Version")))
        self.p_versions = QComboBox()
        self.p_versions.currentIndexChanged.connect(lambda _: self._validate())
        vrow.addWidget(self.p_versions, 1)
        self.p_spinner = Spinner(18)
        self.p_spinner.hide()
        vrow.addWidget(self.p_spinner)
        rl.addLayout(vrow)
        self.p_body = QTextBrowser()
        self.p_body.setOpenExternalLinks(True)
        rl.addWidget(self.p_body, 1)
        split.addWidget(right)
        split.setSizes([440, 520])
        lay.addWidget(split, 1)
        self._pack_started = False
        return page

    # ── Better than Adventure! ──
    def _build_bta(self) -> QWidget:
        page = QWidget()
        lay = QHBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(8)
        head = QHBoxLayout()
        logo = label()
        logo.setPixmap(mc_icons.pixmap("bta", 40))
        head.addWidget(logo)
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(label("Better than Adventure!", size=12, bold=True))
        col.addWidget(label(T("mc_bta_tag", "Beta 1.7.3, carried on – a game of its own"), "muted", size=8.5))
        head.addLayout(col, 1)
        left.addLayout(head)
        self.b_channel = Segmented([(c, T(f"mc_bta_{c}", bta.CHANNEL_NAMES[c])) for c in bta.CHANNELS])
        self.b_channel.set_value("release")
        self.b_channel.changed.connect(lambda _c: self._load_bta())
        left.addWidget(self.b_channel)
        self.b_list = QListWidget()
        self.b_list.currentItemChanged.connect(lambda *_: self._bta_changed())
        left.addWidget(self.b_list, 1)
        self.b_old = QCheckBox(T("mc_bta_old", "Show builds older than 7.1"))
        self.b_old.toggled.connect(lambda _v: self._fill_bta())
        left.addWidget(self.b_old)
        self.b_spinner = Spinner(20)
        left.addWidget(self.b_spinner, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addLayout(left, 1)
        right = QVBoxLayout()
        right.setSpacing(10)
        right.addWidget(section_label(T("mc_bta_mods", "Mods")))
        self.b_babric = QCheckBox(T("mc_bta_babric", "Install BTA Babric, so mods can be added"))
        self.b_babric.setChecked(True)
        self.b_babric.toggled.connect(lambda _v: self._update_name())
        right.addWidget(self.b_babric)
        self.b_babric_note = label("", "muted", wrap=True, size=8.5)
        right.addWidget(self.b_babric_note)
        right.addWidget(label(T("mc_bta_about", "Better than Adventure! is installed the way its developers "
                                "intend: Mojang's Beta 1.7.3 underneath, BTA on top, run on Java 17. Its mods "
                                "come from Modrinth's BTA Babric section – mods for ordinary Fabric or Babric do "
                                "not work in it, so the mod browser only offers BTA's own."),
                              "muted", wrap=True, size=8.5))
        self.b_legacy_note = label(T("mc_bta_legacy", "Builds before 7.1 come without a launcher package. They "
                                     "are put together from the client alone and may not start."),
                                   wrap=True, size=8.5)
        self.b_legacy_note.setStyleSheet(f"color:{theme.current().warning};")
        self.b_legacy_note.hide()
        right.addWidget(self.b_legacy_note)
        right.addStretch()
        lay.addLayout(right, 1)
        self._bta_versions: list[str] = []
        self._bta_default = ""
        return page

    # ── import ──
    def _build_import(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(10)
        lay.addWidget(section_label(T("mc_import_file", "Modpack file")))
        self.pack_path = PathField(file_filter="Modrinth modpacks (*.mrpack);;All files (*)",
                                   placeholder=T("mc_import_placeholder", "Choose a .mrpack file"))
        self.pack_path.changed.connect(self._read_pack)
        lay.addWidget(self.pack_path)
        self.pack_card = Card()
        self.pack_title = label("", size=11.5, bold=True)
        self.pack_info = label("", "muted", wrap=True)
        self.pack_card.add(self.pack_title)
        self.pack_card.add(self.pack_info)
        self.pack_card.hide()
        lay.addWidget(self.pack_card)
        lay.addWidget(label(T("mc_import_hint", "For a .mrpack you already have. Packs on Modrinth are easier "
                              "through Modpacks: picked there, they are checked for updates too."),
                            "muted", wrap=True, size=8.5))
        lay.addStretch()
        return page

    # ── behaviour ──
    def _mode_changed(self, mode: str) -> None:
        self.pages.setCurrentIndex({"create": 0, "modrinth": 1, "bta": 2, "import": 3}[mode])
        self._name_edited = bool(self.name.text()) and self._name_edited
        self.create_btn.setText(T("mc_add_do_install", "Install") if mode in ("modrinth",)
                                else T("mc_add_do_create", "Create"))
        if mode == "modrinth" and not self._pack_started:
            self._pack_started = True
            tasks.run(self, MR.categories, "modpack", on_done=self._fill_pack_categories)
            tasks.run(self, MR.game_versions, on_done=self._fill_pack_versions)
            self._pack_search()
        if mode == "bta" and not self._bta_versions:
            self._load_bta()
        self._update_name()
        self._validate()

    def _on_name_edited(self, _text: str) -> None:
        self._name_edited = True
        self._validate()

    def _load_versions(self) -> None:
        tasks.run(self, V.list_versions, ("release", "snapshot", "experimental", "beta", "alpha"),
                  on_done=self._got_versions, on_error=self._versions_failed)

    def _got_versions(self, items) -> None:
        self.versions_spinner.hide()
        self._versions = items
        self._fill_versions()

    def _versions_failed(self, exc) -> None:
        self.versions_spinner.hide()
        self.status.setText(T("mc_add_offline", "Couldn't load the version list ({error}). Installed "
                              "versions are still shown.", error=exc))
        out = []
        for v in V.installed_versions():
            try:
                if not V.load(v).get("inheritsFrom") and not v.startswith("bta-"):
                    out.append({"id": v, "type": "release"})
            except FileNotFoundError:
                pass
        self._versions = out
        self._fill_versions()

    def _loader_selected(self) -> None:
        """A loader was picked: offer only the Minecraft versions it exists for."""
        loader = self._loader()
        generation = self.generation.currentData() or 2
        self._supported_token += 1
        token = self._supported_token
        if loader == "none":
            self._supported = None
            self._fill_versions()
            return
        self._supported = set()
        self.versions_spinner.show()
        self.version_hint.setText(T("mc_add_checking_support", "Looking up which versions {loader} supports…",
                                    loader=V.LOADER_NAMES[loader]))
        self.version_list.clear()
        tasks.run(self, LD.supported_versions, loader, generation,
                  on_done=lambda found: self._got_supported(token, found),
                  on_error=lambda exc: self._got_supported(token, None, exc))

    def _got_supported(self, token: int, found, exc=None) -> None:
        if token != self._supported_token:
            return
        self.versions_spinner.hide()
        self._supported = found
        if exc is not None:
            self.status.setText(T("mc_add_support_failed", "Couldn't ask which versions are supported ({error}); "
                                  "every version is shown.", error=exc))
        self._fill_versions()

    def _fill_versions(self) -> None:
        current = self.version_list.currentItem().data(ROLE) if self.version_list.currentItem() else None
        text = self.search.text().strip().lower()
        supported = self._supported
        kinds = {"release"}
        if self.show_snapshots.isChecked():
            kinds |= {"snapshot", "experimental"}
        if self.show_old.isChecked():
            kinds |= {"beta", "alpha"}
        if supported is not None:
            offered = [v for v in self._versions if v["id"] in supported]
            if not any(V.kind_of(v) == "release" for v in offered):
                # Babric, or ModLoader's alpha builds: the checkboxes would hide everything there is.
                kinds |= {V.kind_of(v) for v in offered}
            loader = V.LOADER_NAMES.get(self._loader(), "")
            self.version_hint.setText((T("mc_add_supported", "{n} versions have {loader}", n=len(offered), loader=loader)
                                       if len(offered) != 1 else T("mc_add_supported_one", "1 version has {loader}",
                                                                   loader=loader)) if offered else
                                      T("mc_add_unsupported", "{loader} is not available for any version",
                                        loader=loader))
        else:
            self.version_hint.setText("")
        installed = set(V.installed_versions())
        self.version_list.blockSignals(True)
        self.version_list.clear()
        select_row = -1
        for v in self._versions:
            kind = V.kind_of(v)
            if kind not in kinds or (text and text not in v["id"].lower()):
                continue
            if supported is not None and v["id"] not in supported:
                continue
            extra = [x for x in (_KIND_LABEL.get(kind, ""), (v.get("releaseTime") or "")[:10]) if x]
            if v["id"] in installed:
                extra.append(T("mc_add_installed", "installed"))
            item = QListWidgetItem(f"{v['id']}    " + ("  ·  ".join(extra)))
            item.setData(ROLE, v["id"])
            self.version_list.addItem(item)
            if v["id"] == current or (current is None and select_row < 0):
                select_row = self.version_list.count() - 1
        self.version_list.blockSignals(False)
        if select_row < 0 and self.version_list.count():
            select_row = 0
        if select_row >= 0:
            self.version_list.setCurrentRow(select_row)
        self._loader_changed()

    def _mc(self) -> str:
        item = self.version_list.currentItem()
        return item.data(ROLE) if item else ""

    def _loader(self) -> str:
        item = self.loader_list.currentItem()
        return item.data(ROLE) if item else "none"

    def _loader_changed(self) -> None:
        loader, mc = self._loader(), self._mc()
        self.generation.setVisible(loader == "ornithe")
        self.loader_version.clear()
        self.loader_note.setText("")
        self._update_name()
        if loader == "none" or not mc:
            self.loader_version.setEnabled(False)
            self.loader_spinner.hide()
            self._validate()
            return
        self._loader_token += 1
        token = self._loader_token
        self.loader_version.setEnabled(False)
        self.loader_spinner.show()
        self._validate()
        tasks.run(self, LD.versions_for, loader, mc, self.generation.currentData() or 2,
                  on_done=lambda items: self._got_loader_versions(token, loader, mc, items),
                  on_error=lambda _e: self._got_loader_versions(token, loader, mc, []))

    def _got_loader_versions(self, token: int, loader: str, mc: str, items: list[str]) -> None:
        if token != self._loader_token:
            return
        self.loader_spinner.hide()
        self.loader_version.clear()
        for i, v in enumerate(items):
            tag = T("mc_add_recommended", "  (recommended)") if i == 0 else ""
            self.loader_version.addItem(v + tag, v)
        self.loader_version.setEnabled(bool(items))
        if not items:
            self.loader_note.setText(T("mc_add_no_loader", "{loader} isn't available for Minecraft {mc}.",
                                       loader=V.LOADER_NAMES[loader], mc=mc))
        elif loader in ("forge", "neoforge"):
            self.loader_note.setText(T("mc_add_forge_note", "{loader} runs its official installer, which "
                                       "takes a minute or two.", loader=V.LOADER_NAMES[loader]))
        elif loader == "ornithe":
            self.loader_note.setText(T("mc_add_ornithe_note", "Fabric Loader on Ornithe's mappings. Mods come "
                                       "from Modrinth's Ornithe section."))
        elif loader == "liteloader":
            self.loader_note.setText(T("mc_add_liteloader_note", "LiteLoader mods are .litemod files and go in "
                                       "mods, like any other."))
        elif loader == "rift":
            self.loader_note.setText(T("mc_add_rift_note", "Rift was abandoned in 2019. Its mods are on "
                                       "Modrinth under Rift."))
        elif loader == "modloader":
            self.loader_note.setText(T("mc_add_modloader_note", "ModLoader is laid into Minecraft's own jar. "
                                       "Nobody hosts it any more, so it comes from MCArchive and is checked "
                                       "against the checksum they recorded."))
        elif loader == "nilloader":
            self.loader_note.setText(T("mc_add_nilloader_note", "NilLoader on its own. To use it next to another "
                                       "loader, pick that loader and turn NilLoader on under Version."))
        self._validate()

    # modpacks
    def _fill_pack_categories(self, cats) -> None:
        self.p_category.blockSignals(True)
        for key, text, group in cats:
            if group == "categories":
                self.p_category.addItem(text, key)
        self.p_category.blockSignals(False)

    def _fill_pack_versions(self, versions) -> None:
        self.p_version.blockSignals(True)
        for v in versions:
            self.p_version.addItem(v, v)
        self.p_version.blockSignals(False)

    def _pack_search(self) -> None:
        self._pack_token += 1
        self._pack_offset = 0
        self._pack_total = 0
        self._pack_loading = False
        self.p_results.clear()
        self._pack_page()

    def _pack_page(self) -> None:
        if self._pack_loading:
            return
        self._pack_loading = True
        token = self._pack_token
        self.p_status.setText(T("mc_searching", "Searching…"))
        loaders = [self.p_loader.currentData()] if self.p_loader.currentData() else []
        cats = [self.p_category.currentData()] if self.p_category.currentData() else []
        tasks.run(self, MR.search, self.p_search.text().strip(), "modpack", mc=self.p_version.currentData() or "",
                  loaders=loaders, categories=cats, sort=self.p_sort.currentData() or "relevance",
                  offset=self._pack_offset, limit=self.PAGE,
                  on_done=lambda data: self._got_packs(token, data),
                  on_error=lambda exc: self._packs_failed(token, exc))

    def _got_packs(self, token: int, data: dict) -> None:
        if token != self._pack_token:
            return
        self._pack_loading = False
        hits = data.get("hits", [])
        self._pack_total = int(data.get("total_hits", 0))
        self._pack_offset += len(hits)
        for hit in hits:
            item = QListWidgetItem()
            item.setData(ROLE, hit)
            item.setSizeHint(QSize(200, ROW_H))
            self.p_results.addItem(item)
        self.p_status.setText(T("mc_results", "{n} of {total} results", n=self.p_results.count(),
                                total=self._pack_total) if self._pack_total else T("mc_no_results", "No results"))
        if self.p_results.currentRow() < 0 and self.p_results.count():
            self.p_results.setCurrentRow(0)

    def _packs_failed(self, token: int, exc) -> None:
        if token == self._pack_token:
            self._pack_loading = False
            self.p_status.setText(T("mc_search_failed", "Search failed: {error}", error=exc))

    def _pack_more(self, value: int) -> None:
        bar = self.p_results.verticalScrollBar()
        if value >= bar.maximum() - 3 * ROW_H and self._pack_offset < self._pack_total:
            self._pack_page()

    def _pack_icon_loaded(self) -> None:
        self.p_results.viewport().update()

    def _pack_selected(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        hit = item.data(ROLE) or {}
        pid = hit.get("project_id", "")
        self._pack = {"id": pid, "title": hit.get("title", ""), "icon_url": hit.get("icon_url", ""),
                      "slug": hit.get("slug", "")}
        self.p_title.setText(hit.get("title", ""))
        self.p_body.setPlainText(hit.get("description", ""))
        self.p_versions.clear()
        self.p_spinner.show()
        self._update_name()
        self._validate()
        tasks.run(self, _pack_details, pid, on_done=lambda res: self._got_pack(pid, res),
                  on_error=lambda exc: self._pack_failed(pid, exc))

    def _got_pack(self, pid: str, result) -> None:
        if not self._pack or self._pack.get("id") != pid:
            return
        proj, versions = result
        self.p_spinner.hide()
        self._pack.update({"slug": proj.get("slug", ""), "icon_url": proj.get("icon_url", "")})
        body = proj.get("body") or proj.get("description") or ""
        try:
            import markdown2
            html = markdown2.markdown(body, extras=["fenced-code-blocks", "tables", "strike"])
        except Exception:
            html = "<pre>" + body.replace("<", "&lt;") + "</pre>"
        html = re.sub(r"<img[^>]*>", "", html)
        self.p_body.document().setDefaultStyleSheet(f"a {{ color: {theme.current().accent}; }}")
        self.p_body.setHtml(html)
        self.p_versions.clear()
        for v in versions:
            kind = v.get("version_type", "release")
            tag = "" if kind == "release" else f"  [{kind}]"
            games = ", ".join(v.get("game_versions", [])[-2:])
            loaders = ", ".join(MR.loader_label(x) for x in v.get("loaders", []))
            self.p_versions.addItem(f"{v.get('version_number', '')}{tag}  ·  {games}  ·  {loaders}", v)
        stable = next((i for i, v in enumerate(versions) if v.get("version_type") == "release"), 0)
        self.p_versions.setCurrentIndex(stable)
        self._validate()

    def _pack_failed(self, pid: str, exc) -> None:
        if self._pack and self._pack.get("id") == pid:
            self.p_spinner.hide()
            self.p_body.setPlainText(str(exc))

    # Better than Adventure!
    def _load_bta(self) -> None:
        self._bta_token += 1
        token = self._bta_token
        self.b_list.clear()
        self.b_spinner.show()
        channel = self.b_channel.value() or "release"
        tasks.run(self, _bta_index, channel, on_done=lambda res: self._got_bta(token, res),
                  on_error=lambda exc: self._bta_failed(token, exc))

    def _got_bta(self, token: int, result) -> None:
        if token != self._bta_token:
            return
        self.b_spinner.hide()
        self._bta_versions, self._bta_default, babric = result
        self._bta_babric = set(babric)
        self._fill_bta()

    def _bta_failed(self, token: int, exc) -> None:
        if token == self._bta_token:
            self.b_spinner.hide()
            self.status.setText(T("mc_bta_failed", "Couldn't reach Better than Adventure!'s server: {error}",
                                  error=exc))

    def _fill_bta(self) -> None:
        channel = self.b_channel.value() or "release"
        self.b_list.blockSignals(True)
        self.b_list.clear()
        for v in self._bta_versions:
            legacy = bta.is_legacy(channel, v)
            if legacy and not self.b_old.isChecked():
                continue
            notes = []
            if v == self._bta_default:
                notes.append(T("mc_bta_latest", "latest"))
            if v in self._bta_babric:
                notes.append(T("mc_bta_has_babric", "mods"))
            if legacy:
                notes.append(T("mc_bta_legacy_short", "old"))
            item = QListWidgetItem(v + (f"    {'  ·  '.join(notes)}" if notes else ""))
            item.setData(ROLE, v)
            self.b_list.addItem(item)
        self.b_list.blockSignals(False)
        default_row = next((i for i in range(self.b_list.count())
                            if self.b_list.item(i).data(ROLE) == self._bta_default), 0)
        if self.b_list.count():
            self.b_list.setCurrentRow(default_row)
        self._bta_changed()

    def _bta_version(self) -> str:
        item = self.b_list.currentItem()
        return item.data(ROLE) if item else ""

    def _bta_changed(self) -> None:
        v = self._bta_version()
        has = v in self._bta_babric
        self.b_babric.setEnabled(has)
        if not has and v:
            self.b_babric.setChecked(False)
            self.b_babric_note.setText(T("mc_bta_no_babric", "Turnip Labs has not built BTA Babric for {v}, so "
                                         "this build runs without mods. Releases are the ones with mod "
                                         "support.", v=v))
        elif has:
            self.b_babric.setChecked(True)
            self.b_babric_note.setText(T("mc_bta_babric_note", "Comes with Mod Menu and HalpLibe, which most BTA "
                                         "mods need."))
        else:
            self.b_babric_note.setText("")
        self.b_legacy_note.setVisible(bool(v) and bta.is_legacy(self.b_channel.value() or "release", v))
        self._update_name()
        self._validate()

    # naming and checks
    def _update_name(self) -> None:
        if self._name_edited:
            return
        mode = self.mode.value()
        if mode == "import":
            name = (self._mrpack or {}).get("name", "")
        elif mode == "modrinth":
            name = (self._pack or {}).get("title", "")
        elif mode == "bta":
            v = self._bta_version()
            name = f"Better than Adventure! {v}" if v else ""
        else:
            mc, loader = self._mc(), self._loader()
            name = mc if loader == "none" else f"{mc} {V.LOADER_NAMES[loader]}" if mc else ""
        self.name.setText(name)

    def _read_pack(self, path: str) -> None:
        self._mrpack = None
        self.pack_card.hide()
        p = Path(path)
        if p.is_file():
            try:
                index = MR.read_mrpack(p)
                mc, loader, lv = MR.mrpack_loader(index)
                self._mrpack = {"name": index.get("name", p.stem), "mc": mc, "loader": loader, "lv": lv,
                                "files": len(index.get("files", [])), "version": index.get("versionId", "")}
                self.pack_title.setText(f"{self._mrpack['name']} {self._mrpack['version']}".strip())
                loader_text = V.LOADER_NAMES.get(loader, loader) + (f" {lv}" if lv else "")
                self.pack_info.setText(T("mc_import_info", "Minecraft {mc} · {loader} · {n} files",
                                         mc=mc, loader=loader_text, n=self._mrpack["files"])
                                       + (f"\n{index['summary']}" if index.get("summary") else ""))
                self.pack_card.show()
                self.status.setText("")
            except Exception as exc:
                self.status.setText(T("mc_import_bad", "Not a valid modpack: {error}", error=exc))
        self._update_name()
        self._validate()

    def _validate(self) -> None:
        ok = bool(self.name.text().strip())
        mode = self.mode.value()
        if mode == "create":
            ok = ok and bool(self._mc()) and (self._loader() == "none" or self.loader_version.count() > 0)
        elif mode == "modrinth":
            ok = ok and self._pack is not None and self.p_versions.currentData() is not None
        elif mode == "bta":
            ok = ok and bool(self._bta_version())
        else:
            ok = ok and self._mrpack is not None
        self.create_btn.setEnabled(ok)

    def _create(self) -> None:
        if not self.create_btn.isEnabled():
            return
        name = self.name.text().strip()
        settings = dict(self.ctl.settings)
        mode = self.mode.value()
        if mode == "create":
            job = functools.partial(_custom_job, name, self._mc(), self._loader(),
                                    self.loader_version.currentData() or "", settings,
                                    self.generation.currentData() or 2)
        elif mode == "modrinth":
            job = functools.partial(_modrinth_job, name, dict(self._pack or {}), self.p_versions.currentData(),
                                    settings)
        elif mode == "bta":
            job = functools.partial(create_bta_job, name, self.b_channel.value() or "release", self._bta_version(),
                                    self.b_babric.isChecked() and self.b_babric.isEnabled(), settings)
        else:
            job = functools.partial(_file_job, name, Path(self.pack_path.text()), settings)
        if mode == "create":
            self.ctl.set_setting("showSnapshots", self.show_snapshots.isChecked())
            self.ctl.set_setting("showOldVersions", self.show_old.isChecked())
        section = self.section.currentData() or "default"
        ok, inst = run_with_progress(self, T("mc_creating", "Creating “{name}”…", name=name), job)
        self.ctl.changed()
        if ok and inst is not None:
            self.ctl.move_instance(inst.id, section, 10 ** 6)
            self.ctl.select(inst)
            self.accept()
