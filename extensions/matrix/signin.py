"""Signing in: the server first, and then a password, or the server's own page where it has one.

A password is given to the server and kept nowhere. Where the server signs
people in on a page of its own, that page is opened, here or in somebody's own
browser, and it sends the browser back to an address on this computer.
"""

from __future__ import annotations

import html
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import shiboken6
from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from playrax.api import require, tr
from playrax.api.types import ConsoleRow
from playrax.api.ui import PlayraxDialog, Spinner, button, discard, field, label

from .engine import browser

chats = require("chats")
SITE = "https://playraxlauncher.github.io/"
SERVER = "matrix.org"


class Back(QObject):
    """Where the server's page sends the browser back to. It listens for one answer, on this computer alone."""

    came = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        back, words = self, tr("matrix_back_here")

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):                            # noqa: N802
                said = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
                good = bool(said.get("code") or said.get("loginToken") or said.get("error"))
                page = f"<!doctype html><meta charset=utf-8><title>Playrax</title><body style='font:18px sans-serif;background:#16161d;color:#e8e6f2;display:grid;place-items:center;height:90vh'>{html.escape(words)}".encode()
                self.send_response(200 if good else 404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Length", str(len(page) if good else 0))
                self.end_headers()
                if good:
                    self.wfile.write(page)
                    back.came.emit(said)

            def log_message(self, *_):
                pass
        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._http.daemon_threads = True
        self.address = f"http://127.0.0.1:{self._http.server_port}/{secrets.token_urlsafe(8)}"
        threading.Thread(target=self._http.serve_forever, name="matrix-back", daemon=True).start()

    def close(self) -> None:
        http, self._http = self._http, None
        if http is not None:
            threading.Thread(target=lambda: (http.shutdown(), http.server_close()), daemon=True).start()


class Way(QObject):
    """One sign-in, whoever shows it. ``changed`` whenever ``step`` or ``wrong`` is another."""

    changed = Signal()

    def __init__(self, account, parent=None):
        super().__init__(parent)
        self.account = account
        self.step, self.wrong = "server", ""             # "server", "looks", "enter", "waits", "web"
        self.found: dict = {}
        self.user = ""
        self.back: Back | None = None

    def to(self, step: str, wrong="") -> None:
        if shiboken6.isValid(self):
            self.step, self.wrong = step, chats.explain(wrong) if isinstance(wrong, Exception) else wrong
            self.changed.emit()

    def look(self, server: str) -> None:
        server = server.strip() or SERVER
        self.user = server if server.startswith("@") else ""
        self.to("looks")

        def found(about: dict) -> None:
            self.found = about
            self.to("enter" if about["password"] or about["web"] else "server", "" if about["password"] or about["web"] else tr("matrix_no_way"))
        self.account.have(lambda: self.account.ask("look", {"server": server}, found, lambda w: self.to("server", w)), lambda w: self.to("server", w))

    def enter(self, user: str, password: str) -> None:
        if user.strip() and password:
            self.to("waits")
            self.account.ask("enter", {"at": self.found["at"], "user": user.strip(), "password": password, "device": self.account.device}, lambda _v: None, lambda w: self.to("enter", tr("matrix_wrong_password") if w.kind == "forbidden" else w))

    def web(self, opened, *, make: bool = False) -> None:
        """``opened`` is given the address of the page to sign in on."""
        self.stop()
        self.back = Back(self)
        self.back.came.connect(self._came, Qt.ConnectionType.QueuedConnection)
        self.account.ask("web", {"at": self.found["at"], "back": self.back.address, "site": SITE, "name": "Playrax", "make": make}, lambda url: (self.to("web"), opened(url)), lambda w: self.to("enter", w))

    def _came(self, said: dict) -> None:
        self.stop()
        if said.get("error"):
            return self.to("enter", said.get("error_description") or said["error"])
        self.to("waits")
        self.account.ask("returned", {"code": said.get("code"), "state": said.get("state"), "token": said.get("loginToken"), "device": self.account.device}, lambda _v: None, lambda w: self.to("enter", w))

    def stop(self) -> None:
        if self.back is not None:
            self.back.close()
            self.back = None


class Web(PlayraxDialog):
    """The server's page, in Playrax. What is typed there goes to the server and is not looked at."""

    INSIDE = LIVE = True

    def __init__(self, way: Way, url: str, parent=None):
        super().__init__(tr("matrix_sign_in"), parent, size=(560, 760), subtitle=way.found.get("name", ""))
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
        from PySide6.QtWebEngineWidgets import QWebEngineView
        self.way = way
        self.body.setContentsMargins(0, 0, 0, 0)
        self.profile = QWebEngineProfile(self)           # gone with the window
        self.view = QWebEngineView(self)
        self.view.setPage(QWebEnginePage(self.profile, self.view))
        self.body.addWidget(self.view, 1)
        self.footer.addWidget(button(tr("matrix_own_browser"), icon_name="external", on_click=lambda: (way.account.api.ui.open_url(url), self.reject())))
        self.view.load(QUrl(url))
        way.changed.connect(lambda: self.accept() if way.step != "web" else None)

    def done(self, how: int) -> None:
        self.view.setPage(None)
        super().done(how)


class SignIn(QWidget):
    """The way in, as what is in the middle of the page."""

    def __init__(self, account, parent=None):
        super().__init__(parent)
        self.account, self.way = account, Way(account, self)
        lay = QVBoxLayout(self)
        lay.addStretch(2)
        self.box = QWidget()
        self.box.setMaximumWidth(460)
        self.box.setMinimumWidth(320)
        self.rows = QVBoxLayout(self.box)
        self.rows.setSpacing(10)
        across = QHBoxLayout()
        across.addStretch(1)
        across.addWidget(self.box, 4)
        across.addStretch(1)
        lay.addLayout(across)
        lay.addStretch(3)
        self.way.changed.connect(self.refresh)
        account.changed.connect(self._goes)
        self.refresh()

    def _goes(self) -> None:
        if self.way.step == "looks" and hasattr(self, "words"):
            self.words.setText(tr("matrix_getting", percent=round(self.account.share * 100)) if self.account.how == "getting" else tr("matrix_looks"))

    def refresh(self) -> None:
        while self.rows.count():
            one = self.rows.takeAt(0).widget()
            if one is not None:
                discard(one)
        way, add = self.way, self.rows.addWidget
        add(label(tr("matrix_sign_in"), size=20, bold=True))
        if not browser():
            add(label(tr("matrix_no_browser"), "muted", wrap=True))
            return
        if way.step in ("looks", "waits", "web"):
            self.words = label(tr({"looks": "matrix_looks", "waits": "matrix_waits", "web": "matrix_web_waits"}[way.step]), "muted", wrap=True)
            add(self.words)
            add(Spinner(22), 0, Qt.AlignmentFlag.AlignLeft)
            if way.step == "web":
                add(button(tr("matrix_cancel"), "ghost", on_click=lambda: (way.stop(), way.to("enter"))), 0, Qt.AlignmentFlag.AlignLeft)
            return
        if self.account.why == "out" and way.step == "server":
            add(label(tr("matrix_was_out"), "muted", wrap=True))
        if way.step == "server":
            add(label(tr("matrix_about_long"), "muted", wrap=True))
            self.server = QLineEdit(way.found.get("name", ""))
            self.server.setPlaceholderText(SERVER)
            add(field(tr("matrix_server"), self.server, tr("matrix_server_hint")))
            self.server.returnPressed.connect(lambda: way.look(self.server.text()))
            go = button(tr("matrix_next"), "primary", on_click=lambda: way.look(self.server.text()))
        else:
            add(label(way.found["name"], "muted"))
            if way.found["password"]:
                user, password = QLineEdit(way.user), QLineEdit()
                password.setEchoMode(QLineEdit.EchoMode.Password)
                add(field(tr("matrix_user"), user))
                add(field(tr("matrix_password"), password))
                run = lambda: way.enter(user.text(), password.text())      # noqa: E731
                password.returnPressed.connect(run)
                user.returnPressed.connect(password.setFocus)
                go = button(tr("matrix_sign_in"), "primary", on_click=run)
            else:
                add(label(tr("matrix_web_hint"), "muted", wrap=True))
                go = button(tr("matrix_web"), "primary", on_click=lambda: way.web(self._open))
        if way.wrong:
            add(label(way.wrong, "error", wrap=True))
        add(go, 0, Qt.AlignmentFlag.AlignLeft)
        if way.step == "enter":
            if way.found["web"] and way.found["password"]:
                add(button(tr("matrix_web"), on_click=lambda: way.web(self._open)), 0, Qt.AlignmentFlag.AlignLeft)
            if way.found.get("makes"):
                add(button(tr("matrix_make"), "ghost", on_click=lambda: way.web(self._open, make=True)), 0, Qt.AlignmentFlag.AlignLeft)
            add(button(tr("matrix_other_server"), "ghost", on_click=lambda: way.to("server")), 0, Qt.AlignmentFlag.AlignLeft)

    def _open(self, url: str) -> None:
        Web(self.way, url, self.window()).open()


_console: dict[int, Way] = {}


def rows(account) -> list[ConsoleRow]:
    """The same in console mode, one line after the other."""
    way = _console.get(id(account))
    if way is None or not shiboken6.isValid(way):
        way = _console[id(account)] = Way(account, account)
        way.changed.connect(account.api.ui.home_changed)
    if not browser():
        return [ConsoleRow(tr("matrix_no_browser"), dim=True, lines=5)]
    out = [ConsoleRow(way.wrong, icon="warning", dim=True, lines=3)] if way.wrong else []
    if way.step in ("looks", "waits", "web"):
        words = tr("matrix_getting", percent=round(account.share * 100)) if account.how == "getting" else tr({"looks": "matrix_looks", "waits": "matrix_waits", "web": "matrix_web_waits"}[way.step])
        return [ConsoleRow(words, dim=True, icon="clock"), *([ConsoleRow(tr("matrix_cancel"), run=lambda: (way.stop(), way.to("enter")), icon="close")] if way.step == "web" else [])]
    if way.step == "server":
        return [*out, ConsoleRow(tr("matrix_server"), hint=tr("matrix_server_hint"), value=SERVER, icon="globe", write=way.look), ConsoleRow(tr("matrix_use", name=SERVER), run=lambda: way.look(SERVER), icon="chevron_right")]
    name = getattr(way, "name", way.user)

    def named(words: str) -> None:
        way.name = words.strip()
        way.changed.emit()

    def opened(url: str) -> None:
        Web(way, url, account.api.window).open()
    if way.found["password"]:
        out.append(ConsoleRow(tr("matrix_user"), value=name, icon="user", text=name, write=named))
        if name:
            out.append(ConsoleRow(tr("matrix_password"), hint=tr("matrix_password_console"), icon="key", write=lambda words: way.enter(name, words)))
    if way.found["web"]:
        out.append(ConsoleRow(tr("matrix_web"), hint=tr("matrix_web_hint"), icon="globe", run=lambda: way.web(opened)))
    return [*out, ConsoleRow(tr("matrix_other_server"), run=lambda: way.to("server"), icon="chevron_left")]


__all__ = ["Back", "SignIn", "Way", "Web", "rows"]
