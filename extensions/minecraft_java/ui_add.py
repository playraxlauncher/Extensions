"""New instance dialog: pick a version + mod loader, or import a Modrinth modpack."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QStackedWidget, QVBoxLayout, QWidget)

from playrax.api import run_async
from playrax.api.ui import PathField, Segmented
from playrax.api.ui import Card, PlayraxDialog, SearchField, Spinner, label, section_label

from . import install as I, instances as IM, java as J, loaders as LD, modrinth as MR, net, versions as V
from . import icons as mc_icons
from .ui_common import T, run_with_progress

_KIND_LABEL = {"release": "", "snapshot": "Snapshot", "experimental": "Experimental", "beta": "Beta",
               "alpha": "Alpha"}


def create_instance_job(progress: net.Progress, name: str, mc: str, loader: str, loader_version: str,
                        settings: dict, mrpack: Path | None = None) -> IM.Instance:
    V.ensure_vanilla_json(mc)
    java_path = None
    if loader in ("forge", "neoforge"):
        merged = V.resolve(mc)
        java_path = J.ensure(V.java_major(merged), V.java_component(merged), progress,
                             allow_download=bool(settings.get("autoDownloadJava", True))).path
    version_id = LD.install(loader, mc, loader_version, progress, java_path)
    inst = IM.create(name, version_id)
    workers = int(settings.get("downloadWorkers") or 8)
    if mrpack is not None:
        MR.install_mrpack_files(mrpack, inst, progress, workers)
    # Fetch the game files now so the first launch is quick (a failure here is
    # fixed by the next launch, so the instance is kept either way).
    I.install_version(version_id, progress, workers=workers)
    return inst


class AddInstanceDialog(PlayraxDialog):
    _open: "AddInstanceDialog | None" = None

    @classmethod
    def open(cls, ctl, parent) -> None:
        if cls._open is not None:
            cls._open.raise_()
            cls._open.activateWindow()
            return
        dlg = cls(ctl, parent)
        cls._open = dlg
        try:
            dlg.exec()
        finally:
            cls._open = None

    def __init__(self, ctl, parent=None):
        super().__init__(T("mc_add_title", "New Minecraft instance"), parent, size=(820, 640),
                         subtitle=T("mc_add_subtitle", "Pick a game version and, optionally, a mod loader."))
        self.ctl = ctl
        self._versions: list[dict] = []
        self._name_edited = False
        self._loader_token = 0
        self._mrpack: dict | None = None

        self.mode = Segmented([("create", T("mc_add_create", "Create")),
                               ("import", T("mc_add_import", "Import modpack (.mrpack)"))])
        self.mode.set_value("create")
        self.mode.changed.connect(self._mode_changed)
        self.body.addWidget(self.mode)

        name_row = QHBoxLayout()
        name_row.addWidget(label(T("mc_add_name", "Name")))
        self.name = QLineEdit()
        self.name.setPlaceholderText(T("mc_add_name_placeholder", "My instance"))
        self.name.textEdited.connect(self._on_name_edited)
        name_row.addWidget(self.name, 1)
        self.body.addLayout(name_row)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_create())
        self.pages.addWidget(self._build_import())
        self.body.addWidget(self.pages, 1)

        self.status = label("", "muted", wrap=True, size=8.5)
        self.footer.insertWidget(0, self.status, 1)
        self.add_footer_button(T("mc_cancel", "Cancel"), on_click=self.reject)
        self.create_btn = self.add_footer_button(T("mc_add_do_create", "Create"), "primary", on_click=self._create)
        self.create_btn.setDefault(True)
        self._load_versions()

    # ── create page ──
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
        self.version_list.currentItemChanged.connect(lambda *_: self._version_changed())
        left.addWidget(self.version_list, 1)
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
                 "ornithe": T("mc_loader_ornithe", "Fabric-style mods for old versions"),
                 "babric": T("mc_loader_babric", "Fabric for Beta 1.7.3")}
        for key in LD.LOADERS:
            item = QListWidgetItem(QIcon(mc_icons.pixmap(mc_icons.loader_icon_name(key), 28)),
                                   f"{V.LOADER_NAMES[key]}\n{hints[key]}")
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setToolTip(hints[key])
            item.setSizeHint(QSize(100, 52))
            self.loader_list.addItem(item)
        self.loader_list.setWordWrap(True)
        self.loader_list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.loader_list.setCurrentRow(0)
        self.loader_list.setMinimumHeight(7 * 52 + 10)
        self.loader_list.currentItemChanged.connect(lambda *_: self._loader_changed())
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
        self.loader_note = label("", "muted", wrap=True, size=8.5)
        right.addWidget(self.loader_note)
        right.addStretch()
        row.addLayout(right, 1)
        return page

    # ── import page ──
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
        lay.addWidget(label(T("mc_import_hint", "Download a modpack from modrinth.com (the “Download” button "
                                "gives you a .mrpack file) and pick it here. Playrax installs the right Minecraft "
                                "version and loader, downloads every mod and copies the pack's config files."),
                            "muted", wrap=True, size=8.5))
        lay.addStretch()
        return page

    # ── behaviour ──
    def _mode_changed(self, mode: str) -> None:
        self.pages.setCurrentIndex(0 if mode == "create" else 1)
        self._name_edited = bool(self.name.text()) and self._name_edited
        self._update_name()
        self._validate()

    def _on_name_edited(self, _text: str) -> None:
        self._name_edited = True
        self._validate()

    def _load_versions(self) -> None:
        def done(items):
            self.versions_spinner.hide()
            self._versions = items
            self._fill_versions()

        def failed(exc):
            self.versions_spinner.hide()
            self.status.setText(T("mc_add_offline", "Couldn't load the version list ({error}). Installed "
                                  "versions are still shown.", error=exc))
            self._versions = [{"id": v, "type": "release"} for v in V.installed_versions()
                              if not V.load(v).get("inheritsFrom")]
            self._fill_versions()

        run_async(lambda: V.list_versions(("release", "snapshot", "experimental", "beta", "alpha")),
                  on_done=done, on_error=failed)

    def _fill_versions(self) -> None:
        current = self.version_list.currentItem().data(Qt.ItemDataRole.UserRole) \
            if self.version_list.currentItem() else None
        text = self.search.text().strip().lower()
        kinds = {"release"}
        if self.show_snapshots.isChecked():
            kinds |= {"snapshot", "experimental"}
        if self.show_old.isChecked():
            kinds |= {"beta", "alpha"}
        installed = set(V.installed_versions())
        self.version_list.blockSignals(True)
        self.version_list.clear()
        select_row = -1
        for v in self._versions:
            kind = V.kind_of(v)
            if kind not in kinds or (text and text not in v["id"].lower()):
                continue
            extra = [x for x in (_KIND_LABEL.get(kind, ""), (v.get("releaseTime") or "")[:10]) if x]
            if v["id"] in installed:
                extra.append(T("mc_add_installed", "installed"))
            item = QListWidgetItem(f"{v['id']}    " + ("  ·  ".join(extra)))
            item.setData(Qt.ItemDataRole.UserRole, v["id"])
            self.version_list.addItem(item)
            if v["id"] == current or (current is None and select_row < 0):
                select_row = self.version_list.count() - 1
        self.version_list.blockSignals(False)
        if select_row >= 0:
            self.version_list.setCurrentRow(select_row)
        self._version_changed()

    def _mc(self) -> str:
        item = self.version_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else ""

    def _loader(self) -> str:
        item = self.loader_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else "none"

    def _version_changed(self) -> None:
        self._loader_changed()

    def _loader_changed(self) -> None:
        loader, mc = self._loader(), self._mc()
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

        def done(items):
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
            self._validate()

        run_async(LD.versions_for, loader, mc, on_done=done, on_error=lambda e: done([]))

    def _update_name(self) -> None:
        if self._name_edited:
            return
        if self.mode.value() == "import":
            name = (self._mrpack or {}).get("name", "")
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
            except Exception as exc:
                self.status.setText(T("mc_import_bad", "Not a valid modpack: {error}", error=exc))
        self._update_name()
        self._validate()

    def _validate(self) -> None:
        ok = bool(self.name.text().strip())
        if self.mode.value() == "create":
            ok = ok and bool(self._mc()) and (self._loader() == "none" or self.loader_version.count() > 0)
        else:
            ok = ok and self._mrpack is not None
        self.create_btn.setEnabled(ok)

    def _create(self) -> None:
        name = self.name.text().strip()
        settings = dict(self.ctl.settings)
        if self.mode.value() == "create":
            mc, loader = self._mc(), self._loader()
            lv = self.loader_version.currentData() or ""
            job = lambda progress: create_instance_job(progress, name, mc, loader, lv, settings)  # noqa: E731
        else:
            pack = self._mrpack or {}
            path = Path(self.pack_path.text())
            job = lambda progress: create_instance_job(progress, name, pack["mc"], pack["loader"],  # noqa: E731
                                                       pack["lv"], settings, mrpack=path)
        self.ctl.set_setting("showSnapshots", self.show_snapshots.isChecked())
        self.ctl.set_setting("showOldVersions", self.show_old.isChecked())
        ok, inst = run_with_progress(self, T("mc_creating", "Creating “{name}”…", name=name), job)
        self.ctl.changed()
        if ok and inst is not None:
            self.ctl.select(inst)
            self.accept()
