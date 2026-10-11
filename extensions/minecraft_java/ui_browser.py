"""Modrinth browser: find mods, resource packs and shader packs, queue them, install them together.

Nothing is downloaded while browsing. Picking something – the button in the
details, or a double-click on the result – puts it in the queue at the foot
of the window, and double-clicking it again takes it out. **Install** then
works out everything the queue needs (required dependencies, and theirs),
leaves out what is already there, and downloads it all at once with exact
progress.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections import OrderedDict

from PySide6.QtCore import QModelIndex, QPoint, QRect, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QFontMetrics, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QListWidget,
                               QListWidgetItem, QScrollArea, QSplitter, QStackedWidget, QStyle,
                               QStyledItemDelegate, QTextBrowser, QVBoxLayout, QWidget)

from playrax.api import theme
from playrax.api.ui import (Chip, PlayraxDialog, SearchField, Spinner, button, label,
                            make_menu)
from playrax.api import icons

from . import content as C, modrinth as MR, net, tasks, versions as V
from .instances import Instance
from .ui_common import ProgressView, T

log = logging.getLogger("playrax.ext.minecraft_java")
ROLE = Qt.ItemDataRole.UserRole
ICON_CACHE = V.CACHE_DIR / "icons"
ROW_H = 74


def _short(n: int) -> str:
    for unit, div in (("M", 1_000_000), ("k", 1_000)):
        if n >= div:
            return f"{n / div:.1f}".rstrip("0").rstrip(".") + unit
    return str(n)


def _fetch_icon(url: str) -> QImage:
    """Runs on a worker: the icon from disk or Modrinth's CDN, scaled down."""
    path = ICON_CACHE / hashlib.sha1(url.encode()).hexdigest()
    if not path.exists():
        ICON_CACHE.mkdir(parents=True, exist_ok=True)
        net.download(net.Job(url, path), retries=1)
    img = QImage(str(path))
    if not img.isNull():
        img = img.scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return img


class IconCache:
    """Project icons for one window, loaded a few at a time."""

    def __init__(self, owner: QWidget, on_loaded):
        self._owner = owner
        self._on_loaded = on_loaded
        self._mem: dict[str, QPixmap] = {}
        self._pending: set[str] = set()

    def get(self, url: str) -> QPixmap | None:
        if not url:
            return None
        if url in self._mem:
            return self._mem[url]
        if url not in self._pending:
            self._pending.add(url)
            tasks.run(self._owner, _fetch_icon, url, on_done=lambda img, u=url: self._store(u, img),
                      on_error=lambda _e, u=url: self._store(u, QImage()))
        return None

    def _store(self, url: str, img: QImage) -> None:
        self._pending.discard(url)
        self._mem[url] = QPixmap.fromImage(img) if not img.isNull() else QPixmap()
        self._on_loaded(url)


class ResultDelegate(QStyledItemDelegate):
    """One search result: icon, title, summary, numbers and its Installed/Queued state."""

    def __init__(self, browser: "ModrinthBrowser"):
        super().__init__(browser)
        self.browser = browser

    def sizeHint(self, option, index):
        return QSize(200, ROW_H)

    def paint(self, p: QPainter, option, index: QModelIndex) -> None:
        hit = index.data(ROLE) or {}
        t = theme.current()
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = option.rect.adjusted(2, 2, -2, -2)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        pid = hit.get("project_id", "")
        queued = pid in self.browser.queue
        if selected or hovered or queued:
            bg = t.c("accent", 0.16 if selected else 0.08) if (selected or queued) else t.c("text", 0.05)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(r, 8, 8)
        if queued:
            p.setBrush(t.c("accent"))
            p.drawRoundedRect(QRect(r.left(), r.top() + 8, 3, r.height() - 16), 1.5, 1.5)
        pix = self.browser.icons.get(hit.get("icon_url") or "")
        icon_rect = QRect(r.left() + 10, r.top() + 10, 48, 48)
        if pix is not None and not pix.isNull():
            p.drawPixmap(icon_rect, pix)
        else:
            p.setBrush(t.c("text", 0.06))
            p.drawRoundedRect(icon_rect, 8, 8)
        x = icon_rect.right() + 12
        w = r.right() - x - 8
        badge = ""
        colour = t.c("accent")
        if queued:
            badge = T("mc_queued", "Queued")
        elif pid in self.browser.installed:
            badge, colour = T("mc_installed", "Installed"), t.c("success")
        f_badge = theme.font(7.5, QFont.Weight.Bold)
        badge_w = QFontMetrics(f_badge).horizontalAdvance(badge.upper()) + 6 if badge else 0
        f_title = theme.font(10, QFont.Weight.DemiBold)
        p.setFont(f_title)
        p.setPen(t.c("text"))
        title = QFontMetrics(f_title).elidedText(hit.get("title", ""), Qt.TextElideMode.ElideRight,
                                                 max(10, w - badge_w - 8))
        p.drawText(QRect(x, r.top() + 7, w, 20), Qt.AlignmentFlag.AlignVCenter, title)
        if badge:
            p.setFont(f_badge)
            p.setPen(colour)
            p.drawText(QRect(r.right() - badge_w - 8, r.top() + 7, badge_w, 20),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, badge.upper())
        f_desc = theme.font(8.5)
        p.setFont(f_desc)
        p.setPen(t.c("text_muted"))
        p.drawText(QRect(x, r.top() + 27, w, 18), Qt.AlignmentFlag.AlignVCenter,
                   QFontMetrics(f_desc).elidedText(hit.get("description", ""), Qt.TextElideMode.ElideRight, w))
        meta = T("mc_hit_meta", "by {author}  ·  {dl} downloads  ·  {fol} followers",
                 author=hit.get("author", "?"), dl=_short(int(hit.get("downloads", 0))),
                 fol=_short(int(hit.get("follows", 0))))
        f_meta = theme.font(8)
        p.setFont(f_meta)
        p.setPen(t.c("text_faint"))
        p.drawText(QRect(x, r.top() + 46, w, 16), Qt.AlignmentFlag.AlignVCenter,
                   QFontMetrics(f_meta).elidedText(meta, Qt.TextElideMode.ElideRight, w))
        p.restore()


class ModrinthBrowser(PlayraxDialog):
    PAGE = 40

    def __init__(self, ctl, inst: Instance, kind: C.Kind, parent=None):
        loader_name = V.LOADER_NAMES.get(inst.loader[0], inst.loader[0])
        super().__init__(T("mc_browser_title", "Download {kind} – {name}", kind=kind.title.lower(), name=inst.name),
                         parent, size=(1180, 800),
                         subtitle=T("mc_browser_sub", "From Modrinth · Minecraft {mc} · {loader}", mc=inst.mc_version,
                                    loader=loader_name))
        self.ctl, self.inst, self.kind = ctl, inst, kind
        self.icons = IconCache(self, self._icon_loaded)
        self.queue: "OrderedDict[str, dict]" = OrderedDict()
        self.installed = MR.installed_projects(inst, kind)
        self.changed = False
        self._offset = 0
        self._total = 0
        self._loading = False
        self._token = 0
        self._detail_token = 0
        self._project: dict | None = None
        self._versions: list[dict] = []
        self._installing = False
        self._job = 0
        self.body.setContentsMargins(18, 12, 18, 10)
        self.body.setSpacing(10)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_browse())
        self.pages.addWidget(self._build_progress())
        self.body.addWidget(self.pages, 1)

        # footer: the queue on the left, the buttons on the right
        self.queue_label = label("", "muted", size=8.5)
        self.footer.insertWidget(0, self.queue_label)
        self.queue_scroll = QScrollArea()
        self.queue_scroll.setWidgetResizable(True)
        self.queue_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.queue_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.queue_scroll.setFixedHeight(40)
        self.queue_scroll.setStyleSheet("QScrollArea{background:transparent;}")
        self.queue_host = QWidget()
        self.queue_host.setStyleSheet("background:transparent;")
        self.queue_row = QHBoxLayout(self.queue_host)
        self.queue_row.setContentsMargins(0, 0, 0, 0)
        self.queue_row.setSpacing(6)
        self.queue_row.addStretch()
        self.queue_scroll.setWidget(self.queue_host)
        self.footer.insertWidget(1, self.queue_scroll, 1)
        self.clear_btn = self.add_footer_button(T("mc_clear_queue", "Clear"), on_click=self._clear_queue)
        self.action_btn = self.add_footer_button(T("mc_done", "Done"), "primary", on_click=self._action)
        self._refresh_queue()

        tasks.run(self, MR.categories, kind.key, on_done=self._fill_categories)
        tasks.run(self, MR.game_versions, include_snapshots=True, on_done=self._fill_game_versions)
        QTimer.singleShot(0, self._new_search)

    # ── layout ──
    def _build_browse(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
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
        self.sort = QComboBox()
        for key, text in MR.SORTS:
            self.sort.addItem(T(f"mc_sort_{key}", text), key)
        self.sort.currentIndexChanged.connect(self._new_search)
        bar.addWidget(self.sort)
        lay.addLayout(bar)

        filters = QHBoxLayout()
        filters.setSpacing(8)
        self.game_version = QComboBox()
        self.game_version.setMinimumWidth(170)
        self.game_version.addItem(T("mc_for_instance", "Minecraft {mc} (this instance)", mc=self.inst.mc_version),
                                  self.inst.mc_version)
        self.game_version.addItem(T("mc_any_version", "Any Minecraft version"), "")
        if not self.kind.mc_filter_default:
            self.game_version.setCurrentIndex(1)
        self.game_version.currentIndexChanged.connect(self._new_search)
        filters.addWidget(self.game_version)
        self.snapshots = QCheckBox(T("mc_add_snapshots", "Snapshots"))
        self.snapshots.toggled.connect(lambda _: self._fill_game_versions(self._all_game_versions))
        filters.addWidget(self.snapshots)
        self.loader = QComboBox()
        self.loader.setMinimumWidth(170)
        self._fill_loaders()
        self.loader.currentIndexChanged.connect(self._new_search)
        filters.addWidget(self.loader)
        self.category = QComboBox()
        self.category.setMinimumWidth(160)
        self.category.addItem(T("mc_all_categories", "All categories"), "")
        self.category.currentIndexChanged.connect(self._new_search)
        filters.addWidget(self.category)
        self.environment = QComboBox()
        for key, text in MR.ENVIRONMENTS:
            self.environment.addItem(T(f"mc_env_{key or 'any'}", text), key)
        self.environment.setVisible(self.kind.key == "mod")
        self.environment.currentIndexChanged.connect(self._new_search)
        filters.addWidget(self.environment)
        self.hide_installed = QCheckBox(T("mc_hide_installed", "Hide installed"))
        self.hide_installed.toggled.connect(self._apply_hidden)
        filters.addWidget(self.hide_installed)
        filters.addStretch()
        lay.addLayout(filters)
        self._all_game_versions: list[str] = []

        split = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(4)
        self.results = QListWidget()
        self.results.setItemDelegate(ResultDelegate(self))
        self.results.setMouseTracking(True)
        self.results.setUniformItemSizes(True)
        self.results.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.results.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.results.currentItemChanged.connect(lambda cur, _p: self._select(cur))
        self.results.itemDoubleClicked.connect(self._toggle_item)
        self.results.verticalScrollBar().valueChanged.connect(self._maybe_more)
        self.results.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.results.customContextMenuRequested.connect(self._result_menu)
        self.results.setToolTip(T("mc_double_click_queue", "Double-click to add to or remove from the queue"))
        ll.addWidget(self.results, 1)
        self.result_status = label("", "muted", size=8.5)
        ll.addWidget(self.result_status)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(12, 0, 0, 0)
        rl.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(12)
        self.d_icon = label()
        self.d_icon.setFixedSize(64, 64)
        head.addWidget(self.d_icon, 0, Qt.AlignmentFlag.AlignTop)
        hcol = QVBoxLayout()
        hcol.setSpacing(2)
        self.d_title = label("", size=14, bold=True)
        self.d_title.setWordWrap(True)
        hcol.addWidget(self.d_title)
        self.d_summary = label("", "muted", wrap=True)
        hcol.addWidget(self.d_summary)
        self.d_meta = label("", "muted", wrap=True, size=8)
        hcol.addWidget(self.d_meta)
        head.addLayout(hcol, 1)
        rl.addLayout(head)
        vrow = QHBoxLayout()
        vrow.setSpacing(8)
        self.d_versions = QComboBox()
        self.d_versions.setMinimumWidth(260)
        self.d_versions.currentIndexChanged.connect(self._version_picked)
        vrow.addWidget(self.d_versions, 1)
        self.d_spinner = Spinner(18)
        self.d_spinner.hide()
        vrow.addWidget(self.d_spinner)
        self.d_queue = button(T("mc_add_to_queue", "Add to queue"), "primary", icon_name="plus",
                              on_click=self._toggle_current)
        vrow.addWidget(self.d_queue)
        self.d_page = button(T("mc_open_page", "Modrinth page"), icon_name="external", on_click=self._open_page)
        vrow.addWidget(self.d_page)
        rl.addLayout(vrow)
        self.d_note = label("", "muted", wrap=True, size=8.5)
        rl.addWidget(self.d_note)
        self.d_body = QTextBrowser()
        self.d_body.setOpenExternalLinks(True)
        self.d_body.setOpenLinks(True)
        rl.addWidget(self.d_body, 1)
        split.addWidget(right)
        left.setMinimumWidth(400)
        right.setMinimumWidth(440)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        split.setSizes([470, 680])
        lay.addWidget(split, 1)
        self._set_detail_enabled(False)
        return page

    def _build_progress(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(40, 30, 40, 30)
        lay.setSpacing(14)
        self.p_title = label("", size=13, bold=True)
        lay.addWidget(self.p_title)
        self.p_view = ProgressView()
        lay.addWidget(self.p_view)
        self.p_list = QListWidget()
        self.p_list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.p_list.setIconSize(QSize(20, 20))
        lay.addWidget(self.p_list, 1)
        self.p_problems = label("", "error", wrap=True)
        self.p_problems.hide()
        lay.addWidget(self.p_problems)
        return page

    def _fill_loaders(self) -> None:
        self.loader.blockSignals(True)
        self.loader.clear()
        own = self.inst.modrinth_loaders
        if self.kind.key == "mod":
            if own:
                names = " / ".join(MR.loader_label(t) for t in own)
                self.loader.addItem(T("mc_instance_loader", "{loader} (this instance)", loader=names), ",".join(own))
            self.loader.addItem(T("mc_any_loader", "Any loader"), "")
            for tag in MR.MOD_LOADERS:
                if [tag] != own:
                    self.loader.addItem(MR.loader_label(tag), tag)
        elif MR.PACK_LOADERS.get(self.kind.key):
            self.loader.addItem(T("mc_any_loader", "Any loader"), "")
            for tag in MR.PACK_LOADERS[self.kind.key]:
                self.loader.addItem(MR.loader_label(tag), tag)
        self.loader.setVisible(self.loader.count() > 0)
        self.loader.blockSignals(False)

    def _fill_categories(self, cats) -> None:
        self.category.blockSignals(True)
        header = None
        for key, text, group in cats:
            if group != header and group and group != "categories":
                self.category.insertSeparator(self.category.count())
                header = group
            self.category.addItem(text, key)
        self.category.blockSignals(False)

    def _fill_game_versions(self, versions) -> None:
        self._all_game_versions = list(versions or [])
        current = self.game_version.currentData()
        self.game_version.blockSignals(True)
        while self.game_version.count() > 2:
            self.game_version.removeItem(2)
        if self._all_game_versions:
            self.game_version.insertSeparator(2)
        snapshot_like = re.compile(r"(w\d|pre|rc|snapshot|-)")
        for v in self._all_game_versions:
            if not self.snapshots.isChecked() and snapshot_like.search(v) and not v[0].isalpha():
                continue
            if v != self.inst.mc_version:
                self.game_version.addItem(v, v)
        idx = self.game_version.findData(current)
        self.game_version.setCurrentIndex(idx if idx >= 0 else 0)
        self.game_version.blockSignals(False)

    # ── search ──
    def _filters(self) -> dict:
        loaders = [t for t in str(self.loader.currentData() or "").split(",") if t] if self.loader.isVisible() else []
        return dict(mc=self.game_version.currentData() or "", loaders=loaders,
                    categories=[self.category.currentData()] if self.category.currentData() else [],
                    environment=self.environment.currentData() or "" if self.environment.isVisible() else "",
                    sort=self.sort.currentData() or "relevance")

    def _new_search(self) -> None:
        self._token += 1
        self._offset = 0
        self._total = 0
        self._loading = False
        self.results.clear()
        self._load_page()

    def _load_page(self) -> None:
        if self._loading:
            return
        self._loading = True
        token = self._token
        self.result_status.setText(T("mc_searching", "Searching…"))
        filters = self._filters()
        tasks.run(self, MR.search, self.search.text().strip(), self.kind.key, offset=self._offset, limit=self.PAGE,
                  on_done=lambda data: self._got_page(token, data),
                  on_error=lambda exc: self._search_failed(token, exc), **filters)

    def _got_page(self, token: int, data: dict) -> None:
        if token != self._token:
            return
        self._loading = False
        hits = data.get("hits", [])
        self._total = int(data.get("total_hits", 0))
        self._offset += len(hits)
        for hit in hits:
            item = QListWidgetItem()
            item.setData(ROLE, hit)
            item.setSizeHint(QSize(200, ROW_H))
            self.results.addItem(item)
        self._apply_hidden()
        self.result_status.setText(T("mc_results", "{n} of {total} results", n=self.results.count(),
                                     total=self._total) if self._total else T("mc_no_results", "No results"))
        if self.results.currentRow() < 0 and self.results.count():
            for i in range(self.results.count()):
                if not self.results.item(i).isHidden():
                    self.results.setCurrentRow(i)
                    break
        # Fill the list when the first page does not reach the bottom.
        QTimer.singleShot(0, lambda: self._maybe_more(self.results.verticalScrollBar().value()))

    def _search_failed(self, token: int, exc) -> None:
        if token != self._token:
            return
        self._loading = False
        self.result_status.setText(T("mc_search_failed", "Search failed: {error}", error=exc))

    def _maybe_more(self, value: int) -> None:
        bar = self.results.verticalScrollBar()
        if value >= bar.maximum() - 3 * ROW_H and self._offset < self._total and not self._loading:
            self._load_page()

    def _apply_hidden(self) -> None:
        hide = self.hide_installed.isChecked()
        for i in range(self.results.count()):
            item = self.results.item(i)
            pid = (item.data(ROLE) or {}).get("project_id")
            item.setHidden(hide and pid in self.installed and pid not in self.queue)

    def _icon_loaded(self, url: str) -> None:
        self.results.viewport().update()
        if self._project and self._project.get("icon_url") == url:
            pix = self.icons.get(url)
            if pix is not None and not pix.isNull():
                self.d_icon.setPixmap(pix.scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio,
                                                 Qt.TransformationMode.SmoothTransformation))

    # ── details ──
    def _set_detail_enabled(self, on: bool) -> None:
        for w in (self.d_versions, self.d_queue, self.d_page):
            w.setEnabled(on)

    def _select(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        hit = item.data(ROLE) or {}
        pid = hit.get("project_id")
        self._project = {"id": pid, "slug": hit.get("slug"), "title": hit.get("title"),
                         "icon_url": hit.get("icon_url"), "project_type": hit.get("project_type", self.kind.key)}
        self.d_title.setText(hit.get("title", ""))
        self.d_summary.setText(hit.get("description", ""))
        self.d_meta.setText(T("mc_detail_meta", "{dl} downloads · updated {date} · {cats}",
                              dl=_short(int(hit.get("downloads", 0))), date=(hit.get("date_modified") or "")[:10],
                              cats=", ".join(c for c in hit.get("display_categories", []) or [])))
        pix = self.icons.get(hit.get("icon_url") or "")
        self.d_icon.setPixmap(pix.scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation)
                              if pix is not None and not pix.isNull() else QPixmap())
        self.d_body.setHtml(f"<p style='color:gray'>{T('mc_loading', 'Loading…')}</p>")
        self.d_versions.blockSignals(True)
        self.d_versions.clear()
        self.d_versions.blockSignals(False)
        self.d_note.setText("")
        self._versions = []
        self._set_detail_enabled(False)
        self.d_page.setEnabled(True)
        self.d_spinner.show()
        self._update_queue_button()
        self._detail_token += 1
        token = self._detail_token
        filters = self._filters()
        tasks.run(self, _load_details, pid, self.kind, self.inst, filters["mc"], filters["loaders"],
                  on_done=lambda res: self._got_details(token, pid, res),
                  on_error=lambda exc: self._details_failed(token, exc))

    def _got_details(self, token: int, pid: str, result) -> None:
        if token != self._detail_token:
            return
        proj, versions = result
        if self._project is not None:
            self._project.update({k: proj.get(k) for k in ("slug", "title", "icon_url", "project_type") if proj.get(k)})
        self.d_spinner.hide()
        self._render_body(proj.get("body") or proj.get("description") or "")
        self._versions = versions
        self.d_versions.blockSignals(True)
        self.d_versions.clear()
        usable = [v for v in versions if not (self.inst.is_bta and MR.bta_mismatch(v, self.inst))]
        self.d_versions.addItem(T("mc_best_version", "Newest that works ({v})",
                                  v=usable[0].get("version_number", "") if usable else "–"), None)
        if self.inst.is_bta:
            versions = sorted(versions, key=lambda v: bool(MR.bta_mismatch(v, self.inst)))
            self._versions = versions
        for v in versions:
            kind = v.get("version_type", "release")
            tag = "" if kind == "release" else f"  [{kind}]"
            other = MR.bta_mismatch(v, self.inst) if self.inst.is_bta else ""
            if other:
                tag += "  " + T("mc_for_other_bta", "[for BTA {v} – will not load]", v=other)
            games = ", ".join(v.get("game_versions", [])[-3:])
            loaders = ", ".join(MR.loader_label(x) for x in v.get("loaders", [])[:3])
            self.d_versions.addItem(f"{v.get('version_number', v.get('name', ''))}{tag}   ·   {games}"
                                    + (f"   ·   {loaders}" if loaders else ""), v)
        queued = self.queue.get(pid)
        if queued and queued.get("version"):
            for i in range(self.d_versions.count()):
                data = self.d_versions.itemData(i)
                if data and data.get("id") == queued["version"].get("id"):
                    self.d_versions.setCurrentIndex(i)
        self.d_versions.blockSignals(False)
        self.d_page.setEnabled(True)
        if versions and not usable:
            self._set_detail_enabled(True)
            self.d_note.setText(T("mc_bta_none_fit", "Every version of this mod names another BTA build than "
                                  "{v}, so none of them will load here.", v=self.inst.loader[1]))
        elif versions:
            self._set_detail_enabled(True)
            if pid in self.installed:
                self.d_note.setText(T("mc_already_installed", "Already installed – queueing it again replaces "
                                      "it with the version you pick."))
        else:
            self.d_note.setText(T("mc_no_versions", "No version of this project matches the filters "
                                  "(Minecraft {mc}, {loader}).", mc=self.game_version.currentData() or "any",
                                  loader=self.loader.currentText() if self.loader.isVisible() else "any loader"))
        self._update_queue_button()

    def _details_failed(self, token: int, exc) -> None:
        if token != self._detail_token:
            return
        self.d_spinner.hide()
        self.d_body.setPlainText(str(exc))

    def _render_body(self, text: str) -> None:
        try:
            import markdown2
            html = markdown2.markdown(text, extras=["fenced-code-blocks", "tables", "strike", "cuddled-lists"])
        except Exception:
            html = "<pre>" + text.replace("<", "&lt;") + "</pre>"
        # Remote images would make QTextBrowser try (and fail) to load them synchronously.
        html = re.sub(r"<img[^>]*>", "", html)
        html = re.sub(r"<iframe.*?</iframe>", "", html, flags=re.S)
        t = theme.current()
        self.d_body.document().setDefaultStyleSheet(
            f"a {{ color: {t.accent}; }} h1,h2,h3 {{ margin-top: 12px; }} code {{ font-family: monospace; }}")
        self.d_body.setHtml(html)

    def _open_page(self) -> None:
        if self._project:
            slug = self._project.get("slug") or self._project.get("id")
            QDesktopServices.openUrl(QUrl(f"https://modrinth.com/{self.kind.key}/{slug}"))

    # ── the queue ──
    def _toggle_item(self, item: QListWidgetItem) -> None:
        hit = item.data(ROLE) or {}
        pid = hit.get("project_id")
        if not pid or self._installing:
            return
        if pid in self.queue:
            self.queue.pop(pid)
        else:
            self.queue[pid] = {"project": {"id": pid, "title": hit.get("title", pid), "icon_url": hit.get("icon_url"),
                                           "slug": hit.get("slug"), "project_type": hit.get("project_type")},
                               "version": self._picked_version() if self._project and
                               self._project.get("id") == pid else None}
        self._refresh_queue()

    def _toggle_current(self) -> None:
        item = self.results.currentItem()
        if item is not None:
            self._toggle_item(item)

    def _picked_version(self) -> dict | None:
        return self.d_versions.currentData() if self.d_versions.count() else None

    def _version_picked(self) -> None:
        if self._project and self._project.get("id") in self.queue:
            self.queue[self._project["id"]]["version"] = self._picked_version()
            self._refresh_queue()

    def _update_queue_button(self) -> None:
        pid = (self._project or {}).get("id")
        queued = pid in self.queue
        self.d_queue.setText(T("mc_remove_from_queue", "Remove from queue") if queued else
                             T("mc_add_to_queue", "Add to queue"))
        self.d_queue.setProperty("variant", "" if queued else "primary")
        self.d_queue.setIcon(icons.icon("close" if queued else "plus", 16,
                                        None if queued else theme.current().on_accent))
        self.d_queue.style().unpolish(self.d_queue)
        self.d_queue.style().polish(self.d_queue)

    def _clear_queue(self) -> None:
        if not self._installing:
            self.queue.clear()
            self._refresh_queue()

    def _refresh_queue(self) -> None:
        while self.queue_row.count() > 1:
            w = self.queue_row.takeAt(0).widget()
            if w is not None:
                w.hide()               # until it is deleted it would paint at its default size
                w.deleteLater()
        for pid, entry in self.queue.items():
            chip = Chip(f"{entry['project'].get('title', pid)}  ✕", checkable=False, small=True)
            version = entry.get("version")
            chip.setToolTip(T("mc_chip_tip", "{title} {version} – click to take it out of the queue",
                              title=entry["project"].get("title", pid),
                              version=(version or {}).get("version_number", "")))
            chip.clicked.connect(lambda _=False, p=pid: self._unqueue(p))
            self.queue_row.insertWidget(self.queue_row.count() - 1, chip)
        n = len(self.queue)
        self.queue_label.setText(T("mc_queue_count", "{n} queued", n=n) if n else
                                 T("mc_queue_empty", "Double-click to queue"))
        self.queue_scroll.setVisible(bool(n))
        self.clear_btn.setVisible(bool(n) and not self._installing)
        if not self._installing:
            self.action_btn.setText(T("mc_install_n", "Install {n}", n=n) if n else T("mc_done", "Done"))
        self._update_queue_button()
        self._apply_hidden()
        self.results.viewport().update()

    def _unqueue(self, pid: str) -> None:
        if not self._installing:
            self.queue.pop(pid, None)
            self._refresh_queue()

    def _result_menu(self, pos: QPoint) -> None:
        item = self.results.itemAt(pos)
        if item is None:
            return
        hit = item.data(ROLE) or {}
        menu = make_menu(self)
        queued = hit.get("project_id") in self.queue
        menu.addAction(icons.icon("close" if queued else "plus", 14),
                       T("mc_remove_from_queue", "Remove from queue") if queued else
                       T("mc_add_to_queue", "Add to queue")).triggered.connect(lambda: self._toggle_item(item))
        menu.addAction(icons.icon("external", 14), T("mc_open_page", "Modrinth page")).triggered.connect(
            lambda: QDesktopServices.openUrl(QUrl(f"https://modrinth.com/{self.kind.key}/{hit.get('slug')}")))
        menu.exec(self.results.viewport().mapToGlobal(pos))

    # ── installing ──
    def _action(self) -> None:
        if self._installing:
            tasks.cancel(self._job)
            self.action_btn.setEnabled(False)
            self.p_view.status.setText(T("mc_cancelling", "Cancelling…"))
            return
        if self.pages.currentIndex() == 1 or not self.queue:
            self.accept()
            return
        requests = [(self.kind, dict(e["project"]), e.get("version")) for e in self.queue.values()]
        self._installing = True
        self.pages.setCurrentIndex(1)
        self.p_title.setText(T("mc_installing_n", "Installing {n} {kind}…", n=len(requests),
                               kind=self.kind.title.lower()))
        self.p_list.clear()
        self.p_problems.hide()
        self.clear_btn.hide()
        self.queue_scroll.hide()
        self.queue_label.setText("")
        self.action_btn.setText(T("mc_cancel", "Cancel"))
        self.action_btn.setProperty("variant", "")
        self.action_btn.style().unpolish(self.action_btn)
        self.action_btn.style().polish(self.action_btn)
        workers = int(self.ctl.settings.get("downloadWorkers") or 8)
        self._job = tasks.run(self, _install_queue, self.inst, requests, workers, progress=True, heavy=True,
                              on_progress=self._install_progress, on_done=self._installed,
                              on_error=self._install_failed)

    def _install_progress(self, snapshot) -> None:
        if isinstance(snapshot, tuple) and len(snapshot) == 5:
            self.p_view.show_snapshot(snapshot)

    def _installed(self, result) -> None:
        the_plan, titles = result
        self._finish_install()
        self.changed = True
        self.installed = MR.installed_projects(self.inst, self.kind)
        self.queue.clear()
        picked = {i.project_id for i in the_plan.picked()}
        for item in the_plan.items:
            note = "" if item.project_id in picked else f"   ({T('mc_needed_by', 'needed by {who}', who=item.reason)})"
            row = QListWidgetItem(icons.icon("check", 18, theme.current().success),
                                  f"{item.title}  {item.version.get('version_number', '')}{note}")
            self.p_list.addItem(row)
        if the_plan.already:
            self.p_list.addItem(QListWidgetItem(icons.icon("check", 18),
                                                T("mc_already_there", "Already installed: {names}",
                                                  names=", ".join(the_plan.already))))
        deps = len(the_plan.dependencies())
        self.p_title.setText(T("mc_install_done", "Installed {n} ({d} needed by them)", n=len(titles), d=deps)
                             if deps else T("mc_install_done_plain", "Installed {n}", n=len(titles)))
        self.p_view.show_snapshot((T("mc_all_done", "All done"), 1, 1, the_plan.total_bytes, the_plan.total_bytes))
        if the_plan.problems:
            self.p_problems.setText(T("mc_install_problems", "Worth knowing:") + "\n• " +
                                    "\n• ".join(the_plan.problems))
            self.p_problems.show()
        self._refresh_queue()
        self.action_btn.setText(T("mc_back_to_browsing", "Keep browsing"))
        self.action_btn.clicked.disconnect()
        self.action_btn.clicked.connect(self._back_to_browsing)
        self.add_done = self.add_footer_button(T("mc_done", "Done"), "primary", on_click=self.accept)

    def _back_to_browsing(self) -> None:
        self.pages.setCurrentIndex(0)
        self.action_btn.clicked.disconnect()
        self.action_btn.clicked.connect(self._action)
        done = getattr(self, "add_done", None)
        if done is not None:
            done.hide()
            done.deleteLater()
            self.add_done = None
        self._refresh_queue()

    def _install_failed(self, exc) -> None:
        self._finish_install()
        if isinstance(exc, net.Cancelled):
            self.pages.setCurrentIndex(0)
            self._refresh_queue()
            return
        self.p_title.setText(T("mc_install_failed", "Installing did not work"))
        self.p_problems.setText(str(exc))
        self.p_problems.show()
        self.action_btn.setText(T("mc_back_to_queue", "Back to the queue"))
        self.action_btn.clicked.disconnect()
        self.action_btn.clicked.connect(self._back_to_browsing)

    def _finish_install(self) -> None:
        self._installing = False
        self.action_btn.setEnabled(True)
        self.action_btn.setProperty("variant", "primary")
        self.action_btn.style().unpolish(self.action_btn)
        self.action_btn.style().polish(self.action_btn)

    def reject(self) -> None:
        if self._installing:
            self._action()           # Esc / close cancel the download first
            return
        super().reject()

    def done(self, code: int) -> None:
        if self._installing:
            return
        super().done(code)


# ── worker-side jobs (no widgets in here) ────────────────────────────────────
def _load_details(pid: str, kind: C.Kind, inst: Instance, mc: str, loaders: list[str]):
    proj = MR.project(pid)
    if not loaders and kind.uses_loader and mc == inst.mc_version:
        loaders = inst.modrinth_loaders
    versions = MR.project_versions(pid, mc=mc, loaders=loaders or None)
    return proj, MR.sort_versions(versions, inst)


def _install_queue(progress: net.Progress, inst: Instance, requests: list, workers: int):
    progress.stage("Working out what is needed")
    the_plan = MR.plan(inst, requests, progress)
    if not the_plan.items:
        if the_plan.problems:
            raise net.DownloadError("\n".join(the_plan.problems))
        return the_plan, []
    titles = MR.execute(inst, the_plan, progress, workers)
    return the_plan, titles
