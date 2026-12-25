"""Adding a network: which one, what somebody is called there, and a password where they have registered that name."""

from __future__ import annotations

import random
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.types import ConsolePage, ConsoleRow
from playrax.api.ui import Card, ScrollArea, button, confirm, discard, field, label

from .account import KNOWN, TWITCH


def usual() -> str:
    """A name to begin with. It is made up: what somebody is called on this computer is nobody's business on a public network."""
    return f"player{random.randrange(1000, 10000)}"


def split(typed: str) -> tuple[str, int, bool]:
    """``irc.example.org``, ``irc.example.org:6697`` or ``irc.example.org:6667`` for one that has no encryption."""
    host, _, port = typed.strip().removeprefix("ircs://").removeprefix("irc://").rstrip("/").partition(":")
    number = int(port.lstrip("+")) if port.lstrip("+").isdigit() else 6697
    return host, number, not (number in range(6660, 6670) or number == 8000)


class SignIn(QWidget):
    def __init__(self, account, parent=None, *, done=None):
        super().__init__(parent)
        self.account, self.done = account, done
        across = QHBoxLayout(self)
        across.addStretch(1)
        lay = QVBoxLayout()
        across.addLayout(lay, 4)
        across.addStretch(1)
        lay.setSpacing(10)
        lay.addStretch(2)
        lay.addWidget(label(tr("irc_add"), size=20, bold=True))
        lay.addWidget(label(tr("irc_add_text"), "muted", wrap=True))
        self.which = QComboBox()
        for name, host, port in KNOWN:
            self.which.addItem(name, (name, host, port, True))
        self.which.addItem(tr("irc_other"), None)
        lay.addWidget(field(tr("irc_network"), self.which))
        self.host, self.nick, self.password, self.channels = QLineEdit(), QLineEdit(usual()), QLineEdit(), QLineEdit()
        self.host.setPlaceholderText("irc.example.org:6697")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.channels.setPlaceholderText("#linux, #gaming")
        self.host_row = field(tr("irc_host"), self.host)
        lay.addWidget(self.host_row)
        self.nick_row = field(tr("irc_nick"), self.nick)
        lay.addWidget(self.nick_row)
        self.password_row = field(tr("irc_password"), self.password)
        lay.addWidget(self.password_row)
        self.hint = label("", "muted", wrap=True, size=9.2)
        lay.addWidget(self.hint)
        lay.addWidget(field(tr("irc_channels"), self.channels))
        self.wrong = label(account.wrong, "error", wrap=True)
        self.wrong.setVisible(bool(account.wrong))
        lay.addWidget(self.wrong)
        lay.addWidget(button(tr("irc_connect"), "primary", on_click=self._go), 0, Qt.AlignmentFlag.AlignLeft)
        lay.addStretch(3)
        self.which.currentIndexChanged.connect(self._picked)
        for one in (self.host, self.nick, self.password, self.channels):
            one.returnPressed.connect(self._go)
        self._picked()

    def _picked(self, *_) -> None:
        about = self.which.currentData()
        twitch = about is not None and about[1] == TWITCH
        self.host_row.setVisible(about is None)
        self.hint.setText(tr("irc_twitch_hint" if twitch else "irc_password_hint"))
        self.channels.setPlaceholderText("#somebody" if twitch else "#linux, #gaming")

    def _go(self) -> None:
        about = self.which.currentData()
        name, (host, port, tls) = (about[0], about[1:]) if about is not None else ("", split(self.host.text()))
        nick, password = self.nick.text().strip().replace(" ", "_"), self.password.text()
        if not host or not nick:
            self.wrong.setText(tr("irc_missing"))
            self.wrong.show()
            return
        self.account.add(made(name or host, host, port, tls, nick, password, self.channels.text()))
        if self.done is not None:
            self.done()


def made(name: str, host: str, port: int, tls: bool, nick: str, password: str = "", channels: str = "") -> dict:
    some = [c if c[:1] in "#&+!" else f"#{c}" for c in re.split(r"[\s,]+", channels) if c]
    twitch = host == TWITCH
    if twitch and password and not password.startswith("oauth:"):
        password = f"oauth:{password}"
    return {"name": name, "host": host, "port": port, "tls": tls, "nick": nick, "user": nick if password and not twitch else "", "password": password, "channels": [c.lower() if twitch else c for c in some]}


class Settings(QWidget):
    """The networks there are, and adding or leaving one."""

    def __init__(self, account, parent=None):
        super().__init__(parent)
        self.account, self._adds, self._now = account, False, None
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
        nets = self.account.networks
        now = (self._adds, tuple((n.id, n.ready, n.nick) for n in nets.values()))
        if now == self._now:
            return
        self._now = now
        while self.rows.count():
            one = self.rows.takeAt(0).widget()
            if one is not None:
                discard(one)
        if self._adds or not nets:
            self.rows.addWidget(SignIn(self.account, self, done=lambda: self._add(False)), 1)
            return
        for net in nets.values():
            card = Card()
            card.add(label(net.name, size=12, bold=True))
            card.add(label("  ·  ".join([net.about["host"], tr("irc_as", name=net.nick) if not net.reads_only else tr("irc_reads"), tr("irc_on" if net.ready else "irc_off")]), "muted", wrap=True))
            if not net.about.get("tls", True):
                card.add(label(tr("irc_open"), "error", wrap=True, size=9.4))
            card.add(button(tr("irc_leave"), "danger", compact=True, on_click=lambda _=False, net=net: self.account.drop(net.id) if confirm(self.window(), tr("irc_leave"), tr("irc_leave_sure", name=net.name), ok_text=tr("irc_leave"), danger=True) else None))
            self.rows.addWidget(card)
        self.rows.addWidget(button(tr("irc_add"), icon_name="plus", on_click=lambda: self._add(True)), 0, Qt.AlignmentFlag.AlignLeft)
        self.rows.addStretch()

    def _add(self, on: bool) -> None:
        self._adds = on
        self.refresh()


_nick: dict[str, str] = {}                        # what was typed on a television, until it is used


def rows(account) -> list[ConsoleRow]:
    """Which network, and what somebody is called there."""
    nick = _nick.setdefault("nick", usual())

    def named(words: str) -> None:
        _nick["nick"] = re.sub(r"\s+", "_", words.strip())
        account.api.ui.home_changed()

    def go(name: str, host: str, port: int, tls: bool = True) -> None:
        account.add(made(name, host, port, tls, nick))
        account.api.ui.toast(tr("irc_connecting", name=name))
    return [ConsoleRow(tr("irc_nick"), value=nick, icon="user", text=nick, write=named), ConsoleRow(tr("irc_network"), head=True), *(ConsoleRow(name, hint=tr("irc_reads") if host == TWITCH else host, icon="globe", id=host, run=lambda n=name, h=host, p=port: go(n, h, p)) for name, host, port in KNOWN),
            ConsoleRow(tr("irc_other"), hint="irc.example.org:6697", icon="pencil", write=lambda words: go(split(words)[0], *split(words)))]


def console_rows(account) -> list[ConsoleRow]:
    out = [ConsoleRow(tr("irc_add"), icon="plus", id="irc add", page=lambda: ConsolePage(tr("irc_add"), rows=rows(account)))]
    return [*out, *(ConsoleRow(tr("irc_leave_one", name=n.name), icon="power", id=f"irc {n.id}", page=lambda n=n: ConsolePage(n.name, rows=[ConsoleRow(tr("irc_leave"), run=lambda: account.drop(n.id), look="pill", icon="power", danger=True)])) for n in account.networks.values())]


__all__ = ["Settings", "SignIn", "console_rows", "made", "rows", "split", "usual"]
