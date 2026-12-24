"""What can be done with an installed Steam game without Steam: a page in its Properties."""

from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import Card, FlowLayout, ToggleRow, button, label, section_label


class WithoutSteamPage(QWidget):
    def __init__(self, store, game, parent=None):
        super().__init__(parent)
        self.store, self.game = store, game
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 12, 10, 12)
        lay.setSpacing(14)
        card = Card()
        self.without = ToggleRow(tr("steamlib_without"), tr("steamlib_without_hint"), store.without_steam(str(game.appid)))
        self.without.toggled.connect(lambda on: store.set_without_steam(str(game.appid), on))
        card.add(self.without)
        lay.addWidget(card)

        files = Card()
        files.add(section_label(tr("steamlib_tools")))
        row = FlowLayout(h_spacing=8, v_spacing=8)
        for text, verb in ((tr("steamlib_update"), "update"), (tr("gameext_repair"), "verify"), (tr("store_move"), "move"),
                           (tr("gameext_uninstall"), "uninstall")):
            one = button(text, icon_name="trash" if verb == "uninstall" else None, on_click=lambda _=False, v=verb: self._do(v))
            if verb == "move":
                one.setVisible(len(store.places()) > 1)
            row.addWidget(one)
        files.body.addLayout(row)
        files.add(label(tr("steamlib_tools_hint"), "faint", wrap=True, size=8.5))
        lay.addWidget(files)
        lay.addStretch()

    def _do(self, verb: str) -> None:
        if self.store.on_steam_game(self.game, verb):
            window = self.window()
            if hasattr(window, "reject"):
                window.reject()                            # nothing on the other pages was changed
