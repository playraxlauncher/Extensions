"""Instance editor pages for files inside the game directory."""

from __future__ import annotations

import base64
import shutil
import time
import zipfile
from pathlib import Path

from PySide6.QtCore import QByteArray, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QImageReader, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFileDialog, QHBoxLayout,
                               QHeaderView, QLineEdit, QListView, QListWidget, QListWidgetItem, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

import functools

from playrax.api.run import format_last_played, format_size
from playrax.api import icons, theme, tr
from playrax.api.browser import BrowserDialog
from playrax.api.ui import (IconButton, PlayraxDialog, SearchField, alert, ask_text, button, confirm, label,
                                make_menu)

from . import content as C, modrinth as MR, nbt, tasks, versions as V
from .catalogue import ContentCatalogue
from .instances import Instance
from .ui_common import T, run_with_progress

ROLE = Qt.ItemDataRole.UserRole


def _open(path: Path) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class PageBase(QWidget):
    def __init__(self, title: str, subtitle: str = ""):
        super().__init__()
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(22, 14, 22, 18)
        self.lay.setSpacing(10)
        self.lay.addWidget(label(title, "title"))
        self.subtitle = label(subtitle, "muted", wrap=True, size=8.5)
        self.subtitle.setVisible(bool(subtitle))
        self.lay.addWidget(self.subtitle)

    def toolbar(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)
        self.lay.addLayout(row)
        return row


# ── mods / resource packs / shader packs ─────────────────────────────────────
class ContentPage(PageBase):
    def __init__(self, ctl, inst: Instance, kind: C.Kind):
        subtitles = {
            "mod": T("mc_mods_sub", "Tick a mod to enable it. Disabled mods stay in the folder with a .disabled "
                     "suffix. Drop .jar files here to add them."),
            "resourcepack": T("mc_rp_sub", "Resource packs change textures and sounds – turn them on in-game under "
                              "Options → Resource Packs."),
            "shader": T("mc_sp_sub", "Shader packs need Iris (Fabric/Quilt) or Oculus (Forge) installed as a mod, "
                        "or OptiFine."),
        }
        super().__init__(T(f"mc_kind_{kind.key}", kind.title), subtitles.get(kind.key, ""))
        self.ctl, self.inst, self.kind = ctl, inst, kind
        self.folder = inst.game_dir / kind.folder
        self._items: dict[str, C.ContentFile] = {}
        self._loading = False
        self.setAcceptDrops(True)

        bar = self.toolbar()
        self.search = SearchField(T("mc_filter", "Filter…"))
        self.search.textChanged.connect(self._filter)
        bar.addWidget(self.search, 1)
        dl = button(T("mc_download_kind", "Download {kind}", kind=T(f"mc_kind_{kind.key}", kind.title).lower()), "primary",
                    icon_name="download", on_click=self._browse)
        bar.addWidget(dl)
        bar.addWidget(button(T("mc_add_files", "Add files…"), icon_name="plus", on_click=self._add_files))
        self.update_btn = button(T("mc_check_updates", "Check for updates"), icon_name="refresh",
                                 on_click=self._check_updates)
        bar.addWidget(self.update_btn)
        folder = IconButton("folder", T("mc_open_folder", "Open folder"), 34)
        folder.clicked.connect(lambda: (self.folder.mkdir(parents=True, exist_ok=True), _open(self.folder)))
        bar.addWidget(folder)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels([T("mc_col_name", "Name"), T("mc_col_version", "Version"),
                                   T("mc_col_file", "File")])
        self.tree.setRootIsDecorated(False)
        self.tree.setIconSize(QSize(28, 28))
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        hdr = self.tree.header()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        self.tree.setColumnWidth(2, 260)
        self.tree.itemChanged.connect(self._item_changed)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.tree.itemDoubleClicked.connect(lambda it, _c: self._toggle([it]))
        self.lay.addWidget(self.tree, 1)

        bottom = QHBoxLayout()
        self.count = label("", "muted", size=8.5)
        bottom.addWidget(self.count, 1)
        self.fix_btn = button(T("mc_fix_generation", "Get matching builds"), icon_name="refresh",
                              on_click=self._fix_generation)
        self.fix_btn.setToolTip(T("mc_fix_generation_tip", "Replace the mods built for the other Ornithe mappings "
                                  "with builds of the same mods for this instance, from Modrinth"))
        self.fix_btn.hide()
        bottom.addWidget(self.fix_btn)
        bottom.addWidget(button(T("mc_enable", "Enable"), on_click=lambda: self._set_selected(True)))
        bottom.addWidget(button(T("mc_disable", "Disable"), on_click=lambda: self._set_selected(False)))
        bottom.addWidget(button(T("mc_remove", "Remove"), "danger", icon_name="trash", on_click=self._remove))
        self.lay.addLayout(bottom)
        self.refresh()

    # ── loading ──
    def refresh(self) -> None:
        if self._loading:
            return
        self._loading = True
        generation = self.inst.ornithe_generation if self.kind.key == "mod" and self.inst.loader[0] == "ornithe" else 0
        bta_build = self.inst.loader[1] if self.kind.key == "mod" and self.inst.is_bta else ""
        tasks.run(self, _describe_all, self.folder, self.kind, generation, bta_build, on_done=self._loaded,
                  on_error=self._load_failed)

    def _loaded(self, items) -> None:
        self._loading = False
        self._populate(items)

    def _load_failed(self, exc) -> None:
        self._loading = False
        self.count.setText(str(exc))

    def _populate(self, items: list[C.ContentFile]) -> None:
        chosen = {it.data(0, ROLE) for it in self._selected()}
        where = self.tree.verticalScrollBar().value()
        self.tree.blockSignals(True)
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        self._items = {}
        placeholder = icons.icon("cube" if self.kind.key == "mod" else "image", 28)
        for f in items:
            it = QTreeWidgetItem([f.name, f.version, C.base_name(f.path.name)])
            it.setData(0, ROLE, str(f.path))
            it.setCheckState(0, Qt.CheckState.Checked if f.enabled else Qt.CheckState.Unchecked)
            it.setIcon(0, QIcon(str(f.icon)) if f.icon else placeholder)
            tip = "\n".join(x for x in (f.name, f.authors and T("mc_by", "by {who}", who=f.authors),
                                        f.description) if x)
            other_bta = f.extra.get("wrong_bta")
            if other_bta:
                warning = T("mc_wrong_bta", "Made for BTA {other} – this instance is {mine}, and BTA mods only "
                            "load on the build they were made for. Remove it, or download a build of it for "
                            "{mine}.", other=other_bta, mine=self.inst.loader[1])
                tip = f"{warning}\n\n{tip}"
                it.setIcon(1, icons.icon("warning", 14))
            built = f.extra.get("wrong_generation")
            if built:
                warning = T("mc_wrong_generation", "Built for Ornithe mappings generation {built} – this instance "
                            "uses generation {gen}, so it will not load. Get a build for generation {gen}, or "
                            "switch the instance under Version.", built=built, gen=3 - built)
                tip = f"{warning}\n\n{tip}"
                it.setIcon(1, icons.icon("warning", 14))
            it.setToolTip(0, tip)
            it.setToolTip(2, str(f.path))
            self._paint_row(it, f)
            self.tree.addTopLevelItem(it)
            self._items[str(f.path)] = f
            if it.data(0, ROLE) in chosen:
                it.setSelected(True)
        self.tree.setSortingEnabled(True)
        self.tree.verticalScrollBar().setValue(where)
        self.tree.blockSignals(False)
        self._say_count()
        self._filter()

    def _paint_row(self, item: QTreeWidgetItem, f: C.ContentFile) -> None:
        wrong = f.extra.get("wrong_bta") or f.extra.get("wrong_generation")
        for col in range(3):
            if not f.enabled:
                item.setForeground(col, self.palette().placeholderText())
            else:
                item.setForeground(col, QColor(theme.current().warning) if wrong else self.palette().text())

    def _say_count(self) -> None:
        items = list(self._items.values())
        enabled = sum(1 for f in items if f.enabled)
        text = T("mc_count", "{n} installed · {e} enabled", n=len(items), e=enabled)
        wrong = sum(1 for f in items if f.extra.get("wrong_generation") and f.enabled)
        other_bta = sum(1 for f in items if f.extra.get("wrong_bta") and f.enabled)
        if other_bta:
            text += "  ·  " + T("mc_count_wrong_bta", "{n} made for another BTA build – hover them", n=other_bta)
        if wrong:
            text += "  ·  " + T("mc_count_wrong_gen", "{n} built for the other Ornithe mappings – hover them",
                                n=wrong)
        self.fix_btn.setVisible(bool(wrong))
        self.count.setText(text)

    def _filter(self) -> None:
        text = self.search.text().strip().lower()
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            it.setHidden(bool(text) and text not in it.text(0).lower() and text not in it.text(2).lower())

    # ── actions ──
    def _selected(self) -> list[QTreeWidgetItem]:
        return self.tree.selectedItems()

    def _item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if column != 0:
            return
        self._switch([item], item.checkState(0) == Qt.CheckState.Checked)

    def _toggle(self, items: list[QTreeWidgetItem]) -> None:
        for it in items:
            self._switch([it], it.data(0, ROLE).endswith(C.DISABLED))

    def _set_selected(self, enabled: bool) -> None:
        self._switch(self._selected(), enabled)

    def _switch(self, items: list[QTreeWidgetItem], enabled: bool) -> None:
        """Turn some on or off, and change only their rows.

        Reading the folder again means opening every jar in it, and a list
        filled again has lost where somebody was and what they had selected.
        """
        problem = ""
        self.tree.blockSignals(True)
        for it in items:
            old = it.data(0, ROLE)
            f = self._items.get(old)
            try:
                path = C.set_enabled(Path(old), enabled)
            except OSError as exc:
                problem = str(exc)
                it.setCheckState(0, Qt.CheckState.Unchecked if enabled else Qt.CheckState.Checked)
                continue
            it.setData(0, ROLE, str(path))
            it.setToolTip(2, str(path))
            it.setCheckState(0, Qt.CheckState.Checked if enabled else Qt.CheckState.Unchecked)
            if f is not None:
                f.path, f.enabled = path, enabled
                self._items[str(path)] = self._items.pop(old)
                self._paint_row(it, f)
        self.tree.blockSignals(False)
        self._say_count()
        if problem:
            alert(self, T("mc_failed_title", "Something went wrong"), problem, kind="error")

    def _remove(self) -> None:
        items = self._selected()
        if not items:
            return
        names = ", ".join(it.text(0) for it in items[:5]) + ("…" if len(items) > 5 else "")
        if not confirm(self, T("mc_remove_title", "Remove {n} item(s)?", n=len(items)), names,
                       ok_text=T("mc_remove", "Remove"), danger=True):
            return
        for it in items:
            p = Path(it.data(0, ROLE))
            C.throw_away(self.folder, p)
        self.refresh()

    def _menu(self, pos) -> None:
        items = self._selected()
        if not items:
            return
        menu = make_menu(self)
        menu.addAction(T("mc_enable", "Enable")).triggered.connect(lambda: self._set_selected(True))
        menu.addAction(T("mc_disable", "Disable")).triggered.connect(lambda: self._set_selected(False))
        if len(items) == 1:
            f = self._items.get(items[0].data(0, ROLE))
            if f and f.project_id:
                menu.addAction(icons.icon("external", 14), T("mc_open_modrinth", "Open on Modrinth")).triggered \
                    .connect(lambda: QDesktopServices.openUrl(QUrl(f"https://modrinth.com/project/{f.project_id}")))
            menu.addAction(icons.icon("folder", 14), T("mc_show_file", "Show in folder")).triggered.connect(
                lambda: _open(self.folder))
        menu.addSeparator()
        menu.addAction(icons.icon("trash", 14), T("mc_remove", "Remove")).triggered.connect(self._remove)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _copy_in(self, files: list[Path]) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        added = 0
        for f in files:
            if f.is_file() and f.name.lower().endswith(self.kind.exts):
                shutil.copy2(f, self.folder / f.name)
                added += 1
        if added:
            self.refresh()
        else:
            alert(self, T("mc_nothing_added", "Nothing added"),
                  T("mc_wrong_type", "Only {exts} files can be added here.", exts=", ".join(self.kind.exts)))

    def _add_files(self) -> None:
        pattern = " ".join(f"*{e}" for e in self.kind.exts)
        files, _ = QFileDialog.getOpenFileNames(self, T("mc_add_files", "Add files…"), str(Path.home()),
                                                f"{T(f'mc_kind_{self.kind.key}', self.kind.title)} ({pattern});;All files (*)")
        if files:
            self._copy_in([Path(f) for f in files])

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self._copy_in([Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()])

    def _browse(self) -> None:
        if self.inst.is_bta and not self.inst.has_babric and self.kind.key == "mod":
            alert(self, T("mc_bta_needs_babric", "Mods need BTA Babric"),
                  T("mc_bta_needs_babric_text", "Better than Adventure! runs mods through BTA Babric. Turn it on "
                    "under Version, then come back here."))
            return
        loader = V.LOADER_NAMES.get(self.inst.loader[0], self.inst.loader[0])
        dlg = BrowserDialog(T("mc_browser_title", "{kind} for {name}", kind=T(f"mc_kind_{self.kind.key}", self.kind.title), name=self.inst.name),
                            ContentCatalogue(self.inst, self.kind, int(self.ctl.settings.get("downloadWorkers") or 8)),
                            self.window(), subtitle=f"Minecraft {self.inst.mc_version} · {loader}")
        dlg.exec()
        if dlg.changed:
            self.refresh()
        dlg.deleteLater()

    def _fix_generation(self) -> None:
        paths = [f.path for f in self._items.values() if f.extra.get("wrong_generation") and f.path.is_file()]
        if not paths:
            return
        ok, result = run_with_progress(self.window(), T("mc_fixing_generation", "Finding matching builds…"),
                                       functools.partial(_fix_generation_job, self.inst, paths))
        if ok:
            replaced, problems = result
            text = T("mc_fixed_generation", "Replaced: {names}", names=", ".join(replaced) or "–")
            if problems:
                text += "\n\n" + "\n".join(problems)
            alert(self, T("mc_fix_generation", "Get matching builds"), text)
        self.refresh()

    def _check_updates(self) -> None:
        ok, updates = run_with_progress(self.window(), T("mc_checking_updates", "Checking Modrinth for updates…"),
                                        functools.partial(_check_updates_job, self.inst, self.kind))
        if not ok:
            return
        if not updates:
            alert(self, T("mc_up_to_date", "Everything is up to date"),
                  T("mc_up_to_date_text", "No newer versions for Minecraft {mc} were found on Modrinth.",
                    mc=self.inst.mc_version))
            return
        dlg = PlayraxDialog(T("mc_updates_title", "{n} update(s) available", n=len(updates)), self.window(),
                            size=(620, 460))
        lst = QListWidget()
        for path, ver in updates:
            old = self._items.get(str(path))
            it = QListWidgetItem(f"{old.name if old else path.name}:  {old.version if old else ''}  →  "
                                 f"{ver.get('version_number', '')}")
            it.setCheckState(Qt.CheckState.Checked)
            it.setData(ROLE, (str(path), ver))
            lst.addItem(it)
        dlg.body.addWidget(lst)
        dlg.add_footer_button(T("mc_cancel", "Cancel"), on_click=dlg.reject)
        dlg.add_footer_button(T("mc_update_selected", "Update selected"), "primary", on_click=dlg.accept)
        if dlg.exec() != PlayraxDialog.DialogCode.Accepted:
            return
        chosen = [lst.item(i).data(ROLE) for i in range(lst.count())
                  if lst.item(i).checkState() == Qt.CheckState.Checked]
        dlg.deleteLater()
        if chosen:
            run_with_progress(self.window(), T("mc_updating", "Updating…"),
                              functools.partial(_update_job, self.inst, self.kind, chosen))
        self.refresh()


# ── worlds ───────────────────────────────────────────────────────────────────
class WorldsPage(PageBase):
    def __init__(self, ctl, inst: Instance):
        super().__init__(T("mc_worlds", "Worlds"))
        self.inst = inst
        self.saves = inst.game_dir / "saves"
        bar = self.toolbar()
        bar.addWidget(button(T("mc_world_import", "Import world…"), icon_name="upload", on_click=self._import))
        bar.addWidget(button(T("mc_world_backup", "Back up"), icon_name="download", on_click=self._backup))
        bar.addStretch()
        folder = IconButton("folder", T("mc_open_folder", "Open folder"), 34)
        folder.clicked.connect(lambda: (self.saves.mkdir(parents=True, exist_ok=True), _open(self.saves)))
        bar.addWidget(folder)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([T("mc_col_name", "Name"), T("mc_col_mode", "Mode"),
                                   T("mc_col_last_played", "Last played"), T("mc_col_version", "Version"),
                                   T("mc_col_folder", "Folder")])
        self.tree.setRootIsDecorated(False)
        self.tree.setIconSize(QSize(32, 32))
        hdr = self.tree.header()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        self.tree.setColumnWidth(4, 220)
        self.tree.itemDoubleClicked.connect(lambda it, _c: _open(Path(it.data(0, ROLE))))
        self.lay.addWidget(self.tree, 1)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(button(T("mc_copy_seed", "Copy seed"), icon_name="copy", on_click=self._copy_seed))
        row.addWidget(button(T("mc_rename", "Rename…"), icon_name="pencil", on_click=self._rename))
        row.addWidget(button(T("mc_duplicate", "Duplicate"), icon_name="copy", on_click=self._duplicate))
        row.addWidget(button(T("mc_delete", "Delete…"), "danger", icon_name="trash", on_click=self._delete))
        self.lay.addLayout(row)
        self.refresh()

    def refresh(self) -> None:
        tasks.run(self, _list_worlds, self.saves, on_done=self._populate,
                  on_error=lambda exc: alert(self, T("mc_failed_title", "Something went wrong"), str(exc),
                                             kind="error"))

    def _populate(self, worlds) -> None:
        self.tree.clear()
        for d, info in worlds:
            mode = info.get("mode", "") + (" (Hardcore)" if info.get("hardcore") else "")
            it = QTreeWidgetItem([info.get("name") or d.name, mode, format_last_played(info.get("last_played")),
                                  str(info.get("version") or ""), d.name])
            it.setData(0, ROLE, str(d))
            it.setData(1, ROLE, info.get("seed"))
            icon = d / "icon.png"
            it.setIcon(0, QIcon(str(icon)) if icon.exists() else icons.icon("globe", 32))
            self.tree.addTopLevelItem(it)
        if not worlds:
            it = QTreeWidgetItem([T("mc_no_worlds", "No worlds yet – they appear here after you create one "
                                    "in-game.")])
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            self.tree.addTopLevelItem(it)

    def _current(self) -> Path | None:
        it = self.tree.currentItem()
        return Path(it.data(0, ROLE)) if it and it.data(0, ROLE) else None

    def _copy_seed(self) -> None:
        it = self.tree.currentItem()
        if it and it.data(1, ROLE) is not None:
            QApplication.clipboard().setText(str(it.data(1, ROLE)))

    def _rename(self) -> None:
        d = self._current()
        if d is None:
            return
        name = ask_text(self, T("mc_rename_world", "Rename world"), T("mc_rename_prompt", "New name:"),
                        self.tree.currentItem().text(0))
        if name:
            try:
                nbt.rename_world(d, name)
            except Exception as exc:
                alert(self, T("mc_failed_title", "Something went wrong"), str(exc), kind="error")
            self.refresh()

    def _duplicate(self) -> None:
        d = self._current()
        if d is None:
            return
        target = d.with_name(d.name + " - copy")
        n = 2
        while target.exists():
            target = d.with_name(f"{d.name} - copy {n}")
            n += 1

        def job(progress):
            shutil.copytree(d, target, ignore=shutil.ignore_patterns("session.lock"))
            nbt.rename_world(target, nbt.world_info(d).get("name", d.name) + " (copy)")

        run_with_progress(self.window(), T("mc_copying_world", "Copying world…"), job)
        self.refresh()

    def _backup(self) -> None:
        d = self._current()
        if d is None:
            return
        dest_dir = self.inst.game_dir / "backups"
        dest = dest_dir / f"{d.name} {time.strftime('%Y-%m-%d %H-%M-%S')}.zip"

        def job(progress):
            dest_dir.mkdir(parents=True, exist_ok=True)
            files = [p for p in d.rglob("*") if p.is_file() and p.name != "session.lock"]
            progress.stage(T("mc_backing_up", "Backing up {name}", name=d.name), len(files))
            with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
                for p in files:
                    progress.check()
                    zf.write(p, Path(d.name) / p.relative_to(d))
                    progress.step()
            return dest

        ok, path = run_with_progress(self.window(), T("mc_backup_title", "Backing up world…"), job)
        if ok:
            alert(self, T("mc_backup_done", "Backup created"), str(path))

    def _import(self) -> None:
        file, _ = QFileDialog.getOpenFileName(self, T("mc_world_import", "Import world…"), str(Path.home()),
                                              "World archives (*.zip);;All files (*)")
        if not file:
            return
        saves = self.saves

        def job(progress):
            with zipfile.ZipFile(file) as zf:
                names = zf.namelist()
                level = min((n for n in names if n.endswith("level.dat")), key=len, default=None)
                if level is None:
                    raise ValueError(T("mc_not_a_world", "This archive has no level.dat – it isn't a world."))
                prefix = level[: -len("level.dat")]
                target = saves / (Path(prefix.rstrip("/")).name or Path(file).stem)
                n = 2
                base = target
                while target.exists():
                    target = base.with_name(f"{base.name} ({n})")
                    n += 1
                for info in zf.infolist():
                    if not info.filename.startswith(prefix) or info.is_dir():
                        continue
                    rel = Path(info.filename[len(prefix):])
                    if rel.is_absolute() or ".." in rel.parts:
                        continue
                    out = target / rel
                    out.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as src, open(out, "wb") as dst:
                        shutil.copyfileobj(src, dst)

        run_with_progress(self.window(), T("mc_importing_world", "Importing world…"), job)
        self.refresh()

    def _delete(self) -> None:
        d = self._current()
        if d is None:
            return
        if confirm(self, T("mc_delete_world", "Delete world?"),
                   T("mc_delete_world_text", "“{name}” will be moved to the trash.",
                     name=self.tree.currentItem().text(0)), ok_text=T("mc_delete_ok", "Delete"), danger=True):
            C.trash(d)
            self.refresh()


# ── servers ──────────────────────────────────────────────────────────────────
class ServersPage(PageBase):
    def __init__(self, ctl, inst: Instance):
        super().__init__(T("mc_servers", "Servers"),
                         T("mc_servers_sub", "The multiplayer server list. Offline accounts can only join servers "
                           "running in offline mode (or LAN worlds)."))
        self.path = inst.game_dir / "servers.dat"
        self.list = QListWidget()
        self.list.setIconSize(QSize(32, 32))
        self.list.itemDoubleClicked.connect(lambda _: self._edit())
        self.lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.addWidget(button(T("mc_add", "Add…"), icon_name="plus", on_click=self._add))
        row.addWidget(button(T("mc_edit", "Edit…"), icon_name="pencil", on_click=self._edit))
        row.addWidget(button(T("mc_move_up", "Move up"), on_click=lambda: self._move(-1)))
        row.addWidget(button(T("mc_move_down", "Move down"), on_click=lambda: self._move(1)))
        row.addStretch()
        row.addWidget(button(T("mc_remove", "Remove"), "danger", icon_name="trash", on_click=self._remove))
        self.lay.addLayout(row)
        self.servers = nbt.read_servers(self.path)
        self._fill()

    def _fill(self, select: int = -1) -> None:
        self.list.clear()
        for s in self.servers:
            it = QListWidgetItem(f"{s.get('name', '')}\n{s.get('ip', '')}")
            icon = s.get("icon")
            pix = QPixmap()
            if icon:
                try:
                    pix.loadFromData(QByteArray(base64.b64decode(icon)))
                except ValueError:
                    pass
            it.setIcon(QIcon(pix) if not pix.isNull() else icons.icon("globe", 32))
            self.list.addItem(it)
        if 0 <= select < self.list.count():
            self.list.setCurrentRow(select)

    def _save(self) -> None:
        try:
            nbt.write_servers(self.path, self.servers)
        except OSError as exc:
            alert(self, T("mc_failed_title", "Something went wrong"), str(exc), kind="error")

    def _dialog(self, name: str = "", ip: str = "") -> tuple[str, str] | None:
        dlg = PlayraxDialog(T("mc_server", "Server"), self.window(), size=(440, 0))
        n = QLineEdit(name)
        n.setPlaceholderText(T("mc_server_name", "Server name"))
        a = QLineEdit(ip)
        a.setPlaceholderText(T("mc_server_address", "Address, e.g. play.example.net"))
        dlg.body.addWidget(label(T("mc_server_name", "Server name")))
        dlg.body.addWidget(n)
        dlg.body.addWidget(label(T("mc_server_address_label", "Address")))
        dlg.body.addWidget(a)
        dlg.add_footer_button(T("mc_cancel", "Cancel"), on_click=dlg.reject)
        dlg.add_footer_button(T("mc_save", "Save"), "primary", on_click=dlg.accept).setDefault(True)
        dlg.adjustSize()
        if dlg.exec() and a.text().strip():
            return n.text().strip() or a.text().strip(), a.text().strip()
        return None

    def _add(self) -> None:
        res = self._dialog()
        if res:
            self.servers.append({"name": res[0], "ip": res[1]})
            self._save()
            self._fill(len(self.servers) - 1)

    def _edit(self) -> None:
        row = self.list.currentRow()
        if row < 0:
            return
        s = self.servers[row]
        res = self._dialog(s.get("name", ""), s.get("ip", ""))
        if res:
            s["name"], s["ip"] = res
            self._save()
            self._fill(row)

    def _move(self, delta: int) -> None:
        row = self.list.currentRow()
        new = row + delta
        if row < 0 or not 0 <= new < len(self.servers):
            return
        self.servers[row], self.servers[new] = self.servers[new], self.servers[row]
        self._save()
        self._fill(new)

    def _remove(self) -> None:
        row = self.list.currentRow()
        if row >= 0:
            del self.servers[row]
            self._save()
            self._fill(min(row, len(self.servers) - 1))


# ── screenshots ──────────────────────────────────────────────────────────────
class ScreenshotsPage(PageBase):
    def __init__(self, ctl, inst: Instance):
        super().__init__(T("mc_screenshots", "Screenshots"))
        self.folder = inst.game_dir / "screenshots"
        bar = self.toolbar()
        self.count = label("", "muted", size=8.5)
        bar.addWidget(self.count, 1)
        bar.addWidget(button(T("mc_copy_image", "Copy image"), icon_name="copy", on_click=self._copy))
        bar.addWidget(button(T("mc_delete", "Delete…"), "danger", icon_name="trash", on_click=self._delete))
        folder = IconButton("folder", T("mc_open_folder", "Open folder"), 34)
        folder.clicked.connect(lambda: (self.folder.mkdir(parents=True, exist_ok=True), _open(self.folder)))
        bar.addWidget(folder)
        self.list = QListWidget()
        self.list.setViewMode(QListView.ViewMode.IconMode)
        self.list.setIconSize(QSize(240, 135))
        self.list.setGridSize(QSize(256, 170))
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setMovement(QListView.Movement.Static)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setWordWrap(True)
        self.list.itemDoubleClicked.connect(lambda it: _open(Path(it.data(ROLE))))
        self.lay.addWidget(self.list, 1)
        self.refresh()

    def refresh(self) -> None:
        folder = self.folder

        def load():
            files = sorted((p for p in folder.glob("*.png")), key=lambda p: -p.stat().st_mtime) \
                if folder.is_dir() else []
            out = []
            for p in files[:300]:
                reader = QImageReader(str(p))
                size = reader.size()
                if size.isValid():
                    reader.setScaledSize(size.scaled(QSize(240, 135), Qt.AspectRatioMode.KeepAspectRatio))
                out.append((p, reader.read()))
            return out, len(files)

        def done(result):
            shots, total = result
            self.list.clear()
            for p, img in shots:
                it = QListWidgetItem(QIcon(QPixmap.fromImage(img)), p.stem)
                it.setData(ROLE, str(p))
                it.setToolTip(f"{p.name}\n{format_size(p.stat().st_size)}")
                self.list.addItem(it)
            self.count.setText(T("mc_shots_count", "{n} screenshots", n=total) if total else
                               T("mc_no_shots", "No screenshots yet – press F2 in-game."))

        tasks.run(self, load, on_done=done)

    def _copy(self) -> None:
        it = self.list.currentItem()
        if it:
            QApplication.clipboard().setPixmap(QPixmap(it.data(ROLE)))

    def _delete(self) -> None:
        items = self.list.selectedItems()
        if items and confirm(self, T("mc_delete_shots", "Delete {n} screenshot(s)?", n=len(items)),
                             T("mc_to_trash", "They will be moved to the trash."),
                             ok_text=T("mc_delete_ok", "Delete"), danger=True):
            for it in items:
                C.trash(Path(it.data(ROLE)))
            self.refresh()



# ── worker-side jobs (no widgets in here) ────────────────────────────────────
def _describe_all(folder: Path, kind: C.Kind, generation: int = 0, bta_build: str = "") -> list[C.ContentFile]:
    out = []
    want = None
    if bta_build:
        from . import bta
        want = bta.version_tuple(bta_build)[:2]
    for p in C.list_files(folder, kind):
        item = C.describe(folder, p)
        if want is not None:
            named = MR.bta_build_named(p.name, item.name, own_version=item.version)
            if named is not None and named != tuple(want):
                item.extra["wrong_bta"] = f"{named[0]}.{named[1]}"
        if generation and p.is_file():
            built = C.mapping_generation(p)
            if built and built != generation:
                item.extra["wrong_generation"] = built
        out.append(item)
    return out


def _list_worlds(saves: Path) -> list:
    out = []
    if saves.is_dir():
        for d in saves.iterdir():
            if d.is_dir() and (d / "level.dat").exists():
                try:
                    out.append((d, nbt.world_info(d)))
                except Exception:
                    out.append((d, {"name": d.name}))
    return sorted(out, key=lambda x: -(x[1].get("last_played") or 0))


def _fix_generation_job(inst: Instance, paths: list, progress):
    the_plan = MR.matching_generation(inst, paths, progress)
    titles = MR.execute(inst, the_plan, progress) if the_plan.items else []
    return titles, the_plan.problems


def _check_updates_job(inst: Instance, kind: C.Kind, progress) -> list:
    progress.stage(tr("mc_m_asking"))
    return MR.check_updates(inst, kind)


def _update_job(inst: Instance, kind: C.Kind, chosen: list, progress) -> list[str]:
    requests = []
    for path, ver in chosen:
        requests.append((kind, {"id": ver.get("project_id", ""), "title": Path(path).name}, ver))
    the_plan = MR.plan(inst, requests, progress)
    return MR.execute(inst, the_plan, progress)
