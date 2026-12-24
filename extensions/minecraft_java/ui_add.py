"""New instance: a version and mod loader, a Modrinth modpack, Better than Adventure!, or a .mrpack file."""

from __future__ import annotations

import functools
import re
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QStackedWidget, QVBoxLayout, QWidget)

from playrax.api import theme
from playrax.api.browser import Browser
from playrax.api.ui import PathField, Segmented
from playrax.api.ui import Card, PlayraxDialog, SearchField, Spinner, button, label, section_label

from . import bta, install as I, instances as IM, java as J, loaders as LD, modrinth as MR, net, tasks, \
    versions as V
from . import icons as mc_icons
from .catalogue import ModpackCatalogue
from .ui_horizon import NewHorizon, create_job as create_horizon_job
from .ui_common import NoteDelegate, T, run_with_progress

ROLE = Qt.ItemDataRole.UserRole
KINDS = ("release", "snapshot", "experimental", "beta", "alpha")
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


def _bta_index(channel: str):
    found, default = bta.versions(channel)
    return found, default, sorted(bta.babric_builds())


def _bta_known(channel: str):
    """The same from the last time, without asking anybody."""
    found, default = bta.versions(channel, known=True)
    return found, default, sorted(bta.babric_builds(known=True)) if found else []


# ── the dialog ───────────────────────────────────────────────────────────────
class AddInstanceDialog(PlayraxDialog):
    _open: "AddInstanceDialog | None" = None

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
        super().__init__(T("mc_add_title", "New Minecraft instance"), parent, size=(1180, 780),
                         subtitle=T("mc_add_subtitle", "A game version with a mod loader, a modpack from "
                                    "Modrinth, Better than Adventure!, or Horizon"))
        self.ctl = ctl
        self._versions: list[dict] = []
        self._name_edited = False
        self._loader_token = 0
        self._supported: set[str] | None = None
        self._supported_token = 0
        self._mrpack: dict | None = None
        self.packs: Browser | None = None
        self._bta_token = 0
        self._bta_babric: set[str] = set()

        top = QHBoxLayout()
        top.setSpacing(10)
        self.mode = Segmented([("create", T("mc_add_create", "Version & loader").replace("&", "&&")),
                               ("modrinth", T("mc_add_modpacks", "Modpacks")),
                               ("bta", T("mc_add_bta", "Better than Adventure!")),
                               ("horizon", "Horizon"),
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
        section_word = label(T("mc_add_section", "Section"))
        name_row.addWidget(section_word)
        self.section = QComboBox()
        self.section.setMinimumWidth(180)
        for s in ctl.sections.all():
            self.section.addItem(s.get("name") or T("mc_section_ungrouped", "Ungrouped"), s["id"])
        idx = self.section.findData(section)
        self.section.setCurrentIndex(idx if idx >= 0 else 0)
        self.section.setVisible(self.section.count() > 1)
        section_word.setVisible(self.section.count() > 1)
        name_row.addWidget(self.section)
        self.body.addLayout(name_row)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_create())
        self.pages.addWidget(self._build_modrinth())
        self.pages.addWidget(self._build_bta())
        self.pages.addWidget(self._build_import())
        self.horizon = NewHorizon(self._pack_chosen)
        self.pages.addWidget(self.horizon)
        self.body.addWidget(self.pages, 1)

        self.status = label("", "muted", wrap=True, size=8.5)
        self.footer.insertWidget(0, self.status, 1)
        self.again = button(T("mc_add_again", "Try again"), icon_name="refresh", on_click=self._try_again)
        self.again.hide()
        self.footer.insertWidget(1, self.again)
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
        self.version_list.setItemDelegate(NoteDelegate(self.version_list))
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
                 "modloader": T("mc_loader_modloader", "Risugami's – the original, alpha to 1.6.2")}
        for key in LD.LOADERS:
            item = QListWidgetItem(QIcon(mc_icons.pixmap(mc_icons.loader_icon_name(key), 28)),
                                   f"{V.LOADER_NAMES[key]}\n{hints[key]}")
            item.setData(ROLE, key)
            item.setToolTip(hints[key])
            item.setSizeHint(QSize(100, 46))
            self.loader_list.addItem(item)
        self.loader_list.setItemDelegate(NoteDelegate(self.loader_list))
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
        """Empty until it is looked at: it starts searching as soon as it is there."""
        page = QWidget()
        self._packs_at = QVBoxLayout(page)
        self._packs_at.setContentsMargins(0, 4, 0, 0)
        return page

    def _show_packs(self) -> None:
        if self.packs is not None:
            return
        self.packs = Browser(ModpackCatalogue(), pick=True)
        self.packs.chosen.connect(self._pack_chosen)
        self.packs.activated.connect(self._create)
        self._packs_at.addWidget(self.packs)

    def _pack_chosen(self) -> None:
        self._update_name()
        self._validate()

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
        theme.styled(self.b_legacy_note, lambda t: f"color:{t.warning};")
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
        self.pages.setCurrentIndex({"create": 0, "modrinth": 1, "bta": 2, "import": 3, "horizon": 4}[mode])
        self._name_edited = bool(self.name.text()) and self._name_edited
        self.create_btn.setText(T("mc_add_do_install", "Install") if mode in ("modrinth",)
                                else T("mc_add_do_create", "Create"))
        if mode == "modrinth":
            self._show_packs()
        if mode == "bta" and not self._bta_versions:
            self._load_bta()
        if mode == "horizon":
            self.horizon.look()
        self._update_name()
        self._validate()

    def _on_name_edited(self, _text: str) -> None:
        self._name_edited = True
        self._validate()

    def _load_versions(self) -> None:
        """What was there the last time at once, and what there is now as soon as that is known."""
        self.again.hide()
        self.status.setText("")
        self._versions = V.known_versions(KINDS)
        self.versions_spinner.setVisible(not self._versions)
        if self._versions:
            self._fill_versions()
        tasks.run(self, V.list_versions, KINDS, on_done=self._got_versions, on_error=self._versions_failed)

    def _got_versions(self, items) -> None:
        self.versions_spinner.hide()
        if [v["id"] for v in items] != [v["id"] for v in self._versions]:
            self._versions = items
            self._fill_versions()

    def _try_again(self) -> None:
        if self.mode.value() == "bta":
            self._load_bta()
        else:
            self._load_versions()
            if self._loader() != "none":
                self._loader_selected()

    def _versions_failed(self, exc) -> None:
        self.versions_spinner.hide()
        self.again.show()
        if self._versions:
            return                               # those of the last time are there to choose from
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
        self.status.setText("")
        self.again.hide()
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
            self.again.show()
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
            item = QListWidgetItem(f"{v['id']}\t" + "  ·  ".join(extra))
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
                  on_error=lambda exc: self._got_loader_versions(token, loader, mc, [], exc))

    def _got_loader_versions(self, token: int, loader: str, mc: str, items: list[str], exc=None) -> None:
        if token != self._loader_token:
            return
        self.loader_spinner.hide()
        self.loader_version.clear()
        for i, v in enumerate(items):
            tag = T("mc_add_recommended", "  (recommended)") if i == 0 else ""
            self.loader_version.addItem(v + tag, v)
        self.loader_version.setEnabled(bool(items))
        if exc is not None:
            self.again.show()
            self.loader_note.setText(T("mc_add_loader_unreached", "{loader}'s server could not be asked: {error}",
                                       loader=V.LOADER_NAMES[loader], error=exc))
        elif not items:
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
        self._validate()

    # Better than Adventure!
    def _load_bta(self) -> None:
        self._bta_token += 1
        token = self._bta_token
        self.b_list.clear()
        self.again.hide()
        self.status.setText("")
        channel = self.b_channel.value() or "release"
        self._bta_versions, self._bta_default, babric = _bta_known(channel)
        self._bta_babric = set(babric)
        self.b_spinner.setVisible(not self._bta_versions)
        if self._bta_versions:
            self._fill_bta()
        tasks.run(self, _bta_index, channel, on_done=lambda res: self._got_bta(token, res),
                  on_error=lambda exc: self._bta_failed(token, exc))

    def _got_bta(self, token: int, result) -> None:
        if token != self._bta_token:
            return
        self.b_spinner.hide()
        now = (self._bta_versions, self._bta_default, sorted(self._bta_babric))
        self._bta_versions, self._bta_default, babric = result
        self._bta_babric = set(babric)
        if now != (self._bta_versions, self._bta_default, sorted(babric)):
            self._fill_bta()

    def _bta_failed(self, token: int, exc) -> None:
        if token == self._bta_token:
            self.b_spinner.hide()
            self.again.show()
            if self._bta_versions:
                return
            self.status.setText(T("mc_bta_failed", "Couldn't reach Better than Adventure!'s server: {error}",
                                  error=exc))

    def _fill_bta(self) -> None:
        channel = self.b_channel.value() or "release"
        self.b_list.blockSignals(True)
        if not isinstance(self.b_list.itemDelegate(), NoteDelegate):
            self.b_list.setItemDelegate(NoteDelegate(self.b_list))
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
            item = QListWidgetItem(f"{v}\t" + "  ·  ".join(notes))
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
            entry = self.packs.entry if self.packs is not None else None
            name = entry.title if entry is not None else ""
        elif mode == "bta":
            v = self._bta_version()
            name = f"Better than Adventure! {v}" if v else ""
        elif mode == "horizon":
            name = "Horizon"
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
            ok = ok and self.packs is not None and self.packs.choice() is not None
        elif mode == "bta":
            ok = ok and bool(self._bta_version())
        elif mode == "horizon":
            ok = ok and self.horizon.found is not None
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
            entry, release = self.packs.choice()
            job = functools.partial(_modrinth_job, name, {"id": entry.id, "title": entry.title, "icon_url": entry.icon,
                                                          "slug": entry.data.get("slug", "")}, release.data, settings)
        elif mode == "bta":
            job = functools.partial(create_bta_job, name, self.b_channel.value() or "release", self._bta_version(),
                                    self.b_babric.isChecked() and self.b_babric.isEnabled(), settings)
        elif mode == "horizon":
            job = functools.partial(create_horizon_job, name)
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
