"""Adding a network: which one, what somebody is called there, and a password where they have registered that name."""

from __future__ import annotations

import random
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

from playrax.api import require, tr
from playrax.api.types import ConsolePage, ConsoleRow
from playrax.api.ui import Card, ScrollArea, SearchField, button, confirm, discard, field, label

from .account import KNOWN, TWITCH

chats = require("chats")


def usual() -> str:
    """A name to begin with. It is made up: what somebody is called on this computer is nobody's business on a public network."""
    return f"player{random.randrange(1000, 10000)}"


def split(typed: str) -> tuple[str, int, bool]:
    """``irc.example.org``, ``irc.example.org:6697`` or ``irc.example.org:6667`` for one that has no encryption."""
    host, _, port = typed.strip().removeprefix("ircs://").removeprefix("irc://").rstrip("/").partition(":")
    number = int(port.lstrip("+")) if port.lstrip("+").isdigit() else 6697
    return host, number, not (number in range(6660, 6670) or number == 8000)


class SignIn(QWidget):
    """The networks there are to pick from, then what somebody is called on the one they picked. With ``net``, the second half only, to change it."""

    def __init__(self, account, parent=None, *, done=None, net: dict | None = None):
        super().__init__(parent)
        self.account, self.done, self.net = account, done, net
        across = QHBoxLayout(self)
        across.addStretch(1)
        lay = QVBoxLayout()
        across.addLayout(lay, 6)
        across.addStretch(1)
        lay.setContentsMargins(0, 8, 0, 8)
        self.list, self.form = QWidget(), QWidget()
        lay.addWidget(self.list, 1)
        lay.addWidget(self.form, 1)
        self._list()
        self._form()
        if net is None:
            self.form.hide()
        else:
            self.list.hide()
            self._picked((net["name"], net["host"], net["port"], net.get("tls", True), ""))

    # ── which one ──
    def _list(self) -> None:
        lay = QVBoxLayout(self.list)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(label(tr("irc_add"), size=20, bold=True))
        lay.addWidget(label(tr("irc_add_text"), "muted", wrap=True))
        self.search = SearchField(tr("irc_networks_ask"))
        lay.addWidget(self.search)
        area, inside = ScrollArea(), QWidget()
        area.setWidgetResizable(True)
        area.setFrameShape(ScrollArea.Shape.NoFrame)
        area.setWidget(inside)
        area.setMinimumHeight(260)
        rows = QVBoxLayout(inside)
        rows.setContentsMargins(0, 0, 8, 0)
        rows.setSpacing(0)
        self.picks = []
        for one in KNOWN:
            name, _host, _port, tls, what = one
            pick = chats.Option(name, tr(f"irc_net_{what}"), "" if tls else tr("irc_plain_short"))
            pick.clicked.connect(lambda one=one: self._picked(one))
            rows.addWidget(pick)
            self.picks.append(pick)
        other = chats.Option(tr("irc_other"), tr("irc_other_text"))
        other.clicked.connect(lambda: self._picked(None))
        rows.addWidget(other)
        rows.addStretch()
        lay.addWidget(area, 1)
        self.search.textChanged.connect(lambda words: [p.setVisible(words.strip().casefold() in p.words) for p in self.picks])

    # ── and as who ──
    def _form(self) -> None:
        lay = QVBoxLayout(self.form)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        if self.net is None:
            lay.addWidget(button(tr("irc_back"), "ghost", compact=True, icon_name="chevron_left", on_click=self._back), 0, Qt.AlignmentFlag.AlignLeft)
        self.title = label("", size=20, bold=True)
        lay.addWidget(self.title)
        self.what = label("", "muted", wrap=True)
        lay.addWidget(self.what)
        self.unsafe = label(tr("irc_open"), "error", wrap=True, size=9.4)
        lay.addWidget(self.unsafe)
        net = self.net or {}
        self.host = QLineEdit(f"{net['host']}:{net['port']}" if net else "")
        self.nick, self.password = QLineEdit(net.get("nick") or usual()), QLineEdit(net.get("password") or "")
        self.channels = QLineEdit(", ".join(net.get("channels") or []))
        self.host.setPlaceholderText("irc.example.org:6697")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.host_row = field(tr("irc_host"), self.host)
        lay.addWidget(self.host_row)
        lay.addWidget(field(tr("irc_nick"), self.nick))
        lay.addWidget(field(tr("irc_password"), self.password))
        self.hint = label("", "muted", wrap=True, size=9.2)
        lay.addWidget(self.hint)
        lay.addWidget(field(tr("irc_channels"), self.channels))
        self.perform = QPlainTextEdit("\n".join(net.get("perform") or []))
        self.perform.setFixedHeight(76)
        self.perform.setPlaceholderText("/msg NickServ …")
        self.perform_row = field(tr("irc_perform"), self.perform)
        self.perform_row.setVisible(self.net is not None)
        lay.addWidget(self.perform_row)
        self.wrong = label(self.account.wrong, "error", wrap=True)
        self.wrong.setVisible(bool(self.account.wrong))
        lay.addWidget(self.wrong)
        lay.addWidget(button(tr("irc_save" if self.net else "irc_connect"), "primary", on_click=self._go), 0, Qt.AlignmentFlag.AlignLeft)
        lay.addStretch()
        for one in (self.host, self.nick, self.password, self.channels):
            one.returnPressed.connect(self._go)

    def _picked(self, about) -> None:
        """``about`` is one of :data:`KNOWN`, or ``None`` for a server of one's own."""
        self._about = about
        twitch = about is not None and about[1] == TWITCH
        self.title.setText(about[0] if about else tr("irc_other"))
        self.what.setText(tr(f"irc_net_{about[4]}") if about and about[4] else "")
        self.what.setVisible(bool(about and about[4]))
        self.unsafe.setVisible(about is not None and not about[3])
        self.host_row.setVisible(about is None)
        self.hint.setText(tr("irc_twitch_hint" if twitch else "irc_password_hint"))
        self.channels.setPlaceholderText("#somebody" if twitch else tr("irc_channels_hint"))
        self.list.hide()
        self.form.show()
        self.nick.setFocus()

    def _back(self) -> None:
        self.form.hide()
        self.list.show()

    def _go(self) -> None:
        about = self._about
        name, host, port, tls = about[:4] if about is not None else ("", *split(self.host.text()))
        nick, password = self.nick.text().strip().replace(" ", "_"), self.password.text()
        if not host or not nick:
            self.wrong.setText(tr("irc_missing"))
            self.wrong.show()
            return
        new = made(name or host, host, port, tls, nick, password, self.channels.text())
        if self.net is None:
            id = self.account.add(new)
            self.account.browse = "" if new["channels"] else id        # with no channel to go to, what there is gets shown
        else:
            self.account.change(self.net["id"], {**new, "perform": [line.strip() for line in self.perform.toPlainText().splitlines() if line.strip()]})
        if self.done is not None:
            self.done()


def made(name: str, host: str, port: int, tls: bool, nick: str, password: str = "", channels: str = "") -> dict:
    some = [c if c[:1] in "#&+!" else f"#{c}" for c in re.split(r"[\s,]+", channels) if c]
    twitch = host == TWITCH
    if twitch and password and not password.startswith("oauth:"):
        password = f"oauth:{password}"
    return {"name": name, "host": host, "port": port, "tls": tls, "nick": nick, "user": nick if password and not twitch else "", "password": password, "channels": [c.lower() if twitch else c for c in some]}


class Settings(QWidget):
    """The networks there are, adding, changing or leaving one, and what is remembered of what was written."""

    def __init__(self, account, parent=None):
        super().__init__(parent)
        self.account, self._adds, self._changes, self._now = account, False, "", None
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
        now = (self._adds, self._changes, tuple((n.id, n.ready, n.nick) for n in nets.values()))
        if now == self._now:
            return
        self._now = now
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget() is not None:
                discard(item.widget())
        net = next((n for n in self.account.kept if n["id"] == self._changes), None)
        if self._adds or net is not None or not nets:
            if nets:
                self.rows.addWidget(button(tr("irc_back"), "ghost", compact=True, icon_name="chevron_left", on_click=lambda: self._to()), 0, Qt.AlignmentFlag.AlignLeft)
            self.rows.addWidget(SignIn(self.account, self, done=self._to, net=net), 1)
            return
        for net in nets.values():
            card = Card()
            card.add(label(net.name, size=12, bold=True))
            card.add(label("  ·  ".join([net.about["host"], tr("irc_as", name=net.nick) if not net.reads_only else tr("irc_reads"), tr("irc_on" if net.ready else "irc_off")]), "muted", wrap=True))
            if not net.about.get("tls", True):
                card.add(label(tr("irc_open"), "error", wrap=True, size=9.4))
            row = QHBoxLayout()
            if net.ready and not net.twitch:
                row.addWidget(button(tr("irc_find"), compact=True, icon_name="search", on_click=lambda _=False, id=net.id: self.account.find(id, self.window())))
            row.addWidget(button(tr("irc_change"), compact=True, on_click=lambda _=False, id=net.id: self._to(changes=id)))
            row.addStretch()
            row.addWidget(button(tr("irc_leave"), "danger", compact=True, on_click=lambda _=False, net=net: self.account.drop(net.id) if confirm(self.window(), tr("irc_leave"), tr("irc_leave_sure", name=net.name), ok_text=tr("irc_leave"), danger=True) else None))
            card.body.addLayout(row)
            self.rows.addWidget(card)
        self.rows.addWidget(button(tr("irc_add"), icon_name="plus", on_click=lambda: self._to(adds=True)), 0, Qt.AlignmentFlag.AlignLeft)
        self.rows.addSpacing(8)
        self._memory()
        self.rows.addStretch()

    def _memory(self) -> None:
        """What is kept of what was written, and how much of this computer it takes."""
        history = self.account.history
        self.rows.addWidget(label(tr("irc_memory"), size=13, bold=True))
        card = Card()
        card.add(self.account.api.config.form())
        row = QHBoxLayout()
        history.flush()
        used = label(tr("irc_memory_used", count=history.count(), size=f"{history.used() / 1048576:.1f}"), "muted", size=9.4)
        row.addWidget(used, 1)

        def forget() -> None:
            if confirm(self.window(), tr("irc_forget"), tr("irc_forget_sure"), ok_text=tr("irc_forget"), danger=True):
                self.account.forget_said()
                used.setText(tr("irc_memory_used", count=history.count(), size=f"{history.used() / 1048576:.1f}"))
        row.addWidget(button(tr("irc_forget"), "danger", compact=True, on_click=forget))
        card.body.addLayout(row)
        self.rows.addWidget(card)

    def _to(self, *, adds: bool = False, changes: str = "") -> None:
        self._adds, self._changes = adds, changes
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
    return [ConsoleRow(tr("irc_nick"), value=nick, icon="user", text=nick, write=named), ConsoleRow(tr("irc_network"), head=True), *(ConsoleRow(name, hint=tr(f"irc_net_{what}") if tls else f"{tr(f'irc_net_{what}')}  ·  {tr('irc_plain_short')}", icon="globe", id=host, run=lambda n=name, h=host, p=port, t=tls: go(n, h, p, t)) for name, host, port, tls, what in KNOWN),
            ConsoleRow(tr("irc_other"), hint="irc.example.org:6697", icon="pencil", write=lambda words: go(split(words)[0], *split(words)))]


def console_rows(account) -> list[ConsoleRow]:
    out = [ConsoleRow(tr("irc_add"), icon="plus", id="irc add", page=lambda: ConsolePage(tr("irc_add"), rows=rows(account)))]
    return [*out, *(ConsoleRow(tr("irc_leave_one", name=n.name), icon="power", id=f"irc {n.id}", page=lambda n=n: ConsolePage(n.name, rows=[ConsoleRow(tr("irc_leave"), run=lambda: account.drop(n.id), look="pill", icon="power", danger=True)])) for n in account.networks.values())]


__all__ = ["Settings", "SignIn", "console_rows", "made", "rows", "split", "usual"]
