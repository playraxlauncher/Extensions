"""The questions a store game asks: where to install it, and what goes when it is uninstalled."""

from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import anticheat, tr
from playrax.api.run import dir_size, format_size
from playrax.api.ui import Card, PathField, PlayraxDialog, Segmented, Spinner, button, field, label, section_label
from playrax.api import clock as clocks

#: The languages offered first, and what is chosen when nobody has said: whatever Playrax itself is in.
_PLATFORMS = {"windows": "Windows", "linux": "Linux"}


def free_space(folder: str) -> int:
    """What is free where ``folder`` is, or would be."""
    place = Path(folder).expanduser() if folder else Path.home()
    while not place.exists() and place != place.parent:
        place = place.parent
    try:
        return shutil.disk_usage(place).free
    except OSError:
        return 0


def about_anticheat(title: str) -> str:
    """What somebody should know of a game's anti-cheat before they download it. Nothing when all is well."""
    if anticheat.wants_v2(title):
        return "" if all(anticheat.checks().values()) else tr("store_anticheat_v2")
    said = anticheat.standing(title)
    if said is None or said.works or not said.names:
        return ""
    return tr("store_anticheat_denied" if said.status == "Denied" else "store_anticheat_broken", names=", ".join(said.names))


class _Places(QComboBox):
    """A choice of folders, for a store whose games only go in certain ones."""

    changed = Signal(str)

    def __init__(self, places: list, parent=None):
        super().__init__(parent)
        for folder, name in places:
            self.addItem(str(name), str(folder))
        self.currentIndexChanged.connect(lambda _i: self.changed.emit(self.text()))

    def text(self) -> str:
        return str(self.currentData() or "")

    def setText(self, folder: str) -> None:             # noqa: N802 – as the field it stands in for has it
        self.setCurrentIndex(max(0, self.findData(folder)))


class InstallDialog(PlayraxDialog):
    """Where to, which build, in what language and with which DLC. What it comes to is asked meanwhile."""

    INSIDE = True                                          # over Playrax's window, not beside it

    def __init__(self, store, game, before=None, parent=None):
        super().__init__(tr("store_install_title", name=game.title), parent, size=(600, 460), subtitle=store.store_name)
        self.store, self.game, self.before = store, game, before
        self.details = None
        self.wants_import = False
        self._asked = 0                              # an answer that was overtaken by the next question is dropped
        self._closed = False

        places = store.places()
        self.where = _Places(places) if places else PathField(directory=True)
        self.where.setText(before.folder if before and before.folder else "" if places else str(store.games_folder()))
        self.where.changed.connect(lambda _text: self._say_sizes())
        self.body.addWidget(field(tr("store_install_place") if places else tr("store_install_where"), self.where))

        self.platform = Segmented([(p, _PLATFORMS.get(p, p)) for p in game.platforms])
        wanted = before.platform if before and before.platform in game.platforms else store.preferred_platform(game)
        self.platform.set_value(wanted)
        self.platform.changed.connect(lambda _key: self.ask())
        self.platform_field = field(tr("store_install_build"), self.platform)
        self.platform_field.setVisible(len(game.platforms) > 1)
        self.body.addWidget(self.platform_field)

        self.language = QComboBox()
        self.language_field = field(tr("store_install_language"), self.language)
        self.language_field.hide()
        self.body.addWidget(self.language_field)

        self.dlc_box = QWidget()
        lay = QVBoxLayout(self.dlc_box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(section_label(tr("store_install_dlc")))
        self.dlc_list = QVBoxLayout()
        self.dlc_list.setSpacing(4)
        lay.addLayout(self.dlc_list)
        self.dlc_box.hide()
        self.dlcs: dict[str, QCheckBox] = {}
        self.body.addWidget(self.dlc_box)
        self.extra = store.install_rows(self) if hasattr(store, "install_rows") else None
        if self.extra is not None:
            self.body.addWidget(self.extra)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.spinner = Spinner(14)
        row.addWidget(self.spinner)
        self.sizes = label("", "muted", wrap=True)
        row.addWidget(self.sizes, 1)
        self.body.addLayout(row)
        self.note = label("", "warning", wrap=True, size=8.5)
        self.note.hide()
        self.body.addWidget(self.note)
        self.body.addStretch()

        if store.can_import:
            self.add_footer_button(tr("store_import"), on_click=self._import, left=True)
        self.add_footer_button(tr("dlg_cancel"), on_click=self.reject)
        self.go = self.add_footer_button(tr("gameext_install"), "primary", on_click=self.accept)
        self.go.setDefault(True)
        self.go.setEnabled(False)                    # until it is known what is being agreed to
        QTimer.singleShot(0, self.ask)

    # ── what it comes to ─────────────────────────────────────────────────
    def ask(self) -> None:
        self._asked += 1
        asked, platform = self._asked, self.platform.value() or "windows"
        self.details = None
        self.spinner.show()
        self.sizes.setText(tr("store_install_asking"))
        self.go.setEnabled(False)

        def work():
            self.store.ensure_tools()
            details = self.store.fetch_details(self.game, platform)
            if platform == "windows":
                anticheat.load_list()
                details.note = "\n\n".join(filter(None, (details.note, about_anticheat(self.game.title))))
            return details

        self.store.api.jobs.run_async(work, on_done=lambda found: self._told(asked, found), until=self,
                                      on_error=lambda exc: self._not_told(asked, exc))

    def _told(self, asked: int, details) -> None:
        if asked != self._asked:
            return
        self.details = details
        self.spinner.hide()
        self.go.setEnabled(True)
        self._fill_languages(details.languages)
        self._fill_dlcs(details.dlcs)
        if hasattr(self.store, "details_told"):
            self.store.details_told(self, details)
        self.note.setText(details.note)
        self.note.setVisible(bool(details.note))
        self._say_sizes()

    def _not_told(self, asked: int, exc) -> None:
        if asked != self._asked:
            return
        self.spinner.hide()
        self.sizes.setText(str(exc) or tr("store_install_no_answer"))
        self.go.setEnabled(False)

    def _fill_languages(self, languages: list) -> None:
        self.language.clear()
        for code, name in languages:
            self.language.addItem(name, code)
        mine = self.store.api.i18n.language
        wanted = [self.before.language if self.before else "", str(self.store.config.get("language") or ""), mine, "en"]
        for want in filter(None, wanted):
            at = next((i for i in range(self.language.count())
                       if str(self.language.itemData(i)).lower().split("-")[0] == want.lower().split("-")[0]), -1)
            if at >= 0:
                exact = self.language.findData(want)
                self.language.setCurrentIndex(exact if exact >= 0 else at)
                break
        self.language_field.setVisible(len(languages) > 1)

    def _fill_dlcs(self, dlcs: list) -> None:
        for box in self.dlcs.values():
            self.dlc_list.removeWidget(box)
            box.deleteLater()
        self.dlcs = {}
        for key, title, size, *_download in dlcs:
            box = QCheckBox(f"{title}  ·  {format_size(size)}" if size else str(title))
            box.setChecked(self.before is None or key in self.before.dlcs)
            box.toggled.connect(lambda _on: self._say_sizes())
            self.dlcs[str(key)] = box
            self.dlc_list.addWidget(box)
        self.dlc_box.setVisible(bool(dlcs))

    def _say_sizes(self) -> None:
        if self.details is None:
            return
        wanted = [dlc for dlc in self.details.dlcs if self.dlcs[str(dlc[0])].isChecked()]
        download = self.details.download + sum(dlc[3] if len(dlc) > 3 else dlc[2] for dlc in wanted) if self.details.download else 0
        disk = max(download, self.details.disk + sum(dlc[2] for dlc in wanted) if self.details.disk else 0)
        free = free_space(self.where.text())
        parts = []
        if download:
            parts.append(tr("store_install_download", size=format_size(download)))
        if disk:
            parts.append(tr("store_install_disk", size=format_size(disk)))
        parts.append(tr("store_install_free", size=format_size(free)))
        self.sizes.setText("  ·  ".join(parts))
        tight = bool(disk and free and disk > free)
        if tight:
            self.note.setText(tr("store_install_no_room"))
        elif not self.details.note:
            self.note.setText("")
        self.note.setVisible(bool(self.note.text()))

    # ── what was chosen ──────────────────────────────────────────────────
    def choice(self):
        from .store import Choice
        more = self.store.install_choice(self) if hasattr(self.store, "install_choice") else {}
        return Choice(folder=str(Path(self.where.text() or str(self.store.games_folder())).expanduser()),
                      platform=self.platform.value() or "windows", language=str(self.language.currentData() or ""),
                      dlcs=[key for key, box in self.dlcs.items() if box.isChecked()],
                      data={**(self.details.data if self.details else {}), **more})

    def _import(self) -> None:
        self.wants_import = True
        self.reject()


class UninstallDialog(PlayraxDialog):
    """What goes with a game that is uninstalled."""

    INSIDE = True                                          # over Playrax's window, not beside it

    def __init__(self, store, game, record: dict, parent=None):
        super().__init__(tr("gameext_uninstall_title", name=game.title), parent, resizable=False)
        self.setMinimumWidth(480)
        safe = store.safe_to_delete(game.id)
        prefix = store.own_prefix(game) if record.get("platform") == "windows" else None
        self._files = safe
        self._prefix = None
        if safe:
            self.body.addWidget(label(tr("store_uninstall_text", path=record["path"]), wrap=True))
        else:
            self.body.addWidget(label(tr("store_uninstall_keeps", path=record["path"]), wrap=True))
        if prefix is not None:
            self._prefix = QCheckBox(tr("remove_delete_prefix", size="…"))
            store.api.jobs.run_async(dir_size, prefix, until=self,
                                     on_done=lambda size: self._prefix.setText(tr("remove_delete_prefix", size=format_size(size))))
            self.body.addWidget(self._prefix)
            self.body.addWidget(label(tr("remove_delete_prefix_hint", path=str(prefix)), "faint", wrap=True, size=8))
        self.add_footer_button(tr("dlg_cancel"), on_click=self.reject)
        self.add_footer_button(tr("gameext_uninstall"), "danger", on_click=self.accept)
        self.adjustSize()

    @property
    def files(self) -> bool:
        return self._files

    @property
    def prefix(self) -> bool:
        return bool(self._prefix and self._prefix.isChecked())


class WhichSave(PlayraxDialog):
    """Both the save here and the one in the cloud have changed. Only somebody who has played them knows which is the one."""

    INSIDE = True

    def __init__(self, store, here, there, parent=None):
        super().__init__(tr("saves_ask"), parent, size=(620, 330), subtitle=tr("saves_ask_text"))
        import time
        self.chosen = ""
        row = QHBoxLayout()
        row.setSpacing(12)
        newer = "here" if here.when > there.when else "there"
        for key, copy, words in (("here", here, tr("saves_from_here")), ("there", there, tr("saves_from_cloud_of", store=store.store_name))):
            card = Card()
            card.add(label(words, bold=True, size=11.5))
            if not copy.files:                           # the cloud says it has none, and had one the last time
                card.add(label(tr("saves_none_there"), "muted", wrap=True))
                card.body.addStretch()
                row.addWidget(card, 1)
                continue
            card.add(label(clocks.text(copy.when, "%Y-%m-%d  %H:%M") + (f"  ·  {tr('saves_newer')}" if key == newer else ""), size=10))
            card.add(label(f"{tr('saves_file') if len(copy.files) == 1 else tr('saves_files', n=len(copy.files))}  ·  {format_size(copy.size)}", "muted", size=9))
            card.body.addStretch()
            card.add(button(tr("saves_take_this"), "primary" if key == newer else None, on_click=lambda _=False, key=key: self._take(key)))
            row.addWidget(card, 1)
        self.body.addLayout(row)
        self.body.addWidget(label(tr("saves_ask_note"), "muted", wrap=True, size=9))
        self.add_footer_button(tr("saves_not_now"), on_click=self.reject)

    def _take(self, key: str) -> None:
        self.chosen = key
        self.accept()

