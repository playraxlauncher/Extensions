"""What the sources on somebody's own server have in common: an address, an account, and a page to enter them on.

A password is only used to sign in with. What is kept is what the server gives
for it, or what is made from it, in a file nobody else can read.
"""

from __future__ import annotations

import ipaddress
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import Card, FormRow, button, label

from .source import Streamed, Trouble

ACCOUNT = "account.json"


def at_home(host: str) -> bool:
    """Whether an address is one of a network at home, where servers have no certificate."""
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return "." not in host or host.endswith((".local", ".lan", ".home", ".internal", ".home.arpa"))


def addresses(typed: str) -> list[str]:
    """What an address that was typed in may mean, the best of them first. Out in the world only with encryption, unless somebody says otherwise."""
    typed = typed.strip().rstrip("/")
    if not typed:
        return []
    if "://" in typed:
        return [typed]
    host = urlparse(f"//{typed}").hostname or ""
    return [f"http://{typed}", f"https://{typed}"] if at_home(host) else [f"https://{typed}"]


class Server(Streamed):
    """``api`` is that of the extension it is from: its account is kept there."""

    #: Said over the fields, and as an example in the first of them.
    about = ""
    example = "https://music.example.com"

    def __init__(self, hub, api):
        super().__init__(hub)
        self.own = api
        self.account: dict = api.storage.load(ACCOUNT, {}) or {}
        self.web = requests.Session()
        self.web.headers["User-Agent"] = "Playrax"
        self._likes: dict[str, bool] = {}

    # ── the account ──
    @property
    def ready(self) -> bool:
        return bool(self.account)

    @property
    def waiting(self) -> str:
        return self.about

    accounts = True

    @property
    def who_is(self) -> str:
        return str(self.account.get("user") or "") if self.account else ""

    def ways(self):
        return [(tr("music_sign_in"), "user", self.come_in)] if not self.account else []

    def settings(self, parent=None):
        return ServerSettings(self, parent)

    def _keep(self, account: dict) -> None:
        self.account = account
        path = self.own.storage.path(ACCOUNT)
        if account:
            # Made for nobody else to read before there is anything in it.
            os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
            os.chmod(path, 0o600)
        self.own.storage.save(ACCOUNT, account)
        self._likes.clear()
        self.found()
        self.stocked.emit()

    def check(self) -> None:
        if self.account:
            self.own.jobs.run_async(self.ask_who, on_error=lambda exc: self.own.log.info("%s: %s", self.name, exc))

    def ask_who(self) -> None:
        """One small question that is only answered to whoever is signed in. On a worker."""

    def enter(self, address: str, user: str, password: str, done: Callable[[str], None]) -> None:
        """Sign in. ``done`` is told what was wrong, or nothing."""
        def work() -> dict:
            trouble = Trouble(tr("music_no_address"))
            for one in addresses(address):
                try:
                    return self.sign_in(one, user, password)
                except Trouble as exc:
                    trouble = exc
                    if getattr(exc, "refused", False):       # it is the right place, and the wrong password
                        break
            raise trouble

        def good(account: dict) -> None:
            self._keep(account)
            done("")
        self.own.jobs.run_async(work, on_done=good, on_error=lambda exc: done(str(exc) if isinstance(exc, Trouble) else tr("music_unreachable", name=self.name)))

    def leave(self) -> None:
        self.hub.engine.forget(self)
        self._keep({})
        self.hub.changed.emit()

    def sign_in(self, address: str, user: str, password: str) -> dict:
        """What is to be kept of an account. On a worker."""
        raise NotImplementedError

    # ── asking ──
    def fetch(self, method: str, address: str, **more) -> requests.Response:
        """One request. What goes wrong is said without its address: there may be a key in it."""
        try:
            return self.web.request(method, address, timeout=more.pop("timeout", 20), **more)
        except requests.RequestException as exc:
            self.own.log.info("%s: %s", self.name, type(exc).__name__)
            raise Trouble(tr("music_unreachable", name=self.name)) from None

    @staticmethod
    def refused(words: str) -> Trouble:
        trouble = Trouble(words)
        trouble.refused = True
        return trouble

    @staticmethod
    def at_once(*asks: Callable[[], list]) -> list[list]:
        """Several answers, asked for beside each other. One that fails is empty, unless all of them do."""
        def one(ask):
            try:
                return ask()
            except Trouble as exc:
                return exc
        with ThreadPoolExecutor(4) as some:
            found = list(some.map(one, asks))
        if found and all(isinstance(f, Trouble) for f in found):
            raise found[0]
        return [[] if isinstance(f, Trouble) else f for f in found]

    # ── hearts ──
    def can_like(self, thing) -> bool:
        return thing.kind == "track"

    def liked(self, thing):
        return self._likes.get(thing.id)

    def like(self, thing, on: bool) -> None:
        self._likes[thing.id] = on

        def failed(_exc) -> None:
            self._likes[thing.id] = not on
            self.hub.said.emit(tr("music_unreachable", name=self.name))
        self.own.jobs.run_async(self.put_like, thing, on, on_done=lambda _n: self.stocked.emit(), on_error=failed)

    def put_like(self, thing, on: bool) -> None:
        """Tell the server. On a worker."""


class ServerSettings(QWidget):
    """The page where an account is entered, and taken away again."""

    def __init__(self, source: Server, parent=None, *, extra: Callable[["ServerSettings", QHBoxLayout], None] | None = None):
        super().__init__(parent)
        self.source = source
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        self.card = Card()
        self.state = label("", size=12.5, bold=True)
        self.card.add(self.state)
        self.about = label("", "muted", wrap=True, size=9.5)
        self.card.add(self.about)
        self.form = QWidget()
        rows = QVBoxLayout(self.form)
        rows.setContentsMargins(0, 0, 0, 0)
        self.address, self.user, self.password = QLineEdit(), QLineEdit(), QLineEdit()
        self.address.setPlaceholderText(source.example)
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        for words, field in ((tr("music_server"), self.address), (tr("music_user"), self.user), (tr("music_password"), self.password)):
            rows.addWidget(FormRow(words, field, control_stretch=2))
            field.returnPressed.connect(self._enter)
        self.card.add(self.form)
        self.trouble = label("", "error", wrap=True, size=9.5)
        self.card.add(self.trouble)
        row = QHBoxLayout()
        self.go = button(tr("music_sign_in"), "primary", on_click=self._enter)
        self.out = button(tr("music_sign_out"), on_click=self._leave)
        row.addWidget(self.go)
        row.addWidget(self.out)
        if extra is not None:
            extra(self, row)
        row.addStretch()
        self.card.body.addLayout(row)
        lay.addWidget(self.card)
        lay.addStretch()
        self.refresh()
        source.stocked.connect(self.refresh)

    def refresh(self) -> None:
        account = self.source.account
        self.state.setText(tr("music_signed_in", user=account.get("user", "")) if account else tr("music_signed_out"))
        self.about.setText(str(account.get("address", "")) if account else self.source.about)
        self.form.setVisible(not account)
        self.go.setVisible(not account)
        self.out.setVisible(bool(account))
        self.trouble.setVisible(bool(self.trouble.text()))

    def say(self, trouble: str) -> None:
        self.trouble.setText(trouble)
        self.go.setEnabled(True)
        self.refresh()

    def _enter(self) -> None:
        if not self.go.isEnabled():
            return
        if not self.address.text().strip() or not self.user.text().strip():
            self.say(tr("music_no_address"))
            return
        self.go.setEnabled(False)

        def done(trouble: str) -> None:
            import shiboken6
            if shiboken6.isValid(self):
                if not trouble:
                    self.password.clear()
                self.say(trouble)
        self.source.enter(self.address.text(), self.user.text().strip(), self.password.text(), done)

    def _leave(self) -> None:
        self.source.leave()


__all__ = ["Server", "ServerSettings", "addresses", "at_home"]
