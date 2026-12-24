"""What somebody should know about a shop before they use it, and that they are not signed in to it."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout

from playrax.api import tr
from playrax.api.ui import PlayraxDialog, label


class Guide(PlayraxDialog):
    """How a shop goes together with Playrax's library. ``wants_sign_in`` is whether somebody pressed that."""

    INSIDE = True

    def __init__(self, store, parent=None):
        steps = store.shop_guide()
        super().__init__(tr("guide_title", store=store.store_name), parent, size=(620, 170 + 78 * len(steps)), subtitle=tr("guide_sub"))
        self.wants_sign_in = False
        self.body.setSpacing(18)
        for number, (title, text) in enumerate(steps, 1):
            line = QHBoxLayout()
            line.setSpacing(16)
            count = label(str(number), "muted", size=13, bold=True)
            count.on_console = list                        # a line of its own there, and nothing
            count.setFixedWidth(16)
            line.addWidget(count, 0, Qt.AlignmentFlag.AlignTop)
            words = QVBoxLayout()
            words.setSpacing(3)
            words.addWidget(label(title, bold=True, size=11.5))
            words.addWidget(label(text, "muted", wrap=True))
            line.addLayout(words, 1)
            self.body.addLayout(line)
        self.body.addStretch()
        if store.sign_in_missing:
            self.add_footer_button(tr("store_signin_not_now"), on_click=self.reject)
            self.add_footer_button(tr("store_signin"), "primary", self._sign_in)
        else:
            self.add_footer_button(tr("guide_understood"), "primary", self.accept)

    def _sign_in(self) -> None:
        self.wants_sign_in = True
        self.accept()


class NotSignedIn(PlayraxDialog):
    """Said each time a shop is opened by somebody it does not know."""

    INSIDE = True

    def __init__(self, store, parent=None):
        super().__init__(tr("shop_not_signed_in", store=store.store_name), parent, size=(500, 230))
        self.wants_sign_in = False
        self.body.addWidget(label(tr("shop_not_signed_in_website" if store.account else "shop_not_signed_in_text", store=store.store_name), wrap=True))
        self.body.addStretch()
        self.add_footer_button(tr("store_signin_not_now"), on_click=self.reject)
        self.add_footer_button(tr("store_signin"), "primary", self._sign_in)

    def _sign_in(self) -> None:
        self.wants_sign_in = True
        self.accept()


__all__ = ["Guide", "NotSignedIn"]
