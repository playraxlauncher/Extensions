"""Modrinth browser: search and install mods, resource packs and shader packs."""

from __future__ import annotations

import hashlib
import logging
import re
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QImage, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QSplitter, QTextBrowser, QVBoxLayout, QWidget)

from playrax.api import run_async
from playrax.api import ui as theme
from playrax.api.ui import ElidedLabel, PlayraxDialog, SearchField, Spinner, button, label

from . import content as C, modrinth as MR, net, versions as V
from .instances import Instance
from .ui_common import T, run_with_progress

log = logging.getLogger("playrax.ext.minecraft_java")
ROLE = Qt.ItemDataRole.UserRole
ICON_CACHE = V.CACHE_DIR / "icons"


def _short(n: int) -> str:
    for unit, div in (("M", 1_000_000), ("k", 1_000)):
        if n >= div:
            return f"{n / div:.1f}".rstrip("0").rstrip(".") + unit
    return str(n)


class IconLoader(QObject):
    """Fetches (and disk-caches) project icons without tying up the app's worker pool."""
    loaded = Signal(str, QImage)
    _pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="mr-icons")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mem: dict[str, QImage] = {}
        self._pending: set[str] = set()

    def get(self, url: str) -> QImage | None:
        if not url:
            return None
        if url in self._mem:
            return self._mem[url]
        if url not in self._pending:
            self._pending.add(url)
            self._pool.submit(self._fetch, url)
        return None

    def _fetch(self, url: str) -> None:
        path = ICON_CACHE / hashlib.sha1(url.encode()).hexdigest()
        img = QImage()
        try:
            if not path.exists():
                ICON_CACHE.mkdir(parents=True, exist_ok=True)
                net.download(net.Job(url, path))
            img = QImage(str(path))
            if not img.isNull():
                img = img.scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        except Exception as exc:
            log.debug("icon %s: %s", url, exc)
        try:
            self.loaded.emit(url, img)
        except RuntimeError:
            pass

    def store(self, url: str, img: QImage) -> None:
        self._pending.discard(url)
        self._mem[url] = img


class ResultRow(QWidget):
    def __init__(self, hit: dict, installed: bool):
        super().__init__()
        self.hit = hit
        self.setFixedHeight(78)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(10)
        self.icon = QLabel()
        self.icon.setFixedSize(48, 48)
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(1)
        head = QHBoxLayout()
        head.setSpacing(6)
        title = ElidedLabel(hit.get("title", ""))
        f = title.font()
        f.setWeight(QFont.Weight.DemiBold)
        f.setPointSizeF(10.5)
        title.setFont(f)
        head.addWidget(title, 1)
        if installed:
            badge = label(T("mc_installed", "Installed"), size=8, bold=True)
            badge.setStyleSheet(f"color:{theme.current().success};")
            head.addWidget(badge)
        col.addLayout(head)
        desc = label(hit.get("description", ""), "muted", wrap=True, size=8.5)
        desc.setFixedHeight(32)
        desc.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        col.addWidget(desc)
        meta = label(T("mc_hit_meta", "by {author}  ·  {dl} downloads  ·  {fol} followers",
                       author=hit.get("author", "?"), dl=_short(int(hit.get("downloads", 0))),
                       fol=_short(int(hit.get("follows", 0)))), "muted", size=8)
        col.addWidget(meta)
        lay.addLayout(col, 1)

    def set_icon(self, img: QImage) -> None:
        if not img.isNull():
            self.icon.setPixmap(QPixmap.fromImage(img).scaled(48, 48, Qt.AspectRatioMode.KeepAspectRatio,
                                                              Qt.TransformationMode.SmoothTransformation))


class ModrinthBrowser(PlayraxDialog):
    PAGE = 30

    def __init__(self, ctl, inst: Instance, kind: C.Kind, parent=None):
        super().__init__(T("mc_browser_title", "Download {kind} – {name}", kind=kind.title.lower(), name=inst.name),
                         parent, size=(1120, 760),
                         subtitle=T("mc_browser_sub", "From Modrinth · Minecraft {mc} · {loader}", mc=inst.mc_version,
                                    loader=V.LOADER_NAMES.get(inst.loader[0], inst.loader[0])))
        self.ctl, self.inst, self.kind = ctl, inst, kind
        self.icons = IconLoader(self)
        self.icons.loaded.connect(self._icon_loaded)
        self._rows: dict[str, list[ResultRow]] = {}
        self._offset = 0
        self._total = 0
        self._loading = False
        self._token = 0
        self._project: dict | None = None
        self._installed = MR.installed_projects(inst, kind)
        self.body.setContentsMargins(18, 12, 18, 12)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.search = SearchField(T("mc_browser_search", "Search Modrinth…"))
        self.search.returnPressed.connect(self._new_search)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(350)
        self._debounce.timeout.connect(self._new_search)
        self.search.textChanged.connect(lambda _: self._debounce.start())
        bar.addWidget(self.search, 1)
        self.category = QComboBox()
        self.category.addItem(T("mc_all_categories", "All categories"), "")
        self.category.currentIndexChanged.connect(self._new_search)
        bar.addWidget(self.category)
        self.sort = QComboBox()
        for key, text in MR.SORTS:
            self.sort.addItem(T(f"mc_sort_{key}", text), key)
        self.sort.currentIndexChanged.connect(self._new_search)
        bar.addWidget(self.sort)
        self.compatible = QCheckBox(T("mc_only_compatible", "Only for {mc}", mc=inst.mc_version))
        self.compatible.setChecked(kind.mc_filter_default)
        self.compatible.toggled.connect(self._new_search)
        bar.addWidget(self.compatible)
        self.body.addLayout(bar)

        split = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.results = QListWidget()
        self.results.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.results.currentItemChanged.connect(lambda cur, _p: self._select(cur))
        self.results.verticalScrollBar().valueChanged.connect(self._maybe_more)
        ll.addWidget(self.results, 1)
        self.result_status = label("", "muted", size=8.5)
        ll.addWidget(self.result_status)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(12, 0, 0, 0)
        rl.setSpacing(8)
        head = QHBoxLayout()
        self.d_icon = QLabel()
        self.d_icon.setFixedSize(64, 64)
        head.addWidget(self.d_icon)
        hcol = QVBoxLayout()
        self.d_title = label("", size=14, bold=True)
        self.d_title.setWordWrap(True)
        hcol.addWidget(self.d_title)
        self.d_summary = label("", "muted", wrap=True)
        hcol.addWidget(self.d_summary)
        head.addLayout(hcol, 1)
        rl.addLayout(head)
        vrow = QHBoxLayout()
        vrow.setSpacing(8)
        self.d_versions = QComboBox()
        self.d_versions.setMinimumWidth(240)
        vrow.addWidget(self.d_versions, 1)
        self.d_spinner = Spinner(18)
        self.d_spinner.hide()
        vrow.addWidget(self.d_spinner)
        self.d_install = button(T("mc_install", "Install"), "primary", icon_name="download", on_click=self._install)
        vrow.addWidget(self.d_install)
        orow = QHBoxLayout()
        orow.setSpacing(8)
        self.d_deps = QCheckBox(T("mc_with_deps", "Also install required mods"))
        self.d_deps.setChecked(True)
        self.d_deps.setVisible(kind.key == "mod")
        orow.addWidget(self.d_deps)
        orow.addStretch()
        self.d_page = button(T("mc_open_page", "Modrinth page"), icon_name="external", on_click=self._open_page)
        orow.addWidget(self.d_page)
        rl.addLayout(vrow)
        rl.addLayout(orow)
        self.d_note = label("", "muted", wrap=True, size=8.5)
        rl.addWidget(self.d_note)
        self.d_body = QTextBrowser()
        self.d_body.setOpenExternalLinks(True)
        self.d_body.setOpenLinks(True)
        rl.addWidget(self.d_body, 1)
        split.addWidget(right)
        left.setMinimumWidth(380)
        right.setMinimumWidth(420)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        split.setSizes([440, 640])
        self.body.addWidget(split, 1)
        self._set_detail_enabled(False)

        self.add_footer_button(T("mc_done", "Done"), "primary", on_click=self.accept)
        run_async(MR.categories, kind, on_done=self._fill_categories, on_error=lambda e: None)
        QTimer.singleShot(0, self._new_search)

    # ── search ──
    def _fill_categories(self, cats) -> None:
        self.category.blockSignals(True)
        for key, text in cats:
            self.category.addItem(text, key)
        self.category.blockSignals(False)

    def _new_search(self) -> None:
        self._token += 1
        self._offset = 0
        self._total = 0
        self._rows.clear()
        self.results.clear()
        self._load_page()

    def _load_page(self) -> None:
        if self._loading:
            return
        self._loading = True
        token = self._token
        self.result_status.setText(T("mc_searching", "Searching…"))
        args = dict(mc=self.inst.mc_version if self.compatible.isChecked() else "",
                    loader=self.inst.loader[0], category=self.category.currentData() or "",
                    sort=self.sort.currentData() or "relevance", offset=self._offset, limit=self.PAGE)
        query = self.search.text().strip()

        def done(data):
            self._loading = False
            if token != self._token:
                return
            hits = data.get("hits", [])
            self._total = int(data.get("total_hits", 0))
            self._offset += len(hits)
            for hit in hits:
                row = ResultRow(hit, hit.get("project_id") in self._installed)
                item = QListWidgetItem()
                item.setData(ROLE, hit)
                item.setSizeHint(QSize(100, 78))
                self.results.addItem(item)
                self.results.setItemWidget(item, row)
                url = hit.get("icon_url") or ""
                self._rows.setdefault(url, []).append(row)
                img = self.icons.get(url)
                if img is not None:
                    row.set_icon(img)
            self.result_status.setText(T("mc_results", "{n} of {total} results", n=self.results.count(),
                                         total=self._total) if self._total else T("mc_no_results", "No results"))
            if self.results.currentRow() < 0 and self.results.count():
                self.results.setCurrentRow(0)

        def failed(exc):
            self._loading = False
            if token == self._token:
                self.result_status.setText(T("mc_search_failed", "Search failed: {error}", error=exc))

        run_async(MR.search, query, self.kind, on_done=done, on_error=failed, **args)

    def _maybe_more(self, value: int) -> None:
        bar = self.results.verticalScrollBar()
        if value >= bar.maximum() - 200 and self._offset < self._total:
            self._load_page()

    def _icon_loaded(self, url: str, img: QImage) -> None:
        self.icons.store(url, img)
        for row in self._rows.get(url, []):
            try:
                row.set_icon(img)
            except RuntimeError:
                pass
        if self._project and self._project.get("icon_url") == url and not img.isNull():
            self.d_icon.setPixmap(QPixmap.fromImage(img))

    # ── details ──
    def _set_detail_enabled(self, on: bool) -> None:
        for w in (self.d_versions, self.d_install, self.d_page, self.d_deps):
            w.setEnabled(on)

    def _select(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        hit = item.data(ROLE)
        pid = hit.get("project_id")
        self._project = {"id": pid, "slug": hit.get("slug"), "title": hit.get("title"),
                         "icon_url": hit.get("icon_url")}
        self.d_title.setText(hit.get("title", ""))
        self.d_summary.setText(hit.get("description", ""))
        img = self.icons.get(hit.get("icon_url") or "")
        self.d_icon.setPixmap(QPixmap.fromImage(img) if img is not None and not img.isNull() else QPixmap())
        self.d_body.setHtml(f"<p style='color:gray'>{T('mc_loading', 'Loading…')}</p>")
        self.d_versions.clear()
        self.d_note.setText("")
        self._set_detail_enabled(False)
        self.d_page.setEnabled(True)
        self.d_spinner.show()
        token = pid
        # Mods must match the instance's loader; packs/shaders may ignore the version filter.
        only_compatible = self.compatible.isChecked() or self.kind.uses_loader
        kind, inst = self.kind, self.inst

        def load():
            proj = MR.project(pid)
            versions = MR.compatible_versions(pid, kind, inst) if only_compatible else MR.project_versions(pid)
            return proj, versions

        def done(result):
            if not self._project or self._project.get("id") != token:
                return
            proj, versions = result
            self._project.update(proj)
            self.d_spinner.hide()
            self._render_body(proj.get("body") or proj.get("description") or "")
            self.d_versions.clear()
            for v in versions:
                kind = v.get("version_type", "release")
                tag = "" if kind == "release" else f"  [{kind}]"
                games = ", ".join(v.get("game_versions", [])[-3:])
                self.d_versions.addItem(f"{v.get('version_number', v.get('name', ''))}{tag}   ·   {games}", v)
            if versions:
                self._set_detail_enabled(True)
                installed = self._installed.get(pid)
                self.d_install.setText(T("mc_reinstall", "Reinstall / change version") if installed else
                                       T("mc_install", "Install"))
            else:
                self.d_page.setEnabled(True)
                self.d_note.setText(T("mc_no_versions", "No version of this project works with Minecraft {mc} "
                                      "and {loader}.", mc=self.inst.mc_version,
                                      loader=V.LOADER_NAMES.get(self.inst.loader[0], "")))

        def failed(exc):
            self.d_spinner.hide()
            self.d_body.setPlainText(str(exc))

        run_async(load, on_done=done, on_error=failed)

    def _render_body(self, text: str) -> None:
        try:
            import markdown2
            html = markdown2.markdown(text, extras=["fenced-code-blocks", "tables", "strike", "cuddled-lists"])
        except Exception:
            html = "<pre>" + text.replace("<", "&lt;") + "</pre>"
        # Remote images would make QTextBrowser try (and fail) to load them synchronously.
        html = re.sub(r"<img[^>]*>", "", html)
        t = theme.current()
        self.d_body.document().setDefaultStyleSheet(
            f"a {{ color: {t.accent}; }} h1,h2,h3 {{ margin-top: 12px; }} code {{ font-family: monospace; }}")
        self.d_body.setHtml(html)

    def _open_page(self) -> None:
        if self._project:
            slug = self._project.get("slug") or self._project.get("id")
            QDesktopServices.openUrl(QUrl(f"https://modrinth.com/{self.kind.key}/{slug}"))

    def _install(self) -> None:
        version = self.d_versions.currentData()
        if not version or not self._project:
            return
        proj = dict(self._project)
        deps = self.d_deps.isChecked()
        ok, installed = run_with_progress(
            self, T("mc_installing", "Installing {name}…", name=proj.get("title", "")),
            lambda progress: MR.install(self.inst, self.kind, version, progress, with_dependencies=deps,
                                        project_info=proj))
        if ok:
            self._installed = MR.installed_projects(self.inst, self.kind)
            self.d_note.setText(T("mc_installed_list", "Installed: {names}", names=", ".join(installed)))
            self.d_install.setText(T("mc_reinstall", "Reinstall / change version"))
            item = self.results.currentItem()
            if item is not None:
                hit = item.data(ROLE)
                self.results.setItemWidget(item, ResultRow(hit, True))
                row = self.results.itemWidget(item)
                img = self.icons.get(hit.get("icon_url") or "")
                if img is not None:
                    row.set_icon(img)
                self._rows.setdefault(hit.get("icon_url") or "", []).append(row)
