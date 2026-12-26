"""LISTEN.moe's page in Settings: how titles are written, and an account for whoever has one."""

from __future__ import annotations

import shiboken6
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import Card, FormRow, ToggleRow, button, label


class Settings(QWidget):
    def __init__(self, source, parent=None):
        super().__init__(parent)
        self.source = source
        self._waits = ""                                  # what they gave for the password, until the code is there as well
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(14)
        card = Card()
        toggle = ToggleRow(tr("listen_moe_roman"), tr("listen_moe_roman_hint"), bool(source.own.config.get("roman")))
        toggle.toggled.connect(source.write_so)
        card.add(toggle)
        lay.addWidget(card)

        card = Card()
        self.state = label("", size=12.5, bold=True)
        card.add(self.state)
        self.about = label("", "muted", wrap=True, size=9.5)
        card.add(self.about)
        self.user, self.password, self.code = QLineEdit(), QLineEdit(), QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.code.setMaxLength(12)
        self.first, self.second = QWidget(), QWidget()
        for part, some in ((self.first, ((tr("listen_moe_user"), self.user), (tr("music_password"), self.password))), (self.second, ((tr("listen_moe_code"), self.code),))):
            rows = QVBoxLayout(part)
            rows.setContentsMargins(0, 0, 0, 0)
            for words, field in some:
                rows.addWidget(FormRow(words, field, control_stretch=2))
                field.returnPressed.connect(self._enter)
            card.add(part)
        self.trouble = label("", "error", wrap=True, size=9.5)
        card.add(self.trouble)
        row = QHBoxLayout()
        self.go = button(tr("music_sign_in"), "primary", on_click=self._enter)
        self.new = button(tr("listen_moe_new"), icon_name="external", on_click=lambda: source.own.ui.open_url("https://listen.moe/register"))
        self.out = button(tr("music_sign_out"), on_click=source.leave)
        for one in (self.go, self.new, self.out):
            row.addWidget(one)
        row.addStretch()
        row.addWidget(button("listen.moe", icon_name="external", on_click=lambda: source.own.ui.open_url("https://listen.moe")))
        card.body.addLayout(row)
        lay.addWidget(card)
        lay.addStretch()
        source.stocked.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        there = bool(self.source.account)
        self.state.setText(tr("music_signed_in", user=self.source.account.name) if there else tr("music_signed_out"))
        self.about.setText(tr("listen_moe_in_text" if there else "listen_moe_code_text" if self._waits else "listen_moe_out_text"))
        self.first.setVisible(not there and not self._waits)
        self.second.setVisible(not there and bool(self._waits))
        self.go.setVisible(not there)
        self.new.setVisible(not there and not self._waits)
        self.out.setVisible(there)
        self.trouble.setVisible(bool(self.trouble.text()))

    def _enter(self) -> None:
        user, password, code = self.user.text().strip(), self.password.text(), self.code.text().strip().replace(" ", "")
        if not self.go.isEnabled() or (not code if self._waits else not user or not password):
            return
        self.go.setEnabled(False)
        self.trouble.setText("")

        def done(how: str, what: str = "") -> None:
            if not shiboken6.isValid(self):
                return
            self.go.setEnabled(True)
            if how == "wrong":
                self.trouble.setText(what)
            else:
                self.password.clear()
                self.code.clear()
                self._waits = what if how == "code" else ""
            self.refresh()
            if self._waits:
                self.code.setFocus()
        self.source.enter(user, password, done, waits=self._waits, code=code)


__all__ = ["Settings"]
