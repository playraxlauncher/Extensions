"""The Mods tab: a mod manager for the games 3dmigoto loads into.

Adding, switching and removing mods is the everyday job, so that is what the
page is mostly made of. Setting the loader up is a line at the top, and the
settings only a mod's author wants are folded away at the bottom.

The game's extension supplies a controller with ``mod_loader()``,
``installed()``, ``busy()``, ``install_mods()``, ``mods_enabled()`` and
``set_mods_enabled()``; nothing here knows which game it is drawing for.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import run_async, tr
from playrax.api.run import dir_size, format_size
from playrax.api.ui import (Card, ElidedLabel, EmptyState, SearchField, Toggle, ToggleRow,
                                alert, button, confirm, label, section_label)

from .migoto import Options

log = logging.getLogger(__name__)

# The settings that are only useful while making a mod. ``invert`` is for the
# ones stored the other way round from how they read.
AUTHOR_OPTIONS = (
    ("enable_hunting", "mods_hunting", "mods_hunting_hint", False),
    ("dump_shaders", "mods_dump_shaders", "mods_dump_shaders_hint", False),
    ("mute_warnings", "mods_show_warnings", "mods_show_warnings_hint", True),
    ("debug_logging", "mods_debug_logging", "mods_debug_logging_hint", False),
    ("calls_logging", "mods_calls_logging", "mods_calls_logging_hint", False),
)
MOD_SUFFIXES = (".zip", ".7z", ".rar", ".tar", ".gz", ".xz", ".zst")


class ModsPage(QWidget):
    """``ctl`` is a game extension's controller with the mod methods on it."""

    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.importer = ctl.mod_loader().key
        self._filter = ""
        self._sizes: dict[tuple[str, int], int] = {}
        self._drawn: list | None = None
        self._busy_with = ""            # a mod being added or deleted, in words
        self.setAcceptDrops(True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 22, 28, 28)
        lay.setSpacing(14)

        # ── the loader, in one line ──
        top = Card()
        lay.addWidget(top)
        self.state = label("", size=12, bold=True)
        top.add(self.state)
        top.add(label(tr("mods_what_it_is", name=ctl.spec.name), "muted", wrap=True, size=8.5))
        row = QHBoxLayout()
        row.setSpacing(8)
        self.install_btn = button("", "primary", on_click=self._install)
        row.addWidget(self.install_btn)
        row.addStretch()
        self.remove_btn = button(tr("mods_remove_loader"), on_click=self._remove_loader)
        row.addWidget(self.remove_btn)
        top.body.addLayout(row)
        self.use_mods = ToggleRow(tr("mods_start_with"), tr("mods_start_with_hint"), True)
        self.use_mods.toggled.connect(self._set_enabled)
        top.body.addWidget(self.use_mods)
        self.blocked = label("", "faint", wrap=True, size=8.5)
        top.body.addWidget(self.blocked)

        # ── the mods themselves ──
        self.list_title = section_label(tr("mods_installed"))
        lay.addWidget(self.list_title)

        self.tools = QWidget()
        tools = QHBoxLayout(self.tools)
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(8)
        self.search = SearchField(tr("mods_search"))
        self.search.setMaximumWidth(280)
        self.search.textChanged.connect(self._search_changed)
        tools.addWidget(self.search)
        tools.addStretch()
        self.add_btn = button(tr("mods_add"), "primary", icon_name="plus", on_click=self._add)
        tools.addWidget(self.add_btn)
        self.enable_all_btn = button(tr("mods_enable_all"), on_click=lambda: self._set_all(True))
        tools.addWidget(self.enable_all_btn)
        self.disable_all_btn = button(tr("mods_disable_all"), on_click=lambda: self._set_all(False))
        tools.addWidget(self.disable_all_btn)
        self.folder_btn = button(tr("mods_open_folder"), icon_name="folder", on_click=self._open_folder)
        tools.addWidget(self.folder_btn)
        lay.addWidget(self.tools)

        self.list_card = Card()
        lay.addWidget(self.list_card)
        self.empty = EmptyState("puzzle", tr("mods_none_title"), tr("mods_none_text"))
        lay.addWidget(self.empty)
        self.no_matches = label("", "faint", size=9)
        lay.addWidget(self.no_matches)

        # ── the settings only an author wants ──
        self.options_title = section_label(tr("mods_for_makers"))
        lay.addWidget(self.options_title)
        self.options_card = Card()
        lay.addWidget(self.options_card)
        self.option_rows: dict[str, tuple[ToggleRow, bool]] = {}
        for key, title_key, hint_key, invert in AUTHOR_OPTIONS:
            toggle = ToggleRow(tr(title_key), tr(hint_key), False)
            toggle.toggled.connect(lambda on, k=key, inv=invert: self._set_option(k, on != inv))
            self.option_rows[key] = (toggle, invert)
            self.options_card.body.addWidget(toggle)

        lay.addStretch()
        self._watch()
        self.refresh()

    # ── keeping up ───────────────────────────────────────────────────────
    def _watch(self) -> None:
        """Redraw when the things this page describes actually change.

        The page used to be drawn once, when it was opened, and never again:
        installing the loader starts a background job and returns straight
        away, so the line still said "not installed" until the tab was closed
        and opened. Downloading the game while the tab was open had the same
        effect the other way round – the page went on saying the game had to
        be installed first, long after it was.

        ``until=self`` is what keeps these from outliving the page: a tab is
        rebuilt every time it is opened, and an event handler does not die
        with the widget it was made for unless it is told to.
        """
        api = getattr(self.ctl, "api", None)
        if api is None:
            return
        for event in ("job_started", "job_finished", "game_installed", "game_uninstalled",
                      "library_loaded"):
            api.events.on(event, lambda *_: self.refresh(), until=self)
        api.events.on("game_updated", lambda *_: self.refresh(), until=self)

    def showEvent(self, event):
        """Opened again, possibly long after it was last drawn."""
        super().showEvent(event)
        self.refresh()

    # ── drawing ──────────────────────────────────────────────────────────
    def refresh(self) -> None:
        ctl = self.ctl
        game_installed = ctl.installed()
        loader = ctl.mod_loader()
        ready = loader.ready()
        busy = ctl.busy()
        version = loader.version()

        if busy:
            self.state.setText(tr("mods_installing", importer=self.importer))
        elif not game_installed:
            self.state.setText(tr("mods_game_first", name=ctl.spec.name))
        elif ready:
            self.state.setText(tr("mods_ready", importer=self.importer, version=version) if version
                               else tr("mods_ready_no_version", importer=self.importer))
        else:
            self.state.setText(tr("mods_not_installed"))

        self.install_btn.setText(tr("mods_update_loader") if ready else tr("mods_install_loader"))
        # The loader goes into the game's folder, so there is nothing to set up
        # until the game itself is there.
        self.install_btn.setEnabled(game_installed and not busy)
        self.blocked.setText("" if game_installed else tr("mods_game_first_hint", name=ctl.spec.name))
        self.blocked.setVisible(not game_installed)

        for widget in (self.remove_btn, self.use_mods, self.list_title, self.tools,
                       self.options_title, self.options_card):
            widget.setVisible(ready)
        self.use_mods.setEnabled(game_installed and not busy)
        self.use_mods.blockSignals(True)
        self.use_mods.setChecked(ready and ctl.mods_enabled())
        self.use_mods.blockSignals(False)

        options = loader.options()
        for key, (row, invert) in self.option_rows.items():
            row.blockSignals(True)
            row.setChecked(getattr(options, key) != invert)
            row.blockSignals(False)

        found = loader.mods() if ready else []
        shown = [m for m in found if self._filter in m["name"].lower()]
        self._draw(shown)
        self.list_card.setVisible(bool(shown))
        self.empty.setVisible(ready and not found)
        self.no_matches.setText(tr("mods_no_matches", text=self.search.text()) if found and not shown
                                else "")
        self.no_matches.setVisible(bool(found) and not shown)
        on = sum(1 for m in found if m["enabled"])
        self.list_title.setText(tr("mods_installed_count", total=len(found), on=on).upper()
                                if found else tr("mods_installed").upper())
        for btn, enable in ((self.enable_all_btn, True), (self.disable_all_btn, False)):
            btn.setEnabled(any(m["enabled"] != enable for m in found) and not self._busy_with)
        self.add_btn.setText(self._busy_with or tr("mods_add"))
        self.add_btn.setEnabled(not self._busy_with)
        self.remove_btn.setEnabled(not busy and not self._busy_with)

    def _draw(self, mods: list[dict]) -> None:
        """The list, rebuilt only when it is not the one already there."""
        wanted = [(str(m["path"]), m["enabled"]) for m in mods]
        if wanted == self._drawn:
            return
        self._drawn = wanted
        body = self.list_card.body
        while body.count():
            item = body.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for mod in mods:
            body.addWidget(self._row(mod))

    def _show_size(self, mod: dict, where) -> None:
        """How big a mod is. Counting thousands of textures takes a moment, so it
        is done to one side and remembered for as long as the folder is unchanged."""
        try:
            key = (str(mod["path"]), mod["path"].stat().st_mtime_ns)
        except OSError:
            return
        if key in self._sizes:
            where.setText(format_size(self._sizes[key]))
            return

        def known(size: int) -> None:
            self._sizes[key] = size
            where.setText(format_size(size))
        run_async(dir_size, mod["path"], on_done=known, until=where)

    def _row(self, mod: dict) -> QWidget:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 2, 0, 2)
        h.setSpacing(10)
        name = ElidedLabel(mod["name"])
        name.setMinimumWidth(180)
        name.setToolTip(str(mod["path"]))
        h.addWidget(name, 1)
        size = label("", "faint", size=8.5)
        h.addWidget(size)
        self._show_size(mod, size)
        toggle = Toggle(mod["enabled"])
        toggle.setToolTip(tr("mods_toggle_hint"))
        toggle.toggled.connect(lambda on, m=mod: self._toggle(m, on))
        h.addWidget(toggle)
        h.addWidget(button(tr("mods_remove"), on_click=lambda _=False, m=mod: self._remove(m)))
        return row

    # ── actions ──────────────────────────────────────────────────────────
    def _search_changed(self, text: str) -> None:
        self._filter = text.strip().lower()
        self.refresh()

    def _install(self) -> None:
        if not self.ctl.installed():
            return                          # the button is disabled; belt and braces
        started = self.ctl.install_mods()
        # It runs in the background with its progress on the game's own Play
        # button, so this says so rather than looking as if nothing happened.
        if started:
            self.state.setText(tr("mods_installing", importer=self.importer))
        self.refresh()

    def _remove_loader(self) -> None:
        if confirm(self, tr("mods_remove_loader_title"), tr("mods_remove_loader_text"), danger=True):
            self._work(tr("mods_removing_loader"), self.ctl.mod_loader().remove)

    def _set_enabled(self, on: bool) -> None:
        self.ctl.set_mods_enabled(on)
        self.refresh()

    def _set_option(self, key: str, on: bool) -> None:
        """A 3dmigoto setting; it is written into d3dx.ini at the next start."""
        loader = self.ctl.mod_loader()
        options = loader.options()
        setattr(options, key, on)
        loader.set_options(options)

    def _add(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, tr("mods_add"), str(Path.home()),
                                                tr("mods_archive_filter"))
        self._take_in([Path(p) for p in paths])

    def _take_in(self, paths: list[Path]) -> None:
        """Bring in mods from archives or folders, saying what came of it."""
        if not paths:
            return
        loader = self.ctl.mod_loader()

        def bring_in() -> list[str]:
            failed = []
            for path in paths:
                try:
                    loader.add(path)
                except Exception as exc:                # noqa: BLE001 – shown to the user
                    log.warning("%s could not be added: %s", path, exc)
                    failed.append(f"{path.name}: {exc}")
            return failed

        def came_of_it(failed: list[str]) -> None:
            if failed:
                alert(self, tr("mods_add"), tr("mods_add_failed", count=len(failed)),
                      kind="error", details="\n".join(failed))
        self._work(tr("mods_adding"), bring_in, came_of_it)

    def _work(self, doing: str, work, then=None) -> None:
        """Do something slow to the Mods folder without the window standing still."""
        if self._busy_with:
            return
        self._busy_with = doing
        self.refresh()

        def over(result=None) -> None:
            self._busy_with, self._drawn = "", None
            self.refresh()
            if isinstance(result, Exception):
                alert(self, tr("mods_installed"), str(result), kind="error")
            elif then is not None:
                then(result)
        run_async(work, on_done=over, on_error=over, until=self)

    def _toggle(self, mod: dict, enabled: bool) -> None:
        try:
            self.ctl.mod_loader().set_enabled(mod, enabled)
        except OSError as exc:
            alert(self, tr("mods_installed"), str(exc), kind="error")
        self.refresh()

    def _set_all(self, enabled: bool) -> None:
        loader = self.ctl.mod_loader()
        for mod in loader.mods():
            if mod["enabled"] != enabled:
                try:
                    loader.set_enabled(mod, enabled)
                except OSError as exc:
                    log.warning("%s could not be switched: %s", mod["name"], exc)
        self.refresh()

    def _remove(self, mod: dict) -> None:
        if confirm(self, tr("mods_remove_title"), tr("mods_remove_text", name=mod["name"]),
                   danger=True):
            self._work(tr("mods_removing"), lambda: self.ctl.mod_loader().remove_mod(mod))

    def _open_folder(self) -> None:
        folder = self.ctl.mod_loader().mods_dir()
        folder.mkdir(parents=True, exist_ok=True)
        self.ctl.api.ui.open_path(folder)

    # ── dropping a mod onto the page ─────────────────────────────────────
    def _dropped(self, event) -> list[Path]:
        if not (self.ctl.mod_loader().ready() and event.mimeData().hasUrls()):
            return []
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        return [p for p in paths if p.is_dir() or p.suffix.lower() in MOD_SUFFIXES]

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:    # noqa: N802 – Qt
        if self._dropped(event):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, event: QDropEvent) -> None:              # noqa: N802 – Qt
        paths = self._dropped(event)
        if not paths:
            event.ignore()
            return
        event.acceptProposedAction()
        self._take_in(paths)


__all__ = ["ModsPage", "Options"]
