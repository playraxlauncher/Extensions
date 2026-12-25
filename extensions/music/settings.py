"""The page in Settings: where the music on this computer is, what happens while a game runs, and what else is listed."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import Card, FormRow, IconButton, ToggleRow, button, label


class MusicSettings(QWidget):
    def __init__(self, extension, parent=None):
        super().__init__(parent)
        self.ext, self.local = extension, extension.local
        config = extension.config
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(14)

        card = Card()
        card.add(label(tr("music_folders"), bold=True))
        card.add(label(tr("music_folders_hint"), "muted", wrap=True, size=9))
        self.folders = QVBoxLayout()
        self.folders.setSpacing(6)
        card.body.addLayout(self.folders)
        row = QHBoxLayout()
        row.addWidget(button(tr("music_folder_add"), icon_name="plus", on_click=self._add))
        row.addWidget(button(tr("music_look_again"), icon_name="refresh", on_click=lambda: self.local.look_again()))
        row.addStretch()
        card.body.addLayout(row)
        lay.addWidget(card)

        card = Card()
        self.how = QComboBox()
        for key in ("keep", "quiet", "pause"):
            self.how.addItem(tr(f"music_in_games_{key}"), key)
        self.how.setCurrentIndex(max(0, self.how.findData(config.get("in_games") or "keep")))
        self.how.currentIndexChanged.connect(lambda _i: config.set("in_games", self.how.currentData()))
        card.add(FormRow(tr("music_in_games"), self.how))
        for key, usual, title, hint in (("say_songs", False, "music_say_songs", "music_say_songs_hint"), ("bar", True, "music_bar", "music_bar_hint"), ("radio", True, "music_radio_on", "music_radio_on_hint"),
                                        ("others", True, "music_others_on", "music_others_on_hint")):
            toggle = ToggleRow(tr(title), tr(hint), config.get(key, usual))
            toggle.toggled.connect(lambda on, key=key: config.set(key, bool(on)))
            card.add(toggle)
        lay.addWidget(card)
        lay.addStretch()
        self._list()

    def _list(self) -> None:
        while self.folders.count():
            old = self.folders.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        for folder in self.local.folders():
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            home = str(Path.home())
            line.addWidget(label("~" + str(folder)[len(home):] if str(folder).startswith(home + "/") else str(folder)), 1)
            line.addWidget(IconButton("trash", tr("music_folder_remove"), 28, 14))
            line.itemAt(1).widget().clicked.connect(lambda _=False, f=folder: self._remove(f))
            self.folders.addWidget(row)

    def _add(self) -> None:
        folder = self.ext.api.ui.ask_folder(tr("music_folder_add"))
        if folder is not None and folder not in self.local.folders():
            self.local.set_folders([*self.local.folders(), folder])
            self._list()

    def _remove(self, folder: Path) -> None:
        """Only from the list: nothing on the disk is touched."""
        self.local.set_folders([f for f in self.local.folders() if f != folder])
        self._list()


__all__ = ["MusicSettings"]
