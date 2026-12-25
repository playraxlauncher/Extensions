"""Signing in to an XMPP server with an address and a password, and what can be set about the account."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.types import ConsolePage, ConsoleRow
from playrax.api.ui import Card, FormRow, ScrollArea, Spinner, button, confirm, discard, field, label


class SignIn(QWidget):
    def __init__(self, account, parent=None):
        super().__init__(parent)
        self.account = account
        across = QHBoxLayout(self)
        across.addStretch(1)
        lay = QVBoxLayout()
        across.addLayout(lay, 4)
        across.addStretch(1)
        lay.setSpacing(10)
        lay.addStretch(2)
        lay.addWidget(label(tr("xmpp_sign_in"), size=20, bold=True))
        lay.addWidget(label(tr("xmpp_text"), "muted", wrap=True))
        self.address, self.password, self.host = QLineEdit(), QLineEdit(), QLineEdit()
        self.address.setPlaceholderText("you@example.org")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.host.setPlaceholderText(tr("xmpp_host_usual"))
        lay.addWidget(field(tr("xmpp_address"), self.address))
        lay.addWidget(field(tr("xmpp_password"), self.password))
        self.host_row = field(tr("xmpp_host"), self.host)
        self.host_row.hide()
        lay.addWidget(self.host_row)
        self.wrong = label("", "error", wrap=True)
        lay.addWidget(self.wrong)
        row = QHBoxLayout()
        self.go = button(tr("xmpp_sign_in_do"), "primary", on_click=self._go)
        row.addWidget(self.go)
        row.addWidget(button(tr("xmpp_more"), "ghost", on_click=lambda: self.host_row.setVisible(self.host_row.isHidden())))
        self.busy = Spinner(18)
        row.addWidget(self.busy)
        row.addStretch()
        lay.addLayout(row)
        lay.addStretch(3)
        for one in (self.address, self.password, self.host):
            one.returnPressed.connect(self._go)
        account.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        busy = self.account.how == "starting"
        self.busy.setVisible(busy)
        self.go.setEnabled(not busy)
        self.wrong.setText(self.account.wrong)
        self.wrong.setVisible(bool(self.account.wrong) and not busy)

    def _go(self) -> None:
        if self.go.isEnabled():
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
        row = QHBoxLayout()
        for state in ("online", "unavailable", "offline"):
            row.addWidget(button(tr(f"xmpp_state_{state}"), compact=True, on_click=lambda _=False, state=state: a.do("myself", {"state": state})))
        row.addStretch()
        row.addWidget(button(tr("xmpp_sign_out"), "danger", compact=True, on_click=lambda: a.sign_out() if confirm(self.window(), tr("xmpp_sign_out"), tr("xmpp_sign_out_sure"), ok_text=tr("xmpp_sign_out"), danger=True) else None))
        card.body.addLayout(row)
        self.rows.addWidget(card)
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
