"""Signing in to an XMPP server with an address and a password, and what can be set about the account."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from playrax.api import require, tr
from playrax.api.types import ConsolePage, ConsoleRow
from playrax.api.ui import Card, FormRow, ScrollArea, button, confirm, discard, label

chats = require("chats")


class SignIn(QWidget):
    def __init__(self, account, parent=None):
        super().__init__(parent)
        self.account, self.up, self._more, self._now = account, None, False, None
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.door = chats.Door(account, self)
        self.column.addWidget(self.door)
        self.address, self.password, self.host = QLineEdit(), QLineEdit(), QLineEdit()
        account.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        busy = self.account.how == "starting"
        now = (busy, self.account.wrong, self._more)
        if now == self._now:
            return
        self._now = now
        address, password, host = self.address.text(), self.password.text(), self.host.text()
        door = self.door
        door.clear()
        if busy:
            door.head(tr("xmpp_sign_in"))
            door.wait(tr("chats_how_starting"))
            self.address, self.password, self.host = QLineEdit(address), QLineEdit(password), QLineEdit(host)
            return
        door.head(tr("xmpp_sign_in"), tr("xmpp_text"))
        self.address, self.password, self.host = QLineEdit(address), QLineEdit(password), QLineEdit(host)
        self.address.setPlaceholderText("you@example.org")
        self.host.setPlaceholderText(tr("xmpp_host_usual"))
        door.field(tr("xmpp_address"), self.address)
        door.field(tr("xmpp_password"), self.password, secret=True)
        if self._more or host:
            door.field(tr("xmpp_host"), self.host, needed=False)
        door.wrong(self.account.wrong)
        door.go(tr("xmpp_sign_in_do"), self._go)
        door.foot((tr("xmpp_no_account"), self._sign_up), *([] if self._more else [(tr("xmpp_more"), self._show_more)]))
        door.focus()

    def _show_more(self) -> None:
        self._more = True
        self.refresh()

    def _sign_up(self) -> None:
        from .signup import SignUp
        self.door.hide()
        self.up = SignUp(self.account, self._made, self._back)
        self.column.addWidget(self.up)

    def _back(self, server: str = "") -> None:
        """To the sign-in again, with ``server`` where an account is to be made on its website."""
        if self.up is not None:
            discard(self.up)
            self.up = None
        self.door.show()
        if server:
            self.address.setText(f"@{server}")
            self.address.setCursorPosition(0)
            self.address.setFocus()

    def _made(self, address: str, password: str) -> None:
        self._back()
        self.address.setText(address)
        self.password.setText(password)
        self._go()

    def _go(self) -> None:
        if self.account.how != "starting" and self.address.text().strip() and self.password.text():
            self.account.enter(self.address.text(), self.password.text(), self.host.text())


class Settings(QWidget):
    def __init__(self, account, parent=None):
        super().__init__(parent)
        self.account, self._now = account, None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        area, inside = ScrollArea(), QWidget()
        area.setWidgetResizable(True)
        area.setFrameShape(ScrollArea.Shape.NoFrame)
        area.setWidget(inside)
        lay.addWidget(area)
        self.rows = QVBoxLayout(inside)
        self.rows.setContentsMargins(20, 14, 20, 14)
        self.rows.setSpacing(14)
        account.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        a = self.account
        now = (a.on, a.how in ("none", "starting") and not a.kept, a.me.id, a.me.name, a.how == "offline")
        if now == self._now:
            return
        self._now = now
        while self.rows.count():
            one = self.rows.takeAt(0).widget()
            if one is not None:
                discard(one)
        if not a.on:
            self.rows.addWidget(SignIn(a, self), 1)
            return
        card = Card()
        card.add(label(a.me.id, size=12, bold=True))
        card.add(label(a.wrong if a.how == "offline" else tr("chats_how_on"), "muted", wrap=True))
        name = QLineEdit(a.me.name)
        name.editingFinished.connect(lambda: a.do("myself", {"name": name.text().strip()}) if name.text().strip() and name.text().strip() != a.me.name else None)
        card.add(FormRow(tr("xmpp_name"), name, control_stretch=2))
        note = QLineEdit(a.client.shown[1] if a.client is not None else "")
        note.setPlaceholderText(tr("xmpp_status_hint"))
        note.editingFinished.connect(lambda: a.client is not None and note.text().strip() != a.client.shown[1] and a.do("myself", {"note": note.text().strip()}))
        card.add(FormRow(tr("xmpp_status"), note, control_stretch=2))
        row = QHBoxLayout()
        for state in ("online", "unavailable", "offline"):
            row.addWidget(button(tr(f"xmpp_state_{state}"), compact=True, on_click=lambda _=False, state=state: a.do("myself", {"state": state})))
        row.addStretch()
        row.addWidget(button(tr("xmpp_sign_out"), "danger", compact=True, on_click=lambda: a.sign_out() if confirm(self.window(), tr("xmpp_sign_out"), tr("xmpp_sign_out_sure"), ok_text=tr("xmpp_sign_out"), danger=True) else None))
        card.body.addLayout(row)
        self.rows.addWidget(card)
        other = Card()
        word = QLineEdit()
        word.setEchoMode(QLineEdit.EchoMode.Password)
        other.add(FormRow(tr("xmpp_new_password"), word, control_stretch=2))
        said = label("", "muted", wrap=True, size=9.4)

        def change() -> None:
            if len(word.text()) < 8:
                return said.setText(tr("xmpp_password_short"))
            said.setText("")
            a.change_password(word.text(), lambda: (word.clear(), said.setText(tr("xmpp_password_changed"))), lambda why: said.setText(tr("xmpp_password_failed", why=why or "?")))
        line = QHBoxLayout()
        line.addWidget(said, 1)
        line.addWidget(button(tr("xmpp_change_password"), compact=True, on_click=change))
        other.body.addLayout(line)
        self.rows.addWidget(other)
        self.rows.addWidget(label(tr("xmpp_open"), "muted", wrap=True, size=9.4))
        self.rows.addStretch()


_typed: dict[str, str] = {}                       # an address that was typed on a television, until its password is


def rows(account) -> list[ConsoleRow]:
    if account.how == "starting":
        return [ConsoleRow(tr("chats_how_starting"), dim=True, icon="clock")]
    address = _typed.get("address", "")

    def named(words: str) -> None:
        _typed["address"] = words.strip()
        account.api.ui.home_changed()
    out = [ConsoleRow(account.wrong, dim=True, icon="warning", lines=3)] if account.wrong else []
    out.append(ConsoleRow(tr("xmpp_address"), value=address, hint="you@example.org", icon="user", text=address, write=named))
    if address:
        out.append(ConsoleRow(tr("xmpp_password"), hint=tr("xmpp_password_console"), icon="key", write=lambda words: account.enter(address, words)))
    return out


def console_rows(account) -> list[ConsoleRow]:
    return [ConsoleRow(tr("xmpp_sign_out"), hint=account.me.id, icon="power", id="xmpp out", page=lambda: ConsolePage(tr("xmpp_sign_out"), note=tr("xmpp_sign_out_sure"), rows=[ConsoleRow(tr("xmpp_sign_out"), run=account.sign_out, look="pill", icon="power", danger=True)]))]


__all__ = ["Settings", "SignIn", "console_rows", "rows"]
